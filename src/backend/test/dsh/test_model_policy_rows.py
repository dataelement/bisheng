"""Independent model-row ownership, revocation and exact quota counters."""

import pytest
from sqlmodel import Session

from bisheng.dsh.domain.models.user_policy import DshUserPolicy
from bisheng.dsh.domain.repositories.policy import DshPolicyRepository
from test.dsh.test_policy_repository import sql_store  # noqa: F401


def test_two_models_have_independent_sql_intents_and_database_uniqueness(sql_store):  # noqa: F811
    from bisheng.common.errcode.dsh import DshOperationInProgressError

    with Session(sql_store) as session, session.begin():
        repository = DshPolicyRepository(session)
        for model in (4, 5):
            repository.register_update(
                operation_id=f"grant-{model}",
                user_id=20,
                actor_user_id=90,
                expected_version=0,
                model_id=model,
                monthly_token_limit=100,
                enabled=True,
            )
        assert len(repository.rows(20)) == 2
        with pytest.raises(DshOperationInProgressError):
            repository.register_update(
                operation_id="another-4",
                user_id=20,
                actor_user_id=90,
                expected_version=0,
                model_id=4,
                monthly_token_limit=200,
                enabled=True,
            )


def test_mysql_model_lookup_uses_covering_index(sql_store):  # noqa: F811
    from sqlalchemy import select

    if sql_store.dialect.name != "mysql":
        pytest.skip("MySQL optimizer evidence requires the isolated MySQL store")
    with sql_store.begin() as connection:
        connection.execute(
            DshUserPolicy.__table__.insert(),
            [
                {
                    "tenant_id": 2,
                    "user_id": user,
                    "model_id": 7 if user % 100 == 0 else 8,
                    "enabled": 1,
                    "monthly_token_limit": 100,
                    "updated_by": 90,
                }
                for user in range(1000, 2000)
            ],
        )
        query = (
            select(DshUserPolicy.user_id)
            .where(
                DshUserPolicy.tenant_id == 2,
                DshUserPolicy.model_id == 7,
                DshUserPolicy.enabled == 1,
                DshUserPolicy.user_id > 0,
            )
            .order_by(DshUserPolicy.user_id)
            .limit(20)
        )
        compiled = str(query.compile(dialect=sql_store.dialect, compile_kwargs={"literal_binds": True}))
        plan = connection.exec_driver_sql("EXPLAIN " + compiled).mappings().one()
        assert plan["key"] == "ix_dsh_policy_model_users"
        assert "Using index" in plan["Extra"]
        assert list(connection.execute(query).scalars()) == list(range(1000, 2000, 100))
