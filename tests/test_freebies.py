"""Store-data rules for extra free gifts (freebies.py). No browser, no network.

The fixture is the store's own dynamicSkuInfo response for a validated
player, captured 2026-12-20, with player data removed. It lists 13 paid
items, the Daily Gift (already claimed) and one extra free item,
FREE BACKPACK + CHARM (unclaimed).
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import freebies  # noqa: E402
from freebies import Outcome, Verdict  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dynamic-sku-info-2026-12-20.json"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
BACKPACK = "com.activision.callofduty.webstore2_a_0_0"
DAILY = "com.activision.callofduty.shooter.tier_1d_0_0"
PAID_BUNDLE = "com.activision.callofduty.webstore_24_0_0"


def real_skus() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["skus"]


def sku(sku_id: str) -> dict:
    return copy.deepcopy(next(item for item in real_skus() if item["Id"] == sku_id))


def classify(item: object) -> freebies.SkuDecision:
    return freebies.classify_sku(item, NOW.timestamp())


class RealStoreDataTests(unittest.TestCase):
    def test_only_the_backpack_is_claimable(self):
        decisions = freebies.classify_all(real_skus(), NOW.timestamp())
        verdicts = {d.sku_id: d.verdict for d in decisions}
        self.assertEqual(
            [sku_id for sku_id, verdict in verdicts.items() if verdict is Verdict.CLAIMABLE],
            [BACKPACK],
        )
        self.assertIs(verdicts[DAILY], Verdict.DAILY_GIFT)
        paid = [sku_id for sku_id, verdict in verdicts.items() if verdict is Verdict.NOT_FREE]
        self.assertEqual(len(paid), 13)
        self.assertEqual(len(decisions), 15)

    def test_every_paid_item_is_refused_on_its_pricing_scheme(self):
        for item in real_skus():
            if item["pricing"]["pricingScheme"] == "FREEBIE":
                continue
            with self.subTest(item=item["Id"]):
                decision = classify(item)
                self.assertIs(decision.verdict, Verdict.NOT_FREE)

    def test_the_daily_gift_is_left_to_the_daily_flow_even_when_unclaimed(self):
        item = sku(DAILY)
        item["Status"] = "ACTIVE"
        item["PurchaseLimit"]["limitRemaining"] = 1
        self.assertIs(classify(item).verdict, Verdict.DAILY_GIFT)

    def test_backpack_titles_and_names(self):
        decision = classify(sku(BACKPACK))
        self.assertEqual(decision.title, "FREE BACKPACK + CHARM")
        self.assertIn("FREE BACKPACK + CHARM", decision.titles)
        self.assertIn("PITCREW PACK BACKPACK + STAR TRACK CHARM", decision.names)


class FreeOnEveryAxisTests(unittest.TestCase):
    """A FREEBIE label alone is not enough: every price signal must be 0."""

    def assert_verdict(self, mutate, verdict: Verdict) -> None:
        item = sku(BACKPACK)
        mutate(item)
        self.assertIs(classify(item).verdict, verdict, classify(item))

    def test_a_nonzero_price_is_not_free(self):
        def mutate(item):
            item["pricing"]["skuPrices"]["price"] = 0.01
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_price_before_tax_is_not_free(self):
        def mutate(item):
            item["pricing"]["skuPrices"]["priceBeforeTax"] = 1.99
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_priced_payment_channel_is_not_free(self):
        def mutate(item):
            item["pricing"]["paymentChannelPrices"] = {
                "768": {"price": 0, "publisherPrice": 0, "priceBreakdown": {"totalPrice": 2.49}}
            }
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_zero_priced_payment_channel_is_still_free(self):
        def mutate(item):
            item["pricing"]["paymentChannelPrices"] = {
                "768": {"price": 0, "publisherPrice": 0.0, "priceBreakdown": {"totalPrice": 0}}
            }
        self.assert_verdict(mutate, Verdict.CLAIMABLE)

    def test_a_variable_price_is_not_free(self):
        def mutate(item):
            item["IsVariableSku"] = True
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_spending_loyalty_points_is_not_free(self):
        def mutate(item):
            item["LoyaltyCurrency"]["burned"] = 50.0
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_the_payment_endpoint_is_not_free(self):
        def mutate(item):
            item["BuyUrl"] = "https://order-sg.codashop.com/initPayment.action"
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_claim_endpoint_on_another_host_is_not_free(self):
        def mutate(item):
            item["BuyUrl"] = "https://claims.example.com/claim-freebie-reward"
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_plain_http_claim_endpoint_is_not_free(self):
        def mutate(item):
            item["BuyUrl"] = "http://order-sg.codashop.com/claim-freebie-reward"
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_non_freebie_promotion_is_not_free(self):
        def mutate(item):
            item["PromoInfo"] = {"promotionType": "DISCOUNT"}
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_paid_scheme_with_a_zero_price_is_not_free(self):
        def mutate(item):
            item["pricing"]["pricingScheme"] = "PAID_CURRENCY"
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_missing_scheme_is_not_free(self):
        def mutate(item):
            del item["pricing"]["pricingScheme"]
        self.assert_verdict(mutate, Verdict.NOT_FREE)

    def test_a_price_that_is_not_a_number_is_unrecognized(self):
        for value in ("0", None, True, False, float("nan"), [0]):
            with self.subTest(value=value):
                def mutate(item, value=value):
                    item["pricing"]["skuPrices"]["price"] = value
                self.assert_verdict(mutate, Verdict.UNRECOGNIZED)

    def test_missing_price_blocks_are_unrecognized(self):
        def no_prices(item):
            del item["pricing"]["skuPrices"]
        def no_pricing(item):
            del item["pricing"]
        def odd_channels(item):
            item["pricing"]["paymentChannelPrices"] = ["768"]
        for mutate in (no_prices, no_pricing, odd_channels):
            with self.subTest(mutate=mutate.__name__):
                self.assert_verdict(mutate, Verdict.UNRECOGNIZED)


class AvailabilityTests(unittest.TestCase):
    def assert_verdict(self, mutate, verdict: Verdict) -> None:
        item = sku(BACKPACK)
        mutate(item)
        self.assertIs(classify(item).verdict, verdict, classify(item))

    def test_limit_reached_status_is_already_claimed(self):
        def mutate(item):
            item["Status"] = "PURCHASE_LIMIT_REACHED"
        self.assert_verdict(mutate, Verdict.ALREADY_CLAIMED)

    def test_no_remaining_claims_is_already_claimed(self):
        def mutate(item):
            item["PurchaseLimit"]["limitRemaining"] = 0
        self.assert_verdict(mutate, Verdict.ALREADY_CLAIMED)

    def test_an_unreadable_limit_is_unrecognized(self):
        def text_limit(item):
            item["PurchaseLimit"]["limitRemaining"] = "1"
        def list_limit(item):
            item["PurchaseLimit"] = [1]
        for mutate in (text_limit, list_limit):
            with self.subTest(mutate=mutate.__name__):
                self.assert_verdict(mutate, Verdict.UNRECOGNIZED)

    def test_no_limit_block_is_still_claimable(self):
        def mutate(item):
            item["PurchaseLimit"] = None
        self.assert_verdict(mutate, Verdict.CLAIMABLE)

    def test_an_inactive_item_is_not_available(self):
        def mutate(item):
            item["Status"] = "INACTIVE"
        self.assert_verdict(mutate, Verdict.NOT_AVAILABLE)

    def test_out_of_stock_is_not_available(self):
        def mutate(item):
            item["HasStock"] = False
        self.assert_verdict(mutate, Verdict.NOT_AVAILABLE)

    def test_an_offer_that_has_not_started_is_not_available(self):
        def mutate(item):
            item["StartTimeUnix"] = int(NOW.timestamp()) + 3600
        self.assert_verdict(mutate, Verdict.NOT_AVAILABLE)

    def test_an_offer_that_has_ended_is_not_available(self):
        def mutate(item):
            item["EndTimeUnix"] = int(NOW.timestamp()) - 1
        self.assert_verdict(mutate, Verdict.NOT_AVAILABLE)

    def test_an_open_ended_offer_is_claimable(self):
        def mutate(item):
            item["EndTimeUnix"] = 0
        self.assert_verdict(mutate, Verdict.CLAIMABLE)

    def test_unreadable_times_are_unrecognized(self):
        def mutate(item):
            item["EndTimeUnix"] = "soon"
        self.assert_verdict(mutate, Verdict.UNRECOGNIZED)

    def test_an_unusual_id_is_unrecognized(self):
        for value in ("", None, "a'b", "a b", "x" * 200, 5):
            with self.subTest(value=value):
                def mutate(item, value=value):
                    item["Id"] = value
                self.assert_verdict(mutate, Verdict.UNRECOGNIZED)

    def test_an_item_that_is_not_an_object_is_unrecognized(self):
        self.assertIs(classify("item").verdict, Verdict.UNRECOGNIZED)

    def test_payload_shape_is_checked(self):
        for payload in (None, [], {}, {"skus": []}, {"skus": "x"}):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    freebies.parse_sku_payload(payload)


class ClaimRequestGuardTests(unittest.TestCase):
    LIVE_BODY = (
        "shopLang=en_CA&user.userId=SHORT1&user.zoneId=&checkoutId=abc"
        f"&status=A&skuId={BACKPACK}&pricingScheme=FREEBIE&callOrderAPI=false"
    )

    def test_the_live_request_shape_matches(self):
        self.assertTrue(freebies.claim_request_matches(self.LIVE_BODY, BACKPACK))

    def test_another_item_or_scheme_is_refused(self):
        self.assertFalse(freebies.claim_request_matches(self.LIVE_BODY, DAILY))
        paid = self.LIVE_BODY.replace("pricingScheme=FREEBIE", "pricingScheme=PAID_CURRENCY")
        self.assertFalse(freebies.claim_request_matches(paid, BACKPACK))
        doubled = self.LIVE_BODY + f"&skuId={PAID_BUNDLE}"
        self.assertFalse(freebies.claim_request_matches(doubled, BACKPACK))
        no_scheme = self.LIVE_BODY.replace("&pricingScheme=FREEBIE", "")
        self.assertFalse(freebies.claim_request_matches(no_scheme, BACKPACK))

    def test_a_json_body_with_the_same_fields_matches(self):
        body = json.dumps({"skuId": BACKPACK, "pricingScheme": "FREEBIE"})
        self.assertTrue(freebies.claim_request_matches(body, BACKPACK))
        self.assertFalse(freebies.claim_request_matches("{not json", BACKPACK))

    def test_no_expected_item_refuses_everything(self):
        self.assertFalse(freebies.claim_request_matches(self.LIVE_BODY, ""))
        self.assertFalse(freebies.claim_request_matches(None, BACKPACK))

    def test_url_classes(self):
        self.assertTrue(freebies.is_claim_url("https://order-sg.codashop.com/claim-freebie-reward"))
        self.assertFalse(freebies.is_claim_url("https://evil.example/claim-freebie-reward"))
        self.assertTrue(freebies.is_payment_url("https://order-sg.codashop.com/initPayment.action"))
        self.assertTrue(freebies.is_payment_url("https://x.codashop.com/v2/checkout/start"))
        self.assertFalse(freebies.is_payment_url("https://shopapi.codashop.com/productPage/dynamicSkuInfo"))
        self.assertFalse(freebies.is_payment_url("https://x.test/a?next=/payment"))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "artifacts" / "extra-gifts.json"
        self.decision = classify(sku(BACKPACK))

    def test_a_missing_ledger_is_empty(self):
        ledger, note = freebies.load_ledger(self.path)
        self.assertEqual(ledger["skus"], {})
        self.assertEqual(note, "")

    def test_a_click_blocks_the_same_store_day_only(self):
        ledger, _ = freebies.load_ledger(self.path)
        freebies.record_submit(self.path, ledger, self.decision, NOW)
        reloaded, _ = freebies.load_ledger(self.path)
        self.assertIn("already clicked", freebies.submit_block_reason(reloaded, BACKPACK, NOW + timedelta(hours=11)))
        self.assertEqual(freebies.submit_block_reason(reloaded, BACKPACK, NOW + timedelta(hours=12, minutes=1)), "")

    def test_the_store_day_is_utc(self):
        # 23:30 UTC and 00:30 UTC are different store days (limits refresh
        # at 00:00 UTC), though both are the same day in Toronto.
        late = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
        ledger, _ = freebies.load_ledger(self.path)
        freebies.record_submit(self.path, ledger, self.decision, late)
        self.assertEqual(freebies.submit_block_reason(ledger, BACKPACK, late + timedelta(hours=1)), "")

    def test_attempts_stop_after_the_limit(self):
        ledger, _ = freebies.load_ledger(self.path)
        for day in range(freebies.MAX_SUBMITS_PER_SKU):
            freebies.record_submit(self.path, ledger, self.decision, NOW - timedelta(days=day + 1))
        reason = freebies.submit_block_reason(ledger, BACKPACK, NOW)
        self.assertIn("without success", reason)

    def test_an_unreadable_or_naive_stamp_blocks(self):
        for stamp in ("not a time", "2026-12-19T10:00:00"):
            with self.subTest(stamp=stamp):
                ledger = {"version": 1, "skus": {BACKPACK: {"submits": [stamp]}}}
                self.assertTrue(freebies.submit_block_reason(ledger, BACKPACK, NOW))
                self.assertTrue(freebies.clicked_today(ledger, BACKPACK, NOW))

    def test_confirmed_claims_do_not_count_toward_the_limit(self):
        # A weekly or unlimited free item claimed on 3 earlier days is
        # still claimed on the 4th.
        ledger, _ = freebies.load_ledger(self.path)
        for week in (3, 2, 1):
            moment = NOW - timedelta(weeks=week)
            freebies.record_submit(self.path, ledger, self.decision, moment)
            freebies.record_outcome(self.path, ledger, self.decision, Outcome.CLAIMED, moment)
        self.assertEqual(freebies.submit_block_reason(ledger, BACKPACK, NOW), "")

    def test_unconfirmed_claims_still_count_toward_the_limit(self):
        ledger, _ = freebies.load_ledger(self.path)
        for day in (3, 2, 1):
            moment = NOW - timedelta(days=day)
            freebies.record_submit(self.path, ledger, self.decision, moment)
            freebies.record_outcome(self.path, ledger, self.decision, Outcome.CLAIMED_UNCONFIRMED, moment)
        self.assertIn("without success", freebies.submit_block_reason(ledger, BACKPACK, NOW))

    def test_a_ledger_that_is_not_utf8_is_set_aside(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"\xff\xfe{bad")
        ledger, note = freebies.load_ledger(self.path)
        self.assertEqual(ledger["skus"], {})
        self.assertEqual(note, freebies.LEDGER_RESTARTED)
        self.assertFalse(self.path.exists())

    def test_a_corrupt_ledger_is_set_aside_and_restarted(self):
        self.path.parent.mkdir(parents=True)
        for raw in ("{broken", "[]", json.dumps({"version": 9, "skus": {}}),
                    json.dumps({"version": 1, "skus": {"a": "x"}})):
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8")
                ledger, note = freebies.load_ledger(self.path)
                self.assertEqual(ledger["skus"], {})
                self.assertEqual(note, freebies.LEDGER_RESTARTED)
                self.assertFalse(self.path.exists())
        self.assertTrue(list(self.path.parent.glob("extra-gifts.json.corrupt-*")))

    def test_outcomes_are_saved(self):
        ledger, _ = freebies.load_ledger(self.path)
        freebies.record_submit(self.path, ledger, self.decision, NOW)
        freebies.record_outcome(self.path, ledger, self.decision, Outcome.CLAIMED, NOW)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        entry = saved["skus"][BACKPACK]
        self.assertEqual(entry["outcome"], "claimed")
        self.assertEqual(entry["title"], "FREE BACKPACK + CHARM")
        self.assertEqual(len(entry["submits"]), 1)


class ReportTests(unittest.TestCase):
    def test_lines_are_single_and_readable(self):
        report = freebies.ExtrasReport(items=[
            freebies.ItemResult("a", "FREE BACKPACK + CHARM", Outcome.CLAIMED),
            freebies.ItemResult("b", "FREE SPRAY", Outcome.SKIPPED, "card shows a price"),
        ])
        self.assertEqual(
            report.line,
            "extra gifts: FREE BACKPACK + CHARM: claimed (store confirmed); "
            "FREE SPRAY: not claimed - card shows a price",
        )
        self.assertEqual(freebies.ExtrasReport().line, "extra gifts: none on offer")
        failed = freebies.ExtrasReport(failure="store data unavailable")
        self.assertEqual(failed.line, "extra gifts: check failed (store data unavailable)")

    def test_store_text_is_cleaned_before_logging(self):
        self.assertEqual(freebies.safe_title("FREE\nGIFT\t<b>X</b>"), "FREE GIFT bX/b")
        self.assertNotIn("\n", freebies.safe_title("a\nb"))
        self.assertEqual(freebies.safe_title(""), "unnamed item")
        self.assertNotIn("PLAYER77", freebies.safe_title("for PLAYER77", "PLAYER77"))
        self.assertIn("[n]", freebies.safe_reason("ticket 12345678 failed"))

    def test_every_outcome_has_a_description(self):
        for outcome in Outcome:
            self.assertTrue(freebies.describe(freebies.ItemResult("a", "A", outcome)))

    def test_item_names_are_removed_before_word_checks(self):
        names = ("FREE LOGIN BONUS",)
        rest = freebies.without_names("CLAIM GIFT You are about to claim FREE LOGIN BONUS", names)
        self.assertIsNone(freebies.PURCHASE_WORDS.search(rest))
        self.assertIsNotNone(freebies.PURCHASE_WORDS.search("Sign in to claim"))

    def test_price_pattern(self):
        for text in ("C$6.99", "US$ 5", "$0.99", "6,99 EUR", "BUY FOR C$6.99", "€3"):
            with self.subTest(text=text):
                self.assertIsNotNone(freebies.PRICE_TEXT.search(text))
        for text in ("2,000 DARK RITUAL POINTS", "LIMIT: 1", "Ends: 20d 11h 32m", "CLAIM GIFT", "88 CP"):
            with self.subTest(text=text):
                self.assertIsNone(freebies.PRICE_TEXT.search(text))


if __name__ == "__main__":
    unittest.main()
