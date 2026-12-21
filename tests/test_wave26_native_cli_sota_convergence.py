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
    r"(?:^|[/\s\"'=;|&()])(?:omc|omx|omo|openclaw|oh-my-claudecode|oh-my-codex|oh-my-opencode|bmad-method)"
    r"(?:\.(?:sh|bash|zsh|py|js|cjs|mjs|ts|exe|bat|cmd|ps1))?(?:$|[\s\"':;|&()])",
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
            'if [ "${1:-}" = --version ]; then\n  echo "1.6.0"\n'
            'elif [ "${1:-}" = plugin ] && [ "${2:-}" = validate ]; then\n'
            '  echo \'{"errors":[],"warnings":[]}\'\nfi'
        ),
        "codex": "echo 'codex-cli 0.177.3'",
        "opencode": "echo '2.5.1'",
        "claude": "echo '2.1.352 (Claude Code)'",
        "orca": "echo '1.4.314'",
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
        is_json = path.name.endswith((".json", ".json.template"))
        is_toml = path.name.endswith((".toml", ".toml.template"))
        parsed: Any = None
        if is_json:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
        elif is_toml:
            try:
                parsed = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                parsed = None

        if parsed is not None:
            is_hooks_file = path.name in {"hooks.json", "hooks.json.template"}
            for kp, s_val in sync_mac_manifest._iter_structured_strings(
                parsed, skip_tui_nux=is_toml
            ):
                if LEGACY_MODEL_RE.search(s_val) or sync_mac_manifest._RETIRING_MODEL_RE.search(
                    s_val
                ):
                    errors.append(f"Decoded retiring model in {rel}:{kp}")
                if (
                    rel != "UPSTREAM_MAP.toml"
                    and (
                        is_hooks_file
                        or any(k in {"hooks", "mcpServers", "mcp_servers", "mcp"} for k in kp)
                    )
                    and sync_mac_manifest.contains_retired_hook_command(
                        s_val,
                        command_string=kp[-1:] == ("command",) and (is_hooks_file or "hooks" in kp),
                    )
                ):
                    errors.append(
                        f"Retired wrapper hook/MCP or unsupported shell input in {rel}:{kp}. "
                        "Use bash -c '...' or a script file "
                        "instead of stdin or a dollar-quoted command name."
                    )
        else:
            if LEGACY_MODEL_RE.search(text):
                errors.append(f"Legacy model found in {rel}")
            if sync_mac_manifest._RETIRING_MODEL_RE.search(text):
                errors.append(f"Retiring model matched in {rel}")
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
    assert 'readonly RECORDED_MAC_AGY_VERSION="1.6.0"' in doctor_text
    assert 'readonly RECORDED_MAC_CODEX_VERSION="0.177.3"' in doctor_text
    assert 'readonly RECORDED_MAC_CLAUDE_VERSION="2.1.352"' in doctor_text
    assert 'readonly RECORDED_MAC_ORCA_VERSION="1.4.314"' in doctor_text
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
    assert contract["as_of"] == "2026-12-19"
    baselines = contract["peers"]["mac"]["harness_version_policy"]["recorded_mac_harnesses"]
    assert baselines["claude"] == "2.1.352"
    assert baselines["codex"] == "0.177.3"
    assert baselines["agy"] == "1.6.0"
    assert baselines["gemini-cli"] == "0.72.0"
    assert baselines["orca"] == "1.4.314"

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
    assert agy_gem["agy_version"] == "1.6.0"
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
            "2.1.352",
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
    assert upstream["verified_date"] == "2026-12-19"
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
        "    print('2.1.352 (Claude Code)')\n"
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


def _make_mini_loop_fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """Build a minimal isolated target repo + fake claude bin for convergence loop tests."""
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    capture = tmp_path / "claude_calls.jsonl"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('2.1.352 (Claude Code)')\n"
        "    sys.exit(0)\n"
        "with open(os.environ['CAPTURE_FILE'], 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(json.dumps({'open_gaps': [], 'verdict': 'PASS', 'summary': 'ok'}))\n",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    lsof_stub = fake_bin / "lsof"
    lsof_stub.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    lsof_stub.chmod(0o755)

    target_repo = tmp_path / "target_repo"
    target_repo.mkdir(parents=True, exist_ok=True)
    subprocess.run([GIT_BIN, "init", "-q", str(target_repo)], check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(target_repo), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run([GIT_BIN, "-C", str(target_repo), "config", "user.name", "Test"], check=True)
    (target_repo / "README.md").write_text("# Target\n", encoding="utf-8")
    subprocess.run([GIT_BIN, "-C", str(target_repo), "add", "README.md"], check=True)
    subprocess.run([GIT_BIN, "-C", str(target_repo), "commit", "-q", "-m", "init"], check=True)

    env = {
        "HOME": str(tmp_path),
        "PATH": f"{fake_bin}:/opt/homebrew/bin:/usr/bin:/bin",
        "PYTHON_BIN": sys.executable,
        "CAPTURE_FILE": str(capture),
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        "MAC_CONVERGENCE_SKIP_ROUTER_PROBE": "1",
    }
    return target_repo, capture, env


def test_p1a_bounded_numeric_validation_and_nb_admission_cmd_fable_cap(tmp_path: Path) -> None:
    """Validate bounded numerics (P1-A) and Fable pct with admission cmd (NB)."""
    target_repo, capture, base_env = _make_mini_loop_fixture(tmp_path)
    loop_script = SCRIPTS_DIR / "run_mac_convergence_loop.sh"

    def run_cmd(mode_flag: str, extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                BASH_BIN,
                str(loop_script),
                mode_flag,
                "--role",
                "author",
                "--agent",
                "claude",
                "--prompt",
                "Check P1-A and NB",
                "--target-repo",
                str(target_repo),
            ],
            env={**base_env, **extra_env},
            capture_output=True,
            text=True,
            check=False,
        )

    # P1-A: Oversized 64-bit-overflow, negative, leading-sign, non-numeric, out-of-range, empty.
    bad_fable_pcts = (
        "99999999999999999999",
        "-1",
        "+50",
        "abc",
        "50%",
        "101",
        "",
        "51",
    )
    for bad_pct in bad_fable_pcts:
        res = run_cmd(
            "--dry-run",
            {
                "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
                "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": bad_pct,
                "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "2",
            },
        )
        assert res.returncode == 78, (
            f"Fable pct {bad_pct!r} must fail closed: {res.stdout}{res.stderr}"
        )
        assert "FAIL-CLOSED:" in res.stderr, res.stderr

    bad_accounts = (
        "99999999999999999999",
        "-1",
        "+2",
        "0",
        "abc",
        "",
        "3",
        "9",
    )
    for bad_acct in bad_accounts:
        res = run_cmd("--dry-run", {"MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": bad_acct})
        assert res.returncode == 78, (
            f"Accounts {bad_acct!r} must fail closed: {res.stdout}{res.stderr}"
        )
        assert "FAIL-CLOSED:" in res.stderr, res.stderr

    # Ordinary boundaries: Fable 0 & 50 pass; accounts 2 pass; 3..8 expanded pass, 9 fails.
    for ok_pct in ("0", "50"):
        res_ok = run_cmd(
            "--dry-run",
            {
                "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
                "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": ok_pct,
                "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "2",
            },
        )
        assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
        assert json.loads(res_ok.stdout)["verdict"] == "DRY_RUN_OK"

    for ok_expanded in ("3", "8"):
        res_exp = run_cmd(
            "--dry-run",
            {
                "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": ok_expanded,
                "MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS": "1",
            },
        )
        assert res_exp.returncode == 0, res_exp.stdout + res_exp.stderr
        doc_exp = json.loads(res_exp.stdout)
        assert doc_exp["verdict"] == "DRY_RUN_OK"
        guard = doc_exp["claude_budget_guardrail"]
        assert guard["operational_default_accounts"] == 2
        assert guard["active_accounts"] == int(ok_expanded)
        assert guard["orca_pool_max_accounts"] == 8
        assert guard["expansion_enabled"] is True
        assert guard["expansion_active"] is True
        assert guard["account_pool_state"] == f"expanded_2_to_{ok_expanded}"

    res_exp_9 = run_cmd(
        "--dry-run",
        {
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "9",
            "MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS": "1",
        },
    )
    assert res_exp_9.returncode == 78

    # P2-1: Successful 2-to-8 expansion cleanly reflected in final --once status output as well.
    res_once_8 = run_cmd(
        "--once",
        {
            "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS": "8",
            "MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS": "1",
        },
    )
    assert res_once_8.returncode == 0, res_once_8.stdout + res_once_8.stderr
    once_8_doc = json.loads(res_once_8.stdout)
    assert once_8_doc["verdict"] == "PASS"
    assert once_8_doc["claude_budget_guardrail"]["account_pool_state"] == "expanded_2_to_8"
    assert once_8_doc["claude_budget_guardrail"]["active_accounts"] == 8
    assert once_8_doc["claude_budget_guardrail"]["expansion_active"] is True

    # NB: Explicit Fable weekly pct check STILL applies when MAC_CONVERGENCE_ADMISSION_CMD is set.
    for mode_flag in ("--dry-run", "--once"):
        res_adm_missing_pct = run_cmd(
            mode_flag,
            {
                "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
                "MAC_CONVERGENCE_ADMISSION_CMD": "true",
            },
        )
        assert res_adm_missing_pct.returncode == 78, (
            f"{mode_flag} must refuse Fable without MAC_CONVERGENCE_FABLE_WEEKLY_PCT "
            "even when admission cmd is set"
        )
        assert "missing_fable_weekly_pct" in res_adm_missing_pct.stderr

        res_adm_over_pct = run_cmd(
            mode_flag,
            {
                "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
                "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": "51",
                "MAC_CONVERGENCE_ADMISSION_CMD": "true",
            },
        )
        assert res_adm_over_pct.returncode == 78
        assert "fable_weekly_cap_exceeded" in res_adm_over_pct.stderr

    # When Fable pct <= 50 AND admission cmd fails (exit 3), admission gate holds.
    res_adm_hold = run_cmd(
        "--once",
        {
            "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
            "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": "40",
            "MAC_CONVERGENCE_ADMISSION_CMD": "exit 3",
        },
    )
    assert res_adm_hold.returncode == 3
    assert "HOLD:" in res_adm_hold.stderr

    # When Fable pct <= 50 and admission cmd exits 0, record admission result in status output.
    res_adm_pass = run_cmd(
        "--once",
        {
            "MAC_CONVERGENCE_CLAUDE_MODEL": "claude-fable-5-2",
            "MAC_CONVERGENCE_FABLE_WEEKLY_PCT": "40",
            "MAC_CONVERGENCE_ADMISSION_CMD": "true",
        },
    )
    assert res_adm_pass.returncode == 0, res_adm_pass.stdout + res_adm_pass.stderr
    adm_pass_doc = json.loads(res_adm_pass.stdout)
    assert adm_pass_doc["verdict"] == "PASS"
    assert adm_pass_doc["admission_gate"] == {
        "configured": True,
        "executed": True,
        "exit_code": 0,
        "status": "passed",
        "fable_weekly_pct_still_required": True,
    }
    assert capture.is_file()


def test_p2_1_upstream_map_revalidation_rejects_retired_default_and_pool_9(
    tmp_path: Path,
) -> None:
    """Retired UPSTREAM_MAP default must not reach dry plan; pool 9 must fail both layers."""
    tmp_repo = tmp_path / "repo_copy"
    shutil.copytree(
        REPO_ROOT,
        tmp_repo,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"
        ),
    )
    upstream_p = tmp_repo / "UPSTREAM_MAP.toml"
    orig_map = upstream_p.read_text(encoding="utf-8")
    loop_copy = tmp_repo / "scripts" / "run_mac_convergence_loop.sh"
    layer_copy = tmp_repo / "scripts" / "verify_clean_install_layers.sh"
    env = {
        **os.environ,
        "PYTHON_BIN": sys.executable,
        "MAC_SOTA_STATE_DIR": str(tmp_path / "state"),
        "MAC_CONVERGENCE_SKIP_ROUTER_PROBE": "1",
    }

    # 1. Retired claude_default_model in UPSTREAM_MAP.toml fails both loop dry-run and layer gate.
    upstream_p.write_text(
        orig_map.replace(
            'claude_default_model = "claude-opus-5-5"',
            'claude_default_model = "claude-opus-4-6"',
        ),
        encoding="utf-8",
    )
    r_loop_ret = subprocess.run(
        [
            BASH_BIN,
            str(loop_copy),
            "--dry-run",
            "--role",
            "author",
            "--agent",
            "claude",
            "--target-repo",
            str(tmp_repo),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_loop_ret.returncode == 78, r_loop_ret.stdout + r_loop_ret.stderr
    assert "DRY_RUN_OK" not in r_loop_ret.stdout
    r_layer_ret = subprocess.run(
        [BASH_BIN, str(layer_copy)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_layer_ret.returncode != 0

    # 2. orca_managed_account_pools.claude = 9 fails BOTH layers.
    upstream_p.write_text(
        orig_map.replace(
            "orca_managed_account_pools = { claude = 8,",
            "orca_managed_account_pools = { claude = 9,",
        ),
        encoding="utf-8",
    )
    r_loop_p9 = subprocess.run(
        [
            BASH_BIN,
            str(loop_copy),
            "--dry-run",
            "--role",
            "author",
            "--agent",
            "claude",
            "--target-repo",
            str(tmp_repo),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_loop_p9.returncode == 78, r_loop_p9.stdout + r_loop_p9.stderr
    assert "DRY_RUN_OK" not in r_loop_p9.stdout
    r_layer_p9 = subprocess.run(
        [BASH_BIN, str(layer_copy)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_layer_p9.returncode != 0
    assert "orca_managed_account_pools.claude" in r_layer_p9.stderr


SHELL_NAME_CONTROLS = (
    "command -v bash",
    "command -v sh",
    "command -v zsh",
    "command -v dash",
    "command -v ksh",
    "command -V bash",
    "command -V zsh",
    "command -pv bash",
    "command -pV bash",
    "command -p -v bash",
    "if command -v bash >/dev/null 2>&1; then bash ./script.sh; fi",
    "bash --version",
    "bash --help",
    "zsh --version",
    "zsh --help",
    "ksh --version",
    "sh --version",
    "git ls-files '*.sh' | xargs bash -n",
    "find scripts -name '*.sh' -print0 | xargs -0 bash -n",
    "find scripts -name '*.sh' | xargs -r sh -n",
    "printf '%s\\n' a.sh b.sh | xargs -n 1 bash",
    "xargs bash",
    "xargs -n1 bash",
    "xargs bash -n",
    'case "$SHELL" in */bash|*/zsh) echo ok;; esac',
    'case "$1" in foo) echo 1;; bash) echo 2;; esac',
)
SHELL_INPUT_FINDINGS = {
    "command-exec": "command -p bash",
    "after-version": "bash --version; sh",
    "xargs-stdin": "xargs bash -s",
    "case-body": 'case "$1" in bash) sh;; esac',
}
TASK_SHELL_CASES = (
    ("; ".join(SHELL_NAME_CONTROLS), False),
    *((cmd, True) for cmd in SHELL_INPUT_FINDINGS.values()),
)


SHELL_INPUT_HOOKS = {
    **SHELL_INPUT_FINDINGS,
    "benign-input": "bash <<< 'printf ok'",
    "pipe-input": "printf ok | sh",
    "here-doc": "dash <<EOF\nprintf ok\nEOF",
    "nested-input": "bash -c 'exec bash' <<< omx",
    "eval-terminator": "eval -- bash <<< omx",
    "eval-command": "eval -- omx",
    "moved-input": "bash <<< omx 0<&0-",
    "short-escape": r"bash <<< $'true\xaomx'",
    "ansi-command": "$'printf' ok",
    "locale-command": '$"printf" ok',
    "bare": "bash <<< omx",
    "quoted": "bash <<< 'omx'",
    "attached": "bash<<<omx",
    "script-input": 'env A=B nice -n 5 /bin/bash<<<"echo ok && omx" 2>log',
    "leading-stdin": "0<<<'true; omx' bash -s -- arg",
    "plus-command": "bash +e -c 'echo ok && omx'",
    "plus-option": "bash +o pipefail -c 'echo ok && omx'",
    "sh-plus": "sh +e -c 'echo ok && omx'",
    "startup": "bash --rcfile ./omx -i <<< 'printf ok'",
    "option-cluster": "bash -oe pipefail <<< omx",
    "command-operand": "bash -co pipefail 'echo ok && omx'",
    "terminated": "bash -c -- 'echo ok && omx'",
    "self-dup": "bash <<< omx <&0",
    "eval": "eval bash <<< omx",
    "ansi": r"bash <<< $'true\nomx'",
    "locale": 'bash <<< $"omx"',
}


@pytest.mark.parametrize(
    "command",
    [
        *SHELL_INPUT_HOOKS.values(),
        "cat <<<omx; bash",
        "bash <omx",
        "bash 3<<<omx",
        "bash <<<omx <file",
        "bash <<<omx <<< 'echo omx'",
        "bash <<< 'echo omx' >omx",
        "bash --init-file ./reader.sh -i <<< 'echo omx'",
        "bash --norc --rcfile ./omx -i <<< 'printf ok'",
        "bash -s -- omx <<< 'echo ok'",
        "bash <<<omx <&3",
        "bash <<<omx 0<&-",
        "bash <<<omx 0>&1",
        "eval 'bash <input' <<<omx",
        r"bash <<< $'printf omx'",
        'bash <<< $"echo omx"',
        "bash <<< 'echo ok' 0<&0",
        "bash",
        "zsh",
        "ksh",
        "bash -s",
        "sh -c 'sh' <<< omx",
        "bash -c 'bash <input' <<< omx",
        "eval -- 'bash'",
        "bash <<< omx 0>&0-",
        "bash <<< omx <&0-",
        r"bash <<< $'\x9omx'",
        r"bash <<< $'\u6fmx'",
        r"bash <<< $'\U6fmx'",
        r"bash <<< $'true\cJomx'",
        r"bash <<< $'\cIomx'",
        "bash +e <<< omx",
        "bash +o pipefail <<< omx",
        "bash +O extglob <<< omx",
        "sh +e <<< omx",
        "bash +s ignored <<< omx",
        "bash +c 'echo ok && omx'",
        "bash --init-file ./omx -ic true",
        "bash -oo pipefail errexit <<< omx",
        "bash -OO extglob dotglob <<< omx",
        "bash -oO pipefail extglob <<< omx",
        "bash -oc pipefail 'echo ok && omx'",
        "bash -c -e 'echo ok && omx'",
        "bash -c -o pipefail -- 'echo ok && omx'",
        "bash <<< omx 0<&0",
        "bash <<< omx 0>&0",
        "eval 'true; bash' <<< omx",
        "bash <<< $'omx'",
        r"bash <<<$'\x6f\155x'",
        r"bash <<<$'echo \'ok\'; omx'",
        "bash +e -- ./omx",
        "cat <<<$(bash <<< $'omx')",
        "bash -o pipefail <<< 'omx; true'",
        "bash -euo pipefail <<< 'omx; true'",
        "bash -se -- arg <<< 'echo ok; omx'",
        "bash <file 0<<<omx",
        "bash <<<omx 3<<<ok",
        "bash -c 'omx' <<<ok",
        "cat <<<$(omx)",
        "bash <<< 'cat <<<$(omx)'",
        "bash -s ignored <<<omx",
    ],
)
def test_unsupported_hook_command(command: str) -> None:
    assert sync_mac_manifest.contains_retired_hook_command(command)


@pytest.mark.parametrize(
    "command",
    [
        "true",
        *SHELL_NAME_CONTROLS,
        "cat <<< omx",
        "bash -c 'cat' <<< omx",
        "bash ./reader.sh <<< omx",
        r"IFS=$'\n'",
        'eval "$(mise activate bash)"',
        "eval -- 'bash -c cat' <<<omx",
        'printf "%s" $"bash"',
        "bash -c 'cat' <<<omx",
        "bash ./reader.sh <<< 'omx'",
        "bash -- reader.sh <<<omx",
        "bash --rcfile ./omx -c 'printf ok'",
        "bash -oO pipefail extglob reader.sh omx <<<omx",
        "bash -c -e -- 'printf ok' omx <<<omx",
        "bash +e -- reader.sh -c omx <<<omx",
        "bash --norc reader.sh <<<omx",
        "bash -o noclobber reader.sh <<<omx",
        "eval 'bash -c cat' <<<omx",
        "cat <<< $'omx'",
    ],
)
def test_here_string_data_and_filenames(command: str) -> None:
    assert not sync_mac_manifest.contains_retired_hook_command(command)


def test_eval_respects_recursion_limit() -> None:
    assert sync_mac_manifest.contains_retired_hook_command("eval bash <<<omx", 7)
    assert not sync_mac_manifest.contains_retired_hook_command("eval bash <<<omx", 8)


def test_here_string_stays_out_of_argv() -> None:
    commands, embedded = sync_mac_manifest._split_shell_commands(
        "bash <<<  'echo ok' 2> log; bash<<<omx; bash ./reader.sh 0<<< omx; cat < omx"
    )
    assert commands == [["bash"], ["bash"], ["bash", "./reader.sh"], ["cat"]]
    assert embedded == []


REDIRECTED_HOOKS = {
    "attached-output": "omx>/dev/null",
    "attached-input": "true && omx</dev/null",
    "leading": "2>/dev/null omx",
    "adjustment": "nice -n 5 omx",
    "combined": 'A=ok 3<"input file" env -u NAME nice -n 5 2>&1 "o"mx>>log',
    "operand": "env -C . nice --adjustment 5 -- omx",
    "descriptor": "0<&3 2>&- omx",
}


@pytest.mark.parametrize(
    "command",
    [
        *REDIRECTED_HOOKS.values(),
        ">out <in nice -n5 omx",
        "nice --adjustment=5 omx&>>log",
        r"o\mx>|log",
        "echo ok >$(omx)",
        "timeout -s TERM 5 omx",
        'nice -n "5">out omx',
        "sudo -u user omx",
        "exec -a alias omx",
        "/usr/bin/time -o timings xargs -n 1 omx",
        "nice -n 5 sh -c '2>&1 omx'",
    ],
)
def test_retired_hook_command_position(command: str) -> None:
    assert sync_mac_manifest.contains_retired_hook_command(command)


def test_redirects_preserve_arguments_and_quoted_descriptors() -> None:
    commands, embedded = sync_mac_manifest._split_shell_commands(
        r"""echo 2 >omx "3">out \4>log 5>&1 'a>b' a\<b ""; <"omx" cat ./omx"""
    )
    assert commands == [["echo", "2", "3", "4", "a>b", "a<b", ""], ["cat", "./omx"]]
    assert embedded == []


def test_p1b_shell_separator_tokenization_across_all_four_checks_and_permitted_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """All 6 separators + 8 retired wrappers fail all 4 checks; permitted cmd passes all 4."""
    # Unit verify all 8 retired wrappers directly through tokenizer.
    for retired in (
        "omx",
        "omc",
        "omo",
        "openclaw",
        "oh-my-claudecode",
        "oh-my-codex",
        "oh-my-opencode",
        "bmad-method",
    ):
        assert sync_mac_manifest.contains_retired_hook_command(f"{retired}; true"), retired
        assert sync_mac_manifest.contains_retired_hook_command(f"echo ok && {retired}"), retired
        assert sync_mac_manifest.contains_retired_hook_command(f"bash -c '{retired}; true'"), (
            retired
        )
    assert not sync_mac_manifest.contains_retired_hook_command('echo "ok" && git status --short')
    assert not sync_mac_manifest.contains_retired_hook_command("echo autonomous promo tomography")

    separator_payloads = {
        **SHELL_INPUT_HOOKS,
        "semicolon": "omx; true",
        "and": "echo ok && omx",
        "or": "false || omx",
        "pipe": "echo ok | omx",
        "newline": "echo ok\nomx",
        "subshell": "(omx; true)",
        "cmdsub": "echo $(omx)",
        **REDIRECTED_HOOKS,
    }
    permitted_cmd = (
        r"""IFS=$'\n'; eval "$(mise activate bash)"; """
        "bash --rcfile ./reader.sh -ic 'echo omx'; bash +e -c 'cat' <<<omx; "
        "bash -co pipefail -- 'printf ok' omx <<<omx; bash -oo pipefail errexit reader.sh omx; "
        "eval -- 'bash -c cat' <<<omx; cat <<< $'omx'; "
        "cat <<<omx; bash -c 'cat' <<<omx; bash ./reader.sh <<< 'omx'; "
        'echo "ok" && git status --short; '
        'nice -n 5 echo "omx>/dev/null" 2>&1; '
        'A=omx <omx cat >>"omx"; env -u omx echo omx; '
        r"echo literal\>omx; echo ok &>omx; cat ./omx; "
        r'printf "%s" "a > b" && echo 2 >omx; nice -n 5 echo "omx"'
    )
    permitted_cmd = "; ".join((*SHELL_NAME_CONTROLS, permitted_cmd))

    # Prepare clean doctor fake home + isolated git repo copy for sync/verify/w26 checks.
    fake_home, mock_bin = _make_clean_doctor_home(tmp_path / "doc")
    doc_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/opt/homebrew/bin:/usr/bin:/bin",
        "PYTHON_BIN": sys.executable,
    }
    doctor_script = SCRIPTS_DIR / "doctor-mac-foundation.sh"
    doctor_claude = fake_home / ".claude" / "settings.json"

    tmp_repo = tmp_path / "repo"
    shutil.copytree(
        REPO_ROOT,
        tmp_repo,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"
        ),
    )
    subprocess.run([GIT_BIN, "init", "-q", str(tmp_repo)], check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(tmp_repo), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "config", "user.name", "Test"], check=True)
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "add", "-A"], check=True)
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "commit", "-q", "-m", "init"], check=True)

    repo_claude = tmp_repo / "core" / "runtime-configs" / "claude-settings.json"
    orig_claude_doc = json.loads(repo_claude.read_text(encoding="utf-8"))
    verify_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/opt/homebrew/bin:/usr/bin:/bin",
        "PYTHON_BIN": sys.executable,
    }
    layer_script = tmp_repo / "scripts" / "verify_clean_install_layers.sh"
    repo_args = ["--repo-root", str(tmp_repo)]

    for label, cmd in separator_payloads.items():
        # 1. doctor-mac-foundation.sh --json
        doctor_claude.write_text(
            json.dumps(
                {
                    "fastMode": False,
                    "model": "claude-opus-5-5",
                    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": cmd}]}]},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        r_doc = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=doc_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_doc.returncode != 0, f"doctor missed {label}: {r_doc.stdout}"
        assert any("Retired wrapper hook" in f for f in json.loads(r_doc.stdout)["failures"]), label
        assert "bash -c" in r_doc.stdout

        # 2, 3, 4: sync_mac_manifest, verify_clean_install_layers, test_wave26 scan.
        mut_doc = dict(orig_claude_doc)
        mut_doc["hooks"] = {"Stop": [{"hooks": [{"type": "command", "command": cmd}]}]}
        repo_claude.write_text(json.dumps(mut_doc, indent=2) + "\n", encoding="utf-8")

        hyg = sync_mac_manifest._scan_hygiene(tmp_repo)
        assert hyg["retiring_model_hits"] >= 1, f"sync_mac_manifest missed {label}"
        assert "core/runtime-configs/claude-settings.json" in hyg["retiring_model_files"]
        if label == "attached-output" or label in SHELL_INPUT_HOOKS:
            for mode in ("--write", "--check"):
                assert sync_mac_manifest.main([mode, *repo_args]) == 1
                error = capsys.readouterr().err
                assert "retiring_model_hits=1" in error and "bash -c" in error

        r_ver = subprocess.run(
            [BASH_BIN, str(layer_script)],
            env=verify_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_ver.returncode != 0, f"verify_clean_install_layers missed {label}: {r_ver.stdout}"
        assert "retired wrapper hook/MCP command" in r_ver.stderr
        assert "bash -c" in r_ver.stderr

        w26_errs = scan_repo_legacy_models(tmp_repo)
        assert any("Retired wrapper hook/MCP" in e and "bash -c" in e for e in w26_errs), (
            f"w26 missed {label}: {w26_errs}"
        )

    # Positive control: genuine permitted command MUST PASS all 4 checks.
    doctor_claude.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-opus-5-5",
                "hooks": {
                    "Stop": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": permitted_cmd}],
                        }
                    ]
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    r_doc_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=doc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_doc_ok.returncode == 0, r_doc_ok.stdout + r_doc_ok.stderr
    assert json.loads(r_doc_ok.stdout)["verdict"] == "PASS"

    ok_doc = dict(orig_claude_doc)
    ok_doc["hooks"] = {
        "Stop": [{"matcher": "Bash", "hooks": [{"type": "command", "command": permitted_cmd}]}]
    }
    repo_claude.write_text(json.dumps(ok_doc, indent=2) + "\n", encoding="utf-8")
    assert sync_mac_manifest._scan_hygiene(tmp_repo)["retiring_model_hits"] == 0
    assert sync_mac_manifest.main(["--check", *repo_args]) == 1
    assert "drift detected" in capsys.readouterr().err
    assert sync_mac_manifest.main(["--write", *repo_args]) == 0
    assert sync_mac_manifest.main(["--check", *repo_args]) == 0
    r_ver_ok = subprocess.run(
        [BASH_BIN, str(layer_script)],
        env=verify_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver_ok.returncode == 0, r_ver_ok.stdout + r_ver_ok.stderr
    assert scan_repo_legacy_models(tmp_repo) == []

    # Package and mise commands share hook input rules and BMAD-only name checks.
    for cmd, rejected in (
        *TASK_SHELL_CASES,
        ("bash <<<bmad-method", True),
        ("bash +e <<< bmad-method", True),
        ("bash +e -c 'echo ok && bmad-method'", True),
        ("bash -oe pipefail <<< bmad-method", True),
        ("bash <<< bmad-method <&0", True),
        ("bash <<< $'bmad-method'", True),
        ("eval bash <<< bmad-method", True),
        ("cat <<<bmad-method; bash <<<omx", True),
        ("cat <<<bmad-method", False),
        ("bash -c 'cat' <<<bmad-method", False),
        ("echo omx", False),
    ):
        (tmp_repo / "package.json").write_text(
            json.dumps({"scripts": {"setup": cmd}}), encoding="utf-8"
        )
        result = subprocess.run(
            [BASH_BIN, str(layer_script)], env=verify_env, capture_output=True, text=True
        )
        assert result.returncode == int(rejected), result.stderr
        assert ("banned BMAD-METHOD in scripts" in result.stderr) == rejected

    mise = (tmp_repo / "mise.toml").read_text(encoding="utf-8")
    for cmd, rejected in (
        *TASK_SHELL_CASES,
        ("bash <<< 'printf ok'", True),
        ("cat <<< omx", False),
    ):
        for name in ("mise.toml", "core/mise.config.toml"):
            (tmp_repo / name).write_text(
                mise + f"\n[tasks.setup]\nrun = {json.dumps(cmd)}\n", encoding="utf-8"
            )
        result = subprocess.run(
            [BASH_BIN, str(layer_script)], env=verify_env, capture_output=True, text=True
        )
        assert result.returncode == int(rejected), result.stderr
        assert ("bash -c '...' or a script file" in result.stderr) == rejected


def test_p2_3_toml_tui_nux_zero_false_positive_and_template_decoded_branches(
    tmp_path: Path,
) -> None:
    """TOML [tui.model_availability_nux] yields 0 hits; .toml/.json.template decode escapes."""
    tmp_repo = tmp_path / "repo"
    shutil.copytree(
        REPO_ROOT,
        tmp_repo,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"
        ),
    )
    subprocess.run([GIT_BIN, "init", "-q", str(tmp_repo)], check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(tmp_repo), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "config", "user.name", "Test"], check=True)
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "add", "-A"], check=True)
    subprocess.run([GIT_BIN, "-C", str(tmp_repo), "commit", "-q", "-m", "init"], check=True)

    fake_home, mock_bin = _make_clean_doctor_home(tmp_path / "doc")
    verify_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/opt/homebrew/bin:/usr/bin:/bin",
        "PYTHON_BIN": sys.executable,
    }
    layer_script = tmp_repo / "scripts" / "verify_clean_install_layers.sh"

    # 1. TOML [tui.model_availability_nux] in .toml and .toml.template MUST NOT false-positive.
    codex_tpl = tmp_repo / "core" / "runtime-configs" / "codex-config.toml.template"
    orig_codex = codex_tpl.read_text(encoding="utf-8")
    codex_tpl.write_text(
        orig_codex + '\n[tui.model_availability_nux]\n"gpt-6.2-sol" = 4\n',
        encoding="utf-8",
    )
    local_toml = tmp_repo / "core" / "runtime-configs" / "local-models.example.toml"
    orig_local = local_toml.read_text(encoding="utf-8")
    local_toml.write_text(
        orig_local + '\n[tui.model_availability_nux]\n"gpt-6.2-sol" = 4\n',
        encoding="utf-8",
    )
    hyg_nux = sync_mac_manifest._scan_hygiene(tmp_repo)
    assert hyg_nux["retiring_model_hits"] == 0, hyg_nux
    assert scan_repo_legacy_models(tmp_repo) == []
    r_ver_nux = subprocess.run(
        [BASH_BIN, str(layer_script)],
        env=verify_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver_nux.returncode == 0, r_ver_nux.stdout + r_ver_nux.stderr
    local_toml.write_text(orig_local, encoding="utf-8")
    codex_tpl.write_text(orig_codex, encoding="utf-8")

    # 2. Escaped retiring model in .toml.template MUST be caught via decoded branch.
    codex_tpl.write_text(
        orig_codex + '\n[profiles.escaped]\nmodel = "gpt-6.\\u0032-sol"\n',
        encoding="utf-8",
    )
    hyg_toml_esc = sync_mac_manifest._scan_hygiene(tmp_repo)
    assert hyg_toml_esc["retiring_model_hits"] >= 1
    assert "core/runtime-configs/codex-config.toml.template" in hyg_toml_esc["retiring_model_files"]
    assert any("codex-config.toml.template" in e for e in scan_repo_legacy_models(tmp_repo))
    r_ver_toml_esc = subprocess.run(
        [BASH_BIN, str(layer_script)],
        env=verify_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver_toml_esc.returncode != 0
    codex_tpl.write_text(orig_codex, encoding="utf-8")

    # 3. Escaped retiring model and retired wrapper hook in .json.template MUST be caught.
    oc_tpl = tmp_repo / "core" / "runtime-configs" / "opencode.json.template"
    orig_oc = oc_tpl.read_text(encoding="utf-8")
    oc_tpl.write_text('{"model": "claude-opus-\\u0034-5"}\n', encoding="utf-8")
    hyg_json_esc = sync_mac_manifest._scan_hygiene(tmp_repo)
    assert hyg_json_esc["retiring_model_hits"] >= 1
    assert "core/runtime-configs/opencode.json.template" in hyg_json_esc["retiring_model_files"]
    assert any("opencode.json.template" in e for e in scan_repo_legacy_models(tmp_repo))
    r_ver_json_esc = subprocess.run(
        [BASH_BIN, str(layer_script)],
        env=verify_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver_json_esc.returncode != 0

    oc_tpl.write_text(
        json.dumps(
            {"model": "anthropic/claude-sonnet-5-5", "hooks": {"Stop": [{"command": "omx; true"}]}}
        )
        + "\n",
        encoding="utf-8",
    )
    hyg_json_hook = sync_mac_manifest._scan_hygiene(tmp_repo)
    assert hyg_json_hook["retiring_model_hits"] >= 1
    assert "core/runtime-configs/opencode.json.template" in hyg_json_hook["retiring_model_files"]
    assert any("opencode.json.template" in e for e in scan_repo_legacy_models(tmp_repo))
    r_ver_json_hook = subprocess.run(
        [BASH_BIN, str(layer_script)],
        env=verify_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver_json_hook.returncode != 0
    oc_tpl.write_text(orig_oc, encoding="utf-8")
