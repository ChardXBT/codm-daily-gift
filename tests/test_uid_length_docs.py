"""Regression tests for the documented CODM UID shape and length evidence."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class UidLengthDocsTests(unittest.TestCase):
    def test_skill_does_not_enforce_a_fixed_uid_length_range(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("usually 16–19 digits", skill)
        self.assertIn("do not reject or reformat a UID because of its length", skill)

    def test_primary_evidence_for_the_uid_decision_is_documented(self):
        evidence_path = ROOT / "docs" / "uid-length.md"
        self.assertTrue(evidence_path.exists(), "docs/uid-length.md is missing")
        evidence = evidence_path.read_text(encoding="utf-8")
        for needle in (
            "https://support.activision.com/cod-mobile/articles/call-of-duty-mobile-promotions",
            "https://activision.helpshift.com/hc/en/3-cod-mobile/faq/184-where-do-i-go-to-redeem-a-code/",
            "https://www.callofduty.com/redemption",
            "20 digits or so in length",
            "`type=\"number\"`",
            "removes non-digit characters",
            "no `maxlength` or `pattern` attribute",
            "does not state a fixed digit count",
            "localized Spanish, German and French copies still say approximately 20 digits",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, evidence)

    def test_uid_documentation_publishes_no_uid_like_number(self):
        evidence = (ROOT / "docs" / "uid-length.md").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?<![\d/])\d{10,}(?![\d/])", evidence))


if __name__ == "__main__":
    unittest.main()
