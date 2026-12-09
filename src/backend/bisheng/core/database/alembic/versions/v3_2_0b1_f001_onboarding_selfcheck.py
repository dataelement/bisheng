"""F001: onboarding guide state, self-check runs/results, and ``user.system_purpose``.

Exception to the DDL-only rule (alembic/AGENTS.md §5), required by design decision 10:
``upgrade`` writes the single ``onboarding_state`` row. It is ``completed`` if the
database already holds a model provider or an app (an upgraded environment, AC-02),
otherwise ``pending`` (a fresh install starts the guide, AC-01). The read is bounded:
three ``SELECT ... LIMIT 1`` existence checks and at most one INSERT, and the INSERT
runs only while the table is empty, so a replay never overwrites the admin's choice.
"""

from types import SimpleNamespace

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists, table_exists
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType, update_time_server_default

revision = "v320b1_f001_onboarding_selfcheck"
down_revision = "v310_group_name_index"
branch_labels = None
depends_on = None

# A provider or an app in any of these tables marks an upgraded environment.
_EXISTING_SETUP_TABLES = ("llm_server", "flow", "assistant")


def update_default_for(dialect_name: str):
    """The shared update_time default; sqlite (unit tests) cannot parse ON UPDATE."""
    if dialect_name == "sqlite":
        return UPDATE_TIME_SERVER_DEFAULT
    return update_time_server_default(SimpleNamespace(name=dialect_name))


def _created():
    return sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"))


def _updated(update_default):
    return sa.Column("update_time", sa.DateTime(), nullable=False, server_default=update_default)


def table_columns(update_default) -> list[tuple[str, list[sa.Column]]]:
    """Whole-table shapes, kept equal to the SQLModels (see the T003 test)."""
    return [
        (
            "onboarding_state",
            [
                sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
                sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
                sa.Column("current_step", sa.String(64), nullable=True),
                sa.Column("updated_by", sa.Integer(), nullable=True),
                _created(),
                _updated(update_default),
            ],
        ),
        (
            "selfcheck_run",
            [
                sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
                sa.Column("run_no", sa.String(32), nullable=False, unique=True),
                sa.Column("scope", JsonType(), nullable=True),
                sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'running'")),
                sa.Column("started_by", sa.Integer(), nullable=False),
                sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
                sa.Column("summary", JsonType(), nullable=True),
                sa.Column("finish_time", sa.DateTime(), nullable=True),
                sa.Column(
                    "create_time",
                    sa.DateTime(),
                    nullable=False,
                    index=True,
                    server_default=sa.text("CURRENT_TIMESTAMP"),
                ),
                _updated(update_default),
            ],
        ),
        (
            "selfcheck_result",
            [
                sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
                sa.Column("run_id", sa.Integer(), nullable=False, index=True),
                sa.Column("item_id", sa.String(64), nullable=False),
                sa.Column("layer", sa.String(16), nullable=False),
                sa.Column("status", sa.String(16), nullable=False),
                sa.Column("duration_ms", sa.Integer(), nullable=True),
                sa.Column("reason", sa.Text(), nullable=True),
                sa.Column("failed_step", sa.String(255), nullable=True),
                sa.Column("screenshot_key", sa.String(512), nullable=True),
                sa.Column("node", sa.String(255), nullable=True),
                sa.Column("retained", JsonType(), nullable=True),
                _created(),
            ],
        ),
    ]


def system_purpose_column() -> sa.Column:
    return sa.Column("system_purpose", sa.String(32), nullable=True)


def _initial_status(conn) -> str:
    for name in _EXISTING_SETUP_TABLES:
        if not table_exists(name):
            continue
        probe = sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1)
        if conn.execute(probe).first() is not None:
            return "completed"
    return "pending"


def upgrade() -> None:
    conn = op.get_bind()
    update_default = update_default_for(conn.dialect.name)
    # A fresh install already has these tables from create_all(); only an upgrade creates them here.
    for name, columns in table_columns(update_default):
        if not table_exists(name):
            op.create_table(name, *columns)

    if table_exists("user") and not column_exists("user", "system_purpose"):
        op.add_column("user", system_purpose_column())

    state = sa.table("onboarding_state", sa.column("id"), sa.column("status"))
    if conn.execute(sa.select(state.c.id).limit(1)).first() is None:
        conn.execute(sa.insert(state).values(status=_initial_status(conn)))


def downgrade() -> None:
    # The new tables hold only self-check and guide data; dropping them affects nothing else.
    for name, _ in reversed(table_columns(sa.text("CURRENT_TIMESTAMP"))):
        if table_exists(name):
            op.drop_table(name)
    if table_exists("user") and column_exists("user", "system_purpose"):
        op.drop_column("user", "system_purpose")
