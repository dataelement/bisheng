"""Skill files must not inflate a finished task's output_result."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from bisheng.linsight.domain import utils
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion, SessionVersionStatusEnum
from bisheng.linsight.domain.services import message_stream_handle as stream


async def test_session_files_skip_platform_and_scratch_zones(tmp_path, monkeypatch):
    for rel in ("output/report.md", "notes.md", "skills/docx/SKILL.md", "scratch/a.txt", "uploads/in.md"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rel)
    minio = SimpleNamespace(bucket="bisheng", put_object=AsyncMock())
    monkeypatch.setattr(utils, "get_minio_storage", AsyncMock(return_value=minio))

    details = await utils.read_file_directory(str(tmp_path))
    files = await utils.get_all_files_from_session([SimpleNamespace(session_version_id="sv1")], details)

    recorded = {file["rel_path"] for file in files}
    assert {"output/report.md", "notes.md"} <= recorded
    assert not {rel for rel in recorded if rel.split("/")[0] in utils.NON_DELIVERABLE_ZONES}
    assert minio.put_object.await_count == len(files)


def _legacy_output() -> dict:
    return {
        "answer": "done",
        "final_files": [{"file_name": "report.md"}],
        "all_from_session_files": [{"rel_path": f"skills/docx/{i}.xsd"} for i in range(1000)],
    }


def test_public_dump_hides_session_files_of_existing_rows():
    version = LinsightSessionVersion(session_id="s", user_id=1, question="q", output_result=_legacy_output())

    output = version.public_dump()["output_result"]

    assert output == {"answer": "done", "final_files": [{"file_name": "report.md"}]}
    assert "all_from_session_files" in version.output_result


async def test_replayed_final_result_hides_session_files(monkeypatch):
    row = SimpleNamespace(status=SessionVersionStatusEnum.COMPLETED, output_result=_legacy_output())
    monkeypatch.setattr(stream.LinsightSessionVersionDao, "get_by_id", AsyncMock(return_value=row))
    handle = object.__new__(stream.MessageStreamHandle)
    handle.session_version_id = "sv1"

    message = await handle._terminal_message()

    assert message.data["output_result"] == {"answer": "done", "final_files": [{"file_name": "report.md"}]}
