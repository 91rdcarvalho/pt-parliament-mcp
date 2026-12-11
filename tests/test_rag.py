"""Full-text retrieval: chunking, ingest, keyword / semantic / hybrid search, filters."""

from pathlib import Path

import pytest

from pt_parliament_mcp import queries as Q
from pt_parliament_mcp.db import connect
from pt_parliament_mcp.ingest import build_database
from pt_parliament_mcp.rag import (
    CHUNK_WORDS,
    MAX_CHUNKS_PER_TEXT,
    TextIndex,
    build_index,
    chunk_text,
    ingest_texts,
    keyword_query,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_chunk_text_overlaps_and_caps():
    words = [f"w{i}" for i in range(250)]
    chunks = chunk_text(" ".join(words))
    assert chunks[0].split()[0] == "w0" and len(chunks[0].split()) == CHUNK_WORDS
    assert chunks[1].split()[0] == "w90"  # 110-word windows, 20 words of overlap
    assert chunks[-1].split()[-1] == "w249"
    assert len(chunk_text(" ".join(["x"] * 100_000))) == MAX_CHUNKS_PER_TEXT
    assert chunk_text("") == []


def test_keyword_query_drops_stopwords_and_accents():
    assert keyword_query("Quais são as propostas para a habitação?") == '"propostas"* OR "habitacao"*'
    assert keyword_query("de a o") is None


def test_ingest_texts_counts(tmp_path):
    path = tmp_path / "t.db"
    build_database([FIXTURES / "mini_initiatives.json"], path)
    stats = ingest_texts(connect(path), [FIXTURES / "mini_texts.csv"])
    assert stats == {"rows": 8, "loaded": 6, "unknown_id": 1, "empty": 1}


@pytest.fixture()
def search(rag_conn, fake_embedder):
    index = TextIndex(rag_conn, fake_embedder)
    return lambda query, **kw: Q.search_text(rag_conn, index, query, **kw)


def test_keyword_search_finds_words_not_in_titles(search):
    res = search("abandono de cães e gatos", method="keyword")
    assert res.method == "keyword"
    assert res.initiatives[0].ini_id == 1005
    assert "gatos" in res.initiatives[0].passage


def test_semantic_and_hybrid_rank_the_right_initiative(search):
    for method in ("semantic", "hybrid"):
        res = search("rendas dos inquilinos e despejos", method=method)
        assert res.method == method
        assert res.initiatives[0].ini_id == 1001


def test_one_result_per_initiative(search):
    res = search("habitação casas rendas", limit=10)
    ids = [x.ini_id for x in res.initiatives]
    assert len(ids) == len(set(ids))


def test_filters(search):
    res = search("habitação pública e casas", legislature="XVI")
    assert {x.ini_id for x in res.initiatives} == {2001}
    res = search("habitação casas rendas", party="PSD")
    assert {x.ini_id for x in res.initiatives} == {1002}


def test_falls_back_to_keyword_without_embeddings(tmp_path):
    path = tmp_path / "kw.db"
    build_database([FIXTURES / "mini_initiatives.json"], path)
    c = connect(path)
    ingest_texts(c, [FIXTURES / "mini_texts.csv"])
    build_index(c, embedder=None)
    res = Q.search_text(c, TextIndex(c), "cães e gatos")
    assert res.method == "keyword" and res.initiatives[0].ini_id == 1005


def test_clear_error_without_text_index(conn):
    with pytest.raises(Q.QueryError, match="ingest-texts"):
        Q.search_text(conn, TextIndex(conn), "habitação")
