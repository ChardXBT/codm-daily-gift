"""Claim the store's other free gifts, besides the Daily Gift.

The store sometimes lists extra free items next to the Daily Gift, for
example "FREE BACKPACK + CHARM" with a limit of one per account. They do
not refresh daily, so each one is claimed once, while it is on offer.

An item is claimed only when the store's data and the rendered page agree
that it is free and not yet claimed by this player:

1. Store data. The page loads ``productPage/dynamicSkuInfo`` for the
   validated player. The item must have pricing scheme ``FREEBIE``, a
   price of exactly 0, no paid payment channel, no loyalty points spent,
   a fixed (not variable) price, the ``claim-freebie-reward`` endpoint,
   status ``ACTIVE``, stock, a claim remaining, and the current time
   inside its offer window.
2. The page. The item's tile is marked ``FREEBIE``, its price slot reads
   ``CLAIM GIFT``, the card shows no price, and the claim dialog names
   the same item, shows no price and offers one CLAIM button.

Any disagreement, unknown field, unexpected dialog or missing data skips
the item and says why. Payment endpoints are blocked at the network
layer for the whole pass, and only the dialog's claim button is clicked,
once. A ledger (``artifacts/extra-gifts.json``) stops a second click on
the same store day and stops after ``MAX_SUBMITS_PER_SKU`` tries.

This module never writes ``run.log``: the Supervisor reads that file for
the Daily Gift only. Results go to ``extra-gifts.log``.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

STORE_URL = "https://store.callofdutymobile.com/en-ca/codm"
STORE_HOST = "store.callofdutymobile.com"
API_HOST_SUFFIX = ".codashop.com"
SKU_INFO_PATH = "/productPage/dynamicSkuInfo"
VALIDATE_PATH = "/validate"
CLAIM_PATH = "/claim-freebie-reward"
FREEBIE_SCHEME = "FREEBIE"
DAILY_GIFT_TITLE = "DAILY GIFT"
CLAIM_GIFT_TEXT = "CLAIM GIFT"
# What a free item's price slot, dialog title and claim button may say.
# Live (2026-12-20): slot "CLAIM GIFT", title "CLAIM GIFT", button
# "CLAIM GIFT". A few other claim wordings are accepted so a relabel is
# not a missed gift; free-or-paid is decided by the store data and the
# network guard, never by these words.
CLAIM_LABEL = re.compile(r"^(?:CLAIM(?: (?:GIFT|REWARD|NOW|FREE|FOR FREE|ITEM))?|FREE|GET FREE)$")
CLAIM_DIALOG = ".freebie-redeem-modal:has([data-testid='freebie-redeem-modal'])"
SKU_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
# A price anywhere in a card or dialog: C$6.99, US$ 5, $0.99, 6,99 EUR...
PRICE_TEXT = re.compile(
    r"(?:\b[A-Z]{1,3}\s?\$|[$€£¥₹₩])\s*\d|\d[\d,]*[.,]\d{2}(?!\d)",
    re.IGNORECASE,
)
# Words that belong to a purchase, sign-in or payment step, never to a
# free claim dialog. The live claim dialog reads "CLAIM GIFT / You are
# about to claim your Gift / <item> / CLAIM GIFT".
PURCHASE_WORDS = re.compile(
    r"\b(?:buy|purchase|pay|payment|checkout|top[\s-]?up|card number|"
    r"sign[\s-]?in|log[\s-]?in|login|password)\b",
    re.IGNORECASE,
)
# Request paths that start a payment. They are aborted for the whole pass.
PAYMENT_PATH = re.compile(r"initpayment|/payment|/checkout|/pay(?:/|$)", re.IGNORECASE)

MAX_SUBMITS_PER_SKU = 3
LOAD_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 30
SKU_DATA_WAIT_STEPS = 120  # x 250 ms = 30 s after the player validates
CARD_WAIT_STEPS = 60  # x 250 ms = 15 s
DIALOG_CHECK_STEPS = 20  # x 500 ms = 10 s
VERIFY_STEPS = 30  # x 1000 ms = 30 s
ANSWER_WAIT_STEPS = 10  # x 500 ms = 5 s for the claim reply after the page settles
LEDGER_VERSION = 1
LEDGER_UNREADABLE = "ledger unreadable; nothing clicked this run"
LEDGER_RESTARTED = "ledger was unreadable and was set aside; nothing clicked this run"
TITLE_CHARS = re.compile(r"[^A-Za-z0-9 +&'!:.,()/#-]")


class Verdict(str, Enum):
    """What the store's data says about one item."""

    CLAIMABLE = "claimable"
    ALREADY_CLAIMED = "already_claimed"
    DAILY_GIFT = "daily_gift"  # claimed by bot.claim_flow, not here
    NOT_FREE = "not_free"
    NOT_AVAILABLE = "not_available"  # inactive, out of stock or outside its window
    UNRECOGNIZED = "unrecognized"  # data this module does not understand


class Outcome(str, Enum):
    """What happened to one free item in this pass."""

    CLAIMED = "claimed"  # dialog said claimed and the store data now agrees
    CLAIMED_UNCONFIRMED = "claimed_unconfirmed"  # dialog said claimed, recheck did not
    ALREADY_CLAIMED = "already_claimed"
    UNVERIFIED = "unverified"  # clicked, no proof either way; retried next store day
    REJECTED = "rejected"  # the store answered with an error
    SKIPPED = "skipped"  # not clicked, with a reason
    WOULD_CLAIM = "would_claim"  # dry run: every check passed, not clicked


SUBMITTED_OUTCOMES = frozenset({
    Outcome.CLAIMED,
    Outcome.CLAIMED_UNCONFIRMED,
    Outcome.UNVERIFIED,
    Outcome.REJECTED,
})


@dataclass(frozen=True)
class SkuDecision:
    sku_id: str
    title: str
    verdict: Verdict
    reason: str
    titles: tuple[str, ...] = ()  # every normalized title the store gives the item
    names: tuple[str, ...] = ()  # titles and subtitles, removed before word checks


@dataclass
class ItemResult:
    sku_id: str
    title: str
    outcome: Outcome
    reason: str = ""


@dataclass
class ExtrasReport:
    """One pass. ``line`` is the extra-gifts.log text."""

    items: list[ItemResult] = field(default_factory=list)
    attention: list[str] = field(default_factory=list)
    failure: str = ""
    checked: bool = False  # store data for this player was read

    @property
    def line(self) -> str:
        if self.failure and not self.items:
            body = f"extra gifts: check failed ({self.failure})"
        elif not self.items:
            body = "extra gifts: none on offer"
        else:
            parts = [
                f"{item.title}: {describe(item)}" for item in self.items
            ]
            body = "extra gifts: " + "; ".join(parts)
            if self.failure:
                body += f"; check stopped early ({self.failure})"
        if self.attention:
            body += "; attention: " + "; ".join(self.attention)
        return one_line(body)


def describe(item: ItemResult) -> str:
    text = {
        Outcome.CLAIMED: "claimed (store confirmed)",
        Outcome.CLAIMED_UNCONFIRMED: "claimed (dialog confirmed, store recheck pending)",
        Outcome.ALREADY_CLAIMED: "already claimed",
        Outcome.UNVERIFIED: "claim sent, result unverified (rechecked next run)",
        Outcome.REJECTED: "store rejected the claim",
        Outcome.SKIPPED: "not claimed",
        Outcome.WOULD_CLAIM: "free, not claimed (dry run)",
    }[item.outcome]
    return f"{text} - {item.reason}" if item.reason else text


def one_line(text: str) -> str:
    return " ".join(str(text).split()) or "-"


def normalize_title(value: object) -> str:
    return " ".join(str(value or "").split()).upper()


def safe_title(value: object, uid: str = "") -> str:
    """Store text made safe for a public log: one line, plain characters."""
    text = " ".join(str(value or "").split())
    if uid and len(uid) >= 4:
        text = text.replace(uid, "[redacted]")
    text = TITLE_CHARS.sub("", text)
    # Long digit runs look like player ids; the privacy guard rejects them.
    text = re.sub(r"\d{7,}", "[n]", text)
    return (text[:60].strip() or "unnamed item")


def safe_reason(value: object, uid: str = "") -> str:
    text = " ".join(str(value or "").split())
    if uid and len(uid) >= 4:
        text = text.replace(uid, "[redacted]")
    text = re.sub(r"\d{7,}", "[n]", text)
    return text[:120]


# --------------------------------------------------------------------------
# Store data


def _number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _zero_or_absent(value: object) -> bool:
    return value is None or (_number(value) and value == 0)


def sku_titles(sku: dict) -> tuple[str, ...]:
    titles = []
    package = sku.get("PackageInfo") if isinstance(sku.get("PackageInfo"), dict) else {}
    for value in (
        sku.get("SkuName"),
        sku.get("SkuTitle"),
        sku.get("SkuDetailsTitle"),
        package.get("title"),
    ):
        title = normalize_title(value)
        if title and title not in titles:
            titles.append(title)
    return tuple(titles)


def sku_names(sku: dict) -> tuple[str, ...]:
    names = list(sku_titles(sku))
    package = sku.get("PackageInfo") if isinstance(sku.get("PackageInfo"), dict) else {}
    for value in (sku.get("SkuSubtitle"), package.get("subtitle")):
        name = normalize_title(value)
        if name and name not in names:
            names.append(name)
    # Longest first, so a title is removed before a shorter part of it.
    return tuple(sorted(names, key=len, reverse=True))


def without_names(text: str, names: tuple[str, ...]) -> str:
    """Upper-cased text with the item's own names removed.

    A free item may be called "LOGIN BONUS"; its name must not read as a
    sign-in step. Everything else in the card or dialog is still checked.
    """
    remaining = normalize_title(text)
    for name in names:
        remaining = remaining.replace(name, " ")
    return remaining


def classify_sku(sku: object, now_unix: float) -> SkuDecision:
    """The store data's verdict on one item. Never raises."""
    if not isinstance(sku, dict):
        return SkuDecision("", "unnamed item", Verdict.UNRECOGNIZED, "item is not an object")
    sku_id = sku.get("Id")
    titles = sku_titles(sku)
    names = sku_names(sku)
    title = titles[0] if titles else "unnamed item"

    def decide(verdict: Verdict, reason: str) -> SkuDecision:
        return SkuDecision(str(sku_id or ""), title, verdict, reason, titles, names)

    if not isinstance(sku_id, str) or not SKU_ID.match(sku_id):
        return decide(Verdict.UNRECOGNIZED, "item id missing or unusual")
    pricing = sku.get("pricing")
    if not isinstance(pricing, dict):
        return decide(Verdict.UNRECOGNIZED, "pricing missing")
    scheme = pricing.get("pricingScheme")
    if scheme != FREEBIE_SCHEME:
        return decide(Verdict.NOT_FREE, f"pricing scheme {safe_reason(scheme)}")
    if DAILY_GIFT_TITLE in titles:
        return decide(Verdict.DAILY_GIFT, "the Daily Gift is claimed by the daily flow")

    # Free means free on every axis the store reports.
    if sku.get("IsVariableSku") not in (None, False):
        return decide(Verdict.NOT_FREE, "variable price")
    prices = pricing.get("skuPrices")
    if not isinstance(prices, dict):
        return decide(Verdict.UNRECOGNIZED, "price block missing")
    price = prices.get("price")
    if not _number(price):
        return decide(Verdict.UNRECOGNIZED, "price missing")
    if price != 0:
        return decide(Verdict.NOT_FREE, "price is not 0")
    for key in ("priceBeforeTax", "discountPrice"):
        if not _zero_or_absent(prices.get(key)):
            return decide(Verdict.NOT_FREE, f"{key} is not 0")
    channels = pricing.get("paymentChannelPrices")
    if channels not in (None, {}):
        if not isinstance(channels, dict):
            return decide(Verdict.UNRECOGNIZED, "payment channels unreadable")
        for channel in channels.values():
            if not isinstance(channel, dict):
                return decide(Verdict.UNRECOGNIZED, "payment channel unreadable")
            breakdown = channel.get("priceBreakdown")
            total = breakdown.get("totalPrice") if isinstance(breakdown, dict) else None
            for value in (channel.get("price"), channel.get("publisherPrice"), total):
                if not _zero_or_absent(value):
                    return decide(Verdict.NOT_FREE, "a payment channel has a price")
    loyalty = sku.get("LoyaltyCurrency")
    if isinstance(loyalty, dict) and not _zero_or_absent(loyalty.get("burned")):
        return decide(Verdict.NOT_FREE, "costs loyalty points")
    promo = sku.get("PromoInfo")
    if isinstance(promo, dict) and promo.get("promotionType") not in (None, FREEBIE_SCHEME):
        return decide(Verdict.NOT_FREE, "promotion is not a freebie")
    buy_url = sku.get("BuyUrl")
    parsed = urlparse(buy_url) if isinstance(buy_url, str) else None
    if (
        parsed is None
        or parsed.scheme != "https"
        or not (parsed.hostname or "").endswith(API_HOST_SUFFIX)
        or not parsed.path.rstrip("/").endswith(CLAIM_PATH)
    ):
        return decide(Verdict.NOT_FREE, "not the free-claim endpoint")

    # Free. Is it still claimable by this player?
    status = sku.get("Status")
    limit = sku.get("PurchaseLimit")
    if status == "PURCHASE_LIMIT_REACHED":
        return decide(Verdict.ALREADY_CLAIMED, "limit reached")
    if isinstance(limit, dict):
        remaining = limit.get("limitRemaining")
        if not _number(remaining):
            return decide(Verdict.UNRECOGNIZED, "claim limit unreadable")
        if remaining <= 0:
            return decide(Verdict.ALREADY_CLAIMED, "no claims remaining")
    elif limit is not None:
        return decide(Verdict.UNRECOGNIZED, "claim limit unreadable")
    if status != "ACTIVE":
        return decide(Verdict.NOT_AVAILABLE, f"status {safe_reason(status)}")
    if sku.get("HasStock") is not True:
        return decide(Verdict.NOT_AVAILABLE, "out of stock")
    start = sku.get("StartTimeUnix")
    end = sku.get("EndTimeUnix")
    if start is not None and not _number(start):
        return decide(Verdict.UNRECOGNIZED, "start time unreadable")
    if end is not None and not _number(end):
        return decide(Verdict.UNRECOGNIZED, "end time unreadable")
    if _number(start) and start > now_unix:
        return decide(Verdict.NOT_AVAILABLE, "offer has not started")
    if _number(end) and end and end <= now_unix:
        return decide(Verdict.NOT_AVAILABLE, "offer has ended")
    return decide(Verdict.CLAIMABLE, "free and unclaimed")


def parse_sku_payload(payload: object) -> list[dict]:
    """The item list from a dynamicSkuInfo body. Raises ValueError."""
    if not isinstance(payload, dict):
        raise ValueError("store data is not an object")
    skus = payload.get("skus")
    if not isinstance(skus, list) or not skus:
        raise ValueError("store data has no items")
    return skus


def classify_all(skus: list, now_unix: float) -> list[SkuDecision]:
    return [classify_sku(sku, now_unix) for sku in skus]


def is_api_url(url: str, path: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").endswith(API_HOST_SUFFIX)
        and parsed.path.rstrip("/") == path
    )


def is_claim_url(url: str) -> bool:
    parsed = urlparse(url)
    return (
        (parsed.hostname or "").endswith(API_HOST_SUFFIX)
        and parsed.path.rstrip("/").endswith(CLAIM_PATH)
    )


def is_payment_url(url: str) -> bool:
    return bool(PAYMENT_PATH.search(urlparse(url).path or ""))


# --------------------------------------------------------------------------
# Ledger: per-item submit history, kept in the ignored artifacts/ folder.


def store_day(moment: datetime) -> date:
    """The store's day. Freebie limits reset at 00:00 UTC (refreshAtUnix)."""
    if moment.tzinfo is None:
        raise ValueError("timezone-aware datetime required")
    return moment.astimezone(timezone.utc).date()


def load_ledger(path: Path) -> tuple[dict, str]:
    """(ledger, note). A note means the history could not be read.

    The caller then clicks nothing this run, because today's click record
    may be lost. A corrupt file is moved aside so the next run starts a
    fresh history (the store's own data still says what is claimed).
    """
    empty = {"version": LEDGER_VERSION, "skus": {}}
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError:
        return empty, ""
    except OSError:
        return empty, LEDGER_UNREADABLE
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
        if (
            not isinstance(data, dict)
            or data.get("version") != LEDGER_VERSION
            or not isinstance(data.get("skus"), dict)
        ):
            raise ValueError("unexpected ledger shape")
        for entry in data["skus"].values():
            if not isinstance(entry, dict) or not isinstance(entry.get("submits", []), list):
                raise ValueError("unexpected ledger entry")
        return data, ""
    except ValueError:  # includes UnicodeDecodeError and JSON errors
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        try:
            os.replace(path, path.with_name(f"{path.name}.corrupt-{stamp}"))
        except OSError:
            return empty, LEDGER_UNREADABLE
        return empty, LEDGER_RESTARTED


def save_ledger(path: Path, ledger: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(ledger, sort_keys=True, indent=1))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def ledger_entry(ledger: dict, decision: SkuDecision) -> dict:
    entry = ledger["skus"].setdefault(decision.sku_id, {})
    entry.setdefault("submits", [])
    entry["title"] = decision.title[:80]
    return entry


def clicked_today(ledger: dict, sku_id: str, now: datetime) -> bool:
    entry = ledger["skus"].get(sku_id)
    if not isinstance(entry, dict):
        return False
    today = store_day(now)
    for stamp in entry.get("submits", []):
        try:
            moment = datetime.fromisoformat(str(stamp))
        except ValueError:
            return True
        if moment.tzinfo is None or store_day(moment) >= today:
            return True
    return False


def submit_block_reason(ledger: dict, sku_id: str, now: datetime) -> str:
    """Why a click on this item must not happen now, or ''."""
    entry = ledger["skus"].get(sku_id)
    if not isinstance(entry, dict):
        return ""
    submits = entry.get("submits", [])
    today = store_day(now)
    days = []
    for stamp in submits:
        try:
            moment = datetime.fromisoformat(str(stamp))
            if moment.tzinfo is None:
                raise ValueError
        except ValueError:
            # An unreadable stamp may be today's click.
            return "an earlier click has an unreadable time; check the in-game inbox"
        days.append(store_day(moment))
    if any(day >= today for day in days):
        return "already clicked this store day; waiting for the store to update"
    # Only clicks since the last confirmed claim count toward the limit,
    # so an item that comes back (weekly, or with no limit) is claimed again.
    since = _parse_stamp(entry.get("last_claimed_at"))
    failed = [stamp for stamp in submits if since is None or _parse_stamp(stamp) > since]
    if len(failed) >= MAX_SUBMITS_PER_SKU:
        return f"clicked on {len(failed)} days without success; check the in-game inbox"
    return ""


def _parse_stamp(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def record_submit(ledger_path: Path, ledger: dict, decision: SkuDecision, now: datetime) -> None:
    entry = ledger_entry(ledger, decision)
    entry["submits"].append(now.isoformat())
    entry["outcome"] = "submitted"
    entry["updated_at"] = now.isoformat()
    save_ledger(ledger_path, ledger)


def record_outcome(ledger_path: Path, ledger: dict, decision: SkuDecision, outcome: Outcome, now: datetime, *, counts_as_claimed: bool = False) -> None:
    entry = ledger_entry(ledger, decision)
    entry["outcome"] = outcome.value
    entry["updated_at"] = now.isoformat()
    if counts_as_claimed or outcome in (Outcome.CLAIMED, Outcome.ALREADY_CLAIMED):
        entry.setdefault("claimed_at", now.isoformat())
        entry["last_claimed_at"] = now.isoformat()
    save_ledger(ledger_path, ledger)


# --------------------------------------------------------------------------
# Browser


@dataclass
class Capture:
    """Network facts collected from one page."""

    short_id: str = ""
    validated: bool = False
    sku_payload: Any = None
    sku_user: str = ""
    claim_requests: int = 0  # claim requests let through to the store
    claim_blocked: int = 0  # claim requests aborted by the guard
    claim_results: list[tuple[int, Any, str]] = field(default_factory=list)  # (HTTP status, RESULT_CODE, errorMsg)
    payment_blocked: int = 0
    expected_sku: str = ""  # the one item a claim request may name right now
    uid: str = ""  # the player id typed into the store


def claim_request_matches(post_data: str | None, sku_id: str) -> bool:
    """True when a claim request body claims exactly this free item.

    The live store posts a form: ...&skuId=<id>&pricingScheme=FREEBIE&...
    A JSON body with the same two fields is accepted too.
    """
    if not post_data or not sku_id:
        return False
    fields: dict[str, list[str]] = {}
    text = post_data.strip()
    if text.startswith("{"):
        try:
            body = json.loads(text)
        except ValueError:
            return False
        if not isinstance(body, dict):
            return False
        fields = {key: [str(value)] for key, value in body.items() if not isinstance(value, (dict, list))}
    else:
        fields = parse_qs(text, keep_blank_values=True)
    skus = fields.get("skuId", [])
    schemes = fields.get("pricingScheme", [])
    return (
        skus == [sku_id]
        and len(schemes) == 1
        and schemes[0].upper() == FREEBIE_SCHEME
    )


def attach(page, capture: Capture) -> None:
    """Record store responses and abort every payment request on this page."""

    def on_response(response) -> None:
        try:
            url = response.url
            if is_api_url(url, VALIDATE_PATH):
                body = response.json()
                result = body.get("result") if isinstance(body, dict) else None
                if isinstance(result, dict) and result.get("type") == "SUCCESS":
                    capture.validated = True
                    capture.short_id = str(result.get("shortId") or "")
            elif is_api_url(url, SKU_INFO_PATH):
                request_body = json.loads(response.request.post_data or "{}")
                user = str(request_body.get("userId") or "") if isinstance(request_body, dict) else ""
                if not user:
                    return  # the anonymous load, before the player id
                capture.sku_payload = response.json()
                capture.sku_user = user
            elif is_claim_url(url):
                status = int(response.status)
                code: Any = None
                message = ""
                try:
                    body = response.json()
                    if isinstance(body, dict):
                        code = body.get("RESULT_CODE")
                        message = str(body.get("errorMsg") or body.get("errorCode") or "")
                except Exception:
                    code = "unreadable"
                capture.claim_results.append((status, code, message))
        except Exception:
            # A body that is not JSON leaves the capture as it was; the
            # pass then reports "store data unavailable" and clicks nothing.
            return

    def guard_claim(route) -> None:
        # Only one claim request per item, and only for the item being
        # claimed, as a free item. Anything else never leaves the browser.
        try:
            request = route.request
            allowed = (
                request.method == "POST"
                and capture.claim_requests == 0
                and claim_request_matches(request.post_data, capture.expected_sku)
            )
        except Exception:
            allowed = False
        if allowed:
            capture.claim_requests += 1
            route.fallback()
        else:
            capture.claim_blocked += 1
            route.abort()

    def block_payment(route) -> None:
        capture.payment_blocked += 1
        route.abort()

    page.on("response", on_response)
    page.route(lambda url: is_payment_url(url), block_payment)
    page.route(lambda url: is_claim_url(url), guard_claim)


def open_store(page, uid: str, capture: Capture, url: str = STORE_URL) -> list[dict]:
    """Load the store for this player and return its item data.

    Raises on any load failure. Nothing is clicked except the player id
    field, so a failure here is always safe to retry.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    field_ = page.locator("#userId")
    field_.wait_for(state="visible", timeout=30000)
    field_.click()
    field_.fill(uid)
    field_.press("Tab")
    page.get_by_text("MP Rank:", exact=False).wait_for(state="visible", timeout=45000)
    for _ in range(SKU_DATA_WAIT_STEPS):
        if capture.sku_payload is not None and _same_player(capture):
            return parse_sku_payload(capture.sku_payload)
        page.wait_for_timeout(250)
    if capture.sku_payload is not None:
        raise LookupError("store data is for a different player")
    raise LookupError("store data unavailable")


def _same_player(capture: Capture) -> bool:
    # The item data must be the copy loaded for the player the store just
    # validated, not an anonymous or stale copy.
    if not capture.sku_user:
        return False
    if capture.sku_user == capture.uid:
        return True
    if capture.short_id:
        return capture.sku_user == capture.short_id
    return True


def _visible(locator) -> list:
    items = []
    for index in range(locator.count()):
        item = locator.nth(index)
        try:
            if item.is_visible():
                items.append(item)
        except Exception:
            continue
    return items


def _text(locator, timeout: int = 2000) -> str:
    return " ".join(locator.inner_text(timeout=timeout).split())


def find_card(page, sku_id: str):
    """(tile, inner card) for one item, or raise LookupError."""
    tiles = page.locator(f"[data-testid='sku-item-tile-{sku_id}']")
    inners = page.locator(f"[data-testid='sku-item-inner-container-{sku_id}']")
    for _ in range(CARD_WAIT_STEPS):
        shown = _visible(inners)
        if len(shown) == 1:
            tile_list = _visible(tiles)
            return (tile_list[0] if len(tile_list) == 1 else None), shown[0]
        if len(shown) > 1:
            raise LookupError(f"{len(shown)} cards for one item")
        page.wait_for_timeout(250)
    raise LookupError("card not shown on the page")


def card_check(page, decision: SkuDecision) -> tuple[Outcome | None, str]:
    """(None, '') when the card agrees the item is free and unclaimed.

    Otherwise the outcome to report and why the item was not clicked.
    """
    tile, card = find_card(page, decision.sku_id)
    overlay = card.locator("[data-testid='purchased-overlay']")
    if _visible(overlay):
        return Outcome.ALREADY_CLAIMED, "page shows it claimed"
    scheme = tile.get_attribute("capture-custom-pricing-scheme") if tile is not None else None
    classes = (card.get_attribute("class") or "").split()
    if scheme is not None and scheme != FREEBIE_SCHEME:
        return Outcome.SKIPPED, "page marks it as paid"
    if scheme != FREEBIE_SCHEME and "sku-card--freebie" not in classes:
        return Outcome.SKIPPED, "page does not mark it as free"
    text = _text(card)
    if PRICE_TEXT.search(without_names(text, decision.names)):
        return Outcome.SKIPPED, "card shows a price"
    price_slot = card.locator(f"[data-testid='sku-item-starting-price-{decision.sku_id}']")
    amount = price_slot.locator(".price-section__price__price-container__amount")
    slot = amount if amount.count() == 1 else price_slot
    if slot.count() != 1:
        return Outcome.SKIPPED, "price slot not found"
    slot_text = normalize_title(_text(slot))
    if slot_text == "CLAIMED":
        return Outcome.ALREADY_CLAIMED, "page shows it claimed"
    if not CLAIM_LABEL.match(slot_text):
        return Outcome.SKIPPED, "price slot does not read CLAIM GIFT"
    card_text = normalize_title(text)
    if not any(title in card_text for title in decision.titles):
        return Outcome.SKIPPED, "card title differs from the store data"
    return None, ""


def dialog_claimed(dialog) -> bool:
    try:
        text = dialog.inner_text(timeout=1000).lower()
    except Exception:
        return False
    return "gift claimed" in text or ("claimed" in text and "inbox" in text)


def dialog_error(dialog) -> str:
    prompt = dialog.locator("[data-testid='error-prompt']")
    try:
        if prompt.count() and prompt.first.is_visible():
            return " ".join(prompt.first.inner_text(timeout=1000).split()) or "unknown error"
    except Exception:
        return ""
    return ""


def dialog_check(dialog, decision: SkuDecision) -> tuple[str, Any]:
    """('ok', button) when the open dialog is a free claim for this item.

    ('claimed', None) when it already says the gift was claimed; otherwise
    ('skip', reason).
    """
    if dialog_claimed(dialog):
        return "claimed", None
    error = dialog_error(dialog)
    if error:
        return "skip", f"store message before claiming: {error}"
    text = _text(dialog)
    rest = without_names(text, decision.names)
    if PRICE_TEXT.search(rest):
        return "skip", "dialog shows a price"
    if PURCHASE_WORDS.search(rest):
        return "skip", "dialog asks for a purchase or sign-in"
    upper = normalize_title(text)
    if not any(title in upper for title in decision.titles):
        return "skip", "dialog names a different item"
    title_el = dialog.locator("[data-testid='modal-title']")
    if title_el.count() == 1 and not CLAIM_LABEL.match(normalize_title(_text(title_el))):
        return "skip", "dialog is not a claim dialog"
    buttons = _visible(dialog.locator("[data-testid='claim-button']"))
    if len(buttons) != 1:
        return "skip", "dialog has no single claim button"
    button = buttons[0]
    if not CLAIM_LABEL.match(normalize_title(_text(button))):
        return "skip", "claim button text is unexpected"
    if not button.is_enabled():
        return "wait", None
    return "ok", button


def close_dialog(page) -> None:
    """Close the claim dialog with its X. Never clicks anything else: after
    a claim the dialog shows a paid offer with its own BUY button."""
    try:
        dialog = page.locator(CLAIM_DIALOG).first
        if dialog.count() and dialog.is_visible():
            close = dialog.locator("[data-testid='close-button']")
            if close.count() == 1:
                close.click(timeout=3000)
                page.wait_for_timeout(500)
    except Exception:
        return


def claim_one(
    page,
    decision: SkuDecision,
    capture: Capture,
    *,
    ledger: dict,
    ledger_path: Path,
    dry_run: bool,
    uid: str,
    clock: Callable[[], datetime],
    store_host: str = STORE_HOST,
) -> ItemResult:
    title = safe_title(decision.title, uid)

    def result(outcome: Outcome, reason: str = "") -> ItemResult:
        return ItemResult(decision.sku_id, title, outcome, safe_reason(reason, uid))

    blocked = submit_block_reason(ledger, decision.sku_id, clock())
    if blocked:
        return result(Outcome.SKIPPED, blocked)
    try:
        verdict, reason = card_check(page, decision)
    except LookupError as exc:
        return result(Outcome.SKIPPED, str(exc))
    if verdict is not None:
        return result(verdict, reason)
    if dry_run:
        return result(Outcome.WOULD_CLAIM, "")

    card = page.locator(f"[data-testid='sku-item-inner-container-{decision.sku_id}']").first
    # The price slot that card_check just read as a claim label.
    opener = card.locator(
        f"[data-testid='sku-item-starting-price-{decision.sku_id}'] "
        ".price-section__price__price-container__amount"
    )
    if opener.count() != 1:
        opener = card.get_by_text(CLAIM_GIFT_TEXT, exact=True)
    if opener.count() == 0:
        return result(Outcome.SKIPPED, "CLAIM GIFT control not found")
    # From here the network guard lets one claim request through, for
    # this item as a free item, and aborts any other.
    capture.expected_sku = decision.sku_id
    try:
        return _claim_with_dialog(page, card, opener, decision, capture, ledger, ledger_path, clock, result, store_host)
    finally:
        capture.expected_sku = ""


def _claim_with_dialog(page, card, opener, decision, capture, ledger, ledger_path, clock, result, store_host) -> ItemResult:
    # Clicking the card only opens the dialog; the claim is the dialog's
    # button. If the store ever claims on this click instead, the guard
    # counts the request and the result is verified, never sent again.
    opener.first.scroll_into_view_if_needed()
    opener.first.click(force=True)
    dialog = page.locator(CLAIM_DIALOG).first
    try:
        dialog.wait_for(state="visible", timeout=15000)
    except Exception:
        if capture.claim_requests:
            return _verify_after_submit(page, None, card, decision, capture, ledger, ledger_path, clock, result, record=True)
        if capture.claim_blocked:
            return result(Outcome.SKIPPED, "an unexpected claim request was blocked")
        return result(Outcome.SKIPPED, "claim dialog did not open")
    if urlparse(page.url).hostname != store_host:
        return result(Outcome.SKIPPED, "the store left its page")

    button = None
    for _ in range(DIALOG_CHECK_STEPS):
        if capture.claim_requests:
            return _verify_after_submit(page, dialog, card, decision, capture, ledger, ledger_path, clock, result, record=True)
        if capture.claim_blocked or capture.payment_blocked:
            close_dialog(page)
            return result(Outcome.SKIPPED, "an unexpected store request was blocked")
        state, value = dialog_check(dialog, decision)
        if state == "claimed":
            close_dialog(page)
            return result(Outcome.ALREADY_CLAIMED, "dialog shows it claimed")
        if state == "skip":
            close_dialog(page)
            return result(Outcome.SKIPPED, value)
        if state == "ok":
            button = value
            break
        page.wait_for_timeout(500)
    if button is None:
        close_dialog(page)
        return result(Outcome.SKIPPED, "claim button never became clickable")

    # The click may reach the store even if Playwright reports a failure,
    # so the submit is recorded first and never repeated this store day.
    try:
        record_submit(ledger_path, ledger, decision, clock())
    except OSError:
        close_dialog(page)
        return result(Outcome.SKIPPED, "could not record the click; not clicked")
    try:
        button.click(timeout=10000)
    except Exception:
        # Unknown whether the click landed; verification below decides.
        pass
    return _verify_after_submit(page, dialog, card, decision, capture, ledger, ledger_path, clock, result, record=False)


def _store_answer(capture: Capture) -> tuple[Outcome | None, str]:
    """The store's reply to the claim request, if one arrived."""
    for status, code, message in capture.claim_results:
        if status >= 400:
            return Outcome.REJECTED, f"claim request failed (HTTP {status})"
        if code == 0:
            continue
        if code is None and not message:
            continue
        if "already" in message.lower():
            return Outcome.ALREADY_CLAIMED, "store says already claimed"
        return Outcome.REJECTED, message or f"store result code {code}"
    if any(status < 400 and code == 0 for status, code, _ in capture.claim_results):
        return Outcome.CLAIMED_UNCONFIRMED, ""
    return None, ""


def _verify_after_submit(page, dialog, card, decision, capture, ledger, ledger_path, clock, result, *, record: bool) -> ItemResult:
    if record:
        try:
            record_submit(ledger_path, ledger, decision, clock())
        except OSError:
            pass  # the click already happened; report it either way
    outcome, reason = Outcome.UNVERIFIED, "no confirmation within 30 s"
    for _ in range(VERIFY_STEPS):
        if capture.payment_blocked:
            outcome, reason = Outcome.REJECTED, "a payment request was blocked"
            break
        if capture.claim_blocked and not capture.claim_requests:
            outcome, reason = Outcome.REJECTED, "the claim request did not match this item and was blocked"
            break
        answer, why = _store_answer(capture)
        if answer is not None and answer is not Outcome.CLAIMED_UNCONFIRMED:
            outcome, reason = answer, why
            break
        if dialog is not None:
            if dialog_claimed(dialog):
                outcome, reason = Outcome.CLAIMED_UNCONFIRMED, ""
                break
            error = dialog_error(dialog)
            if error:
                if "already" in error.lower():
                    outcome, reason = Outcome.ALREADY_CLAIMED, "store says already claimed"
                else:
                    outcome, reason = Outcome.REJECTED, error
                break
        try:
            if _visible(card.locator("[data-testid='purchased-overlay']")):
                outcome, reason = Outcome.CLAIMED_UNCONFIRMED, ""
                break
        except Exception:
            pass
        page.wait_for_timeout(1000)
    # The page can update before the store's reply is read here. The
    # store's own answer wins over what the page shows.
    for _ in range(ANSWER_WAIT_STEPS):
        if capture.claim_results or not capture.claim_requests:
            break
        page.wait_for_timeout(500)
    answer, why = _store_answer(capture)
    if answer in (Outcome.REJECTED, Outcome.ALREADY_CLAIMED):
        outcome, reason = answer, why
    elif answer is Outcome.CLAIMED_UNCONFIRMED and outcome is Outcome.UNVERIFIED:
        outcome, reason = answer, "store accepted the request"
    close_dialog(page)
    try:
        record_outcome(ledger_path, ledger, decision, outcome, clock())
    except OSError:
        pass
    return result(outcome, reason)


# --------------------------------------------------------------------------
# The pass


def page_free_cards(page) -> dict[str, str]:
    """{sku id: title} of every tile the page itself marks as a freebie."""
    found: dict[str, str] = {}
    try:
        tiles = page.locator("[capture-custom-pricing-scheme='FREEBIE']")
        for index in range(tiles.count()):
            tile = tiles.nth(index)
            sku_id = tile.get_attribute("capture-custom-sku-id") or ""
            name = tile.get_attribute("capture-custom-sku-name") or ""
            if SKU_ID.match(sku_id):
                found[sku_id] = name
    except Exception:
        return found
    return found


def run_pass(
    new_page: Callable[[], Any],
    uid: str,
    *,
    ledger_path: Path,
    dry_run: bool = False,
    store_url: str = STORE_URL,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep: Callable[[float], None] = time.sleep,
) -> ExtrasReport:
    """Find and claim every extra free item. Never raises.

    ``new_page`` returns a fresh page; each item is claimed from a fresh
    load so one item's dialog cannot leak into the next.
    """
    report = ExtrasReport()
    try:
        _run_pass(report, new_page, uid, ledger_path, dry_run, store_url, clock, sleep)
    except Exception as exc:  # the Daily Gift result must never depend on this pass
        if not report.failure:
            report.failure = f"unexpected {type(exc).__name__}"
    return report


def _load(new_page, uid, store_url, sleep) -> tuple[Any, Capture, list[dict]]:
    last: Exception | None = None
    for attempt in range(LOAD_ATTEMPTS):
        page = new_page()
        capture = Capture(uid=uid)
        attach(page, capture)
        try:
            return page, capture, open_store(page, uid, capture, store_url)
        except Exception as exc:
            last = exc
            try:
                page.close()
            except Exception:
                pass
            if attempt + 1 < LOAD_ATTEMPTS:
                sleep(RETRY_DELAY_SECONDS)
    raise _LoadFailed(_load_reason(last))


class _LoadFailed(Exception):
    pass


def _load_reason(exc: Exception | None) -> str:
    if isinstance(exc, (LookupError, ValueError)) and not isinstance(exc, UnicodeError):
        return str(exc)
    if exc is None:
        return "store did not load"
    name = type(exc).__name__
    return "store or player check timed out" if "Timeout" in name else f"store did not load ({name})"


def _run_pass(report, new_page, uid, ledger_path, dry_run, store_url, clock, sleep) -> None:
    ledger, note = load_ledger(ledger_path)
    if note:
        # Today's click record may be lost: check and report, click nothing.
        report.attention.append(note)
        dry_run = True
    try:
        page, capture, skus = _load(new_page, uid, store_url, sleep)
    except _LoadFailed as exc:
        report.failure = str(exc)
        return
    except ValueError as exc:
        report.failure = str(exc)
        return
    report.checked = True
    decisions = classify_all(skus, clock().timestamp())
    by_id = {d.sku_id: d for d in decisions if d.sku_id}

    # A tile the page marks free that the store data does not call
    # claimable or claimed is reported, never clicked.
    for sku_id, name in page_free_cards(page).items():
        decision = by_id.get(sku_id)
        if decision is None:
            report.attention.append(f"{safe_title(name, uid)} looks free on the page but is missing from store data")
        elif decision.verdict in (Verdict.NOT_FREE, Verdict.UNRECOGNIZED, Verdict.NOT_AVAILABLE):
            report.attention.append(
                f"{safe_title(decision.title, uid)} looks free on the page but store data says {decision.verdict.value} ({safe_reason(decision.reason, uid)})"
            )
    for decision in decisions:
        if decision.verdict is Verdict.UNRECOGNIZED and _looks_free(decision):
            report.attention.append(f"{safe_title(decision.title, uid)}: store data unrecognized ({decision.reason})")

    extras = [d for d in decisions if d.verdict in (Verdict.CLAIMABLE, Verdict.ALREADY_CLAIMED)]
    first = True
    for decision in extras:
        title = safe_title(decision.title, uid)
        if decision.verdict is Verdict.ALREADY_CLAIMED:
            report.items.append(ItemResult(decision.sku_id, title, Outcome.ALREADY_CLAIMED))
            entry = ledger["skus"].get(decision.sku_id)
            if isinstance(entry, dict) and entry.get("outcome") not in ("claimed", "already_claimed"):
                try:
                    record_outcome(ledger_path, ledger, decision, Outcome.CLAIMED if entry.get("submits") else Outcome.ALREADY_CLAIMED, clock())
                except OSError:
                    pass
            continue
        if not first:
            # Fresh load for each further item, and a fresh verdict.
            try:
                page.close()
            except Exception:
                pass
            try:
                page, capture, skus = _load(new_page, uid, store_url, sleep)
            except _LoadFailed as exc:
                report.items.append(ItemResult(decision.sku_id, title, Outcome.SKIPPED, safe_reason(str(exc), uid)))
                continue
            fresh = {d.sku_id: d for d in classify_all(skus, clock().timestamp())}.get(decision.sku_id)
            if fresh is None or fresh.verdict is not Verdict.CLAIMABLE:
                outcome = Outcome.ALREADY_CLAIMED if fresh and fresh.verdict is Verdict.ALREADY_CLAIMED else Outcome.SKIPPED
                report.items.append(ItemResult(decision.sku_id, title, outcome, "" if outcome is Outcome.ALREADY_CLAIMED else "no longer offered"))
                continue
            decision = fresh
        first = False
        try:
            item = claim_one(
                page, decision, capture,
                ledger=ledger, ledger_path=ledger_path, dry_run=dry_run, uid=uid, clock=clock,
                store_host=urlparse(store_url).hostname or STORE_HOST,
            )
        except Exception as exc:
            # Before the dialog button the click cannot have happened; the
            # ledger records it otherwise, so a later run never doubles it.
            submitted = clicked_today(ledger, decision.sku_id, clock())
            item = ItemResult(
                decision.sku_id, title,
                Outcome.UNVERIFIED if submitted else Outcome.SKIPPED,
                f"stopped by {type(exc).__name__}",
            )
        if note and item.outcome is Outcome.WOULD_CLAIM:
            item = ItemResult(item.sku_id, item.title, Outcome.SKIPPED, "ledger unreadable; claimed on the next run")
        report.items.append(item)

    # Re-read the store's own data for every item that was clicked.
    clicked = [
        item for item in report.items
        if item.outcome in (Outcome.CLAIMED_UNCONFIRMED, Outcome.UNVERIFIED, Outcome.REJECTED)
    ]
    try:
        page.close()
    except Exception:
        pass
    if not clicked:
        return
    try:
        page, _capture, skus = _load(new_page, uid, store_url, sleep)
    except _LoadFailed:
        return
    try:
        fresh = {d.sku_id: d for d in classify_all(skus, clock().timestamp())}
        for item in clicked:
            decision = fresh.get(item.sku_id)
            if decision is None:
                continue
            if decision.verdict is Verdict.ALREADY_CLAIMED:
                item.outcome, item.reason = Outcome.CLAIMED, ""
                try:
                    record_outcome(ledger_path, ledger, decision, Outcome.CLAIMED, clock())
                except OSError:
                    pass
            elif (
                decision.verdict is Verdict.CLAIMABLE
                and item.outcome is Outcome.CLAIMED_UNCONFIRMED
                and not _has_limit(skus, item.sku_id)
            ):
                # An item without a limit can never show "claimed" in the
                # store data; the store's reply is the best proof there is.
                try:
                    record_outcome(ledger_path, ledger, decision, Outcome.CLAIMED_UNCONFIRMED, clock(), counts_as_claimed=True)
                except OSError:
                    pass
            elif (
                decision.verdict is Verdict.CLAIMABLE
                and item.outcome is Outcome.CLAIMED_UNCONFIRMED
                and _has_limit(skus, item.sku_id)
            ):
                # The store still offers a limited item: the claim did
                # not land. Unverified, so the next store day tries again.
                item.outcome = Outcome.UNVERIFIED
                item.reason = "store still lists it as unclaimed"
                try:
                    record_outcome(ledger_path, ledger, decision, Outcome.UNVERIFIED, clock())
                except OSError:
                    pass
    finally:
        try:
            page.close()
        except Exception:
            pass


def _has_limit(skus: list, sku_id: str) -> bool:
    for sku in skus:
        if isinstance(sku, dict) and sku.get("Id") == sku_id:
            return isinstance(sku.get("PurchaseLimit"), dict)
    return False


def _looks_free(decision: SkuDecision) -> bool:
    return any("FREE" in title or "GIFT" in title for title in decision.titles)


def run_extra_gifts(uid: str, *, ledger_path: Path, dry_run: bool = False, store_url: str = STORE_URL) -> ExtrasReport:
    """Open a headless browser and run one pass. Never raises."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return ExtrasReport(failure=f"playwright unavailable ({type(exc).__name__})")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                return run_pass(browser.new_page, uid, ledger_path=ledger_path, dry_run=dry_run, store_url=store_url)
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return ExtrasReport(failure=f"browser failed ({type(exc).__name__})")


def append_log(path: Path, line: str, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    prefix = ""
    if path.exists() and path.stat().st_size:
        with open(path, "rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                prefix = "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{prefix}{stamp} - {one_line(line)}\n")
        handle.flush()
        os.fsync(handle.fileno())
