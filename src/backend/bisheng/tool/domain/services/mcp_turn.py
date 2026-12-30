"""Server-bound actor for interactive calls. Never trust an actor supplied by a model."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from uuid import uuid4

from langgraph.errors import GraphBubbleUp

from bisheng.core.config.secret_crypto import decrypt_token, encrypt_token
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.user.domain.schemas.credential_reference import valid_browser_reference_shape


@dataclass(frozen=True, repr=False)
class McpTurn:
    reference: dict
    chat_id: str
    run_id: str
    debug: bool = False
    workflow: str = ""
    worker_key: str = ""


current_turn: ContextVar[McpTurn | None] = ContextVar("mcp_turn", default=None)


class McpPause(GraphBubbleUp):
    """Bubble through an assistant ToolNode to its enclosing workflow."""


def workflow_node_turn(execution_id):
    turn = current_turn.get()
    return turn_scope(replace(turn, run_id=f"{turn.run_id}:{execution_id}") if turn and turn.workflow else turn)


def browser_reference(user):
    ref = getattr(user, "_runtime_credential_reference", None)
    if (
        valid_browser_reference_shape(ref)
        and ref["kind"] == "platform_session"
        and ref["tenant_id"] == get_current_tenant_id()
        and ref["user_id"] == user.user_id
    ):
        return dict(ref)
    return None


@contextmanager
def turn_scope(turn):
    token = current_turn.set(turn)
    try:
        yield
    finally:
        current_turn.reset(token)


def interactive_turn(user, chat_id, run_id=None, *, debug=False):
    ref = browser_reference(user)
    return turn_scope(McpTurn(ref, chat_id, run_id or uuid4().hex, debug) if ref and chat_id else None)


def planned_turn_key(tenant_id, chat_id, run_id):
    return f"mcp:actor:{tenant_id}:{chat_id}:{run_id}"


async def remember_planned_turn(redis, user, chat_id, run_id):
    from bisheng.common.services.config_service import settings

    ref = browser_reference(user)
    if ref and settings.mcp_oauth:
        key = planned_turn_key(get_current_tenant_id(), chat_id, run_id)
        await redis.set(key, encrypt_token(json.dumps([key, ref])), ex=4 * 3600, nx=True)


async def planned_turn(run):
    from bisheng.common.services.config_service import settings

    if settings.mcp_oauth:
        key = planned_turn_key(get_current_tenant_id(), run.conversation_id, run.run_id)
        raw = await run.redis.get(key)
        if raw:
            bound, ref = json.loads(decrypt_token(raw))
            if bound == key and valid_browser_reference_shape(ref):
                return McpTurn(ref, run.conversation_id, run.run_id)
    return None
