"""Main entry point for batch IT helpdesk ticket triage.

Run with:
```
python main.py
```

# Confidence mechanism — how this file contributes
#
# HOW: Each ticket is triaged in complete isolation — a fresh
# conversation history and TriageContext per call. Output now includes
# `needs_human_review` and `confidence_signals`; the batch summary
# breaks down how many tickets were flagged.
#
# WHY: Shared state across tickets (the previous bug) would corrupt
# both the classification and the confidence signals. Ticket 2 would
# inherit ticket 1's retrieval metadata and mark itself as strongly
# grounded when it had not itself called the search tool. Isolation is
# a precondition for the confidence gate to mean anything.
#
# TRADE-OFFS: Marginally higher API cost because the system prompt is
# re-sent per ticket (unchanged from before — that was already the
# case since SYSTEM_PROMPT is passed on every call). No meaningful
# downside for batch sizes of O(10)–O(1000). For much larger batches,
# prompt caching would be the right optimisation.
"""

import json
import logging
from agent import triage_ticket

logger = logging.getLogger(__name__)


def main():
    tickets = [
        (
            "TKT-001",
            "My laptop won't connect to the VPN. I've tried restarting multiple times "
            "and keep getting error code 619. This started after the Windows update last night."
        ),
        (
            "TKT-002",
            "I need access to the Salesforce sandbox environment for UAT testing next week. "
            "My manager has approved this — ref: approval email from Sarah dated 12 Feb."
        ),
        (
            "TKT-003",
            "Excel keeps crashing whenever I open files larger than 10MB. "
            "Running Office 365, Windows 11. Started happening after I added a new add-in."
        ),
    ]

    results = {"succeeded": 0, "failed": 0, "flagged_for_review": 0, "errors": []}

    for ticket_id, ticket_text in tickets:
        try:
            print(f"\nProcessing {ticket_id}...")
            # Each ticket gets its own history and context — no shared state.
            result = triage_ticket(ticket_text, ticket_id)
            print(json.dumps(result, indent=2))
            results["succeeded"] += 1
            if result.get("needs_human_review"):
                results["flagged_for_review"] += 1
        except Exception as e:
            logger.error(f"Failed to process {ticket_id}: {e}")
            results["failed"] += 1
            results["errors"].append({"ticket_id": ticket_id, "error": str(e)})

    print(
        f"\nBatch complete: {results['succeeded']} succeeded, "
        f"{results['failed']} failed, "
        f"{results['flagged_for_review']} flagged for human review"
    )


if __name__ == "__main__":
    main()
