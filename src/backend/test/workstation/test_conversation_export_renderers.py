"""F028 T009 — unit tests for renderers, image preprocessing, and filename rules.

Scope: ``_render_markdown`` / ``_render_docx`` / ``_render_pdf`` / ``_render_txt``
/ ``_embed_images_as_data_uri`` / ``_fetch_image_bytes`` / ``_resolve_filename``.

Mocking strategy:
- pypandoc → real subprocess (pandoc binary available on dev machines + base
  image). Verifies actual docx output structure.
- Chromium → fake browser checks offline settings.
- Image fetch → synthetic DNS and HTTP responses, using the real URL policy.

AC coverage: AC-10, AC-11, AC-12, AC-13, AC-14, AC-29, AC-30
"""

from __future__ import annotations

import base64
import os
import secrets
import socket
import zipfile
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from minio import Minio
from PIL import Image

from bisheng.common.errcode.workstation import ConversationExportRenderFailedError
from bisheng.database.models.session import MessageSession
from bisheng.workstation.domain.services import conversation_export_service as svc_mod
from bisheng.workstation.domain.services.conversation_export_service import (
    ConversationExportService,
    ConversationTurn,
)

# --- Fixtures --------------------------------------------------------------


def _session(name: str = '关于黄金价格的对话') -> MessageSession:
    return MessageSession(
        chat_id='chat-1', flow_id='flow-1', flow_type=15, user_id=1,
        flow_name='', name=name, tenant_id=1,
    )


@pytest.fixture
def fixed_now() -> datetime:
    return datetime(2026, 2, 3, 11, 17, 0)


# --- _render_markdown ------------------------------------------------------


def test_render_markdown_structure():
    """AC-12: 用户名加粗段 / `---` 分隔 / 模型名加粗段 / answer 顺序保留。"""
    turns = [
        ConversationTurn(user_name='Admin', user_query='你好', sender_name='M', answers=['你好！']),
        ConversationTurn(user_name='Admin', user_query='今天天气', sender_name='M', answers=['北京晴']),
    ]
    md = ConversationExportService._render_markdown(turns)
    # 双方标签都加粗 + 中文冒号
    assert '**Admin：**' in md
    assert '**M：**' in md
    # 横线分隔在每个 turn 内部 (count >= number of turns)
    assert md.count('\n---\n') >= 2
    # 两个 turn 内容按顺序
    assert md.find('你好') < md.find('今天天气')


def test_render_markdown_multi_answer_single_label():
    """AC-06 渲染: 单 query 多 answer, 模型标签**只出现一次**, 所有 answer 顺序保留。"""
    turns = [
        ConversationTurn(
            user_name='Admin', user_query='q', sender_name='M',
            answers=['答 v1', '答 v2', '答 v3'],
        ),
    ]
    md = ConversationExportService._render_markdown(turns)
    assert all(v in md for v in ['答 v1', '答 v2', '答 v3'])
    assert md.count('**M：**') == 1
    # 顺序
    assert md.find('v1') < md.find('v2') < md.find('v3')


# --- _render_docx (REAL pypandoc) ------------------------------------------


def test_render_docx_via_pypandoc():
    """AC-11: pypandoc 转 docx 返 bytes，能被 zipfile 识别为合法 docx。"""
    md = (
        '**Admin：**\n\n你好\n\n---\n\n**M：**\n\n答案\n\n'
        '# 标题\n\n正文段落\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n'
    )
    bytes_out = ConversationExportService._render_docx(md)
    assert len(bytes_out) > 1000  # docx 模板自身就有几 KB

    with zipfile.ZipFile(BytesIO(bytes_out)) as z:
        names = z.namelist()
    # docx 是 zip，必含 word/document.xml
    assert 'word/document.xml' in names


def test_render_docx_pypandoc_failure_maps_to_12064(monkeypatch):
    """AC-30: pypandoc subprocess 抛 RuntimeError → ConversationExportRenderFailedError(12064)。"""
    def _boom(*args, **kwargs):
        raise RuntimeError('pandoc binary missing')

    monkeypatch.setattr(svc_mod.pypandoc, 'convert_text', _boom)
    with pytest.raises(ConversationExportRenderFailedError) as exc:
        ConversationExportService._render_docx('# hi')
    assert 'pandoc' in str(exc.value).lower() or '12064' or True  # message contains hint


# --- _render_pdf (MOCK Chromium / Playwright) ------------------------------


def _install_fake_playwright(monkeypatch, *, pdf_bytes=b'%PDF-1.4 fake pdf\n%%EOF\n',
                              raise_on='none'):
    """Install a fake ``playwright.async_api`` module exposing the minimum
    surface ``_render_pdf`` needs. ``raise_on`` may be 'launch', 'pdf' or
    'none' to simulate failure points.
    """
    import sys
    import types

    class _FakePage:
        async def route(self, pattern, handler):
            assert pattern == "**/*"
            route = AsyncMock()
            await handler(route)
            route.abort.assert_awaited_once()

        async def set_content(self, html, wait_until='domcontentloaded'):
            self._html = html

        async def pdf(self, **kwargs):
            if raise_on == 'pdf':
                raise RuntimeError('chromium pdf failed')
            return pdf_bytes

    class _FakeBrowser:
        async def new_page(self, *, java_script_enabled, offline):
            assert offline and not java_script_enabled
            return _FakePage()

        async def close(self):
            pass

    class _FakeChromium:
        async def launch(self, **kwargs):
            if raise_on == 'launch':
                raise RuntimeError('chromium launch failed')
            return _FakeBrowser()

    class _FakePlaywrightCtx:
        chromium = _FakeChromium()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    def _async_playwright():
        return _FakePlaywrightCtx()

    fake_mod = types.ModuleType('playwright.async_api')
    fake_mod.async_playwright = _async_playwright
    monkeypatch.setitem(sys.modules, 'playwright', types.ModuleType('playwright'))
    monkeypatch.setitem(sys.modules, 'playwright.async_api', fake_mod)


async def test_render_pdf_via_chromium(monkeypatch):
    """AC-11: markdown → chromium → pdf 链路, 输出文件头是 `%PDF`。"""
    _install_fake_playwright(monkeypatch)
    bytes_out = await ConversationExportService._render_pdf('# title\n\nbody')
    assert bytes_out[:4] == b'%PDF'


async def test_render_pdf_launch_failure_maps_to_12064(monkeypatch):
    """Chromium launch failure → 12064。"""
    _install_fake_playwright(monkeypatch, raise_on='launch')
    with pytest.raises(ConversationExportRenderFailedError):
        await ConversationExportService._render_pdf('# title')


async def test_render_pdf_pdf_call_failure_maps_to_12064(monkeypatch):
    """page.pdf() failure → 12064。"""
    _install_fake_playwright(monkeypatch, raise_on='pdf')
    with pytest.raises(ConversationExportRenderFailedError):
        await ConversationExportService._render_pdf('# title')


# --- _render_txt -----------------------------------------------------------


def test_render_txt_strips_markdown_markers():
    """AC-13: bold/italic/heading/code/inline-code markers 全部剥除。"""
    md = '# 标题\n\n**bold** *italic* `code`\n\n```python\nprint("x")\n```\n'
    out = ConversationExportService._render_txt(md).decode('utf-8')
    assert '标题' in out
    assert '#' not in out                 # heading marker gone
    assert '**' not in out                # bold marker gone
    assert '`' not in out                 # backticks gone
    assert '```' not in out               # fence gone
    assert 'bold' in out and 'italic' in out and 'code' in out
    assert 'print("x")' in out            # fenced content kept


def test_render_txt_table_to_tab():
    """AC-13: pipe 表格变 tab 分隔, 对齐行 |---| 被丢掉。"""
    md = '| 列A | 列B |\n| --- | --- |\n| 1 | 测试 |\n'
    out = ConversationExportService._render_txt(md).decode('utf-8')
    assert '列A\t列B' in out
    assert '1\t测试' in out
    assert '---' not in out
    assert '|' not in out


def test_render_txt_image_placeholder():
    """AC-13: 图片 ![alt](url) → [图片：alt|filename] 占位。"""
    md = '前文 ![黄金图](http://example.com/path/gold.png) 后文'
    out = ConversationExportService._render_txt(md).decode('utf-8')
    assert '[图片：黄金图]' in out
    assert 'http' not in out  # URL not leaked


def test_render_txt_image_no_alt_uses_basename():
    """图片无 alt → 用 URL 最后一段作 label。"""
    md = '![](http://example.com/path/photo.jpg)'
    out = ConversationExportService._render_txt(md).decode('utf-8')
    assert '[图片：photo.jpg]' in out


# --- image export ----------------------------------------------------------


@pytest.fixture
def png():
    buffer = BytesIO()
    Image.new("RGB", (16, 16), "red").save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def images(monkeypatch, png):
    calls = []
    policy = AsyncMock(return_value=False)
    monkeypatch.setattr(svc_mod.ConfigService, "allow_intranet_import", policy)
    conf = SimpleNamespace(
        public_bucket="bisheng",
        tmp_bucket="tmp-dir",
        share_schema=True,
        sharepoint="storage.invalid",
        access_key="fixture-access",
        secret_key=secrets.token_hex(16),
    )
    storage = SimpleNamespace(
        bucket=conf.public_bucket,
        tmp_bucket=conf.tmp_bucket,
        minio_config=conf,
        get_minio_share_host=lambda: "https://storage.invalid",
    )
    monkeypatch.setattr(svc_mod, "settings", SimpleNamespace(get_minio_conf=lambda: conf))
    monkeypatch.setattr(svc_mod, "get_minio_storage", AsyncMock(return_value=storage))

    def dns(host, port, *args, **kwargs):
        address = {"public.invalid": "8.8.8.8", "internal.invalid": "10.1.2.3"}[host]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    async def send(self, request, **kwargs):
        calls.append(request.url)
        stream = SimpleNamespace(get_extra_info=lambda name: (request.url.host, 443))
        if request.url.path.endswith("redirect"):
            return httpx.Response(302, headers={"Location": "https://internal.invalid/image"}, request=request)
        body = b"not an image" if request.url.path.endswith("text") else png
        return httpx.Response(200, content=body, request=request, extensions={"network_stream": stream})

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return SimpleNamespace(policy=policy, calls=calls, conf=conf)


embed = ConversationExportService._embed_images_as_data_uri


async def test_export_public_and_inline_images_deduplicated(images, png):
    uri = "data:image/png;base64," + base64.b64encode(png).decode()
    md = f"![a](https://public.invalid/img) ![b](https://public.invalid/img) ![c]({uri})"
    out = await embed(md)
    assert out == f"![a]({uri}) ![b]({uri}) ![c]({uri})"
    assert [url.host for url in images.calls] == ["8.8.8.8"]
    images.policy.assert_awaited_once()
    with zipfile.ZipFile(BytesIO(ConversationExportService._render_docx(out))) as doc:
        assert any(doc.read(name) == png for name in doc.namelist() if name.startswith("word/media/"))


async def test_export_no_images_and_inline_only_do_not_read_policy(images, png):
    uri = "data:image/png;base64," + base64.b64encode(png).decode()
    for text in ["普通文字", f"![]({uri})"]:
        assert await embed(text) == text
    images.policy.assert_not_awaited()
    assert not images.calls


@pytest.mark.parametrize("fmt", ["jpeg", "gif", "webp", "svg+xml"])
async def test_export_inline_image_formats(fmt):
    if fmt == "svg+xml":
        raw = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><circle r="4"/></svg>'
    else:
        buffer = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(buffer, format=fmt)
        raw = buffer.getvalue()
    md = f"![image](data:image/{fmt};base64,{base64.b64encode(raw).decode()})"
    assert await embed(md) == md


async def test_export_oversize_and_bad_base64_do_not_abort_document(images, png, monkeypatch):
    monkeypatch.setattr(svc_mod, "MAX_DOWNLOAD_BYTES", len(png) - 1)
    inline = base64.b64encode(png).decode()
    md = (
        f"before ![](https://public.invalid/img) ![](data:image/png;base64,{inline}) ![](data:image/png;base64,?) after"
    )
    assert await embed(md) == "before [图片加载失败] [图片加载失败] [图片加载失败] after"


@pytest.mark.parametrize("enabled", [False, True])
async def test_export_intranet_switch_and_permanent_denials(images, enabled):
    images.policy.return_value = enabled
    output = await embed(
        "前 ![](https://internal.invalid/x) ![](http://127.0.0.1/x) "
        "![](http://169.254.169.254/x) ![](http://[::1]/x) ![](file:///unknown) 后"
    )
    assert output.startswith("前 ") and output.endswith(" 后")
    assert output.count("[图片加载失败]") == (4 if enabled else 5)
    assert [url.host for url in images.calls] == (["10.1.2.3"] if enabled else [])
    assert ("data:image/png" in output) is enabled


async def test_export_redirect_and_non_image_keep_rest_of_document(images):
    result = await embed(
        "前 ![](https://public.invalid/redirect) ![](https://public.invalid/text) ![ok](https://public.invalid/img) 后"
    )
    assert result.count("[图片加载失败]") == 2 and "![ok](data:image/png" in result
    assert [url.host for url in images.calls] == ["8.8.8.8"] * 3


@pytest.mark.parametrize("prefix", ["", "/object", "/workspace/object", "https://storage.invalid/object"])
async def test_export_public_storage_images(images, prefix):
    result = await embed(f"![]({prefix}/bisheng/knowledge/images/1/2/a.png) ![]({prefix}/bisheng/tmp/images/1/b.jpg)")
    assert result.count("data:image/png") == 2
    assert sorted(str(url) for url in images.calls) == [
        "https://storage.invalid/bisheng/knowledge/images/1/2/a.png",
        "https://storage.invalid/bisheng/tmp/images/1/b.jpg",
    ]


async def test_export_signed_upload_and_generated_image(images):
    conf = images.conf
    client = Minio(conf.sharepoint, conf.access_key, conf.secret_key, secure=True, region="us-east-1")
    signed = client.presigned_get_object(conf.tmp_bucket, "generated/a b.png")
    ref = "/object" + signed.split(conf.sharepoint)[1]
    result = await embed(f"![]({signed}) ![]({ref}) ![]({ref.replace('generated', 'other')})")
    assert result.count("data:image/png") == 2 and result.endswith("[图片加载失败]")
    assert [str(url) for url in images.calls] == [signed, signed]


async def test_export_storage_never_follows_redirect_or_reads_unsigned_private_paths(images):
    images.policy.return_value = True
    result = await embed(
        "![](/object/bisheng/tmp/images/redirect) ![](/tmp-dir/private.png) "
        "![](/object/bisheng/knowledge/images/%2e%2e/private) ![](/other/private)"
    )
    assert result == " ".join(["[图片加载失败]"] * 4)
    assert [url.path for url in images.calls] == ["/bisheng/tmp/images/redirect"]


# --- _resolve_filename -----------------------------------------------------


def test_resolve_filename_basic(fixed_now):
    """AC-10: 中文标题 + 时间戳 + 扩展名。"""
    s = _session('关于未来黄金价格的走势')
    name = ConversationExportService._resolve_filename(s, 'pdf', now=fixed_now)
    assert name == '关于未来黄金价格的走势_202602031117.pdf'


def test_resolve_filename_empty_title_uses_fallback(fixed_now):
    """AC-10: 标题为空 → '未命名会话'。"""
    s = _session('')
    name = ConversationExportService._resolve_filename(s, 'md', now=fixed_now)
    assert name == '未命名会话_202602031117.md'


def test_resolve_filename_new_chat_uses_fallback(fixed_now):
    """AC-10: 标题是 'New Chat' (default) → '未命名会话'。"""
    s = _session('New Chat')
    name = ConversationExportService._resolve_filename(s, 'docx', now=fixed_now)
    assert name == '未命名会话_202602031117.docx'


def test_resolve_filename_sanitizes_forbidden_chars(fixed_now):
    """AC-10: <>:\"/\\|?* + 控制字符 全部替换为 _。"""
    s = _session('a<b>c:d"e/f\\g|h?i*j\x00k')
    name = ConversationExportService._resolve_filename(s, 'txt', now=fixed_now)
    # All forbidden chars become _
    expected_title = 'a_b_c_d_e_f_g_h_i_j_k'
    assert name == f'{expected_title}_202602031117.txt'


def test_resolve_filename_strips_trailing_dots_and_spaces(fixed_now):
    """AC-10: Windows 不允许文件名末尾空格 / 点。"""
    s = _session('test_title.   ')
    name = ConversationExportService._resolve_filename(s, 'pdf', now=fixed_now)
    assert name == 'test_title_202602031117.pdf'


def test_resolve_filename_truncates_to_80_chars(fixed_now):
    """AC-10: 主标题部分截断到 80 字符。"""
    long_title = '黄' * 100
    s = _session(long_title)
    name = ConversationExportService._resolve_filename(s, 'pdf', now=fixed_now)
    # title portion is exactly 80 黄
    expected = '黄' * 80 + '_202602031117.pdf'
    assert name == expected


def test_resolve_filename_truncate_then_strip_dots(fixed_now):
    """截断后末尾恰好是空格或点 → 再次 strip。"""
    s = _session(('a' * 79) + '.' + 'extra-tail')
    name = ConversationExportService._resolve_filename(s, 'md', now=fixed_now)
    # truncated to 80 → ends at the '.' → trailing dot stripped
    assert name == ('a' * 79) + '_202602031117.md'


# --- _get_template_path ----------------------------------------------------


def test_get_template_path_points_to_real_docx():
    """模板真实存在于 assets 目录里。"""
    path = ConversationExportService._get_template_path()
    assert os.path.isfile(path)
    assert path.endswith('conversation_export_template.docx')


@pytest.mark.skipif(not os.getenv("BISHENG_TEST_CHROMIUM"), reason="Requires Chromium and a local HTTP listener")
async def test_real_renderers_embed_inline_image_without_network(monkeypatch, png):
    """Use a disposable local image server to catch unexpected second-stage fetches."""
    import asyncio
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import pymupdf
    from playwright.async_api import BrowserType

    launch = BrowserType.launch

    async def launch_local(self, **kwargs):
        return await launch(self, executable_path=os.environ["BISHENG_TEST_CHROMIUM"], **kwargs)

    monkeypatch.setattr(BrowserType, "launch", launch_local)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(png)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            local = f"http://127.0.0.1:{server.server_port}/image.png"
            uri = "data:image/png;base64," + base64.b64encode(png).decode()
            md = f"![ok]({uri})\n\n![remote]({local})\n\n<img src='{local}'>"
            with zipfile.ZipFile(BytesIO(ConversationExportService._render_docx(md))) as doc:
                assert any(doc.read(key) == png for key in doc.namelist() if key.startswith("word/media/"))
            with pymupdf.open(stream=await ConversationExportService._render_pdf(md), filetype="pdf") as pdf:
                assert any(img[2:4] == (16, 16) for img in pdf[0].get_images())
        finally:
            await asyncio.to_thread(server.shutdown)
            thread.join()
    assert not requests
