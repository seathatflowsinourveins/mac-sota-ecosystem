"""Wave 26 Track B contract tests for Dec-16 SOTA native CLIs, routing, Fable cap, and pools."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from scripts import sync_mac_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"

BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
GIT_BIN = shutil.which("git") or "/usr/bin/git"
GREP_BIN = shutil.which("grep") or "/usr/bin/grep"

LEGACY_MODEL_RE = re.compile(
    r"\b(?:gemini[-_ ]?4[-_ ]?argon(?:[-_ ]?(?:low|medium|high|xhigh))?|"
    r"argon[-_ ]?(?:low|medium|high|xhigh)|"
    r"(?:gemini[-_ ]?pro[-_ ]?orchestrator[-_ ]|orchestrator *[(])argon|"
    r"gemini[-_ ]?3[._-]8(?:[-_ ]?flash)?|"
    r"gemini[-_ ]?2[._-]5(?:[._-][a-z0-9]+)*|"
    r"gpt[-_ ]?oss[-_ ]?120b|"
    r"gpt[-_ ]?6[._-]2(?:[._-][a-z0-9]+)*|"
    r"(?:claude[-_ ]?)?(?:sonnet|opus|haiku)[-_ ]?4(?:[._-][a-z0-9]+)*|"
    r"claude[-_ ]?4(?:[._-][a-z0-9]+)*|"
    r"(?:claude[-_ ]?)?fable[-_ ]?5[._-]1(?:[._-][a-z0-9]+)*)(?:\b|_)",
    re.IGNORECASE,
)

LEGACY_WRAPPER_PACKAGE_RE = re.compile(
    r"\b(?:oh-my-claudecode|oh-my-codex|bmad-method)\b",
    re.IGNORECASE,
)

EXPECTED_ORCA_POOLS = {
    "claude": 8,
    "codex": 7,
    "antigravity": 5,
    "opencode": 3,
}


def _make_clean_doctor_home(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal clean HOME and mock PATH where doctor-mac-foundation.sh passes."""
    fake_home = tmp_path / "home"
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir(parents=True)

    for rel in (
        ".agents",
        ".agents/skills/systematic-debugging",
        ".codex",
        ".claude",
        ".config/opencode",
        ".pi/agent",
        ".gemini/config/plugins/sample-plugin",
        ".local/bin",
        ".local/share/mise/shims",
    ):
        (fake_home / rel).mkdir(parents=True, exist_ok=True)

    (fake_home / ".agents" / "CHARTER.md").write_text("# Charter\nMAC_BROKER_PORTS=0\n", "utf-8")
    (fake_home / ".agents" / "skills" / "systematic-debugging" / "SKILL.md").write_text(
        "# Debug\n", encoding="utf-8"
    )
    for dst in (
        ".gemini/GEMINI.md",
        ".claude/CLAUDE.md",
        ".codex/AGENTS.md",
        ".config/opencode/AGENTS.md",
        ".pi/agent/AGENTS.md",
    ):
        (fake_home / dst).symlink_to(fake_home / ".agents" / "CHARTER.md")
    for dst in (
        ".claude/skills",
        ".codex/skills",
        ".config/opencode/skills",
        ".pi/agent/skills",
        ".gemini/skills",
    ):
        (fake_home / dst).symlink_to(fake_home / ".agents" / "skills")

    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(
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
    (fake_home / ".codex" / "config.toml").write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\n"
        "fast_mode = false\n",
        encoding="utf-8",
    )
    (fake_home / ".claude" / "settings.json").write_text(
        json.dumps({"fastMode": False, "model": "claude-opus-5-5"}) + "\n",
        encoding="utf-8",
    )

    tools = {
        "mise": "echo '2026.12.4'",
        "uv": "echo 'uv 0.13.12'",
        "just": "echo 'just 1.59.0'",
        "fnox": "echo 'fnox 1.51.0'",
        "age": "echo 'v1.4.0'",
        "prek": "echo 'prek 0.6.1'",
        "ruff": "echo 'ruff 0.17.6'",
        "ty": "echo 'ty 1.1.0'",
        "ast-grep": "echo 'ast-grep 0.51.3'",
        "gitleaks": "echo '8.30.1'",
        "zensical": "echo 'zensical 0.1.5'",
        "skillevaluator": "echo '1.3.1'",
        "codebase-memory-mcp": (
            'if [ "${1:-}" = config ] && [ "${2:-}" = get ]; then\n'
            '  case "${3:-}" in index_max_files) echo 50000 ;;'
            " index_max_source_mb) echo 512 ;; esac\n"
            'else\n  echo "codebase-memory-mcp 0.12.1"\nfi'
        ),
        "xerj": "echo 'xerj 0.1.0'",
        "agy": (
            'if [ "${1:-}" = --version ]; then\n  echo "1.5.30"\n'
            'elif [ "${1:-}" = plugin ] && [ "${2:-}" = validate ]; then\n'
            '  echo \'{"errors":[],"warnings":[]}\'\nfi'
        ),
        "codex": "echo 'codex-cli 0.177.3'",
        "opencode": "echo '2.5.1'",
        "claude": "echo '2.1.348 (Claude Code)'",
        "orca": "echo '1.4.308'",
        "lsof": "exit 1",
        "curl": "printf '200'",
        "tailscale": "echo '{}'",
    }
    for name, body in tools.items():
        path = mock_bin / name
        path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    cbm_shim = fake_home / ".local" / "share" / "mise" / "shims" / "codebase-memory-mcp"
    cbm_shim.write_text(f"#!/usr/bin/env bash\n{tools['codebase-memory-mcp']}\n", encoding="utf-8")
    cbm_shim.chmod(0o755)
    return fake_home, mock_bin


def _load_upstream_cfg() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))


def _validate_fable_cap_policy(
    *,
    claude_default_model: str,
    fable_weekly_cap_pct: int,
    fable_active_accounts_max: int,
    orca_claude_pool: int,
) -> list[str]:
    errors: list[str] = []
    if claude_default_model == "claude-fable-5-2":
        errors.append("default Claude model must not burn claude-fable-5-2 automatically")
    if not (0 < fable_weekly_cap_pct <= 50):
        errors.append(f"fable weekly cap must stay <= 50%, got {fable_weekly_cap_pct}")
    if fable_active_accounts_max > orca_claude_pool or fable_active_accounts_max > 2:
        errors.append(f"fable active accounts exceeded limit: {fable_active_accounts_max}")
    return errors


def test_zero_legacy_models_and_retired_wrappers_across_repo() -> None:
    scan_roots = (
        REPO_ROOT / "core",
        REPO_ROOT / "launchd",
        REPO_ROOT / "plugins",
        REPO_ROOT / "templates",
        REPO_ROOT / "evals",
        REPO_ROOT / "UPSTREAM_MAP.toml",
        REPO_ROOT / "mise.toml",
        REPO_ROOT / "pyproject.toml",
    )
    for root in scan_roots:
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        for path in files:
            text = path.read_text(encoding="utf-8")
            assert not LEGACY_MODEL_RE.search(text), f"Legacy model found in {path}"
            assert not sync_mac_manifest._RETIRING_MODEL_RE.search(text), (
                f"Retiring model matched in {path}"
            )
            if path.name != "UPSTREAM_MAP.toml":
                assert not LEGACY_WRAPPER_PACKAGE_RE.search(text), (
                    f"Legacy wrapper token found in {path}"
                )

    upstream = _load_upstream_cfg()
    banned = {str(p).lower() for p in upstream["rules"]["banned_packages"]}
    assert "bmad-method" in banned
    m2_rejected = set(upstream["layers"]["M2"]["rejected_overlaps"])
    assert "legacy-omx-omc-stop-hooks" in m2_rejected


@pytest.mark.parametrize(
    "legacy_model",
    [
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-3.8-flash",
        "gemini_3_8_flash_high",
        "gemini-4-argon",
        "argon-high",
        "Orchestrator (Argon)",
        "gpt-6.2-astra",
        "gpt-6.2-sol",
        "gpt-oss-120b",
        "claude-4",
        "claude-4.6",
        "opus-4",
        "opus-4.5",
        "claude-opus-4-6",
        "sonnet-4",
        "haiku-4.5",
        "claude-fable-5-1",
    ],
)
def test_retiring_model_matcher_rejects_legacy_counterexamples(legacy_model: str) -> None:
    assert sync_mac_manifest._RETIRING_MODEL_RE.search(legacy_model), (
        f"_RETIRING_MODEL_RE failed to reject legacy model: {legacy_model!r}"
    )


@pytest.mark.parametrize(
    "allowed_model",
    [
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "gemini-embedding-2",
        "gpt-6.3-astra",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-fable-5-2",
        "argon2id",
        "claude-404",
    ],
)
def test_retiring_model_matcher_preserves_frontier_and_safe_tokens(allowed_model: str) -> None:
    assert not sync_mac_manifest._RETIRING_MODEL_RE.search(allowed_model), (
        f"_RETIRING_MODEL_RE false-positived on allowed token: {allowed_model!r}"
    )


def test_doctor_fails_closed_on_legacy_models_and_passes_clean_home(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_doctor_home(tmp_path)
    doctor_script = SCRIPTS_DIR / "doctor-mac-foundation.sh"
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"}

    clean = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert clean.returncode == 0, clean.stdout + clean.stderr
    clean_doc = json.loads(clean.stdout)
    assert clean_doc["verdict"] == "PASS"
    assert clean_doc["fail_count"] == 0

    agy_cfg = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)
    for bad_model in ("gemini-2.5-pro", "gpt-6.2-astra", "claude-4.6", "opus-4.5"):
        agy_cfg.write_text(json.dumps({"model": bad_model}) + "\n", encoding="utf-8")
        bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad.returncode != 0, f"doctor must reject legacy model {bad_model!r}"
        bad_doc = json.loads(bad.stdout)
        assert any("Sunset 2026-11-30 model slug detected" in msg for msg in bad_doc["failures"]), (
            bad_doc
        )

    # Verify convergence loop SUNSET_MODEL_REGEX parity via macOS grep -E.
    loop_text = (SCRIPTS_DIR / "run_mac_convergence_loop.sh").read_text(encoding="utf-8")
    m = re.search(r"^SUNSET_MODEL_REGEX='([^']+)'$", loop_text, re.MULTILINE)
    assert m is not None
    loop_regex = m.group(1)
    for bad_token in ("gemini-2.5-pro", "gpt-6.2-astra", "claude-4.6", "opus-4.5"):
        hit = subprocess.run(
            [GREP_BIN, "-Ein", loop_regex],
            input=f"model={bad_token}\n",
            capture_output=True,
            text=True,
            check=False,
        )
        assert hit.returncode == 0, f"SUNSET_MODEL_REGEX missed {bad_token!r}"
    for safe_token in (
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "gemini-embedding-2",
        "gpt-6.3-astra",
        "claude-opus-5-5",
    ):
        miss = subprocess.run(
            [GREP_BIN, "-Ein", loop_regex],
            input=f"model={safe_token}\n",
            capture_output=True,
            text=True,
            check=False,
        )
        assert miss.returncode == 1, f"SUNSET_MODEL_REGEX false-positived on {safe_token!r}"


def test_dec16_sota_cli_versions_and_feature_parity() -> None:
    doctor_text = (SCRIPTS_DIR / "doctor-mac-foundation.sh").read_text(encoding="utf-8")
    assert 'readonly RECORDED_MAC_AGY_VERSION="1.5.30"' in doctor_text
    assert 'readonly RECORDED_MAC_CODEX_VERSION="0.177.3"' in doctor_text
    assert 'readonly RECORDED_MAC_CLAUDE_VERSION="2.1.348"' in doctor_text
    assert 'readonly RECORDED_MAC_ORCA_VERSION="1.4.308"' in doctor_text
    assert 'readonly RECORDED_MAC_GEMINI_CLI_VERSION="0.72.0"' in doctor_text

    codex_cfg = tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "codex-config.toml.template").read_text(
            encoding="utf-8"
        )
    )
    assert codex_cfg["model"] == "gpt-6.3-astra"
    assert codex_cfg["model_reasoning_effort"] == "high"
    assert codex_cfg["service_tier"] == "default"
    assert codex_cfg["features"]["fast_mode"] is False
    assert codex_cfg["features"]["multi_agent_v2"] is True
    assert codex_cfg["features"]["goals"] is True
    assert codex_cfg["features"]["memories"] is True
    assert codex_cfg["agents"]["default_subagent_model"] == "gpt-6.3-astra"
    assert codex_cfg["plugins"]["superpowers@openai-api-curated"]["enabled"] is False

    agy_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "antigravity-cli-settings.json").read_text(
            encoding="utf-8"
        )
    )
    assert agy_cfg["model"] == "Gemini 4 Neon (XHigh)"
    assert agy_cfg["agentMode"] == "auto"
    assert agy_cfg["enableTerminalSandbox"] is True

    contract = json.loads(
        (REPO_ROOT / "templates" / "noesis_federation_contract.json").read_text(encoding="utf-8")
    )
    baselines = contract["peers"]["mac"]["harness_version_policy"]["recorded_mac_harnesses"]
    assert baselines["claude"] == "2.1.348"
    assert baselines["codex"] == "0.177.3"
    assert baselines["agy"] == "1.5.30"
    assert baselines["gemini-cli"] == "0.72.0"
    assert baselines["orca"] == "1.4.308"

    gov = contract["peers"]["mac"]["native_cli_and_pool_governance"]
    assert gov["codex_0_177_3"]["features"] == ["multi_agent_v2", "goals", "memories"]
    assert gov["codex_0_177_3"]["commands"] == ["codex review", "codex exec", "codex doctor"]
    assert gov["claude_2_1_348"]["workflows"] == ["/code-review", "/eval-builder"]
    assert gov["claude_2_1_348"]["isolation_flag"] == "--bare"
    assert gov["agy_and_gemini_cli_0_72_0"]["models"] == [
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "gemini-embedding-2",
    ]
    assert gov["agy_and_gemini_cli_0_72_0"]["swarm_coordination"] == "/swarm"

    review_md = (REPO_ROOT / "REVIEW.md").read_text(encoding="utf-8")
    adr4 = (REPO_ROOT / "docs" / "adr" / "ADR-0004.md").read_text(encoding="utf-8")
    adr5 = (REPO_ROOT / "docs" / "adr" / "ADR-0005.md").read_text(encoding="utf-8")
    for text in (review_md, adr4):
        text_lower = text.lower()
        for tok in (
            "2.1.348",
            "0.177.3",
            "0.72.0",
            "gpt-6.3-astra",
            "codex review",
            "codex exec",
            "multi_agent_v2",
            "goals",
            "memories",
            "/code-review",
            "/eval-builder",
            "--bare",
            "claude-opus-5-5",
            "claude-fable-5-2",
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-embedding-2",
            "/swarm",
        ):
            assert tok.lower() in text_lower, f"missing token {tok!r}"
    assert "/eval-builder" in adr5 and "--bare" in adr5


def test_fable_50_pct_cap_and_multi_account_pool_governance(tmp_path: Path) -> None:
    claude_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "claude-settings.json").read_text(
            encoding="utf-8"
        )
    )
    assert claude_cfg["model"] == "claude-opus-5-5"
    assert claude_cfg["fastMode"] is False
    assert "claude-opus-5-5" in claude_cfg["modelSettings"]
    assert "claude-fable-5-2" in claude_cfg["modelSettings"]

    upstream = _load_upstream_cfg()
    rules = upstream["rules"]
    assert rules["claude_default_model"] == "claude-opus-5-5"
    assert rules["claude_fable_model"] == "claude-fable-5-2"
    assert rules["claude_fable_weekly_cap_pct"] == 50
    assert rules["claude_fable_active_accounts_max"] == 2
    assert rules["orca_managed_account_pools"] == EXPECTED_ORCA_POOLS

    contract = json.loads(
        (REPO_ROOT / "templates" / "noesis_federation_contract.json").read_text(encoding="utf-8")
    )
    gov = contract["peers"]["mac"]["native_cli_and_pool_governance"]
    assert gov["orca_managed_account_pools"] == EXPECTED_ORCA_POOLS
    assert (
        _validate_fable_cap_policy(
            claude_default_model=claude_cfg["model"],
            fable_weekly_cap_pct=rules["claude_fable_weekly_cap_pct"],
            fable_active_accounts_max=rules["claude_fable_active_accounts_max"],
            orca_claude_pool=rules["orca_managed_account_pools"]["claude"],
        )
        == []
    )

    # Negative controls: > 50% Fable cap, > 2 active accounts, or Fable-by-default MUST fail.
    assert _validate_fable_cap_policy(
        claude_default_model="claude-fable-5-2",
        fable_weekly_cap_pct=50,
        fable_active_accounts_max=2,
        orca_claude_pool=8,
    )
    assert _validate_fable_cap_policy(
        claude_default_model="claude-opus-5-5",
        fable_weekly_cap_pct=65,
        fable_active_accounts_max=2,
        orca_claude_pool=8,
    )
    assert _validate_fable_cap_policy(
        claude_default_model="claude-opus-5-5",
        fable_weekly_cap_pct=50,
        fable_active_accounts_max=3,
        orca_claude_pool=8,
    )

    fnox_tpl = tomllib.loads((REPO_ROOT / "core" / "fnox.toml.template").read_text("utf-8"))
    assert fnox_tpl["default_provider"] == "age"
    assert fnox_tpl["providers"]["age"]["type"] == "age"
    for entry in fnox_tpl.get("secrets", {}).values():
        assert entry["provider"] == "age"
        assert "value" not in entry

    # Verify run_mac_convergence_loop.sh defaults non-audit Claude to claude-opus-5-5 and
    # honors explicit MAC_CONVERGENCE_CLAUDE_MODEL opt-in override without burning Fable by default.
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    capture = tmp_path / "claude_args.jsonl"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('2.1.348 (Claude Code)')\n"
        "    sys.exit(0)\n"
        "if 'auth' in sys.argv and 'status' in sys.argv:\n"
        "    print('{\"loggedIn\": true}')\n"
        "    sys.exit(0)\n"
        "with open(os.environ['CAPTURE_FILE'], 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'ok'}))\n",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    for ok_cmd in ("lsof",):
        p = fake_bin / ok_cmd
        p.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        p.chmod(0o755)

    target_repo = tmp_path / "target_repo"
    target_repo.mkdir()
    subprocess.run([GIT_BIN, "init", "-q", str(target_repo)], check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(target_repo), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run([GIT_BIN, "-C", str(target_repo), "config", "user.name", "Test"], check=True)
    (target_repo / "README.md").write_text("# Target\n", encoding="utf-8")
    subprocess.run([GIT_BIN, "-C", str(target_repo), "add", "README.md"], check=True)
    subprocess.run([GIT_BIN, "-C", str(target_repo), "commit", "-q", "-m", "init"], check=True)

    loop_script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"
    base_env = {
        "HOME": str(tmp_path),
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "CAPTURE_FILE": str(capture),
        "MAC_CONVERGENCE_STATE_DIR": str(tmp_path / "state"),
        "MAC_CONVERGENCE_SKIP_ROUTER_PROBE": "1",
    }
    res_def = subprocess.run(
        [
            BASH_BIN,
            str(loop_script),
            "--once",
            "--role",
            "author",
            "--agent",
            "claude",
            "--prompt",
            "Check default",
            "--target-repo",
            str(target_repo),
        ],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_def.returncode == 0, res_def.stdout + res_def.stderr
    res_ov = subprocess.run(
        [
            BASH_BIN,
            str(loop_script),
            "--once",
            "--role",
            "author",
            "--agent",
            "claude",
            "--prompt",
            "Check explicit override",
            "--target-repo",
            str(target_repo),
        ],
        env={**base_env, "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ov.returncode == 0, res_ov.stdout + res_ov.stderr

    calls = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    assert calls[0][calls[0].index("--model") + 1] == "claude-opus-5-5"
    assert calls[1][calls[1].index("--model") + 1] == "claude-fable-5-2"


def test_loopback_zero_broker_and_bounded_adr_invariants() -> None:
    upstream = _load_upstream_cfg()
    rules = upstream["rules"]
    assert rules["mac_broker_ports"] == 0
    assert rules["omniroute_loopback_url"] == "http://127.0.0.1:20128"
    assert rules["omniroute_emergency_fallback"] is False
    assert rules["omniroute_combo_routing_permitted"] is False

    local_models = tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "local-models.example.toml").read_text("utf-8")
    )
    routing = local_models["routing"]
    assert routing["omniroute_direct_loopback_url"] == "http://127.0.0.1:20128"
    assert routing["omniroute_direct_api_key_only"] is True
    assert routing["omniroute_emergency_fallback_required_false"] is True
    assert routing["consumer_oauth_proxy_banned"] is True

    probe = SCRIPTS_DIR / "model_router_probe.sh"
    bad_omni = subprocess.run(
        [BASH_BIN, str(probe), "--json"],
        env={**os.environ, "LOCAL_OMNIROUTE_URL": "http://192.0.2.10:20128"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_omni.returncode != 0
    bad_port = subprocess.run(
        [BASH_BIN, str(probe), "--json"],
        env={**os.environ, "LOCAL_BIFROST_URL": "http://127.0.0.1:20128"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_port.returncode != 0

    adr_files = sorted((REPO_ROOT / "docs" / "adr").glob("ADR-*.md"))
    assert [p.name for p in adr_files] == [f"ADR-{i:04d}.md" for i in range(1, 9)]
    assert not (REPO_ROOT / "docs" / "adr" / "ADR-0009.md").exists()

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    charter_text = (REPO_ROOT / "core" / "CHARTER.md").read_text(encoding="utf-8")
    assert len(agents_text.splitlines()) <= 45 and len(agents_text) <= 1600
    assert len(charter_text.splitlines()) <= 30 and len(charter_text) <= 1200
