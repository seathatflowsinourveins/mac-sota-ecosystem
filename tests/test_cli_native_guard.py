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


def test_claude_settings_and_codeowners_contracts() -> None:
    settings_path = REPO_ROOT / ".claude" / "settings.json"
    assert settings_path.is_file()
    cfg = json.loads(settings_path.read_text(encoding="utf-8"))

    assert "hooks" not in cfg, ".claude/settings.json must not define repo-level hooks"
    perms = cfg.get("permissions", {})
    assert perms.get("defaultMode") == "bypassPermissions"
    assert perms.get("ask") == []
    deny = set(perms.get("deny", []))

    required_denies = {
        "Read(.env)",
        "Read(.env.*)",
        "Read(**/.env)",
        "Read(**/.env.*)",
        "Read(**/age.txt)",
        "Read(**/.config/fnox/age.txt)",
        "Read(~/.ssh/**)",
        "Edit(~/.ssh/**)",
        "Write(~/.ssh/**)",
        "Read(~/.gemini/config/config.json)",
        "Read(~/.codex/auth.json)",
        "Read(~/Documents/upstream/**)",
        "Edit(~/Documents/upstream/**)",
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
    missing = sorted(required_denies - deny)
    assert not missing, f".claude/settings.json missing required deny entries: {missing}"

    sandbox = cfg.get("sandbox", {})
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
