"""Compare retrieval methods on evals/retrieval.yaml.

Methods: title (BM25 over titles, the v0.1 search), keyword (BM25 over full-text passages),
semantic (embeddings) and hybrid (both, reciprocal rank fusion).
Metrics: Recall@1/5/10 (gold initiative in the top k) and MRR@10.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import yaml

from pt_parliament_mcp import queries as Q
from pt_parliament_mcp.db import connect
from pt_parliament_mcp.rag import TextIndex, keyword_query

HERE = Path(__file__).parent


def title_ranking(conn, query: str, n: int = 10) -> list[int]:
    q = keyword_query(query)
    rows = conn.execute(
        "SELECT rowid FROM initiatives_fts WHERE initiatives_fts MATCH ? ORDER BY bm25(initiatives_fts) LIMIT ?", (q, n)
    )
    return [r[0] for r in rows]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--file", default=HERE / "retrieval.yaml")
    args = ap.parse_args()

    conn = Q.prepare(connect(args.db, read_only=True))
    index = TextIndex(conn)
    items = yaml.safe_load(open(args.file, encoding="utf-8"))["queries"]
    with_text = {r[0] for r in conn.execute("SELECT DISTINCT ini_id FROM chunks")}
    skipped = [it["id"] for it in items if it["gold"] not in with_text]
    items = [it for it in items if it["gold"] in with_text]
    if skipped:
        print(f"Skipped (no text in this index): {', '.join(skipped)}")
    methods = ["title", "keyword"] + (["semantic", "hybrid"] if index.semantic_ready else [])
    n_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    print(f"{len(items)} queries · {n_chunks:,} passages · embeddings: {index.model or 'none'}\n")

    results = {}
    for m in methods:
        ranks, t0 = [], time.perf_counter()
        for it in items:
            if m == "title":
                ids = title_ranking(conn, it["q"])
            else:
                ids = [ini for ini, _, _ in index.search(it["q"], method=m, limit=10)[1]]
            ranks.append(ids.index(it["gold"]) + 1 if it["gold"] in ids else None)
        ms = (time.perf_counter() - t0) / len(items) * 1000
        results[m] = (ranks, ms)

    print("| Method | Recall@1 | Recall@5 | Recall@10 | MRR@10 | ms/query |")
    print("|---|---|---|---|---|---|")
    for m, (ranks, ms) in results.items():
        n = len(ranks)

        def rec(k, ranks=ranks, n=n):
            return sum(1 for r in ranks if r and r <= k) / n

        mrr = sum(1 / r for r in ranks if r) / n
        print(f"| {m} | {rec(1):.2f} | {rec(5):.2f} | {rec(10):.2f} | {mrr:.2f} | {ms:.0f} |")

    misses = [it["id"] for it, r in zip(items, results[methods[-1]][0], strict=True) if not r]
    print(f"\nNot found in top 10 by {methods[-1]}: {', '.join(misses) or 'none'}")


if __name__ == "__main__":
    main()
