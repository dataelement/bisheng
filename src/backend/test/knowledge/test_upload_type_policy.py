"""Shared upload rules: test the runtime policy without external services."""

import importlib
import importlib.util
from types import SimpleNamespace

import pytest


def policy():
    name = "bisheng.knowledge.domain.services.upload_type_policy"
    assert importlib.util.find_spec(name) is not None, "Missing authoritative upload type policy"
    return importlib.import_module(name)


@pytest.mark.parametrize("images,media", [(False, False), (True, False), (False, True), (True, True)])
def test_runtime_rules_match_gui_capabilities(monkeypatch, images, media):
    module = policy()
    monkeypatch.setattr(
        module,
        "settings",
        SimpleNamespace(
            get_knowledge=lambda: SimpleNamespace(image_parser_enabled=images),
            get_from_db=lambda key: {"enable_media_upload": media},
        ),
    )
    extensions = module.current_upload_extensions()
    assert "ofd" in extensions and "wps" in extensions
    assert ("png" in extensions) is images
    assert ("mp3" in extensions) is media
    assert ("mp4" in extensions) is media
    assert "gif" not in extensions
    assert len(extensions) == len(set(extensions))


@pytest.mark.parametrize("name", ["report.PDF", "report.part.pdf", ".pdf", "表格.xlsx"])
def test_last_suffix_case_insensitive(monkeypatch, name):
    module = policy()
    monkeypatch.setattr(module, "current_upload_extensions", lambda: ("pdf", "xlsx"))
    module.require_upload_type(name)


@pytest.mark.parametrize(
    "name", ["", "report", "report.", "report.pdf.exe", "report.pdf ", "report.\uff30\uff24\uff26"]
)
def test_unsupported_names_are_rejected(monkeypatch, name):
    module = policy()
    from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError

    monkeypatch.setattr(module, "current_upload_extensions", lambda: ("pdf",))
    with pytest.raises(KnowledgeFileNotSupportedError):
        module.require_upload_type(name)


def test_effective_zero_support_is_not_unknown(monkeypatch):
    module = policy()
    monkeypatch.setattr(module, "current_upload_extensions", lambda: ())
    result = module.upload_capabilities(knowledge_id=7, parent_id=None, resource_type=3)
    assert result["status"] == "known"
    assert result["supported_extensions"] == []
    assert result["schema_version"] == 1
    assert result["filename_rule"] == "last_suffix_case_insensitive"


@pytest.mark.parametrize("value", [None, "false", 0, {"enable_media_upload": "false"}])
def test_malformed_rule_source_is_not_an_empty_or_permissive_list(monkeypatch, value):
    module = policy()
    from bisheng.common.errcode.knowledge import KnowledgeUploadCapabilitiesUnavailableError

    monkeypatch.setattr(
        module,
        "settings",
        SimpleNamespace(
            get_knowledge=lambda: SimpleNamespace(image_parser_enabled=False),
            get_from_db=lambda key: value,
        ),
    )
    with pytest.raises(KnowledgeUploadCapabilitiesUnavailableError):
        module.current_upload_extensions()


def test_missing_media_switch_uses_existing_disabled_default(monkeypatch):
    module = policy()
    monkeypatch.setattr(
        module,
        "settings",
        SimpleNamespace(
            get_knowledge=lambda: SimpleNamespace(image_parser_enabled=False),
            get_from_db=lambda key: {},
        ),
    )
    assert "mp4" not in module.current_upload_extensions()


def test_rule_version_changes_with_current_configuration(monkeypatch):
    module = policy()
    monkeypatch.setattr(module, "current_upload_extensions", lambda: ("txt",))
    first = module.upload_capabilities(knowledge_id=7, parent_id=None, resource_type=3)
    monkeypatch.setattr(module, "current_upload_extensions", lambda: ("txt", "mp3"))
    second = module.upload_capabilities(knowledge_id=7, parent_id=None, resource_type=3)
    assert first["rule_version"] != second["rule_version"]


def test_gui_snapshot_is_generated_from_the_authoritative_source():
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    source = root / "src/backend/bisheng/knowledge/domain/upload_types.json"
    generated = root / "src/frontend/client/src/pages/knowledge/knowledgeUploadTypes.generated.json"
    assert source.read_bytes() == generated.read_bytes()


def test_configuration_error_is_not_reflected_to_the_caller(monkeypatch):
    module = policy()
    from bisheng.common.errcode.knowledge import KnowledgeUploadCapabilitiesUnavailableError

    def unavailable():
        raise RuntimeError("fixture-private-config-value")

    monkeypatch.setattr(module, "settings", SimpleNamespace(get_knowledge=unavailable))
    with pytest.raises(KnowledgeUploadCapabilitiesUnavailableError) as error:
        module.current_upload_extensions()
    assert "fixture-private-config-value" not in str(error.value)
