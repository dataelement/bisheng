import os
import zipfile
from functools import cached_property
from types import SimpleNamespace

import fitz
import pytest
from openpyxl import Workbook

from bisheng.api.v1.schemas import FileProcessBase
from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError, KnowledgeSourceFileUnreadableError
from bisheng.knowledge.domain.services.knowledge_source_file_validation import classify_original_unreadable
from bisheng.knowledge.rag import base_file_pipeline
from bisheng.knowledge.rag.base_file_pipeline import BaseFilePipeline
from bisheng.knowledge.rag.knowledge_file_pipeline import KnowledgeFilePipeline
from bisheng.sensitive_word.domain.services.exceptions import ContentSafetyViolation
from test.knowledge.test_source_file_validation import encrypted_office_container


def _pdf(path, *, encrypted: bool):
    with fitz.open() as document:
        document.new_page().insert_text((40, 40), "source")
        options = (
            {"encryption": fitz.PDF_ENCRYPT_AES_256, "owner_pw": "owner", "user_pw": "reader"} if encrypted else {}
        )
        document.save(path, **options)


def _pipeline(tmp_path, name, flag=True):
    path = tmp_path / name
    pipeline = object.__new__(KnowledgeFilePipeline)
    pipeline.classify_unreadable_original = flag
    pipeline.local_file_path = str(path)
    pipeline.file_name = name
    pipeline.db_file = SimpleNamespace(id=7)
    return pipeline, path


def test_classifier_recognizes_encrypted_and_damaged_pdf(tmp_path):
    encrypted = tmp_path / "encrypted.pdf"
    _pdf(encrypted, encrypted=True)
    assert classify_original_unreadable(str(encrypted), encrypted.name) == "encrypted"

    damaged = tmp_path / "damaged.pdf"
    damaged.write_bytes(b"not a pdf")
    assert classify_original_unreadable(str(damaged), damaged.name) == "damaged"

    valid = tmp_path / "valid.pdf"
    _pdf(valid, encrypted=False)
    assert classify_original_unreadable(str(valid), valid.name) is None


@pytest.mark.parametrize("extension", ["docx", "xlsx", "pptx"])
def test_classifier_recognizes_encrypted_office_container(tmp_path, extension):
    path = tmp_path / f"protected.{extension}"
    path.write_bytes(encrypted_office_container())
    assert classify_original_unreadable(str(path), path.name) == "encrypted"


@pytest.mark.parametrize("content", [b"broken", b"PK\x03\x04truncated", b""])
def test_classifier_recognizes_damaged_office_package(tmp_path, content):
    path = tmp_path / "broken.xlsx"
    path.write_bytes(content)
    assert classify_original_unreadable(str(path), path.name) == "damaged"


def test_classifier_keeps_valid_and_unknown_inputs_unclassified(tmp_path):
    workbook_path = tmp_path / "readable.xlsx"
    workbook = Workbook()
    workbook.active.append(["original", 1])
    workbook.save(workbook_path)
    assert classify_original_unreadable(str(workbook_path), workbook_path.name) is None

    docx_path = tmp_path / "valid.docx"
    with zipfile.ZipFile(docx_path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    assert classify_original_unreadable(str(docx_path), docx_path.name) is None

    assert classify_original_unreadable(str(tmp_path / "missing.xlsx"), "missing.xlsx") is None
    text_path = tmp_path / "notes.txt"
    text_path.write_text("plain text", encoding="utf-8")
    assert classify_original_unreadable(str(text_path), text_path.name) is None


def test_classifier_budget_limit_is_not_damage(tmp_path, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_source_file_validation as module

    path = tmp_path / "large.xlsx"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("large.xml", "x" * 10000)
    monkeypatch.setattr(module, "_MAX_VALIDATION_BYTES", 1000)
    assert classify_original_unreadable(str(path), path.name) is None


def test_pipeline_failure_hook_classifies_real_encrypted_pdf(tmp_path):
    pipeline, path = _pipeline(tmp_path, "encrypted.pdf")
    _pdf(path, encrypted=True)

    with pytest.raises(KnowledgeSourceFileUnreadableError) as caught:
        pipeline.on_parse_failure(RuntimeError("parser failed"))

    assert caught.value.kwargs["reason"] == "encrypted"


def test_pipeline_failure_hook_skips_existing_business_errors(tmp_path):
    pipeline, path = _pipeline(tmp_path, "damaged.pdf")
    path.write_bytes(b"not a pdf")

    pipeline.on_parse_failure(KnowledgeFileNotSupportedError())
    pipeline.on_parse_failure(ContentSafetyViolation(SimpleNamespace(auto_reply="violation")))


def test_pipeline_failure_hook_is_disabled_by_default(tmp_path):
    pipeline, path = _pipeline(tmp_path, "damaged.pdf", flag=False)
    path.write_bytes(b"not a pdf")

    pipeline.on_parse_failure(RuntimeError("parser failed"))


def test_pipeline_failure_hook_does_not_mask_classifier_errors(tmp_path, monkeypatch):
    pipeline, path = _pipeline(tmp_path, "damaged.pdf")
    path.write_bytes(b"not a pdf")

    def _boom(*args, **kwargs):
        raise RuntimeError("classifier failed")

    monkeypatch.setattr(
        "bisheng.knowledge.rag.knowledge_file_pipeline.classify_original_unreadable",
        _boom,
    )
    pipeline.on_parse_failure(RuntimeError("parser failed"))


class _BoomLoader:
    def load(self):
        raise RuntimeError("loader failed")


class _RecordingPipeline(BaseFilePipeline):
    def __init__(self, tmp_path):
        rule = FileProcessBase(knowledge_id=1)
        super().__init__(1, "sample.txt", rule)
        self.observed_existing_file = None
        self.expected_dir = str(tmp_path)

    @cached_property
    def file_extension(self):
        return "txt"

    @property
    def file_metadata(self):
        return {}

    def prepare_local_file(self):
        self.local_file_path = os.path.join(self.tmp_dir, "sample.txt")
        with open(self.local_file_path, "w", encoding="utf-8") as target:
            target.write("source")

    def _init_txt_loader(self):
        return _BoomLoader()

    def _init_common_transformers(self):
        return []

    def on_parse_failure(self, error):
        self.observed_existing_file = os.path.exists(self.local_file_path)
        self.tmp_dir_at_failure = self.tmp_dir


def test_base_pipeline_runs_failure_hook_before_temp_cleanup(tmp_path, monkeypatch):
    knowledge_conf = SimpleNamespace(chunking=SimpleNamespace(max_chunk_chars=4096))
    monkeypatch.setattr(base_file_pipeline.settings, "get_knowledge", lambda: knowledge_conf)
    pipeline = _RecordingPipeline(tmp_path)

    with pytest.raises(RuntimeError, match="loader failed"):
        pipeline.run()

    assert pipeline.observed_existing_file is True
    assert not os.path.exists(pipeline.tmp_dir_at_failure)
