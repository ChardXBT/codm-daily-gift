"""Encoding regressions for the redeem driver's text files.

The driver is copied into an empty temporary root so these tests never
read the real .env or write the real artifacts directory. The subprocess
uses a non-UTF-8 preferred encoding, the normal case on the owner's
Windows hosts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "redeem_driver.py"
NON_ASCII_UID = "player-★-🔥"


class RedeemDriverEncodingTests(unittest.TestCase):
    def copy_driver(self, directory: Path) -> Path:
        target = directory / "redeem_driver.py"
        shutil.copy2(DRIVER, target)
        return target

    def run_driver(self, directory: Path, script: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("PYTHONIOENCODING", None)
        env["LC_ALL"] = "C"
        env["PYTHONUTF8"] = "0"
        env["PYTHONCOERCECLOCALE"] = "0"
        return subprocess.run(
            [
                sys.executable,
                "-X",
                "warn_default_encoding",
                "-W",
                "error::EncodingWarning",
                "-c",
                script,
                str(directory),
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )

    def test_uid_and_status_round_trip_non_ascii_text_with_a_legacy_default_encoding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.copy_driver(root)
            (root / ".env").write_bytes(
                b"\xef\xbb\xbf" + f"CODM_UID={NON_ASCII_UID}\n".encode("utf-8")
            )
            script = r'''
import importlib.util
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("redeem_driver_under_test", root / "redeem_driver.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
assert module.read_uid() == "player-\u2605-\U0001F525", module.read_uid()
module.write_status(state="encoding-test", note="status-\u2605-\U0001F525")
raw = (root / "artifacts" / "redeem-session" / "status.json").read_text(encoding="utf-8")
loaded = json.loads(raw)
assert loaded["note"] == "status-\u2605-\U0001F525", loaded
assert loaded["state"] == "encoding-test", loaded
'''
            result = self.run_driver(root, script)
        self.assertEqual(
            result.returncode,
            0,
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )

    def test_an_empty_or_duplicate_uid_file_keeps_existing_read_uid_semantics(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.copy_driver(root)
            script = r'''
import importlib.util
import sys
from pathlib import Path

root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("redeem_driver_under_test", root / "redeem_driver.py")
module = importlib.util.module_from_spec(spec)
(root / ".env").write_bytes(b"\xef\xbb\xbfCODM_UID=first-\xe2\x98\x85\nCODM_UID=second\n")
spec.loader.exec_module(module)
assert module.read_uid() == "first-\u2605", module.read_uid()
(root / ".env").write_text("\n", encoding="utf-8")
try:
    module.read_uid()
except SystemExit as exc:
    assert str(exc) == "no CODM_UID in .env", exc
else:
    raise AssertionError("empty .env did not fail closed")
'''
            result = self.run_driver(root, script)
        self.assertEqual(
            result.returncode,
            0,
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
