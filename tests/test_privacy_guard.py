"""Repository-wide guard against publishing UID-like numbers in prose."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import privacy_guard  # noqa: E402


def test_find_uid_like_numbers_flags_a_synthetic_long_identifier_in_prose():
    synthetic = "9" * 12
    findings = privacy_guard.find_uid_like_numbers(
        "A support note says UID " + synthetic + " was pasted into the evidence."
    )
    assert [finding.normalized for finding in findings] == [synthetic]
