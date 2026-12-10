"""Parse the Portuguese Parliament open-data JSON (Iniciativas<LEG>_json.txt).

Adapted from the extraction notebooks used in my PhD pipeline. Works with both
the current list-based JSON and the older wrapped format
(``ArrayOfPt_gov_ar_objectos_iniciativas_DetalhePesquisaIniciativasOut``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TAG_RE = re.compile(r"<[^>]+>")
BR_RE = re.compile(r"<br\s*/?>", re.I)
SECTION_RE = re.compile(r"^\s*(A\s*Favor|Contra|Absten[çc][ãa]o|Aus[êe]ncias?)\s*:\s*(.*)$", re.I)
# "5-PS": five PS deputies voted differently from their group
COUNT_DISSENT_RE = re.compile(r"^(\d+)\s*-\s*(.+)$")
# "Filipe Neto Brandão (PS)" or "Joacine Katar Moreira (Ninsc)"
NAMED_RE = re.compile(r"^(.+?)\s*\(([^)]+)\)$")

POSITIONS = ("favour", "against", "abstention", "absent")

# Votes on procedural requests (postponements, committee referrals, ...) are not
# votes on the substance of an initiative and are excluded from party statistics.
PROCEDURAL_PREFIXES = ("requerimento", "recurso", "processo de urgência", "parecer", "baixa comiss")

# Order of preference when choosing the one "main" vote of an initiative.
MAIN_PHASE_PRIORITY = (
    "votação final global",
    "votação global",
    "votação final",
    "votação deliberação",
    "votação na generalidade",
)


def as_list(x: Any) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def g(d: Any, *keys: str, default: Any = None) -> Any:
    """Return the first key present in ``d`` (handles camelCase/PascalCase variants)."""
    if not isinstance(d, dict):
        return default
    for key in keys:
        if key in d:
            return d[key]
    return default


def get_items(data: Any) -> list[dict]:
    """Return the list of initiatives from either JSON layout."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return as_list(
            data.get("ArrayOfPt_gov_ar_objectos_iniciativas_DetalhePesquisaIniciativasOut", {}).get(
                "pt_gov_ar_objectos_iniciativas_DetalhePesquisaIniciativasOut", []
            )
        )
    raise TypeError(f"Unexpected JSON root type: {type(data)}")


# --------------------------------------------------------------------------- authors


def extract_authors(it: dict) -> dict:
    deputies: list[dict] = []
    dep_auth = g(it, "iniAutorDeputados", "IniAutorDeputados")
    if isinstance(dep_auth, dict):
        dep_auth = g(
            dep_auth,
            "pt_gov_ar_objectos_iniciativas_AutoresDeputadosOut",
            "Pt_gov_ar_objectos_iniciativas_AutoresDeputadosOut",
        )
    for dep in as_list(dep_auth):
        if isinstance(dep, dict):
            deputies.append(
                {
                    "deputy_id": _to_int(g(dep, "idCadastro", "IdCadastro")),
                    "name": g(dep, "nome", "Nome"),
                    "party": g(dep, "GP", "gp"),
                }
            )

    groups: list[str] = []
    gp_auth = g(it, "iniAutorGruposParlamentares", "IniAutorGruposParlamentares")
    if isinstance(gp_auth, dict):
        gp_auth = g(
            gp_auth,
            "pt_gov_ar_objectos_AutoresGruposParlamentaresOut",
            "Pt_gov_ar_objectos_AutoresGruposParlamentaresOut",
        )
    for gp in as_list(gp_auth):
        name = g(gp, "GP", "gp", "Sigla", "sigla") if isinstance(gp, dict) else gp
        if isinstance(name, str) and name.strip() and name.strip() not in groups:
            groups.append(name.strip())

    other = g(it, "iniAutorOutros", "IniAutorOutros")
    other_name = None
    if isinstance(other, dict):
        other_name = g(other, "nome", "Nome") or g(other, "sigla", "Sigla") or g(other, "iniAutorComissao")
    elif isinstance(other, str) and other.strip():
        other_name = other.strip()

    return {"deputies": deputies, "groups": groups, "other": other_name}


# --------------------------------------------------------------------------- votes


@dataclass
class ParsedVoteDetail:
    """Positions of each actor in one vote.

    ``positions`` maps an actor (party code such as ``PS``, or a non-inscribed
    deputy such as ``Joacine Katar Moreira (Ninsc)``) to its position.
    ``dissents`` lists deputies who voted differently from their group.
    """

    positions: dict[str, str] = field(default_factory=dict)
    dissents: list[dict] = field(default_factory=list)


def _normalise_section(label: str) -> str:
    label = label.lower().replace(" ", "")
    if label.startswith("afavor"):
        return "favour"
    if label.startswith("contra"):
        return "against"
    if label.startswith("absten"):
        return "abstention"
    return "absent"


def parse_vote_detail(detail_html: str | None) -> ParsedVoteDetail:
    """Parse the ``detalhe`` HTML of a vote.

    Example input::

        A Favor: <I>PSD</I>, <I> CH</I><BR>Contra:<I>PCP</I>, <I> 2-PS</I><BR>Abstenção:<I>JPP</I>
    """
    out = ParsedVoteDetail()
    if not detail_html or not isinstance(detail_html, str):
        return out

    for raw_line in BR_RE.split(detail_html):
        line = TAG_RE.sub("", raw_line).replace("\xa0", " ")
        line = re.sub(r"\s+", " ", line).strip()
        m = SECTION_RE.match(line)
        if not m:
            continue
        position = _normalise_section(m.group(1))
        for token in (t.strip() for t in m.group(2).split(",")):
            if not token:
                continue
            count = COUNT_DISSENT_RE.match(token)
            named = NAMED_RE.match(token)
            if count:
                out.dissents.append(
                    {
                        "party": count.group(2).strip(),
                        "deputy": None,
                        "n_deputies": int(count.group(1)),
                        "position": position,
                    }
                )
            elif named and named.group(2).strip().lower() != "ninsc":
                out.dissents.append(
                    {
                        "party": named.group(2).strip(),
                        "deputy": named.group(1).strip(),
                        "n_deputies": 1,
                        "position": position,
                    }
                )
            else:
                # party code, or a non-inscribed deputy kept as an actor of their own
                out.positions.setdefault(token, position)

    # Roll-call votes list every group as counts ("86-PSD, 59-CH"). A party that only
    # appears as counts takes the position of its largest count; smaller counts stay dissents.
    count_only = {d["party"] for d in out.dissents if d["deputy"] is None} - set(out.positions)
    for party in sorted(count_only):
        rows = [d for d in out.dissents if d["party"] == party and d["deputy"] is None]
        majority = max(rows, key=lambda d: d["n_deputies"])
        out.positions[party] = majority["position"]
        out.dissents.remove(majority)
    return out


# "Votação do parecer recurso de admissibilidade" is still a procedural vote:
# drop a leading "votação do/da/de" before checking the prefix.
_VOTE_LEAD_RE = re.compile(r"^vota[çc][ãa]o\s+(?:d[oae]s?\s+)?")


def is_procedural(phase: str | None) -> bool:
    text = (phase or "").strip().lower()
    return text.startswith(PROCEDURAL_PREFIXES) or _VOTE_LEAD_RE.sub("", text).startswith(PROCEDURAL_PREFIXES)


def extract_votes(it: dict) -> list[dict]:
    """Return every vote attached to an initiative's events, in event order."""
    events = g(it, "iniEventos", "IniEventos")
    if isinstance(events, dict):
        events = g(events, "pt_gov_ar_objectos_iniciativas_EventosOut", "Pt_gov_ar_objectos_iniciativas_EventosOut")

    votes = []
    for ev in as_list(events):
        if not isinstance(ev, dict):
            continue
        phase = (g(ev, "fase", "Fase") or "").strip()
        block = g(ev, "votacao", "Votacao")
        if isinstance(block, dict):
            block = g(block, "pt_gov_ar_objectos_VotacaoOut", "Pt_gov_ar_objectos_VotacaoOut")
        for v in as_list(block):
            if not isinstance(v, dict):
                continue
            detail = g(v, "detalhe", "Detalhe")
            parsed = parse_vote_detail(detail)
            unanime = g(v, "unanime", "Unanime")
            votes.append(
                {
                    "vote_id": _to_int(g(v, "id", "Id")),
                    "date": g(v, "data", "Data") or g(ev, "dataFase", "DataFase"),
                    "phase": phase,
                    "phase_code": g(ev, "codigoFase", "CodigoFase"),
                    "result": g(v, "resultado", "Resultado"),
                    "unanimous": bool(unanime) and str(unanime).lower().startswith("unan"),
                    "description": g(v, "descricao", "Descricao"),
                    "detail_raw": detail,
                    "procedural": is_procedural(phase),
                    "positions": parsed.positions,
                    "dissents": parsed.dissents,
                }
            )
    return votes


def choose_main_vote(votes: list[dict]) -> dict | None:
    """Pick the vote that best represents the initiative's fate.

    Preference: final global vote > global/final vote > deliberation vote >
    vote on the general principles (generalidade) > the last substantive vote.
    """
    substantive = [v for v in votes if not v["procedural"] and v["result"]]
    if not substantive:
        return None
    for wanted in MAIN_PHASE_PRIORITY:
        matches = [v for v in substantive if v["phase"].lower() == wanted]
        if matches:
            return matches[-1]
    return substantive[-1]


def entry_date(it: dict) -> str | None:
    """Date the initiative entered Parliament (event 'Entrada'), else earliest event."""
    dates = []
    for ev in as_list(g(it, "iniEventos", "IniEventos")):
        if not isinstance(ev, dict):
            continue
        d = g(ev, "dataFase", "DataFase")
        if (g(ev, "fase", "Fase") or "").strip().lower() == "entrada" and d:
            return d
        if d:
            dates.append(d)
    return min(dates) if dates else None


def _to_int(x: Any) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None
