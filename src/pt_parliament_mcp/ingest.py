"""Load Parliament JSON files (and optional CMP topics) into SQLite."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from pathlib import Path

from . import parsing as P
from .db import connect, init_schema
from .parties import GOVERNMENT, LEGISLATURE_DATES, normalise_legislature, roman_to_int


def load_json(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return P.get_items(json.load(f))


def ingest_items(conn: sqlite3.Connection, items: list[dict]) -> dict:
    """Insert or replace initiatives. Re-running on the same file is idempotent."""
    stats = {"initiatives": 0, "votes": 0}
    for it in items:
        ini_id = P._to_int(P.g(it, "iniId", "IniId", "IniID"))
        leg = normalise_legislature(P.g(it, "iniLeg", "IniLeg"))
        if ini_id is None or leg is None:
            continue

        start, end = LEGISLATURE_DATES.get(leg, (None, None))
        conn.execute(
            "INSERT OR IGNORE INTO legislatures(legislature, number, start_date, end_date) VALUES (?,?,?,?)",
            (leg, roman_to_int(leg), start, end),
        )

        # replace any previous version of this initiative (children cascade)
        conn.execute("DELETE FROM initiatives WHERE ini_id = ?", (ini_id,))

        authors = P.extract_authors(it)
        votes = P.extract_votes(it)
        main = P.choose_main_vote(votes)

        conn.execute(
            "INSERT INTO initiatives(ini_id, legislature, number, type, type_code, title, text_url, "
            "author_other, entry_date, main_result, main_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                ini_id,
                leg,
                P.g(it, "iniNr", "IniNr"),
                P.g(it, "iniDescTipo", "IniDescTipo"),
                P.g(it, "iniTipo", "IniTipo"),
                P.g(it, "iniTitulo", "IniTitulo"),
                P.g(it, "iniLinkTexto", "IniLinkTexto"),
                authors["other"],
                P.entry_date(it),
                main["result"] if main else None,
                main["date"] if main else None,
            ),
        )

        author_parties = list(authors["groups"])
        if authors["other"] == GOVERNMENT:
            author_parties.append(GOVERNMENT)
        conn.executemany(
            "INSERT OR IGNORE INTO initiative_authors(ini_id, party) VALUES (?,?)",
            [(ini_id, p) for p in author_parties],
        )
        conn.executemany(
            "INSERT INTO initiative_deputies(ini_id, deputy_id, name, party) VALUES (?,?,?,?)",
            [(ini_id, d["deputy_id"], d["name"], d["party"]) for d in authors["deputies"]],
        )

        for seq, v in enumerate(votes):
            cur = conn.execute(
                "INSERT INTO votes(vote_id, ini_id, seq, date, phase, phase_code, result, unanimous, "
                "procedural, is_main, description, detail_raw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    v["vote_id"],
                    ini_id,
                    seq,
                    v["date"],
                    v["phase"],
                    v["phase_code"],
                    v["result"],
                    int(v["unanimous"]),
                    int(v["procedural"]),
                    int(v is main),
                    v["description"],
                    v["detail_raw"],
                ),
            )
            vid = cur.lastrowid
            if v is main:
                conn.execute("UPDATE initiatives SET main_vote = ? WHERE ini_id = ?", (vid, ini_id))
            conn.executemany(
                "INSERT INTO vote_positions(vote, actor, position) VALUES (?,?,?)",
                [(vid, actor, pos) for actor, pos in v["positions"].items()],
            )
            conn.executemany(
                "INSERT INTO vote_dissents(vote, party, deputy, n_deputies, position) VALUES (?,?,?,?,?)",
                [(vid, d["party"], d["deputy"], d["n_deputies"], d["position"]) for d in v["dissents"]],
            )
            stats["votes"] += 1
        stats["initiatives"] += 1
    return stats


CMP_LABEL_RE = re.compile(r"^\s*(\d{3})\s*-\s*(.+)$")


def ingest_topics(conn: sqlite3.Connection, csv_path: str | Path) -> int:
    """Load initiative-level CMP topics, e.g. ManifestoBERTa output.

    Expected columns: ``ini_id`` and either ``cmp_label`` or ``manifesto_top_label``
    (values like ``"605 - Law and Order: Positive"``); optional ``prob`` or
    ``manifesto_top_prob``. Rows for initiatives not in the DB are skipped.
    """
    n = 0
    known = {r[0] for r in conn.execute("SELECT ini_id FROM initiatives")}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ini_id = P._to_int(row.get("ini_id"))
            label = row.get("cmp_label") or row.get("manifesto_top_label")
            if ini_id not in known or not label:
                continue
            m = CMP_LABEL_RE.match(label)
            if not m:
                continue
            prob = row.get("prob") or row.get("manifesto_top_prob")
            conn.execute(
                "INSERT OR REPLACE INTO initiative_topics(ini_id, cmp_code, cmp_label, prob) VALUES (?,?,?,?)",
                (ini_id, int(m.group(1)), label.strip(), float(prob) if prob else None),
            )
            n += 1
    conn.commit()
    return n


def rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO initiatives_fts(initiatives_fts) VALUES ('rebuild')")
    conn.commit()


def build_database(json_paths: list[str | Path], db_path: str | Path, topics_csv: str | Path | None = None) -> dict:
    conn = connect(db_path)
    try:
        init_schema(conn)
        totals = {"initiatives": 0, "votes": 0, "topics": 0}
        for p in json_paths:
            stats = ingest_items(conn, load_json(p))
            conn.commit()
            for k, v in stats.items():
                totals[k] += v
        rebuild_fts(conn)
        if topics_csv:
            totals["topics"] = ingest_topics(conn, topics_csv)
        return totals
    finally:
        conn.close()
