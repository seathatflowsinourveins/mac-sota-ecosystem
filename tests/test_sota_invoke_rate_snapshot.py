"""Hermetic temp-dir unit tests for scripts/sota_invoke_rate_snapshot.py."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any, Self

import pytest
from scripts import sota_invoke_rate_snapshot as mod


def test_snapshot_writes_0600_json_scans_skills_and_redacts_mcp_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    skills_dir = fake_home / ".agents" / "skills"
    imp_dir = skills_dir / "impeccable"
    imp_dir.mkdir(parents=True)
    (imp_dir / "SKILL.md").write_text(
        "---\nname: impeccable\ndescription: Frontend design & audit skill.\n---\n# Impeccable\n",
        encoding="utf-8",
    )
    (imp_dir / ".pin-receipt.json").write_text(
        json.dumps({"commit_sha": "bc91dceb9443dfa14e8c2f4b1e50cfeb30a8d382"}),
        encoding="utf-8",
    )

    # Symlink parity: valid link + one broken symlink under ~/.claude/skills
    claude_skills = fake_home / ".claude" / "skills"
    claude_skills.mkdir(parents=True)
    (claude_skills / "broken-skill").symlink_to(tmp_path / "does-not-exist")
    (fake_home / ".gemini").mkdir(parents=True)
    (fake_home / ".gemini" / "skills").symlink_to(skills_dir)

    # Safe MCP structural scan: must never read config.json or emit env/headers/url values
    ag_dir = fake_home / ".gemini" / "antigravity"
    ag_dir.mkdir(parents=True)
    (ag_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codebase-memory-mcp": {
                        "command": "codebase-memory-mcp",
                        "args": [],
                        "env": {"SECRET_TOKEN": "must-never-leak"},
                    },
                    "optional-http": {
                        "url": "http://127.0.0.1:9200/mcp",
                        "headers": {"Authorization": "Bearer super-secret-value"},
                        "disabled": True,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    # config.json must never be read even if present
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    (fake_home / ".gemini" / "config" / "config.json").write_text(
        json.dumps({"mcpServers": {"leaked": {"command": "bad"}}}),
        encoding="utf-8",
    )

    out_path = tmp_path / "out" / "telemetry.json"
    rc = mod.main(
        [
            "--home",
            str(fake_home),
            "--out",
            str(out_path),
            "--skip-orca",
        ]
    )
    assert rc == 0
    assert out_path.is_file()
    assert stat.S_IMODE(out_path.stat().st_mode) == 0o600

    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True
    assert summary["schema_version"] == mod.SCHEMA_VERSION
    assert summary["global_skills"] == 1
    assert summary["mcp_config_eager"] == 1

    raw_text = out_path.read_text(encoding="utf-8")
    assert "must-never-leak" not in raw_text
    assert "super-secret-value" not in raw_text
    assert "leaked" not in raw_text

    doc = json.loads(raw_text)
    assert doc["schema_version"] == mod.SCHEMA_VERSION
    assert len(doc["runtimes_7_kept"]["runtimes"]) == 7
    rt_names = [r["runtime"] for r in doc["runtimes_7_kept"]["runtimes"]]
    assert rt_names == ["antigravity", "claude", "codex", "opencode", "pi", "omp", "hermes"]
    assert doc["skills"]["global_agents_skills"]["count"] == 1
    assert doc["skills"]["global_agents_skills"]["skills"][0]["pin_sha12"] == "bc91dceb9443"
    assert doc["skills"]["global_agents_skills"]["desc_budget_ok"] is True
    assert doc["skills"]["symlink_parity"]["claude_skills_broken"] == 1
    assert doc["skills"]["symlink_parity"]["gemini_skills_broken"] == 0
    assert doc["mcp_coverage"]["config_eager_count"] == 1
    assert doc["mcp_coverage"]["config_lazy_count"] == 1
    assert doc["mcp_coverage"]["eager_budget_ok"] is True
    assert doc["automations"]["remote"]["provenance"] == "remote_unconfigured"


def test_snapshot_rejects_non_loopback_otel_and_option_injection_ssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".agents" / "skills").mkdir(parents=True)

    # Non-loopback OTLP URL refused fail-closed without network call
    snap_bad_otel = mod.build_snapshot(
        home_dir=fake_home,
        skip_orca=True,
        emit_otel=True,
        otel_url="https://example.com/v1/metrics",
        remote_ssh_host="-oProxyCommand=touch pwned",
    )
    assert snap_bad_otel["otel_emit"]["attempted"] is False
    assert snap_bad_otel["otel_emit"]["error"] == "non_loopback_otlp_host_forbidden"
    assert snap_bad_otel["automations"]["remote"]["provenance"] == "remote_ssh_target_invalid"

    # Loopback OTLP URL succeeds via mocked urlopen
    captured: list[str] = []

    class _FakeResp:
        status = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: Any, timeout: float = 4.0) -> _FakeResp:
        assert timeout > 0
        captured.append(req.full_url)
        return _FakeResp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", _fake_urlopen)
    snap_ok_otel = mod.build_snapshot(
        home_dir=fake_home,
        skip_orca=True,
        emit_otel=True,
        otel_url="http://127.0.0.1:4318/v1/metrics",
    )
    assert snap_ok_otel["otel_emit"]["attempted"] is True
    assert snap_ok_otel["otel_emit"]["ok"] is True
    assert snap_ok_otel["otel_emit"]["http_status"] == 200
    assert captured == ["http://127.0.0.1:4318/v1/metrics"]
