"""Regression tests for the documented CODM redeem-code length evidence."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RedeemCodeLengthDocsTests(unittest.TestCase):
    def test_skill_does_not_enforce_a_fixed_global_code_length(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Global codes are 10 uppercase letters and digits", skill)
        self.assertIn("Do not reject a Global code solely because of its length", skill)

    def test_primary_evidence_for_the_length_decision_is_documented(self):
        evidence_path = ROOT / "docs" / "redeem-code-length.md"
        self.assertTrue(evidence_path.exists(), "docs/redeem-code-length.md is missing")
        evidence = evidence_path.read_text(encoding="utf-8")
        for needle in (
            "https://support.activision.com/cod-mobile/articles/call-of-duty-mobile-promotions",
            "https://activision.helpshift.com/hc/en/3-cod-mobile/faq/184-where-do-i-go-to-redeem-a-code/",
            "https://x.com/PlayCODMobile/status/2113345710557180147",
            "https://x.com/PlayCODMobile/status/2113345499151692113",
            "`VAMPIRES` (8 characters)",
            "`WEREWOLVES` (10 characters)",
            "no `maxlength` or `pattern` attribute",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, evidence)


if __name__ == "__main__":
    unittest.main()
