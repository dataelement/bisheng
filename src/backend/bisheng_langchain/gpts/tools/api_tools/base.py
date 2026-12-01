from typing import Any, Dict, Tuple, Type, Union, Optional, List

from langchain_core.tools import BaseTool, Tool
from loguru import logger
from pydantic import ConfigDict, model_validator, BaseModel, Field

from bisheng_langchain.utils.requests import Requests, RequestsWrapper


class ApiArg(BaseModel):
    query: str = Field(description='query to look up in this tool')


class MultArgsSchemaTool(Tool):

    def _to_args_and_kwargs(self, tool_input: Union[str, Dict], tool_call_id: Optional[str]) -> Tuple[Tuple, Dict]:
        # For backwards compatibility, if run_input is a string,
        # pass as a positional argument.
        if isinstance(tool_input, str):
            return (tool_input,), {}
        else:
            return (), tool_input


# Total HTTP timeout for API tools. zhgyl advisors wrap upstream fetches of up
# to 75s (customs, transport), so keep this above that.
DEFAULT_REQUEST_TIMEOUT = 90


class APIToolBase(BaseModel):
    """Manage tianyancha company client."""

    client: Any = Field(default=None, exclude=True)  #: :meta private:
    async_client: Any = Field(default=None, exclude=True)  #: :meta private:
    headers: Dict[str, Any] = {}
    request_timeout: int = DEFAULT_REQUEST_TIMEOUT
    url: str = None
    params: Dict[str, Any] = {}
    input_key: str = 'keyword'
    proxy: Optional[str] = None
    args_schema: Type[BaseModel] = ApiArg
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode='before')
    @classmethod
    def validate_environment(cls, values: Dict) -> Dict:
        """Validate that api key and python package exists in environment."""
        timeout = values.get('request_timeout', DEFAULT_REQUEST_TIMEOUT)
        if not values.get('client'):
            values['client'] = Requests(headers=values.get('headers'), request_timeout=timeout,
                                        proxy=values.get('proxy'))
        if not values.get('async_client'):
            values['async_client'] = RequestsWrapper(headers=values.get('headers'),
                                                     proxy=values.get('proxy'),
                                                     request_timeout=timeout)
        return values

    def run(self, query: str, **kwargs) -> str:
        """Run query through api and parse result."""
        if query:
            self.params[self.input_key] = query
        if kwargs:
            self.params.update(kwargs)
        if self.params:
            param = '&'.join([f'{k}={v}' for k, v in self.params.items()])
            url = self.url + '?' + param if '?' not in self.url else self.url + '&' + param
        else:
            url = self.url
        logger.info('api_call url={}', url)
        resp = self.client.get(url)
        if resp.status_code != 200:
            logger.info('api_call_fail res={}', resp.text)
        return resp.text[:10000]

    async def arun(self, query: str, **kwargs) -> str:
        """Run query through api and parse result."""
        if query:
            self.params[self.input_key] = query
        if kwargs:
            self.params.update(kwargs)
        if self.params:
            param = '&'.join([f'{k}={v}' for k, v in self.params.items()])
            url = self.url + '?' + param if '?' not in self.url else self.url + '&' + param
        else:
            url = self.url
        logger.info('api_call url={}', url)
        resp = await self.async_client.aget(url)
        logger.info(resp[:10000])
        return resp[:10000]

    @classmethod
    def get_api_tool(cls, name, **kwargs: Any) -> BaseTool:
        attr_name = name.split('_', 1)[-1]
        class_method = getattr(cls, attr_name)

        return MultArgsSchemaTool(name=name,
                                  description=class_method.__doc__,
                                  func=class_method(**kwargs).run,
                                  coroutine=class_method(**kwargs).arun,
                                  args_schema=class_method(**kwargs).args_schema)
