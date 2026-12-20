"""Drive the extra free gifts pass against a local copy of the store.

The fake store mirrors what the live store did on 2026-12-20:

- after the player id is validated (POST /validate returns a shortId), the
  page loads POST /productPage/dynamicSkuInfo with that shortId; an
  anonymous copy (empty userId) loads first and must be ignored;
- each item is a tile [data-testid=sku-item-tile-<id>] carrying
  capture-custom-pricing-scheme, around a card
  [data-testid=sku-item-inner-container-<id>] whose price slot reads
  CLAIM GIFT for a free item and a price for a paid one;
- CLAIM GIFT opens ".sheet-dialog.freebie-redeem-modal" with a single
  [data-testid=claim-button]; that button POSTs a form to
  /claim-freebie-reward with skuId and pricingScheme=FREEBIE, the store
  answers {"RESULT_CODE":0}, and the dialog turns into "GIFT CLAIMED"
  with a paid upsell (BUY FOR C$6.99) that must never be clicked.

Every API host is the real one, served locally through page.route, so no
request leaves the machine.
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import freebies  # noqa: E402
from freebies import Outcome  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dynamic-sku-info-2026-12-20.json"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
BACKPACK = "com.activision.callofduty.webstore2_a_0_0"
DAILY = "com.activision.callofduty.shooter.tier_1d_0_0"
PAID_BUNDLE = "com.activision.callofduty.webstore_24_0_0"
CP_PACK = "CODMSTORE-80-10_88_8"
STORE_URL = "https://store.test/codm"
UID = "PLAYER-TEST"
CORS = {"Access-Control-Allow-Origin": "*"}

STORE_HTML = """
<input id="userId">
<div id="rank"></div>
<div id="list"></div>
<div id="dialogs"></div>
<script>
const SKU_URL = "https://shopapi.codashop.com/productPage/dynamicSkuInfo";
const CLAIM_URL = "https://order-sg.codashop.com/claim-freebie-reward";
window.claimClicks = 0;
window.dialogOpens = 0;
window.buyClicks = 0;
fetch(SKU_URL, {method: "POST", headers: {"Content-Type": "text/plain"},
  body: JSON.stringify({userId: ""})});
document.getElementById("userId").addEventListener("blur", async () => {
  const value = document.getElementById("userId").value;
  const v = await (await fetch("https://order-sg.codashop.com/validate", {
    method: "POST", headers: {"Content-Type": "text/plain"},
    body: JSON.stringify({userId: value})})).json();
  document.getElementById("rank").textContent = "MP Rank: Legendary";
  const user = v.skuUser !== undefined ? v.skuUser : v.result.shortId;
  const data = await (await fetch(SKU_URL, {method: "POST",
    headers: {"Content-Type": "text/plain"},
    body: JSON.stringify({userId: user})})).json();
  render(data.skus);
});
function render(skus) {
  const list = document.getElementById("list");
  list.innerHTML = "";
  for (const sku of skus) {
    const pg = sku._page || {};
    const scheme = pg.scheme !== undefined ? pg.scheme : sku.pricing.pricingScheme;
    const free = scheme === "FREEBIE";
    const claimed = pg.claimed !== undefined ? pg.claimed
      : (sku.Status === "PURCHASE_LIMIT_REACHED");
    const slot = pg.slot !== undefined ? pg.slot
      : (claimed ? "Claimed" : (free ? "CLAIM GIFT" : "C$" + sku.pricing.skuPrices.price));
    const tile = document.createElement("div");
    tile.dataset.testid = "sku-item-tile-" + sku.Id;
    if (scheme !== null) tile.setAttribute("capture-custom-pricing-scheme", scheme);
    tile.setAttribute("capture-custom-sku-id", sku.Id);
    tile.setAttribute("capture-custom-sku-name", sku.SkuName);
    const inner = document.createElement("div");
    inner.dataset.testid = "sku-item-inner-container-" + sku.Id;
    inner.className = "sku-card__inner-container" + (free && !pg.noFreeClass ? " sku-card--freebie" : "");
    inner.innerHTML =
      (claimed ? '<div data-testid="purchased-overlay"><span>Claimed</span></div>' : "") +
      '<div class="sku-info-section"><span>' + (pg.cardTitle || sku.SkuName) + '</span>' +
      '<div>' + (sku.SkuSubtitle || "") + '</div>' + (pg.cardExtra || "") + '</div>' +
      '<div class="price-section" data-testid="sku-item-starting-price-' + sku.Id + '">' +
      '<div class="price-section__price"><span style="display:none">From</span>' +
      '<div><span class="price-section__price__price-container__amount">' + slot +
      '</span></div></div></div>';
    tile.appendChild(inner);
    list.appendChild(tile);
    if (pg.duplicate) list.appendChild(tile.cloneNode(true));
    inner.querySelector(".price-section__price__price-container__amount")
      .addEventListener("click", () => openDialog(sku, inner));
  }
}
function openDialog(sku, inner) {
  const pg = sku._page || {};
  window.dialogOpens += 1;
  if (pg.directClaim) { postClaim(sku, inner, null); return; }
  if (pg.noDialog) return;
  const host = document.getElementById("dialogs");
  host.innerHTML =
    '<div role="dialog" style="width:0;height:0;overflow:visible">' +
    '<div class="sheet-dialog freebie-redeem-modal" style="position:fixed;top:40px;left:40px;width:600px;height:400px;background:#fff">' +
    '<div class="freebie-redeem-modal__header" data-testid="freebie-redeem-modal">' +
    '<span data-testid="modal-title">' + (pg.dialogTitle || "CLAIM GIFT") + '</span>' +
    '<button type="button" data-testid="close-button">X</button></div>' +
    '<div id="dlg-body"><p>You are about to claim your Gift</p><div>' + (pg.dialogItem || sku.SkuName) +
    '</div><div>' + (sku.SkuSubtitle || "") + '</div>' + (pg.dialogExtra || "") + '</div>' +
    '<div id="dlg-footer"><button type="button" data-testid="claim-button"' +
    (pg.buttonDisabled ? " disabled" : "") + '>' + (pg.buttonText || "CLAIM GIFT") + '</button>' +
    (pg.secondButton ? '<button type="button" data-testid="claim-button">CLAIM</button>' : "") +
    '</div></div></div>';
  host.querySelector("[data-testid=close-button]").onclick = () => { host.innerHTML = ""; };
  for (const button of host.querySelectorAll("[data-testid=claim-button]")) {
    button.onclick = () => {
      window.claimClicks += 1;
      button.disabled = true;
      postClaim(sku, inner, host);
    };
  }
  if (pg.alreadyClaimedDialog) showClaimed(host, inner);
}
async function postClaim(sku, inner, host) {
  const pg = sku._page || {};
  const url = pg.claimUrl || CLAIM_URL;
  const body = pg.claimBody || ("shopLang=en_CA&user.userId=SHORT1&status=A&skuId=" +
    encodeURIComponent(pg.postSku || sku.Id) + "&pricingScheme=FREEBIE");
  let data;
  try {
    const res = await fetch(url, {method: "POST",
      headers: {"Content-Type": "application/x-www-form-urlencoded"}, body});
    data = await res.json();
  } catch (e) {
    data = {RESULT_CODE: -1, errorMsg: ""};
  }
  if (pg.silent) return;
  if (data.RESULT_CODE === 0) {
    if (host) showClaimed(host, inner);
  } else if (host && data.errorMsg) {
    const err = document.createElement("span");
    err.dataset.testid = "error-prompt";
    err.textContent = data.errorMsg;
    host.querySelector("#dlg-footer").prepend(err);
  }
}
function showClaimed(host, inner) {
  host.querySelector("[data-testid=modal-title]").textContent = "GIFT CLAIMED";
  host.querySelector("#dlg-body").innerHTML =
    "<p>Please check your COD:M inbox for your reward. While you are here, " +
    "check out the following offer!</p><div>460 CP</div><div>400 + 60 WEB BONUS</div>";
  host.querySelector("#dlg-footer").innerHTML =
    '<button type="button" id="buy">BUY FOR C$6.99</button>' +
    '<button type="button" id="continue">CONTINUE BROWSING</button>';
  host.querySelector("#buy").onclick = () => {
    window.buyClicks += 1;
    fetch("https://order-sg.codashop.com/initPayment.action", {method: "POST", body: "sku=x"});
  };
  const overlay = document.createElement("div");
  overlay.dataset.testid = "purchased-overlay";
  overlay.textContent = "Claimed";
  inner.prepend(overlay);
}
</script>
"""


def real_skus() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["skus"]


def sku(sku_id: str) -> dict:
    return copy.deepcopy(next(item for item in real_skus() if item["Id"] == sku_id))


def free_item(sku_id: str, name: str, **page) -> dict:
    """A second free item, built from the real backpack."""
    item = sku(BACKPACK)
    item["Id"] = sku_id
    item["VoucherId"] = sku_id
    for key in ("SkuName", "SkuTitle", "SkuDetailsTitle"):
        item[key] = name
    item["PackageInfo"]["title"] = name
    item["SkuSubtitle"] = item["PackageInfo"]["subtitle"] = "SUBTITLE " + name
    if page:
        item["_page"] = page
    return item


class FakeStore:
    """Server side of the fake store. Shared by every page of one test."""

    def __init__(self, skus: list[dict], *, claim_answer=None, sku_user=None, claim_status=200, records_claims=True):
        self.skus = skus
        self.claim_answer = claim_answer or {"RESULT_CODE": 0, "errorCode": "", "errorMsg": ""}
        self.claim_status = claim_status
        self.records_claims = records_claims  # False: answers OK but keeps the item on offer
        self.sku_user = sku_user  # None: the validated shortId
        self.claims: list[dict] = []  # bodies the store received
        self.payments = 0  # payment requests the store received
        self.payment_requests_seen = 0  # payment requests the page issued
        self.anonymous_loads = 0

    def by_id(self, sku_id: str) -> dict:
        return next(item for item in self.skus if item["Id"] == sku_id)

    def install(self, page) -> None:
        page.route("https://store.test/**", lambda route: route.fulfill(
            status=200, content_type="text/html", body=STORE_HTML))
        page.route("https://order-sg.codashop.com/validate", self._validate)
        page.route("https://shopapi.codashop.com/productPage/dynamicSkuInfo", self._sku_info)
        page.route("https://order-sg.codashop.com/claim-freebie-reward", self._claim)
        page.route("https://order-sg.codashop.com/initPayment.action", self._payment)
        page.on("request", self._seen)

    def _seen(self, request) -> None:
        if "initPayment" in request.url:
            self.payment_requests_seen += 1

    def _json(self, route, payload, status=200) -> None:
        route.fulfill(status=status, content_type="application/json",
                      headers=CORS, body=json.dumps(payload))

    def _validate(self, route) -> None:
        payload = {"result": {"type": "SUCCESS", "shortId": "SHORT1", "nickname": "TEST"}}
        if self.sku_user is not None:
            payload["skuUser"] = self.sku_user
        self._json(route, payload)

    def _sku_info(self, route) -> None:
        user = json.loads(route.request.post_data or "{}").get("userId")
        if not user:
            self.anonymous_loads += 1
            # The anonymous copy offers everything; it must never be used.
            anonymous = copy.deepcopy(self.skus)
            for item in anonymous:
                item["Status"] = "ACTIVE"
                if isinstance(item.get("PurchaseLimit"), dict):
                    item["PurchaseLimit"]["limitRemaining"] = 1
            self._json(route, {"skus": anonymous})
            return
        self._json(route, {"skus": self.skus})

    def _claim(self, route) -> None:
        body = route.request.post_data or ""
        self.claims.append({key: values[0] for key, values in parse_qs(body).items()})
        if self.claim_answer.get("RESULT_CODE") == 0 and self.claim_status == 200 and self.records_claims:
            sku_id = parse_qs(body).get("skuId", [""])[0]
            item = self.by_id(sku_id)
            if isinstance(item.get("PurchaseLimit"), dict):
                item["Status"] = "PURCHASE_LIMIT_REACHED"
                item["PurchaseLimit"]["limitRemaining"] = 0
        self._json(route, self.claim_answer, self.claim_status)

    def _payment(self, route) -> None:
        self.payments += 1
        self._json(route, {"ok": True})


class ExtraGiftsFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ledger = Path(directory.name) / "artifacts" / "extra-gifts.json"
        self.pages = []
        for name, value in (
            ("SKU_DATA_WAIT_STEPS", 16),
            ("DIALOG_CHECK_STEPS", 6),
            ("VERIFY_STEPS", 4),
        ):
            patcher = patch.object(freebies, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        for page in self.pages:
            try:
                page.close()
            except Exception:
                pass

    def run_pass(self, store: FakeStore, *, now=NOW, dry_run=False) -> freebies.ExtrasReport:
        def new_page():
            page = self.browser.new_page()
            store.install(page)
            self.pages.append(page)
            return page
        return freebies.run_pass(
            new_page, UID, ledger_path=self.ledger, dry_run=dry_run,
            store_url=STORE_URL, clock=lambda: now, sleep=lambda seconds: None,
        )

    def store(self, *extra: dict, **kwargs) -> FakeStore:
        skus = [sku(CP_PACK), sku(PAID_BUNDLE), sku(DAILY), sku(BACKPACK), *extra]
        return FakeStore(skus, **kwargs)

    def only(self, report: freebies.ExtrasReport, sku_id: str = BACKPACK) -> freebies.ItemResult:
        items = [item for item in report.items if item.sku_id == sku_id]
        self.assertEqual(len(items), 1, report.line)
        return items[0]

    def assert_nothing_sent(self, store: FakeStore) -> None:
        self.assertEqual(store.claims, [])
        self.assertEqual(store.payments, 0)
        self.assertEqual(store.payment_requests_seen, 0)

    # -- the happy path -------------------------------------------------

    def test_a_free_item_is_claimed_once_and_the_store_confirms_it(self):
        store = self.store()
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(len(store.claims), 1)
        self.assertEqual(store.claims[0]["skuId"], BACKPACK)
        self.assertEqual(store.claims[0]["pricingScheme"], "FREEBIE")
        # The post-claim dialog offers a paid pack; it is never touched.
        self.assertEqual(store.payments, 0)
        self.assertEqual(store.payment_requests_seen, 0)
        self.assertEqual(store.anonymous_loads, 2)  # first load and the recheck
        self.assertEqual(report.line, "extra gifts: FREE BACKPACK + CHARM: claimed (store confirmed)")
        ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(ledger["skus"][BACKPACK]["outcome"], "claimed")

    def test_the_next_run_sees_it_claimed_and_clicks_nothing(self):
        store = self.store()
        self.run_pass(store)
        report = self.run_pass(store, now=NOW + timedelta(days=1))
        self.assertIs(self.only(report).outcome, Outcome.ALREADY_CLAIMED)
        self.assertEqual(len(store.claims), 1)

    def test_two_free_items_are_both_claimed(self):
        second = free_item("com.activision.callofduty.webstore2_b_0_0", "FREE SPRAY")
        store = self.store(second)
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)
        self.assertIs(self.only(report, second["Id"]).outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(sorted(claim["skuId"] for claim in store.claims), sorted([BACKPACK, second["Id"]]))

    def test_an_item_named_like_a_sign_in_step_is_still_claimed(self):
        item = free_item("com.activision.callofduty.webstore2_c_0_0", "FREE LOGIN BONUS")
        store = FakeStore([sku(DAILY), item])
        report = self.run_pass(store)
        self.assertIs(self.only(report, item["Id"]).outcome, Outcome.CLAIMED, report.line)

    def test_an_item_without_a_limit_block_is_claimed(self):
        item = free_item("com.activision.callofduty.webstore2_d_0_0", "FREE STICKER")
        item["PurchaseLimit"] = None
        store = FakeStore([item])
        report = self.run_pass(store)
        # No limit means the store data cannot show "claimed"; the dialog
        # and the store's RESULT_CODE are the proof.
        self.assertIs(self.only(report, item["Id"]).outcome, Outcome.CLAIMED_UNCONFIRMED, report.line)
        self.assertEqual(len(store.claims), 1)

    def test_a_claim_made_directly_by_the_card_is_verified_not_repeated(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"directClaim": True}
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(len(store.claims), 1)

    def test_other_claim_wordings_are_still_claimed(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"slot": "FREE", "dialogTitle": "CLAIM REWARD", "buttonText": "CLAIM"}
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(len(store.claims), 1)

    def test_store_data_keyed_by_the_full_player_id_is_accepted(self):
        store = self.store(sku_user=UID)
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)

    def test_an_unreadable_ledger_clicks_nothing_that_run(self):
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text("{broken", encoding="utf-8")
        store = self.store()
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.SKIPPED, report.line)
        self.assertIn("ledger unreadable", item.reason)
        self.assertIn("attention: ledger was unreadable", report.line)
        self.assert_nothing_sent(store)
        again = self.run_pass(store, now=NOW + timedelta(minutes=5))
        self.assertIs(self.only(again).outcome, Outcome.CLAIMED, again.line)

    def test_a_free_tile_the_store_calls_unavailable_is_flagged(self):
        store = self.store()
        store.by_id(BACKPACK)["Status"] = "PAUSED"
        report = self.run_pass(store)
        self.assertIn("store data says not_available (status PAUSED)", report.line)
        self.assert_nothing_sent(store)

    # -- nothing to claim -----------------------------------------------

    def test_an_already_claimed_item_is_not_opened(self):
        store = self.store()
        backpack = store.by_id(BACKPACK)
        backpack["Status"] = "PURCHASE_LIMIT_REACHED"
        backpack["PurchaseLimit"]["limitRemaining"] = 0
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.ALREADY_CLAIMED)
        self.assert_nothing_sent(store)

    def test_no_extra_items_reports_none(self):
        store = FakeStore([sku(CP_PACK), sku(DAILY)])
        report = self.run_pass(store)
        self.assertEqual(report.line, "extra gifts: none on offer")
        self.assertTrue(report.checked)
        self.assert_nothing_sent(store)

    def test_an_unclaimed_daily_gift_is_left_to_the_daily_flow(self):
        store = FakeStore([sku(DAILY)])
        daily = store.by_id(DAILY)
        daily["Status"] = "ACTIVE"
        daily["PurchaseLimit"]["limitRemaining"] = 1
        report = self.run_pass(store)
        self.assertEqual(report.items, [])
        self.assert_nothing_sent(store)

    def test_dry_run_checks_everything_and_clicks_nothing(self):
        store = self.store()
        report = self.run_pass(store, dry_run=True)
        self.assertIs(self.only(report).outcome, Outcome.WOULD_CLAIM)
        self.assert_nothing_sent(store)

    # -- the page disagrees with the store data: never click ------------

    def assert_skipped(self, page: dict, reason: str, *, opened: bool = False) -> None:
        store = self.store()
        store.by_id(BACKPACK)["_page"] = page
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIn(item.outcome, (Outcome.SKIPPED,), report.line)
        self.assertIn(reason, item.reason)
        self.assert_nothing_sent(store)

    def test_a_tile_marked_paid_is_skipped(self):
        self.assert_skipped({"scheme": "PAID_CURRENCY"}, "page marks it as paid")

    def test_a_tile_with_no_free_marker_is_skipped(self):
        self.assert_skipped({"scheme": None, "noFreeClass": True}, "does not mark it as free")

    def test_a_price_in_the_price_slot_is_skipped(self):
        self.assert_skipped({"slot": "C$0.99"}, "card shows a price")

    def test_a_price_anywhere_on_the_card_is_skipped(self):
        self.assert_skipped({"cardExtra": "<div>Then C$4.99/month</div>"}, "card shows a price")

    def test_a_slot_that_is_not_claim_gift_is_skipped(self):
        self.assert_skipped({"slot": "GET"}, "does not read CLAIM GIFT")

    def test_a_card_for_another_item_is_skipped(self):
        self.assert_skipped({"cardTitle": "MYSTERY BOX"}, "title differs")

    def test_duplicate_cards_are_skipped(self):
        self.assert_skipped({"duplicate": True}, "2 cards")

    def test_a_dialog_with_a_price_is_skipped(self):
        self.assert_skipped({"dialogExtra": "<div>Total C$1.99</div>"}, "dialog shows a price")

    def test_a_dialog_with_a_buy_step_is_skipped(self):
        self.assert_skipped({"dialogExtra": "<div>Complete your purchase</div>"}, "purchase or sign-in")

    def test_a_dialog_asking_to_sign_in_is_skipped(self):
        self.assert_skipped({"dialogExtra": "<div>Sign in to continue</div>"}, "purchase or sign-in")

    def test_a_dialog_for_another_item_is_skipped(self):
        self.assert_skipped({"dialogItem": "400 CP"}, "different item")

    def test_a_dialog_that_is_not_a_claim_dialog_is_skipped(self):
        self.assert_skipped({"dialogTitle": "CHOOSE SERVER"}, "not a claim dialog")

    def test_an_unexpected_button_label_is_skipped(self):
        self.assert_skipped({"buttonText": "CONTINUE"}, "button text")

    def test_two_claim_buttons_are_skipped(self):
        self.assert_skipped({"secondButton": True}, "single claim button")

    def test_a_button_that_never_enables_is_not_clicked(self):
        self.assert_skipped({"buttonDisabled": True}, "never became clickable")

    def test_a_dialog_that_never_opens_is_skipped(self):
        self.assert_skipped({"noDialog": True}, "did not open")

    def test_a_dialog_already_saying_claimed_is_not_submitted(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"alreadyClaimedDialog": True}
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.ALREADY_CLAIMED)
        self.assert_nothing_sent(store)

    # -- the network guard ------------------------------------------------

    def test_a_claim_request_for_another_item_never_leaves_the_browser(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"postSku": PAID_BUNDLE}
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.REJECTED, report.line)
        self.assertIn("blocked", item.reason)
        self.assert_nothing_sent(store)

    def test_a_claim_request_without_the_free_scheme_is_blocked(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"claimBody": f"skuId={BACKPACK}&pricingScheme=PAID_CURRENCY"}
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.REJECTED, report.line)
        self.assert_nothing_sent(store)

    def test_a_claim_button_that_starts_a_payment_is_blocked(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"claimUrl": "https://order-sg.codashop.com/initPayment.action"}
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.REJECTED, report.line)
        self.assertIn("payment", item.reason)
        self.assertEqual(store.payments, 0)  # aborted before it left the browser
        self.assertEqual(store.claims, [])

    # -- store answers ----------------------------------------------------

    def test_a_store_rejection_is_reported_and_not_retried_the_same_day(self):
        store = self.store(claim_answer={"RESULT_CODE": 1, "errorCode": "E1", "errorMsg": "Not eligible"})
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.REJECTED, report.line)
        self.assertIn("Not eligible", item.reason)
        again = self.run_pass(store, now=NOW + timedelta(hours=2))
        self.assertIs(self.only(again).outcome, Outcome.SKIPPED)
        self.assertIn("already clicked", self.only(again).reason)
        self.assertEqual(len(store.claims), 1)

    def test_a_rejected_item_is_tried_again_the_next_store_day(self):
        store = self.store(claim_answer={"RESULT_CODE": 1, "errorMsg": "System busy"})
        self.run_pass(store)
        store.claim_answer = {"RESULT_CODE": 0, "errorCode": "", "errorMsg": ""}
        report = self.run_pass(store, now=NOW + timedelta(days=1))
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(len(store.claims), 2)

    def test_attempts_stop_after_the_daily_limit(self):
        store = self.store(claim_answer={"RESULT_CODE": 1, "errorMsg": "System busy"})
        for day in range(freebies.MAX_SUBMITS_PER_SKU):
            self.run_pass(store, now=NOW + timedelta(days=day))
        report = self.run_pass(store, now=NOW + timedelta(days=freebies.MAX_SUBMITS_PER_SKU))
        self.assertIn("without success", self.only(report).reason)
        self.assertEqual(len(store.claims), freebies.MAX_SUBMITS_PER_SKU)

    def test_already_claimed_answer_is_success(self):
        store = self.store(claim_answer={"RESULT_CODE": 5, "errorMsg": "Reward already claimed"})
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.ALREADY_CLAIMED, report.line)

    def test_an_http_error_is_a_rejection(self):
        store = self.store(claim_status=500, claim_answer={"RESULT_CODE": 0})
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.REJECTED, report.line)
        self.assertIn("HTTP 500", item.reason)

    def test_a_claim_the_store_never_recorded_is_unverified_and_retried(self):
        store = self.store(records_claims=False)
        report = self.run_pass(store)
        item = self.only(report)
        self.assertIs(item.outcome, Outcome.UNVERIFIED, report.line)
        self.assertIn("still lists it as unclaimed", item.reason)
        store.records_claims = True
        again = self.run_pass(store, now=NOW + timedelta(days=1))
        self.assertIs(self.only(again).outcome, Outcome.CLAIMED, again.line)
        self.assertEqual(len(store.claims), 2)

    def test_no_answer_on_the_page_but_the_store_recorded_it(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"silent": True}
        report = self.run_pass(store)
        self.assertIs(self.only(report).outcome, Outcome.CLAIMED, report.line)
        self.assertEqual(len(store.claims), 1)

    # -- store data problems: report, click nothing --------------------

    def test_only_anonymous_store_data_clicks_nothing(self):
        store = self.store(sku_user="")
        report = self.run_pass(store)
        self.assertEqual(report.line, "extra gifts: check failed (store data unavailable)")
        self.assertFalse(report.checked)
        self.assert_nothing_sent(store)

    def test_store_data_for_another_player_clicks_nothing(self):
        store = self.store(sku_user="OTHER9")
        report = self.run_pass(store)
        self.assertIn("different player", report.line)
        self.assert_nothing_sent(store)

    def test_a_tile_that_looks_free_but_is_paid_in_store_data_is_flagged(self):
        store = self.store()
        store.by_id(PAID_BUNDLE)["_page"] = {"scheme": "FREEBIE", "slot": "CLAIM GIFT"}
        report = self.run_pass(store)
        self.assertIn("attention: 400 CP + CRYO BOMB AS BONUS looks free on the page but store data says not_free", report.line)
        self.assertEqual([claim["skuId"] for claim in store.claims], [BACKPACK])

    def test_the_player_id_never_reaches_the_report(self):
        store = self.store()
        store.by_id(BACKPACK)["_page"] = {"dialogItem": f"FOR {UID}"}
        report = self.run_pass(store)
        self.assertNotIn(UID, report.line)


if __name__ == "__main__":
    unittest.main()
