"""Image originals are read from the run's trusted workspace, never model paths."""

from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationError


def _source(index, content):
    return {
        "original_filename": f"图{index}.jpg",
        "file_id": str(index),
        "raw_workspace_path": f"/uploads/{index}.jpg",
        "image_content_hash": sha256(content).hexdigest(),
    }


def test_workspace_sources_and_batch_publication():
    from bisheng.linsight.domain.services.image_files import workspace_session

    entries = [_source(2, b"blue"), _source(1, b"red")]
    objects = {"uploads/2.jpg": b"blue", "uploads/1.jpg": b"red"}
    backend = Mock(_minio_get_sync=objects.get)
    session = workspace_session(backend, entries, user_id=4, tenant_id=3, scope="run")
    assert list(session._read(session.refs)) == [b"blue", b"red"]
    objects["uploads/1.jpg"] = b"replaced"
    with pytest.raises(ImageGenerationError, match="图 2"):
        list(session._read(session.refs))
    files = session.publish("abc", [(b"png", "image/png"), (b"jpeg", "image/jpeg")])
    assert [f["file_name"] for f in files] == ["image_abc_001.png", "image_abc_002.jpg"]
    assert backend.notify_output_file.call_count == 2
    assert all(c.args[0].startswith("output/") for c in backend.notify_output_file.call_args_list)
    assert backend._cache_write.call_count == 2


def test_invalid_workspace_file_or_aborted_publication_never_delivers():
    from bisheng.linsight.domain.services.image_files import workspace_session

    backend = Mock()
    backend._minio_put_sync.side_effect = [None, OSError()]
    entries = [_source(1, b"abc")]
    entries[0]["raw_workspace_path"] = "/uploads/../other/examples.jpg"
    session = workspace_session(backend, entries, user_id=4, tenant_id=3, scope="run")
    with pytest.raises(ImageGenerationError):
        list(session._read(session.refs))
    backend._minio_get_sync.assert_not_called()
    with pytest.raises(OSError):
        session.publish("abc", [(b"png", "image/png"), (b"jpeg", "image/jpeg")])
    backend.notify_output_file.assert_not_called()
    backend.minio.remove_object_sync.assert_called_once()


def test_assistant_history_is_selected_only_on_clear_request_and_limited_to_batch():
    from bisheng.assistant.domain.services.image_files import assistant_session

    path = "output/image_abc_001.png"
    row = SimpleNamespace(role="output", content_hash=sha256(b"original").hexdigest(), id="a", relative_path=path)
    backend = Mock(committed={path: row}, writes={})
    backend._materialize.return_value = b"original"
    run = SimpleNamespace(tenant_id=1, run_id="run", workspace_id="workspace", batch_key="A")
    old = assistant_session(run, backend, 7, [], "将刚才的海报改成竖版")
    assert list(old._read(old.refs)) == [b"original"]
    assert assistant_session(run, backend, 7, [], "画雪山日出").refs == []
    assert assistant_session(run, backend, 7, [], "修改刚才的文件标题").refs == []
    run.batch_key = "B"
    other = assistant_session(run, backend, 7, [], "继续修改刚才的图")
    with pytest.raises(ImageGenerationError):
        list(other._read(old.refs))
    backend.committed["output/image_abc_002.png"] = row
    assert assistant_session(run, backend, 7, [], "继续修改刚才的图").unavailable


def test_assistant_selects_latest_run_instead_of_path_order():
    from datetime import datetime

    from bisheng.assistant.domain.services.image_files import assistant_session

    older = SimpleNamespace(role="output", update_time=datetime(2026, 12, 29), last_run_id="old", content_hash="")
    latest = SimpleNamespace(role="output", update_time=datetime(2026, 12, 30), last_run_id="new", content_hash="")
    backend = Mock(writes={}, committed={"output/image_a_001.png": latest, "output/image_z_001.png": older})
    run = SimpleNamespace(tenant_id=1, run_id="run", workspace_id="workspace", batch_key="A")
    session = assistant_session(run, backend, 1, [], "将刚才的图改成竖版")
    assert [item.name for item in session.inputs] == ["image_a_001.png"]
    backend.committed["output/image_a_002.png"] = SimpleNamespace(
        role="output", update_time=datetime(2026, 12, 30, 0, 0, 1), last_run_id="new", content_hash=""
    )
    assert assistant_session(run, backend, 1, [], "将刚才的图改成竖版").unavailable


async def test_research_delivery_preserves_provider_order_and_refuses_partial_upload(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from bisheng.linsight.domain import utils

    items = []
    for i in (2, 1):
        name = f"image_{'1' * 32}_{i:03d}.png"
        file = tmp_path / name
        file.write_bytes(b"\x89PNG\r\n\x1a\n")
        items.append(
            {
                "file_name": name,
                "file_path": str(file),
                "rel_path": "output/" + name,
                "file_md5": "a",
                "file_id": str(i),
                "mtime": i,
            }
        )
    storage = SimpleNamespace(bucket="chat", put_object=AsyncMock())
    monkeypatch.setattr(utils, "get_minio_storage", AsyncMock(return_value=storage))
    session = SimpleNamespace(id="session")
    result = await utils.get_final_result_file(session, items)
    assert [item["file_id"] for item in result] == ["1", "2"]
    storage.put_object.side_effect = [None, OSError("storage")]
    with pytest.raises(ImageGenerationError):
        await utils.get_final_result_file(session, items)


async def test_conversation_selection_uses_owned_stable_copy_and_most_recent_version(monkeypatch):
    import json
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from bisheng.workstation.domain.services import image_files

    owner = SimpleNamespace(chat_id="chat", tenant_id=2, user_id=5)
    answer = {
        "file_name": "海报.png",
        "file_id": "stable",
        "object_name": "chat/5/answers/run/img.png",
        "workspace_file_id": "live",
    }
    rows = [SimpleNamespace(is_bot=True, files=json.dumps([answer]))]
    monkeypatch.setattr(image_files.ChatSessionService, "_own_conversation_or_raise", AsyncMock(return_value=owner))
    monkeypatch.setattr(image_files.WorkflowFileRepository, "attachment_messages", AsyncMock(return_value=rows))
    storage = SimpleNamespace(get_share_link=AsyncMock(return_value="/signed"))
    monkeypatch.setattr(image_files, "get_minio_storage", AsyncMock(return_value=storage))
    version = SimpleNamespace(
        id="v",
        session_id="chat",
        user_id=5,
        output_result={
            "final_files": [
                {"file_name": "成图.jpg", "file_id": "result", "file_url": "linsight/final_result/v/result.jpg"}
            ]
        },
        files=[{"original_filename": "商品.png", "file_id": "source", "original_file_path": "linsight/v/source.png"}],
    )
    monkeypatch.setattr(image_files.LinsightSessionVersionDao, "get_by_id", AsyncMock(return_value=version))
    request = SimpleNamespace(
        files=[
            {"file_id": "first", "file_name": "a.jpg"},
            {"workspace_file_id": "stable", "file_name": "海报.png", "object_name": "private/caller-key"},
            {"workspace_file_id": "source", "workspace_version_id": "v"},
            {"workspace_file_id": "result", "workspace_version_id": "v"},
        ],
        text="换背景",
    )
    await image_files.resolve_image_selections(request, owner, owner)
    assert request.files[0]["file_id"] == "first"
    assert [item["file_name"] for item in request.files[1:]] == ["海报.png", "商品.png", "成图.jpg"]
    assert [call.args[0] for call in storage.get_share_link.call_args_list] == [
        answer["object_name"],
        "linsight/v/source.png",
        "linsight/final_result/v/result.jpg",
    ]
    request.files = [{"workspace_file_id": "stable", "file_name": "伪造名称.jpg"}]
    with pytest.raises(HTTPException):
        await image_files.resolve_image_selections(request, owner, owner)
    version.session_id = "another-chat"
    request.files = [{"workspace_file_id": "result", "workspace_version_id": "v"}]
    with pytest.raises(HTTPException):
        await image_files.resolve_image_selections(request, owner, owner)
    request.files = []
    request.text = "画雪山日出"
    await image_files.resolve_image_selections(request, owner, owner)
    assert not request.files
    request.text = "将刚才的海报改成竖版"
    await image_files.resolve_image_selections(request, owner, owner)
    assert request.files[0]["object_name"] == answer["object_name"]
    source = {"file_name": "商品.png", "file_id": "orig", "object_name": "chat/5/source.png"}
    rows.insert(0, SimpleNamespace(is_bot=False, files=json.dumps([source])))
    rows.append(SimpleNamespace(is_bot=False, files=json.dumps(request.files)))
    request.files = []
    request.text = "用原来的商品图重新做"
    await image_files.resolve_image_selections(request, owner, owner)
    assert request.files[0]["object_name"] == source["object_name"]
    request.text = "将刚才的海报改成竖版"
    rows.append(SimpleNamespace(is_bot=True, files=json.dumps([answer, answer])))
    request.files = []
    await image_files.resolve_image_selections(request, owner, owner)
    assert not request.files
    rows.append(SimpleNamespace(is_bot=True, files=json.dumps([{**answer, "object_name": "chat/5/other.png"}])))
    request.files = [{"workspace_file_id": "stable"}]
    with pytest.raises(HTTPException):
        await image_files.resolve_image_selections(request, owner, owner)
    version.session_id = "chat"
    version.output_result["final_files"][0]["file_url"] = "linsight/final_result/v/../other.png"
    request.files = [{"workspace_file_id": "result", "workspace_version_id": "v"}]
    with pytest.raises(HTTPException):
        await image_files.resolve_image_selections(request, owner, owner)
    rows.clear()
    monkeypatch.setattr(
        image_files.LinsightSessionVersionDao, "get_session_versions_by_session_id", AsyncMock(return_value=[version])
    )
    request.text = "用原来的商品图重新做"
    request.files = []
    await image_files.resolve_image_selections(request, owner, owner)
    assert request.files[0]["object_name"] == "linsight/v/source.png"
    version.output_result["final_files"] = [
        {"file_name": "商品.png", "file_id": "source", "file_url": "linsight/final_result/v/source.png"}
    ]
    request.files = [{"workspace_file_id": "source", "workspace_version_id": "v"}]
    with pytest.raises(HTTPException):
        await image_files.resolve_image_selections(request, owner, owner)


@pytest.mark.parametrize("as_markdown", [True, False])
async def test_ingestion_captures_original_not_ocr_or_stale_cache(as_markdown):
    from bisheng.linsight.domain.services.image_files import workspace_session
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl
    from test.linsight.test_workbench_attachments import FakeMinio

    storage = FakeMinio()
    storage.store[(storage.bucket, "source.png")] = b"original"
    storage.store[(storage.bucket, "ocr.md")] = b"ocr"
    item = {
        "file_id": "a",
        "original_filename": "source.png",
        "markdown_file_path": "ocr.md" if as_markdown else "source.png",
        "original_file_path": "source.png",
    }
    await LinsightWorkbenchImpl._write_attachment_to_workspace(
        item, "chat", storage, as_markdown=as_markdown, used_names=set()
    )
    if not as_markdown:
        item["raw_workspace_path"] = item["workspace_path"]
    backend = Mock(_minio_get_sync=lambda path: storage.store[(storage.bucket, "workspace/chat/" + path)])
    session = workspace_session(backend, [item], user_id=4, tenant_id=2, scope="run")
    assert list(session._read(session.refs)) == [b"original"]


@pytest.mark.parametrize(
    "question",
    [
        "请描述这张图",
        "请解读画面",
        "请描述海报中的商品",
        "只提取图片文字",
        "将这张图换背景",
        "将图1和图3合成",
        "把第三张改成蓝色",
    ],
)
def test_no_charge_for_recognition_or_ambiguous_selection(question):
    from bisheng.linsight.domain.services.image_files import workspace_session

    session = workspace_session(
        Mock(), [_source(1, b"a"), _source(2, b"b")], user_id=2, tenant_id=4, scope="run", text=question
    )
    assert session.unavailable


async def test_assistant_does_not_resubmit_embedded_images_from_history():
    from unittest.mock import AsyncMock

    from langchain_core.messages import AIMessage, HumanMessage

    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService

    image = HumanMessage(content=[{"type": "image_url", "image_url": {"url": "a"}}])
    history = [image, AIMessage(content="完成"), HumanMessage(content="画一只猫")]
    service = Mock(openai_content=AsyncMock(return_value=("图片", [{"file_name": "a.png"}])))
    _, files = await AssistantRuntimeService._image_inputs(history, service, False)
    assert files == []


def test_assistant_rejects_reselected_file_after_version_changed():
    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
    from bisheng.common.errcode.assistant import AssistantAttachmentInvalidError

    row = SimpleNamespace(role="input", id="photo", content_hash="changed")
    backend = Mock(committed={"uploads/a/photo.png": row}, writes={})
    with pytest.raises(AssistantAttachmentInvalidError):
        AssistantRuntimeService._input_files([{"file_id": "photo", "content_hash": "original"}], backend)


def test_assistant_reselecting_generated_file_does_not_replace_original():
    from bisheng.assistant.domain.services.image_files import assistant_session

    original = SimpleNamespace(role="input", content_hash="orig", update_time=1)
    generated = SimpleNamespace(role="output", content_hash="gen", update_time=2)
    copied = SimpleNamespace(role="input", content_hash="gen", update_time=3)
    backend = Mock(
        committed={
            "uploads/a/product.png": original,
            "output/image_x_001.png": generated,
            "uploads/b/image_x_001.png": copied,
        },
        writes={},
    )
    run = SimpleNamespace(tenant_id=1, run_id="run", workspace_id="workspace", batch_key="A")
    session = assistant_session(run, backend, 1, [], "用原来的商品图重新做")
    assert [src.name for src in session.inputs] == ["product.png"]


def test_explicit_count_never_falls_back_to_partial_input():
    from bisheng.linsight.domain.services.image_files import workspace_session

    for n, text, unavailable in [
        (1, "请把这两张图合成一张海报", True),
        (2, "请把这两张图合成一张海报", False),
        (0, "请画两张图", False),
    ]:
        session = workspace_session(
            Mock(), [_source(i, b"a") for i in range(n)], user_id=2, tenant_id=4, scope="run", text=text
        )
        assert session.unavailable is unavailable


def test_direct_attachment_name_alias_preserves_original_order():
    from bisheng.linsight.domain.services.image_files import workspace_session

    first = _source(1, b"a")
    first["name"] = first.pop("original_filename")
    session = workspace_session(Mock(), [first, _source(2, b"b")], user_id=2, tenant_id=4, scope="run")
    assert [src.name for src in session.inputs] == ["图1.jpg", "图2.jpg"]
