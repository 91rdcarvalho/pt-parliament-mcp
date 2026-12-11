"""Pydantic models returned by the tools (exposed as MCP structured output)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Position = Literal["favour", "against", "abstention", "absent"]


class InitiativeSummary(BaseModel):
    ini_id: int
    legislature: str
    number: str | None
    type: str | None
    title: str | None
    entry_date: str | None
    authors: list[str] = Field(description="Authoring parliamentary groups, or 'Governo'.")
    main_result: str | None = Field(description="Result of the main vote: Aprovado, Rejeitado, ...")
    main_vote_date: str | None
    url: str | None = Field(description="Link to the initiative's text on parlamento.pt")


class PassageMatch(InitiativeSummary):
    passage: str = Field(description="The best-matching passage of the initiative's text (about 110 words).")
    passage_index: int = Field(description="Position of the passage in the text (0 = start).")
    score: float = Field(description="Fused rank score (reciprocal rank fusion); only comparable within one search.")


class TextSearchResult(BaseModel):
    method: str = Field(description="Ranking used: 'hybrid' (keywords + embeddings), 'keyword' (BM25) or 'semantic'.")
    returned: int
    initiatives: list[PassageMatch]


class SearchResult(BaseModel):
    total_matches: int
    returned: int
    initiatives: list[InitiativeSummary]


class Dissent(BaseModel):
    party: str | None
    deputy: str | None = Field(description="Named deputy, if the record names them")
    n_deputies: int | None
    position: Position


class Vote(BaseModel):
    vote_id: int | None = Field(description="Vote id in the Parliament data")
    date: str | None
    phase: str | None = Field(description="e.g. 'Votação na generalidade', 'Votação final global'")
    result: str | None
    unanimous: bool
    procedural: bool = Field(description="Vote on a procedural request rather than on the initiative")
    is_main: bool = Field(description="The vote used as this initiative's outcome in statistics")
    description: str | None
    positions: dict[str, Position] = Field(description="Position of each party / non-inscribed deputy")
    dissents: list[Dissent]


class InitiativeVotes(BaseModel):
    ini_id: int
    title: str | None
    votes: list[Vote]


class Topic(BaseModel):
    cmp_code: int
    cmp_label: str
    prob: float | None


class InitiativeDetail(InitiativeSummary):
    type_code: str | None
    author_other: str | None
    deputies: list[str] = Field(description="Authoring deputies as 'Name (PARTY)'")
    topic: Topic | None = Field(description="CMP category (ManifestoBERTa), if topics were loaded")
    votes: list[Vote]


class PartyVote(BaseModel):
    ini_id: int
    legislature: str
    type: str | None
    title: str | None
    date: str | None
    phase: str | None
    result: str | None
    position: Position


class PartyVotingRecord(BaseModel):
    party: str
    total_votes: int
    counts: dict[str, int] = Field(description="Number of votes per position")
    returned: int
    votes: list[PartyVote]


class Disagreement(BaseModel):
    ini_id: int
    title: str | None
    date: str | None
    position_a: Position
    position_b: Position


class LegislatureAgreement(BaseModel):
    legislature: str
    n_votes: int
    agreement_rate: float | None


class AgreementResult(BaseModel):
    party_a: str
    party_b: str
    legislature: str | None
    topic: str | None
    cmp_code: int | None
    phase: str
    n_votes: int = Field(description="Votes where both parties took a position (favour/against/abstention)")
    n_agree: int
    agreement_rate: float | None = Field(description="Share of votes with identical positions")
    n_opposed: int = Field(description="One in favour, the other against")
    opposition_rate: float | None
    matrix: dict[str, dict[str, int]] = Field(description="Counts of position_a -> position_b")
    n_unanimous_excluded: int = Field(description="Unanimous votes without party breakdown (excluded)")
    by_legislature: list[LegislatureAgreement]
    example_disagreements: list[Disagreement]


class LegislatureInfo(BaseModel):
    legislature: str
    start_date: str | None
    end_date: str | None
    n_initiatives: int
    n_votes: int


class PartyInfo(BaseModel):
    code: str
    name: str | None
    n_votes: int
    legislatures: list[str]
