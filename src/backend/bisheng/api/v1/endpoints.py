import copy
import time

import yaml
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Request, UploadFile
from loguru import logger

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1.schemas import UploadFileResponse, resp_200
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.server import (
    SystemConfigEmptyError,
    SystemConfigInvalidError,
    UploadFileEmptyError,
    UploadFileExtError,
)
from bisheng.common.models.config import Config, ConfigDao, ConfigKeyEnum
from bisheng.common.services.config_service import settings as bisheng_settings
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.cache.utils import save_uploaded_file, upload_file_to_minio
from bisheng.database.models.audit_log import EventType, ObjectType
from bisheng.utils import generate_uuid, get_request_ip

# build router
router = APIRouter(tags=["Base"])

if bisheng_settings.debug:
    import os
    import threading
    import tracemalloc

    @router.get("/tracemalloc")
    def tracemalloc_point():
        snapshot = tracemalloc.take_snapshot()
        process_id = os.getpid()
        thread_id = threading.get_ident()
        snapshot.dump(f"/app/data/snapshot_{process_id}_{thread_id}_{time.time()}.prof")

        return resp_200()


# Static list of file extensions the platform advertises as uploadable (returned
# by GET /env, consumed by frontend accept lists). OFD is supported by default
# (F032): converted to PDF at parse time, no config gate.
UNS_SUPPORT_FORMATS = [
    "doc",
    "docx",
    "ppt",
    "pptx",
    "xls",
    "xlsx",
    "txt",
    "md",
    "html",
    "pdf",
    "csv",
    "wps",
    "dps",
    "et",
    "ofd",
]


@router.get("/env")
def get_env():
    from bisheng import __version__

    """Get environment variable parameters"""
    uns_support = list(UNS_SUPPORT_FORMATS)

    # Image parsing depends on whichever loader_provider is selected (etl4lm /
    # mineru / paddle_ocr) actually having a url configured — see
    # `KnowledgeConf.image_parser_enabled`.
    knowledge_conf = bisheng_settings.get_knowledge()
    image_parser_enabled = knowledge_conf.image_parser_enabled
    if image_parser_enabled:
        uns_support.extend(["png", "jpg", "jpeg", "bmp"])

    env = {}
    if isinstance(bisheng_settings.environment, str):
        env["env"] = bisheng_settings.environment
    else:
        env = copy.deepcopy(bisheng_settings.environment)

    env["uns_support"] = uns_support
    if bisheng_settings.get_from_db("office_url"):
        env["office_url"] = bisheng_settings.get_from_db("office_url")
    # add tips from settings
    env["dialog_tips"] = bisheng_settings.get_from_db("dialog_tips")
    # add env dict from settings
    env.update(bisheng_settings.get_from_db("env") or {})
    env["pro"] = bisheng_settings.get_system_login_method().bisheng_pro
    env["dashboard_pro"] = bisheng_settings.get_system_login_method().dashboard_pro
    env["version"] = __version__
    env["enable_etl4lm"] = image_parser_enabled
    env["multi_tenant_enabled"] = bisheng_settings.multi_tenant.enabled
    # Open platform switch → platform appConfig.openPlatformEnabled (gates the
    # local-dev-toolkit scopes and the connect-info panel only).
    env["open_platform_enabled"] = bisheng_settings.open_platform.enabled
    # F054: app-factory runtime layer switch → platform appConfig.appRuntimeEnabled
    # / client BishengConfig.app_runtime_enabled. Anonymous read on purpose: the
    # /apps/* entry has to answer "this environment has no app factory" before
    # anyone is logged in (AC-30 / AC-62).
    env["app_runtime_enabled"] = bisheng_settings.app_runtime.enabled
    # Open API (beta2): personal-token feature switch + management-UI tab gate.
    # Four sibling switches on purpose — each gates a different surface.
    env["personal_token_enabled"] = bool(bisheng_settings.open_api.pat_enabled)
    env["open_api_management_enabled"] = bool(bisheng_settings.open_api.management_ui_enabled)
    # Deep-research invite-code switch (DB config) → platform hides the invite-code tab when off.
    env["linsight_invitation_code"] = bool(bisheng_settings.get_from_db("linsight_invitation_code"))
    try:
        workflow_conf = bisheng_settings.get_workflow_conf()
        workflow_auto_rerun_on_open = workflow_conf.auto_rerun_on_open
        # Lets the builder mark a Code node as disabled up front, instead of the
        # author finding out when the workflow fails at run time.
        workflow_code_node_enabled = workflow_conf.code_node_enabled
    except Exception as exc:
        logger.warning(f"Failed to load workflow config, using disabled: {exc}")
        workflow_auto_rerun_on_open = False
        workflow_code_node_enabled = False
    env["workflow"] = {
        "auto_rerun_on_open": workflow_auto_rerun_on_open,
        "code_node_enabled": workflow_code_node_enabled,
    }

    # Expose knowledge-space version management flag so the client can toggle UI affordances.
    vm = getattr(bisheng_settings.get_knowledge(), "version_management", None)
    env["knowledges"] = {
        "version_management": {
            "enabled": bool(vm.enabled) if vm else False,
            "simhash_similarity_threshold": (vm.simhash_similarity_threshold if vm else 0.85),
        }
    }

    return resp_200(env)


@router.get("/all")
def get_all_langchain_types_legacy():
    """兼容旧版平台:启动时请求 GET /api/v1/all(LangChain 节点类型注册表)。

    v2.5+ 后端不再在单体中动态构建该字典;返回空对象以避免 SPA 404。
    若画布/组件列表异常,请使用与当前后端版本一致的前端构建,或在此补全数据。
    """
    return resp_200({})


@router.get("/settings")
def get_config(admin_user: UserPayload = Depends(UserPayload.get_admin_user)):
    db_config = ConfigDao.get_config(ConfigKeyEnum.INIT_DB)
    config_str = db_config.value if db_config else ""
    return resp_200(config_str)


@router.post("/settings/save")
def save_config(data: dict, admin_user: UserPayload = Depends(UserPayload.get_admin_user)):
    if not data.get("data", "").strip():
        raise SystemConfigEmptyError()
    try:
        # Check for complianceyamlFormat
        config = yaml.safe_load(data.get("data"))

        # Judging linsight_invitation_code Right?boolean
        if isinstance(config, dict) and "linsight_invitation_code" in config.keys():
            if config["linsight_invitation_code"] is not None and bool(config["linsight_invitation_code"]) not in [
                True,
                False,
            ]:
                raise ValueError("linsight_invitation_code must be a boolean value")

        if isinstance(config, dict) and not isinstance(config.get("allow_intranet_import", False), bool):
            raise ValueError("allow_intranet_import must be a boolean")

        # Memory parameters are only cast at runtime; reject values that would break it.
        if isinstance(config, dict) and "memory" in config:
            from bisheng.memory.domain.config import MemoryRuntimeConfig

            if not isinstance(config["memory"], (dict, type(None))) or MemoryRuntimeConfig.parse(config["memory"])[1]:
                raise ValueError("memory config has invalid values")

        db_config = ConfigDao.get_config(ConfigKeyEnum.INIT_DB)
        old_value = db_config.value
        db_config.value = data.get("data")
        ConfigDao.insert_config(db_config)
        get_redis_client_sync().delete("config:initdb_config")
    except Exception:
        raise SystemConfigInvalidError()

    # Key names only: config values may hold secrets.
    try:
        old_conf = yaml.safe_load(old_value or "")
    except yaml.YAMLError:
        logger.warning("previous system config is not valid yaml; audit lists every submitted key")
        old_conf = None
    new_conf = config if isinstance(config, dict) else {}
    old_conf = old_conf if isinstance(old_conf, dict) else {}
    changed = sorted(k for k in new_conf.keys() | old_conf.keys() if new_conf.get(k) != old_conf.get(k))
    AuditLogService.record(
        operator_id=admin_user.user_id,
        operator_name=admin_user.user_name,
        system_id="system",
        event_type=EventType.UPDATE_SYSTEM_SETTINGS.value,
        object_type=ObjectType.NONE.value,
        note=f"来源=系统管理；项={','.join(map(str, changed)) or '无'}；结果=成功",
    )
    return resp_200()


@router.get("/web/config")
async def get_web_config():
    """Get some configuration items required by the front-end, the content is determined by the front-end"""
    web_conf = ConfigDao.get_config(ConfigKeyEnum.WEB_CONFIG)
    if not web_conf:
        return resp_200(data="")
    return resp_200(data={"value": web_conf.value})


@router.post("/web/config")
async def update_web_config(
    request: Request, admin_user: UserPayload = Depends(UserPayload.get_admin_user), value: str = Body(embed=True)
):
    """Update some configuration items required by the front-end, the content is determined by the front-end"""
    logger.info(f"update_web_config user_name={admin_user.user_name}, ip={get_request_ip(request)}")
    web_conf = ConfigDao.get_config(ConfigKeyEnum.WEB_CONFIG)
    if not web_conf:
        web_conf = Config(key=ConfigKeyEnum.WEB_CONFIG.value, value=value)
    else:
        web_conf.value = value
    ConfigDao.insert_config(web_conf)
    AuditLogService.record(
        operator_id=admin_user.user_id,
        operator_name=admin_user.user_name,
        system_id="system",
        event_type=EventType.UPDATE_WEB_CONFIG.value,
        object_type=ObjectType.NONE.value,
        note="来源=系统管理；项=前端全局配置；结果=成功",
    )
    return resp_200(data={"value": web_conf.value})


async def _upload_file(
    file: UploadFile, object_name_prefix: str, file_supports: list[str] | None = None, bucket_name: str | None = None
) -> UploadFileResponse:
    if file.size == 0:
        raise UploadFileEmptyError()
    file_ext = file.filename.split(".")[-1].lower()
    if file_supports and file_ext not in file_supports:
        raise UploadFileExtError()
    object_name = f"{object_name_prefix}/{generate_uuid()}.png"
    file_path = await upload_file_to_minio(file, object_name=object_name, bucket_name=bucket_name)
    if not isinstance(file_path, str):
        file_path = str(file_path)

    return UploadFileResponse(
        file_path=file_path,  # minioAccessible links
        relative_path=object_name,  # miniohitting the nail on the headobject_name
    )


@router.post("/upload/icon")
async def upload_icon(
    request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), file: UploadFile = None
):
    try:
        bucket = bisheng_settings.object_storage.minio.public_bucket
        resp = await _upload_file(
            file, object_name_prefix="icon", file_supports=["jpeg", "jpg", "png"], bucket_name=bucket
        )
        return resp_200(data=resp)
    except Exception as e:
        raise e
    finally:
        await file.close()


@router.post("/upload/workflow/{workflow_id}")
async def upload_icon_workflow(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file: UploadFile = None,
    workflow_id: str = Path(..., description="workflow id"),
):
    try:
        bucket = bisheng_settings.object_storage.minio.public_bucket
        resp = await _upload_file(file, object_name_prefix=f"workflow/{workflow_id}", bucket_name=bucket)
        return resp_200(data=resp)
    except Exception as e:
        raise e
    finally:
        await file.close()


@router.post("/upload/{flow_id}")
async def create_upload_file(
    file: UploadFile, flow_id: str, login_user: UserPayload = Depends(UserPayload.get_login_user)
):
    from pathlib import PurePath

    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService
    from bisheng.knowledge.domain.upload_file_size import validate_knowledge_upload_file_size
    from bisheng.permission.application.business_authorization import check_business_action, require_business_action

    try:
        if not flow_id or len(flow_id) > 128 or any(not (c.isascii() and (c.isalnum() or c in "-_")) for c in flow_id):
            raise HTTPException(status_code=422, detail="Invalid flow ID")
        # Runtime attachments require use; builder uploads may instead use edit.
        # The business adapter verifies the workflow's tenant and status first.
        if not await check_business_action(login_user, resource_type="workflow", resource_id=flow_id, action="visible"):
            await require_business_action(login_user, resource_type="workflow", resource_id=flow_id, action="edit")
        tenant_id = get_current_tenant_id()
        if type(tenant_id) is not int or tenant_id <= 0:
            raise HTTPException(status_code=403, detail="Invalid upload tenant")
        file_name = PurePath((file.filename or "upload").replace("\\", "/")).name[-80:]
        validate_knowledge_upload_file_size(file_name, file.size)
        suffix = PurePath(file_name).suffix.lower()
        if len(suffix) > 10 or not suffix[1:].isalnum():
            suffix = ""
        object_name = f"uploads/{tenant_id}/{login_user.user_id}/{generate_uuid()}{suffix}"
        file_path = str(await save_uploaded_file(file, folder_name="uploads", file_name=object_name))
        from bisheng.core.storage.minio.minio_manager import get_minio_storage

        minio = await get_minio_storage()
        await PreviewSourceService.bind_owned_object(
            bucket=minio.tmp_bucket, object_name=object_name, login_user=login_user
        )
        upload_ref = await PreviewSourceService.issue(
            user_id=login_user.user_id,
            knowledge_id=0,
            object_name=object_name,
            file_path=file_path,
            file_name=file_name,
        )
        return resp_200(UploadFileResponse(flowId=flow_id, file_path=file_path, preview_upload_ref=upload_ref))
    finally:
        await file.close()


# get endpoint to return version of bisheng
@router.get("/version")
def get_version():
    from bisheng import __version__

    return resp_200({"version": __version__})
