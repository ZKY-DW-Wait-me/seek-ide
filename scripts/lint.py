#!/usr/bin/env python3
"""Unified lint entry for the CanMV IDE K230 repository.

Checks
------
* Python: ``ruff`` with an explicit, reproducible rule set (default
  ``E4,E7,E9,F``) over all ``*.py`` under the repository root, excluding
  ``qt-creator/`` and ``build/``.  If ruff is unavailable, falls back to
  flake8/pyflakes/py_compile for diagnostics, but the section still fails
  unless ``--allow-fallback`` is given (missing tools are reported loudly).
* YAML/JSON: parses ``.github/workflows/*.yml``, ``*.yaml`` and ``*.json`` with
  PyYAML (duplicate keys rejected) / ``json`` and checks basic workflow
  structure (``on``/``jobs``/``runs-on``/``steps``).
* C++: runs ``cppcheck`` (``--std=c++17 --enable=warning,performance,portability
  --inline-suppr --library=qt``) on the OpenMV plugin files in the qt-creator
  checkout.  Gate = ``error`` + ``warning`` must be zero; ``performance`` /
  ``portability`` are reported as advisory (use ``--cpp-strict`` to gate all).
  Reviewed suppressions live in ``scripts/cppcheck-suppressions.txt``.  The
  file scope defaults to files changed relative to the fixed baseline commit
  ``47e7d55...``; if there are none, or git metadata is unavailable, the core
  OpenMV files are checked instead.

Logs are written to ``build/lint/`` (or ``--log-dir``).  Exit codes:
0 = all selected checks passed, 1 = lint findings/failures, 2 = tool/config
error (e.g. missing required tool).

This script never builds the project and never touches hardware.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

BASELINE_COMMIT = "47e7d55b6916fb9abb490fe85815c3c2c242c783"
DEFAULT_PY_SELECT = "E4,E7,E9,F"
DEFAULT_CPP_ENABLE = "warning,performance,portability"
DEFAULT_CPP_JOBS = min(4, os.cpu_count() or 1)
DEFAULT_CPP_TIMEOUT_SECONDS = 1800
DEFAULT_PYTHON_TIMEOUT_SECONDS = 300

EXCLUDED_PY_DIRS = {
    "qt-creator",
    "build",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".ruff_cache",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
}

# OpenMV plugin files in scope for the repair (paths relative to src/plugins/openmv).
CORE_CPP_FILES = [
    "openmvpluginserialport.h",
    "openmvpluginserialport.cpp",
    "openmvpluginio.h",
    "openmvpluginio.cpp",
    "openmvpluginconnect.cpp",
    "openmvplugin.h",
    "openmvplugin.cpp",
    "tools/myqserialportinfo.h",
    "tools/myqserialportinfo.cpp",
]

CPP_EXTENSIONS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
CPP_SKIP_DIRS = {"qcustomplot"}  # third-party plotting library, not in repair scope
CPP_GATE_SEVERITIES = {"error", "warning"}

FINDING_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<severity>error|warning|performance|portability|style|information|debug):"
    r"(?P<id>[A-Za-z0-9_]+):(?P<message>.*)$"
)
CPP_ENABLE_RE = re.compile(
    r"^(?:all|(?:error|warning|style|performance|portability|information)(?:,(?:error|warning|style|performance|portability|information))*)$"
)
RUFF_ERROR_COUNT_RE = re.compile(r"Found (\d+) error")


# ---------------------------------------------------------------------------
# Result structures and small helpers
# ---------------------------------------------------------------------------


@dataclass
class CheckResult:
    key: str
    title: str
    passed: bool
    summary: str
    log_path: Optional[Path] = None
    error_count: int = 0
    warning_count: int = 0
    advisory_count: int = 0
    notes: List[str] = field(default_factory=list)


@dataclass
class Finding:
    file: str
    line: int
    severity: str
    finding_id: str
    message: str


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def scripts_dir() -> Path:
    return Path(__file__).resolve().parent


def default_ro_checkout() -> Path:
    env = os.environ.get("CANMV_QT_CREATOR_RO")
    if env:
        return Path(env).expanduser()
    return Path.home() / "AppData" / "Local" / "Temp" / "canmv_qt_creator_ro"


def rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def write_log(path: Path, lines: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_capture(
    cmd: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    timeout: Optional[float] = None,
) -> Tuple[int, str, str, float, bool]:
    """Run a command; returns (returncode, stdout, stderr, elapsed_s, timed_out)."""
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


def tool_version(cmd_prefix: Sequence[str]) -> Optional[str]:
    rc, out, err, _elapsed, _timed_out = run_capture(list(cmd_prefix) + ["--version"], timeout=30)
    if rc != 0:
        return None
    text = (out or err).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else None


def strip_tool_prefix(version: str, tool: str) -> str:
    prefix = tool.lower() + " "
    if version.lower().startswith(prefix):
        return version[len(prefix):].strip()
    return version


def resolve_ruff(explicit: Optional[str]) -> Tuple[Optional[List[str]], Optional[str], str]:
    """Return (command_prefix, version, note)."""
    candidates: List[Tuple[str, List[str]]] = []
    if explicit:
        exe = explicit if Path(explicit).is_file() else shutil.which(explicit)
        if not exe:
            return None, None, "explicit --ruff not found: %s" % explicit
        candidates.append(("explicit", [exe]))
    found = shutil.which("ruff")
    if found:
        candidates.append(("PATH", [found]))
    if importlib.util.find_spec("ruff") is not None:
        candidates.append(("python -m ruff", [sys.executable, "-m", "ruff"]))
    for label, prefix in candidates:
        version = tool_version(prefix)
        if version:
            return prefix, version, label
    return None, None, "ruff not found on PATH or importable as a Python module"


def find_cppcheck(explicit: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if explicit:
        exe = explicit if Path(explicit).is_file() else shutil.which(explicit)
        return (exe, tool_version([exe])) if exe else (None, None)
    exe = shutil.which("cppcheck")
    return (exe, tool_version([exe])) if exe else (None, None)


def split_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


# ---------------------------------------------------------------------------
# Python check (ruff, with fallback)
# ---------------------------------------------------------------------------


def discover_python_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for path in root.rglob("*.py"):
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if any(part in EXCLUDED_PY_DIRS for part in rel.parts):
            continue
        if path.is_file():
            files.append(path)
    files.sort(key=lambda item: item.as_posix().lower())
    return files


def resolve_python_files(explicit: Optional[Sequence[str]], root: Path) -> Tuple[List[Path], List[str]]:
    if not explicit:
        return discover_python_files(root), []
    files: List[Path] = []
    missing: List[str] = []
    for raw in explicit:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = candidate.resolve()
        if candidate.is_file():
            files.append(candidate)
        else:
            missing.append(raw)
    files.sort(key=lambda item: item.as_posix().lower())
    return files, missing


def run_python_fallback(root: Path, files: Sequence[Path]) -> Tuple[bool, str, List[str]]:
    """Best-effort diagnostics when ruff is missing (degraded mode)."""
    log_lines: List[str] = []
    for name in ("flake8", "pyflakes"):
        exe = shutil.which(name)
        if not exe:
            continue
        cmd = [exe] + [rel_posix(path, root) for path in files]
        rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=root, timeout=DEFAULT_PYTHON_TIMEOUT_SECONDS)
        log_lines.append("fallback tool: %s" % name)
        log_lines.append("command: %s" % " ".join(cmd))
        log_lines.append("exit=%s elapsed=%.2fs timed_out=%s" % (rc, elapsed, timed_out))
        if out.strip():
            log_lines.append("--- stdout ---\n" + out.rstrip())
        if err.strip():
            log_lines.append("--- stderr ---\n" + err.rstrip())
        return rc == 0 and not timed_out, name, log_lines
    cmd = [sys.executable, "-m", "py_compile"] + [str(path) for path in files]
    rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=root, timeout=DEFAULT_PYTHON_TIMEOUT_SECONDS)
    log_lines.append("fallback tool: python -m py_compile (syntax only)")
    log_lines.append("command: %s" % " ".join(cmd))
    log_lines.append("exit=%s elapsed=%.2fs timed_out=%s" % (rc, elapsed, timed_out))
    if out.strip():
        log_lines.append("--- stdout ---\n" + out.rstrip())
    if err.strip():
        log_lines.append("--- stderr ---\n" + err.rstrip())
    return rc == 0 and not timed_out, "py_compile", log_lines


def check_python(args, root: Path, log_dir: Path) -> CheckResult:
    log_path = log_dir / "python-ruff.log"
    lines: List[str] = []
    lines.append("CanMV IDE lint - Python (ruff)")
    lines.append("time: %s" % datetime.now().astimezone().isoformat(timespec="seconds"))
    lines.append("root: %s" % root)
    lines.append("rule selection: %s (ruff --isolated; not the tool's expanded defaults)" % args.py_select)

    files, missing = resolve_python_files(args.py_files, root)
    if missing:
        message = "explicit --py-files not found: %s" % ", ".join(missing)
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("python", "Python (ruff)", False, message, log_path, error_count=len(missing))

    if not files:
        message = "no Python files found under %s (expected make.py at least)" % root
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("python", "Python (ruff)", False, message, log_path, error_count=1)

    lines.append("files (%d):" % len(files))
    lines.extend("  " + rel_posix(path, root) for path in files)

    ruff_cmd, ruff_version, ruff_note = resolve_ruff(args.ruff)
    if ruff_cmd is None:
        install_hint = "python -m pip install ruff  (or: scoop install ruff)"
        lines.append("ruff unavailable: %s" % ruff_note)
        lines.append("install: " + install_hint)
        fb_passed, fb_tool, fb_lines = run_python_fallback(root, files)
        lines.extend(fb_lines)
        passed = fb_passed and args.allow_fallback
        summary = "ruff missing (install: %s); fallback %s: %s" % (
            install_hint,
            fb_tool,
            "pass" if fb_passed else "fail",
        )
        if args.allow_fallback:
            summary += " [degraded: --allow-fallback]"
        write_log(log_path, lines)
        return CheckResult(
            "python",
            "Python (ruff)",
            passed,
            summary,
            log_path,
            error_count=0 if passed else 1,
        )

    cmd = list(ruff_cmd) + [
        "check",
        "--isolated",
        "--no-cache",
        "--select",
        args.py_select,
        "--output-format",
        "concise",
    ]
    if args.py_ignore:
        cmd += ["--ignore", args.py_ignore]
    cmd += [rel_posix(path, root) for path in files]

    rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=root, timeout=args.python_timeout)
    combined = (out or "") + "\n" + (err or "")
    match = RUFF_ERROR_COUNT_RE.search(combined)
    count = int(match.group(1)) if match else (0 if rc == 0 else 1)

    lines.append("tool: %s (%s)" % (ruff_version, ruff_note))
    lines.append("command: %s" % " ".join(cmd))
    lines.append("exit=%s errors=%s elapsed=%.2fs timed_out=%s" % (rc, count, elapsed, timed_out))
    if out.strip():
        lines.append("--- stdout ---\n" + out.rstrip())
    if err.strip():
        lines.append("--- stderr ---\n" + err.rstrip())

    if timed_out:
        message = "ruff timed out after %.0fs" % args.python_timeout
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("python", "Python (ruff)", False, message, log_path, error_count=1)

    if rc not in (0, 1) or (rc == 0 and count != 0):
        message = "ruff failed to run cleanly (exit=%s, parsed errors=%s)" % (rc, count)
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("python", "Python (ruff)", False, message, log_path, error_count=1)

    passed = count == 0
    if passed:
        summary = "%s: 0 errors across %d files (select=%s)" % (ruff_version, len(files), args.py_select)
        lines.append("PASS: " + summary)
    else:
        summary = "%s: %d error(s) across %d files (select=%s)" % (ruff_version, count, len(files), args.py_select)
        lines.append("FAIL: " + summary)
        lines.append("fix: run `ruff check --select %s --fix <files>` where safe, or edit manually." % args.py_select)
    write_log(log_path, lines)
    return CheckResult("python", "Python (ruff)", passed, summary, log_path, error_count=count)


# ---------------------------------------------------------------------------
# YAML / JSON workflow check
# ---------------------------------------------------------------------------


def discover_workflow_files(root: Path, explicit: Optional[Sequence[str]]) -> Tuple[Optional[Path], List[Path], List[str]]:
    if explicit:
        files: List[Path] = []
        missing: List[str] = []
        for raw in explicit:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = root / candidate
            candidate = candidate.resolve()
            if candidate.is_file():
                files.append(candidate)
            else:
                missing.append(raw)
        return None, sorted(files, key=lambda item: item.as_posix().lower()), missing
    workflow_dir = root / ".github" / "workflows"
    if not workflow_dir.is_dir():
        return workflow_dir, [], []
    files = [
        path
        for path in workflow_dir.iterdir()
        if path.is_file() and path.suffix.lower() in (".yml", ".yaml", ".json")
    ]
    files.sort(key=lambda item: item.as_posix().lower())
    return workflow_dir, files, []


def make_unique_yaml_loader(yaml_module):
    class UniqueKeyLoader(yaml_module.SafeLoader):
        pass

    def construct_mapping(loader, node, deep=False):
        loader.flatten_mapping(node)
        mapping: Dict[object, object] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError as exc:
                raise yaml_module.constructor.ConstructorError(
                    None, None, "unhashable mapping key %r" % (key,), key_node.start_mark
                ) from exc
            if key in mapping:
                raise yaml_module.constructor.ConstructorError(
                    None, None, "duplicate mapping key %r" % (key,), key_node.start_mark
                )
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueKeyLoader.add_constructor(
        yaml_module.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping
    )
    return UniqueKeyLoader


def make_unique_json_pairs():
    def object_pairs_hook(pairs):
        result: Dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key %r" % (key,))
            result[key] = value
        return result

    return object_pairs_hook


def validate_workflow_structure(data: object, label: str) -> List[str]:
    """Basic GitHub Actions structure: trigger + jobs + runs-on + steps."""
    errors: List[str] = []
    if not isinstance(data, dict):
        return ["%s: top-level YAML value must be a mapping" % label]
    if ("on" not in data) and (True not in data):
        errors.append("%s: missing workflow trigger ('on')" % label)
    jobs = data.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append("%s: 'jobs' must be a non-empty mapping" % label)
        return errors
    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            errors.append("%s: job %r must be a mapping" % (label, job_name))
            continue
        if ("runs-on" not in job) and ("uses" not in job):
            errors.append("%s: job %r is missing 'runs-on' or 'uses'" % (label, job_name))
        steps = job.get("steps")
        if steps is not None:
            if not isinstance(steps, list) or not steps:
                errors.append("%s: job %r 'steps' must be a non-empty list" % (label, job_name))
            else:
                for index, step in enumerate(steps):
                    if not isinstance(step, dict):
                        errors.append("%s: job %r step %d must be a mapping" % (label, job_name, index))
                    elif ("uses" not in step) and ("run" not in step):
                        errors.append(
                            "%s: job %r step %d has neither 'uses' nor 'run'" % (label, job_name, index)
                        )
    return errors


def check_yaml(args, root: Path, log_dir: Path) -> CheckResult:
    log_path = log_dir / "yaml.log"
    lines: List[str] = []
    lines.append("CanMV IDE lint - YAML/JSON workflows")
    lines.append("time: %s" % datetime.now().astimezone().isoformat(timespec="seconds"))
    lines.append("root: %s" % root)

    try:
        import yaml  # type: ignore

        yaml_version = getattr(yaml, "__version__", "unknown")
        yaml_module = yaml
    except Exception as exc:  # pragma: no cover - environment dependent
        yaml_module = None
        yaml_version = None
        lines.append("PyYAML import failed: %s" % exc)

    workflow_dir, files, missing = discover_workflow_files(root, args.yaml_files)
    if missing:
        message = "explicit --yaml-files not found: %s" % ", ".join(missing)
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("yaml", "YAML/JSON workflows", False, message, log_path, error_count=len(missing))
    if workflow_dir is None and args.yaml_files and not files:
        message = "no YAML/JSON files selected"
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("yaml", "YAML/JSON workflows", False, message, log_path, error_count=1)
    if workflow_dir is not None and not workflow_dir.is_dir():
        message = "workflow directory not found: %s" % workflow_dir
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("yaml", "YAML/JSON workflows", False, message, log_path, error_count=1)
    if not files:
        message = "no .yml/.yaml/.json files found under %s" % workflow_dir
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("yaml", "YAML/JSON workflows", False, message, log_path, error_count=1)

    lines.append("files (%d):" % len(files))
    lines.extend("  " + rel_posix(path, root) for path in files)
    lines.append("PyYAML: %s" % (yaml_version if yaml_version else "UNAVAILABLE"))
    if yaml_module is not None:
        loader = make_unique_yaml_loader(yaml_module)
    else:
        loader = None
    json_pairs = make_unique_json_pairs()

    errors: List[str] = []
    parsed_yaml = 0
    parsed_json = 0
    workflow_count = 0
    for path in files:
        label = rel_posix(path, root)
        suffix = path.suffix.lower()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            errors.append("%s: cannot read: %s" % (label, exc))
            lines.append("FAIL %s: cannot read: %s" % (label, exc))
            continue
        if suffix == ".json":
            try:
                data = json.loads(text, object_pairs_hook=json_pairs)
            except ValueError as exc:
                errors.append("%s: invalid JSON: %s" % (label, exc))
                lines.append("FAIL %s: invalid JSON: %s" % (label, exc))
                continue
            if not isinstance(data, dict):
                errors.append("%s: top-level JSON value must be an object" % label)
                lines.append("FAIL %s: top-level JSON value must be an object" % label)
                continue
            parsed_json += 1
            lines.append("PASS %s: valid JSON object (keys=%d)" % (label, len(data)))
            continue
        # YAML
        if loader is None:
            errors.append(
                "%s: PyYAML not installed; cannot parse YAML (install: %s -m pip install pyyaml)"
                % (label, sys.executable)
            )
            lines.append("FAIL %s: PyYAML not installed" % label)
            continue
        try:
            data = yaml_module.load(text, Loader=loader)
        except Exception as exc:  # PyYAML raises several exception types
            errors.append("%s: invalid YAML: %s" % (label, exc))
            lines.append("FAIL %s: invalid YAML: %s" % (label, exc))
            continue
        if data is None:
            errors.append("%s: YAML document is empty" % label)
            lines.append("FAIL %s: YAML document is empty" % label)
            continue
        parsed_yaml += 1
        is_workflow = path.parent.name == "workflows" or path.parent == workflow_dir
        if is_workflow:
            workflow_count += 1
            problems = validate_workflow_structure(data, label)
            if problems:
                errors.extend(problems)
                for problem in problems:
                    lines.append("FAIL " + problem)
            else:
                jobs = data.get("jobs") if isinstance(data, dict) else {}
                lines.append(
                    "PASS %s: valid workflow YAML (jobs=%d)" % (label, len(jobs) if isinstance(jobs, dict) else 0)
                )
        else:
            lines.append("PASS %s: valid YAML" % label)

    lines.append("parsed: yaml=%d json=%d workflows=%d errors=%d" % (parsed_yaml, parsed_json, workflow_count, len(errors)))
    if errors:
        lines.append("FAIL: %d YAML/JSON problem(s)" % len(errors))
        summary = "%d file(s) checked, %d problem(s)" % (len(files), len(errors))
        if yaml_module is None:
            summary += "; PyYAML missing (install: python -m pip install pyyaml)"
        write_log(log_path, lines)
        return CheckResult("yaml", "YAML/JSON workflows", False, summary, log_path, error_count=len(errors))

    summary = "%d file(s) parsed (%d YAML, %d JSON, %d workflow); structure ok" % (
        len(files),
        parsed_yaml,
        parsed_json,
        workflow_count,
    )
    lines.append("PASS: " + summary)
    write_log(log_path, lines)
    return CheckResult("yaml", "YAML/JSON workflows", True, summary, log_path)


# ---------------------------------------------------------------------------
# C++ check (cppcheck on the OpenMV plugin)
# ---------------------------------------------------------------------------


def resolve_cpp_root(root: Path, explicit: Optional[str]) -> Tuple[Optional[Path], str]:
    if explicit:
        candidate = Path(explicit).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        if not candidate.is_dir():
            return None, "--cpp-root is not a directory: %s" % candidate
        if not (candidate / "src" / "plugins" / "openmv").is_dir():
            return None, "--cpp-root has no src/plugins/openmv: %s" % candidate
        return candidate.resolve(), "explicit --cpp-root"
    candidates = [
        ("qt-creator submodule", root / "qt-creator"),
        ("read-only fallback checkout", default_ro_checkout()),
    ]
    for label, candidate in candidates:
        if candidate and (candidate / "src" / "plugins" / "openmv").is_dir():
            return candidate.resolve(), label
    return None, (
        "no qt-creator checkout found; expected <root>/qt-creator/src/plugins/openmv "
        "or fallback %s (set CANMV_QT_CREATOR_RO or pass --cpp-root)" % default_ro_checkout()
    )


def git_text(cpp_root: Path, git_args: Sequence[str]) -> Tuple[Optional[str], str]:
    git = shutil.which("git")
    if not git:
        return None, "git not available on PATH"
    rc, out, err, _elapsed, _timed_out = run_capture(
        [git, "-C", str(cpp_root)] + list(git_args), timeout=60
    )
    if rc != 0:
        return None, (err or out or "git exited with %s" % rc).strip()
    return out.strip(), ""


def detect_changed_cpp(cpp_root: Path, base: str) -> Tuple[Optional[List[str]], str]:
    """Changed files under src/plugins/openmv relative to ``base``; None if unknown."""
    git = shutil.which("git")
    if not git:
        return None, "git not available on PATH"
    is_work, err = git_text(cpp_root, ["rev-parse", "--is-inside-work-tree"])
    if is_work is None or is_work != "true":
        return None, "not a git work tree (%s)" % (err or is_work)
    exists, err = git_text(cpp_root, ["cat-file", "-e", base + "^{commit}"])
    if exists is None:
        return None, "base commit %s unavailable in this checkout (%s)" % (base[:12], err)
    diff_text, err = git_text(cpp_root, ["diff", "--name-only", base, "--", "src/plugins/openmv"])
    if diff_text is None:
        return None, "git diff failed: %s" % err
    untracked_text, _err = git_text(
        cpp_root, ["ls-files", "--others", "--exclude-standard", "--", "src/plugins/openmv"]
    )
    paths = {line.strip().replace("\\", "/") for line in diff_text.splitlines() if line.strip()}
    if untracked_text:
        paths |= {line.strip().replace("\\", "/") for line in untracked_text.splitlines() if line.strip()}
    changed: List[str] = []
    for rel in sorted(paths):
        full = cpp_root / rel
        if not full.is_file():
            continue
        sub = rel[len("src/plugins/openmv/"):] if rel.startswith("src/plugins/openmv/") else rel
        if not is_lintable_cpp(Path(sub)):
            continue
        changed.append(rel)
    return changed, "changed vs base %s" % base[:12]


def is_lintable_cpp(sub: Path) -> bool:
    if sub.suffix.lower() not in CPP_EXTENSIONS:
        return False
    parts = sub.parts
    if any(part in CPP_SKIP_DIRS for part in parts):
        return False
    if parts and parts[0] == "histogram" and sub.suffix.lower() == ".c":
        return False  # generated color lookup tables
    if parts and parts[0] == "tools" and sub.name.startswith("tag") and sub.suffix.lower() == ".c":
        return False  # vendored AprilTag tables
    return True


def resolve_cpp_files(
    args,
    root: Path,
    cpp_root: Path,
    openmv_dir: Path,
) -> Tuple[Optional[List[Path]], str, str, List[str]]:
    """Returns (files, scope_label, error, log_notes)."""
    notes: List[str] = []
    if args.cpp_files:
        files: List[Path] = []
        missing: List[str] = []
        for raw in args.cpp_files:
            candidate = Path(raw)
            if candidate.is_absolute():
                options = [candidate]
            else:
                options = [cpp_root / candidate, openmv_dir / candidate]
            resolved = next((item for item in options if item.is_file()), None)
            if resolved is None:
                missing.append(raw)
            else:
                files.append(resolved.resolve())
        if missing:
            return None, "explicit", "explicit --cpp-files not found: %s" % ", ".join(missing), notes
        return sorted(set(files)), "explicit", "", notes

    core: List[Path] = []
    core_missing: List[str] = []
    for rel in CORE_CPP_FILES:
        candidate = openmv_dir / rel
        if candidate.is_file():
            core.append(candidate.resolve())
        else:
            core_missing.append(rel)

    scope = args.cpp_scope
    if scope == "core":
        if core_missing:
            return None, "core", "core OpenMV files missing: %s" % ", ".join(core_missing), notes
        return sorted(core), "core", "", notes

    changed, note = detect_changed_cpp(cpp_root, args.cpp_base)
    if changed is None:
        notes.append("changed-file detection unavailable: %s" % note)
        if scope == "changed":
            return None, "changed", "cannot determine changed C++ files: %s" % note, notes
        if core_missing:
            return None, "auto->core", "core OpenMV files missing: %s" % ", ".join(core_missing), notes
        notes.append("auto scope fell back to the core OpenMV file list")
        return sorted(core), "auto->core", "", notes

    notes.append("changed-file detection: %s (%d file(s))" % (note, len(changed)))
    changed_paths = sorted({(cpp_root / rel).resolve() for rel in changed if (cpp_root / rel).is_file()})
    if changed_paths:
        return changed_paths, ("changed" if scope == "changed" else "auto->changed"), "", notes
    if scope == "changed":
        return [], "changed", "", notes
    if core_missing:
        return None, "auto->core", "core OpenMV files missing: %s" % ", ".join(core_missing), notes
    notes.append("no changed OpenMV files vs baseline; auto scope fell back to the core OpenMV file list")
    return sorted(core), "auto->core", "", notes


def check_cpp(args, root: Path, log_dir: Path) -> CheckResult:
    log_path = log_dir / "cppcheck.log"
    raw_log = log_dir / "cppcheck-raw.log"
    lines: List[str] = []
    lines.append("CanMV IDE lint - C++ (cppcheck, OpenMV plugin)")
    lines.append("time: %s" % datetime.now().astimezone().isoformat(timespec="seconds"))
    lines.append("root: %s" % root)

    if not CPP_ENABLE_RE.match(args.cpp_enable.strip()):
        message = "invalid --cpp-enable value: %r" % args.cpp_enable
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1)

    cppcheck, cppcheck_version = find_cppcheck(args.cppcheck)
    if not cppcheck or not cppcheck_version:
        install_hint = "scoop install cppcheck  (or: choco install cppcheck / apt-get install cppcheck)"
        message = "cppcheck not found (install: %s)" % install_hint
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1)

    cpp_root, root_source = resolve_cpp_root(root, args.cpp_root)
    if cpp_root is None:
        message = root_source
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1)
    openmv_dir = cpp_root / "src" / "plugins" / "openmv"
    lines.append("cppcheck: %s (%s)" % (cppcheck_version, cppcheck))
    lines.append("cpp root: %s (%s)" % (cpp_root, root_source))

    head, _head_err = git_text(cpp_root, ["rev-parse", "HEAD"])
    status_text, _status_err = git_text(cpp_root, ["status", "--porcelain", "--", "src/plugins/openmv"])
    lines.append("git HEAD: %s" % (head if head else "unknown"))
    lines.append("baseline commit: %s" % args.cpp_base)
    lines.append("git status (src/plugins/openmv): %s" % (status_text.replace("\n", " | ") if status_text else "(clean)"))

    files, scope_label, error, notes = resolve_cpp_files(args, root, cpp_root, openmv_dir)
    for note in notes:
        lines.append("note: " + note)
    if error:
        lines.append("FAIL: " + error)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, error, log_path, error_count=1)

    files = files or []
    lines.append("scope: %s (%d file(s))" % (scope_label, len(files)))
    for path in files:
        lines.append("  " + rel_posix(path, root))

    if not files:
        summary = "no changed C++ files vs baseline; nothing to check (scope=%s)" % scope_label
        lines.append("PASS: " + summary)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", True, summary, log_path)

    supp_path: Optional[Path] = None
    if args.cpp_suppressions and args.cpp_suppressions.strip().lower() not in ("none", ""):
        candidate = Path(args.cpp_suppressions).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        if not candidate.is_file():
            message = "suppressions file not found: %s" % candidate
            lines.append("FAIL: " + message)
            write_log(log_path, lines)
            return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1)
        supp_path = candidate.resolve()
        lines.append("suppressions file: %s" % supp_path)
        supp_lines = supp_path.read_text(encoding="utf-8-sig").splitlines()
        lines.append("--- reviewed suppressions ---")
        lines.extend("  " + line for line in supp_lines if line.strip())
    else:
        lines.append("suppressions file: none")

    gate_all = args.cpp_gate == "all"
    # One cache per cpp-root: cppcheck's build-dir cache can otherwise replay
    # findings with the path from another checkout with identical file content.
    cache_key = hashlib.sha1(str(cpp_root).lower().encode("utf-8")).hexdigest()[:10]
    cache_dir = log_dir / ("cppcheck-cache-" + cache_key)
    cache_dir.mkdir(parents=True, exist_ok=True)
    lines.append("cache dir: %s" % cache_dir)
    try:
        if raw_log.exists():
            raw_log.unlink()
    except OSError:
        pass

    def snapshot_inputs() -> Dict[str, Optional[Tuple[int, int]]]:
        snap: Dict[str, Optional[Tuple[int, int]]] = {}
        for path in files:
            try:
                stat_result = path.stat()
            except OSError:
                snap[str(path)] = None
            else:
                snap[str(path)] = (stat_result.st_mtime_ns, stat_result.st_size)
        return snap

    inputs_before = snapshot_inputs()

    cmd = [
        cppcheck,
        "--enable=" + args.cpp_enable.strip(),
        "--std=c++17",
        "--language=c++",
        "--inline-suppr",
        "--suppress=missingIncludeSystem",
        "--suppress=missingInclude",
        "--library=qt",
        "--quiet",
        "--template={file}:{line}:{severity}:{id}:{message}",
        "--output-file=" + str(raw_log),
        "--cppcheck-build-dir=" + str(cache_dir),
        "-j",
        str(args.cpp_jobs),
    ]
    if supp_path is not None:
        cmd.append("--suppressions-list=" + str(supp_path))
    cmd += [str(path) for path in files]

    lines.append("command: %s" % " ".join(cmd))
    rc, out, err, elapsed, timed_out = run_capture(cmd, cwd=cpp_root, timeout=args.cpp_timeout)
    inputs_after = snapshot_inputs()
    changed_inputs = sorted(
        path for path, state in inputs_before.items() if inputs_after.get(path) != state
    )
    raw_text = ""
    if raw_log.exists():
        try:
            raw_text = raw_log.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            raw_text = ""
            lines.append("warning: cannot read cppcheck raw output: %s" % exc)

    raw_lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    findings: List[Finding] = []
    unparsed: List[str] = []
    for raw_line in raw_lines:
        match = FINDING_RE.match(raw_line)
        if match:
            findings.append(
                Finding(
                    file=match.group("file"),
                    line=int(match.group("line")),
                    severity=match.group("severity"),
                    finding_id=match.group("id"),
                    message=match.group("message"),
                )
            )
        else:
            unparsed.append(raw_line)

    findings.sort(key=lambda item: (item.severity not in CPP_GATE_SEVERITIES, item.file, item.line, item.finding_id))
    gate_findings = (
        list(findings)
        if gate_all
        else [item for item in findings if item.severity in CPP_GATE_SEVERITIES]
    )
    advisory_findings = [item for item in findings if item.severity not in CPP_GATE_SEVERITIES]
    gate_advisory_count = len([item for item in gate_findings if item.severity not in CPP_GATE_SEVERITIES])
    severity_counts: Dict[str, int] = {}
    for item in findings:
        severity_counts[item.severity] = severity_counts.get(item.severity, 0) + 1
    error_count = severity_counts.get("error", 0)
    warning_count = severity_counts.get("warning", 0)

    lines.append(
        "exit=%s elapsed=%.1fs timed_out=%s findings=%d gate_findings=%d advisories=%d"
        % (rc, elapsed, timed_out, len(findings), len(gate_findings), len(advisory_findings))
    )
    lines.append("gate: %s" % ("all severities (--cpp-strict)" if gate_all else "error + warning"))
    lines.append("severity counts: %s" % (", ".join("%s=%d" % (k, v) for k, v in sorted(severity_counts.items())) or "none"))
    if findings:
        lines.append("--- findings ---")
        for item in findings:
            tag = "GATE" if item in gate_findings else "advisory"
            display = rel_posix(Path(item.file), cpp_root) if Path(item.file).is_absolute() else item.file
            lines.append("[%s] %s:%d: %s:%s: %s" % (tag, display, item.line, item.severity, item.finding_id, item.message))
    if unparsed:
        lines.append("--- unparsed cppcheck output ---")
        lines.extend("  " + line for line in unparsed)
    if out.strip():
        lines.append("--- stdout ---\n" + out.rstrip())
    if err.strip():
        lines.append("--- stderr ---\n" + err.rstrip())

    if timed_out:
        message = "cppcheck timed out after %.0fs (%d file(s))" % (args.cpp_timeout, len(files))
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1, warning_count=0)

    if changed_inputs:
        display_names = ", ".join(rel_posix(Path(path), cpp_root) for path in changed_inputs)
        message = (
            "input file(s) changed while cppcheck was running (concurrent edit?): %s; "
            "rerun lint after edits settle" % display_names
        )
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult(
            "cpp",
            "C++ (cppcheck)",
            False,
            message,
            log_path,
            error_count=1,
            warning_count=warning_count,
            advisory_count=len(advisory_findings),
        )

    if rc != 0 or unparsed:
        message = "cppcheck did not complete cleanly (exit=%s, unparsed_lines=%d)" % (rc, len(unparsed))
        if unparsed:
            message += "; first: %s" % unparsed[0][:160]
        lines.append("FAIL: " + message)
        write_log(log_path, lines)
        return CheckResult("cpp", "C++ (cppcheck)", False, message, log_path, error_count=1, warning_count=0)

    passed = len(gate_findings) == 0
    advisory_ids: Dict[str, int] = {}
    for item in advisory_findings:
        advisory_ids[item.finding_id] = advisory_ids.get(item.finding_id, 0) + 1
    advisory_text = ""
    if advisory_findings:
        advisory_text = ", ".join(
            "%s=%d" % (key, value) for key, value in sorted(advisory_ids.items(), key=lambda kv: (-kv[1], kv[0]))
        )
    summary = (
        "%s; scope=%s; %d files; %d error, %d warning, %d advisory%s"
        % (
            cppcheck_version,
            scope_label,
            len(files),
            error_count,
            warning_count,
            len(advisory_findings),
            (" (" + advisory_text + ")") if advisory_text else "",
        )
    )
    if gate_all and gate_advisory_count:
        summary += " [strict gate: %d advisory finding(s) also fail]" % gate_advisory_count
    if passed:
        lines.append("PASS: " + summary)
        if advisory_findings:
            lines.append(
                "note: performance/portability advisories are not gated; use --cpp-strict to gate every severity."
            )
    else:
        lines.append("FAIL: " + summary)
        if gate_all:
            lines.append("gate failed with %d finding(s) (strict: all severities)." % len(gate_findings))
        else:
            lines.append("gate failed with %d finding(s) at error/warning severity." % len(gate_findings))
    write_log(log_path, lines)
    return CheckResult(
        "cpp",
        "C++ (cppcheck)",
        passed,
        summary,
        log_path,
        error_count=error_count + (0 if rc == 0 else 1),
        warning_count=warning_count,
        advisory_count=len(advisory_findings),
    )


# ---------------------------------------------------------------------------
# Doctor / tool inventory
# ---------------------------------------------------------------------------


def doctor(args, root: Path) -> int:
    print("CanMV IDE lint tool inventory")
    print("root: %s" % root)
    print("python: %s (%s)" % (sys.version.split()[0], sys.executable))

    try:
        import yaml  # type: ignore

        print("PyYAML: %s (importable)" % getattr(yaml, "__version__", "unknown"))
    except Exception as exc:
        print("PyYAML: MISSING (%s) - install: %s -m pip install pyyaml" % (exc, sys.executable))

    ruff_cmd, ruff_version, ruff_note = resolve_ruff(args.ruff)
    if ruff_cmd:
        print("ruff: %s (%s; %s)" % (strip_tool_prefix(ruff_version, "ruff"), " ".join(ruff_cmd), ruff_note))
    else:
        print("ruff: MISSING - install: %s -m pip install ruff" % sys.executable)

    cppcheck, cppcheck_version = find_cppcheck(args.cppcheck)
    if cppcheck:
        print("cppcheck: %s (%s)" % (cppcheck_version, cppcheck))
    else:
        print("cppcheck: MISSING - install: scoop install cppcheck (or choco/apt)")

    git = shutil.which("git")
    if git:
        _rc, out, _err, _elapsed, _timed_out = run_capture([git, "--version"], timeout=30)
        print("git: %s (%s)" % ((out or "").strip(), git))
    else:
        print("git: MISSING")

    for optional_name in ("clang-tidy", "clang-format", "flake8", "pyflakes", "scoop", "choco"):
        found = shutil.which(optional_name)
        if found:
            version = tool_version([found])
            print("%s: %s (%s)" % (optional_name, version or "found", found))
        else:
            print("%s: not found (optional)" % optional_name)

    cpp_root, source = resolve_cpp_root(root, args.cpp_root)
    if cpp_root is None:
        print("qt-creator checkout: NOT FOUND - %s" % source)
    else:
        head, _err = git_text(cpp_root, ["rev-parse", "HEAD"])
        print("qt-creator checkout: %s (%s; HEAD=%s)" % (cpp_root, source, head or "unknown"))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Unified lint for CanMV IDE K230 (Python ruff, YAML/JSON workflows, C++ cppcheck).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python scripts/lint.py\n"
            "  python scripts/lint.py --only python,yaml\n"
            "  python scripts/lint.py --cpp-scope changed --cpp-strict\n"
            "  python scripts/lint.py --cpp-files openmvpluginserialport.cpp\n"
            "  python scripts/lint.py --cpp-root C:\\Users\\me\\AppData\\Local\\Temp\\canmv_qt_creator_ro\n"
            "  python scripts/lint.py --doctor\n"
        ),
    )
    parser.add_argument("--root", default=None, help="repository root (default: parent of scripts/)")
    parser.add_argument("--log-dir", default=None, help="log directory (default: <root>/build/lint)")
    parser.add_argument(
        "--only",
        default="python,yaml,cpp",
        help="comma list of checks to run: python,yaml,cpp (default: all)",
    )
    parser.add_argument("--doctor", "--list-tools", dest="doctor", action="store_true", help="print tool inventory and exit")
    parser.add_argument("--verbose", action="store_true", help="print full summary/log paths")

    py = parser.add_argument_group("Python")
    py.add_argument("--py-files", nargs="*", default=None, help="explicit Python files (default: auto-discover *.py)")
    py.add_argument("--py-select", default=DEFAULT_PY_SELECT, help="ruff rule selection (default: %s)" % DEFAULT_PY_SELECT)
    py.add_argument("--py-ignore", default=None, help="optional ruff --ignore list")
    py.add_argument("--ruff", default=None, help="explicit ruff executable")
    py.add_argument("--python-timeout", type=float, default=DEFAULT_PYTHON_TIMEOUT_SECONDS, help="ruff timeout in seconds")
    py.add_argument(
        "--allow-fallback",
        action="store_true",
        help="allow degraded Python check (py_compile/flake8) when ruff is missing",
    )

    yamlg = parser.add_argument_group("YAML/JSON")
    yamlg.add_argument(
        "--yaml-files",
        nargs="*",
        default=None,
        help="explicit YAML/JSON files (default: .github/workflows/*.yml|*.yaml|*.json)",
    )

    cpp = parser.add_argument_group("C++")
    cpp.add_argument("--cpp-files", nargs="*", default=None, help="explicit C/C++ files (paths relative to repo root or openmv plugin)")
    cpp.add_argument(
        "--cpp-scope",
        choices=["auto", "changed", "core"],
        default="auto",
        help="auto=changed vs baseline else core; changed=only changed; core=core OpenMV files (default: auto)",
    )
    cpp.add_argument("--cpp-root", default=None, help="qt-creator checkout root (default: <root>/qt-creator else RO fallback)")
    cpp.add_argument("--cpp-base", default=BASELINE_COMMIT, help="baseline commit for changed-file detection")
    cpp.add_argument("--cppcheck", default=None, help="explicit cppcheck executable")
    cpp.add_argument("--cpp-enable", default=DEFAULT_CPP_ENABLE, help="cppcheck --enable list (default: %s)" % DEFAULT_CPP_ENABLE)
    cpp.add_argument(
        "--cpp-suppressions",
        default=str(scripts_dir() / "cppcheck-suppressions.txt"),
        help="reviewed suppressions list (default: scripts/cppcheck-suppressions.txt; 'none' to disable)",
    )
    cpp.add_argument("--cpp-jobs", type=int, default=DEFAULT_CPP_JOBS, help="cppcheck -j (default: %d)" % DEFAULT_CPP_JOBS)
    cpp.add_argument("--cpp-timeout", type=float, default=DEFAULT_CPP_TIMEOUT_SECONDS, help="cppcheck timeout in seconds")
    cpp.add_argument(
        "--cpp-gate",
        choices=["error-warning", "all"],
        default="error-warning",
        help="which cppcheck severities fail the gate (default: error-warning)",
    )
    cpp.add_argument("--cpp-strict", action="store_true", help="alias for --cpp-gate all")
    return parser.parse_args(argv)


def format_section(result: CheckResult, root: Path) -> str:
    status = "PASS" if result.passed else "FAIL"
    line = "[%s] %s: %s" % (status, result.title, result.summary)
    if result.log_path is not None:
        line += "\n       log: %s" % rel_posix(result.log_path, root)
    for note in result.notes:
        line += "\n       note: %s" % note
    return line


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve() if args.root else project_root()
    if args.doctor:
        return doctor(args, root)
    if args.cpp_strict:
        args.cpp_gate = "all"
    if not root.is_dir():
        print("ERROR: repository root is not a directory: %s" % root, file=sys.stderr)
        return 2
    only = split_csv(args.only)
    valid_checks = {"python", "yaml", "cpp"}
    unknown = [item for item in only if item not in valid_checks]
    if not only or unknown:
        print("ERROR: --only must be a comma list drawn from python,yaml,cpp (got %r)" % args.only, file=sys.stderr)
        return 2
    if args.cpp_jobs < 1:
        print("ERROR: --cpp-jobs must be >= 1", file=sys.stderr)
        return 2

    log_dir = Path(args.log_dir).resolve() if args.log_dir else root / "build" / "lint"
    log_dir.mkdir(parents=True, exist_ok=True)
    started = datetime.now().astimezone()
    results: List[CheckResult] = []
    if "python" in only:
        results.append(check_python(args, root, log_dir))
    if "yaml" in only:
        results.append(check_yaml(args, root, log_dir))
    if "cpp" in only:
        results.append(check_cpp(args, root, log_dir))

    error_total = sum(item.error_count for item in results)
    warning_total = sum(item.warning_count for item in results)
    advisory_total = sum(item.advisory_count for item in results)
    failed = [item for item in results if not item.passed]

    summary_lines: List[str] = []
    summary_lines.append("CanMV IDE lint summary")
    summary_lines.append("time: %s" % started.isoformat(timespec="seconds"))
    summary_lines.append("root: %s" % root)
    summary_lines.append("checks: %s" % ",".join(only))
    summary_lines.append("python: %s" % sys.version.split()[0])
    summary_lines.append("")
    for item in results:
        summary_lines.append(format_section(item, root))
    summary_lines.append("")
    for skipped in [name for name in ("python", "yaml", "cpp") if name not in only]:
        summary_lines.append("[SKIP] %s: not selected by --only" % skipped)
    result_word = "PASS" if not failed else "FAIL"
    summary_lines.append(
        "RESULT: %s (error=%d, warning=%d, advisory=%d)"
        % (result_word, error_total, warning_total, advisory_total)
    )
    if failed:
        summary_lines.append("failed checks: %s" % ", ".join(item.title for item in failed))
    summary_lines.append("logs: %s" % log_dir)
    summary_lines.append(
        "notes: Python rule set = %s; C++ gate = %s; advisory = performance/portability (not gated unless --cpp-strict)."
        % (args.py_select, "all severities" if args.cpp_gate == "all" else "error+warning")
    )

    summary_text = "\n".join(summary_lines)
    summary_path = log_dir / "lint-summary.log"
    write_log(summary_path, summary_lines)
    print(summary_text)
    print("(full log written to %s)" % summary_path)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
