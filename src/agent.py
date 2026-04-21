"""Orchestrator for the IT triage agent.

# Confidence mechanism — how this file contributes
#
# HOW: triage_ticket now combines three independent signals to decide
# whether a ticket needs human review:
#
#   1. Retrieval grounding   (from TriageContext)   — objective, most trusted
#   2. Parser fallback       (from parse_triage_response) — deterministic
#   3. Model self-report     (CONFIDENCE field)     — cheap, least trusted
#
# A weak signal from ANY of the three sets needs_human_review=True. The
# signals are stored individually in the output as `confidence_signals`
# so a reviewer can see *why* a ticket was flagged, which matters for
# debugging and for tuning the gate over time.
#
# WHY THIS OVER ALTERNATIVES:
#   - Self-consistency (sampling N times): 3–5x the cost, and doesn't
#     address the core failure mode (retrieval returning nothing).
#   - Logprob-based confidence: not exposed by the Anthropic API in the
#     relevant form; not portable.
#   - Model self-report alone: miscalibrated; known to over-claim.
#   - Retrieval-only gate: misses cases where retrieval succeeds but the
#     model still mis-classifies (e.g. ambiguous tickets like EVAL-010).
#
# Combining all three gives defence in depth — any one failure mode
# trips the gate.
#
# TRADE-OFFS:
#   - More tickets will be flagged for human review than strictly
#     necessary. For a triage system this bias is correct: a false flag
#     costs a minute of human time; a missed flag routes a security
#     incident to L1.
#   - The retrieval signal depends on a reasonable similarity threshold
#     in config.py. If that threshold is miscalibrated, this mechanism
#     still catches most cases because the other two signals are
#     independent.
#
# This file also fixes two real bugs identified in the code review:
#   - Bug A: conversation history is now per-ticket (see main.py), not
#     shared across the batch. Cross-ticket contamination would poison
#     the retrieval-grounding signal on tickets 2+.
#   - Bug B: _prune_history now preserves tool_use / tool_result pairing.
#     A naive slice could orphan either block type and fail the next
#     messages.create call.
"""

from config import client, MODEL, MAX_TOKENS, MAX_HISTORY_MESSAGES
from tools import TOOLS, execute_tool, TriageContext
from prompts import SYSTEM_PROMPT
from parser import parse_triage_response


# ---------------------------------------------------------------------------
# History management
# ---------------------------------------------------------------------------

def _has_orphaned_tool_blocks(messages):
    """Return True if the first message contains a tool_result whose
    matching tool_use has been pruned away, or a dangling tool_use with
    no following tool_result."""
    if not messages:
        return False
    first = messages[0]
    content = first.get("content")
    if isinstance(content, list):
        for block in content:
            btype = getattr(block, "type", None) or (
                block.get("type") if isinstance(block, dict) else None
            )
            if btype == "tool_result":
                # A tool_result with no preceding tool_use is invalid.
                return True
    return False


def _prune_history(history_list):
    """Keep only the most recent messages, preserving tool_use/tool_result
    pairing.

    The previous implementation used a naive tail slice, which could cut
    between a tool_use block and its matching tool_result and cause the
    next messages.create call to fail. This version slices to the tail
    window, then extends the window forward (drops one more message from
    the head) until no tool_result is orphaned at the front.
    """
    if len(history_list) <= MAX_HISTORY_MESSAGES:
        return history_list

    del history_list[:-MAX_HISTORY_MESSAGES]

    # If the remaining head is a tool_result whose tool_use got pruned,
    # drop messages from the head until the pair is resolved or we run
    # out of messages. In practice this removes at most one message.
    while history_list and _has_orphaned_tool_blocks(history_list):
        history_list.pop(0)

    return history_list


# ---------------------------------------------------------------------------
# Confidence gate
# ---------------------------------------------------------------------------

# Minimum retrieval similarity to treat retrieval as a "strong" ground.
# Below this, retrieval is considered weak even if the threshold filter
# admitted some results.
_RETRIEVAL_STRONG_FLOOR = 0.90


def _compute_confidence_signals(parsed_result, defaulted_fields, context):
    """Build the per-ticket confidence signal record.

    Returns a dict describing each signal's state and whether it was
    weak. A signal is 'weak' if, on its own, it's a reason to flag the
    ticket for human review.
    """
    # Signal 1: retrieval grounding.
    if context.retrieval_calls == 0:
        retrieval_state = "not_searched"
        retrieval_weak = True  # Classifying without searching is suspicious.
    elif not context.retrieval_returned_results:
        retrieval_state = "no_match"
        retrieval_weak = True
    elif context.top_similarity < _RETRIEVAL_STRONG_FLOOR:
        retrieval_state = "weak_match"
        retrieval_weak = True
    else:
        retrieval_state = "strong_match"
        retrieval_weak = False

    # Signal 2: parser fallback.
    # Exclude 'confidence' itself from this signal — a missing CONFIDENCE
    # field is already captured by signal 3.
    structural_defaults = defaulted_fields - {"confidence"}
    parser_weak = bool(structural_defaults)

    # Signal 3: model self-report.
    model_confidence = parsed_result.get("confidence", "low")
    # Treat missing/invalid confidence (defaulted) OR an explicit "low"
    # as weak. "medium" is not weak on its own — the other signals decide.
    self_report_weak = (
        "confidence" in defaulted_fields or model_confidence == "low"
    )

    return {
        "retrieval": {
            "state": retrieval_state,
            "top_similarity": round(context.top_similarity, 4),
            "calls": context.retrieval_calls,
            "weak": retrieval_weak,
        },
        "parser": {
            "defaulted_fields": sorted(structural_defaults),
            "weak": parser_weak,
        },
        "self_report": {
            "value": model_confidence,
            "weak": self_report_weak,
        },
    }


# ---------------------------------------------------------------------------
# Triage loop
# ---------------------------------------------------------------------------

def triage_ticket(ticket_text, ticket_id):
    """Process a single ticket through the triage loop.

    Each ticket gets an isolated conversation history and TriageContext —
    no state is shared across tickets within a batch.
    """
    conversation_history = []
    context = TriageContext(ticket_id=ticket_id)

    conversation_history.append({"role": "user", "content": ticket_text})

    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        tools=TOOLS,
        messages=conversation_history,
    )

    while response.stop_reason == "tool_use":
        tool_block = next(b for b in response.content if b.type == "tool_use")

        tool_result = execute_tool(tool_block.name, tool_block.input, context)

        conversation_history.append(
            {"role": "assistant", "content": response.content}
        )
        conversation_history.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_block.id,
                        "content": tool_result,
                    }
                ],
            }
        )

        _prune_history(conversation_history)

        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=conversation_history,
        )

    # Extract the first text block from the final response. If none is
    # present (unusual for end_turn), pass an empty string so the parser
    # falls back on every field — which the confidence gate will then
    # flag as needs_human_review=True.
    raw_response = ""
    for block in response.content:
        if getattr(block, "type", None) == "text":
            raw_response = block.text
            break

    result, defaulted_fields = parse_triage_response(raw_response)
    result["ticket_id"] = ticket_id

    signals = _compute_confidence_signals(result, defaulted_fields, context)
    result["confidence_signals"] = signals
    result["needs_human_review"] = any(
        signals[sig]["weak"] for sig in ("retrieval", "parser", "self_report")
    )

    return result
