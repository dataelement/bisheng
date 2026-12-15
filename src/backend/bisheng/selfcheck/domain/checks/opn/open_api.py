"""OPN checks that go through the open API with a service account key (F001 T020, decision 11).

OPN-016 issues one key for the run (``BotAccount.issue_service_key``: its cleanup revokes every
key of the account and soft-deletes it). Calls run in-process: the same access context the v2
router installs, then the same endpoint function. Items on resources that other domains create
(knowledge space of KB-010, assistant of APP-013, workflow of APP-015) use a second key with the
``delegate`` scope and act on behalf of the self-check account, which owns those resources:
granting a resource to a service account goes through the permission domain's grant editor.

Key plaintext stays in ``_STATE`` only; it never reaches a reason, a log line or an exception.
"""

import json
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from bisheng.selfcheck.domain.checks.opn import _common
from bisheng.selfcheck.domain.registry import Outcome, check

# run_id -> {"key", "sa_id", "tenant_id", "credential_id", "delegate_key", "chat_id"}
_STATE: dict[int, dict] = {}

BASE_SCOPES = ["knowledge:read", "chat:invoke", "workflow:invoke", "assistant:read", "assistant:invoke"]
DELEGATE_SCOPES = ["delegate", "knowledge:read", "workflow:invoke", "assistant:read", "assistant:invoke"]
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MCP_TOOLS = ("bisheng_knowledge_list", "bisheng_knowledge_retrieve")
NO_KEY = "「能创建服务账号并签发 API Key」一项没有拿到 API Key，这一项没法调用开放接口。"  # noqa: RUF001


def _settings():
    from bisheng.common.services.config_service import settings

    return settings


def _state(ctx) -> dict:
    return _STATE.get(ctx.run_id) or {}


def _plain(value):
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return value if isinstance(value, dict) else getattr(value, "__dict__", {})


def _request(method: str = "POST", path: str = "/api/v2/selfcheck"):
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "root_path": "",
        "scheme": "http",
        "headers": [(b"host", b"127.0.0.1")],
        "query_string": b"",
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
    }
    return Request(scope)


@asynccontextmanager
async def _access(key: str, endpoint, on_behalf_of: int | None = None):
    """The identity and permission context the v2 router installs for ``endpoint``."""
    from bisheng.open_api.domain.scopes import get_open_api_scope_marker
    from bisheng.open_api.domain.services.access_context import open_api_access_context

    async with open_api_access_context(
        authorization=f"Bearer {key}",
        headers=(),
        marker=get_open_api_scope_marker(endpoint),
        on_behalf_of=None if on_behalf_of is None else str(on_behalf_of),
        end_user=None,
    ) as principal:
        yield principal


async def _validate(key: str | None):
    from bisheng.open_api.domain.services.credential_validator import validate_bearer

    return await validate_bearer(None if key is None else f"Bearer {key}")


async def _issue_on_account(ctx, name: str, scopes: list[str], delegate_to: int | None = None):
    """Another key on the run's service account; the account cleanup revokes it with the rest."""
    from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_SERVICE_ACCOUNT
    from bisheng.open_api.domain.schemas.credential import DelegateScopeInput, KeyIssueRequest
    from bisheng.open_api.domain.services.credential_service import CredentialService
    from bisheng.selfcheck.domain.services.bot_account import KEY_TTL

    state = _state(ctx)
    return await CredentialService.issue(
        tenant_id=state["tenant_id"],
        subject_kind=SUBJECT_KIND_SERVICE_ACCOUNT,
        subject_id=state["sa_id"],
        request=KeyIssueRequest(
            name=name,
            scopes=scopes,
            expires_at=datetime.now() + KEY_TTL,
            delegate_scopes=[]
            if delegate_to is None
            else [DelegateScopeInput(subject_type="user", subject_id=delegate_to)],
        ),
        created_by=ctx.bot.user_id,
        audit_operator=ctx.bot,
    )


async def _delegate_key(ctx) -> str:
    state = _STATE[ctx.run_id]
    if "delegate_key" not in state:
        issued = await _issue_on_account(ctx, f"{ctx.prefix}_delegate", DELEGATE_SCOPES, ctx.bot.user_id)
        state["delegate_key"] = issued.plaintext
    return state["delegate_key"]


# ---- temporary resources of other domains ------------------------------------


async def _find_space(ctx):
    from sqlmodel import select

    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum

    statement = select(Knowledge).where(
        Knowledge.user_id == ctx.bot.user_id,
        Knowledge.type == KnowledgeTypeEnum.SPACE.value,
        Knowledge.name.startswith(ctx.prefix),
    )
    async with get_async_db_session() as session:
        return (await session.exec(statement)).first()


async def _find_workflow(ctx):
    import asyncio

    from bisheng.database.models.flow import FlowDao, FlowStatus, FlowType

    flows = await asyncio.to_thread(FlowDao.get_flow_by_user, ctx.bot.user_id)
    return next(
        (
            f
            for f in flows
            if f.name.startswith(ctx.prefix)
            and f.flow_type == FlowType.WORKFLOW.value
            and f.status == FlowStatus.ONLINE.value
        ),
        None,
    )


async def _find_assistant(ctx):
    from sqlmodel import select

    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.assistant import Assistant, AssistantStatus

    statement = select(Assistant).where(
        Assistant.user_id == ctx.bot.user_id,
        Assistant.is_delete == 0,
        Assistant.status == AssistantStatus.ONLINE.value,
        Assistant.name.startswith(ctx.prefix),
    )
    async with get_async_db_session() as session:
        return (await session.exec(statement)).first()


def _session_dropper(chat_id: str):
    async def drop() -> str:
        from bisheng.database.models.message import ChatMessageDao
        from bisheng.database.models.session import MessageSessionDao

        row = await MessageSessionDao.async_get_one(chat_id)
        if row is not None:
            await ChatMessageDao.adelete_by_user_chat_id(row.user_id, chat_id)
            await MessageSessionDao.delete_session(chat_id)
        return "会话不能彻底删除（只做了软删除），消息已删除。"  # noqa: RUF001

    return drop


# ---- in-process open API calls (the same endpoint functions the v2 router runs) ----------


async def _open_retrieve(key: str, on_behalf_of: int, knowledge_id: int, query: str) -> list[dict]:
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.api.dependencies import get_knowledge_document_version_repository
    from bisheng.open_endpoints.api.endpoints import filelib
    from bisheng.open_endpoints.domain.schemas.filelib import RetrieveReq

    async with _access(key, filelib.retrieve_chunks, on_behalf_of), get_async_db_session() as session:
        resp = await filelib.retrieve_chunks(
            request=_request("POST", "/api/v2/filelib/retrieve"),
            req=RetrieveReq(query=query, knowledge_base_ids=[knowledge_id], top_k=5),
            version_repo=await get_knowledge_document_version_repository(session),
        )
    return [_plain(c) for c in resp.data.chunks]


async def _open_list_spaces(key: str, on_behalf_of: int, name: str) -> list[dict]:
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.api.dependencies import (
        get_knowledge_document_repository,
        get_knowledge_document_version_repository,
    )
    from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum
    from bisheng.open_endpoints.api.endpoints import filelib

    async with _access(key, filelib.get_knowledge, on_behalf_of), get_async_db_session() as session:
        resp = await filelib.get_knowledge(
            request=_request("GET", "/api/v2/filelib/"),
            knowledge_type=KnowledgeTypeEnum.SPACE.value,
            name=name,
            sort_by="update_time",
            page_size=20,
            cursor=None,
            version_repo=await get_knowledge_document_version_repository(session),
            doc_repo=await get_knowledge_document_repository(session),
        )
    return [_plain(item) for item in _plain(resp.data).get("data") or []]


async def _open_list_files(key: str, on_behalf_of: int, knowledge_id: int) -> list[dict]:
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.api.dependencies import (
        get_knowledge_document_repository,
        get_knowledge_document_version_repository,
        get_knowledge_file_repository,
    )
    from bisheng.open_endpoints.api.endpoints import filelib

    async with _access(key, filelib.get_filelist, on_behalf_of), get_async_db_session() as session:
        resp = await filelib.get_filelist(
            request=_request("GET", "/api/v2/filelib/file/list"),
            knowledge_id=knowledge_id,
            parent_id=None,
            keyword=None,
            status=None,
            page_size=20,
            cursor=None,
            version_repo=await get_knowledge_document_version_repository(session),
            doc_repo=await get_knowledge_document_repository(session),
            knowledge_file_repo=await get_knowledge_file_repository(session),
        )
    return [_plain(item) for item in _plain(resp.data).get("data") or []]


def _parse_sse(text: str) -> list[dict]:
    frames = []
    for block in text.split("\n\n"):
        lines = block.strip().splitlines()
        if not lines:
            continue
        event = next((line[6:].strip() for line in lines if line.startswith("event:")), None)
        data = "".join(line[5:].strip() for line in lines if line.startswith("data:"))
        try:
            payload = json.loads(data) if data else None
        except ValueError:
            payload = data
        frames.append({"event": event, "data": payload})
    return frames


async def _open_daily_chat(key: str, text: str) -> list[dict]:
    """Model list, then one streamed daily chat; return the SSE frames (``[]`` if no model)."""
    from bisheng.open_endpoints.api.endpoints import workstation
    from bisheng.open_endpoints.domain.utils import get_open_api_operator_async
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    async with _access(key, workstation.chat_completions) as principal:
        config = await WorkStationService.get_open_api_daily_config(await get_open_api_operator_async())
        models = config.get("models") or []
        if not models:
            return []
        payload = {"clientTimestamp": datetime.now().isoformat(), "model": str(models[0]["id"]), "text": text}
        response = await workstation.chat_completions(
            request=_request("POST", "/api/v2/workstation/chat/completions"), payload=payload, principal=principal
        )
        chunks = []
        async for chunk in response.body_iterator:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
    return _parse_sse("".join(chunks))


async def _open_invoke_workflow(key: str, on_behalf_of: int, workflow_id: str) -> dict:
    from bisheng.open_endpoints.api.endpoints import workflow
    from bisheng.open_endpoints.domain.schemas.workflow import OpenWorkflowInvokeRequest

    async with _access(key, workflow.invoke_workflow, on_behalf_of):
        resp = await workflow.invoke_workflow(
            OpenWorkflowInvokeRequest(workflow_id=UUID(workflow_id), stream=False, input={})
        )
    data = _plain(resp.data)
    return {"session_id": data.get("session_id"), "events": [_plain(e) for e in data.get("events") or []]}


async def _open_list_assistants(key: str, on_behalf_of: int, name: str) -> list[str]:
    from bisheng.open_endpoints.api.endpoints import assistant

    async with _access(key, assistant.get_assistant_list, on_behalf_of):
        resp = await assistant.get_assistant_list(
            request=_request("GET", "/api/v2/assistant/list"), name=name, tag_id=None, page=1, limit=20, status=None
        )
    return [str(_plain(item).get("id") or "").replace("-", "") for item in _plain(resp.data).get("data") or []]


async def _open_assistant_chat(key: str, on_behalf_of: int, assistant_id: str, text: str) -> str:
    from bisheng.api.v1.schemas import OpenAIChatCompletionReq
    from bisheng.open_endpoints.api.endpoints import assistant

    async with _access(key, assistant.assistant_chat_completions, on_behalf_of):
        payload = await assistant.assistant_chat_completions(
            request=_request("POST", "/api/v2/assistant/chat/completions"),
            req_data=OpenAIChatCompletionReq(model=assistant_id, messages=[{"role": "user", "content": text}]),
        )
    choices = _plain(payload).get("choices") or [{}]
    return (_plain(choices[0]).get("message") or {}).get("content") or ""


async def _mcp_post(key: str, body: dict, on_behalf_of: int | None = None) -> dict:
    """One JSON-RPC request through the real MCP transport app, in-process."""
    import httpx

    from bisheng.open_mcp.auth import MCP_PATH
    from bisheng.open_mcp.server import create_open_mcp_runtime

    runtime = create_open_mcp_runtime()
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if on_behalf_of is not None:
        headers["X-On-Behalf-Of"] = str(on_behalf_of)
    async with runtime.lifespan():
        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            response = await client.post(MCP_PATH, json=body, headers=headers, timeout=60)
    if response.status_code != 200:
        raise RuntimeError(f"平台的 MCP 接入地址返回 HTTP {response.status_code}")
    return response.json()


async def _mcp(key: str, method: str, params: dict, on_behalf_of: int | None = None) -> dict:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    reply = await _mcp_post(key, body, on_behalf_of)
    if "error" in reply:
        raise RuntimeError(f"平台的 MCP 接入地址处理 {method} 请求时报错: {reply['error'].get('message')}")
    return reply.get("result") or {}


def _mcp_transport_gap() -> str | None:
    """Why external MCP clients may be refused by the DNS-rebinding guard, or None."""
    from bisheng.open_mcp.server import _transport_security_settings

    security = _transport_security_settings()
    if not security.enable_dns_rebinding_protection:
        return None
    if _settings().open_api.public_base_url:
        return None  # the transport settings add public_base_url's host and origin themselves
    if any(h.replace(":*", "") not in LOOPBACK_HOSTS for h in security.allowed_hosts):
        return None
    return (
        "平台的 MCP 接入地址只放行本机访问，外部 MCP 客户端连接会被拒绝: "  # noqa: RUF001
        "config.yaml 里的 open_mcp.transport_allowed_hosts 只有本机地址，open_api.public_base_url 也没有配置。"  # noqa: RUF001
    )


MCP_INIT = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "selfcheck", "version": "1"}}


# ---- checks -------------------------------------------------------------------


@check("OPN-016", "smoke")
async def service_account_key(ctx):
    from bisheng.selfcheck.domain.services.bot_account import BotAccount

    scopes = [*BASE_SCOPES, *(["model:invoke"] if _settings().open_platform.enabled else [])]
    key = await BotAccount.issue_service_key(ctx.run_id, ctx.bot, scopes)
    _STATE[ctx.run_id] = {"key": key}

    async def forget() -> None:
        _STATE.pop(ctx.run_id, None)

    ctx.register_cleanup("open_api_state", ctx.prefix, forget)
    if not key:
        return Outcome("fail", "给自检账号的服务账号签发 API Key 时，平台没有返回 Key。")  # noqa: RUF001
    principal = await _validate(key)
    _STATE[ctx.run_id].update(
        sa_id=principal.actor_id, tenant_id=principal.tenant_id, credential_id=principal.credential_id
    )
    return None


@check("OPN-017", "smoke", needs=("OPN-016",))
async def key_authentication(ctx):
    from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError, OpenApiCredentialMissingError
    from bisheng.open_api.domain.models.api_credential import REVOKE_REASON_MANUAL, SUBJECT_KIND_SERVICE_ACCOUNT
    from bisheng.open_api.domain.services.credential_service import CredentialService

    state = _state(ctx)
    if not state.get("key"):
        return Outcome("fail", NO_KEY)
    try:
        await _validate(None)
        return Outcome("fail", "不带 API Key 的请求没有被拒绝，开放接口的身份验证没有生效。", failed_step="无密钥")  # noqa: RUF001
    except OpenApiCredentialMissingError:
        pass
    principal = await _validate(state["key"])
    if not (principal.actor_kind and principal.tenant_id and principal.credential_id):
        return Outcome("fail", "带正确的 API Key 调用时，平台认出的调用身份不完整。", failed_step="正确密钥")  # noqa: RUF001
    spare = await _issue_on_account(ctx, f"{ctx.prefix}_revoke", ["knowledge:read"])
    await _validate(spare.plaintext)
    await CredentialService.revoke(
        SUBJECT_KIND_SERVICE_ACCOUNT, state["sa_id"], spare.id, reason=REVOKE_REASON_MANUAL, audit_operator=ctx.bot
    )
    try:
        await _validate(spare.plaintext)
    except OpenApiCredentialInvalidError:
        return None
    return Outcome(
        "fail",
        "API Key 吊销后，仍能通过身份验证。",  # noqa: RUF001
        failed_step="吊销后",
    )


async def _space_or_fail(ctx):
    space = await _find_space(ctx)
    if space is None:
        return None, Outcome(
            "fail",
            "「上传文件后能解析并检索到」一项没有建好临时知识空间，这一项没法验证开放接口检索。",  # noqa: RUF001
        )
    return space, None


@check("OPN-018", "smoke", needs=("OPN-016", "KB-010"), timeout=60)
async def open_retrieve(ctx):
    if not _state(ctx).get("key"):
        return Outcome("fail", NO_KEY)
    space, failed = await _space_or_fail(ctx)
    if failed:
        return failed
    key = await _delegate_key(ctx)
    files = await _open_list_files(key, ctx.bot.user_id, space.id)
    names = [f.get("file_name") for f in files if f.get("file_name")]
    query = names[0].rsplit(".", 1)[0] if names else "selfcheck"
    chunks = await _open_retrieve(key, ctx.bot.user_id, space.id, query)
    if not chunks:
        return Outcome(
            "fail",
            "用开放接口检索自检建的临时知识空间，没有返回任何内容。",  # noqa: RUF001
        )
    return None


@check("OPN-019", "smoke", needs=("OPN-016", "OPN-018"))
async def open_knowledge_lists(ctx):
    if not _state(ctx).get("key"):
        return Outcome("fail", NO_KEY)
    space, failed = await _space_or_fail(ctx)
    if failed:
        return failed
    key = await _delegate_key(ctx)
    spaces = await _open_list_spaces(key, ctx.bot.user_id, ctx.prefix)
    if space.id not in {item.get("id") for item in spaces}:
        return Outcome("fail", "开放接口列出的知识库里没有自检建的临时知识空间。", failed_step="知识库列表")
    if not await _open_list_files(key, ctx.bot.user_id, space.id):
        return Outcome("fail", "开放接口列出的文件里没有临时知识空间里上传的文档。", failed_step="文件列表")
    return None


@check("OPN-020", "smoke", needs=("OPN-016",), timeout=90)
async def open_daily_chat(ctx):
    key = _state(ctx).get("key")
    if not key:
        return Outcome("fail", NO_KEY)
    frames = await _open_daily_chat(key, f"{ctx.prefix} 请只回复两个字: 收到")
    if not frames:
        return Outcome("fail", "开放接口对话找不到可用的模型: 工作台没有可用的默认对话模型。")
    final = next((f["data"] for f in frames if isinstance(f["data"], dict) and f["data"].get("final")), None)
    chat_id = ((final or {}).get("conversation") or {}).get("conversationId")
    if chat_id:
        _STATE[ctx.run_id]["chat_id"] = chat_id
        ctx.register_cleanup("chat_session", chat_id, _session_dropper(chat_id))
    errors = [f for f in frames if f["event"] and f["event"] != "message"]
    if errors or not (final or {}).get("responseMessage"):
        return Outcome(
            "fail",
            "用开放接口发起日常对话，没有收到回答。",  # noqa: RUF001
        )
    return None


@check("OPN-014", "smoke", needs=("OPN-020",))
async def session_audit(ctx):
    from bisheng.api.services.audit_log import AuditLogService
    from bisheng.selfcheck.domain.models.run import SelfcheckRunDao

    chat_id = _state(ctx).get("chat_id")
    if not chat_id:
        return Outcome("fail", "「开放接口能进行日常对话」一项没有留下会话，这一项没法查询应用使用日志。")  # noqa: RUF001
    admin = await _common.admin(ctx)
    start = (await SelfcheckRunDao.aget(ctx.run_id)).create_time
    rows, _total = await AuditLogService.get_session_list(
        admin, [], [], [], start, None, None, None, 1, 100, usage_type="daily"
    )
    if chat_id not in {row.chat_id for row in rows}:
        return Outcome(
            "fail",
            "刚用开放接口产生的对话，没有出现在应用使用日志里。",  # noqa: RUF001
            failed_step="列表",
        )
    await AuditLogService.get_session_messages(admin, [], [], [], start, None, None, None, usage_type="daily")
    return None


@check("OPN-021", "smoke", needs=("OPN-016", "APP-015", "APP-016"), timeout=90)
async def open_workflow_invoke(ctx):
    if not _state(ctx).get("key"):
        return Outcome("fail", NO_KEY)
    if not await _common.queue_consumers("workflow_celery"):
        return Outcome(
            "fail",
            "没有后台进程处理「工作流」，开放接口调用工作流不会返回结果。",  # noqa: RUF001
        )
    flow = await _find_workflow(ctx)
    if flow is None:
        return Outcome(
            "fail",
            "「工作流能创建、保存版本并上线」一项没有留下上线的临时工作流，这一项没法验证开放接口调用工作流。",  # noqa: RUF001
        )
    result = await _open_invoke_workflow(await _delegate_key(ctx), ctx.bot.user_id, flow.id)
    if result["session_id"]:
        ctx.register_cleanup("chat_session", result["session_id"], _session_dropper(result["session_id"]))
    if not result["session_id"] or not result["events"] or any(e.get("event") == "error" for e in result["events"]):
        return Outcome(
            "fail",
            "用开放接口调用自检建的临时工作流，没有正常返回结果。",  # noqa: RUF001
        )
    return None


@check("OPN-022", "smoke", needs=("OPN-016", "APP-013"), timeout=90)
async def open_assistant(ctx):
    if not _state(ctx).get("key"):
        return Outcome("fail", NO_KEY)
    found = await _find_assistant(ctx)
    if found is None:
        return Outcome("fail", "「助手能创建、上线并对话」一项没有留下上线的临时助手，这一项没法验证开放接口调用助手。")  # noqa: RUF001
    key = await _delegate_key(ctx)
    assistant_id = str(found.id).replace("-", "")
    if assistant_id not in await _open_list_assistants(key, ctx.bot.user_id, ctx.prefix):
        return Outcome("fail", "开放接口列出的助手里没有自检建的临时助手。", failed_step="助手列表")
    if not await _open_assistant_chat(key, ctx.bot.user_id, assistant_id, "你好"):
        return Outcome("fail", "用开放接口和临时助手对话，没有收到回答。", failed_step="助手对话")  # noqa: RUF001
    return None


@check("OPN-024", "smoke", needs=("OPN-016",))
async def open_mcp(ctx):
    key = _state(ctx).get("key")
    if not key:
        return Outcome("fail", NO_KEY)
    init = await _mcp(key, "initialize", MCP_INIT)
    if not init.get("serverInfo"):
        return Outcome("fail", "连接平台的 MCP 接入地址时，平台没有返回服务信息。", failed_step="建立连接")  # noqa: RUF001
    names = {tool.get("name") for tool in (await _mcp(key, "tools/list", {})).get("tools") or []}
    missing = [name for name in MCP_TOOLS if name not in names]
    if missing:
        return Outcome(
            "fail", f"平台的 MCP 接入地址提供的工具里缺少: {'、'.join(missing)}。", failed_step="读取工具列表"
        )
    gap = _mcp_transport_gap()
    return Outcome("fail", gap, failed_step="外部访问") if gap else None


@check("OPN-025", "smoke", needs=("OPN-018", "OPN-024"), timeout=60)
async def open_mcp_retrieve(ctx):
    if not _state(ctx).get("key"):
        return Outcome("fail", NO_KEY)
    space, failed = await _space_or_fail(ctx)
    if failed:
        return failed
    result = await _mcp(
        await _delegate_key(ctx),
        "tools/call",
        {"name": "bisheng_knowledge_retrieve", "arguments": {"query": "selfcheck", "knowledge_base_ids": [space.id]}},
        on_behalf_of=ctx.bot.user_id,
    )
    if result.get("isError") or not result.get("content"):
        return Outcome("fail", "通过 MCP 检索临时知识空间，平台返回了错误或没有返回内容。")  # noqa: RUF001
    return None


@check("OPN-023", "smoke", level="可选", group="integration")
async def personal_token(ctx):
    from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
    from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

    bot = ctx.bot
    setting = await TenantSettingService.get_response(bot.tenant_id)
    if not setting.effective_enabled:
        return Outcome(
            "disabled",
            "自检账号所在租户不能用个人令牌: config.yaml 里的 open_api.pat_enabled "
            "或「AI 助手接入」页签里的租户开关没有打开。",
        )

    async def revoke() -> None:
        await PersonalTokenService.revoke_self(tenant_id=bot.tenant_id, user_id=bot.user_id, operator=bot)

    issued = await PersonalTokenService.issue(tenant_id=bot.tenant_id, user_id=bot.user_id, operator=bot)
    ctx.register_cleanup("personal_token", f"{ctx.prefix}_pat", revoke)
    principal = await _validate(issued.plaintext)
    if principal.effective_user_id != bot.user_id:
        return Outcome("fail", "用个人令牌调用时，平台认出的身份不是令牌的持有人。", failed_step="鉴权")  # noqa: RUF001
    if await PersonalTokenService.revoke_self(tenant_id=bot.tenant_id, user_id=bot.user_id, operator=bot) < 1:
        return Outcome("fail", "个人令牌吊销后，仍能调用开放接口。", failed_step="吊销")  # noqa: RUF001
    return None


@check("OPN-026", "smoke", level="可选", group="integration", needs=("OPN-016",), timeout=60)
async def model_gateway(ctx):
    from bisheng.open_api.api.endpoints import model_gateway as endpoints
    from bisheng.open_api.domain.schemas.model_gateway import ChatCompletionRequest
    from bisheng.open_api.domain.services.model_gateway_service import ModelGatewayService

    if not _settings().open_platform.enabled:
        return Outcome("disabled", "OpenAI 兼容的模型接口没有启用（config.yaml 里的 open_platform.enabled 为 false）。")  # noqa: RUF001
    key = _state(ctx).get("key")
    if not key:
        return Outcome("fail", NO_KEY)
    async with _access(key, endpoints.chat_completions) as principal:
        models = (await ModelGatewayService.list_models(principal, None)).data
        if not models:
            return Outcome(
                "fail",
                "OpenAI 兼容的模型接口列不出可调用的模型。",
                failed_step="模型列表",
            )
        reply = await ModelGatewayService.complete(
            principal,
            None,
            ChatCompletionRequest(model=models[0].id, messages=[{"role": "user", "content": "hi"}], stream=False),
        )
    if not reply.choices or not reply.choices[0].message.content:
        return Outcome("fail", "通过 OpenAI 兼容的模型接口对话，模型没有返回内容。", failed_step="对话")  # noqa: RUF001
    return None
