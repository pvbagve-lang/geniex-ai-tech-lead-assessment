"""Tests for the IT helpdesk triage agent."""

import pytest
from parser import parse_triage_response


class TestResponseParser:
    """Verify regex parser handles the expected output format."""

    def test_parses_standard_format(self):
        raw = (
            "CATEGORY: network\n"
            "PRIORITY: high\n"
            "ASSIGNED_TEAM: L2\n"
            "SUMMARY: Check VPN client version and firewall rules\n"
            "CONFIDENCE: high"
        )
        result, defaulted = parse_triage_response(raw)
        assert result["category"] == "network"
        assert result["priority"] == "high"
        assert result["assigned_team"] == "L2"
        assert result["summary"] == "Check VPN client version and firewall rules"
        assert result["confidence"] == "high"
        assert defaulted == set()

    def test_handles_extra_whitespace(self):
        raw = "CATEGORY:   software  \nPRIORITY:  medium  "
        result, _ = parse_triage_response(raw)
        assert result["category"] == "software"
        assert result["priority"] == "medium"

    def test_handles_model_preamble(self):
        """Model sometimes adds text before the structured output."""
        raw = (
            "Based on the runbook search results, here is my classification:\n\n"
            "CATEGORY: hardware\n"
            "PRIORITY: low\n"
            "ASSIGNED_TEAM: L1\n"
            "SUMMARY: Run hardware diagnostics via F12 on boot\n"
            "CONFIDENCE: medium"
        )
        result, _ = parse_triage_response(raw)
        assert result["category"] == "hardware"
        assert result["assigned_team"] == "L1"
        assert result["confidence"] == "medium"

    def test_missing_field_uses_default_and_is_reported(self):
        raw = "CATEGORY: access\nPRIORITY: critical"
        result, defaulted = parse_triage_response(raw)
        assert result["category"] == "access"
        assert result["assigned_team"] == "L1"  # default
        assert result["summary"] == "Unable to parse model response"  # default
        # Confidence field and structural fields both default.
        assert "assigned_team" in defaulted
        assert "summary" in defaulted
        assert "confidence" in defaulted
        assert "category" not in defaulted

    def test_invalid_confidence_defaults(self):
        raw = (
            "CATEGORY: network\n"
            "PRIORITY: medium\n"
            "ASSIGNED_TEAM: L1\n"
            "SUMMARY: test\n"
            "CONFIDENCE: very-high"  # Not in the allowed set.
        )
        result, defaulted = parse_triage_response(raw)
        assert result["confidence"] == "low"
        assert "confidence" in defaulted


class TestToolDispatch:
    """Verify tool dispatch handles known and unknown tools."""

    def test_known_tool_executes(self):
        from tools import execute_tool, TriageContext
        ctx = TriageContext(ticket_id="T-1")
        result = execute_tool("search_runbooks", {"ticket_id": "T-1", "query": "vpn"}, ctx)
        assert isinstance(result, str)

    def test_unknown_tool_returns_error(self):
        from tools import execute_tool, TriageContext
        ctx = TriageContext(ticket_id="T-0")
        result = execute_tool("nonexistent_tool", {}, ctx)
        assert "Unknown tool" in result


class TestAuditTrail:
    """Audit entries are now captured per-ticket on TriageContext."""

    def test_audit_log_records_per_ticket(self):
        from tools import search_runbooks, TriageContext
        ctx = TriageContext(ticket_id="T-99")
        search_runbooks({"ticket_id": "T-99", "query": "test"}, ctx)
        assert len(ctx.audit_entries) == 1
        assert ctx.audit_entries[0]["ticket_id"] == "T-99"

    def test_audit_log_is_isolated_between_contexts(self):
        """Two tickets must not see each other's audit entries."""
        from tools import search_runbooks, TriageContext
        ctx_a = TriageContext(ticket_id="T-A")
        ctx_b = TriageContext(ticket_id="T-B")
        search_runbooks({"ticket_id": "T-A", "query": "q1"}, ctx_a)
        search_runbooks({"ticket_id": "T-B", "query": "q2"}, ctx_b)
        assert len(ctx_a.audit_entries) == 1
        assert len(ctx_b.audit_entries) == 1
        assert ctx_a.audit_entries[0]["query"] == "q1"
        assert ctx_b.audit_entries[0]["query"] == "q2"


class TestHistoryPruning:
    """Verify tool_use/tool_result pairing is preserved across pruning."""

    def test_pruning_does_not_orphan_tool_result(self):
        """If a tool_result would end up at position 0 with no preceding
        tool_use, the pruner must drop it."""
        from agent import _prune_history
        from config import MAX_HISTORY_MESSAGES

        # Build a history that, after a naive tail slice, would have a
        # bare tool_result at the head.
        history = [{"role": "user", "content": f"msg-{i}"} for i in range(MAX_HISTORY_MESSAGES)]
        # Replace what would become the first retained message with an
        # orphaned tool_result block.
        history[-MAX_HISTORY_MESSAGES] = {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "x", "content": "r"}],
        }
        # Force the slice to fire.
        history.insert(0, {"role": "user", "content": "preamble"})

        pruned = _prune_history(history)
        # The head must not be an orphaned tool_result.
        first = pruned[0]
        content = first.get("content")
        if isinstance(content, list):
            for block in content:
                btype = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
                assert btype != "tool_result", "Orphaned tool_result at head of history"


class TestRetrievalKeywordBoost:
    """The hybrid retrieval fix should surface the specific error-code
    chunk over the generic one when the query contains the error code."""

    def test_error_code_query_surfaces_specific_chunk(self):
        from retrieval import retrieve_chunks
        # A realistic query the model would construct for TKT-001.
        results = retrieve_chunks("vpn connection error 619", top_k=3, similarity_threshold=0.85)
        assert results, "Expected at least one chunk for a VPN + error-code query"
        top_chunk, top_score = results[0]
        assert top_chunk.chunk_id == "net-001-b", (
            f"Expected the error-619-specific chunk to rank first, got {top_chunk.chunk_id}"
        )
