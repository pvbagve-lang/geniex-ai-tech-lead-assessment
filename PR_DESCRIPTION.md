# Geniex Agentic AI Lead — Assessment Submission

## Submitter

- **Name:** Pravin Bagve
- **Email:** p.v.bagve@gmail.com
- **History:** 18+ years in market research operations and data processing, currently Associate Director of Data Processing & Analytics at Ipsos, leading India DP operations across 40+ global markets. Deep technical background in UNICOM Intelligence/SPSS Dimensions workflows, survey programming, and cross-tab/weighting pipelines. Over the last two years I've been building full-stack AI products on the Anthropic API — covering agent orchestration, RAG pipelines, tool-use loops, and production deployment. AI/ML certification from UT Austin (2023).

## Summary

This PR implements the Agentic AI Lead assessment. Deliverables:

- `solution.md` — Part 1, Section A (Q1 retrieval fix, Q2 code review)
- `decisions.md` — Part 1, Section B (six design verdicts)
- `src/` — Part 2 (confidence-based human review mechanism)
- `tests/test_agent.py` — updated to cover the new contracts

## Part 1 — Analysis

**Q1.** Raising `top_k` from 3 to 10 does not fix TKT-001. The error-619 chunk is already rank 1 with `top_k=3`; adding more results brings in unrelated chunks that are filtered out by the similarity threshold anyway. The real root causes are (1) `embed_query` collapses distinct queries to a handful of frozen embeddings and drops the `619` token entirely, and (2) dense similarity alone can't distinguish a generic VPN passage from a specific error-code passage. Fix: a ~5-line hybrid retrieval boost on distinctive tokens in chunk content.

**Q2.** Evaluated each flagged issue against what this codebase actually is — a manually-run batch script with 3 hardcoded tickets and per-ticket try/except. Real bugs: A (shared conversation history across tickets) and B (`_prune_history` can orphan tool_use/tool_result pairs, which the Anthropic API rejects). Acceptable-as-is for this codebase: C, D, E, F — reasoning in `solution.md`.

## Part 1 — Design Review

Six verdicts in `decisions.md` using the required template. Disagree on #1 (pruning) and #6 (module-level audit log); Agree on #3 (prompt as Python constant); Partially Agree on #2, #4, #5.

## Part 2 — Confidence Mechanism

Three independent signals combined; any weak signal sets `needs_human_review: true`:

1. **Retrieval grounding** (most trustworthy — observable). `search_runbooks` records top similarity and whether any chunks came back on a per-ticket `TriageContext`. A ticket that searched and got "No matching runbook found", or whose best match is below a strong-match floor, is flagged.
2. **Parser fallback** (deterministic). `parse_triage_response` now returns which required fields were defaulted. Any structural default flags the ticket.
3. **Model self-report** (cheap, least trustworthy). New required `CONFIDENCE: low|medium|high` field with a rubric anchored to retrieval grounding, not to the model's subjective feeling.

Rationale for combining rather than picking one is in the comment blocks at the top of each modified file.

## Collateral fixes

Implementing the confidence mechanism required fixing the two real bugs from Q2, because leaving them in place would corrupt the signals:

- **Bug A (shared history):** `triage_ticket` now owns a fresh `conversation_history` and `TriageContext` per call. Without this, ticket 2 inherits ticket 1's retrieval metadata and looks falsely grounded.
- **Bug B (unsafe pruning):** `_prune_history` now preserves `tool_use`/`tool_result` pairing.
- **Q1 retrieval fix** was also applied to `retrieval.py`, because `top_similarity` is one of the three signals — it has to be informative for the gate to mean anything.

## Tests

11/11 passing locally. Covers parser (including new `CONFIDENCE` handling and defaulted-fields reporting), tool dispatch with context, per-ticket audit isolation, pruning safety against orphaned tool blocks, and the keyword-boost retrieval fix.

Run: `PYTHONPATH=src ANTHROPIC_API_KEY=dummy python -m pytest tests/ -v`
