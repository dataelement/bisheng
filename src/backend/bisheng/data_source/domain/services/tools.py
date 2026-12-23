"""The three query tools an agent gets when a data source is selected (design decision 4)."""

from __future__ import annotations

import csv
import io
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool, ToolException
from pydantic import BaseModel, Field, field_validator

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.data_source.domain.services.data_query_service import DataQueryError, DataQueryService, QueryScope

LIST_TABLES = "list_data_tables"
DESCRIBE_TABLE = "describe_data_table"
QUERY_DATA = "query_data"
DATA_SOURCE_TOOL_NAMES = frozenset({LIST_TABLES, DESCRIBE_TABLE, QUERY_DATA})

_MAX_LISTED = 200
_DB_NAMES = {
    "mysql": "MySQL",
    "postgresql": "PostgreSQL",
    "oracle": "Oracle",
    "gaussdb": "GaussDB（PostgreSQL 语法）",
    "dm": "达梦 DM8",
}


class ListTablesInput(BaseModel):
    keyword: str = Field(default="", description="按表名、业务名称或说明筛选；留空返回全部")


class DescribeTableInput(BaseModel):
    table_names: list[str] = Field(min_length=1, max_length=20, description="list_data_tables 返回的表名")


class QueryDataInput(BaseModel):
    sql: str = Field(description="一条只读的 SELECT 语句，表名不带模式名")


class QueryAndShowInput(QueryDataInput):
    """``query_data`` where the page draws the result: the model says how, never sends the data back."""

    display: str = Field(
        default="",
        description="结果在回答下方的展示方式：bars 比较各类别；line 一项数值随时间变化；lines 多个系列随时间变化；"
        "share 各部分占整体的比例；table 表格。留空则按结果自动选择",
    )
    x_column: str = Field(default="", description="作为类别或时间的结果列名；仅在指定 display 时填写")
    value_column: str = Field(default="", description="作为数值的结果列名；仅在指定 display 时填写")
    series_column: str = Field(default="", description="display 为 lines 时，区分各条线的结果列名")

    @field_validator("display", "x_column", "value_column", "series_column", mode="before")
    @classmethod
    def _hint_or_blank(cls, value: Any) -> str:
        # The chat page reads these hints. A malformed one must not cost the user the query.
        return value if isinstance(value, str) else ""


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    return "<二进制数据>" if isinstance(value, (bytes, bytearray, memoryview)) else value


def _csv(columns: list[str], rows: list) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return out.getvalue()


def build_data_source_tools(
    scope: QueryScope, tenant_id: int, service: DataQueryService | None = None, *, page_shows_result: bool = False
) -> list[BaseTool]:
    """Every call goes through ``DataQueryService``, so rights are read again each time (AC-30).

    ``page_shows_result``: the chat page draws query results under the answer (AC-81). A workflow
    chat never receives them, so there the model must write the figures out itself.
    """
    if service is None:
        from bisheng.data_source.domain.repositories.data_source import DataSourceRepository
        from bisheng.data_source.domain.services.gate import PlatformGate

        service = DataQueryService(DataSourceRepository(), PlatformGate())

    async def _call(method, *args):
        try:
            with tenant_execution_scope(tenant_id):
                return await method(scope, *args)
        except DataQueryError as exc:
            raise ToolException(exc.message) from exc

    async def list_tables(keyword: str = "") -> str:
        access = await _call(service.access)
        word = keyword.strip().lower()
        found = [
            item.table
            for item in access.tables
            if word in f"{item.table.name} {item.table.label or ''} {item.table.description or ''}".lower()
        ]
        if not found:
            return "没有匹配的表。请更换关键词，或留空查看全部。"
        lines = [f"数据库类型：{_DB_NAMES.get(access.source.db_type, access.source.db_type)}。共 {len(found)} 张表："]
        lines += [
            " | ".join(filter(None, [table.name, _text(table.label), _text(table.description)]))
            for table in found[:_MAX_LISTED]
        ]
        if len(found) > _MAX_LISTED:
            lines.append(f"只列出前 {_MAX_LISTED} 张。请用 keyword 缩小范围。")
        return "\n".join(lines)

    async def describe_table(table_names: list[str]) -> str:
        access = await _call(service.access)
        by_name = {item.view.name.lower(): item for item in access.tables}
        parts = []
        for name in dict.fromkeys(table_names):
            item = by_name.get(name.strip().lower())
            if item is None:
                parts.append(f"{name}：没有这张表。请使用 {LIST_TABLES} 返回的表名。")
                continue
            info = {column["name"]: column for column in item.table.columns}
            title = " | ".join(filter(None, [item.view.name, _text(item.table.label), _text(item.table.description)]))
            lines = [f"表 {title}", "字段 | 类型 | 业务名称 | 说明"]
            for column in item.view.columns:
                facts = info[column.name]
                note = "；".join(
                    filter(None, [_text(facts.get("description")), "内容已脱敏，不能还原" if column.masked else ""])
                )
                lines.append(f"{column.name} | {_text(facts.get('type'))} | {_text(facts.get('label'))} | {note}")
            if item.view.conditions or item.view.no_rows:
                # Without this the model reports the visible rows as all the data there is.
                lines.append("注意：这张表只提供当前有权查看的部分数据。回答时说明这一点，不要说成全部数据。")
            parts.append("\n".join(lines))
        return "\n\n".join(parts)

    async def query(
        sql: str, display: str = "", x_column: str = "", value_column: str = "", series_column: str = ""
    ) -> str:
        result = await _call(service.execute, sql)
        head = f"返回 {len(result.rows)} 行"
        head += f"，来自数据源「{_text(result.source_name)}」。" if result.source_name else "。"
        if result.truncated:
            head += "已达到行数上限，结果不完整；请缩小范围，或在 SQL 中先聚合。"
        return f"{head}第 2 行起为 CSV。\n{_csv(result.columns, result.rows)}"

    def tool(name: str, description: str, args: type[BaseModel], coroutine) -> BaseTool:
        # A refused query is an answer the model can act on, not a failed run (AC-68, AC-75).
        return StructuredTool.from_function(
            coroutine=coroutine, name=name, description=description, args_schema=args, handle_tool_error=True
        )

    return [
        tool(
            LIST_TABLES,
            "列出当前数据源中可以查询的表和数据库类型。回答需要业务数据的问题时，先调用本工具。",
            ListTablesInput,
            list_tables,
        ),
        tool(
            DESCRIBE_TABLE,
            "查看表的字段、类型和说明。写 SQL 前先调用本工具，不要猜测字段名。",
            DescribeTableInput,
            describe_table,
        ),
        tool(
            QUERY_DATA,
            "在当前数据源上执行一条只读 SELECT，返回 CSV。语法使用 list_data_tables 给出的数据库类型。"
            "用 AS 给每个结果列起简短的中文名，不加引号，不含空格和符号，例如 AS 销售额；用户使用其他语言提问时改用该语言。"
            "SQL 的逗号、括号和引号一律用半角，中文列名之后也是。"
            "合计、占比、增长率等需要计算的数字写在 SQL 中算出，不要自行计算。"
            + (
                "页面会按 display 把结果画成图或表，放在回答中。回答写结论和关键数字，不要为同一份结果再写图表代码。"
                if page_shows_result
                else ""
            )
            + "结果只包含有权查看的数据。查询被拒绝或出错时，按返回的原因修改后重试。",
            QueryAndShowInput if page_shows_result else QueryDataInput,
            query,
        ),
    ]
