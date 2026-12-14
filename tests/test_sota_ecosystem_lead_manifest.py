"""Unit tests for scripts/sota_ecosystem_lead_manifest.py (offline, deterministic)."""

from __future__ import annotations

import json
import plistlib
import stat
from pathlib import Path
from typing import Any

import pytest
from evals import sota_mac_genai_eval as genai_eval
from scripts import sota_ecosystem_lead_manifest as mod


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _build_clean_fixtures(tmp_path: Path) -> dict[str, Path]:
    reports = tmp_path / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    _write_json(
        reports / "sota-mac-genai-eval-latest.json",
        {
            "schema_version": "mac.sota-genai-eval.v1",
            "generated_utc": "2026-12-09T12:00:00Z",
            "overall_verdict": "PASS",
            "assertions_passed": 6,
            "assertions_total": 6,
            "failed_assertion_ids": [],
            "upstream_runtime_inventory": {"otel_sdk_span_recorded": True},
        },
    )

    remote_probe = _write_json(
        tmp_path / "remote_probe.json",
        {
            "remote_reachable": True,
            "mlflow_http_status": 200,
            "otel_traces_http_status": 200,
            "inspect_logs_count": 42,
            "sota_runtime_probes": {
                "mlflow_live": True,
                "otel_live": True,
                "pydantic_ai_scheduled_active": True,
                "dbos_scheduled_active": True,
                "promptfoo_scheduled_active": True,
                "dspy_runtime_active": True,
                "harbor_runtime_wired": False,
            },
        },
    )

    eval_wave = _write_json(
        tmp_path / "eval_wave.json",
        {
            "active_wave": "wave-15",
            "batches_settled": 12,
            "batches_total": 12,
            "eval_accuracy_pct": 99.5,
            "cases_passed": 199,
            "cases_total": 200,
            "reconcile_verdict": "OK",
        },
    )

    orca_bots = _write_json(
        tmp_path / "orca_bots.json",
        {
            "ok": True,
            "result": {
                "bots": [
                    {
                        "name": "MAC-FOUNDATION-BOT",
                        "agent": "antigravity",
                        "paused": False,
                        "specialty": "Layer-A Mac foundation",
                    },
                    {
                        "name": "REMOTE-OPS-BOT",
                        "agent": "antigravity",
                        "paused": False,
                        "specialty": "Remote CI ops",
                        "server": {"name": "remote-peer"},
                    },
                    {
                        "name": "BRIDGE-BOT",
                        "agent": "claude",
                        "paused": False,
                        "specialty": "Cross-plane verification",
                    },
                ],
                "unreachable": [],
                "clients": [{"name": "Thin-Viewer", "bots": []}],
            },
        },
    )

    lead_groups = _write_json(
        tmp_path / "lead_groups.json",
        {
            "groups": mod.DEFAULT_LEAD_GROUP_METADATA,
            "bot_to_lead": {
                "BRIDGE-BOT": "CROSS-PLANE-BRIDGE-LEAD",
            },
        },
    )

    claude_cfg = _write_json(
        tmp_path / "claude.json",
        {
            "mcpServers": {
                "codebase-memory-mcp": {"type": "stdio"},
                "xerj": {"type": "stdio"},
            },
            "projects": {
                "/opt/example/workspace-a": {"mcpServers": {"xerj": {"type": "stdio"}}},
                "/opt/example/approved-plugin": {"mcpServers": {"custom-tool": {"type": "http"}}},
            },
        },
    )

    lsof_txt = tmp_path / "lsof.txt"
    lsof_txt.write_text(
        "COMMAND   PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        "marimo    101 ops  11u IPv4 0x1 0t0 TCP 127.0.0.1:2718 (LISTEN)\n"
        "mlflow    102 ops  12u IPv4 0x2 0t0 TCP 127.0.0.1:5250 (LISTEN)\n",
        encoding="utf-8",
    )

    la_dir = tmp_path / "LaunchAgents"
    la_dir.mkdir()
    (la_dir / "org.xerj.local.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": "org.xerj.local",
                "ProgramArguments": ["/opt/example/bin/xerj", "--host", "127.0.0.1"],
            }
        )
    )

    return {
        "reports": reports,
        "remote_probe": remote_probe,
        "eval_wave": eval_wave,
        "orca_bots": orca_bots,
        "lead_groups": lead_groups,
        "claude_cfg": claude_cfg,
        "lsof": lsof_txt,
        "launch_agents": la_dir,
    }


def test_full_3lane_offline_build_atomic_0600_and_genai_eval_interop(tmp_path: Path) -> None:
    fx = _build_clean_fixtures(tmp_path)
    out_json = fx["reports"] / "sota-ecosystem-lead-manifest-latest.json"
    out_md = fx["reports"] / "sota-ecosystem-lead-manifest-latest.md"

    rc = mod.main(
        [
            "--offline",
            "--reports-dir",
            str(fx["reports"]),
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
            "--remote-probe-json",
            str(fx["remote_probe"]),
            "--eval-wave-json",
            str(fx["eval_wave"]),
            "--orca-bots-json",
            str(fx["orca_bots"]),
            "--lead-groups-json",
            str(fx["lead_groups"]),
            "--claude-config-path",
            str(fx["claude_cfg"]),
            "--allowed-mcp-scope",
            "/opt/example/approved-plugin",
            "--lsof-fixture",
            str(fx["lsof"]),
            "--launch-agents-dir",
            str(fx["launch_agents"]),
        ]
    )
    assert rc == 0
    assert out_json.is_file() and out_md.is_file()
    assert stat.S_IMODE(out_json.stat().st_mode) == 0o600
    assert stat.S_IMODE(out_md.stat().st_mode) == 0o600

    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["schema_version"] == mod.SCHEMA_VERSION
    assert doc["domain_neutral_enforced"] is True
    assert doc["summary"]["overall_verdict"] == "HEALTHY"
    assert doc["summary"]["lanes_present"] == 3
    assert doc["summary"]["lanes_healthy"] == 3
    assert doc["invariants"]["all_invariants_ok"] is True
    assert doc["invariants"]["mac_broker_ports"] == 0
    assert doc["invariants"]["domain_bleed_count"] == 0
    assert doc["lanes"]["sota_frameworks_eval"]["eval_wave_summary"]["active_wave"] == "wave-15"

    counts = {g["lead"]: g["bot_count"] for g in doc["lead_ownership_groups"]}
    assert counts == {
        "REMOTE-INFRA-LEAD": 1,
        "MAC-FOUNDATION-LEAD": 1,
        "CROSS-PLANE-BRIDGE-LEAD": 1,
    }
    assert "Consolidated Telemetry Matrix" in out_md.read_text(encoding="utf-8")

    # Generated manifest passes evals/sota_mac_genai_eval.py directly (6/6 PASS)
    receipt = genai_eval.evaluate_reports_dir(fx["reports"])
    assert receipt.overall_verdict == "PASS"
    assert receipt.assertions_passed == 6
    assert receipt.assertions_total == 6


def test_plugin_lane_hook_and_degraded_propagation(tmp_path: Path) -> None:
    fx = _build_clean_fixtures(tmp_path)
    plugin_ok = _write_json(
        tmp_path / "plugin_healthy.json",
        {
            "lane_id": "CUSTOM_LAB",
            "name": "External Lab Lane",
            "status": "HEALTHY",
            "primary_metric": "runs=5",
            "guardrail": "external-policy",
            "lead_owner": "LAB-LEAD",
        },
    )
    manifest_ok = mod.build_manifest(
        reports_dir=fx["reports"],
        offline=True,
        remote_probe_json=fx["remote_probe"],
        orca_bots_json=fx["orca_bots"],
        claude_config_path=fx["claude_cfg"],
        allowed_mcp_scopes=frozenset({"/opt/example/approved-plugin"}),
        lsof_fixture=fx["lsof"],
        launch_agents_dir=fx["launch_agents"],
        plugin_lane_paths=[plugin_ok],
    )
    assert manifest_ok["summary"]["lanes_present"] == 4
    assert manifest_ok["summary"]["overall_verdict"] == "HEALTHY"
    assert "plugin_custom_lab" in manifest_ok["lanes"]

    plugin_deg = _write_json(
        tmp_path / "plugin_degraded.json",
        {
            "lane_id": "CUSTOM_LAB",
            "name": "External Lab Lane",
            "status": "DEGRADED",
            "degraded_reasons": ["queue_stalled"],
        },
    )
    manifest_deg = mod.build_manifest(
        reports_dir=fx["reports"],
        offline=True,
        remote_probe_json=fx["remote_probe"],
        orca_bots_json=fx["orca_bots"],
        claude_config_path=fx["claude_cfg"],
        allowed_mcp_scopes=frozenset({"/opt/example/approved-plugin"}),
        lsof_fixture=fx["lsof"],
        launch_agents_dir=fx["launch_agents"],
        plugin_lane_paths=[plugin_deg],
    )
    assert manifest_deg["summary"]["overall_verdict"] == "DEGRADED"
    assert "CUSTOM_LAB:queue_stalled" in manifest_deg["summary"]["degraded_reasons"]


def test_lsof_detects_forbidden_broker_ports_airplay_and_wildcard_portals() -> None:
    sample = (
        "java   100 ops 5u IPv4 0x1 0t0 TCP 127.0.0.1:4002 (LISTEN)\n"
        "marimo 200 ops 6u IPv4 0x2 0t0 TCP *:2719 (LISTEN)\n"
        "python 300 ops 7u IPv4 0x3 0t0 TCP 127.0.0.1:5000 (LISTEN)\n"
    )
    res = mod.parse_lsof_ports(sample)
    assert res["mac_broker_ports"] == 1
    assert res["broker_port_hits"][0]["port"] == 4002
    assert res["wildcard_portal_binds_count"] == 1
    assert res["wildcard_portal_hits"][0]["port"] == 2719
    assert len(res["airplay_conflict_hits"]) == 1


def test_mcp_config_allowlist_detects_global_and_unapproved_project_bleed(tmp_path: Path) -> None:
    bad_cfg = _write_json(
        tmp_path / "bad_claude.json",
        {
            "mcpServers": {"unexpected-domain-mcp": {"type": "http"}},
            "projects": {
                "/opt/example/unapproved-project": {
                    "mcpServers": {"custom-project-mcp": {"type": "http"}}
                },
                "/opt/example/approved-project": {
                    "mcpServers": {"custom-project-mcp": {"type": "http"}}
                },
            },
        },
    )
    errs: list[str] = []
    res = mod.inspect_mcp_config_isolation(
        bad_cfg,
        errs,
        allowed_project_scopes=frozenset({"/opt/example/approved-project"}),
    )
    assert res["isolation_verified"] is False
    assert res["root_unexpected_servers"] == ["unexpected-domain-mcp"]
    assert len(res["unexpected_project_scopes"]) == 1
    assert res["domain_bleed_count"] == 2


def test_secret_redaction_and_fail_soft_empty_offline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tok = "sk" + "-ant-test00-" + "X" * 16
    fake_bearer = "Bea" + "rer " + "a" * 32
    clean = mod._redact_obj(
        {
            "note": f"tok {fake_tok} and {fake_bearer}",
            "api_key": "drop-me",
            "client_secret": "drop-me-too",
            "safe": "ok",
        }
    )
    assert "api_key" not in clean
    assert "client_secret" not in clean
    assert fake_tok not in clean["note"]
    assert "a" * 32 not in clean["note"]
    assert clean["safe"] == "ok"

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    rc = mod.main(
        [
            "--offline",
            "--no-write",
            "--reports-dir",
            str(empty_dir),
            "--claude-config-path",
            str(tmp_path / "missing.json"),
        ]
    )
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema_version"] == mod.SCHEMA_VERSION
    assert doc["summary"]["overall_verdict"] == "DEGRADED"
    assert doc["invariants"]["mac_broker_ports"] == 0

    matrix = doc["lanes"]["sota_frameworks_eval"]["framework_wiring_matrix"]
    omni = next(row for row in matrix if row["component_id"] == "omniroute")
    assert omni["wiring_state"] == "RETIRED_REMOVED"
    assert "Mac binding held" in omni["live_proof_or_gap"]
