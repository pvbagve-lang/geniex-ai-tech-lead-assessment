# Design Review

### Decision 1: History pruning uses naive slice deletion
**Verdict:** Disagree
**Why:** A tail-slice can cut between a `tool_use` block and its matching `tool_result`, which the Anthropic API rejects on the next `messages.create` call — the pruner must preserve tool-use/tool-result pairing.
**Alternative:** Walk backwards from the end keeping up to `N` messages, but never stop at a boundary that leaves an orphaned `tool_use` or `tool_result` (extend one more message if needed), and always retain the first user message to anchor the task.

### Decision 2: The regex parser extracts FIELD: value pairs from model output
**Verdict:** Partially Agree
**Why:** Regex over a model-produced text format is simple, testable, and fine at this scale, but it breaks silently when the model wraps values in markdown or reorders fields, and the defaults-on-missing behaviour hides failures as plausible-looking outputs.
**Alternative:** Have the model emit its classification by calling a structured `submit_triage` tool whose `input_schema` defines the four fields — the API enforces the shape and the parser disappears.

### Decision 3: The system prompt is stored as a Python constant in prompts.py
**Verdict:** Agree
**Why:** For a single-agent codebase at this size, a module-level constant gives you versioning via git, diffs in PRs, and zero extra infrastructure — a config service is solving a problem this project doesn't have yet.

### Decision 4: No retry logic on messages.create() calls
**Verdict:** Partially Agree
**Why:** Acceptable for a manually-invoked batch of three tickets with per-ticket try/except, but the moment this runs unattended or at volume a transient 429 or 529 silently drops a ticket.
**Alternative:** Wrap `messages.create` with exponential backoff on `RateLimitError`, `APIConnectionError`, and `InternalServerError` (e.g. via `tenacity`), capped at 3 attempts — introduce when the script moves off a human's laptop.

### Decision 5: response.content[0].text is accessed without checking block type
**Verdict:** Partially Agree
**Why:** After the tool loop exits, the first block is reliably a `TextBlock` with the current API, so this works today, but it's one API change away (thinking blocks, multi-block final responses) from an `AttributeError` that the type check would have made impossible.
**Alternative:** Iterate `response.content` and return the first block where `block.type == "text"`; raise explicitly if none exists.

### Decision 6: The audit log uses a module-level mutable list (_audit_log = [])
**Verdict:** Disagree
**Why:** Module-level state persists across imports and test runs, makes tests order-dependent (the existing `test_audit_log_accumulates` has to read `initial_count` precisely because of this), and grows unbounded across batch sessions.
**Alternative:** Define an `AuditLogger` class, instantiate it per batch in `main.py`, and pass it into `execute_tool` / `search_runbooks` — same API, no hidden global.
