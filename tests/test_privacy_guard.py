"""Repository-wide guard against publishing UID-like numbers in prose."""

from __future__ import annotations

import subprocess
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


def test_find_uid_like_numbers_handles_an_empty_string():
    assert privacy_guard.find_uid_like_numbers("") == []


def test_find_uid_like_numbers_normalizes_unicode_digits():
    arabic_indic = "".join(chr(0x0660 + digit) for digit in range(10))
    findings = privacy_guard.find_uid_like_numbers("uid: " + arabic_indic)
    expected = "".join(str(digit) for digit in range(10))
    assert [finding.normalized for finding in findings] == [expected]
    assert findings[0].text == arabic_indic


def test_find_uid_like_numbers_allows_whitespace_and_punctuation_around_identifiers():
    synthetic = "8" * 14
    findings = privacy_guard.find_uid_like_numbers(
        "\t(UID: \"" + synthetic + "\"), copied here.\n"
    )
    assert len(findings) == 1
    assert findings[0].line == 1
    assert findings[0].normalized == synthetic


def test_find_uid_like_numbers_flags_digits_attached_to_non_hash_text():
    synthetic = "4" * 12
    findings = privacy_guard.find_uid_like_numbers("UID" + synthetic)
    assert [finding.normalized for finding in findings] == [synthetic]


def test_find_uid_like_numbers_flags_a_very_long_value():
    synthetic = "7" * 10_000
    findings = privacy_guard.find_uid_like_numbers(synthetic)
    assert len(findings) == 1
    assert len(findings[0].normalized) == 10_000


def test_find_uid_like_numbers_allows_lookalike_dates_urls_hashes_and_short_test_ids():
    long_digits = "1" * 18
    text = "\n".join(
        [
            "Research date: 2026-12-02 at 2026-12-02 12:30:45 UTC",
            "Compact timestamp 20261202123045",
            "https://example.com/users/" + long_digits + "?tab=evidence",
            "hash deadbeef" + ("2" * 10) + "cafe",
            "short synthetic test id 9990001 and 123456",
        ]
    )
    assert privacy_guard.find_uid_like_numbers(text) == []


def test_find_uid_like_numbers_still_flags_a_numeric_value_that_is_not_a_valid_date():
    not_a_date = "99999999" + "123045"
    findings = privacy_guard.find_uid_like_numbers(not_a_date)
    assert [finding.normalized for finding in findings] == [not_a_date]


def test_find_uid_like_numbers_honors_an_explicit_same_line_allowlist_marker():
    synthetic = "3" * 12
    text = (
        "example UID "
        + synthetic
        + "  # uid-guard: allow synthetic documentation example\n"
        + "second occurrence "
        + synthetic
    )
    findings = privacy_guard.find_uid_like_numbers(text)
    assert len(findings) == 1
    assert findings[0].line == 2


def test_scanned_paths_exclude_fixture_data_and_secret_files():
    assert not privacy_guard.should_scan_path(Path("tests/fixtures/run-lock.json"))
    assert not privacy_guard.should_scan_path(Path(".env"))
    assert not privacy_guard.should_scan_path(Path(".env.local"))
    assert not privacy_guard.should_scan_path(Path("accounts/player.txt"))
    assert not privacy_guard.should_scan_path(Path("token.json"))
    assert not privacy_guard.should_scan_path(Path("cookies.txt"))
    assert not privacy_guard.should_scan_path(Path("wallet.key"))
    assert privacy_guard.should_scan_path(Path(".env.example"))
    assert privacy_guard.should_scan_path(Path("docs/example.md"))
    assert privacy_guard.should_scan_path(Path("tests/test_example.py"))


def test_scan_repository_reads_untracked_prose_and_skips_fixture_data(tmp_path):
    synthetic = "5" * 12
    (tmp_path / "README.md").write_text(
        "evidence note with UID " + synthetic + "\n", encoding="utf-8"
    )
    fixture_directory = tmp_path / "tests" / "fixtures"
    fixture_directory.mkdir(parents=True)
    (fixture_directory / "run-lock.json").write_text(
        "{\"created\": " + synthetic + "}\n", encoding="utf-8"
    )
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    findings = privacy_guard.scan_repository(tmp_path)

    assert [(finding.path, finding.normalized) for finding in findings] == [
        ("README.md", synthetic)
    ]


def test_current_repository_prose_has_no_uid_like_numbers():
    findings = privacy_guard.scan_repository(Path(__file__).resolve().parents[1])
    locations = [(finding.path, finding.line, finding.column) for finding in findings]
    assert locations == [], (
        "UID-like digit sequences found; remove them or add an explicit "
        "same-line 'uid-guard: allow' exception for documented synthetic values"
    )
