"""Issue172 GREEN additions: actual manifest body, persisted reasons and legacy guards."""

import os

import pytest

if os.environ.get("BISHENG_RUN_N20_DB_TESTS") != "1":
    pytest.skip("Real DB tests require explicit opt-in", allow_module_level=True)

from sqlmodel import select
from test_issue172_approval_rename import approval_tables, real_worker_chain, resource_snapshot, seed_approved
from test_real_mysql_rename import seed


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("conflict", ["source_changed", "target_occupied"])
async def test_issue172_persists_exact_permanent_code_and_reason(real_db, monkeypatch, kind, conflict):
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError, SpaceFolderDuplicateError

    db = real_db
    async with approval_tables(db) as (Approval, Request, Step):
        await seed_approved(db, Approval, Request, kind, conflict)
        before = await resource_snapshot(db)

        async def permission(**kwargs):
            raise AssertionError("Manifest conflict must precede permission and step dispatch")

        worker, dispatch, submission = real_worker_chain(db, monkeypatch, permission)
        result = await worker._coordinate_execution_async(tenant_id=1, request_id=601, execution_token=None)
        assert result == {"status": "failed", "reason": "business_rule_violation"}
        expected_code = 18074 if conflict == "source_changed" else 18012 if kind == "folder" else 18023
        expected_message = (
            "F046 rename source name changed after approval"
            if conflict == "source_changed"
            else SpaceFolderDuplicateError.Msg
            if kind == "folder"
            else SpaceFileNameDuplicateError.Msg
        )
        async with db.factory() as session:
            request = (await session.exec(select(Request))).one()
            assert request.execution_state == "failed" and request.execution_token is None
            assert request.execution_checkpoint["failure_reason"] == (
                f"file change cannot be applied: {expected_message} [code={expected_code}]"
            )
            assert not (await session.exec(select(Step))).all()
            assert (await session.exec(select(Approval))).one().status == "approved"
        assert await resource_snapshot(db) == before
        dispatch.assert_not_awaited()
        submission.assert_not_called()
        db.evidence(
            {
                "event": "issue172_permanent_reason",
                "kind": kind,
                "conflict": conflict,
                "business_code": expected_code,
                "exact_reason_matched": True,
                "resource_unchanged": True,
                "token_absent": True,
                "steps": 0,
            }
        )


@pytest.mark.parametrize(
    "variant",
    [
        "file",
        "folder",
        "web",
        "extensionless",
        "noop",
        "boundary500",
        "missing",
        "wrong_kind",
        "unknown_kind",
        "other_tenant",
        "other_space",
        "empty",
        "too_long",
        "extension_change",
    ],
)
async def test_issue172_entire_manifest_legacy_branches(real_db, variant):
    db = real_db
    kind = "folder" if variant == "folder" else "file"
    await seed(db, kind)
    async with db.factory() as session:
        row = (await session.exec(select(db.File).where(db.File.id == 111))).one()
        if variant == "web":
            row.file_source = "web_link"
        elif variant == "extensionless":
            row.file_name = "n21-extensionless"
        session.add(row)
        await session.commit()
    before = await resource_snapshot(db)
    args = {
        "tenant_id": 1,
        "space_id": 101,
        "resource_id": 111,
        "resource_type": "folder" if kind == "folder" else "knowledge_file",
        "old_name": "n20-original-111" + (".txt" if kind == "file" else ""),
        "new_name": "n21-new" + (".txt" if kind == "file" else ""),
    }
    if variant == "web":
        args["new_name"] = "n21 webpage without suffix"
    elif variant == "extensionless":
        args.update(old_name="n21-extensionless", new_name="n21-renamed")
    elif variant == "noop":
        args["new_name"] = args["old_name"]
    elif variant == "boundary500":
        args["new_name"] = "n" * 496 + ".txt"
    elif variant == "missing":
        args["resource_id"] = 999
    elif variant == "wrong_kind":
        args["resource_type"] = "folder"
    elif variant == "unknown_kind":
        args["resource_type"] = "synthetic-unsupported"
    elif variant == "other_tenant":
        args["tenant_id"] = 2
    elif variant == "other_space":
        args["space_id"] = 102
    elif variant == "empty":
        args["new_name"] = ""
    elif variant == "too_long":
        args["new_name"] = "n" * 501 + ".txt"
    elif variant == "extension_change":
        args["new_name"] = "n21-new.pdf"
    lookup = variant in {"missing", "wrong_kind", "unknown_kind", "other_tenant", "other_space"}
    invalid = variant in {"empty", "too_long", "extension_change"}
    async with db.factory() as session:
        async with session.begin():
            repository = db.Repository(session)
            await repository.lock_space(tenant_id=args["tenant_id"], space_id=args["space_id"])
            if lookup or invalid:
                with pytest.raises(LookupError if lookup else ValueError) as caught:
                    await repository.build_rename_manifest(**args)
                # Unchanged guards retain their original built-in exception types.
                assert type(caught.value) is (LookupError if lookup else ValueError)
            else:
                manifest = await repository.build_rename_manifest(**args)
                assert manifest["action"] == "rename" and manifest["new_name"] == args["new_name"]
                assert manifest["root"]["id"] == 111
                assert manifest["subtree_root_id"] == (111 if kind == "folder" else None)
                assert manifest["rows"] == [manifest["root"]]
    assert await resource_snapshot(db) == before


@pytest.mark.parametrize("token", ["", "n" * 65])
async def test_issue172_invalid_token_still_escapes_before_manifest(real_db, monkeypatch, token):
    db = real_db
    async with approval_tables(db) as (Approval, Request, Step):
        await seed_approved(db, Approval, Request, "file", None)
        before = await resource_snapshot(db)

        async def permission(**kwargs):
            raise AssertionError("Invalid token must precede validation")

        worker, dispatch, submission = real_worker_chain(db, monkeypatch, permission)
        executor = worker._build_mutation_executor()
        executor.execution_token_factory = lambda: token
        root_calls = []
        original = db.Repository.build_rename_manifest

        async def observe(repository, **kwargs):
            root_calls.append(True)
            return await original(repository, **kwargs)

        monkeypatch.setattr(db.Repository, "build_rename_manifest", observe)
        with pytest.raises(ValueError, match="execution token must contain 1 to 64 characters") as caught:
            await worker._coordinate_execution_async(tenant_id=1, request_id=601, execution_token=None)
        assert type(caught.value) is ValueError and root_calls == []
        async with db.factory() as session:
            request = (await session.exec(select(Request))).one()
            assert request.execution_state == "queued" and request.execution_token is None
            assert not (await session.exec(select(Step))).all()
        assert await resource_snapshot(db) == before
        dispatch.assert_not_awaited()
        submission.assert_not_called()
