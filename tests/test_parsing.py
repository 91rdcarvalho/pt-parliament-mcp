from pt_parliament_mcp import parsing as P

DETAIL = (
    "A Favor: <I>PSD</I>, <I> CH</I>, <I> 2-PS</I><BR>Contra:<I>PS</I>, <I> Rui Reis (PSD)</I>"
    "<BR>Abstenção:<I>L</I>, <I> Joacine Katar Moreira (Ninsc)</I><BR>Ausência:<I>PEV</I>"
)


def test_parse_vote_detail_positions():
    out = P.parse_vote_detail(DETAIL)
    assert out.positions == {
        "PSD": "favour",
        "CH": "favour",
        "PS": "against",
        "L": "abstention",
        "Joacine Katar Moreira (Ninsc)": "abstention",
        "PEV": "absent",
    }


def test_parse_vote_detail_dissents():
    out = P.parse_vote_detail(DETAIL)
    assert {"party": "PS", "deputy": None, "n_deputies": 2, "position": "favour"} in out.dissents
    assert {"party": "PSD", "deputy": "Rui Reis", "n_deputies": 1, "position": "against"} in out.dissents


def test_parse_roll_call_vote():
    # roll-call votes give counts per group instead of group names
    out = P.parse_vote_detail(
        "A Favor: <I>86-PSD</I>, <I> 59-CH</I>, <I> 2-PS</I><BR>Contra:<I>54-PS</I>, <I> 1-BE</I>"
    )
    assert out.positions == {"PSD": "favour", "CH": "favour", "PS": "against", "BE": "against"}
    assert out.dissents == [{"party": "PS", "deputy": None, "n_deputies": 2, "position": "favour"}]


def test_parse_vote_detail_empty():
    assert P.parse_vote_detail(None).positions == {}
    assert P.parse_vote_detail("").positions == {}


def test_get_items_old_wrapped_format():
    wrapped = {
        "ArrayOfPt_gov_ar_objectos_iniciativas_DetalhePesquisaIniciativasOut": {
            "pt_gov_ar_objectos_iniciativas_DetalhePesquisaIniciativasOut": {"iniId": "1"}
        }
    }
    assert P.get_items(wrapped) == [{"iniId": "1"}]
    assert P.get_items([{"IniId": "2"}]) == [{"IniId": "2"}]


def test_extract_authors_camel_and_pascal_case():
    it = {
        "iniAutorDeputados": {
            "pt_gov_ar_objectos_iniciativas_AutoresDeputadosOut": [{"idCadastro": "7", "nome": "Ana", "GP": "BE"}]
        },
        "IniAutorGruposParlamentares": [{"GP": "BE"}, {"GP": "BE"}],
        "IniAutorOutros": {"nome": "Grupos Parlamentares"},
    }
    a = P.extract_authors(it)
    assert a["deputies"] == [{"deputy_id": 7, "name": "Ana", "party": "BE"}]
    assert a["groups"] == ["BE"]
    assert a["other"] == "Grupos Parlamentares"


def test_procedural_and_main_vote():
    votes = [
        {"phase": "Votação na generalidade", "procedural": False, "result": "Aprovado"},
        {"phase": "Requerimento dispensa redação final", "procedural": True, "result": "Aprovado"},
        {"phase": "Votação final global", "procedural": False, "result": "Aprovado"},
    ]
    assert P.is_procedural("Requerimento Baixa Comissão sem Votação (Generalidade)")
    assert not P.is_procedural("Votação final global")
    assert P.is_procedural("Votação do parecer recurso de admissibilidade")
    assert P.is_procedural("Votação do recurso da decisão do PAR")
    assert not P.is_procedural("Votação Deliberação")
    assert P.choose_main_vote(votes) is votes[2]
    assert P.choose_main_vote(votes[:2]) is votes[0]
    assert P.choose_main_vote([votes[1]]) is None
