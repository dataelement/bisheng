"""F006 T301: BM25 ranking of the searchable pool (design decision 21, AC-36, AC-37)."""

import time

from bisheng.linsight.domain.services.tool_search_index import PoolEntry, ToolSearchIndex, tokens


def _entry(tool_id, name, *, key=None, desc="", group="", group_desc="", preset=1):
    return PoolEntry(
        tool_id=tool_id,
        tool_key=key or f"tool_{tool_id}",
        name=name,
        desc=desc,
        group_name=group,
        group_desc=group_desc,
        is_preset=preset,
    )


def test_tokens_cut_chinese_with_bigrams_and_split_ascii():
    terms = tokens("查询天气 Weather_Forecast")
    assert "天气" in terms
    assert "查询" in terms
    assert "询天" in terms  # CJK bigram
    assert "weather" in terms and "forecast" in terms


def test_ranks_by_relevance_and_name_outweighs_description():
    index = ToolSearchIndex(
        [
            _entry(1, "汇率换算", desc="把一种货币换算成另一种"),
            _entry(2, "天气查询", desc="查询城市的天气预报"),
            _entry(3, "日程助手", desc="可以顺便看天气"),
        ]
    )
    hits = index.search("天气")
    assert [hit.tool_id for hit in hits][:2] == [2, 3]
    assert 1 not in [hit.tool_id for hit in hits]


def test_exact_name_ranks_first():
    index = ToolSearchIndex(
        [
            _entry(1, "天气预报详情", desc="天气 天气 天气"),
            _entry(2, "天气", desc="简单"),
        ]
    )
    assert index.search("天气")[0].tool_id == 2


def test_zero_score_is_not_returned():
    index = ToolSearchIndex([_entry(1, "汇率换算")])
    assert index.search("天气") == []
    assert index.search("") == []


def test_top_k_is_clamped_to_one_through_five():
    index = ToolSearchIndex([_entry(i, f"报表工具{i}", desc="生成报表") for i in range(1, 10)])
    assert len(index.search("报表")) == 5
    assert len(index.search("报表", top_k=50)) == 5
    assert len(index.search("报表", top_k=0)) == 1
    assert len(index.search("报表", top_k=-3)) == 1
    assert len(index.search("报表", top_k=2)) == 2


def test_equal_scores_keep_tool_id_order():
    index = ToolSearchIndex([_entry(i, "相同名字的工具") for i in (9, 3, 5)])
    assert [hit.tool_id for hit in index.search("名字")] == [3, 5, 9]


def test_non_preset_tool_key_is_not_indexed():
    index = ToolSearchIndex(
        [
            _entry(1, "订单", key="crm_lookup_ab12cd34", preset=2),
            _entry(2, "订单", key="crm_lookup", preset=1),
        ]
    )
    assert [hit.tool_id for hit in index.search("crm lookup")] == [2]
    # The exact random key of an MCP tool does not find it either.
    assert 1 not in [hit.tool_id for hit in index.search("crm_lookup_ab12cd34")]


def test_group_fields_are_searched():
    index = ToolSearchIndex([_entry(1, "get_rows", group="财务系统", group_desc="报销与预算")])
    assert [hit.tool_id for hit in index.search("预算")] == [1]


def test_building_an_index_of_1000_rows_is_fast():
    entries = [
        _entry(i, f"业务工具{i}", desc=f"处理第{i}类业务单据的查询与统计", group=f"系统{i % 20}") for i in range(1000)
    ]
    tokens("预热")  # jieba loads its dictionary on first use
    started = time.perf_counter()
    index = ToolSearchIndex(entries)
    built = time.perf_counter() - started
    started = time.perf_counter()
    index.search("单据统计")
    searched = time.perf_counter() - started
    assert built < 2.0
    assert searched < 0.5
