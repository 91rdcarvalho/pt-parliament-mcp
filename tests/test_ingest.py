from pt_parliament_mcp.ingest import build_database
from tests.conftest import FIXTURES


def test_counts(conn):
    n = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    assert n("SELECT COUNT(*) FROM initiatives") == 6
    assert n("SELECT COUNT(*) FROM votes") == 8
    assert n("SELECT COUNT(*) FROM votes WHERE procedural = 1") == 1
    assert n("SELECT COUNT(*) FROM initiative_topics") == 4  # row for unknown ini_id 9999 skipped


def test_main_vote_is_final_global(conn):
    row = conn.execute(
        "SELECT v.phase, i.main_result FROM initiatives i JOIN votes v ON v.id = i.main_vote WHERE i.ini_id = 1001"
    ).fetchone()
    assert row["phase"] == "Votação final global"
    assert row["main_result"] == "Aprovado"


def test_initiative_without_votes(conn):
    row = conn.execute("SELECT main_vote, main_result, entry_date FROM initiatives WHERE ini_id = 1005").fetchone()
    assert row["main_vote"] is None and row["main_result"] is None
    assert row["entry_date"] == "2023-09-01"


def test_legislature_official_dates(conn):
    row = conn.execute("SELECT start_date, end_date FROM legislatures WHERE legislature = 'XV'").fetchone()
    assert tuple(row) == ("2022-03-29", "2024-03-25")


def test_government_is_author(conn):
    assert conn.execute("SELECT party FROM initiative_authors WHERE ini_id = 1003").fetchone()[0] == "Governo"


def test_ingest_is_idempotent(tmp_path):
    db = tmp_path / "x.db"
    build_database([FIXTURES / "mini_initiatives.json"], db)
    totals = build_database([FIXTURES / "mini_initiatives.json"], db)
    import sqlite3

    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM initiatives").fetchone()[0] == 6
    assert c.execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 8
    assert c.execute("SELECT COUNT(*) FROM vote_positions WHERE vote NOT IN (SELECT id FROM votes)").fetchone()[0] == 0
    assert totals["initiatives"] == 6
