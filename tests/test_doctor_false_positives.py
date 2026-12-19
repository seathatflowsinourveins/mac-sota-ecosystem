"""Regression tests for doctor-mac-foundation.sh false-positive fixes.

Covers:
1. ~/.gemini/antigravity-cli/settings.json fail-closed permissions.deny-exempt bleed scanner.
2. agy plugin validate --strict SKILL.md 24KB body truncation warning classification.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCTOR_SCRIPT = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
_SYNTH_UNIX_HOME_PREFIX = "/" + "home" + "/peer-host/"


def _make_clean_home(tmp_path: Path) -> tuple[Path, Path]:
    fake_home = tmp_path / "home"
    (fake_home / ".agents" / "skills").mkdir(parents=True)
    charter = fake_home / ".agents" / "CHARTER.md"
    charter.write_text((REPO_ROOT / "core" / "CHARTER.md").read_text(encoding="utf-8"))

    for link_rel in (
        ".gemini/GEMINI.md",
        ".claude/CLAUDE.md",
        ".codex/AGENTS.md",
        ".config/opencode/AGENTS.md",
        ".pi/agent/AGENTS.md",
    ):
        lp = fake_home / link_rel
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.symlink_to(charter)

    for srel in (
        ".claude/skills",
        ".codex/skills",
        ".config/opencode/skills",
        ".pi/agent/skills",
    ):
        sp = fake_home / srel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.symlink_to(fake_home / ".agents" / "skills")

    cbm_shim = fake_home / ".local" / "share" / "mise" / "shims" / "codebase-memory-mcp"
    cbm_shim.parent.mkdir(parents=True, exist_ok=True)
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  case "${3:-}" in\n'
        "    index_max_files) printf '50000\\n'; exit 0 ;;\n"
        "    index_max_source_mb) printf '512\\n'; exit 0 ;;\n"
        "    *) exit 1 ;;\n"
        "  esac\n"
        "fi\n"
        "printf 'codebase-memory-mcp 0.12.1\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    (mock_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    (mock_bin / "lsof").chmod(0o755)
    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)
    for cli_name in (
        "mise",
        "uv",
        "fnox",
        "age",
        "prek",
        "ruff",
        "ty",
        "ast-grep",
        "gitleaks",
        "just",
        "xerj",
        "agy",
        "zensical",
        "skillevaluator",
    ):
        cli_path = mock_bin / cli_name
        cli_body = (
            'if [ "${1:-}" = --version ]; then echo 1.5.30; fi\n' if cli_name == "agy" else ""
        )
        cli_path.write_text(f"#!/usr/bin/env bash\n{cli_body}exit 0\n", encoding="utf-8")
        cli_path.chmod(0o755)

    mcp_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True, exist_ok=True)
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codebase-memory-mcp": {
                        "command": "~/.local/share/mise/shims/codebase-memory-mcp"
                    },
                    "xerj": {"command": "xerj"},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "config" / "plugins" / "sample-plugin").mkdir(parents=True)
    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\n"
        "fast_mode = false\n",
        encoding="utf-8",
    )
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.parent.mkdir(parents=True, exist_ok=True)
    claude_cfg.write_text(
        json.dumps({"fastMode": False, "model": "claude-fable-5-2"}) + "\n",
        encoding="utf-8",
    )
    return fake_home, mock_bin


def _run_doctor_json(fake_home: Path, mock_bin: Path) -> tuple[int, dict[str, Any]]:
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }
    proc = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    data: dict[str, Any] = json.loads(proc.stdout)
    return proc.returncode, data


def _write_mock_agy_validate(mock_bin: Path, payload: dict[str, Any], exit_code: int = 1) -> None:
    agy_bin = mock_bin / "agy"
    raw_json = json.dumps(payload)
    agy_bin.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = --version ]; then echo 1.5.30; exit 0; fi\n'
        'if [ "${1:-}" = plugin ] && [ "${2:-}" = validate ]; then\n'
        "  cat <<'JSON_EOF'\n"
        f"{raw_json}\n"
        "JSON_EOF\n"
        f"  exit {exit_code}\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    agy_bin.chmod(0o755)


def test_doctor_antigravity_cli_settings_exempts_permissions_deny_only(tmp_path: Path) -> None:
    """Trading/host bleed tokens strictly inside top-level permissions.deny PASS."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    agy_cfg = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)
    agy_cfg.write_text(
        json.dumps(
            {
                "model": "gemini-4-neon",
                "trustedWorkspaces": ["/workspace/domain-neutral"],
                "permissions": {
                    "allow": ["Read(README.md)", "Bash(just check)"],
                    "deny": [
                        "Bash(*alpaca*)",
                        "Bash(*ibkr*)",
                        "Bash(*tradingview*)",
                        "Read(/mnt/z/**)",
                        f"Read({_SYNTH_UNIX_HOME_PREFIX}**)",
                    ],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Protective permissions.deny entries falsely failed doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize(
    ("case_id", "raw_json", "expected_fragment"),
    [
        (
            "trusted_workspaces_bleed",
            json.dumps(
                {
                    "trustedWorkspaces": ["/workspace/alpaca-bot"],
                    "permissions": {"deny": ["Bash(*ibkr*)"]},
                }
            ),
            "trustedWorkspaces[0]",
        ),
        (
            "key_name_bleed",
            json.dumps(
                {
                    "tradingviewEnabled": False,
                    "permissions": {"deny": ["Bash(*alpaca*)"]},
                }
            ),
            "key:tradingviewEnabled",
        ),
        (
            "permissions_allow_bleed",
            json.dumps(
                {
                    "permissions": {
                        "deny": ["Bash(*alpaca*)"],
                        "allow": ["Bash(*ibkr*)"],
                    }
                }
            ),
            "permissions.allow[0]",
        ),
        (
            "duplicate_key_rejected",
            '{"permissions":{"deny":["Bash(*alpaca*)"]},"permissions":{"deny":[]}}',
            "Unable to scan",
        ),
        (
            "nested_deny_wrong_level",
            json.dumps({"profile": {"permissions": {"deny": ["Bash(*alpaca*)"]}}}),
            "profile.permissions.deny[0]",
        ),
        (
            "duplicate_deny_key_in_permissions",
            '{"permissions": {"deny": ["Bash(*alpaca*)"], "deny": []}}',
            "Unable to scan",
        ),
    ],
)
def test_doctor_antigravity_cli_settings_fails_closed_outside_permissions_deny(
    tmp_path: Path,
    case_id: str,
    raw_json: str,
    expected_fragment: str,
) -> None:
    """Any bleed outside top-level permissions.deny or duplicate keys must FAIL closed."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    agy_cfg = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)
    agy_cfg.write_text(raw_json + "\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"{case_id} should have failed closed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "antigravity-cli/settings.json" in msg and expected_fragment in msg
        for msg in data["failures"]
    ), f"{case_id} missing expected failure fragment {expected_fragment!r}: {data['failures']}"


@pytest.mark.parametrize(
    ("case_id", "findings", "expected_warn_fragments"),
    [
        (
            "skill_body_only",
            [
                {
                    "severity": "warning",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "the body is 46080 bytes; only the first 24000 are loaded",
                },
                {
                    "severity": "warning",
                    "file": "skills/gemini-live-api-dev/SKILL.md",
                    "message": "the body is 33007 bytes; only the first 24000 are loaded",
                },
            ],
            ("2 SKILL.md 24KB body truncation warning(s)", "sample-plugin"),
        ),
        (
            "combined_mcp_prefix_and_skill_body",
            [
                {
                    "severity": "warning",
                    "file": "mcp_config.json",
                    "message": (
                        'server "rag-fetch": tools with names longer than 29 characters '
                        "won't load: their names start with "
                        '"mcp_sample-plugin_rag-fetch_" (35 characters), '
                        "and a tool name can have at most 64. Shorten the plugin or server name"
                    ),
                },
                {
                    "severity": "warning",
                    "file": "skills/gemini-omni-flash-api/SKILL.md",
                    "message": "the body is 25324 bytes; only the first 24000 are loaded",
                },
            ],
            (
                "1 MCP 64-char prefix-length warning(s)",
                "1 SKILL.md 24KB body truncation warning(s)",
                "sample-plugin",
            ),
        ),
    ],
)
def test_doctor_agy_plugin_validate_warns_on_skill_body_truncation(
    tmp_path: Path,
    case_id: str,
    findings: list[dict[str, str]],
    expected_warn_fragments: tuple[str, ...],
) -> None:
    """0-error SKILL.md 24KB body warnings (alone or with MCP prefix) WARN, not FAIL."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    _write_mock_agy_validate(mock_bin, {"name": "sample-plugin", "findings": findings})

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"{case_id} falsely failed doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert any(all(frag in msg for frag in expected_warn_fragments) for msg in data["warnings"]), (
        f"{case_id} missing warning fragments {expected_warn_fragments}: {data['warnings']}"
    )


@pytest.mark.parametrize(
    ("case_id", "findings"),
    [
        (
            "severity_error",
            [
                {
                    "severity": "error",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "the body is 46080 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "unrecognized_warning_message",
            [
                {
                    "severity": "warning",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "unexpected frontmatter field detected",
                }
            ],
        ),
        (
            "skill_warning_mixed_with_error",
            [
                {
                    "severity": "warning",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "the body is 46080 bytes; only the first 24000 are loaded",
                },
                {
                    "severity": "error",
                    "file": "plugin.json",
                    "message": "missing required field",
                },
            ],
        ),
        (
            "wrong_file_for_24kb_warning",
            [
                {
                    "severity": "warning",
                    "file": "rules/AGENTS.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_md_missing_subdir",
            [
                {
                    "severity": "warning",
                    "file": "skills/SKILL.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_md_nested_subdirs",
            [
                {
                    "severity": "warning",
                    "file": "skills/a/b/SKILL.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_md_parent_traversal",
            [
                {
                    "severity": "warning",
                    "file": "skills/../x/SKILL.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_md_dot_segment",
            [
                {
                    "severity": "warning",
                    "file": "skills/./SKILL.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_md_dotdot_segment",
            [
                {
                    "severity": "warning",
                    "file": "skills/../SKILL.md",
                    "message": "the body is 25000 bytes; only the first 24000 are loaded",
                }
            ],
        ),
        (
            "skill_warning_mixed_with_unrecognized_warning",
            [
                {
                    "severity": "warning",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "the body is 46080 bytes; only the first 24000 are loaded",
                },
                {
                    "severity": "warning",
                    "file": "skills/gemini-api-dev/SKILL.md",
                    "message": "unexpected frontmatter field detected",
                },
            ],
        ),
    ],
)
def test_doctor_agy_plugin_validate_fails_closed_on_error_or_unknown_warning(
    tmp_path: Path,
    case_id: str,
    findings: list[dict[str, str]],
) -> None:
    """Any error finding or unrecognized warning must remain strictly FAIL."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    _write_mock_agy_validate(mock_bin, {"name": "sample-plugin", "findings": findings})

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"{case_id} should have failed closed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "agy plugin validate --strict FAILED: sample-plugin" in msg for msg in data["failures"]
    ), f"{case_id} missing plugin validate failure: {data['failures']}"


def test_doctor_claude_sandbox_env_vars_exempts_mode_deny_only(tmp_path: Path) -> None:
    """Root sandbox.credentials.envVars entries with mode=='deny' PASS."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-opus-5-5",
                "sandbox": {
                    "credentials": {
                        "envVars": [
                            {"name": "ALPACA_API_KEY", "mode": "deny"},
                            {"name": "IBKR_PASSWORD", "mode": "deny"},
                        ]
                    }
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"mode=='deny' sandbox envVars falsely failed doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize(
    ("case_id", "payload", "expected_fragment"),
    [
        (
            "mode_allow_rejected",
            {
                "fastMode": False,
                "sandbox": {
                    "credentials": {"envVars": [{"name": "ALPACA_API_KEY", "mode": "allow"}]}
                },
            },
            "sandbox.credentials.envVars[0].name",
        ),
        (
            "nested_profile_sandbox_rejected",
            {
                "fastMode": False,
                "profile": {
                    "sandbox": {
                        "credentials": {"envVars": [{"name": "ALPACA_API_KEY", "mode": "deny"}]}
                    }
                },
            },
            "profile.sandbox.credentials.envVars[0].name",
        ),
        (
            "missing_mode_rejected",
            {
                "fastMode": False,
                "sandbox": {"credentials": {"envVars": [{"name": "ALPACA_API_KEY"}]}},
            },
            "sandbox.credentials.envVars[0].name",
        ),
        (
            "non_dict_entry_rejected",
            {
                "fastMode": False,
                "sandbox": {"credentials": {"envVars": ["ALPACA_API_KEY"]}},
            },
            "sandbox.credentials.envVars[0]",
        ),
        (
            "key_name_bleed_rejected",
            {
                "fastMode": False,
                "sandbox": {"credentials": {"envVars": [{"mode": "deny", "alpaca_secret": "x"}]}},
            },
            "key:sandbox.credentials.envVars[0].alpaca_secret",
        ),
        (
            "other_field_bleed_rejected",
            {
                "fastMode": False,
                "sandbox": {
                    "credentials": {
                        "envVars": [{"mode": "deny", "name": "SAFE_VAR", "source": "alpaca"}]
                    }
                },
            },
            "sandbox.credentials.envVars[0].source",
        ),
    ],
)
def test_doctor_claude_sandbox_env_vars_fails_closed_non_deny_or_nested(
    tmp_path: Path,
    case_id: str,
    payload: dict[str, Any],
    expected_fragment: str,
) -> None:
    """Non-deny, malformed, key-bleed, extra-field, or nested envVars must FAIL closed."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"{case_id} should have failed closed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        ".claude/settings.json" in msg and expected_fragment in msg for msg in data["failures"]
    ), f"{case_id} missing expected failure fragment {expected_fragment!r}: {data['failures']}"
