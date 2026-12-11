"""MCP server exposing Portuguese Parliament initiatives and votes.

Built on the official MCP Python SDK (``MCPServer``, the v2 name of FastMCP).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from . import queries as Q
from .db import connect, db_path_from_env
from .models import (
    AgreementResult,
    InitiativeDetail,
    InitiativeVotes,
    PartyVotingRecord,
    SearchResult,
    TextSearchResult,
)
from .rag import Embedder, TextIndex

INSTRUCTIONS = """\
Data on legislative initiatives and plenary votes of the Portuguese Parliament
(Assembleia da República), from the official open data. Titles are in Portuguese:
search with Portuguese keywords (e.g. 'habitação', 'nacionalidade', 'eutanásia').
Party codes: PS, PSD, CH (Chega), IL, BE, PCP, L (Livre), PAN, CDS-PP, PEV, JPP.
Legislatures are Roman numerals (XIV = 2019-2022, XV = 2022-2024, XVI = 2024-2025, XVII = 2025-).
The official XIV data starts at its 2nd session (September 2020); say so when XIV matters.
Typical flow: search_initiatives (titles) or search_text (full text, for questions about
content) -> get_initiative / get_votes; voting_agreement for party comparisons.
Quote search_text passages as evidence. Always cite ini_id and say which vote phase the statistics use.
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Leg = Annotated[str | None, Field(description="Legislature, e.g. 'XVII' or '17'. Omit for all.")]
PhaseArg = Annotated[
    Literal["main", "final", "generalidade", "all"],
    Field(
        description="Which votes to use: 'main' = one decisive vote per initiative (final global vote if it "
        "exists, else generalidade); 'final' = final global votes; 'generalidade' = votes on general "
        "principles; 'all' = every non-procedural vote."
    ),
]


def create_server(db_path: str | Path | None = None, embedder: Embedder | None = None) -> MCPServer:
    path = Path(db_path) if db_path else db_path_from_env()
    _conn: list[sqlite3.Connection] = []

    def conn() -> sqlite3.Connection:
        if not _conn:
            try:
                _conn.append(Q.prepare(connect(path, read_only=True)))
            except FileNotFoundError as e:
                raise ToolError(str(e)) from e
        return _conn[0]

    _index: list[TextIndex] = []

    def text_index() -> TextIndex:
        if not _index:
            _index.append(TextIndex(conn(), embedder))
        return _index[0]

    def run(fn, *args, **kwargs):
        try:
            return fn(conn(), *args, **kwargs)
        except Q.QueryError as e:
            raise ToolError(str(e)) from e

    mcp = MCPServer("pt-parliament", instructions=INSTRUCTIONS, version=__version__)

    # ------------------------------------------------------------------ tools

    @mcp.tool(annotations=READ_ONLY)
    def search_initiatives(
        query: Annotated[
            str | None,
            Field(
                description="Keywords in Portuguese, matched against titles (accent-insensitive, prefix match). Use 'OR' between alternatives."
            ),
        ] = None,
        party: Annotated[
            str | None,
            Field(description="Authoring parliamentary group (code or name), or 'Governo' for government bills."),
        ] = None,
        legislature: Leg = None,
        ini_type: Annotated[
            str | None,
            Field(description="Initiative type, e.g. 'Projeto de Lei', 'Proposta de Lei', 'Projeto de Resolução'."),
        ] = None,
        date_from: Annotated[str | None, Field(description="Earliest entry date, YYYY-MM-DD.")] = None,
        date_to: Annotated[str | None, Field(description="Latest entry date, YYYY-MM-DD.")] = None,
        result: Annotated[str | None, Field(description="Outcome of the main vote: 'Aprovado', 'Rejeitado'.")] = None,
        limit: Annotated[int, Field(ge=1, le=50, description="Max results (1-50).")] = 10,
    ) -> SearchResult:
        """Search legislative initiatives (bills, resolutions...) by keywords, author party, legislature, type, dates and outcome.

        Returns matching initiatives with ini_id, title, authors and main vote result,
        best matches first when a query is given, otherwise newest first.
        """
        return run(
            Q.search_initiatives,
            query=query,
            party=party,
            legislature=legislature,
            ini_type=ini_type,
            date_from=date_from,
            date_to=date_to,
            result=result,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY)
    def search_text(
        query: Annotated[
            str,
            Field(
                description="What the initiative says, as a question or phrase (Portuguese works best), e.g. "
                "'limitar o alojamento local em zonas de pressão urbanística'."
            ),
        ],
        legislature: Leg = None,
        party: Annotated[str | None, Field(description="Authoring parliamentary group (code or name).")] = None,
        method: Annotated[
            Literal["hybrid", "keyword", "semantic"],
            Field(description="'hybrid' (default) fuses keyword (BM25) and embedding rankings."),
        ] = "hybrid",
        limit: Annotated[int, Field(ge=1, le=30, description="Max initiatives (1-30).")] = 8,
    ) -> TextSearchResult:
        """Search the full text of initiatives, not just titles, and return the best-matching passage of each.

        Use it when the question is about what initiatives propose or argue, or when title
        keywords are not enough. Each result includes ini_id, title, authors, main vote result
        and the passage to quote.
        """
        return run(Q.search_text, text_index(), query, legislature=legislature, party=party, method=method, limit=limit)

    @mcp.tool(annotations=READ_ONLY)
    def get_initiative(
        ini_id: Annotated[int, Field(description="Initiative id (ini_id) from search results.")],
    ) -> InitiativeDetail:
        """Get full details of one initiative: title, type, authors and deputies, link to the text, CMP topic, and every vote."""
        return run(Q.get_initiative, ini_id)

    @mcp.tool(annotations=READ_ONLY)
    def get_votes(
        ini_id: Annotated[int, Field(description="Initiative id (ini_id).")],
        party: Annotated[str | None, Field(description="Only show this party's position.")] = None,
        include_procedural: Annotated[bool, Field(description="Also include votes on procedural requests.")] = False,
    ) -> InitiativeVotes:
        """Get how each party voted on an initiative (favour / against / abstention / absent), per vote phase, including dissenting deputies."""
        return run(Q.get_votes, ini_id, party=party, include_procedural=include_procedural)

    @mcp.tool(annotations=READ_ONLY)
    def party_voting_record(
        party: Annotated[str, Field(description="Party code or name, e.g. 'PS', 'Livre'.")],
        legislature: Leg = None,
        query: Annotated[str | None, Field(description="Only initiatives whose title matches these keywords.")] = None,
        position: Annotated[
            Literal["favour", "against", "abstention", "absent"] | None,
            Field(description="Only votes where the party took this position."),
        ] = None,
        phase: PhaseArg = "main",
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> PartyVotingRecord:
        """Get one party's voting record: counts by position and the most recent votes, optionally filtered by legislature and topic keywords."""
        return run(
            Q.party_voting_record,
            party,
            legislature=legislature,
            query=query,
            position=position,
            phase=phase,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY)
    def voting_agreement(
        party_a: Annotated[str, Field(description="First party (code or name).")],
        party_b: Annotated[str, Field(description="Second party (code or name).")],
        legislature: Leg = None,
        topic: Annotated[
            str | None,
            Field(
                description="Restrict to initiatives whose title matches these Portuguese keywords, e.g. 'habitação'."
            ),
        ] = None,
        cmp_code: Annotated[
            int | None,
            Field(
                description="Restrict to a Manifesto Project (CMP) category code, e.g. 504 (Welfare State Expansion). Requires topics to be loaded."
            ),
        ] = None,
        phase: PhaseArg = "main",
    ) -> AgreementResult:
        """Measure how often two parties vote the same way: agreement rate, opposition rate (one favour, other against), a 3x3 position matrix, per-legislature rates and example disagreements."""
        return run(
            Q.voting_agreement, party_a, party_b, legislature=legislature, topic=topic, cmp_code=cmp_code, phase=phase
        )

    # ------------------------------------------------------------------ resources

    @mcp.resource(
        "parliament://legislatures",
        name="legislatures",
        mime_type="application/json",
        description="Legislatures in the database with dates and counts of initiatives and votes.",
    )
    def legislatures() -> str:
        return json.dumps([x.model_dump() for x in run(Q.list_legislatures)], ensure_ascii=False, indent=2)

    @mcp.resource(
        "parliament://parties",
        name="parties",
        mime_type="application/json",
        description="Parties (and non-inscribed deputies) with codes, names, vote counts and legislatures.",
    )
    def parties() -> str:
        return json.dumps([x.model_dump() for x in run(Q.list_parties)], ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------ prompts

    @mcp.prompt(title="Compare two parties")
    def compare_parties(party_a: str, party_b: str, legislature: str = "", topic: str = "") -> str:
        """Compare the voting behaviour of two parties, optionally in one legislature and on one topic."""
        scope = []
        if legislature:
            scope.append(f"in legislature {legislature}")
        if topic:
            scope.append(f"on initiatives about '{topic}'")
        scope_txt = " ".join(scope) or "across all legislatures available"
        return f"""Compare how {party_a} and {party_b} vote in the Portuguese Parliament {scope_txt}.

1. Call voting_agreement for the two parties{" with the same filters" if scope else ""} (phase='main').
   Report the agreement rate, the opposition rate, the number of votes compared and how
   many unanimous votes were excluded. If by_legislature has several rows, describe the trend.
2. Pick two or three of example_disagreements and call get_votes on them to show the
   full party breakdown; explain in one sentence what each initiative was about.
3. Use search_initiatives to find one initiative authored by each party {scope_txt}
   and note how the other party voted on it.
4. Conclude with a short, neutral comparison. Cite every initiative by ini_id and title,
   and state the limits: statistics count parliamentary group positions, not individual
   deputies, and titles-based topic filters can miss relevant initiatives.
"""

    return mcp


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()
