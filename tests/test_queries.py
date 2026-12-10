import pytest

from pt_parliament_mcp import queries as Q

# ------------------------------------------------------------------ search


def test_search_accent_insensitive_prefix(conn):
    r = Q.search_initiatives(conn, query="habitacao")
    assert {i.ini_id for i in r.initiatives} == {1001, 1002, 2001}


def test_search_or(conn):
    r = Q.search_initiatives(conn, query="orçamento OR animais")
    assert {i.ini_id for i in r.initiatives} == {1003, 1005}


def test_search_filters(conn):
    assert [i.ini_id for i in Q.search_initiatives(conn, query="habitação", legislature="XVI").initiatives] == [2001]
    assert [i.ini_id for i in Q.search_initiatives(conn, party="Bloco").initiatives] == [1001, 1004]
    assert [i.ini_id for i in Q.search_initiatives(conn, party="Governo").initiatives] == [1003]
    assert {i.ini_id for i in Q.search_initiatives(conn, ini_type="projeto de resolucao").initiatives} == {1002}
    assert {i.ini_id for i in Q.search_initiatives(conn, result="rejeitado").initiatives} == {1002, 2001}
    r = Q.search_initiatives(conn, date_from="2023-01-01", date_to="2023-12-31")
    assert [i.ini_id for i in r.initiatives] == [1005, 1002, 1001]  # newest first


def test_search_limit_and_total(conn):
    r = Q.search_initiatives(conn, limit=2)
    assert r.total_matches == 6 and r.returned == 2


def test_search_unknown_party(conn):
    with pytest.raises(Q.QueryError, match="Unknown party"):
        Q.search_initiatives(conn, party="Partido Pirata")


def test_fts_query_is_safe():
    assert Q.fts_query('lei "da" nacionalidade') == '("lei" "nacionalidade"*)'
    with pytest.raises(Q.QueryError):
        Q.fts_query("   ")


# ------------------------------------------------------------------ initiative / votes


def test_get_initiative(conn):
    d = Q.get_initiative(conn, 1001)
    assert d.authors == ["BE"]
    assert d.deputies == ["Ana Andrade (BE)", "Bruno Barros (BE)"]
    assert d.topic.cmp_code == 504
    assert [v.phase for v in d.votes] == [
        "Votação na generalidade",
        "Requerimento dispensa redação final",
        "Votação final global",
    ]
    assert [v.is_main for v in d.votes] == [False, False, True]


def test_get_initiative_missing(conn):
    with pytest.raises(Q.QueryError, match="No initiative"):
        Q.get_initiative(conn, 42)


def test_get_votes_excludes_procedural_by_default(conn):
    v = Q.get_votes(conn, 1001)
    assert len(v.votes) == 2
    final = v.votes[-1]
    assert final.positions == {
        "PS": "favour",
        "BE": "favour",
        "L": "favour",
        "PSD": "against",
        "CH": "against",
        "IL": "against",
    }
    assert final.dissents[0].party == "PSD" and final.dissents[0].n_deputies == 2
    assert len(Q.get_votes(conn, 1001, include_procedural=True).votes) == 3


def test_get_votes_single_party(conn):
    v = Q.get_votes(conn, 1001, party="Partido Social Democrata")
    assert [x.positions for x in v.votes] == [{"PSD": "against"}, {"PSD": "against"}]
    assert v.votes[1].dissents[0].n_deputies == 2


def test_unanimous_vote_has_no_positions(conn):
    v = Q.get_votes(conn, 1004).votes[0]
    assert v.unanimous and v.positions == {}


def test_party_voting_record(conn):
    r = Q.party_voting_record(conn, "PS")
    assert r.counts == {"favour": 2, "against": 2, "abstention": 0, "absent": 0}
    assert [v.ini_id for v in r.votes] == [2001, 1001, 1002, 1003]
    r = Q.party_voting_record(conn, "PS", position="against", legislature="XV")
    assert [v.ini_id for v in r.votes] == [1002]
    r = Q.party_voting_record(conn, "Joacine", phase="all")
    assert r.counts["abstention"] == 1 and r.counts["absent"] == 1


# ------------------------------------------------------------------ agreement


def test_agreement_ps_be(conn):
    a = Q.voting_agreement(conn, "PS", "BE")
    # main votes: 1001 favour/favour, 1002 against/abstention, 1003 favour/against, 2001 against/against
    assert (a.n_votes, a.n_agree, a.n_opposed) == (4, 2, 1)
    assert a.agreement_rate == 0.5 and a.opposition_rate == 0.25
    assert a.n_unanimous_excluded == 1  # 1004
    assert a.matrix["favour"]["against"] == 1
    assert [(x.legislature, x.n_votes) for x in a.by_legislature] == [("XV", 3), ("XVI", 1)]
    assert a.example_disagreements[0].ini_id == 1003  # opposed votes listed first


def test_agreement_filters(conn):
    assert Q.voting_agreement(conn, "PS", "BE", legislature="XV").n_votes == 3
    assert Q.voting_agreement(conn, "PS", "BE", topic="habitação").n_agree == 2
    assert Q.voting_agreement(conn, "PS", "BE", cmp_code=504).n_votes == 3
    a = Q.voting_agreement(conn, "PS", "BE", phase="all")
    assert a.n_votes == 6  # every non-procedural vote with both positions


def test_agreement_ps_psd(conn):
    a = Q.voting_agreement(conn, "PS", "PSD")
    assert (a.n_votes, a.n_agree, a.n_opposed) == (4, 0, 3)


def test_agreement_same_party_rejected(conn):
    with pytest.raises(Q.QueryError):
        Q.voting_agreement(conn, "PS", "Partido Socialista")


# ------------------------------------------------------------------ resources


def test_list_legislatures(conn):
    legs = Q.list_legislatures(conn)
    assert [(x.legislature, x.n_initiatives, x.n_votes) for x in legs] == [("XV", 5, 7), ("XVI", 1, 1)]


def test_list_parties(conn):
    codes = {p.code: p for p in Q.list_parties(conn)}
    assert codes["PS"].name == "Partido Socialista"
    assert codes["PCP"].legislatures == ["XVI"]
    assert codes["Joacine Katar Moreira (Ninsc)"].name == "Non-inscribed deputy"
    assert "Governo" in codes
