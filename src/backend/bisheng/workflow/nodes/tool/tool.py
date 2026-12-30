import json
from typing import Any

from bisheng.citation.domain.services.citation_prompt_helper import (
    FetchedPageCitationRegistry,
    annotate_fetched_page_with_citation,
    annotate_web_results_with_citations,
    cache_citation_registry_items_sync,
    collect_web_citation_registry_items,
    is_web_citation_tool,
    is_web_fetch_tool,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng.tool.domain.services.image_runtime import is_image_tool
from bisheng.workflow.common.citation_keys import (
    WORKFLOW_CITATION_REGISTRY_ITEMS_KEY,
    WORKFLOW_SOURCE_DOCUMENTS_KEY,
)
from bisheng.workflow.nodes.base import BaseNode
from bisheng.workflow.nodes.prompt_template import PromptTemplateParser


class ToolNode(BaseNode):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tool_key = self.node_data.tool_key
        self._tool_info = GptsToolsDao.get_tool_by_tool_key(tool_key=self._tool_key)
        if not self._tool_info:
            raise Exception(f"Tools{self._tool_key}Does not exist")

        self._tool = None

    def _is_web_search_tool(self) -> bool:
        return is_web_citation_tool(self._tool) and not is_web_fetch_tool(self._tool)

    def _set_citation_items(self, citation_items: list) -> None:
        cache_citation_registry_items_sync(citation_items)
        self.graph_state.set_variable(self.id, WORKFLOW_SOURCE_DOCUMENTS_KEY, None)
        self.graph_state.set_variable(self.id, WORKFLOW_CITATION_REGISTRY_ITEMS_KEY, citation_items)

    def _annotate_web_fetch_output(self, output: Any) -> Any:
        output, citation_items = annotate_fetched_page_with_citation(output, FetchedPageCitationRegistry())
        if citation_items:
            self._set_citation_items(citation_items)
        return output

    def _annotate_web_search_output(self, output: Any) -> Any:
        if not isinstance(output, str):
            return output
        try:
            results = json.loads(output)
        except json.JSONDecodeError:
            return output
        if not isinstance(results, list):
            return output

        annotated_results = annotate_web_results_with_citations(results)
        self._set_citation_items(collect_web_citation_registry_items(annotated_results))
        return json.dumps(annotated_results, ensure_ascii=False)

    def _init_tool(self):
        if self._tool:
            return
        self._tool = ToolExecutor.init_by_tool_id_sync(
            tool_id=self._tool_info.id,
            app_id=self.workflow_id,
            app_name=self.workflow_name,
            app_type=ApplicationTypeEnum.WORKFLOW,
            user_id=self.user_id,
        )

    def _run(self, unique_id: str):
        self._init_tool()
        tool_input = self.parse_tool_input()
        if is_image_tool(self._tool) and ("image_refs" in self.node_params or "result_images" in self.node_params):
            from bisheng.workflow.nodes.tool.image_files import workflow_session

            session = workflow_session(self, tool_input.get("query", ""))
            if session.inputs:
                tool_input["image_refs"] = session.refs
            output = session.bind(self._tool).invoke(input=tool_input)
            if not session.results:
                raise ValueError("生图结果不可用，请检查工具运行记录。")
            return {"output": output, "result_images": session.results}
        output = self._tool.invoke(input=tool_input)
        if is_web_fetch_tool(self._tool):
            output = self._annotate_web_fetch_output(output)
        elif self._is_web_search_tool():
            output = self._annotate_web_search_output(output)
        return {"output": output}

    def parse_log(self, unique_id: str, result: dict) -> Any:
        if is_image_tool(self._tool):
            return [[{"key": "result_images", "value": len(result.get("result_images", [])), "type": "params"}]]
        tool_input = self.parse_tool_input()
        ret = [{"key": k, "value": v, "type": "params"} for k, v in tool_input.items()]
        ret.append({"key": "output", "value": result.get("output", ""), "type": "params"})
        return [ret]

    def parse_tool_input(self) -> dict:
        ret = {}
        for key, val in self.node_params.items():
            if key == "output" or (key in {"image_refs", "result_images"} and is_image_tool(self._tool)):
                continue
            new_val = self.parse_template_msg(val)
            if new_val == "" or new_val is None:
                continue
            ret[key] = new_val

        return ret

    def parse_template_msg(self, msg: str):
        msg_template = PromptTemplateParser(template=msg)
        variables = msg_template.extract()
        if len(variables) > 0:
            var_map = {}
            for one in variables:
                if is_image_tool(self._tool):
                    value = self.graph_state.get_variable_by_str(one)
                    if not isinstance(value, str) or one in self.graph_state._file_outputs:
                        raise ValueError("请将文件绑定到参考图，并使用文字作为提示词。")
                    var_map[one] = value
                else:
                    var_map[one] = self.get_other_node_variable(one)
            msg = msg_template.format(var_map)
        return msg
