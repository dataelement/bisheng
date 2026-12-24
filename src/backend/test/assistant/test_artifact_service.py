"""Only actual changed deliverables reach users (AC-31..38)."""

from bisheng.assistant.domain.schemas.runtime import WorkspaceFileWrite
from bisheng.assistant.domain.services.artifact_service import ArtifactService


def item(path, *, digest="new", role="output", warning=None):
    return WorkspaceFileWrite(path, "private/object", digest, 10, role, warning)


def test_output_changes_take_precedence_over_other_new_files():
    changed = [item("output/result.xlsx"), item("notes/new.md")]
    assert [f.relative_path for f in ArtifactService.select(changed, {})] == ["output/result.xlsx"]


def test_fallback_is_new_only_and_excludes_system_original_and_temp():
    changed = [
        item("notes/old.md"),
        item("notes/new.md"),
        item("uploads/a", role="input"),
        item("skills/a", role="skill"),
        item("scratch/a", role="temp"),
        item("tool_result/a", role="tool_result"),
    ]
    baseline = {"notes/old.md": "old"}
    assert [f.relative_path for f in ArtifactService.select(changed, baseline)] == ["notes/new.md"]


def test_unchanged_output_and_fictitious_files_are_not_delivered():
    assert ArtifactService.select([item("output/old.txt", digest="same")], {"output/old.txt": "same"}) == []
    assert ArtifactService.select([], {}) == []


def test_format_warning_does_not_remove_real_file():
    real = item("output/wrong.pdf", warning="format_mismatch")
    assert ArtifactService.select([real], {}) == [real]
