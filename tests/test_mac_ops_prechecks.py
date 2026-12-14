"""Hermetic cross-platform tests for List B operational prechecks & preflight scripts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from scripts import mac_account_rotation_precheck, precheck_guard, sota_ecosystem_lead_manifest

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

    # 3. Detection and recovery remain visible with notifications disabled and no dispatch.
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
    assert p_fail.returncode == 1
    assert "FAILING: precheck:demo" in p_fail.stdout

    p_dedup = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_dedup.returncode == 1
    assert "FAILING: precheck:demo" in p_dedup.stdout

    fault_path.unlink()
    p_rec = subprocess.run(
        [BASH_BIN, str(script)], env=env_ok, capture_output=True, text=True, check=False
    )
    assert p_rec.returncode == 1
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
        "PREFLIGHT_TEST_MODE": "1",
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


# --- R2 failure-path coverage (P1-1..P1-3, P2-1..P2-4) ---

PREFLIGHT = REPO_ROOT / "scripts" / "sota_ecosystem_upgrade_preflight.sh"
DEADMAN = REPO_ROOT / "scripts" / "deadman_precheck.sh"
FOLLOWUPS = REPO_ROOT / "scripts" / "followups_precheck.sh"
LSOF_CLEAN = (
    "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
    "marimo 101 ops 11u IPv4 0x1 0t0 TCP 127.0.0.1:2718 (LISTEN)\n"
)
ORCA_STUB = r"""
ready='{"ok":true,"result":{"runtime":{"state":"ready","appVersion":"1.0.0"}}}'
case "$*" in
  "--version") printf 'orca 1.0.0-test\n' ;;
  "status --json"|status\ --environment*) printf '%s\n' "${ready}" ;;
  "agent list --json"|agent\ list\ --environment*) printf '{"ok":true,"result":{"agents":[]}}\n' ;;
  "orchestration worker-list --json")
    if [[ -n "${STUB_WORKERS_FAIL:-}" ]]; then printf 'boom\n' >&2; exit 1; fi
    printf '{"ok":true,"result":{"workers":[]}}\n' ;;
  bot\ list\ --environment*)
    if [[ -n "${STUB_BOTS_FAIL:-}" ]]; then printf 'boom\n' >&2; exit 1; fi
    printf '{"ok":true,"result":{"bots":[]}}\n' ;;
  *) exit 1 ;;
esac
"""
# Emulates OpenSSH argv handling: options, a mandatory "--", the destination, then the
# remaining args joined with spaces and run by the remote shell (`sh -c "$*"`).
SSH_STUB = r"""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --) shift; break ;;
    -o|-p) shift 2 ;;
    *) printf 'missing -- before destination: %s\n' "$1" >&2; exit 255 ;;
  esac
done
printf '%s\n' "$1" >> "${SSH_STUB_LOG}"
shift
case "$*" in
  "python3 - "*) exec sh -c "$*" ;;
  *) printf 'BIND_16768=127.0.0.1:16768\n' ;;
esac
"""


def _deadman_env(tmp_path: Path, curl_body: str) -> dict[str, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    ssh_ok = _make_stub_script(tmp_path / "ssh_ok.sh", "exit 0")
    curl = _make_stub_script(tmp_path / "curl_stub.sh", curl_body)
    state_dir = tmp_path / "deadman_state"
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "DEADMAN_HOST": "192.0.2.10",
        "DEADMAN_SSH_USER": "ops",
        "DEADMAN_STATE_DIR": str(state_dir),
        "DEADMAN_FAULT_DIR": str(state_dir),
        "DEADMAN_RETRY_SLEEP_SECS": "0",
        "DEADMAN_NO_NOTIFY": "1",
        "DEADMAN_SSH_BIN": str(ssh_ok),
        "DEADMAN_CURL_BIN": str(curl),
        "DEADMAN_PYTHON_BIN": sys.executable,
    }


def _run(argv: list[str], env: dict[str, str], cwd: Path | None = None):
    return subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, check=False)


def test_deadman_marks_down_and_5xx_http_planes_failing(tmp_path: Path) -> None:
    # (a) curl connection failure prints 000 and exits 7 -> both HTTP planes failing
    p_down = _run([BASH_BIN, str(DEADMAN)], _deadman_env(tmp_path, "printf '000'; exit 7"))
    assert p_down.returncode == 1, p_down.stderr
    assert "FAILING: remote-orca viewer-orca" in p_down.stdout

    # (b) a live but erroring 503 plane is unhealthy too
    p_503 = _run([BASH_BIN, str(DEADMAN)], _deadman_env(tmp_path / "x", "printf '503'"))
    assert p_503.returncode == 1, p_503.stderr
    assert "FAILING: remote-orca viewer-orca" in p_503.stdout

    # 401 (auth-gated but live) is healthy
    p_401 = _run([BASH_BIN, str(DEADMAN)], _deadman_env(tmp_path / "y", "printf '401'"))
    assert p_401.returncode == 1, p_401.stdout


def test_ssh_option_injection_targets_rejected_everywhere(tmp_path: Path) -> None:
    evil = "-oProxyCommand=touch pwned"
    env = _deadman_env(tmp_path, "printf '200'")
    p_dead = _run([BASH_BIN, str(DEADMAN)], {**env, "DEADMAN_HOST": evil}, cwd=tmp_path)
    assert p_dead.returncode == 2 and "DEADMAN_HOST" in p_dead.stderr
    p_user = _run([BASH_BIN, str(DEADMAN)], {**env, "DEADMAN_SSH_USER": "-oX"}, cwd=tmp_path)
    assert p_user.returncode == 2
    p_port = _run([BASH_BIN, str(DEADMAN)], {**env, "DEADMAN_SSH_PORT": "70000"}, cwd=tmp_path)
    assert p_port.returncode == 2

    state_dir = tmp_path / "fu"
    state_dir.mkdir()
    (state_dir / "remote-boot-acknowledged").write_text("2026-12-08 05:09:05\n", encoding="utf-8")
    ssh_log = tmp_path / "ssh.log"
    ssh_stub = _make_stub_script(tmp_path / "ssh_fu.sh", f"echo called >> '{ssh_log}'")
    fu_env = {**env, "FOLLOWUPS_STATE_DIR": str(state_dir), "FOLLOWUPS_SSH_BIN": str(ssh_stub)}
    for target, port in ((evil, "2222"), ("ops@-oX", "2222"), ("ops@192.0.2.10", "0")):
        p_fu = _run(
            [BASH_BIN, str(FOLLOWUPS)],
            {**fu_env, "FOLLOWUPS_SSH_TARGET": target, "FOLLOWUPS_SSH_PORT": port},
            cwd=tmp_path,
        )
        assert p_fu.returncode == 2, (target, port, p_fu.stderr)
    assert not ssh_log.exists()
    assert not (tmp_path / "pwned").exists()

    payload, err = mac_account_rotation_precheck._fetch_wsl_orca(evil, 2222, 5, 15)
    assert payload is None and err == "remote_ssh_target_invalid"
    errors: list[str] = []
    probe = sota_ecosystem_lead_manifest.probe_remote_readonly(evil, 2222, errors)
    assert probe["reason"] == "remote_ssh_target_invalid"
    assert sota_ecosystem_lead_manifest.probe_remote_readonly("ops@192.0.2.10", 0, errors)[
        "reason"
    ] == ("remote_ssh_target_invalid")


def test_account_list_failure_never_echoes_raw_stderr(tmp_path: Path, monkeypatch) -> None:
    fake = _make_stub_script(
        tmp_path / "orca", "printf 'token=sk-abc user@example.com\\n' >&2; exit 3"
    )
    monkeypatch.setattr(mac_account_rotation_precheck.shutil, "which", lambda _n: str(fake))
    try:
        mac_account_rotation_precheck._fetch_local_orca(5)
    except RuntimeError as exc:
        msg = str(exc)
    else:  # pragma: no cover - must raise
        raise AssertionError("expected RuntimeError")
    assert "rc=3" in msg
    assert "example.com" not in msg and "sk-abc" not in msg


def test_precheck_guard_records_exit2_misconfiguration(tmp_path: Path, monkeypatch) -> None:
    fault_dir = tmp_path / "faults"
    monkeypatch.setenv("ORCA_PRECHECK_FAULT_DIR", str(fault_dir))
    monkeypatch.setenv("PRECHECK_GUARD_NO_NOTIFY", "1")
    rc = precheck_guard.main(
        [
            "deadman",
            "--",
            BASH_BIN,
            "-c",
            "printf 'ERROR: DEADMAN_HOST must be set\\n' >&2; exit 2",
        ]
    )
    assert rc == 1
    rec = json.loads((fault_dir / "precheck-fault-deadman.json").read_text(encoding="utf-8"))
    assert "misconfigured (exit 2): ERROR: DEADMAN_HOST must be set" in rec["signature"]


def _preflight_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    lsof = tmp_path / "lsof_clean.txt"
    lsof.write_text(LSOF_CLEAN, encoding="utf-8")
    orca = _make_stub_script(tmp_path / "orca_stub.sh", ORCA_STUB)
    env = {
        **os.environ,
        "PREFLIGHT_TEST_MODE": "1",
        "PREFLIGHT_LSOF_FIXTURE": str(lsof),
        "PREFLIGHT_PYTHON_BIN": sys.executable,
        "PREFLIGHT_ORCA_BIN": str(orca),
        "PREFLIGHT_DOW_UTC": "3",
        "PREFLIGHT_HHMM_UTC": "1000",
        "PREFLIGHT_BLACKOUT_WINDOWS_UTC": "",
        "PREFLIGHT_POLICY_FILE": "",
        "PREFLIGHT_REMOTE_SEALED_FILE_PATH": "",
        "PREFLIGHT_REMOTE_SEALED_FILE_SHA256": "",
        "REMOTE_SSH_TARGET": "",
        "ORCA_REMOTE_SSH_TARGET": "",
        "REMOTE_SSH_PORT": "",
        "ORCA_REMOTE_SSH_PORT": "",
        "REMOTE_ORCA_ENV": "",
        "VIEWER_ORCA_ENV": "",
    }
    env.update(extra)
    return env


def _preflight(env: dict[str, str], *args: str, cwd: Path | None = None) -> tuple[int, dict]:
    proc = _run([BASH_BIN, str(PREFLIGHT), "--json", *args], env, cwd=cwd)
    assert proc.stdout.strip(), proc.stderr
    return proc.returncode, json.loads(proc.stdout)


def test_preflight_strict_gate_fails_closed_on_unverified_reads(tmp_path: Path) -> None:
    strict = ("--strict-relaunch-gate", "--mac-only")

    # Baseline: healthy stub drains cleanly; strict + fixtures still never GO (P2-1)
    rc, doc = _preflight(_preflight_env(tmp_path), *strict)
    assert doc["mac"]["runtime"]["drain_status"] == "DRAINED"
    assert "FIXTURE_IN_USE" in doc["hold_reasons"]
    assert rc == 2 and doc["relaunch_gate"] == "HOLD"

    # (a) worker-list exits 1 -> UNVERIFIED drain with a hold reason (P1-2)
    rc, doc = _preflight(_preflight_env(tmp_path, STUB_WORKERS_FAIL="1"), *strict)
    assert rc == 2 and doc["relaunch_gate"] != "GO"
    assert doc["mac"]["runtime"]["active_workers"] == -1
    assert doc["mac"]["runtime"]["drain_status"] != "DRAINED"
    assert "MAC_DRAIN_UNVERIFIED" in doc["hold_reasons"]

    # (b) viewer bot list fails -> VIEWER_BOTS_UNVERIFIED (P1-2)
    rc, doc = _preflight(
        _preflight_env(tmp_path, VIEWER_ORCA_ENV="viewer", STUB_BOTS_FAIL="1"),
        "--strict-relaunch-gate",
    )
    assert rc == 2 and doc["viewer"]["orca_runtime"]["local_bots"] == -1
    assert "VIEWER_BOTS_UNVERIFIED" in doc["hold_reasons"]

    # (c) missing or non-executable ORCA_BIN -> MAC_ORCA_CLI_MISSING (P1-2)
    not_exec = tmp_path / "orca_not_exec"
    not_exec.write_text("#!/bin/sh\n", encoding="utf-8")
    for orca_bin in (str(tmp_path / "missing-orca"), str(not_exec)):
        rc, doc = _preflight(_preflight_env(tmp_path, PREFLIGHT_ORCA_BIN=orca_bin), *strict)
        assert rc == 2 and doc["relaunch_gate"] != "GO"
        assert "MAC_ORCA_CLI_MISSING" in doc["hold_reasons"]


def test_preflight_fixtures_require_test_mode_and_specs_fail_closed(tmp_path: Path) -> None:
    # Without PREFLIGHT_TEST_MODE=1 the forbidden-port fixture and fake clock are ignored.
    lsof_bad = tmp_path / "lsof_bad.txt"
    lsof_bad.write_text(
        "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        "java 101 ops 11u IPv4 0x1 0t0 TCP 127.0.0.1:4002 (LISTEN)\n",
        encoding="utf-8",
    )
    env = _preflight_env(tmp_path, PREFLIGHT_LSOF_FIXTURE=str(lsof_bad), PREFLIGHT_HHMM_UTC="xx")
    env_no_test = {k: v for k, v in env.items() if k != "PREFLIGHT_TEST_MODE"}
    _, doc = _preflight(env_no_test, "--mac-only")
    assert "fixture" not in doc["mac_broker_ports_zero"]["detail"]
    assert "MAINTENANCE_WINDOW_CLOCK_INVALID" not in doc["hold_reasons"]

    # Malformed HHMM under test mode fails closed instead of crashing
    rc, doc = _preflight(_preflight_env(tmp_path, PREFLIGHT_HHMM_UTC="12:3"), "--mac-only")
    assert rc == 0 and doc["window"]["status"] == "HOLD"
    assert "MAINTENANCE_WINDOW_CLOCK_INVALID" in doc["hold_reasons"]

    # Unknown scope / span without "-" / non-numeric span -> MAINTENANCE_WINDOW_SPEC_INVALID (P2-2)
    for spec in ("weekly:1400-1500", "daily:1400", "mon-fri:ab-cd"):
        rc, doc = _preflight(
            _preflight_env(tmp_path, PREFLIGHT_BLACKOUT_WINDOWS_UTC=spec), "--mac-only"
        )
        assert rc == 0, spec
        assert doc["window"]["status"] == "HOLD", spec
        assert "invalid window spec" in doc["window"]["detail"], spec
        assert "MAINTENANCE_WINDOW_SPEC_INVALID" in doc["hold_reasons"], spec


def _ssh_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    _make_stub_script(bin_dir / "ssh", SSH_STUB)
    py_link = bin_dir / "python3"
    if not py_link.exists():
        py_link.symlink_to(sys.executable)
    env = _preflight_env(
        tmp_path,
        PATH=f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
        SSH_STUB_LOG=str(tmp_path / "ssh.log"),
        REMOTE_SSH_TARGET="ops@192.0.2.10",
    )
    env.update(extra)
    return env


def test_preflight_remote_sealed_sha_is_quoted_and_injection_safe(tmp_path: Path) -> None:
    # (a) A real file hashes cleanly through `ssh -- dest "python3 - <quoted path>"`.
    sealed = tmp_path / "sealed file; (v1).txt"
    sealed.write_bytes(b"sealed-content\n")
    digest = hashlib.sha256(b"sealed-content\n").hexdigest()
    rc, doc = _preflight(
        _ssh_env(
            tmp_path,
            PREFLIGHT_REMOTE_SEALED_FILE_PATH=str(sealed),
            PREFLIGHT_REMOTE_SEALED_FILE_SHA256=digest,
        ),
        cwd=tmp_path,
    )
    assert doc["remote_peer"]["ssh_status"] == "OK", doc
    assert doc["remote_peer"]["sealed_file_sha256"] == digest
    assert doc["remote_peer"]["sealed_file_status"] == "PASS"
    assert rc == 0

    # (b) Shell metacharacters in the path are data, never executed remotely.
    evil = tmp_path / "evil $(touch pwned); touch pwned2 `touch pwned3` & x.txt"
    evil.write_bytes(b"evil-content\n")
    evil_digest = hashlib.sha256(b"evil-content\n").hexdigest()
    rc, doc = _preflight(
        _ssh_env(
            tmp_path,
            PREFLIGHT_REMOTE_SEALED_FILE_PATH=str(evil),
            PREFLIGHT_REMOTE_SEALED_FILE_SHA256=evil_digest,
        ),
        cwd=tmp_path,
    )
    assert doc["remote_peer"]["sealed_file_status"] == "PASS"
    for name in ("pwned", "pwned2", "pwned3"):
        assert not (tmp_path / name).exists(), name

    # Mismatch and malformed expected digests fail closed.
    rc, doc = _preflight(
        _ssh_env(
            tmp_path,
            PREFLIGHT_REMOTE_SEALED_FILE_PATH=str(sealed),
            PREFLIGHT_REMOTE_SEALED_FILE_SHA256="0" * 64,
        ),
        cwd=tmp_path,
    )
    assert rc == 1 and "REMOTE_SEALED_FILE_SHA256_MISMATCH" in doc["hard_failures"]
    rc, doc = _preflight(
        _ssh_env(
            tmp_path,
            PREFLIGHT_REMOTE_SEALED_FILE_PATH=str(sealed),
            PREFLIGHT_REMOTE_SEALED_FILE_SHA256=digest.upper(),
        ),
        cwd=tmp_path,
    )
    assert rc == 1 and "REMOTE_SEALED_FILE_SHA256_INVALID" in doc["hard_failures"]


def test_preflight_rejects_option_injection_target_and_bad_port(tmp_path: Path) -> None:
    ssh_log = tmp_path / "ssh.log"
    for extra in (
        {"REMOTE_SSH_TARGET": "-oProxyCommand=touch pwned"},
        {"REMOTE_SSH_TARGET": "ops@-oProxyCommand=x"},
        {"REMOTE_SSH_PORT": "22; touch pwned"},
        {"REMOTE_SSH_PORT": "70000"},
    ):
        rc, doc = _preflight(_ssh_env(tmp_path, **extra), cwd=tmp_path)
        assert rc == 1, extra
        assert "REMOTE_SSH_CONFIG_INVALID" in doc["hard_failures"], extra
        assert doc["remote_peer"]["ssh_status"] == "INVALID_CONFIG"
    assert not ssh_log.exists()
    assert not (tmp_path / "pwned").exists()

    # Env REMOTE_SSH_PORT wins over policy-file remote_ssh_port (matching all other keys).
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"remote_ssh_port": "-oX"}), encoding="utf-8")
    rc, doc = _preflight(
        _ssh_env(tmp_path, REMOTE_SSH_PORT="2222"), "--policy-file", str(policy), cwd=tmp_path
    )
    assert "REMOTE_SSH_CONFIG_INVALID" not in doc["hard_failures"]
    assert doc["remote_peer"]["ssh_status"] == "OK"


GUARD = [sys.executable, str(REPO_ROOT / "scripts" / "precheck_guard.py"), "sample"]


def _boundary_env(tmp_path: Path) -> dict[str, str]:
    env = _deadman_env(tmp_path, "printf 200")
    del env["DEADMAN_FAULT_DIR"], env["DEADMAN_NO_NOTIFY"]
    env["PRECHECK_GUARD_NO_NOTIFY"] = "1"
    env["XDG_STATE_HOME"] = str(tmp_path)
    env["DEADMAN_NOTIFY_BIN"] = str(
        _make_stub_script(tmp_path / "notify", 'echo "$*" >> "$HOME/delivered"')
    )
    return env


@pytest.mark.parametrize(
    ("code", "diagnostic"), [(2, ""), (2, "plain"), (2, "prefix ERROR: bad"), (3, "unfamiliar")]
)
def test_item475_unrecognized_exit_preserves_fault(
    tmp_path: Path, code: int, diagnostic: str
) -> None:
    env = _boundary_env(tmp_path)
    fault = tmp_path / "mac-sota/precheck-faults/precheck-fault-sample.json"
    cmd = [*GUARD, "--", BASH_BIN, "-c", 'echo "$1" >&2; exit "$2"', "-", diagnostic, str(code)]
    for count in (1, 2):
        assert _run(cmd, env).returncode != 0
        assert json.loads(fault.read_text())["count"] == count
    assert _run([*GUARD, "--", "false"], env).returncode == 1
    assert not fault.exists()


@pytest.mark.parametrize("source", ["env", "cli"])
@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        (None, False),
        ("   ", False),
        ("/missing-admission", False),
        ("sleep 5", False),
        ("sh -c 'echo ALLOW; exit 3'", False),
        ("sh -c 'echo HOLD; exit 0'", True),
    ],
)
def test_item475_admission_outer_exit(
    tmp_path: Path, source: str, command: str | None, allowed: bool
) -> None:
    env = _boundary_env(tmp_path)
    args = [*GUARD, "--limit", "0.3"]
    if source == "env":
        env["ORCA_REQUIRE_PRECALL_ADMISSION"] = "1"
        if command is not None:
            env["ORCA_PRECALL_ADMISSION_CMD"] = command
    else:
        args.append("--require-admission")
        if command is not None:
            args.extend(["--admission-cmd", command])
    proc = _run([*args, "--", "echo", "ROTATE"], env)
    assert proc.stdout.strip() == "ROTATE"
    assert (proc.returncode == 0) is allowed


@pytest.mark.parametrize("mode", ["absent", "blank", "manual", "timeout"])
def test_item475_scheduler_bypass_requires_guarded_child(tmp_path: Path, mode: str) -> None:
    # Orca v1.4.308 (793dd75a) can reach the child without a scheduled gate.
    # Exercise that outer boundary with a file as the would-be model invocation.
    env = _boundary_env(tmp_path)
    env.update(ORCA_REQUIRE_PRECALL_ADMISSION="1", ORCA_PRECALL_ADMISSION_CMD="false")
    precheck = {"absent": [], "blank": ["  "], "manual": ["true"], "timeout": ["sleep", "5"]}[mode]
    args = [*GUARD, "--limit", "0.2", "--", *precheck]
    proc = _run([BASH_BIN, "-c", '"$@" && touch "$HOME/model"', "-", *args], env)
    assert proc.returncode != 0
    assert "precheck_fault" in proc.stderr
    assert (tmp_path / "mac-sota/precheck-faults/precheck-fault-sample.json").is_file()
    assert not (tmp_path / "delivered").exists()
    assert not (tmp_path / "model").exists()


def _fault(tmp_path: Path, first_age: int, last_age: int, name: str = "sample") -> Path:
    path = tmp_path / f"mac-sota/precheck-faults/precheck-fault-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    path.write_text(
        json.dumps(
            {
                "name": name,
                "count": 2,
                "first_seen_utc": (now - timedelta(seconds=first_age)).isoformat(),
                "last_seen_utc": (now - timedelta(seconds=last_age)).isoformat(),
            }
        )
    )
    return path


def _deadman_status(env: dict[str, str]) -> dict:
    proc = _run(
        [BASH_BIN, "-c", '"$@" && touch "$HOME/model"', "-", BASH_BIN, str(DEADMAN), "--json"], env
    )
    assert proc.returncode != 0
    assert not (Path(env["HOME"]) / "model").exists()
    doc = json.loads(proc.stdout)
    assert doc["model_dispatch_allowed"] is False
    return doc


@pytest.mark.parametrize(
    ("first", "last", "detected"),
    [(2000, 1799, True), (2000, 1800, False), (600, -60, False), (400, 500, False)],
)
def test_item475_deadman_clock_bounds(
    tmp_path: Path, first: int, last: int, detected: bool
) -> None:
    env = _boundary_env(tmp_path)
    _fault(tmp_path, first, last)
    doc = _deadman_status(env)
    assert doc["detected"] is detected
    assert (tmp_path / "delivered").exists() is detected


@pytest.mark.parametrize("failure", ["exit 7", "exec sleep 5", "exit 1"])
def test_item475_delivery_refusal_retries_before_ack(tmp_path: Path, failure: str) -> None:
    env = _boundary_env(tmp_path)
    _fault(tmp_path, 600, 10)
    env["DEADMAN_NOTIFY_TIMEOUT_SECS"] = "0.2"
    refusal = _make_stub_script(tmp_path / "refuse", 'echo attempt >> "$HOME/attempts"\n' + failure)
    state = Path(env["DEADMAN_STATE_DIR"]) / "deadman-state"
    for _ in range(2):
        doc = _deadman_status({**env, "DEADMAN_NOTIFY_BIN": str(refusal)})
        assert doc["detected"] and doc["recorded"] and not doc["delivered"]
        assert "precheck:sample" in state.read_text()
        assert not (tmp_path / "delivered").exists()
    assert len((tmp_path / "attempts").read_text().splitlines()) == 2
    assert _deadman_status(env)["delivered"]
    assert not _deadman_status(env)["delivered"]
    assert len((tmp_path / "delivered").read_text().splitlines()) == 1


def test_item475_three_paused_producers_recover_without_model(tmp_path: Path) -> None:
    env = _boundary_env(tmp_path)
    names = ("codex", "claude", "antigravity")
    for name in names:
        args = [*GUARD[:-1], name, "--", BASH_BIN, "-c", "exit 2"]
        for _ in range(2):
            assert _run(args, env).returncode != 0
        fault = tmp_path / f"mac-sota/precheck-faults/precheck-fault-{name}.json"
        record = json.loads(fault.read_text())
        assert record["count"] == 2
        record["first_seen_utc"] = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
        fault.write_text(json.dumps(record))
    doc = _deadman_status(env)
    assert doc["detected"] and doc["recorded"] and doc["delivered"]
    delivered = tmp_path / "delivered"
    for name in names:
        assert f"precheck:{name}" in delivered.read_text()
    assert not _deadman_status(env)["delivered"]
    for name in names:
        assert _run([*GUARD[:-1], name, "--", "false"], env).returncode == 1
    recovered = _deadman_status(env)
    assert not recovered["detected"] and recovered["recorded"] and recovered["delivered"]
    assert "RECOVERED" in delivered.read_text()
    assert len(delivered.read_text().splitlines()) == 2


def test_item475_unconfirmed_legacy_stamp_and_failed_recovery_are_retried(tmp_path: Path) -> None:
    env = _boundary_env(tmp_path)
    fault = _fault(tmp_path, 700, 10)
    state = Path(env["DEADMAN_STATE_DIR"]) / "deadman-state"
    state.parent.mkdir()
    # The legacy two-line format wrote the timestamp before trying to deliver.
    state.write_text(f"precheck:sample\n{int(datetime.now(UTC).timestamp())}\n")
    assert _deadman_status(env)["delivered"]
    fault.unlink()
    refused = _deadman_status({**env, "DEADMAN_NOTIFY_BIN": "/missing-notifier"})
    assert refused["recorded"] and not refused["delivered"]
    assert "RECOVERED" in refused["message"]
    assert _deadman_status(env)["delivered"]
    assert not _deadman_status(env)["delivered"]
    assert len((tmp_path / "delivered").read_text().splitlines()) == 2
