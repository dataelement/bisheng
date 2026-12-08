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
