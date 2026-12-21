import pytest

from bisheng.common.errcode.channel import BishengInformationNotConfiguredError
from bisheng.core.config.settings import IntelligenceCenterConf
from bisheng.core.external.bisheng_information_client.client import BishengInformationClient


@pytest.mark.parametrize(
    "conf",
    [
        IntelligenceCenterConf(base_url="http://info", api_key=""),
        IntelligenceCenterConf(base_url="", api_key="k"),
    ],
)
def test_missing_key_raises_not_configured_before_any_request(conf):
    client = BishengInformationClient(http_client=None, get_conf=lambda: conf)
    with pytest.raises(BishengInformationNotConfiguredError) as exc:
        client._build_request_options()
    assert exc.value.code == 19009


GUIDE = "https://guide.example/setup"


class _User:
    def __init__(self, admin: bool):
        self._admin = admin

    def is_admin(self):
        return self._admin


async def _raise_through_guide(monkeypatch, *, admin: bool, guide: str):
    from bisheng.channel.api.endpoints import channel_manager

    async def _conf(_self):
        return IntelligenceCenterConf(setup_guide_url=guide)

    # ConfigService is a pydantic model, so the method is patched on the class.
    monkeypatch.setattr(type(channel_manager.bisheng_settings), "aget_intelligence_center_conf", _conf)
    with pytest.raises(BishengInformationNotConfiguredError) as exc:
        async with channel_manager._setup_guide_for_admin(_User(admin)):
            raise BishengInformationNotConfiguredError()
    return exc.value


async def test_admin_gets_setup_guide_url(monkeypatch):
    err = await _raise_through_guide(monkeypatch, admin=True, guide=GUIDE)
    assert err.code == 19009
    assert err.kwargs == {"setup_guide_url": GUIDE}


@pytest.mark.parametrize(("admin", "guide"), [(False, GUIDE), (True, "")])
async def test_member_or_cleared_guide_keeps_plain_notice(monkeypatch, admin, guide):
    err = await _raise_through_guide(monkeypatch, admin=admin, guide=guide)
    assert err.code == 19009
    assert err.kwargs == {}
