"""Download conversation attachments under the instance import policy."""

from urllib.parse import urlparse

from bisheng.common.services.config_service import ConfigService
from bisheng.core.cache import utils
from bisheng.core.external.safe_download import ImportDestinationDenied, IntranetImportDisabled


async def download_chat_attachment(path: str) -> tuple[str, str]:
    # Relative storage references keep the existing signature checks and need no settings lookup.
    if not urlparse(path).netloc:
        return await utils.async_file_download(path)
    try:
        return await utils.async_file_download(path, allow_intranet=await ConfigService.allow_intranet_import())
    except IntranetImportDisabled:
        raise IntranetImportDisabled("当前系统未开启内网地址访问。请联系管理员。") from None
    except ImportDestinationDenied:
        raise ImportDestinationDenied("不允许访问该目标地址。") from None
