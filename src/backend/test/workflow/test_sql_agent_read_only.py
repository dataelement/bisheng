"""Read-only SQL agent policy and execution through real LangChain database tools."""

import os

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import event, text

from bisheng_langchain.gpts.tools.sql_agent import tool
from bisheng_langchain.gpts.tools.sql_agent.read_only import ReadOnlySQLDatabase, is_read_only_query


@pytest.mark.parametrize("dialect", ["mysql", "postgresql", "opengauss", "oracle", "dm", "db2", "sqlite"])
@pytest.mark.parametrize(
    "query",
    [
        "SELECT POWER(amount, 2), LTRIM(name), RTRIM(name) FROM sales",
        "SELECT * FROM sales WHERE name = 'update; delete' AND cost BETWEEN 10 AND 20;",
        "WITH totals AS (SELECT user_id, SUM(cost) AS amount FROM sales GROUP BY user_id) "
        "SELECT u.name, ROUND(t.amount, 2) FROM users u JOIN totals t ON u.id=t.user_id ORDER BY t.amount DESC",
        "SELECT name FROM users WHERE id IN (SELECT user_id FROM sales) UNION ALL SELECT name FROM guests",
        "SELECT ROW_NUMBER() OVER (PARTITION BY category ORDER BY cost DESC) AS rn, name FROM sales",
        "SELECT CASE WHEN amount > 0 THEN 1 ELSE 0 END AS positive, COUNT(DISTINCT id) FROM sales GROUP BY amount",
    ],
)
def test_read_queries(dialect, query):
    assert is_read_only_query(query, dialect)


@pytest.mark.parametrize(
    "dialect,query",
    [
        ("mysql", "SELECT DATE_FORMAT(created, '%Y-%m'), IFNULL(SUM(total),0) FROM orders GROUP BY 1 LIMIT 10"),
        ("postgresql", "SELECT date_trunc('day', created), count(*) FILTER (WHERE done) FROM orders GROUP BY 1"),
        ("opengauss", "SELECT id::integer, NOW() FROM orders LIMIT 3 OFFSET 2"),
        ("db2", "SELECT VARCHAR_FORMAT(created, 'YYYY-MM') FROM orders FETCH FIRST 10 ROWS ONLY"),
        ("oracle", "SELECT TO_CHAR(created, 'YYYY'), NVL(name, 'N/A') FROM items WHERE ROWNUM <= 10"),
        ("dm", 'SELECT "部门", SUM("金额") FROM "报表"."销售" GROUP BY "部门" ORDER BY 2 DESC LIMIT 5'),
        ("dm", "SELECT NVL(amount, 0), SYSDATE, TRUNC(created) FROM orders WHERE ROWNUM <= 5"),
        ("dm", "SELECT 1 FROM DUAL FETCH FIRST 1 ROWS ONLY"),
        ("dm", "SELECT TOP 10 id, TO_CHAR(created, 'YYYY-MM') FROM orders ORDER BY created DESC"),
        ("dm", "SELECT NVL2(a, 1, 0), TO_NUMBER(b), LPAD(name, 5, '0') FROM items"),
        ("mysql", "SELECT WEEKDAY(created), UNIX_TIMESTAMP(created), YEAR(created) FROM orders"),
        ("postgresql", "SELECT EXTRACT(YEAR FROM created), SUM(amount) OVER (ORDER BY created) FROM sales"),
        ("sqlite", "/* sales */ SELECT 'delete' AS label, SUM(amount) FROM orders; -- done"),
    ],
)
def test_dialect_queries(dialect, query):
    assert is_read_only_query(query, dialect)


@pytest.mark.parametrize("dialect", ["mysql", "postgresql", "opengauss", "oracle", "dm", "db2", "sqlite"])
@pytest.mark.parametrize(
    "query",
    [
        "",
        "SELECT (",
        "SELECT",
        "DELETE FROM items",
        "INSERT INTO items VALUES (1)",
        "UPDATE items SET amount=0",
        "DROP TABLE items",
        "CREATE TABLE other (id INT)",
        "CALL adjust_balance()",
        "SELECT 1; DELETE FROM items",
        "SELECT 1; SELECT 2",
        "WITH changed AS (DELETE FROM items RETURNING id) SELECT id FROM changed",
        "SELECT id INTO other FROM items",
        "SELECT * FROM items FOR UPDATE",
        "SELECT custom_action(id) FROM items",
        "SELECT data.adjust_balance(id) FROM items",
        "SELECT name FROM items WHERE EXISTS (SELECT custom_action(id) FROM other)",
        "SELECT seq.NEXTVAL FROM dual",
        "SELECT nextval('seq')",
        "SELECT 1 /*! SQL */",
        "SELECT 1 /*M! SQL */",
    ],
)
def test_rejects_unsupported_statements(dialect, query):
    assert not is_read_only_query(query, dialect)


def test_unknown_engine_and_non_text_rejected():
    assert not is_read_only_query("SELECT 1", "unsupported")
    assert not is_read_only_query(text("SELECT 1"), "sqlite")


async def test_workflow_tools_only_send_validated_sql_to_database(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    db = ReadOnlySQLDatabase.from_uri(url)
    with db._engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE sales (id INTEGER PRIMARY KEY, amount INT)")
        connection.exec_driver_sql("INSERT INTO sales VALUES (1, 42)")
    db._engine.dispose()
    tools = {}

    def capture_tools(llm, registered, **kwargs):
        tools.update({item.name: item for item in registered})
        return object()

    monkeypatch.setattr(tool, "create_react_agent", capture_tools)
    wrapper = tool.SqlAgentAPIWrapper(llm=GenericFakeChatModel(messages=iter(())), sql_address=url)
    try:
        assert "sales" in tools["sql_db_list_tables"].invoke("")
        assert "amount" in tools["sql_db_schema"].invoke("sales")
        query = tools["sql_db_query"]
        assert "42" in query.invoke("SELECT SUM(amount) FROM sales")
        sent = []
        event.listen(wrapper.db._engine, "before_cursor_execute", lambda conn, cursor, sql, *args: sent.append(sql))
        assert "read-only" in query.invoke("UPDATE sales SET amount=0")
        assert "read-only" in await query.ainvoke("DELETE FROM sales")
        assert "read-only" in query.invoke("SELECT 1; DROP TABLE sales")
        assert sent == []
        assert "42" in await query.ainvoke("WITH t AS (SELECT amount FROM sales) SELECT * FROM t")
    finally:
        wrapper.db._engine.dispose()


@pytest.mark.skipif(not os.getenv("BISHENG_DM8_DSN"), reason="requires a dedicated DM8 test connection")
def test_dm8_live_read():
    db = ReadOnlySQLDatabase.from_uri(os.environ["BISHENG_DM8_DSN"], sample_rows_in_table_info=0)
    try:
        assert db.dialect == "dm"
        assert "42" in db.run("SELECT NVL(NULL, 42) FROM DUAL")
    finally:
        db._engine.dispose()


def test_agent_can_recover_from_rejected_statement(tmp_path):
    class ScriptedModel(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def call(query, number):
        return AIMessage(content="", tool_calls=[{"name": "sql_db_query", "args": {"query": query}, "id": number}])

    model = ScriptedModel(
        messages=iter(
            [
                call("CREATE TABLE unwanted (id INT)", "first"),
                call("SELECT 6 * 7", "second"),
                AIMessage(content="Done"),
            ]
        )
    )
    wrapper = tool.SqlAgentAPIWrapper(llm=model, sql_address=f"sqlite:///{tmp_path / 'graph.db'}")
    try:
        output = wrapper.agent.invoke({"messages": [HumanMessage(content="Compute the result.")]})
        results = [m.content for m in output["messages"] if isinstance(m, ToolMessage)]
        assert len(results) == 2
        assert "read-only" in results[0]
        assert "42" in results[1]
    finally:
        wrapper.db._engine.dispose()
