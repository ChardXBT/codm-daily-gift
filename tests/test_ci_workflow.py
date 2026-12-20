"""Keep the test workflow read-only and independent of the live installation."""
from pathlib import Path
import re
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def block(text: str, key: str, indent: int = 0) -> str:
    spaces = " " * indent
    match = re.search(
        rf"^{spaces}{re.escape(key)}:\n((?:{spaces}  [^\n]*\n)+)",
        text + "\n",
        re.MULTILINE,
    )
    if match is None:
        raise AssertionError(f"Missing block for {key}")
    return match.group(1)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(WORKFLOW.is_file(), "CI workflow is missing")
        self.source = WORKFLOW.read_text(encoding="utf-8")

    def test_only_read_access_and_no_private_inputs(self):
        self.assertEqual(block(self.source, "permissions").strip(), "contents: read")
        self.assertNotRegex(self.source.lower(), r"write|secrets\s*[.\[]|codm_uid|upload-artifact")
        self.assertIn("persist-credentials: false", self.source)

    def test_log_only_pushes_are_excluded_from_master(self):
        triggers = block(self.source, "on")
        push = block(triggers, "push", 2)
        self.assertEqual(block(push, "paths-ignore", 4).split(), ["-", "run.log", "-", "extra-gifts.log"])
        self.assertEqual(block(push, "branches", 4).strip(), "- master")
        self.assertRegex(triggers, r"(?m)^  pull_request:$")
        self.assertNotRegex(self.source, r"pull_request_target|schedule:|cron:")

    def test_bounded_linux_fixture_suite(self):
        job = block(block(self.source, "jobs"), "test", 2)
        self.assertIn("runs-on: ubuntu-latest", job)
        self.assertIn("timeout-minutes: 15", job)
        self.assertIn("cancel-in-progress: true", block(self.source, "concurrency"))
        self.assertIn("github.ref", block(self.source, "concurrency"))
        self.assertIn('python-version: "3.12"', job)
        self.assertEqual(
            re.findall(r"(?m)^      - run: (.+)$", job),
            [
                "python -m pip install -r requirements.txt pytest",
                "python -m playwright install --with-deps chromium",
                "python -m pytest -q",
            ],
        )
