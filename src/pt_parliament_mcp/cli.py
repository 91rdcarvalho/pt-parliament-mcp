"""Command line: ``pt-parliament download | ingest | serve``."""

from __future__ import annotations

import argparse
from pathlib import Path

from .db import db_path_from_env
from .download import DEFAULT_LEGISLATURES, download
from .ingest import build_database
from .parties import normalise_legislature


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pt-parliament", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("download", help="Download initiative JSON from parlamento.pt")
    d.add_argument("--legislatures", nargs="+", default=list(DEFAULT_LEGISLATURES))
    d.add_argument("--out", default="data/raw", help="Output folder (default: data/raw)")

    i = sub.add_parser("ingest", help="Build the SQLite database from JSON files")
    i.add_argument("json_files", nargs="+", type=Path)
    i.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Database path (default: $PT_PARLIAMENT_DB or ~/.pt-parliament-mcp/parliament.db)",
    )
    i.add_argument(
        "--topics", type=Path, default=None, help="Optional CSV with ini_id + CMP label (ManifestoBERTa output)"
    )

    t = sub.add_parser("ingest-texts", help="Load initiative texts from CSV files (columns ini_id, text)")
    t.add_argument("csv_files", nargs="+", type=Path)
    t.add_argument("--db", type=Path, default=None)

    x = sub.add_parser("index", help="Split texts into passages, build BM25 and embedding indexes")
    x.add_argument("--db", type=Path, default=None)
    x.add_argument(
        "--model",
        default=None,
        help="Embedding model: a fastembed model, or any sentence-transformers model such as intfloat/multilingual-e5-small (default: potion-multilingual-128M)",
    )
    x.add_argument("--no-embeddings", action="store_true", help="Keyword (BM25) index only")

    sub.add_parser("serve", help="Run the MCP server over stdio")

    args = parser.parse_args(argv)
    if args.cmd == "download":
        download([normalise_legislature(x) for x in args.legislatures], args.out)
    elif args.cmd == "ingest":
        db = args.db or db_path_from_env()
        totals = build_database(args.json_files, db, topics_csv=args.topics)
        print(f"Database {db}: {totals['initiatives']} initiatives, {totals['votes']} votes, {totals['topics']} topics")
    elif args.cmd == "ingest-texts":
        from .db import connect
        from .rag import ingest_texts

        db = args.db or db_path_from_env()
        conn = connect(db)
        print(f"Texts in {db}: {ingest_texts(conn, args.csv_files)}")
    elif args.cmd == "index":
        from .db import connect
        from .rag import DEFAULT_MODEL, build_index, load_embedder

        db = args.db or db_path_from_env()
        embedder = None if args.no_embeddings else load_embedder(args.model or DEFAULT_MODEL)
        print(f"Index in {db}: {build_index(connect(db), embedder)}")
    else:
        from .server import main as serve

        serve()


if __name__ == "__main__":
    main()
