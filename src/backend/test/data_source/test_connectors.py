import pytest

from bisheng.data_source.infrastructure.connectors import ConnectorError, check_address


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "169.254.169.254", "0.0.0.0", "::1", "::ffff:127.0.0.1"])
def test_own_machine_and_metadata_addresses_are_refused(host):
    with pytest.raises(ConnectorError) as error:
        check_address(host, 3306)
    assert error.value.reason == "address_not_allowed"


def test_platform_middleware_is_refused_but_the_same_host_with_another_port_is_not():
    blocked = [("10.0.0.5", 3306)]
    assert check_address("10.0.0.5", 3307, blocked) == "10.0.0.5"
    with pytest.raises(ConnectorError):
        check_address("10.0.0.5", 3306, blocked)
