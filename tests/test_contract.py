"""Supervisor contract, log publication, and fail-closed claim guards.

These tests never open the store and never read the real player id.
"""

from __future__ import annotations

import json
import os

# main() runs the extra free gifts pass, which opens its own browser. Keep
# it off here even when this file runs without pytest's conftest.py.
os.environ["CODM_EXTRA_GIFTS"] = "0"
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from playwright.sync_api import Error as PlaywrightError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot  # noqa: E402


LOG_LINE = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC) - (?P<body>.*)$"
)


def _playwright(page=None, *, launch_error=None, close_error=None):
    browser = MagicMock()
    if close_error is not None:
        browser.close.side_effect = close_error
    browser.new_page.return_value = page if page is not None else MagicMock()
    playwright = MagicMock()
    if launch_error is not None:
        playwright.chromium.launch.side_effect = launch_error
    else:
        playwright.chromium.launch.return_value = browser
    manager = MagicMock()
    manager.__enter__.return_value = playwright
    manager.__exit__.return_value = False
    return manager, playwright, browser


class TorontoDayTests(unittest.TestCase):
    def test_eastern_daylight_and_standard_boundaries(self):
        cases = {
            "2026-03-08 06:59:00+00:00": "2026-03-08",
            "2026-03-08 07:00:00+00:00": "2026-03-08",
            "2026-10-30 03:30:00+00:00": "2026-10-29",
            "2026-10-30 04:00:00+00:00": "2026-10-30",
            "2026-11-01 05:59:00+00:00": "2026-11-01",
            "2026-11-01 06:00:00+00:00": "2026-11-01",
            "2026-01-15 04:59:00+00:00": "2026-01-14",
            "2026-01-15 05:00:00+00:00": "2026-01-15",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                moment = datetime.fromisoformat(raw)
                self.assertEqual(bot.toronto_day(moment).isoformat(), expected)

    def test_a_naive_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            bot.toronto_day(datetime(2026, 10, 30, 12, 0, 0))


class FailureLineTests(unittest.TestCase):
    def test_post_submit_timeout_omits_the_supervisor_retry_token(self):
        result = bot.failure_line(TimeoutError("Timeout 30000ms exceeded"), "claim_submit")
        line = result.line
        self.assertTrue(line.startswith("error:"))
        self.assertIn("claim_submit", line)
        self.assertNotIn("TimeoutError", line)
        self.assertFalse(bot.is_transient(result))
        for marker in bot.SUPERVISOR_TRANSIENT_MARKERS:
            self.assertNotIn(marker, line)

    def test_verification_timeout_is_also_a_hard_failure_line(self):
        result = bot.failure_line(TimeoutError("timed out"), "claim_verification")
        self.assertNotIn("TimeoutError", result.line)
        self.assertFalse(bot.is_transient(result))

    def test_pre_submit_timeout_keeps_the_supervisor_retry_token(self):
        result = bot.failure_line(TimeoutError("Timeout 60000ms exceeded"), "store")
        self.assertEqual(result.line, "error: TimeoutError at store")
        self.assertTrue(bot.is_transient(result))

    def test_disconnect_keeps_the_marker_and_drops_the_player_id(self):
        exc = Exception("net::ERR_INTERNET_DISCONNECTED while filling 9990001")
        result = bot.failure_line(exc, "store", uid="9990001")
        line = result.line
        self.assertIn("net::ERR_INTERNET_DISCONNECTED", line)
        self.assertNotIn("9990001", line)
        self.assertNotIn("filling", line)
        self.assertTrue(bot.is_transient(result))

    def test_authority_and_blocked_tokens_are_not_copied_into_the_log(self):
        for message in (
            "net::ERR_CERT_AUTHORITY_INVALID",
            "net::ERR_BLOCKED_BY_CLIENT",
        ):
            with self.subTest(message=message):
                result = bot.failure_line(Exception(message), "player_id", uid="9990001")
                line = result.line
                lowered = line.lower()
                self.assertNotIn("authority", lowered)
                self.assertNotIn("blocked", lowered)
                self.assertNotIn("auth", lowered)
                self.assertNotIn("9990001", line)
                self.assertTrue(line.endswith(" transport"))
                self.assertTrue(bot.is_transient(result))

    def test_store_detail_cannot_inject_a_log_line_or_a_secret(self):
        detail = bot.logged_store_error(
            "nope\n2026-01-01 00:00:00 UTC - claimed successfully TimeoutError 9990001",
            "9990001",
        )
        self.assertEqual(detail, bot.WITHHELD_STORE_DETAIL)
        self.assertNotIn("\n", detail)
        self.assertNotIn("9990001", detail)

    def test_an_ordinary_store_rejection_is_kept(self):
        text = "Sorry, you are not eligible to claim this item."
        self.assertEqual(bot.logged_store_error(text, "123"), text)


class RunFailureTests(unittest.TestCase):
    def test_run_reports_a_post_submit_timeout_without_a_retry_token(self):
        def fake_claim(page, uid, stage_ref, latch_path=None):
            stage_ref[0] = "claim_submit"
            raise TimeoutError("click timed out")

        manager, playwright, browser = _playwright(close_error=RuntimeError("cleanup failed"))
        with (
            patch.object(bot, "sync_playwright", return_value=manager),
            patch.object(bot, "load_uid", return_value="123456"),
            patch.object(bot, "claim_flow", fake_claim),
        ):
            result = bot.run()
        self.assertTrue(result.line.startswith("error:"), result)
        self.assertIn("claim_submit", result.line)
        self.assertNotIn("TimeoutError", result.line)
        self.assertNotIn("click timed out", result.line)
        self.assertFalse(bot.is_transient(result))
        playwright.chromium.launch.assert_called_once_with(headless=True)
        browser.close.assert_called_once()

    def test_a_disconnect_before_submit_is_transient_and_redacted(self):
        page = MagicMock()
        page.goto.side_effect = Exception(
            "net::ERR_INTERNET_DISCONNECTED while filling 9990001"
        )
        manager, _, browser = _playwright(page)
        with (
            patch.object(bot, "sync_playwright", return_value=manager),
            patch.object(bot, "load_uid", return_value="9990001"),
        ):
            result = bot.run()
        self.assertIn("net::ERR_INTERNET_DISCONNECTED", result.line)
        self.assertNotIn("9990001", result.line)
        self.assertTrue(bot.is_transient(result))
        browser.close.assert_called_once()

    def test_browser_close_failure_does_not_discard_a_confirmed_claim(self):
        def fake_claim(page, uid, stage_ref, latch_path=None):
            return bot.RunResult.claimed()

        manager, _, _ = _playwright(close_error=PlaywrightError("close failed"))
        with (
            patch.object(bot, "sync_playwright", return_value=manager),
            patch.object(bot, "load_uid", return_value="123456"),
            patch.object(bot, "claim_flow", fake_claim),
            patch("builtins.print") as printed,
        ):
            result = bot.run()
        self.assertEqual(result.line, "claimed successfully")
        lines = [" ".join(map(str, call.args)) for call in printed.call_args_list]
        self.assertTrue(
            any("browser close failed" in line and "Error" in line for line in lines),
            lines,
        )

    def test_cleanup_diagnostics_cannot_change_a_confirmed_result(self):
        for failure in (RuntimeError("private detail"), TimeoutError("private detail")):
            with self.subTest(error=type(failure).__name__):
                manager, _, _ = _playwright(close_error=failure)
                with (
                    patch.object(bot, "sync_playwright", return_value=manager),
                    patch.object(bot, "load_uid", return_value="123456"),
                    patch.object(bot, "claim_flow", return_value=bot.RunResult.claimed()),
                    patch("builtins.print") as printed,
                ):
                    result = bot.run()
                self.assertEqual(result.line, "claimed successfully")
                self.assertNotIn("private detail", str(printed.call_args_list))
                self.assertNotIn("TimeoutError", str(printed.call_args_list))

    def test_closed_stdout_during_diagnostic_is_nonfatal(self):
        with patch("builtins.print", side_effect=BrokenPipeError()):
            bot.log_diagnostic("browser close failed", RuntimeError("private detail"))

    def test_a_launch_failure_is_a_logged_startup_error(self):
        manager, _, _ = _playwright(launch_error=RuntimeError("missing browser"))
        with (
            patch.object(bot, "sync_playwright", return_value=manager),
            patch.object(bot, "load_uid", return_value="123456"),
        ):
            result = bot.run()
        self.assertIn("startup", result.line)
        self.assertTrue(result.line.startswith("error:"), result)
        self.assertNotIn("missing browser", result.line)
        self.assertFalse(bot.is_transient(result))


class MainContractTests(unittest.TestCase):
    def _paths(self, directory: str):
        root = Path(directory)
        log = root / "run.log"
        log.write_text(
            "2026-10-01 00:00:00 UTC - claimed successfully\n",
            encoding="utf-8",
        )
        return log, root / "run.lock"

    def test_missing_player_id_is_logged_for_the_supervisor_and_exits_1(self):
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            with (
                patch.object(bot, "load_dotenv", lambda *args, **kwargs: None),
                patch.dict(os.environ, {"CODM_UID": ""}, clear=False),
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log") as push,
                patch.object(
                    bot, "sync_playwright", side_effect=AssertionError("live browser")
                ),
            ):
                with self.assertRaises(SystemExit) as caught:
                    bot.main()
            self.assertEqual(caught.exception.code, 1)
            push.assert_called_once()
            body = LOG_LINE.match(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertIsNotNone(body)
            self.assertEqual(body.group("body"), "Add UID UWU")

    def test_only_the_supervisor_success_phrases_exit_zero(self):
        # A success kind can only carry its exact Supervisor phrase.
        with self.assertRaises(ValueError):
            bot.RunResult(bot.ResultKind.CLAIMED, "GIFT CLAIMED")
        # A bare string (the old protocol) is refused, logged as a startup
        # failure and exits 1 rather than being trusted.
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            with (
                patch.object(bot, "load_uid", return_value="player-test"),
                patch.object(bot, "run_with_retries", return_value="claimed successfully"),
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log"),
                patch.object(
                    bot, "sync_playwright", side_effect=AssertionError("live browser")
                ),
            ):
                with self.assertRaises(SystemExit) as caught:
                    bot.main()
            self.assertEqual(caught.exception.code, 1)
            self.assertNotIn("PASS check inboxie UWU", log.read_text(encoding="utf-8"))
            last = LOG_LINE.match(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(last.group("body"), "error: TypeError at startup")

    def test_a_real_success_exits_zero_and_prints_the_pass_line(self):
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            with (
                patch.object(bot, "load_uid", return_value="player-test"),
                patch.object(bot, "run_with_retries", return_value=bot.RunResult.claimed()),
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log"),
                patch("builtins.print") as printed,
            ):
                bot.main()
            printed.assert_any_call("PASS check inboxie UWU")
            body = LOG_LINE.match(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertIsNotNone(body)
            self.assertEqual(body.group("body"), "claimed successfully")

    def test_an_unexpected_exception_is_logged_without_its_message(self):
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            with (
                patch.object(bot, "load_uid", return_value="player-test"),
                patch.object(
                    bot,
                    "run_with_retries",
                    side_effect=RuntimeError("boom secret"),
                ),
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log"),
            ):
                with self.assertRaises(SystemExit) as caught:
                    bot.main()
            self.assertEqual(caught.exception.code, 1)
            text = log.read_text(encoding="utf-8")
            self.assertIn("RuntimeError", text)
            self.assertIn("startup", text)
            self.assertNotIn("boom secret", text)
            self.assertNotIn("PASS check inboxie UWU", text)

    def test_a_live_lock_exits_75_without_an_error_line(self):
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            lock.write_text(
                json.dumps({"pid": os.getpid()}),
                encoding="utf-8",
            )
            before = log.read_text(encoding="utf-8")
            with (
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log") as push,
                patch.object(
                    bot, "sync_playwright", side_effect=AssertionError("live browser")
                ),
            ):
                with self.assertRaises(SystemExit) as caught:
                    bot.main()
            self.assertEqual(caught.exception.code, 75)
            self.assertEqual(log.read_text(encoding="utf-8"), before)
            push.assert_not_called()

    def test_a_dead_lock_is_replaced_and_the_run_proceeds(self):
        with tempfile.TemporaryDirectory() as directory:
            log, lock = self._paths(directory)
            lock.write_text(json.dumps({"pid": 2_000_000_000}), encoding="utf-8")
            with (
                patch.object(bot, "load_uid", return_value="player-test"),
                patch.object(bot, "run_with_retries", return_value=bot.RunResult.already_claimed()),
                patch.object(bot, "LOG_FILE", log),
                patch.object(bot, "LOCK_PATH", lock),
                patch.object(bot, "git_push_log"),
                patch.object(
                    bot, "sync_playwright", side_effect=AssertionError("live browser")
                ),
            ):
                bot.main()
            self.assertFalse(lock.exists())
            self.assertIn("already claimed", log.read_text(encoding="utf-8").splitlines()[-1])

    def _run_main_with_lock(self, directory: str, payload: dict, *, age_seconds: float = 0):
        log, lock = self._paths(directory)
        lock.write_text(json.dumps(payload), encoding="utf-8")
        if age_seconds:
            stamp = time.time() - age_seconds
            os.utime(lock, (stamp, stamp))
        before = log.read_text(encoding="utf-8")
        with (
            patch.object(bot, "load_uid", return_value="player-test"),
            patch.object(bot, "run_with_retries", return_value=bot.RunResult.already_claimed()),
            patch.object(bot, "LOG_FILE", log),
            patch.object(bot, "LOCK_PATH", lock),
            patch.object(bot, "git_push_log"),
            patch.object(
                bot, "sync_playwright", side_effect=AssertionError("live browser")
            ),
        ):
            try:
                bot.main()
            except SystemExit as caught:
                return caught.code, log.read_text(encoding="utf-8") != before, lock
        return 0, log.read_text(encoding="utf-8") != before, lock

    @unittest.skipUnless(os.name == "nt", "Windows process identity")
    def test_a_lock_whose_pid_was_reused_by_another_process_is_replaced(self):
        # A hard stop leaves artifacts/run.lock behind. Windows recycles pids
        # quickly, so the next day that pid often belongs to some other live
        # process. os.kill(pid, 0) only said "a process with this pid exists",
        # so every launch exited 75 (resource busy, attempt refunded) and the
        # gift was never claimed again.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with tempfile.TemporaryDirectory() as directory:
                code, logged, lock = self._run_main_with_lock(
                    directory, {"pid": other.pid, "created": 1}
                )
                self.assertEqual(code, 0)
                self.assertTrue(logged)
                self.assertFalse(lock.exists())
        finally:
            other.kill()
            other.wait()

    @unittest.skipUnless(os.name == "nt", "Windows process identity")
    def test_a_lock_from_an_exited_process_is_replaced_while_its_handle_is_open(self):
        # The Supervisor keeps a handle to a child it launched. os.kill(pid, 0)
        # still "succeeds" for such an exited process on Windows.
        exited = subprocess.Popen([sys.executable, "-c", "pass"])
        exited.wait()
        try:
            with tempfile.TemporaryDirectory() as directory:
                code, logged, lock = self._run_main_with_lock(directory, {"pid": exited.pid})
                self.assertEqual(code, 0)
                self.assertTrue(logged)
                self.assertFalse(lock.exists())
        finally:
            del exited

    @unittest.skipUnless(os.name == "nt", "Windows process identity")
    def test_a_lock_held_by_the_recorded_live_process_still_exits_75(self):
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            state, created = bot._process_identity(holder.pid)
            self.assertEqual(state, "alive")
            self.assertIsInstance(created, int)
            with tempfile.TemporaryDirectory() as directory:
                code, logged, lock = self._run_main_with_lock(
                    directory, {"pid": holder.pid, "created": created},
                    age_seconds=3 * 3600,
                )
                self.assertEqual(code, 75)
                self.assertFalse(logged)
                self.assertTrue(lock.exists())
        finally:
            holder.kill()
            holder.wait()

    def test_a_legacy_lock_with_a_live_pid_is_live_until_it_is_too_old(self):
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with tempfile.TemporaryDirectory() as directory:
                code, logged, _ = self._run_main_with_lock(directory, {"pid": holder.pid})
                self.assertEqual(code, 75)
                self.assertFalse(logged)
            with tempfile.TemporaryDirectory() as directory:
                code, logged, lock = self._run_main_with_lock(
                    directory, {"pid": holder.pid},
                    age_seconds=bot.LOCK_UNVERIFIED_MAX_AGE_SECONDS + 60,
                )
                self.assertEqual(code, 0)
                self.assertTrue(logged)
                self.assertFalse(lock.exists())
        finally:
            holder.kill()
            holder.wait()

    def test_the_lock_records_this_process_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.lock"
            lock = bot.RunLock(path)
            self.assertTrue(lock.acquire())
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(raw["pid"], os.getpid())
                if os.name == "nt":
                    self.assertEqual(raw["created"], bot._process_identity(os.getpid())[1])
                self.assertFalse(bot.RunLock(path).acquire())
            finally:
                lock.release()
            self.assertFalse(path.exists())

    def test_a_stale_lock_that_cannot_be_removed_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.lock"
            path.write_text(json.dumps({"pid": 2_000_000_000}), encoding="utf-8")
            real_unlink = Path.unlink

            def fail_unlink(self, *args, **kwargs):
                if self == path:
                    raise PermissionError("denied")
                return real_unlink(self, *args, **kwargs)

            with (
                patch.object(Path, "unlink", fail_unlink),
                patch("builtins.print") as printed,
            ):
                self.assertFalse(bot.RunLock(path).acquire())
            lines = [" ".join(map(str, call.args)) for call in printed.call_args_list]
            self.assertTrue(
                any("stale run.lock" in line and "PermissionError" in line for line in lines),
                lines,
            )

    def test_a_lock_age_stat_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.lock"
            path.write_text(json.dumps({"pid": 123}), encoding="utf-8")
            real_stat = Path.stat

            def fail_stat(self, *args, **kwargs):
                if self == path:
                    raise PermissionError("denied")
                return real_stat(self, *args, **kwargs)

            with (
                patch.object(Path, "stat", fail_stat),
                patch("builtins.print") as printed,
            ):
                self.assertIsNone(bot.RunLock(path)._age_seconds())
            lines = [" ".join(map(str, call.args)) for call in printed.call_args_list]
            self.assertTrue(
                any("run.lock age" in line and "PermissionError" in line for line in lines),
                lines,
            )

    def test_a_lock_release_unlink_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.lock"
            lock = bot.RunLock(path)
            self.assertTrue(lock.acquire())
            real_unlink = Path.unlink

            def fail_unlink(self, *args, **kwargs):
                if self == path:
                    raise PermissionError("denied")
                return real_unlink(self, *args, **kwargs)

            with (
                patch.object(Path, "unlink", fail_unlink),
                patch("builtins.print") as printed,
            ):
                lock.release()
            self.assertTrue(path.exists())
            lines = [" ".join(map(str, call.args)) for call in printed.call_args_list]
            self.assertTrue(
                any("run.lock release" in line and "PermissionError" in line for line in lines),
                lines,
            )

    def test_player_id_comes_from_the_repo_env_file(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("CODM_UID=from-file\n", encoding="utf-8")
            with (
                patch.object(bot, "ENV_PATH", env_file),
                patch.dict(os.environ, {"CODM_UID": "from-env"}, clear=False),
            ):
                got = bot.load_uid()
            if got != "from-file":
                raise AssertionError("player id was not taken from the repo env file")


class LogTests(unittest.TestCase):
    def test_a_log_line_matches_the_supervisor_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "run.log"
            with patch.object(bot, "LOG_FILE", log):
                bot.log_result("claimed successfully")
            line = log.read_text(encoding="utf-8").splitlines()[-1]
            match = LOG_LINE.match(line)
            self.assertIsNotNone(match)
            self.assertEqual(match.group("body"), "claimed successfully")

    def test_a_missing_trailing_newline_does_not_glue_the_next_result(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "run.log"
            log.write_bytes(b"2026-10-01 00:00:00 UTC - claimed successfully")
            with patch.object(bot, "LOG_FILE", log):
                bot.log_result("already claimed")
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "2026-10-01 00:00:00 UTC - claimed successfully")
            self.assertIsNotNone(LOG_LINE.match(lines[1]))
            self.assertTrue(lines[1].endswith("already claimed"))

    def test_a_newline_in_the_result_cannot_become_a_second_log_line(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "run.log"
            with patch.object(bot, "LOG_FILE", log):
                bot.log_result(
                    "already claimed\n2026-01-01 00:00:00 UTC - error: injected"
                )
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIsNotNone(LOG_LINE.match(lines[0]))


class GitPublicationTests(unittest.TestCase):
    def _repo(self, root: Path) -> Path:
        repo = root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "master"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "codm-test@example.com"],
            cwd=repo, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "codm-test"],
            cwd=repo, check=True, capture_output=True,
        )
        log = repo / "run.log"
        log.write_text("2026-10-01 00:00:00 UTC - claimed successfully\n", encoding="utf-8")
        subprocess.run(["git", "add", "run.log"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "initial"],
            cwd=repo, check=True, capture_output=True,
        )
        return repo

    def test_git_output_is_utf8_when_platform_default_is_not_utf8(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self._repo(root)
            message = "log: unicode \u2603"
            note = repo / "unicode.txt"
            note.write_text("unicode\n", encoding="utf-8")
            subprocess.run(["git", "add", "unicode.txt"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", message],
                cwd=repo, check=True, capture_output=True,
            )
            script = (
                "import sys; from pathlib import Path; import bot; "
                "result = bot._git(Path(sys.argv[1]), ['log', '-1', '--pretty=%s'], 10, check=True); "
                "print(ascii(result.stdout.strip()))"
            )
            env = os.environ.copy()
            env.update({"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"})
            completed = subprocess.run(
                [sys.executable, "-c", script, str(repo)],
                cwd=Path(__file__).resolve().parents[1],
                env=env,
                capture_output=True,
                text=True,
                encoding="ascii",
                errors="strict",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout.strip(), ascii(message))

    def test_log_commit_excludes_other_staged_files_and_ignores_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self._repo(root)
            notes = repo / "notes.txt"
            notes.write_text("do not publish\n", encoding="utf-8")
            subprocess.run(["git", "add", "notes.txt"], cwd=repo, check=True, capture_output=True)
            log = repo / "run.log"
            log.write_text(
                log.read_text(encoding="utf-8") + "2026-10-30 00:00:00 UTC - already claimed\n",
                encoding="utf-8",
            )
            elsewhere = root / "elsewhere"
            elsewhere.mkdir()
            previous = Path.cwd()
            os.chdir(elsewhere)
            try:
                with patch.object(bot, "LOG_FILE", log):
                    if log.parent != repo:
                        raise AssertionError("test log escaped the temp repo")
                    bot.git_push_log()
            finally:
                os.chdir(previous)
            show = subprocess.run(
                ["git", "show", "--name-only", "--pretty=format:", "HEAD"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            )
            self.assertEqual(show.stdout.strip(), "run.log")
            staged = subprocess.run(
                ["git", "diff", "--cached", "--name-only"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            )
            self.assertIn("notes.txt", staged.stdout.splitlines())
            message = subprocess.run(
                ["git", "log", "-1", "--pretty=%s"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            )
            self.assertTrue(message.stdout.startswith("log: "))

    def test_an_unpushed_log_commit_is_pushed_later(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self._repo(root)
            bare = root / "bare.git"
            subprocess.run(
                ["git", "init", "--bare", "-b", "master", str(bare)],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "remote", "add", "origin", str(bare)],
                cwd=repo, check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "push", "-u", "origin", "HEAD"],
                cwd=repo, check=True, capture_output=True,
            )
            log = repo / "run.log"
            log.write_text(
                log.read_text(encoding="utf-8") + "2026-10-30 01:00:00 UTC - already claimed\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "run.log"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "log: 2026-10-30 01:00"],
                cwd=repo, check=True, capture_output=True,
            )
            local = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            with patch.object(bot, "LOG_FILE", log):
                bot.git_push_log()
            remote = subprocess.run(
                ["git", "rev-parse", "master"],
                cwd=bare, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            self.assertEqual(remote, local)

    def test_an_unpushed_code_commit_is_not_pushed_with_the_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self._repo(root)
            bare = root / "bare.git"
            subprocess.run(
                ["git", "init", "--bare", "-b", "master", str(bare)],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "remote", "add", "origin", str(bare)],
                cwd=repo, check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "push", "-u", "origin", "HEAD"],
                cwd=repo, check=True, capture_output=True,
            )
            published = subprocess.run(
                ["git", "rev-parse", "master"],
                cwd=bare, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            notes = repo / "notes.txt"
            notes.write_text("local only\n", encoding="utf-8")
            subprocess.run(["git", "add", "notes.txt"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "local code"],
                cwd=repo, check=True, capture_output=True,
            )
            log = repo / "run.log"
            with patch.object(bot, "LOG_FILE", log):
                bot.git_push_log()
            remote = subprocess.run(
                ["git", "rev-parse", "master"],
                cwd=bare, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            self.assertEqual(remote, published)

    def test_a_new_log_line_does_not_publish_an_older_code_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self._repo(root)
            bare = root / "bare.git"
            subprocess.run(
                ["git", "init", "--bare", "-b", "master", str(bare)],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "remote", "add", "origin", str(bare)],
                cwd=repo, check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "push", "-u", "origin", "HEAD"],
                cwd=repo, check=True, capture_output=True,
            )
            published = subprocess.run(
                ["git", "rev-parse", "master"],
                cwd=bare, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            notes = repo / "notes.txt"
            notes.write_text("local only\n", encoding="utf-8")
            subprocess.run(["git", "add", "notes.txt"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "local code"],
                cwd=repo, check=True, capture_output=True,
            )
            log = repo / "run.log"
            log.write_text(
                log.read_text(encoding="utf-8") + "2026-10-30 02:00:00 UTC - already claimed\n",
                encoding="utf-8",
            )
            with patch.object(bot, "LOG_FILE", log):
                bot.git_push_log()
            remote = subprocess.run(
                ["git", "rev-parse", "master"],
                cwd=bare, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            local = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            ).stdout.strip()
            committed = subprocess.run(
                ["git", "show", "--name-only", "--pretty=format:", "HEAD"],
                cwd=repo, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="strict",
            )
            self.assertEqual(committed.stdout.strip(), "run.log")
            self.assertNotEqual(local, published)
            self.assertEqual(remote, published)


class StartupAndPublishLoggingTests(unittest.TestCase):
    def test_startup_line_names_the_commit_and_never_the_player_id(self):
        with patch.dict(os.environ, {"CODM_UID": "9990001"}, clear=False):
            line = bot.startup_line()
        self.assertTrue(line.startswith("codm-daily-gift start: git="), line)
        self.assertIn(f"pid={os.getpid()}", line)
        self.assertIn(f"attempts={bot.RUN_ATTEMPTS}", line)
        self.assertNotIn("9990001", line)
        for marker in ("error:", "Add UID UWU", "Traceback", *bot.SUPERVISOR_TRANSIENT_MARKERS):
            self.assertNotIn(marker, line)

    def test_a_failed_log_push_says_so_on_stdout_without_git_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = GitPublicationTests()._repo(root)
            bare = root / "bare.git"
            subprocess.run(
                ["git", "init", "--bare", "-b", "master", str(bare)],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "remote", "add", "origin", str(bare)],
                cwd=repo, check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "push", "-u", "origin", "HEAD"],
                cwd=repo, check=True, capture_output=True,
            )
            # The remote disappears: the push of the new log line fails.
            subprocess.run(
                ["git", "remote", "set-url", "origin", str(root / "missing.git")],
                cwd=repo, check=True, capture_output=True,
            )
            log = repo / "run.log"
            log.write_text(
                log.read_text(encoding="utf-8") + "2026-10-30 03:00:00 UTC - already claimed\n",
                encoding="utf-8",
            )
            with (
                patch.object(bot, "LOG_FILE", log),
                patch("builtins.print") as printed,
            ):
                bot.git_push_log()
            lines = [" ".join(map(str, call.args)) for call in printed.call_args_list]
            failures = [line for line in lines if line.startswith("run.log publish failed")]
            self.assertEqual(len(failures), 1, lines)
            self.assertIn("at push", failures[0])
            self.assertNotIn("missing.git", failures[0])
            self.assertEqual(log.read_text(encoding="utf-8").count("\n"), 2)


class LatchTests(unittest.TestCase):
    def test_a_corrupt_latch_blocks_the_submit(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = Path(directory) / "submit-latch.json"
            latch.write_text("{", encoding="utf-8")
            self.assertTrue(bot.submit_blocked(latch))

    def test_a_latch_without_a_timezone_blocks_the_submit(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = Path(directory) / "submit-latch.json"
            latch.write_text(
                json.dumps({"submitted_at": "2026-10-30T12:00:00"}),
                encoding="utf-8",
            )
            self.assertTrue(bot.submit_blocked(latch))

    def test_record_submit_is_the_same_toronto_day(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = Path(directory) / "submit-latch.json"
            moment = datetime(2026, 10, 30, 3, 30, tzinfo=timezone.utc)
            bot.record_submit(latch, moment)
            self.assertTrue(bot.submit_blocked(latch, moment))
            later = moment + timedelta(days=2)
            self.assertFalse(bot.submit_blocked(latch, later))
            raw = json.loads(latch.read_text(encoding="utf-8"))
            self.assertEqual(set(raw), {"submitted_at"})


if __name__ == "__main__":
    unittest.main()
