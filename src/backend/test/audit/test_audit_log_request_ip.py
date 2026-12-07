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


def test_operator_name_is_filled_from_the_user_table_on_insert():
    from sqlalchemy import create_engine
    from sqlmodel import Session, SQLModel

    from bisheng.user.domain.models.user import User

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine, tables=[User.__table__, AuditLog.__table__])
    with Session(engine) as session:
        session.add(User(user_id=5, user_name="alice", password="x", delete=0))
        session.commit()
        named = AuditLog(operator_id=5, operator_name="", system_id="system", event_type="grant_resource")
        system = AuditLog(operator_id=0, operator_name="", system_id="system", event_type="user_login")
        kept = AuditLog(operator_id=5, operator_name="explicit", system_id="system", event_type="update_user")
        session.add_all([named, system, kept])
        session.commit()
        assert (named.operator_name, system.operator_name, kept.operator_name) == ("alice", "", "explicit")
