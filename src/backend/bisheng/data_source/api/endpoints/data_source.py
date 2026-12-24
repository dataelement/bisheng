"""Data source management (F017). Every rule about who may do what is in the service."""

from fastapi import APIRouter, Depends, Query

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.data_source.domain.schemas.data_source import (
    ConnectionTest,
    DataSourceForm,
    LogFilter,
    OpenTablesForm,
    PreviewForm,
    RulesForm,
    StatusForm,
    TableForm,
)
from bisheng.data_source.domain.services.data_source_service import AVAILABLE_TYPES, DataSourceService

router = APIRouter(prefix="/data-sources", tags=["DataSource"])


async def service(user: UserPayload = Depends(UserPayload.get_login_user)) -> DataSourceService:
    return DataSourceService(user)


async def _creator(user: UserPayload = Depends(UserPayload.get_login_user)) -> DataSourceService:
    if not user.is_admin():
        await UserPayload.assert_effective_web_menu_contains(user.user_id, "create_data_source")
    return DataSourceService(user)


@router.get("")
async def list_sources(svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_sources())


@router.post("")
async def create_source(form: DataSourceForm, svc: DataSourceService = Depends(_creator)) -> UnifiedResponseModel:
    return resp_200(await svc.create(form))


@router.get("/types")
async def list_types(_: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(list(AVAILABLE_TYPES))


@router.get("/selectable")
async def list_selectable(svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_selectable())


@router.post("/test")
async def test_connection(
    form: ConnectionTest, user: UserPayload = Depends(UserPayload.get_login_user)
) -> UnifiedResponseModel:
    # A saved source is checked for manage access by the service, a new one needs the creation permission.
    svc = DataSourceService(user) if form.data_source_id else await _creator(user)
    if form.data_source_id:
        await svc.require_manage(form.data_source_id)
    return resp_200(await svc.test_connection(form))


@router.get("/{data_source_id}")
async def get_source(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.detail(data_source_id))


@router.put("/{data_source_id}")
async def update_source(
    data_source_id: str, form: DataSourceForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.update(data_source_id, form))


@router.delete("/{data_source_id}")
async def delete_source(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    await svc.delete(data_source_id)
    return resp_200()


@router.put("/{data_source_id}/status")
async def set_status(
    data_source_id: str, form: StatusForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    await svc.set_enabled(data_source_id, form.enabled)
    return resp_200()


@router.get("/{data_source_id}/my-tables")
async def list_my_tables(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_my_tables(data_source_id))


@router.post("/{data_source_id}/sync")
async def sync_tables(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.sync(data_source_id))


@router.get("/{data_source_id}/tables")
async def list_tables(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_tables(data_source_id))


@router.put("/{data_source_id}/open-tables")
async def open_tables(
    data_source_id: str, form: OpenTablesForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.open_tables(data_source_id, form.table_ids))


@router.put("/{data_source_id}/tables/{table_id}")
async def update_table(
    data_source_id: str, table_id: str, form: TableForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.update_table(data_source_id, table_id, form))


@router.get("/{data_source_id}/tables/{table_id}/rules")
async def list_rules(
    data_source_id: str, table_id: str, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.list_rules(data_source_id, table_id))


@router.put("/{data_source_id}/tables/{table_id}/rules")
async def save_rules(
    data_source_id: str, table_id: str, form: RulesForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.save_rules(data_source_id, table_id, form))


@router.post("/{data_source_id}/preview")
async def preview(
    data_source_id: str, form: PreviewForm, svc: DataSourceService = Depends(service)
) -> UnifiedResponseModel:
    return resp_200(await svc.preview(data_source_id, form))


@router.get("/{data_source_id}/usages")
async def list_usages(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_usages(data_source_id))


@router.get("/{data_source_id}/query-logs/askers")
async def list_askers(data_source_id: str, svc: DataSourceService = Depends(service)) -> UnifiedResponseModel:
    return resp_200(await svc.list_askers(data_source_id))


@router.get("/{data_source_id}/query-logs")
async def page_logs(
    data_source_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    wanted: LogFilter = Depends(),
    svc: DataSourceService = Depends(service),
) -> UnifiedResponseModel:
    return resp_200(await svc.page_logs(data_source_id, page, page_size, wanted))
