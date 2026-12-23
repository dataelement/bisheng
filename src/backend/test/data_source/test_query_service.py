import pytest

from bisheng.data_source.domain.models.data_source import DataSource, DataSourceRule, DataSourceTable
from bisheng.data_source.domain.services.data_query_service import DataQueryError, DataQueryService, QueryScope
from bisheng.data_source.domain.services.identity import PersonFacts, QueryCaller
from bisheng.data_source.infrastructure.connectors import ConnectorError, QueryResult

SQL = "select id from orders"


class Fake:
    """Both ports. ``ran`` holds the SQL that reached the database."""

    def __init__(self):
        self.source = DataSource(
            id="d", name="s", db_type="mysql", host="h", port=1, database_name="app", schema_name="app",
            username="u", password_encrypted="x", user_id=1,
        )  # fmt: skip
        columns = [{"name": "id", "kind": "number"}, {"name": "cost", "kind": "number"}]
        self.tables = [
            DataSourceTable(id=f"t-{name}", data_source_id="d", name=name, is_open=1, columns=columns)
            for name in ("orders", "salary")
        ]
        self.rules = [self.rule("r1", "t-orders", {"type": "user", "id": 7})]
        self.allowed = {7, 42}
        self.logs, self.ran, self.error = [], [], None

    @staticmethod
    def rule(ident, table_id, subject):
        body = {"subjects": [subject], "columns": {"id": "visible"}}
        return DataSourceRule(id=ident, data_source_id="d", table_id=table_id, body=body)

    async def get_source(self, ident):
        return self.source if ident == "d" else None

    async def list_tables(self, _):
        return self.tables

    async def list_rules(self, _):
        return self.rules

    async def add_log(self, log):
        self.logs.append(log)

    async def can_use(self, user_id, source, identity):
        return user_id in self.allowed

    async def load_person(self, user_id):
        return PersonFacts(user_id=user_id)

    def run(self, source, sql):
        if self.error:
            raise self.error
        self.ran.append(sql)
        return QueryResult(["id"], [(1,)], False)


@pytest.fixture
def fake():
    return Fake()


def scope(user_id=7, **extra):
    return QueryScope("d", QueryCaller("user", user_id=user_id), **extra)


async def refused(fake, query_scope, sql=SQL):
    with pytest.raises(DataQueryError) as error:
        await DataQueryService(fake, fake).execute(query_scope, sql)
    assert fake.ran == [] and len(fake.logs) == 1 and fake.logs[0].status != "success"
    assert fake.logs[0].sql_text == sql
    return error.value


async def test_success_runs_only_secured_sql_and_logs_the_original(fake):
    result = await DataQueryService(fake, fake).execute(scope(), SQL)
    assert result.rows == [(1,)]
    assert "FROM `app`.`orders`" in fake.ran[0]
    (log,) = fake.logs
    assert (log.status, log.sql_text, log.rule_ids, log.row_count) == ("success", SQL, ["r1"], 1)
    assert (log.asker_id, log.effective_user_id) == (7, 7)


async def test_disabled_missing_and_unauthorized(fake):
    assert (await refused(fake, QueryScope("other", QueryCaller("user", user_id=7)))).reason == "not_found"
    fake.logs.clear()
    fake.allowed.clear()
    assert (await refused(fake, scope())).reason == "no_permission"
    fake.logs.clear()
    fake.source.enabled = 0
    assert (await refused(fake, scope())).reason == "disabled"


async def test_guest_needs_a_creator_application(fake):
    guest = QueryCaller("guest")
    assert (await refused(fake, QueryScope("d", guest))).reason == "login_required"
    fake.rules = [fake.rule("r", "t-orders", {"type": "user", "id": 42})]
    fake.logs.clear()
    await DataQueryService(fake, fake).execute(QueryScope("d", guest, "creator", 42), SQL)
    assert (fake.logs[0].asker_type, fake.logs[0].asker_id, fake.logs[0].effective_user_id) == ("guest", None, 42)


async def test_creator_who_lost_the_grant_stops_everyone(fake):
    fake.allowed = {7}
    assert (await refused(fake, scope(identity="creator", creator_id=42))).reason == "creator_unavailable"


async def test_administrator_without_a_rule_sees_nothing(fake):
    fake.allowed.add(1)
    assert (await refused(fake, scope(user_id=1))).reason == "no_tables"


async def test_application_tables_only_narrow(fake):
    assert (await refused(fake, scope(table_ids=("t-salary",)))).reason == "no_tables"


async def test_hidden_table_and_column_reasons_do_not_leak(fake):
    error = await refused(fake, scope(), "select * from salary")
    assert error.reason == "sql_rejected" and "orders" not in error.message
    fake.logs.clear()
    assert (await refused(fake, scope(), "select cost from orders")).reason == "sql_rejected"


async def test_revoked_grant_and_changed_rule_count_from_the_next_query(fake):
    service = DataQueryService(fake, fake)
    await service.execute(scope(), SQL)
    fake.rules = []
    with pytest.raises(DataQueryError):
        await service.execute(scope(), SQL)
    assert len(fake.ran) == 1


async def test_database_error_is_reduced_to_a_category(fake):
    fake.error = ConnectorError("timeout")
    error = await refused(fake, scope())
    assert error.message == "查询超时。请缩小范围或简化查询。"
    assert (fake.logs[0].status, fake.logs[0].reason) == ("failed", "timeout")


async def test_no_data_without_a_record(fake):
    async def broken(_):
        raise RuntimeError("log store down")

    fake.add_log = broken
    with pytest.raises(RuntimeError):
        await DataQueryService(fake, fake).execute(scope(), SQL)
