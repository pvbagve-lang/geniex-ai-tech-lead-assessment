# Solution — Part 1, Section A

## Q1 — Retrieval Fix

### Is raising `top_k` from 3 to 10 effective?

**No.** With `top_k=3` the retrieval already returns every relevant network chunk. Running the actual cosine math against the hardcoded `"vpn connection error"` query embedding:

| Chunk                     | Cosine  | Passes 0.85 threshold |
|---------------------------|---------|-----------------------|
| `net-001-b` (Error 619)   | 0.9998  | Yes (rank 1)          |
| `net-001-a` (Generic VPN) | 0.9996  | Yes (rank 2)          |
| `net-002`  (DNS)          | 0.9994  | Yes (rank 3)          |
| software / hardware / access chunks | 0.09 – 0.23 | No |

The specific error-619 chunk is already ranked **first** and is already in the top 3. Raising `top_k` to 10 can only add chunks from unrelated categories that score below 0.25 — and they're filtered out by the 0.85 threshold anyway. It changes nothing for this ticket.

### Actual root cause

There are two bugs feeding into the observed behaviour, and the real fix has to address the deeper one.

**1. `embed_query` collapses distinct queries to the same embedding.** The function does hardcoded substring matching on three frozen query strings. If the LLM searches `"VPN error 619"` or `"error code 619"` (the natural queries given the ticket), none of those contain the literal substring `"vpn connection error"`, so `embed_query` falls through to the category-keyword branch. The word "network" isn't in the query either, so it returns the flat `[0.25] * 8` vector and **nothing passes the 0.85 threshold** — the tool returns `"No matching runbook found. Escalate to L2 support."` If instead the LLM happens to phrase its query so it does contain `"vpn connection error"`, embedding becomes identical regardless of whether the ticket mentions 619 or not. Either way, the token `619` — the only signal that disambiguates the specific chunk from the generic one — is thrown away before retrieval runs.

**2. Purely dense similarity conflates generic and specific passages.** Even when both VPN chunks are retrieved, the model sees two passages concatenated by `---` with near-identical similarity scores (0.9996 vs 0.9998) and no surfaced signal about specificity. The generic chunk has a slightly larger magnitude vector, so in a well-tuned embedding space it would often outrank the specific one. Error codes, product versions, and other high-specificity tokens need exact-match signal, not just dense similarity. This is a standard hybrid-retrieval problem.

So `top_k=10` is the wrong lever. The retrieval pipeline is keyword-blind to the exact tokens that matter most for IT tickets (error codes, version numbers, product names).

### Proposed fix — smallest change that solves the problem

Add a lightweight keyword-match boost to `retrieve_chunks` so that chunks whose content literally contains a distinctive token from the query (specifically: numeric tokens, which are what error codes look like) get ranked above chunks that don't. This is hybrid retrieval in its smallest form and it fixes both failure modes:

- If `embed_query` returns the flat vector, the keyword match still pulls in the error-619 chunk (it's the only chunk whose content contains `619`).
- If `embed_query` matches the VPN pattern, the keyword match breaks the tie between generic and specific chunks in favour of the one that mentions the error code.

Proposed change to `src/retrieval.py`, `retrieve_chunks`:

```python
import re

# Tokens worth doing exact-match on: error codes, version numbers,
# product names. Numbers alone catch most error-code cases cheaply.
_EXACT_MATCH_PATTERN = re.compile(r"\b[A-Za-z]*\d+[A-Za-z]*\b")
_KEYWORD_BOOST = 0.15  # enough to promote a specific chunk past a generic one

def retrieve_chunks(query_text, top_k=3, similarity_threshold=0.85):
    query_embedding = embed_query(query_text)
    query_tokens = {t.lower() for t in _EXACT_MATCH_PATTERN.findall(query_text)}

    scored = []
    for chunk in RUNBOOK_CHUNKS:
        score = cosine_similarity(query_embedding, chunk.embedding)
        content_lower = chunk.content.lower()
        if query_tokens and any(tok in content_lower for tok in query_tokens):
            score += _KEYWORD_BOOST

        if score >= similarity_threshold:
            scored.append((chunk, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]
```

This is ~5 lines of real logic, no new dependencies, and it surfaces `net-001-b` for any query that contains `619`. In a real system I would replace the toy `embed_query` with a proper embedding model and pair it with a BM25 index — the change above is essentially a miniature version of that.

---

## Q2 — Code Review Triage

For each flagged issue: is it a real bug that must be fixed, or acceptable as-is for *this* codebase (a manually-run batch script processing three hardcoded tickets)?

**A. Conversation history shared across tickets (`main.py`) — REAL BUG.** `conversation_history = []` is created once in `main()` and mutated by every `triage_ticket` call, so ticket N starts with ticket N-1's full transcript (including the final assistant classification) in its context, which causes cross-ticket contamination and makes results depend on batch order.

**B. `_prune_history` uses naive slice deletion (`agent.py`) — REAL BUG.** Anthropic's API requires every `tool_use` block to be immediately followed by its matching `tool_result`; a pure tail-slice can cut between them (e.g. when pruning before the final `messages.create`, or across tickets under issue A), at which point the next API call errors out — the pruner needs to preserve tool-use/tool-result pairing.

**C. `response.content[0].text` accessed without type check (`agent.py`) — Acceptable as-is.** After the tool loop exits (`stop_reason != "tool_use"`), the first block is reliably a `TextBlock` for the current API shape, and if it ever isn't, `main.py`'s per-ticket try/except catches the `AttributeError` and continues — the cost of being wrong is one failed ticket in a batch of three, which is proportionate; I would add the type check before shipping this as a service.

**D. No retry logic on `messages.create()` (`agent.py`) — Acceptable as-is.** This is a manually-invoked batch script with three tickets and a per-ticket try/except — if a call 429s the operator re-runs, which is cheaper than building retry machinery; retries become mandatory the moment this runs unattended or at volume.

**E. Tool dispatch uses `if` instead of a registry (`tools.py`) — Acceptable as-is.** There is exactly one tool; a registry would be ceremony without benefit, and the natural time to refactor is when the second tool is added.

**F. Tool inputs via `params.get()` without Pydantic validation (`tools.py`) — Acceptable as-is.** The Anthropic tool schema already declares `ticket_id` and `query` as required and the API validates the model's output against that schema before we see it, so Pydantic would just repeat a check the provider has already run — it'd be worth adding only if the tool did something dangerous (mutations, spend, external calls) where defence in depth matters.
