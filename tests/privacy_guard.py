"""UID publication guard used by tests/test_privacy_guard.py.

The guard scans tracked and untracked UTF-8 text that git does not ignore,
rather than only Markdown, because copied log lines, test comments and Python
docstrings can publish the same sensitive identifier. Machine fixture files
under tests/fixtures and dotenv files are
outside its prose scope. A line containing ``uid-guard: allow`` is an explicit
same-line exception for documented synthetic values.
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MINIMUM_UID_DIGITS = 10
ALLOW_MARKER = "uid-guard: allow"
URL_PATTERN = re.compile(
    r"(?:https?://|www\.)[^\s<>()\[\]{}\"']+",
    re.IGNORECASE,
)
GENERATED_OR_LOCAL_PARTS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    "artifacts",
    "playwright-report",
    "test-results",
}
SENSITIVE_PARTS = {"accounts", ".ssh", "secrets"}
SENSITIVE_NAMES = {
    "credentials",
    "credentials.json",
    "cookies",
    "cookies.json",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_rsa",
    "token",
    "token.json",
    "wallet",
    "wallet.json",
}
SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    column: int
    text: str
    normalized: str


def _decimal_digit(character: str) -> str | None:
    if not character.isdecimal():
        return None
    return str(unicodedata.decimal(character))


def _is_hex_character(character: str) -> bool:
    return character in "0123456789abcdefABCDEF"


def _is_inside_hex_token(line: str, start: int, end: int) -> bool:
    left = start
    while left > 0 and _is_hex_character(line[left - 1]):
        left -= 1
    right = end
    while right < len(line) and _is_hex_character(line[right]):
        right += 1
    if left == start and right == end:
        return False
    token = line[left:right]
    hex_letters = sum(character.isalpha() for character in token)
    return len(token) >= 16 and hex_letters >= 4


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(
        start < span_end and end > span_start for span_start, span_end in spans
    )


def _is_compact_datetime(digits: str) -> bool:
    formats = {
        8: "%Y%m%d",
        12: "%Y%m%d%H%M",
        14: "%Y%m%d%H%M%S",
    }
    date_format = formats.get(len(digits))
    if date_format is None:
        return False
    try:
        datetime.strptime(digits, date_format)
    except ValueError:
        return False
    return True


def find_uid_like_numbers(
    text: str,
    *,
    path: str = "<text>",
    minimum_digits: int = MINIMUM_UID_DIGITS,
) -> list[Finding]:
    """Return long decimal-digit sequences that look like published UIDs."""
    findings: list[Finding] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        url_spans = [match.span() for match in URL_PATTERN.finditer(line)]
        index = 0
        while index < len(line):
            if _decimal_digit(line[index]) is None:
                index += 1
                continue
            start = index
            normalized_digits: list[str] = []
            while index < len(line):
                digit = _decimal_digit(line[index])
                if digit is None:
                    break
                normalized_digits.append(digit)
                index += 1
            end = index
            raw = line[start:end]
            normalized = "".join(normalized_digits)
            if len(normalized) < minimum_digits:
                continue
            if _is_inside_hex_token(line, start, end):
                continue
            if _overlaps(url_spans, start, end):
                continue
            if _is_compact_datetime(normalized):
                continue
            findings.append(
                Finding(
                    path=path,
                    line=line_number,
                    column=start + 1,
                    text=raw,
                    normalized=normalized,
                )
            )
    return findings


def should_scan_path(path: Path) -> bool:
    parts = path.parts
    if any(
        part in GENERATED_OR_LOCAL_PARTS or part in SENSITIVE_PARTS for part in parts
    ):
        return False
    if len(parts) >= 2 and parts[0] == "tests" and parts[1] == "fixtures":
        return False
    name = path.name
    if name.startswith(".env") and name != ".env.example":
        return False
    sensitive_name = (
        name.lower() in SENSITIVE_NAMES or path.stem.lower() in SENSITIVE_NAMES
    )
    if sensitive_name or path.suffix.lower() in SENSITIVE_SUFFIXES:
        return False
    return True


def _unignored_files(root: Path) -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return [
        Path(entry)
        for entry in result.stdout.decode("utf-8").split("\0")
        if entry
    ]


def scan_repository(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for relative_path in _unignored_files(root):
        if not should_scan_path(relative_path):
            continue
        path = root / relative_path
        if path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        findings.extend(find_uid_like_numbers(text, path=relative_path.as_posix()))
    return findings
