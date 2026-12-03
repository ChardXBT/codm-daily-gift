# CODM Official Claim Safety Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task.

**Goal:** Add durable idempotency, safe provider stops, persisted cooldowns, and dry-run behavior to the official CODM claim flow.

**Architecture:** Extend the existing structured `RunResult` and stage machine. Persist operation receipts and provider budgets as atomic JSON files beside the existing latch. Keep all external mutation behind dry-run, session, human-required, and provider-budget gates.

**Tech Stack:** Python 3.10+, Playwright, unittest, JSON artifacts.

**Spec:** `docs/superpowers/specs/2026-12-02-codm-official-claim-safety-design.md`

## Global Constraints

- Do not bypass CAPTCHA, rate limits, regional controls, or terms.
- Do not retry after submit, timeout, 5xx, ambiguous, stale, or provider-block signals.
- Do not write credentials or raw provider responses to logs.
- Preserve the existing Supervisor result lines and once-per-day latch.

## Review Focus

- A persisted cooldown must block before browser mutation.
- A receipt must be written before the claim click and identify the request.
- Dry-run must not click or arm the submit latch.
- CAPTCHA, session expiry, and provider blocks must stop without retry.
- A timeout after submit must retain the receipt for reconciliation.

### Task 1: Structured provider safety state

**Files:** `bot.py`, `tests/test_provider_safety.py`

- Add provider response classes and safe human-required result constructors.
- Add atomic JSON helpers for operation receipts and provider cooldown state.
- Test response classification, receipt round-trip, cooldown expiry, and blocked states.

### Task 2: Gate the claim flow

**Files:** `bot.py`, `tests/test_claim_flow.py`, `tests/test_provider_safety.py`

- Add dry-run and provider-budget gates before opening the claim dialog.
- Persist the receipt before the irreversible click.
- Classify dialog/store signals as human-required or provider-blocked.
- Test no click and no latch on dry-run or blocked states.

### Task 3: Remove unsafe redemption automation and document operations

**Files:** `redeem_driver.py`, `README.md`, `SKILL.md`, `docs/competitor-audit/IMPLEMENTATION_LOG.md`

- Disable the redemption-code driver with an explicit human-required stop.
- Document environment flags, artifacts, recovery rules, and prohibited techniques.
- Record exact verification, failures, recovery, and branch identifiers in the implementation log.

## Verification

- `python -m unittest discover -s tests -v`
- `python -m py_compile bot.py redeem_driver.py`
- `git diff --check`
