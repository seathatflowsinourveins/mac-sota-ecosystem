"""Black-box subprocess tests for scripts/precheck_guard.py."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

GUARD_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "precheck_guard.py"
REQUIRED_FAULT_KEYS = {
    "name",
    "signature",
    "first_seen_utc",
    "last_seen_utc",
    "count",
}


def _run_guard(guard_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run precheck_guard.py in an isolated subprocess pointing at guard_dir."""
    env = os.environ.copy()
    env.pop("ORCA_PRECHECK_FAULT_DIR", None)
    env["PRECHECK_GUARD_DIR"] = str(guard_dir)
    env["PRECHECK_GUARD_NO_NOTIFY"] = "1"
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _fault_file(guard_dir: Path, name: str) -> Path:
    return guard_dir / f"precheck-fault-{name}.json"


def _read_fault(path: Path) -> dict[str, Any]:
    assert path.exists(), f"expected fault record at {path}"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert REQUIRED_FAULT_KEYS.issubset(data.keys())
    return data


def _seed_fault(guard_dir: Path, name: str, signature: str = "seeded") -> Path:
    path = _fault_file(guard_dir, name)
    path.write_text(
        json.dumps(
            {
                "name": name,
                "signature": signature,
                "first_seen_utc": "2026-01-01T00:00:00+00:00",
                "last_seen_utc": "2026-01-01T00:00:00+00:00",
                "count": 3,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    "bad_args",
    [
        [],
        ["mycheck", sys.executable, "-c", "pass"],  # missing --
        ["--", sys.executable, "-c", "pass"],  # missing name
        ["mycheck", "--"],  # missing command
        ["../escape", "--", sys.executable, "-c", "pass"],  # invalid regex
        ["bad/slash", "--", sys.executable, "-c", "pass"],
        ["has space", "--", sys.executable, "-c", "pass"],
        ["bad!char", "--", sys.executable, "-c", "pass"],
        ["a" * 61, "--", sys.executable, "-c", "pass"],  # > 60 chars
        ["mycheck", "--limit", "not-a-float", "--", sys.executable, "-c", "pass"],
        ["mycheck", "--limit", "--", sys.executable, "-c", "pass"],
        ["mycheck", "--unknown", "5", "--", sys.executable, "-c", "pass"],
    ],
)
def test_cli_validation_failures_exit_2_without_fault(tmp_path: Path, bad_args: list[str]) -> None:
    res = _run_guard(tmp_path, bad_args)
    assert res.returncode == 2
    assert "Usage: precheck_guard.py" in res.stderr
    assert list(tmp_path.glob("precheck-fault-*.json")) == []


def test_passing_command_clears_preexisting_fault_and_exits_0(
    tmp_path: Path,
) -> None:
    name = "alpha_check-1.0"
    seeded = _seed_fault(tmp_path, name)
    other = _seed_fault(tmp_path, "unrelated", signature="keep-me")

    res = _run_guard(
        tmp_path,
        [
            name,
            "--",
            sys.executable,
            "-c",
            "import sys; print('ok-out'); print('ok-err', file=sys.stderr)",
        ],
    )

    assert res.returncode == 0
    assert res.stdout == "ok-out\n"
    assert res.stderr == "ok-err\n"
    assert not seeded.exists()
    assert other.exists()


@pytest.mark.parametrize("exit_code", [1, 2, 42])
def test_non_crashing_nonzero_clears_fault_and_passes_rc_through(
    tmp_path: Path, exit_code: int
) -> None:
    name = f"quiet_rc_{exit_code}"
    seeded = _seed_fault(tmp_path, name)

    res = _run_guard(
        tmp_path,
        [
            name,
            "--",
            sys.executable,
            "-c",
            (
                "import sys; "
                "print('nothing to do'); "
                "print('quiet skip', file=sys.stderr); "
                f"sys.exit({exit_code})"
            ),
        ],
    )

    assert res.returncode == exit_code
    assert res.stdout == "nothing to do\n"
    assert res.stderr == "quiet skip\n"
    assert not seeded.exists()
    assert _fault_file(tmp_path, name).exists() is False


def test_python_traceback_records_0600_fault_and_exits_1(tmp_path: Path) -> None:
    name = "tb_crash"
    res = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", "raise RuntimeError('boom')"],
    )

    assert res.returncode == 1
    assert "Traceback (most recent call last):" in res.stderr
    assert '"precheck_fault"' in res.stderr

    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert record["signature"] == "RuntimeError: boom"
    assert record["count"] == 1
    assert record["first_seen_utc"]
    assert record["last_seen_utc"]


@pytest.mark.parametrize(
    ("source", "expected_prefix"),
    [
        ("def broken(:\n    pass\n", "SyntaxError:"),
        ("def broken():\nx = 1\n", "IndentationError:"),
        ("def broken():\n    x = 1\n\tx = 2\n", "TabError:"),
    ],
)
def test_compile_errors_record_0600_fault_and_exit_1(
    tmp_path: Path, source: str, expected_prefix: str
) -> None:
    script = tmp_path / "bad_syntax.py"
    script.write_text(source, encoding="utf-8")
    name = "compile_crash"

    res = _run_guard(tmp_path, [name, "--", sys.executable, str(script)])

    assert res.returncode == 1
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert str(record["signature"]).startswith(expected_prefix)
    assert record["count"] == 1


def test_missing_command_oserror_records_fault(tmp_path: Path) -> None:
    name = "missing_bin"
    missing = tmp_path / "nonexistent_precheck_bin"

    res = _run_guard(tmp_path, [name, "--", str(missing)])

    assert res.returncode == 1
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert str(record["signature"]).startswith("cannot start: FileNotFoundError:")
    assert record["count"] == 1


def test_non_executable_command_oserror_records_fault(tmp_path: Path) -> None:
    name = "non_exec"
    target = tmp_path / "not_executable.sh"
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o644)

    res = _run_guard(tmp_path, [name, "--", str(target)])

    assert res.returncode == 1
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert str(record["signature"]).startswith("cannot start: PermissionError:")
    assert record["count"] == 1


@pytest.mark.parametrize("bad_rc", [126, 127])
def test_exit_126_127_records_not_runnable_fault(tmp_path: Path, bad_rc: int) -> None:
    name = f"rc_{bad_rc}"
    res = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", f"import sys; sys.exit({bad_rc})"],
    )

    assert res.returncode == 1
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert record["signature"] == f"command not runnable (exit {bad_rc})"
    assert record["count"] == 1


def test_signal_termination_records_fault(tmp_path: Path) -> None:
    name = "sig_kill"
    res = _run_guard(
        tmp_path,
        [
            name,
            "--",
            sys.executable,
            "-c",
            f"import os; os.kill(os.getpid(), {int(signal.SIGKILL)})",
        ],
    )

    assert res.returncode == 1
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert record["signature"] == f"stopped by signal {int(signal.SIGKILL)}"
    assert record["count"] == 1


def test_limit_timeout_records_fault_and_exits_1(tmp_path: Path) -> None:
    name = "slow_check"
    res = _run_guard(
        tmp_path,
        [
            name,
            "--limit",
            "0.2",
            "--",
            sys.executable,
            "-c",
            (
                "import sys, time; sys.stdout.write('before-timeout\\n'); "
                "sys.stdout.flush(); time.sleep(5)"
            ),
        ],
    )

    assert res.returncode == 1
    assert "before-timeout" in res.stdout
    record = _read_fault(_fault_file(tmp_path, name))
    assert record["name"] == name
    assert record["signature"] == "no result within 0.2 s (stopped)"
    assert record["count"] == 1


def test_fault_count_increments_on_repeat_and_resets_on_new_signature(
    tmp_path: Path,
) -> None:
    name = "repeat_fault"
    fault_path = _fault_file(tmp_path, name)

    res1 = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", "raise RuntimeError('same-sig')"],
    )
    assert res1.returncode == 1
    rec1 = _read_fault(fault_path)
    assert rec1["signature"] == "RuntimeError: same-sig"
    assert rec1["count"] == 1

    res2 = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", "raise RuntimeError('same-sig')"],
    )
    assert res2.returncode == 1
    rec2 = _read_fault(fault_path)
    assert rec2["signature"] == "RuntimeError: same-sig"
    assert rec2["count"] == 2
    assert rec2["first_seen_utc"] == rec1["first_seen_utc"]
    assert rec2["last_seen_utc"] >= rec1["last_seen_utc"]

    res3 = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", "raise ValueError('new-sig')"],
    )
    assert res3.returncode == 1
    rec3 = _read_fault(fault_path)
    assert rec3["signature"] == "ValueError: new-sig"
    assert rec3["count"] == 1

    # Corrupt existing fault file and ensure guard recovers cleanly
    fault_path.write_text("{corrupt-json", encoding="utf-8")
    res4 = _run_guard(
        tmp_path,
        [name, "--", sys.executable, "-c", "raise KeyError('recovered')"],
    )
    assert res4.returncode == 1
    rec4 = _read_fault(fault_path)
    assert rec4["signature"] == "KeyError: 'recovered'"
    assert rec4["count"] == 1

    # Normal exit clears the fault
    res5 = _run_guard(tmp_path, [name, "--", sys.executable, "-c", "pass"])
    assert res5.returncode == 0
    assert not fault_path.exists()
