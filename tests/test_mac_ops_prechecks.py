"""Hermetic cross-platform tests for List B operational prechecks & preflight scripts."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts import precheck_guard

REPO_ROOT = Path(__file__).resolve().parent.parent
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"


def _make_stub_script(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_precheck_guard_records_crash_and_clears_on_normal_decision(
    tmp_path: Path, monkeypatch
) -> None:
    fault_dir = tmp_path / "faults"
    monkeypatch.setenv("ORCA_PRECHECK_FAULT_DIR", str(fault_dir))
    monkeypatch.setenv("PRECHECK_GUARD_NO_NOTIFY", "1")

    # 1. Invalid usage returns exit 2
    assert precheck_guard.main(["no-separator"]) == 2
    assert precheck_guard.main(["bad/name", "--", "true"]) == 2

    # 2. Unhandled Python exception records fault file at 0o600
    rc_crash = precheck_guard.main(
        ["sample-job", "--", sys.executable, "-c", "raise RuntimeError('boom')"]
    )
    assert rc_crash == 1
    fault_file = fault_dir / "precheck-fault-sample-job.json"
    assert fault_file.is_file()
    assert stat.S_IMODE(fault_file.stat().st_mode) == 0o600
    rec = json.loads(fault_file.read_text(encoding="utf-8"))
    assert rec["name"] == "sample-job"
    assert rec["count"] == 1
    assert "RuntimeError: boom" in rec["signature"]

    # 3. Repeated identical crash increments count
    assert (
        precheck_guard.main(
            ["sample-job", "--", sys.executable, "-c", "raise RuntimeError('boom')"]
        )
        == 1
    )
    rec2 = json.loads(fault_file.read_text(encoding="utf-8"))
    assert rec2["count"] == 2

    # 4. Normal exit 1 ("nothing to do") clears fault record and passes rc through
    rc_idle = precheck_guard.main(["sample-job", "--", sys.executable, "-c", "raise SystemExit(1)"])
    assert rc_idle == 1
    assert not fault_file.exists()

    # 5. Timeout records fault and returns 1
    rc_timeout = precheck_guard.main(
        ["slow-job", "--limit", "0.2", "--", sys.executable, "-c", "import time; time.sleep(5)"]
    )
    assert rc_timeout == 1
    assert (fault_dir / "precheck-fault-slow-job.json").is_file()


def test_deadman_precheck_fail_closed_env_and_state_transitions(tmp_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "deadman_precheck.sh"

    # 1. Unset DEADMAN_HOST / DEADMAN_SSH_USER fail closed with exit 2
    env_empty = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)}
    p_no_host = subprocess.run(
        [BASH_BIN, str(script)], env=env_empty, capture_output=True, text=True, check=False
    )
    assert p_no_host.returncode == 2
    assert "DEADMAN_HOST" in p_no_host.stderr

    # 2. Healthy probes -> exit 1 (0-token idle)
    ssh_ok = _make_stub_script(tmp_path / "ssh_ok.sh", "exit 0")
    curl_ok = _make_stub_script(tmp_path / "curl_ok.sh", "printf '200'")
    state_dir = tmp_path / "deadman_state"
    env_ok = {
        **env_empty,
        "DEADMAN_HOST": "192.0.2.10",
        "DEADMAN_SSH_USER": "ops",
        "DEADMAN_STATE_DIR": str(state_dir),
        "DEADMAN_FAULT_DIR": str(state_dir),
        "DEADMAN_RETRY_SLEEP_SECS": "0",
        "DEADMAN_NO_NOTIFY": "1",
        "DEADMAN_SSH_BIN": str(ssh_ok),
        "DEADMAN_CURL_BIN": str(curl_ok),
        "DEADMAN_PYTHON_BIN": sys.executable,
    }
    p_healthy = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_healthy.returncode == 1

    # 3. Persistent crashing fault triggers FAILING (0), repeat skips (1), recovery reports (0)
    now = datetime.now(UTC)
    fault_path = state_dir / "precheck-fault-demo.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    fault_path.write_text(
        json.dumps(
            {
                "name": "demo",
                "signature": "RuntimeError: boom",
                "first_seen_utc": (now - timedelta(minutes=10)).isoformat(timespec="seconds"),
                "last_seen_utc": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
                "count": 3,
            }
        ),
        encoding="utf-8",
    )
    p_fail = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_fail.returncode == 0
    assert "FAILING: precheck:demo" in p_fail.stdout

    p_dedup = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_dedup.returncode == 1

    fault_path.unlink()
    p_rec = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_rec.returncode == 0
    assert "RECOVERED" in p_rec.stdout


def test_followups_precheck_externalized_schedule_and_reboot_detection(tmp_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "followups_precheck.sh"
    base_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)}

    # 1. Scheduled date match exits 0 without touching SSH
    today_utc = datetime.now(UTC).strftime("%Y-%m-%d")
    p_sched = subprocess.run(
        [BASH_BIN, str(script)],
        env={**base_env, "FOLLOWUPS_SCHEDULE_DATES": f"2020-01-01,{today_utc}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_sched.returncode == 0

    # 2. Missing ack / SSH target fails closed (exit 2)
    state_dir = tmp_path / "followups_state"
    p_unconf = subprocess.run(
        [BASH_BIN, str(script)],
        env={**base_env, "FOLLOWUPS_STATE_DIR": str(state_dir)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_unconf.returncode == 2

    # 3. Same remote boot timestamp -> exit 1; changed remote boot timestamp -> exit 0
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "remote-boot-acknowledged").write_text("2026-12-08 05:09:05\n", encoding="utf-8")
    ssh_same = _make_stub_script(tmp_path / "ssh_same.sh", "printf '2026-12-08 05:09:05\\n'")
    ssh_new = _make_stub_script(tmp_path / "ssh_new.sh", "printf '2026-12-09 10:00:00\\n'")
    common_env = {
        **base_env,
        "FOLLOWUPS_STATE_DIR": str(state_dir),
        "FOLLOWUPS_SSH_TARGET": "ops@192.0.2.10",
    }
    assert (
        subprocess.run(
            [BASH_BIN, str(script)],
            env={**common_env, "FOLLOWUPS_SSH_BIN": str(ssh_same)},
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 1
    )
    assert (
        subprocess.run(
            [BASH_BIN, str(script)],
            env={**common_env, "FOLLOWUPS_SSH_BIN": str(ssh_new)},
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )


def test_upgrade_preflight_mac_only_json_and_blackout_policy(tmp_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "sota_ecosystem_upgrade_preflight.sh"
    lsof_clean = tmp_path / "lsof_clean.txt"
    lsof_clean.write_text(
        "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        "marimo 101 ops 11u IPv4 0x1 0t0 TCP 127.0.0.1:2718 (LISTEN)\n",
        encoding="utf-8",
    )
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(
        json.dumps({"maintenance_windows_utc": ["daily:1400-1500"]}), encoding="utf-8"
    )

    env_clean = {
        **os.environ,
        "PREFLIGHT_LSOF_FIXTURE": str(lsof_clean),
        "PREFLIGHT_PYTHON_BIN": sys.executable,
        "PREFLIGHT_ORCA_BIN": "/nonexistent-orca",
        "PREFLIGHT_DOW_UTC": "3",
        "PREFLIGHT_HHMM_UTC": "1430",
    }
    proc = subprocess.run(
        [BASH_BIN, str(script), "--mac-only", "--json", "--policy-file", str(policy_path)],
        env=env_clean,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["schema_version"] == "mac.upgrade-preflight.v1"
    assert doc["mac_broker_ports_zero"]["status"] == "PASS"
    assert doc["window"]["status"] == "HOLD"
    assert doc["relaunch_gate"] == "HOLD"
    assert "MAINTENANCE_WINDOW_DAILY_1400_1500" in doc["hold_reasons"]

    # Forbidden broker port in lsof fixture triggers hard failure (exit 1)
    lsof_bad = tmp_path / "lsof_bad.txt"
    lsof_bad.write_text(
        "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        "java 101 ops 11u IPv4 0x1 0t0 TCP 127.0.0.1:4002 (LISTEN)\n",
        encoding="utf-8",
    )
    proc_bad = subprocess.run(
        [BASH_BIN, str(script), "--mac-only", "--json"],
        env={**env_clean, "PREFLIGHT_LSOF_FIXTURE": str(lsof_bad)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bad.returncode == 1
    doc_bad = json.loads(proc_bad.stdout)
    assert doc_bad["relaunch_gate"] == "NO_GO_HARD_INVARIANT_FAILURE"
    assert "MAC_BROKER_PORTS_NONZERO_LSOF" in doc_bad["hard_failures"]
