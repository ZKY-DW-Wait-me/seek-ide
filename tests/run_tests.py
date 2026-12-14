#!/usr/bin/env python3
"""Run the offline USB debug protocol model tests.

These tests use a pure-Python reference model only.  They do NOT touch a
serial port, do NOT run firmware, and do NOT exercise the real Qt/C++ driver.
Hardware verification remains BLOCKED until a board is available.
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run CanMV IDE offline protocol model tests.")
    parser.add_argument("--pattern", default="test_*.py", help="unittest file pattern (default: test_*.py)")
    parser.add_argument("--quiet", action="store_true", help="less verbose unittest output")
    args = parser.parse_args(argv)

    print("=" * 72)
    print("CanMV IDE offline protocol/model tests")
    print("Scope: pure-Python model only; NO hardware, NO firmware, NO real C++ driver.")
    print("=" * 72)

    loader = unittest.TestLoader()
    suite = loader.discover(str(HERE), pattern=args.pattern)
    runner = unittest.TextTestRunner(verbosity=1 if args.quiet else 2)
    result = runner.run(suite)

    print("-" * 72)
    print(
        "OFFLINE MODEL TEST SUMMARY: ran=%d failures=%d errors=%d skipped=%d"
        % (result.testsRun, len(result.failures), len(result.errors), len(result.skipped))
    )
    if result.testsRun == 0:
        print("ERROR: no offline tests were discovered; check --pattern and tests/ contents.")
        print("RESULT: FAIL")
        return 1
    if result.wasSuccessful():
        print("RESULT: PASS (offline model tests only; hardware/host-driver verification still required)")
        return 0
    print("RESULT: FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
