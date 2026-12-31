import pytest

from bisheng.knowledge.rag.pipeline.loader.utils.markdown_structure import (
    parse_markdown_to_hierarchical_documents,
)


@pytest.mark.parametrize("heading", ["## C#", "## C# ###", "## C#\t##"])
def test_literal_hash_survives_in_heading_and_navigation(heading):
    docs = parse_markdown_to_hierarchical_documents(f"# Languages\n{heading}\nExample", {})
    assert docs[1].page_content == "C#"
    assert docs[2].metadata["nav_path"] == ["Languages", "C#"]
