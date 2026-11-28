"""Tests for M3 Mac research portals/loop, M5 Noesis federation, and Inspect AI evals."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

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

BASH_BIN = shutil.which("bash") or "/bin/bash"
PLUGIN_DIR = REPO_ROOT / "plugins" / "noesis-remote-bridge"
TEMPLATES_DIR = REPO_ROOT / "templates"
SCRIPTS_DIR = REPO_ROOT / "scripts"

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
        "https://user@noesis.example.ts.net:9200",
    ):
        env_bad = dict(os.environ)
        env_bad["NOESIS_XERJ_URL"] = bad_url
        r_bad = subprocess.run(
            [BASH_BIN, str(launcher)], env=env_bad, capture_output=True, text=True, check=False
        )
        assert r_bad.returncode == 78, f"expected exit 78 for {bad_url}, got {r_bad.returncode}"
        assert "non_tailnet_or_non_loopback_url" in r_bad.stderr

    env_off = dict(os.environ)
    env_off["NOESIS_XERJ_URL"] = "http://127.0.0.1:1"
    env_off["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
    r_off = subprocess.run(
        [BASH_BIN, str(launcher)], env=env_off, capture_output=True, text=True, check=False
    )
    assert r_off.returncode in (75, 127)


def test_federation_templates_and_acl_invariants() -> None:
    contract = json.loads(
        (TEMPLATES_DIR / "noesis_federation_contract.json").read_text(encoding="utf-8")
    )
    assert contract["schema_version"] == "mac.noesis-federation-contract.v1"
    mac_inv = contract["peers"]["mac"]["invariants"]
    assert mac_inv["mac_broker_ports"] == 0
    assert mac_inv["domain_neutral_global_scope"] is True
    assert mac_inv["bridge_plugin_default_disabled"] is True
    assert contract["transport"]["tailscale_host_env"] == "NOESIS_TAILSCALE_HOST"
    assert contract["workflows"]["offline_degradation"]["auto_flush_on_reconnect"] is False

    acl = json.loads((TEMPLATES_DIR / "tailnet_acl_snippet.hujson").read_text(encoding="utf-8"))
    assert acl["ssh"] == []
    dsts = [d for rule in acl["acls"] for d in rule["dst"]]
    for bport in FORBIDDEN_BROKER_PORTS:
        assert not any(d.endswith(f":{bport}") for d in dsts)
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

    # Negative tests: broker and CDP ports (incl. 4002 and 9223) MUST be refused with exit 78.
    for forbidden_port in ("4002", "9223"):
        env_bp = dict(os.environ)
        env_bp["MAC_MARIMO_PORT"] = forbidden_port
        r_bp = subprocess.run(
            [BASH_BIN, str(script), "--dry-run"],
            env=env_bp,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_bp.returncode == 78, f"expected exit 78 for port {forbidden_port}"
        assert "MAC_BROKER_PORTS=0" in r_bp.stderr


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
    assert payload["mac_broker_ports"] == 0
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
            "PATH": "/usr/bin:/bin",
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
        assert proc.returncode == 0, proc.stderr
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
        mock_ssh = mock_bin / "ssh"
        mock_ssh.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "cat >/dev/null\n"
            f'printf "%s\\n" "$*" >> "{ssh_log}"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        mock_ssh.chmod(0o755)

        # Local ephemeral TCP listener so cmd_probe sees ssh_ok=true immediately on loopback.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(5)
            ephemeral_port = srv.getsockname()[1]

            queue_dir = tmp_path / "queue"
            env = dict(os.environ)
            env["NOESIS_QUEUE_DIR"] = str(queue_dir)
            env["NOESIS_SSH_HOST"] = "noesis-mock"
            env["NOESIS_TAILSCALE_HOST"] = "127.0.0.1"
            env["NOESIS_SSH_PORT"] = str(ephemeral_port)
            env["NOESIS_ORCA_PORT"] = "1"
            env["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
            env["PATH"] = f"{mock_bin}:{env.get('PATH', '/usr/bin:/bin')}"

            jobs = [
                ("job-01", "systemd", "echo one"),
                ("job-02", "tmux", "echo two"),
                ("job-03", "systemd", "echo three"),
            ]
            for jid, kind, cmd in jobs:
                r_add = subprocess.run(
                    [
                        BASH_BIN,
                        str(script),
                        "queue-add",
                        "--id",
                        jid,
                        "--kind",
                        kind,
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

            remaining = json.loads(
                subprocess.check_output([BASH_BIN, str(script), "queue-list"], env=env, text=True)
            )
            assert remaining == [], f"Expected all 3 queued jobs flushed, remaining: {remaining}"

            flushed_lines = [
                json.loads(line)["id"]
                for line in (queue_dir / "flushed_jobs.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            assert flushed_lines == ["job-01", "job-02", "job-03"]
            assert len(ssh_log.read_text(encoding="utf-8").splitlines()) == 3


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
