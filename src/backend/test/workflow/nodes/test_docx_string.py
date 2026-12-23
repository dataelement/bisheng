"""Workflow report resource tests using real documents, fake DNS and in-memory storage."""

import secrets
import socket
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from docx import Document
from minio import Minio
from openpyxl import Workbook
from PIL import Image
from urllib3 import HTTPResponse

from bisheng.common.models.config import ConfigDao
from bisheng.workflow.nodes.report import text_classification as report
from bisheng.workflow.nodes.report.report import ReportNode


@pytest.fixture
def resources(tmp_path, monkeypatch):
    folder = tmp_path / "report"
    folder.mkdir()
    config = Mock(return_value=SimpleNamespace(value="allow_intranet_import: false"))
    monkeypatch.setattr(ConfigDao, "get_config", config)
    conf = SimpleNamespace(
        public_bucket="bisheng",
        tmp_bucket="temporary",
        endpoint="store.invalid",
        secure=True,
        sharepoint="share.invalid",
        share_schema=True,
        access_key="fixture",
        secret_key=secrets.token_hex(16),
    )
    monkeypatch.setattr(report, "settings", SimpleNamespace(get_minio_conf=lambda: conf))
    client = Minio(conf.sharepoint, conf.access_key, conf.secret_key, secure=True, region="us-east-1")
    png = BytesIO()
    Image.new("RGB", (16, 16), "blue").save(png, "PNG")
    excel = BytesIO()
    workbook = Workbook()
    workbook.active.append(["Product", "Amount"])
    workbook.active.append(["Tea", 42])
    workbook.save(excel)
    csv = b"City,Value\nParis,21\n"
    files = {".png": png.getvalue(), ".xlsx": excel.getvalue(), ".csv": csv}
    get_object = Mock(
        side_effect=lambda bucket, key, **kw: HTTPResponse(
            body=BytesIO(files[Path(key).suffix]),
            preload_content=False,
        )
    )
    storage = SimpleNamespace(
        bucket=conf.public_bucket,
        tmp_bucket=conf.tmp_bucket,
        minio_config=conf,
        get_minio_share_host=lambda: "https://share.invalid",
        minio_client_sync=SimpleNamespace(get_object=get_object),
    )
    monkeypatch.setattr(report, "get_minio_storage_sync", lambda: storage)
    calls = []

    def resolve(host, port, *args, **kwargs):
        ip = {"public.invalid": "8.8.8.8", "intranet.invalid": "10.1.2.3"}[host]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    def send(self, request, **kwargs):
        calls.append(request.url)
        stream = SimpleNamespace(get_extra_info=lambda name: (request.url.host, 443))
        if request.url.path.endswith("/redirect.png"):
            return httpx.Response(
                302,
                headers={"location": "https://intranet.invalid/test.png"},
                request=request,
                extensions={"network_stream": stream},
            )
        data = files[Path(request.url.path).suffix.lower()]
        if request.url.path.endswith("bad.png"):
            data = b"not an image"
        return httpx.Response(200, content=data, request=request, extensions={"network_stream": stream})

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(httpx.Client, "send", send)
    return SimpleNamespace(
        parser=report.TextClassificationReport(str(folder)),
        client=client,
        get_object=get_object,
        calls=calls,
        config=config,
        files=files,
        folder=folder,
    )


def elements(resources, text):
    return [item for item in resources.parser.get_all_classified_data(text) if item["content"]]


@pytest.mark.parametrize("enabled", [False, True])
def test_report_destination_policy(resources, enabled):
    resources.config.return_value.value = f"allow_intranet_import: {enabled}"
    items = elements(resources, "https://intranet.invalid/test.png https://public.invalid/redirect.png")
    assert [i["type"] for i in items if i["type"] != "text"] == (["image", "image"] if enabled else [])
    assert [u.host for u in resources.calls] == (["10.1.2.3", "8.8.8.8", "10.1.2.3"] if enabled else ["8.8.8.8"])
    resources.config.assert_called_once()


@pytest.mark.parametrize("value", ['allow_intranet_import: "true"', "invalid: [", "", "allow_intranet_import: 1"])
def test_invalid_policy_denies_intranet(resources, value):
    resources.config.return_value.value = value
    assert elements(resources, "https://intranet.invalid/a.csv")[0]["content"] == "[资源加载失败]"
    assert not resources.calls


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/chart.png",
        "http://169.254.169.254/chart.png",
        "http://100.100.100.200/book.xlsx",
        "file:///local/data.csv",
        "/object/temporary/private.csv",
        "/bisheng/private.png",
        "/object/bisheng/knowledge/images/%2E%2E/other.png",
        "//other.invalid/table.xlsx",
    ],
)
def test_no_implicit_access_even_when_enabled(resources, url):
    resources.config.return_value.value = "allow_intranet_import: true"
    assert elements(resources, url) == [{"type": "text", "content": "[资源加载失败]"}]
    assert not resources.calls
    resources.get_object.assert_not_called()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_local_paths_are_not_file_grants(resources, tmp_path, suffix):
    local = tmp_path / ("local" + suffix)
    local.write_bytes(resources.files[suffix])
    link = resources.folder / ("link" + suffix)
    link.symlink_to(local)
    for path in (local, link):
        assert elements(resources, str(path)) == [{"type": "text", "content": "[资源加载失败]"}]
    assert not resources.calls
    resources.config.assert_not_called()


@pytest.mark.parametrize("prefix", ["", "/object", "/workspace/object", "https://share.invalid"])
def test_public_knowledge_image_and_cache(resources, prefix):
    url = f"{prefix}/bisheng/knowledge/images/1/2/photo.png"
    photo = elements(resources, f"![photo]({url})")[0]
    assert photo["type"] == "image"
    assert Path(photo["content"]).parent == resources.folder
    assert elements(resources, url)[0] == photo
    assert [u.host for u in resources.calls] == ["store.invalid"]
    resources.get_object.assert_not_called()
    resources.config.assert_not_called()


def test_storage_redirect_and_invalid_image_fall_back(resources):
    for path in ("/bisheng/tmp/images/redirect.png", "https://public.invalid/bad.png"):
        assert elements(resources, path)[0]["content"] == "[资源加载失败]"
    assert [u.host for u in resources.calls] == ["store.invalid", "8.8.8.8"]


@pytest.mark.parametrize("ext", ["xlsx", "csv", "png"])
def test_signed_upload_preserves_query_and_checks_signature(resources, ext):
    key = "uploads/1/2/my file." + ext
    signed = resources.client.presigned_get_object("temporary", key)
    relative = "/object" + signed.split("share.invalid")[1]
    result = elements(resources, relative)[0]
    assert result["type"] == ("image" if ext == "png" else "table")
    resources.get_object.assert_called_once_with("temporary", key, version_id=None)
    assert elements(resources, relative.replace("uploads", "changed"))[0]["content"] == "[资源加载失败]"
    resources.get_object.assert_called_once()
    assert not resources.calls


def test_report_node_real_docx_mixed_resources(resources, tmp_path):
    template = Document()
    values = {
        "input.summary": "**Summary**",
        "input.table": "https://public.invalid/table.csv",
        "code.output": resources.client.presigned_get_object("temporary", "generated/chart.xlsx"),
        "input.image": "![photo](/object/bisheng/knowledge/images/1/2/abc.png)",
        "input.blocked": str(tmp_path / "private.xlsx"),
        "input.end": "End of document",
    }
    for key in values:
        template.add_paragraph("{{Input|" + key + "}}")
    doc = BytesIO()
    template.save(doc)
    node = ReportNode.__new__(ReportNode)
    node._download_template = lambda: doc.getvalue()
    node.get_other_node_variable = values.__getitem__
    node._save_and_share_document = Mock(return_value="result")
    node._send_output_message = Mock()
    node._run("run")
    node._send_output_message.assert_called_once_with("run", "result")
    result = Document(BytesIO(node._save_and_share_document.call_args.args[0]))
    assert len(result.inline_shapes) == 1
    assert [table.cell(1, 0).text for table in result.tables] == ["Paris", "Tea"]
    text = " ".join(p.text for p in result.paragraphs)
    assert "Summary" in text and "[资源加载失败]" in text and "End of document" in text
    assert "private.xlsx" not in text


def test_inline_link_keeps_chinese_text_and_file_list(resources):
    items = elements(resources, "图见https://public.invalid/image.png\uff0c正文继续")
    assert [v["type"] for v in items] == ["text", "image", "text"]
    assert items[0]["content"] == "图见" and items[-1]["content"] == "\uff0c正文继续"
    signed = resources.client.presigned_get_object("temporary", "uploads/chart.png")
    assert [v["type"] for v in elements(resources, str([signed]))] == ["text", "image", "text"]
    resources.get_object.assert_called_once()


def test_markdown_cell_images_follow_report_policy(resources):
    text = "# 标题\n| 图片 | 说明 |\n| --- | --- |\n| ![a](https://public.invalid/a.png) | **重点** |\n| ![b](https://intranet.invalid/b.png) | 正文 |"
    items = elements(resources, text)
    assert items[0]["type"] == "heading"
    rows = next(v["content"] for v in items if v["type"] == "table")
    assert any(v["type"] == "image" for v in rows[1][0])
    assert any(v.get("bold") for v in rows[1][1])
    assert any(v["content"] == "[资源加载失败]" for v in rows[2][0])
    assert [u.host for u in resources.calls] == ["8.8.8.8"]
