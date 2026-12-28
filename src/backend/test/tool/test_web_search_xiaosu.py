"""Xiaosu (小宿科技) provider contract.

Calls the smart-search endpoint with the raw API key in Authorization; the
response nests the hits under ``webPages.value``.
"""

import json
from unittest.mock import MagicMock, patch

from bisheng_langchain.gpts.tools.web_search import tool as web_search_tool
from bisheng_langchain.gpts.tools.web_search.tool import SearchTool


def _ok_response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    return response


def test_xiaosu_builds_the_reference_url_and_params():
    search = SearchTool.init_search_tool("xiaosu", api_key="k")
    payload = {
        "webPages": {
            "value": [
                {
                    "id": 1,
                    "name": "标题",
                    "url": "https://example.com/a",
                    "snippet": "摘要",
                    "datePublished": "2026-05-19T01:47:00.0000000",
                    "siteName": "示例站点",
                }
            ]
        }
    }

    with patch.object(web_search_tool.requests, "get", return_value=_ok_response(payload)) as call:
        raw = search.invoke("信托公司")

    assert call.call_args.args[0] == "https://usearch.xiaosuai.com/api/search/smart"
    kwargs = call.call_args.kwargs
    assert kwargs["headers"] == {"Authorization": "k", "Content-Type": "application/json"}
    assert kwargs["params"] == {
        "q": "信托公司",
        "count": 10,
        "snippetLength": "lite",
        "enableContent": "true",
        "contentType": "TEXT",
    }
    assert kwargs["timeout"] == (10, 60)

    items = json.loads(raw)
    assert items[0]["title"] == "标题"
    assert items[0]["url"] == "https://example.com/a"
    assert items[0]["snippet"] == "摘要"
    assert items[0]["source"] == "示例站点"
    assert items[0]["datePublished"] == "2026-05-19T01:47:00.0000000"


def test_xiaosu_honours_custom_base_url():
    search = SearchTool.init_search_tool(
        "xiaosu",
        api_key="k",
        base_url="https://search.example.com/api/search/smart",
    )

    with patch.object(web_search_tool.requests, "get", return_value=_ok_response({"webPages": {"value": []}})) as call:
        search.invoke("q")

    assert call.call_args.args[0] == "https://search.example.com/api/search/smart"
