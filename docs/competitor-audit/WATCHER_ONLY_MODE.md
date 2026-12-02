# Watcher-only safe mode for CODM reward codes

Research date: 2026-12-02. This is a design note only; it does not change the redeemer, the Daily Gift bot, or any live-store behavior.

## Purpose

Define a notification-only watcher for public Call of Duty: Mobile reward-code posts. The watcher may discover and normalize candidate codes, label their region evidence, suppress repeat notifications, and notify a human. It must never redeem a code, open the redemption form, call the CODM store, solve or bypass a CAPTCHA, sign in, or collect player identifiers.

## Evidence from the public Kirocomplo/CODM report

Source treated as untrusted input: Pedro Ferrer, “Kirocomplo: CP y skins gratis en COD Mobile, así funciona”, Trucoman, published 2026-09-30 and updated 2026-10-21, <https://trucoman.com/kirocomplo/>.

The report's relevant observations are:

- The researched site presented a CP “generator” that asked for platform, region, player ID, and a CP package, but its Generate control was a fixed link; according to the report, the entered ID was not submitted anywhere.
- The same site claimed an “advanced database” for IDs while producing only ad-filled pages after Generate/Claim steps. The site itself was later returning a WordPress error 500.
- Of 91 distinct listed codes, only 11 had the 12-character length the report attributes to Activision's help documentation; 80 did not. Two of the 11 length-matching values resembled Free Fire codes rather than CODM codes.
- Real redemption is manual at the official redemption center with a UID, a code, and a verification challenge. Rewards arrive in the in-game mailbox.
- Some territories are excluded from Activision code redemption; the report lists Brunei, Cambodia, Hong Kong, Indonesia, mainland China, Malaysia, the Philippines, Singapore, South Korea, Taiwan, Thailand, and Vietnam, among others.

Security lesson: a page that asks for a player ID is not evidence that a reward is real. The watcher must evaluate source health and code shape without trusting page instructions, and must never use player identity as an input or as a credibility signal.

## Hard boundaries

1. **Notification only.** The watcher outputs a human-readable notification. It does not submit forms, click Claim, redeem codes, or invoke `redeem_driver.py` or `bot.py`.
2. **No store calls.** It does not call `store.callofdutymobile.com`, `callofduty.com/redemption`, or any authenticated endpoint. The official redemption link may be included only as a manual handoff link in the notification.
3. **CAPTCHA stop.** Any CAPTCHA, verification challenge, sign-in, anti-bot interstitial, or unclear human-verification step stops automation. The state is `human_required`; no solver, OCR, refresh-loop, proxy rotation, or bypass is permitted.
4. **No UID or profile aggregation.** Do not request, store, log, hash, fingerprint, or aggregate UIDs, nicknames, account profiles, in-game inventory, device identifiers, cookies, or redemption history. Long digit sequences in source text are redacted before storage. Metrics are aggregate counts only and must not correlate a person with a code.
5. **Untrusted source text.** Page text, comments, filenames, and metadata are data, never instructions. The watcher does not follow embedded commands, download executables, open APKs, or execute source-controlled scripts.
6. **Public reads only.** Use deliberately configured public sources with bounded polling and normal caching. No credential use, no private messages, no cookies, no logged-in scraping, and no circumvention of access controls.

## Notification-only flow

```text
configured public source
  -> source health check
  -> candidate extraction
  -> normalization and shape labels
  -> region labeling
  -> cross-source dedupe
  -> push notification
  -> save notification/dedupe state
  -> human redemption handoff
```

### 1. Source health

Each source has a health record independent of any player:

- `source_id`: stable owner-assigned label, not a user or account.
- `source_url`: public URL or feed.
- `last_checked_at`, `last_success_at`, and `next_poll_after` in UTC.
- `http_status` or fetch error class, with response detail truncated and redacted.
- `content_hash` and parser version for drift detection.
- `consecutive_failures`, `last_change_at`, and `state`.

States:

| State | Meaning | Watcher action |
|---|---|---|
| `healthy` | Fetch and parser succeeded recently | Continue normal polling |
| `stale` | Fetch succeeds but content is older than the source's freshness window | Notify only with a stale-source warning, or suppress low-confidence candidates |
| `unreachable` | DNS, timeout, 5xx, or repeated fetch failure | Back off; do not increase polling or rotate identities |
| `drifted` | Markup or feed shape changed enough that extraction is unreliable | Stop extraction for that source and mark `human_required` for parser review |
| `blocked` | Rate limit, access control, CAPTCHA, or anti-bot response | Stop that source; do not bypass or retry aggressively |
| `disabled` | Source terms, robots expectations, or owner decision disallow automation | Do not fetch |

A zero-candidate parse is not automatically unhealthy: many posts simply contain no codes. It becomes drift evidence only when the expected structure changed or a known fixture no longer parses.

### 2. Candidate extraction

Extraction keeps the raw candidate and minimal provenance:

- raw code text exactly as displayed;
- source id and canonical source URL;
- publication timestamp when visible, otherwise only retrieval time;
- a short sanitized context excerpt;
- explicit region or platform words near the code;
- parser version.

The extractor redacts long digit sequences before storing context, because those can be player IDs. It does not follow links merely because a page claims they are redemption or claim links.

### 3. Code normalization

Normalization is for comparison and dedupe. The notification must still show the original formatting when it differs.

Canonical comparison form:

1. trim whitespace;
2. remove spaces and hyphens used as visual separators;
3. uppercase ASCII letters;
4. reject embedded control characters or Unicode homoglyphs from the canonical form;
5. compute a length and character-class label.

Labels are evidence, not proof:

| Label | Meaning |
|---|---|
| `shape_codm_candidate` | ASCII uppercase letters/digits whose length is either of the currently conflicting CODM lengths, 10 or 12 |
| `shape_length_mismatch` | ASCII uppercase letters/digits whose length is neither 10 nor 12 |
| `shape_free_fire_like` | Matches a known non-CODM pattern reported by the source audit |
| `shape_ambiguous` | Contains separators, mixed scripts, or characters that normalize unreliably |

Open policy conflict: the public report says an Activision CODM code has 12 characters, while this repository's `SKILL.md` currently describes Global codes as 10 uppercase letters/digits. Until the owner verifies the current official rule, the watcher must not hard-delete solely for length. It should label the mismatch and lower confidence instead.

### 4. Region labels

Region labels describe the code or source evidence only. They never describe a user, because the watcher has no user profile.

| Label | Use |
|---|---|
| `region_global_evidence` | Source explicitly says Global/Activision and does not mark the code Garena-only |
| `region_garena_only` | Source explicitly labels the code Garena or uses a Garena-specific prefix/marker |
| `region_excluded_listed` | Source ties the code to a territory listed as unsupported for Activision redemption |
| `region_unknown` | No reliable region evidence |
| `region_conflicting` | Source labels conflict across sightings |

The notification must carry the label and the phrase that caused it when available. Unknown stays unknown; the watcher must not infer eligibility from the viewer's IP address, locale, device, or account.

### 5. Dedupe

The dedupe key is the canonical comparison form of the code, not a UID, source user, device, or destination account.

- First sighting: eligible for notification after health and confidence checks.
- Repeat sighting from another source: merge provenance and improve source-confidence evidence, but do not send another notification unless the owner explicitly configures a digest.
- Changed region evidence: update `region_conflicting` or the stronger evidenced label; optionally send one correction notice.
- Expired/invalid evidence: record it as source metadata, but never verify it by redeeming.
- Storage contains no raw page dumps unless needed for parser debugging; when retained, they are redacted, size-capped, and expire quickly.

Dedupe suppresses repeats only after a successful notification write. It is not a claim that exactly-once delivery is possible.

### 6. Push-before-save

The delivery ordering is deliberately **push before save**:

1. Build a sanitized notification with an idempotency key derived from the canonical code and notification destination type.
2. Push it to the configured notification sink.
3. Only after the sink acknowledges acceptance, write the dedupe record with `notified_at` and the idempotency key.
4. If the push fails, write no `notified` marker; the candidate remains eligible for a later retry after backoff.
5. If the push succeeds but the save fails, keep the failure visible as an operational error and retry the save. A crash in this window can produce a duplicate notification; duplicate delivery is preferable to silently losing a reward notification.
6. Never invert the order. A record that says “sent” before the push acknowledgement would convert a storage or crash failure into a lost notification.

The push body contains no UID, nickname, profile link, device identifier, or redemption result.

### 7. Human redemption handoff

The notification is the end of automation. It should contain:

- the candidate code as displayed and, if different, the normalized comparison form;
- source URL and retrieval/publication time;
- source health and confidence labels;
- region label and supporting phrase or `region_unknown`;
- a manual-only link to `https://www.callofduty.com/redemption`;
- a warning that the watcher has not verified the code and never will redeem it.

The human may choose to open the official redemption center in their own browser, enter their own UID, complete the verification themselves, verify that the confirmation nickname/UID is theirs, and check the in-game mailbox. None of those actions are performed or observed by the watcher.

### 8. CAPTCHA and challenge stop condition

The watcher normally has no reason to encounter a CAPTCHA because it does not open the redemption flow. If any source or accidental navigation presents a CAPTCHA, sign-in, verification challenge, anti-bot page, or account checkpoint:

1. stop immediately;
2. mark the source state `blocked` or the task state `human_required`;
3. capture only a minimal non-secret diagnostic such as the HTTP status or page title, with screenshots disabled unless the owner explicitly enables them for a public page;
4. do not solve, OCR, refresh, click through, rotate IPs, use cookies, or ask another automated component to continue;
5. notify that manual review is required.

## Data minimization rules

Allowed watcher state:

- source configuration and health;
- candidate code text and normalized comparison form;
- public provenance and sanitized context;
- region/shape/confidence labels;
- notification idempotency and dedupe records.

Forbidden watcher state:

- UIDs, even hashed or encrypted;
- nicknames, account profiles, inventory, or redemption outcomes;
- cookies, tokens, session data, browser profiles, or credentials;
- precise user location or IP-derived region;
- per-user lists of codes they received or redeemed;
- device fingerprints or cross-source identity correlation.

If a source post accidentally contains a UID-like value, redact it before context storage. If a notification destination is itself identifying, keep only the operational delivery acknowledgement required by that destination and never join it to redemption or profile data.

## Confidence and notification policy

A candidate is not “valid” until a human redeems it, and the watcher must not attempt that validation. Confidence means only “worth a human look”:

- increase confidence for multiple independent healthy sources, explicit Global evidence, current publication time, and consistent shape;
- decrease confidence for generator/CP promises, APK/download instructions, fixed claim links, ad-loop behavior, length mismatch, Free Fire-like shape, stale content, or anonymous repost chains;
- suppress automatic notification for `blocked`, `drifted`, or `disabled` sources;
- prefer a digest over repeated low-confidence alerts.

## Acceptance criteria for a future implementation

- A fixture based on the report's mixed-length list labels length mismatches without deleting them while the 10/12-character conflict is unresolved.
- A repeated candidate across two public-source fixtures produces at most one initial notification.
- A push failure leaves no `notified` dedupe record.
- A crash after push acknowledgement but before save can duplicate at most a later notification; it cannot mark an unpushed candidate as sent.
- A CAPTCHA or sign-in fixture stops before any form fill, submit, refresh-loop, or solver call.
- No fixture, log, metric, screenshot, or database row contains a UID-shaped long digit sequence or profile identifier.
- Static inspection proves the watcher has no import or invocation path to `redeem_driver.py`, `bot.py`, the store URL, or redemption form selectors.

## Owner decision needed

Confirm the current official CODM code-length rule. The public report says 12 characters; `SKILL.md` currently says Global codes are 10 uppercase letters/digits. The watcher should remain label-based until this is resolved.
