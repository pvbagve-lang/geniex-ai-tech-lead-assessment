"""Response parsing for structured triage output.

# Confidence mechanism — how this file contributes
#
# HOW: Parsing now returns a (result, defaulted_fields) tuple. Any field
# that falls back to the default value is recorded by name. It also parses
# the new CONFIDENCE field from the model's output.
#
# WHY THIS OVER ALTERNATIVES: A defaulted required field is a deterministic
# signal that the model did not produce the output shape we asked for. That
# is a trustworthy indication of low confidence — it is not a judgement
# call, it is an observable fact about the response.
#
# TRADE-OFFS: This conflates two failure modes (model produced malformed
# output vs model was unsure and stayed silent on a field). For human review
# purposes both warrant the same action — flag for review — so the conflation
# doesn't cost us anything. The parser remains regex-based; the correct long-
# term fix (structured tool output) is noted in decisions.md but is out of
# scope for this change.
"""

import re

DEFAULT_VALUES = {
    "category": "other",
    "priority": "medium",
    "assigned_team": "L1",
    "summary": "Unable to parse model response",
    "confidence": "low",  # Missing confidence is itself a low-confidence signal.
}

# Required fields. If any of these default, we treat that as a confidence signal.
_REQUIRED_FIELDS = ["CATEGORY", "PRIORITY", "ASSIGNED_TEAM", "SUMMARY", "CONFIDENCE"]
_VALID_CONFIDENCE = {"low", "medium", "high"}


def parse_triage_response(raw_text):
    """Parse the model's structured response into a dict.

    Extracts FIELD: value pairs from the model's text output.
    Falls back to defaults for any missing field.

    Returns:
        (result, defaulted_fields) where defaulted_fields is a set of
        lowercase field names that were absent or invalid in the response.
    """
    result = {}
    defaulted_fields = set()

    for field in _REQUIRED_FIELDS:
        key = field.lower()
        match = re.search(rf"{field}:\s*(.+)", raw_text)
        if match:
            value = match.group(1).strip()
            # Normalise confidence to the allowed vocabulary; anything
            # outside the rubric counts as a default.
            if key == "confidence":
                value = value.lower()
                if value not in _VALID_CONFIDENCE:
                    value = DEFAULT_VALUES[key]
                    defaulted_fields.add(key)
            result[key] = value
        else:
            result[key] = DEFAULT_VALUES[key]
            defaulted_fields.add(key)

    return result, defaulted_fields
