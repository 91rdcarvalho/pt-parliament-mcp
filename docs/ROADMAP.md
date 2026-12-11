# Roadmap

## v0.2: full-text retrieval (this release)
- `ingest-texts` and `index` commands: passages, FTS5 (BM25) and local embeddings in the same SQLite file.
- Tool `search_text`: hybrid retrieval with reciprocal rank fusion, best passage per initiative.
- Retrieval eval (`evals/retrieval.yaml`): 104 paraphrase and fact questions, Recall@k and MRR per method, bootstrap intervals.
- Embedding backends: fastembed (static, fast) or sentence-transformers (E5, best scores).
- Next: topic questions with pooled relevance judgements (nDCG), then a cross-encoder reranker.

## v0.1
- Ingest of the official initiatives JSON (XIV–XVII by default) into SQLite + FTS5.
- Tools: `search_initiatives`, `get_initiative`, `get_votes`, `party_voting_record`, `voting_agreement`.
- Resources `parliament://legislatures`, `parliament://parties`; prompt `compare_parties`.
- Optional initiative-level CMP topic (`--topics`), used by `voting_agreement(cmp_code=...)`.

## v2: `party_position` (planned, kept separate)
Estimate party positions from the text of the initiatives each party authors,
using Manifesto Project (CMP) categories predicted by ManifestoBERTa:

- New table `sentence_topics(ini_id, sentence_id, cmp_code, prob)` loaded from the
  sentence-level classification output (no model inference inside the server).
- Tool `party_position(party, legislature=None, scale="rile" | "category")`:
  share of sentences per CMP category, plus scaled positions (e.g. RILE,
  log-odds scales such as Lowe et al. 2011), with sentence counts for uncertainty.
- Tool `compare_positions(party_a, party_b, ...)`: positional distance vs. voting agreement.
- Evals comparing estimates with the Manifesto Project's own manifesto scores.

## Later
- Deputy-level votes (roll-call `vote_dissents`) and party cohesion indices.
- Other open datasets: parliamentary questions, committee activity, debates.
