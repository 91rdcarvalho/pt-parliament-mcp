"""End-to-end tests through the MCP protocol (in-process client)."""

import json

import pytest
from mcp import Client

from pt_parliament_mcp.server import create_server

EXPECTED_TOOLS = {
    "search_initiatives",
    "search_text",
    "get_initiative",
    "get_votes",
    "party_voting_record",
    "voting_agreement",
}


@pytest.fixture()
def server(db_path):
    return create_server(db_path)


async def test_lists_tools_resources_prompts(server):
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == EXPECTED_TOOLS
        assert all(t.annotations.read_only_hint for t in tools)
        assert all(t.output_schema for t in tools)
        uris = {str(r.uri) for r in (await client.list_resources()).resources}
        assert uris == {"parliament://legislatures", "parliament://parties"}
        prompts = (await client.list_prompts()).prompts
        assert [p.name for p in prompts] == ["compare_parties"]


async def test_call_tool_structured_output(server):
    async with Client(server) as client:
        res = await client.call_tool("voting_agreement", {"party_a": "PS", "party_b": "Bloco"})
        assert not res.is_error
        assert res.structured_content["agreement_rate"] == 0.5


async def test_tool_error_is_reported(server):
    async with Client(server) as client:
        res = await client.call_tool("get_votes", {"ini_id": 999})
        assert res.is_error
        assert "No initiative" in res.content[0].text


async def test_read_resource(server):
    async with Client(server) as client:
        res = await client.read_resource("parliament://legislatures")
        data = json.loads(res.contents[0].text)
        assert [x["legislature"] for x in data] == ["XV", "XVI"]


async def test_prompt(server):
    async with Client(server) as client:
        res = await client.get_prompt("compare_parties", {"party_a": "PS", "party_b": "CH", "topic": "habitação"})
        text = res.messages[0].content.text
        assert "voting_agreement" in text and "habitação" in text


async def test_missing_database(tmp_path):
    async with Client(create_server(tmp_path / "nope.db")) as client:
        res = await client.call_tool("search_initiatives", {"query": "x"})
        assert res.is_error and "Database not found" in res.content[0].text


async def test_search_text_through_protocol(rag_db_path, fake_embedder):
    async with Client(create_server(rag_db_path, embedder=fake_embedder)) as client:
        res = await client.call_tool("search_text", {"query": "abandono de cães e gatos"})
        assert not res.is_error
        assert res.structured_content["method"] == "hybrid"
        assert res.structured_content["initiatives"][0]["ini_id"] == 1005
