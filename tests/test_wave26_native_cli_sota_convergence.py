"""Wave 26 Track B contract tests for Dec-16 SOTA native CLIs, routing, Fable cap, and pools."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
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

LEGACY_WRAPPER_RE = re.compile(
    r"(?:^|[/\s\"'=])(?:omc|omx|openclaw|oh-my-claudecode|oh-my-codex|bmad-method)"
    r"(?:\.(?:sh|py|js|cjs|mjs|ts|exe|bat|cmd|ps1))?(?:$|[\s\"':])",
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


def _iter_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.append(str(k))
            out.extend(_iter_strings(v))
    elif isinstance(obj, list):
        for item in obj:
            out.extend(_iter_strings(item))
    elif isinstance(obj, str):
        out.append(obj)
    return out


def scan_repo_legacy_models(repo_root: Path) -> list[str]:
    """Scan tracked + non-ignored files under repo_root, skipping Python bytecode caches cleanly."""
    ls_proc = subprocess.run(
        [
            GIT_BIN,
            "-C",
            str(repo_root),
            "ls-files",
            "-co",
            "--exclude-standard",
            "core",
            "launchd",
            "plugins",
            "templates",
            "evals",
            "UPSTREAM_MAP.toml",
            "mise.toml",
            "pyproject.toml",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    errors: list[str] = []
    for rel in ls_proc.stdout.splitlines():
        path = repo_root / rel
        if (
            not path.is_file()
            or "__pycache__" in path.parts
            or path.suffix.lower() in {".pyc", ".pyo", ".png", ".svg", ".ico", ".woff2"}
        ):
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"Non-UTF-8 unexpected file in scan: {rel}")
            continue
        if LEGACY_MODEL_RE.search(text):
            errors.append(f"Legacy model found in {rel}")
        if sync_mac_manifest._RETIRING_MODEL_RE.search(text):
            errors.append(f"Retiring model matched in {rel}")
        if rel != "UPSTREAM_MAP.toml" and path.suffix in {".json", ".toml"}:
            parsed: Any = json.loads(text) if path.suffix == ".json" else tomllib.loads(text)
            for kp, s_val in sync_mac_manifest._iter_structured_strings(
                parsed, skip_tui_nux=(path.suffix == ".toml")
            ):
                if sync_mac_manifest._RETIRING_MODEL_RE.search(s_val):
                    errors.append(f"Decoded retiring model in {rel}:{kp}")
                if any(
                    k in {"hooks", "mcpServers", "mcp_servers"} for k in kp
                ) and LEGACY_WRAPPER_RE.search(s_val):
                    errors.append(f"Retired wrapper hook/MCP in {rel}:{kp}")
    return errors


_FORBIDDEN_FABLE_COMBINED_OR_HARD_TWO_RE = re.compile(
    r"fable\s*/\s*max"
    r"|claude-fable-5-2\s*/\s*claude-opus-5-5"
    r"|50%\s+(?:cap\s+)?(?:applies?\s+(?:to|across)|across|on|for)\s+(?:fable\s+and\s+opus|opus\s+and\s+fable)\s+together"
    r"|fable\s+and\s+opus\s+(?:combined|together)[^.\n]{0,60}<=\s*50%"
    r"|capping\s+claude\s*\([^)]*claude-opus-5-5[^)]*\)\s*at[^.\n]{0,30}50%"
    r"|(?<!not\san\sunconditional\s)max(?:imum)?\s+2\s+active\s+claude\s+accounts",
    re.IGNORECASE,
)


def validate_fable_only_cap_wording(texts_by_name: dict[str, str]) -> list[str]:
    """Verify Fable-alone <=50% cap and operational-default active-account doc wording."""
    errors: list[str] = []
    for rel, text in texts_by_name.items():
        if _FORBIDDEN_FABLE_COMBINED_OR_HARD_TWO_RE.search(text):
            errors.append(
                f"Combined Opus+Fable cap or unconditional max-2 account wording in {rel}"
            )
        low = text.lower()
        if (
            rel in {"docs/adr/ADR-0004.md", "docs/adr/ADR-0008.md", "REVIEW.md", "UPSTREAM.md"}
            and "fable alone" not in low
            and "claude-fable-5-2` alone" not in low
            and "claude-fable-5-2 alone" not in low
        ):
            errors.append(f"Missing explicit Fable-only cap wording in {rel}")
        if rel in {"docs/adr/ADR-0004.md", "UPSTREAM.md"} and "operational default" not in low:
            errors.append(f"Missing operational default active-account wording in {rel}")
    return errors


def test_zero_legacy_models_and_retired_wrappers_across_repo() -> None:
    errors = scan_repo_legacy_models(REPO_ROOT)
    assert not errors, "; ".join(errors)

    upstream = _load_upstream_cfg()
    banned = {str(p).lower() for p in upstream["rules"]["banned_packages"]}
    assert "bmad-method" in banned
    assert "legacy-omx-omc-stop-hooks" in set(upstream["layers"]["M2"]["rejected_overlaps"])
    # Validate UPSTREAM_MAP active pins, pinned skills, and layer winners have 0 wrapper aliases.
    for section in ("pins", "pinned_skills"):
        for s_val in _iter_strings(upstream.get(section, {})):
            assert not LEGACY_WRAPPER_RE.search(s_val), f"Wrapper leak in UPSTREAM_MAP.{section}"
    for layer_name, layer_cfg in upstream.get("layers", {}).items():
        if isinstance(layer_cfg, dict):
            for s_val in _iter_strings(layer_cfg.get("winners", [])):
                assert not LEGACY_WRAPPER_RE.search(s_val), (
                    f"Wrapper leak in UPSTREAM_MAP.layers.{layer_name}.winners"
                )

    manifest = json.loads(
        (REPO_ROOT / sync_mac_manifest.MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    tracked_paths = {item["path"] for item in manifest["tracked_inputs"]}
    for required_core in (
        "core/CHARTER.md",
        "core/fnox.toml.template",
        "core/mcp_config.global.json.template",
        "core/mise.config.toml",
        "core/runtime-configs/antigravity-cli-settings.json",
        "core/runtime-configs/claude-settings.json",
        "core/runtime-configs/codex-config.toml.template",
        "core/runtime-configs/local-models.example.toml",
        "core/runtime-configs/opencode.json.template",
    ):
        assert required_core in tracked_paths, f"{required_core} unsealed in convergence manifest"


def test_tracked_file_scan_ignores_bytecode_and_catches_retired_alias_in_temp_repo(
    tmp_path: Path,
) -> None:
    tmp_repo = tmp_path / "repo"
    (tmp_repo / "core").mkdir(parents=True)
    (tmp_repo / "launchd").mkdir()
    (tmp_repo / "plugins").mkdir()
    (tmp_repo / "templates").mkdir()
    (tmp_repo / "evals").mkdir()
    (tmp_repo / "evals" / "clean_eval.py").write_text("MODEL = 'claude-opus-5-5'\n", "utf-8")
    (tmp_repo / "UPSTREAM_MAP.toml").write_text("[rules]\nmac_broker_ports = 0\n", "utf-8")
    (tmp_repo / "mise.toml").write_text("[tools]\n", "utf-8")
    (tmp_repo / "pyproject.toml").write_text("[project]\nname = 'tmp'\n", "utf-8")

    subprocess.run([GIT_BIN, "init", "-q", str(tmp_repo)], check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(tmp_repo), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "config", "user.name", "Test"], check=True)
    subprocess.run(
        [
            GIT_BIN,
            "-C",
            str(tmp_repo),
            "add",
            "evals/clean_eval.py",
            "UPSTREAM_MAP.toml",
            "mise.toml",
            "pyproject.toml",
        ],
        check=True,
    )
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "commit", "-q", "-m", "init"], check=True)

    # Positive control: compiled .pyc inside evals/__pycache__ must not fail or crash the scan.
    subprocess.run([sys.executable, "-m", "compileall", "-q", str(tmp_repo / "evals")], check=True)
    assert list((tmp_repo / "evals" / "__pycache__").glob("*.pyc"))
    assert scan_repo_legacy_models(tmp_repo) == []

    # Negative control: tracked text file containing a retired alias must be caught cleanly.
    (tmp_repo / "evals" / "retired_alias.py").write_text("MODEL = 'gemini-2.5-pro'\n", "utf-8")
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "add", "evals/retired_alias.py"], check=True)
    neg_errors = scan_repo_legacy_models(tmp_repo)
    assert any("evals/retired_alias.py" in err for err in neg_errors), neg_errors


def test_fable_only_cap_and_operational_account_wording_controls() -> None:
    doc_paths = [
        "docs/adr/ADR-0004.md",
        "docs/adr/ADR-0008.md",
        "REVIEW.md",
        "UPSTREAM.md",
        "README.md",
    ]
    texts = {rel: (REPO_ROOT / rel).read_text(encoding="utf-8") for rel in doc_paths}
    # Positive control: live docs conform strictly to Fable-only cap & 2-account default.
    assert validate_fable_only_cap_wording(texts) == []

    # Negative control 1: mutating ADR-0004 so 50% applies to Fable and Opus together MUST fail.
    mutated_combined = dict(texts)
    mutated_combined["docs/adr/ADR-0004.md"] += (
        "\nNote: 50% cap applies to Fable and Opus together.\n"
    )
    err_combined = validate_fable_only_cap_wording(mutated_combined)
    assert any("docs/adr/ADR-0004.md" in err for err in err_combined), err_combined

    # Negative control 2: mutating ADR-0004 to an unconditional max-2 account hard cap MUST fail.
    mutated_max2 = dict(texts)
    mutated_max2["docs/adr/ADR-0004.md"] += "\nPolicy: max 2 active Claude accounts allowed.\n"
    err_max2 = validate_fable_only_cap_wording(mutated_max2)
    assert any("docs/adr/ADR-0004.md" in err for err in err_max2), err_max2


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
        "gpt-6.20",
        "gemini-2.50",
    ],
)
def test_retiring_model_matcher_preserves_frontier_and_safe_tokens(allowed_model: str) -> None:
    assert not sync_mac_manifest._RETIRING_MODEL_RE.search(allowed_model), (
        f"_RETIRING_MODEL_RE false-positived on allowed token: {allowed_model!r}"
    )


def test_sync_mac_manifest_hygiene_catches_json_unicode_escapes_and_hook_wrappers(
    tmp_path: Path,
) -> None:
    # Copy minimal clean hygiene tree to tmp_path.
    for rel in ("UPSTREAM_MAP.toml", "mise.toml", "pyproject.toml"):
        dst = tmp_path / rel
        dst.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    for subdir in ("core", "launchd", "plugins", "templates", "evals"):
        shutil.copytree(REPO_ROOT / subdir, tmp_path / subdir)

    assert sync_mac_manifest._scan_hygiene(tmp_path)["retiring_model_hits"] == 0

    claude_tpl = tmp_path / "core" / "runtime-configs" / "claude-settings.json"
    saved = claude_tpl.read_text(encoding="utf-8")

    # 1. JSON unicode escape bypass (\u0034 == '4') MUST still be caught.
    claude_tpl.write_text('{"model": "claude-opus-\\u0034-5"}\n', encoding="utf-8")
    escaped_res = sync_mac_manifest._scan_hygiene(tmp_path)
    assert escaped_res["retiring_model_hits"] >= 1
    assert "core/runtime-configs/claude-settings.json" in escaped_res["retiring_model_files"]

    # 2. Bare retired wrapper alias in Stop hooks MUST be caught.
    claude_tpl.write_text(
        json.dumps(
            {
                "model": "claude-opus-5-5",
                "hooks": {"Stop": [{"command": "omx --flush"}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    hook_res = sync_mac_manifest._scan_hygiene(tmp_path)
    assert hook_res["retiring_model_hits"] >= 1
    assert "core/runtime-configs/claude-settings.json" in hook_res["retiring_model_files"]
    claude_tpl.write_text(saved, encoding="utf-8")


def test_doctor_handles_tui_nux_and_fails_closed_on_escaped_models_and_hooks(
    tmp_path: Path,
) -> None:
    fake_home, mock_bin = _make_clean_doctor_home(tmp_path)
    doctor_script = SCRIPTS_DIR / "doctor-mac-foundation.sh"
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"}

    # Codex [tui.model_availability_nux] historical key "gpt-6.2-sol" = 4 MUST NOT false-positive.
    codex_cfg = fake_home / ".codex" / "config.toml"
    clean_toml = (
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\n"
        "fast_mode = false\n"
        "[tui.model_availability_nux]\n"
        '"gpt-6.2-sol" = 4\n'
    )
    codex_cfg.write_text(clean_toml, encoding="utf-8")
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

    # Active profile legacy model MUST still fail closed.
    codex_cfg.write_text(
        clean_toml + '\n[profiles.legacy]\nmodel = "gpt-6.2-sol"\n',
        encoding="utf-8",
    )
    bad_toml = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_toml.returncode != 0
    assert any(
        "Sunset 2026-11-30 model slug detected" in m
        for m in json.loads(bad_toml.stdout)["failures"]
    )
    codex_cfg.write_text(clean_toml, encoding="utf-8")

    # Plaintext and JSON unicode-escaped legacy models MUST fail closed.
    agy_cfg = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)
    for bad_payload in (
        json.dumps({"model": "gemini-2.5-pro"}),
        json.dumps({"model": "gpt-6.2-astra"}),
        json.dumps({"model": "claude-4.6"}),
        json.dumps({"model": "opus-4.5"}),
        '{"model": "claude-opus-\\u0034-5"}',
    ):
        agy_cfg.write_text(bad_payload + "\n", encoding="utf-8")
        bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad.returncode != 0, f"doctor must reject legacy payload {bad_payload!r}"
        bad_doc = json.loads(bad.stdout)
        assert any("Sunset 2026-11-30 model slug detected" in msg for msg in bad_doc["failures"]), (
            bad_doc
        )
    agy_cfg.unlink()

    # Bare retired wrapper executable (omc/omx/openclaw) in active Stop hooks MUST fail closed.
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-opus-5-5",
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "omx --stop"}]}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    bad_hook = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_hook.returncode != 0
    assert any("Retired wrapper hook" in msg for msg in json.loads(bad_hook.stdout)["failures"])
    claude_cfg.write_text(
        json.dumps({"fastMode": False, "model": "claude-opus-5-5"}) + "\n", encoding="utf-8"
    )

    hooks_json = fake_home / ".gemini" / "config" / "hooks.json"
    hooks_json.write_text(
        json.dumps({"Stop": [{"command": "openclaw hook-run"}]}), encoding="utf-8"
    )
    bad_g_hook = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_g_hook.returncode != 0
    assert any("Retired wrapper hook" in msg for msg in json.loads(bad_g_hook.stdout)["failures"])

    # Verify convergence loop SUNSET_MODEL_REGEX parity via grep -E.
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
    assert contract["as_of"] == "2026-12-16"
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
    assert gov["claude_2_1_348"]["fable_weekly_cap_scope"] == "fable_only"
    assert gov["claude_2_1_348"]["fable_weekly_cap_pct"] == 50
    assert gov["claude_2_1_348"]["active_accounts_operational_default"] == 2
    assert gov["claude_2_1_348"]["active_accounts_source"] == "AGY 91a41447 #73"
    agy_gem = gov["agy_1_5_30_and_gemini_cli_0_72_0"]
    assert agy_gem["agy_version"] == "1.5.30"
    assert agy_gem["agy_swarm_coordination"] == "/swarm"
    assert agy_gem["gemini_cli_version"] == "0.72.0"
    assert agy_gem["models"] == [
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "gemini-embedding-2",
    ]
    assert gov["banked_api_governance"]["interactive_oauth_admitted"] is False
    assert gov["banked_api_governance"]["mac_banked_api_credential_kind"] == "api-key"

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


def test_fable_50_pct_cap_enforced_in_prod_convergence_loop_and_layer_gate(
    tmp_path: Path,
) -> None:
    claude_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "claude-settings.json").read_text(
            encoding="utf-8"
        )
    )
    assert claude_cfg["model"] == "claude-opus-5-5"
    assert claude_cfg["fastMode"] is False
    assert claude_cfg["effortLevel"] == "xhigh"
    assert claude_cfg["fallbackModel"] == ["sonnet"]
    assert claude_cfg["modelSettings"]["claude-opus-5-5"]["effortLevel"] == "xhigh"
    assert "claude-fable-5-2" in claude_cfg["modelSettings"]

    upstream = _load_upstream_cfg()
    assert upstream["verified_date"] == "2026-12-16"
    rules = upstream["rules"]
    assert rules["claude_default_model"] == "claude-opus-5-5"
    assert rules["claude_fable_model"] == "claude-fable-5-2"
    assert rules["claude_fable_weekly_cap_scope"] == "fable_only"
    assert rules["claude_fable_weekly_cap_pct"] == 50
    assert rules["claude_active_accounts_operational_default"] == 2
    assert rules["orca_managed_account_pools"] == EXPECTED_ORCA_POOLS

    fnox_tpl = tomllib.loads((REPO_ROOT / "core" / "fnox.toml.template").read_text("utf-8"))
    assert fnox_tpl["default_provider"] == "age"
    assert fnox_tpl["providers"]["age"]["type"] == "age"
    for entry in fnox_tpl.get("secrets", {}).values():
        assert entry["provider"] == "age"
        assert "value" not in entry

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    capture = tmp_path / "claude_args.jsonl"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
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
    p = fake_bin / "lsof"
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

    def run_loop(extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                BASH_BIN,
                str(loop_script),
                "--once",
                "--role",
                "author",
                "--agent",
                "claude",
                "--prompt",
                "Check Fable guardrail",
                "--target-repo",
                str(target_repo),
            ],
            env={**base_env, **(extra_env or {})},
            capture_output=True,
            text=True,
            check=False,
        )

    # 1. Default routine launch uses claude-opus-5-5 cleanly (0% Fable burn).
    res_def = run_loop()
    assert res_def.returncode == 0, res_def.stdout + res_def.stderr

    # 2. High Opus weekly usage on default claude-opus-5-5 SUCCEEDS (cap is Fable-only).
    res_opus_high_pct = run_loop({"MAC_CONVERGENCE_CLAUDE_WEEKLY_PCT": "85"})
    assert res_opus_high_pct.returncode == 0, res_opus_high_pct.stdout + res_opus_high_pct.stderr

    # 3. Unverified claude-fable-5-2 override (without admission/weekly_pct) fails closed (78).
    res_unverified = run_loop({"MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2"})
    assert res_unverified.returncode == 78, res_unverified.stdout + res_unverified.stderr

    # 4. Fable weekly cap > 50% fails closed (78).
    res_over_pct = run_loop(
        {
            "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
            "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": "51",
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "2",
        }
    )
    assert res_over_pct.returncode == 78

    # 5. Accounts > 2 operational default fail closed unless expanded (<=8 Orca pool).
    res_over_default_accts = run_loop({"MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "3"})
    assert res_over_default_accts.returncode == 78
    res_expanded_accts = run_loop(
        {
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "3",
            "MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS": "1",
        }
    )
    assert res_expanded_accts.returncode == 0, res_expanded_accts.stdout + res_expanded_accts.stderr
    res_over_pool = run_loop(
        {
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "9",
            "MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS": "1",
        }
    )
    assert res_over_pool.returncode == 78

    # 6. Verified claude-fable-5-2 within <= 50% and 2-account operational default succeeds.
    res_ok_fable = run_loop(
        {
            "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
            "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": "40",
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "2",
        }
    )
    assert res_ok_fable.returncode == 0, res_ok_fable.stdout + res_ok_fable.stderr

    calls = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 4
    assert calls[0][calls[0].index("--model") + 1] == "claude-opus-5-5"
    assert calls[1][calls[1].index("--model") + 1] == "claude-opus-5-5"
    assert calls[2][calls[2].index("--model") + 1] == "claude-opus-5-5"
    assert calls[3][calls[3].index("--model") + 1] == "claude-fable-5-2"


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
    ok_probe = subprocess.run(
        [BASH_BIN, str(probe), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_probe.returncode == 0, ok_probe.stdout + ok_probe.stderr
    probe_doc = json.loads(ok_probe.stdout)
    assert probe_doc["probes"]["omniroute_direct"]["base_url"] == "http://127.0.0.1:20128/v1"

    # Real URL validation negative controls using valid --dry-run flag (not invalid CLI flags).
    bad_omni = subprocess.run(
        [BASH_BIN, str(probe), "--dry-run"],
        env={**os.environ, "LOCAL_OMNIROUTE_URL": "http://192.0.2.10:20128"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_omni.returncode != 0
    assert "loopback" in bad_omni.stderr.lower()
    assert "unknown option" not in bad_omni.stderr.lower()

    bad_port = subprocess.run(
        [BASH_BIN, str(probe), "--dry-run"],
        env={**os.environ, "LOCAL_BIFROST_URL": "http://127.0.0.1:20128"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_port.returncode != 0
    assert "forbidden" in bad_port.stderr.lower() or "port" in bad_port.stderr.lower()
    assert "unknown option" not in bad_port.stderr.lower()

    adr_files = sorted((REPO_ROOT / "docs" / "adr").glob("ADR-*.md"))
    assert [p.name for p in adr_files] == [f"ADR-{i:04d}.md" for i in range(1, 9)]
    assert not (REPO_ROOT / "docs" / "adr" / "ADR-0009.md").exists()

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    charter_text = (REPO_ROOT / "core" / "CHARTER.md").read_text(encoding="utf-8")
    assert len(agents_text.splitlines()) <= 45 and len(agents_text) <= 1600
    assert len(charter_text.splitlines()) <= 30 and len(charter_text) <= 1200
