# Retry outcome catalog

This note is documentation only. It records what the offline claim fixtures pin about in-process retry eligibility, so a stalled step can be read from test evidence. The fixtures are the invented `RunResult` values and queued outcomes already present in the tests.

## Evidence pin

- Current `master` HEAD used for this catalog: `b0aa942e49d3b7762b356c96a819da5e2b869ec5`.
- Issue #21 recorded the default branch at `3c7c15c5d0b11993fb6e489a7f22d9bce0ffac69`. Between those two commits, `tests/test_retries.py` and `tests/test_state_machines.py` are unchanged. The later commit appends one line each to `run.log` and `extra-gifts.log`.
- Primary sources: `tests/test_retries.py` and `tests/test_state_machines.py`.
- Existing coverage check: `IMPLICIT-STATE-MACHINES.md`, `README.md`, and `docs/` discuss retry tokens, post-submit guards, and log-line contracts in general. They do not tabulate the fake-runner attempted-call counts and terminal evidence for the six fixture cases below.

## How to read the tables

- **Observed**: an assertion in the named test.
- **Derived**: an inference from combining tests, from the queued fixture a test constructs, or from a production symbol those tests already import. Derived statements are labeled.
- **Gap**: a question the cited tests leave unanswered.
- Supervisor classification uses the synthetic helper `supervisor_classification` in `tests/test_state_machines.py`. That helper returns `transient_failed`, `attention`, `failed`, `completed`, or an empty string. This catalog records an empty helper result, and any line the tests never pass through the helper, as `unknown`.

The fake-runner harness is `RetryTests.run_with` in `tests/test_retries.py`. It patches `bot.run` with a queue of `RunResult` objects, patches `bot.time.sleep` to a no-op, and calls `bot.run_with_retries()`. The returned pair is `(attempted bot.run calls, terminal RunResult)`.

`stall(stage)` in `tests/test_retries.py` is `bot.failure_line(TimeoutError("Timeout 30000ms exceeded"), stage)`.

## Required fake-runner cases

These six cases are the comparison requested by issue #21. Attempted-call counts and terminal evidence below are the assertions those tests make.

| Case | Test in `tests/test_retries.py` | Queued fake `bot.run` outcomes | Observed attempted calls | Observed terminal evidence |
| --- | --- | --- | --- | --- |
| Clean result | `RetryTests.test_a_clean_claim_costs_one_attempt` | `[RunResult.claimed()]` | `1` | `result == RunResult.claimed()` |
| Persistent stall | `RetryTests.test_a_persistent_stall_gives_up_and_reports_it` | `[stall("store")] * bot.RUN_ATTEMPTS` | `bot.RUN_ATTEMPTS` | `result.line == "error: TimeoutError at store"` |
| Missing control | `RetryTests.test_a_missing_control_is_not_retried` | `[RunResult.failed("error: Claim Gift button not found", Stage.CLAIM_DIALOG)]` | `1` | `result.line == "error: Claim Gift button not found"` |
| Already claimed | `RetryTests.test_already_claimed_is_not_an_error_and_is_not_retried` | `[RunResult.already_claimed()]` | `1` | `result.line == "already claimed"` |
| Unverifiable outcome | `RetryTests.test_an_unverifiable_claim_is_not_retried` | `[RunResult.failed("error: Unable to verify claim result", Stage.CLAIM_VERIFICATION)]` | `1` | The test discards the returned result (`calls, _ = ...`) |
| Timeout after submission | `RetryTests.test_a_submit_timeout_is_never_retried` | `[stall(stage)]` for `stage` in `("claim_submit", "claim_verification")` | `1` for each subtest | `result.line == "error: ClaimTimeout at {stage}"` |

### Clean result

Observed in `RetryTests.test_a_clean_claim_costs_one_attempt`: one fake `bot.run` call, and the terminal object equals `RunResult.claimed()`.

Derived: `RunResult.claimed()` carries the line `claimed successfully`, which `SupervisorContractTests.test_logged_strings_are_byte_identical` in `tests/test_state_machines.py` pins as `bot.CLAIMED_LINE`.

Gap: this retry test asserts object equality. It does not assert `result.line` itself.

### Persistent stall

Observed in `RetryTests.test_a_persistent_stall_gives_up_and_reports_it`: the fake runner is called `bot.RUN_ATTEMPTS` times, and the terminal line is `error: TimeoutError at store`.

Derived: `RetryTests.test_pacing_constants_stay_at_their_guards` pins `bot.RUN_ATTEMPTS == 3`, so the queued stall list has length 3 and the observed call count is 3.

Derived: `RetryTests.test_the_stage_names_where_it_stalled` builds `stall("player_id")` and asserts `bot.is_transient(result)` is true for that pre-submit timeout line. The persistent-stall test itself does not call `bot.is_transient`.

### Missing control

Observed in `RetryTests.test_a_missing_control_is_not_retried`: one fake `bot.run` call, terminal line `error: Claim Gift button not found`. The queued result uses `Stage.CLAIM_DIALOG`.

Observed in `RetryTests.test_the_stage_names_where_it_stalled`: `bot.is_transient(RunResult.failed("error: Claim Gift button not found", Stage.CLAIM_DIALOG))` is false.

Gap: the missing-control retry test does not assert `result.retryable` or `bot.is_transient(result)`.

### Already claimed

Observed in `RetryTests.test_already_claimed_is_not_an_error_and_is_not_retried`: one fake `bot.run` call, terminal line `already claimed`.

Derived: `SupervisorContractTests.test_every_result_kind_classifies_as_before` maps `RunResult.already_claimed()` to Supervisor class `completed`.

### Unverifiable outcome

Observed in `RetryTests.test_an_unverifiable_claim_is_not_retried`: one fake `bot.run` call. The queued fixture is `RunResult.failed("error: Unable to verify claim result", Stage.CLAIM_VERIFICATION)`. The comment in that test states that re-running after a claim may have gone through risks acting twice on a once-daily gift, and that the ambiguity is reported.

Gap: the test discards the terminal `RunResult`. It does not assert `result.line`, `result.retryable`, or a Supervisor classification.

Derived, from the queued fixture plus `bot.run_with_retries` returning a non-transient result: the terminal line would be `error: Unable to verify claim result`. That line is a fixture string in the test. `bot.claim_flow` in `bot.py` returns the different line `error: Claim result unverified after submit` at `Stage.CLAIM_VERIFICATION`. No test in `tests/test_retries.py` or `tests/test_state_machines.py` queues that production line through `RetryTests.run_with`.

### Timeout after submission

Observed in `RetryTests.test_a_submit_timeout_is_never_retried`, for each of `claim_submit` and `claim_verification`:

- one fake `bot.run` call
- terminal line `error: ClaimTimeout at {stage}`
- `RunResult.failed("error: TimeoutError at {stage}", Stage(stage))` raises `ValueError`

Observed in `RetryTests.test_a_post_submit_claim_timeout_line_is_not_retried`: queued `stall("claim_submit")`, one call, terminal line `error: ClaimTimeout at claim_submit`, and `"TimeoutError"` is absent from that line.

Derived: `stall("claim_submit")` and `stall("claim_verification")` call `bot.failure_line` with a `TimeoutError`. The retry tests observe the rewritten `ClaimTimeout` line. They do not inspect the intermediate `failure_line` object except through the returned terminal result.

## Other fake-runner evidence in `tests/test_retries.py`

| Test | Queued fake `bot.run` outcomes | Observed attempted calls | Observed terminal evidence |
| --- | --- | --- | --- |
| `RetryTests.test_a_stalled_step_gets_another_look` | `[stall("store"), RunResult.claimed()]` | `2` | `result.line == "claimed successfully"` |
| `RetryTests.test_pre_submit_dialog_stall_remains_retryable` | `[stall("claim_dialog"), RunResult.already_claimed()]` | `2` | `result.line == "already claimed"` |
| `RetryTests.test_retry_waits_the_full_delay` | `[stall("store"), RunResult.already_claimed()]` | not counted | `result.line == "already claimed"`; recorded sleeps equal `[bot.RETRY_DELAY_SECONDS]` |
| `RetryTests.test_a_pre_submit_transport_failure_is_retried` | `[transport, RunResult.already_claimed()]` where `transport = bot.failure_line(Exception("net::ERR_CONNECTION_RESET"), "store")` | `2` | first fixture line `error: Exception at store transport`; terminal line `already claimed` |

`RetryTests.test_pacing_constants_stay_at_their_guards` pins `bot.RUN_ATTEMPTS == 3`, `bot.RETRY_DELAY_SECONDS == 45`, `bot.CLAIM_STATE_SETTLE_MS == 8000`, and `bot.CARD_VISIBLE_TIMEOUT_MS == 15000`. Those constants are pacing guards. They are not terminal claim lines.

`RetryTests.test_a_bare_log_string_is_never_parsed_for_retryability` asserts that `bot.is_transient("error: TimeoutError at player_id")` and `bot.is_success("claimed successfully")` raise `TypeError`. Retryability is read from a `RunResult`, and a bare log string is refused.

The `SwallowedErrorTests` methods in the same file exercise Playwright error handling on mocked cards and dialogs. They do not call `RetryTests.run_with`, so they pin no attempted-call counts.

## Synthetic Supervisor classification tests

These tests live in `tests/test_state_machines.py` and are read separately from the fake-runner retries. They never open a browser. The helper `supervisor_classification(line)` compiles the copied Supervisor patterns with `re.IGNORECASE` and returns the first match in this order: `transient_failed`, `attention`, `failed`, `completed`. A line that matches none of those lists returns `""`, which this catalog records as `unknown`.

Copied pattern tuples in that file:

- `SUPERVISOR_SUCCESS_PATTERNS`: `already claimed`, `claimed successfully`
- `SUPERVISOR_FAILURE_PATTERNS`: `error:`, `Add UID UWU`, `Traceback (most recent call last):`
- `SUPERVISOR_TRANSIENT_PATTERNS`: `Could not resolve host`, `getaddrinfo failed`, a `net::ERR_(...)` family, and `TimeoutError`
- `SUPERVISOR_ATTENTION_WORDS`: `signin`, `sign-in`, `captcha`, `challenge`, `auth`, `session_expired`, `account_restricted`, `blocked`

### Observed classifications

| Test | Input pinned by the test | Observed `supervisor_classification` |
| --- | --- | --- |
| `SupervisorContractTests.test_logged_strings_are_byte_identical` | each marker in `bot.SUPERVISOR_TRANSIENT_MARKERS` (`TimeoutError`, `net::ERR_INTERNET_DISCONNECTED`, `Could not resolve host`, `getaddrinfo failed`) | `transient_failed` |
| `SupervisorContractTests.test_store_detail_cannot_trigger_a_supervisor_retry_after_submit` | `"store reports net::ERR_" + reason` for `CONNECTION_RESET`, `NAME_NOT_RESOLVED`, `network_changed`, `TIMED_OUT`, `PROXY_CONNECTION_FAILED`, `CONNECTION_CLOSED` | `transient_failed` on the raw detail string |
| `SupervisorContractTests.test_every_result_kind_classifies_as_before` | `RunResult.claimed()` | `completed` |
| same | `RunResult.already_claimed()` | `completed` |
| same | `RunResult.config_missing()` | `failed` |
| same | `RunResult.failed(bot.SUBMIT_ALREADY_RECORDED, Stage.DAILY_GIFT_CARD)` | `failed` |
| same | `bot.failure_line(TimeoutError("t"), "store")` | `transient_failed` |
| same | `bot.failure_line(Exception("net::ERR_INTERNET_DISCONNECTED"), "player_id")` | `transient_failed` |
| `SupervisorContractTests.test_no_post_submit_failure_reaches_the_supervisor_as_transient` | `bot.failure_line(exc, stage)` for `stage` in `(Stage.CLAIM_SUBMIT, Stage.CLAIM_VERIFICATION, "claim_inbox")` and for `TimeoutError`, `ConnectTimeoutError`, `Exception("net::ERR_INTERNET_DISCONNECTED getaddrinfo failed")`, `Exception("Could not resolve host store")` | observed only as **not** `transient_failed` |

`SupervisorContractTests.test_logged_strings_are_byte_identical` also pins:

- `bot.SUCCESS_RESULTS == frozenset(SUPERVISOR_SUCCESS_PATTERNS)`
- `bot.CLAIMED_LINE == "claimed successfully"`
- `bot.ALREADY_CLAIMED_LINE == "already claimed"`
- `bot.CONFIG_MISSING_LINE == "Add UID UWU"`
- `bot.FAILURE_PREFIX == "error:"`
- `bot.SUBMIT_ALREADY_RECORDED == "error: claim already submitted today; result still unverified"`
- `bot.SUPERVISOR_ATTENTION_FRAGMENTS == SUPERVISOR_ATTENTION_WORDS`

`SupervisorContractTests.test_exit_codes_are_fixed` pins exit codes `OK=0`, `FAILED=1`, `BUSY=75`, and pins `RunResult.claimed().exit_code == 0`, `RunResult.already_claimed().exit_code == 0`, `RunResult.config_missing().exit_code == 1`, and `RunResult.failed("error: x", Stage.STORE).exit_code == 1`.

`SupervisorContractTests.test_store_detail_cannot_trigger_a_supervisor_retry_after_submit` also observes that `bot.logged_store_error(detail, "")` returns `bot.WITHHELD_STORE_DETAIL`, and that `RunResult.failed("error: " + detail, Stage.CLAIM_VERIFICATION)` raises `ValueError`.

`SupervisorContractTests.test_no_post_submit_failure_reaches_the_supervisor_as_transient` also asserts `result.retryable` is false for those post-submit `failure_line` results.

`SupervisorContractTests.test_pinned_patterns_match_the_supervisor_checkout` is skipped unless `CODM_SUPERVISOR_ROOT` points at a bot-supervisor checkout. The offline suite therefore leaves that cross-check unexecuted.

### Related state-machine guards that are not Supervisor classifications

These tests pin construction and retry guards. They do not call `supervisor_classification`.

- `RunResultTests.test_only_a_pre_submit_failure_can_be_a_retryable_stall`: a stalled success, and stalled failures at `Stage.STARTUP`, `Stage.CLAIM_SUBMIT`, `Stage.CLAIM_VERIFICATION`, and `Stage.UNKNOWN`, raise `ValueError`. `RunResult.failed("error: x", Stage.STORE, stalled=True).retryable` is true.
- `RunResultTests.test_a_post_submit_line_cannot_carry_a_retry_token`: for `Stage.CLAIM_SUBMIT`, `Stage.CLAIM_VERIFICATION`, and `Stage.UNKNOWN`, a failure line that embeds any `bot.SUPERVISOR_TRANSIENT_MARKERS` value raises `ValueError`.
- `RunResultTests.test_post_submit_timeout_subclass_name_is_scrubbed`: `bot.failure_line(ConnectTimeoutError("x"), "claim_submit").line == "error: ClaimTimeout at claim_submit"` and `retryable` is false.
- `PipelineStageTests.test_an_undeclared_stage_name_is_handled_as_post_submit`: for stage names `"claim"`, `"claim_inbox"`, `""`, and `None`, `bot.failure_line(TimeoutError("t"), name).line == "error: ClaimTimeout at unknown"` and `retryable` is false.
- `PipelineStageTests.test_a_post_submit_rejection_that_mentions_a_stage_is_not_retried`: a local fake `bot.run` returns `RunResult.failed("error: store rejected claim: Network error at store transport", Stage.CLAIM_VERIFICATION)`. Observed fake-run count is `1`, and the returned object is that same rejection.

## Crosswalk: six retry cases to Supervisor classification

The retry tests in `tests/test_retries.py` never call `supervisor_classification`. Observed Supervisor classes below come only from `tests/test_state_machines.py`. Any case those classification tests do not map is `unknown`.

| Retry case | Terminal line used for the crosswalk | Observed Supervisor classification | Derived classification, if the synthetic helper were applied | Gap |
| --- | --- | --- | --- | --- |
| Clean result | `claimed successfully` (derived from `RunResult.claimed()`; the retry test asserts object equality) | `completed`, via `test_every_result_kind_classifies_as_before` on `RunResult.claimed()` | `completed` | Retry test itself does not classify the line |
| Persistent stall | `error: TimeoutError at store` | `transient_failed`, via `test_every_result_kind_classifies_as_before` on `bot.failure_line(TimeoutError("t"), "store")` | `transient_failed` | The retry fixture uses `TimeoutError("Timeout 30000ms exceeded")`; the classification test uses `TimeoutError("t")`. Both produce a `TimeoutError at store` line in their respective tests |
| Missing control | `error: Claim Gift button not found` | `unknown` | `failed`, because the line contains `error:` and matches none of the transient or attention patterns | No classification test pins this line |
| Already claimed | `already claimed` | `completed`, via `test_every_result_kind_classifies_as_before` on `RunResult.already_claimed()` | `completed` | Retry test itself does not classify the line |
| Unverifiable outcome | queued fixture `error: Unable to verify claim result`; terminal line unobserved | `unknown` | `failed`, if that fixture line were classified | Terminal line is unasserted; production `claim_flow` uses a different unverified line |
| Timeout after submission | `error: ClaimTimeout at claim_submit` and `error: ClaimTimeout at claim_verification` | `unknown` as an exact class. `test_no_post_submit_failure_reaches_the_supervisor_as_transient` observes only that post-submit `failure_line` results are **not** `transient_failed` | `failed`, because `ClaimTimeout` does not match the `TimeoutError` transient pattern and the line contains `error:` | Exact remaining class (`failed`, `attention`, `completed`, or helper `""` / catalog `unknown`) is unpinned |

## Gaps collected from the cited tests

1. `RetryTests.test_an_unverifiable_claim_is_not_retried` pins one attempted call and discards the terminal result.
2. `RetryTests.test_a_clean_claim_costs_one_attempt` pins object equality with `RunResult.claimed()` and leaves `result.line` unasserted in that method.
3. The six retry cases are not passed through `supervisor_classification` inside `tests/test_retries.py`.
4. Post-submit Supervisor tests pin “not `transient_failed`” and leave the exact remaining class unmapped, so this catalog records that exact class as `unknown`.
5. The unverifiable retry fixture string `error: Unable to verify claim result` differs from the `bot.claim_flow` line `error: Claim result unverified after submit`. The cited tests do not queue the production line through the fake runner.
6. `RetryTests.test_retry_waits_the_full_delay` records sleeps and the terminal line, and leaves the attempted-call count unasserted.
7. `SupervisorContractTests.test_pinned_patterns_match_the_supervisor_checkout` stays skipped unless `CODM_SUPERVISOR_ROOT` is set.
8. The fake-runner harness patches `bot.run`. These tests pin retry-loop behavior on invented `RunResult` queues. They do not execute a live claim.

## Scope

This catalog records pinned fixture evidence: attempted fake-runner calls, terminal `RunResult` evidence, and synthetic Supervisor classifications. Live claims, store endpoints, secrets, settings, and operator recovery steps sit outside this note.
