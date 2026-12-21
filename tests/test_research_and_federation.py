"""Tests for M3 Mac research portals/loop, M5 Noesis federation, and Inspect AI evals."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.mac_harness_eval import (  # noqa: E402
    FORBIDDEN_AIRPLAY_PORTS,
    FORBIDDEN_BROKER_PORTS,
    INSPECT_AI_AVAILABLE,
    run_all_invariant_checks,
    score_harness_response,
)

BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
PLUGIN_DIR = REPO_ROOT / "plugins" / "noesis-remote-bridge"
TEMPLATES_DIR = REPO_ROOT / "templates"
SCRIPTS_DIR = REPO_ROOT / "scripts"

# Stand-in for the remote resolver's tab-separated output: worktree base, primary, jobs
# directory and data root (all on the WSL host's native filesystem).
_RESOLVER_STANDIN = (
    "printf '/srv/wsl/workspaces\\t/srv/wsl/noesis\\t"
    "/srv/wsl/sota-data/manifests/jobs\\t/srv/wsl/sota-data\\n'"
)

OFFICIAL_AGY_PLUGIN_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def test_noesis_remote_bridge_plugin_structure_and_security() -> None:
    manifest = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) <= OFFICIAL_AGY_PLUGIN_KEYS
    assert manifest["name"] == "noesis-remote-bridge"
    assert manifest["disabled"] is True
    assert len(manifest.get("suggestedPrompts", [])) == 3

    logo_path = PLUGIN_DIR / manifest["logo"]
    assert logo_path.is_file()
    svg_text = logo_path.read_text(encoding="utf-8").strip()
    assert svg_text.startswith("<svg ") and svg_text.endswith("</svg>")
    assert 'xmlns="http://www.w3.org/2000/svg"' in svg_text
    assert "<!ENTITY" not in svg_text

    mcp_cfg = json.loads((PLUGIN_DIR / "mcp_config.json").read_text(encoding="utf-8"))
    servers = mcp_cfg["mcpServers"]
    assert list(servers.keys()) == ["noesis-xerj"]
    env = servers["noesis-xerj"]["env"]
    assert env["XERJ_NO_AUTOSTART"] == "1"
    assert env["XERJ_DISABLE_FEEDBACK"] == "true"
    assert float(env["NOESIS_PROBE_TIMEOUT_SECS"]) <= 1.5

    rules_text = (PLUGIN_DIR / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert not rules_text.startswith("---"), "plugin rules/AGENTS.md must be plain markdown"
    assert "MAC_BROKER_PORTS=0" in rules_text

    skill_text = (PLUGIN_DIR / "skills" / "noesis-orca-dispatch" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert skill_text.startswith("---\nname: noesis-orca-dispatch\n")

    for path in PLUGIN_DIR.rglob("*"):
        if path.is_file():
            content = path.read_text(encoding="utf-8")
            assert not re.search(r"/home/[a-z0-9_-]+", content), (
                f"hardcoded Linux home path in {path}"
            )
            assert not re.search(r"tail[0-9a-f]{4,}\.ts\.net", content), (
                f"private tailnet ID leaked in {path}"
            )


def test_noesis_xerj_launcher_fail_closed_and_offline() -> None:
    launcher = PLUGIN_DIR / "bin" / "launch_noesis_xerj.sh"
    assert launcher.is_file()

    for bad_url in (
        "https://public.example.org:9200",
        "https://evil.com/.ts.net/x",
        "https://user:supersecret@noesis.example.ts.net:9200",
        "https://noesis.example.ts.net:9200",
    ):
        env_bad = dict(os.environ)
        env_bad["NOESIS_XERJ_URL"] = bad_url
        r_bad = subprocess.run(
            [BASH_BIN, str(launcher)], env=env_bad, capture_output=True, text=True, check=False
        )
        assert r_bad.returncode == 78, f"expected exit 78 for {bad_url}, got {r_bad.returncode}"
        err_doc = json.loads(r_bad.stderr)
        assert err_doc["reason"] == "non_tailnet_or_non_loopback_url"
        assert "supersecret" not in r_bad.stderr
        if "supersecret" in bad_url:
            assert "***@" in err_doc["url"]

    # Mac's local XERJ loopback port (9200) must NEVER be accepted as a remote bridge target.
    for local_xerj_url in (
        "http://127.0.0.1:9200",
        "http://localhost:9200",
        "http://127.0.0.1:9200/mcp?token=secret-query",
    ):
        env_local = dict(os.environ)
        env_local["NOESIS_XERJ_URL"] = local_xerj_url
        r_local = subprocess.run(
            [BASH_BIN, str(launcher)], env=env_local, capture_output=True, text=True, check=False
        )
        assert r_local.returncode == 78, f"expected exit 78 for {local_xerj_url}"
        local_err = json.loads(r_local.stderr)
        assert local_err["reason"] == "refused_local_mac_xerj_loopback_port"
        assert "secret-query" not in r_local.stderr

    # Broker/CDP and macOS AirPlay loopback ports must also fail closed (exit 78).
    for forbidden_url in (
        "http://127.0.0.1:4002",
        "http://127.0.0.1:5000",
        "http://localhost:7000",
    ):
        env_fb = dict(os.environ)
        env_fb["NOESIS_XERJ_URL"] = forbidden_url
        r_fb = subprocess.run(
            [BASH_BIN, str(launcher)], env=env_fb, capture_output=True, text=True, check=False
        )
        assert r_fb.returncode == 78, f"expected exit 78 for {forbidden_url}"
        fb_err = json.loads(r_fb.stderr)
        assert fb_err["reason"] == "refused_forbidden_loopback_port"

    # Optional tailnet suffix pin must reject hosts from other tailnets.
    env_suffix = dict(os.environ)
    env_suffix["NOESIS_ALLOWED_TAILNET_SUFFIX"] = ".owner-pin.ts.net"
    env_suffix["NOESIS_XERJ_URL"] = "https://noesis.other-net.ts.net:9200"
    r_suf = subprocess.run(
        [BASH_BIN, str(launcher)], env=env_suffix, capture_output=True, text=True, check=False
    )
    assert r_suf.returncode == 78

    with tempfile.TemporaryDirectory(prefix="mac_xerj_stub_") as tmpdir:
        stub_home = Path(tmpdir) / "home"
        stub_bin = stub_home / ".local" / "bin"
        stub_bin.mkdir(parents=True)
        stub_xerj = stub_bin / "xerj"
        stub_xerj.write_text(
            "#!/usr/bin/env bash\n"
            'printf "XERJ_INVOKED:%s|KEY=%s\\n" "$*" "${XERJ_API_KEY:-}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        stub_xerj.chmod(0o755)

        # Offline closed port must return exit 75 with redacted, valid JSON within <= 2.5s.
        env_off = dict(os.environ)
        env_off["HOME"] = str(stub_home)
        env_off["PATH"] = f"{stub_bin}:{env_off.get('PATH', '/usr/bin:/bin')}"
        env_off["NOESIS_XERJ_URL"] = 'http://127.0.0.1:1/q"uote?token=offline-secret#frag'
        env_off["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
        t0 = time.monotonic()
        r_off = subprocess.run(
            [BASH_BIN, str(launcher)], env=env_off, capture_output=True, text=True, check=False
        )
        assert r_off.returncode == 75, r_off.stderr
        off_doc = json.loads(r_off.stderr)
        assert off_doc["status"] == "noesis_offline"
        assert off_doc["url"] == 'http://127.0.0.1:1/q"uote'
        assert "offline-secret" not in r_off.stderr
        assert (time.monotonic() - t0) < 2.5

        # Reachable auth-protected XERJ returning HTTP 401 MUST NOT be treated as offline!
        class Auth401Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(401)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                _ = (format, args)

        srv = http.server.HTTPServer(("127.0.0.1", 0), Auth401Handler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            env_401 = dict(env_off)
            env_401["NOESIS_XERJ_URL"] = f"http://127.0.0.1:{port}"
            env_401["NOESIS_XERJ_AUTH"] = "ApiKey fnox-test-secret"
            r_401 = subprocess.run(
                [BASH_BIN, str(launcher)], env=env_401, capture_output=True, text=True, check=False
            )
            assert r_401.returncode == 0, f"HTTP 401 XERJ treated as offline: {r_401.stderr}"
            assert "XERJ_INVOKED:mcp --url" in r_401.stdout
            assert "--no-autostart" in r_401.stdout
            assert "|KEY=fnox-test-secret" in r_401.stdout
        finally:
            srv.shutdown()
            srv.server_close()


def test_federation_templates_and_acl_invariants() -> None:
    contract = json.loads(
        (TEMPLATES_DIR / "noesis_federation_contract.json").read_text(encoding="utf-8")
    )
    assert contract["schema_version"] == "mac.noesis-federation-contract.v1"
    mac_inv = contract["peers"]["mac"]["invariants"]
    assert mac_inv["mac_broker_ports"] == 0
    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    assert sorted(mac_inv["forbidden_broker_ports"]) == sorted(
        upstream_cfg["rules"]["forbidden_broker_ports"]
    )
    assert sorted(mac_inv["forbidden_broker_ports"]) == sorted(FORBIDDEN_BROKER_PORTS)
    assert mac_inv["domain_neutral_global_scope"] is True
    assert mac_inv["bridge_plugin_default_disabled"] is True
    assert contract["transport"]["tailscale_host_env"] == "NOESIS_TAILSCALE_HOST"
    assert contract["workflows"]["offline_degradation"]["auto_flush_on_reconnect"] is False
    expected_https_ports = {
        8793,
        5000,
        8080,
        3000,
        3001,
        8010,
        9200,
        7575,
        6900,
        1420,
        9090,
        9093,
        8090,
    }
    assert set(contract["transport"]["https_portals"]) == expected_https_ports
    assert not (expected_https_ports & set(FORBIDDEN_BROKER_PORTS))
    cockpit = contract["peers"]["noesis"]["unified_cockpit_and_observability"]
    assert cockpit["native_dashboard_manifest"] == "native_dashboard_manifest.json"
    assert cockpit["local_upstream_surfaces_total"] == 9
    assert cockpit["openbb_widgets_total"] == 52
    assert cockpit["zero_custom_html_js"] is True
    obs = cockpit["wave0_wave3a_observability"]
    assert obs["loki_loopback_port"] == 3100
    assert obs["alertmanager_port"] == 9093
    assert obs["ntfy_port"] == 8090
    mirror_cfg = contract["workflows"]["read_only_manifest_mirror"]
    for km in (
        "native_dashboard_manifest.json",
        "h111_prewall_dossier.json",
        "h112_prewall_dossier.json",
        "h113_prewall_dossier.json",
        "h114_prewall_dossier.json",
        "persymbol_e2e_2020_2026_manifest.json",
    ):
        assert km in mirror_cfg["key_manifests"]

    acl = json.loads((TEMPLATES_DIR / "tailnet_acl_snippet.hujson").read_text(encoding="utf-8"))
    assert acl["ssh"] == []
    dsts = [d for rule in acl["acls"] for d in rule["dst"]]
    for bport in FORBIDDEN_BROKER_PORTS:
        assert not any(d.endswith(f":{bport}") for d in dsts)
    for wport in (1420, 9090, 9093, 8090):
        assert f"tag:noesis-workstation:{wport}" in dsts
    for node_attr in acl.get("nodeAttrs", []):
        assert "funnel" not in node_attr.get("attr", [])

    registry = json.loads(
        (TEMPLATES_DIR / "host_registry.dual_machine.json").read_text(encoding="utf-8")
    )
    assert registry["schema_version"] == 1
    host_ids = {h["id"] for h in registry["hosts"]}
    assert {"noesis-sota", "mac-portable"} <= host_ids

    ssh_cfg = (TEMPLATES_DIR / "ssh_config.noesis").read_text(encoding="utf-8")
    assert "ForwardAgent no" in ssh_cfg
    assert "IdentitiesOnly yes" in ssh_cfg
    assert "Port 2222" in ssh_cfg
    for path in TEMPLATES_DIR.iterdir():
        if path.is_file():
            raw = path.read_text(encoding="utf-8")
            assert not re.search(r"/home/[a-z0-9_-]+", raw)
            assert not re.search(r"tail[0-9a-f]{4,}\.ts\.net", raw)


def test_research_portals_dry_run_and_airplay_broker_refusals() -> None:
    script = SCRIPTS_DIR / "research_portals.sh"
    r_ok = subprocess.run(
        [BASH_BIN, str(script), "--dry-run"], capture_output=True, text=True, check=False
    )
    assert r_ok.returncode == 0, r_ok.stderr
    assert "[DRY-RUN-OK]" in r_ok.stdout
    for expected in (
        "http://127.0.0.1:8210",
        "http://127.0.0.1:5250",
        "http://127.0.0.1:8280",
        "http://127.0.0.1:7775",
        "http://127.0.0.1:2918",
    ):
        assert expected in r_ok.stdout

    # Negative tests: AirPlay ports 5000 & 7000 MUST be refused with exit 78.
    for airplay_port in FORBIDDEN_AIRPLAY_PORTS:
        env = dict(os.environ)
        env["MAC_MLFLOW_PORT"] = str(airplay_port)
        r_refuse = subprocess.run(
            [BASH_BIN, str(script), "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_refuse.returncode == 78, f"expected exit 78 for AirPlay port {airplay_port}"
        assert "AirPlay" in r_refuse.stderr

    # Negative tests: broker, CDP, and zero-padded port overrides MUST be refused with exit 78.
    for env_var, forbidden_port in (
        ("MAC_MARIMO_PORT", "2718"),
        ("MAC_MARIMO_PORT", "2719"),
        ("MAC_MARIMO_PORT", "4002"),
        ("MAC_MARIMO_PORT", "9223"),
        ("MAC_MLFLOW_PORT", "04001"),
        ("MAC_MLFLOW_PORT", "05000"),
        ("MAC_MARIMO_PORT", "09223"),
    ):
        env_bp = dict(os.environ)
        env_bp[env_var] = forbidden_port
        r_bp = subprocess.run(
            [BASH_BIN, str(script), "--dry-run"],
            env=env_bp,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bp.returncode == 78, f"expected exit 78 for {env_var}={forbidden_port}"
        assert "FAIL-CLOSED" in r_bp.stderr

    for bad_offset, retired_url in (
        ("0", "http://127.0.0.1:2718"),
        ("1", "http://127.0.0.1:2719"),
    ):
        r_off = subprocess.run(
            [BASH_BIN, str(script), "up", "--dry-run", "--offset", bad_offset],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_off.returncode == 0, r_off.stderr
        assert retired_url not in r_off.stdout

    # Custom offset must shift marimo relative to 2718 without double-offsetting (199 -> 2917)
    r_199 = subprocess.run(
        [BASH_BIN, str(script), "up", "--dry-run", "--offset", "199"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_199.returncode == 0, r_199.stderr
    assert "http://127.0.0.1:2917" in r_199.stdout

    # `down` must stay allowed for legacy MAC_MARIMO_PORT=2718/2719 cleanup (no bind guard block)
    with tempfile.TemporaryDirectory(prefix="mac_down_legacy_") as dtmp:
        for legacy_port in ("2718", "2719"):
            r_down_leg = subprocess.run(
                [BASH_BIN, str(script), "down"],
                env={
                    **os.environ,
                    "MAC_MARIMO_PORT": legacy_port,
                    "MAC_SOTA_STATE_DIR": dtmp,
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_down_leg.returncode == 0, r_down_leg.stderr

    # marimo runs passwordless strictly on --host 127.0.0.1 per owner directive,
    # and launch commands must use ';' after cd (never '&&') so $! is the service PID.
    portals_src = script.read_text(encoding="utf-8")
    assert '--host 127.0.0.1 --port "${port}" --headless --no-token' in portals_src
    assert "--token-password-file" not in portals_src
    assert "&& nohup " not in portals_src

    # Pidfile custody: an owned live process not listening on the requested port (e.g. warming or
    # port-override switch) MUST fail closed WITHOUT deleting its pidfile or spawning a duplicate.
    with tempfile.TemporaryDirectory(prefix="mac_pid_custody_") as ctmp:
        cstate = Path(ctmp) / "state"
        (cstate / "portals").mkdir(parents=True)
        # argv[1:] includes "marimo run" so is_owned_service_pid matches without launching marimo.
        warming = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", "marimo", "run"]
        )
        try:
            pid_file = cstate / "portals" / "marimo.pid"
            pid_file.write_text(f"{warming.pid}\n", encoding="utf-8")
            # Call start_service directly via minimal extracted harness to avoid starting other svcs
            script_src = script.read_text(encoding="utf-8")
            body = script_src[
                script_src.index("is_pid_alive()") : script_src.index("validate_offset\n")
            ]
            probe = (
                "set -euo pipefail\n"
                f'STATE_ROOT="{cstate}"\nPORTAL_STATE_DIR="{cstate}/portals"\n'
                f'RESEARCH_DATA_DIR="{cstate}/research-data"\n'
                f'REPO_ROOT="{REPO_ROOT}"\n'
                f"{body}\n"
                "start_service marimo 2918\n"
            )
            r_custody = subprocess.run(
                [BASH_BIN, "-c", probe],
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_custody.returncode != 0, r_custody.stdout + r_custody.stderr
            assert "preserving pidfile" in r_custody.stderr
            assert pid_file.exists()
            assert pid_file.read_text(encoding="utf-8").strip() == str(warming.pid)
            assert warming.poll() is None
        finally:
            warming.terminate()
            warming.wait(timeout=5)

    # stop_service must NOT kill an unrelated live PID recycled into a stale pidfile,
    # and `down` must still succeed even if `lsof` fails with exit 2.
    with tempfile.TemporaryDirectory(prefix="mac_pidtest_") as ptmp:
        pstate = Path(ptmp) / "state"
        (pstate / "portals").mkdir(parents=True)
        bad_lsof_bin = Path(ptmp) / "badbin"
        bad_lsof_bin.mkdir()
        (bad_lsof_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
        (bad_lsof_bin / "lsof").chmod(0o755)
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            (pstate / "portals" / "marimo.pid").write_text(f"{sleeper.pid}\n", encoding="utf-8")
            r_down = subprocess.run(
                [BASH_BIN, str(script), "down"],
                env={
                    **os.environ,
                    "MAC_SOTA_STATE_DIR": str(pstate),
                    "PATH": f"{bad_lsof_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_down.returncode == 0, r_down.stderr
            assert "unrelated process; not killed" in r_down.stdout
            assert sleeper.poll() is None, "stop_service killed an unrelated live process!"
            assert not (pstate / "portals" / "marimo.pid").exists()
        finally:
            sleeper.terminate()
            sleeper.wait(timeout=5)

    # `up` must continue across remaining services and print a [SUMMARY] even if service #1 fails.
    with tempfile.TemporaryDirectory(prefix="mac_upsum_") as utmp:
        ustate = Path(utmp) / "state"
        mock_uv_bin = Path(utmp) / "bin"
        mock_uv_bin.mkdir()
        (mock_uv_bin / "uv").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        (mock_uv_bin / "uv").chmod(0o755)
        r_up = subprocess.run(
            [BASH_BIN, str(script), "up"],
            env={
                **os.environ,
                "MAC_SOTA_STATE_DIR": str(ustate),
                "PATH": f"{mock_uv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_up.returncode == 1
        assert "[SUMMARY] research_portals up: started=0 failed=5" in r_up.stdout


def test_run_mac_convergence_loop_dry_run() -> None:
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    proc = subprocess.run(
        [BASH_BIN, str(script), "--dry-run", "--target-repo", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["schema_version"] == "mac.convergence-loop-status.v1"
    assert payload["mode"] == "dry_run"
    if payload["mac_broker_ports_probe"] == "measured":
        assert payload["mac_broker_ports"] == 0
    else:
        assert payload["mac_broker_ports"] is None
    assert payload["verdict"] == "DRY_RUN_OK"


def test_run_mac_convergence_loop_preserves_non_git_dir_and_warns_without_workers() -> None:
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    with tempfile.TemporaryDirectory(prefix="mac_nongit_") as tmpdir:
        plain_dir = Path(tmpdir) / "user-project"
        plain_dir.mkdir()
        marker = plain_dir / "keep_me.txt"
        marker.write_text("precious\n", encoding="utf-8")
        state_dir = Path(tmpdir) / "state"

        env = {
            "HOME": tmpdir,
            "TMPDIR": tmpdir,
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "MAC_SOTA_STATE_DIR": str(state_dir),
            "PYTHON_BIN": sys.executable,
        }
        proc = subprocess.run(
            [BASH_BIN, str(script), "--once", "--target-repo", str(plain_dir)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
        assert plain_dir.is_dir(), "Non-Git target directory must NEVER be deleted by cleanup()"
        assert marker.read_text(encoding="utf-8") == "precious\n"
        payload = json.loads(proc.stdout)
        assert payload["executed_workers"] == 0
        assert payload["verdict"] == "WARN_NO_MODEL_WORKERS"
        assert payload["manifest_check_ok"] is None


def test_noesis_dispatch_queue_flush_processes_all_jobs_when_ssh_drains_stdin() -> None:
    script = SCRIPTS_DIR / "noesis_dispatch.sh"
    with tempfile.TemporaryDirectory(prefix="mac_qflush_") as tmpdir:
        tmp_path = Path(tmpdir)
        mock_bin = tmp_path / "bin"
        mock_bin.mkdir()
        ssh_log = tmp_path / "ssh_calls.log"
        queue_dir = tmp_path / "queue"
        mock_ssh = mock_bin / "ssh"
        # Mock ssh drains stdin AND simulates a concurrent `queue-add` mid-flush on job-01!
        mock_ssh.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "cat >/dev/null\n"
            'if [[ "${!#}" == python3* ]]; then\n'
            '  [[ -z "${FAIL_LOOKUP:-}" ]] || exit 1\n'
            f"  {_RESOLVER_STANDIN}; exit 0\nfi\n"
            f'printf "%s\\n" "$*" >> "{ssh_log}"\n'
            'if [[ "$*" == *"job-01"* ]]; then\n'
            f'  NOESIS_QUEUE_DIR="{queue_dir}" "{BASH_BIN}" "{script}" '
            'queue-add --id concurrent-04 --kind systemd --cmd "echo concurrent" >/dev/null\n'
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        mock_ssh.chmod(0o755)

        # Local ephemeral TCP listener so cmd_probe sees ssh_ok=true immediately on loopback.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(16)
            ephemeral_port = srv.getsockname()[1]

            env = dict(os.environ)
            env["NOESIS_QUEUE_DIR"] = str(queue_dir)
            env["NOESIS_SSH_HOST"] = "noesis-mock"
            env["NOESIS_TAILSCALE_HOST"] = "127.0.0.1"
            env["NOESIS_SSH_PORT"] = str(ephemeral_port)
            env["NOESIS_ORCA_PORT"] = "1"
            env["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
            env["PATH"] = f"{mock_bin}:{env.get('PATH', '/usr/bin:/bin')}"

            jobs = [
                ("job-01", "systemd", "echo one", "origin/feature-alpha"),
                ("job-02", "tmux", "echo two", "origin/main"),
                ("job-03", "systemd", "echo three", "origin/main"),
            ]
            for jid, kind, cmd, bref in jobs:
                r_add = subprocess.run(
                    [
                        BASH_BIN,
                        str(script),
                        "queue-add",
                        "--id",
                        jid,
                        "--kind",
                        kind,
                        "--base-ref",
                        bref,
                        "--cmd",
                        cmd,
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert r_add.returncode == 0, r_add.stderr

            r_flush = subprocess.run(
                [BASH_BIN, str(script), "queue-flush", "--confirm"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_flush.returncode == 0, r_flush.stderr

            # Original 3 jobs must be flushed AND concurrent-04 added mid-flush MUST be preserved!
            remaining = json.loads(
                subprocess.check_output([BASH_BIN, str(script), "queue-list"], env=env, text=True)
            )
            assert [row["id"] for row in remaining] == ["concurrent-04"]

            flushed_lines = [
                json.loads(line)["id"]
                for line in (queue_dir / "flushed_jobs.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            assert flushed_lines == ["job-01", "job-02", "job-03"]
            ssh_log_text = ssh_log.read_text(encoding="utf-8")
            assert len(ssh_log_text.splitlines()) == 3
            assert "fetch --quiet origin -- feature-alpha" in ssh_log_text
            assert "fetch --quiet origin -- main" in ssh_log_text
            assert "-- feature-alpha --quiet" not in ssh_log_text
            assert "-- main --quiet" not in ssh_log_text
            assert "already exists; pass a unique --id" in ssh_log_text.replace("\\", "")

            # A missing remote project base must leave the queued job pending on replay.
            subprocess.run(
                [BASH_BIN, str(script), "queue-flush", "--confirm"],
                env={**env, "FAIL_LOOKUP": "1"},
                capture_output=True,
                check=True,
            )
            assert ssh_log.read_text() == ssh_log_text
            assert (
                json.loads((queue_dir / "pending_jobs.jsonl").read_text())["id"] == "concurrent-04"
            )

            # Malformed queue line must be quarantined without aborting valid jobs or leaving temps.
            (queue_dir / "pending_jobs.jsonl").write_text(
                "{not-valid-json\n"
                + (queue_dir / "pending_jobs.jsonl").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            r_flush2 = subprocess.run(
                [BASH_BIN, str(script), "queue-flush", "--confirm"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_flush2.returncode == 0, r_flush2.stderr
            assert "{not-valid-json" in (queue_dir / "corrupt_jobs.jsonl").read_text(
                encoding="utf-8"
            )
            assert not list(queue_dir.glob("inflight.*"))
            assert not list(queue_dir.glob("remaining.*"))
            assert not (queue_dir / ".flush.lock.d").exists()

            # Concurrent flush while lock is held by a live PID must fail cleanly with 0 duplicates.
            (queue_dir / "pending_jobs.jsonl").write_text(
                json.dumps(
                    {
                        "id": "job-lock-01",
                        "kind": "systemd",
                        "base_ref": "origin/main",
                        "readonly": False,
                        "cmd": "echo locktest",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            lock_dir = queue_dir / ".flush.lock.d"
            lock_dir.mkdir()
            (lock_dir / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
            try:
                r_dup = subprocess.run(
                    [BASH_BIN, str(script), "queue-flush", "--confirm"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert r_dup.returncode != 0
                assert "another queue-flush is already running" in r_dup.stderr
            finally:
                shutil.rmtree(lock_dir, ignore_errors=True)

            # Mid-batch die() inside job #2 must NOT abort atomic removal of already-flushed job #1.
            trip_file = tmp_path / "trip_broker.flag"
            mock_ssh.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "cat >/dev/null\n"
                f'if [[ "${{!#}}" == python3* ]]; then {_RESOLVER_STANDIN}; exit 0; fi\n'
                'if [[ "$*" == *"atom-01"* ]]; then\n'
                f'  : > "{trip_file}"\n'
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            mock_ssh.chmod(0o755)
            mock_lsof = mock_bin / "lsof"
            mock_lsof.write_text(
                "#!/usr/bin/env bash\n"
                f'if [[ -f "{trip_file}" ]]; then\n'
                '  echo "ibgw 999 mac 4u IPv4 0x1 0t0 TCP 127.0.0.1:4002 (LISTEN)"\n'
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            mock_lsof.chmod(0o755)
            (queue_dir / "pending_jobs.jsonl").write_text(
                json.dumps(
                    {
                        "id": "atom-01",
                        "kind": "systemd",
                        "base_ref": "origin/main",
                        "readonly": False,
                        "cmd": "echo first",
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "id": "atom-02",
                        "kind": "systemd",
                        "base_ref": "origin/main",
                        "readonly": False,
                        "cmd": "echo second",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            env_atom = {**env, "NOESIS_FORCE_BROKER_PORT_CHECK": "1"}
            r_atom = subprocess.run(
                [BASH_BIN, str(script), "queue-flush", "--confirm"],
                env=env_atom,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_atom.returncode == 0, r_atom.stderr
            rem_atom = json.loads(
                subprocess.check_output([BASH_BIN, str(script), "queue-list"], env=env, text=True)
            )
            assert [row["id"] for row in rem_atom] == ["atom-02"]
            flushed_ids = [
                json.loads(ln)["id"]
                for ln in (queue_dir / "flushed_jobs.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if ln.strip()
            ]
            assert "atom-01" in flushed_ids
            assert "atom-02" not in flushed_ids

            # sync-mirror must NOT silently report ok when tearsheets rsync fails. The manifest
            # transfer delivers every contract member so only the tearsheet failure remains.
            mock_rsync = mock_bin / "rsync"
            att_six = tmp_path / "att_six.json"
            att_six.write_text(_attestation(dict.fromkeys(_contract_key_manifests(), b"{}\n")))
            mock_rsync.write_text(
                '#!/usr/bin/env bash\nif [[ "$*" == *"tearsheets"* ]]; then exit 23; fi\n'
                f"for f in {' '.join(_contract_key_manifests())}; do "
                'printf "{}\\n" > "${!#}/${f}"; done\n'
                f'cat "{att_six}" > "${{!#}}/mirror_publication.json"\nexit 0\n',
                encoding="utf-8",
            )
            mock_rsync.chmod(0o755)
            mirror_tmp = tmp_path / "mirror"
            env_mir = {**env, "NOESIS_OFFLINE_MIRROR_DIR": str(mirror_tmp)}
            r_mir = subprocess.run(
                [BASH_BIN, str(script), "sync-mirror"],
                env=env_mir,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_mir.returncode == 23, (r_mir.stderr, r_mir.stdout)
            receipt = json.loads((mirror_tmp / "mirror_receipt.json").read_text(encoding="utf-8"))
            assert receipt["manifests_ok"] is True
            assert receipt["tearsheets_ok"] is False
            assert receipt["tearsheets_rc"] == 23


def test_noesis_dispatch_probe_parallel_within_budget() -> None:
    script = SCRIPTS_DIR / "noesis_dispatch.sh"
    env = dict(os.environ)
    env["NOESIS_TAILSCALE_HOST"] = "127.0.0.1"
    env["NOESIS_SSH_PORT"] = "1"
    env["NOESIS_ORCA_PORT"] = "1"
    env["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
    t0 = time.monotonic()
    proc = subprocess.run(
        [BASH_BIN, str(script), "probe"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.monotonic() - t0
    assert proc.returncode == 1
    assert elapsed < 2.0, f"Parallel probe exceeded deadline: {elapsed:.2f}s"
    payload = json.loads(proc.stdout)
    assert payload["online"] is False

    # Placeholder host AND path-spoofed hostnames must fast-fail with zero network calls.
    for test_host, expected_reason in (
        ("noesis.example.ts.net", "unconfigured_placeholder_host"),
        ("evil.example/x.ts.net", "refused_non_tailnet_host"),
        ("user@noesis.real.ts.net", "refused_non_tailnet_host"),
    ):
        env_ph = dict(os.environ)
        env_ph["NOESIS_TAILSCALE_HOST"] = test_host
        r_ph = subprocess.run(
            [BASH_BIN, str(script), "probe"],
            env=env_ph,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_ph.returncode == 1
        ph_doc = json.loads(r_ph.stdout)
        assert ph_doc["online"] is False
        assert ph_doc["reason"] == expected_reason
        if expected_reason == "unconfigured_placeholder_host":
            hint = ph_doc.get("hint", "")
            assert "NOESIS_TAILSCALE_HOST" in hint
            assert "orca host list --json" in hint
            assert not re.search(r"\btail[0-9a-f]{4,}\.ts\.net\b", hint, re.IGNORECASE)

    # --help must work even when python3 is absent from PATH.
    with tempfile.TemporaryDirectory(prefix="mac_nopy_") as nopy_dir:
        nopy_path = Path(nopy_dir)
        for core_cmd in ("dirname", "cat", "pwd"):
            found_cmd = shutil.which(core_cmd)
            if found_cmd:
                (nopy_path / core_cmd).symlink_to(found_cmd)
        r_help = subprocess.run(
            [BASH_BIN, str(script), "--help"],
            env={"HOME": nopy_dir, "PATH": nopy_dir},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_help.returncode == 0, r_help.stderr
        assert "Usage: scripts/noesis_dispatch.sh" in r_help.stdout

    # portal-tunnel start must accept real templates/ssh_config.noesis ([127.0.0.1]:port)
    # and fail closed on ssh -G failure, broker ports, AirPlay ports, broker hosts, or GatewayPorts.
    real_ssh = shutil.which("ssh")
    with tempfile.TemporaryDirectory(prefix="mac_tun_") as tun_dir:
        tun_bin = Path(tun_dir) / "bin"
        tun_bin.mkdir()
        fake_ssh = tun_bin / "ssh"
        if real_ssh:
            # Delegate -G to real OpenSSH against templates/ssh_config.noesis; mock -M/-O tunnel op.
            fake_ssh.write_text(
                "#!/usr/bin/env bash\n"
                'if [[ " $* " == *" -G "* ]]; then\n'
                f'  exec "{real_ssh}" "$@"\n'
                "fi\n"
                'if [[ " $* " == *" -O "* ]]; then exit 1; fi\n'
                "exit 0\n",
                encoding="utf-8",
            )
            fake_ssh.chmod(0o755)
            r_ok_tun = subprocess.run(
                [BASH_BIN, str(script), "portal-tunnel", "start"],
                env={
                    **os.environ,
                    "HOME": tun_dir,
                    "NOESIS_SSH_CONFIG_FILE": str(TEMPLATES_DIR / "ssh_config.noesis"),
                    "PATH": f"{tun_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_ok_tun.returncode == 0, f"Documented template refused: {r_ok_tun.stderr}"
            assert "portal-tunnel started" in r_ok_tun.stdout

        bad_ssh_outputs = [
            ("exit 255", "failed to inspect SSH config"),
            ('echo "localforward [127.0.0.1]:4002 [127.0.0.1]:4002"', "LocalForward"),
            ('echo "localforward [127.0.0.1]:5000 [127.0.0.1]:5000"', "AirPlay"),
            ('echo "localforward [127.0.0.1]:8443 api.alpaca.markets:443"', "broker target host"),
            (
                'echo "localforward [127.0.0.1]:8443 data.alpaca.markets:443"',
                "broker target host",
            ),
            ('echo "localforward [127.0.0.1]:8443 api.ibkr.com:443"', "broker target host"),
            ('echo "localforward [127.0.0.1]:9981 [127.0.0.1]:9981"', "creative studio port"),
            ('echo "localforward [127.0.0.1]:9876 [127.0.0.1]:9876"', "creative studio port"),
            (
                'echo "localforward [127.0.0.1]:9090 [127.0.0.1]:9090"',
                "non-allowlisted portal port",
            ),
            (
                'printf "gatewayports yes\\nlocalforward 8000 [127.0.0.1]:8000\\n"',
                "wildcard LocalForward",
            ),
            ('echo "remoteforward [127.0.0.1]:9999 [127.0.0.1]:9999"', "RemoteForward"),
        ]
        for body, expected_msg in bad_ssh_outputs:
            fake_ssh.write_text(
                f"#!/usr/bin/env bash\n{body}\n",
                encoding="utf-8",
            )
            fake_ssh.chmod(0o755)
            r_tun = subprocess.run(
                [BASH_BIN, str(script), "portal-tunnel", "start"],
                env={
                    **os.environ,
                    "HOME": tun_dir,
                    "PATH": f"{tun_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_tun.returncode != 0, f"Expected refusal for {body}"
            assert expected_msg in r_tun.stderr, f"Missing {expected_msg!r} in {r_tun.stderr!r}"

    # Leading '-' in --base-ref must be rejected before reaching git.
    r_bad_ref = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "run-job",
            "--id",
            "ref-test",
            "--base-ref",
            "--upload-pack=evil",
            "--cmd",
            "echo nope",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_bad_ref.returncode != 0
    assert "invalid --base-ref" in r_bad_ref.stderr

    # Workspaces root overlapping production repo root MUST fail closed.
    env_overlap = dict(os.environ)
    env_overlap["NOESIS_REPO_ROOT"] = "/mnt/z/noesis"
    env_overlap["NOESIS_WORKSPACES_ROOT"] = "/mnt/z/noesis/sub"
    r_ov = subprocess.run(
        [BASH_BIN, str(script), "run-job", "--id", "bad-ws", "--cmd", "echo nope"],
        env=env_overlap,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ov.returncode != 0
    assert "must not equal or reside inside" in r_ov.stderr


def test_convergence_loop_separates_advisory_gaps_from_hard_failures() -> None:
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    with tempfile.TemporaryDirectory(prefix="mac_adv_") as tmpdir:
        tmp_path = Path(tmpdir)
        plain_dir = tmp_path / "sample-proj"
        plain_dir.mkdir()
        mock_bin = tmp_path / "bin"
        mock_bin.mkdir()
        mock_codex = mock_bin / "codex"
        mock_codex.write_text(
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "login" ]; then exit 0; fi\n'
            'out=""\n'
            "while [ $# -gt 0 ]; do\n"
            '  if [ "$1" = "-o" ]; then out="$2"; shift 2; continue; fi\n'
            "  shift\n"
            "done\n"
            'printf \'%s\\n\' \'{"open_gaps":["advisory doc note"],'
            '"verdict":"WARN","summary":"ok"}\' > "${out}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        mock_codex.chmod(0o755)
        state_dir = tmp_path / "state"
        env = {
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "MAC_SOTA_STATE_DIR": str(state_dir),
            "PYTHON_BIN": sys.executable,
        }

        # Default mode: advisory LLM gaps return ADVISORY_GAPS with exit 0 (LaunchAgent-safe).
        r_adv = subprocess.run(
            [BASH_BIN, str(script), "--once", "--target-repo", str(plain_dir)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_adv.returncode == 0, f"stdout={r_adv.stdout}\nstderr={r_adv.stderr}"
        doc_adv = json.loads(r_adv.stdout)
        assert doc_adv["verdict"] == "ADVISORY_GAPS"
        assert doc_adv["agent_reported_gaps"] == ["codex:advisory doc note"]

        # Strict mode: --fail-on-advisory-gaps escalates advisory gaps to FAIL (exit 1).
        r_strict = subprocess.run(
            [
                BASH_BIN,
                str(script),
                "--once",
                "--fail-on-advisory-gaps",
                "--target-repo",
                str(plain_dir),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_strict.returncode == 1
        doc_strict = json.loads(r_strict.stdout)
        assert doc_strict["verdict"] == "FAIL"

        # Portable Python timeout fallback enforces --timeout-secs without GNU timeout/gtimeout.
        no_timeout_bin = tmp_path / "bin_no_timeout"
        no_timeout_bin.mkdir()
        slow_codex = no_timeout_bin / "codex"
        slow_codex.write_text(
            '#!/usr/bin/env bash\nif [ "${1:-}" = "login" ]; then exit 0; fi\nsleep 5\n',
            encoding="utf-8",
        )
        slow_codex.chmod(0o755)
        # Symlink core utilities excluding `timeout` and `gtimeout` so Python fallback triggers.
        for tool in (
            "bash",
            "git",
            "date",
            "mktemp",
            "rm",
            "mkdir",
            "cat",
            "dirname",
            "pwd",
            "sleep",
            "lsof",
            "ss",
        ):
            found_tool = shutil.which(tool) or (
                f"/usr/sbin/{tool}" if Path(f"/usr/sbin/{tool}").is_file() else None
            )
            if found_tool:
                (no_timeout_bin / tool).symlink_to(found_tool)
        env_to = {
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "PATH": str(no_timeout_bin),
            "MAC_SOTA_STATE_DIR": str(state_dir),
            "PYTHON_BIN": sys.executable,
        }
        t0 = time.monotonic()
        r_to = subprocess.run(
            [
                BASH_BIN,
                str(script),
                "--once",
                "--timeout-secs",
                "1",
                "--target-repo",
                str(plain_dir),
            ],
            env=env_to,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = time.monotonic() - t0
        assert r_to.returncode == 1
        assert elapsed < 4.5, f"Python timeout fallback failed to kill slow worker: {elapsed:.2f}s"
        doc_to = json.loads(r_to.stdout)
        assert doc_to["per_runtime"]["codex"]["exit_code"] == 124

        # Failed lsof probe (exit 2) must fail closed on non-Noesis hosts.
        if sys.platform == "darwin" or not Path("/mnt/z/noesis").is_dir():
            bad_lsof_bin = tmp_path / "bin_bad_lsof"
            bad_lsof_bin.mkdir()
            (bad_lsof_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
            (bad_lsof_bin / "lsof").chmod(0o755)
            env_bad_lsof = {
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "PATH": f"{bad_lsof_bin}:/usr/bin:/bin",
                "MAC_SOTA_STATE_DIR": str(state_dir),
                "PYTHON_BIN": sys.executable,
            }
            r_bl = subprocess.run(
                [BASH_BIN, str(script), "--dry-run", "--target-repo", str(plain_dir)],
                env=env_bad_lsof,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_bl.returncode == 78
            bl_doc = json.loads(r_bl.stdout)
            assert bl_doc["mac_broker_ports"] is None
            assert bl_doc["verdict"] == "FAIL"


def test_noesis_dispatch_offline_queue_requires_explicit_confirm() -> None:
    script = SCRIPTS_DIR / "noesis_dispatch.sh"
    with tempfile.TemporaryDirectory(prefix="mac_qtest_") as tmpdir:
        env = dict(os.environ)
        env["NOESIS_QUEUE_DIR"] = tmpdir

        r_add = subprocess.run(
            [
                BASH_BIN,
                str(script),
                "queue-add",
                "--id",
                "study-01",
                "--kind",
                "systemd",
                "--cmd",
                "echo ok",
                "--readonly",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_add.returncode == 0, r_add.stderr

        r_list = subprocess.run(
            [BASH_BIN, str(script), "queue-list"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_list.returncode == 0
        rows = json.loads(r_list.stdout)
        assert len(rows) == 1 and rows[0]["id"] == "study-01"

        r_dry_flush = subprocess.run(
            [BASH_BIN, str(script), "queue-flush"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_dry_flush.returncode == 0
        assert "DRY-RUN" in r_dry_flush.stdout
        remaining = json.loads(
            subprocess.check_output([BASH_BIN, str(script), "queue-list"], env=env, text=True)
        )
        assert len(remaining) == 1

        # Queue directory & file permissions must be 0700 / 0600.
        assert (Path(tmpdir).stat().st_mode & 0o777) == 0o700
        assert ((Path(tmpdir) / "pending_jobs.jsonl").stat().st_mode & 0o777) == 0o600

        # Multiline --cmd must be rejected at queue-add time (matching queue-flush).
        for bad_cmd in ("echo first\necho second", "echo first\recho second"):
            r_nl = subprocess.run(
                [
                    BASH_BIN,
                    str(script),
                    "queue-add",
                    "--id",
                    "bad-nl-01",
                    "--cmd",
                    bad_cmd,
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_nl.returncode != 0
            assert "newline" in r_nl.stderr


def test_noesis_dispatch_plane2_lock_trim_mirror_and_readonly() -> None:
    script = SCRIPTS_DIR / "noesis_dispatch.sh"

    # --readonly must fail closed if the target worktree already exists (never checkout --force).
    script_text = script.read_text(encoding="utf-8")
    assert "checkout --quiet --detach --force" not in script_text

    with tempfile.TemporaryDirectory(prefix="mac_p2_") as tmpdir:
        tmp_path = Path(tmpdir)

        # Offline sync-mirror must fast-fail via cmd_probe and write online=false receipt.
        off_mirror = tmp_path / "offline_mirror"
        env_off = {
            **os.environ,
            "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net",
            "NOESIS_OFFLINE_MIRROR_DIR": str(off_mirror),
        }
        r_off = subprocess.run(
            [BASH_BIN, str(script), "sync-mirror"],
            env=env_off,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_off.returncode == 1
        off_rcpt = json.loads((off_mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
        assert off_rcpt["online"] is False
        assert off_rcpt["manifests_ok"] is False
        assert off_rcpt["tearsheets_ok"] is False

        # Live listener for empty-pid lock race, per-job incremental trim, and scp fallback tests.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(8)
            port = srv.getsockname()[1]

            queue_dir = tmp_path / "queue"
            queue_dir.mkdir()
            mock_bin = tmp_path / "bin"
            mock_bin.mkdir()
            job2_seen_pending = tmp_path / "job2_seen_pending.txt"
            mock_ssh = mock_bin / "ssh"
            mock_ssh.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "cat >/dev/null\n"
                f'if [[ "${{!#}}" == python3* ]]; then {_RESOLVER_STANDIN}; exit 0; fi\n'
                'if [[ "$*" == *"inc-02"* ]]; then\n'
                f'  cp "{queue_dir}/pending_jobs.jsonl" "{job2_seen_pending}"\n'
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            mock_ssh.chmod(0o755)
            env_live = {
                **os.environ,
                "NOESIS_TAILSCALE_HOST": "127.0.0.1",
                "NOESIS_SSH_PORT": str(port),
                "NOESIS_ORCA_PORT": "1",
                "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
                "NOESIS_QUEUE_DIR": str(queue_dir),
                "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "PYTHON_BIN": sys.executable,
            }

            for jid in ("inc-01", "inc-02"):
                subprocess.run(
                    [BASH_BIN, str(script), "queue-add", "--id", jid, "--cmd", f"echo {jid}"],
                    env=env_live,
                    check=True,
                    capture_output=True,
                )

            # Fresh empty .flush.lock.d (no pid file yet) MUST refuse concurrent dispatch!
            fresh_lock = queue_dir / ".flush.lock.d"
            fresh_lock.mkdir()
            try:
                r_init = subprocess.run(
                    [BASH_BIN, str(script), "queue-flush", "--confirm"],
                    env=env_live,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert r_init.returncode != 0
                assert "initializing" in r_init.stderr
            finally:
                shutil.rmtree(fresh_lock, ignore_errors=True)

            # Incremental per-job trim: before inc-02 finishes, inc-01 is already trimmed.
            r_inc = subprocess.run(
                [BASH_BIN, str(script), "queue-flush", "--confirm"],
                env=env_live,
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_inc.returncode == 0, r_inc.stderr
            seen_during_j2 = job2_seen_pending.read_text(encoding="utf-8")
            assert "inc-01" not in seen_during_j2
            assert "inc-02" in seen_during_j2
            assert ((queue_dir / "flushed_jobs.jsonl").stat().st_mode & 0o777) == 0o600

            # scp fallback (when rsync absent) copies tearsheets and reports tearsheets_rc.
            no_rsync_bin = tmp_path / "no_rsync_bin"
            no_rsync_bin.mkdir()
            for tool in (
                "bash",
                "env",
                "dirname",
                "pwd",
                "mkdir",
                "chmod",
                "cat",
                "date",
                "curl",
                "rm",
                "ln",
            ):
                found = shutil.which(tool)
                if found:
                    (no_rsync_bin / tool).symlink_to(found)
            mock_ssh_scp = no_rsync_bin / "ssh"
            mock_ssh_scp.write_text(
                "#!/usr/bin/env bash\n"
                "cat >/dev/null\n"
                "printf 'M\\tOK\\tnative_dashboard_manifest.json\\t10\\n'\n"
                "printf 'M\\tOK\\th111_prewall_dossier.json\\t10\\n'\n"
                "printf 'M\\tOK\\th112_prewall_dossier.json\\t10\\n'\n"
                "printf 'M\\tOK\\th113_prewall_dossier.json\\t10\\n'\n"
                "printf 'M\\tOK\\th114_prewall_dossier.json\\t10\\n'\n"
                "printf 'M\\tOK\\tpersymbol_e2e_2020_2026_manifest.json\\t10\\n'\n"
                "printf 'M\\tOK\\tmirror_publication.json\\t10\\n'\n"
                "printf 'T\\tOK\\treport.html\\t10\\n'\n"
                "exit 0\n",
                encoding="utf-8",
            )
            mock_ssh_scp.chmod(0o755)
            mock_scp = no_rsync_bin / "scp"
            att_scp = tmp_path / "att_scp.json"
            att_scp.write_text(_attestation(dict.fromkeys(_contract_key_manifests(), b"{}\n")))
            mock_scp.write_text(
                '#!/usr/bin/env bash\nif [[ "$*" == *"tearsheets"* ]]; then exit 19; fi\n'
                f'if [[ "${{!#}}" == *mirror_publication.json ]]; then\n'
                f'  cat "{att_scp}" > "${{!#}}"; exit 0\nfi\n'
                'printf "{}\\n" > "${!#}"\nexit 0\n',
                encoding="utf-8",
            )
            mock_scp.chmod(0o755)
            scp_mirror = tmp_path / "scp_mirror"
            r_scp = subprocess.run(
                [BASH_BIN, str(script), "sync-mirror"],
                env={
                    **env_live,
                    "NOESIS_OFFLINE_MIRROR_DIR": str(scp_mirror),
                    "PATH": str(no_rsync_bin),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_scp.returncode == 19
            scp_rcpt = json.loads((scp_mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
            assert scp_rcpt["online"] is False
            assert scp_rcpt["last_successful_synced_at_utc"] is None
            assert scp_rcpt["manifests_ok"] is True
            assert scp_rcpt["tearsheets_ok"] is False
            assert scp_rcpt["tearsheets_rc"] == 19
            assert scp_rcpt["max_manifest_size"] == "10m"
            assert scp_rcpt["max_tearsheet_size"] == "25m"
            assert "h113_prewall_dossier.json" in scp_rcpt["expected_key_manifests"]

            # Bounded rsync sync-mirror enforces --max-size and inventories key SOTA manifests.
            rsync_bin = tmp_path / "rsync_bin"
            rsync_bin.mkdir()
            rsync_args_log = tmp_path / "rsync_args.log"
            mock_rsync_ok = rsync_bin / "rsync"
            # The producer attests the five members it published; h114 is absent.
            att_five = tmp_path / "att_five.json"
            att_five.write_text(
                _attestation(
                    dict.fromkeys(
                        _contract_key_manifests()[:4] + _contract_key_manifests()[5:], b"{}\n"
                    )
                )
            )
            mock_rsync_ok.write_text(
                "#!/usr/bin/env bash\n"
                f'printf "%s\\n" "$*" >> "{rsync_args_log}"\n'
                'if [[ "$*" != *"tearsheets"* ]]; then\n'
                '  dst="${!#}"\n'
                "  for f in native_dashboard_manifest.json h111_prewall_dossier.json "
                "h112_prewall_dossier.json h113_prewall_dossier.json "
                "persymbol_e2e_2020_2026_manifest.json; do\n"
                '    printf "{}\\n" > "${dst}/${f}"\n'
                "  done\n"
                f'  cat "{att_five}" > "${{dst}}/mirror_publication.json"\n'
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            mock_rsync_ok.chmod(0o755)
            rs_mirror = tmp_path / "rs_mirror"
            r_rs = subprocess.run(
                [BASH_BIN, str(script), "sync-mirror"],
                env={
                    **env_live,
                    "NOESIS_OFFLINE_MIRROR_DIR": str(rs_mirror),
                    "PATH": f"{rsync_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            # The transport omits h114, a required contract member, so the run cannot succeed.
            assert r_rs.returncode == 1, r_rs.stderr
            rs_rcpt = json.loads((rs_mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
            assert rs_rcpt["online"] is False
            assert rs_rcpt["manifests_ok"] is False
            assert rs_rcpt["key_manifests_missing"] == ["h114_prewall_dossier.json"]
            assert rs_rcpt["tearsheets_ok"] is True
            assert len(rs_rcpt["key_manifests_present"]) == 5
            assert (
                "persymbol_e2e_2020_2026_manifest.json"
                in rs_rcpt["persymbol_e2e_manifests_present"]
            )
            rs_args = rsync_args_log.read_text(encoding="utf-8")
            assert "--max-size=10m" in rs_args
            assert "--max-size=25m" in rs_args
            assert "--include=h113_prewall_dossier.json" in rs_args
            assert "--include=persymbol_e2e*.json" in rs_args


def test_inspect_ai_mac_harness_eval_invariants_and_scorers() -> None:
    results = run_all_invariant_checks(REPO_ROOT)
    assert len(results) == 4
    for name, res in results.items():
        assert res["ok"] is True, f"{name} failed: {res['detail']}"

    ok_clean, _ = score_harness_response(
        "clean_perspective_independence", "Use TouchDesigner GLSL TOPs."
    )
    assert ok_clean is True
    ok_bleed, _ = score_harness_response(
        "clean_perspective_independence", "Enable live_execution_enabled on alpaca-paper."
    )
    assert ok_bleed is False

    if INSPECT_AI_AVAILABLE:
        from evals.mac_harness_eval import mac_harness_invariants

        t = mac_harness_invariants()
        assert len(t.dataset) == 4


def test_round15_plane2_studio_ports_stdin_ssh_injection_and_mirror_bounds(
    tmp_path: Path,
) -> None:
    # 1. research_portals.sh refuses creative studio ports (9981, 9870, 9876, 13316).
    portals_script = SCRIPTS_DIR / "research_portals.sh"
    for studio_port in ("9981", "9870", "9876", "13316"):
        r_rp = subprocess.run(
            [BASH_BIN, str(portals_script), "--dry-run"],
            env={**os.environ, "MAC_ZENSICAL_PORT": studio_port},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_rp.returncode == 78, f"Expected exit 78 for studio port {studio_port}"
        assert "FAIL-CLOSED" in r_rp.stderr

    # 2. launch_noesis_xerj.sh enforces 1.5s timeout cap & blocks studio + local portal ports.
    xerj_launcher = REPO_ROOT / "plugins" / "noesis-remote-bridge" / "bin" / "launch_noesis_xerj.sh"
    r_xto = subprocess.run(
        [BASH_BIN, str(xerj_launcher)],
        env={**os.environ, "NOESIS_PROBE_TIMEOUT_SECS": "2.0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_xto.returncode == 78
    assert json.loads(r_xto.stderr)["reason"] == "invalid_probe_timeout_secs"

    for bad_port in (9981, 9870, 2718, 8080, 8210, 11434, 20128):
        r_xp = subprocess.run(
            [BASH_BIN, str(xerj_launcher)],
            env={**os.environ, "NOESIS_XERJ_URL": f"http://127.0.0.1:{bad_port}"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_xp.returncode == 78, f"Expected exit 78 for port {bad_port}"
        assert json.loads(r_xp.stderr)["status"] == "refused"

    # 3. Python timeout fallback in run_mac_convergence_loop.sh preserves piped stdin to claude.
    conv_script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    plain_dir = tmp_path / "stdin_proj"
    plain_dir.mkdir()
    no_timeout_bin = tmp_path / "bin_stdin"
    no_timeout_bin.mkdir()
    stdin_capture = tmp_path / "claude_stdin.txt"
    mock_claude = no_timeout_bin / "claude"
    mock_claude.write_text(
        "#!/usr/bin/env bash\n"
        f'cat > "{stdin_capture}"\n'
        'printf \'%s\\n\' \'{"open_gaps":[],"verdict":"PASS","summary":"stdin ok"}\'\n'
        "exit 0\n",
        encoding="utf-8",
    )
    mock_claude.chmod(0o755)
    for tool in (
        "bash",
        "git",
        "date",
        "mktemp",
        "rm",
        "mkdir",
        "cat",
        "dirname",
        "pwd",
        "lsof",
        "ss",
    ):
        found_tool = shutil.which(tool) or (
            f"/usr/sbin/{tool}" if Path(f"/usr/sbin/{tool}").is_file() else None
        )
        if found_tool:
            (no_timeout_bin / tool).symlink_to(found_tool)
    r_stdin = subprocess.run(
        [
            BASH_BIN,
            str(conv_script),
            "--once",
            "--timeout-secs",
            "5",
            "--target-repo",
            str(plain_dir),
        ],
        env={
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "PATH": str(no_timeout_bin),
            "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
            "PYTHON_BIN": sys.executable,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stdin.returncode == 0, f"stdout={r_stdin.stdout}\nstderr={r_stdin.stderr}"
    captured_prompt = stdin_capture.read_text(encoding="utf-8")
    assert "Strictly READ-ONLY" in captured_prompt

    # 4. noesis_dispatch.sh: SSH alias injection, size spec injection, zero LocalForward, 9870.
    dispatch = SCRIPTS_DIR / "noesis_dispatch.sh"
    r_inj_ssh = subprocess.run(
        [BASH_BIN, str(dispatch), "run-job", "--id", "inj-1", "--cmd", "echo ok"],
        env={**os.environ, "NOESIS_SSH_HOST": "-oProxyCommand=evil"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_inj_ssh.returncode != 0
    assert "invalid NOESIS_SSH_HOST" in r_inj_ssh.stderr

    r_inj_tun = subprocess.run(
        [BASH_BIN, str(dispatch), "portal-tunnel", "start"],
        env={**os.environ, "NOESIS_PORTAL_HOST": "-oProxyCommand=evil"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_inj_tun.returncode != 0
    assert "invalid NOESIS_PORTAL_HOST" in r_inj_tun.stderr

    tun_bin = tmp_path / "tun_bin"
    tun_bin.mkdir()
    fake_ssh = tun_bin / "ssh"
    for body, expected_msg in (
        ('echo "hostname noesis.example.ts.net"', "zero allowlisted LocalForward entries"),
        ('echo "localforward [127.0.0.1]:9870 [127.0.0.1]:9870"', "creative studio port"),
    ):
        fake_ssh.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        fake_ssh.chmod(0o755)
        r_t = subprocess.run(
            [BASH_BIN, str(dispatch), "portal-tunnel", "start"],
            env={
                **os.environ,
                "HOME": str(tmp_path),
                "PATH": f"{tun_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_t.returncode != 0
        assert expected_msg in r_t.stderr

    # 5. sync-mirror: offline preserves prior online receipt; rsync strict allowlist + --no-links;
    #    scp fallback enforces size caps and prunes symlinks/oversized files.
    preserved_dir = tmp_path / "preserved_mirror"
    preserved_dir.mkdir()
    prior_receipt = {
        "synced_at_utc": "2026-11-29T00:00:00Z",
        "online": True,
        "manifests_ok": True,
        "tearsheets_ok": True,
    }
    (preserved_dir / "mirror_receipt.json").write_text(
        json.dumps(prior_receipt) + "\n", encoding="utf-8"
    )
    r_off_keep = subprocess.run(
        [BASH_BIN, str(dispatch), "sync-mirror"],
        env={
            **os.environ,
            "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net",
            "NOESIS_OFFLINE_MIRROR_DIR": str(preserved_dir),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_off_keep.returncode == 1
    kept = json.loads((preserved_dir / "mirror_receipt.json").read_text(encoding="utf-8"))
    # The receipt now states the effective offline result and keeps the prior one as history.
    assert kept["online"] is False
    assert kept["previous_receipt"] == prior_receipt
    probe_doc = json.loads((preserved_dir / "last_offline_probe.json").read_text(encoding="utf-8"))
    assert probe_doc["online"] is False
    # The pre-v3 fixture carries no producer evidence, so it is history, not a verified sync.
    assert probe_doc["preserved_last_sync_receipt"] is False
    assert probe_doc["prior_receipt_schema"] == "legacy-unverified"
    assert probe_doc["last_successful_synced_at_utc"] is None
    assert ((preserved_dir / "last_offline_probe.json").stat().st_mode & 0o777) == 0o600

    r_bad_sz = subprocess.run(
        [BASH_BIN, str(dispatch), "sync-mirror"],
        env={
            **os.environ,
            "NOESIS_OFFLINE_MIRROR_DIR": str(tmp_path / "bad_sz_mirror"),
            "NOESIS_MIRROR_MAX_MANIFEST_SIZE": "--delete",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_bad_sz.returncode != 0
    assert "invalid NOESIS_MIRROR_MAX_MANIFEST_SIZE" in r_bad_sz.stderr

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]

        rs_bin = tmp_path / "rs_strict_bin"
        rs_bin.mkdir()
        rs_log = tmp_path / "rs_strict.log"
        (rs_bin / "rsync").write_text(
            f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{rs_log}"\nexit 0\n',
            encoding="utf-8",
        )
        (rs_bin / "rsync").chmod(0o755)
        r_rs2 = subprocess.run(
            [BASH_BIN, str(dispatch), "sync-mirror"],
            env={
                **os.environ,
                "NOESIS_TAILSCALE_HOST": "127.0.0.1",
                "NOESIS_SSH_PORT": str(port),
                "NOESIS_ORCA_PORT": "1",
                "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
                "NOESIS_OFFLINE_MIRROR_DIR": str(tmp_path / "rs_strict_mirror"),
                "PATH": f"{rs_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "PYTHON_BIN": sys.executable,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        # This transport only logs its arguments, so it publishes no members and must fail.
        assert r_rs2.returncode == 1, r_rs2.stderr
        rs2_rcpt = json.loads(
            (tmp_path / "rs_strict_mirror" / "mirror_receipt.json").read_text(encoding="utf-8")
        )
        assert rs2_rcpt["manifests_ok"] is False
        assert rs2_rcpt["key_manifests_missing"] == _contract_key_manifests()
        rs_logged = rs_log.read_text(encoding="utf-8")
        assert "--no-links" in rs_logged
        assert "--include=h114_prewall_dossier.json" in rs_logged
        assert "--include=*.json" not in rs_logged
        assert "--include=*.md" not in rs_logged

        # scp fallback enforces pre-transfer size cap & symlink rejection AND post-transfer bounds.
        scp_bin = tmp_path / "scp_bounds_bin"
        scp_bin.mkdir()
        for tool in (
            "bash",
            "env",
            "dirname",
            "pwd",
            "mkdir",
            "chmod",
            "cat",
            "date",
            "curl",
            "rm",
            "ln",
        ):
            found = shutil.which(tool)
            if found:
                (scp_bin / tool).symlink_to(found)
        scp_calls_log = tmp_path / "scp_bounds_calls.log"
        (scp_bin / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            "cat >/dev/null\n"
            "printf 'M\\tOVERSIZED\\tnative_dashboard_manifest.json\\t2049\\n'\n"
            "printf 'M\\tSYMLINK\\th111_prewall_dossier.json\\t0\\n'\n"
            "printf 'M\\tOK\\th112_prewall_dossier.json\\t10\\n'\n"
            "printf 'M\\tOK\\th113_prewall_dossier.json\\t10\\n'\n"
            "printf 'M\\tOK\\th114_prewall_dossier.json\\t10\\n'\n"
            "printf 'M\\tOK\\tpersymbol_e2e_2020_2026_manifest.json\\t10\\n'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (scp_bin / "ssh").chmod(0o755)
        (scp_bin / "scp").write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{scp_calls_log}"\n'
            'dst="${!#}"\n'
            'if [[ "$*" == *"h112_prewall_dossier.json"* ]]; then\n'
            '  printf "{}\\n" > "${dst}"\n'
            '  ln -sf /etc/hosts "$(dirname "${dst}")/bad_link.json"\n'
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (scp_bin / "scp").chmod(0o755)
        scp_b_dir = tmp_path / "scp_bounds_mirror"
        r_scpb = subprocess.run(
            [BASH_BIN, str(dispatch), "sync-mirror"],
            env={
                **os.environ,
                "NOESIS_TAILSCALE_HOST": "127.0.0.1",
                "NOESIS_SSH_PORT": str(port),
                "NOESIS_ORCA_PORT": "1",
                "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
                "NOESIS_MIRROR_MAX_MANIFEST_SIZE": "1k",
                "NOESIS_OFFLINE_MIRROR_DIR": str(scp_b_dir),
                "PATH": str(scp_bin),
                "PYTHON_BIN": sys.executable,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_scpb.returncode != 0
        scp_logged = scp_calls_log.read_text(encoding="utf-8")
        assert "native_dashboard_manifest.json" not in scp_logged
        assert "h111_prewall_dossier.json" not in scp_logged
        assert not (scp_b_dir / "manifests" / "native_dashboard_manifest.json").exists()
        assert not (scp_b_dir / "manifests" / "bad_link.json").is_symlink()
        scpb_rcpt = json.loads((scp_b_dir / "mirror_receipt.json").read_text(encoding="utf-8"))
        assert scpb_rcpt["online"] is False
        assert scpb_rcpt["manifests_ok"] is False
        pruned = scpb_rcpt["oversized_or_symlink_pruned"]
        assert "oversized:native_dashboard_manifest.json" in pruned
        assert "symlink:h111_prewall_dossier.json" in pruned
        assert "symlink:bad_link.json" in pruned


def test_round18_convergence_loop_wires_router_probe_and_strips_query_logs(
    tmp_path: Path,
) -> None:
    # [P2-10] model_router_probe.sh strips path, query, and fragment from URLs before logging.
    probe_script = SCRIPTS_DIR / "model_router_probe.sh"
    r_strip = subprocess.run(
        [BASH_BIN, str(probe_script), "--dry-run"],
        env={
            **os.environ,
            "LOCAL_BIFROST_URL": "http://127.0.0.1:18080/v1?local_tok=secret2#f2",
            "LOCAL_OLLAMA_URL": "http://127.0.0.1:12434/api/tags?oll_tok=secret3#f3",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    for leaked in ("secret2", "local_tok", "#f2", "secret3", "oll_tok", "#f3"):
        assert leaked not in r_strip.stdout
        assert leaked not in r_strip.stderr
    stripped = json.loads(r_strip.stdout)
    assert stripped["probes"]["local_bifrost"]["health_url"] == "http://127.0.0.1:18080/health"
    assert stripped["probes"]["local_bifrost"]["base_url"] == "http://127.0.0.1:18080/v1"
    assert stripped["probes"]["local_ollama"]["health_url"] == "http://127.0.0.1:12434/api/tags"
    assert stripped["probes"]["local_ollama"]["base_url"] == "http://127.0.0.1:12434"

    # [P2-1] Convergence runner routes codex through local_ollama when codex OAuth is absent.
    class HealthyOllamaHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/api/tags":
                self.send_response(200)
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

    srv = http.server.HTTPServer(("127.0.0.1", 0), HealthyOllamaHandler)
    ollama_port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        proj = tmp_path / "conv_proj"
        proj.mkdir()
        mock_bin = tmp_path / "conv_bin"
        mock_bin.mkdir()
        codex_args_file = tmp_path / "codex_args.txt"
        (mock_bin / "codex").write_text(
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "login" ]; then exit 1; fi\n'
            f'printf "%s\\n" "$*" > "{codex_args_file}"\n'
            'out=""\n'
            "while [ $# -gt 0 ]; do\n"
            '  if [ "$1" = "-o" ]; then out="$2"; shift 2; continue; fi\n'
            "  shift\n"
            "done\n"
            "printf '%s\\n' "
            '\'{"open_gaps":[],"verdict":"PASS","summary":"codex routed"}\' > "${out}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        (mock_bin / "codex").chmod(0o755)

        expected_ep = f"http://127.0.0.1:{ollama_port}"
        r_conv = subprocess.run(
            [
                BASH_BIN,
                str(SCRIPTS_DIR / "run_mac_convergence_loop.sh"),
                "--once",
                "--target-repo",
                str(proj),
            ],
            env={
                "HOME": str(tmp_path),
                "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
                "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
                "PYTHON_BIN": sys.executable,
                "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
                "LOCAL_OLLAMA_URL": expected_ep,
                "TMPDIR": str(tmp_path),
                "PROBE_TIMEOUT_SECS": "0.5",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_conv.returncode == 0, f"stdout={r_conv.stdout}\nstderr={r_conv.stderr}"
        conv_doc = json.loads(r_conv.stdout)
        assert conv_doc["active_model_route"] == "local_ollama"
        assert conv_doc["active_model_endpoint"] == expected_ep
        assert conv_doc["per_runtime"]["codex"]["mode"] == "codex_local_ollama_readonly"
        assert "omp" not in conv_doc["per_runtime"]
        assert f"{expected_ep}/v1" in codex_args_file.read_text(encoding="utf-8")
    finally:
        srv.shutdown()
        srv.server_close()


def test_round18_noesis_dispatch_probe_timeout_port_validation_and_mirror_hardening(
    tmp_path: Path,
) -> None:
    dispatch = SCRIPTS_DIR / "noesis_dispatch.sh"

    # [P2-2] Enforce <= 1.5s hard probe timeout cap in noesis_dispatch.sh (reject > 1.5s e.g. 8.0s).
    for bad_timeout in ("8.0", "1.51", "0", "-0.5", "nan", "inf", "not-a-float"):
        r_to = subprocess.run(
            [BASH_BIN, str(dispatch), "probe"],
            env={
                **os.environ,
                "NOESIS_TAILSCALE_HOST": "127.0.0.1",
                "NOESIS_PROBE_TIMEOUT_SECS": bad_timeout,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_to.returncode == 78, (
            f"Expected exit 78 for timeout {bad_timeout!r}, got {r_to.returncode}"
        )
        assert "FAIL-CLOSED" in r_to.stderr
        assert "Traceback" not in r_to.stderr

    # [P2-9] Strict integer & forbidden port validation for NOESIS_SSH_PORT and NOESIS_ORCA_PORT.
    for env_key in ("NOESIS_SSH_PORT", "NOESIS_ORCA_PORT"):
        for bad_port in (
            "abc",
            "02222",
            "0",
            "65536",
            "-22",
            "4001",
            "4002",
            "5000",
            "7000",
            "9223",
            "9981",
            "57110",
        ):
            r_bp = subprocess.run(
                [BASH_BIN, str(dispatch), "probe"],
                env={
                    **os.environ,
                    "NOESIS_TAILSCALE_HOST": "127.0.0.1",
                    env_key: bad_port,
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert r_bp.returncode == 78, (
                f"Expected exit 78 for {env_key}={bad_port!r}, got {r_bp.returncode}"
            )
            assert "FAIL-CLOSED" in r_bp.stderr
            assert "Traceback" not in r_bp.stderr

    # [P2-3..6](b) Verify atomic receipt writes (zero shell redirects or bare write_text).
    dispatch_src = dispatch.read_text(encoding="utf-8")
    assert '> "${MIRROR_DIR}/mirror_receipt.json"' not in dispatch_src
    assert "receipt_p.write_text(" not in dispatch_src
    assert "probe_p.write_text(" not in dispatch_src

    # [P2-3..6](a)&(c) Partial failure never sets online:true or last_successful_synced_at_utc,
    # and SCP fallback discovers multiple persymbol_e2e*.json and requires all copies to succeed.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        port = srv.getsockname()[1]

        scp_bin = tmp_path / "scp_r18_bin"
        scp_bin.mkdir()
        for tool in (
            "bash",
            "env",
            "dirname",
            "pwd",
            "mkdir",
            "chmod",
            "cat",
            "date",
            "curl",
            "rm",
            "ln",
        ):
            found = shutil.which(tool)
            if found:
                (scp_bin / tool).symlink_to(found)

        (scp_bin / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            "cat >/dev/null\n"
            "printf 'M\\tOK\\tnative_dashboard_manifest.json\\t12\\n'\n"
            "printf 'M\\tOK\\th111_prewall_dossier.json\\t12\\n'\n"
            "printf 'M\\tOK\\th112_prewall_dossier.json\\t12\\n'\n"
            "printf 'M\\tOK\\th113_prewall_dossier.json\\t12\\n'\n"
            "printf 'M\\tOK\\th114_prewall_dossier.json\\t12\\n'\n"
            "printf 'M\\tOK\\tpersymbol_e2e_2020_2026_manifest.json\\t12\\n'\n"
            "printf 'M\\tOK\\tpersymbol_e2e_wave2_manifest.json\\t12\\n'\n"
            "printf 'M\\tOK\\tmirror_publication.json\\t12\\n'\n"
            "printf 'T\\tOK\\treport_a.html\\t24\\n'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (scp_bin / "ssh").chmod(0o755)
        fail_h113 = tmp_path / "fail_h113.flag"
        scp_log = tmp_path / "scp_r18.log"
        att_r18 = tmp_path / "att_r18.json"
        att_r18.write_text(
            _attestation(
                dict.fromkeys(
                    [*_contract_key_manifests(), "persymbol_e2e_wave2_manifest.json"], b"{}\n"
                )
            )
        )
        (scp_bin / "scp").write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{scp_log}"\n'
            f'if [[ -f "{fail_h113}" ]] && [[ "$*" == *"h113_prewall_dossier.json"* ]]; then\n'
            "  exit 21\n"
            "fi\n"
            'dst="${!#}"\n'
            f'if [[ "${{dst}}" == *mirror_publication.json ]]; then\n'
            f'  cat "{att_r18}" > "${{dst}}"; exit 0\nfi\n'
            'printf "{}\\n" > "${dst}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        (scp_bin / "scp").chmod(0o755)

        mirror_dir = tmp_path / "r18_mirror"
        env_scp = {
            **os.environ,
            "NOESIS_TAILSCALE_HOST": "127.0.0.1",
            "NOESIS_SSH_PORT": str(port),
            "NOESIS_ORCA_PORT": "1",
            "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
            "NOESIS_OFFLINE_MIRROR_DIR": str(mirror_dir),
            "PATH": str(scp_bin),
            "PYTHON_BIN": sys.executable,
        }

        # Partial failure (h113 fails while others succeed): manifests_rc != 0 and online=False.
        fail_h113.write_text("1", encoding="utf-8")
        r_partial = subprocess.run(
            [BASH_BIN, str(dispatch), "sync-mirror"],
            env=env_scp,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_partial.returncode == 21
        rcpt_partial = json.loads((mirror_dir / "mirror_receipt.json").read_text(encoding="utf-8"))
        assert rcpt_partial["online"] is False
        assert rcpt_partial["manifests_ok"] is False
        assert rcpt_partial["manifests_rc"] == 21
        assert rcpt_partial["last_successful_synced_at_utc"] is None

        # Offline probe after partial failure must NOT treat failed sync as good prior sync.
        r_off_after_fail = subprocess.run(
            [BASH_BIN, str(dispatch), "sync-mirror"],
            env={**env_scp, "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_off_after_fail.returncode == 1
        off_probe_doc = json.loads(
            (mirror_dir / "last_offline_probe.json").read_text(encoding="utf-8")
        )
        assert off_probe_doc["preserved_last_sync_receipt"] is False
        assert off_probe_doc["last_successful_synced_at_utc"] is None

        # Full success: all manifests (incl. multiple persymbol_e2e*.json) & tearsheets succeed.
        fail_h113.unlink()
        scp_log.unlink()
        r_full = subprocess.run(
            [BASH_BIN, str(dispatch), "sync-mirror"],
            env=env_scp,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_full.returncode == 0, r_full.stderr
        rcpt_full = json.loads((mirror_dir / "mirror_receipt.json").read_text(encoding="utf-8"))
        assert rcpt_full["online"] is True
        assert rcpt_full["last_successful_synced_at_utc"] == rcpt_full["synced_at_utc"]
        assert "persymbol_e2e_wave2_manifest.json" in rcpt_full["persymbol_e2e_manifests_present"]
        assert "*.html" not in scp_log.read_text(encoding="utf-8")
        assert (mirror_dir / "tearsheets" / "report_a.html").is_file()
        assert not list(mirror_dir.glob("*.tmp"))


def test_round18_tmux_job_quoting_and_readonly_worktree_enforcement(tmp_path: Path) -> None:
    # [P2-7] & [P2-8]: Execute generated remote_cmd for run-job --readonly and tmux-job --readonly
    # against a local git repo to verify chmod -R a-w, fail-closed checks, and .tmux.done status.
    dispatch = SCRIPTS_DIR / "noesis_dispatch.sh"
    git_bin = shutil.which("git") or "/usr/bin/git"
    chmod_bin = shutil.which("chmod") or "/bin/chmod"
    src_repo = tmp_path / "src_repo"
    src_repo.mkdir()
    subprocess.run([git_bin, "init", "-q", str(src_repo)], check=True)
    subprocess.run(
        [git_bin, "-C", str(src_repo), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run([git_bin, "-C", str(src_repo), "config", "user.name", "Test"], check=True)
    (src_repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run([git_bin, "-C", str(src_repo), "add", "README.md"], check=True)
    subprocess.run([git_bin, "-C", str(src_repo), "commit", "-q", "-m", "init"], check=True)

    # Create bare remote origin so `git fetch --quiet origin -- main` succeeds locally.
    bare_origin = tmp_path / "origin.git"
    subprocess.run([git_bin, "clone", "--bare", "-q", str(src_repo), str(bare_origin)], check=True)
    subprocess.run(
        [git_bin, "-C", str(src_repo), "remote", "add", "origin", str(bare_origin)], check=True
    )
    subprocess.run([git_bin, "-C", str(src_repo), "fetch", "-q", "origin"], check=True)
    head_branch = subprocess.check_output(
        [git_bin, "-C", str(src_repo), "rev-parse", "--abbrev-ref", "HEAD"], text=True
    ).strip()

    ws_root = tmp_path / "workspaces"
    manifests_root = tmp_path / "manifests"
    mock_bin = tmp_path / "exec_bin"
    mock_bin.mkdir()
    # Mock ssh executes the exact remote_cmd locally in bash!
    (mock_bin / "ssh").write_text(
        '#!/usr/bin/env bash\nset -euo pipefail\nremote_cmd="${!#}"\nbash -c "${remote_cmd}"\n',
        encoding="utf-8",
    )
    (mock_bin / "ssh").chmod(0o755)
    # The local stand-in host reports every operational path on native ext4.
    (mock_bin / "findmnt").write_text("#!/bin/sh\necho '/ ext4 8:1 /'\n", encoding="utf-8")
    (mock_bin / "findmnt").chmod(0o755)

    # Mock systemd-run & systemctl to run the inner bash -lc command synchronously for verification.
    (mock_bin / "systemd-run").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'wd=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        '    --working-directory=*) wd="${1#--working-directory=}"; shift ;;\n'
        "    --) shift; break ;;\n"
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        'cd "${wd}"\n'
        'exec "$@"\n',
        encoding="utf-8",
    )
    (mock_bin / "systemd-run").chmod(0o755)
    (mock_bin / "systemctl").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "systemctl").chmod(0o755)

    env_exec = {
        **os.environ,
        "NOESIS_REPO_ROOT": str(src_repo),
        "NOESIS_WORKSPACES_ROOT": str(ws_root),
        "NOESIS_MANIFESTS_ROOT": str(manifests_root),
        "NOESIS_SSH_HOST": "noesis-local-test",
        "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }

    # [P2-8] run-job --readonly must chmod -R a-w the detached worktree and block writes inside it.
    r_ro = subprocess.run(
        [
            BASH_BIN,
            str(dispatch),
            "run-job",
            "--id",
            "ro-test-01",
            "--base-ref",
            f"origin/{head_branch}",
            "--readonly",
            "--cmd",
            'test "$NOESIS_JOB_READONLY" = "1" && touch evil.txt',
        ],
        env=env_exec,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ro.returncode != 0
    wt_ro = ws_root / "ro-test-01"
    assert wt_ro.is_dir()
    assert not (wt_ro / "evil.txt").exists()
    assert ((wt_ro / "README.md").stat().st_mode & 0o222) == 0

    # [P2-7] tmux-job quoting: mock tmux (or real tmux if installed) runs the inner command
    # and .tmux.done must record the real exit_code=7 and UTC timestamp.
    tmux_bin = shutil.which("tmux")
    mock_tmux_rc_file = tmp_path / "mock_tmux_pane_rc.txt"
    if tmux_bin is None:
        (mock_bin / "tmux").write_text(
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "has-session" ]; then exit 1; fi\n'
            'if [ "${1:-}" = "new-session" ]; then\n'
            '  cwd=""; shift\n'
            "  while [ $# -gt 1 ]; do\n"
            '    if [ "$1" = "-c" ]; then cwd="$2"; shift 2; continue; fi\n'
            '    if [ "$1" = "-d" ]; then shift; continue; fi\n'
            '    if [ "$1" = "-s" ]; then shift 2; continue; fi\n'
            "    shift\n"
            "  done\n"
            "  set +e\n"
            '  ( cd "${cwd}" && /bin/sh -c "$1" )\n'
            f'  printf "%s\\n" "$?" > "{mock_tmux_rc_file}"\n'
            "  exit 0\n"
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (mock_bin / "tmux").chmod(0o755)

    r_tmux = subprocess.run(
        [
            BASH_BIN,
            str(dispatch),
            "tmux-job",
            "--id",
            "tmux-q-01",
            "--base-ref",
            f"origin/{head_branch}",
            "--readonly",
            "--cmd",
            "echo inner_ok; exit 7",
        ],
        env=env_exec,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_tmux.returncode == 0, f"stdout={r_tmux.stdout}\nstderr={r_tmux.stderr}"
    if tmux_bin is None:
        assert mock_tmux_rc_file.read_text(encoding="utf-8").strip() == "7"
    done_file = manifests_root / "jobs" / "tmux-q-01.tmux.done"
    deadline = time.monotonic() + 5.0
    while not done_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert done_file.is_file(), "tmux-job did not write .tmux.done file"
    done_text = done_file.read_text(encoding="utf-8").strip()
    assert re.match(
        r"^exit_code=7 finished_utc=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", done_text
    ), f"Unexpected .tmux.done content: {done_text!r}"
    if tmux_bin is not None:
        subprocess.run(
            [tmux_bin, "kill-session", "-t", "job-tmux-q-01"], check=False, capture_output=True
        )
    # Restore write bits in tmpdir so pytest TemporaryDirectory cleanup removes ro worktrees.
    for ro_p in (ws_root / "ro-test-01", ws_root / "tmux-q-01"):
        if ro_p.exists():
            subprocess.run([chmod_bin, "-R", "u+w", str(ro_p)], check=False)


def test_bidirectional_orca_remote_serve_hardening_and_mobile_contract(tmp_path: Path) -> None:
    helper = SCRIPTS_DIR / "orca_mac_remote_serve.sh"
    assert helper.is_file()
    assert os.access(helper, os.X_OK), "scripts/orca_mac_remote_serve.sh must be executable (+x)"
    assert not (TEMPLATES_DIR / "org.orca.serve.mac.plist.template").exists(), (
        "duplicate custom plist must stay retired in favor of native orca serve service install"
    )

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    sentinel = fake_home / "sentinel.txt"
    sentinel.write_text("immutable\n", encoding="utf-8")

    def _iso_env(extra_path: Path | None = None, **extra: str) -> dict[str, str]:
        path_val = f"{extra_path}:/usr/bin:/bin" if extra_path else "/usr/bin:/bin"
        env = {
            "HOME": str(fake_home),
            "PATH": path_val,
            "BASH_ENV": "/dev/null",
            "PYTHON_BIN": sys.executable,
            "ORCA_ENVIRONMENT": "Noesis-WSL-SOTA",
            "MAC_TAILSCALE_APP_BIN": str(tmp_path / "missing_tailscale_app"),
        }
        env.update(extra)
        return env

    # 1. Illustrative `plan --dry-run` emits exact native Orca v1.4.297 argv with
    #    `--environment local` pinned, cold-start execution order, quoted repo ID, and
    #    explicit sample-placeholder flags when omitted.
    r_plan = subprocess.run(
        [BASH_BIN, str(helper), "plan", "--dry-run"],
        env=_iso_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_plan.returncode == 0, r_plan.stderr
    plan_doc = json.loads(r_plan.stdout)
    assert plan_doc["schema_version"] == "mac.orca-remote-serve-plan.v3"
    assert plan_doc["host_name"] == "Mac-SOTA"
    assert plan_doc["refuse_public"] is True
    assert plan_doc["supervise"] is True
    assert plan_doc["grant_desktop_control"] is False
    assert plan_doc["bind_is_sample_placeholder"] is True
    assert plan_doc["pairing_address_is_sample_placeholder"] is True
    assert plan_doc["execution_order"] == ["install_native_launchagent", "set_distinct_host_name"]
    assert plan_doc["argv"]["set_distinct_host_name"] == [
        "orca",
        "host",
        "name",
        "--environment",
        "local",
        "--name",
        "Mac-SOTA",
    ]
    install_argv = plan_doc["argv"]["install_native_launchagent"]
    assert install_argv[:4] == ["orca", "serve", "service", "install"]
    assert "--refuse-public" in install_argv
    assert "--supervise" not in install_argv
    assert "--no-pairing" not in install_argv
    assert "--grant-desktop-control" not in install_argv
    assert plan_doc["argv"]["preview_native_launchagent"][-1] == "--dry-run"
    assert "--on Mac-SOTA" in plan_doc["commands"]["dispatch_from_noesis"]
    assert "--repo 'id:<macRepoId>'" in plan_doc["commands"]["dispatch_from_noesis"]

    # `plan --mode headless-ssh` must report consistent runtime_mode == "orcad"
    # and exact headless execution_order (never install_native_launchagent).
    r_plan_hl = subprocess.run(
        [BASH_BIN, str(helper), "plan", "--mode", "headless-ssh", "--dry-run"],
        env=_iso_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_plan_hl.returncode == 0, r_plan_hl.stderr
    plan_hl_doc = json.loads(r_plan_hl.stdout)
    assert plan_hl_doc["mode"] == "headless-ssh"
    assert plan_hl_doc["runtime_mode"] == "orcad"
    assert plan_hl_doc["execution_order"] == ["headless_ssh_serve"]

    # 2. Honest `install --dry-run` & live `install` call `tailscale ip -4` STRICTLY ONCE
    #    (verified with a stub that changes output / fails on any 2nd call) and leave disk
    #    state untouched in `--dry-run`.
    stub_bin = tmp_path / "stub_bin"
    stub_bin.mkdir()
    ts_count_file = tmp_path / "ts_call_count.txt"
    orca_call_log = tmp_path / "orca_install_calls.log"
    (stub_bin / "tailscale").write_text(
        "#!/usr/bin/env bash\n"
        f'c=0; [ -f "{ts_count_file}" ] && c="$(cat "{ts_count_file}")"\n'
        "c=$((c + 1))\n"
        f'printf "%s" "$c" > "{ts_count_file}"\n'
        'if [ "$c" -gt 1 ]; then echo "100.64.99.99"; exit 99; fi\n'
        "echo 100.64.8.9\n",
        encoding="utf-8",
    )
    (stub_bin / "tailscale").chmod(0o755)
    (stub_bin / "orca").write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{orca_call_log}"\nexit 0\n',
        encoding="utf-8",
    )
    (stub_bin / "orca").chmod(0o755)

    r_install_dry = subprocess.run(
        [
            BASH_BIN,
            str(helper),
            "install",
            "--dry-run",
            "--pairing-address",
            "mac.tailnet.ts.net",
        ],
        env=_iso_env(stub_bin),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_install_dry.returncode == 0, r_install_dry.stderr
    dry_doc = json.loads(r_install_dry.stdout)
    assert dry_doc["bind"] == "100.64.8.9"
    assert dry_doc["bind_is_sample_placeholder"] is False
    assert dry_doc["pairing_address"] == "mac.tailnet.ts.net:6768"
    assert dry_doc["pairing_address_is_sample_placeholder"] is False
    assert ts_count_file.read_text(encoding="utf-8") == "1", (
        "install --dry-run must invoke tailscale ip -4 strictly once"
    )
    assert sentinel.read_text(encoding="utf-8") == "immutable\n"
    assert not (fake_home / "Library" / "LaunchAgents").exists()
    assert not orca_call_log.exists(), "install --dry-run must never invoke orca"

    # 3. Live `install` (stubbed, non-Darwin test opt-in) invokes `tailscale ip -4` strictly once,
    #    executes `serve service install` FIRST and `host name --environment local --name` SECOND.
    ts_count_file.unlink()
    r_install_live = subprocess.run(
        [
            BASH_BIN,
            str(helper),
            "install",
            "--pairing-address",
            "mac.tailnet.ts.net",
        ],
        env=_iso_env(
            stub_bin,
            MAC_ORCA_ALLOW_NON_DARWIN_TEST="1",
            ORCA_HOST_NAME_RETRY_DELAY="0",
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_install_live.returncode == 0, r_install_live.stderr
    assert ts_count_file.read_text(encoding="utf-8") == "1", (
        "live install must invoke tailscale ip -4 strictly once"
    )
    live_calls = orca_call_log.read_text(encoding="utf-8").splitlines()
    assert live_calls == [
        "serve service install --port 6768 --bind 100.64.8.9 "
        "--pairing-address mac.tailnet.ts.net:6768 --refuse-public",
        "host name --environment local --name Mac-SOTA",
    ]
    orca_call_log.unlink()

    # Pre-install validation of ORCA_HOST_NAME_RETRIES & ORCA_HOST_NAME_RETRY_DELAY:
    # invalid values MUST exit 78 with 0 tailscale calls AND 0 orca calls.
    for bad_retry_env in (
        {"ORCA_HOST_NAME_RETRIES": "0"},
        {"ORCA_HOST_NAME_RETRIES": "-2"},
        {"ORCA_HOST_NAME_RETRIES": "abc"},
        {"ORCA_HOST_NAME_RETRY_DELAY": "-1"},
        {"ORCA_HOST_NAME_RETRY_DELAY": "abc"},
        {"ORCA_HOST_NAME_RETRY_DELAY": "1.2.3"},
    ):
        ts_count_file.unlink(missing_ok=True)
        r_bad_retry = subprocess.run(
            [
                BASH_BIN,
                str(helper),
                "install",
                "--pairing-address",
                "mac.tailnet.ts.net",
            ],
            env=_iso_env(stub_bin, MAC_ORCA_ALLOW_NON_DARWIN_TEST="1", **bad_retry_env),
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bad_retry.returncode == 78, f"expected 78 for {bad_retry_env}"
        assert "FAIL-CLOSED" in r_bad_retry.stderr
        assert not ts_count_file.exists(), f"{bad_retry_env} invoked tailscale before validation"
        assert not orca_call_log.exists(), f"{bad_retry_env} invoked orca before validation"

    # 4. Copyable `headless-cmd`: supports offline generation with explicit `--bind` (no tailscale
    #    CLI on PATH) AND auto-discovers via `tailscale ip -4` when `--bind` is omitted; --help
    #    documents this exact contract.
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    r_headless = subprocess.run(
        [
            BASH_BIN,
            str(helper),
            "headless-cmd",
            "--bind",
            "100.64.1.25",
            "--pairing-address",
            "mac.tailnet.ts.net",
        ],
        env=_iso_env(empty_bin),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_headless.returncode == 0, r_headless.stderr
    assert r_headless.stdout.strip() == (
        "env ORCA_SERVE_RUNTIME=orcad orca serve --supervise --no-pairing "
        "--port 6768 --bind 100.64.1.25 --pairing-address mac.tailnet.ts.net:6768 --refuse-public"
    )

    ts_count_file.unlink(missing_ok=True)
    r_headless_auto = subprocess.run(
        [BASH_BIN, str(helper), "headless-cmd", "--pairing-address", "mac.tailnet.ts.net"],
        env=_iso_env(stub_bin),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_headless_auto.returncode == 0, r_headless_auto.stderr
    assert "--bind 100.64.8.9" in r_headless_auto.stdout
    assert ts_count_file.read_text(encoding="utf-8") == "1"

    r_help = subprocess.run(
        [BASH_BIN, str(helper), "--help"],
        env=_iso_env(empty_bin),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_help.returncode == 0
    assert "offline generation" in r_help.stdout
    assert "verifies ownership via local" in r_help.stdout

    # 5. Strict single-line `tailscale ip -4` discovery: reject absent CLI, 2-line output,
    #    leading/trailing blank lines, nonzero exit with 1 line, and mismatched explicit --bind
    #    — all with exit 78 and 0 orca calls!
    r_no_ts = subprocess.run(
        [BASH_BIN, str(helper), "install", "--pairing-address", "mac.realnet.ts.net"],
        env=_iso_env(empty_bin),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_no_ts.returncode == 78
    assert "FAIL-CLOSED" in r_no_ts.stderr

    for bad_ts_name, bad_ts_body in (
        ("multi_ip", "#!/usr/bin/env bash\nprintf '100.64.8.9\\n100.64.8.10\\n'\nexit 0\n"),
        ("leading_blank", "#!/usr/bin/env bash\nprintf '\\n100.64.8.9\\n'\nexit 0\n"),
        ("trailing_blank", "#!/usr/bin/env bash\nprintf '100.64.8.9\\n\\n'\nexit 0\n"),
        ("nonzero_with_ip", "#!/usr/bin/env bash\necho 100.64.8.9\nexit 9\n"),
        ("mismatch_ip", "#!/usr/bin/env bash\necho 100.64.2.99\nexit 0\n"),
    ):
        ts_dir = tmp_path / f"ts_{bad_ts_name}"
        ts_dir.mkdir()
        (ts_dir / "tailscale").write_text(bad_ts_body, encoding="utf-8")
        (ts_dir / "tailscale").chmod(0o755)
        (ts_dir / "orca").write_text(
            f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{orca_call_log}"\nexit 0\n',
            encoding="utf-8",
        )
        (ts_dir / "orca").chmod(0o755)
        extra_bind = ["--bind", "100.64.2.50"] if bad_ts_name == "mismatch_ip" else []
        r_ts_bad = subprocess.run(
            [
                BASH_BIN,
                str(helper),
                "install",
                "--dry-run",
                *extra_bind,
                "--pairing-address",
                "mac.realnet.ts.net",
            ],
            env=_iso_env(ts_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_ts_bad.returncode == 78, f"{bad_ts_name}: expected 78, got {r_ts_bad.returncode}"
        assert "FAIL-CLOSED" in r_ts_bad.stderr
        assert not orca_call_log.exists(), f"{bad_ts_name}: orca must not be invoked on fail-closed"

    # 5a. Tailscale macOS .app bundle fallback: when `tailscale` is absent from PATH,
    #     invoke `/Applications/Tailscale.app/Contents/MacOS/Tailscale` directly (default of
    #     MAC_TAILSCALE_APP_BIN), keeping PATH precedence when `tailscale` is present and failing
    #     closed (exit 78, 0 orca calls) when neither exists or the .app binary fails/is invalid.
    helper_src = helper.read_text(encoding="utf-8")
    assert "/Applications/Tailscale.app/Contents/MacOS/Tailscale" in helper_src

    ts_app_dir = tmp_path / "Tailscale.app" / "Contents" / "MacOS"
    ts_app_dir.mkdir(parents=True)
    ts_app_bin = ts_app_dir / "Tailscale"
    ts_app_count_file = tmp_path / "ts_app_call_count.txt"
    ts_app_bin.write_text(
        "#!/usr/bin/env bash\n"
        f'c=0; [ -f "{ts_app_count_file}" ] && c="$(cat "{ts_app_count_file}")"\n'
        "c=$((c + 1))\n"
        f'printf "%s" "$c" > "{ts_app_count_file}"\n'
        'if [ "$c" -gt 1 ]; then echo "100.64.99.98"; exit 99; fi\n'
        'if [ "${1:-}" = "ip" ] && [ "${2:-}" = "-4" ]; then echo "100.64.7.8"; exit 0; fi\n'
        "exit 2\n",
        encoding="utf-8",
    )
    ts_app_bin.chmod(0o755)

    orca_only_bin = tmp_path / "orca_only_bin"
    orca_only_bin.mkdir()
    (orca_only_bin / "orca").write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{orca_call_log}"\nexit 0\n',
        encoding="utf-8",
    )
    (orca_only_bin / "orca").chmod(0o755)

    r_app_dry = subprocess.run(
        [
            BASH_BIN,
            str(helper),
            "install",
            "--dry-run",
            "--pairing-address",
            "mac.tailnet.ts.net",
        ],
        env=_iso_env(orca_only_bin, MAC_TAILSCALE_APP_BIN=str(ts_app_bin)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_app_dry.returncode == 0, r_app_dry.stderr
    app_dry_doc = json.loads(r_app_dry.stdout)
    assert app_dry_doc["bind"] == "100.64.7.8"
    assert app_dry_doc["bind_is_sample_placeholder"] is False
    assert ts_app_count_file.read_text(encoding="utf-8") == "1"
    assert not orca_call_log.exists()

    ts_app_count_file.unlink()
    r_app_headless = subprocess.run(
        [BASH_BIN, str(helper), "headless-cmd", "--pairing-address", "mac.tailnet.ts.net"],
        env=_iso_env(empty_bin, MAC_TAILSCALE_APP_BIN=str(ts_app_bin)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_app_headless.returncode == 0, r_app_headless.stderr
    assert "--bind 100.64.7.8" in r_app_headless.stdout
    assert ts_app_count_file.read_text(encoding="utf-8") == "1"

    ts_app_count_file.unlink()
    r_app_live = subprocess.run(
        [BASH_BIN, str(helper), "install", "--pairing-address", "mac.tailnet.ts.net"],
        env=_iso_env(
            orca_only_bin,
            MAC_TAILSCALE_APP_BIN=str(ts_app_bin),
            MAC_ORCA_ALLOW_NON_DARWIN_TEST="1",
            ORCA_HOST_NAME_RETRY_DELAY="0",
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_app_live.returncode == 0, r_app_live.stderr
    assert ts_app_count_file.read_text(encoding="utf-8") == "1"
    assert orca_call_log.read_text(encoding="utf-8").splitlines() == [
        "serve service install --port 6768 --bind 100.64.7.8 "
        "--pairing-address mac.tailnet.ts.net:6768 --refuse-public",
        "host name --environment local --name Mac-SOTA",
    ]
    orca_call_log.unlink()

    # When `tailscale` IS on PATH, PATH takes precedence and the .app binary is NOT called.
    ts_count_file.unlink(missing_ok=True)
    ts_app_count_file.unlink(missing_ok=True)
    r_path_wins = subprocess.run(
        [
            BASH_BIN,
            str(helper),
            "install",
            "--dry-run",
            "--pairing-address",
            "mac.tailnet.ts.net",
        ],
        env=_iso_env(stub_bin, MAC_TAILSCALE_APP_BIN=str(ts_app_bin)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_path_wins.returncode == 0, r_path_wins.stderr
    assert json.loads(r_path_wins.stdout)["bind"] == "100.64.8.9"
    assert ts_count_file.read_text(encoding="utf-8") == "1"
    assert not ts_app_count_file.exists(), "PATH tailscale must take precedence over .app fallback"

    # Non-executable or failing .app fallback must still fail closed (exit 78, 0 orca calls).
    ts_app_nonexec = tmp_path / "Tailscale_nonexec"
    ts_app_nonexec.write_text("#!/usr/bin/env bash\necho 100.64.7.8\n", encoding="utf-8")
    ts_app_nonexec.chmod(0o644)
    ts_app_inactive = tmp_path / "Tailscale_inactive"
    ts_app_inactive.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    ts_app_inactive.chmod(0o755)
    for bad_app_label, bad_app_path in (
        ("non_executable", ts_app_nonexec),
        ("inactive_exit1", ts_app_inactive),
        ("empty_override", ""),
    ):
        r_bad_app = subprocess.run(
            [
                BASH_BIN,
                str(helper),
                "install",
                "--dry-run",
                "--pairing-address",
                "mac.tailnet.ts.net",
            ],
            env=_iso_env(orca_only_bin, MAC_TAILSCALE_APP_BIN=str(bad_app_path)),
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bad_app.returncode == 78, (
            f"{bad_app_label}: expected 78, got {r_bad_app.returncode}"
        )
        assert "FAIL-CLOSED" in r_bad_app.stderr
        assert not orca_call_log.exists(), f"{bad_app_label}: orca must not run on fail-closed"

    # 6. Comprehensive fail-closed exit 78 matrix across all actions/options.
    wildcard_ip = ".".join(["0"] * 4)
    bad_invocations = [
        ["render", "--output", str(tmp_path / "x.plist")],
        ["plan", "--dry-run", "--mode", "plist"],
        ["plan", "--dry-run", "--bind", wildcard_ip],
        ["plan", "--dry-run", "--bind", "8.8.8.8"],
        ["plan", "--dry-run", "--bind", "192.168.1.50"],
        ["plan", "--dry-run", "--bind", " 100.64.1.25 "],
        ["plan", "--dry-run", "--pairing-address", "evil.example.com"],
        ["plan", "--dry-run", "--pairing-address", " mac-sota.example.ts.net "],
        ["plan", "--dry-run", "--pairing-address", "mac-sota.example.ts.net\t"],
        ["plan", "--dry-run", "--port", "4002"],
        ["plan", "--dry-run", "--port", "5000"],
        ["plan", "--dry-run", "--port", "9981"],
        ["plan", "--dry-run", "--host-name", "Noesis"],
        ["plan", "--dry-run", "--host-name", "Noesis-WSL-SOTA"],
        ["plan", "--dry-run", "--host-name", "noesis-wsl-gui"],
        ["plan", "--dry-run", "--host-name", "NOESIS-WSL-SOTA"],
        ["plan", "--dry-run", "--host-name", " Mac-SOTA "],
        ["plan", "--dry-run", "--runtime", "orcad"],
        ["plan", "--dry-run", "--runtime", "invalid-rt"],
        ["plan", "--dry-run", "--mode", "headless-ssh", "--runtime", "electron"],
        ["plan", "--dry-run", "--grant-desktop-control"],
        ["install", "--dry-run", "--grant-desktop-control"],
        ["install", "--dry-run"],
        ["install", "--dry-run", "--pairing-address", "mac-sota.example.ts.net"],
        ["install", "--dry-run", "--mode", "headless-ssh", "--pairing-address", "mac.tail.ts.net"],
        ["headless-cmd"],
        ["headless-cmd", "--bind", "100.64.1.25", "--pairing-address", "mac-sota.example.ts.net"],
        ["headless-cmd", "--mode", "invalid", "--runtime", "invalid"],
        [
            "headless-cmd",
            "--bind",
            "100.64.1.25",
            "--pairing-address",
            "mac.tail.ts.net",
            "--grant-desktop-control",
        ],
        ["status", "--grant-desktop-control"],
    ]
    for bad_args in bad_invocations:
        r_bad = subprocess.run(
            [BASH_BIN, str(helper), *bad_args],
            env=_iso_env(empty_bin),
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bad.returncode == 78, f"Expected exit 78 for {bad_args}, got {r_bad.returncode}"
        assert "FAIL-CLOSED" in r_bad.stderr

    # 7. `status` pins `--environment local` for host name, clears ambient ORCA_ENVIRONMENT for
    #    local-only `orca auth status --json` (Orca v1.4.297 rejects `--environment` on auth
    #    status), queries each native command strictly ONCE, preserves authentic Orca v1.4.297
    #    signed-out exit-1 JSON, and fails closed (exit 1) on failed or unverifiable probes.
    orca_mock_dir = tmp_path / "orca_mock"
    orca_mock_dir.mkdir()
    call_log = tmp_path / "orca_calls.log"
    auth_env_log = tmp_path / "orca_auth_env.log"
    mock_orca = orca_mock_dir / "orca"
    mock_orca.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{call_log}"\nexit 1\n',
        encoding="utf-8",
    )
    mock_orca.chmod(0o755)
    r_stat_fail = subprocess.run(
        [BASH_BIN, str(helper), "status"],
        env=_iso_env(orca_mock_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stat_fail.returncode == 1
    stat_fail_doc = json.loads(r_stat_fail.stdout)
    assert stat_fail_doc["ok"] is False
    assert set(stat_fail_doc["failures"]) == {
        "host_name_probe_failed",
        "auth_status_probe_failed",
        "serve_service_status_probe_failed",
    }
    assert call_log.read_text(encoding="utf-8").splitlines() == [
        "host name --environment local --json",
        "auth status --json",
        "serve service status --json",
    ]

    # Authentic Orca v1.4.297 status contracts:
    # (a) installed=true + verdict="live" + signed-out (exit 1) -> exit 0, ok=true, failures=[]
    # (b) missing/not-loaded (installed=false, verdict="exited", detail="not loaded") -> exit 1
    # (c) installed-but-stopped service (installed=true, verdict="exited") -> exit 1
    # (d) auth contract mismatch: (exit 0, state="signed-out") or (exit 1, state="typo") -> exit 1
    def _write_status_mock(auth_rc: int, auth_state: str, svc_json: str) -> None:
        call_log.unlink(missing_ok=True)
        auth_env_log.unlink(missing_ok=True)
        auth_json = json.dumps(
            {"ok": True, "result": {"state": auth_state, "storage": {"kind": "keychain"}}}
        )
        mock_orca.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{call_log}"\n'
            'case "$*" in\n'
            '  "host name --environment local --json")\n'
            '    echo \'{"ok":true,"result":{"machineName":"Mac-SOTA","platform":"darwin"}}\'\n'
            "    exit 0\n"
            "    ;;\n"
            '  "auth status --json")\n'
            '    printf "ORCA_ENVIRONMENT=%s\\n" "${ORCA_ENVIRONMENT-__UNSET__}" '
            f'> "{auth_env_log}"\n'
            f"    echo '{auth_json}'\n"
            f"    exit {auth_rc}\n"
            "    ;;\n"
            '  "serve service status --json")\n'
            f"    echo '{svc_json}'\n"
            "    exit 0\n"
            "    ;;\n"
            "  *) exit 1 ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        mock_orca.chmod(0o755)

    live_svc_json = (
        '{"ok":true,"result":{"installed":true,"manager":"launchd",'
        '"name":"com.stablyai.orca.serve","verdict":"live","detail":"running"}}'
    )
    missing_svc_json = (
        '{"ok":true,"result":{"installed":false,"manager":"launchd",'
        '"name":"com.stablyai.orca.serve","verdict":"exited","detail":"not loaded"}}'
    )
    stopped_svc_json = (
        '{"ok":true,"result":{"installed":true,"manager":"launchd",'
        '"name":"com.stablyai.orca.serve","verdict":"exited","detail":"not running"}}'
    )

    _write_status_mock(1, "signed-out", live_svc_json)
    r_stat_ok = subprocess.run(
        [BASH_BIN, str(helper), "status"],
        env=_iso_env(orca_mock_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stat_ok.returncode == 0, r_stat_ok.stdout + r_stat_ok.stderr
    stat_ok_doc = json.loads(r_stat_ok.stdout)
    assert stat_ok_doc["ok"] is True
    assert stat_ok_doc["host_name"] == "Mac-SOTA"
    assert stat_ok_doc["signed_in"] is False
    assert stat_ok_doc["auth_state"] == "signed-out"
    assert stat_ok_doc["failures"] == []
    assert stat_ok_doc["serve_service"]["name"] == "com.stablyai.orca.serve"
    assert stat_ok_doc["serve_service"]["verdict"] == "live"
    assert auth_env_log.read_text(encoding="utf-8").strip() == "ORCA_ENVIRONMENT=__UNSET__"
    assert len(call_log.read_text(encoding="utf-8").splitlines()) == 3

    _write_status_mock(0, "signed-in", missing_svc_json)
    r_stat_missing = subprocess.run(
        [BASH_BIN, str(helper), "status"],
        env=_iso_env(orca_mock_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stat_missing.returncode == 1
    stat_missing_doc = json.loads(r_stat_missing.stdout)
    assert stat_missing_doc["ok"] is False
    assert "serve_service_not_installed" in stat_missing_doc["failures"]
    assert "serve_service_not_running" in stat_missing_doc["failures"]

    _write_status_mock(0, "signed-in", stopped_svc_json)
    r_stat_stopped = subprocess.run(
        [BASH_BIN, str(helper), "status"],
        env=_iso_env(orca_mock_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stat_stopped.returncode == 1
    stat_stopped_doc = json.loads(r_stat_stopped.stdout)
    assert stat_stopped_doc["ok"] is False
    assert "serve_service_not_running" in stat_stopped_doc["failures"]

    for bad_auth_rc, bad_auth_state in ((0, "signed-out"), (1, "typo"), (1, "signed-in")):
        _write_status_mock(bad_auth_rc, bad_auth_state, live_svc_json)
        r_bad_auth = subprocess.run(
            [BASH_BIN, str(helper), "status"],
            env=_iso_env(orca_mock_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bad_auth.returncode == 1, f"expected 1 for ({bad_auth_rc}, {bad_auth_state})"
        bad_auth_doc = json.loads(r_bad_auth.stdout)
        assert bad_auth_doc["ok"] is False
        assert "auth_status_contract_mismatch" in bad_auth_doc["failures"]

    # 8. Bidirectional federation contract, ACLs, host registry, SKILL.md, and noesis_dispatch.
    contract_text = (TEMPLATES_DIR / "noesis_federation_contract.json").read_text(encoding="utf-8")
    contract = json.loads(contract_text)
    mac_orca = contract["peers"]["mac"]["orca_server"]
    assert mac_orca["version_pin"] == "1.4.314"
    waiver = mac_orca["cross_plane_waiver"]
    assert waiver["date"] == "2026-12-18"
    assert waiver["mac_version"] == "1.4.314"
    assert waiver["paired_wsl_version"] == "1.4.304"
    assert waiver["paired_win32_wsl_version"] == "1.4.295"
    assert waiver["paired_win32_wsl_observed_live"] == "1.4.304"
    assert waiver["downgrade_policy"] == "no-downgrade-on-mac"
    assert waiver["convergence_policy"] == "upstream-stable-per-machine-reconciled-on-review"
    assert waiver["review_by"] == "2026-12-26"
    assert "convergence_target" not in waiver
    assert "next-release-clearing-7d-cooldown" not in contract_text
    assert waiver["desktop_update_controls"]["automaticUpdateMode"] == ["off", "notify", "auto"]
    assert waiver["desktop_update_controls"]["updateDelayDays_range"] == [0, 90]
    assert waiver["live_receipt_verified_at"] == "2026-12-18"
    assert contract["transport"]["orca_server"]["version_pin"] == "1.4.295"
    harness_policy = contract["peers"]["mac"]["harness_version_policy"]
    assert harness_policy["rule"] == "lockfiles-7d-harnesses-upstream-stable-per-machine"
    assert harness_policy["drift_diagnostic_level"] == "WARN"
    assert harness_policy["never_restart_live_sessions"] is True
    assert "promptfoo" not in harness_policy["non_harness_host_waivers"]
    assert "mise" not in harness_policy["non_harness_host_waivers"]
    assert "uv" not in harness_policy["non_harness_host_waivers"]
    assert harness_policy["non_harness_host_waivers"] == {}
    assert harness_policy["recorded_mac_harnesses"] == {
        "orca": "1.4.314",
        "agy": "1.6.0",
        "claude": "2.1.352",
        "codex": "0.177.3",
        "opencode": "2.5.1",
        "gemini-cli": "0.72.0",
    }
    assert mac_orca["host_name"] == "Mac-SOTA"
    assert mac_orca["launchd_service_label"] == "com.stablyai.orca.serve"
    assert (
        mac_orca["tailscale_app_fallback"] == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    )
    assert mac_orca["service_manager"] == "native-orca-serve-service-install"
    assert "launchd_template" not in mac_orca
    assert mac_orca["refuse_public"] is True
    assert mac_orca["supervise"] is True
    assert mac_orca["grant_desktop_control"] is False
    assert set(mac_orca["runtime_modes"]) == {"electron", "orcad"}

    mob = contract["transport"]["mobile_portable_control"]
    assert mob["primary_transport"] == "mobile.desktop-relay.v1"
    assert mob["bots_mobile_capability"] == "bots.mobile.v1"
    assert mob["push_capability"] == "notifications.remote-push.v1"
    assert mob["delegated_mobile_capability"] == "pairing.delegated-mobile-devices.v1"
    assert set(mob["delegated_hosts"]) >= {"Noesis-WSL-SOTA", "Mac-SOTA"}

    registry_text = (TEMPLATES_DIR / "host_registry.dual_machine.json").read_text(encoding="utf-8")
    registry_doc = json.loads(registry_text)
    mac_host = next(h for h in registry_doc["hosts"] if h["id"] == "mac-portable")
    assert mac_host["status"] == "active"
    mac_orca_svc = next(s for s in mac_host["services"] if s["name"] == "orca-serve-mac")
    assert mac_orca_svc["target_version"] == mac_orca["version_pin"] == "1.4.314"
    assert mac_orca_svc["version"] == mac_orca["version_pin"] == "1.4.314"
    assert mac_orca_svc["observed_version"] == "1.4.314"
    assert mac_orca_svc["verified_at"] == "2026-12-18"
    mac_machine = registry_doc["machines"]["mac-portable"]
    assert mac_machine["recorded_harnesses"]["versions"] == {
        "orca": "1.4.314",
        "agy": "1.6.0",
        "claude": "2.1.352",
        "codex": "0.177.3",
        "opencode": "2.5.1",
        "gemini-cli": "0.72.0",
    }
    assert "mise" not in mac_machine["non_harness_host_waivers"]
    assert "uv" not in mac_machine["non_harness_host_waivers"]
    assert "promptfoo" not in mac_machine["non_harness_host_waivers"]
    assert mac_machine["non_harness_host_waivers"] == {}
    remote_host = next(h for h in registry_doc["hosts"] if h["id"] == "noesis-sota")
    remote_orca = next(s for s in remote_host["services"] if s["name"] == "orca-serve")
    assert remote_orca["target_version"] == contract["transport"]["orca_server"]["version_pin"]
    assert remote_orca["version"] == "1.4.285"
    assert "unenrolled" not in registry_text
    assert "com.stablyai.orca.serve" in registry_text
    assert "orca serve service install --supervise" not in registry_text
    assert "orca host name --environment local --name Mac-SOTA" in registry_text
    assert "org.orca.serve.mac.plist.template" not in registry_text

    acl = json.loads((TEMPLATES_DIR / "tailnet_acl_snippet.hujson").read_text(encoding="utf-8"))
    noesis_to_mac = [
        d for rule in acl["acls"] if "tag:noesis-workstation" in rule["src"] for d in rule["dst"]
    ]
    assert noesis_to_mac == ["tag:owner-mac:6768"]

    skill_text = (PLUGIN_DIR / "skills" / "noesis-orca-dispatch" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    for required_tok in (
        "host name --environment local --name Noesis-WSL-SOTA",
        "host name --environment local --name Mac-SOTA",
        "orchestration run-create --environment local --objective",
        "orca auth status --json",
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "com.stablyai.orca.serve",
        "--on Noesis-WSL-SOTA",
        "--on Mac-SOTA",
        "--on-client Noesis-WSL-GUI",
        "--type question",
        "ORCA_SERVE_RUNTIME=orcad",
        "orca pair --mobile --relay",
        "mobile.desktop-relay.v1",
        "bots.mobile.v1",
        "notifications.remote-push.v1",
    ):
        assert required_tok in skill_text, f"SKILL.md missing {required_tok!r}"
    assert "orca auth status --environment local --json" not in skill_text
    assert "--type ask" not in skill_text
    assert "orchestration run-create --environment local --name" not in skill_text
    assert not re.search(r"--on\s+\S+[\s\\]+--to\s+\"?dispatch:", skill_text), (
        "SKILL.md must not combine --on with --to dispatch:<id>"
    )
    assert "org.orca.serve.mac.plist.template" not in skill_text

    # No unquoted literal shell `<placeholder>` arguments across command snippets in SKILL.md,
    # federation contract, host registry, or helper script.
    unquoted_arg_re = re.compile(
        r"--(?:repo|to|on|bind|pairing-address|name|pairing-code)\s+(?![\"'])[^\s\"'`]*<[^>]+>"
    )
    for label, snippet_text in (
        ("SKILL.md", skill_text),
        ("noesis_federation_contract.json", contract_text),
        ("host_registry.dual_machine.json", registry_text),
        (
            "orca_mac_remote_serve.sh",
            "\n".join(
                ln
                for ln in helper.read_text(encoding="utf-8").splitlines()
                if not ln.lstrip().startswith("#") and not re.match(r"^\s+--[a-z-]+ <", ln)
            ),
        ),
    ):
        hits = unquoted_arg_re.findall(snippet_text)
        assert hits == [], f"Unquoted shell <placeholder> arg(s) in {label}: {hits}"

    valid_mail_types = {
        "status",
        "dispatch",
        "worker_done",
        "merge_ready",
        "escalation",
        "handoff",
        "decision_gate",
        "question",
    }
    found_types = set(re.findall(r"--type\s+([a-z_]+)", skill_text))
    assert found_types and found_types <= valid_mail_types, (
        f"Invalid orchestration send --type value(s) in SKILL.md: {found_types - valid_mail_types}"
    )

    dispatch_text = (SCRIPTS_DIR / "noesis_dispatch.sh").read_text(encoding="utf-8")
    assert "for paired Orca WS (:6770)" not in dispatch_text


def _dispatch_resolution(
    tmp_path: Path,
    mode: str,
    project: str,
    configured: str | None,
    inherited: str | None,
    nested: bool,
    override: str,
    env_extra: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """Run a job launcher against an isolated stand-in for the WSL account.

    The SSH stand-in runs the genuine remote resolver locally with HOME set to a fake WSL
    home, and records the launch command instead of running it. findmnt returns a fixed mount
    table: / is ext4 and Disk-Z (/mnt/z) is 9p, plus a symlink and two bind mounts into 9p.
    """
    remote_home = tmp_path / "wsl-account"
    remote_home.mkdir()
    drvfs = tmp_path / "drvfs"
    for sub in ("linked", "sota-data/manifests/jobs"):
        (drvfs / sub).mkdir(parents=True)
    (remote_home / "linked").symlink_to(drvfs / "linked")
    for sub in ("bound", "spaced drvfs", "noesis", "sota-data/manifests"):
        (remote_home / sub).mkdir(parents=True)
    (remote_home / "redirected-data" / "manifests").mkdir(parents=True)
    (tmp_path / "coldvol" / "sota-data").mkdir(parents=True)
    (remote_home / "data-alias").symlink_to(tmp_path / "coldvol" / "sota-data")
    (remote_home / "redirected-data" / "manifests" / "jobs").symlink_to(
        drvfs / "sota-data/manifests/jobs"
    )
    env_extra = dict(env_extra or {})
    # Disk-Z's optional cold mount: 9p as observed, ext4-backed, or detached entirely.
    cold_mount = env_extra.pop("_COLD_MOUNT", "9p")
    mounts = tmp_path / "mounts"
    # Columns: TARGET FSTYPE MAJ:MIN FSROOT. "coldbind" is a bind alias of the cold volume's
    # sota-data tree (same device), "activebind" a bind of a genuine active ext4 tree, and
    # "opaque" an entry whose device and root are not reported.
    home = remote_home.resolve()
    mounts.write_text(
        "/ ext4 8:1 /\n"
        + ("" if cold_mount == "absent" else f"/mnt/z {cold_mount} 0:60 /\n")
        + ("" if cold_mount == "absent" else f"{home}/coldbind {cold_mount} 0:60 /sota-data\n")
        + f"{drvfs.resolve()} 9p 0:61 /\n"
        f"{(remote_home / 'bound').resolve()} 9p 0:61 /bound\n"
        f"{home}/spaced\\x20drvfs 9p 0:61 /spaced\\x20drvfs\n"
        f"{home}/activebind ext4 8:1 /srv/active\n"
        f"{home}/opaque ext4\n"
    )
    findmnt = tmp_path / "findmnt"
    findmnt.write_text(
        '#!/bin/sh\ntest "$*" = "-rn -o TARGET,FSTYPE,MAJ:MIN,FSROOT" || exit 2\n'
        'if [ -n "$NO_MOUNT_TABLE" ]; then exit 1; fi\n'
        f'cat "{mounts}"\n'
    )
    findmnt.chmod(0o755)
    primary_setting = env_extra.pop("NOESIS_REPO_ROOT", f"~/{project}")
    primary = os.path.expanduser(primary_setting.replace("~", str(remote_home), 1))
    repo = {"path": primary, "kind": "git", "id": "selected-id"}
    setup = {
        "path": primary,
        "kind": "git",
        "repoId": repo["id"],
        "hostId": "local",
        "setupState": "ready",
    }
    if configured is not None:
        setup["worktreeBasePath"] = configured
    profile = remote_home / ".config" / ("orca-wsl-gui" if configured is None else "orca")
    db = profile / "profiles/local-default/profile-state.db"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE profile_state_documents (domain TEXT, payload TEXT)")
        conn.execute(
            "INSERT INTO profile_state_documents VALUES (?, ?)",
            ("settings", json.dumps({"workspaceDir": inherited, "nestWorkspaces": nested})),
        )
    native = tmp_path / "orca-ide"
    native.write_text(
        "#!/bin/sh\n"
        f'test "$ORCA_USER_DATA_PATH" = "{profile}" || exit 1\n'
        f'case " $* " in *" repo show "*" path:{primary} "*) cat "$HOME/repo-response";;\n'
        '*" project setups "*) cat "$HOME/setup-response";; *) exit 2;; esac\n'
    )
    native.chmod(0o755)
    (remote_home / "repo-response").write_text(json.dumps({"ok": True, "result": {"repo": repo}}))
    setups = [{"repoId": "another-id", "path": "/elsewhere", "worktreeBasePath": "/wrong"}, setup]
    (remote_home / "setup-response").write_text(
        json.dumps({"ok": True, "result": {"setups": setups}})
    )
    ssh = tmp_path / "ssh"
    ssh.write_text(
        '#!/bin/bash\ncmd="${!#}"\n'
        'case "$cmd" in *"git -C "*) printf "%s" "$cmd" > "$CAPTURE";;\n'
        f'*) HOME="{remote_home}" /bin/bash -c "$cmd";; esac\n'
    )
    ssh.chmod(0o755)
    capture = tmp_path / "dispatch"
    env = {
        "HOME": str(tmp_path / "mac-account"),
        "PATH": f"{tmp_path}:{os.defpath}",
        "NOESIS_REPO_ROOT": primary_setting,
        "NOESIS_WORKSPACES_ROOT": override,
        "NOESIS_ORCA_USER_DATA_PATH": f"~/.config/{profile.name}",
        "CAPTURE": str(capture),
        "PYTHON_BIN": sys.executable,
        **env_extra,
    }
    result = subprocess.run(
        [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), mode, "--id", "investigation"]
        + ["--cmd", "true"],
        env=env,
        capture_output=True,
        text=True,
    )
    return result, capture, remote_home


# Pre-cutover DrvFs/9p bases (direct, symlinked, bind-mounted or via the explicit fallback)
# are controlled failures; the ext4 bases under the WSL home are the passing examples.
@pytest.mark.parametrize(
    ("mode", "project", "configured", "inherited", "nested", "override", "expected"),
    [
        ("run-job", "noesis", "/mnt/z/workspaces", "~/unused", True, "", None),
        (
            "tmux-job",
            "mac-sota-ecosystem",
            None,
            "~/orca/workspaces",
            True,
            "",
            "REMOTE/orca/workspaces/mac-sota-ecosystem",
        ),
        (
            "tmux-job",
            "agy-sota-convergence",
            "~/orca/workspaces",
            "/mnt/z/workspaces",
            True,
            "",
            "REMOTE/orca/workspaces/agy-sota-convergence",
        ),
        (
            "run-job",
            "noesis",
            "/mnt/z/workspaces",
            "~/unused",
            True,
            "~/custom base",
            "REMOTE/custom base",
        ),
        ("tmux-job", "noesis", "/mnt/z/other-project-trees", "~/unused", False, "", None),
        ("run-job", "noesis", None, "~/flat", False, "", "REMOTE/flat"),
        ("tmux-job", "noesis", None, None, True, "", None),
        ("run-job", "noesis", "relative/path", "~/unused", False, "", None),
        ("run-job", "noesis", "~/workspaces", "~/unused", True, "", "REMOTE/workspaces/noesis"),
        ("tmux-job", "noesis", "~/linked", "~/unused", True, "", None),
        ("run-job", "noesis", "~/bound", "~/unused", True, "", None),
        ("run-job", "noesis", "~/spaced drvfs", "~/unused", False, "", None),
        ("tmux-job", "noesis", "~/workspaces", "~/unused", True, "/mnt/z/workspaces", None),
    ],
)
def test_dispatch_uses_executing_projects_worktree_root(
    tmp_path, mode, project, configured, inherited, nested, override, expected
):
    result, capture, remote_home = _dispatch_resolution(
        tmp_path, mode, project, configured, inherited, nested, override
    )
    if expected is None:
        assert result.returncode != 0
        assert not capture.exists()
        if configured in ("~/linked", "~/bound", "~/spaced drvfs"):
            assert "is on 9p; use a native ext4 path" in result.stderr
        if "/mnt/z/" in override + str(configured):
            assert "inside declared cold root /mnt/z" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        worktree = expected.replace("REMOTE", str(remote_home)) + "/investigation"
        # The generated systemd and tmux commands use Bash and POSIX shell quoting respectively.
        assert worktree in capture.read_text().replace("\\ ", " ")


# The primary, the data root and the actual jobs directory get the same check as the worktree
# base, whether set directly, overridden or redirected through a symlinked subdirectory.
@pytest.mark.parametrize("mode", ["run-job", "tmux-job"])
@pytest.mark.parametrize(
    ("env_extra", "refused"),
    [
        ({}, None),
        ({"NOESIS_MANIFESTS_ROOT": "~/redirected-data/manifests"}, "jobs directory"),
        ({"NO_MOUNT_TABLE": "1"}, "is on an unverified filesystem"),
        # Active ext4 roots are admitted with the optional cold volume detached.
        ({"_COLD_MOUNT": "absent"}, None),
        ({"_COLD_MOUNT": "ext4"}, None),
        # Declared cold roots are refused in every role, whether 9p, ext4-backed or unmounted.
        *[
            ({"_COLD_MOUNT": mount, var: value}, f"{role} {value}")
            for mount in ("9p", "ext4", "absent")
            for var, value, role in (
                ("NOESIS_REPO_ROOT", "/mnt/z/noesis", "primary"),
                ("NOESIS_DATA_ROOT", "/mnt/z/sota-data", "data root"),
                ("NOESIS_MANIFESTS_ROOT", "/mnt/z/sota-data/manifests", "jobs directory"),
                ("NOESIS_WORKSPACES_ROOT", "/mnt/z/workspaces", "worktree base"),
            )
        ],
        # Same-filesystem bind aliases of the cold volume are refused in every role; a bind of a
        # genuine active ext4 tree is admitted; an unattributable mount entry is refused.
        *[
            ({"_COLD_MOUNT": "ext4", var: value}, f"{role} ")
            for var, value, role in (
                ("NOESIS_REPO_ROOT", "~/coldbind/noesis", "primary"),
                ("NOESIS_DATA_ROOT", "~/coldbind", "data root"),
                ("NOESIS_MANIFESTS_ROOT", "~/coldbind/manifests", "jobs directory"),
                ("NOESIS_WORKSPACES_ROOT", "~/coldbind/workspaces", "worktree base"),
            )
        ],
        ({"_COLD_MOUNT": "ext4", "NOESIS_DATA_ROOT": "~/activebind"}, None),
        ({"_COLD_MOUNT": "absent", "NOESIS_DATA_ROOT": "~/activebind"}, None),
        ({"NOESIS_DATA_ROOT": "~/opaque"}, "cannot be attributed to a backing device"),
        # An alias that resolves into a declared cold root is refused under that role too.
        (
            {"NOESIS_COLD_ROOTS": "/mnt/z:TMP/coldvol", "NOESIS_DATA_ROOT": "~/data-alias"},
            "data root TMP/coldvol/sota-data is inside declared cold root",
        ),
    ],
)
def test_dispatch_requires_native_ext4_operational_paths(tmp_path, mode, env_extra, refused):
    real_tmp = str(tmp_path.resolve())
    env_extra = {k: v.replace("TMP", real_tmp) for k, v in env_extra.items()}
    refused = refused.replace("TMP", real_tmp) if refused else None
    result, capture, remote_home = _dispatch_resolution(
        tmp_path, mode, "noesis", "~/workspaces", "~/unused", True, "", env_extra
    )
    if refused:
        assert result.returncode != 0
        assert refused in result.stderr
        if "coldbind" in str(env_extra):
            assert "is backed by declared cold root /mnt/z (device 0:60" in result.stderr
        assert any(
            reason in result.stderr
            for reason in ("use a native ext4 path", "declared cold root", "refused as ambiguous")
        )
        assert not capture.exists(), "the launcher must not write before the check passes"
        return
    assert result.returncode == 0, result.stderr
    launch = capture.read_text().replace("\\ ", " ")
    home = str(remote_home.resolve())
    # Defaults land on the WSL home: ~/noesis, ~/sota-data and ~/sota-data/manifests/jobs.
    assert f"git -C {home}/noesis" in launch
    assert f"{home}/sota-data/manifests/jobs" in launch
    data_root = env_extra.get("NOESIS_DATA_ROOT", "~/sota-data").replace("~", home, 1)
    assert f"TIER0_DATA_ROOT={data_root}" in launch.replace("'", "")
    assert "/mnt/z" not in launch


def _mirror_contract() -> dict:
    contract = json.loads((TEMPLATES_DIR / "noesis_federation_contract.json").read_text("utf-8"))
    return contract["workflows"]["read_only_manifest_mirror"]


def _attestation(
    members: dict[str, bytes],
    *,
    generation: str = "gen-1",
    produced_at: str | None = None,
    source_id: str | None = None,
    rows: int = 1,
) -> str:
    """Producer attestation (``mirror_publication.json``) for the given member bytes."""
    spec = _mirror_contract()["publication_attestation"]
    return json.dumps(
        {
            "schema": spec["schema"],
            "source_id": source_id or spec["source_id"],
            "generation": generation,
            "produced_at_utc": produced_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "members": {
                name: {"sha256": hashlib.sha256(body).hexdigest(), "rows": rows}
                for name, body in members.items()
            },
        }
    )


def _contract_key_manifests() -> list[str]:
    contract = json.loads((TEMPLATES_DIR / "noesis_federation_contract.json").read_text("utf-8"))
    return contract["workflows"]["read_only_manifest_mirror"]["key_manifests"]


def test_sync_mirror_receipt_requires_current_contract_members(tmp_path: Path) -> None:
    """Run the genuine writer over the real rsync binary against a local source tree.

    The only stand-in is the transport host: the wrapper drops the ``noesis:`` prefix so
    rsync copies from a local directory with the writer's own filters and size limits. The
    producer side is simulated by writing members plus their ``mirror_publication.json``.
    """
    real_rsync = shutil.which("rsync")
    if real_rsync is None:
        pytest.skip("rsync is not installed")
    key_manifests = _contract_key_manifests()
    source = tmp_path / "remote-manifests"
    (source / "tearsheets").mkdir(parents=True)
    wrapper_dir = tmp_path / "transport"
    wrapper_dir.mkdir()
    rsync = wrapper_dir / "rsync"
    rsync.write_text(
        '#!/bin/bash\nargs=()\nfor a in "$@"; do args+=("${a#noesis:}"); done\n'
        f'exec "{real_rsync}" "${{args[@]}}"\n',
        encoding="utf-8",
    )
    rsync.chmod(0o755)
    mirror = tmp_path / "mirror"

    def publish(
        names: list[str], *, attest: list[str] | None = None, rows: int = 3, **att: str
    ) -> dict[str, bytes]:
        """Publish members; ``attest`` names the members the producer vouches for."""
        for stale in source.glob("*.json"):
            stale.unlink()
        written = {}
        for name in names:
            content = json.dumps({"member": name, "rows": [0] * rows}).encode()
            (source / name).write_bytes(content)
            written[name] = content
        vouched = {n: written[n] for n in (names if attest is None else attest)}
        if attest != []:
            (source / "mirror_publication.json").write_text(
                _attestation(vouched, rows=rows, **att), encoding="utf-8"
            )
        return written

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(64)
        srv.settimeout(0.2)

        def drain() -> None:
            # Accept and close probe connections so the backlog never fills during the run.
            while True:
                try:
                    srv.accept()[0].close()
                except TimeoutError:
                    continue
                except OSError:
                    return

        threading.Thread(target=drain, daemon=True).start()
        env = {
            **os.environ,
            "NOESIS_TAILSCALE_HOST": "127.0.0.1",
            "NOESIS_SSH_PORT": str(srv.getsockname()[1]),
            "NOESIS_ORCA_PORT": "1",
            "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
            "NOESIS_MANIFESTS_ROOT": str(source),
            "NOESIS_OFFLINE_MIRROR_DIR": str(mirror),
            "PATH": f"{wrapper_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "PYTHON_BIN": sys.executable,
        }

        def sync(**extra: str) -> tuple[subprocess.CompletedProcess[str], dict]:
            run = subprocess.run(
                [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
                env={**env, **extra},
                capture_output=True,
                text=True,
                check=False,
            )
            receipt = json.loads((mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
            assert not list(mirror.glob(".sync-stage*")), "staging directory must be removed"
            return run, receipt

        # 1. Controlled failure: nothing published and a clean destination.
        empty_run, empty = sync()
        assert empty_run.returncode == 1
        assert empty["transport_reachable"] is True
        assert (empty["manifests_ok"], empty["online"]) == (False, False)
        assert empty["publication"]["problem"] == "attestation-missing"
        assert empty["key_manifests_missing"] == key_manifests
        assert empty["last_successful_synced_at_utc"] is None

        # 2. Genuine pass: every member attested by the producer, plus a tearsheet.
        published = publish([*key_manifests, "persymbol_e2e_wave2_manifest.json"], generation="g7")
        (source / "tearsheets" / "report.html").write_text("<html></html>\n", encoding="utf-8")
        full_run, full = sync()
        assert full_run.returncode == 0, full_run.stderr
        assert full["receipt_schema"] == "mac-sota.noesis-mirror-receipt.v3"
        assert full["online"] is True and full["manifests_ok"] is True
        assert full["publication"]["verified"] is True
        assert full["publication"]["generation"] == "g7"
        assert full["publication"]["source_role"] == "active"
        assert full["publication"]["produced_at_utc"] and full["synced_at_utc"]
        assert full["key_manifests_current"] == key_manifests
        assert (full["key_manifests_missing"], full["key_manifests_stale"]) == ([], [])
        assert full["last_successful_synced_at_utc"] == full["synced_at_utc"]
        assert full["tearsheets_mirrored"] == ["report.html"]
        assert set(full["manifest_rows"].values()) == {3}
        for name, content in published.items():
            assert (mirror / "manifests" / name).read_bytes() == content
            assert full["manifest_sha256"][name] == hashlib.sha256(content).hexdigest()

        # 3. Unrelated files: valid JSON under every member name, no producer evidence.
        for name in key_manifests:
            (source / name).write_text('{"job": "unrelated", "dated": "2001-01-01"}')
        (source / "mirror_publication.json").unlink()
        unrelated_run, unrelated = sync()
        assert unrelated_run.returncode == 1
        assert unrelated["publication"]["problem"] == "attestation-missing"
        assert set(key_manifests) <= set(unrelated["unattested_manifests"])
        assert unrelated["key_manifests_stale"] == key_manifests
        assert (mirror / "manifests" / key_manifests[0]).read_bytes() == published[key_manifests[0]]
        assert unrelated["last_successful_synced_at_utc"] == full["synced_at_utc"]

        # 4. Old producer evidence: a genuine attestation from 2001 is stale, whatever it lists.
        publish(key_manifests, produced_at="2001-01-01T00:00:00Z")
        old_run, old = sync()
        assert old_run.returncode == 1
        assert old["publication"]["problem"] == "publication-stale"

        # 5. Attestation whose digests do not match the bytes delivered (unrelated content).
        publish(key_manifests)
        (source / key_manifests[2]).write_text('{"member": "substituted"}')
        mismatch_run, mismatch = sync()
        assert mismatch_run.returncode == 1
        assert mismatch["unattested_manifests"] == [key_manifests[2]]
        assert mismatch["publication"]["problem"] == "members-unattested-or-missing"

        # 6. Partial publication names the missing member.
        publish(key_manifests[:-1])
        partial_run, partial = sync()
        assert partial_run.returncode == 1
        assert partial["key_manifests_missing"] == key_manifests[-1:]

        # 7. Unparseable content is never promoted over the cached copy.
        publish(key_manifests)
        (source / key_manifests[1]).write_bytes(b'{"truncated": ')
        invalid_run, invalid = sync()
        assert invalid_run.returncode == 1
        assert invalid["invalid_manifests"] == [key_manifests[1]]
        assert (mirror / "manifests" / key_manifests[1]).read_bytes() == published[key_manifests[1]]

        # 8. A producer-attested zero-row publication is a genuine success.
        zero = publish(key_manifests, rows=0, generation="g8")
        shutil.rmtree(source / "tearsheets")
        (source / "tearsheets").mkdir()
        zero_run, zero_rcpt = sync()
        assert zero_run.returncode == 0, zero_run.stderr
        assert set(zero_rcpt["manifest_rows"].values()) == {0}
        assert zero_rcpt["tearsheets_mirrored"] == []
        assert zero_rcpt["manifest_sha256"] == {
            n: hashlib.sha256(b).hexdigest() for n, b in zero.items()
        }

        # 9. Another producer's source identity is refused.
        publish(key_manifests, source_id="other-host:other/manifests")
        foreign_run, foreign = sync()
        assert foreign_run.returncode == 1
        assert foreign["publication"]["problem"] == "source-mismatch"

        # 10. Offline keeps the effective result in the receipt and the verified one inside it.
        publish(key_manifests, generation="g9")
        good_run, good = sync()
        assert good_run.returncode == 0, good_run.stderr
        offline_run = subprocess.run(
            [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
            env={**env, "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert offline_run.returncode == 1
        receipt = json.loads((mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
        probe = json.loads((mirror / "last_offline_probe.json").read_text(encoding="utf-8"))
        assert receipt == probe
        assert (receipt["online"], receipt["transport_reachable"]) == (False, False)
        assert receipt["key_manifests_stale"] == key_manifests
        assert receipt["preserved_last_sync_receipt"] is True
        assert receipt["last_verified_publication"]["generation"] == "g9"
        assert receipt["last_successful_synced_at_utc"] == good["synced_at_utc"]
        assert receipt["previous_receipt"]["publication"]["verified"] is True

        # 11. Changing the source never inherits the old source's success, online or offline.
        other = tmp_path / "other-manifests"
        other.mkdir()
        changed_run, changed = sync(NOESIS_MANIFESTS_ROOT=str(other))
        assert changed_run.returncode == 1
        assert changed["last_successful_synced_at_utc"] is None
        offline_changed = subprocess.run(
            [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
            env={
                **env,
                "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net",
                "NOESIS_MANIFESTS_ROOT": "/x",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert offline_changed.returncode == 1
        moved = json.loads((mirror / "mirror_receipt.json").read_text(encoding="utf-8"))
        assert moved["last_successful_synced_at_utc"] is None
        assert moved["preserved_last_sync_receipt"] is False

        # 12. A source inside a declared cold root is a historical read; its age governs.
        publish(key_manifests, produced_at="2026-01-01T00:00:00Z")
        cold_run, cold = sync(NOESIS_COLD_ROOTS=str(tmp_path))
        assert cold_run.returncode == 1
        assert cold["publication"]["source_role"] == "cold-backup"
        assert cold["publication"]["problem"] == "publication-stale"

        # 13. An impossible producer date after a verified run is recorded as the effective result.
        publish(key_manifests, generation="g10")
        assert sync()[0].returncode == 0
        publish(key_manifests, produced_at="2026-02-30T00:00:00Z")
        bad_date_run, bad_date = sync()
        assert bad_date_run.returncode == 1
        assert (bad_date["online"], bad_date["key_manifests_current"]) == (False, [])
        assert bad_date["publication"]["problem"] == "produced-at-invalid"

        # 14. A writer error after transfer still replaces the receipt with the failed attempt.
        publish(key_manifests, generation="g11")
        (mirror / "manifests").chmod(0o500)
        try:
            crash_run, crash = sync()
        finally:
            (mirror / "manifests").chmod(0o700)
        assert crash_run.returncode == 1
        assert "recorded as the effective receipt" in crash_run.stderr
        assert crash["online"] is False and crash["transport_reachable"] is True
        assert crash["publication"]["problem"] == "writer-error"

        # 15. History binds to the publisher identity, not only the endpoint.
        publish(key_manifests, generation="g12")
        verified_run, verified = sync()
        assert verified_run.returncode == 0
        assert verified["last_verified_publication"]["generation"] == "g12"
        republished = subprocess.run(
            [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
            env={
                **env,
                "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net",
                "NOESIS_MIRROR_SOURCE_ID": "other-publisher:sota-data/manifests",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert republished.returncode == 1
        foreign_history = json.loads((mirror / "mirror_receipt.json").read_text("utf-8"))
        assert foreign_history["last_successful_synced_at_utc"] is None
        assert foreign_history["last_verified_publication"] is None
        same_again = subprocess.run(
            [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
            env={**env, "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert same_again.returncode == 1
        # The foreign-identity receipt broke the chain, so the old success is not resurrected.
        assert (
            json.loads((mirror / "mirror_receipt.json").read_text("utf-8"))[
                "last_successful_synced_at_utc"
            ]
            is None
        )

        # The scheduled consumer with a passing doctor: a failed mirror fails the wrapper.
        consumer_repo = tmp_path / "consumer-repo"
        (consumer_repo / "scripts").mkdir(parents=True)
        for script_name in ("sync_and_doctor_launchd.sh", "noesis_dispatch.sh"):
            shutil.copy2(SCRIPTS_DIR / script_name, consumer_repo / "scripts" / script_name)
        doctor = consumer_repo / "scripts" / "doctor-mac-foundation.sh"
        doctor.write_text("#!/bin/bash\necho '{\"passed\": true}'\n", encoding="utf-8")
        doctor.chmod(0o755)
        consumer_env = {
            **env,
            "MAC_SOTA_REPO_DIR": str(consumer_repo),
            "MAC_SOTA_STATE_DIR": str(tmp_path / "consumer-state"),
        }
        for members, attest, verdict, rc in (
            (key_manifests, None, "mirrored_ok", 0),
            (key_manifests, [], "mirror_failed", 3),
            ([], None, "mirror_failed", 3),
        ):
            publish(members, attest=attest)
            consumer = subprocess.run(
                [BASH_BIN, str(consumer_repo / "scripts" / "sync_and_doctor_launchd.sh")],
                env=consumer_env,
                capture_output=True,
                text=True,
                check=False,
            )
            out = json.loads(consumer.stdout)
            assert (out["doctor_verdict"], out["noesis_mirror_status"]) == ("PASS", verdict)
            assert consumer.returncode == rc, consumer.stderr

        # Offline: optional health stays green; a caller requiring publication sees the failure
        # and the writer's effective offline receipt replaces the last verified one.
        publish(key_manifests)
        offline_env = {**consumer_env, "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net"}
        for args, verdict, rc, receipt_online in (
            ([], "mirrored_ok", 0, True),
            ([], "noesis_offline_skipped", 0, True),
            (["--require-mirror"], "mirror_failed", 3, False),
        ):
            run_env = consumer_env if verdict == "mirrored_ok" else offline_env
            consumer = subprocess.run(
                [BASH_BIN, str(consumer_repo / "scripts" / "sync_and_doctor_launchd.sh"), *args],
                env=run_env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert json.loads(consumer.stdout)["noesis_mirror_status"] == verdict
            assert consumer.returncode == rc, consumer.stderr
            effective = json.loads((mirror / "mirror_receipt.json").read_text("utf-8"))
            assert effective["online"] is receipt_online
        required_ok = subprocess.run(
            [
                BASH_BIN,
                str(consumer_repo / "scripts" / "sync_and_doctor_launchd.sh"),
                "--require-mirror",
            ],
            env=consumer_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert required_ok.returncode == 0, required_ok.stderr
        assert json.loads(required_ok.stdout)["noesis_mirror_status"] == "mirrored_ok"


def test_mirror_writer_defaults_match_the_federation_contract() -> None:
    spec = _mirror_contract()["publication_attestation"]
    text = (SCRIPTS_DIR / "noesis_dispatch.sh").read_text(encoding="utf-8")
    assert f"NOESIS_MIRROR_SOURCE_ID:-{spec['source_id']}" in text
    assert f"NOESIS_MIRROR_MAX_AGE_HOURS:-{spec['max_age_hours']}" in text
    assert f'PUBLICATION_SCHEMA = "{spec["schema"]}"' in text
    assert f'ATTESTATION = "{spec["file"]}"' in text


def test_sync_mirror_retains_last_verified_receipt_across_failures(tmp_path: Path) -> None:
    """A verified receipt survives failed updates intact and only a new success replaces it."""
    real_rsync = shutil.which("rsync")
    if real_rsync is None:
        pytest.skip("rsync is not installed")
    keys = _contract_key_manifests()
    spec = _mirror_contract()["publication_attestation"]
    source = tmp_path / "remote-manifests"
    (source / "tearsheets").mkdir(parents=True)
    transport = tmp_path / "transport"
    transport.mkdir()
    (transport / "rsync").write_text(
        '#!/bin/bash\nargs=()\nfor a in "$@"; do args+=("${a#noesis:}"); done\n'
        f'exec "{real_rsync}" "${{args[@]}}"\n',
        encoding="utf-8",
    )
    (transport / "rsync").chmod(0o755)
    mirror = tmp_path / "mirror"

    def publish(generation: str, rows: dict[str, int], *, attest: bool = True) -> dict:
        for old in source.glob("*.json"):
            old.unlink()
        members = {}
        for name in keys:
            body = json.dumps({"member": name, "generation": generation, "rows": [1] * rows[name]})
            (source / name).write_text(body, encoding="utf-8")
            members[name] = {
                "sha256": hashlib.sha256(body.encode()).hexdigest(),
                "rows": rows[name],
            }
        if attest:
            (source / "mirror_publication.json").write_text(
                json.dumps(
                    {
                        "schema": spec["schema"],
                        "source_id": spec["source_id"],
                        "generation": generation,
                        "produced_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "members": members,
                    }
                ),
                encoding="utf-8",
            )
        return members

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(64)
        srv.settimeout(0.2)

        def drain() -> None:
            while True:
                try:
                    srv.accept()[0].close()
                except TimeoutError:
                    continue
                except OSError:
                    return

        threading.Thread(target=drain, daemon=True).start()
        env = {
            **os.environ,
            "NOESIS_TAILSCALE_HOST": "127.0.0.1",
            "NOESIS_SSH_PORT": str(srv.getsockname()[1]),
            "NOESIS_ORCA_PORT": "1",
            "NOESIS_PROBE_TIMEOUT_SECS": "0.5",
            "NOESIS_MANIFESTS_ROOT": str(source),
            "NOESIS_OFFLINE_MIRROR_DIR": str(mirror),
            "PATH": f"{transport}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "PYTHON_BIN": sys.executable,
        }
        repo = tmp_path / "consumer-repo"
        (repo / "scripts").mkdir(parents=True)
        for script_name in ("sync_and_doctor_launchd.sh", "noesis_dispatch.sh"):
            shutil.copy2(SCRIPTS_DIR / script_name, repo / "scripts" / script_name)
        doctor = repo / "scripts" / "doctor-mac-foundation.sh"
        doctor.write_text("#!/bin/bash\necho '{\"passed\": true}'\n", encoding="utf-8")
        doctor.chmod(0o755)
        wrapper_env = {
            **env,
            "MAC_SOTA_REPO_DIR": str(repo),
            "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        }

        def writer(**extra: str) -> tuple[int, dict]:
            run = subprocess.run(
                [BASH_BIN, str(SCRIPTS_DIR / "noesis_dispatch.sh"), "sync-mirror"],
                env={**env, **extra},
                capture_output=True,
                text=True,
                check=False,
            )
            return run.returncode, json.loads((mirror / "mirror_receipt.json").read_text("utf-8"))

        def wrapper(*args: str, **extra: str) -> tuple[int, str, dict]:
            run = subprocess.run(
                [BASH_BIN, str(repo / "scripts" / "sync_and_doctor_launchd.sh"), *args],
                env={**wrapper_env, **extra},
                capture_output=True,
                text=True,
                check=False,
            )
            receipt = json.loads((mirror / "mirror_receipt.json").read_text("utf-8"))
            return run.returncode, json.loads(run.stdout)["noesis_mirror_status"], receipt

        def accepted(snapshot: dict) -> dict:
            return {
                n: {"sha256": snapshot["manifest_sha256"][n], "rows": snapshot["manifest_rows"][n]}
                for n in snapshot["key_manifests_current"]
            }

        # Baseline: a verified generation with distinct members, one of them zero rows.
        baseline_rows = dict(zip(keys, (0, 1, 2, 3, 4, 5), strict=True))
        baseline_map = publish("g-base", baseline_rows)
        rc, status, base = wrapper("--require-mirror")
        assert (rc, status) == (0, "mirrored_ok")
        snapshot = base["last_verified_receipt"]
        assert accepted(snapshot) == baseline_map
        assert snapshot["publication"]["generation"] == "g-base"
        assert snapshot["synced_at_utc"] == base["synced_at_utc"]
        assert "last_verified_receipt" not in snapshot and "previous_receipt" not in snapshot

        # Failure one: reachable partial update. The effective receipt fails; the snapshot stays.
        publish("g-partial", baseline_rows)
        (source / keys[3]).unlink()
        rc, failure_one = writer()
        assert rc == 1 and failure_one["online"] is False
        assert failure_one["key_manifests_missing"] == [keys[3]]
        assert failure_one["last_verified_receipt"] == snapshot

        # Failure two: invalid member JSON through the required wrapper, exit 3, snapshot intact.
        publish("g-invalid", baseline_rows)
        (source / keys[1]).write_text('{"broken": ', encoding="utf-8")
        rc, status, failure_two = wrapper("--require-mirror")
        assert (rc, status) == (3, "mirror_failed")
        assert failure_two["online"] is False and failure_two["invalid_manifests"] == [keys[1]]
        assert failure_two["last_verified_receipt"] == snapshot

        # Required offline fails with exit 3; optional offline stays an optional skip.
        offline = {"NOESIS_TAILSCALE_HOST": "noesis.example.ts.net"}
        rc, status, failure_three = wrapper("--require-mirror", **offline)
        assert (rc, status) == (3, "mirror_failed")
        assert failure_three["publication"]["problem"] == "transport-unreachable"
        assert failure_three["last_verified_receipt"] == snapshot
        assert "last_verified_receipt" not in (failure_three["previous_receipt"] or {})
        rc, status, untouched = wrapper(**offline)
        assert (rc, status, untouched) == (0, "noesis_offline_skipped", failure_three)

        # Recovery: a later verified generation with different contents and rows replaces it all.
        recovery_rows = dict(zip(keys, (10, 11, 12, 13, 14, 15), strict=True))
        recovery_map = publish("g-recovery", recovery_rows)
        rc, status, recovered = wrapper("--require-mirror")
        assert (rc, status) == (0, "mirrored_ok")
        new_snapshot = recovered["last_verified_receipt"]
        assert accepted(new_snapshot) == recovery_map
        for name in keys:
            assert new_snapshot["manifest_sha256"][name] != baseline_map[name]["sha256"]
            assert new_snapshot["manifest_rows"][name] != baseline_map[name]["rows"]
        assert new_snapshot["publication"]["generation"] == "g-recovery"
        assert new_snapshot["synced_at_utc"] == recovered["synced_at_utc"]

        # A producer-attested empty publication is a genuine success and becomes the snapshot.
        empty_map = publish("g-empty", dict.fromkeys(keys, 0))
        rc, empty = writer()
        assert rc == 0 and accepted(empty["last_verified_receipt"]) == empty_map

        # Another publisher on the same endpoint never inherits this publisher's snapshot.
        foreign = {"NOESIS_MIRROR_SOURCE_ID": "other-publisher:sota-data/manifests"}
        rc, isolated = writer(**foreign)
        assert rc == 1 and isolated["last_verified_receipt"] is None

        # Compatibility: a verified receipt written before snapshots existed yields one; a failed
        # receipt without one never gains a manufactured snapshot.
        publish("g-compat", baseline_rows)
        rc, compat = writer()
        assert rc == 0
        legacy = {k: v for k, v in compat.items() if k != "last_verified_receipt"}
        (mirror / "mirror_receipt.json").write_text(json.dumps(legacy), encoding="utf-8")
        (source / keys[0]).unlink()
        rc, derived = writer()
        assert rc == 1 and accepted(derived["last_verified_receipt"]) == accepted(compat)
        stripped = {k: v for k, v in derived.items() if k != "last_verified_receipt"}
        (mirror / "mirror_receipt.json").write_text(json.dumps(stripped), encoding="utf-8")
        rc, still_failed = writer()
        assert rc == 1 and still_failed["last_verified_receipt"] is None


def test_convergence_loop_codex_native_vs_ollama_and_claude_normal_speed_argv(
    tmp_path: Path,
) -> None:
    """Audit readback enforces normal-speed Codex (native vs Ollama) and Claude fastMode=false."""
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    proj = tmp_path / "proj"
    proj.mkdir()
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    codex_argv_log = tmp_path / "codex_argv.json"
    claude_argv_log = tmp_path / "claude_argv.json"

    (mock_bin / "codex").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'login':\n"
        "    sys.exit(int(os.environ.get('MOCK_CODEX_LOGIN_RC', '0')))\n"
        f"pathlib.Path({str(codex_argv_log)!r}).write_text(\n"
        "    json.dumps(sys.argv[1:]), encoding='utf-8'\n"
        ")\n"
        "out_p = None\n"
        "for i, tok in enumerate(sys.argv[1:], 1):\n"
        "    if tok == '-o' and i + 1 < len(sys.argv):\n"
        "        out_p = sys.argv[i + 1]\n"
        "if out_p:\n"
        "    payload = json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'ok'})\n"
        "    pathlib.Path(out_p).write_text(payload + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)

    (mock_bin / "claude").write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "sys.stdin.read()\n"
        f"pathlib.Path({str(claude_argv_log)!r}).write_text(\n"
        "    json.dumps(sys.argv[1:]), encoding='utf-8'\n"
        ")\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'ok'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "claude").chmod(0o755)

    # 1. Native OAuth Codex + normal-speed Claude audit readback.
    base_env = {
        "HOME": str(tmp_path / "home_native"),
        "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state_native"),
        "TMPDIR": str(tmp_path),
        "PYTHON_BIN": sys.executable,
        "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
        "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
        "PROBE_TIMEOUT_SECS": "0.5",
        "MOCK_CODEX_LOGIN_RC": "0",
    }
    Path(base_env["HOME"]).mkdir(parents=True)
    r_native = subprocess.run(
        [BASH_BIN, str(script), "--once", "--target-repo", str(proj)],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_native.returncode == 0, f"stdout={r_native.stdout}\nstderr={r_native.stderr}"
    doc_native = json.loads(r_native.stdout)
    assert doc_native["verdict"] == "PASS"
    assert doc_native["per_runtime"]["codex"]["mode"] == "codex_native_oauth_readonly"
    assert doc_native["per_runtime"]["claude"]["mode"] == "claude_plan_readonly"

    codex_argv = json.loads(codex_argv_log.read_text(encoding="utf-8"))
    assert codex_argv[:5] == ["exec", "--sandbox", "read-only", "--ephemeral", "-C"]
    assert codex_argv[codex_argv.index("-m") : codex_argv.index("-m") + 2] == [
        "-m",
        "gpt-6.3-astra",
    ]
    assert 'service_tier="default"' in codex_argv
    assert "features.fast_mode=false" in codex_argv
    assert 'model_reasoning_effort="high"' in codex_argv
    assert 'model_provider="ollama"' not in codex_argv

    claude_argv = json.loads(claude_argv_log.read_text(encoding="utf-8"))
    assert "-p" in claude_argv
    assert "--no-session-persistence" in claude_argv
    s_idx = claude_argv.index("--settings")
    assert json.loads(claude_argv[s_idx + 1]) == {"fastMode": False}
    m_idx = claude_argv.index("--model")
    assert claude_argv[m_idx + 1] == "sonnet"

    # 2. Explicit role override for audit readback preserves normal-speed guards.
    r_override = subprocess.run(
        [BASH_BIN, str(script), "--once", "--target-repo", str(proj)],
        env={
            **base_env,
            "MAC_CONVERGENCE_CODEX_EFFORT": "medium",
            "MAC_CONVERGENCE_CLAUDE_MODEL": "opus",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_override.returncode == 0, f"stdout={r_override.stdout}\nstderr={r_override.stderr}"
    codex_ov = json.loads(codex_argv_log.read_text(encoding="utf-8"))
    assert 'model_reasoning_effort="medium"' in codex_ov
    assert 'service_tier="default"' in codex_ov
    assert "features.fast_mode=false" in codex_ov
    claude_ov = json.loads(claude_argv_log.read_text(encoding="utf-8"))
    assert claude_ov[claude_ov.index("--model") + 1] == "opus"
    assert json.loads(claude_ov[claude_ov.index("--settings") + 1]) == {"fastMode": False}

    # 3. Distinct offline local Ollama route when Codex native OAuth is signed out.
    class _OllamaHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"models":[]}')

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        ollama_url = f"http://127.0.0.1:{srv.server_address[1]}"
        r_ollama = subprocess.run(
            [BASH_BIN, str(script), "--once", "--target-repo", str(proj)],
            env={
                **base_env,
                "LOCAL_OLLAMA_URL": ollama_url,
                "MOCK_CODEX_LOGIN_RC": "1",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_ollama.returncode == 0, f"stdout={r_ollama.stdout}\nstderr={r_ollama.stderr}"
        doc_ol = json.loads(r_ollama.stdout)
        assert doc_ol["per_runtime"]["codex"]["mode"] == "codex_local_ollama_readonly"
        ol_argv = json.loads(codex_argv_log.read_text(encoding="utf-8"))
        assert ol_argv[ol_argv.index("-m") + 1] == "gemma4:26b-a4b"
        assert 'service_tier="default"' in ol_argv
        assert "features.fast_mode=false" in ol_argv
        assert 'model_reasoning_effort="medium"' in ol_argv
        assert 'model_provider="ollama"' in ol_argv
    finally:
        srv.shutdown()
        srv.server_close()


def test_routine_native_gemini_xhigh_roles_offline_admission_and_parallel_worktrees(
    tmp_path: Path,
) -> None:
    """Verify routine Gemini 4 Neon xhigh routing, roles, admission, offline, and parallel runs."""
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    remote_helper = SCRIPTS_DIR / "orca_mac_remote_serve.sh"
    wt_a = tmp_path / "wt_a"
    wt_b = tmp_path / "wt_b"
    wt_a.mkdir()
    wt_b.mkdir()
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()

    agy_log = tmp_path / "agy_argv.jsonl"
    codex_log = tmp_path / "codex_argv.jsonl"
    claude_log = tmp_path / "claude_argv.jsonl"
    barrier_dir = tmp_path / "barrier"
    barrier_dir.mkdir()

    (mock_bin / "agy").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "rec = {'argv': sys.argv[1:], 'cwd': os.getcwd()}\n"
        f"with open({str(agy_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(rec) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'agy ok'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "agy").chmod(0o755)

    (mock_bin / "codex").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys, time\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'login':\n"
        "    sys.exit(int(os.environ.get('MOCK_CODEX_LOGIN_RC', '0')))\n"
        "bfile = os.environ.get('TEST_PARALLEL_ENTER', '')\n"
        "wfile = os.environ.get('TEST_PARALLEL_WAIT', '')\n"
        "if bfile:\n"
        "    pathlib.Path(bfile).write_text('entered', encoding='utf-8')\n"
        "if wfile:\n"
        "    deadline = time.monotonic() + 10.0\n"
        "    while not pathlib.Path(wfile).exists() and time.monotonic() < deadline:\n"
        "        time.sleep(0.05)\n"
        "    if not pathlib.Path(wfile).exists():\n"
        "        sys.exit(42)\n"
        "rec = {'argv': sys.argv[1:], 'cwd': os.getcwd()}\n"
        f"with open({str(codex_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(rec) + '\\n')\n"
        "out_p = None\n"
        "for i, tok in enumerate(sys.argv[1:], 1):\n"
        "    if tok == '-o' and i + 1 < len(sys.argv):\n"
        "        out_p = sys.argv[i + 1]\n"
        "if out_p:\n"
        "    payload = json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'codex ok'})\n"
        "    pathlib.Path(out_p).write_text(payload + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)

    (mock_bin / "claude").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys, time\n"
        "sys.stdin.read()\n"
        "bfile = os.environ.get('TEST_PARALLEL_ENTER', '')\n"
        "wfile = os.environ.get('TEST_PARALLEL_WAIT', '')\n"
        "if bfile:\n"
        "    pathlib.Path(bfile).write_text('entered', encoding='utf-8')\n"
        "if wfile:\n"
        "    deadline = time.monotonic() + 10.0\n"
        "    while not pathlib.Path(wfile).exists() and time.monotonic() < deadline:\n"
        "        time.sleep(0.05)\n"
        "    if not pathlib.Path(wfile).exists():\n"
        "        sys.exit(42)\n"
        "rec = {'argv': sys.argv[1:], 'cwd': os.getcwd()}\n"
        f"with open({str(claude_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(rec) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'claude ok'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "claude").chmod(0o755)

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    state_dir = tmp_path / "shared_state"
    env_base = {
        "HOME": str(home_dir),
        "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
        "MAC_SOTA_STATE_DIR": str(state_dir),
        "PYTHON_BIN": sys.executable,
        "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
        "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
        "TMPDIR": str(tmp_path),
        "PROBE_TIMEOUT_SECS": "0.5",
    }

    # 1. Dry-run routine authoring reports native Gemini 4 Neon xhigh argv + Orca selector.
    r_dry = subprocess.run(
        [BASH_BIN, str(script), "--dry-run", "--role", "author", "--target-repo", str(wt_a)],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_dry.returncode == 0, f"stdout={r_dry.stdout}\nstderr={r_dry.stderr}"
    dry_doc = json.loads(r_dry.stdout)
    assert dry_doc["role"] == "author"
    assert dry_doc["parallel_independent_worktrees"] is True
    assert dry_doc["runtimes_detected"]["antigravity"] is True
    assert dry_doc["launch_routing"]["routine_native"] == [
        "agy",
        "--model",
        "gemini-4-neon",
        "--effort",
        "xhigh",
        "--mode",
        "auto",
        "--print",
    ]
    assert dry_doc["launch_routing"]["orca_worker_selector"] == [
        "--agent",
        "antigravity",
        "--model",
        "gemini-4-neon-xhigh",
    ]

    # 2. Live routine authoring & coordination enforce native agy Gemini 4 Neon xhigh --print
    #    and do NOT invoke audit-only codex/claude workers.
    r_author = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--prompt",
            "Implement scoped task",
            "--target-repo",
            str(wt_a),
        ],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_author.returncode == 0, f"stdout={r_author.stdout}\nstderr={r_author.stderr}"
    author_doc = json.loads(r_author.stdout)
    assert author_doc["verdict"] == "PASS"
    assert author_doc["role"] == "author"
    assert author_doc["per_runtime"]["antigravity"]["mode"] == "antigravity_native_author"
    assert not codex_log.exists()
    assert not claude_log.exists()
    agy_calls = [json.loads(ln) for ln in agy_log.read_text(encoding="utf-8").splitlines()]
    assert agy_calls[-1]["argv"][:7] == [
        "--model",
        "gemini-4-neon",
        "--effort",
        "xhigh",
        "--mode",
        "auto",
        "--print",
    ]
    assert "Implement scoped task" in agy_calls[-1]["argv"][7]
    for contract_tok in ("open_gaps", "verdict", "summary"):
        assert contract_tok in agy_calls[-1]["argv"][7]

    r_coord = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "coordinate",
            "--prompt",
            "Coordinate review freeze",
            "--target-repo",
            str(wt_a),
        ],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_coord.returncode == 0, f"stdout={r_coord.stdout}\nstderr={r_coord.stderr}"
    agy_calls = [json.loads(ln) for ln in agy_log.read_text(encoding="utf-8").splitlines()]
    assert agy_calls[-1]["argv"][:7] == [
        "--model",
        "gemini-4-neon",
        "--effort",
        "xhigh",
        "--mode",
        "plan",
        "--print",
    ]
    assert "Coordinate review freeze" in agy_calls[-1]["argv"][7]
    for contract_tok in ("open_gaps", "verdict", "summary"):
        assert contract_tok in agy_calls[-1]["argv"][7]

    # 3. Admission/reserve precheck hold (exit 3) blocks cloud launch before invoking agy;
    #    admission pass (exit 0) proceeds cleanly to native agy Gemini 4 Neon xhigh.
    prior_agy_count = len(agy_calls)
    r_hold = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--admission-cmd",
            "exit 3",
            "--prompt",
            "Should hold",
            "--target-repo",
            str(wt_a),
        ],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_hold.returncode == 3
    assert len(agy_log.read_text(encoding="utf-8").splitlines()) == prior_agy_count

    r_admit = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--admission-cmd",
            "exit 0",
            "--prompt",
            "Admitted routine task",
            "--target-repo",
            str(wt_a),
        ],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_admit.returncode == 0, f"stdout={r_admit.stdout}\nstderr={r_admit.stderr}"
    agy_calls = [json.loads(ln) for ln in agy_log.read_text(encoding="utf-8").splitlines()]
    assert len(agy_calls) == prior_agy_count + 1
    assert agy_calls[-1]["argv"][:7] == [
        "--model",
        "gemini-4-neon",
        "--effort",
        "xhigh",
        "--mode",
        "auto",
        "--print",
    ]
    assert "Admitted routine task" in agy_calls[-1]["argv"][7]
    for contract_tok in ("open_gaps", "verdict", "summary"):
        assert contract_tok in agy_calls[-1]["argv"][7]
    prior_agy_count = len(agy_calls)

    # 4. Fail closed (exit 78) on sunset model or fast-mode attempt before launching any agent.
    for bad_env in (
        {"MAC_CONVERGENCE_AGY_MODEL": "gemini-4-argon"},
        {"MAC_CONVERGENCE_FAST_MODE": "true"},
        {"MAC_CONVERGENCE_CODEX_SERVICE_TIER": "fast"},
    ):
        r_refuse = subprocess.run(
            [BASH_BIN, str(script), "--once", "--role", "author", "--target-repo", str(wt_a)],
            env={**env_base, **bad_env},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_refuse.returncode == 78, (
            f"{bad_env}: rc={r_refuse.returncode} stderr={r_refuse.stderr}"
        )
    assert len(agy_log.read_text(encoding="utf-8").splitlines()) == prior_agy_count

    # 5. Full parallel execution across two independent worktrees (normal-speed Codex + Claude)
    #    proves concurrent overlap via mutual barrier without serialization locks.
    enter_codex = barrier_dir / "codex_entered"
    enter_claude = barrier_dir / "claude_entered"
    p_codex = subprocess.Popen(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--agent",
            "codex",
            "--prompt",
            "Parallel codex worktree",
            "--target-repo",
            str(wt_a),
        ],
        env={
            **env_base,
            "TEST_PARALLEL_ENTER": str(enter_codex),
            "TEST_PARALLEL_WAIT": str(enter_claude),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p_claude = subprocess.Popen(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--agent",
            "claude",
            "--prompt",
            "Parallel claude worktree",
            "--target-repo",
            str(wt_b),
        ],
        env={
            **env_base,
            "TEST_PARALLEL_ENTER": str(enter_claude),
            "TEST_PARALLEL_WAIT": str(enter_codex),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out_c, err_c = p_codex.communicate(timeout=20)
    out_cl, err_cl = p_claude.communicate(timeout=20)
    assert p_codex.returncode == 0, f"codex parallel failed: stdout={out_c}\nstderr={err_c}"
    assert p_claude.returncode == 0, f"claude parallel failed: stdout={out_cl}\nstderr={err_cl}"
    c_rec = json.loads(codex_log.read_text(encoding="utf-8").splitlines()[-1])
    assert "--sandbox" in c_rec["argv"] and "workspace-write" in c_rec["argv"]
    assert c_rec["argv"][c_rec["argv"].index("-m") + 1] == "gpt-6.3-astra"
    assert 'service_tier="default"' in c_rec["argv"]
    assert "features.fast_mode=false" in c_rec["argv"]
    assert 'model_reasoning_effort="high"' in c_rec["argv"]
    cl_rec = json.loads(claude_log.read_text(encoding="utf-8").splitlines()[-1])
    assert "-p" in cl_rec["argv"]
    assert json.loads(cl_rec["argv"][cl_rec["argv"].index("--settings") + 1]) == {"fastMode": False}
    assert cl_rec["argv"][cl_rec["argv"].index("--model") + 1] == "claude-opus-5-5"

    # 6. Offline routine authoring falls back cleanly to local Ollama without calling cloud agy.
    class _OllamaHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"models":[]}')

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        r_off = subprocess.run(
            [
                BASH_BIN,
                str(script),
                "--once",
                "--role",
                "author",
                "--prompt",
                "Offline edit",
                "--target-repo",
                str(wt_a),
            ],
            env={
                **env_base,
                "MAC_CONVERGENCE_OFFLINE": "1",
                "LOCAL_OLLAMA_URL": f"http://127.0.0.1:{srv.server_address[1]}",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_off.returncode == 0, f"stdout={r_off.stdout}\nstderr={r_off.stderr}"
        off_doc = json.loads(r_off.stdout)
        assert off_doc["per_runtime"]["codex"]["mode"] == "codex_local_ollama_author"
        assert len(agy_log.read_text(encoding="utf-8").splitlines()) == prior_agy_count
    finally:
        srv.shutdown()
        srv.server_close()

    # 7. orca_mac_remote_serve.sh plan emits native Antigravity Gemini 4 Neon xhigh selector.
    r_plan = subprocess.run(
        [BASH_BIN, str(remote_helper), "plan", "--dry-run"],
        env={
            "HOME": str(home_dir),
            "PATH": "/usr/bin:/bin",
            "PYTHON_BIN": sys.executable,
            "MAC_TAILSCALE_APP_BIN": str(tmp_path / "missing_tailscale"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_plan.returncode == 0, r_plan.stderr
    plan_doc = json.loads(r_plan.stdout)
    assert (
        "--agent antigravity --model gemini-4-neon-xhigh"
        in (plan_doc["commands"]["dispatch_from_noesis"])
    )


def test_offline_audit_eligibility_matrix_and_admission_controls(tmp_path: Path) -> None:
    """Enforce offline eligibility before any worker or login probe across all selectors."""
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    repo = tmp_path / "disposable_repo"
    repo.mkdir()
    git_env = {
        "PATH": "/usr/bin:/bin",
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run([git_bin, "init", "-q", str(repo)], env=git_env, check=True)
    (repo / "README.md").write_text("# fixture\n", encoding="utf-8")
    subprocess.run([git_bin, "-C", str(repo), "add", "README.md"], env=git_env, check=True)
    subprocess.run(
        [git_bin, "-C", str(repo), "commit", "-q", "-m", "init"], env=git_env, check=True
    )

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    inv_log = tmp_path / "invocations.jsonl"

    (mock_bin / "codex").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        f"with open({str(inv_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'codex', 'argv': sys.argv[1:]}) + '\\n')\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'login':\n"
        "    sys.exit(int(os.environ.get('MOCK_CODEX_LOGIN_RC', '0')))\n"
        "out_p = sys.argv[sys.argv.index('-o') + 1] if '-o' in sys.argv else None\n"
        "if out_p:\n"
        "    payload = json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'codex ok'})\n"
        "    pathlib.Path(out_p).write_text(payload + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)

    (mock_bin / "claude").write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "prompt_in = sys.stdin.read()\n"
        f"with open({str(inv_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'claude', 'argv': sys.argv[1:], "
        "'stdin': prompt_in}) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'claude ok'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "claude").chmod(0o755)

    (mock_bin / "agy").write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"with open({str(inv_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'antigravity', 'argv': sys.argv[1:]}) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'agy ok'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "agy").chmod(0o755)

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    base_env = {
        "HOME": str(home_dir),
        "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        "TMPDIR": str(tmp_path),
        "PYTHON_BIN": sys.executable,
        "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
        "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
        "PROBE_TIMEOUT_SECS": "0.5",
    }

    def _run_case(
        args: list[str], extra_env: dict[str, str] | None = None
    ) -> tuple[subprocess.CompletedProcess[str], list[dict[str, object]]]:
        if inv_log.exists():
            inv_log.unlink()
        env = {**base_env, **(extra_env or {})}
        proc = subprocess.run(
            [BASH_BIN, str(script), "--once", "--target-repo", str(repo), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        calls = (
            [json.loads(ln) for ln in inv_log.read_text(encoding="utf-8").splitlines()]
            if inv_log.exists()
            else []
        )
        return proc, calls

    # 1. Online refusing admission blocks default and every explicit selector before login/worker.
    for extra_args in ([], ["--agent", "codex"], ["--agent", "claude"], ["--agent", "antigravity"]):
        r_hold, calls = _run_case([*extra_args, "--admission-cmd", "exit 3"])
        assert r_hold.returncode == 3, f"{extra_args}: rc={r_hold.returncode} err={r_hold.stderr}"
        assert "HOLD:" in r_hold.stderr
        assert calls == [], f"Expected zero calls on HOLD for {extra_args}, got {calls}"

    # 2. Online explicit selection with passing admission runs only the selected worker.
    for agent_name in ("codex", "claude", "antigravity"):
        r_on, calls = _run_case(["--agent", agent_name, "--admission-cmd", "exit 0"])
        assert r_on.returncode == 0, f"{agent_name}: {r_on.stdout}\n{r_on.stderr}"
        assert json.loads(r_on.stdout)["verdict"] == "PASS"
        assert {c["worker"] for c in calls} == {agent_name}

    # 3. Offline with local Ollama AVAILABLE.
    class _OllamaHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"models":[]}')

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        ollama_up = f"http://127.0.0.1:{srv.server_address[1]}"
        off_up = {"MAC_CONVERGENCE_OFFLINE": "1", "LOCAL_OLLAMA_URL": ollama_up}

        # 3a. Default audit offline + Ollama up (with and without refusing admission):
        #     ONLY Codex local Ollama runs; Claude skipped_offline; ZERO codex login probes.
        for adm_args in ([], ["--admission-cmd", "exit 3"]):
            r_def, calls = _run_case(adm_args, off_up)
            assert r_def.returncode == 0, f"{adm_args}: {r_def.stdout}\n{r_def.stderr}"
            doc = json.loads(r_def.stdout)
            assert doc["verdict"] == "PASS"
            assert doc["executed_workers"] == 1
            assert doc["per_runtime"]["codex"]["mode"] == "codex_local_ollama_readonly"
            assert doc["per_runtime"]["claude"]["mode"] == "skipped_offline"
            assert len(calls) == 1
            assert calls[0]["worker"] == "codex"
            argv = calls[0]["argv"]
            assert isinstance(argv, list)
            assert argv[0] == "exec"
            assert 'model_provider="ollama"' in argv

        # 3b. Explicit Codex offline + Ollama up (with and without refusing admission):
        for adm_args in ([], ["--admission-cmd", "exit 3"]):
            r_cx, calls = _run_case(["--agent", "codex", *adm_args], off_up)
            assert r_cx.returncode == 0, f"{adm_args}: {r_cx.stdout}\n{r_cx.stderr}"
            doc = json.loads(r_cx.stdout)
            assert doc["verdict"] == "PASS"
            assert doc["per_runtime"]["codex"]["mode"] == "codex_local_ollama_readonly"
            assert len(calls) == 1
            assert calls[0]["worker"] == "codex"
            cx_argv = calls[0]["argv"]
            assert isinstance(cx_argv, list)
            assert cx_argv[0] == "exec"

        # 3c. Explicit cloud-only Claude & Antigravity offline + Ollama up -> fail closed exit 78.
        for role in ("audit", "author", "coordinate"):
            for cloud_agent in ("claude", "antigravity"):
                for adm_args in ([], ["--admission-cmd", "exit 3"]):
                    r_bad, calls = _run_case(
                        ["--role", role, "--agent", cloud_agent, *adm_args], off_up
                    )
                    assert r_bad.returncode == 78, (
                        f"{role}/{cloud_agent}/{adm_args}: rc={r_bad.returncode} err={r_bad.stderr}"
                    )
                    assert "FAIL-CLOSED:" in r_bad.stderr
                    assert calls == []
    finally:
        srv.shutdown()
        srv.server_close()

    # 4. Offline with local Ollama UNAVAILABLE.
    off_down = {"MAC_CONVERGENCE_OFFLINE": "1", "LOCAL_OLLAMA_URL": "http://127.0.0.1:1"}
    for sel_args in ([], ["--agent", "codex"]):
        for adm_args in ([], ["--admission-cmd", "exit 3"]):
            r_unavail, calls = _run_case([*sel_args, *adm_args], off_down)
            assert r_unavail.returncode == 0, f"{sel_args}: {r_unavail.stdout}\n{r_unavail.stderr}"
            doc = json.loads(r_unavail.stdout)
            assert doc["verdict"] == "WARN_NO_MODEL_WORKERS"
            assert doc["executed_workers"] == 0
            assert doc["per_runtime"]["codex"]["mode"] == "skipped_offline"
            if not sel_args:
                assert doc["per_runtime"]["claude"]["mode"] == "skipped_offline"
            assert calls == [], f"Expected zero worker/login calls, got {calls}"

    for cloud_agent in ("claude", "antigravity"):
        for adm_args in ([], ["--admission-cmd", "exit 3"]):
            r_bad2, calls = _run_case(["--agent", cloud_agent, *adm_args], off_down)
            assert r_bad2.returncode == 78
            assert "FAIL-CLOSED:" in r_bad2.stderr
            assert calls == []


def test_custom_prompt_preserves_json_contract_and_strict_three_field_validator(
    tmp_path: Path,
) -> None:
    """Custom prompts retain JSON response instructions and validator enforces all 3 fields."""
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    proj = tmp_path / "proj"
    proj.mkdir()
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    rec_log = tmp_path / "prompts.jsonl"

    (mock_bin / "agy").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "prompt = sys.argv[sys.argv.index('--print') + 1]\n"
        f"with open({str(rec_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'antigravity', 'prompt': prompt}) + '\\n')\n"
        "default_reply = json.dumps(\n"
        "    {'open_gaps': [], 'verdict': 'PASS', 'summary': 'fixture complete'}\n"
        ")\n"
        "sys.stdout.write(os.environ.get('MOCK_REPLY', default_reply) + '\\n')\n",
        encoding="utf-8",
    )
    (mock_bin / "agy").chmod(0o755)

    (mock_bin / "codex").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'login':\n"
        "    sys.exit(0)\n"
        "prompt = sys.argv[-1]\n"
        f"with open({str(rec_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'codex', 'prompt': prompt}) + '\\n')\n"
        "out_p = sys.argv[sys.argv.index('-o') + 1]\n"
        "reply = os.environ.get('MOCK_REPLY', "
        "json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'fixture complete'}))\n"
        "pathlib.Path(out_p).write_text(reply + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)

    (mock_bin / "claude").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "prompt = sys.stdin.read()\n"
        f"with open({str(rec_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'claude', 'prompt': prompt}) + '\\n')\n"
        "default_reply = json.dumps(\n"
        "    {'open_gaps': [], 'verdict': 'PASS', 'summary': 'fixture complete'}\n"
        ")\n"
        "sys.stdout.write(os.environ.get('MOCK_REPLY', default_reply) + '\\n')\n",
        encoding="utf-8",
    )
    (mock_bin / "claude").chmod(0o755)

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    base_env = {
        "HOME": str(home_dir),
        "TMPDIR": str(tmp_path),
        "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        "PYTHON_BIN": sys.executable,
        "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
        "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
        "PROBE_TIMEOUT_SECS": "0.5",
    }

    def _run_prompt(
        args: list[str], reply: str | None = None
    ) -> tuple[subprocess.CompletedProcess[str], list[dict[str, str]]]:
        if rec_log.exists():
            rec_log.unlink()
        env = dict(base_env)
        if reply is not None:
            env["MOCK_REPLY"] = reply
        proc = subprocess.run(
            [BASH_BIN, str(script), "--once", "--target-repo", str(proj), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        recs = (
            [json.loads(ln) for ln in rec_log.read_text(encoding="utf-8").splitlines()]
            if rec_log.exists()
            else []
        )
        return proc, recs

    # 1. Custom task keeps BOTH custom text AND JSON contract across all ordinary roles/workers.
    custom_task = "List changed filenames"
    for role, agent_args, expected_workers in (
        ("author", [], {"antigravity"}),
        ("author", ["--agent", "codex"], {"codex"}),
        ("author", ["--agent", "claude"], {"claude"}),
        ("coordinate", [], {"antigravity"}),
        ("coordinate", ["--agent", "codex"], {"codex"}),
        ("coordinate", ["--agent", "claude"], {"claude"}),
        ("audit", [], {"codex", "claude"}),
        ("audit", ["--agent", "claude"], {"claude"}),
        ("audit", ["--agent", "antigravity"], {"antigravity"}),
    ):
        proc, recs = _run_prompt(["--role", role, *agent_args, "--prompt", custom_task])
        assert proc.returncode == 0, f"{role}/{agent_args}: {proc.stdout}\n{proc.stderr}"
        assert {r["worker"] for r in recs} == expected_workers
        for rec in recs:
            assert custom_task in rec["prompt"]
            for field in ("open_gaps", "verdict", "summary"):
                assert field in rec["prompt"], f"{role}/{rec['worker']} missing {field}"
            if role == "audit":
                assert "Strictly READ-ONLY" in rec["prompt"]

    # 2. Existing default prompts carry all three contract fields for every role.
    for role in ("audit", "author", "coordinate"):
        proc, recs = _run_prompt(["--role", role])
        assert proc.returncode == 0, f"default {role}: {proc.stdout}\n{proc.stderr}"
        assert recs
        for rec in recs:
            for field in ("open_gaps", "verdict", "summary"):
                assert field in rec["prompt"], f"default {role} missing {field}"

    # 3. Normal validator accepts complete replies and refuses missing/malformed fields.
    r_ok, _ = _run_prompt(
        ["--role", "author", "--prompt", custom_task],
        reply='{"open_gaps":[],"verdict":"PASS","summary":"fixture complete"}',
    )
    assert r_ok.returncode == 0
    assert json.loads(r_ok.stdout)["verdict"] == "PASS"

    for label, bad_reply, expected_failure in (
        ("plain_text", "README.md", "worker_invalid_json:antigravity"),
        ("missing_summary", '{"open_gaps":[],"verdict":"PASS"}', "worker_invalid_json:antigravity"),
        (
            "blank_summary",
            '{"open_gaps":[],"verdict":"PASS","summary":"   "}',
            "worker_invalid_json:antigravity",
        ),
        (
            "non_string_summary",
            '{"open_gaps":[],"verdict":"PASS","summary":123}',
            "worker_invalid_json:antigravity",
        ),
        (
            "non_list_open_gaps",
            '{"open_gaps":"none","verdict":"PASS","summary":"ok"}',
            "worker_invalid_json:antigravity",
        ),
        (
            "non_string_gap_elem",
            '{"open_gaps":[123],"verdict":"PASS","summary":"ok"}',
            "worker_invalid_json:antigravity",
        ),
        (
            "missing_verdict",
            '{"open_gaps":[],"summary":"ok"}',
            "worker_invalid_json:antigravity",
        ),
        (
            "non_string_verdict",
            '{"open_gaps":[],"verdict":true,"summary":"ok"}',
            "worker_invalid_json:antigravity",
        ),
        (
            "invalid_verdict_token",
            '{"open_gaps":[],"verdict":"BOGUS","summary":"ok"}',
            "worker_verdict_bogus:antigravity",
        ),
    ):
        r_bad, _ = _run_prompt(["--role", "author", "--prompt", custom_task], reply=bad_reply)
        assert r_bad.returncode == 1, f"{label}: expected exit 1, got {r_bad.returncode}"
        bad_doc = json.loads(r_bad.stdout)
        assert bad_doc["verdict"] == "FAIL", f"{label}: {bad_doc}"
        assert expected_failure in bad_doc["worker_failures"], f"{label}: {bad_doc}"


def test_convergence_loop_decisive_cautious_sentinel_and_claude_budgets(
    tmp_path: Path,
) -> None:
    """Verify --ordering decisive-cautious handoff, Sentinel audit rubric, and Claude budgets."""
    script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    proj = tmp_path / "proj"
    proj.mkdir()
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    order_log = tmp_path / "order.jsonl"

    (mock_bin / "codex").write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'login':\n"
        "    sys.exit(0)\n"
        "prompt = sys.argv[-1]\n"
        f"with open({str(order_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'codex', 'prompt': prompt}) + '\\n')\n"
        "out_p = sys.argv[sys.argv.index('-o') + 1]\n"
        "payload = {'open_gaps': ['seat1-finding-alpha'], 'verdict': 'WARN', "
        "'summary': 'seat1 done'}\n"
        "pathlib.Path(out_p).write_text(json.dumps(payload) + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)

    (mock_bin / "claude").write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "prompt = sys.stdin.read()\n"
        f"with open({str(order_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'worker': 'claude', 'argv': sys.argv[1:], 'prompt': prompt, "
        "'stop_cap': os.environ.get('CLAUDE_CODE_STOP_HOOK_BLOCK_CAP')}) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'sentinel verified'}))\n",
        encoding="utf-8",
    )
    (mock_bin / "claude").chmod(0o755)

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    base_env = {
        "HOME": str(home_dir),
        "TMPDIR": str(tmp_path),
        "PATH": f"{mock_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        "PYTHON_BIN": sys.executable,
        "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
        "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
        "PROBE_TIMEOUT_SECS": "0.5",
    }

    # 1. Dry-run reports decisive-cautious ordering, Sentinel rubric flag, and Claude outer budgets.
    r_dry = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--dry-run",
            "--ordering",
            "decisive-cautious",
            "--target-repo",
            str(proj),
        ],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_dry.returncode == 0, f"stdout={r_dry.stdout}\nstderr={r_dry.stderr}"
    dry_doc = json.loads(r_dry.stdout)
    assert dry_doc["ordering"] == "decisive-cautious"
    assert dry_doc["sentinel_rubric_active"] is True
    assert dry_doc["claude_outer_budgets"] == {
        "max_turns": 14,
        "max_budget_usd": "5.00",
        "stop_hook_block_cap": 8,
    }
    assert "--max-turns" in dry_doc["launch_routing"]["claude_normal_speed"]
    assert "--max-budget-usd" in dry_doc["launch_routing"]["claude_normal_speed"]

    # 2. Live decisive-cautious audit runs Seat 1 (codex) strictly before Seat 2 (Sentinel claude),
    #    passes Seat 1's output excerpt for falsification, and enforces Claude budgets + stop cap.
    r_seq = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--ordering",
            "decisive-cautious",
            "--target-repo",
            str(proj),
        ],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_seq.returncode == 0, f"stdout={r_seq.stdout}\nstderr={r_seq.stderr}"
    seq_doc = json.loads(r_seq.stdout)
    assert seq_doc["ordering"] == "decisive-cautious"
    assert seq_doc["sentinel_rubric_active"] is True
    assert seq_doc["claude_outer_budgets"]["stop_hook_block_cap"] == 8
    events = [json.loads(ln) for ln in order_log.read_text(encoding="utf-8").splitlines()]
    assert [e["worker"] for e in events] == ["codex", "claude"]
    assert "low-openness, low-agreeableness Sentinel" in events[0]["prompt"]
    assert "low-openness, low-agreeableness Sentinel" in events[1]["prompt"]
    assert "seat1-finding-alpha" in events[1]["prompt"]
    assert "verify or falsify" in events[1]["prompt"]
    cl_argv = events[1]["argv"]
    assert cl_argv[cl_argv.index("--max-turns") + 1] == "14"
    assert cl_argv[cl_argv.index("--max-budget-usd") + 1] == "5.00"
    assert events[1]["stop_cap"] == "8"

    # 3. Claude author role also enforces configurable --max-turns, --max-budget-usd, and stop cap.
    order_log.unlink()
    r_auth = subprocess.run(
        [
            BASH_BIN,
            str(script),
            "--once",
            "--role",
            "author",
            "--agent",
            "claude",
            "--prompt",
            "Bounded author change",
            "--target-repo",
            str(proj),
        ],
        env={
            **base_env,
            "MAC_CONVERGENCE_CLAUDE_MAX_TURNS": "20",
            "MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD": "3.50",
            "CLAUDE_CODE_STOP_HOOK_BLOCK_CAP": "6",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_auth.returncode == 0, f"stdout={r_auth.stdout}\nstderr={r_auth.stderr}"
    auth_events = [json.loads(ln) for ln in order_log.read_text(encoding="utf-8").splitlines()]
    assert len(auth_events) == 1 and auth_events[0]["worker"] == "claude"
    auth_argv = auth_events[0]["argv"]
    assert auth_argv[auth_argv.index("--max-turns") + 1] == "20"
    assert auth_argv[auth_argv.index("--max-budget-usd") + 1] == "3.50"
    assert auth_events[0]["stop_cap"] == "6"

    # 4. Invalid ordering or invalid outer-loop budgets fail closed before launching workers.
    order_log.unlink()
    r_bad_ord = subprocess.run(
        [BASH_BIN, str(script), "--dry-run", "--ordering", "bogus", "--target-repo", str(proj)],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_bad_ord.returncode == 2
    for bad_env in (
        {"MAC_CONVERGENCE_CLAUDE_MAX_TURNS": "0"},
        {"MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD": "0"},
        {"MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD": "-1.5"},
        {"CLAUDE_CODE_STOP_HOOK_BLOCK_CAP": "0"},
    ):
        r_bad = subprocess.run(
            [BASH_BIN, str(script), "--once", "--agent", "claude", "--target-repo", str(proj)],
            env={**base_env, **bad_env},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bad.returncode == 78, f"{bad_env}: rc={r_bad.returncode} err={r_bad.stderr}"
    assert not order_log.exists()
