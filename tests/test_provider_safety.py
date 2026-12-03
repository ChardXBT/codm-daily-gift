import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot


class ProviderSafetyTests(unittest.TestCase):
    def test_classifies_human_required_provider_signals(self):
        self.assertIs(bot.classify_provider_response("captcha required"), bot.ProviderResponseClass.CAPTCHA)
        self.assertIs(bot.classify_provider_response("session expired"), bot.ProviderResponseClass.SESSION_EXPIRED)
        self.assertIs(bot.classify_provider_response("account restricted"), bot.ProviderResponseClass.BLOCKED)
        self.assertIs(bot.classify_provider_response("429 Retry-After: 60"), bot.ProviderResponseClass.RATE_LIMITED)

    def test_receipt_round_trip_is_sanitized_and_durable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt.json"
            receipt = bot.create_operation_receipt(path, "123456", now=datetime(2026, 12, 2, tzinfo=timezone.utc))
            loaded = bot.load_operation_receipt(path)
            self.assertEqual(loaded, receipt)
            self.assertEqual(set(json.loads(path.read_text())), {
                "operation_id", "request_fingerprint", "provider_response_class", "reconciliation_deadline", "status", "created_at"
            })
            self.assertNotIn("123456", path.read_text())

    def test_cooldown_blocks_until_persisted_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "budget.json"
            now = datetime(2026, 12, 2, tzinfo=timezone.utc)
            bot.record_provider_cooldown(path, until=now + timedelta(seconds=60), reason="429")
            self.assertTrue(bot.provider_cooldown_active(path, now))
            self.assertFalse(bot.provider_cooldown_active(path, now + timedelta(seconds=61)))

    def test_dry_run_result_is_not_success(self):
        result = bot.RunResult.dry_run()
        self.assertFalse(result.succeeded)
        self.assertFalse(result.retryable)
        self.assertIn("dry-run", result.line)


if __name__ == "__main__":
    unittest.main()
