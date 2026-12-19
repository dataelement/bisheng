"""SQL agent URLs keep special characters inside the password field."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from pydantic import ValidationError
from sqlalchemy.engine.url import URL

from bisheng.core.config.settings import WorkflowConf
from bisheng.workflow.nodes.agent.agent import (
    _SQL_AGENT_DRIVERS,
    AgentNode,
    SqlAgentParams,
    build_sql_agent_url,
)
from bisheng_langchain.gpts.tools.sql_agent.tool import SqlAgentAPIWrapper

_HOST = "10.0.0.1"


def _with_mssql_query(query: dict | None):
    """The SQL Server escape hatch is read from the workflow config, not from the node."""
    settings = MagicMock()
    settings.get_workflow_conf.return_value = WorkflowConf(sql_agent_mssql_query=query or {})
    return patch("bisheng.workflow.nodes.agent.agent.bisheng_settings", settings)


def _address_url(
    engine: str,
    password: str = "p@ss",
    address: str = "10.0.0.1:3306",
    database: str = "app",
    schema: str | None = None,
) -> URL:
    node = AgentNode.__new__(AgentNode)
    node._sql_agent = SqlAgentParams(
        database_engine=engine,
        db_username="user",
        db_password=password,
        db_address=address,
        db_name=database,
        db_schema=schema,
        open=True,
    )
    return node._init_sql_address()


@pytest.mark.parametrize(
    "engine,driver",
    [
        ("mysql", "mysql+pymysql"),
        ("db2", "db2+ibm_db"),
        ("postgres", "postgresql+psycopg2"),
        ("postgresql", "postgresql+psycopg2"),
        ("gaussdb", "opengauss+psycopg2"),
        ("oracle", "oracle+oracledb"),
        ("mssql", "mssql+pymssql"),
        ("sqlserver", "mssql+pymssql"),
    ],
)
@pytest.mark.parametrize("password", ["p@ss", "a#b", "a/b", "a?b", "100%", "a b", "secret"])
def test_sql_agent_url_keeps_password_and_host(engine, driver, password):
    with _with_mssql_query(None):
        url = _address_url(engine, password=password)
    assert isinstance(url, URL)
    assert url.drivername == driver
    assert url.username == "user"
    assert url.password == password
    assert url.password != "***"
    assert url.host == _HOST
    assert url.port == 3306


def test_whitelist_has_one_source_of_truth():
    """The validator and the URL builder must not drift apart again."""
    for engine in _SQL_AGENT_DRIVERS:
        SqlAgentParams(database_engine=engine, db_username="u", db_password="p", db_address="h", db_name="d")


@pytest.mark.parametrize("engine", ["mongodb", "sqlite", "dameng"])
def test_unsupported_engine_is_rejected(engine):
    with pytest.raises(ValidationError) as raised:
        SqlAgentParams(database_engine=engine, db_username="u", db_password="p", db_address="h", db_name="d")
    # The message drives what the user types back into the dropdown.
    assert "SQL Server" in str(raised.value)


def test_mssql_connect_params_and_escape_hatch():
    with _with_mssql_query(None):
        url = _address_url("sqlserver", address="10.0.0.1:1433", database="app")
    assert url.database == "app"
    assert url.query["tds_version"] == "7.3"
    assert url.query["appname"] == "bisheng"
    # Encryption is never turned off by the code itself; only the config can.
    assert "encrypt" not in url.query

    with _with_mssql_query({"encrypt": "no"}):
        escaped = _address_url("sqlserver", address="10.0.0.1:1433", database="app")
    assert escaped.query["encrypt"] == "no"
    assert escaped.query["tds_version"] == "7.3"

    # The escape hatch must not leak into the other engines.
    with _with_mssql_query({"encrypt": "no"}):
        mysql = _address_url("mysql", database="app")
    assert "encrypt" not in mysql.query


def test_mssql_yaml_boolean_is_normalized_to_a_string():
    """`encrypt: no` comes out of YAML 1.1 as the boolean False."""
    conf = WorkflowConf(sql_agent_mssql_query={"encrypt": False, "login_timeout": 30})
    assert conf.sql_agent_mssql_query == {"encrypt": "no", "login_timeout": "30"}


def test_mssql_prompt_carries_the_legacy_version_hint():
    captured = {}

    def fake_from_uri(database_uri, engine_args=None, **kwargs):
        captured["uri"] = database_uri
        return SimpleNamespace(dialect="mssql")

    with patch(
        "bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabase.from_uri", fake_from_uri
    ), patch(
        "bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabaseToolkit",
        lambda **kwargs: SimpleNamespace(get_tools=lambda: []),
    ), patch(
        "bisheng_langchain.gpts.tools.sql_agent.tool.create_react_agent",
        lambda *args, **kwargs: captured.setdefault("prompt", kwargs["prompt"]) or object(),
    ):
        SqlAgentAPIWrapper(llm=GenericFakeChatModel(messages=iter(())), sql_address="mssql+pymssql://h/d")
    assert "2008 R2" in captured["prompt"]


def test_username_at_sign_stays_in_username():
    url = build_sql_agent_url("mysql", "user@corp", "secret", "10.0.0.1:3306", "app")
    assert url.username == "user@corp"
    assert url.password == "secret"
    assert url.host == _HOST


def test_address_without_port_leaves_port_empty():
    url = _address_url("mysql", address="db.example.com")
    assert url.host == "db.example.com"
    assert url.port is None


def test_ipv6_host_has_no_brackets():
    url = _address_url("mysql", address="[::1]:3306")
    assert url.host == "::1"
    assert url.port == 3306


def test_mysql_charset_and_oracle_service_name():
    mysql = _address_url("mysql", database="app")
    assert mysql.database == "app"
    assert mysql.query["charset"] == "utf8mb4"

    oracle = _address_url("oracle", database="ORCLPDB")
    assert oracle.database is None
    assert oracle.query["service_name"] == "ORCLPDB"


def test_from_uri_receives_the_url_object(monkeypatch):
    captured = {}

    def fake_from_uri(database_uri, engine_args=None, **kwargs):
        captured["uri"] = database_uri
        captured["kwargs"] = kwargs
        return SimpleNamespace(dialect="mysql")

    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabase.from_uri",
        fake_from_uri,
    )

    class _Toolkit:
        def __init__(self, *args, **kwargs):
            pass

        def get_tools(self):
            return []

    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabaseToolkit",
        _Toolkit,
    )
    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.sql_agent.tool.create_react_agent",
        lambda *args, **kwargs: object(),
    )

    url = _address_url("mysql", password="p@ss")
    SqlAgentAPIWrapper(llm=GenericFakeChatModel(messages=iter(())), sql_address=url)
    assert captured["uri"] is url
    assert captured["uri"].password == "p@ss"
    # No schema configured ⇒ exactly what the engines accepted before SQL Server support.
    assert captured["kwargs"] == {"schema": None}


def test_from_uri_receives_the_configured_schema(monkeypatch):
    captured = {}

    def fake_from_uri(database_uri, engine_args=None, **kwargs):
        captured["kwargs"] = kwargs
        return SimpleNamespace(dialect="mssql")

    monkeypatch.setattr("bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabase.from_uri", fake_from_uri)
    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.sql_agent.tool.SQLDatabaseToolkit",
        lambda **kwargs: SimpleNamespace(get_tools=lambda: []),
    )
    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.sql_agent.tool.create_react_agent", lambda *args, **kwargs: object()
    )

    SqlAgentAPIWrapper(
        llm=GenericFakeChatModel(messages=iter(())), sql_address="mssql+pymssql://h/d", db_schema="sales"
    )
    assert captured["kwargs"] == {"schema": "sales"}
