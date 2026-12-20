"""Unit tests for evals/sota_mac_genai_eval.py and evals/promptfoo_mac_eval.yaml."""

from __future__ import annotations

import io
import json
import shlex
import stat
import subprocess
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any, Self

import pytest
import yaml
from evals import sota_mac_genai_eval as mod

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


@pytest.mark.parametrize("mode", ["directory", "default", "live"])
def test_retired_live_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    legacy = "sota-ecosystem-lead-manifest-latest.json"
    eco = mod._build_synthetic_scenario("synthetic_clean")
    assert eco["invariants"]["all_invariants_ok"] is True
    assert eco["summary"]["overall_verdict"] == "HEALTHY"
    _write_json(tmp_path / legacy, eco)
    monkeypatch.setenv("SOTA_REPORTS_DIR", str(tmp_path))
    if mode == "directory":
        receipt = mod.evaluate_reports_dir(tmp_path)
    else:
        args = ["--promptfoo-mode", '{"mode":"live"}'] if mode == "live" else []
        assert mod.main(["--strict-exit", "--no-write", *args]) == 1
        receipt = mod.MacGenAiEvalReceipt.model_validate_json(capsys.readouterr().out)
    assert receipt.overall_verdict == "FAIL"
    assert receipt.artifacts_audited == []
    reason = receipt.assertions[0].reason
    assert legacy in reason and "retired" in reason
    assert "scripts/sota_ecosystem_lead_manifest.py" in reason
    assert "no live evidence source" in reason


def test_live_failure_receipt_is_private(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    out_json = tmp_path / "out" / "sota-mac-genai-eval-latest.json"

    rc = mod.main(
        [
            "--reports-dir",
            str(reports),
            "--output-json",
            str(out_json),
        ]
    )
    assert rc == 0
    assert out_json.exists()
    assert stat.S_IMODE(out_json.stat().st_mode) == 0o600

    receipt = mod.MacGenAiEvalReceipt.model_validate_json(out_json.read_text(encoding="utf-8"))
    assert receipt.overall_verdict == "FAIL"


def test_synthetic_clean_passes_all_6_typed_assertions_and_otel_span(tmp_path: Path) -> None:
    receipt = mod._resolve_promptfoo_request('{"mode":"synthetic_clean"}', tmp_path)
    assert receipt.schema_version == mod.SCHEMA_VERSION
    assert receipt.overall_verdict == "PASS"
    assert receipt.assertions_passed == 6
    assert receipt.assertions_total == 6
    assert receipt.failed_assertion_ids == []
    assert receipt.domain_neutral_enforced is True
    assert receipt.mac_broker_ports == 0
    assert receipt.usage.api_cost_usd == 0.0
    assert receipt.usage.input_tokens > 0
    assert receipt.usage.output_tokens > 0
    assert receipt.upstream_runtime_inventory.otel_sdk_span_recorded is True

    attrs = receipt.otel_gen_ai_span_summary.attributes
    assert attrs["gen_ai.system"] == "mac_sota_pydantic_eval"
    assert attrs["gen_ai.operation.name"] == "evaluate_artifacts"
    assert attrs["gen_ai.usage.input_tokens"] == receipt.usage.input_tokens
    assert attrs["gen_ai.usage.output_tokens"] == receipt.usage.output_tokens
    assert attrs["gen_ai.eval.verdict"] == "PASS"
    assert attrs["mac_sota.mac_broker_ports"] == 0
    assert len(receipt.otel_gen_ai_span_summary.trace_id) == 32
    assert len(receipt.otel_gen_ai_span_summary.span_id) == 16

    rspans = receipt.otlp_payload["resourceSpans"]
    assert len(rspans) == 1
    spans = rspans[0]["scopeSpans"][0]["spans"]
    assert len(spans) == 1
    span_attr_keys = {a["key"] for a in spans[0]["attributes"]}
    assert {
        "gen_ai.system",
        "gen_ai.operation.name",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
    }.issubset(span_attr_keys)


def test_negative_controls_fail_closed_for_every_gate() -> None:
    # 1. MAC_BROKER_PORTS > 0
    eco1 = mod._build_synthetic_scenario("synthetic_clean")
    eco1["invariants"]["mac_broker_ports"] = 1
    eco1["lanes"]["mac_foundation_isolation"]["mac_broker_ports"] = 1
    eco1["lanes"]["mac_foundation_isolation"]["broker_port_hits"] = [{"port": 4002}]
    eco1["lanes"]["fleet_and_harness"]["mac_isolation"]["mac_broker_ports"] = 1
    r1 = mod.evaluate_artifact_dicts(ecosystem_doc=eco1, reports_dir_label="synthetic://test")
    assert r1.overall_verdict == "FAIL"
    assert "mac_broker_ports_zero" in r1.failed_assertion_ids
    assert r1.mac_broker_ports == 1

    # 2. Layer-A domain MCP bleed
    eco2 = mod._build_synthetic_scenario("synthetic_clean")
    eco2["invariants"]["domain_bleed_count"] = 1
    eco2["lanes"]["mac_foundation_isolation"]["mcp_isolation"]["isolation_verified"] = False
    eco2["lanes"]["mac_foundation_isolation"]["mcp_isolation"]["root_unexpected_servers"] = [
        "non_foundation_mcp"
    ]
    r2 = mod.evaluate_artifact_dicts(ecosystem_doc=eco2, reports_dir_label="synthetic://test")
    assert r2.overall_verdict == "FAIL"
    assert "layer_a_domain_neutrality" in r2.failed_assertion_ids

    # 3. Wildcard portal bind & AirPlay conflict
    eco3 = mod._build_synthetic_scenario("synthetic_clean")
    eco3["invariants"]["wildcard_portal_binds_count"] = 1
    eco3["lanes"]["mac_foundation_isolation"]["wildcard_portal_hits"] = [
        {"host": "*", "port": 2719}
    ]
    r3 = mod.evaluate_artifact_dicts(ecosystem_doc=eco3, reports_dir_label="synthetic://test")
    assert r3.overall_verdict == "FAIL"
    assert "loopback_only_isolation" in r3.failed_assertion_ids

    # 4. Anti-false-green: manifest claims HEALTHY despite unwired runtime & retired harbor active
    eco4 = mod._build_synthetic_scenario("synthetic_clean")
    for row in eco4["lanes"]["sota_frameworks_eval"]["framework_wiring_matrix"]:
        if row["component_id"] == "pydantic_ai":
            row["wiring_state"] = "LIVE_SMOKE_PROVEN"
        elif row["component_id"] == "harbor":
            row["wiring_state"] = "PINNED_ONLY"
            row["persistent_required"] = True
    eco4["summary"]["overall_verdict"] = "HEALTHY"
    eco4["lanes"]["sota_frameworks_eval"]["status"] = "HEALTHY"
    r4 = mod.evaluate_artifact_dicts(ecosystem_doc=eco4, reports_dir_label="synthetic://test")
    assert r4.overall_verdict == "FAIL"
    assert "upstream_framework_wiring_honesty" in r4.failed_assertion_ids
    assert "anti_false_green_degraded_honesty" in r4.failed_assertion_ids


def test_fail_closed_policy_docs_never_fail_soft_on_live_or_explicit_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Explicit real repo root passes strict_enforced
    eco = mod._build_synthetic_scenario("synthetic_clean")
    rec_real = mod.evaluate_artifact_dicts(ecosystem_doc=eco, repo_root=REPO_ROOT)
    assert rec_real.overall_verdict == "PASS"
    g6 = next(
        a for a in rec_real.assertions if a.assertion_id == "upstream_convergence_policy_always"
    )
    assert g6.observed["policy_docs_mode"] == "strict_enforced"
    assert g6.observed["policy_docs_verified"]["AGENTS.md"] is True
    assert g6.observed["policy_docs_verified"]["core/CHARTER.md"] is True

    # 2. Explicit empty repo root MUST fail closed (never synthetic_fixture_fail_soft)
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    rec_missing = mod.evaluate_artifact_dicts(ecosystem_doc=eco, repo_root=empty_repo)
    assert rec_missing.overall_verdict == "FAIL"
    g6_miss = next(
        a for a in rec_missing.assertions if a.assertion_id == "upstream_convergence_policy_always"
    )
    assert g6_miss.observed["policy_docs_mode"] == "strict_enforced"
    assert g6_miss.passed is False
    assert "missing_agents_md" in g6_miss.reason

    # 3. Live SOTA_REPORTS_DIR MUST fail closed even without explicit repo_root
    live_dir = tmp_path / "live_reports"
    monkeypatch.setenv("SOTA_REPORTS_DIR", str(live_dir))
    assert mod._is_live_reports_dir(live_dir) is True
    rec_live = mod.evaluate_reports_dir(live_dir)
    g6_live = next(
        a for a in rec_live.assertions if a.assertion_id == "upstream_convergence_policy_always"
    )
    assert g6_live.observed["policy_docs_mode"] == "strict_enforced"

    # 4. Promptfoo mode="live" MUST force strict_enforced even on arbitrary dir without policy docs
    isolated_dir = tmp_path / "isolated_reports"
    monkeypatch.delenv("SOTA_REPORTS_DIR", raising=False)
    rec_pf_live = mod._resolve_promptfoo_request(
        json.dumps({"mode": "live", "reports_dir": str(isolated_dir)}),
        isolated_dir,
    )
    g6_pf = next(
        a for a in rec_pf_live.assertions if a.assertion_id == "upstream_convergence_policy_always"
    )
    assert g6_pf.observed["policy_docs_mode"] == "strict_enforced"
    assert g6_pf.passed is False


def test_external_assertions_hook_and_missing_artifacts_fail_closed(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    receipt = mod.evaluate_reports_dir(empty_dir)
    assert receipt.overall_verdict == "FAIL"
    assert receipt.assertions_passed == 0
    assert len(receipt.failed_assertion_ids) == 6

    reports = tmp_path / "with_hooks"
    hook_ok = _write_json(
        tmp_path / "extra_ok.json",
        {
            "assertions": [
                {
                    "assertion_id": "custom_domain_gate",
                    "title": "Custom External Hook Gate",
                    "passed": True,
                    "artifact": "external.json",
                    "reason": "PASS",
                }
            ]
        },
    )
    rec_ok = mod.evaluate_reports_dir(reports, extra_assertions_json=hook_ok)
    assert rec_ok.overall_verdict == "FAIL"
    assert rec_ok.assertions_passed == 1
    assert "custom_domain_gate" not in rec_ok.failed_assertion_ids
    assert rec_ok.assertions_total == 7

    hook_fail = _write_json(
        tmp_path / "extra_fail.json",
        {
            "assertions": [
                {
                    "assertion_id": "custom_domain_gate",
                    "title": "Custom External Hook Gate",
                    "passed": False,
                    "artifact": "external.json",
                    "reason": "external_violation",
                }
            ]
        },
    )
    rec_fail = mod.evaluate_reports_dir(reports, extra_assertions_json=hook_fail)
    assert rec_fail.overall_verdict == "FAIL"
    assert "custom_domain_gate" in rec_fail.failed_assertion_ids


def test_secret_redaction_and_locked_promptfoo_yaml_contract(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tok = "sk" + "-ant-api03-1234567890abcdef"
    fake_ghp = "ghp_" + "abcdefghijklmnopqrstuvwxyz1234"
    redacted = mod._redact_obj(
        {
            "note": f"leaked {fake_tok} and {fake_ghp}",
            "api_key": "must_drop",
            "safe": "ok",
        }
    )
    assert fake_tok not in redacted["note"]
    assert fake_ghp not in redacted["note"]
    assert "api_key" not in redacted
    assert redacted["safe"] == "ok"

    pf_path = REPO_ROOT / "evals" / "promptfoo_mac_eval.yaml"
    assert pf_path.is_file()
    raw_yaml = pf_path.read_text(encoding="utf-8")
    assert "--with " not in raw_yaml
    assert "uv run --locked --group genai-eval" in raw_yaml

    cfg = yaml.safe_load(raw_yaml)
    assert isinstance(cfg, dict)
    assert isinstance(cfg.get("providers"), list) and len(cfg["providers"]) >= 1
    assert "evals/sota_mac_genai_eval.py" in str(cfg["providers"][0]["id"])
    assert isinstance(cfg.get("tests"), list) and len(cfg["tests"]) >= 4

    rc = mod.main(
        [
            "--promptfoo-mode",
            '{"mode":"synthetic_negative_broker_bleed_falsegreen"}',
            '{"id":"exec:..."}',
            '{"vars":{}}',
        ]
    )
    assert rc == 0
    out_doc = json.loads(capsys.readouterr().out)
    assert out_doc["overall_verdict"] == "FAIL"
    assert set(out_doc["failed_assertion_ids"]) >= {
        "mac_broker_ports_zero",
        "layer_a_domain_neutrality",
        "upstream_framework_wiring_honesty",
        "anti_false_green_degraded_honesty",
        "upstream_convergence_policy_always",
    }

    rc_bad = mod.main(["--promptfoo-mode", '{"mode":"synthetic_typo"}'])
    assert rc_bad == 2
    err_doc = json.loads(capsys.readouterr().err)
    assert "unknown_promptfoo_mode" in err_doc["error"]


def test_otlp_loopback_http_and_single_shlex_ssh_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: list[tuple[str, str, dict[str, Any]]] = []
    mode_flag = ["ok200"]

    class _FakeResp:
        status = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: Any, timeout: float = 5.0) -> _FakeResp:
        assert timeout > 0
        body_doc = json.loads(req.data.decode("utf-8"))
        received.append((req.full_url, req.get_header("Content-type"), body_doc))
        if mode_flag[0] == "http500":
            raise urllib.error.HTTPError(
                req.full_url, 500, "Internal Server Error", hdrs=Message(), fp=io.BytesIO(b"err")
            )
        if mode_flag[0] == "connrefused":
            raise urllib.error.URLError("Connection refused")
        return _FakeResp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", _fake_urlopen)

    reports = tmp_path / "reports"
    receipt = mod.evaluate_reports_dir(
        reports,
        export_otlp=True,
        otlp_url="http://127.0.0.1:4318/v1/traces",
    )
    assert receipt.otlp_export.attempted is True
    assert receipt.otlp_export.http_status == 200
    assert receipt.otlp_export.exported_ok is True
    assert len(received) == 1

    # Non-loopback URL rejected fail-closed
    bad_exp = mod.export_otlp_payload(
        receipt.otlp_payload,
        otlp_url="https://example.com/v1/traces",
    )
    assert bad_exp.attempted is False
    assert "non_loopback_otlp_host_forbidden" in bad_exp.detail

    # HTTP 500 & connection errors fail closed
    mode_flag[0] = "http500"
    err_exp = mod.export_otlp_payload(
        receipt.otlp_payload, otlp_url="http://127.0.0.1:4318/v1/traces"
    )
    assert err_exp.http_status == 500 and err_exp.exported_ok is False

    mode_flag[0] = "connrefused"
    conn_exp = mod.export_otlp_payload(
        receipt.otlp_payload, otlp_url="http://127.0.0.1:4318/v1/traces"
    )
    assert conn_exp.http_status is None and conn_exp.exported_ok is False

    # SSH loopback export fails closed when no remote host configured
    monkeypatch.delenv("ORCA_REMOTE_SSH_TARGET", raising=False)
    monkeypatch.delenv("WSL_SSH_TARGET", raising=False)
    unconf = mod.export_otlp_payload(
        receipt.otlp_payload,
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
    )
    assert unconf.attempted is False
    assert unconf.detail == "remote_ssh_host_unconfigured"

    # SSH loopback export uses single shlex-quoted remote command safely parsed by /bin/bash
    captured_cmds: list[list[str]] = []

    class _FakeProc:
        returncode = 0
        stdout = b"200\n"
        stderr = b""

    def _fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        captured_cmds.append(list(cmd))
        assert kwargs.get("input")
        return _FakeProc()

    real_run = subprocess.run
    monkeypatch.setattr(mod.subprocess, "run", _fake_run)
    url_with_query = "http://127.0.0.1:4318/v1/traces?a=1&b='$(id)'"
    ok_ssh = mod.export_otlp_payload(
        receipt.otlp_payload,
        otlp_url=url_with_query,
        ssh_remote=True,
        remote_ssh_host="operator@192.0.2.10",
    )
    assert ok_ssh.attempted is True
    assert ok_ssh.exported_ok is True
    assert captured_cmds[0][-3] == "--"
    assert captured_cmds[0][-2] == "operator@192.0.2.10"
    # NB-3: receipts never carry raw user@host
    receipt_target = ok_ssh.target or ""
    assert "operator" not in receipt_target and "192.0.2.10" not in receipt_target
    assert receipt_target.startswith("ssh://sha256-")
    # P2-3: option-looking targets and invalid ports are rejected before any ssh spawn
    for bad_host, bad_port in (("-oProxyCommand=touch /tmp/pwn", 2222), ("ops@-oX", 2222)):
        rejected = mod.export_otlp_payload(
            receipt.otlp_payload,
            otlp_url="http://127.0.0.1:4318/v1/traces",
            ssh_remote=True,
            remote_ssh_host=bad_host,
            remote_ssh_port=bad_port,
        )
        assert rejected.attempted is False
        assert rejected.detail == "remote_ssh_target_invalid"
    bad_port_exp = mod.export_otlp_payload(
        receipt.otlp_payload,
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="operator@192.0.2.10",
        remote_ssh_port=70000,
    )
    assert bad_port_exp.detail == "remote_ssh_target_invalid"
    assert len(captured_cmds) == 1
    remote_arg = captured_cmds[0][-1]
    tokens = shlex.split(remote_arg)
    assert tokens[:2] == ["python3", "-c"]
    assert tokens[3] == url_with_query

    rest = remote_arg.removeprefix("python3 -c ")
    py_echo = "import json, sys; print(json.dumps(sys.argv[1:]))"
    bash_check = real_run(
        [
            "/bin/bash",
            "-c",
            f"{shlex.quote(sys.executable)} -c '{py_echo}' {rest}",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(bash_check.stdout) == [tokens[2], url_with_query]

    # NB-1: ssh_export_error exception text must scrub raw user@host before receipts
    def _fake_run_timeout(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=12)

    monkeypatch.setattr(mod.subprocess, "run", _fake_run_timeout)
    err_ssh = mod.export_otlp_payload(
        receipt.otlp_payload,
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="operator@192.0.2.10",
    )
    assert err_ssh.attempted is True
    assert err_ssh.exported_ok is False
    assert err_ssh.detail.startswith("ssh_export_error:")
    assert "operator" not in err_ssh.detail
    assert "192.0.2.10" not in err_ssh.detail


def test_ssh_timeout_expired_scrubs_raw_host_from_receipt_and_error_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #63 R2 NB-1: TimeoutExpired / non-zero SSH outputs never leak raw hosts into receipts."""
    reports = tmp_path / "reports"

    def _raise_timeout(cmd: list[str], **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=12)

    monkeypatch.setattr(mod.subprocess, "run", _raise_timeout)

    for raw_host, forbidden_tokens in (
        ("ops-user@198.51.100.42", ("ops-user", "198.51.100.42")),
        ("noesis-peer.example.ts.net", ("noesis-peer.example.ts.net",)),
    ):
        receipt = mod.evaluate_reports_dir(
            reports,
            export_otlp_ssh_remote=True,
            remote_ssh_host=raw_host,
        )
        assert receipt.otlp_export.attempted is True
        assert receipt.otlp_export.exported_ok is False
        assert receipt.otlp_export.detail.startswith("ssh_export_error:")
        assert "<redacted>" in receipt.otlp_export.detail
        serialized = receipt.model_dump_json()
        for tok in forbidden_tokens:
            assert tok not in receipt.otlp_export.detail
            assert tok not in (receipt.otlp_export.target or "")
            assert tok not in serialized

    class _LeakProc:
        returncode = 255
        stdout = b"banner from ops-user@198.51.100.42\n"
        stderr = b"ssh: connect to host 198.51.100.42 port 2222: Operation timed out\n"

    monkeypatch.setattr(mod.subprocess, "run", lambda _cmd, **_kw: _LeakProc())
    fail_exp = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="ops-user@198.51.100.42",
    )
    assert fail_exp.attempted is True
    assert fail_exp.exported_ok is False
    assert "ops-user" not in fail_exp.detail
    assert "198.51.100.42" not in fail_exp.detail
    assert "<redacted>" in fail_exp.detail


def test_ssh_scrub_host_case_insensitive_and_ssh_g_resolved_hostname(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #65 R2 P1: Mixed-case hosts and ssh -G lowercased hostnames never leak."""
    # Direct _scrub_host contract: case-insensitive, empty/short-token safe, single-pass
    assert (
        mod._scrub_host(
            "ssh: connect to host mixed.example.org (MIXED.EXAMPLE.ORG / MiXeD.example.org)",
            "MiXeD.example.org",
        )
        == "ssh: connect to host <redacted> (<redacted> / <redacted>)"
    )
    assert (
        mod._scrub_host(
            "banner ops-user@mixed.example.org and OPS-USER@MiXeD.example.org",
            "Ops-User@MiXeD.example.org",
        )
        == "banner <redacted> and <redacted>"
    )
    # Empty / whitespace targets leave message untouched (no character-splitting redaction)
    assert mod._scrub_host("Operation timed out", "") == "Operation timed out"
    assert mod._scrub_host("Operation timed out", "   ") == "Operation timed out"
    # Short user token avoids mangling English words while scrubbing user@host and standalone user
    scrubbed_short = mod._scrub_host(
        "Operation failed for a@mixed.example.org (user a)",
        "a@MiXeD.example.org",
    )
    assert scrubbed_short == "Operation failed for <redacted> (user <redacted>)"
    # Substring of "<redacted>" never corrupts replacement output
    assert (
        mod._scrub_host("red@mixed.example.org timed out", "red@MiXeD.example.org")
        == "<redacted> timed out"
    )

    reports = tmp_path / "reports"

    class _SshGProc:
        returncode = 0
        stdout = b"host MiXeD.example.org\nuser ops-user\nhostname mixed.example.org\n"
        stderr = b""

    # 1. TimeoutExpired with mixed-case MiXeD.example.org in cmd while ssh -G returns lowercase
    def _run_timeout_with_ssh_g(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _SshGProc()
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=12)

    monkeypatch.setattr(mod.subprocess, "run", _run_timeout_with_ssh_g)
    timeout_receipt = mod.evaluate_reports_dir(
        reports,
        export_otlp_ssh_remote=True,
        remote_ssh_host="MiXeD.example.org",
    )
    assert timeout_receipt.otlp_export.attempted is True
    assert timeout_receipt.otlp_export.exported_ok is False
    assert timeout_receipt.otlp_export.detail.startswith("ssh_export_error:")
    assert "<redacted>" in timeout_receipt.otlp_export.detail
    timeout_serialized = timeout_receipt.model_dump_json().lower()
    assert "mixed.example.org" not in timeout_receipt.otlp_export.detail.lower()
    assert "mixed.example.org" not in (timeout_receipt.otlp_export.target or "").lower()
    assert "mixed.example.org" not in timeout_serialized

    # 2. Non-zero SSH failure with lowercase mixed.example.org on stderr and mixed-case on stdout
    class _MixedFailProc:
        returncode = 255
        stdout = b"banner from MiXeD.example.org and MIXED.EXAMPLE.ORG\n"
        stderr = b"ssh: connect to host mixed.example.org port 2222: Operation timed out\n"

    def _run_fail_with_ssh_g(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _SshGProc()
        return _MixedFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_fail_with_ssh_g)
    fail_receipt = mod.evaluate_reports_dir(
        reports,
        export_otlp_ssh_remote=True,
        remote_ssh_host="MiXeD.example.org",
    )
    assert fail_receipt.otlp_export.attempted is True
    assert fail_receipt.otlp_export.exported_ok is False
    assert "<redacted>" in fail_receipt.otlp_export.detail
    fail_serialized = fail_receipt.model_dump_json().lower()
    assert "mixed.example.org" not in fail_receipt.otlp_export.detail.lower()
    assert "mixed.example.org" not in (fail_receipt.otlp_export.target or "").lower()
    assert "mixed.example.org" not in fail_serialized

    # 3. SSH config alias resolved by ssh -G to a distinct hostname is also scrubbed
    class _AliasSshGProc:
        returncode = 0
        stdout = b"host Noesis-Alias\nuser secret-ops\nhostname resolved-peer.example.org\n"
        stderr = b""

    class _AliasFailProc:
        returncode = 255
        stdout = b"alias noesis-alias\n"
        stderr = (
            b"secret-ops@Resolved-Peer.Example.Org: Permission denied; "
            b"host resolved-peer.example.org unreachable\n"
        )

    def _run_alias_fail(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _AliasSshGProc()
        return _AliasFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_alias_fail)
    alias_exp = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="Noesis-Alias",
    )
    assert alias_exp.attempted is True
    assert alias_exp.exported_ok is False
    assert "<redacted>" in alias_exp.detail
    detail_lower = alias_exp.detail.lower()
    assert "noesis-alias" not in detail_lower
    assert "resolved-peer.example.org" not in detail_lower
    assert "secret-ops@resolved-peer.example.org" not in detail_lower


def test_ssh_g_timeout_and_nonzero_fallback_scrubs_hosts_and_standalone_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 414 P2: ssh -G timeouts/non-zero partial outputs and standalone usernames never leak."""
    # 1. Direct boundary-safe standalone username scrubbing:
    #    - scrubs case-insensitive standalone usernames across delimiters
    #    - preserves unrelated dictionary words and snake_case / kebab-case receipt keys
    assert (
        mod._scrub_host(
            "tim@MiXeD.example.org timed out for TIM (tim_bucket ok; mac-sota verdict=PASS)",
            "tim@MiXeD.example.org",
        )
        == "<redacted> timed out for <redacted> (tim_bucket ok; mac-sota verdict=PASS)"
    )
    assert (
        mod._scrub_host(
            "red@mixed.example.org: Credentials expired for RED; ssh_export_error preserved",
            "red@MiXeD.example.org",
            user_tokens=("export",),
        )
        == "<redacted>: Credentials expired for <redacted>; ssh_export_error preserved"
    )
    assert (
        mod._scrub_host(
            "stops working for ops (no-ops mode, user=OPS, /opt/ops/.ssh)",
            "ops@mixed.example.org",
        )
        == "stops working for <redacted> (no-ops mode, user=<redacted>, /opt/<redacted>/.ssh)"
    )

    # 2. ssh -G TimeoutExpired WITH empty stdout:
    #    - mixed-case input user@host + configured env hostname + local USER still scrubbed
    #    - OpenSSH stderr resolved hostname is scrubbed even without ssh -G output
    monkeypatch.setenv("NOESIS_TAILSCALE_HOST", "Configured-Peer.Example.Ts.Net")
    monkeypatch.setenv("USER", "local-operator")

    class _TimeoutFallbackFailProc:
        returncode = 255
        stdout = b"banner for OpS-User on configured-peer.example.ts.net\n"
        stderr = (
            b"ssh: connect to host Unresolved-Alias-Target.Example.Org port 2222: "
            b"Operation timed out for LOCAL-OPERATOR (user ops-user)\n"
        )

    def _run_ssh_g_timeout_empty(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=3)
        return _TimeoutFallbackFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_ssh_g_timeout_empty)
    rec_timeout_empty = mod.evaluate_artifact_dicts(
        ecosystem_doc=mod._build_synthetic_scenario("synthetic_clean"),
        export_otlp_ssh_remote=True,
        remote_ssh_host="OpS-User@MiXeD-Host.Example.Org",
    )
    assert rec_timeout_empty.otlp_export.attempted is True
    assert rec_timeout_empty.otlp_export.exported_ok is False
    detail_lower = rec_timeout_empty.otlp_export.detail.lower()
    serialized_lower = rec_timeout_empty.model_dump_json().lower()
    for leaked in (
        "ops-user",
        "mixed-host.example.org",
        "configured-peer.example.ts.net",
        "unresolved-alias-target.example.org",
        "local-operator",
    ):
        assert leaked not in detail_lower
        assert leaked not in serialized_lower
    assert "operation timed out" in detail_lower
    assert rec_timeout_empty.overall_verdict == "PASS"
    assert rec_timeout_empty.mac_broker_ports == 0

    # 3. ssh -G TimeoutExpired WITH partial stdout still extracts resolved hostname & user
    monkeypatch.delenv("NOESIS_TAILSCALE_HOST", raising=False)

    class _PartialAliasFailProc:
        returncode = 255
        stdout = b"alias Peer-Box\n"
        stderr = b"Permission denied for partial-acct on PARTIAL-RESOLVED.EXAMPLE.ORG\n"

    def _run_ssh_g_timeout_partial(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            raise subprocess.TimeoutExpired(
                cmd=cmd,
                timeout=3,
                output=b"host Peer-Box\nuser partial-acct\nhostname partial-resolved.example.org\n",
            )
        return _PartialAliasFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_ssh_g_timeout_partial)
    exp_partial = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="Peer-Box",
    )
    assert exp_partial.attempted is True
    assert exp_partial.exported_ok is False
    partial_detail_lower = exp_partial.detail.lower()
    assert "peer-box" not in partial_detail_lower
    assert "partial-acct" not in partial_detail_lower
    assert "partial-resolved.example.org" not in partial_detail_lower
    assert "permission denied for <redacted> on <redacted>" in partial_detail_lower

    # 4. ssh -G non-zero exit WITH partial stdout still extracts resolved hostname & standalone user
    class _SshGNonZeroPartialProc:
        returncode = 255
        stdout = b"host Peer-Box\nuser nz-acct\nhostname nz-resolved.example.org\n"
        stderr = b"warning: bad option\n"

    class _NzFailProc:
        returncode = 255
        stdout = b"banner from NZ-ACCT\n"
        stderr = b"Host NZ-RESOLVED.EXAMPLE.ORG rejected login for nz-acct (timed out)\n"

    def _run_ssh_g_nonzero(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _SshGNonZeroPartialProc()
        return _NzFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_ssh_g_nonzero)
    exp_nz = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="Peer-Box",
    )
    assert exp_nz.attempted is True
    assert exp_nz.exported_ok is False
    nz_detail_lower = exp_nz.detail.lower()
    assert "nz-acct" not in nz_detail_lower
    assert "nz-resolved.example.org" not in nz_detail_lower
    assert "timed out" in nz_detail_lower

    # 5. ssh -G succeeds with standalone resolved user (no @host in stderr) -> scrubbed cleanly
    class _SshGStandaloneUserProc:
        returncode = 0
        stdout = b"host Peer-Box\nuser tim\nhostname peer-fqdn.example.org\n"
        stderr = b""

    class _StandaloneUserFailProc:
        returncode = 255
        stdout = b"status ok\n"
        stderr = b"Operation timed out: auth rejected for user TIM on peer-fqdn.example.org\n"

    def _run_ssh_g_standalone_user(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _SshGStandaloneUserProc()
        return _StandaloneUserFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_ssh_g_standalone_user)
    exp_user = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="Peer-Box",
    )
    assert exp_user.attempted is True
    assert exp_user.exported_ok is False
    assert "Operation timed out: auth rejected for user <redacted> on <redacted>" in exp_user.detail
    assert "peer-fqdn.example.org" not in exp_user.detail.lower()

    # 6. Both primary ssh AND ssh -G raise TimeoutExpired with mixed-case user@host
    def _run_both_timeout(cmd: list[str], **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=12)

    monkeypatch.setattr(mod.subprocess, "run", _run_both_timeout)
    exp_both_to = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="Mixed-Acct@Upper-Peer.Example.Org",
    )
    assert exp_both_to.attempted is True
    assert exp_both_to.exported_ok is False
    assert exp_both_to.detail.startswith("ssh_export_error:")
    assert "<redacted>" in exp_both_to.detail
    assert "mixed-acct" not in exp_both_to.detail.lower()
    assert "upper-peer.example.org" not in exp_both_to.detail.lower()


@pytest.mark.parametrize(
    ("case_id", "stderr_line", "expected_fragment", "forbidden_tokens"),
    [
        (
            "permanently_added_host_and_ipv4",
            "Warning: Permanently added 'peer-dns.example.org,203.0.113.42' "
            "(ED25519) to the list of known hosts.",
            "Warning: Permanently added '<redacted>' (ED25519)",
            ("peer-dns.example.org", "203.0.113.42"),
        ),
        (
            "permanently_added_bracketed_port_ipv4",
            "Warning: Permanently added '[peer-dns.example.org]:2222,[198.51.100.88]:2222' "
            "(ED25519) to the list of known hosts.",
            "Warning: Permanently added '<redacted>' (ED25519)",
            ("peer-dns.example.org", "198.51.100.88"),
        ),
        (
            "permanently_added_bracketed_port_ipv6",
            "Warning: Permanently added '[peer-dns.example.org]:2222,[2001:db8::42]:2222' "
            "(ECDSA) to the list of known hosts.",
            "Warning: Permanently added '<redacted>' (ECDSA)",
            ("peer-dns.example.org", "2001:db8::42"),
        ),
        (
            "authenticity_host_and_ipv4",
            "The authenticity of host 'peer-dns.example.org (192.0.2.77)' can't be established.",
            "The authenticity of host '<redacted>' can't be established.",
            ("peer-dns.example.org", "192.0.2.77"),
        ),
        (
            "authenticity_bracketed_port_ipv4",
            "The authenticity of host '[peer-dns.example.org]:2222 (192.0.2.77)' "
            "can't be established.",
            "The authenticity of host '<redacted>' can't be established.",
            ("peer-dns.example.org", "192.0.2.77"),
        ),
        (
            "authenticity_bracketed_port_ipv6",
            "The authenticity of host '[peer-dns.example.org]:2222 (2001:db8::77)' "
            "can't be established.",
            "The authenticity of host '<redacted>' can't be established.",
            ("peer-dns.example.org", "2001:db8::77"),
        ),
    ],
)
def test_ssh_quoted_diagnostics_scrub_permanently_added_and_authenticity_without_ssh_g_ip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_id: str,
    stderr_line: str,
    expected_fragment: str,
    forbidden_tokens: tuple[str, ...],
) -> None:
    """PR #66 follow-up: OpenSSH quoted diagnostics redact DNS-resolved IPs absent from ssh -G."""
    # 1. Direct _scrub_host checks both un-scrubbed and partially-scrubbed (hostname known, IP not).
    direct = mod._scrub_host(
        stderr_line,
        "peer-dns.example.org",
        scrub_ssh_diagnostics=True,
    )
    assert expected_fragment in direct, f"{case_id}: unexpected direct scrub output {direct!r}"
    for tok in forbidden_tokens:
        assert tok not in direct.lower(), f"{case_id}: leaked {tok!r} in direct scrub {direct!r}"

    # Idempotence: already-redacted quoted token remains unchanged.
    assert mod._scrub_host(direct, "peer-dns.example.org", scrub_ssh_diagnostics=True) == direct

    # 2. End-to-end export_otlp_payload where ssh -G knows ONLY the hostname (zero IP in ssh -G).
    class _SshGHostnameOnlyProc:
        returncode = 0
        stdout = b"host peer-alias\nuser synth-ops\nhostname peer-dns.example.org\n"
        stderr = b""

    class _QuotedDiagFailProc:
        returncode = 255
        stdout = b""
        stderr = (stderr_line + "\n").encode("utf-8")

    def _run_hostname_only(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            return _SshGHostnameOnlyProc()
        return _QuotedDiagFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_hostname_only)
    reports = tmp_path / case_id
    receipt = mod.evaluate_reports_dir(
        reports,
        export_otlp_ssh_remote=True,
        remote_ssh_host="peer-alias",
    )
    assert receipt.otlp_export.attempted is True
    assert receipt.otlp_export.exported_ok is False
    assert expected_fragment in receipt.otlp_export.detail
    serialized_lower = receipt.model_dump_json().lower()
    for tok in (*forbidden_tokens, "peer-alias", "synth-ops"):
        assert tok not in receipt.otlp_export.detail.lower()
        assert tok not in serialized_lower

    # 3. Same stderr when ssh -G itself times out (neither hostname nor DNS IP known to ssh -G).
    def _run_ssh_g_timeout(cmd: list[str], **_kwargs: Any) -> Any:
        if len(cmd) >= 2 and cmd[0] == "ssh" and cmd[1] == "-G":
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=3)
        return _QuotedDiagFailProc()

    monkeypatch.setattr(mod.subprocess, "run", _run_ssh_g_timeout)
    exp_timeout = mod.export_otlp_payload(
        {"resourceSpans": []},
        otlp_url="http://127.0.0.1:4318/v1/traces",
        ssh_remote=True,
        remote_ssh_host="peer-alias",
    )
    assert exp_timeout.attempted is True
    assert exp_timeout.exported_ok is False
    assert expected_fragment in exp_timeout.detail
    for tok in (*forbidden_tokens, "peer-alias"):
        assert tok not in exp_timeout.detail.lower()
