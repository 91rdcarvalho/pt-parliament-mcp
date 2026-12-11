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
    ap.add_argument("--boot", type=int, default=2000, help="bootstrap resamples")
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

    report(results, items, args.boot)


def metrics(ranks) -> dict[str, float]:
    n = len(ranks)
    out = {f"R@{k}": sum(1 for r in ranks if r and r <= k) / n for k in (1, 5, 10)}
    out["MRR"] = sum(1 / r for r in ranks if r) / n
    return out


def bootstrap(ranks_by_method, n_boot: int, seed: int = 0):
    """Percentile intervals per method, plus paired differences, resampling the same questions."""
    import random

    rng = random.Random(seed)
    n = len(next(iter(ranks_by_method.values())))
    samples = {m: [] for m in ranks_by_method}
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        for m, ranks in ranks_by_method.items():
            samples[m].append(metrics([ranks[i] for i in idx]))
    return samples


def ci(values, lo=0.025, hi=0.975):
    v = sorted(values)
    return v[int(lo * len(v))], v[min(int(hi * len(v)), len(v) - 1)]


def report(results, items, n_boot) -> None:
    groups = {"all": list(range(len(items)))}
    for t in sorted({it.get("type", "paraphrase") for it in items}):
        groups[t] = [i for i, it in enumerate(items) if it.get("type", "paraphrase") == t]
    for g, idx in groups.items():
        ranks = {m: [r[i] for i in idx] for m, (r, _) in results.items()}
        samples = bootstrap(ranks, n_boot)
        print(f"\n### {g} ({len(idx)} questions), 95% bootstrap intervals\n")
        print("| Method | Recall@1 | Recall@5 | Recall@10 | MRR@10 |")
        print("|---|---|---|---|---|")
        for m, rk in ranks.items():
            point = metrics(rk)
            cells = []
            for key in ("R@1", "R@5", "R@10", "MRR"):
                lo, hi = ci([s[key] for s in samples[m]])
                cells.append(f"{point[key]:.2f} [{lo:.2f}–{hi:.2f}]")
            print(f"| {m} | " + " | ".join(cells) + " |")
        if "hybrid" in ranks and "keyword" in ranks:
            for key in ("R@5", "R@10", "MRR"):
                diffs = [a[key] - b[key] for a, b in zip(samples["hybrid"], samples["keyword"], strict=True)]
                d = metrics(ranks["hybrid"])[key] - metrics(ranks["keyword"])[key]
                lo, hi = ci(diffs)
                print(f"hybrid − keyword, {key}: {d:+.2f} [{lo:+.2f}, {hi:+.2f}]")
    ms = ", ".join(f"{m} {t:.0f}" for m, (_, t) in results.items())
    print(f"\nms/query: {ms}")
    last = list(results)[-1]
    misses = [it["id"] for it, r in zip(items, results[last][0], strict=True) if not r]
    print(f"Not in top 10 ({last}): {', '.join(misses) or 'none'}")


if __name__ == "__main__":
    main()
