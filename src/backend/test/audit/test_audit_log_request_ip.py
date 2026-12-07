from bisheng.core.logger import client_ip_var
from bisheng.database.models.audit_log import AuditLog, _fill_request_ip


def test_audit_row_without_ip_takes_the_request_ip():
    token = client_ip_var.set("192.168.1.20")
    try:
        row = AuditLog(operator_id=1, ip_address="")
        _fill_request_ip(None, None, row)
        assert row.ip_address == "192.168.1.20"

        explicit = AuditLog(operator_id=1, ip_address="10.0.0.1")
        _fill_request_ip(None, None, explicit)
        assert explicit.ip_address == "10.0.0.1"
    finally:
        client_ip_var.reset(token)


def test_audit_row_outside_a_request_is_left_alone():
    row = AuditLog(operator_id=0, ip_address=None)
    _fill_request_ip(None, None, row)
    assert row.ip_address is None
