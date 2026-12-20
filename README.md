# CODM Daily Gift Bot

Automatically claims the free Daily Gift from the Canadian Call of Duty: Mobile Web Store.

## Features

- One-shot execution — runs once, exits cleanly
- Headless Playwright browser (no manual Chrome needed)
- Semantically finds the Daily Gift (not by position)
- Detects already-claimed state
- Verifies the result
- Also claims any **extra free gifts** the store lists (for example a
  one-time "FREE BACKPACK + CHARM"), only after the store's data and the
  page both prove the item is free and unclaimed — see
  [Extra free gifts](#extra-free-gifts)
- UID stored locally in `.env`
- Logs each run to `run.log` and pushes to GitHub

## Requirements

- Python 3.10+
- Playwright + Chromium
- Git (for log syncing)

## Installation

```bash
git clone <repo-url>
cd codm-daily-gift
pip install -r requirements.txt
playwright install chromium
```

## Development

Install the runtime and test dependencies, then run the full suite:

```bash
python -m pip install -r requirements-dev.txt
playwright install chromium
python -m pytest -q
```

`requirements-dev.txt` includes `requirements.txt`, so a development install does not need both commands.

## Configuration

Copy `.env.example` to `.env` and add your CODM Player ID:

```bash
cp .env.example .env
```

```env
CODM_UID=your_call_of_duty_player_id
```

Find your Player ID in-game: **Player Profile > BASIC**.

> `.env` is gitignored and will never be committed. Do not share it.

## Usage

```bash
python bot.py
```

One execution performs one Daily Gift attempt, logs the result, then checks
the store for extra free gifts, and exits. There is no built-in scheduler —
use cron, Task Scheduler, or similar to run daily.

## Output

Successful claim or already-claimed:

```
Starting CODM Daily Gift bot...
Opening store...
Entering Player ID...
Finding Daily Gift...
Daily Gift already claimed.
PASS check inboxie UWU
2026-09-17 15:30:00 UTC - already claimed
```

Missing UID:

```
Starting CODM Daily Gift bot...
Add UID UWU
```

## Log

Each run appends a line to `run.log` with the UTC timestamp and the Daily
Gift result, and a line to `extra-gifts.log` with the extra free gifts
result. Both logs are auto-committed and pushed to GitHub after every run,
in one commit that contains nothing else.

Before forking or using your own repo, **clear the log**:

```bash
> run.log
```

Then commit and push the empty file:

```bash
git add run.log
git commit -m "clear log"
git push
```

## Supervisor contract

An external supervisor decides each day's outcome by grepping `run.log`
(case-insensitive regexes, one result line per run) and reading the exit
code. These strings and codes are a wire contract: keep them byte-identical.
`tests/test_state_machines.py` pins them (set `CODM_SUPERVISOR_ROOT` to a
supervisor checkout to cross-check its `config.yaml` as well).

| Supervisor reads | Value | Bot meaning |
| --- | --- | --- |
| success pattern | `claimed successfully`, `already claimed` | `ResultKind.CLAIMED` / `ALREADY_CLAIMED`, exit 0 |
| failure pattern | `error:`, `Add UID UWU`, `Traceback (most recent call last):` | `ResultKind.FAILED` / `CONFIG_MISSING`, exit 1 |
| transient pattern (relaunch) | `TimeoutError`, `net::ERR_INTERNET_DISCONNECTED`, `Could not resolve host`, `getaddrinfo failed` | only ever logged for a failure **before** the claim click |
| attention words (latch) | `signin`, `sign-in`, `captcha`, `challenge`, `auth`, `session_expired`, `account_restricted`, `blocked` | store and exception text carrying these is withheld |
| exit code | `0` / `1` / `75` | success / any other line / another run holds the lock (nothing logged) |

The supervisor checks transient first, then attention, then failure, then
success. A transient token after the claim click would relaunch the bot and
click Claim a second time, so:

- each run returns a `RunResult` (`kind`, `line`, `stage`, `stalled`).
  Retryability and the exit code come from those fields, never from parsing
  the line, and a post-submit result that carries a transient token cannot be
  constructed;
- every pipeline `Stage` declares its `SubmitPhase` (startup, pre-submit,
  post-submit). A stage name outside the vocabulary is `Stage.UNKNOWN` and is
  handled as post-submit;
- the submit latch (`artifacts/submit-latch.json`) reads as `LatchState`.
  Only a stamp from an earlier Toronto day is unarmed; a missing file is
  unarmed; anything unreadable, legacy or future-dated is `ARMED_UNKNOWN` and
  blocks the click for the day. A future-dated latch (a clock that ran ahead)
  keeps blocking until that day arrives; after checking the in-game inbox,
  delete `artifacts/submit-latch.json` by hand to clear it.

Two log lines differ from older versions, both after the claim click only: an
exception class whose name contains `TimeoutError` (for example
`ConnectTimeoutError`) is logged as `ClaimTimeout`, and an undeclared stage
is logged as `at unknown`. Both used to carry the Supervisor's retry token.

## Notes

- Independent community project. Not affiliated with Activision, Call of Duty, or Coda Payments.
- The bot uses a fresh headless browser each run — no persistent profile or stored cookies.
- Users are responsible for their own Player ID and configuration.

## Extra free gifts

Besides the Daily Gift, the store sometimes lists other free items, usually
limited to one per account and on offer for a few weeks (on 2026-12-20:
"FREE BACKPACK + CHARM", 2026-12-18 to 2027-01-10). They do not refresh
daily, so each is claimed once while it is on offer. `freebies.py` does this
after the Daily Gift result is in `run.log`, in its own browser, so it can
never change the Daily Gift result or the exit code.

An item is claimed only when **all** of these agree:

| Source | Must be true |
| --- | --- |
| Store data (`dynamicSkuInfo`, loaded for the validated player) | pricing scheme `FREEBIE`; price, price before tax and discount price exactly 0; no payment channel with a price; no loyalty points spent; not a variable price; buy URL is the store's `claim-freebie-reward` endpoint; status `ACTIVE`; in stock; a claim remaining; offer window open |
| The item's tile and card | tile marked `FREEBIE` (or card class `sku-card--freebie`); price slot reads `CLAIM GIFT`; no price anywhere on the card; same title as the store data; no "Claimed" overlay |
| The claim dialog | names the same item; no price; no buy, payment or sign-in words; exactly one enabled CLAIM button |
| The network | the one claim request names this item with `pricingScheme=FREEBIE`; any other claim request, a second one, and every payment request (`initPayment`, `/payment`, `/checkout`) is aborted before it leaves the browser |

Anything else — a disagreement, an unknown field, data for another player,
an unexpected dialog — means the item is **not clicked** and the reason is
logged. Only the dialog's claim button is clicked, once; after a claim the
dialog shows a paid offer (`BUY FOR C$6.99`) that is never touched. The
Daily Gift itself is left to the daily flow.

After a claim, the store is loaded again: `claimed (store confirmed)` means
the store's own data now shows the item claimed. A claim whose result is
unclear is retried on a later store day (store days start 00:00 UTC), on
at most three days without a confirmed claim; a click is never repeated on
the same store day. If the history file cannot be read, that run clicks
nothing and says so.
The per-item history is in `artifacts/extra-gifts.json` (not committed).

`extra-gifts.log` lines look like:

```
2026-12-20 12:38:52 UTC - extra gifts: FREE BACKPACK + CHARM: claimed (store confirmed)
2026-12-21 05:10:44 UTC - extra gifts: FREE BACKPACK + CHARM: already claimed
2026-12-22 05:09:13 UTC - extra gifts: none on offer
```

A line containing `attention:` means the page showed something that looked
free but the store data did not agree, so nothing was clicked; check it by
hand. Set `CODM_EXTRA_GIFTS=0` to turn the pass off. `CODM_DRY_RUN=1` runs
every check and clicks nothing.

## License

[MIT](LICENSE)
## Safety controls

The official daily-gift flow uses a durable submit latch and an operation receipt. The receipt is written before the claim click and stores only a request fingerprint. A post-submit timeout keeps the receipt and requires reconciliation before any later action.

Set `CODM_DRY_RUN=1` to load and inspect the official flow without opening the claim dialog or submitting a claim. A persisted provider cooldown blocks browser work until its deadline. CAPTCHA, session expiry, account restriction, rate limits, ambiguous results, and redemption-code flows stop with a human-required error.

The repository does not automate CAPTCHA solving, stealth browser behavior, identity rotation, private endpoints, or redemption-code submission.
