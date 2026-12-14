#!/usr/bin/env python3
"""One-shot offline verification: lint + offline model tests + summary.

Runs:
1. ``scripts/lint.py``  - Python (ruff), YAML/JSON workflows, C++ (cppcheck).
2. ``tests/run_tests.py`` - pure-Python offline USBDBG protocol model tests.

It does NOT build the project, does NOT touch hardware, and does NOT claim
hardware/real-driver verification.  Build artifacts are produced separately by
the Lead via ``make.py``.

Exit code: 0 only when every selected step passes; non-zero otherwise.
Logs: ``build/lint/verify.log`` plus each step's own log.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def run_capture(
    cmd: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    timeout: Optional[float] = None,
) -> Tuple[int, str, str, float, bool]:
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", time.monotonic() - start, False
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        return 124, stdout, stderr, time.monotonic() - start, True
    except OSError as exc:
        return 127, "", str(exc), time.monotonic() - start, False


def git_brief(root: Path) -> str:
    git = shutil.which("git")
    if not git:
        return "git: not available"
    parts: List[str] = []
    rc, out, _err, _elapsed, _timed_out = run_capture([git, "-C", str(root), "rev-parse", "--short", "HEAD"], timeout=30)
    parts.append("outer HEAD=%s" % (out.strip() if rc == 0 and out.strip() else "unknown"))
    sub = root / "qt-creator"
    if (sub / "src" / "plugins" / "openmv").is_dir():
        rc, out, _err, _elapsed, _timed_out = run_capture(
            [git, "-C", str(sub), "rev-parse", "--short", "HEAD"], timeout=30
        )
        head = out.strip() if rc == 0 and out.strip() else "unknown"
        rc, out, _err, _elapsed, _timed_out = run_capture(
            [git, "-C", str(sub), "status", "--porcelain", "--", "src/plugins/openmv"], timeout=30
        )
        dirty = out.strip().splitlines() if rc == 0 and out.strip() else []
        parts.append("qt-creator HEAD=%s modified_openmv_files=%d" % (head, len(dirty)))
    else:
        parts.append("qt-creator: not checked out at %s" % sub)
    return "; ".join(parts)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run CanMV IDE lint + offline model tests (no build, no hardware).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python scripts/verify.py\n"
            "  python scripts/verify.py --skip-lint\n"
            "  python scripts/verify.py --lint-arg=--cpp-scope=changed\n"
            "  python scripts/verify.py --lint-arg=--cpp-strict --log-dir build/lint-strict\n"
        ),
    )
    parser.add_argument("--root", default=None, help="repository root (default: parent of scripts/)")
    parser.add_argument("--log-dir", default=None, help="log directory (default: <root>/build/lint)")
    parser.add_argument("--skip-lint", action="store_true", help="skip lint.py")
    parser.add_argument("--skip-tests", action="store_true", help="skip offline tests")
    parser.add_argument(
        "--lint-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="extra argument forwarded to scripts/lint.py (repeatable; use --lint-arg=--flag form)",
    )
    parser.add_argument(
        "--test-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="extra argument forwarded to tests/run_tests.py (repeatable)",
    )
    parser.add_argument("--lint-timeout", type=float, default=2400.0, help="lint step timeout in seconds")
    parser.add_argument("--test-timeout", type=float, default=300.0, help="offline test step timeout in seconds")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve() if args.root else project_root()
    if not root.is_dir():
        print("ERROR: repository root is not a directory: %s" % root, file=sys.stderr)
        return 2
    if args.skip_lint and args.skip_tests:
        print("ERROR: nothing to do (both --skip-lint and --skip-tests given)", file=sys.stderr)
        return 2

    log_dir = Path(args.log_dir).resolve() if args.log_dir else root / "build" / "lint"
    log_dir.mkdir(parents=True, exist_ok=True)
    started = datetime.now().astimezone()
    started_mono = time.monotonic()
    output: List[str] = []

    def emit(text: str = "") -> None:
        output.append(text)
        print(text)

    emit("=" * 78)
    emit("CanMV IDE K230 - offline verification (lint + protocol model tests)")
    emit("NOTE: no build is invoked here; no serial port/hardware is touched.")
    emit("      The tests are OFFLINE MODEL tests, not hardware or real C++ driver tests.")
    emit("=" * 78)
    emit("time: %s" % started.isoformat(timespec="seconds"))
    emit("root: %s" % root)
    emit("repo: %s" % git_brief(root))
    emit("log dir: %s" % log_dir)
    emit("")

    steps: List[Tuple[str, bool, bool, str, float, Optional[Path]]] = []

    # ---- 1. lint ---------------------------------------------------------
    if not args.skip_lint:
        lint_script = root / "scripts" / "lint.py"
        emit(">>> [1/2] lint: %s" % lint_script)
        if not lint_script.is_file():
            emit("ERROR: lint script missing: %s" % lint_script)
            steps.append(("lint", False, False, "lint.py missing", 0.0, None))
        else:
            cmd = [sys.executable, str(lint_script), "--root", str(root), "--log-dir", str(log_dir)] + list(
                args.lint_arg
            )
            rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=root, timeout=args.lint_timeout)
            if out.strip():
                emit(out.rstrip())
            if err.strip():
                emit("--- lint stderr ---")
                emit(err.rstrip())
            passed = rc == 0 and not timed_out
            if timed_out:
                reason = "lint timed out after %.0fs" % args.lint_timeout
            elif passed:
                reason = "lint passed (exit=0)"
            else:
                reason = "lint failed (exit=%s)" % rc
            emit("<<< lint: %s (%.1fs)" % (reason, elapsed))
            emit("")
            steps.append(("lint", passed, timed_out, reason, elapsed, log_dir / "lint-summary.log"))
    else:
        emit(">>> [1/2] lint: SKIPPED (--skip-lint)")
        emit("")
        steps.append(("lint", True, False, "skipped (--skip-lint)", 0.0, None))

    # ---- 2. offline tests ------------------------------------------------
    if not args.skip_tests:
        tests_script = root / "tests" / "run_tests.py"
        emit(">>> [2/2] offline protocol/model tests: %s" % tests_script)
        if not tests_script.is_file():
            emit("ERROR: test runner missing: %s" % tests_script)
            steps.append(("tests", False, False, "run_tests.py missing", 0.0, None))
        else:
            cmd = [sys.executable, str(tests_script)] + list(args.test_arg)
            rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=root, timeout=args.test_timeout)
            test_log = log_dir / "tests.log"
            test_log.write_text(
                "command: %s\n\n--- stdout ---\n%s\n--- stderr ---\n%s\n" % (" ".join(cmd), out, err),
                encoding="utf-8",
            )
            if out.strip():
                emit(out.rstrip())
            if err.strip():
                emit(err.rstrip())
            passed = rc == 0 and not timed_out
            if timed_out:
                reason = "offline tests timed out after %.0fs" % args.test_timeout
            elif passed:
                reason = "offline model tests passed (exit=0)"
            else:
                reason = "offline model tests failed (exit=%s)" % rc
            emit("<<< tests: %s (%.1fs)" % (reason, elapsed))
            emit("")
            steps.append(("tests", passed, timed_out, reason, elapsed, test_log))
    else:
        emit(">>> [2/2] offline protocol/model tests: SKIPPED (--skip-tests)")
        emit("")
        steps.append(("tests", True, False, "skipped (--skip-tests)", 0.0, None))

    # ---- summary ---------------------------------------------------------
    total_elapsed = time.monotonic() - started_mono
    failed_steps = [item for item in steps if not item[1]]
    emit("=" * 78)
    emit("VERIFICATION SUMMARY")
    for name, passed, timed_out, reason, elapsed, log_path in steps:
        status = "PASS" if passed else "FAIL"
        if timed_out:
            status = "TIMEOUT"
        line = "  [%s] %-5s %-6.1fs %s" % (status, name, elapsed, reason)
        if log_path is not None:
            line += "  (log: %s)" % log_path
        emit(line)
    emit(
        "  offline model tests: see tests/README.md - NOT hardware, NOT real C++ driver verification."
    )
    emit("  build: not run here (Lead runs make.py separately and reports the artifact).")
    emit("  total: %.1fs" % total_elapsed)
    result_word = "PASS" if not failed_steps else "FAIL"
    emit("RESULT: %s" % result_word)
    emit("=" * 78)

    verify_log = log_dir / "verify.log"
    verify_log.write_text("\n".join(output) + "\n", encoding="utf-8")
    print("(full log written to %s)" % verify_log)
    return 0 if not failed_steps else 1


if __name__ == "__main__":
    sys.exit(main())
