"""The documented development install must include the test runner."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIP_INSTALL = re.compile(r"pip install -r\s+([A-Za-z0-9_.\-/]+)")
INLINE_COMMENT = re.compile(r"\s+#")


def canonical_name(requirement: str) -> str:
    name = re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0]
    return name.strip().lower().replace("_", "-")


def requirement_entries(path: Path) -> list[str]:
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(INLINE_COMMENT.split(line, maxsplit=1)[0].strip())
    return entries


def transitive_requirements(path: Path, seen: set[Path] | None = None) -> list[str]:
    seen = set() if seen is None else seen
    path = path.resolve()
    if path in seen:
        raise ValueError(f"recursive requirements include: {path.name}")
    seen.add(path)
    requirements = []
    for entry in requirement_entries(path):
        if entry.startswith("-r "):
            requirements.extend(transitive_requirements(path.parent / entry[3:].strip(), seen))
        else:
            requirements.append(entry)
    return requirements


class DocumentedDevelopmentSetupTests(unittest.TestCase):
    def documented_requirement_files(self) -> list[Path]:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        return [ROOT / name for name in PIP_INSTALL.findall(readme)]

    def test_documented_install_path_includes_pytest(self):
        files = self.documented_requirement_files()
        self.assertTrue(files, "README.md does not document a pip requirements install")
        requirements = []
        for path in files:
            self.assertTrue(path.is_file(), f"documented requirements file is missing: {path.name}")
            requirements.extend(transitive_requirements(path))
        self.assertIn("pytest", {canonical_name(entry) for entry in requirements})

    def test_readme_documents_the_pytest_command(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("python -m pytest -q", readme)

    def test_documented_requirement_files_do_not_duplicate_a_package(self):
        files = self.documented_requirement_files()
        self.assertTrue(files, "README.md does not document a pip requirements install")
        for path in files:
            self.assertTrue(path.is_file(), f"documented requirements file is missing: {path.name}")
            names = [
                canonical_name(entry)
                for entry in requirement_entries(path)
                if not entry.startswith("-r ")
            ]
            self.assertEqual(len(names), len(set(names)), f"duplicate requirement in {path.name}")


if __name__ == "__main__":
    unittest.main()
