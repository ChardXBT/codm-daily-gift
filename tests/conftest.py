"""Test-wide settings.

main() runs the extra free gifts pass after the Daily Gift. Tests that call
main() must never open the real store, so the pass is off unless a test
turns it on explicitly (tests/test_extra_gifts_integration.py).
"""

import os

os.environ["CODM_EXTRA_GIFTS"] = "0"
