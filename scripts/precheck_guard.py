#!/usr/bin/env python3
"""Make a crashing Orca precheck visible.

Orca treats every non-zero precheck exit as "nothing to do" and skips the run without a trace, so a
precheck that crashes looks exactly like a quiet one. This wrapper runs the real precheck unchanged
and passes its output and exit code through. When the run died instead of deciding (an unhandled
Python exception, a signal, a command that cannot start, or the time limit), it also records
``<fault-dir>/precheck-fault-<name>.json`` (signature, first seen, last seen, count) and raises one
macOS notification per new signature. A run that decides normally removes the record. The dead-man
precheck reports a record that persists.

Usage: precheck_guard.py <name> [options] -- <command> [args...]

Use --require-admission and --admission-cmd CMD, or set ORCA_REQUIRE_PRECALL_ADMISSION=1
and ORCA_PRECALL_ADMISSION_CMD.
The admission shell command shares the timeout and only its exit status authorizes dispatch.
Keep --limit below the automation's own precheck timeout, or Orca stops this wrapper first.
Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LIMIT = 55.0
USAGE_LINE = "Usage: precheck_guard.py <name> [options] -- <command> [args...]"


def resolve_fault_dir() -> Path:
    """Resolve the fault state directory from environment or XDG state default."""
    env_dir = (
        os.environ.get("DEADMAN_FAULT_DIR")
        or os.environ.get("ORCA_PRECHECK_FAULT_DIR")
        or os.environ.get("PRECHECK_GUARD_DIR")
        or ""
    ).strip()
    if env_dir:
        return Path(env_dir).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "mac-sota" / "precheck-faults"


def _usage() -> int:
    print(USAGE_LINE, file=sys.stderr)
    return 2


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017


def _write_private(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def _record_fault(name: str, signature: str, fault_dir: Path | None = None) -> None:
    target_dir = fault_dir if fault_dir is not None else resolve_fault_dir()
    path = target_dir / f"precheck-fault-{name}.json"
    prev: dict[str, object] = {}
    try:
        with path.open(encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            prev = loaded
    except (OSError, json.JSONDecodeError, ValueError):
        prev = {}
    same = prev.get("signature") == signature
    now = _now()
    prev_count = prev.get("count")
    count = prev_count if isinstance(prev_count, int) and not isinstance(prev_count, bool) else 0
    record: dict[str, object] = {
        "name": name,
        "signature": signature,
        "first_seen_utc": str(prev.get("first_seen_utc") or now) if same else now,
        "last_seen_utc": now,
        "count": count + 1 if same else 1,
    }
    try:
        _write_private(path, record)
    except OSError as exc:
        print(f"precheck_guard: could not write {path}: {exc}", file=sys.stderr)
    print(json.dumps({"precheck_fault": record}), file=sys.stderr)
    if (
        not same
        and sys.platform == "darwin"
        and not os.environ.get("PRECHECK_GUARD_NO_NOTIFY")
        and Path("/usr/bin/osascript").is_file()
    ):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [
                    "/usr/bin/osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    "display notification (item 2 of argv) with title (item 1 of argv)",
                    "-e",
                    "end run",
                    "--",
                    f"Orca precheck is crashing: {name}",
                    signature[:180],
                ],
                check=False,
                capture_output=True,
                timeout=10,
            )


def _clear_fault(name: str, fault_dir: Path | None = None) -> None:
    target_dir = fault_dir if fault_dir is not None else resolve_fault_dir()
    path = target_dir / f"precheck-fault-{name}.json"
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        print(f"precheck_guard: could not clear the fault record: {exc}", file=sys.stderr)


def main(argv: list[str]) -> int:
    if "--" not in argv:
        return _usage()
    split = argv.index("--")
    head, cmd = argv[:split], argv[split + 1 :]
    if not head or not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", head[0]):
        return _usage()
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--limit", type=float, default=DEFAULT_LIMIT)
    parser.add_argument("--require-admission", action="store_true")
    parser.add_argument("--admission-cmd", default=os.environ.get("ORCA_PRECALL_ADMISSION_CMD"))
    try:
        options = parser.parse_args(head[1:])
    except SystemExit:
        return _usage()
    name, limit = head[0], options.limit
    if not math.isfinite(limit) or limit <= 0:
        return _usage()
    fault_dir = resolve_fault_dir()
    if not cmd or not cmd[0].strip():
        _record_fault(name, "missing precheck command", fault_dir)
        return 1
    deadline = time.monotonic() + limit
    try:
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        for stream, text in ((sys.stdout, exc.stdout), (sys.stderr, exc.stderr)):
            if text:
                stream.write(text if isinstance(text, str) else text.decode("utf-8", "replace"))
        _record_fault(name, f"no result within {limit:g} s (stopped)", fault_dir=fault_dir)
        return 1
    except OSError as exc:
        _record_fault(name, f"cannot start: {type(exc).__name__}: {exc}"[:300], fault_dir=fault_dir)
        return 1

    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    rc = done.returncode
    signature = ""
    if rc < 0:
        signature = f"stopped by signal {-rc}"
    elif rc in (126, 127):
        signature = f"command not runnable (exit {rc})"
    elif rc != 0:
        last = [line.strip() for line in done.stderr.splitlines() if line.strip()]
        tail = last[-1] if last else ""
        config_errors = [line for line in last if line.startswith("ERROR:")]
        # An unhandled exception prints a traceback; a syntax error prints only the error line.
        if "Traceback (most recent call last):" in done.stderr or tail.startswith(
            ("SyntaxError:", "IndentationError:", "TabError:")
        ):
            signature = (tail or "unhandled exception")[:300]
        elif rc == 2 and config_errors:
            # Fail-closed misconfiguration (exit 2 + "ERROR:") must not silently vanish.
            signature = f"misconfigured (exit 2): {config_errors[0]}"[:300]
        elif rc != 1:
            signature = f"unrecognized precheck result (exit {rc})"
    elif options.require_admission or os.environ.get("ORCA_REQUIRE_PRECALL_ADMISSION") == "1":
        admission = (options.admission_cmd or "").strip()
        if not admission:
            signature = "missing pre-call admission command"
        else:
            try:
                result = subprocess.run(
                    ["/bin/sh", "-c", admission],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=max(0, deadline - time.monotonic()),
                    check=False,
                )
                if result.returncode != 0:
                    signature = f"pre-call admission refused (exit {result.returncode})"
            except (OSError, subprocess.TimeoutExpired) as exc:
                signature = f"pre-call admission failed ({type(exc).__name__})"
    if signature:
        _record_fault(name, signature, fault_dir=fault_dir)
        return 1
    _clear_fault(name, fault_dir=fault_dir)
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
