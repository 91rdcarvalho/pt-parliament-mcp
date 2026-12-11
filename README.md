# pt-parliament-mcp

[![CI](https://github.com/91rdcarvalho/pt-parliament-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/91rdcarvalho/pt-parliament-mcp/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants such as Claude query the
**legislative initiatives and plenary votes of the Portuguese Parliament** (Assembleia da República).
It is built from the official open data and runs locally on SQLite with FTS5 full-text search.

Ask questions like *"How often do PS and PSD vote together, and has that changed since 2020?"*,
and the assistant answers from the voting records, citing initiative ids.

![Claude Desktop answering "How often do PS and PSD vote the same way?" with the voting_agreement tool](docs/demo.gif)

It comes out of my PhD work on AI for political text analysis (Portuguese Parliament, Manifesto Project,
ManifestoBERTa). Initiatives can optionally be tagged with Manifesto Project (CMP) categories
predicted by ManifestoBERTa.

## Features

| Tool | What it does |
|---|---|
| `search_initiatives` | Full-text search (accent-insensitive, Portuguese) with filters for author party, legislature, type, dates and outcome |
| `get_initiative` | Full record: authors, deputies, link to the text, CMP topic, every vote |
| `get_votes` | Per-party position (favour / against / abstention / absent) for each vote phase, plus deputies who broke ranks |
| `party_voting_record` | A party's votes and counts, filtered by legislature, keywords and position |
| `voting_agreement` | Agreement and opposition rates between two parties, a 3×3 position matrix, trend per legislature, example disagreements. Can be filtered by keyword topic or CMP category |

| Resource / prompt | |
|---|---|
| `parliament://legislatures` | Legislatures with dates and counts |
| `parliament://parties` | Party codes, names, vote counts, legislatures |
| `compare_parties` prompt | Guided, cited comparison of two parties (optionally by legislature and topic) |

All tools are read-only and return typed, structured output (pydantic models → JSON schema).
Party names are resolved flexibly (`"Livre"` → `L`, `"Bloco"` → `BE`, `"CDS"` → `CDS-PP`), and so are
legislatures (`17` → `XVII`).

## How it works

```
parlamento.pt open data ──download──▶ Iniciativas<LEG>.json ──ingest──▶ SQLite + FTS5 ──▶ MCP server (stdio)
                                                         ▲                                       │
                               ManifestoBERTa topics (CSV, optional)                    Claude Desktop / any MCP client
```

- **Votes.** Each vote's `detalhe` (e.g. `A Favor: PSD, CH<BR>Contra: PS, 2-PSD`) is parsed into
  party positions and dissenting deputies. Roll-call votes, which list counts per group
  (`86-PSD, 59-CH`), are handled, and so are non-inscribed deputies.
- **Main vote.** For per-initiative statistics, each initiative gets one *main* vote: the final global vote,
  or otherwise the vote on general principles (*generalidade*). Procedural votes on requests are excluded.
  Use `phase="all" | "final" | "generalidade"` to change this.
- **Unanimous votes** recorded without a party breakdown are left out of agreement rates and reported separately.

Schema: `initiatives`, `initiative_authors`, `initiative_deputies`, `votes`, `vote_positions`,
`vote_dissents`, `initiative_topics`, and an FTS5 index over titles (see [`db.py`](src/pt_parliament_mcp/db.py)).

## Setup

Requires Python 3.10+.

```bash
git clone https://github.com/91rdcarvalho/pt-parliament-mcp.git
cd pt-parliament-mcp
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

Download the data and build the database. The data is not in the repo. Legislatures XIV–XVII are about 300 MB of JSON.

```bash
pt-parliament download --legislatures XIV XV XVI XVII --out data/raw
pt-parliament ingest data/raw/*.json --db data/parliament.db
```

Optional: attach CMP topics (a CSV with `ini_id` and `cmp_label`/`manifesto_top_label`, e.g. `504 - Welfare State Expansion`):

```bash
pt-parliament ingest data/raw/*.json --db data/parliament.db --topics my_manifestoberta_topics.csv
```

Try it without a client using the MCP Inspector:

```bash
PT_PARLIAMENT_DB=data/parliament.db npx @modelcontextprotocol/inspector .venv/bin/pt-parliament-mcp
```

## Use with Claude Desktop

Add this to `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
Windows: `%APPDATA%\Claude\`) and restart Claude Desktop. The paths must be absolute.

```json
{
  "mcpServers": {
    "pt-parliament": {
      "command": "/ABSOLUTE/PATH/TO/pt-parliament-mcp/.venv/bin/pt-parliament-mcp",
      "env": { "PT_PARLIAMENT_DB": "/ABSOLUTE/PATH/TO/pt-parliament-mcp/data/parliament.db" }
    }
  }
}
```

For Claude Code: `claude mcp add pt-parliament --env PT_PARLIAMENT_DB=$PWD/data/parliament.db -- $PWD/.venv/bin/pt-parliament-mcp`

## Example questions

- How did each party vote on the 2026 State Budget?
- Did IL support confirming the nationality law decree after the presidential veto?
- How often do PS and PSD vote the same way? Has it changed between the XIV and XVII legislatures?
- Do PS and Chega ever agree on housing (*habitação*)?
- Which initiatives on tuition fees (*propinas*) were approved?
- How close are PSD and CDS-PP on initiatives about welfare state expansion (CMP 504)?
- Compara o Livre e o Bloco de Esquerda na legislatura atual. (Use the `compare_parties` prompt.)

## Quality

```bash
pip install -e ".[dev]"
pytest                       # unit + protocol tests on a hand-built fixture with known answers
python evals/run_evals.py    # 35 agent scenarios on a real-data sample
ruff check . && ruff format --check .
```

- **Unit tests** (`tests/`) cover the vote parser, party/legislature normalisation, ingest
  idempotency, every query and its edge cases, and the server end to end through an in-process MCP client.
  They run on a small hand-made dataset where every agreement rate can be checked by hand.
- **Agent eval scenarios** ([`evals/scenarios.yaml`](evals/scenarios.yaml)): each scenario is a natural-language
  question with the tool and arguments an agent should use, a reference answer, and machine checks on the tool result.
  They run against a trimmed sample of the real data (232 initiatives, XIV–XVII, in `evals/fixtures/`).
  The runner checks the gold calls through the MCP protocol. To score an LLM agent, compare its tool
  choice and answer with the same file (tool-selection accuracy and answer correctness).
  The expected values were generated from the sample and spot-checked against the public record
  (for example, PS abstaining on the 2026 Budget).
- **CI** runs lint, tests and evals on Python 3.10–3.13 ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Limitations

- Statistics are about **parliamentary group positions**. Individual deputies appear only when they broke ranks.
- Keyword topics match **titles** only, so they can miss relevant initiatives. CMP topics depend on classifier quality.
- The official XIV file starts at the 2nd legislative session (September 2020), so XIV is incomplete.
  The full database has 7,768 initiatives and 8,651 votes (XIV–XVII, as of December 2026).
- Initiatives are grouped by the legislature they were submitted in. Citizens' initiatives do not lapse,
  so a few XV initiatives were voted on in XVI.
- Agreement treats abstention as a distinct position. `matrix` gives the full breakdown if you want a different definition.

## Roadmap

`party_position`, which estimates party positions from sentence-level ManifestoBERTa CMP categories, is planned for v2.
See [docs/ROADMAP.md](docs/ROADMAP.md).

## Data and license

Data: [Assembleia da República, Dados Abertos](https://www.parlamento.pt/Cidadania/Paginas/DadosAbertos.aspx).
Fixtures in this repo are small extracts of that public data, used for testing.
Code: MIT. Built with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
(`MCPServer`, the v2 name of FastMCP).
