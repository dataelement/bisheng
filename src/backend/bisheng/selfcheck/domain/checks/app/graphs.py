# ruff: noqa: RUF001
"""Minimal workflow graphs the self-check runs, in the shape the builder saves (cut from database/data/template.json)."""

from itertools import pairwise

INPUT_ID = "input_1"
LLM_ID = "llm_1"
RAG_ID = "rag_1"
AGENT_ID = "agent_1"
USER_INPUT = f"{INPUT_ID}.user_input"
# Form fields of the temp knowledge base graph. Only a form file field can ingest to a temp knowledge
# base: the dialog input offers extract_text / keep_raw only and never exposes dialog_files.
FORM_QUESTION = "question"
FORM_FILE = "kb_file"


def _node(node_id: str, node_type: str, group_params: list, **data) -> dict:
    return {
        "id": node_id,
        "type": "flowNode",
        "position": {"x": 0, "y": 0},
        "data": {"id": node_id, "type": node_type, "name": node_id, "group_params": group_params, **data},
    }


def _edge(source: str, target: str) -> dict:
    return {
        "id": f"xy-edge__{source}right_handle-{target}left_handle",
        "type": "customEdge",
        "source": source,
        "target": target,
        "sourceHandle": "right_handle",
        "targetHandle": "left_handle",
    }


def start_node() -> dict:
    return _node(
        "start_1",
        "start",
        [
            {
                "name": "开场引导",
                "params": [{"key": "guide_word", "value": ""}, {"key": "guide_question", "value": []}],
            },
            {
                "name": "全局变量",
                "params": [
                    {"key": "user_info", "type": "var", "value": "", "global": "key"},
                    {"key": "current_time", "type": "var", "value": "", "global": "key"},
                    {"key": "chat_history", "type": "chat_history_num", "value": 10, "global": "key"},
                    {"key": "preset_question", "type": "input_list", "value": [], "global": "item:input_list"},
                    {"key": "custom_variables", "type": "global_var", "value": [], "global": "item:input_list"},
                ],
            },
        ],
        v=3,
    )


def input_node() -> dict:
    tab = "dialog_input"
    return _node(
        INPUT_ID,
        "input",
        [
            {"name": "接收文本", "params": [{"key": "user_input", "tab": tab, "type": "var", "global": "key"}]},
            {
                "name": "",
                "groupKey": "inputfile",
                "params": [
                    {"key": "user_input_file", "tab": tab, "value": True, "groupTitle": True},
                    {"key": "file_parse_mode", "tab": tab, "type": "select_parsemode", "value": "extract_text"},
                    {"key": "dialog_files_content", "tab": tab, "type": "var", "global": "key"},
                    {"key": "dialog_files_content_size", "tab": tab, "type": "char_number", "value": 15000},
                    {"key": "dialog_file_accept", "tab": tab, "type": "select_fileaccept", "value": "all"},
                    {"key": "dialog_image_files", "tab": tab, "type": "var", "global": "key"},
                    {"key": "dialog_file_paths", "tab": tab, "type": "var", "global": "key"},
                ],
            },
            {"name": "", "params": [{"key": "form_input", "tab": "form_input", "type": "form", "value": []}]},
        ],
        v=3,
        tab={"value": tab, "options": [{"key": "dialog_input"}, {"key": "form_input"}]},
    )


def form_input_node() -> dict:
    """Form input: one text field (the question) and one file field parsed and ingested to a temp knowledge base."""
    form = [
        {"key": FORM_QUESTION, "type": "text", "value": "问题", "required": True},
        {
            "key": FORM_FILE,
            "type": "file",
            "value": "文件",
            "required": True,
            "multiple": False,
            "file_type": "all",
            "file_content": f"{FORM_FILE}_content",
            "file_path": f"{FORM_FILE}_path",
            "image_file": f"{FORM_FILE}_image",
            "file_content_size": 15000,
            # The builder's "解析(入库)" option.
            "file_parse_mode": ["extract_text", "ingest_to_temp_kb"],
        },
    ]
    tab = "form_input"
    return _node(
        INPUT_ID,
        "input",
        [{"name": "", "params": [{"key": "form_input", "tab": tab, "type": "form", "value": form}]}],
        v=3,
        tab={"value": tab, "options": [{"key": "dialog_input"}, {"key": "form_input"}]},
    )


def _single_tab() -> dict:
    return {"value": "single", "options": [{"key": "single"}, {"key": "batch"}]}


def llm_node(model_id: int, user_prompt: str) -> dict:
    return _node(
        LLM_ID,
        "llm",
        [
            {"params": [{"key": "batch_variable", "tab": "batch", "type": "user_question", "value": []}]},
            {
                "name": "模型设置",
                "params": [
                    {"key": "model_id", "type": "bisheng_model", "value": model_id},
                    {"key": "temperature", "type": "slide", "value": 0.1},
                ],
            },
            {
                "name": "提示词",
                "params": [
                    {"key": "system_prompt", "type": "var_textarea", "value": "你是系统自检助手，回答要简短。"},
                    {"key": "user_prompt", "type": "var_textarea", "value": user_prompt},
                    {"key": "image_prompt", "type": "image_prompt", "value": []},
                ],
            },
            {
                "name": "输出",
                "params": [
                    {"key": "output_user", "type": "switch", "value": True},
                    {"key": "output", "type": "var", "value": []},
                ],
            },
        ],
        v=2,
        tab=_single_tab(),
    )


def rag_node(model_id: int, knowledge: dict, question: str = USER_INPUT) -> dict:
    return _node(
        RAG_ID,
        "rag",
        [
            {
                "name": "知识库检索设置",
                "params": [
                    {"key": "user_question", "type": "user_question", "value": [question]},
                    {"key": "knowledge", "type": "knowledge_select_multi", "value": knowledge},
                    {"key": "metadata_filter", "type": "metadata_filter", "value": {"enabled": False}},
                    {
                        "key": "advanced_retrieval_switch",
                        "type": "search_switch",
                        "value": {
                            "user_auth": False,
                            "rerank_flag": False,
                            "rerank_model": "",
                            "search_switch": True,
                            "vector_weight": 0.5,
                            "keyword_weight": 0.5,
                            "max_chunk_size": 15000,
                        },
                    },
                    {"key": "retrieved_result", "type": "var", "global": "self=user_prompt"},
                ],
            },
            {
                "name": "AI回复生成设置",
                "params": [
                    {"key": "system_prompt", "type": "var_textarea", "value": "只根据参考文本回答，回答要简短。"},
                    {
                        "key": "user_prompt",
                        "type": "var_textarea",
                        "value": f"用户问题：{{{{#{RAG_ID}.user_question#}}}}\n"
                        f"参考文本：{{{{#{RAG_ID}.retrieved_result#}}}}\n你的回答：",
                    },
                    {"key": "model_id", "type": "bisheng_model", "value": model_id},
                    {"key": "temperature", "type": "slide", "value": 0.1},
                ],
            },
            {
                "name": "输出",
                "params": [
                    {"key": "output_user", "type": "switch", "value": True},
                    {"key": "output_user_input", "type": "var", "value": [{"key": "output_user_input"}]},
                ],
            },
        ],
        v=3,
    )


def agent_node(model_id: int, tool_id: int, user_prompt: str) -> dict:
    return _node(
        AGENT_ID,
        "agent",
        [
            {"params": [{"key": "batch_variable", "tab": "batch", "type": "user_question", "value": []}]},
            {
                "name": "模型设置",
                "params": [
                    {"key": "model_id", "type": "agent_model", "value": model_id},
                    {"key": "temperature", "type": "slide", "value": 0.1},
                ],
            },
            {
                "name": "提示词",
                "params": [
                    {"key": "system_prompt", "type": "var_textarea", "value": "回答前先调用时间工具获取当前时间。"},
                    {"key": "user_prompt", "type": "var_textarea", "value": user_prompt},
                    {"key": "chat_history_flag", "type": "slide_switch", "value": {"flag": False, "value": 0}},
                    {"key": "image_prompt", "type": "image_prompt", "value": ""},
                ],
            },
            {
                "name": "知识库",
                "params": [
                    {
                        "key": "knowledge_id",
                        "type": "knowledge_select_multi",
                        "value": {"type": "knowledge", "value": []},
                    }
                ],
            },
            {"name": "数据库", "params": [{"key": "sql_agent", "type": "sql_config", "value": {"open": False}}]},
            {"name": "工具", "params": [{"key": "tool_list", "type": "add_tool", "value": [{"key": tool_id}]}]},
            {
                "name": "输出",
                "params": [
                    {"key": "output_user", "type": "switch", "value": True},
                    {"key": "output", "type": "var", "value": []},
                ],
            },
        ],
        v=2,
        tab=_single_tab(),
    )


def end_node() -> dict:
    return _node("end_1", "end", [])


def chat_graph(model_id: int) -> dict:
    """start → input (dialog, files parsed to text) → llm → end."""
    prompt = f"文件内容：{{{{#{INPUT_ID}.dialog_files_content#}}}}\n问题：{{{{#{USER_INPUT}#}}}}"
    nodes = [start_node(), input_node(), llm_node(model_id, prompt), end_node()]
    return _chain(nodes)


def temp_kb_graph(model_id: int) -> dict:
    """start → form input (file ingested to a temp knowledge base) → rag over that temp base → end."""
    knowledge = {"type": "tmp", "value": [{"key": f"{INPUT_ID}.{FORM_FILE}", "label": f"{FORM_FILE}(文件)"}]}
    rag = rag_node(model_id, knowledge, question=f"{INPUT_ID}.{FORM_QUESTION}")
    nodes = [start_node(), form_input_node(), rag, end_node()]
    return _chain(nodes)


def _chain(nodes: list[dict]) -> dict:
    edges = [_edge(a["id"], b["id"]) for a, b in pairwise(nodes)]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}
