"""Human-required stop for redemption-code flows.

This repository supports the official daily-gift claim only. Redemption-code
automation and CAPTCHA handling are intentionally disabled.
"""

from __future__ import annotations


def main() -> int:
    print("human-required: redemption codes require manual completion")
    print("CAPTCHA, session and submit actions are not automated.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
