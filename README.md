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
| `search_initiatives` | Keyword search over titles (accent-insensitive, Portuguese) with filters for author party, legislature, type, dates and outcome |
| `search_text` | **Hybrid retrieval over the full text** of initiatives (BM25 + local embeddings, reciprocal rank fusion). Returns the best passage of each initiative to quote as evidence. Optional: needs `ingest-texts` and `index` |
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

- **Full-text search (RAG).** Initiative texts are split into overlapping passages of about 110 words.
  Each passage is indexed twice: in SQLite FTS5 for keyword (BM25) ranking, and as a local embedding
  (default `potion-multilingual-128M`, a static model that indexes the 110k passages in under a minute on a laptop CPU;
  or any sentence-transformers model, such as `multilingual-e5-small`, which scores better). `search_text` fuses the two rankings
  with reciprocal rank fusion and keeps the best passage per initiative, so the assistant can quote it.
  No API calls: embeddings are computed locally, and vectors live in the same SQLite file.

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

Optional: full-text search. It needs the initiatives' texts as CSV files with columns `ini_id` and `text`
(for example, extracted from the `.docx`/`.pdf` files linked in each initiative's `IniLinkTexto`).

```bash
pip install -e ".[rag]"
pt-parliament ingest-texts texts/*.csv --db data/parliament.db
pt-parliament index --db data/parliament.db        # passages + BM25 + fast static embeddings, about 1 minute
```

For the best results (see the evaluation below), use a transformer model. It needs `pip install -e ".[rag-transformers]"`
and takes longer to index (45 minutes on an M1 GPU):

```bash
pt-parliament index --db data/parliament.db --model intfloat/multilingual-e5-small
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

## Retrieval evaluation

Does full-text search actually find what people ask about? [`evals/retrieval.yaml`](evals/retrieval.yaml)
has 104 questions about randomly sampled initiatives from all four legislatures, of two types:

- **Paraphrase (75):** what the initiative is about, in a citizen's words, avoiding the words of its title
  where possible ("onde deixar os filhos quando as escolas fecham durante a pandemia").
- **Fact (29):** a specific detail from the text: a name, number, law, place or organisation
  ("Decreto-Lei 154/2013 e os projetos PIN").

A hit means the source initiative is in the top *k*. Index: 7,244 texts, 109,548 passages.
Brackets are 95% bootstrap intervals (2,000 resamples of the questions).

| Method (all 104 questions) | Recall@1 | Recall@5 | Recall@10 | MRR@10 |
|---|---|---|---|---|
| Title search (v0.1) | 0.20 [0.12–0.28] | 0.39 [0.30–0.48] | 0.45 [0.36–0.55] | 0.28 [0.20–0.36] |
| Keyword, full text (BM25) | 0.36 [0.26–0.45] | 0.64 [0.55–0.74] | 0.75 [0.66–0.83] | 0.48 [0.40–0.56] |
| Semantic, static model (potion) | 0.14 [0.09–0.21] | 0.38 [0.29–0.48] | 0.51 [0.40–0.61] | 0.24 [0.18–0.31] |
| Hybrid, static model (potion) | 0.29 [0.20–0.38] | 0.64 [0.55–0.73] | 0.75 [0.66–0.84] | 0.43 [0.35–0.51] |
| Semantic, transformer (E5-small) | 0.35 [0.26–0.44] | 0.66 [0.58–0.75] | 0.75 [0.66–0.83] | 0.48 [0.40–0.56] |
| **Hybrid, transformer (E5-small)** | **0.40** [0.31–0.50] | **0.73** [0.64–0.82] | **0.85** [0.77–0.91] | **0.56** [0.48–0.63] |

By question type (Recall@10):

| Method | Paraphrase (75) | Fact (29) |
|---|---|---|
| Title search | 0.36 | 0.69 |
| Keyword (BM25) | 0.65 | **1.00** |
| Semantic (E5) | 0.72 | 0.83 |
| Hybrid (E5) | **0.79** | **1.00** |

- **Full text beats titles** on every metric: Recall@10 goes from 0.45 to 0.85.
- **Hybrid with E5 is better than keyword search alone**, and the paired bootstrap says the gain is
  not noise: Recall@10 +0.10 [+0.05, +0.15], MRR +0.07 [+0.01, +0.13]. The gain comes from paraphrase
  questions (+0.13 Recall@10); on fact questions keyword search is already perfect at top 10, and hybrid keeps that.
- **The embedding model matters.** With the fast static model, hybrid is no better than keyword search
  (Recall@10 +0.00 [−0.07, +0.07]); with E5 it is. Static embeddings index in under a minute on a CPU,
  E5-small took 45 minutes on an M1 GPU; queries take under 100 ms either way.
- **Caveats.** The questions were written by the author of the system from each initiative's text, which may
  favour keyword overlap. Only the source initiative counts as relevant, even when another party's bill on the
  same subject is a good answer, so these are lower bounds. Title search does well on fact questions partly
  because some of them name the subject of the title.

Reproduce with `python evals/run_retrieval_eval.py --db data/parliament.db` (seconds; no re-indexing needed).

## Limitations

- Statistics are about **parliamentary group positions**. Individual deputies appear only when they broke ranks.
- The `topic` filters of `voting_agreement` and `party_voting_record` match **titles** only; use `search_text` to find initiatives by content. CMP topics depend on classifier quality.
- The official XIV file starts at the 2nd legislative session (September 2020), so XIV is incomplete.
  The full database has 7,768 initiatives and 8,651 votes (XIV–XVII, as of December 2026).
- Initiatives are grouped by the legislature they were submitted in. Citizens' initiatives do not lapse,
  so a few XV initiatives were voted on in XVI.
- Agreement treats abstention as a distinct position. `matrix` gives the full breakdown if you want a different definition.

## Roadmap

Next for retrieval: topic questions with several relevant initiatives (pooled relevance judgements, nDCG) and a cross-encoder reranker. After that, `party_position`,
which estimates party positions from sentence-level ManifestoBERTa CMP categories.
See [docs/ROADMAP.md](docs/ROADMAP.md).

## Data and license

Data: [Assembleia da República, Dados Abertos](https://www.parlamento.pt/Cidadania/Paginas/DadosAbertos.aspx).
Fixtures in this repo are small extracts of that public data, used for testing.
Code: MIT. Built with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
(`MCPServer`, the v2 name of FastMCP).
