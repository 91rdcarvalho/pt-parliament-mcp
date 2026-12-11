from pathlib import Path

import pytest

from pt_parliament_mcp import queries as Q
from pt_parliament_mcp.db import connect
from pt_parliament_mcp.ingest import build_database

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("db") / "mini.db"
    build_database([FIXTURES / "mini_initiatives.json"], path, topics_csv=FIXTURES / "mini_topics.csv")
    return path


@pytest.fixture()
def conn(db_path):
    c = Q.prepare(connect(db_path, read_only=True))
    yield c
    c.close()


class FakeEmbedder:
    """Deterministic stand-in for a sentence model: hashed bag of 4-letter word stems."""

    model_name = "fake-hash"
    dim = 64

    def embed(self, texts):
        import zlib

        import numpy as np

        from pt_parliament_mcp.parties import fold

        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in fold(t).split():
                if len(w) > 3:
                    out[i, zlib.crc32(w[:4].encode()) % self.dim] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)


@pytest.fixture(scope="session")
def rag_db_path(tmp_path_factory) -> Path:
    from pt_parliament_mcp.rag import build_index, ingest_texts

    path = tmp_path_factory.mktemp("rag") / "rag.db"
    build_database([FIXTURES / "mini_initiatives.json"], path)
    c = connect(path)
    ingest_texts(c, [FIXTURES / "mini_texts.csv"])
    build_index(c, FakeEmbedder())
    c.close()
    return path


@pytest.fixture()
def rag_conn(rag_db_path):
    c = Q.prepare(connect(rag_db_path, read_only=True))
    yield c
    c.close()


@pytest.fixture()
def fake_embedder():
    return FakeEmbedder()
