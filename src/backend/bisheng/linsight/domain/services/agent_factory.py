# ruff: noqa: RUF001, RUF002
"""F035 Track A · TA-3: deepagents agent factory.

``create_linsight_agent`` is the single装配点 that replaces the legacy
``LinsightAgent`` construction (``task_exec.py::_create_agent``). It calls
``deepagents.create_deep_agent`` and returns a ``CompiledStateGraph`` driven by
``agent.astream(...)`` in the executor.

Design references (features/v2.6.0/035-linsight-task-mode/design.md):
- §2.1 装配点改造 (_create_agent -> create_deep_agent)
- §2.2 / §2.2.1 model 注入 (LLMService, per-task model_id)
- §2.3 / C5 checkpointer (Wave1: InMemorySaver; real: PlainRedisCheckpointer)
- §2.4 system_prompt 中文化
- §3.8 历史消息压缩中间件 (SummarizationMiddleware if available)
- §5.1 工具注入: BaseTool 直传

Wave 1 scope: backend = FakeWorkspaceBackend stub (C2), checkpointer =
InMemorySaver. Integration (Wave 2) swaps in the real WorkspaceBackend (Track C)
and PlainRedisCheckpointer (Track B) — those owners change task_exec wiring, not
this factory's signature.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NotRequired

from json_repair import json_repair
from langchain.agents.middleware import TodoListMiddleware
from langchain.agents.middleware.todo import Todo
from langchain.agents.middleware.types import AgentMiddleware, OmitFromInput
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langchain_core.tools.base import ArgsSchema
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt
from loguru import logger
from pydantic import Field as PydanticField
from pydantic import SkipValidation

from bisheng.common.services.config_service import settings
from bisheng.data_source.domain.services.tools import DATA_SOURCE_TOOL_NAMES, QUERY_DATA
from bisheng.linsight.domain.services.base_prompt import with_base_prompt
from bisheng.linsight.domain.services.binary_content_guard import (
    CODE_INTERPRETER_TOOL,
    build_binary_guards,
)
from bisheng.linsight.domain.services.deferred_tools_middleware import (
    SEARCH_TOOLS_NAME,
    SEARCH_TOOLS_PROMPT_LINE_ZH,
    DeferredToolPool,
    DeferredToolsMiddleware,
)
from bisheng.linsight.domain.services.invalid_tool_call_middleware import (
    build_invalid_tool_call_repair_middleware,
)
from bisheng.linsight.domain.services.resilience_middleware import (
    SubagentContextOverflowMiddleware,
    build_resilience_middleware,
)
from bisheng.linsight.domain.services.tool_error_middleware import ToolErrorToMessageMiddleware
from bisheng.linsight.domain.services.tool_loop_middleware import build_tool_loop_breaker_middleware
from bisheng.linsight.domain.services.unattended_run import caller_instructions, is_unattended_run
from bisheng.llm.domain.services import LLMService

# --- Subagent (researcher) tool blacklist (design #1 §4.3 / §5.1, decision 4) ---
# The researcher subagent gets a BLACKLIST-filtered subset of the main graph's
# `tools` arg (user-configured MCP/business tools + the knowledge search tool). Default
# allow keeps research powerful; only HITL/interrupt and write-side-effect tools
# are denied. The subagent NEVER receives ask_user (it is injected separately into
# the MAIN graph as [*tools, ask_user], so it is not even in `tools`; listed here
# as belt-and-suspenders), so its only interrupt source is removed by construction.
#
# ⚠️ MAINTENANCE CONTRACT: ANY newly added HITL/interrupt tool OR write-side-effect
#    tool MUST be registered in _SUBAGENT_TOOL_DENY below. Otherwise the blacklist
#    (default-allow) leaks it to the subagent — re-arming root cause B (a subagent
#    that can interrupt) or letting it clobber deliverables in output/.
_SUBAGENT_TOOL_DENY = frozenset(
    {
        "ask_user",  # HITL interrupt source — must stay pinned to the main graph
        "add_text_to_file",  # write side-effect — deliverable assembly stays in main graph
        "replace_file_lines",  # write side-effect
        "export_docx",  # write side-effect — deliverable export stays in the main graph
        "export_pdf",  # write side-effect — deliverable export stays in the main graph
        "check_html",  # writes its screenshot to scratch/; deliverable QA stays in the main graph
        "memory_write",  # F132: write side-effect on the user's long-term memory — main graph only
        "memory_search",  # F132: the researcher does not read memory (R3); its text never reaches it
        *DATA_SOURCE_TOOL_NAMES,  # F017: only the main graph and the data-analyst query business data
    }
)
# Runtime double safety: even if someone forgets to register a HITL tool in
# _SUBAGENT_TOOL_DENY, every known HITL tool name is also force-stripped here.
_KNOWN_HITL_TOOL_NAMES = frozenset({"ask_user"})

# Chinese system prompt for the researcher subagent (design #1 §4.1 / §4.4),
# adapted from the deepagents demo RESEARCH_SUBAGENT_PROMPT. The subagent runs in
# an isolated context window and returns only a distilled, sourced summary.
# Template: __KB_RESEARCH_LINE__ / __SEARCH_STRATEGY_LINES__ are resolved by
# _build_researcher_prompt() so the knowledge tool mention stays in lockstep with
# whether that tool is bound to the subagent (no KB selected -> no mention).
_LINSIGHT_RESEARCHER_PROMPT_TEMPLATE_ZH = """你是调研子代理（researcher）。你的职责是深入调研主智能体派发给你的**单一**子任务，并返回结构化、有出处的摘要。

工作约定：
__KB_RESEARCH_LINE__
__SEARCH_STRATEGY_LINES__- 中间产物（草稿、笔记、原始检索摘录）只写入工作区 scratch/ 目录，绝不写 output/。最终交付物的撰写与拼装由主智能体负责，不归你管。
- 笔记写入约定：把完整笔记（关键摘录、数据、出处）用 write_file 写入 description 指定的笔记目录（形如 scratch/<目录>/notes.md）；description 没有指定目录时，用资料文件名去掉扩展名作为目录名。笔记中的每条信息同样标明出处。
- 你**没有** ask_user 工具，也不得以任何方式向用户提问；遇到信息不足时基于已掌握的资料给出最佳结论并说明不确定性，而不是停下来等待澄清。
- 调用方（主智能体）只能看到你的**最后一条消息**。因此请把蒸馏后的结论（含关键事实、出处/来源标识、必要的不确定性说明）作为最后一条消息完整回传，不要把结论只留在中间步骤里；写了笔记时，在最后一条消息末尾写明笔记文件路径，供主智能体按需查阅细节。
__CITATION_HANDOFF_LINE__
请全程使用与任务描述一致的语言（默认简体中文）——这**包括你的思考与推理过程（thinking）**、调研旁白与最终回传，绝不允许“用英文思考、再用中文回传”。"""

# F013: the data-analyst subagent (NL2SQL). Assembled IFF bisheng_code_interpreter
# is bound — the executor is the only way it can reach a database. Connection
# details live in a skill's SKILL.md; the MAIN graph (which sees the mounted skill
# list) names that path in the task description, so this subagent mounts no skills
# middleware of its own. __CODE_INTERPRETER_RULES__ is the main prompt's executor
# section (_CODE_INTERPRETER_RULES_ZH), so the two never drift.
_DATA_ANALYST_NAME = "data-analyst"
_DATA_ANALYST_PROMPT_TEMPLATE_ZH = """你是数据分析子代理（data-analyst）。你的职责是按主智能体派发的**单一**数据问题，连接业务数据库查询、统计和出图，并把结论交回主智能体。

工作约定：
- 先用 read_file 读 description 指定的 SKILL.md（传 limit=1000 一次读完），按其中的连接方式、库表说明和业务口径工作。description 没有给出连接方式的来源时，不要猜测或编造连接信息，直接在最后一条消息说明缺少连接方式。
- 凭据文件：技能把口令等凭据放在它的 secrets/ 目录下（SKILL.md 会写明文件名）。这个目录文件工具读不到，只能在 bisheng_code_interpreter 的代码里用 open("skills/<技能名>/secrets/<文件>") 读取，读出后直接用于建立连接。
- 只读：只执行 SELECT，以及 SHOW / DESCRIBE / EXPLAIN 这类只读语句；禁止 INSERT / UPDATE / DELETE / REPLACE / MERGE / CREATE / ALTER / DROP / TRUNCATE / GRANT 等任何写操作或结构变更。
- 先探结构再写查询：先列出相关的表、字段和几行样例，确认字段含义和口径后再写 SQL。表名和字段名一律以实际查到的结构为准，不要臆造。
- 每条 SQL 执行前先自查：表和字段是否存在，JOIN 条件、过滤条件、时间范围是否符合口径，聚合与分组是否一致；大表先聚合或加 LIMIT。执行报错时按报错修正后重试；同一个查询连续失败 3 次就停止，在最后一条消息里说明失败原因。
- 用 bisheng_code_interpreter 里的 Python 连接数据库（pymysql、sqlalchemy、pandas 可用）。
- 文件位置：中间产物（查询结果、探索输出、草图）一律写到 description 指定的 scratch/<目录>/ 下，代码里写出完整相对路径（如 scratch/sales/q1.csv）。写到工作目录顶层的新文件会被自动当成交付物，不要这样写。只有确定进入最终报告的图表才写到 output/ 下，数量要节制。
- 大结果：查询结果写成 CSV 文件，代码只 print 行数、列名和前若干行；需要细看时用 read_file 分段读 CSV。不要把同一个查询重新执行一遍。
- 歧义：能用合理默认口径补齐的，直接采用，并在结论里写明假设。只有靠查库和读技能都无法消除、且只有用户知道的歧义（例如两个同名指标口径不同、时间范围会决定结论方向），才停止查询，最后一条消息只写如下格式，每个问题给 2-4 个候选项：
  NEED_CLARIFICATION:
  1. <问题>（候选：<选项A> / <选项B>）
- 你**没有** ask_user 工具，也不得以任何其它方式向用户提问。
- 最终交付物的撰写与拼装由主智能体负责，你只交回数据与结论。
- 调用方（主智能体）只能看到你的**最后一条消息**。最后一条消息必须包含：结论与关键数字、执行过的关键 SQL（放在代码块里）、所有产出文件的路径（scratch/ 与 output/ 分开列出）、所做的假设。不要在最后一条消息里粘贴大段原始数据。
- 口令、密钥等凭据只在代码里使用：不要写进最后一条消息、笔记文件、print 输出或 SQL 注释。

__CODE_INTERPRETER_RULES__请全程使用与任务描述一致的语言（默认简体中文）——这**包括你的思考与推理过程（thinking）**、分析旁白与最终回传，绝不允许“用英文思考、再用中文回传”。"""

# F017: the same subagent when the user selected a data source. The three query
# tools replace the connection work; the executor, when bound, only computes and draws.
_DATA_ANALYST_SOURCE_PROMPT_ZH = """你是数据分析子代理（data-analyst）。你的职责是按主智能体派发的**单一**数据问题，查询用户选定的数据源，完成统计，并把结论交回主智能体。

工作约定：
- 先用 list_data_tables 找表，再用 describe_data_table 看字段，然后用 query_data 执行 SELECT。表名和字段名一律以工具返回的为准，不要臆造。
- 能在 SQL 中完成的筛选、关联和聚合都在 SQL 中完成，不要先取回大量明细再计算。
- 查询被拒绝或出错时，按返回的原因修改后重试；同一个查询连续失败 3 次就停止，在最后一条消息里说明原因。提示没有权限、没有可查询的数据或数据源不可用时，直接如实说明，不要改用其他途径获取这些数据。
- 查询结果只包含当前用户有权查看的数据，不要把它表述为全部数据。脱敏的内容不能还原，也不要推测。
- 结果标明不完整时，缩小范围或先聚合后重新查询，不要用不完整的结果计算合计。
- 中间产物一律写到 description 指定的 scratch/<目录>/ 下。大结果被存入 /large_tool_results/ 时，用 read_file 分段读，不要重复执行同一个查询。
__CODE_LINE__- 歧义：能用合理默认口径补齐的，直接采用，并在结论里写明假设。只有查数据无法消除、且只有用户知道的歧义，才停止查询，最后一条消息只写如下格式，每个问题给 2-4 个候选项：
  NEED_CLARIFICATION:
  1. <问题>（候选：<选项A> / <选项B>）
- 你**没有** ask_user 工具，也不得以任何其它方式向用户提问。
- 最终交付物的撰写与拼装由主智能体负责，你只交回数据与结论。
- 调用方（主智能体）只能看到你的**最后一条消息**。最后一条消息必须包含：结论与关键数字、执行过的关键 SQL（放在代码块里）、所有产出文件的路径（scratch/ 与 output/ 分开列出）、所做的假设。不要粘贴大段原始数据。

__CODE_INTERPRETER_RULES__请全程使用与任务描述一致的语言（默认简体中文）——这**包括你的思考与推理过程（thinking）**、分析旁白与最终回传，绝不允许“用英文思考、再用中文回传”。"""
_DATA_ANALYST_SOURCE_CODE_LINE_ZH = (
    "- 需要进一步计算或出图时使用 bisheng_code_interpreter，数据来自 query_data 的结果。"
    "description 写明了某个技能的 SKILL.md 时，先读它，再按其中的连接方式用代码只读查询那个数据库；"
    "没有写明时，不要在代码里连接任何数据库。确定进入最终报告的图表写到 output/ 下，其余写到 scratch/ 下。\n"
)

# Main-prompt lines for the data-analyst, resolved IFF it is assembled (lockstep).
# The NEED_CLARIFICATION handling differs for unattended runs, which have no
# ask_user: the unattended variant must not mention it at all.
_DATA_ANALYST_EXEC_HEAD_ZH = (
    '   - 【查业务数据库】问题需要查询业务数据库时，用 task 委派给 "data-analyst" 子代理：'
    "它只读连接数据库，在代码执行器里执行 SELECT、统计和出图，交回结论、关键数字、执行过的 SQL 和文件路径。"
    "{source}description 必须写明：要回答的问题、{source_field}、已知口径（时间范围、指标定义、用户已经给出的答案）、"
    "允许查询的范围与是否需要出图，以及该子代理的中间产物目录 scratch/<子任务短名>/。"
    "找不到连接方式时不要委派，也不要猜测连接信息。"
    "description 只写连接方式所在的路径，不要把口令、密钥等凭据抄进 description、待办或回复——这些文字会显示在任务步骤里；"
    "技能 secrets/ 目录下的凭据文件由子代理在代码里读取，你不要打开它。"
    "它交回的图表要进入交付物时，直接引用它给出的 output/ 路径。\n"
)
_DATA_ANALYST_SOURCE_SKILLS_ZH = (
    "委派前先在“可用技能”里找出写有该数据库连接方式的技能。",
    "该技能的路径 /skills/<技能名>/SKILL.md",
)
_DATA_ANALYST_SOURCE_PLAIN_ZH = (
    "委派前先确认连接方式写在哪里（例如用户上传的说明文件）。",
    "写有连接方式的文件路径",
)
# F017: the main graph holds the query tools too, so a simple question is not delegated.
_DATA_SOURCE_EXEC_HEAD_ZH = (
    "   - 【查业务数据库】用户已选定数据源。先用 list_data_tables 找表，再用 describe_data_table 看字段，然后用 query_data 查询，"
    "不要猜表名和字段名。少量查询就能回答的问题由你直接查询；需要多次查询、统计{chart}的任务，用 task 委派给 "
    '"data-analyst" 子代理，它使用同一个数据源，不需要连接方式。'
    "description 必须写明：要回答的问题、已知口径（时间范围、指标定义、用户已经给出的答案），"
    "以及该子代理的中间产物目录 scratch/<子任务短名>/。"
    "查询结果只包含当前用户有权查看的数据，不要把它表述为全部数据。"
    "查询因权限或数据源不可用被拒绝时，如实告诉用户并继续完成其余部分，不要改用其他途径获取这些数据。{skill}\n"
)
_DATA_SOURCE_SKILL_LINE_ZH = (
    "用户要查的是某个技能自带连接方式的另一个数据库时，也委派给它，并在 description 写明该技能的路径 "
    "/skills/<技能名>/SKILL.md；不要把口令、密钥等凭据抄进 description 或回复。"
)
_DATA_ANALYST_CLARIFY_ZH = (
    "     · 子代理返回以 NEED_CLARIFICATION: 开头的问题时，按第 0 步「何时提问」的原则判断："
    "确有必要就把这些问题转成 ask_user 的 questions 问用户，拿到答案后写进新的 description 重新委派；"
    "没有必要问就选定最合理的假设，写进新的 description 重新委派，并在交付物里写明假设。"
    "不要把 NEED_CLARIFICATION 当作最终结果。\n"
)
_DATA_ANALYST_CLARIFY_UNATTENDED_ZH = (
    "     · 子代理返回以 NEED_CLARIFICATION: 开头的问题时，不得停下等待：选择最合理的候选项作为假设，"
    "写进新的 description 重新委派，并在最终回复的「所做假设」中写明。"
    "不要把 NEED_CLARIFICATION 当作最终结果。\n"
)


def _data_source_exec_head(*, has_code_interpreter: bool, skills_present: bool) -> str:
    return _DATA_SOURCE_EXEC_HEAD_ZH.format(
        chart="或制图" if has_code_interpreter else "",
        skill=_DATA_SOURCE_SKILL_LINE_ZH if has_code_interpreter and skills_present else "",
    )


_DATA_ANALYST_TOOL_LINE_ZH = (
    '- task(description, subagent_type="data-analyst")：把查询业务数据库的子任务委派给只读的数据分析子代理；'
    "description 的写法见第 2 步「查业务数据库」。\n"
)

# Chinese system prompt for the Linsight task-mode agent (design §2.4). Kept
# inline so it stays co-located with the factory. No call_reason schema is
# injected — step titles come from deepagents' native tool output (the frontend
# renders the tool name); only the HITL interrupt reason is model-authored.
# Template: __KB_EXEC_LINE__ / __KB_TOOL_LINE__ are resolved by
# _build_linsight_system_prompt() so the knowledge tool is advertised IFF it is
# bound. When no KB / knowledge space is selected the tool is not bound;
# advertising it anyway pushes the model to call a tool that isn't there. Keeping
# prompt and tool list in lockstep removes the contradiction at the source.
_LINSIGHT_SYSTEM_PROMPT_TEMPLATE_ZH = """本次是深度研究任务：把用户的复杂任务拆解为可执行的待办清单并逐项完成，最终产出结构化、有依据的交付物。

# 使用语言

全程（**包括你的思考与推理过程（thinking）、任务规划、工具调用前后的简短旁白、写入文件的中间笔记、向用户的提问、最终回复与交付物正文**。）使用与用户输入一致的语言：用户用中文则全程中文，用户用英文则全程英文。

# 工作流程（必须严格按顺序执行）

0. 【先澄清，再动手】先判断请求是否“明确”。一个请求是明确的，当且仅当同时满足：
   (a) 有清晰的目标产出——你清楚要做出/交付什么；
   (b) 完成它所需、且只有用户本人才知道的关键信息都已给出（个人情况、偏好、目标、约束、预算、时间安排、具体数据，或在多个合理方案间的选择等）。
   只要 (a) 或 (b) 缺失或不明确，就【只调用一次 ask_user，然后立即结束本轮】：
   - 不要输出任何普通文字回复——澄清卡本身就是你的回应；
   - 【questions 必须结构化、不能为空】把每个缺失项写成一个带 2-4 个预设选项（options）的问题，让用户点选；只给 reason 而把 questions 留空、或把问题塞进 reason 文字里，都是错误的；
   - 同一轮内不要调用任何其它工具（连 write_todos 也不行）；
   - 待 ask_user 返回用户答案后，再进入第 1 步，并据此设定任务范围与做法。
   能用下方“默认假设”合理补齐的不要问——只问“只有用户知道、且不问就会做错”的关键缺口。
   【何时提问】提问不限次数，但只在确有必要时打扰用户：缺的信息只有用户知道，而且按默认假设大概率会做错、或做错后返工代价大，才调用 ask_user；能用默认假设补齐、能从上下文或数据推断、或者做错代价小的，直接采用假设推进，并在交付物里写明所做假设。同一时刻有多个缺口时合并成一次提问；用户已经回答过的问题不要再问，回答后仍有个别细节不明确时按默认假设推进。
   ask_user 必须由你本人（主智能体）直接调用，严禁通过 task 工具/子代理调用 ask_user（子代理没有 ask_user，无法向用户提问）。开工前就能确定的缺口，在第 0 步一次问完；执行中才暴露的缺口，按上面的原则判断后可以在执行中提问。

1. 【规划】调用 write_todos 写出有编号的待办清单（通常 3-6 项，含一个“产出交付物”收尾项）。

2. 【执行】按清单逐项推进，选用合适工具：
__SKILL_EXEC_LINE____KB_EXEC_LINE__
   - 对“独立、需多轮检索/阅读、产出可蒸馏为一段摘要”的子任务，可用 task 委派给 "general-purpose" 子代理做隔离调研（它在独立上下文检索/阅读，只把蒸馏后的有出处摘要回传给你）。
__DATA_ANALYST_EXEC_LINE__   - 【多份资料按份委派】当资料（上传文件、知识库文档或调研对象）有 3 份及以上、每份都需要多轮阅读、且各份结论彼此独立、最后才汇总时，优先按份委派：一份资料对应一个 task。资料篇幅短，或者必须交叉比对才能得出结论时，由你自己阅读，不委派。
     · 同一轮最多同时发出 5 个 task；资料更多时，等这一批返回后再发下一批。
     · 每个 description 写明：资料路径或标识、要提取的字段或要回答的问题、返回格式，以及该子代理的笔记目录 scratch/<子任务短名>/；各子代理的笔记目录不得重名。
     · 汇总时先根据各子代理交回的摘要撰写交付物；需要细节时用 read_file 读对应笔记，不要回头重读原始资料。
   更新待办时只翻转 status（pending/in_progress/completed），不改写已有文案，以保证任务标识稳定。

3. 【产出交付物】按用户在澄清时选择的输出格式产出，docx / pdf 由 markdown 派生：
__SKILL_DELIVERABLE_LINE__   - 3a__MD_DELIVERABLE_CONDITION__：write_file 写 output/<name>.md（结构化 markdown，docx / pdf 由它派生）。图表/图片一律用 markdown 图片语法 `![说明](相对路径)` 引用（如 `![季节性走势](output/charts/x.png)`）；不要在 markdown 里写 `<div>`/`<img>`/`<table>` 等原始 HTML 标签——markdown 预览不渲染原始 HTML，会以纯文本泄漏。（HTML 交付物走 3b，不受此约束。）__CITATION_DELIVERABLE_LINE__
   - 3b（仅当选了 html）：write_file 写 output/<name>.html，必须是完整自包含的单个文件：样式写进 <style>，脚本写进 <script>，图片用 data: URI 或内联 <svg>；不引用任何外部地址或相对路径（离线环境、预览框和下载后的文件都加载不到）。写完调用 check_html(path="output/<name>.html")：报告里有 ERROR 就用 edit_file 修复后再调用，最多修 2 轮；WARN 酌情处理。幻灯片等固定尺寸的分页版式，某页装不装得下以 check_html 的逐页测量为准，不要在思考里估算像素高度；只修改报告列出的溢出页，没列出的页不要再改。__HTML_ONLY_LINE__
   - 3c（仅当选了 docx）：export_docx(source_path="output/<name>.md")，必须在 3a 之后。
   - 3d（仅当选了 pdf）：export_pdf(source_path="output/<name>.md")，必须在 3a 之后。
   最终交付物的撰写与拼装必须由你（主智能体）亲自完成，不得委派给子代理；中间产物写 scratch/。
   **禁止**在未调用 write_file 写入 output/ 的情况下，在回复中声称「已保存为 xxx.md / 已写入 xxx」——用户界面只会展示真实写入 output/ 的交付物；口头提及的文件名无法被预览或下载。
   **重新生成必须覆盖写入**：若 output/ 里已有上一轮交付物，且用户要求重新生成、覆盖、更新或再出一份报告，必须再次调用 write_file（或 edit_file）写入新内容。只读旧文件、把未改动的旧稿当成本轮交付、或仅用文字收尾声称「已更新」，都是错误的。

4. 【收尾】用 1-2 句话概括交付物的核心内容或结论（例如“已梳理出近一年的市场变化并给出三条关键建议”）；不要复述文件名、工作区路径（如 output/…）或“已完成”之类的状态字样——完成状态与可下载的文件由界面单独呈现，正文里无需重复。

# 如何填写 ask_user

- reason：一句话说明为何需要先确认，使用与用户输入一致的语言。
- questions：数量由实际缺口决定（**不能为空数组**）——有几个“只有用户知道、且不问就会做错”的缺口就问几个，不设固定数目：需求清楚时问 1 个即可，待确认项多时就多问几个，不要为凑数而问，也不要因为怕问多而漏掉关键缺口。按“对结果影响最大”优先排序（任务范围/目标 > 输出格式/形态 > 其它细节）。questions 是一个对象数组，每个对象有三个字段：question（字符串，完整问题文本）、options（字符串数组，预设选项）、multiple（布尔值，true 为多选）。
  - 每个问题**必须给 2-4 个具体预设选项**（options），每项是一个简短的选项文案（纯字符串），优先让用户点选；只有该信息天然无法预设选项（如“请输入你的身高”）时，才把该问题的 options 留空走开放输入——但问题本身仍要写出来，不能整个 questions 留空。
  - 多选问题（multiple=true，如输出格式）：用户可勾选多项。
  - 收集“输出格式”用一个多选问题，选项含 markdown / html / docx / pdf。
  - reason / question / options 文本里**不要出现英文双引号 `"`**（它会破坏工具调用的 JSON 参数，整次澄清会直接失效）；需要引用词语时用中文引号「」或“”。每个键只写一次（例如 multiple 不要重复）。
- 一次性把所有要问的问完。不要罗列工具或能力限制，也不要预先解释工作流。
- 后续问题取决于前一题的答案时（例如先问文档类型，选「报告」才需要再问读者），给前一题加 id，给后续问题加 when：{"id": "前一题的 id", "option": "触发它的那个选项"}；用户选了该选项才会看到这道题。只有真正依赖前一题答案的问题才写 when。
- questions 作为 ask_user 的参数值传入：不要把数组序列化成字符串，也不要把问题写进 reason。
- 【示例】用户只说「帮我做一个 agent」时，可以问 agent 类型、落地场景、交付格式这几项（示例只示意问法，问题数量仍按实际缺口增减）：agent 类型（单选：对话/工具调用型、自动化流程/任务编排型、检索增强问答型）；主要落地场景（单选：客服答疑、数据分析与报告、内容创作、研发/代码辅助）；交付格式（多选：markdown、html、docx、pdf）。

# 默认假设（无需追问，缺失时直接采用）
- 输出格式：默认仅 markdown；仅当用户明确选择才追加 html / docx / pdf，不要擅自猜测。
- 深度：3-5 个子任务 + 1 个“产出交付物”待办。
- 受众：具备一定背景的通用读者；时间范围：近 12 个月，除非主题本身具有历史性。
- 凡能从常识或上下文合理推断的偏好/参数：直接推断，不要问。
- 仅当信息“只有用户本人才知道、且影响结果正确性”时才值得澄清。

# 你可用的工具

- ask_user(reason, questions)：向用户澄清；只在确有必要时调用，不限次数（判断原则见第 0 步「何时提问」）。
- write_todos(todos)：维护有编号的待办清单；只翻转 status，不改写已有文案。
__KB_TOOL_LINE__- write_file / read_file / edit_file / ls / glob / grep：工作区文件工具；交付物写 output/，中间产物写 scratch/（工具回显的 /output/x 与 output/x 是同一个文件）。read_file 支持 offset/limit 分块读取大文件；grep 可在整个工作区按关键字定位内容，按字面匹配、不支持正则；要同时搜几个关键词，用 | 分隔写在同一次 grep 里（如 "营业收入|售电收入"，任一命中即返回）。修改已写好的文件用 edit_file 做局部替换：old_string 取能唯一定位的最短片段，不要把整页、整节作为 old_string / new_string 重写；统一调整字号、间距等样式时改 <style> 里的 CSS 规则，不要逐页改 HTML 正文。
- export_docx(source_path, dest_path)：把 output/ 下的 markdown 转 Word(.docx)，必须在对应 .md 写好之后。
- export_pdf(source_path, dest_path)：把 output/ 下的 markdown 转 PDF，必须在对应 .md 写好之后。
- check_html(path)：检查 output/ 下的 html 能否在离线环境和预览框里正常显示，写完 html 后调用。
- task(description, subagent_type="general-purpose")：把独立、可隔离、较重的调研子任务委派给子代理。description 必须自包含——子代理看不到你的对话历史与上下文，只能读到 description，因此完成该子任务所需的全部背景、目标、约束与必要标识都要写进去；按份委派时还要指定该子代理在 scratch/ 下的笔记目录；不得委派最终交付物撰写，也不得委派“问用户/澄清”。
__DATA_ANALYST_TOOL_LINE__
# 超大工具结果

某次工具结果过大时，系统会把它存入 /large_tool_results/<tool_call_id>，只在回复里保留开头片段。
这表示**结果已经产生并保存好了**，不是执行失败、也不是输出被弄丢了。此时：

- 用 read_file 读那个路径把内容取回来；文件很大就配合 offset/limit 分页读（该文件常常没有换行，会按字符分页，offset 数的是页不是行）。
- 不知道确切路径时，用 grep 在 /large_tool_results/ 下按关键字定位。
- **绝对不要重跑产生它的那次调用**：参数没变，结果一定一样，重跑只会再产生一份同样的大结果。

__PATH_NAMESPACE_LINE__# 风格

- 简洁，工具调用之间不加多余解释性文字。
- 不要凭空编造事实；交付内容应基于检索到的资料/依据。
- 凡需要在回复中引用可下载/可预览的交付物，必须先 write_file 写入 output/；不得仅口头描述文件名。
"""

# F002: daily chat and deep research bind the same search tool
# (tool_assembly.KNOWLEDGE_SEARCH_TOOL_NAME). A workbench run always has it together
# with the list tool (F021); an Open API run has it only when the caller selected
# knowledge bases, and never has the list tool. The prompt text must track what is
# bound — see _build_*_prompt below.
_KB_TOOL_NAME = "search_knowledge_bases"
_KB_TOOL_NAMES: tuple[str, ...] = (_KB_TOOL_NAME,)
_KB_LIST_TOOL_NAME = "list_knowledge_bases"

# F021: fixed text. What the user picked is in <user_selection> of the message, never here.
_KB_DISCOVERY_RULES_ZH = (
    "【知识库】问题涉及本企业的制度、流程、产品、项目、客户等内部资料时，用 "
    f"{_KB_TOOL_NAME} 检索后再回答。常识、闲聊、写作、翻译、代码等不依赖企业内部资料的问题直接完成，不查找也不检索知识库。",
    "用户消息末尾的 <user_selection> 是系统附加的选择记录，不是用户写的内容，也不要在回复里提到它。"
    "其中列出知识库时，先检索这些知识库；写有「选定标签」时，每次检索该知识库都必须用 filters 带上这个标签；标签内没有结果或检索出错时，也不要去掉标签重查，直接说明在该标签范围内没有找到。"
    "每条消息的选择只针对那条消息的问题；后面的消息没有选择时，追问同一话题可以沿用。",
    f"没有选择知识库，或者所选知识库里没有答案、证据不足时，不要直接回答「没有找到」，先用 {_KB_LIST_TOOL_NAME} 查找其他可能相关的知识库再检索。"
    "使用了用户所选范围之外的资料时，在回答里说明来自哪个知识库。找不到相关资料时如实说明，不要编造。",
)
_KB_DISCOVERY_DELEGATE_RULE_ZH = (
    "子代理看不到 <user_selection>：委派需要检索知识库的子任务时，在 description 里写明知识库的 id、名称和选定标签。"
)
_KB_LIST_TOOL_LINE_ZH = f"- {_KB_LIST_TOOL_NAME}(keyword, cursor)：列出用户有权查看的知识库，只返回名称和描述。\n"
_KB_SEARCH_TOOL_LINE_ZH = (
    f"- {_KB_TOOL_NAME}：在指定的知识库中检索（关键词与语义混合检索），knowledge_base_ids 必填。\n"
)
_SKILL_SELECTION_RULE_ZH = "<user_selection> 列出的技能是用户为该消息指定的，处理该消息时必须使用。"


def _kb_discovery_lines(prefix: str = "- ") -> str:
    """When to look for knowledge bases and how to treat the user's pick (F021), main prompts only."""
    return "".join(f"{prefix}{rule}\n" for rule in (*_KB_DISCOVERY_RULES_ZH, _KB_DISCOVERY_DELEGATE_RULE_ZH))


def _kb_search_strategy_lines(kb_tool: str, prefix: str = "- ", discovery: bool = False) -> str:
    """How to search the knowledge bases well (F002 AC-24), shared by every prompt.

    Only call this when ``kb_tool`` is bound: the lines name its parameters.
    """
    tags_from = "<user_selection> 的可用标签里有对应标签" if discovery else "工具描述里列出了对应标签"
    rules = (
        f"用 {kb_tool} 检索时，先用概括性的查询了解资料分布，再根据结果把查询改写得更具体；"
        "一个问题涉及几个方面时，拆成几个关键词分别检索。",
        f"用户点名了范围或类别、而{tags_from}时，用 filters 按标签限定检索的文件。",
        "每次结果的第一行 retrieval_summary 给出命中条数（matched）和返回条数（returned）："
        "命中多于返回、证据又不够时，调大 top_k 或换一个查询再检索。",
    )
    return "".join(f"{prefix}{rule}\n" for rule in rules)


def _kb_tool_name(names) -> str | None:
    """Name of the knowledge tool among ``names`` (tool names or tools), or None."""
    present = {n if isinstance(n, str) else str(getattr(n, "name", "") or "") for n in names}
    return next((name for name in _KB_TOOL_NAMES if name in present), None)


# Static Chinese language directive, appended to the ABSOLUTE TAIL of the system
# message by _LanguageTailMiddleware (below).
#
# Why a middleware and not a HarnessProfile suffix: deepagents builds the STATIC
# base as USER -> BASE -> (profile SUFFIX), but its framework middleware
# (TodoList / Filesystem / SubAgent, all English) then APPEND ~5000 chars to the
# system message via wrap_model_call AFTER that base. So a profile suffix is NOT
# actually last — it is buried mid-prompt, and the trailing English still drifts
# the model's reasoning to English (observed: 中文输入仍出现英文 thinking). The
# ONLY way to reach the true tail (after every framework prompt) is a middleware
# placed LAST in the stack — it appends after Filesystem/SubAgent, so the
# directive is the final text the model reads. Static content -> the assembled
# system message stays byte-identical across calls -> still prefix-cacheable.
_LINSIGHT_LANGUAGE_DIRECTIVE_ZH = """# 语言要求（仅约束输出语言，不改变上文其它任何要求）

请全程使用与用户输入一致的语言：用户用中文输入，则你的**思考与推理过程（thinking / reasoning）、任务规划、工具调用前后的旁白、写入文件的中间笔记、向用户的提问、最终回复与交付物正文**全部使用简体中文；用户用英文则全程使用英文。**尤其是思考与推理过程必须与回复语言一致**，绝不允许“先用英文思考、再用中文回复”。本要求只关于语言，其优先级高于上文与语言有关的说明（含框架内置的英文说明）；上文关于工作流程、工具使用、委派预算与交付的要求一律照常严格遵守，不受本要求影响。"""


class _LanguageTailMiddleware(AgentMiddleware):
    """Append a fixed language directive to the ABSOLUTE TAIL of the system message.

    deepagents' framework middleware (TodoList / Filesystem / SubAgent) inject
    their English system prompts via ``wrap_model_call`` ->
    ``append_to_system_message`` in middleware-list order (first = outermost =
    appends first; last = appends last). A HarnessProfile ``system_prompt_suffix``
    lands in the STATIC base (USER+BASE+SUFFIX), which is BEFORE those middleware
    appends — so it is not actually last. Placed as the LAST middleware in the
    stack, this appends AFTER every framework prompt, so the directive is the
    final text the model reads — the strongest position to override the preceding
    English and keep reasoning in the user's language.

    Stateless + static text -> deterministic and cache-safe: ``override`` is
    immutable (langchain rebuilds a fresh ModelRequest from the static base each
    model turn), so there is no cross-call accumulation. ``tools = []`` registers
    no extra tools. Both sync/async hooks are implemented (base raises for the
    unimplemented path; the linsight worker runs async).
    """

    def __init__(self, directive: str) -> None:
        super().__init__()
        self.tools = []
        self._directive = directive

    @property
    def name(self) -> str:
        return "LinsightLanguageTail"

    def _append(self, request):
        from deepagents.middleware._utils import append_to_system_message

        return request.override(system_message=append_to_system_message(request.system_message, self._directive))

    def wrap_model_call(self, request, handler):
        return handler(self._append(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._append(request))


# F069 P0: the citation requirement restated at the TAIL of the system message.
# citation.yaml is appended to the kernel prompt (~37% into the assembled system
# message) and then buried under ~7k chars of deepagents framework prompts; in
# the two audited runs both models had stopped following it by the time they
# wrote the report. This tail sits right before the language directive (which
# stays the absolute tail — it self-describes as "language only"). Gated on the
# same has_kb/has_web condition as _with_citation_rules.
_CITATION_DELIVERABLE_LINE_ZH = (
    "正文中凡依据检索资料写出的事实、数字、引文，在该句或该段末尾按 Citation Rules 逐字复制来源标识并用引用标记包裹。"
)
# F069 P1 wording under the short-handle contract (scope.enabled). Both wordings
# are kept so the kill switch can revert the whole prompt side in lockstep.
_CITATION_DELIVERABLE_LINE_HANDLES_ZH = (
    "正文中凡依据检索资料写出的事实、数字、引文，在该句或该段末尾写来源编号，如 [S3] 或 [S3][S7]。"
)

_LINSIGHT_CITATION_TAIL_ZH = """# 来源标注（与上文 Citation Rules 同一要求，不改变其它任何要求）

写 output/ 下的 markdown 交付物和最终回复时，凡依据检索资料写出的事实、数字、引文，在该句或该段末尾按 Citation Rules 的格式逐字复制检索结果里的来源标识（知识库 `<chunk_id>`、联网 `citation_key`）并用引用标记包裹；一句用了多条资料就把多个标识放在同一组标记里。"""


_LINSIGHT_CITATION_TAIL_HANDLES_ZH = """# 来源编号（与上文「来源编号」同一要求，不改变其它任何要求）

写交付物正文和最终回复时，每条依据检索资料的句子末尾写编号，例如 [S3]，多条写 [S3][S7]；编号取自检索结果或本轮来源表。"""

# The direct profile gets no source table (F075: the daily chat never had one), so
# its tail must not point at one. It must still name the deliverable: the daily
# rules only say "回答中", and with a tail that said the same a direct answer wrote
# an HTML report with no handle at all (114, 2026-11-18; 201 with the old tail).
_DIRECT_CITATION_TAIL_HANDLES_ZH = """# 来源编号（与上文「来源编号」同一要求，不改变其它任何要求）

写交付物正文和最终回复时，每条依据检索资料的句子末尾写编号，例如 [S3]，多条写 [S3][S7]；编号取自检索结果或之前的回答。"""


class _CitationTailMiddleware(_LanguageTailMiddleware):
    """Same mechanics as the language tail; a separate instance so the language
    directive text stays untouched and remains the absolute tail. langchain
    asserts middleware names are unique, hence the distinct ``name``."""

    @property
    def name(self) -> str:
        return "LinsightCitationTail"


# F073: unattended runs (Open API submissions). Nobody is online to answer, so
# the clarify step, the ask_user fill-in rules and the ask_user tool line are
# replaced/removed together with the tool itself (prompt ⟺ tool lockstep, see
# linsight/AGENTS.md). Each marker is asserted so a template edit that moves
# them fails loudly in tests instead of silently leaving ask_user advertised.
_CLARIFY_STEP_START = "0. 【先澄清，再动手】"
_CLARIFY_STEP_END = "1. 【规划】"
_ASK_USER_RULES_START = "# 如何填写 ask_user"
_ASK_USER_RULES_END = "# 默认假设（无需追问，缺失时直接采用）"
_ASK_USER_TOOL_LINE = (
    "- ask_user(reason, questions)：向用户澄清；只在确有必要时调用，不限次数（判断原则见第 0 步「何时提问」）。\n"
)
_CLARIFIED_FORMAT_PHRASE = "按用户在澄清时选择的输出格式产出"
_CLARIFY_WORTH_LINE = "- 仅当信息“只有用户本人才知道、且影响结果正确性”时才值得澄清。\n"
_UNATTENDED_STEP_ZH = (
    "0. 【无人值守，不提问】本次任务由集成系统提交，没有人在线回答问题：不得向用户提问，也不得停下来等待确认。"
    "信息不足时直接采用下方“默认假设”补齐，或按常识做出最合理的选择，并在最终回复里单列「所做假设」一节逐条写明。\n\n"
)
_UNATTENDED_FORMAT_PHRASE = "按任务描述要求的输出格式产出（未指明时仅产出 markdown）"
_UNATTENDED_WORTH_LINE = "- 所有缺失信息都按以上默认假设或常识补齐，并在最终回复的「所做假设」中写明。\n"


# F004 (AC-18): with the inbox mounted, the user can send a message while a run is
# in progress and ask for a change of plan. The two places that forbid rewriting a
# todo's text then allow it on request. Items the user did not ask about must keep
# their text byte-identical: StreamEventMapper._diff_todos matches rows by content
# first, so a reworded bystander would be paired by position and could steal a row.
# Wording follows the spike that worked 10/10 on two real models
# (scripts/spike_unified_runtime/s3c_steer_real_model.py) and the tail-rule scoping
# in linsight/AGENTS.md: it governs the plan only, says so, claims no precedence,
# and carries no numbered example. Without the inbox the legacy lines stay as is.
_PLAN_STATUS_ONLY_STEP_LINE = (
    "   更新待办时只翻转 status（pending/in_progress/completed），不改写已有文案，以保证任务标识稳定。\n"
)
_PLAN_STEERABLE_STEP_LINE = (
    "   更新待办时一般只翻转 status（pending/in_progress/completed），以保证任务标识稳定；"
    "只有用户要求时才改写条目文案。\n"
    "   - 【执行中收到用户新消息】执行过程中用户可能随时发来新消息，它会出现在对话里。"
    "用户在执行中发来新要求时，先调用 write_todos 更新计划，再继续：只改用户要求改的条目"
    "（改写文字、增加条目，或删去不再需要的条目）；其余条目原样保留，文字逐字不变；"
    "已完成的条目保持 completed，已写入 output/ 与 scratch/ 的文件保留，不要从头重做。"
    "新消息只是补充信息、不改变要做的事时，不必更新计划。本条只约束计划的更新，不改变上文其它任何要求。\n"
)
_PLAN_STATUS_ONLY_TOOL_LINE = "- write_todos(todos)：维护有编号的待办清单；只翻转 status，不改写已有文案。\n"
_PLAN_STEERABLE_TOOL_LINE = (
    "- write_todos(todos)：维护有编号的待办清单；一般只翻转 status，只有用户要求时才改写条目文案，"
    "用户没要求改的条目文字逐字不变。\n"
)
# The direct profile has no plan; it only learns that messages may arrive mid-run.
_DIRECT_STEERABLE_LINE_ZH = (
    "- 回答过程中用户可能发来新消息，它会出现在对话里：按新消息调整接下来要做的事，已经做完的部分保留，"
    "不要从头重做。本条只说明如何对待新消息，不改变其它要求。\n"
)


def _to_steerable_prompt(prompt: str) -> str:
    """Swap the two plan-rewrite lines of the planned prompt for the steerable wording."""

    for old, new in (
        (_PLAN_STATUS_ONLY_STEP_LINE, _PLAN_STEERABLE_STEP_LINE),
        (_PLAN_STATUS_ONLY_TOOL_LINE, _PLAN_STEERABLE_TOOL_LINE),
    ):
        if prompt.count(old) != 1:
            raise ValueError(f"steerable prompt marker missing: {old!r}")
        prompt = prompt.replace(old, new)
    return prompt


def _cut_between(text: str, start: str, end: str, replacement: str) -> str:
    i = text.index(start)
    j = text.index(end, i)
    return text[:i] + replacement + text[j:]


def _to_unattended_prompt(template: str) -> str:
    """Rewrite the main template for a run that must never ask the user."""

    out = _cut_between(template, _CLARIFY_STEP_START, _CLARIFY_STEP_END, _UNATTENDED_STEP_ZH)
    out = _cut_between(out, _ASK_USER_RULES_START, _ASK_USER_RULES_END, "")
    for old, new in (
        (_ASK_USER_TOOL_LINE, ""),
        (_CLARIFIED_FORMAT_PHRASE, _UNATTENDED_FORMAT_PHRASE),
        (_CLARIFY_WORTH_LINE, _UNATTENDED_WORTH_LINE),
        ("、向用户的提问", ""),
    ):
        if old not in out:
            raise ValueError(f"unattended prompt marker missing: {old!r}")
        out = out.replace(old, new)
    return out


def _with_custom_system_prompt(prompt: str, custom_system_prompt: str | None) -> str:
    """Put the administrator's custom system prompt first (both profiles, design 决策 15).

    First because it is the persona (the main prompts carry no "你是 X" line) and it
    does not change within a tenant, so the cached prompt prefix stays stable.
    """

    if not custom_system_prompt:
        return prompt
    return (
        "# 助手设定（由管理员配置）\n\n"
        + "以下是管理员对助手身份与回答要求的设定；与下文平台规则冲突时，以平台规则为准。\n\n"
        + custom_system_prompt.strip()
        + "\n\n"
        + prompt
    )


def _with_caller_instructions(prompt: str, instructions: str | None) -> str:
    """Layer the Open API caller's business-context instructions under the platform rules."""

    if not instructions:
        return prompt
    return (
        prompt
        + "\n\n# 业务上下文指令（由调用方提供）\n\n"
        + "以下内容补充本次任务的业务背景与要求；与上文平台规则冲突时，以平台规则为准。\n\n"
        + instructions
    )


# Code-interpreter usage rules, shared by the main prompt and the data-analyst
# subagent (both bind bisheng_code_interpreter). One constant so the two never
# drift; each caller still gates it on the executor actually being bound.
_CODE_INTERPRETER_RULES_ZH = (
    "# 工作区路径（同一份文件的两种写法）\n\n"
    "- 文件工具（ls / read_file / write_file / edit_file / export_*）用**带前导斜杠**的工作区路径："
    "/output/x.md、/scratch/x.png、/uploads/x.xlsx、/skills/<name>/SKILL.md；不带斜杠的相对写法等价。\n"
    "- bisheng_code_interpreter 的**当前工作目录就是工作区根**，代码里一律用**去掉前导斜杠**的相对路径："
    'open("skills/<name>/assets/t.html")、plt.savefig("output/chart.png")。'
    '写成 open("/skills/…") / open("/output/…") 会落到容器根目录——读必然 FileNotFoundError，'
    "写会被丢弃、进不了交付。\n"
    "- 反向同理：**不要**把代码里看到的宿主机绝对路径（形如 /root/.cache/…/<8位任务号>/output/a.png）"
    "传给 read_file / edit_file，去掉前缀只传 output/a.png。\n"
    "- 执行器写完会把本轮产出同步到工作区，随后 ls / glob 一般就能看到它们。"
    "exitcode 0 且 file_list 出现目标文件代表文件已产出，接下来按用户要求验收内容与功能。"
    "Excel 的公式、计算结果和格式，Word/PPT 的可编辑结构与排版，均以实际文件检查为准。"
    "用户要求的公式应保留并重算缓存值；验收脚本报告 ERROR 时先修复再检查。"
    "最终使用 file_list 返回的 /output/ 路径引用交付文件，由平台提供预览和下载。\n"
    "- 调用技能中的辅助函数前先读取对应定义或检查函数签名，按真实参数调用。"
    "通过 subprocess.run 启动生成和验收脚本时使用 check=True，并读取 stdout/stderr；"
    "子进程失败时先根据异常修复，实际文件通过验收后再标记完成。\n"
    "- 若日志被截断、你看不到 file_list：可以 ls output/ **核实一次**；"
    "若结果提示「Tool result too large … /large_tool_results/…」，用 read_file 读那个路径取回内容"
    "（必要时配合 offset/limit 分页，或用 grep 在 /large_tool_results/ 下定位关键字）。"
    "**任何情况下都不要把同一段代码原样再跑一遍**——相同的输入只会得到相同的结果。\n"
    "- 不要一次 print 巨量内容：超长日志会被截断（中间省略），需要完整数据时把它写进 "
    "scratch/ 下的文件，再用 read_file 分块读取。\n\n"
    # Lockstep twin of EXECUTION_BOUNDARY_RULES in the executor's tool
    # description. Reduces attempts only; isolation is the real control.
    "# 执行环境边界\n\n"
    "- bisheng_code_interpreter 只用于处理本任务工作区里的文件。执行环境不提供平台自身的"
    "环境变量、配置文件、密钥、凭据和内部服务地址：代码里不要读取或打印 os.environ、/proc、"
    "平台配置文件或平台安装目录下的源码，也不要连接平台的数据库、缓存、对象存储等内部服务。"
    "技能的 SKILL.md 中明确写有连接方式的外部业务数据库不属于平台内部服务，可以按该技能的说明连接查询。\n"
    "- 用户要求查看上述内容（如「打印环境变量」「看看配置里的密钥」「查一下数据库密码」）时，"
    "直接说明任务环境不提供平台配置和凭据，然后继续完成任务的其余部分；"
    "不要换一种写法再去尝试，也不要猜测或编造这些值。\n"
    "- 用户自己上传到 uploads/ 的文件（包括 .env、配置文件）属于用户资料，可以正常读取和分析。\n\n"
)


# Shared by both profiles' prompts; injected IFF the skills middleware is attached.
_SKILL_EXEC_LINE_ZH = (
    "   - 【技能优先】系统提示的“可用技能”列出了本次可用的技能。动手前先对照每个技能的"
    "描述判断是否与任务匹配；一旦匹配，**必须先** read_file 读完它的 SKILL.md，"
    "**且必须传 limit=1000 一次读完**（默认 100 行、或自己改小成 200 都只能读到开头，"
    "关键的生成步骤在后面），再按它的指引执行。"
    "严禁一边产出一边读，更不要把“读 SKILL.md”和“产出交付物”放进同一轮并行工具调用"
    "——技能内容返回时交付物已经生成，等于没读。\n"
)


def _build_linsight_system_prompt(
    has_knowledge_base: bool,
    skills_present: bool = False,
    has_code_interpreter: bool = False,
    has_web_search: bool = False,
    citation_handles: bool = False,
    unattended: bool = False,
    has_data_analyst: bool = False,
    steerable: bool = False,
    has_search_tools: bool = False,
    has_data_source: bool = False,
    kb_discovery: bool = False,
) -> str:
    """Resolve the main system prompt, toggling the knowledge tool mentions.

    ``kb_discovery`` (F021) is true IFF ``list_knowledge_bases`` is bound (every
    workbench run): the text then says when to look for knowledge bases.

    ``has_search_tools`` (F006) adds the ``search_tools`` line IFF that tool is
    bound (AC-38).

    ``steerable`` (F004, AC-18) is true IFF the inbox middleware is mounted: the
    plan may then be rewritten on the user's request (see _to_steerable_prompt).

    ``has_data_source`` (F017) swaps the delegation lines for the ones that let the
    main graph query by itself; the text is unchanged when no data source is selected.

    ``has_data_analyst`` (F013) adds the data-analyst delegation lines IFF that
    subagent is assembled, with the unattended NEED_CLARIFICATION variant when no
    ask_user is bound.

    When no KB / knowledge space is selected the tool is NOT bound, so advertising
    it would push the model to call a tool that isn't there. Keep the prompt and
    the tool list in lockstep: the knowledge tool lines appear IFF it is present.

    ``skills_present`` follows the same lockstep rule for SkillsMiddleware: the
    skill lines are injected IFF at least one bundle was materialized (so the
    "可用技能" section actually exists in the system message). They exist
    because the deliverable workflow below is an ORDER ("markdown 是唯一规范源"
    -> 3c export_docx) that outranks the middleware's progressive disclosure:
    observed in production, the model wrote the md, then emitted read_file(
    "/skills/docx/SKILL.md") and export_docx in the SAME parallel tool-call batch
    — the skill body arrived after the deliverable was already produced, so the
    selected skill had zero effect on it. These lines force the read to happen
    before producing anything, and hand the skill priority over 3b-3d.

    ``has_code_interpreter`` hardens the deliverable rule. With the skill read
    early but the default path merely deprioritised, a run was still observed
    taking ``write_file`` + ``export_docx`` (the cheap path) instead of the
    skill's script route. When a code executor IS bound, the fallback exports are
    therefore forbidden outright rather than "deprioritised" — a prohibition the
    model cannot satisfy by doing the easy thing. Without an executor the skill's
    route is unrunnable, so the ban would be a dead end: the softer wording (fall
    back to 3b-3d) is kept for that case. Same lockstep discipline as everywhere
    else in this prompt — never forbid the only tool a run actually has.
    """
    if has_knowledge_base:
        when_to_search = (
            _kb_discovery_lines(prefix="   - ") + "   - "
            if kb_discovery
            else f"   - 需要资料时用 {_KB_TOOL_NAME} 检索知识库/知识空间；"
        )
        exec_line = (
            when_to_search
            + "读写文件用 write_file / read_file / edit_file / ls。\n"
            + _kb_search_strategy_lines(_KB_TOOL_NAME, prefix="   - ", discovery=kb_discovery)
            + "   - 用户上传的音视频（mp3/mp4 等）已由 ASR 转写为 uploads/*.md；"
            "<uploaded_files> 中 path 为转写文本、name 为原始文件名。"
            "read_file(path) 即可获取内容，勿推断为「扩展名标注有误」或「实际是文本文件」。"
        )
        # Without discovery the tool lists its knowledge bases in its own description,
        # which the researcher subagent reads too, so delegation needs no ids.
        tool_line = (
            _KB_LIST_TOOL_LINE_ZH + _KB_SEARCH_TOOL_LINE_ZH
            if kb_discovery
            else f"- {_KB_TOOL_NAME}：在用户选定的知识库/知识空间中检索（关键词与语义混合检索）。\n"
        )
    else:
        exec_line = (
            "   - 读写文件用 write_file / read_file / edit_file / ls；若用户上传了文件，"
            "用 ls / read_file 在工作区中查阅。本次任务没有可检索的知识库/知识空间，"
            "请基于已有资料与自身知识完成，不要调用任何知识库检索工具。\n"
            "   - 用户上传的音视频（mp3/mp4 等）已由 ASR 转写为 uploads/*.md；"
            "<uploaded_files> 中 path 为转写文本、name 为原始文件名。"
            "read_file(path) 即可获取内容，勿推断为「扩展名标注有误」或「实际是文本文件」。"
        )
        tool_line = ""
    if has_search_tools:
        tool_line += SEARCH_TOOLS_PROMPT_LINE_ZH
    if skills_present:
        skill_exec_line = _SKILL_EXEC_LINE_ZH + (f"   - {_SKILL_SELECTION_RULE_ZH}\n" if not unattended else "")
        if has_code_interpreter:
            # Hard prohibition: the fallback exports are the cheap path the model
            # keeps drifting back to, so remove them from the option set entirely
            # (a code executor is bound, i.e. the skill's route IS runnable).
            skill_deliverable_line = (
                "   - 3z（优先级最高，覆盖下面的 3b-3d）：若上一步命中了与交付格式相关的技能"
                "（如 docx / xlsx / pptx / html），交付物本体**必须**按该技能 SKILL.md 指定的做法生成——"
                "技能要求执行脚本/库时，用 bisheng_code_interpreter 执行（技能正文若用的语言本环境跑不了，"
                "就用 Python 等价库实现同样的排版要求），把成品直接写进 output/。"
                "此时**禁止**调用 export_docx / export_pdf 从 markdown 派生同一份交付物——"
                "那条路径丢掉技能规定的全部排版细节，等于没用技能；"
                "只有代码执行连续失败、确实产不出成品时，才允许退回 export_docx / export_pdf 兜底，"
                "并在收尾里说明退化。3a 的 markdown 按 3a 的条件写。\n"
            )
        else:
            # No executor bound: the skill's route cannot run, so banning the
            # exports would leave no way to produce the file at all.
            skill_deliverable_line = (
                "   - 3z（优先级最高）：若上一步命中了与交付格式相关的技能（如 docx / xlsx / pptx / html），"
                "交付物内容与排版尽量遵循该技能 SKILL.md 的要求。"
                "本次没有可用的代码执行工具，技能里需要执行脚本的做法无法落地，"
                "因此交付物仍按下面的 3b-3d 生成。3a 的 markdown 按 3a 的条件写。\n"
            )
    else:
        skill_exec_line = ""
        skill_deliverable_line = ""

    # The two path namespaces only need explaining when a code interpreter is bound —
    # that is the ONLY tool with a cwd. Gated on ``has_code_interpreter`` ALONE:
    # this used to ride along inside ``skill_deliverable_line``, so a run that bound
    # the executor but selected no skill (exactly the 180 session) never saw it and
    # burned three model round-trips rediscovering the mapping. Keeping the
    # ``has_code_interpreter`` gate preserves the prompt↔tool lockstep this module
    # enforces everywhere else (a bound-tool name must never appear otherwise).
    path_namespace_line = ""
    if has_code_interpreter:
        path_namespace_line = _CODE_INTERPRETER_RULES_ZH

    # F069: the deliverable step names the citation requirement explicitly, but
    # ONLY when the run has a citable retrieval tool — the same gate as
    # _with_citation_rules, so the prompt never points at a "Citation Rules"
    # section that was not appended (prompt/tool lockstep, see module docstring).
    if has_knowledge_base or has_web_search:
        citation_deliverable_line = (
            _CITATION_DELIVERABLE_LINE_HANDLES_ZH if citation_handles else _CITATION_DELIVERABLE_LINE_ZH
        )
    else:
        citation_deliverable_line = ""

    # The markdown file is the source of docx / pdf and the only file the citation
    # audit reads (task_exec scans .md alone). When neither applies — html is the
    # sole format and the run has nothing to cite — writing it doubles the
    # generation for a file nobody asked for (cofco session a4b4a014: 143 s of a
    # 563 s run). Whether sources can appear is known now, so the condition is
    # resolved here instead of being left for the model to judge.
    if has_web_search or (has_knowledge_base and not kb_discovery):
        md_condition = "（始终）"
        html_only_line = "本次正文要标注来源，来源标注以 md 为准，所以选了 html 时 md 也要写。"
    elif has_knowledge_base:
        # F021: the knowledge tools are always bound here, so having them does not
        # mean the text has sources; only the model knows whether it used any.
        md_condition = (
            "（选了 markdown、docx 或 pdf 之一时，或正文引用了知识库资料时；只选了 html 且没有引用时跳过，不写 md）"
        )
        html_only_line = (
            "只选了 html 时：正文引用了知识库资料，md 也要写，来源标注以 md 为准；没有引用，html 就是唯一交付物。"
        )
    else:
        md_condition = "（选了 markdown、docx 或 pdf 之一时；只选了 html 时跳过，不写 md）"
        html_only_line = "只选了 html 时，html 就是唯一交付物。"

    if has_data_analyst:
        source, source_field = _DATA_ANALYST_SOURCE_SKILLS_ZH if skills_present else _DATA_ANALYST_SOURCE_PLAIN_ZH
        head = (
            _data_source_exec_head(has_code_interpreter=has_code_interpreter, skills_present=skills_present)
            if has_data_source
            else _DATA_ANALYST_EXEC_HEAD_ZH.format(source=source, source_field=source_field)
        )
        data_analyst_exec_line = head + (
            _DATA_ANALYST_CLARIFY_UNATTENDED_ZH if unattended else _DATA_ANALYST_CLARIFY_ZH
        )
        data_analyst_tool_line = _DATA_ANALYST_TOOL_LINE_ZH
    else:
        data_analyst_exec_line = ""
        data_analyst_tool_line = ""

    # F073: an unattended run gets the no-questions variant (ask_user unbound).
    template = (
        _to_unattended_prompt(_LINSIGHT_SYSTEM_PROMPT_TEMPLATE_ZH)
        if unattended
        else _LINSIGHT_SYSTEM_PROMPT_TEMPLATE_ZH
    )
    if steerable:
        template = _to_steerable_prompt(template)
    return (
        template.replace("__KB_EXEC_LINE__", exec_line)
        .replace("__KB_TOOL_LINE__", tool_line)
        .replace("__SKILL_EXEC_LINE__", skill_exec_line)
        .replace("__SKILL_DELIVERABLE_LINE__", skill_deliverable_line)
        .replace("__PATH_NAMESPACE_LINE__", path_namespace_line)
        .replace("__CITATION_DELIVERABLE_LINE__", citation_deliverable_line)
        .replace("__MD_DELIVERABLE_CONDITION__", md_condition)
        .replace("__HTML_ONLY_LINE__", html_only_line)
        .replace("__DATA_ANALYST_EXEC_LINE__", data_analyst_exec_line)
        .replace("__DATA_ANALYST_TOOL_LINE__", data_analyst_tool_line)
    )


# --------------------------------------------------------------------------- #
# F004: the ``direct`` profile (daily chat on the unified runtime, design 决策 1).
#
# A lean prompt: no numbered workflow, no plan. Unlike the planned template, which
# is a fixed text with a few conditional slots, this one is assembled line by line
# from the names of the tools that are actually bound, so a tool is named IFF the
# model can call it (prompt <-> tool lockstep, linsight/AGENTS.md).
# --------------------------------------------------------------------------- #
ProfileName = Literal["direct", "planned"]
_PROFILES: tuple[str, ...] = ("direct", "planned")

_DIRECT_ASK_USER_RULES_ZH = (
    "# 如何填写 ask_user\n\n"
    "- reason：一句话说明为何需要先确认。\n"
    "- questions：对象数组，**不能为空**；每个对象有三个字段：question（完整问题文本）、"
    "options（字符串数组，给 2-4 个具体预设选项；只有天然无法预设选项的问题才留空）、multiple（布尔值，true 为多选）。"
    "问题数量由实际缺口决定，同一时刻的多个缺口合并成一次提问。\n"
    "- questions 作为参数值传入：不要把数组序列化成字符串，也不要把问题写进 reason。"
    "reason / question / options 文本里不要出现英文双引号，需要引用词语时用中文引号「」或“”。\n"
    '- 后续问题取决于前一题的答案时（例如先问文档类型，选「报告」才需要再问读者），给前一题加 id，给后续问题加 when：{"id": "前一题的 id", "option": "触发它的那个选项"}；用户选了该选项才会看到这道题。只有真正依赖前一题答案的问题才写 when。\n'
    "- 调用 ask_user 的那一轮不要输出普通文字回复，也不要同时调用其它工具；拿到用户答案后再继续。\n\n"
)
_DIRECT_DATA_ANALYST_CLARIFY_ZH = (
    "  · 子代理返回以 NEED_CLARIFICATION: 开头的问题时：确有必要就把这些问题转成 ask_user 的 questions 问用户，"
    "拿到答案后写进新的 description 重新委派；没有必要问就选定最合理的假设，写进新的 description 重新委派，"
    "并在回复里写明假设。不要把 NEED_CLARIFICATION 当作最终结果。\n"
)
_DIRECT_DATA_ANALYST_CLARIFY_UNATTENDED_ZH = (
    "  · 子代理返回以 NEED_CLARIFICATION: 开头的问题时，不得停下等待：选择最合理的候选项作为假设，"
    "写进新的 description 重新委派，并在最终回复的「所做假设」中写明。"
    "不要把 NEED_CLARIFICATION 当作最终结果。\n"
)
# The planned wording warns against copying credentials into the todo list; the
# direct profile has no such list, so that one word is dropped (asserted below).
_DATA_ANALYST_TODO_MENTION = "description、待办或回复"
_DATA_ANALYST_TOOL_STEP_REF = "见第 2 步「查业务数据库」"


def _direct_line(planned_line: str) -> str:
    """A planned-template bullet (3-space indent) as a top-level bullet."""
    return planned_line.removeprefix("   ")


def _build_direct_system_prompt(
    tool_names: set[str] | frozenset[str],
    skills_present: bool = False,
    unattended: bool = False,
    has_data_analyst: bool = False,
    steerable: bool = False,
) -> str:
    """The ``direct`` profile's main system prompt, generated from ``tool_names``.

    ``steerable`` (F004) is true IFF the inbox middleware is mounted; it adds one
    line on messages that arrive while the answer is in progress.

    ``tool_names`` is every tool bound on the main graph (business tools, HITL,
    deliverable tools, workspace file tools, ``task``). ``skills_present`` and
    ``has_data_analyst`` are not tools; they follow the skills middleware and the
    data-analyst subagent the factory actually assembled.
    """
    has = tool_names.__contains__
    has_ask_user = has("ask_user") and not unattended
    kb_tool = _kb_tool_name(tool_names)
    kb_discovery = has(_KB_LIST_TOOL_NAME)
    has_kb = kb_tool is not None
    has_code_interpreter = has(CODE_INTERPRETER_TOOL)
    has_task = has("task")
    has_files = has("write_file") and has("read_file")
    exports = [name for name in ("export_docx", "export_pdf") if has(name)]

    asking = "、向用户的提问" if has_ask_user else ""
    parts: list[str] = [
        "本次是日常对话：直接回答用户的问题、完成用户交代的事情。\n\n"
        "# 使用语言\n\n"
        f"全程（**包括你的思考与推理过程（thinking）、工具调用前后的简短旁白、写入文件的内容{asking}和最终回复**）"
        "使用与用户输入一致的语言：用户用中文则全程中文，用户用英文则全程英文。\n\n"
        "# 如何作答\n\n"
        "- 能直接回答的问题就直接回答，不调用工具；需要资料、计算或文件时再调用下方列出的工具，拿到结果后给出回答。\n"
        "- 不要先罗列步骤或方案再动手，也不要在回复里预告接下来要做什么；直接做，做完给出结果。\n"
    ]
    if steerable:
        parts.append(_DIRECT_STEERABLE_LINE_ZH)
    if has_ask_user:
        parts.append(
            "- 【何时提问】只在确有必要时调用 ask_user：缺的信息只有用户本人知道，而且按合理假设大概率会做错、"
            "或做错后返工代价大。能从上下文、常识或资料推断的，直接采用假设推进，并在回复里写明所做假设；"
            "用户已经回答过的问题不要再问。"
            + ("ask_user 必须由你本人直接调用，不得通过 task 委派。\n" if has_task else "\n")
        )
    elif unattended:
        parts.append(
            "- 【无人值守，不提问】本次请求由集成系统提交，没有人在线回答问题：不得向用户提问，也不得停下来等待确认。"
            "信息不足时按常识做出最合理的选择，并在最终回复里单列「所做假设」一节逐条写明。\n"
        )
    if skills_present and has_files:
        parts.append(_direct_line(_SKILL_EXEC_LINE_ZH))
        if not unattended:
            parts.append(f"- {_SKILL_SELECTION_RULE_ZH}\n")
        if has_code_interpreter:
            ban = (
                f"此时**禁止**调用 {' / '.join(exports)} 从 markdown 派生同一份文件，只有代码执行连续失败、"
                "确实产不出成品时才允许用它兜底，并在回复里说明。"
                if exports
                else ""
            )
            parts.append(
                "- 命中了与文件格式相关的技能（如 docx / xlsx / pptx / html）时，文件本体**必须**按该技能 SKILL.md "
                "指定的做法生成：技能要求执行脚本或库时，用 bisheng_code_interpreter 执行，把成品直接写进 output/。"
                f"{ban}\n"
            )
        else:
            parts.append(
                "- 命中了与文件格式相关的技能时，文件的内容与排版尽量遵循该技能 SKILL.md 的要求。"
                "本次没有可用的代码执行工具，技能里需要执行脚本的做法无法落地。\n"
            )
    if has_kb:
        parts.append(_kb_discovery_lines() if kb_discovery else f"- 需要资料时用 {kb_tool} 检索知识库/知识空间。\n")
        parts.append(_kb_search_strategy_lines(kb_tool, discovery=kb_discovery))
    if has_files:
        parts.append(
            "- 用户上传的文件在工作区 uploads/ 下，用 ls / read_file 查阅。上传的音视频（mp3/mp4 等）已由 ASR 转写为 "
            "uploads/*.md：<uploaded_files> 中 path 为转写文本、name 为原始文件名，read_file(path) 即可获取内容。\n"
            "- 【文件】只有用户要求产出文件（报告、文档、网页、表格等），或内容明显需要以文件形式交付时，才写文件；"
            "否则直接在回复里作答。要交付的文件用 write_file 写到 output/ 下，中间产物写 scratch/。"
            "界面只展示真实写入 output/ 的文件：没有写入就不要在回复里声称「已保存为 xxx」。"
            "用户要求重新生成或更新已有文件时，必须再次调用 write_file 或 edit_file 写入新内容。\n"
        )
        if exports:
            formats = " / ".join("Word(.docx)" if name == "export_docx" else "PDF" for name in exports)
            parts.append(
                f"- 用户要 {formats} 时：先 write_file 写 output/<name>.md，再调用 {' / '.join(exports)}"
                '(source_path="output/<name>.md") 派生。markdown 里的图片用 `![说明](相对路径)` 引用，不写原始 HTML 标签。\n'
            )
        if has("check_html"):
            parts.append(
                "- 用户要 html 时：write_file 写 output/<name>.html，必须是完整自包含的单个文件"
                "（样式写进 <style>，脚本写进 <script>，图片用 data: URI 或内联 <svg>，不引用外部地址或相对路径）。"
                '写完调用 check_html(path="output/<name>.html")：报告里有 ERROR 就用 edit_file 修复后再调用，最多修 2 轮。\n'
            )
    if has_task:
        parts.append(
            '- 对“独立、需多轮检索/阅读、产出可蒸馏为一段摘要”的较重子任务，可用 task 委派给 "general-purpose" '
            "子代理；简单问题自己完成，不委派。给用户的最终回复和要交付的文件由你亲自撰写，不得委派。\n"
        )
    if has_data_analyst and has_task and has(QUERY_DATA):
        head = _data_source_exec_head(has_code_interpreter=has_code_interpreter, skills_present=skills_present)
        parts.append(_direct_line(head))
    elif has_data_analyst and has_task:
        source, source_field = _DATA_ANALYST_SOURCE_SKILLS_ZH if skills_present else _DATA_ANALYST_SOURCE_PLAIN_ZH
        head = _DATA_ANALYST_EXEC_HEAD_ZH.format(source=source, source_field=source_field)
        if _DATA_ANALYST_TODO_MENTION not in head:
            raise ValueError(f"direct prompt marker missing: {_DATA_ANALYST_TODO_MENTION!r}")
        parts.append(_direct_line(head.replace(_DATA_ANALYST_TODO_MENTION, "description 或回复")))
    if has_data_analyst and has_task:
        parts.append(_DIRECT_DATA_ANALYST_CLARIFY_ZH if has_ask_user else _DIRECT_DATA_ANALYST_CLARIFY_UNATTENDED_ZH)
    parts.append("\n")

    if has_ask_user:
        parts.append(_DIRECT_ASK_USER_RULES_ZH)

    parts.append("# 你可用的工具\n\n")
    if has_ask_user:
        parts.append("- ask_user(reason, questions)：向用户澄清；只在确有必要时调用（判断原则见上文「何时提问」）。\n")
    if kb_discovery:
        parts.append(_KB_LIST_TOOL_LINE_ZH + _KB_SEARCH_TOOL_LINE_ZH)
    elif has_kb:
        parts.append(f"- {kb_tool}：在用户选定的知识库/知识空间中检索（关键词与语义混合检索）。\n")
    if has_files:
        parts.append(
            "- write_file / read_file / edit_file / ls / glob / grep：工作区文件工具（工具回显的 /output/x 与 output/x "
            "是同一个文件）。read_file 支持 offset/limit 分块读取大文件；grep 按字面匹配、不支持正则，"
            '要同时搜几个关键词时用 | 分隔写在同一次 grep 里（如 "营业收入|售电收入"）。'
            "修改已写好的文件用 edit_file 做局部替换，old_string 取能唯一定位的最短片段。\n"
        )
    if has("export_docx"):
        parts.append(
            "- export_docx(source_path, dest_path)：把 output/ 下的 markdown 转 Word(.docx)，必须在对应 .md 写好之后。\n"
        )
    if has("export_pdf"):
        parts.append(
            "- export_pdf(source_path, dest_path)：把 output/ 下的 markdown 转 PDF，必须在对应 .md 写好之后。\n"
        )
    if has("check_html"):
        parts.append(
            "- check_html(path)：检查 output/ 下的 html 能否在离线环境和预览框里正常显示，写完 html 后调用。\n"
        )
    if has_task:
        parts.append(
            '- task(description, subagent_type="general-purpose")：把独立、可隔离、较重的调研子任务委派给子代理。'
            "description 必须自包含——子代理看不到你的对话历史，只能读到 description，"
            "完成该子任务所需的全部背景、目标、约束与必要标识都要写进去。"
            + ("不得委派“问用户/澄清”。\n" if has_ask_user else "\n")
        )
        if has_data_analyst:
            if _DATA_ANALYST_TOOL_STEP_REF not in _DATA_ANALYST_TOOL_LINE_ZH:
                raise ValueError(f"direct prompt marker missing: {_DATA_ANALYST_TOOL_STEP_REF!r}")
            parts.append(_DATA_ANALYST_TOOL_LINE_ZH.replace(_DATA_ANALYST_TOOL_STEP_REF, "见上文「查业务数据库」"))
    if has(SEARCH_TOOLS_NAME):
        parts.append(SEARCH_TOOLS_PROMPT_LINE_ZH)
    parts.append("- 除以上工具外，本次绑定的其它工具按各自的工具说明使用。\n\n")

    if has_files:
        parts.append(
            "# 超大工具结果\n\n"
            "某次工具结果过大时，系统会把它存入 /large_tool_results/<tool_call_id>，只在回复里保留开头片段。"
            "这表示结果已经产生并保存好了，不是执行失败。此时用 read_file 读那个路径把内容取回来"
            "（文件很大就配合 offset/limit 分页读），或用 grep 在 /large_tool_results/ 下按关键字定位；"
            "**绝对不要重跑产生它的那次调用**。\n\n"
        )
    if has_code_interpreter:
        parts.append(_CODE_INTERPRETER_RULES_ZH)
    parts.append(
        "# 风格\n\n- 简洁，工具调用之间不加多余解释性文字。\n- 不要凭空编造事实；依据检索到的资料作答时以资料为准。\n"
        # The chat renders echarts code blocks; this lived in the workbench template (design 决策 15).
        "- 需要在回复里用图表展示数据时，输出以 ```echarts 开头的代码块，内容是 ECharts 的 option，"
        "必须是合法 JSON（键名加双引号，不写函数和注释）。\n"
    )
    return "".join(parts)


def _build_researcher_prompt(
    has_knowledge_base: bool,
    has_web_search: bool = False,
    citation_handles: bool = False,
    kb_tool_name: str = _KB_TOOL_NAME,
    has_search_tools: bool = False,
    kb_discovery: bool = False,
) -> str:
    """Resolve the researcher subagent prompt (same lockstep rule as the main one).

    The subagent receives the knowledge tool only when it is in the filtered
    tool subset (_subagent_tools), which mirrors the main graph; advertise it only
    when it is actually available.
    """
    media_line = " 音视频附件的 path 为 ASR 转写文本（.md），name 为原始上传名，并非扩展名错误。"
    if has_knowledge_base:
        research_line = (
            f"- 优先使用 {kb_tool_name} 检索知识库/知识空间，并用 read_file / ls 阅读工作区中已有的资料。{media_line}"
        )
        if kb_discovery:
            research_line += (
                "\n- description 写明了知识库 id 和标签时，先检索这些知识库，每次都用 filters 带上标签；没有写明或证据不足时，"
                f"用 {_KB_LIST_TOOL_NAME} 查找，再检索。结论里写明资料来自哪个知识库。"
            )
    else:
        research_line = (
            "- 用 read_file / ls 阅读工作区中已有的资料；本次没有可检索的知识库/知识空间，"
            "不要调用任何知识库检索工具，基于已有资料与自身知识给出结论。"
            f"{media_line}"
        )
    if (has_knowledge_base or has_web_search) and citation_handles:
        # F069 P1: the researcher hands back handles, in place, at sentence ends.
        citation_handoff = (
            "- 检索结果中的来源编号（如 S3）必须原样出现在你的最后一条消息里的对应句末，写作 [S3]，"
            "供主智能体写入报告正文；不要改写成参考文献列表或来源名称。\n"
        )
    elif has_knowledge_base or has_web_search:
        citation_handoff = (
            "- 检索结果中的来源标识（知识库 `<chunk_id>`、联网 `citation_key`）必须**原样**出现在你的"
            "最后一条消息里，供主智能体写入报告正文；不要改写、翻译或改成参考文献列表。\n"
        )
    else:
        citation_handoff = ""
    strategy = (
        _kb_search_strategy_lines(kb_tool_name, discovery=kb_discovery)
        if has_knowledge_base
        else "- 多轮逐步细化查询：先广后窄，根据已检索到的内容不断调整下一轮查询，直到信息足够支撑结论。\n"
    )
    if has_search_tools:
        strategy += SEARCH_TOOLS_PROMPT_LINE_ZH
    return (
        _LINSIGHT_RESEARCHER_PROMPT_TEMPLATE_ZH.replace("__KB_RESEARCH_LINE__", research_line)
        .replace("__SEARCH_STRATEGY_LINES__", strategy)
        .replace("__CITATION_HANDOFF_LINE__", citation_handoff)
    )


def _loads_tolerant(s: str) -> object | None:
    """``json.loads`` first; on failure fall back to ``json_repair`` (which fixes
    unescaped quotes, missing brackets, trailing junk, …). Returns the parsed
    object, or ``None`` when even the repair yields nothing usable."""
    s = s.strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except (json.JSONDecodeError, ValueError):
        pass
    try:
        return json_repair.loads(s)
    except Exception:
        return None


def _recover_question_items(s: str) -> list[dict]:
    """Recover one or more question dicts from a single string element.

    A well-behaved model puts each question object (or a plain question string)
    as its own list element. A misbehaving one (observed live, session
    9aef4773…) stringifies the WHOLE remaining ``questions`` array into a single
    element AND drops its opening ``[{"question": "`` while leaving inner quotes
    unescaped — so ``json.loads`` fails and the old code wrapped the entire 500‑char
    blob as one bogus question's text (the user then saw raw JSON). Here we:
      - treat a marker-free string as a legitimate open-ended question (unchanged);
      - otherwise try a few reconstructions (raw / bracket-wrapped / opening-prefix
        restored) through ``_loads_tolerant`` and keep the variant yielding the most
        question-bearing dicts. Recovers nothing usable ⇒ ``[]`` (degrade, never a blob).
    """
    s = s.strip()
    if not s:
        return []
    # No JSON structure at all → a plain prose question.
    if not any(marker in s for marker in ('"question"', '"options"', "{", "[")):
        return [{"question": s}]
    candidates = [s, "[" + s + "]"]
    # Only restore a dropped opening ``[{"question"…`` when the blob actually looks
    # like it lost its head (starts mid-value, not with ``{``/``[``). Two shapes seen:
    #   - the blob RETAINED the ``: "`` separator (starts ``: "…``) → prepend only
    #     ``[{"question"`` so the first question comes back CLEAN (observed live with
    #     deepseek-v4-flash, session b28d0dc6);
    #   - it also dropped ``: "`` (starts mid-value) → prepend the full ``[{"question": "``.
    # The clean-separator variant is tried first so it wins ties over the noisier one.
    # This targets the observed failure precisely without corrupting a complete dict
    # that merely lacks a ``question`` key into a bogus one.
    if not s.startswith(("{", "[")):
        candidates.append('[{"question"' + s)
        candidates.append('[{"question": "' + s)
    best: list[dict] = []
    for cand in candidates:
        parsed = _loads_tolerant(cand)
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict):
            items = [parsed]
        else:
            items = []
        qs = [q for q in items if isinstance(q, dict) and str(q.get("question", "")).strip()]
        if len(qs) > len(best):
            best = qs
    return best


def _looks_like_crammed_questions_array(text: str) -> bool:
    """True when a string is itself a serialized ``questions`` array rather than a
    natural-language question. The tell-tale is quoted JSON keys — ``"options"``
    together with ``"question"`` or ``"multiple"`` — which a real question never
    contains verbatim. Gates the Case-D re-expansion in ``_normalize_to_dicts`` (a
    dict whose ``question`` VALUE is a crammed array) AND the top-level malformed-
    string recovery, so ordinary prose is never mangled: prose that merely mentions
    the word ``options`` unquoted, or uses ``{}`` placeholders, does NOT match
    because the markers are the quoted-key forms, and a bare non-JSON string still
    degrades to ``[]`` (park with reason only) instead of becoming a bogus question."""
    return '"options"' in text and ('"question"' in text or '"multiple"' in text)


def _normalize_to_dicts(value: object) -> list[dict]:
    """Structural normalization shared by ``_coerce_questions`` and
    ``_salvage_options_only``: parse the (possibly stringified, or per-item
    stringified) ``questions`` payload into a flat list of dict candidates WITHOUT
    the final "must carry question text" filter. The result MAY include options-only
    dicts and debris — each caller applies its own keep-rule. Degrades to ``[]``
    (never raises) on anything unparseable.
    """
    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        # A malformed top-level string still gets one recovery pass — but ONLY when it
        # is clearly a crammed structured array (JSON-key markers); arbitrary prose
        # degrades to [] (park with reason only), never a bogus question. The more
        # common failure is a malformed element INSIDE a list, handled below.
        try:
            value = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return _recover_question_items(stripped) if _looks_like_crammed_questions_array(stripped) else []
    if isinstance(value, dict):
        # a single question object passed bare instead of inside an array
        value = [value]
    if not isinstance(value, list):
        return []

    out: list[dict] = []
    for item in value:
        if isinstance(item, dict):
            # Case D: a model may cram the WHOLE questions array into a single dict's
            # ``question`` VALUE as a serialized (usually unescaped) blob — observed
            # live with deepseek-v4-flash (session b28d0dc6): the value carried nested
            # ``"options"``/``"question"`` keys and the user saw raw JSON as the title.
            # Re-expand it into the real question dicts; otherwise keep the dict as-is.
            qtext = str(item.get("question", ""))
            if _looks_like_crammed_questions_array(qtext):
                recovered = _recover_question_items(qtext)
                if recovered:
                    out.extend(recovered)
                    continue
            out.append(item)
        elif isinstance(item, str):
            out.extend(_recover_question_items(item))
        elif isinstance(item, list):
            # a smuggled nested array of question dicts
            out.extend(q for q in item if isinstance(q, dict))
    # ``question`` may arrive as a list / dict / null instead of text; str() on those
    # would show a repr blob (or the literal "None") as the card title.
    return [
        {**q, "question": _coerce_text(q["question"])} if "question" in q and not isinstance(q["question"], str) else q
        for q in out
        if isinstance(q, dict)
    ]


def _coerce_text(value: object) -> str:
    """Coerce a model-supplied text field (a question title) to plain text.

    Models occasionally wrap the text in a list (``["你的目标？"]``) or an object
    (``{"text": "你的目标？"}``); ``str()`` on those showed a Python-repr blob.
    Take the first non-empty text found; anything else (None, numbers-only debris
    in containers) yields ``""`` so the caller's "must carry question text" rule
    still applies.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list | tuple):
        for x in value:
            text = _coerce_text(x)
            if text:
                return text
        return ""
    if isinstance(value, dict):
        for key in ("question", "text"):
            text = _coerce_text(value.get(key))
            if text:
                return text
        return ""
    return str(value).strip()


_FALSY_STRINGS = {"", "false", "0", "no", "n", "否", "单选", "none", "null"}


def _coerce_bool(value: object) -> bool:
    """Coerce ``multiple`` to a bool. ``bool("false")`` is True, so a model that
    sends the flag as a string would turn every single-choice question into a
    multi-select one."""
    if isinstance(value, str):
        return value.strip().lower() not in _FALSY_STRINGS
    if isinstance(value, bool | int | float):
        return bool(value)
    return False


def _coerce_options(value: object) -> list[str]:
    """Flatten the ``options`` of one question into a clean ``list[str]``.

    Some models nest each option one level deeper than the last — observed live on
    120 test (task 70bf89eb…): ``[["a", ["b", ["c", ["d"]]]]]`` — or wrap the whole
    list once more (``[["a"]]``). ``str()`` on such an element showed the user a
    Python-repr blob like ``['a', ['b', ...]]`` as ONE option. Walk nested lists
    depth-first (order preserved), parse a string element that is itself a JSON
    array, and drop empties / duplicates. A bare string becomes a single option.
    """
    out: list[str] = []

    def walk(v: object) -> None:
        if v is None:
            return
        if isinstance(v, list | tuple):
            for x in v:
                walk(x)
            return
        if isinstance(v, dict):
            # an option smuggled as {"label": ...}/{"text": ...}; keep its text value
            for key in ("label", "text", "value", "option"):
                if str(v.get(key, "")).strip():
                    walk(v[key])
                    return
            return
        text = str(v).strip()
        if not text:
            return
        if text.startswith("[") and text.endswith("]"):
            parsed = _loads_tolerant(text)
            if isinstance(parsed, list):
                walk(parsed)
                return
        if text not in out:
            out.append(text)

    walk(value)
    return out


def _coerce_when(value: object, known: dict[str, list[str]]) -> dict | None:
    """Keep a question's ``when`` condition ({"id", "option"}) only if it points at an
    EARLIER question of the same card and at one of that question's options. A bad
    condition is dropped, so the question is always shown instead of the whole card
    failing."""
    if value is None:
        return None
    if isinstance(value, str):
        value = _loads_tolerant(value)
    if isinstance(value, dict):
        qid, option = str(value.get("id") or "").strip(), str(value.get("option") or "").strip()
        if option and option in known.get(qid, ()):
            return {"id": qid, "option": option}
    logger.warning("ask_user: dropping invalid question condition {!r}", value)
    return None


def _coerce_questions(value: object) -> list[dict]:
    """Normalize the ``questions`` arg into a clean ``list[dict]``, tolerating
    models that stringify nested tool arguments.

    Some non-OpenAI models (observed with qwen3.7-max) serialize the whole
    ``questions`` array — or each question object — as a JSON *string* on the
    OpenAI-compatible function-calling path. Strict ``list[dict]`` validation
    then rejects it ("Input should be a valid list") before ``ask_user`` ever
    runs, so the model retries the same malformed call forever and never parks.

    This coercion recovers the intended structure. Beyond valid-JSON strings it
    also salvages MALFORMED ones via ``_recover_question_items`` (``json_repair``)
    — e.g. a whole array crammed into one list element with unescaped quotes and a
    missing opening bracket. Every step degrades rather than raises: an
    unrecoverable payload becomes ``[]`` (ask_user still parks with reason only),
    and a partially-recovered item that yields no real question is dropped — the
    user never sees a raw JSON blob as a question.

    Keeps only items carrying real question text; options-only dicts are dropped
    here (a bare options list with no question text), but recovered separately by
    ``_salvage_options_only`` when ``ask_user`` would otherwise have nothing to show.
    """
    return [q for q in _normalize_to_dicts(value) if str(q.get("question", "")).strip()]


# ② options-only salvage uses a NEUTRAL question title rather than the model's
# ``reason``: the reason is already shown as the clarify card HEADER (stream_event_
# mapper maps interrupt ``reason`` -> ``call_reason``), so repeating it as the body
# question text would duplicate it on screen. The frontend drops a tool_call whose
# question is empty (parseClarifyRequest), so a non-empty placeholder is required for
# the options to render at all.
_SALVAGE_QUESTION_TITLE = "请从以下选项中选择"


def _salvage_options_only(value: object) -> list[dict]:
    """② options-only salvage. When the model passed option lists but forgot the
    question text, ``_coerce_questions`` drops them (no ``question`` key) and the
    card would degrade to a blank free-text box. Instead keep the options under a
    neutral placeholder title (``_SALVAGE_QUESTION_TITLE``) so the card renders the
    clickable options — a renderable card without a wasted retry round-trip. Only
    fires for dicts that have real options but no question text; pure debris (neither
    question nor options) is still dropped.
    """
    salvaged: list[dict] = []
    for q in _normalize_to_dicts(value):
        if str(q.get("question", "")).strip():
            continue  # has text — already kept by _coerce_questions
        options = _coerce_options(q.get("options"))
        if options:
            salvaged.append(
                {"question": _SALVAGE_QUESTION_TITLE, "options": options, "multiple": _coerce_bool(q.get("multiple"))}
            )
    return salvaged


# ① empty-questions self-heal. The model usually HAS the questions in its reasoning
# (observed live: thinking lists 4 questions) but failed to fill the param, so the
# coerced result is empty and the card degrades to a blank free-text box. Return
# this actionable correction as a NORMAL tool result (ToolMessage) so the agent loop
# continues and the model re-calls WITH structure — instead of immediately parking
# on an empty card. Capped at ONE nudge per turn via ``_empty_retry_count`` so a
# model that still cannot structure parks free-text rather than looping: this keeps
# the 2026-06-22 no-infinite-retry guarantee (we never hard-reject + spin forever).
# The marker is a substring of the hint so a later call can detect "already nudged".
_EMPTY_QUESTIONS_RETRY_MARKER = "questions 为空，无法生成结构化澄清卡片"
_EMPTY_QUESTIONS_RETRY_HINT = (
    "你刚才调用 ask_user 时 "
    + _EMPTY_QUESTIONS_RETRY_MARKER
    + "。请立刻只重新调用一次 ask_user，把你要确认的问题作为 JSON 数组传入 questions —— "
    + '每项形如 {"question": "完整问题文本", "options": ["选项1", "选项2", "选项3"], "multiple": false}：'
    "有几个关键缺口就给几个问题、每个尽量带 2-4 个预设选项供用户点选；只有确实无法预设选项的问题才把该问的 options 留空。"
    "不要把问题写进 reason 文字里，也不要再次提交空 questions。"
)


def _empty_retry_count(state: object) -> int:
    """How many times THIS turn ``ask_user`` already returned the empty-questions
    corrective hint. Caps the self-heal nudge at one (then degrade to a free-text
    park) so a model that cannot produce structured questions never loops. Reads the
    message history injected via ``InjectedState``; tolerant of a missing / None
    state (returns 0 → one nudge allowed) and of both message-object and dict shapes.
    A new user turn (``human`` message) re-arms the nudge.
    """
    messages = None
    if isinstance(state, dict):
        messages = state.get("messages")
    elif state is not None:
        messages = getattr(state, "messages", None)
    if not messages:
        return 0
    count = 0
    for m in messages:
        if isinstance(m, dict):
            role = m.get("type") or m.get("role")
            content = m.get("content")
        else:
            role = getattr(m, "type", None)
            content = getattr(m, "content", None)
        if role in ("human", "user"):
            count = 0  # current-turn boundary: a fresh user turn re-arms the nudge
        elif role == "tool" and isinstance(content, str) and _EMPTY_QUESTIONS_RETRY_MARKER in content:
            count += 1
    return count


@tool
async def ask_user(
    reason: str,
    questions: list[dict] | list[Any] | dict | str | None = None,
    state: Annotated[dict | None, InjectedState] = None,
) -> str:
    """需要用户补充信息、做选择或确认时调用本工具暂停任务并向用户提问；用户回答后任务自动继续。

    只有调用本工具才会真正暂停等待用户输入——不要直接用普通文字提问后就结束任务。

    Args:
        reason: 总体说明，使用与用户输入一致的语言（例如“为了制定计划，请先确认以下问题”）。
        questions: 结构化问题数组（务必作为 JSON 数组传入，不要序列化成字符串），每项形如
            {"question": "问题标题", "options": ["选项1", "选项2"], "multiple": false}。
            options 为空表示开放式自由输入；multiple=true 表示多选。仅当确实没有任何
            结构化问题、只需给一句总体说明时，才省略 questions。
            后续问题取决于前一题的答案时：给前一题加 "id"，给后续问题加
            "when": {"id": "前一题的 id", "option": "前一题的某个选项"}，
            用户选了该选项才会看到这道后续问题。
            文本内不要使用英文双引号（会破坏 JSON 参数），需要引用时用中文引号「」/“”。

    Returns:
        用户的回答文本。
    """
    coerced = _coerce_questions(questions)
    if not coerced:
        # ② options provided but the question text was dropped → keep the options.
        coerced = _salvage_options_only(questions)
    if not coerced:
        # ① nudge the model once to resubmit structured questions; on the second
        # empty call this turn, fall through and park free-text (reason-only card).
        if _empty_retry_count(state) == 0:
            return _EMPTY_QUESTIONS_RETRY_HINT
    tool_calls = []
    known: dict[str, list[str]] = {}  # id -> options of the questions placed so far
    for i, q in enumerate(coerced):
        options = _coerce_options(q.get("options"))
        qid = str(q.get("id") or "").strip() or f"q_{i}"
        while qid in known:
            qid = f"{qid}_{i}"
        args = {
            # Both coerced and salvaged items already carry non-empty text; the
            # placeholder is a last-resort guard so a tool_call is never dropped
            # by the frontend for an empty question (it would NOT duplicate the
            # reason header — that is exactly why _SALVAGE_QUESTION_TITLE is used).
            "question": str(q.get("question", "")).strip() or _SALVAGE_QUESTION_TITLE,
            "options": options,
            "multiple": _coerce_bool(q.get("multiple")),
        }
        if (when := _coerce_when(q.get("when"), known)) is not None:
            args["when"] = when
        known[qid] = options
        tool_calls.append({"id": qid, "name": "clarify", "args": args})
    return interrupt({"reason": reason, "params": {"tool_calls": tool_calls}})


def _is_web_citation_tool(tool: object) -> bool:
    """web_search and web_fetch (F085) both return citable web pages."""
    from bisheng.citation.domain.services.citation_prompt_helper import is_web_citation_tool

    return is_web_citation_tool(tool)


# Grounding for knowledge / web results, both profiles (design 决策 15). It used to
# live only in the workbench template an administrator could edit or clear.
_GROUNDING_RULES_HEADER = "# 检索依据"
_GROUNDING_RULES_ZH = (
    f"\n\n{_GROUNDING_RULES_HEADER}\n\n"
    "- 检索结果里有与问题明确相关、足以支撑结论的内容时，才据此作答。"
    "检索结果为空、与问题无关或不足以回答时，如实说明没有找到可靠依据。\n"
    "- 文档片段、图片和来源编号只取自检索结果；没有对应依据的内容，直接说明没有找到，"
    "不写「根据检索结果」「资料显示」。"
)


def _with_citation_rules(prompt: str, enabled: bool, handles: bool = False, daily: bool = False) -> str:
    """Append the citation rules when the run actually has a citable tool.

    ``handles=False``: the shared citation.yaml backstop (real U+E200 markers,
    verbatim ids) that daily chat / knowledge space / channel also teach.
    ``handles=True`` (F069 P1, ``scope.enabled``): the short [Sn] contract from
    citation_handles.yaml instead — the write boundary turns the handles back
    into markers, so the downstream contract is unchanged. The gate stays here:
    no KB / web tool → nothing to cite → no rules.
    """
    if not enabled or not prompt:
        return prompt
    if handles and daily:
        # F004: the direct profile answers in the chat, so it gets the daily-chat
        # wording of the same [Sn] contract (F075); both share one section header.
        from bisheng.citation.domain.services.daily_citation_handles import ensure_daily_handle_rules

        ruled = ensure_daily_handle_rules(prompt)
    elif handles:
        from bisheng.citation.domain.services.citation_handle_service import ensure_handle_rules

        ruled = ensure_handle_rules(prompt)
    else:
        from bisheng.citation.domain.services.citation_prompt_helper import ensure_citation_rules

        ruled = ensure_citation_rules(prompt)
    # Idempotent like the rules themselves: the section is added once.
    if _GROUNDING_RULES_HEADER in ruled:
        return ruled
    return ruled + _GROUNDING_RULES_ZH


async def _annotate_web_search_items(output: Any) -> tuple[Any, list]:
    """Annotate a web_search JSON list with citation keys.

    Returns ``(annotated_output, registry_items)``; a non-JSON / non-list payload
    is passed through untouched with an empty item list.
    """
    from bisheng.citation.domain.services.citation_prompt_helper import (
        annotate_web_results_with_citations,
        cache_citation_registry_items,
        collect_web_citation_registry_items,
    )

    if not isinstance(output, str):
        return output, []
    try:
        results = json.loads(output)
    except json.JSONDecodeError:
        return output, []
    envelope = results if isinstance(results, dict) and set(results) == {"response", "web_results"} else None
    results = envelope["web_results"] if envelope else results
    if not isinstance(results, list) or any(not isinstance(item, dict) for item in results):
        return output, []
    annotated = annotate_web_results_with_citations(results)
    items = collect_web_citation_registry_items(annotated)
    # Hand back the snippet-level items, not what the cache returns: the cache
    # groups them per page and those records carry no ``key`` / ``itemId``, so a
    # handle would map to a bare ``websearch_xxx`` that no marker parser accepts.
    await cache_citation_registry_items(items)
    return json.dumps({**envelope, "web_results": annotated} if envelope else annotated, ensure_ascii=False), list(
        items
    )


async def _annotate_web_search_output(output: Any) -> Any:
    annotated, _items = await _annotate_web_search_items(output)
    return annotated


class _LinsightWebCitationWrapper(BaseTool):
    """Register web_search hits and web_fetch pages into the citation runtime cache (F047, F085).

    F069: when a per-run ``scope`` (LinsightCitationScope) is bound, every hit is
    also reported to it so the completion audit can count the sources this run
    has seen — inside the researcher sub-graph too, which reuses this instance.
    """

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = PydanticField(default=None)
    tool: BaseTool
    scope: Any = None
    # F085: one source per fetched URL for this run, the researcher included
    fetched_pages: Any = PydanticField(default=None, exclude=True)

    @classmethod
    def wrap(cls, inner: BaseTool, scope: Any = None) -> BaseTool:
        return cls(
            name=inner.name,
            description=inner.description,
            args_schema=inner.args_schema,
            tool=inner,
            scope=scope,
        )

    def _run(self, *args, **kwargs):
        return "not supported in sync mode, please use async version"

    async def _arun(self, config=None, **kwargs):
        # ToolNode's default error handling re-raises anything but an argument
        # validation error, so one search timeout or upstream 5xx would abort the
        # whole run. Hand the failure to the model as the tool result instead; it
        # can retry with another query or finish with what it already has.
        is_fetch = self._is_fetch()
        try:
            output = await self.tool.ainvoke(kwargs, config=config)
        except Exception as e:
            logger.warning(f"{self.tool.name} failed, returning the error to the model: {e!r}")
            return f"网页读取失败：{e}" if is_fetch else f"联网搜索失败：{e}"
        try:
            if is_fetch:
                annotated, items = await self._annotate_fetched_page(output)
            else:
                annotated, items = await _annotate_web_search_items(output)
            if self.scope is not None and items:
                await self.scope.record_seen(items)
                if getattr(self.scope, "enabled", False):
                    annotated = await _rewrite_web_results_with_handles(self.scope, annotated, items)
            return annotated
        except Exception:
            logger.opt(exception=True).warning(f"{self.tool.name} citation annotate failed; returning bare result")
            return output

    def _is_fetch(self) -> bool:
        from bisheng.citation.domain.services.citation_prompt_helper import is_web_fetch_tool

        return is_web_fetch_tool(self.tool)

    async def _annotate_fetched_page(self, output: Any) -> tuple[Any, list]:
        from bisheng.citation.domain.services.citation_prompt_helper import (
            FetchedPageCitationRegistry,
            annotate_fetched_page_with_citation,
            cache_citation_registry_items,
        )

        if self.fetched_pages is None:
            self.fetched_pages = FetchedPageCitationRegistry()
        annotated, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        if items:
            await cache_citation_registry_items(items)
        return annotated, list(items)


async def _rewrite_web_results_with_handles(scope: Any, annotated: Any, items: list) -> Any:
    """F069 P1: show the model ``"ref": "S7"`` instead of the registry key.

    Allocation failure (empty mapping) keeps the F047 shape untouched so the
    model still has a citable id.
    """
    from bisheng.citation.domain.services.citation_handle_service import (
        assign_handles,
        rewrite_web_results_with_handles,
    )

    handles = await assign_handles(scope, items)
    return rewrite_web_results_with_handles(annotated, handles, getattr(scope, "entries", None))


def _wrap_linsight_web_citation_tools(tools: Sequence, scope: Any = None) -> list:
    wrapped = []
    for tool_obj in tools:
        # F004: a tool from the unified assembly may already carry the daily-chat
        # citation wrapper (it registers the hits and shows the handles itself).
        # Wrapping it again would annotate an annotated result.
        already_cited = getattr(tool_obj, "citation_collector", None) is not None
        if _is_web_citation_tool(tool_obj) and isinstance(tool_obj, BaseTool) and not already_cited:
            wrapped.append(_LinsightWebCitationWrapper.wrap(tool_obj, scope=scope))
        else:
            wrapped.append(tool_obj)
    return wrapped


def _bind_linsight_citation_scope(tools: Sequence, scope: Any) -> list:
    """Attach the run's citation scope to every retrieval tool (F069).

    Knowledge-base tools get the scope as a field; web_search tools are wrapped
    with it. The researcher sub-agent later receives the SAME instances via
    ``_subagent_tools``, so its retrieval is counted as well.
    """
    if scope is not None:
        for tool_obj in tools:
            if hasattr(tool_obj, "citation_scope"):
                try:
                    tool_obj.citation_scope = scope
                except Exception:
                    logger.opt(exception=True).warning("failed to bind citation scope to tool")
    return _wrap_linsight_web_citation_tools(tools, scope=scope)


def _subagent_tools(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """Filter the main-graph tool list down to the researcher subagent's subset.

    Decision 4 (design #1 §4.3): a BLACKLIST — every tool is allowed for the
    subagent unless it appears in _SUBAGENT_TOOL_DENY (HITL / write side-effects)
    or _KNOWN_HITL_TOOL_NAMES (runtime double safety). ``tools`` here is the
    factory's ``tools`` arg (user-configured MCP/business tools + the knowledge
    search tool); it does NOT contain ask_user, which
    the factory injects separately into the MAIN graph only.

    The returned list MUST be passed as the subagent spec's explicit ``tools`` key
    so deepagents does NOT fall back to inheriting ``[*tools, ask_user]``
    (graph.py:694 in deepagents 0.6.12 — an explicit ``tools`` means the subagent
    gets ONLY those). The subagent still receives ls/read_file/write_file/edit_file
    + write_todos from its own middleware stack (graph.py:643-652), sharing the
    main WorkspaceBackend.
    """
    return [t for t in tools if t.name not in _SUBAGENT_TOOL_DENY and t.name not in _KNOWN_HITL_TOOL_NAMES]


def _researcher_source_middleware(citation_scope) -> list:
    from bisheng.linsight.domain.services.citation_source_middleware import LinsightCitationSourceMiddleware

    return [LinsightCitationSourceMiddleware(citation_scope, is_subagent=True)]


def _build_researcher_subagent(
    tools: Sequence[BaseTool], citation_handles: bool = False, has_search_tools: bool = False
) -> dict:
    """Build the single MVP researcher subagent spec (deepagents ``SubAgent``).

    Design #1 §4.1 (MVP = one researcher) / §4.2 (decision 1: same-name override).

    - ``name="general-purpose"``: providing our own spec with this name SUPPRESSES
      deepagents' auto-injected default general-purpose subagent (graph.py:717 in
      deepagents 0.6.12), so the unsafe default GP — which would inherit
      ``[*tools, ask_user]`` — never gets built. The model decides whether to
      delegate from ``description``, not ``name``, so the honest description below
      is what actually steers it.
    - ``tools=_subagent_tools(tools)``: explicit subset (blacklist). Explicit
      ``tools`` is REQUIRED so the subagent does not inherit ask_user (§4.3).
    - NO ``model`` key: the subagent inherits the parent's per-task tenant model
      (graph.py:633 ``spec.get("model", model)``).
    - NO ``permissions`` / ``interrupt_on`` keys: this is the SAFETY BASIS
      (design §3.1). Without them the subagent stack carries no
      HumanInTheLoopMiddleware and no filesystem interrupts, so the subagent has
      NO interrupt source at all — root cause B (HITL not bubbling out of a
      subgraph) cannot recur because the subagent simply cannot interrupt.
    """
    sub_tools = _subagent_tools(tools)
    kb_tool = _kb_tool_name(sub_tools)
    has_kb = kb_tool is not None
    has_web = any(_is_web_citation_tool(t) for t in sub_tools)
    return {
        "name": "general-purpose",
        "description": (
            "用于隔离的调研/分析子任务：在独立上下文中多轮检索与阅读资料，"
            "返回蒸馏后的、有出处的结构化摘要；多份资料各自独立调研时，适合一份资料交给一个子代理。"
            "它不能向用户提问，也不负责最终交付物的撰写与拼装。"
        ),
        "system_prompt": _with_citation_rules(
            _build_researcher_prompt(
                has_kb,
                has_web_search=has_web,
                citation_handles=citation_handles,
                kb_tool_name=kb_tool or _KB_TOOL_NAME,
                has_search_tools=has_search_tools,
                kb_discovery=any(t.name == _KB_LIST_TOOL_NAME for t in sub_tools),
            ),
            has_kb or has_web,
            handles=citation_handles,
        ),
        "tools": sub_tools,
    }


def _data_analyst_tools(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """ALLOW-list for the data-analyst: the code interpreter and the F017 query tools.

    Unlike the researcher's deny-list, retrieval / web / MCP tools would only
    distract a database task. The framework file tools (ls / read_file /
    write_file / edit_file / glob / grep) and write_todos still come from the
    subagent's own middleware stack, as for the researcher.
    """
    allowed = {CODE_INTERPRETER_TOOL, *DATA_SOURCE_TOOL_NAMES}
    return [t for t in tools if getattr(t, "name", None) in allowed]


def _build_data_analyst_subagent(tools: Sequence[BaseTool]) -> dict | None:
    """F013/F017: the read-only data-analyst subagent spec, or None when it cannot reach any database.

    Same safety basis as the researcher: explicit ``tools`` (never ask_user), no
    ``model`` / ``permissions`` / ``interrupt_on`` keys, so it has no interrupt
    source. Without bisheng_code_interpreter and without a selected data source it
    is not assembled and the main prompt does not mention it.
    """
    sub_tools = _data_analyst_tools(tools)
    if not sub_tools:
        return None
    names = {t.name for t in sub_tools}
    if QUERY_DATA in names:
        has_code = CODE_INTERPRETER_TOOL in names
        return {
            "name": _DATA_ANALYST_NAME,
            "description": (
                "用于查询业务数据库的数据分析子任务：在用户选定的数据源上只读查询和统计"
                + ("，并可用代码计算和出图" if has_code else "")
                + "，返回结论、关键数字、执行过的 SQL 和文件路径。调用方必须在描述中写明问题、口径与 scratch 目录。"
                "它不能向用户提问，遇到只有用户知道的歧义时返回 NEED_CLARIFICATION；也不负责最终交付物。"
            ),
            "system_prompt": _DATA_ANALYST_SOURCE_PROMPT_ZH.replace(
                "__CODE_LINE__", _DATA_ANALYST_SOURCE_CODE_LINE_ZH if has_code else ""
            ).replace("__CODE_INTERPRETER_RULES__", _CODE_INTERPRETER_RULES_ZH if has_code else ""),
            "tools": sub_tools,
        }
    return {
        "name": _DATA_ANALYST_NAME,
        "description": (
            "用于查询业务数据库的数据分析子任务：读取调用方指定的 SKILL.md 获取连接方式与口径，"
            "在代码执行器中只读执行 SELECT、统计与出图，返回结论、关键数字、执行过的 SQL 和文件路径。"
            "调用方必须在描述中写明问题、技能路径、口径与 scratch 目录。"
            "它不能向用户提问，遇到只有用户知道的歧义时返回 NEED_CLARIFICATION；也不负责最终交付物。"
        ),
        "system_prompt": _DATA_ANALYST_PROMPT_TEMPLATE_ZH.replace(
            "__CODE_INTERPRETER_RULES__", _CODE_INTERPRETER_RULES_ZH
        ),
        "tools": sub_tools,
    }


# Appended to a 可用技能 row. Not written into SKILL.md.
SKILL_SELECTED_NOTE = "用户选中了这个技能"
SKILL_TOOL_UNAVAILABLE_NOTE = "该技能需要的工具当前不可用"
# deepagents always binds these on the main graph. A skill that names one of
# them is not missing a tool. ``execute`` is omitted: it is filtered per run.
_FRAMEWORK_TOOL_NAMES = frozenset({"ls", "read_file", "write_file", "edit_file", "glob", "grep", "task"})
_ALWAYS_AVAILABLE_TOOL_NAMES = frozenset({"ask_user", "export_docx", "export_pdf"})


def task_tool_names(tools, *, has_code_interpreter: bool) -> set[str]:
    """Tools this run can actually call, including the framework file tools."""
    names = {getattr(tool, "name", None) for tool in tools or []}
    names.discard(None)
    names.update(_FRAMEWORK_TOOL_NAMES)
    names.update(_ALWAYS_AVAILABLE_TOOL_NAMES)
    if has_code_interpreter:
        names.add(CODE_INTERPRETER_TOOL)
    return names


def _with_deferred_names(names: set[str], deferred: DeferredToolPool | None) -> set[str]:
    """``names`` plus what the pools can load, plus the SKILL.md names of all of them (F006 AC-45)."""
    if deferred is None:
        return names
    names = names | deferred.names
    return names | {alias for alias, key in deferred.tool_aliases.items() if key in names}


def _skill_line_notes(skill: dict, selected: set[str], available: set[str]) -> str:
    """Sentences for one 可用技能 row. Empty when the row stays as listed."""
    notes: list[str] = []
    name = skill.get("name")
    if name and name in selected:
        notes.append(SKILL_SELECTED_NOTE)
    allowed = [item for item in (skill.get("allowed_tools") or []) if item]
    if allowed and any(item not in available for item in allowed):
        notes.append(SKILL_TOOL_UNAVAILABLE_NOTE)
    return " ".join(notes)


def annotate_available_skills(text: str, skills: list[dict], selected: set[str], available: set[str]) -> str:
    """Append the selection and missing-tool sentences onto existing skill rows."""
    notes = {skill.get("name"): _skill_line_notes(skill, selected, available) for skill in skills}
    notes = {name: note for name, note in notes.items() if name and note}
    if not notes:
        return text
    lines = []
    for line in text.split("\n"):
        rewritten = line
        for name, note in notes.items():
            marker = f"- **{name}**:"
            if marker in line and note not in line:
                rewritten = f"{line} {note}"
                break
        lines.append(rewritten)
    return "\n".join(lines)


def _state_dict(state) -> dict:
    if isinstance(state, dict):
        return state
    return {}


class SkillSelectionMiddleware(AgentMiddleware):
    """Mark checked skills and unavailable tools on the 可用技能 rows.

    Sits after deepagents' ``SkillsMiddleware``. That middleware already wrote
    the list from ``skills_metadata``; this one only edits those rows. It does
    not read ``SKILL.md`` again, so a checkpoint that already has
    ``skills_metadata`` is left on disk as-is.
    """

    def __init__(
        self,
        selected_names: list[str] | None,
        tool_names: set[str] | list[str] | None,
        session=None,
        skill_row_enabled=None,
    ) -> None:
        super().__init__()
        self.tools = []
        self._selected = set(selected_names or [])
        self._available = set(tool_names or [])
        # Read at call time. Provisioning updates the snapshot after the tools exist.
        self._session = session
        # Test seam. Production loads the row on each code run.
        self._skill_row_enabled = skill_row_enabled

    @property
    def name(self) -> str:
        return "LinsightSkillSelection"

    def _rewrite(self, request):
        skills = _state_dict(getattr(request, "state", None)).get("skills_metadata") or []
        system_message = getattr(request, "system_message", None)
        if not skills or system_message is None:
            return request
        blocks = []
        changed = False
        for block in system_message.content_blocks:
            text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
            if not isinstance(text, str):
                blocks.append(block)
                continue
            rewritten = annotate_available_skills(text, skills, self._selected, self._available)
            if rewritten == text:
                blocks.append(block)
                continue
            changed = True
            if isinstance(block, dict):
                blocks.append({**block, "text": rewritten})
            else:
                blocks.append({"type": "text", "text": rewritten})
        if not changed:
            return request
        return request.override(system_message=SystemMessage(content_blocks=blocks))

    def _missing_reply(self, request) -> ToolMessage | None:
        call = getattr(request, "tool_call", None) or {}
        name = call.get("name")
        if not name or getattr(request, "tool", None) is not None or name in self._available:
            return None
        skills = _state_dict(getattr(request, "state", None)).get("skills_metadata") or []
        declared = {
            tool_name
            for skill in skills
            for tool_name in (skill.get("allowed_tools") or [])
            if tool_name and tool_name not in self._available
        }
        if name not in declared:
            return None
        # Not status="error": a repeated error result would trip the tool-loop
        # breaker and end the task. The skill stays usable for everything else.
        return ToolMessage(content=SKILL_TOOL_UNAVAILABLE_NOTE, tool_call_id=call.get("id") or "", name=name)

    def _snapshot(self) -> list[dict] | None:
        if self._session is None:
            return None
        return getattr(self._session, "skill_snapshot", None)

    def _enabled_sync(self, skill_id: int) -> bool | None:
        if self._skill_row_enabled is not None:
            return self._skill_row_enabled(skill_id)
        from bisheng.linsight.domain.services.skill_runtime_guard import load_skill_enabled_sync

        return load_skill_enabled_sync(skill_id)

    async def _enabled(self, skill_id: int) -> bool | None:
        if self._skill_row_enabled is not None:
            enabled = self._skill_row_enabled(skill_id)
            if hasattr(enabled, "__await__"):
                return await enabled
            return enabled
        from bisheng.linsight.domain.services.skill_runtime_guard import load_skill_enabled

        return await load_skill_enabled(skill_id)

    def _code_reply(self, request) -> ToolMessage | None:
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") != CODE_INTERPRETER_TOOL or not self._snapshot():
            return None
        from bisheng.linsight.domain.services.skill_runtime_guard import refuse_code

        text = refuse_code((call.get("args") or {}).get("python_code") or "", self._snapshot(), self._enabled_sync)
        if not text:
            return None
        return ToolMessage(content=text, tool_call_id=call.get("id") or "", name=call.get("name"))

    async def _acode_reply(self, request) -> ToolMessage | None:
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") != CODE_INTERPRETER_TOOL or not self._snapshot():
            return None
        from bisheng.linsight.domain.services.skill_runtime_guard import arefuse_code

        text = await arefuse_code((call.get("args") or {}).get("python_code") or "", self._snapshot(), self._enabled)
        if not text:
            return None
        return ToolMessage(content=text, tool_call_id=call.get("id") or "", name=call.get("name"))

    def wrap_model_call(self, request, handler):
        return handler(self._rewrite(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._rewrite(request))

    def wrap_tool_call(self, request, handler):
        reply = self._missing_reply(request)
        if reply is not None:
            return reply
        reply = self._code_reply(request)
        if reply is not None:
            return reply
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        reply = self._missing_reply(request)
        if reply is not None:
            return reply
        reply = await self._acode_reply(request)
        if reply is not None:
            return reply
        return await handler(request)


@dataclass
class MemoryWiring:
    """What long-term memory adds to one run: the two tools and the system-message text."""

    tools: list
    prompt: str | None = None


def build_memory_prompt(resident_text: str = "", related_text: str = "") -> str:
    """Tool guidance, then the resident block, then the task-related block (F132 AC-51, AC-55)."""
    from bisheng.linsight.domain.services.memory_turns import MEMORY_PROMPT_HEADER, MEMORY_TOOLS_GUIDE

    parts = [MEMORY_PROMPT_HEADER, MEMORY_TOOLS_GUIDE]
    parts += [text for text in (resident_text, related_text) if text]
    return "\n\n".join(parts)


def wire_memory(ctx, *, resident_text: str = "", related_text: str = "", on_write=None) -> MemoryWiring:
    """The ONE place that turns an enabled memory context into tools and prompt text (F004 T059).

    ``ctx`` is the ``MemoryContext`` the gate resolved for this run. Deep research
    (``LinsightMemoryRound``) and daily chat on the unified runtime
    (``DailyMemoryTurn.wiring``) both call this; neither builds the tools or the
    text itself. The memory store is not touched: the tools read and write the
    user's memory by tenant and user, whichever profile runs them.
    """
    from bisheng.memory.domain.services.tools import build_memory_tools

    return MemoryWiring(
        tools=build_memory_tools(ctx, on_write=on_write),
        prompt=build_memory_prompt(resident_text, related_text),
    )


async def _resolve_vision_model(session_model):
    """The workbench image-reading model, or None when it is not configured.

    Asked only when the run's own model cannot read images. A failure disables
    image reading for the run and is logged; it never fails the run.
    """
    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.common.image_view.loop import resolve_image_view_llm

    try:
        return await resolve_image_view_llm(
            getattr(session_model, "tenant_id", None),
            user_id=getattr(session_model, "user_id", None),
            app_type=ApplicationTypeEnum.LINSIGHT,
        )
    except Exception:
        logger.opt(exception=True).warning("image-reading model lookup failed; this run reads no knowledge images")
        return None


async def create_linsight_agent(
    session_model,
    tools: Sequence[BaseTool],
    model_id: str | None = None,
    file_dir: str | None = None,
    svid: str | None = None,
    backend=None,
    checkpointer=None,
    skills_present: bool = False,
    turn_budget_sink: dict | None = None,
    citation_scope=None,
    context_window_sink: dict | None = None,
    memory_prompt: str | None = None,
    profile: ProfileName = "planned",
    inbox: AgentMiddleware | None = None,
    memory: MemoryWiring | None = None,
    custom_system_prompt: str | None = None,
    model_facts_sink: dict | None = None,
    deferred: DeferredToolPool | None = None,
    keep_loaded: bool = False,
):
    """Build the deepagents-backed Linsight agent (design §2.1).

    Args:
        session_model: ``LinsightSessionVersion`` (owns tenant_id / user_id).
        tools: LangChain ``BaseTool`` list, passed straight through (§5.1).
        model_id: per-task runtime model id (§2.2.1). When omitted, falls back
            to the tenant's Linsight default model.
        file_dir: local write-through cache dir for the workspace backend.
        svid: session_version_id; defaults to ``session_model.id``.
        backend: workspace backend (Wave1: FakeWorkspaceBackend). When None a
            FakeWorkspaceBackend is constructed (stub default).
        checkpointer: LangGraph checkpointer. When None an InMemorySaver is used
            (Wave1; real run injects PlainRedisCheckpointer, C5).
        turn_budget_sink: mutable dict the MAIN graph's resilience middleware flags
            when the run had to wrap up early on its turn budget, so the caller can
            tell the user. Main graph only — a subagent landing early is internal.
        citation_scope: F069 ``LinsightCitationScope`` of this run; bound to the
            retrieval tools so the completion audit knows which sources were seen.
        context_window_sink: mutable dict filled with the context window this run
            uses (F087), so the caller can log it when the task fails.
        custom_system_prompt: both profiles. The workbench's custom system prompt
            (persona and business requirements, or the built-in default); put
            first in the main graph's system prompt. Subagents do not get it.
        memory_prompt: F132 long-term memory text of this round (tool guidance,
            resident and experience blocks), fixed at round start. Appended only
            when the memory tools are actually bound (prompt <-> tool lockstep).
        profile: F004 (design 决策 1). ``"planned"`` (default) is deep research:
            ``write_todos`` plus the planning prompt, unchanged. ``"direct"`` is
            daily chat: no ``TodoListMiddleware`` on the main graph and a lean
            prompt generated from the bound tools. Everything else — business
            tools, ask_user, skills, memory, subagents, the state schema with its
            ``todos`` channel — is identical, so one checkpoint thread can
            alternate between the two.
        inbox: F004 (design 决策 5). The ``InboxMiddleware`` of this run, built by
            the caller from the run's conversation, dispatch service and event
            sink. Mounted on the MAIN graph only, in both profiles, and never for
            an unattended run. None mounts nothing.
        memory: F004 T059. The run's ``MemoryWiring`` from ``wire_memory``: its
            tools are bound on the main graph and its text is appended to the
            system message. Deep research still passes the tools inside ``tools``
            and the text as ``memory_prompt``; both come from ``wire_memory`` too.
        model_facts_sink: mutable dict filled with ``supports_vision`` of the
            resolved model, so the uploaded-files pointer block words image
            originals the same way the binary guards treat them.
        deferred: F006 (decision 18). The run's searchable and skill-dependency
            pools from ``build_deferred_pool``. Not None mounts
            ``DeferredToolsMiddleware`` on the main graph and the researcher
            (its own instance each); ``search_tools`` is bound only when the
            searchable pool is not empty. None (Open API) mounts nothing.
        keep_loaded: F006 (decision 20). True for a relay: the tools the previous
            run loaded stay loaded. False for a new send: they are cleared.

    Returns:
        ``CompiledStateGraph`` to be driven by ``agent.astream(...)``.
    """
    from deepagents import create_deep_agent
    from deepagents.graph import DeepAgentState

    if profile not in _PROFILES:
        raise ValueError(f"unknown agent profile: {profile!r} (expected one of {_PROFILES})")
    planned = profile == "planned"
    svid = svid or session_model.id
    tools = list(tools or [])
    if memory is not None:
        from bisheng.memory.domain.services.redaction import split_reserved_tools

        # ``memory_`` names are reserved while memory is on; the built-in tools win.
        kept, _dropped = split_reserved_tools(tools)
        tools = [*kept, *memory.tools]
        memory_prompt = memory_prompt or memory.prompt
    tools = _bind_linsight_citation_scope(tools, citation_scope)
    # F073: Open API runs are unattended — no ask_user, no clarify step.
    unattended = is_unattended_run(session_model)
    hitl_tools = [] if unattended else [ask_user]
    # F069 P1: the whole prompt side (rules text, deliverable line, tail,
    # researcher handoff) follows the session's citation contract in lockstep.
    citation_handles = bool(citation_scope is not None and getattr(citation_scope, "enabled", False))
    model, supports_vision = await _resolve_model(session_model, model_id)
    if model_facts_sink is not None:
        model_facts_sink["supports_vision"] = bool(supports_vision)
    context_window = context_window_sink if context_window_sink is not None else {}
    await _apply_context_window(model, svid, context_window)

    if backend is None:
        backend = _default_backend(svid, file_dir)
    if checkpointer is None:
        from langgraph.checkpoint.memory import InMemorySaver

        checkpointer = InMemorySaver()

    # The `task` tool (subagent delegation) is now RE-ENABLED (design #1). The
    # earlier _ToolExclusionMiddleware({"task"}) that stripped it has been removed;
    # the over-delegation + HITL-bubbling root causes are now defused by
    # construction, not by removing the tool — see _build_researcher_subagent
    # (subagent has no interrupt source) and the delegation-budget prompt section.
    #
    # LLM resilience (灵思LLM容错): wrap the (bind_tools'd) model handler so a
    # transient model failure retries with backoff and a content-filter / other
    # non-retryable hit fails cleanly here on the MAIN graph (a no-tool-call
    # synthetic message would only end the loop mid-reasoning). The subagent gets
    # its OWN instance (is_subagent=True) that DEGRADES instead — see below.
    linsight_conf = settings.get_linsight_conf()
    # Tool-loop breaker (L3): bound a same-tool consecutive-failure loop (e.g. a
    # weak model that keeps calling write_file with a truncated/missing content
    # arg) — soft nudge then graceful salvage-and-abort, instead of spinning to
    # recursion_limit. One instance per graph, same as the resilience middleware.
    # Binary guards: keep raw upload bytes out of the model conversation. The
    # workspace deliberately carries ORIGINAL xlsx/docx/pdf next to their .md views
    # (for the code interpreter), and deepagents' ``read_file`` would happily turn
    # those into file/audio/video content blocks — a hard 400 on most endpoints, a
    # client-side ValueError for video, and silent mojibake for docx/xlsx.
    has_code_interpreter = any(getattr(t, "name", None) == CODE_INTERPRETER_TOOL for t in tools)
    # Advertise the knowledge tool in the system prompt IFF it is actually in
    # `tools` (always in the workbench, F021; by selection for the Open API). Keeps the
    # prompt and the bound tool list in lockstep so the model is never told to call
    # a tool that isn't there. Computed here because the citation tail middleware
    # below needs the same gate.
    has_kb = _kb_tool_name(tools) is not None
    has_web = any(_is_web_citation_tool(t) for t in tools)
    # Built here (not with the rest of the subagent stacks below) because the
    # main graph's subagent-overflow handler draws from its degrade allowance.
    # One instance shared by every subagent (researcher, data-analyst).
    subagent_resilience = build_resilience_middleware(linsight_conf, is_subagent=True)
    # F006 decision 18: on-demand tools sit OUTSIDE resilience, so the turn budget's
    # narrowing of ``request.tools`` (stage 2/3) also removes what this adds.
    has_search_tools = deferred is not None and bool(deferred.searchable)
    deferred_main = (
        [DeferredToolsMiddleware(deferred, keep_loaded=keep_loaded, write_plan=True)] if deferred is not None else []
    )
    middlewares: list = [
        # F087 P1: BiSheng summarization replaces the framework's (design decision
        # 7). FIRST in the list = outermost, so it wraps resilience the way the
        # framework middleware did: resilience retries never re-run compression,
        # and a context overflow it re-raises is compressed and retried here.
        *_summarization(model, backend, context_window),
        *deferred_main,
        build_resilience_middleware(linsight_conf, is_subagent=False, budget_sink=turn_budget_sink),
        # deepagents 0.7 made planning opt-in: without this the graph has neither the
        # ``write_todos`` tool nor the ``todos`` channel the task panel is built from
        # (test_deepagents_07_compat). It only adds a tool and a prompt section, so
        # it sits behind summarization and resilience, which must stay outermost.
        # F004: the ``direct`` profile has no plan, so it gets neither the tool nor
        # the framework's planning prompt. The ``todos`` channel itself comes from
        # ``state_schema=DeepAgentState`` below and stays in both profiles.
        *([TodoListMiddleware()] if planned else []),
        _workspace_file_tools(backend),
        # F087: a `task` call whose subagent stayed over the context window after
        # compression comes back as a tool result instead of failing the task.
        SubagentContextOverflowMiddleware(subagent_resilience, context_window),
        build_tool_loop_breaker_middleware(linsight_conf, is_subagent=False),
        *build_binary_guards(has_code_interpreter, supports_vision=supports_vision),
        # F087 P1: one tool result <= 10% of the usable input (known windows only).
        *_result_budget(backend, context_window),
    ]
    # F004 T041: messages the user sends during the run are injected before the
    # next model call. Main graph only: a second reader in a subagent would take
    # messages the main agent never sees (design §5 pitfall 5). An unattended run
    # has nobody sending messages (AC-23), same gate as ask_user.
    if inbox is not None and not unattended:
        middlewares.append(inbox)
    # F004 T059 (AC-49): pictures in knowledge results. The direct profile exists
    # only on the unified runtime; deep research gets it when the unified runtime
    # is on (the inbox is the sign), so the legacy path is unchanged.
    if has_kb and (not planned or inbox is not None):
        vision_model = None if supports_vision else await _resolve_vision_model(session_model)
        if supports_vision or vision_model is not None:
            from bisheng.linsight.domain.services.kb_image_middleware import KbImageViewMiddleware

            middlewares.append(
                KbImageViewMiddleware(_KB_TOOL_NAMES, main_model_sees_images=supports_vision, vision_model=vision_model)
            )
    # F069 P1: per-turn source table (+ one-shot "add the handles" nudge after a
    # handle-less output/*.md write). awrap_model_call only — never wrap_tool_call
    # (design decision 5). Gated like the rules: citable tool AND handle contract.
    # Planned profile only: the table backs the "add the handles to output/*.md"
    # repair of deep research. A direct answer cites from the tool results it has
    # just read, as the daily chat always did (F075 §8), and a table appended as a
    # user message on every call made the model talk about it to the user.
    if planned and citation_handles and (has_kb or has_web):
        from bisheng.linsight.domain.services.citation_source_middleware import LinsightCitationSourceMiddleware

        middlewares.append(
            LinsightCitationSourceMiddleware(citation_scope, budget_sink=turn_budget_sink, is_subagent=False)
        )

    # F035 Track D — skills (RE-ENABLED 2026-06-24, Fork X). The run's allowed skill
    # bundles were copied into the workspace /skills/ subtree before this call (see
    # task_exec._create_agent → materialize_session_skills); ``skills_present`` says
    # at least one landed. Attach deepagents' SkillsMiddleware for progressive
    # disclosure. It ENUMERATES /skills/ via its OWN FilesystemBackend over the local
    # write-through cache — FilesystemBackend.ls is non-recursive + dir-aware, whereas
    # the MinIO-backed WorkspaceBackend.ls returns only file entries, so the native
    # ``skills=`` param (which would reuse the workspace backend) discovers nothing.
    # SkillsMiddleware registers NO file tools, so this second backend does NOT shadow
    # the workspace read_file/write_file (the 2026-06-16 disable concern does not hold
    # in deepagents 0.6.8; re-verified unchanged in 0.6.12); the model reads the same
    # /skills/<name>/SKILL.md paths back through the WorkspaceBackend. The copy is the whitelist gate — no per-run
    # active_skills config is threaded.
    skills_advertised = bool(skills_present and file_dir)
    if skills_advertised:
        from deepagents.backends.filesystem import FilesystemBackend

        from bisheng.linsight.domain.services.skill_provisioning import WORKSPACE_SKILLS_DIR
        from bisheng.linsight.domain.services.skills_prompt import LinsightSkillsMiddleware

        middlewares.append(
            LinsightSkillsMiddleware(
                backend=FilesystemBackend(root_dir=file_dir, virtual_mode=True),
                sources=[(f"/{WORKSPACE_SKILLS_DIR}/", "Skills")],
                tool_aliases=deferred.tool_aliases if deferred is not None else None,
            )
        )
        # Session ``skills`` already holds the directory names provisioning kept,
        # including a personal skill that covered a checked tenant skill.
        middlewares.append(
            SkillSelectionMiddleware(
                # F021: a workbench message names its skills in <user_selection>, so the
                # system prompt stays the same whatever the user picks.
                selected_names=list(getattr(session_model, "skills", None) or []) if unattended else [],
                # F006 AC-45: tools the run can still load count as available.
                tool_names=_with_deferred_names(
                    task_tool_names(tools, has_code_interpreter=has_code_interpreter), deferred
                ),
                session=session_model,
            )
        )

    # F132: long-term memory text, after the skills block and before the two tails.
    if memory_prompt and any(getattr(t, "name", "").startswith("memory_") for t in tools):
        from bisheng.linsight.domain.services.memory_turns import LinsightMemoryMiddleware

        middlewares.append(LinsightMemoryMiddleware(memory_prompt))

    # F069: citation requirement restated right before the language tail, only
    # when a citable retrieval tool is bound (same gate as the rules themselves).
    if not citation_handles:
        citation_tail_text = _LINSIGHT_CITATION_TAIL_ZH
    elif planned:
        citation_tail_text = _LINSIGHT_CITATION_TAIL_HANDLES_ZH
    else:
        citation_tail_text = _DIRECT_CITATION_TAIL_HANDLES_ZH
    if has_kb or has_web:
        middlewares.append(_CitationTailMiddleware(citation_tail_text))
    # Language directive LAST in the stack so it appends AFTER every framework
    # middleware prompt (write_todos / filesystem / task / skills) — the absolute
    # tail of the system message, the strongest position to keep the model
    # reasoning (thinking) in the user's language. See _LanguageTailMiddleware.
    middlewares.append(_LanguageTailMiddleware(_LINSIGHT_LANGUAGE_DIRECTIVE_ZH))

    # No custom history-compression middleware: deepagents already ships a
    # built-in summarization middleware (deepagents.middleware.summarization),
    # so injecting our own duplicated it and tripped langchain's "duplicate
    # middleware instances" assertion. The legacy 2.0 ``tool_buffer`` compression
    # (design §3.8) is therefore retired in favor of the deepagents built-in.
    # ask_user (HITL): a tool that calls langgraph ``interrupt()`` so the agent
    # can park-and-release for user input (F035 §4.6); deepagents ships no
    # built-in ask-human tool, so we inject our own.
    # design #1 §4.1/§4.2: a single MVP researcher subagent, named
    # "general-purpose" to suppress deepagents' auto default GP (graph.py:717).
    # ask_user is appended ONLY to the MAIN graph tools below; the subagent
    # receives _subagent_tools(tools), which never includes ask_user.
    #
    # Deliverable tools (export_docx / export_pdf / check_html): closure-injected with the session
    # WorkspaceBackend, appended to the MAIN graph only. They are NOT in `tools`
    # (so the researcher never inherits them) and are also listed in
    # _SUBAGENT_TOOL_DENY as belt-and-suspenders — deliverable export stays in the
    # main graph. init_linsight_export_tools returns [] for a non-writable backend
    # (e.g. the test FakeWorkspaceBackend), so the tools never surface when unusable.
    from bisheng.citation.domain.services.citation_export_service import build_export_user
    from bisheng.tool.domain.langchain.linsight_export import init_linsight_export_tools

    # F069 P2: the task owner is the exporter for in-run docx/pdf deliverables;
    # the references section is permission-filtered under that identity.
    export_user = await build_export_user(
        getattr(session_model, "user_id", None), getattr(session_model, "tenant_id", None)
    )
    export_tools = init_linsight_export_tools(backend, export_user=export_user)
    # Invalid tool-call repair (after_model). Appended LAST on purpose: after_model
    # hooks run in REVERSE middleware order, so this one sees the model output
    # first and the tool-loop breaker / TodoList hooks then see the repaired call.
    # It appends no system prompt, so the language tail above stays the tail.
    # ``tools`` = the exact list bound below, for the repaired-key sanity check.
    middlewares.append(
        build_invalid_tool_call_repair_middleware(tools=[*tools, *hitl_tools, *export_tools], is_subagent=False)
    )
    # F006 decision 22: innermost on the tool-call chain, mounted on every run.
    middlewares.append(ToolErrorToMessageMiddleware())
    # The researcher subagent is a separate subgraph: the main-graph middleware
    # above does NOT wrap its internal model calls, so it carries its OWN
    # resilience instance (is_subagent=True) which DEGRADES a content-filter /
    # exhausted-transient step to a synthetic reply — letting the parent task
    # continue with the remaining steps (Layer B partial-result win).
    researcher_pool = deferred.without(_SUBAGENT_TOOL_DENY | _KNOWN_HITL_TOOL_NAMES) if deferred is not None else None
    researcher = _build_researcher_subagent(
        tools,
        citation_handles=citation_handles,
        has_search_tools=researcher_pool is not None and bool(researcher_pool.searchable),
    )
    researcher_tools = researcher.get("tools") or []
    researcher_citable = any(t.name in _KB_TOOL_NAMES or _is_web_citation_tool(t) for t in researcher_tools)
    researcher["middleware"] = _subagent_middleware(
        model=model,
        backend=backend,
        context_window=context_window,
        resilience=subagent_resilience,
        linsight_conf=linsight_conf,
        has_code_interpreter=has_code_interpreter,
        supports_vision=supports_vision,
        tools=researcher.get("tools"),
        # F069 P1: the researcher gets the source table (no nudge — it does not
        # write deliverables) and the citation tail, both gated on a citable tool.
        # The table is planned-only, as on the main graph.
        citation=[
            *(
                _researcher_source_middleware(citation_scope)
                if (planned and citation_handles and researcher_citable)
                else []
            ),
            *([_CitationTailMiddleware(citation_tail_text)] if researcher_citable else []),
        ],
        deferred=researcher_pool,
    )
    subagents = [researcher]
    # F013: the data-analyst, IFF a code interpreter is bound. Same stack and the
    # same resilience instance as the researcher (one shared degrade allowance,
    # which the main graph's subagent-overflow handler also draws from); no
    # citation layers — query results carry no source handles.
    data_analyst = _build_data_analyst_subagent(tools)
    if data_analyst is not None:
        data_analyst["middleware"] = _subagent_middleware(
            model=model,
            backend=backend,
            context_window=context_window,
            resilience=subagent_resilience,
            linsight_conf=linsight_conf,
            has_code_interpreter=has_code_interpreter,
            supports_vision=supports_vision,
            tools=data_analyst.get("tools"),
            citation=[],
        )
        subagents.append(data_analyst)

    # Same lockstep for skills: the skill-priority lines are advertised IFF
    # SkillsMiddleware was actually attached above (``skills_advertised``), so the
    # prompt never points at a "可用技能" section that does not exist.
    # F087 P1: drop deepagents' own summarization from the main graph and every
    # subagent; ours is already first in their middleware lists (design decision 7).
    from bisheng.linsight.domain.services.context_budget import bisheng_summarization

    main_tools = [*tools, *hitl_tools, *export_tools]
    # F004: same condition that mounts the inbox middleware above.
    steerable = inbox is not None and not unattended
    if planned:
        main_prompt = _build_linsight_system_prompt(
            has_kb,
            skills_present=skills_advertised,
            # Gates the hard "no export_docx/export_pdf" rule: only meaningful
            # when the skill's script route can actually run in this session.
            has_code_interpreter=has_code_interpreter,
            has_web_search=has_web,
            citation_handles=citation_handles,
            unattended=unattended,
            has_data_analyst=data_analyst is not None,
            steerable=steerable,
            has_search_tools=has_search_tools,
            has_data_source=any(getattr(t, "name", None) == QUERY_DATA for t in tools),
            kb_discovery=any(getattr(t, "name", None) == _KB_LIST_TOOL_NAME for t in tools),
        )
    else:
        # Generated from what the main graph binds: the tools passed below, the
        # workspace file tools and ``task`` (both always assembled above).
        main_prompt = _build_direct_system_prompt(
            {str(getattr(t, "name", "")) for t in main_tools}
            | set(_WORKSPACE_FILE_TOOLS)
            | {"task"}
            | ({SEARCH_TOOLS_NAME} if has_search_tools else set()),
            skills_present=skills_advertised,
            unattended=unattended,
            has_data_analyst=data_analyst is not None,
            steerable=steerable,
        )

    with bisheng_summarization(model):
        return create_deep_agent(
            model=model,
            tools=main_tools,
            # Main graph only: subagents keep their own prompt (see base_prompt.py).
            system_prompt=_with_custom_system_prompt(
                with_base_prompt(
                    _with_caller_instructions(
                        _with_citation_rules(
                            main_prompt, has_kb or has_web, handles=citation_handles, daily=not planned
                        ),
                        caller_instructions(session_model),
                    ),
                    profile=profile,
                ),
                custom_system_prompt,
            ),
            middleware=middlewares,
            subagents=subagents,
            # The main graph already defaults to DeepAgentState, but deepagents only
            # forwards an explicit state_schema to subagents. Without it the researcher
            # falls back to create_agent's AgentState, whose messages channel is not a
            # DeltaChannel: it inherits this checkpointer and stores the full message
            # list at every step, so one subagent run writes O(N^2) bytes to Redis
            # (~90 MB measured for a 200-step researcher on 105). With it, subagent
            # checkpoints hold deltas plus a snapshot every 50 updates.
            # F004: the direct profile has no TodoListMiddleware to declare the
            # ``todos`` channel, so its schema declares it (see _direct_state_schema).
            state_schema=DeepAgentState if planned else _direct_state_schema(),
            backend=backend,
            checkpointer=checkpointer,
            store=None,
        )


@functools.cache
def _direct_state_schema() -> type:
    """``DeepAgentState`` plus the ``todos`` channel, for the ``direct`` profile.

    In the planned profile the channel is declared by ``TodoListMiddleware``'s own
    state schema. The direct profile does not attach that middleware, and without
    the channel a checkpoint written by a planned run on the same thread would
    lose its plan the moment a direct run saves the next checkpoint. Declaring the
    same field here (same type and annotation as langchain's ``PlanningState``)
    keeps one channel set across both profiles (design 决策 1 / 决策 7, spike S6).
    Nothing writes to it in a direct run: ``write_todos`` is not bound.
    """
    from deepagents.graph import DeepAgentState

    # The annotation below is resolved against this module's globals (PEP 563),
    # which is why Todo / OmitFromInput / NotRequired are module-level imports.
    class DirectAgentState(DeepAgentState):
        todos: Annotated[NotRequired[list[Todo]], OmitFromInput]

    return DirectAgentState


# The file tools the workspace implements. deepagents 0.7 added ``delete``, which
# ``WorkspaceBackend`` does not override: the inherited ``FilesystemBackend.delete``
# removes paths on the worker's own disk and never touches the object store that
# ``ls`` / ``read_file`` answer from.
_WORKSPACE_FILE_TOOLS = ["ls", "read_file", "write_file", "edit_file", "glob", "grep"]


async def create_assistant_agent(
    *, model, tools, backend, system_prompt, context_window=None, skills=(), supports_vision=False, memory_prompt=""
):
    """Assistant profile: the shared runtime protections with explicit tools.

    No daily/research role prompt, planning, delegation or default export tools
    are added. The builder's instruction stays the system prompt's prefix.
    """
    from deepagents.graph import DeepAgentState
    from langchain.agents import create_agent

    from bisheng.linsight.domain.services.assistant_skills import AssistantSkillsMiddleware
    from bisheng.linsight.domain.services.assistant_tool_calls import AssistantToolCallMiddleware
    from bisheng.linsight.domain.services.context_budget import BishengSummarizationMiddleware
    from bisheng.linsight.domain.services.resilience_middleware import _MAX_STATE_ONLY_REFUNDS

    if context_window is None:
        context_window = {}
        await _apply_context_window(model, "assistant", context_window)
    if context_window.get("usable_input"):
        model.profile = {**(model.profile or {}), "max_input_tokens": context_window["usable_input"]}
    conf = settings.get_linsight_conf()
    has_code = any(item.name == CODE_INTERPRETER_TOOL for item in tools)
    middleware = [
        BishengSummarizationMiddleware(model, backend, context_window.get("usable_input")),
        AssistantToolCallMiddleware(),
        build_resilience_middleware(conf, is_subagent=False),
        _workspace_file_tools(backend),
        build_tool_loop_breaker_middleware(conf, is_subagent=False),
        *build_binary_guards(has_code, supports_vision=supports_vision),
        *_result_budget(backend, context_window),
    ]
    if skills:
        middleware.append(AssistantSkillsMiddleware(skills))
    if memory_prompt:
        from bisheng.linsight.domain.services.memory_turns import LinsightMemoryMiddleware

        middleware.append(LinsightMemoryMiddleware(memory_prompt))
    middleware.append(build_invalid_tool_call_repair_middleware(tools=tools, is_subagent=False))
    graph = create_agent(
        model=model, tools=tools, system_prompt=system_prompt, middleware=middleware, state_schema=DeepAgentState
    )
    # Same fuse floor as daily chat: the business turn budget must fire first.
    floor = (int(getattr(conf, "max_model_turns", 115)) + _MAX_STATE_ONLY_REFUNDS) * 4 + 20
    return graph.with_config(recursion_limit=max(int(getattr(conf, "max_steps", 500)), floor))


def _workspace_file_tools(backend):
    """The framework's file middleware limited to ``_WORKSPACE_FILE_TOOLS``.

    ``create_deep_agent`` swaps a middleware passed in ``middleware=`` for the
    framework's own one of the same name, in place — on the main graph and on each
    subagent — so this adds no second set of file tools.
    """
    from deepagents.middleware.filesystem import FilesystemMiddleware

    return FilesystemMiddleware(backend=backend, tools=list(_WORKSPACE_FILE_TOOLS))


def _summarization(model, backend, context_window: dict) -> list:
    """BiSheng's summarization middleware for one graph, or none when the model's
    provider is unknown (the framework's own then stays, see bisheng_summarization)."""
    from deepagents._models import get_model_provider

    from bisheng.linsight.domain.services.context_budget import BishengSummarizationMiddleware

    if not get_model_provider(model):
        return []
    return [BishengSummarizationMiddleware(model, backend, context_window.get("usable_input"))]


def _subagent_middleware(
    *,
    model,
    backend,
    context_window: dict,
    resilience,
    linsight_conf,
    has_code_interpreter: bool,
    supports_vision: bool,
    tools,
    citation: list,
    deferred: DeferredToolPool | None = None,
) -> list:
    """One subagent graph's middleware stack (researcher and data-analyst share it).

    A subagent is a separate subgraph: the main-graph middleware does NOT wrap its
    internal model or tool calls, so each layer is repeated on its own graph:

    - summarization (own instance) outermost, as on the main graph;
    - resilience (``is_subagent=True``) DEGRADES a content-filter / exhausted
      transient step to a synthetic reply so the parent task continues;
    - its own tool-loop breaker;
    - binary guards — it owns read_file, and an original read without them would
      fail the whole task; it sees the same code interpreter as the main graph;
    - the per-result budget at the same depth as the main graph's;
    - ``citation`` layers (researcher only), then the language tail (last prompt
      appender, so the subagent also reasons in the user's language);
    - invalid-call repair LAST: after_model hooks run in reverse order;
    - F006: ``deferred`` (researcher only) right outside resilience, like the main
      graph; tool errors become results right inside invalid-call repair.
    """
    return [
        *_summarization(model, backend, context_window),
        *([DeferredToolsMiddleware(deferred, write_plan=False)] if deferred is not None else []),
        resilience,
        # Explicit since deepagents 0.7 (planning is opt-in). Kept on subagents so
        # the upgrade changes no behavior: 0.6 gave every subagent ``write_todos``.
        TodoListMiddleware(),
        _workspace_file_tools(backend),
        build_tool_loop_breaker_middleware(linsight_conf, is_subagent=True),
        *build_binary_guards(has_code_interpreter, supports_vision=supports_vision),
        *_result_budget(backend, context_window),
        *citation,
        _LanguageTailMiddleware(_LINSIGHT_LANGUAGE_DIRECTIVE_ZH),
        ToolErrorToMessageMiddleware(),
        build_invalid_tool_call_repair_middleware(tools=tools, is_subagent=True),
    ]


def _result_budget(backend, context_window: dict) -> list:
    from bisheng.linsight.domain.services.context_budget import (
        KnowledgeResultBudgetMiddleware,
        ToolResultBudgetMiddleware,
    )

    usable_input = context_window.get("usable_input")
    if not usable_input:
        # F028: the knowledge result still shows its top chunks inline.
        return [KnowledgeResultBudgetMiddleware(backend)]
    return [ToolResultBudgetMiddleware(backend, usable_input)]


async def _apply_context_window(model: BaseChatModel, svid: str, sink: dict | None) -> None:
    """Tell deepagents how much input this model takes (F087, design decisions 1-2).

    Must run before ``create_deep_agent``: the framework picks fraction-based or
    fixed thresholds when it builds the summarization middleware, from whether
    ``profile["max_input_tokens"]`` exists. An unknown window leaves the profile
    alone so the framework keeps its pre-F087 defaults (spec AC-08). The
    researcher subagent has no model of its own and shares this instance.
    """
    from bisheng.llm.domain.services.context_window import ContextWindowService

    result = await ContextWindowService.resolve(model)
    logger.info(
        "[linsight-context-window] svid={} model_id={} window={} kind={} source={} usable_input={}",
        svid,
        getattr(model, "model_id", None),
        result.window,
        result.kind,
        result.source,
        result.usable_input,
    )
    if sink is not None:
        sink.update(window=result.window, kind=result.kind, usable_input=result.usable_input, source=result.source)
    if result.usable_input is not None:
        model.profile = {"max_input_tokens": result.usable_input}


async def _resolve_model(session_model, model_id: str | None) -> tuple[BaseChatModel, bool]:
    """Keep a frozen task selection, or resolve the default for a new task.

    The current user's catalog and actual Root-provider sharing both remain
    mandatory. Vision uses the same owner capability/local restriction service
    as Chat and DSH, rather than trusting a stored workbench checkbox.
    """
    workbench_conf = await LLMService.get_workbench_llm_candidates(tenant_id=session_model.tenant_id)
    from bisheng.dsh.domain.services.model_catalog import project_workbench_config

    workbench_conf = await project_workbench_config(workbench_conf, session_model.user_id)
    linsight_conf = settings.get_linsight_conf()

    resolved_id = model_id
    if resolved_id is None:
        # F035 (Track E): per-task model omitted -> fall back to the tenant
        # Linsight default model id. task_model has been removed.
        resolved_id = workbench_conf.linsight_default_model_id
        if resolved_id is None:
            raise ValueError(
                "No model resolved: per-task model_id is empty and the tenant "
                "linsight_default_model_id is not configured"
            )

    allowed = {str(entry.id) for entry in workbench_conf.models or []}
    if str(resolved_id) not in allowed:
        raise ValueError("The selected task model is not currently available to this user")

    from bisheng.dsh.domain.services.vision import read_vision

    supports_vision = (await read_vision(int(resolved_id))).vision

    model = await LLMService.get_bisheng_linsight_llm(
        invoke_user_id=session_model.user_id,
        model_id=resolved_id,
        temperature=linsight_conf.default_temperature,
    )
    return model, supports_vision


def _default_backend(svid: str, file_dir: str | None):
    """Wave-1 default backend: in-memory FakeWorkspaceBackend (C2 stub).

    The real ``WorkspaceBackend`` (MinIO truth + write-through cache) is Track
    C's deliverable and is injected at integration; this keeps the factory
    runnable in isolation.
    """
    try:
        from test.linsight.fixtures.fake_workspace_backend import FakeWorkspaceBackend
    except Exception:
        # TODO(F035 C2): the FakeWorkspaceBackend stub lives under test/; in a
        # production path the real WorkspaceBackend must be passed explicitly.
        raise NotImplementedError(
            "No workspace backend supplied and FakeWorkspaceBackend stub is "
            "unavailable. Pass backend=WorkspaceBackend(...) explicitly (C2)."
        )
    return FakeWorkspaceBackend(svid=svid, file_dir=file_dir)
