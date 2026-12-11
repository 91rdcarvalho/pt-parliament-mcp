"""Read-only queries behind the MCP tools. Pure functions over a sqlite3 connection."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from typing import Literal

from .models import (
    AgreementResult,
    Disagreement,
    Dissent,
    InitiativeDetail,
    InitiativeSummary,
    InitiativeVotes,
    LegislatureAgreement,
    LegislatureInfo,
    PartyInfo,
    PartyVote,
    PartyVotingRecord,
    PassageMatch,
    SearchResult,
    TextSearchResult,
    Topic,
    Vote,
)
from .parties import GOVERNMENT, PARTY_NAMES, fold, normalise_legislature, normalise_party, roman_to_int

MAX_LIMIT = 50
Phase = Literal["main", "final", "generalidade", "all"]
POSITIONS = ("favour", "against", "abstention")

STOPWORDS = {
    "a",
    "o",
    "as",
    "os",
    "de",
    "da",
    "do",
    "das",
    "dos",
    "e",
    "em",
    "na",
    "no",
    "nas",
    "nos",
    "um",
    "uma",
    "para",
    "por",
    "pela",
    "pelo",
    "com",
    "que",
    "ao",
    "aos",
    "à",
    "às",
    "se",
    "the",
    "of",
    "and",
    "on",
    "about",
    "in",
}


class QueryError(ValueError):
    """A user-facing error (bad party name, unknown id, ...)."""


def prepare(conn: sqlite3.Connection) -> sqlite3.Connection:
    """Register helper SQL functions. Call once per connection."""
    conn.create_function("fold", 1, lambda s: fold(s) if s else s, deterministic=True)
    return conn


# --------------------------------------------------------------------------- helpers


def fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 query: AND of prefix terms, 'OR' supported."""
    groups = []
    for part in re.split(r"\s+OR\s+", text.strip()):
        tokens = [t for t in re.findall(r"\w+", part.lower()) if t not in STOPWORDS]
        if not tokens:
            tokens = re.findall(r"\w+", part.lower())
        terms = [f'"{t}"*' if len(t) >= 4 else f'"{t}"' for t in tokens]
        if terms:
            groups.append("(" + " ".join(terms) + ")")
    if not groups:
        raise QueryError("Empty search query.")
    return " OR ".join(groups)


def _known_actors(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT DISTINCT actor FROM vote_positions UNION SELECT DISTINCT party FROM initiative_authors")
    return {r[0] for r in rows}


def resolve_party(conn: sqlite3.Connection, name: str) -> str:
    known = _known_actors(conn)
    code = normalise_party(name, known)
    if code is None:
        parties = sorted(k for k in known if k in PARTY_NAMES)
        raise QueryError(
            f"Unknown party {name!r}. Use a party code such as {', '.join(parties)} "
            "(full names like 'Livre' or 'Chega' also work), or read the parliament://parties resource."
        )
    return code


def _leg(leg: str | int | None) -> str | None:
    try:
        return normalise_legislature(leg)
    except ValueError as e:
        raise QueryError(str(e)) from e


def _phase_sql(phase: str) -> str:
    if phase == "main":
        return "v.is_main = 1"
    if phase == "final":
        return "fold(v.phase) IN ('votacao final global', 'votacao global', 'votacao final')"
    if phase == "generalidade":
        return "fold(v.phase) = 'votacao na generalidade'"
    if phase == "all":
        return "v.procedural = 0"
    raise QueryError(f"Unknown phase {phase!r}; use main, final, generalidade or all.")


def _authors(conn: sqlite3.Connection, ini_id: int) -> list[str]:
    return [
        r[0] for r in conn.execute("SELECT party FROM initiative_authors WHERE ini_id = ? ORDER BY rowid", (ini_id,))
    ]


def _summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "ini_id": row["ini_id"],
        "legislature": row["legislature"],
        "number": row["number"],
        "type": row["type"],
        "title": row["title"],
        "entry_date": row["entry_date"],
        "authors": _authors(conn, row["ini_id"])
        or ([row["author_other"]] if row["author_other"] and row["author_other"] != "Grupos Parlamentares" else []),
        "main_result": row["main_result"],
        "main_vote_date": row["main_date"],
        "url": row["text_url"],
    }


def _load_votes(conn: sqlite3.Connection, ini_id: int, include_procedural: bool = True) -> list[Vote]:
    sql = "SELECT * FROM votes WHERE ini_id = ?"
    if not include_procedural:
        sql += " AND procedural = 0"
    out = []
    for v in conn.execute(sql + " ORDER BY seq", (ini_id,)).fetchall():
        positions = {
            r["actor"]: r["position"]
            for r in conn.execute(
                "SELECT actor, position FROM vote_positions WHERE vote = ? ORDER BY rowid", (v["id"],)
            )
        }
        dissents = [
            Dissent(party=r["party"], deputy=r["deputy"], n_deputies=r["n_deputies"], position=r["position"])
            for r in conn.execute("SELECT * FROM vote_dissents WHERE vote = ? ORDER BY rowid", (v["id"],))
        ]
        out.append(
            Vote(
                vote_id=v["vote_id"],
                date=v["date"],
                phase=v["phase"],
                result=v["result"],
                unanimous=bool(v["unanimous"]),
                procedural=bool(v["procedural"]),
                is_main=bool(v["is_main"]),
                description=v["description"],
                positions=positions,
                dissents=dissents,
            )
        )
    return out


def _get_row(conn: sqlite3.Connection, ini_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM initiatives WHERE ini_id = ?", (ini_id,)).fetchone()
    if row is None:
        raise QueryError(f"No initiative with ini_id={ini_id}. Use search_initiatives to find ids.")
    return row


# --------------------------------------------------------------------------- tools


def search_initiatives(
    conn: sqlite3.Connection,
    query: str | None = None,
    party: str | None = None,
    legislature: str | int | None = None,
    ini_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    result: str | None = None,
    limit: int = 10,
) -> SearchResult:
    where, params, join, order = [], [], "", "i.entry_date DESC, i.ini_id DESC"
    if query:
        join = "JOIN initiatives_fts f ON f.rowid = i.ini_id"
        where.append("initiatives_fts MATCH ?")
        params.append(fts_query(query))
        order = "f.rank"
    if party:
        where.append("i.ini_id IN (SELECT ini_id FROM initiative_authors WHERE party = ?)")
        params.append(resolve_party(conn, party))
    if legislature:
        where.append("i.legislature = ?")
        params.append(_leg(legislature))
    if ini_type:
        where.append("fold(i.type) LIKE ?")
        params.append(f"%{fold(ini_type)}%")
    if date_from:
        where.append("i.entry_date >= ?")
        params.append(date_from)
    if date_to:
        where.append("i.entry_date <= ?")
        params.append(date_to)
    if result:
        where.append("fold(i.main_result) = ?")
        params.append(fold(result))

    clause = f"FROM initiatives i {join} " + (f"WHERE {' AND '.join(where)}" if where else "")
    total = conn.execute(f"SELECT COUNT(*) {clause}", params).fetchone()[0]
    limit = max(1, min(int(limit), MAX_LIMIT))
    rows = conn.execute(f"SELECT i.* {clause} ORDER BY {order} LIMIT ?", [*params, limit]).fetchall()
    items = [InitiativeSummary(**_summary(conn, r)) for r in rows]
    return SearchResult(total_matches=total, returned=len(items), initiatives=items)


def get_initiative(conn: sqlite3.Connection, ini_id: int) -> InitiativeDetail:
    row = _get_row(conn, ini_id)
    deputies = [
        f"{r['name']} ({r['party']})" if r["party"] else r["name"]
        for r in conn.execute("SELECT name, party FROM initiative_deputies WHERE ini_id = ? ORDER BY rowid", (ini_id,))
    ]
    t = conn.execute("SELECT * FROM initiative_topics WHERE ini_id = ?", (ini_id,)).fetchone()
    return InitiativeDetail(
        **_summary(conn, row),
        type_code=row["type_code"],
        author_other=row["author_other"],
        deputies=deputies,
        topic=Topic(cmp_code=t["cmp_code"], cmp_label=t["cmp_label"], prob=t["prob"]) if t else None,
        votes=_load_votes(conn, ini_id),
    )


def get_votes(
    conn: sqlite3.Connection, ini_id: int, party: str | None = None, include_procedural: bool = False
) -> InitiativeVotes:
    row = _get_row(conn, ini_id)
    votes = _load_votes(conn, ini_id, include_procedural=include_procedural)
    if party:
        code = resolve_party(conn, party)
        votes = [
            v.model_copy(
                update={
                    "positions": {k: p for k, p in v.positions.items() if k == code},
                    "dissents": [d for d in v.dissents if d.party == code],
                }
            )
            for v in votes
        ]
    return InitiativeVotes(ini_id=ini_id, title=row["title"], votes=votes)


def party_voting_record(
    conn: sqlite3.Connection,
    party: str,
    legislature: str | int | None = None,
    query: str | None = None,
    position: str | None = None,
    phase: Phase = "main",
    limit: int = 20,
) -> PartyVotingRecord:
    code = resolve_party(conn, party)
    where = ["p.actor = ?", _phase_sql(phase)]
    params: list = [code]
    if legislature:
        where.append("i.legislature = ?")
        params.append(_leg(legislature))
    if query:
        where.append("i.ini_id IN (SELECT rowid FROM initiatives_fts WHERE initiatives_fts MATCH ?)")
        params.append(fts_query(query))
    base = (
        "FROM votes v JOIN initiatives i ON i.ini_id = v.ini_id "
        "JOIN vote_positions p ON p.vote = v.id WHERE " + " AND ".join(where)
    )
    counts = {pos: 0 for pos in (*POSITIONS, "absent")}
    for r in conn.execute(f"SELECT p.position, COUNT(*) {base} GROUP BY p.position", params):
        counts[r[0]] = r[1]
    if position:
        if position not in counts:
            raise QueryError("position must be one of favour, against, abstention, absent.")
        base += " AND p.position = ?"
        params.append(position)
    limit = max(1, min(int(limit), MAX_LIMIT))
    rows = conn.execute(
        f"SELECT i.ini_id, i.legislature, i.type, i.title, v.date, v.phase, v.result, p.position {base} "
        "ORDER BY v.date DESC, v.id DESC LIMIT ?",
        [*params, limit],
    ).fetchall()
    votes = [PartyVote(**dict(r)) for r in rows]
    return PartyVotingRecord(
        party=code, total_votes=sum(counts.values()), counts=counts, returned=len(votes), votes=votes
    )


def voting_agreement(
    conn: sqlite3.Connection,
    party_a: str,
    party_b: str,
    legislature: str | int | None = None,
    topic: str | None = None,
    cmp_code: int | None = None,
    phase: Phase = "main",
) -> AgreementResult:
    a, b = resolve_party(conn, party_a), resolve_party(conn, party_b)
    if a == b:
        raise QueryError("party_a and party_b must be different.")
    leg = _leg(legislature) if legislature else None

    filters, params = [_phase_sql(phase)], []
    if leg:
        filters.append("i.legislature = ?")
        params.append(leg)
    if topic:
        filters.append("i.ini_id IN (SELECT rowid FROM initiatives_fts WHERE initiatives_fts MATCH ?)")
        params.append(fts_query(topic))
    if cmp_code is not None:
        if conn.execute("SELECT COUNT(*) FROM initiative_topics").fetchone()[0] == 0:
            raise QueryError("No CMP topics loaded. Run `pt-parliament ingest ... --topics <csv>` to enable cmp_code.")
        filters.append("i.ini_id IN (SELECT ini_id FROM initiative_topics WHERE cmp_code = ?)")
        params.append(int(cmp_code))
    where = " AND ".join(filters)

    rows = conn.execute(
        f"""
        SELECT v.ini_id, i.title, i.legislature, v.date, pa.position AS pos_a, pb.position AS pos_b
        FROM votes v
        JOIN initiatives i ON i.ini_id = v.ini_id
        JOIN vote_positions pa ON pa.vote = v.id AND pa.actor = ?
        JOIN vote_positions pb ON pb.vote = v.id AND pb.actor = ?
        WHERE pa.position != 'absent' AND pb.position != 'absent' AND {where}
        ORDER BY v.date DESC, v.id DESC
        """,
        [a, b, *params],
    ).fetchall()

    n_unanimous = conn.execute(
        f"""SELECT COUNT(*) FROM votes v JOIN initiatives i ON i.ini_id = v.ini_id
            WHERE v.unanimous = 1 AND NOT EXISTS (SELECT 1 FROM vote_positions p WHERE p.vote = v.id)
            AND {where}""",
        params,
    ).fetchone()[0]

    matrix = {pa: {pb: 0 for pb in POSITIONS} for pa in POSITIONS}
    per_leg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    disagreements = []
    for r in rows:
        matrix[r["pos_a"]][r["pos_b"]] += 1
        per_leg[r["legislature"]][0] += 1
        if r["pos_a"] == r["pos_b"]:
            per_leg[r["legislature"]][1] += 1
        else:
            disagreements.append(r)

    n = len(rows)
    n_agree = sum(matrix[p][p] for p in POSITIONS)
    n_opposed = matrix["favour"]["against"] + matrix["against"]["favour"]
    opposed_first = sorted(disagreements, key=lambda r: {r["pos_a"], r["pos_b"]} != {"favour", "against"})

    return AgreementResult(
        party_a=a,
        party_b=b,
        legislature=leg,
        topic=topic,
        cmp_code=cmp_code,
        phase=phase,
        n_votes=n,
        n_agree=n_agree,
        agreement_rate=round(n_agree / n, 3) if n else None,
        n_opposed=n_opposed,
        opposition_rate=round(n_opposed / n, 3) if n else None,
        matrix=matrix,
        n_unanimous_excluded=n_unanimous,
        by_legislature=[
            LegislatureAgreement(legislature=k, n_votes=v[0], agreement_rate=round(v[1] / v[0], 3))
            for k, v in sorted(per_leg.items(), key=lambda kv: _leg_number(kv[0]))
        ],
        example_disagreements=[
            Disagreement(
                ini_id=r["ini_id"], title=r["title"], date=r["date"], position_a=r["pos_a"], position_b=r["pos_b"]
            )
            for r in opposed_first[:5]
        ],
    )


def _leg_number(leg: str) -> int:
    return roman_to_int(leg)


# --------------------------------------------------------------------------- resources


def list_legislatures(conn: sqlite3.Connection) -> list[LegislatureInfo]:
    rows = conn.execute(
        """
        SELECT l.legislature, l.start_date, l.end_date,
               (SELECT COUNT(*) FROM initiatives i WHERE i.legislature = l.legislature) AS n_initiatives,
               (SELECT COUNT(*) FROM votes v JOIN initiatives i ON i.ini_id = v.ini_id
                 WHERE i.legislature = l.legislature) AS n_votes
        FROM legislatures l ORDER BY l.number
        """
    ).fetchall()
    return [LegislatureInfo(**dict(r)) for r in rows]


def list_parties(conn: sqlite3.Connection) -> list[PartyInfo]:
    rows = conn.execute(
        """
        SELECT p.actor, COUNT(*) AS n_votes, group_concat(DISTINCT i.legislature) AS legs
        FROM vote_positions p JOIN votes v ON v.id = p.vote JOIN initiatives i ON i.ini_id = v.ini_id
        GROUP BY p.actor ORDER BY n_votes DESC
        """
    ).fetchall()
    out = []
    for r in rows:
        legs = sorted(set((r["legs"] or "").split(",")) - {""}, key=_leg_number)
        name = PARTY_NAMES.get(r["actor"]) or ("Non-inscribed deputy" if "Ninsc" in r["actor"] else None)
        out.append(PartyInfo(code=r["actor"], name=name, n_votes=r["n_votes"], legislatures=legs))
    if conn.execute("SELECT 1 FROM initiative_authors WHERE party = ? LIMIT 1", (GOVERNMENT,)).fetchone():
        out.append(
            PartyInfo(code=GOVERNMENT, name="Government (author of Propostas de Lei)", n_votes=0, legislatures=[])
        )
    return out


def search_text(
    conn: sqlite3.Connection,
    index,
    query: str,
    *,
    legislature: str | None = None,
    party: str | None = None,
    method: str = "hybrid",
    limit: int = 10,
) -> TextSearchResult:
    """Search the full text of initiatives (see rag.TextIndex)."""
    if not query or not query.strip():
        raise QueryError("Empty search query.")
    if not index.available:
        raise QueryError(
            "No full-text index in this database. Run `pt-parliament ingest-texts` and `pt-parliament index` "
            "(see README), or use search_initiatives to search titles."
        )
    allowed = None
    if legislature or party:
        sql, args = "SELECT i.ini_id FROM initiatives i WHERE 1=1", []
        if legislature:
            sql += " AND i.legislature = ?"
            args.append(_leg(legislature))
        if party:
            sql += " AND i.ini_id IN (SELECT ini_id FROM initiative_authors WHERE party = ?)"
            args.append(resolve_party(conn, party))
        allowed = {r[0] for r in conn.execute(sql, args)}
    used, hits = index.search(query, method=method, allowed=allowed, limit=limit)
    out = []
    for ini_id, chunk_id, score in hits:
        chunk = conn.execute("SELECT seq, text FROM chunks WHERE id = ?", (chunk_id,)).fetchone()
        out.append(
            PassageMatch(
                **_summary(conn, _get_row(conn, ini_id)),
                passage=chunk["text"],
                passage_index=chunk["seq"],
                score=round(score, 5),
            )
        )
    return TextSearchResult(method=used, returned=len(out), initiatives=out)
