"""Full-text retrieval over initiative texts: chunking, embeddings and hybrid search.

Pipeline:
1. ``ingest_texts`` loads extracted texts (CSV with ``ini_id`` and ``text``).
2. ``build_index`` splits each text into overlapping ~110-word passages, indexes them
   with SQLite FTS5 (BM25) and stores a local embedding per passage.
3. ``search_text`` ranks passages by BM25, by cosine similarity, or by both fused
   with reciprocal rank fusion (RRF), then returns the best passage per initiative.

Embeddings are computed locally (fastembed, ONNX); no API calls. numpy and fastembed
are optional (``pip install .[rag]``): without them, search falls back to BM25.
"""

from __future__ import annotations

import csv
import re
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol

from .parties import fold

DEFAULT_MODEL = "minishlab/potion-multilingual-128M"  # static embeddings: ~5,000 passages/s on a laptop CPU
CHUNK_WORDS = 110
CHUNK_OVERLAP = 20
MAX_CHUNKS_PER_TEXT = 80  # budget laws run to thousands of passages; the opening ones say what they are about
RRF_K = 60
CANDIDATES = 300

TEXT_SCHEMA = """
CREATE TABLE IF NOT EXISTS initiative_texts (
    ini_id INTEGER PRIMARY KEY REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    text   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id     INTEGER PRIMARY KEY,
    ini_id INTEGER NOT NULL REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    seq    INTEGER NOT NULL,
    text   TEXT NOT NULL,
    vec    BLOB                -- float16 embedding, L2-normalised
);
CREATE INDEX IF NOT EXISTS ix_chunks_ini ON chunks(ini_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT);
"""

# Common Portuguese words that carry no topic; dropped from keyword queries.
STOPWORDS_PT = set(
    """a ao aos as à às com como da das de do dos e é em entre na nas no nos o os ou para pela pelas pelo
    pelos por que qual quais quando se sem sobre um uma uns umas já mais não foi ser são está estão há
    the of and in to for on what which who how""".split()
)


class Embedder(Protocol):
    model_name: str

    def embed(self, texts: Sequence[str]):  # passages -> np.ndarray (n, dim), L2-normalised float32
        ...

    def embed_query(self, texts: Sequence[str]):  # queries; same as embed for symmetric models
        ...


class FastEmbedder:
    """Local multilingual sentence embeddings via fastembed (ONNX Runtime)."""

    def __init__(self, model_name: str = DEFAULT_MODEL):
        from fastembed import TextEmbedding

        self.model_name = model_name
        self._model = TextEmbedding(model_name)

    def embed(self, texts: Sequence[str]):
        import numpy as np

        vecs = np.asarray(list(self._model.embed(list(texts), batch_size=64)), dtype=np.float32)
        return vecs / np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-12)

    embed_query = embed


class SentenceTransformerEmbedder:
    """Transformer embeddings via sentence-transformers, on the Apple GPU (MPS) or CUDA when available.

    E5 models are trained with "query: " / "passage: " prefixes, which are added automatically.
    """

    def __init__(self, model_name: str, max_seq_length: int = 256):
        import torch
        from sentence_transformers import SentenceTransformer

        device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
        self.model_name = model_name
        try:  # use the cached copy without network calls; download only the first time
            self._model = SentenceTransformer(model_name, device=device, local_files_only=True)
        except OSError:
            self._model = SentenceTransformer(model_name, device=device)
        self._model.max_seq_length = max_seq_length
        self._e5 = "e5" in model_name.lower()

    def _encode(self, texts: Sequence[str], prefix: str):
        texts = [prefix + t for t in texts] if self._e5 else list(texts)
        return self._model.encode(texts, batch_size=64, normalize_embeddings=True, convert_to_numpy=True)

    def embed(self, texts: Sequence[str]):
        return self._encode(texts, "passage: ")

    def embed_query(self, texts: Sequence[str]):
        return self._encode(texts, "query: ")


def load_embedder(model_name: str) -> Embedder:
    """fastembed for the models it ships (fast, ONNX); sentence-transformers for any other."""
    from fastembed import TextEmbedding

    if model_name in {m["model"] for m in TextEmbedding.list_supported_models()}:
        return FastEmbedder(model_name)
    return SentenceTransformerEmbedder(model_name)


# --------------------------------------------------------------------------- ingest and index


def init_text_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(TEXT_SCHEMA)
    conn.commit()


def clean_text(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def ingest_texts(conn: sqlite3.Connection, csv_paths: Iterable[str | Path]) -> dict:
    """Load texts from CSVs with columns ``ini_id`` and ``text``. Unknown ini_ids are skipped."""
    init_text_schema(conn)
    csv.field_size_limit(sys.maxsize)
    known = {r[0] for r in conn.execute("SELECT ini_id FROM initiatives")}
    stats = {"rows": 0, "loaded": 0, "unknown_id": 0, "empty": 0}
    for p in csv_paths:
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                stats["rows"] += 1
                try:
                    ini_id = int(float(row["ini_id"]))
                except (KeyError, TypeError, ValueError):
                    stats["unknown_id"] += 1
                    continue
                text = clean_text(row.get("text") or "")
                if ini_id not in known:
                    stats["unknown_id"] += 1
                elif len(text) < 40:
                    stats["empty"] += 1
                else:
                    conn.execute("INSERT OR REPLACE INTO initiative_texts VALUES (?, ?)", (ini_id, text))
                    stats["loaded"] += 1
        conn.commit()
    return stats


def chunk_text(text: str, size: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Overlapping windows of ``size`` words."""
    words = text.split()
    if not words:
        return []
    step = size - overlap
    out = []
    for start in range(0, len(words), step):
        out.append(" ".join(words[start : start + size]))
        if start + size >= len(words) or len(out) >= MAX_CHUNKS_PER_TEXT:
            break
    return out


def build_index(conn: sqlite3.Connection, embedder: Embedder | None = None, batch: int = 512) -> dict:
    """(Re)build passages, the BM25 index and, if an embedder is given, the embeddings."""
    init_text_schema(conn)
    conn.execute("DELETE FROM chunks")
    rows = conn.execute("SELECT ini_id, text FROM initiative_texts ORDER BY ini_id").fetchall()
    for ini_id, text in rows:
        conn.executemany(
            "INSERT INTO chunks (ini_id, seq, text) VALUES (?, ?, ?)",
            [(ini_id, i, c) for i, c in enumerate(chunk_text(text))],
        )
    conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    conn.execute("DELETE FROM index_meta")
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    stats = {"texts": len(rows), "chunks": n, "embedded": 0}
    if embedder is not None:
        ids = [r[0] for r in conn.execute("SELECT id FROM chunks ORDER BY id")]
        for start in range(0, len(ids), batch):
            part = ids[start : start + batch]
            marks = ",".join("?" * len(part))
            texts = [r[0] for r in conn.execute(f"SELECT text FROM chunks WHERE id IN ({marks}) ORDER BY id", part)]
            vecs = embedder.embed(texts).astype("float16")
            conn.executemany(
                "UPDATE chunks SET vec = ? WHERE id = ?", [(v.tobytes(), i) for v, i in zip(vecs, part, strict=True)]
            )
            conn.commit()
            stats["embedded"] += len(part)
            print(f"embedded {stats['embedded']}/{n}", file=sys.stderr, flush=True)
        conn.executemany(
            "INSERT INTO index_meta VALUES (?, ?)",
            [("model", embedder.model_name), ("dim", str(vecs.shape[1]))],
        )
        conn.commit()
    return stats


# --------------------------------------------------------------------------- search


def keyword_query(text: str) -> str | None:
    """OR of content words (prefix match), for BM25 ranking of natural-language questions."""
    tokens = [t for t in re.findall(r"\w+", fold(text)) if t not in {fold(s) for s in STOPWORDS_PT} and len(t) > 1]
    if not tokens:
        return None
    return " OR ".join(f'"{t}"*' if len(t) >= 5 else f'"{t}"' for t in dict.fromkeys(tokens))


class TextIndex:
    """Holds the passage embeddings in memory (float16, about 60 MB for 80k passages)."""

    def __init__(self, conn: sqlite3.Connection, embedder: Embedder | None = None):
        self.conn = conn
        self.embedder = embedder
        self._matrix = None
        self._ids = None
        meta = (
            dict(conn.execute("SELECT key, value FROM index_meta").fetchall()) if _has_table(conn, "index_meta") else {}
        )
        self.model = meta.get("model")

    @property
    def available(self) -> bool:
        return (
            _has_table(self.conn, "chunks") and self.conn.execute("SELECT 1 FROM chunks LIMIT 1").fetchone() is not None
        )

    @property
    def semantic_ready(self) -> bool:
        return self.model is not None and self._get_embedder() is not None

    def _get_embedder(self):
        if self.embedder is None and self.model:
            try:
                self.embedder = load_embedder(self.model)
            except ImportError:
                return None
        return self.embedder

    def _load_matrix(self):
        if self._matrix is None:
            import numpy as np

            rows = self.conn.execute("SELECT id, vec FROM chunks WHERE vec IS NOT NULL ORDER BY id").fetchall()
            self._ids = np.array([r[0] for r in rows], dtype=np.int64)
            self._matrix = np.vstack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)
        return self._ids, self._matrix

    def keyword_ranking(self, query: str, allowed: set[int] | None, n: int = CANDIDATES) -> list[int]:
        q = keyword_query(query)
        if not q:
            return []
        rows = self.conn.execute(
            "SELECT c.id, c.ini_id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
            "WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
            (q, n * 5 if allowed is not None else n),
        ).fetchall()
        return [cid for cid, ini in rows if allowed is None or ini in allowed][:n]

    def semantic_ranking(self, query: str, allowed: set[int] | None, n: int = CANDIDATES) -> list[int]:
        import numpy as np

        ids, matrix = self._load_matrix()
        emb = self._get_embedder()
        qv = (emb.embed_query if hasattr(emb, "embed_query") else emb.embed)([query])[0]
        scores = matrix @ qv
        if allowed is not None:
            ini_of = self._chunk_ini()
            mask = np.fromiter((ini_of[i] in allowed for i in ids), dtype=bool, count=len(ids))
            scores = np.where(mask, scores, -np.inf)
        top = np.argsort(-scores)[:n]
        return [int(ids[i]) for i in top if np.isfinite(scores[i])]

    def _chunk_ini(self) -> dict[int, int]:
        if not hasattr(self, "_ini_of"):
            self._ini_of = dict(self.conn.execute("SELECT id, ini_id FROM chunks"))
        return self._ini_of

    def search(self, query: str, method: str = "hybrid", allowed: set[int] | None = None, limit: int = 10):
        """Return (method_used, [(ini_id, chunk_id, score)]) with the best passage per initiative."""
        if method in ("hybrid", "semantic") and not self.semantic_ready:
            method = "keyword"
        rankings = []
        if method in ("hybrid", "keyword"):
            rankings.append(self.keyword_ranking(query, allowed))
        if method in ("hybrid", "semantic"):
            rankings.append(self.semantic_ranking(query, allowed))
        fused: dict[int, float] = {}
        for ranking in rankings:
            for rank, cid in enumerate(ranking):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
        ini_of = self._chunk_ini()
        best: dict[int, tuple[int, float]] = {}
        for cid, score in sorted(fused.items(), key=lambda kv: -kv[1]):
            ini = ini_of[cid]
            if ini not in best:
                best[ini] = (cid, score)
            if len(best) >= limit:
                break
        return method, [(ini, cid, score) for ini, (cid, score) in best.items()]


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None
