import pytest

from rkjo_kernel.rag.embedding_factory import rag_table
from rkjo_kernel.rag.llm_generation import SYSTEM_PROMPT
from rkjo_kernel.rag.rag_answering import source_excerpt, source_filename


def test_rag_tables_default_to_the_historic_names(monkeypatch):
    monkeypatch.delenv("RKJO_RAG_TABLE_PREFIX", raising=False)
    assert rag_table("chunks") == "rag_chunks"
    assert rag_table("document_hashes") == "rag_document_hashes"


def test_a_new_prefix_gives_a_separate_table_set(monkeypatch):
    monkeypatch.setenv("RKJO_RAG_TABLE_PREFIX", "rag_oai")
    assert rag_table("chunks") == "rag_oai_chunks"


def test_the_prefix_cannot_inject_sql(monkeypatch):
    monkeypatch.setenv("RKJO_RAG_TABLE_PREFIX", "rag; drop table x")
    with pytest.raises(RuntimeError):
        rag_table("chunks")


def test_sources_carry_a_filename_and_a_short_excerpt():
    assert source_filename({"original_filename": "Code-civil.pdf"}) == "Code-civil.pdf"
    assert source_filename({}) is None
    long = "Article 544 La propriété est le droit de jouir " * 20
    excerpt = source_excerpt(long)
    assert excerpt.startswith("Article 544") and excerpt.endswith("…") and len(excerpt) < 300
    assert source_excerpt("  court   texte ") == "court texte"
    assert source_excerpt("") is None


def test_answers_follow_the_language_of_the_question():
    assert "language of the QUESTION" in SYSTEM_PROMPT
