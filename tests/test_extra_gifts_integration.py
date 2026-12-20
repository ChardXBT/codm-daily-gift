"""bot.main() and git_push_log() with the extra free gifts pass.

The pass runs only after the Daily Gift line is in run.log, never changes
that line or the exit code, and writes its own line to extra-gifts.log,
which is published together with run.log.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot  # noqa: E402
import freebies  # noqa: E402

UID = "PLAYER-TEST"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True,
        text=True, encoding="utf-8", errors="strict",
    ).stdout.strip()


class MainWithExtraGiftsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log = self.root / "run.log"
        self.extra_log = self.root / "extra-gifts.log"
        patches = [
            patch.dict(os.environ, {"CODM_EXTRA_GIFTS": "1", "CODM_DRY_RUN": ""}),
            patch.object(bot, "LOG_FILE", self.log),
            patch.object(bot, "LOCK_PATH", self.root / "artifacts" / "run.lock"),
            patch.object(bot, "EXTRA_LEDGER_PATH", self.root / "artifacts" / "extra-gifts.json"),
            patch.object(bot, "PROVIDER_BUDGET_PATH", self.root / "artifacts" / "provider-budget.json"),
            patch.object(bot, "load_uid", return_value=UID),
            patch.object(bot, "git_push_log"),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def main(self, daily: bot.RunResult, extras) -> int:
        with patch.object(bot, "run_with_retries", return_value=daily), \
                patch.object(freebies, "run_extra_gifts", side_effect=extras) as runner:
            try:
                bot.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        self.runner = runner
        return code

    def test_extras_run_after_the_daily_line_is_written(self):
        seen = {}

        def extras(uid, **kwargs):
            seen["run_log"] = self.log.read_text(encoding="utf-8")
            seen["uid"] = uid
            seen["ledger"] = kwargs["ledger_path"]
            return freebies.ExtrasReport(items=[
                freebies.ItemResult("a", "FREE BACKPACK + CHARM", freebies.Outcome.CLAIMED)])

        code = self.main(bot.RunResult.claimed(), extras)
        self.assertEqual(code, 0)
        self.assertIn("claimed successfully", seen["run_log"])
        self.assertEqual(seen["uid"], UID)
        self.assertEqual(seen["ledger"], self.root / "artifacts" / "extra-gifts.json")
        line = self.extra_log.read_text(encoding="utf-8").strip()
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC - extra gifts: FREE BACKPACK \+ CHARM: claimed")
        # run.log keeps exactly one result line, untouched by the pass.
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)
        bot.git_push_log.assert_called_once()

    def test_a_crashing_pass_does_not_change_the_daily_result(self):
        def extras(uid, **kwargs):
            raise RuntimeError("boom " + UID)

        code = self.main(bot.RunResult.already_claimed(), extras)
        self.assertEqual(code, 0)
        self.assertTrue(self.log.read_text(encoding="utf-8").strip().endswith("already claimed"))
        line = self.extra_log.read_text(encoding="utf-8")
        self.assertIn("extra gifts: check failed (unexpected RuntimeError)", line)
        self.assertNotIn(UID, line)
        bot.git_push_log.assert_called_once()

    def test_a_failed_daily_run_still_checks_extras_and_keeps_exit_1(self):
        failed = bot.RunResult.failed("error: Daily Gift card not visible", bot.Stage.DAILY_GIFT_CARD)
        code = self.main(failed, lambda uid, **kwargs: freebies.ExtrasReport())
        self.assertEqual(code, 1)
        self.assertIn("extra gifts: none on offer", self.extra_log.read_text(encoding="utf-8"))

    def test_the_player_id_is_removed_from_the_extra_line(self):
        def extras(uid, **kwargs):
            return freebies.ExtrasReport(failure=f"odd {UID} text")

        self.main(bot.RunResult.claimed(), extras)
        line = self.extra_log.read_text(encoding="utf-8")
        self.assertNotIn(UID, line)
        self.assertIn("[redacted]", line)

    def test_a_human_required_daily_result_skips_the_pass(self):
        stopped = bot.RunResult.human_required("captcha", bot.Stage.CLAIM_DIALOG)
        code = self.main(stopped, lambda uid, **kwargs: freebies.ExtrasReport())
        self.assertEqual(code, 1)
        self.runner.assert_not_called()
        self.assertFalse(self.extra_log.exists())

    def test_the_switch_turns_the_pass_off(self):
        with patch.dict(os.environ, {"CODM_EXTRA_GIFTS": "0"}):
            self.main(bot.RunResult.claimed(), lambda uid, **kwargs: freebies.ExtrasReport())
        self.runner.assert_not_called()
        self.assertFalse(self.extra_log.exists())

    def test_a_missing_player_id_skips_the_pass(self):
        with patch.object(bot, "load_uid", return_value=""):
            code = self.main(bot.RunResult.config_missing(), lambda uid, **kwargs: freebies.ExtrasReport())
        self.assertEqual(code, 1)
        self.runner.assert_not_called()

    def test_provider_cooldown_skips_the_browser(self):
        with patch.object(bot, "provider_cooldown_active", return_value=True):
            self.main(bot.RunResult.claimed(), lambda uid, **kwargs: freebies.ExtrasReport())
        self.runner.assert_not_called()
        self.assertIn("check skipped (provider cooldown)", self.extra_log.read_text(encoding="utf-8"))

    def test_dry_run_reaches_the_pass(self):
        seen = {}

        def extras(uid, **kwargs):
            seen.update(kwargs)
            return freebies.ExtrasReport()

        with patch.dict(os.environ, {"CODM_DRY_RUN": "1"}):
            self.main(bot.RunResult.claimed(), extras)
        self.assertTrue(seen["dry_run"])

    def test_the_extra_line_cannot_carry_a_supervisor_success_phrase_into_run_log(self):
        def extras(uid, **kwargs):
            return freebies.ExtrasReport(failure="x\n2026-01-01 00:00:00 UTC - claimed successfully")

        failed = bot.RunResult.failed("error: Daily Gift card not visible", bot.Stage.DAILY_GIFT_CARD)
        self.main(failed, extras)
        self.assertNotIn("claimed successfully", self.log.read_text(encoding="utf-8"))
        self.assertEqual(len(self.extra_log.read_text(encoding="utf-8").splitlines()), 1)


class PublishExtraLogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "master")
        git(self.repo, "config", "user.email", "codm-test@example.com")
        git(self.repo, "config", "user.name", "codm-test")
        self.log = self.repo / "run.log"
        self.log.write_text("2026-10-01 00:00:00 UTC - claimed successfully\n", encoding="utf-8")
        git(self.repo, "add", "run.log")
        git(self.repo, "commit", "-m", "initial")
        self.bare = root / "bare.git"
        subprocess.run(["git", "init", "--bare", "-b", "master", str(self.bare)], check=True, capture_output=True)
        git(self.repo, "remote", "add", "origin", str(self.bare))
        git(self.repo, "push", "-u", "origin", "HEAD")
        self.extra = self.repo / bot.EXTRA_LOG_NAME

    def publish(self) -> None:
        with patch.object(bot, "LOG_FILE", self.log):
            bot.git_push_log()

    def committed(self) -> list[str]:
        return git(self.repo, "show", "--name-only", "--pretty=format:", "HEAD").splitlines()

    def test_a_new_extra_log_is_tracked_and_published_with_run_log(self):
        self.log.write_text(self.log.read_text(encoding="utf-8") + "2026-12-20 05:00:00 UTC - already claimed\n", encoding="utf-8")
        self.extra.write_text("2026-12-20 05:01:00 UTC - extra gifts: none on offer\n", encoding="utf-8")
        notes = self.repo / "notes.txt"
        notes.write_text("staged, never published\n", encoding="utf-8")
        git(self.repo, "add", "notes.txt")
        self.publish()
        self.assertEqual(sorted(self.committed()), ["extra-gifts.log", "run.log"])
        self.assertEqual(git(self.bare, "rev-parse", "master"), git(self.repo, "rev-parse", "HEAD"))
        self.assertIn("notes.txt", git(self.repo, "diff", "--cached", "--name-only").splitlines())

    def test_only_the_extra_log_changed(self):
        self.extra.write_text("first\n", encoding="utf-8")
        self.publish()
        self.extra.write_text("first\nsecond\n", encoding="utf-8")
        self.publish()
        self.assertEqual(self.committed(), ["extra-gifts.log"])
        self.assertEqual(git(self.bare, "rev-parse", "master"), git(self.repo, "rev-parse", "HEAD"))

    def test_no_extra_log_keeps_the_old_behaviour(self):
        self.log.write_text(self.log.read_text(encoding="utf-8") + "2026-12-20 05:00:00 UTC - already claimed\n", encoding="utf-8")
        self.publish()
        self.assertEqual(self.committed(), ["run.log"])
        self.assertFalse(self.extra.exists())

    def test_an_extra_log_git_will_not_add_does_not_block_run_log(self):
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("*.log\n", encoding="utf-8")
        self.log.write_text(self.log.read_text(encoding="utf-8") + "2026-12-20 05:00:00 UTC - already claimed\n", encoding="utf-8")
        self.extra.write_text("line\n", encoding="utf-8")
        self.publish()
        self.assertEqual(self.committed(), ["run.log"])
        self.assertEqual(git(self.bare, "rev-parse", "master"), git(self.repo, "rev-parse", "HEAD"))

    def test_a_code_commit_still_blocks_the_push(self):
        published = git(self.bare, "rev-parse", "master")
        (self.repo / "bot.py").write_text("# local edit\n", encoding="utf-8")
        git(self.repo, "add", "bot.py")
        git(self.repo, "commit", "-m", "local code")
        self.extra.write_text("line\n", encoding="utf-8")
        self.publish()
        self.assertEqual(self.committed(), ["extra-gifts.log"])
        self.assertEqual(git(self.bare, "rev-parse", "master"), published)

    def test_unpushed_log_commits_of_both_files_are_pushed_later(self):
        self.extra.write_text("line\n", encoding="utf-8")
        git(self.repo, "add", "extra-gifts.log")
        git(self.repo, "commit", "-m", "log: earlier")
        self.publish()
        self.assertEqual(git(self.bare, "rev-parse", "master"), git(self.repo, "rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
