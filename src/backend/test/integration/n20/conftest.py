"""Only Issue170's new loopback DB is reachable; production classes aren't replaced."""

import inspect
import itertools
import os
import re
import socket
import sys
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

import pytest

if os.environ.get("BISHENG_RUN_N20_DB_TESTS") == "1":
    import pytest_asyncio
else:
    pytest_asyncio = SimpleNamespace(fixture=pytest.fixture)

ALLOWED_PORTS = set()
BOUND_CONNECTION = ContextVar("n20_bound_test_connection", default=None)
BOUND_REQUEST = ContextVar("n20_bound_request", default=None)


@pytest.fixture(scope="session")
def network_guard():
    if os.environ.get("BISHENG_RUN_N20_DB_TESTS") != "1":
        pytest.skip("N20 real DB tests require explicit opt-in")
    originals = (socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo, socket.socketpair)
    internal = threading.local()

    def check(address):
        if not isinstance(address, tuple) or len(address) < 2:
            raise RuntimeError("n20_unapproved_network_address")
        if address[0] != "127.0.0.1" or (
            address[1] not in ALLOWED_PORTS and not getattr(internal, "socketpair", False)
        ):
            raise RuntimeError("n20_network_outside_owned_mysql_rejected")

    def connect(sock, address):
        check(address)
        return originals[0](sock, address)

    def connect_ex(sock, address):
        check(address)
        return originals[1](sock, address)

    def resolve(host, port, *args, **kwargs):
        check((host, int(port)))
        return originals[2](host, port, *args, **kwargs)

    def socketpair(*args, **kwargs):
        internal.socketpair = True
        try:
            return originals[3](*args, **kwargs)
        finally:
            internal.socketpair = False

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = resolve
    socket.socketpair = socketpair
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo, socket.socketpair = originals


@pytest.fixture(scope="session")
def mysql_container(network_guard, request):
    from owned_mysql import OwnedMySQL

    owned = OwnedMySQL(ALLOWED_PORTS)
    try:
        value = owned.start()
        request.config._n20_evidence.write(
            {"event": "owned_mysql_ready", "fixed_image": True, "loopback_random_port": True, "tmpfs_verified": True}
        )
        yield value
    finally:
        owned.cleanup()
        request.config._n20_evidence.write(
            {"event": "owned_mysql_cleanup", "exact_id_labels_verified_and_removed": True}
        )


@pytest_asyncio.fixture
async def real_db(mysql_container, monkeypatch, request):
    # Normal imports: no AST extraction, source copy, parent conftest or Service/Repository mocks.
    import asyncio

    from loguru import logger
    from sqlalchemy import event
    from sqlalchemy.engine import URL
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.orm import Session
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.core.context.tenant import current_tenant_id, set_current_tenant_id
    from bisheng.core.database import manager
    from bisheng.knowledge.domain.models.knowledge import Knowledge
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleEntry,
        KnowledgeSpaceRecycleMember,
    )
    from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
        KnowledgeSpaceMutationRepository,
    )
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    logger.remove()
    logger.add(sys.stderr, level="ERROR", format="{level}: {message}")

    backend = Path(__file__).resolve().parents[3]
    assert (
        Path(inspect.getfile(KnowledgeSpaceService)).resolve()
        == backend / "bisheng/knowledge/domain/services/knowledge_space_service.py"
    )
    assert (
        Path(inspect.getfile(KnowledgeSpaceMutationRepository)).resolve()
        == backend / "bisheng/knowledge/domain/repositories/knowledge_space_mutation_repository.py"
    )
    owned = mysql_container
    url = URL.create(
        "mysql+aiomysql",
        username=owned.username,
        password=owned.password,
        host="127.0.0.1",
        port=owned.port,
        database=owned.database,
    )
    engine = create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_size=6,
        max_overflow=0,
        isolation_level="REPEATABLE READ",
        connect_args={"connect_timeout": 3},
    )
    statements = []
    trace = []
    count_release = asyncio.Event()
    space_lock_attempts = set()
    sessions = itertools.count(1)
    transactions = itertools.count(1)
    connections = itertools.count(1)

    def observe(connection, cursor, statement, parameters, context, executemany):
        lower = statement.lower()
        for_update = "for update" in lower
        table = re.escape(Knowledge.__tablename__.lower())
        space_lock = for_update and re.search(r"\bfrom\s+[`\"]?" + table + r"[`\"]?(?:\s|$)", lower) is not None
        file_table = re.escape(KnowledgeFile.__tablename__.lower())
        update = re.match(r"\s*update\s+[`\"]?" + file_table + r"[`\"]?\s+set\b", lower) is not None
        assignment = lower.split("set", 1)[-1].split("where", 1)[0] if update else ""
        rename_update = update and "file_name" in assignment
        item = {
            "count_query": "count(" in lower,
            "for_update": for_update,
            "update": lower.lstrip().startswith("update "),
        }
        statements.append(item)
        label = BOUND_REQUEST.get()
        compiled = getattr(context, "compiled_parameters", None) or []
        space_ids = (
            [
                value
                for parameter_set in compiled
                for key, value in parameter_set.items()
                if re.fullmatch(r"id_\w+", key)
            ]
            if space_lock
            else []
        )
        expected_fixture_space = bool(space_ids) and all(value == 101 for value in space_ids)
        if space_lock and label in {"request-a", "request-b"}:
            space_lock_attempts.add(label)
            if space_lock_attempts == {"request-a", "request-b"}:
                count_release.set()
        if label is not None:
            trace.append(
                {
                    "event": "space_for_update" if space_lock else "rename_update" if rename_update else "sql",
                    "request": label,
                    "expected_fixture_space": expected_fixture_space,
                    "session": connection.info.get("n20_session"),
                    "transaction": connection.info.get("n20_transaction"),
                    "connection": connection.info.get("n20_connection"),
                }
            )

    def after_begin(session, transaction, connection):
        if not session.info.get("n20_trace"):
            return
        transaction_alias = "transaction-" + str(next(transactions))
        connection_alias = connection.info.setdefault("n20_connection", "connection-" + str(next(connections)))
        session.info["n20_transaction"] = transaction_alias
        session.info["n20_connection"] = connection_alias
        connection.info["n20_session"] = session.info["n20_session"]
        connection.info["n20_transaction"] = transaction_alias
        if session.info.get("n20_request") is not None:
            trace.append(
                {
                    "event": "session_begin",
                    "request": session.info["n20_request"],
                    "session": session.info["n20_session"],
                    "transaction": transaction_alias,
                    "connection": connection_alias,
                }
            )

    def record_end(session, kind):
        if session.info.get("n20_trace") and session.info.get("n20_request") is not None:
            trace.append(
                {
                    "event": kind,
                    "request": session.info["n20_request"],
                    "session": session.info["n20_session"],
                    "transaction": session.info.get("n20_transaction"),
                    "connection": session.info.get("n20_connection"),
                }
            )

    def after_commit(session):
        record_end(session, "session_after_commit")

    def after_rollback(session):
        record_end(session, "session_after_rollback")

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    event.listen(Session, "after_begin", after_begin)
    event.listen(Session, "after_commit", after_commit)
    event.listen(Session, "after_rollback", after_rollback)

    @asynccontextmanager
    async def factory():
        connection = BOUND_CONNECTION.get()
        info = {"n20_trace": True, "n20_session": "session-" + str(next(sessions)), "n20_request": BOUND_REQUEST.get()}
        async with AsyncSession(
            bind=connection if connection is not None else engine, expire_on_commit=False, info=info
        ) as session:
            yield session

    # Only redirect the real application's async DB provider to this new, owned DB.
    original = manager.get_async_db_session
    for name, module in list(sys.modules.items()):
        if name.startswith("bisheng.") and getattr(module, "get_async_db_session", None) is original:
            monkeypatch.setattr(module, "get_async_db_session", factory)
    token = set_current_tenant_id(1)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Knowledge.__table__.create, checkfirst=True)
            await connection.run_sync(KnowledgeFile.__table__.create, checkfirst=True)
            await connection.run_sync(KnowledgeSpaceRecycleEntry.__table__.create, checkfirst=True)
            await connection.run_sync(KnowledgeSpaceRecycleMember.__table__.create, checkfirst=True)
        yield SimpleNamespace(
            engine=engine,
            factory=factory,
            Knowledge=Knowledge,
            File=KnowledgeFile,
            Service=KnowledgeSpaceService,
            Repository=KnowledgeSpaceMutationRepository,
            statements=statements,
            trace=trace,
            count_release=count_release,
            evidence=request.config._n20_evidence.write,
        )
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(KnowledgeSpaceRecycleMember.__table__.drop, checkfirst=True)
            await connection.run_sync(KnowledgeSpaceRecycleEntry.__table__.drop, checkfirst=True)
            await connection.run_sync(KnowledgeFile.__table__.drop, checkfirst=True)
            await connection.run_sync(Knowledge.__table__.drop, checkfirst=True)
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
        event.remove(Session, "after_begin", after_begin)
        event.remove(Session, "after_commit", after_commit)
        event.remove(Session, "after_rollback", after_rollback)
        await engine.dispose()
        current_tenant_id.reset(token)
