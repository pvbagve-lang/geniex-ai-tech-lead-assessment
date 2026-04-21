"""Tool definitions and implementations for the triage agent.

# Confidence mechanism — how this file contributes
#
# HOW: search_runbooks now records retrieval metadata (top similarity
# score, number of chunks retrieved, whether the threshold was cleared)
# into a per-ticket TriageContext. This is passed into execute_tool
# rather than kept as module-level state.
#
# WHY THIS OVER ALTERNATIVES: Retrieval grounding is the single most
# trustworthy confidence signal available. Unlike model self-reports it
# is objectively observable: either the runbook corpus contained a
# passage similar to the query, or it didn't. A call that fell back to
# "No matching runbook found" is a near-certain indicator that the
# model's subsequent classification is from priors alone, which for
# an IT triage system should always be routed to a human.
#
# TRADE-OFFS: Threading a context through execute_tool is a small API
# change. The alternative — inspecting a module-level audit log after
# the fact — was rejected because it couples modules via hidden global
# state and can't distinguish retrievals belonging to different tickets
# in a concurrent or retried run. The per-ticket context is also what
# the Q2 review recommended replacing the module-level _audit_log with,
# so this change is aligned with that direction.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any

from retrieval import retrieve_chunks, format_results
from config import SIMILARITY_THRESHOLD, RETRIEVAL_TOP_K


@dataclass
class TriageContext:
    """Per-ticket state: retrieval signals and audit trail.

    A fresh instance is created for each ticket in main.py. This replaces
    the previous module-level _audit_log global, which accumulated state
    across the entire process lifetime.
    """
    ticket_id: str
    retrieval_calls: int = 0
    retrieval_returned_results: bool = False
    top_similarity: float = 0.0
    audit_entries: List[Dict[str, Any]] = field(default_factory=list)


TOOLS = [
    {
        "name": "search_runbooks",
        "description": (
            "Search the internal IT runbook database for troubleshooting "
            "steps relevant to a support ticket."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket_id": {
                    "type": "string",
                    "description": "The unique ID of the support ticket",
                },
                "query": {
                    "type": "string",
                    "description": "Search query describing the technical issue",
                },
            },
            "required": ["ticket_id", "query"],
        },
    }
]


def execute_tool(tool_name, tool_input, context):
    """Dispatch a tool call by name.

    `context` is a TriageContext that tools may read from or write to —
    notably, search_runbooks records retrieval metadata on it.
    """
    if tool_name == "search_runbooks":
        return search_runbooks(tool_input, context)
    return f"Unknown tool: {tool_name}"


def search_runbooks(params, context):
    """Execute a runbook search; record query and retrieval signal on context."""
    ticket_id = params.get("ticket_id", "UNKNOWN")
    query = params.get("query", "")

    context.audit_entries.append({"ticket_id": ticket_id, "query": query})
    context.retrieval_calls += 1

    results = retrieve_chunks(
        query_text=query,
        top_k=RETRIEVAL_TOP_K,
        similarity_threshold=SIMILARITY_THRESHOLD,
    )

    if results:
        context.retrieval_returned_results = True
        # Track the highest similarity observed across all calls for this
        # ticket — a later search may ground better than an earlier one.
        top_this_call = results[0][1]
        if top_this_call > context.top_similarity:
            context.top_similarity = top_this_call

    return format_results(results)
