import json
from abc import ABC, abstractmethod
from typing import Any
from uuid import uuid4

import requests
from langchain_community.utilities import BingSearchAPIWrapper
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field
from urllib3.util.url import parse_url

from bisheng_langchain.gpts.tools.bing_search.tool import BingSearchResults
from bisheng_langchain.utils.structured_output import StructuredOutputError, parse_data


class SearchInput(BaseModel):
    query: str = Field(description="Search query")


class SearchTool(ABC):
    # (connect, read) seconds. Without a timeout, a search endpoint that accepts
    # the connection but never answers (a common intranet proxy behaviour) blocks
    # the calling agent forever.
    request_timeout: tuple[float, float] = (10, 60)

    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs

    @staticmethod
    def _get_optional_str(kwargs: dict[str, Any], *keys: str) -> str | None:
        """Return the first non-empty string value from the provided keys."""
        for key in keys:
            value = kwargs.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
        return None

    def _requests(self, url: str, method: str, **kwargs):
        """Base requests method to handle GET and POST requests."""
        kwargs.setdefault("timeout", self.request_timeout)
        if method == "GET":
            response = requests.get(url, **kwargs)
        elif method == "POST":
            response = requests.post(url, **kwargs)
        else:
            raise ValueError("Unsupported HTTP method. Use 'GET' or 'POST'.")

        if response.status_code != 200:
            raise Exception(f"Request {url} failed: {response.status_code} - {response.text}")
        return response.json()

    # 抽象类
    @abstractmethod
    def _invoke(self, query: str, **kwargs) -> (str, list):
        raise NotImplementedError()

    def invoke(self, query: str, **kwargs) -> (str, list):
        """
        Invoke the search tool with the given query.
        returns
            - str: The search result as a string.
            - list: A list of search result link info.
        """

        # Here you would implement the actual search logic
        # For demonstration purposes, we'll just return a dummy response
        result = self._invoke(query, **kwargs)
        return json.dumps(result, ensure_ascii=False)

    @classmethod
    def normalize_result_item(
        cls,
        *,
        title: Any = None,
        snippet: Any = None,
        url: Any = None,
        source: Any = None,
        site_icon: Any = None,
        date_published: Any = None,
        item_id: Any = None,
    ) -> dict[str, Any]:
        """Normalize provider-specific search result fields into one protocol."""
        normalized_url = str(url or "").strip()
        normalized_source = str(source or "").strip() or cls.get_host_from_url(normalized_url) or ""
        return {
            "id": str(item_id or uuid4().hex[:8]),
            "title": str(title or "").strip() or None,
            "snippet": str(snippet or "").strip() or None,
            "url": normalized_url,
            "source": normalized_source or None,
            "siteIcon": str(site_icon or "").strip() or None,
            "datePublished": str(date_published or "").strip() or None,
        }

    @classmethod
    def get_host_from_url(cls, url: str) -> str:
        """Extract the host from a given URL."""
        if not url:
            return ""
        return parse_url(url).host

    @classmethod
    def init_search_tool(cls, name: str, *args, **kwargs) -> "SearchTool":
        """Initialize the search tool with the given name and arguments."""
        tool_class: dict = {
            "bing": BingSearch,
            "bocha": BoChaSearch,
            "jina": JinaDeepSearch,
            "serp": SerpSearch,
            "tavily": TavilySearch,
            "cloudsway": CloudswaySearch,
            "xiaosu": XiaosuSearch,
            "searXNG": SearXNGSearch,
            "deepseek": DeepSeekSearch,
            "custom": CustomSearch,
        }
        if name not in tool_class:
            raise ValueError(f"Tool {name} not found.")
        c = tool_class[name](*args, **kwargs)
        return c


class CustomSearch(SearchTool):
    """Custom search adapter with explicitly authorized outbound access."""

    def _invoke(self, query: str, **kwargs):
        from bisheng_langchain.gpts.tools.web_search.custom import build_request, execute_request, map_response

        request = build_request(self.kwargs.get("operation"), query, self.kwargs.get("api_key"))
        raw = execute_request(request)
        operation = self.kwargs.get("operation", {})
        if operation.get("version") == 2:
            from .openapi_request import read_openapi_response

            result = read_openapi_response(raw, operation, self.kwargs.get("api_key"))
            if operation.get("response_mode") == "raw":
                return result
            _, results = map_response(
                json.dumps(result).encode(),
                self.kwargs.get("mapping"),
                self.normalize_result_item,
                self.kwargs.get("api_key"),
            )
            return {"response": result, "web_results": results}
        _, results = map_response(
            raw, self.kwargs.get("mapping"), self.normalize_result_item, self.kwargs.get("api_key")
        )
        return results


class WebSearchTool(BaseTool):
    """web search tools."""

    name: str = "web_search"
    description: str = "使用 query 进行联网检索并返回结果。"
    args_schema: type[BaseModel] = SearchInput
    api_wrapper: SearchTool = Field(..., description="The search API wrapper to use for web search.")

    def _run(self, query: str, **kwargs) -> str:
        """Use the tool."""
        return self.api_wrapper.invoke(query, **kwargs)


class BingSearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url")

    def _invoke(self, query: str, **kwargs) -> (str, list):
        bingtool = BingSearchResults(
            api_wrapper=BingSearchAPIWrapper(bing_subscription_key=self.api_key, bing_search_url=self.base_url),
            num_results=10,
        )
        res = bingtool.invoke({"query": query})
        # BingSearchResults historically returns repr(list[dict]), not JSON.
        # Accept that data-only wire format without interpreting Python code.
        res = parse_data(res, python_literals=True)
        fields = {"id", "title", "link", "snippet", "thumbnail"}
        if type(res) not in (list,) or len(res) > 100:  # Accept only plain data containers.
            raise StructuredOutputError("Bing search output must be a bounded list of results")
        for result in res:
            if type(result) not in (dict,) or any(  # Reject custom container behavior.
                key in fields and value is not None and type(value) not in (str,)  # Protocol values are plain strings.
                for key, value in result.items()
            ):
                raise StructuredOutputError("Bing search result fields must contain text")
        web_list = []
        for index, result in enumerate(res):
            # 处理搜索结果
            web_list.append(
                self.normalize_result_item(
                    item_id=result.get("id") or result.get("link") or index,
                    title=result.get("title"),
                    url=result.get("link"),
                    snippet=result.get("snippet"),
                    site_icon=result.get("thumbnail"),
                    source=self.get_host_from_url(result.get("link")),
                )
            )
        return web_list


class BoChaSearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url") or "https://api.bochaai.com/v1/web-search"
        self.headers = {"Authorization": f"Bearer {self.api_key}"}

    def _invoke(self, query: str, **kwargs) -> (str, list):
        # Implement the search logic for BoCha here
        # For demonstration purposes, we'll just return a dummy response
        result = self._requests(
            self.base_url, method="POST", json={"query": query, "summary": True}, headers=self.headers
        )
        if result.get("code") != 200:
            raise Exception(f"BoCha Error: {result}")
        web_pages = result.get("data", {}).get("webPages", {}).get("value", [])
        web_list = []
        for index, item in enumerate(web_pages):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("id") or item.get("url") or index,
                    title=item.get("name"),
                    url=item.get("url"),
                    snippet=item.get("snippet"),
                    site_icon=item.get("siteIcon"),
                    source=item.get("siteName") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("datePublished") or item.get("dateLastCrawled"),
                )
            )
        return web_list


class JinaDeepSearch(SearchTool):
    # DeepSearch reasons over several fetches before it answers.
    request_timeout = (10, 300)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url") or "https://deepsearch.jina.ai/v1/chat/completions"
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}

    def _invoke(self, query: str, **kwargs) -> (str, list):
        req_data = {
            "model": "jina-deepsearch-v1",
            "messages": [
                {"role": "user", "content": query},
            ],
            "stream": False,
            "reasoning_effort": "low",
            "max_attempts": 1,
            "no_direct_answer": False,
        }
        result = self._requests(self.base_url, method="POST", json=req_data, headers=self.headers)

        choices = result.get("choices", [])
        web_list = []
        for index, item in enumerate(choices):
            item_message = item.get("message", {})
            for one_web in item_message.get("annotations", []):
                one_web_info = one_web.get("url_citation", {})
                web_list.append(
                    self.normalize_result_item(
                        item_id=one_web.get("url") or index,
                        title=one_web_info.get("title"),
                        url=one_web.get("url"),
                        snippet=one_web.get("exactQuote"),
                        source=self.get_host_from_url(one_web.get("url")),
                    )
                )
        return web_list


class SerpSearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.engine = kwargs.get("engine")
        self.base_url = self._get_optional_str(kwargs, "base_url") or "https://serpapi.com/search.json"

    def _invoke(self, query: str, **kwargs) -> (str, list):
        result = self._requests(
            self.base_url, method="GET", params={"q": query, "api_key": self.api_key, "engine": self.engine}
        )

        answer_result = result.get("organic_results", [])
        web_list = []
        for index, item in enumerate(answer_result):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("position") or item.get("link") or index,
                    title=item.get("title"),
                    url=item.get("link"),
                    snippet=item.get("snippet"),
                    site_icon=item.get("source_logo") or item.get("thumbnail"),
                    source=item.get("source") or self.get_host_from_url(item.get("link")),
                    date_published=item.get("date"),
                )
            )
        return web_list


class TavilySearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url") or "https://api.tavily.com/search"
        self.headers = {"Authorization": f"Bearer {self.api_key}"}

    def _invoke(self, query: str, **kwargs) -> (str, list):
        result = self._requests(self.base_url, method="POST", json={"query": query}, headers=self.headers)

        answers = result.get("results", [])

        web_list = []
        for index, item in enumerate(answers):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("id") or item.get("url") or index,
                    title=item.get("title"),
                    url=item.get("url"),
                    snippet=item.get("content"),
                    site_icon=item.get("favicon"),
                    source=item.get("source") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("published_date"),
                )
            )
        return web_list


class CloudswaySearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.endpoint = kwargs.get("endpoint")
        custom_base_url = self._get_optional_str(kwargs, "base_url")
        self.base_url = custom_base_url or f"https://searchapi.cloudsway.net/search/{self.endpoint}/smart"
        self.headers = {"Authorization": f"Bearer {self.api_key}"}

    def _invoke(self, query: str, **kwargs) -> (str, list):
        result = self._requests(self.base_url, method="GET", params={"q": query}, headers=self.headers)

        answers = result.get("webPages", {}).get("value", [])

        # parse result
        web_list = []
        for index, item in enumerate(answers):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("id") or item.get("url") or index,
                    title=item.get("name"),
                    url=item.get("url"),
                    snippet=item.get("snippet"),
                    site_icon=item.get("thumbnailUrl"),
                    source=item.get("siteName") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("datePublished") or item.get("dateLastCrawled"),
                )
            )
        return web_list


class XiaosuSearch(SearchTool):
    """小宿科技 (Xiaosu) smart search.

    Uses the fixed smart-search endpoint with the raw API key in Authorization:
    ``GET /api/search/smart``; hits are nested under ``webPages.value``.
    """

    default_base_url = "https://usearch.xiaosuai.com/api/search/smart"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url") or self.default_base_url
        self.headers = {
            "Authorization": str(self.api_key or ""),
            "Content-Type": "application/json",
        }

    def _invoke(self, query: str, **kwargs) -> (str, list):
        params = {
            "q": query,
            "count": 10,
            "snippetLength": "lite",
            "enableContent": "true",
            "contentType": "TEXT",
        }
        result = self._requests(self.base_url, method="GET", params=params, headers=self.headers)

        answers = result.get("webPages", {}).get("value", [])

        web_list = []
        for index, item in enumerate(answers):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("id") or item.get("url") or index,
                    title=item.get("name"),
                    url=item.get("url"),
                    # Keep the snippet: content is the whole page and would bloat
                    # the agent context; web_fetch covers full-text reads.
                    snippet=item.get("snippet"),
                    site_icon=item.get("logo"),
                    source=item.get("siteName") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("datePublished") or item.get("dateLastCrawled"),
                )
            )
        return web_list


class SearXNGSearch(SearchTool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        server_url = self._get_optional_str(kwargs, "server_url", "base_url")
        if not server_url:
            raise ValueError("SearXNG search requires 'server_url' or 'base_url'.")
        self.base_url = server_url.rstrip("/")

    def _invoke(self, query: str, **kwargs) -> (str, list):
        result = self._requests(f"{self.base_url}/search", method="GET", params={"q": query, "format": "json"})

        answers = result.get("results", [])

        web_list = []
        for index, item in enumerate(answers):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("id") or item.get("url") or index,
                    title=item.get("title"),
                    url=item.get("url"),
                    snippet=item.get("content"),
                    site_icon=item.get("thumbnail"),
                    source=item.get("engine") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("publishedDate"),
                )
            )
        return web_list


class DeepSeekSearch(SearchTool):
    """DeepSeek web search: https://api-docs.deepseek.com/zh-cn/guides/search/"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = kwargs.get("api_key")
        self.base_url = self._get_optional_str(kwargs, "base_url") or "https://api.deepseek.com/v1/tools/search"
        self.headers = {"Authorization": f"Bearer {self.api_key}"}

    def _invoke(self, query: str, **kwargs) -> (str, list):
        result = self._requests(self.base_url, method="POST", json={"query": query, "count": 10}, headers=self.headers)

        answers = result.get("results", [])

        web_list = []
        for index, item in enumerate(answers):
            web_list.append(
                self.normalize_result_item(
                    item_id=item.get("url") or index,
                    title=item.get("title"),
                    url=item.get("url"),
                    # The long `summary` opens with page headings and metadata, which fills
                    # the citation card; the short `snippet` is query-focused body text.
                    snippet=item.get("snippet") or item.get("summary"),
                    site_icon=item.get("site_icon"),
                    source=item.get("site_name") or self.get_host_from_url(item.get("url")),
                    date_published=item.get("date"),
                )
            )
        return web_list
