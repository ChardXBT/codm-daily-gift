# CODM Official Claim Safety Design

## Intent
Keep the daily gift claim idempotent and recoverable while stopping safely when the official store requires a person or returns an ambiguous result.

## Goals
- Persist an operation receipt before the irreversible submit.
- Persist provider cooldown and Retry-After state.
- Classify rate limits, CAPTCHA, session expiry, blocks, and ambiguous responses as non-retryable stops.
- Keep dry-run from opening a mutation path.
- Retain the existing Supervisor log and submit-latch contracts.

## Non-goals
No CAPTCHA solving, stealth browser flags, identity rotation, private endpoints, or automated redemption-code claims.

## Approach
Use small JSON artifacts under `artifacts/` and structured `RunResult` classifications in `bot.py`. The existing latch remains the once-per-day submit guard. A receipt adds operation identity and reconciliation metadata. A provider budget file blocks attempts until its persisted cooldown expires.

## Calls made
The repository already owns the claim flow and its tests, so the implementation extends `bot.py` instead of introducing a second service. The provider response classifier uses sanitized text and never logs raw store content.
