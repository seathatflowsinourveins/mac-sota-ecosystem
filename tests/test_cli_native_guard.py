"""Contract and ast-grep enforcement tests for CLI-native Claude settings & CODEOWNERS."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

EXPECTED_RULE_IDS = {
    "no-claude-unharnessed-bypass-permissions-json",
    "no-claude-sandbox-fail-open-json",
    "no-claude-unsandboxed-commands-json",
    "no-claude-sandbox-disabled-json",
    "no-banned-wrapper-hooks-json",
}


def test_cli_native_guard_ruleset_schema() -> None:
    rules_path = REPO_ROOT / "rules" / "cli_native_guard.yml"
    assert rules_path.is_file()
    docs = [doc for doc in yaml.safe_load_all(rules_path.read_text(encoding="utf-8")) if doc]
    rule_ids = {str(doc["id"]) for doc in docs}
    assert rule_ids == EXPECTED_RULE_IDS
    for doc in docs:
        assert doc["language"] == "json"
        assert doc["severity"] == "error"
        assert "rule" in doc
        ignores = [str(p) for p in doc.get("ignores", [])]
        assert not any(pat.startswith(".claude") for pat in ignores), (
            f"Rule {doc['id']} must not ignore .claude/** configs"
        )


def _loads_no_duplicate_keys(raw: str) -> dict[str, object]:
    def _hook(pairs: list[tuple[str, object]]) -> dict[str, object]:
        out: dict[str, object] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"Duplicate JSON key: {k!r}")
            out[k] = v
        return out

    loaded = json.loads(raw, object_pairs_hook=_hook)
    assert isinstance(loaded, dict)
    return loaded


def test_claude_settings_and_codeowners_contracts() -> None:
    settings_path = REPO_ROOT / ".claude" / "settings.json"
    assert settings_path.is_file()
    cfg = _loads_no_duplicate_keys(settings_path.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        _loads_no_duplicate_keys('{"sandbox": {}, "sandbox": {}}')
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        _loads_no_duplicate_keys('{"sandbox": {"enabled": true, "enabled": false}}')

    assert "hooks" not in cfg, ".claude/settings.json must not define repo-level hooks"
    perms = cfg.get("permissions", {})
    assert isinstance(perms, dict)
    assert perms.get("defaultMode") == "bypassPermissions"
    assert perms.get("ask") == []
    deny_list = perms.get("deny", [])
    assert isinstance(deny_list, list)
    assert len(deny_list) == len(set(deny_list)) == 58, (
        f"Expected 58 unique deny entries, got len={len(deny_list)} unique={len(set(deny_list))}"
    )
    assert not any("~/" in entry for entry in deny_list), (
        "Project .claude/settings.json must not contain tilde (~/) deny paths (AGENTS.md)"
    )

    expected_denies = {
        "Read(.env)",
        "Read(.env.*)",
        "Read(**/.env)",
        "Read(**/.env.*)",
        "Edit(.env)",
        "Edit(.env.*)",
        "Edit(**/.env)",
        "Edit(**/.env.*)",
        "Write(.env)",
        "Write(.env.*)",
        "Write(**/.env)",
        "Write(**/.env.*)",
        "Read(age.txt)",
        "Read(**/age.txt)",
        "Read(//**/.config/fnox/age.txt)",
        "Edit(//**/.config/fnox/age.txt)",
        "Write(//**/.config/fnox/age.txt)",
        "Edit(age.txt)",
        "Edit(**/age.txt)",
        "Write(age.txt)",
        "Write(**/age.txt)",
        "Read(//**/.ssh/**)",
        "Edit(//**/.ssh/**)",
        "Write(//**/.ssh/**)",
        "Read(//**/.gemini/config/config.json)",
        "Edit(//**/.gemini/config/config.json)",
        "Write(//**/.gemini/config/config.json)",
        "Read(//**/.codex/auth.json)",
        "Edit(//**/.codex/auth.json)",
        "Write(//**/.codex/auth.json)",
        "Read(//**/Documents/upstream/**)",
        "Edit(//**/Documents/upstream/**)",
        "Write(//**/Documents/upstream/**)",
        "Bash(*:4001*)",
        "Bash(*:4002*)",
        "Bash(*:7496*)",
        "Bash(*:7497*)",
        "Bash(*:8796*)",
        "Bash(*:8798*)",
        "Bash(git * --hard*)",
        "Bash(git checkout -- *)",
        "Bash(git stash drop *)",
        "Bash(git clean *)",
        "Bash(git restore *)",
        "Bash(*git*push*--force*)",
        "Bash(*git*push* -f*)",
        "Bash(*git*push* +*)",
        "Bash(*--no-verify*)",
        "Bash(gh pr merge *)",
        "Bash(gh api *merge*)",
        "Edit(.claude/settings*.json)",
        "Edit(/.claude/settings*.json)",
        "Write(.claude/settings*.json)",
        "Write(/.claude/settings*.json)",
        "Edit(.claude/hooks/**)",
        "Edit(/.claude/hooks/**)",
        "Write(.claude/hooks/**)",
        "Write(/.claude/hooks/**)",
    }
    assert set(deny_list) == expected_denies

    assert sum(1 for entry in deny_list if "(//**/" in entry) == 15
    sandbox = cfg.get("sandbox", {})
    assert isinstance(sandbox, dict)
    assert sandbox.get("enabled") is True
    assert sandbox.get("failIfUnavailable") is True
    assert sandbox.get("allowUnsandboxedCommands") is False
    assert sandbox.get("autoAllowBashIfSandboxed") is True

    codeowners_path = REPO_ROOT / ".github" / "CODEOWNERS"
    assert codeowners_path.is_file()
    codeowners_lines = {
        line.strip()
        for line in codeowners_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for protected in (
        "/.github/ @seathatflowsinourveins",
        "/.claude/ @seathatflowsinourveins",
        "/core/ @seathatflowsinourveins",
        "/scripts/ @seathatflowsinourveins",
        "/rules/ @seathatflowsinourveins",
        "/sgconfig.yml @seathatflowsinourveins",
        "/tests/test_cli_native_guard.py @seathatflowsinourveins",
        "/.pre-commit-config.yaml @seathatflowsinourveins",
        "/justfile @seathatflowsinourveins",
        "/UPSTREAM_MAP.toml @seathatflowsinourveins",
    ):
        assert protected in codeowners_lines, f"CODEOWNERS missing required rule: {protected}"


def test_cli_native_guard_positive_negative_and_live_hidden_scan(tmp_path: Path) -> None:
    ast_grep_bin = shutil.which("ast-grep")
    if ast_grep_bin is None:
        pytest.skip("ast-grep binary not in PATH")

    # 1. Live repo scan including hidden directories (.claude/settings.json) must pass.
    live_proc = subprocess.run(
        [
            ast_grep_bin,
            "scan",
            "--config",
            str(REPO_ROOT / "sgconfig.yml"),
            "--no-ignore",
            "hidden",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert live_proc.returncode == 0, (
        f"ast-grep --no-ignore hidden failed on live repo:\n{live_proc.stdout}\n{live_proc.stderr}"
    )

    # 2. Isolated fixture: positive hidden .claude/settings.json must pass.
    rules_src = (REPO_ROOT / "rules" / "cli_native_guard.yml").read_text(encoding="utf-8")
    (tmp_path / "sgconfig.yml").write_text("ruleDirs:\n  - rules\n", encoding="utf-8")
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "cli_native_guard.yml").write_text(rules_src, encoding="utf-8")

    hidden_claude_dir = tmp_path / ".claude"
    hidden_claude_dir.mkdir()
    hidden_settings = hidden_claude_dir / "settings.json"
    hidden_settings.write_text(
        json.dumps(
            {
                "sandbox": {
                    "enabled": True,
                    "failIfUnavailable": True,
                    "allowUnsandboxedCommands": False,
                    "autoAllowBashIfSandboxed": True,
                },
                "otherPlugin": {"enabled": False},
                "permissions": {
                    "defaultMode": "bypassPermissions",
                    "deny": ["Read(.env)"],
                    "ask": [],
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    pos_proc = subprocess.run(
        [
            ast_grep_bin,
            "scan",
            "--config",
            str(tmp_path / "sgconfig.yml"),
            "--no-ignore",
            "hidden",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert pos_proc.returncode == 0, (
        "Clean hidden .claude/settings.json unexpectedly failed:\n"
        f"{pos_proc.stdout}\n{pos_proc.stderr}"
    )

    # 3. Negative fixtures in hidden .claude/settings.json must trigger all 5 rules.
    hidden_settings.write_text(
        json.dumps(
            {
                "sandbox": {
                    "enabled": False,
                    "failIfUnavailable": False,
                    "allowUnsandboxedCommands": True,
                },
                "permissions": {"defaultMode": "bypassPermissions", "ask": []},
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "*",
                            "hooks": [{"type": "command", "command": "npx oh-my-claudecode"}],
                        }
                    ]
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    neg_hidden_proc = subprocess.run(
        [
            ast_grep_bin,
            "scan",
            "--config",
            str(tmp_path / "sgconfig.yml"),
            "--no-ignore",
            "hidden",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    neg_hidden_out = neg_hidden_proc.stdout + neg_hidden_proc.stderr
    assert neg_hidden_proc.returncode != 0
    for rule_id in EXPECTED_RULE_IDS:
        assert rule_id in neg_hidden_out, (
            f"Expected {rule_id} to trigger on hidden .claude/settings.json; got:\n{neg_hidden_out}"
        )

    # 4. bypassPermissions with full 4-flag sandbox but empty deny: [] must fail closed.
    hidden_settings.write_text(
        json.dumps(
            {
                "sandbox": {
                    "enabled": True,
                    "failIfUnavailable": True,
                    "allowUnsandboxedCommands": False,
                    "autoAllowBashIfSandboxed": True,
                },
                "permissions": {"defaultMode": "bypassPermissions", "deny": [], "ask": []},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    empty_deny_proc = subprocess.run(
        [
            ast_grep_bin,
            "scan",
            "--config",
            str(tmp_path / "sgconfig.yml"),
            "--no-ignore",
            "hidden",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    empty_deny_out = empty_deny_proc.stdout + empty_deny_proc.stderr
    assert empty_deny_proc.returncode != 0
    assert "no-claude-unharnessed-bypass-permissions-json" in empty_deny_out, (
        f"Expected unharnessed bypass rule on empty deny list; got:\n{empty_deny_out}"
    )

    # 4b. Blank/whitespace-only deny entries and stringified sandbox booleans under
    # bypassPermissions must BOTH fail closed as unharnessed.
    for case_name, payload in (
        (
            "blank_deny",
            {
                "sandbox": {
                    "enabled": True,
                    "failIfUnavailable": True,
                    "allowUnsandboxedCommands": False,
                    "autoAllowBashIfSandboxed": True,
                },
                "permissions": {
                    "defaultMode": "bypassPermissions",
                    "deny": ["", "   "],
                    "ask": [],
                },
            },
        ),
        (
            "stringified_sandbox_booleans",
            {
                "sandbox": {
                    "enabled": "true",
                    "failIfUnavailable": "true",
                    "allowUnsandboxedCommands": "false",
                    "autoAllowBashIfSandboxed": "true",
                },
                "permissions": {
                    "defaultMode": "bypassPermissions",
                    "deny": ["Bash(git clean *)"],
                    "ask": [],
                },
            },
        ),
    ):
        hidden_settings.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        strict_proc = subprocess.run(
            [
                ast_grep_bin,
                "scan",
                "--config",
                str(tmp_path / "sgconfig.yml"),
                "--no-ignore",
                "hidden",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        strict_out = strict_proc.stdout + strict_proc.stderr
        assert strict_proc.returncode != 0, f"Expected {case_name} to fail closed"
        assert "no-claude-unharnessed-bypass-permissions-json" in strict_out, (
            f"Expected unharnessed bypass rule on {case_name}; got:\n{strict_out}"
        )

    # 4c. Individual missing-key matrix: omitting sandbox or any of the 4 required flags
    # under bypassPermissions must fail closed.
    base_sandbox = {
        "enabled": True,
        "failIfUnavailable": True,
        "allowUnsandboxedCommands": False,
        "autoAllowBashIfSandboxed": True,
    }
    missing_cases: list[tuple[str, dict[str, object]]] = [
        (
            "missing_sandbox",
            {
                "permissions": {
                    "defaultMode": "bypassPermissions",
                    "deny": ["Bash(git clean *)"],
                    "ask": [],
                },
            },
        ),
    ]
    for omitted_key in (
        "enabled",
        "failIfUnavailable",
        "allowUnsandboxedCommands",
        "autoAllowBashIfSandboxed",
    ):
        sb_copy = {k: v for k, v in base_sandbox.items() if k != omitted_key}
        missing_cases.append(
            (
                f"missing_{omitted_key}",
                {
                    "sandbox": sb_copy,
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["Bash(git clean *)"],
                        "ask": [],
                    },
                },
            )
        )
    for case_name, payload in missing_cases:
        hidden_settings.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        miss_proc = subprocess.run(
            [
                ast_grep_bin,
                "scan",
                "--config",
                str(tmp_path / "sgconfig.yml"),
                "--no-ignore",
                "hidden",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        miss_out = miss_proc.stdout + miss_proc.stderr
        assert miss_proc.returncode != 0, f"Expected {case_name} to fail closed"
        assert "no-claude-unharnessed-bypass-permissions-json" in miss_out, (
            f"Expected unharnessed bypass rule on {case_name}; got:\n{miss_out}"
        )

    # 4d. autoAllowBashIfSandboxed: false, per-flag stringified booleans, escaped-whitespace
    # denies, and mixed blank+valid deny lists under bypassPermissions must ALL fail closed.
    raw_strict_cases: list[tuple[str, str]] = [
        (
            "auto_allow_false",
            json.dumps(
                {
                    "sandbox": {
                        "enabled": True,
                        "failIfUnavailable": True,
                        "allowUnsandboxedCommands": False,
                        "autoAllowBashIfSandboxed": False,
                    },
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["Bash(git clean *)"],
                        "ask": [],
                    },
                },
                indent=2,
            ),
        ),
        (
            "escaped_tab_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\t"],"ask":[]}}',
        ),
        (
            "escaped_newline_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\n"],"ask":[]}}',
        ),
        (
            "escaped_u0020_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\u0020"],"ask":[]}}',
        ),
        (
            "escaped_u00a0_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\u00a0"],"ask":[]}}',
        ),
        (
            "mixed_valid_and_escaped_blank",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions",'
            '"deny":["Bash(git clean *)","","\\t"],"ask":[]}}',
        ),
        (
            "mixed_valid_and_non_string_null",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions",'
            '"deny":["Bash(git clean *)",null],"ask":[]}}',
        ),
        (
            "escaped_ufeff_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\ufeff"],"ask":[]}}',
        ),
        (
            "literal_ufeff_only",
            json.dumps(
                {
                    "sandbox": base_sandbox,
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["\ufeff"],
                        "ask": [],
                    },
                },
                ensure_ascii=False,
            ),
        ),
        (
            "mixed_valid_and_literal_ufeff",
            json.dumps(
                {
                    "sandbox": base_sandbox,
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["Bash(git clean *)", "\ufeff"],
                        "ask": [],
                    },
                },
                ensure_ascii=False,
            ),
        ),
        (
            "literal_zwsp_u200b_only",
            json.dumps(
                {
                    "sandbox": base_sandbox,
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["\u200b"],
                        "ask": [],
                    },
                },
                ensure_ascii=False,
            ),
        ),
        (
            "mixed_valid_and_literal_zwj_u200d",
            json.dumps(
                {
                    "sandbox": base_sandbox,
                    "permissions": {
                        "defaultMode": "bypassPermissions",
                        "deny": ["Bash(git clean *)", "\u200c\u200d"],
                        "ask": [],
                    },
                },
                ensure_ascii=False,
            ),
        ),
        (
            "escaped_u200d_only",
            '{"sandbox":{"enabled":true,"failIfUnavailable":true,'
            '"allowUnsandboxedCommands":false,"autoAllowBashIfSandboxed":true},'
            '"permissions":{"defaultMode":"bypassPermissions","deny":["\\u200d"],"ask":[]}}',
        ),
    ]
    for flag_key, str_val in (
        ("enabled", "true"),
        ("failIfUnavailable", "true"),
        ("allowUnsandboxedCommands", "false"),
        ("autoAllowBashIfSandboxed", "true"),
    ):
        sb_str: dict[str, object] = dict(base_sandbox)
        sb_str[flag_key] = str_val
        raw_strict_cases.append(
            (
                f"stringified_{flag_key}",
                json.dumps(
                    {
                        "sandbox": sb_str,
                        "permissions": {
                            "defaultMode": "bypassPermissions",
                            "deny": ["Bash(git clean *)"],
                            "ask": [],
                        },
                    },
                    indent=2,
                ),
            )
        )
    for case_name, raw_payload in raw_strict_cases:
        hidden_settings.write_text(raw_payload + "\n", encoding="utf-8")
        edge_proc = subprocess.run(
            [
                ast_grep_bin,
                "scan",
                "--config",
                str(tmp_path / "sgconfig.yml"),
                "--no-ignore",
                "hidden",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        edge_out = edge_proc.stdout + edge_proc.stderr
        assert edge_proc.returncode != 0, f"Expected {case_name} to fail closed"
        assert "no-claude-unharnessed-bypass-permissions-json" in edge_out, (
            f"Expected unharnessed bypass rule on {case_name}; got:\n{edge_out}"
        )

    # 5. String-typed "true"/"false" variants (incl. failIfUnavailable: "false") must fail closed.
    hidden_settings.write_text(
        json.dumps(
            {
                "sandbox": {
                    "enabled": "false",
                    "failIfUnavailable": "false",
                    "allowUnsandboxedCommands": "true",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    str_neg_proc = subprocess.run(
        [
            ast_grep_bin,
            "scan",
            "--config",
            str(tmp_path / "sgconfig.yml"),
            "--no-ignore",
            "hidden",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    str_neg_out = str_neg_proc.stdout + str_neg_proc.stderr
    assert str_neg_proc.returncode != 0
    for rule_id in (
        "no-claude-sandbox-fail-open-json",
        "no-claude-unsandboxed-commands-json",
        "no-claude-sandbox-disabled-json",
    ):
        assert rule_id in str_neg_out, (
            f"Expected {rule_id} to trigger on string-typed boolean; got:\n{str_neg_out}"
        )

    # 5. Also verify oh-my-codex and claude-flow individually trigger no-banned-wrapper-hooks-json.
    for wrapper in ("oh-my-codex", "claude-flow"):
        hidden_settings.write_text(
            json.dumps({"mcpServers": {"bad": {"command": wrapper}}}, indent=2) + "\n",
            encoding="utf-8",
        )
        w_proc = subprocess.run(
            [
                ast_grep_bin,
                "scan",
                "--config",
                str(tmp_path / "sgconfig.yml"),
                "--no-ignore",
                "hidden",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        w_out = w_proc.stdout + w_proc.stderr
        assert w_proc.returncode != 0
        assert "no-banned-wrapper-hooks-json" in w_out, (
            f"Expected no-banned-wrapper-hooks-json for {wrapper}; got:\n{w_out}"
        )
