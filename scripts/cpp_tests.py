#!/usr/bin/env python3
"""Build and run the production C++ Qt Test target (fake transport/device).

This is the production-C++ counterpart to ``tests/run_tests.py`` (which is a
pure-Python reference model and does not load Qt or the production code).  It
configures/builds ``tests/cpp`` against the installed Qt 6 SDK and runs
``tst_openmv_production`` with ``QT_QPA_PLATFORM=offscreen``.

It does NOT build the IDE, does NOT open a real serial port and does NOT touch
hardware.  Logs go to ``build/lint/cpp-tests.log`` by default.

Exit codes: 0 pass, 1 test/build failure, 2 missing toolchain/configuration.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def find_qt_dir(explicit: Optional[str]) -> Optional[Path]:
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    for env_name in ("QT_DIR", "QTDIR", "QT_ROOT_DIR"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value))
    candidates.extend(
        [
            Path("D:/QT/6.5.3/mingw_64"),
            Path("C:/Qt/6.5.3/mingw_64"),
        ]
    )
    for candidate in candidates:
        if (candidate / "lib" / "cmake" / "Qt6" / "Qt6Config.cmake").is_file():
            return candidate.resolve()
    return None


def which_or_candidate(name: str, candidates: Sequence[Path]) -> Optional[Path]:
    found = shutil.which(name)
    if found:
        return Path(found)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_cmake(qt_dir: Optional[Path]) -> Optional[Path]:
    candidates: List[Path] = []
    if qt_dir is not None:
        qt_root = qt_dir.parent.parent
        candidates.extend(
            [
                qt_root / "Tools" / "CMake_64" / "bin" / "cmake.exe",
                qt_root / "Tools" / "CMake" / "bin" / "cmake.exe",
                qt_root / "Tools" / "CMake_64" / "bin" / "cmake",
            ]
        )
    candidates.extend([Path("D:/QT/Tools/CMake_64/bin/cmake.exe"), Path("C:/Qt/Tools/CMake_64/bin/cmake.exe")])
    return which_or_candidate("cmake", candidates)


def find_ninja(qt_dir: Optional[Path], cmake: Optional[Path]) -> Optional[Path]:
    candidates: List[Path] = []
    if qt_dir is not None:
        qt_root = qt_dir.parent.parent
        candidates.extend(
            [
                qt_root / "Tools" / "Ninja" / "ninja.exe",
                qt_root / "Tools" / "Ninja" / "ninja",
            ]
        )
    if cmake is not None:
        candidates.append(cmake.parent.parent.parent / "Ninja" / "ninja.exe")
    candidates.extend([Path("D:/QT/Tools/Ninja/ninja.exe"), Path("C:/Qt/Tools/Ninja/ninja.exe")])
    return which_or_candidate("ninja", candidates)


def find_mingw_bin(qt_dir: Optional[Path]) -> Optional[Path]:
    candidates: List[Path] = []
    if qt_dir is not None:
        tools = qt_dir.parent.parent / "Tools"
        if tools.is_dir():
            for child in sorted(tools.glob("mingw*"), reverse=True):
                if (child / "bin" / "g++.exe").is_file():
                    candidates.append(child / "bin")
                elif (child / "bin" / "g++").is_file():
                    candidates.append(child / "bin")
    for path in os.environ.get("PATH", "").split(os.pathsep):
        if not path:
            continue
        directory = Path(path)
        if (directory / "g++.exe").is_file() or (directory / "g++").is_file():
            candidates.append(directory)
    return candidates[0] if candidates else None


def run_command(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Dict[str, str],
    timeout: float,
) -> Tuple[int, str, bool]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, output, False
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        return 124, stdout + stderr, True
    except OSError as exc:
        return 127, str(exc), False


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and run the production C++ Qt Test suite (fake transport; no hardware)."
    )
    parser.add_argument("--repo-root", default=None, help="repository root (default: parent of scripts/)")
    parser.add_argument("--build-dir", default=None, help="CMake build dir (default: <root>/build/tests-cpp)")
    parser.add_argument("--qt-dir", default=None, help="Qt 6 prefix (default: env or D:/QT/6.5.3/mingw_64)")
    parser.add_argument("--log-file", default=None, help="combined log file (default: <root>/build/lint/cpp-tests.log)")
    parser.add_argument("--skip-build", action="store_true", help="run the already built executable")
    parser.add_argument("--test-filter", nargs="*", default=None, help="optional QtTest function names")
    parser.add_argument("--build-timeout", type=float, default=240.0, help="timeout for configure/build in seconds")
    parser.add_argument("--test-timeout", type=float, default=180.0, help="timeout for the test executable in seconds")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    root = Path(args.repo_root).resolve() if args.repo_root else project_root()
    tests_dir = root / "tests" / "cpp"
    build_dir = Path(args.build_dir).resolve() if args.build_dir else root / "build" / "tests-cpp"
    log_file = (
        Path(args.log_file).resolve() if args.log_file else root / "build" / "lint" / "cpp-tests.log"
    )
    log_file.parent.mkdir(parents=True, exist_ok=True)

    lines: List[str] = []
    started = time.monotonic()

    def emit(text: str = "") -> None:
        lines.append(text)
        print(text)

    emit("=" * 78)
    emit("CanMV K230 IDE - production C++ Qt Test suite")
    emit("NOTE: builds/runs tests/cpp against production transport/IO/decoder sources with fake devices.")
    emit("      No IDE build, no real serial port, no hardware; hardware acceptance stays BLOCKED.")
    emit("=" * 78)
    emit("time: %s" % time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    emit("root: %s" % root)
    emit("tests dir: %s" % tests_dir)
    emit("build dir: %s" % build_dir)
    emit("log file: %s" % log_file)
    emit("")

    def finish(exit_code: int, reason: str) -> int:
        emit("")
        emit("RESULT: %s (%s)" % ("PASS" if exit_code == 0 else "FAIL", reason))
        emit("total: %.1fs" % (time.monotonic() - started))
        emit("=" * 78)
        log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("(full log written to %s)" % log_file)
        return exit_code

    if not tests_dir.is_dir():
        emit("ERROR: tests/cpp directory missing: %s" % tests_dir)
        return finish(2, "tests/cpp missing")

    qt_dir = find_qt_dir(args.qt_dir)
    cmake = find_cmake(qt_dir)
    ninja = find_ninja(qt_dir, cmake)
    mingw_bin = find_mingw_bin(qt_dir)

    emit("qt dir: %s" % (qt_dir if qt_dir else "NOT FOUND"))
    emit("cmake: %s" % (cmake if cmake else "NOT FOUND"))
    emit("ninja: %s" % (ninja if ninja else "NOT FOUND"))
    emit("mingw bin: %s" % (mingw_bin if mingw_bin else "NOT FOUND"))
    emit("")

    missing: List[str] = []
    if qt_dir is None:
        missing.append("Qt 6 prefix (use --qt-dir or QT_DIR)")
    if cmake is None:
        missing.append("cmake")
    if ninja is None:
        missing.append("ninja")
    if missing:
        emit("ERROR: cannot build production C++ tests; missing: %s" % ", ".join(missing))
        emit("       install Qt 6.5.3 + CMake + Ninja, or pass --skip-cpp-tests to verify.py")
        return finish(2, "toolchain missing")

    assert qt_dir is not None and cmake is not None and ninja is not None
    build_env = os.environ.copy()
    path_entries: List[str] = [str(qt_dir / "bin")]
    if mingw_bin is not None:
        path_entries.append(str(mingw_bin))
    path_entries.extend([str(cmake.parent), str(ninja.parent)])
    build_env["PATH"] = os.pathsep.join(path_entries + [build_env.get("PATH", "")])

    if not args.skip_build:
        configure_cmd = [
            str(cmake),
            "-S",
            str(tests_dir),
            "-B",
            str(build_dir),
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_PREFIX_PATH=%s" % qt_dir.as_posix(),
        ]
        if mingw_bin is not None:
            cxx = mingw_bin / ("g++.exe" if os.name == "nt" else "g++")
            if cxx.is_file():
                configure_cmd.append("-DCMAKE_CXX_COMPILER=%s" % cxx.as_posix())

        emit(">>> configure: %s" % " ".join(configure_cmd))
        rc, out, timed_out = run_command(configure_cmd, cwd=root, env=build_env, timeout=args.build_timeout)
        if out.strip():
            emit(out.rstrip())
        if timed_out or rc != 0:
            emit("<<< configure FAILED (exit=%s, timed_out=%s)" % (rc, timed_out))
            return finish(1, "configure failed")

        build_cmd = [str(cmake), "--build", str(build_dir)]
        emit(">>> build: %s" % " ".join(build_cmd))
        rc, out, timed_out = run_command(build_cmd, cwd=root, env=build_env, timeout=args.build_timeout)
        if out.strip():
            emit(out.rstrip())
        if timed_out or rc != 0:
            emit("<<< build FAILED (exit=%s, timed_out=%s)" % (rc, timed_out))
            return finish(1, "build failed")
    else:
        emit(">>> build skipped (--skip-build)")

    exe_name = "tst_openmv_production.exe" if os.name == "nt" else "tst_openmv_production"
    exe = build_dir / exe_name
    if not exe.is_file():
        emit("ERROR: test executable not found: %s" % exe)
        return finish(1, "executable missing")

    test_env = build_env.copy()
    test_env["QT_QPA_PLATFORM"] = "offscreen"
    test_cmd = [str(exe)] + list(args.test_filter or [])
    emit(">>> run: %s (QT_QPA_PLATFORM=offscreen)" % " ".join(test_cmd))
    rc, out, timed_out = run_command(test_cmd, cwd=root, env=test_env, timeout=args.test_timeout)
    if out.strip():
        emit(out.rstrip())
    if timed_out or rc != 0:
        emit("<<< tests FAILED (exit=%s, timed_out=%s)" % (rc, timed_out))
        return finish(1, "tests failed")

    passed_count = "?"
    match = re.search(r"Totals:\s*(\d+)\s+passed,\s*(\d+)\s+failed", out)
    if match:
        passed_count = "%s passed, %s failed" % (match.group(1), match.group(2))
    emit("<<< production C++ Qt tests passed (exit=0; %s)" % passed_count)
    return finish(0, "production C++ tests passed")


if __name__ == "__main__":
    sys.exit(main())
