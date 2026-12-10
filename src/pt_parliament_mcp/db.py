"""SQLite schema and connection helpers."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path.home() / ".pt-parliament-mcp" / "parliament.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS legislatures (
    legislature TEXT PRIMARY KEY,
    number      INTEGER,
    start_date  TEXT,
    end_date    TEXT
);

CREATE TABLE IF NOT EXISTS initiatives (
    ini_id       INTEGER PRIMARY KEY,
    legislature  TEXT NOT NULL,
    number       TEXT,
    type         TEXT,
    type_code    TEXT,
    title        TEXT,
    text_url     TEXT,
    author_other TEXT,
    entry_date   TEXT,
    main_vote    INTEGER,          -- votes.id of the main vote, if any
    main_result  TEXT,
    main_date    TEXT
);
CREATE INDEX IF NOT EXISTS ix_ini_leg ON initiatives(legislature);
CREATE INDEX IF NOT EXISTS ix_ini_date ON initiatives(entry_date);

-- Parliamentary groups (or 'Governo') that authored an initiative
CREATE TABLE IF NOT EXISTS initiative_authors (
    ini_id INTEGER NOT NULL REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    party  TEXT NOT NULL,
    PRIMARY KEY (ini_id, party)
);
CREATE INDEX IF NOT EXISTS ix_auth_party ON initiative_authors(party);

CREATE TABLE IF NOT EXISTS initiative_deputies (
    ini_id    INTEGER NOT NULL REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    deputy_id INTEGER,
    name      TEXT,
    party     TEXT
);
CREATE INDEX IF NOT EXISTS ix_dep_ini ON initiative_deputies(ini_id);

CREATE TABLE IF NOT EXISTS votes (
    id          INTEGER PRIMARY KEY,   -- surrogate key: one source vote can cover several initiatives
    vote_id     INTEGER,               -- id in the Parliament data
    ini_id      INTEGER NOT NULL REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    seq         INTEGER,               -- order within the initiative
    date        TEXT,
    phase       TEXT,
    phase_code  TEXT,
    result      TEXT,
    unanimous   INTEGER,
    procedural  INTEGER,
    is_main     INTEGER,
    description TEXT,
    detail_raw  TEXT
);
CREATE INDEX IF NOT EXISTS ix_votes_ini ON votes(ini_id);

-- One row per actor (party, or non-inscribed deputy) and vote
CREATE TABLE IF NOT EXISTS vote_positions (
    vote     INTEGER NOT NULL REFERENCES votes(id) ON DELETE CASCADE,
    actor    TEXT NOT NULL,
    position TEXT NOT NULL CHECK (position IN ('favour','against','abstention','absent')),
    PRIMARY KEY (vote, actor)
);
CREATE INDEX IF NOT EXISTS ix_pos_actor ON vote_positions(actor);

-- Deputies voting differently from their group ("2-PS", "Ana Silva (PS)")
CREATE TABLE IF NOT EXISTS vote_dissents (
    vote       INTEGER NOT NULL REFERENCES votes(id) ON DELETE CASCADE,
    party      TEXT,
    deputy     TEXT,
    n_deputies INTEGER,
    position   TEXT
);
CREATE INDEX IF NOT EXISTS ix_dis_vote ON vote_dissents(vote);

-- Optional: CMP / ManifestoBERTa topic per initiative (loaded with --topics)
CREATE TABLE IF NOT EXISTS initiative_topics (
    ini_id    INTEGER PRIMARY KEY REFERENCES initiatives(ini_id) ON DELETE CASCADE,
    cmp_code  INTEGER,
    cmp_label TEXT,
    prob      REAL
);
CREATE INDEX IF NOT EXISTS ix_topic_code ON initiative_topics(cmp_code);

CREATE VIRTUAL TABLE IF NOT EXISTS initiatives_fts USING fts5(
    title,
    content='initiatives',
    content_rowid='ini_id',
    tokenize='unicode61 remove_diacritics 2'
);
"""


def db_path_from_env() -> Path:
    return Path(os.environ.get("PT_PARLIAMENT_DB", DEFAULT_DB)).expanduser()


def connect(path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    path = Path(path)
    if read_only:
        if not path.exists():
            raise FileNotFoundError(
                f"Database not found at {path}. Run `pt-parliament download` and "
                "`pt-parliament ingest` first, or set PT_PARLIAMENT_DB."
            )
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
