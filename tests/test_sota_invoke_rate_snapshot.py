"""Hermetic temp-dir unit tests for scripts/sota_invoke_rate_snapshot.py."""

from __future__ import annotations

import io
import json
import os
import stat
import urllib.request
from pathlib import Path
from typing import Any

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

    # Loopback OTLP URL succeeds via build_opener with empty ProxyHandler and _NoRedirectHandler
    captured: list[str] = []
    seen_handlers: list[object] = []

    class _FakeResp:
        status = 200

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 4.0) -> _FakeResp:
            assert timeout > 0
            captured.append(req.full_url)
            return _FakeResp()

    def _fake_build_opener(*handlers: object) -> _FakeOpener:
        seen_handlers.extend(handlers)
        return _FakeOpener()

    monkeypatch.setattr(mod.urllib.request, "build_opener", _fake_build_opener)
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
    assert any(
        isinstance(h, urllib.request.ProxyHandler) and getattr(h, "proxies", None) == {}
        for h in seen_handlers
    )
    assert any(isinstance(h, mod._NoRedirectHandler) for h in seen_handlers)


def test_write_private_json_resists_symlink_attack_and_stale_mode(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("do-not-clobber\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True)
    out_path = out_dir / "telemetry.json"
    legacy_tmp = out_path.with_name(f"{out_path.name}.{os.getpid()}.tmp")
    legacy_tmp.symlink_to(victim)
    out_path.symlink_to(victim)

    sha = mod._write_private_json(out_path, {"ok": True})
    assert len(sha) == 64
    assert victim.read_text(encoding="utf-8") == "do-not-clobber\n"
    assert not out_path.is_symlink()
    assert out_path.is_file()
    assert stat.S_IMODE(out_path.stat().st_mode) == 0o600
    assert json.loads(out_path.read_text(encoding="utf-8")) == {"ok": True}

    out_path2 = out_dir / "telemetry2.json"
    stale_tmp = out_path2.with_name(f"{out_path2.name}.{os.getpid()}.tmp")
    stale_tmp.write_text("stale\n", encoding="utf-8")
    os.chmod(stale_tmp, 0o644)
    mod._write_private_json(out_path2, {"mode": "strict"})
    assert not out_path2.is_symlink()
    assert stat.S_IMODE(out_path2.stat().st_mode) == 0o600
    assert json.loads(out_path2.read_text(encoding="utf-8")) == {"mode": "strict"}


def test_emit_otel_ignores_env_proxies_and_refuses_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://198.51.100.1:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://198.51.100.1:8080")

    real_build_opener = urllib.request.build_opener
    installed_openers: list[urllib.request.OpenerDirector] = []
    passed_handlers: list[object] = []

    class _RedirectingOpener:
        def __init__(self, real_opener: urllib.request.OpenerDirector) -> None:
            self._real = real_opener

        def open(self, req: urllib.request.Request, timeout: float = 4.0) -> Any:
            assert timeout > 0
            # Exercise the real opener's 302 error chain to confirm redirects are refused
            return self._real.error(
                "http",
                req,
                io.BytesIO(b""),
                302,
                "Found",
                {"Location": "https://example.com/escaped"},
            )

    def _wrapped_build_opener(*handlers: Any) -> Any:
        passed_handlers.extend(handlers)
        real_opener = real_build_opener(*handlers)
        installed_openers.append(real_opener)
        return _RedirectingOpener(real_opener)

    monkeypatch.setattr(mod.urllib.request, "build_opener", _wrapped_build_opener)

    fake_home = tmp_path / "home"
    (fake_home / ".agents" / "skills").mkdir(parents=True)
    snap = mod.build_snapshot(
        home_dir=fake_home,
        skip_orca=True,
        emit_otel=True,
        otel_url="http://127.0.0.1:4318/v1/metrics",
    )
    assert snap["otel_emit"]["attempted"] is True
    assert snap["otel_emit"]["ok"] is False
    assert snap["otel_emit"]["http_status"] == 302
    assert len(installed_openers) == 1
    assert any(
        isinstance(h, urllib.request.ProxyHandler) and getattr(h, "proxies", None) == {}
        for h in passed_handlers
    )
    opener_handlers: list[object] = list(getattr(installed_openers[0], "handlers", ()))
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in opener_handlers)
    assert any(isinstance(h, mod._NoRedirectHandler) for h in opener_handlers)


def test_scan_skills_excludes_broken_symlinks_and_handles_unreadable_skill_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True)

    good_dir = skills_dir / "valid-skill"
    good_dir.mkdir()
    (good_dir / "SKILL.md").write_text(
        "---\nname: valid-skill\ndescription: Good skill.\n---\n",
        encoding="utf-8",
    )

    (skills_dir / "broken-link").symlink_to(tmp_path / "missing-target")
    (skills_dir / "empty-dir").mkdir()

    unreadable_dir = skills_dir / "unreadable-skill"
    unreadable_dir.mkdir()
    unreadable_md = unreadable_dir / "SKILL.md"
    unreadable_md.write_text("---\nname: unreadable\n---\n", encoding="utf-8")

    real_read_text = Path.read_text

    def _guarded_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == unreadable_md:
            raise PermissionError("simulated unreadable SKILL.md")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _guarded_read_text)

    summary = mod._scan_skills(skills_dir)
    assert summary["count"] == 2
    assert summary["broken_symlinks"] == 1
    by_name = {item["name"]: item for item in summary["skills"]}
    assert by_name["broken-link"]["kind"] == "broken_symlink"
    assert by_name["empty-dir"]["has_skill_md"] is False
    assert by_name["valid-skill"]["has_skill_md"] is True
    assert by_name["valid-skill"]["desc_len"] == len("Good skill.")
    assert by_name["unreadable-skill"]["has_skill_md"] is True
    assert by_name["unreadable-skill"]["read_error"] == "PermissionError"
    assert by_name["unreadable-skill"]["desc_len"] is None


def test_invalid_env_ssh_port_does_not_crash_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".agents" / "skills").mkdir(parents=True)
    out_path = tmp_path / "out.json"
    monkeypatch.setenv("ORCA_REMOTE_SSH_TARGET", "user@host")
    monkeypatch.setenv("ORCA_REMOTE_SSH_PORT", "not-a-number")

    rc = mod.main(["--home", str(fake_home), "--out", str(out_path), "--skip-orca"])
    assert rc == 0
    doc = json.loads(out_path.read_text(encoding="utf-8"))
    assert doc["automations"]["remote"]["provenance"] == "remote_ssh_target_invalid"
