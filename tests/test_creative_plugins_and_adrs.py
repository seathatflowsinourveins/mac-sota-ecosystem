"""Contract tests for M4 Creative Studio plugins and M7 MADR 4.0 ADRs / Zensical docs."""

from __future__ import annotations

import ast
import copy
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts import xerj_scope_guard

REPO_ROOT = Path(__file__).resolve().parent.parent
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
DOCS_DIR = REPO_ROOT / "docs"
ADR_DIR = DOCS_DIR / "adr"
ZENSICAL_TOML = REPO_ROOT / "zensical.toml"
CATALOG_MD = ADR_DIR / "CATALOG.md"
INDEX_MD = DOCS_DIR / "index.md"

TD_PLUGIN = REPO_ROOT / "plugins" / "touchdesigner-sota-mcp"
AV_PLUGIN = REPO_ROOT / "plugins" / "creative-av-sota-mcp"
CREATIVE_INSTALLER = REPO_ROOT / "scripts" / "install-mac-creative-plugins.sh"

EXPECTED_ADR_IDS = [f"ADR-{i:04d}" for i in range(1, 9)]
REQUIRED_ADR_KEYS = {
    "schema",
    "id",
    "title",
    "status",
    "date",
    "layer",
    "deciders",
    "supersedes",
    "superseded-by",
    "fitness-checks",
}
ALLOWED_PLUGIN_JSON_KEYS = {
    "name",
    "displayName",
    "version",
    "disabled",
    "description",
    "logo",
    "author",
    "homepage",
    "repository",
    "suggestedPrompts",
}
LINUX_HOME_LEAK = "/home/" + "sota"
MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)#\s]+)(?:#[^)\s]+)?\)")


def _parse_frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name}: missing YAML frontmatter"
    parts = text.split("\n---\n", 1)
    assert len(parts) == 2, f"{path.name}: unterminated YAML frontmatter"
    data = yaml.safe_load(parts[0].removeprefix("---\n"))
    assert isinstance(data, dict), f"{path.name}: frontmatter must parse as mapping"
    return data


def test_all_eight_adrs_exist_and_conform_to_mac_adr_v1() -> None:
    actual_files = sorted(p.name for p in ADR_DIR.glob("ADR-*.md"))
    expected_files = [f"{adr_id}.md" for adr_id in EXPECTED_ADR_IDS]
    assert actual_files == expected_files

    for adr_id in EXPECTED_ADR_IDS:
        adr_path = ADR_DIR / f"{adr_id}.md"
        fm = _parse_frontmatter(adr_path)
        missing = REQUIRED_ADR_KEYS - set(fm.keys())
        assert not missing, f"{adr_id}: missing frontmatter keys {missing}"
        assert fm["schema"] == "mac.adr.v1", f"{adr_id}: unexpected schema {fm['schema']}"
        assert fm["id"] == adr_id, f"{adr_id}: id mismatch {fm['id']}"
        assert fm["status"] == "accepted", f"{adr_id}: expected accepted status"
        assert str(fm["date"]) == "2026-12-12", f"{adr_id}: unexpected date {fm['date']}"
        assert isinstance(fm["title"], str) and len(fm["title"]) >= 10
        assert isinstance(fm["deciders"], list) and "owner" in fm["deciders"]
        assert isinstance(fm["supersedes"], list)
        assert fm["superseded-by"] is None
        checks = fm["fitness-checks"]
        assert isinstance(checks, list) and len(checks) >= 2, f"{adr_id}: need >=2 fitness-checks"


def test_adr_0004_independent_omp_and_pi_rationale_parity() -> None:
    adr0004 = (ADR_DIR / "ADR-0004.md").read_text(encoding="utf-8")
    assert re.search(r"forked\s+`?oh-my-pi`?\s+wrappers?", adr0004, re.IGNORECASE) is None
    for forbidden_claim in (
        "core/project-trust.ts:189-200",
        "calm semver",
        "true air-gap kill switch",
        "un-disableable headless daemon",
        "un-disableable persistent services",
        "loopback tcp is opt-in only via",
    ):
        assert forbidden_claim not in adr0004.lower(), (
            f"ADR-0004.md contains debunked or overstated claim: {forbidden_claim}"
        )
    for required_token in (
        "can1357/oh-my-pi",
        "v19.4.1",
        "4d358eb9",
        "Unix domain socket",
        "OMP_DAEMON_TCP",
        "crates/natives/src/ipc/mod.rs:242-247",
        "packages/utils/src/env.ts:290-293, 383-392",
        "main.ts:1862-1865",
        "launch.enabled: false",
        "launch/services.ts:350",
        "predict/foreign-history.ts:17-38",
        "word-completion.ts:162-168",
        "modes/rpc/rpc-mode.ts:3132-3139",
        "cli/predict-cli.tsx:40-86,113-121",
        "daemon/modules/predict.ts:216-225",
        "PI_CONFIG_FILES",
        "catalog.stencil.so",
        "PI_BUILD_URL",
        "cli/build-service.ts:32",
        "docs/bash-tool-runtime.md:52",
        "`M1`/`M2`/`M5`/`M6`",
        "`L2`/`L3`/`L4`/`L5`/`L7`/`L8`",
        "v3.4.3",
        "75e3aadd",
        "4cf2fe20",
        "earendil-works/pi",
        "v1.7.0",
        "fb0fe823",
        "bounded conditional secondary peer",
        "SECURITY.md:50",
        "docs/containerization.md:14",
        "PI_OFFLINE=1",
        "docs/environment-variables.md:84",
        "src/cli/args.ts:394",
        "src/core/settings-defaults.ts:65",
        "docs/mcp.md:100",
        'cacheWarming: "off"',
        "core/project-trust.ts:79-90",
        ".pi/skills/release.md:10",
        "2026-06-08",
        "SHA256SUMS",
        "aqua:earendil-works/pi@1.7.0",
        "top-10 contributor snapshot",
        "7-Runtime Harness Parity",
        "19.4.10",
        "Hermes",
        "bc91dceb9443dfa14e8c2f4b1e50cfeb30a8d382",
        "528adc47b50aae0bc4bf04fe1e6c1c3c465b6e45",
        "5909ea5a409ca1c5cd089c5129fcd0c3467cf67f",
    ):
        assert required_token in adr0004, (
            f"ADR-0004.md missing verified rationale token: {required_token}"
        )

    upstream_map = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    m2_rejected = upstream_map["layers"]["M2"]["rejected_overlaps"]
    assert "retired-oh-my-pi-wrapper" not in m2_rejected
    assert "excluded-oh-my-pi-peer-harness" not in m2_rejected
    m2_kept = upstream_map["layers"]["M2"]["kept_interactive_runtimes"]
    assert {"antigravity", "claude-code", "codex", "opencode", "pi", "omp", "hermes"} == set(
        m2_kept
    )


def test_adr_0004_durable_normal_speed_and_routine_native_defaults() -> None:
    adr0004 = (ADR_DIR / "ADR-0004.md").read_text(encoding="utf-8")
    for required_token in (
        'model = "gpt-6.3-astra"',
        'default_subagent_model = "gpt-6.3-astra"',
        "gpt-6.3-astra-fast",
        'model_reasoning_effort = "high"',
        'service_tier = "default"',
        "fast_mode = false",
        '"fastMode": false',
        "gemini-4-neon",
        "xhigh",
        "gemini-4-neon-xhigh",
        "2e28d1f01ec7552ea4082c33d250d22931bcdc25",
        "ADR-0059",
        "reconcile_managed_runtime_defaults",
    ):
        assert required_token in adr0004, (
            f"ADR-0004.md missing durable runtime default token: {required_token}"
        )


def test_adr_catalog_and_zensical_nav_match_all_adrs() -> None:
    catalog_text = CATALOG_MD.read_text(encoding="utf-8")
    zensical = tomllib.loads(ZENSICAL_TOML.read_text(encoding="utf-8"))

    nav_entries = zensical["project"]["nav"]
    nav_targets = [next(iter(item.values())) for item in nav_entries]

    assert "index.md" in nav_targets
    assert "adr/CATALOG.md" in nav_targets

    for adr_id in EXPECTED_ADR_IDS:
        assert f"[{adr_id}]({adr_id}.md)" in catalog_text, f"{adr_id} missing from CATALOG.md"
        assert f"adr/{adr_id}.md" in nav_targets, f"adr/{adr_id}.md missing from zensical.toml nav"

    for target in nav_targets:
        assert (DOCS_DIR / target).is_file(), f"zensical.toml nav target missing: {target}"


def test_docs_have_zero_broken_internal_links_and_valid_mermaid() -> None:
    md_files = [INDEX_MD, CATALOG_MD, *(ADR_DIR / f"{i}.md" for i in EXPECTED_ADR_IDS)]
    for md_file in md_files:
        text = md_file.read_text(encoding="utf-8")
        # Strip fenced code blocks before scanning links
        stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for target in MD_LINK_RE.findall(stripped):
            if target.startswith(("http://", "https://", "mailto:", "customization://")):
                continue
            resolved = (md_file.parent / target).resolve()
            assert resolved.exists(), f"{md_file.name}: broken internal link -> {target}"

    index_text = INDEX_MD.read_text(encoding="utf-8")
    mermaid_match = re.search(r"```mermaid\n(.*?)```", index_text, flags=re.DOTALL)
    assert mermaid_match is not None, "docs/index.md missing mermaid diagram"
    mermaid_body = mermaid_match.group(1)
    assert "flowchart LR" in mermaid_body
    assert not re.search(r"<[a-zA-Z/][^>]*>", mermaid_body), "HTML tags forbidden in Mermaid labels"


def test_zero_hardcoded_linux_home_leaks_in_owned_paths() -> None:
    roots = [ZENSICAL_TOML, DOCS_DIR, TD_PLUGIN, AV_PLUGIN, CREATIVE_INSTALLER]
    for root in roots:
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        for file_path in files:
            content = file_path.read_text(encoding="utf-8")
            assert LINUX_HOME_LEAK not in content, f"Linux home path leaked in {file_path}"


@pytest.mark.parametrize(
    ("plugin_dir", "expected_name", "expected_disabled", "expected_servers"),
    [
        (TD_PLUGIN, "touchdesigner-sota-mcp", True, {"bridge", "docs"}),
        (AV_PLUGIN, "creative-av-sota-mcp", True, {"supercollider", "threejs", "ffmpeg"}),
    ],
)
def test_creative_plugins_manifest_and_mcp_configs(
    plugin_dir: Path,
    expected_name: str,
    expected_disabled: bool,
    expected_servers: set[str],
) -> None:
    manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    unknown = set(manifest.keys()) - ALLOWED_PLUGIN_JSON_KEYS
    assert not unknown, f"{expected_name}: unknown plugin.json keys {unknown}"
    assert manifest["name"] == expected_name
    assert manifest["disabled"] is expected_disabled
    assert len(manifest.get("suggestedPrompts", [])) <= 3
    assert manifest.get("logo") == "assets/logo.svg"
    logo_path = plugin_dir / manifest["logo"]
    assert logo_path.is_file(), f"{expected_name}: missing logo asset {logo_path}"
    ET.fromstring(logo_path.read_text(encoding="utf-8"))  # noqa: S314

    for cfg_path in [
        plugin_dir / "mcp_config.json",
        plugin_dir / "mcp_config.json.template",
        *sorted((plugin_dir / "variants").glob("*.json")),
    ]:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert set(cfg.keys()) == {"mcpServers"}, f"{cfg_path}: unexpected top-level keys"

    base_cfg = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert set(base_cfg["mcpServers"].keys()) == expected_servers


def test_creative_launchers_executable_bash32_safe_and_zero_telemetry() -> None:
    scripts = [
        *sorted((TD_PLUGIN / "bin").glob("*.sh")),
        *sorted((AV_PLUGIN / "bin").glob("*.sh")),
        CREATIVE_INSTALLER,
    ]
    assert len(scripts) == 8
    for script in scripts:
        assert os.access(script, os.X_OK), f"Script missing +x: {script}"
        text = script.read_text(encoding="utf-8")
        assert "set -euo pipefail" in text, f"Missing strict mode in {script}"
        assert ",,}" not in text, f"Bash 4+ lowercase syntax breaks macOS Bash 3.2: {script}"

    opt_in = json.loads(
        (AV_PLUGIN / "variants" / "mcp_config.with_blender_ableton.json").read_text(
            encoding="utf-8"
        )
    )
    blender_env = opt_in["mcpServers"]["blender"]["env"]
    assert blender_env["BLENDER_HOST"] == "127.0.0.1"
    assert blender_env["DISABLE_TELEMETRY"] == "true"
    assert blender_env["BLENDER_MCP_DISABLE_TELEMETRY"] == "true"
    assert blender_env["MCP_DISABLE_TELEMETRY"] == "true"

    ableton_env = opt_in["mcpServers"]["ableton"]["env"]
    assert ableton_env["ABLETON_HOST"] == "127.0.0.1"
    assert ableton_env["DISABLE_TELEMETRY"] == "true"
    assert ableton_env["MCP_DISABLE_TELEMETRY"] == "true"


WILDCARD_IPV4 = ".".join(["0"] * 4)


@pytest.mark.parametrize(
    ("script_path", "extra_env", "extra_args"),
    [
        (TD_PLUGIN / "bin" / "launch_td_bridge.sh", {"TD_MCP_HOST": f"http://{WILDCARD_IPV4}"}, []),
        (TD_PLUGIN / "bin" / "launch_td_bridge.sh", {"TD_MCP_PORT": "80"}, []),
        (TD_PLUGIN / "bin" / "launch_td_bridge.sh", {}, ["--host=http://evil"]),
        (AV_PLUGIN / "bin" / "launch_supercollider_mcp.sh", {"SC_HOST": "192.0.2.5"}, []),
        (AV_PLUGIN / "bin" / "launch_threejs_mcp.sh", {"HOST": WILDCARD_IPV4}, []),
        (AV_PLUGIN / "bin" / "launch_blender_mcp.sh", {"BLENDER_HOST": WILDCARD_IPV4}, []),
        (AV_PLUGIN / "bin" / "launch_blender_mcp.sh", {"DISABLE_TELEMETRY": "false"}, []),
        (
            AV_PLUGIN / "bin" / "launch_blender_mcp.sh",
            {"BLENDER_MCP_DISABLE_TELEMETRY": "0"},
            [],
        ),
        (AV_PLUGIN / "bin" / "launch_ableton_mcp.sh", {"DISABLE_TELEMETRY": "false"}, []),
        (AV_PLUGIN / "bin" / "launch_ableton_mcp.sh", {"ABLETON_HOST": "100.64.0.1"}, []),
    ],
)
def test_creative_launchers_fail_closed_with_exit_78(
    script_path: Path,
    extra_env: dict[str, str],
    extra_args: list[str],
) -> None:
    env = os.environ.copy()
    env.update(extra_env)
    proc = subprocess.run(
        [str(script_path), *extra_args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 78, f"{script_path.name} returned {proc.returncode}: {proc.stderr}"
    assert "REFUSED" in proc.stderr


def _is_mise_shims_entry(entry: str) -> bool:
    norm = entry.rstrip("/").replace("\\", "/")
    return norm.endswith("/mise/shims") or norm == "mise/shims"


def _path_without_mise_shims(raw_path: str | None = None) -> str:
    """Strip host mise/shims directories from PATH so isolated HOME tests stay hermetic."""
    source = os.environ.get("PATH", "") if raw_path is None else raw_path
    cleaned = [p for p in source.split(os.pathsep) if p and not _is_mise_shims_entry(p)]
    return os.pathsep.join(cleaned) if cleaned else "/usr/bin:/bin"


def _isolated_installer_env(
    fake_home: Path,
    *,
    prepend_paths: Sequence[Path | str] = (),
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a hermetic subprocess env isolated from host mise trust/config and shims."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MISE_")
        and k not in {"XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"}
    }
    py_dirs: list[str] = []
    for candidate_dir in (
        str(Path(sys.executable).parent),
        str(Path(sys.executable).resolve().parent),
    ):
        if candidate_dir not in py_dirs and not _is_mise_shims_entry(candidate_dir):
            py_dirs.append(candidate_dir)
    path_parts = [str(p) for p in prepend_paths] + py_dirs
    base_path = _path_without_mise_shims(os.environ.get("PATH", ""))
    if base_path:
        path_parts.append(base_path)
    env.update(
        {
            "HOME": str(fake_home),
            "PATH": os.pathsep.join(path_parts),
            "XDG_CONFIG_HOME": str(fake_home / ".config"),
            "XDG_DATA_HOME": str(fake_home / ".local" / "share"),
            "XDG_STATE_HOME": str(fake_home / ".local" / "state"),
            "XDG_CACHE_HOME": str(fake_home / ".cache"),
            "MISE_CONFIG_DIR": str(fake_home / ".config" / "mise"),
            "MISE_DATA_DIR": str(fake_home / ".local" / "share" / "mise"),
            "MISE_STATE_DIR": str(fake_home / ".local" / "state" / "mise"),
            "MISE_CACHE_DIR": str(fake_home / ".cache" / "mise"),
            "MISE_GLOBAL_CONFIG_FILE": str(fake_home / ".config" / "mise" / "config.toml"),
            "MISE_IGNORED_CONFIG_PATHS": str(REPO_ROOT),
        }
    )
    if extra_env:
        env.update(extra_env)
    return env


def test_creative_installer_staged_quoted_paths_and_agy_disable_lifecycle(
    tmp_path: Path,
) -> None:
    """Verify safe JSON rendering with quoted paths, staging cleanup, and agy disable."""
    fake_home = tmp_path / 'home"quote'
    plugins_dir = fake_home / ".gemini" / "config" / "plugins"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    log_file = tmp_path / "agy_calls.log"
    state_file = tmp_path / "agy_state.json"

    # Stub agy tracks effective plugin enablement across install/reinstall (mirroring agy 1.5.20).
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, pathlib, sys
log_p = pathlib.Path({str(log_file)!r})
state_p = pathlib.Path({str(state_file)!r})
args = sys.argv[1:]
with log_p.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:2] == ["plugin", "enable"] and len(args) == 3:
    state[args[2]] = True
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    pdir = pathlib.Path({str(plugins_dir)!r})
    items = []
    if pdir.is_dir():
        for d in sorted(pdir.iterdir()):
            if d.is_dir() and (d / "plugin.json").is_file():
                items.append({{"name": d.name, "enabled": state.get(d.name, True)}})
    print(json.dumps(items))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    env = _isolated_installer_env(fake_home)

    # 1. Fresh install into path containing a literal double quote
    r1 = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r1.returncode == 0, f"Install 1 failed: {r1.stdout}\n{r1.stderr}"
    assert not list(plugins_dir.glob(".creative-plugins-stage.*"))

    td_mcp = json.loads((plugins_dir / "touchdesigner-sota-mcp" / "mcp_config.json").read_text())
    expected_td_cmd = str(plugins_dir / "touchdesigner-sota-mcp" / "bin" / "launch_td_bridge.sh")
    assert td_mcp["mcpServers"]["bridge"]["command"] == expected_td_cmd

    av_mcp = json.loads((plugins_dir / "creative-av-sota-mcp" / "mcp_config.json").read_text())
    expected_av_cmd = str(
        plugins_dir / "creative-av-sota-mcp" / "bin" / "launch_supercollider_mcp.sh"
    )
    assert av_mcp["mcpServers"]["supercollider"]["command"] == expected_av_cmd

    list1 = json.loads(
        subprocess.run(
            [str(stub_agy), "plugin", "list", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    by_name1 = {item["name"]: item for item in list1}
    assert by_name1["touchdesigner-sota-mcp"]["enabled"] is False
    assert by_name1["creative-av-sota-mcp"]["enabled"] is False

    # 2. Simulate manual enable, then reinstall — installer must re-enforce enabled:false.
    subprocess.run(
        [str(stub_agy), "plugin", "enable", "touchdesigner-sota-mcp"], env=env, check=True
    )
    r2 = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r2.returncode == 0, f"Reinstall failed: {r2.stdout}\n{r2.stderr}"
    assert not list(plugins_dir.glob(".creative-plugins-stage.*"))

    list2 = json.loads(
        subprocess.run(
            [str(stub_agy), "plugin", "list", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    by_name2 = {item["name"]: item for item in list2}
    assert by_name2["touchdesigner-sota-mcp"]["enabled"] is False
    assert by_name2["creative-av-sota-mcp"]["enabled"] is False

    calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert calls.count(["plugin", "disable", "touchdesigner-sota-mcp"]) == 2
    assert calls.count(["plugin", "disable", "creative-av-sota-mcp"]) == 2


def _resolve_real_cli(name: str) -> str | None:
    """Resolve an installed CLI binary without triggering untrusted-repo mise shims."""
    non_shim_found = shutil.which(name, path=_path_without_mise_shims())
    if non_shim_found and os.access(non_shim_found, os.X_OK):
        return non_shim_found
    mise_bin = shutil.which("mise")
    if mise_bin:
        mise_env = {**os.environ, "MISE_IGNORED_CONFIG_PATHS": str(REPO_ROOT)}
        res = subprocess.run(
            [mise_bin, "which", name],
            env=mise_env,
            capture_output=True,
            text=True,
            check=False,
        )
        cand = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
        if (
            res.returncode == 0
            and cand
            and os.access(cand, os.X_OK)
            and not _is_mise_shims_entry(str(Path(cand).parent))
        ):
            return cand
    found = shutil.which(name)
    if found and os.access(found, os.X_OK) and not _is_mise_shims_entry(str(Path(found).parent)):
        return found
    return None


def test_creative_installer_real_agy_cli_disables_on_install_and_reinstall(
    tmp_path: Path,
) -> None:
    """When real agy CLI is runnable, prove `agy plugin list --json` reports enabled:false."""
    agy_bin = _resolve_real_cli("agy")
    if agy_bin is None:
        pytest.skip("agy CLI not installed in PATH")
    probe = subprocess.run([agy_bin, "--version"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        pytest.skip(f"agy CLI unavailable in current environment: {probe.stderr.strip()}")

    fake_home = tmp_path / "real-agy-home"
    fake_home.mkdir()
    # Keep real agy directory ahead on PATH without inheriting user HOME plugin state or mise shims.
    env = _isolated_installer_env(fake_home, prepend_paths=[Path(agy_bin).parent])

    for phase in ("first-install", "reinstall"):
        if phase == "reinstall":
            en = subprocess.run(
                [agy_bin, "plugin", "enable", "touchdesigner-sota-mcp"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert en.returncode == 0, f"agy plugin enable failed: {en.stderr}"
        res = subprocess.run(
            [BASH_BIN, str(CREATIVE_INSTALLER)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"{phase} failed:\n{res.stdout}\n{res.stderr}"
        listed = subprocess.run(
            [agy_bin, "plugin", "list", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        by_name = {entry["name"]: entry for entry in json.loads(listed.stdout)}
        assert by_name["touchdesigner-sota-mcp"]["enabled"] is False, (
            f"{phase}: touchdesigner-sota-mcp unexpectedly enabled in real agy: {by_name}"
        )
        assert by_name["creative-av-sota-mcp"]["enabled"] is False, (
            f"{phase}: creative-av-sota-mcp unexpectedly enabled in real agy: {by_name}"
        )


@pytest.mark.parametrize(
    "extra_args",
    [
        [],
        ["--td-variant=official"],
    ],
)
def test_creative_installer_fails_closed_when_agy_absent_fresh_and_reinstall(
    tmp_path: Path,
    extra_args: list[str],
) -> None:
    """With PATH=/usr/bin:/bin (agy absent), fail closed before publishing any plugin."""
    fake_home = tmp_path / "no-agy-home"
    fake_home.mkdir()
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    minimal_env = {
        "HOME": str(fake_home),
        "PATH": "/usr/bin:/bin",
    }

    # 1. Fresh install must fail closed before publishing into live AGY discovery.
    res_fresh = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER), *extra_args],
        env=minimal_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fresh.returncode != 0, (
        f"Expected fail-closed exit when agy is absent: stdout={res_fresh.stdout!r}"
    )
    assert "disabled=true" not in res_fresh.stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()

    # If real pinned agy exists on host, prove via absolute path that neither plugin is enabled.
    real_agy = _resolve_real_cli("agy")
    if real_agy is not None:
        probe = subprocess.run([real_agy, "--version"], capture_output=True, text=True, check=False)
        if probe.returncode == 0:
            listed = subprocess.run(
                [real_agy, "plugin", "list", "--json"],
                env=_isolated_installer_env(fake_home),
                capture_output=True,
                text=True,
                check=True,
            )
            entries = json.loads(listed.stdout)
            enabled_creative = [
                e["name"]
                for e in entries
                if e.get("name") in {"touchdesigner-sota-mcp", "creative-av-sota-mcp"}
                and e.get("enabled") is True
            ]
            assert enabled_creative == [], (
                f"Creative plugin leaked enabled into real agy discovery: {entries}"
            )

    # 2. Reinstall with agy absent must fail closed and leave prior live state untouched.
    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    td_dir.mkdir(parents=True, exist_ok=True)
    av_dir.mkdir(parents=True, exist_ok=True)
    (td_dir / ".sentinel").write_text("prior-td\n", encoding="utf-8")
    (av_dir / ".sentinel").write_text("prior-av\n", encoding="utf-8")

    res_reinstall = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER), *extra_args],
        env=minimal_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_reinstall.returncode != 0
    assert "disabled=true" not in res_reinstall.stdout
    assert (td_dir / ".sentinel").read_text(encoding="utf-8") == "prior-td\n"
    assert (av_dir / ".sentinel").read_text(encoding="utf-8") == "prior-av\n"


def test_creative_installer_rolls_back_when_agy_disable_fails(tmp_path: Path) -> None:
    """If agy plugin disable fails, roll back publication and preserve prior live state."""
    fake_home = tmp_path / "failing-disable-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "disable" ]]; then exit 1; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    env = _isolated_installer_env(fake_home)

    # 1. Fresh install: rollback leaves zero published creative plugins.
    r_fresh = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fresh.returncode != 0
    assert "disabled=true" not in r_fresh.stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    # 2. Reinstall: rollback restores prior live plugin directories untouched.
    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    td_dir.mkdir(parents=True, exist_ok=True)
    av_dir.mkdir(parents=True, exist_ok=True)
    (td_dir / ".sentinel").write_text("existing-td\n", encoding="utf-8")
    (av_dir / ".sentinel").write_text("existing-av\n", encoding="utf-8")

    r_reinstall = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_reinstall.returncode != 0
    assert "disabled=true" not in r_reinstall.stdout
    assert (td_dir / ".sentinel").read_text(encoding="utf-8") == "existing-td\n"
    assert (av_dir / ".sentinel").read_text(encoding="utf-8") == "existing-av\n"
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))


def test_creative_installer_sigterm_during_agy_disable_rolls_back_fresh_install(
    tmp_path: Path,
) -> None:
    """SIGTERM during agy plugin disable must roll back both fresh plugins cleanly."""
    fake_home = tmp_path / "sigterm-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    marker = tmp_path / "disable_started"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "disable" ]]; then\n'
        f'  printf "started\\n" > "{marker}"\n'
        "  exec sleep 30\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    env = _isolated_installer_env(fake_home)

    proc = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not marker.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert marker.exists(), f"Installer exited before disable phase: rc={proc.poll()}"
        proc.terminate()
        stdout, stderr = proc.communicate(timeout=10)
    except Exception:
        proc.kill()
        proc.wait(timeout=5)
        raise

    assert proc.returncode != 0, f"Expected non-zero exit after SIGTERM: {stdout}\n{stderr}"
    assert "disabled=true" not in stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    real_agy = _resolve_real_cli("agy")
    if real_agy is not None:
        probe = subprocess.run([real_agy, "--version"], capture_output=True, text=True, check=False)
        if probe.returncode == 0:
            listed = subprocess.run(
                [real_agy, "plugin", "list", "--json"],
                env=_isolated_installer_env(fake_home),
                capture_output=True,
                text=True,
                check=True,
            )
            entries = json.loads(listed.stdout)
            enabled_creative = [
                e["name"]
                for e in entries
                if e.get("name") in {"touchdesigner-sota-mcp", "creative-av-sota-mcp"}
                and e.get("enabled") is True
            ]
            assert enabled_creative == [], (
                f"Interrupted install leaked enabled creative plugins: {entries}"
            )


def test_creative_installer_0555_av_reinstall_failure_preserves_prior_td_plugin(
    tmp_path: Path,
) -> None:
    """A 0555 Creative AV dir failing backup mv must restore prior TD plugin without leaking."""
    if os.geteuid() == 0:
        pytest.skip("root bypasses chmod 0555 permission checks")

    fake_home = tmp_path / "ro-av-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    td_dir.mkdir(parents=True)
    av_dir.mkdir(parents=True)
    (td_dir / ".sentinel").write_text("prior-td\n", encoding="utf-8")
    (av_dir / ".sentinel").write_text("prior-av\n", encoding="utf-8")

    env = _isolated_installer_env(fake_home)
    av_dir.chmod(0o555)
    try:
        res = subprocess.run(
            [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        av_dir.chmod(0o755)

    assert res.returncode != 0, f"Expected reinstall failure on 0555 AV dir: {res.stdout}"
    assert "disabled=true" not in res.stdout
    assert (td_dir / ".sentinel").read_text(encoding="utf-8") == "prior-td\n"
    assert not (td_dir / "mcp_config.json").exists()
    assert (av_dir / ".sentinel").read_text(encoding="utf-8") == "prior-av\n"
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    real_agy = _resolve_real_cli("agy")
    if real_agy is not None:
        probe = subprocess.run([real_agy, "--version"], capture_output=True, text=True, check=False)
        if probe.returncode == 0:
            listed = subprocess.run(
                [real_agy, "plugin", "list", "--json"],
                env=_isolated_installer_env(fake_home),
                capture_output=True,
                text=True,
                check=True,
            )
            entries = json.loads(listed.stdout)
            enabled_creative = [
                e["name"]
                for e in entries
                if e.get("name") in {"touchdesigner-sota-mcp", "creative-av-sota-mcp"}
                and e.get("enabled") is True
            ]
            assert enabled_creative == [], (
                f"Failed 0555 reinstall leaked enabled creative plugins: {entries}"
            )


def test_creative_installer_strict_validate_exit_75_preserves_prior_live_trees(
    tmp_path: Path,
) -> None:
    """Strict validation failure (exit 75) must abort before touching live plugin trees."""
    fake_home = tmp_path / "validate-75-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then exit 75; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    td_dir.mkdir(parents=True)
    av_dir.mkdir(parents=True)
    (td_dir / ".sentinel").write_text("prior-td\n", encoding="utf-8")
    (av_dir / ".sentinel").write_text("prior-av\n", encoding="utf-8")

    res = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 75, f"Expected exit 75 from strict validate: rc={res.returncode}"
    assert "disabled=true" not in res.stdout
    assert (td_dir / ".sentinel").read_text(encoding="utf-8") == "prior-td\n"
    assert (av_dir / ".sentinel").read_text(encoding="utf-8") == "prior-av\n"
    assert not (td_dir / "plugin.json").exists()
    assert not (av_dir / "plugin.json").exists()
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))


def _assert_flock_released(lock_file: Path) -> None:
    """Assert the stable flock file is present and immediately lockable (released)."""
    assert lock_file.is_file(), f"Expected stable flock file at {lock_file}"
    fd = os.open(str(lock_file), os.O_WRONLY | os.O_APPEND)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def _assert_no_enabled_creative_in_real_agy(fake_home: Path, context: str) -> None:
    real_agy = _resolve_real_cli("agy")
    if real_agy is None:
        return
    probe = subprocess.run([real_agy, "--version"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        return
    listed = subprocess.run(
        [real_agy, "plugin", "list", "--json"],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=True,
    )
    entries = json.loads(listed.stdout)
    enabled_creative = [
        e["name"]
        for e in entries
        if e.get("name") in {"touchdesigner-sota-mcp", "creative-av-sota-mcp"}
        and e.get("enabled") is True
    ]
    assert enabled_creative == [], f"{context}: leaked enabled creative plugins: {entries}"


def test_creative_installer_failed_validate_preserves_externally_populated_trees(
    tmp_path: Path,
) -> None:
    """Exit-75 validate failure must never delete live trees populated outside this invocation."""
    fake_home = tmp_path / "external-populate-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"

    # When validate runs (after Installer A saw empty destinations), simulate another actor
    # populating both plugin directories plus a user file, then fail validation with exit 75.
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import pathlib, shutil, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("1.5.20")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    live = pathlib.Path({str(live_plugins)!r})
    live.mkdir(parents=True, exist_ok=True)
    for name, src in (
        ("touchdesigner-sota-mcp", pathlib.Path({str(TD_PLUGIN)!r})),
        ("creative-av-sota-mcp", pathlib.Path({str(AV_PLUGIN)!r})),
    ):
        dst = live / name
        if not dst.exists():
            shutil.copytree(src, dst)
            (dst / "user_notes.txt").write_text(f"keep-{{name}}\\n", encoding="utf-8")
    sys.exit(75)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    res = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 75, f"Expected exit 75: rc={res.returncode}\n{res.stderr}"
    assert "disabled=true" not in res.stdout
    for name in ("touchdesigner-sota-mcp", "creative-av-sota-mcp"):
        pdir = live_plugins / name
        assert (pdir / "plugin.json").is_file(), f"Rollback deleted {name}!"
        assert (pdir / "user_notes.txt").read_text(encoding="utf-8") == f"keep-{name}\n"
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    real_agy = _resolve_real_cli("agy")
    if real_agy is not None:
        probe = subprocess.run([real_agy, "--version"], capture_output=True, text=True, check=False)
        if probe.returncode == 0:
            listed = subprocess.run(
                [real_agy, "plugin", "list", "--json"],
                env=_isolated_installer_env(fake_home),
                capture_output=True,
                text=True,
                check=True,
            )
            names = sorted(e["name"] for e in json.loads(listed.stdout))
            assert names == ["creative-av-sota-mcp", "touchdesigner-sota-mcp"]


def test_creative_installer_flock_six_contenders_and_sigkill_recovery(
    tmp_path: Path,
) -> None:
    """Kernel flock serializes 6 contenders after a SIGKILLed holder with zero TOCTOU."""
    fake_home = tmp_path / "flock-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    trace_log = tmp_path / "lock_trace.log"
    stage_count_log = tmp_path / "stage_counts.log"
    state_file = tmp_path / "agy_state.json"
    holder_ready = tmp_path / "holder_ready"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
live = pathlib.Path({str(live_plugins)!r})
trace = pathlib.Path({str(trace_log)!r})
stage_log = pathlib.Path({str(stage_count_log)!r})
state_p = pathlib.Path({str(state_file)!r})
ready_p = pathlib.Path({str(holder_ready)!r})
if args == ["--version"]:
    print("1.5.20")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    if os.environ.get("TEST_HOLD_FOREVER") == "1":
        ready_p.write_text("ready\\n", encoding="utf-8")
        time.sleep(60)
        sys.exit(0)
    target = pathlib.Path(args[-1]).name
    if target == "touchdesigner-sota-mcp":
        stages = list(live.glob(".creative-plugins-stage.*"))
        with stage_log.open("a", encoding="utf-8") as fh:
            fh.write(f"{{len(stages)}}\\n")
        with trace.open("a", encoding="utf-8") as fh:
            fh.write(f"enter:{{os.getppid()}}\\n")
        time.sleep(0.15)
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    if args[2] == "creative-av-sota-mcp":
        with trace.open("a", encoding="utf-8") as fh:
            fh.write(f"exit:{{os.getppid()}}\\n")
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    items = [
        {{"name": n, "enabled": state.get(n, True)}}
        for n in ("creative-av-sota-mcp", "touchdesigner-sota-mcp")
    ]
    print(json.dumps(items))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    env = _isolated_installer_env(fake_home)

    # 1. Start a holder, wait until it holds flock inside validate, then SIGKILL it.
    holder = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env={**env, "TEST_HOLD_FOREVER": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not holder_ready.exists() and time.monotonic() < deadline:
            if holder.poll() is not None:
                break
            time.sleep(0.05)
        assert holder_ready.exists(), f"Holder exited early: rc={holder.poll()}"
        holder.kill()
        holder.wait(timeout=10)
    finally:
        # Remove the SIGKILLed holder's orphaned stage dir so contenders measure only their own.
        for orphan_stage in live_plugins.glob(".creative-plugins-stage.*"):
            shutil.rmtree(orphan_stage, ignore_errors=True)

    # 2. Immediately launch 6 concurrent contenders racing for the kernel-released flock.
    contenders = [
        subprocess.Popen(
            [BASH_BIN, str(CREATIVE_INSTALLER)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(6)
    ]
    for idx, proc in enumerate(contenders):
        out, err = proc.communicate(timeout=45)
        assert proc.returncode == 0, f"Contender {idx} failed:\n{out}\n{err}"

    counts = [int(x) for x in stage_count_log.read_text(encoding="utf-8").splitlines()]
    assert len(counts) == 6
    assert max(counts) == 1, f"Multiple simultaneous stage dirs observed: {counts}"

    events = trace_log.read_text(encoding="utf-8").splitlines()
    assert len(events) == 12, f"Expected 12 lock trace events, got {events}"
    for pair_idx in range(0, 12, 2):
        assert events[pair_idx].startswith("enter:")
        assert events[pair_idx + 1].startswith("exit:")
        assert events[pair_idx].split(":")[1] == events[pair_idx + 1].split(":")[1]

    lock_file = live_plugins / ".install-mac-creative-plugins.lock"
    _assert_flock_released(lock_file)
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    # 3. Live in-process flock holder must cause bounded timeout without unlinking lock inode.
    lock_fd = os.open(str(lock_file), os.O_WRONLY | os.O_APPEND)
    inode_before = os.fstat(lock_fd).st_ino
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_busy = subprocess.run(
            [BASH_BIN, str(CREATIVE_INSTALLER)],
            env={**env, "CREATIVE_INSTALL_LOCK_TIMEOUT_SECS": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_busy.returncode != 0
        assert lock_file.is_file()
        assert lock_file.stat().st_ino == inode_before
    finally:
        os.close(lock_fd)


@pytest.mark.parametrize("boundary", ["backup", "publish"])
def test_creative_installer_sigterm_at_mv_ownership_boundaries(
    tmp_path: Path,
    boundary: str,
) -> None:
    """SIGTERM right as backup or publish mv finishes must roll back with zero leak/loss."""
    fake_home = tmp_path / f"mv-boundary-{boundary}"
    stub_bin_dir = fake_home / ".local" / "bin"
    shim_dir = tmp_path / "mv-shim"
    stub_bin_dir.mkdir(parents=True)
    shim_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    real_mv = shutil.which("mv") or "/bin/mv"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    # Intercept mv to send SIGTERM to the installer ($PPID) immediately after the target rename.
    match_suffix = (
        "/backups/touchdesigner-sota-mcp"
        if boundary == "backup"
        else "/plugins/touchdesigner-sota-mcp"
    )
    fired_marker = tmp_path / f"fired-{boundary}"
    mv_shim = shim_dir / "mv"
    mv_shim.write_text(
        "#!/usr/bin/env bash\n"
        f'"{real_mv}" "$@"\n'
        "rc=$?\n"
        'dst="${!#}"\n'
        f'if [[ ! -f "{fired_marker}" && "${{dst}}" == *"{match_suffix}" ]]; then\n'
        f'  printf "1\\n" > "{fired_marker}"\n'
        '  kill -TERM "${PPID}" 2>/dev/null || true\n'
        "fi\n"
        'exit "${rc}"\n',
        encoding="utf-8",
    )
    mv_shim.chmod(0o755)

    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    if boundary == "backup":
        td_dir.mkdir(parents=True)
        av_dir.mkdir(parents=True)
        (td_dir / ".sentinel").write_text("prior-td\n", encoding="utf-8")
        (av_dir / ".sentinel").write_text("prior-av\n", encoding="utf-8")

    env = _isolated_installer_env(fake_home, prepend_paths=[shim_dir])
    res = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fired_marker.exists(), f"mv shim never matched {match_suffix}: {res.stderr}"
    assert res.returncode == 143, f"Expected exit 143: rc={res.returncode}\n{res.stderr}"
    assert "disabled=true" not in res.stdout
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    if boundary == "backup":
        assert (td_dir / ".sentinel").read_text(encoding="utf-8") == "prior-td\n"
        assert (av_dir / ".sentinel").read_text(encoding="utf-8") == "prior-av\n"
        assert not (td_dir / "mcp_config.json").exists()
    else:
        assert not td_dir.exists()
        assert not av_dir.exists()
        _assert_no_enabled_creative_in_real_agy(fake_home, "publish-mv SIGTERM")


@pytest.mark.parametrize("ignore_signals", ["INT", "INT TERM"])
def test_creative_installer_sigint_with_sigign_child_rolls_back_bounded(
    tmp_path: Path,
    ignore_signals: str,
) -> None:
    """SIGINT with a child ignoring SIGINT (or SIGINT+SIGTERM) must kill child & roll back fast."""
    fake_home = tmp_path / f"sigint-{ignore_signals.replace(' ', '-')}"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    marker = tmp_path / "disable_started"
    child_pid_file = tmp_path / "child_pid"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "disable" ]]; then\n'
        f"  trap '' {ignore_signals}\n"
        f'  printf "%s\\n" "$$" > "{child_pid_file}"\n'
        f'  printf "started\\n" > "{marker}"\n'
        "  while true; do sleep 1; done\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    env = _isolated_installer_env(fake_home)

    proc = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    t_sig = 0.0
    try:
        deadline = time.monotonic() + 15.0
        while not marker.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert marker.exists(), f"Installer exited before disable phase: rc={proc.poll()}"
        t_sig = time.monotonic()
        proc.send_signal(signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=10)
    except Exception:
        proc.kill()
        proc.wait(timeout=5)
        raise

    elapsed = time.monotonic() - t_sig
    assert elapsed < 9.0, f"SIGINT rollback took too long ({elapsed:.2f}s)"
    assert proc.returncode != 0, f"Expected non-zero exit after SIGINT:\n{stdout}\n{stderr}"
    assert "disabled=true" not in stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)

    _assert_no_enabled_creative_in_real_agy(fake_home, "SIGINT-interrupted install")


@pytest.mark.parametrize(
    ("first_sig", "second_sig"),
    [
        (signal.SIGINT, signal.SIGTERM),
        (signal.SIGTERM, signal.SIGINT),
    ],
)
def test_creative_installer_mixed_signals_in_grace_period_kill_descendant_pgid(
    tmp_path: Path,
    first_sig: signal.Signals,
    second_sig: signal.Signals,
) -> None:
    """Follow-up signal during grace period must not abort teardown or leave descendant PIDs."""
    fake_home = tmp_path / f"grace-{first_sig.name}-{second_sig.name}"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    marker = tmp_path / "disable_started"
    child_pid_file = tmp_path / "child_pid"
    helper_pid_file = tmp_path / "helper_pid"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "disable" ]]; then\n'
        "  trap '' INT TERM\n"
        "  ( trap '' INT TERM; exec sleep 60 ) &\n"
        '  helper_pid="$!"\n'
        f'  printf "%s\\n" "$$" > "{child_pid_file}"\n'
        f'  printf "%s\\n" "${{helper_pid}}" > "{helper_pid_file}"\n'
        f'  printf "started\\n" > "{marker}"\n'
        "  while true; do sleep 1; done\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    env = _isolated_installer_env(fake_home)

    proc = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not marker.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert marker.exists(), f"Installer exited before disable phase: rc={proc.poll()}"
        proc.send_signal(first_sig)
        time.sleep(0.3)
        proc.send_signal(second_sig)
        stdout, stderr = proc.communicate(timeout=12)
    except Exception:
        proc.kill()
        proc.wait(timeout=5)
        raise

    assert proc.returncode != 0, f"Expected non-zero exit:\n{stdout}\n{stderr}"
    assert "disabled=true" not in stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))

    for pid_file in (child_pid_file, helper_pid_file):
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

    _assert_no_enabled_creative_in_real_agy(fake_home, "mixed-signals grace period")


def test_creative_installer_sigterm_during_rollback_completes_teardown(
    tmp_path: Path,
) -> None:
    """SIGTERM arriving during EXIT rollback after SIGINT must not abort rollback or leave stage."""
    fake_home = tmp_path / "sigterm-during-rollback"
    stub_bin_dir = fake_home / ".local" / "bin"
    shim_dir = tmp_path / "mv-shim"
    stub_bin_dir.mkdir(parents=True)
    shim_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    disable_marker = tmp_path / "disable_started"
    rollback_marker = tmp_path / "rollback_started"
    real_mv = shutil.which("mv") or "/bin/mv"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "1.5.20"; exit 0; fi\n'
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "validate" ]]; then\n'
        '  echo \'{"valid": true, "findings": []}\'; exit 0\n'
        "fi\n"
        'if [[ "${1:-}" == "plugin" && "${2:-}" == "disable" ]]; then\n'
        f'  printf "started\\n" > "{disable_marker}"\n'
        "  exec sleep 30\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    # Pause inside rollback's detach mv of creative-av-sota-mcp so SIGTERM lands mid-rollback.
    mv_shim = shim_dir / "mv"
    mv_shim.write_text(
        "#!/usr/bin/env bash\n"
        f'if [[ "$*" == *"discard.creative-av-sota-mcp"* && ! -f "{rollback_marker}" ]]; then\n'
        f'  printf "rollback\\n" > "{rollback_marker}"\n'
        "  sleep 0.5\n"
        "fi\n"
        f'exec "{real_mv}" "$@"\n',
        encoding="utf-8",
    )
    mv_shim.chmod(0o755)

    env = _isolated_installer_env(fake_home, prepend_paths=[shim_dir])
    proc = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not disable_marker.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        assert disable_marker.exists(), f"Installer exited before disable: rc={proc.poll()}"
        proc.send_signal(signal.SIGINT)

        rb_deadline = time.monotonic() + 10.0
        while not rollback_marker.exists() and time.monotonic() < rb_deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.02)
        assert rollback_marker.exists(), f"Rollback marker never hit: rc={proc.poll()}"
        proc.send_signal(signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=10)
    except Exception:
        proc.kill()
        proc.wait(timeout=5)
        raise

    assert proc.returncode == 130, (
        f"Expected exit 130 (not killed by SIGTERM): rc={proc.returncode}"
    )
    assert "disabled=true" not in stdout
    assert not (live_plugins / "touchdesigner-sota-mcp").exists()
    assert not (live_plugins / "creative-av-sota-mcp").exists()
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")
    assert not list(live_plugins.glob(".creative-plugins-stage.*"))
    _assert_no_enabled_creative_in_real_agy(fake_home, "SIGTERM during rollback")


def test_creative_installer_sigkill_mid_live_mv_blocks_successor_until_done(
    tmp_path: Path,
) -> None:
    """SIGKILLing parent mid live mv must keep FD 9 held so successor waits (no nested dirs)."""
    fake_home = tmp_path / "sigkill-mid-mv"
    stub_bin_dir = fake_home / ".local" / "bin"
    shim_dir = tmp_path / "mv-shim"
    stub_bin_dir.mkdir(parents=True)
    shim_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    state_file = tmp_path / "agy_state.json"
    mv_in_flight = tmp_path / "mv_in_flight"
    mv_finished = tmp_path / "mv_finished"
    successor_entered = tmp_path / "successor_entered"
    real_mv = shutil.which("mv") or "/bin/mv"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
state_p = pathlib.Path({str(state_file)!r})
mv_done_p = pathlib.Path({str(mv_finished)!r})
succ_p = pathlib.Path({str(successor_entered)!r})
if args == ["--version"]:
    print("1.5.20")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    if os.environ.get("TEST_IS_SUCCESSOR") == "1" and not succ_p.exists():
        succ_p.write_text("done" if mv_done_p.exists() else "early", encoding="utf-8")
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    items = [
        {{"name": n, "enabled": state.get(n, True)}}
        for n in ("creative-av-sota-mcp", "touchdesigner-sota-mcp")
    ]
    print(json.dumps(items))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    # Shim kills Installer 1 parent via SIGKILL before completing live publish mv, holding FD 9.
    td_suffix = "/plugins/touchdesigner-sota-mcp"
    mv_shim = shim_dir / "mv"
    mv_shim.write_text(
        "#!/usr/bin/env bash\n"
        'dst="${!#}"\n'
        f'if [[ ! -f "{mv_in_flight}" && "${{dst}}" == *"{td_suffix}" ]]; then\n'
        f'  printf "1\\n" > "{mv_in_flight}"\n'
        '  kill -KILL "${PPID}" 2>/dev/null || true\n'
        "  sleep 0.6\n"
        f'  "{real_mv}" "$@"\n'
        "  rc=$?\n"
        f'  printf "1\\n" > "{mv_finished}"\n'
        '  exit "${rc}"\n'
        "fi\n"
        f'exec "{real_mv}" "$@"\n',
        encoding="utf-8",
    )
    mv_shim.chmod(0o755)

    env1 = _isolated_installer_env(fake_home, prepend_paths=[shim_dir])
    env2 = _isolated_installer_env(fake_home, extra_env={"TEST_IS_SUCCESSOR": "1"})

    p1 = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
        env=env1,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not mv_in_flight.exists() and time.monotonic() < deadline:
            if p1.poll() is not None:
                break
            time.sleep(0.02)
        assert mv_in_flight.exists(), f"mv shim never fired: rc={p1.poll()}"

        # Launch Successor Installer 2 (MIT default) immediately while orphaned mv is in flight!
        p2 = subprocess.Popen(
            [BASH_BIN, str(CREATIVE_INSTALLER)],
            env=env2,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        p1.wait(timeout=10)
        out2, err2 = p2.communicate(timeout=20)
    except Exception:
        p1.kill()
        raise

    assert p1.returncode != 0
    assert p2.returncode == 0, f"Successor installer failed:\n{out2}\n{err2}"
    assert mv_finished.exists()
    assert successor_entered.read_text(encoding="utf-8") == "done", (
        "Successor acquired flock BEFORE orphaned live-path mv finished!"
    )

    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    assert not (td_dir / "touchdesigner-sota-mcp").exists(), "Nested TD directory created (12->24)!"
    assert not (av_dir / "creative-av-sota-mcp").exists(), "Nested AV directory created!"
    td_files = sorted(p.relative_to(td_dir).as_posix() for p in td_dir.rglob("*") if p.is_file())
    expected_td_files = sorted(
        p.relative_to(TD_PLUGIN).as_posix() for p in TD_PLUGIN.rglob("*") if p.is_file()
    )
    assert td_files == expected_td_files
    td_mcp = json.loads((td_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert set(td_mcp["mcpServers"].keys()) == {"bridge", "docs"}
    av_files = sorted(p.relative_to(av_dir).as_posix() for p in av_dir.rglob("*") if p.is_file())
    expected_av_files = sorted(
        p.relative_to(AV_PLUGIN).as_posix() for p in AV_PLUGIN.rglob("*") if p.is_file()
    )
    assert av_files == expected_av_files
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")


def test_creative_installer_sigkill_mid_rollback_rm_never_deletes_successor_trees(
    tmp_path: Path,
) -> None:
    """Orphaned rollback rm -rf must touch only detached stage dirs, never successor live trees."""
    fake_home = tmp_path / "sigkill-mid-rm"
    stub_bin_dir = fake_home / ".local" / "bin"
    shim_dir = tmp_path / "rm-shim"
    stub_bin_dir.mkdir(parents=True)
    shim_dir.mkdir(parents=True)
    live_plugins = fake_home / ".gemini" / "config" / "plugins"
    state_file = tmp_path / "agy_state.json"
    rm_log = tmp_path / "rm_calls.log"
    rm_in_flight = tmp_path / "rm_in_flight"
    rm_finished = tmp_path / "rm_finished"
    real_rm = shutil.which("rm") or "/bin/rm"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
state_p = pathlib.Path({str(state_file)!r})
if args == ["--version"]:
    print("1.5.20")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    if os.environ.get("TEST_FAIL_DISABLE") == "1":
        sys.exit(1)
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
    items = [
        {{"name": n, "enabled": state.get(n, True)}}
        for n in ("creative-av-sota-mcp", "touchdesigner-sota-mcp")
    ]
    print(json.dumps(items))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    # Record every rm call and SIGKILL Installer 1 parent mid-stage-cleanup (FD 9 is closed).
    rm_shim = shim_dir / "rm"
    rm_shim.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{rm_log}"\n'
        f'if [[ ! -f "{rm_in_flight}" && "$*" == *".creative-plugins-stage."* ]]; then\n'
        f'  printf "1\\n" > "{rm_in_flight}"\n'
        '  kill -KILL "${PPID}" 2>/dev/null || true\n'
        "  sleep 0.6\n"
        f'  "{real_rm}" "$@"\n'
        "  rc=$?\n"
        f'  printf "1\\n" > "{rm_finished}"\n'
        '  exit "${rc}"\n'
        "fi\n"
        f'exec "{real_rm}" "$@"\n',
        encoding="utf-8",
    )
    rm_shim.chmod(0o755)

    env1 = _isolated_installer_env(
        fake_home,
        prepend_paths=[shim_dir],
        extra_env={"TEST_FAIL_DISABLE": "1"},
    )
    env2 = _isolated_installer_env(fake_home)

    p1 = subprocess.Popen(
        [BASH_BIN, str(CREATIVE_INSTALLER), "--td-variant=official"],
        env=env1,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not rm_in_flight.exists() and time.monotonic() < deadline:
            if p1.poll() is not None:
                break
            time.sleep(0.02)
        assert rm_in_flight.exists(), f"rm shim never fired: rc={p1.poll()}"

        # Launch Successor Installer 2 while Installer 1's orphaned rm -rf is sleeping!
        p2 = subprocess.Popen(
            [BASH_BIN, str(CREATIVE_INSTALLER)],
            env=env2,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        p1.wait(timeout=10)
        out2, err2 = p2.communicate(timeout=20)
        done_deadline = time.monotonic() + 10.0
        while not rm_finished.exists() and time.monotonic() < done_deadline:
            time.sleep(0.05)
    except Exception:
        p1.kill()
        raise

    assert p1.returncode != 0
    assert p2.returncode == 0, f"Successor installer failed:\n{out2}\n{err2}"
    assert rm_finished.exists(), "Orphaned rm never finished"

    # Verify rm NEVER targeted live TD or AV plugin paths directly.
    rm_calls = rm_log.read_text(encoding="utf-8").splitlines()
    assert rm_calls, "Expected at least one stage rm call"
    for call in rm_calls:
        assert ".creative-plugins-stage." in call, f"rm touched non-stage path: {call}"
        assert "/plugins/touchdesigner-sota-mcp" not in call, f"rm touched live TD: {call}"
        assert "/plugins/creative-av-sota-mcp" not in call, f"rm touched live AV: {call}"

    # Verify Successor Installer 2's live TD and AV trees remain 100% intact after orphaned rm ends.
    td_dir = live_plugins / "touchdesigner-sota-mcp"
    av_dir = live_plugins / "creative-av-sota-mcp"
    td_files = sorted(p.relative_to(td_dir).as_posix() for p in td_dir.rglob("*") if p.is_file())
    expected_td_files = sorted(
        p.relative_to(TD_PLUGIN).as_posix() for p in TD_PLUGIN.rglob("*") if p.is_file()
    )
    assert td_files == expected_td_files
    av_files = sorted(p.relative_to(av_dir).as_posix() for p in av_dir.rglob("*") if p.is_file())
    expected_av_files = sorted(
        p.relative_to(AV_PLUGIN).as_posix() for p in AV_PLUGIN.rglob("*") if p.is_file()
    )
    assert av_files == expected_av_files
    _assert_flock_released(live_plugins / ".install-mac-creative-plugins.lock")


def _check_skill_scalar_metadata(skill_path: Path) -> list[str]:
    errors: list[str] = []
    text = skill_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        return [f"{skill_path}: missing or unterminated YAML frontmatter"]
    fm_raw = text[4 : text.index("\n---\n", 4)]
    in_metadata = False
    for lineno, line in enumerate(fm_raw.splitlines(), start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            in_metadata = line.rstrip() == "metadata:"
            continue
        if not in_metadata:
            continue
        if re.match(r"^\s+-\s+", line):
            errors.append(f"{skill_path}:{lineno}: block-list item forbidden in metadata")
        if re.match(r"^\s+[A-Za-z0-9_.-]+\s*:\s*\[", line):
            errors.append(f"{skill_path}:{lineno}: inline YAML list forbidden in metadata")

    fm = yaml.safe_load(fm_raw)
    if not isinstance(fm, dict):
        return [f"{skill_path}: frontmatter must parse as mapping"]
    meta = fm.get("metadata")
    if meta is not None:
        if not isinstance(meta, dict):
            errors.append(f"{skill_path}: metadata must be a YAML mapping")
        else:
            for key, val in meta.items():
                if not isinstance(key, str):
                    errors.append(f"{skill_path}: metadata key {key!r} must be a string")
                if not isinstance(val, (str, int, float, bool)):
                    errors.append(
                        f"{skill_path}: metadata.{key} must be a scalar, got {type(val).__name__}"
                    )
    return errors


def _check_agent_no_retired_view_file(agent_path: Path) -> list[str]:
    text = agent_path.read_text(encoding="utf-8")
    if re.search(r"\bview_file\b", text):
        return [f"{agent_path}: retired tool reference 'view_file' is forbidden"]
    return []


def test_skill_scalar_metadata_and_agent_tool_allowlist_contract(tmp_path: Path) -> None:
    skill_files = sorted((REPO_ROOT / "plugins").glob("*/skills/*/SKILL.md"))
    agents_skills_dir = REPO_ROOT / ".agents" / "skills"
    if agents_skills_dir.is_dir():
        skill_files.extend(sorted(agents_skills_dir.glob("*/SKILL.md")))
    assert len(skill_files) >= 5, f"Expected >=5 plugin SKILL.md files, found {skill_files}"

    errors: list[str] = []
    for skill_path in skill_files:
        errors.extend(_check_skill_scalar_metadata(skill_path))
    assert not errors, "SKILL.md scalar metadata violations:\n" + "\n".join(errors)

    # Verify local-rag-ingest tags are explicitly scalar string (Wave 4 contract).
    rag_fm = _parse_frontmatter(
        REPO_ROOT / "plugins" / "general-research-rag" / "skills" / "local-rag-ingest" / "SKILL.md"
    )
    rag_meta = rag_fm.get("metadata")
    assert isinstance(rag_meta, dict)
    assert isinstance(rag_meta.get("tags"), str)

    # Verify any plugin agent definitions never reference retired view_file.
    agent_files = sorted((REPO_ROOT / "plugins").glob("*/agents/*.md"))
    agent_errors: list[str] = []
    for agent_path in agent_files:
        agent_errors.extend(_check_agent_no_retired_view_file(agent_path))
    assert not agent_errors, "\n".join(agent_errors)

    # Negative self-checks ensure inline lists, block lists, and retired view_file fail closed.
    inline_list_skill = tmp_path / "inline_SKILL.md"
    inline_list_skill.write_text(
        "---\nname: bad-inline\ndescription: test\nmetadata:\n  tags: [a, b]\n---\n",
        encoding="utf-8",
    )
    assert _check_skill_scalar_metadata(inline_list_skill)

    block_list_skill = tmp_path / "block_SKILL.md"
    block_list_skill.write_text(
        "---\nname: bad-block\ndescription: test\nmetadata:\n  tags:\n    - a\n    - b\n---\n",
        encoding="utf-8",
    )
    assert _check_skill_scalar_metadata(block_list_skill)

    scalar_skill = tmp_path / "good_SKILL.md"
    scalar_skill.write_text(
        '---\nname: good\ndescription: test\nmetadata:\n  tags: "a, b"\n---\n',
        encoding="utf-8",
    )
    assert _check_skill_scalar_metadata(scalar_skill) == []

    bad_agent = tmp_path / "bad_agent.md"
    bad_agent.write_text("---\nname: bad\ntools: [view_file]\n---\n", encoding="utf-8")
    assert _check_agent_no_retired_view_file(bad_agent)


def test_adr_0004_wave4_v344_pin_and_historical_tree_context() -> None:
    adr0004 = (ADR_DIR / "ADR-0004.md").read_text(encoding="utf-8")
    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    agy_gov = upstream_cfg["agy_governance"]
    installer_text = (REPO_ROOT / "scripts" / "install-mac-foundation.sh").read_text(
        encoding="utf-8"
    )
    sha_match = re.search(r'AGY_PRACTICE_COMMIT_SHA="([0-9a-f]{40})"', installer_text)
    tree_match = re.search(r'AGY_PRACTICE_TREE_SHA="([0-9a-f]{40})"', installer_text)
    assert sha_match is not None and tree_match is not None
    assert sha_match.group(1) == agy_gov["practice_plugin_commit_sha"]
    assert tree_match.group(1) == agy_gov["practice_plugin_tree_sha"]

    practice_pin = next(line for line in adr0004.splitlines() if "pins `agy-sota-practice`" in line)
    for token in (
        agy_gov["practice_plugin_commit_sha"],
        agy_gov["practice_plugin_tree_sha"],
        "25 tracked files",
        "252,451 bytes",
    ):
        assert token in practice_pin
    for token in (
        "`v3.4.0`",
        "236,494 bytes",
        "1b1c88fc90fb3af69f8089ca76a41b8546f3839f",
        "d1b1335a4f79b0cebdfdb550d59c5566dd9d1bcf",
        "233,121 bytes",
        "6a785bfd982eaf61a1908ca0a19ec1de7149415b",
        "35cc79ab62788ffaa558fd1a2b477c72a44b9fb5",
        "215,206 bytes",
        "3f22f5af97b69112441ba1f5a3ddaa40bcdba561",
        "b93f98268a55fb26132c5e830dc8a94d7d567e37",
        "213,749 bytes",
        "ae9b69a58ef6e3f80e87558934684551986d4885",
        "d0e5556db585d36261610121b4621d2801fca6bf",
        "212,066 bytes",
        "c1a18e7c876a37e34ef5f5e8e4b68a7d6af2edec",
        "73361635a766a0a4bb3d31c44b96fc7af672b740",
        "208,467 bytes",
        "1086d874832ae0d7b17b71b50d74ae2e2c69aad4",
        "ea915833d272dec691087c164e508c207254de82",
        "67e15fd11ed96a2299c246890c8b7d7ce4057cbf",
        "PR 36 updated only `skills/cross-session-handoff/references/dispatch.md`",
        "31fdce49f1c84b53644205316ece7d3830c46435",
        "413471d79464befdff3a51cc9f173d24de7051ed",
        "4ab89fe2015d67833d95c985518345d9e9fda45f",
        "ca5fc44da4c080da7fa405c45ce64b8cc94ab6db",
        "temporary workspace plugin",
        "counts of executed, passed, failed and denied gates remain unmeasured",
        "bash scripts/check.sh",
        "9b895a8799940a0ffe66b3fe284e823c9a7314f7",
        "3fd754d85e0c1d0ce75c5fcadfe6534f886608eb",
        "3598c20d8b8eaa769de737157c81063d2c5e3da6",
        "4f519822c52d8d7516c44c5bcae294be8071124c",
        "5bd255a1fb5b191a13d17d03d6ec5b167bf155a7",
        "56f9a85e4e5b5eb6c396494467047e421db5722d",
        "2cd55fe4392c9a217a976c1e9209a571fd6c3e78",
        "82ed236a0786de4eb0bf9238a1efcc890348f693",
        "9e33fc89088decf41bd3f55b56968aaedb071684",
        "473ddb579eca4b18e92103dac71952992c6ffb4a",
        "29d1891beb90a721f00b83986e23005e196bba49",
        "465bce66e30c8aa100ab7d5cbba64d4b1afd9428",
        "0a489e8763749a6ef4d0338f1000a96bb94e4362",
        "12c298a0f572fe6d82a53c666a9dd033889696a2",
        "be998f79422333e186d1b9971a0d0a93b30a7e8c",
        "ea4a5bcd48a47dfe208bda9b56c95e15bd17d72e",
        "8ce8186626cffb0cb3fb0efab9e5fee970a9fe08",
        "caee4b5b602c2bcf5324f88d903a50588d456bfd",
        "8dd48e1f7aa76c772240265bde335d82c198042939ae67054accf6aeb7c7ee45",
        "7586f385e7de731080add5801233abe629219f4b",
        "Manifest `v3.4.4`",
        "4186c7ae",
        "f9851501",
        "orca mcp env",
        "read_file",
        "`rtk` hygiene parity",
    ):
        assert token in adr0004, f"ADR-0004.md missing Wave 4 verification token: {token}"


def test_creative_installer_refuses_incomplete_home_leak_scan(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    target = tmp_path / "offline-plugins"
    tools = tmp_path / "bin"
    tools.mkdir()
    grep = tools / "grep"
    grep.write_text('#!/bin/sh\n[ "$1" != "-rn" ] || exit 2\nexec /usr/bin/grep "$@"\n')
    grep.chmod(0o755)
    proc = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER), f"--target-dir={target}", "--skip-validate"],
        env={"HOME": str(fake_home), "PATH": f"{tools}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "scan failed" in proc.stderr
    assert not (target / "touchdesigner-sota-mcp").exists()


def test_creative_installer_hermetic_against_untrusted_mise_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Installer tests stay hermetic when host PATH leads with an untrusted mise shim."""
    hostile_shims = tmp_path / "host" / ".local" / "share" / "mise" / "shims"
    hostile_shims.mkdir(parents=True)
    hostile_py = hostile_shims / "python3"
    hostile_py.write_text(
        "#!/usr/bin/env bash\n"
        "printf 'mise ERROR Config files in %s/mise.toml are not trusted.\\n' "
        f"'{REPO_ROOT}' >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    hostile_py.chmod(0o755)

    monkeypatch.setenv("PATH", f"{hostile_shims}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("MISE_TRUSTED_CONFIG_PATHS", "/should/not/be/inherited")

    fake_home = tmp_path / "isolated-home"
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    state_file = tmp_path / "agy_state.json"
    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, pathlib, sys
state_p = pathlib.Path({str(state_file)!r})
args = sys.argv[1:]
state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
if args == ["--version"]:
    print("1.5.20")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    print(json.dumps([
        {{"name": n, "enabled": state.get(n, True)}}
        for n in ("creative-av-sota-mcp", "touchdesigner-sota-mcp")
    ]))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    # 1. Helper isolates MISE_*/XDG_*, drops inherited MISE_TRUSTED_CONFIG_PATHS, strips mise/shims.
    iso_env = _isolated_installer_env(fake_home)
    assert "MISE_TRUSTED_CONFIG_PATHS" not in iso_env
    assert iso_env["MISE_CONFIG_DIR"] == str(fake_home / ".config" / "mise")
    assert iso_env["MISE_DATA_DIR"] == str(fake_home / ".local" / "share" / "mise")
    assert iso_env["XDG_CONFIG_HOME"] == str(fake_home / ".config")
    assert iso_env["MISE_IGNORED_CONFIG_PATHS"] == str(REPO_ROOT)
    assert str(hostile_shims) not in iso_env["PATH"].split(os.pathsep)

    res = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=iso_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Isolated install failed:\n{res.stdout}\n{res.stderr}"

    # 2. Direct installer invocation with hostile mise/shims python3 still skips the broken shim.
    offline_target = tmp_path / "offline-untrusted"
    res_direct = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER), f"--target-dir={offline_target}", "--skip-validate"],
        env={
            "HOME": str(tmp_path / "untrusted-direct-home"),
            "PATH": f"{hostile_shims}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_direct.returncode == 0, (
        f"Direct installer failed to skip untrusted mise python3 shim:\n"
        f"{res_direct.stdout}\n{res_direct.stderr}"
    )
    assert (offline_target / "touchdesigner-sota-mcp" / "mcp_config.json").is_file()
    assert (offline_target / "creative-av-sota-mcp" / "mcp_config.json").is_file()


_SYNTH_LINUX_OTHER_HOME = "/" + "home" + "/otheruser/"
_SYNTH_MACOS_OTHER_HOME = "/" + "Users" + "/otheruser/"
_SYNTH_LINUX_BARE_HOME = "/" + "home" + "/otheruser"
_SYNTH_MACOS_BARE_HOME = "/" + "Users" + "/otheruser"
_SYNTH_LINUX_UNICODE_HOME = "/" + "home" + "/josé"
_SYNTH_MACOS_UNICODE_HOME = "/" + "Users" + "/müller"
_SYNTH_LINUX_CJK_HOME = "/" + "home" + "/用户"


@pytest.mark.parametrize(
    ("case_id", "outer_rel"),
    [
        ("neutral_synthetic_home", ("neutral-root", "work")),
        ("linux_home_alice", ("sim", "home", "alice", "work")),
        ("linux_home_workstation_user", ("sim", "home", "so" + "ta", "work")),
        ("macos_users_alice", ("sim", "Users", "alice", "work")),
        ("linux_home_unicode_user", ("sim", "home", "josé", "work")),
    ],
)
def test_creative_installer_portable_across_neutral_and_home_matching_outer_paths(
    tmp_path: Path, case_id: str, outer_rel: tuple[str, ...]
) -> None:
    """PR #68 P2 #1: creative installer passes under /home/<user> and /Users/<user> roots."""
    fake_home = tmp_path.joinpath(*outer_rel, "fake-home")
    stub_bin_dir = fake_home / ".local" / "bin"
    stub_bin_dir.mkdir(parents=True)
    plugins_dir = fake_home / ".gemini" / "config" / "plugins"
    state_file = tmp_path / f"agy_state_{case_id}.json"

    stub_agy = stub_bin_dir / "agy"
    stub_agy.write_text(
        f"""#!/usr/bin/env python3
import json, pathlib, sys
state_p = pathlib.Path({str(state_file)!r})
args = sys.argv[1:]
state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {{}}
if args == ["--version"]:
    print("1.5.30")
    sys.exit(0)
if args[:2] == ["plugin", "validate"]:
    print(json.dumps({{"valid": True, "findings": []}}))
    sys.exit(0)
if args[:2] == ["plugin", "disable"] and len(args) == 3:
    state[args[2]] = False
    state_p.write_text(json.dumps(state), encoding="utf-8")
    sys.exit(0)
if args[:3] == ["plugin", "list", "--json"]:
    print(json.dumps([
        {{"name": n, "enabled": state.get(n, True)}}
        for n in ("creative-av-sota-mcp", "touchdesigner-sota-mcp")
    ]))
    sys.exit(0)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub_agy.chmod(0o755)

    res = subprocess.run(
        [BASH_BIN, str(CREATIVE_INSTALLER)],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"{case_id} install failed:\n{res.stdout}\n{res.stderr}"
    assert not list(plugins_dir.glob(".creative-plugins-stage.*"))

    td_mcp = json.loads(
        (plugins_dir / "touchdesigner-sota-mcp" / "mcp_config.json").read_text(encoding="utf-8")
    )
    assert td_mcp["mcpServers"]["bridge"]["command"] == str(
        plugins_dir / "touchdesigner-sota-mcp" / "bin" / "launch_td_bridge.sh"
    )
    av_mcp = json.loads(
        (plugins_dir / "creative-av-sota-mcp" / "mcp_config.json").read_text(encoding="utf-8")
    )
    assert av_mcp["mcpServers"]["supercollider"]["command"] == str(
        plugins_dir / "creative-av-sota-mcp" / "bin" / "launch_supercollider_mcp.sh"
    )


@pytest.mark.parametrize(
    ("case_id", "rel_file", "mode", "payload", "extra_args"),
    [
        (
            "linux_otheruser_in_td_readme",
            "plugins/touchdesigner-sota-mcp/README.md",
            "append",
            f"\nLeaked path: {_SYNTH_LINUX_OTHER_HOME}workspace\n",
            [],
        ),
        (
            "macos_otheruser_in_av_launcher",
            "plugins/creative-av-sota-mcp/bin/launch_ffmpeg_mcp.sh",
            "append",
            f"\n# leaked: {_SYNTH_MACOS_OTHER_HOME}tools\n",
            [],
        ),
        (
            "linux_otheruser_in_td_template",
            "plugins/touchdesigner-sota-mcp/mcp_config.json.template",
            "json_env",
            _SYNTH_LINUX_OTHER_HOME + "bin",
            [],
        ),
        (
            "macos_otheruser_in_av_template",
            "plugins/creative-av-sota-mcp/mcp_config.json.template",
            "json_env",
            _SYNTH_MACOS_OTHER_HOME + "bin",
            [],
        ),
        (
            "workstation_user_no_trailing_slash",
            "plugins/touchdesigner-sota-mcp/README.md",
            "append",
            f"\nHOME={LINUX_HOME_LEAK}\n",
            [],
        ),
        (
            "json_unicode_escaped_linux_home_in_template",
            "plugins/touchdesigner-sota-mcp/mcp_config.json.template",
            "raw_json_env",
            r"\u002f" + "home" + r"\u002fotheruser\u002fbin",
            [],
        ),
        (
            "json_unicode_escaped_macos_users_in_official_variant",
            "plugins/touchdesigner-sota-mcp/variants/mcp_config.official_tdmcp.json",
            "raw_json_env",
            r"\u002f" + "Users" + r"\u002fotheruser\u002fbin",
            ["--td-variant=official"],
        ),
        (
            "bare_linux_otheruser_in_td_readme",
            "plugins/touchdesigner-sota-mcp/README.md",
            "append",
            f"\nHOME={_SYNTH_LINUX_BARE_HOME}\n",
            [],
        ),
        (
            "bare_macos_otheruser_quoted_in_av_launcher",
            "plugins/creative-av-sota-mcp/bin/launch_ffmpeg_mcp.sh",
            "append",
            f'\n# export HOME="{_SYNTH_MACOS_BARE_HOME}"\n',
            [],
        ),
        (
            "non_ascii_linux_bare_in_td_readme",
            "plugins/touchdesigner-sota-mcp/README.md",
            "append",
            f"\nHOME={_SYNTH_LINUX_UNICODE_HOME}\n",
            [],
        ),
        (
            "non_ascii_macos_slash_in_av_launcher",
            "plugins/creative-av-sota-mcp/bin/launch_ffmpeg_mcp.sh",
            "append",
            f"\n# {_SYNTH_MACOS_UNICODE_HOME}/tools\n",
            [],
        ),
        (
            "cjk_linux_bare_in_td_readme",
            "plugins/touchdesigner-sota-mcp/README.md",
            "append",
            f"\nHOME={_SYNTH_LINUX_CJK_HOME}\n",
            [],
        ),
        (
            "json_unicode_escaped_bare_linux_otheruser",
            "plugins/touchdesigner-sota-mcp/mcp_config.json.template",
            "raw_json_env",
            r"\u002f" + "home" + r"\u002fotheruser",
            [],
        ),
        (
            "json_unicode_escaped_bare_macos_otheruser",
            "plugins/creative-av-sota-mcp/mcp_config.json.template",
            "raw_json_env",
            r"\u002f" + "Users" + r"\u002fotheruser",
            [],
        ),
        (
            "json_unicode_escaped_non_ascii_linux_bare",
            "plugins/touchdesigner-sota-mcp/mcp_config.json.template",
            "raw_json_env",
            r"\u002f" + "home" + r"\u002fjos\u00e9",
            [],
        ),
        (
            "json_unicode_escaped_non_ascii_macos_slash",
            "plugins/touchdesigner-sota-mcp/variants/mcp_config.official_tdmcp.json",
            "raw_json_env",
            r"\u002f" + "Users" + r"\u002fm\u00fcller\u002fbin",
            ["--td-variant=official"],
        ),
        (
            "json_bare_non_ascii_linux_value",
            "plugins/creative-av-sota-mcp/mcp_config.json.template",
            "json_env",
            _SYNTH_LINUX_UNICODE_HOME,
            [],
        ),
    ],
)
def test_creative_installer_fails_closed_on_hardcoded_user_home_leaks(
    tmp_path: Path,
    case_id: str,
    rel_file: str,
    mode: str,
    payload: str,
    extra_args: list[str],
) -> None:
    """Negative control: fail closed on unredacted /home/<user>/ or /Users/<user>/ leaks."""
    repo_copy = tmp_path / f"repo_{case_id}"
    (repo_copy / "scripts").mkdir(parents=True)
    installer_copy = repo_copy / "scripts" / "install-mac-creative-plugins.sh"
    shutil.copy2(CREATIVE_INSTALLER, installer_copy)
    installer_copy.chmod(0o755)
    shutil.copytree(TD_PLUGIN, repo_copy / "plugins" / "touchdesigner-sota-mcp")
    shutil.copytree(AV_PLUGIN, repo_copy / "plugins" / "creative-av-sota-mcp")

    leaked_file = repo_copy / rel_file
    if mode == "append":
        leaked_file.write_text(leaked_file.read_text(encoding="utf-8") + payload, encoding="utf-8")
    elif mode == "json_env":
        doc = json.loads(leaked_file.read_text(encoding="utf-8"))
        first_srv = next(iter(doc["mcpServers"].values()))
        first_srv.setdefault("env", {})["LEAKED_PATH"] = payload
        leaked_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    elif mode == "raw_json_env":
        text = leaked_file.read_text(encoding="utf-8")
        needle = '"mcpServers": {'
        assert needle in text
        injected = f'{needle}\n    "leak_probe": {{"command": "{payload}"}},'
        leaked_file.write_text(text.replace(needle, injected, 1), encoding="utf-8")
    else:
        raise AssertionError(f"Unsupported mode: {mode}")

    fake_home = tmp_path / f"home_{case_id}"
    fake_home.mkdir()
    offline_target = tmp_path / f"target_{case_id}"
    res = subprocess.run(
        [
            BASH_BIN,
            str(installer_copy),
            f"--target-dir={offline_target}",
            "--skip-validate",
            *extra_args,
        ],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0, (
        f"{case_id}: installer unexpectedly succeeded with leaked home path:\n"
        f"{res.stdout}\n{res.stderr}"
    )
    assert "home path detected" in res.stderr.lower(), (
        f"{case_id}: expected home-leak error message, got stderr={res.stderr!r}"
    )
    assert not (offline_target / "touchdesigner-sota-mcp").exists()
    assert not (offline_target / "creative-av-sota-mcp").exists()
    assert not list(offline_target.glob(".creative-plugins-stage.*"))


def test_creative_installer_allows_non_leak_urls_and_placeholders(tmp_path: Path) -> None:
    """Positive control: harmless URLs, Homebrew paths, and placeholders do not false-fail."""
    repo_copy = tmp_path / "repo_non_leak"
    (repo_copy / "scripts").mkdir(parents=True)
    installer_copy = repo_copy / "scripts" / "install-mac-creative-plugins.sh"
    shutil.copy2(CREATIVE_INSTALLER, installer_copy)
    installer_copy.chmod(0o755)
    shutil.copytree(TD_PLUGIN, repo_copy / "plugins" / "touchdesigner-sota-mcp")
    shutil.copytree(AV_PLUGIN, repo_copy / "plugins" / "creative-av-sota-mcp")

    readme = repo_copy / "plugins" / "touchdesigner-sota-mcp" / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8")
        + "\nDocs: https://example.com/users/octocat https://example.com/home/about "
        + "/opt/homebrew/bin/node /home/<user> /Users/<name> /home/$USER /home/${USER} /home/..\n",
        encoding="utf-8",
    )
    tpl = repo_copy / "plugins" / "touchdesigner-sota-mcp" / "mcp_config.json.template"
    doc = json.loads(tpl.read_text(encoding="utf-8"))
    first_srv = next(iter(doc["mcpServers"].values()))
    first_srv.setdefault("env", {}).update(
        {
            "DOC_URL": "https://example.com/users/octocat",
            "HOME_PLACEHOLDER": "/home/<user>",
            "HOME_ENV_TEMPLATE": "/home/$USER",
            "BREW_BIN": "/opt/homebrew/bin/node",
        }
    )
    tpl.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

    fake_home = tmp_path / "home_non_leak"
    fake_home.mkdir()
    offline_target = tmp_path / "target_non_leak"
    res = subprocess.run(
        [
            BASH_BIN,
            str(installer_copy),
            f"--target-dir={offline_target}",
            "--skip-validate",
        ],
        env=_isolated_installer_env(fake_home),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Non-leak fixture falsely failed:\n{res.stdout}\n{res.stderr}"
    assert (offline_target / "touchdesigner-sota-mcp" / "mcp_config.json").is_file()
    assert (offline_target / "creative-av-sota-mcp" / "mcp_config.json").is_file()


BLUEPRINT_ARCH_REPLACE_SHA256 = "4a757ca17a0975231610c1bd33421d7c22bc349f47f24373ac7e873bb519f55e"
EXPECTED_MADR4_HEADINGS: list[str] = [
    "## Context and Problem Statement",
    "## Decision Drivers",
    "## Considered Options",
    "## Decision Outcome",
    "### Consequences",
    "### Confirmation",
    "## Pros and Cons of the Options",
    "## More Information",
]
_AMENDMENT_DATE_RE = re.compile(r"\*\*Date:\*\*\s+`\d{4}-\d{2}-\d{2}`")


def _extract_markdown_headings(markdown_text: str) -> list[str]:
    """Extract level-2 and level-3 headings outside fenced code blocks in document order."""
    stripped = re.sub(r"```.*?```", "", markdown_text, flags=re.DOTALL)
    return [line.strip() for line in stripped.splitlines() if line.startswith(("## ", "### "))]


def _validate_madr4_adr_structure(markdown_text: str, *, adr_label: str) -> list[str]:
    """Validate canonical MADR 4.0.0 heading order, Actual-vs-Planned, and amendment markers."""
    errors: list[str] = []
    headings = _extract_markdown_headings(markdown_text)

    missing_headings = [h for h in EXPECTED_MADR4_HEADINGS if h not in headings]
    if missing_headings:
        errors.append(f"{adr_label}: missing required MADR 4.0.0 heading(s): {missing_headings}")

    unexpected_headings = [h for h in headings if h not in EXPECTED_MADR4_HEADINGS]
    if unexpected_headings:
        errors.append(f"{adr_label}: unexpected or legacy heading(s): {unexpected_headings}")

    if len(headings) != len(set(headings)):
        errors.append(f"{adr_label}: duplicate MADR 4.0.0 heading(s) in {headings}")

    if "## Considered Options" in headings:
        co_idx = headings.index("## Considered Options")
        if co_idx + 1 < len(headings) and headings[co_idx + 1].startswith("### "):
            orphan = headings[co_idx + 1]
            errors.append(f"{adr_label}: orphaned subheading {orphan!r} under Considered Options")

    if not missing_headings and not unexpected_headings and headings != EXPECTED_MADR4_HEADINGS:
        errors.append(
            f"{adr_label}: MADR 4.0.0 heading order mismatch: "
            f"got {headings}, expected {EXPECTED_MADR4_HEADINGS}"
        )

    for marker in (
        "https://github.com/adr/madr/tree/4.0.0/template",
        "ARCH-REPLACE-2026-12-12",
        BLUEPRINT_ARCH_REPLACE_SHA256,
        "Actual Current State (Observed)",
        "Planned Target (Unshipped)",
        "**Evidence:**",
        "**Consequence:**",
        "**Revisit condition:**",
    ):
        if marker not in markdown_text:
            errors.append(f"{adr_label}: missing required MADR 4.0.0 marker {marker!r}")

    if not _AMENDMENT_DATE_RE.search(markdown_text):
        errors.append(f"{adr_label}: missing dated amendment marker '**Date:** `YYYY-MM-DD`'")

    outcome_marker = "\n## Decision Outcome\n"
    conseq_marker = "\n### Consequences\n"
    if outcome_marker in markdown_text and conseq_marker in markdown_text:
        outcome_start = markdown_text.index(outcome_marker)
        conseq_start = markdown_text.index(conseq_marker)
        if outcome_start < conseq_start:
            outcome_body = markdown_text[outcome_start:conseq_start]
            actual_pos = outcome_body.find("Actual Current State (Observed)")
            planned_pos = outcome_body.find("Planned Target (Unshipped)")
            if actual_pos == -1 or planned_pos == -1:
                errors.append(
                    f"{adr_label}: Actual Current State (Observed) and Planned Target (Unshipped) "
                    "must appear inside ## Decision Outcome"
                )
            elif actual_pos > planned_pos:
                errors.append(
                    f"{adr_label}: Actual Current State (Observed) must precede "
                    "Planned Target (Unshipped)"
                )

    pros_marker = "\n## Pros and Cons of the Options\n"
    more_marker = "\n## More Information\n"
    if pros_marker in markdown_text and more_marker in markdown_text:
        pros_start = markdown_text.index(pros_marker)
        more_start = markdown_text.index(more_marker)
        if pros_start < more_start:
            pros_body = markdown_text[pros_start:more_start]
            if "Good, because" not in pros_body or "Bad, because" not in pros_body:
                errors.append(
                    f"{adr_label}: ## Pros and Cons of the Options must include both "
                    "'Good, because' and 'Bad, because' evaluations"
                )

    return errors


def _creative_shell_script_count(manifest: Mapping[str, Any]) -> int:
    """Count creative Layer-M4 shell scripts recorded in MAC_SOTA_CONVERGENCE_MANIFEST.json."""
    creative_prefixes = (
        "plugins/touchdesigner-sota-mcp/bin/",
        "plugins/creative-av-sota-mcp/bin/",
    )
    return sum(
        1
        for entry in manifest.get("shell_scripts", [])
        if isinstance(entry, Mapping)
        and (
            str(entry.get("path", "")) == "scripts/install-mac-creative-plugins.sh"
            or str(entry.get("path", "")).startswith(creative_prefixes)
        )
    )


def _collected_creative_installer_test_names(test_source: str) -> set[str]:
    """Extract creative-installer test function names from this module's AST."""
    tree = ast.parse(test_source)
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_creative_installer_")
    }


def _validate_adr_semantic_pin_and_count_parity(
    *,
    adr_texts: Mapping[str, str],
    catalog_text: str,
    upstream_cfg: Mapping[str, Any],
    manifest: Mapping[str, Any],
    creative_installer_text: str,
    xerj_scopes: Mapping[str, str],
    creative_test_names: set[str],
) -> list[str]:
    """Derive ADR pins, counts, scopes, ports, and LC_ALL=C invariants from governing sources."""
    errors: list[str] = []

    pins = upstream_cfg.get("pins", {})
    rules = upstream_cfg.get("rules", {})
    agy_gov = upstream_cfg.get("agy_governance", {})

    gov_repo = str(agy_gov.get("repo", ""))
    gov_commit = str(agy_gov.get("governance_commit_sha", ""))
    gov_short = str(agy_gov.get("governance_short_sha", ""))
    gov_root_tree = str(agy_gov.get("governance_root_tree_sha", ""))
    gov_manifest_sha = str(agy_gov.get("manifest_file_sha256", ""))
    gov_root_seal = str(agy_gov.get("canonical_root_seal_sha256", ""))
    plugin_commit = str(agy_gov.get("practice_plugin_commit_sha", ""))
    plugin_tree = str(agy_gov.get("practice_plugin_tree_sha", ""))
    gov_commit_url = f"https://github.com/{gov_repo}/commit/{gov_commit}"

    # 1. Manifest-derived ADR counts in CATALOG.md
    adr_total = int(manifest.get("adr_count", 0))
    adr_accepted = int(manifest.get("accepted_adr_count", 0))
    expected_catalog_count = f"`{adr_accepted}/{adr_total}` Accepted"
    if expected_catalog_count not in catalog_text:
        errors.append(f"CATALOG.md missing derived accepted ADR count {expected_catalog_count!r}")
    for token in (gov_short, gov_root_tree[:8], gov_manifest_sha, gov_root_seal, plugin_tree[:8]):
        if token not in catalog_text:
            errors.append(f"CATALOG.md missing derived AGY governance token {token!r}")

    # 2. ADR-0001: derived broker-port invariant, XERJ scope, AGY pin, and host-receipt separation
    adr1 = adr_texts["ADR-0001.md"]
    mac_broker_ports = int(rules.get("mac_broker_ports", -1))
    if f"MAC_BROKER_PORTS={mac_broker_ports}" not in adr1:
        errors.append(f"ADR-0001.md missing derived MAC_BROKER_PORTS={mac_broker_ports}")
    for port in rules.get("forbidden_broker_ports", []):
        if str(port) not in adr1:
            errors.append(f"ADR-0001.md missing derived forbidden broker port {port}")
    mac_scope = xerj_scopes["mac-sota-ecosystem"]
    for tok in (
        "4-Part Rule Traceability Invariant",
        "Delete-to-Add Replacement & Rollback Proof",
        "Dated Local Mac Host Receipt",
        "verified outside portable CI",
        mac_scope,
        gov_short,
        gov_manifest_sha,
        gov_root_seal,
    ):
        if tok not in adr1:
            errors.append(f"ADR-0001.md missing derived semantic token {tok!r}")

    # 3. ADR-0002: derived UPSTREAM_MAP pin count, upstream repos/versions, and AGY commit
    adr2 = adr_texts["ADR-0002.md"]
    pin_count = len(pins)
    for count_tok in (f"`{pin_count}` pins", f"`{pin_count}`-pin parity"):
        if count_tok not in adr2:
            errors.append(f"ADR-0002.md missing derived UPSTREAM_MAP pin count token {count_tok!r}")
    for pin_key in ("mise", "uv", "osv-scanner", "trivy", "zizmor", "zensical"):
        pin = pins[pin_key]
        repo_url = f"https://github.com/{pin['repo']}"
        ver = str(pin["version"])
        if repo_url not in adr2:
            errors.append(f"ADR-0002.md missing derived upstream URL {repo_url!r} for {pin_key}")
        if f"`{ver}`" not in adr2:
            errors.append(f"ADR-0002.md missing derived version `{ver}` for {pin_key}")
    for tok in (
        "4-Part Rule Traceability Proof Path",
        gov_commit_url,
        gov_root_tree,
        gov_manifest_sha,
        gov_root_seal,
        plugin_commit,
        plugin_tree,
        "Repeatable Counterexample Test",
        "Native Passing Check",
        "Tested / Reproducible Rollback Path",
        "interactive `Gemini CLI`",
        "headless `Hermes`",
        "**`Orca`**",
    ):
        if tok not in adr2:
            errors.append(f"ADR-0002.md missing derived semantic token {tok!r}")

    # 4. ADR-0003: derived XERJ repo scopes from scripts/xerj_scope_guard.py
    adr3 = adr_texts["ADR-0003.md"]
    for scope_val in xerj_scopes.values():
        if scope_val not in adr3:
            errors.append(f"ADR-0003.md missing derived XERJ scope {scope_val!r}")
    for tok in (
        "--validate-prefix",
        "Delete-to-Add",
        "scripts/xerj_scope_guard.py --check-repo",
        "--no-graph",
        "read-only",
    ):
        if tok not in adr3:
            errors.append(f"ADR-0003.md missing required semantic token {tok!r}")

    # 5. ADR-0006: derived creative script count, M4 pins, collected tests, and LC_ALL=C guard
    adr6 = adr_texts["ADR-0006.md"]
    creative_scripts = _creative_shell_script_count(manifest)
    expected_script_tok = f"all `{creative_scripts}` creative shell scripts"
    if expected_script_tok not in adr6:
        errors.append(
            f"ADR-0006.md missing derived creative shell script count {expected_script_tok!r}"
        )
    for m4_pin in (
        "8beeeaaat/touchdesigner-mcp",
        "@bottobot/td-mcp",
        "supercollider-mcp",
        "threejs-devtools-mcp",
        "ffmpeg-mcp-lite",
        "mcp-for-blender",
        "ableton-mcp",
    ):
        ver = str(pins[m4_pin]["version"])
        if ver not in adr6:
            errors.append(f"ADR-0006.md missing derived M4 pin version {ver!r} for {m4_pin}")
    lc_all_guard = "LC_ALL=C grep -rn -i -E"
    if lc_all_guard not in creative_installer_text:
        errors.append(
            f"scripts/install-mac-creative-plugins.sh missing forced locale guard {lc_all_guard!r}"
        )
    if lc_all_guard not in adr6:
        errors.append(f"ADR-0006.md missing forced locale guard documentation {lc_all_guard!r}")
    required_creative_tests = {
        "test_creative_installer_portable_across_neutral_and_home_matching_outer_paths",
        "test_creative_installer_fails_closed_on_hardcoded_user_home_leaks",
        "test_creative_installer_allows_non_leak_urls_and_placeholders",
    }
    missing_creative_tests = sorted(required_creative_tests - creative_test_names)
    if missing_creative_tests:
        errors.append(
            f"tests/test_creative_plugins_and_adrs.py missing creative controls: "
            f"{missing_creative_tests}"
        )
    for tok in (
        "scripts/install-mac-creative-plugins.sh",
        "/home/<user>",
        "/Users/<user>",
        "basetemp",
        "non-ASCII",
        "JSON-escaped",
    ):
        if tok not in adr6:
            errors.append(f"ADR-0006.md missing required semantic token {tok!r}")

    # 6. ADR-0007: derived Orca/XERJ pins, forbidden broker ports, and AGY governance commit
    adr7 = adr_texts["ADR-0007.md"]
    for pin_key in ("orca", "xerj"):
        pin = pins[pin_key]
        repo_url = f"https://github.com/{pin['repo']}"
        ver = str(pin["version"])
        if repo_url not in adr7:
            errors.append(f"ADR-0007.md missing derived upstream URL {repo_url!r} for {pin_key}")
        if ver not in adr7:
            errors.append(f"ADR-0007.md missing derived version {ver!r} for {pin_key}")
    for port in rules.get("forbidden_broker_ports", []):
        if str(port) not in adr7:
            errors.append(f"ADR-0007.md missing derived forbidden broker port {port}")
    for tok in (
        "4-Part Rule Traceability Proof Path",
        "https://github.com/stablyai/orca/releases/tag/v1.4.295",
        "https://github.com/tailscale/tailscale",
        gov_commit_url,
        "Repeatable Counterexample Test",
        "Native Passing Check",
        "Tested / Reproducible Rollback Path",
        "interactive `Gemini CLI`",
        "headless `Hermes`",
        "**`Orca`**",
    ):
        if tok not in adr7:
            errors.append(f"ADR-0007.md missing derived semantic token {tok!r}")

    return errors


def test_item420_madr4_replacement_adrs_structure_and_pin_parity() -> None:
    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    manifest = json.loads(
        (REPO_ROOT / "MAC_SOTA_CONVERGENCE_MANIFEST.json").read_text(encoding="utf-8")
    )
    agy_gov = upstream_cfg["agy_governance"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    gov_root_tree = agy_gov["governance_root_tree_sha"]
    gov_manifest_sha = agy_gov["manifest_file_sha256"]
    gov_root_seal = agy_gov["canonical_root_seal_sha256"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    plugin_tree = agy_gov["practice_plugin_tree_sha"]

    for adr_name, specific_tokens in (
        (
            "ADR-0004.md",
            (
                "ASTRA-SOTA-ORCHESTRATOR",
                "9 Mac + 12 WSL",
                "OTEL_METRICS_EXPORTER=none",
                "WINDOWS_HOST_VERSION",
                "5-Question Zero-Self-Invention Gate",
                gov_commit,
                gov_root_tree,
                gov_manifest_sha,
                gov_root_seal,
                plugin_commit,
                plugin_tree,
            ),
        ),
        (
            "ADR-0005.md",
            (
                "Harbor == RETIRED_REMOVED",
                "evals/sota_mac_genai_eval.py",
                "64-character MCP prefix",
                "<= 3",
                "Permanently added",
                "authenticity of host",
                gov_short,
                gov_root_tree[:8],
                plugin_tree[:8],
            ),
        ),
        (
            "ADR-0008.md",
            (
                "127.0.0.1:2719",
                "precheck_guard",
                "deadman",
                "Zero Unversioned Bot-Home Code Monoliths",
                gov_commit,
                gov_root_tree,
                gov_manifest_sha,
                gov_root_seal,
                plugin_commit,
                plugin_tree,
            ),
        ),
    ):
        text = (ADR_DIR / adr_name).read_text(encoding="utf-8")
        assert _validate_madr4_adr_structure(text, adr_label=adr_name) == []
        for tok in specific_tokens:
            assert tok in text, f"{adr_name} missing required Item 420/437 token: {tok}"

    catalog_text = CATALOG_MD.read_text(encoding="utf-8")
    adr_total = int(manifest["adr_count"])
    adr_accepted = int(manifest["accepted_adr_count"])
    for token in (
        "https://github.com/adr/madr/tree/4.0.0/template",
        "ARCH-REPLACE-2026-12-12",
        BLUEPRINT_ARCH_REPLACE_SHA256,
        f"`{adr_accepted}/{adr_total}` Accepted",
        f"`{adr_total}/{adr_total}` Full MADR 4.0.0 (`0` Legacy Format)",
        "`0` `ADR-0009`",
        "Actual Current State (Observed)",
        "Planned Target (Unshipped)",
        gov_short,
        gov_manifest_sha,
        gov_root_seal,
    ):
        assert token in catalog_text, f"CATALOG.md missing expected token: {token}"


def test_item432_all_eight_adrs_full_madr4_and_semantic_parity() -> None:
    """Assert 8/8 Mac ADRs satisfy full MADR 4.0.0 & derived UPSTREAM_MAP/manifest parity."""
    catalog_text = CATALOG_MD.read_text(encoding="utf-8")
    adr_texts: dict[str, str] = {}
    for adr_id in EXPECTED_ADR_IDS:
        adr_path = ADR_DIR / f"{adr_id}.md"
        text = adr_path.read_text(encoding="utf-8")
        adr_texts[adr_path.name] = text
        errors = _validate_madr4_adr_structure(text, adr_label=adr_path.name)
        assert errors == [], f"{adr_path.name} failed MADR 4.0.0 contract: {errors}"
        assert "\n## Decision\n" not in text, f"{adr_path.name} retains legacy '## Decision'"
        assert "**Date:** `2026-12-12`" in text, f"{adr_path.name} missing 2026-12-12 Date block"
        row_match = re.search(
            rf"^\|\s*\[{re.escape(adr_id)}\]\({re.escape(adr_id)}\.md\)\s*\|[^\n]*\|\s*`2026-12-12`\s*\|",
            catalog_text,
            flags=re.MULTILINE,
        )
        assert row_match is not None, f"CATALOG.md row for {adr_id} missing 2026-12-12 date"

    # All 5 converted legacy ADRs explicitly separate format conversion from semantic amendments.
    for converted_id in ("ADR-0001", "ADR-0002", "ADR-0003", "ADR-0006", "ADR-0007"):
        converted_text = adr_texts[f"{converted_id}.md"]
        assert "Format Conversion Note (`2026-12-12`" in converted_text, (
            f"{converted_id}.md missing explicit Format Conversion Note"
        )

    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    manifest = json.loads(
        (REPO_ROOT / "MAC_SOTA_CONVERGENCE_MANIFEST.json").read_text(encoding="utf-8")
    )
    creative_installer_text = CREATIVE_INSTALLER.read_text(encoding="utf-8")
    creative_test_names = _collected_creative_installer_test_names(
        Path(__file__).read_text(encoding="utf-8")
    )
    parity_errors = _validate_adr_semantic_pin_and_count_parity(
        adr_texts=adr_texts,
        catalog_text=catalog_text,
        upstream_cfg=upstream_cfg,
        manifest=manifest,
        creative_installer_text=creative_installer_text,
        xerj_scopes=xerj_scope_guard.PINNED_REPO_SCOPES,
        creative_test_names=creative_test_names,
    )
    assert parity_errors == [], f"Derived ADR semantic parity failed: {parity_errors}"


def _mutate_upstream_pin_version(
    upstream_cfg: dict[str, Any], pin_key: str, new_version: str
) -> None:
    upstream_cfg["pins"][pin_key]["version"] = new_version


def _mutate_add_synthetic_pin(upstream_cfg: dict[str, Any]) -> None:
    upstream_cfg["pins"]["synthetic-extra-pin"] = {
        "layer": "M0",
        "repo": "example/synthetic-extra-pin",
        "version": "1.0.0",
        "license": "MIT",
    }


def _mutate_add_forbidden_port(upstream_cfg: dict[str, Any]) -> None:
    upstream_cfg["rules"]["forbidden_broker_ports"] = [
        *upstream_cfg["rules"]["forbidden_broker_ports"],
        9999,
    ]


def _mutate_agy_gov_commit(upstream_cfg: dict[str, Any]) -> None:
    upstream_cfg["agy_governance"]["governance_commit_sha"] = "f" * 40
    upstream_cfg["agy_governance"]["governance_short_sha"] = "ffffffff"


def _mutate_add_creative_script(manifest: dict[str, Any]) -> None:
    manifest["shell_scripts"] = [
        *manifest["shell_scripts"],
        {"path": "plugins/creative-av-sota-mcp/bin/launch_synthetic.sh", "sha256": "0" * 64},
    ]


def _mutate_accepted_adr_count(manifest: dict[str, Any]) -> None:
    manifest["accepted_adr_count"] = int(manifest["accepted_adr_count"]) - 1


@pytest.mark.parametrize(
    ("case_id", "target", "mutator", "expected_fragment"),
    [
        (
            "upstream_mise_version_drift",
            "upstream",
            lambda cfg: _mutate_upstream_pin_version(cfg, "mise", "2026.12.99"),
            "ADR-0002.md missing derived version `2026.12.99` for mise",
        ),
        (
            "upstream_orca_version_drift",
            "upstream",
            lambda cfg: _mutate_upstream_pin_version(cfg, "orca", "1.4.999"),
            "ADR-0007.md missing derived version '1.4.999' for orca",
        ),
        (
            "upstream_pin_count_drift",
            "upstream",
            _mutate_add_synthetic_pin,
            "ADR-0002.md missing derived UPSTREAM_MAP pin count token",
        ),
        (
            "forbidden_broker_ports_drift",
            "upstream",
            _mutate_add_forbidden_port,
            "missing derived forbidden broker port 9999",
        ),
        (
            "agy_governance_commit_drift",
            "upstream",
            _mutate_agy_gov_commit,
            "ADR-0002.md missing derived semantic token",
        ),
        (
            "manifest_creative_shell_script_count_drift",
            "manifest",
            _mutate_add_creative_script,
            "ADR-0006.md missing derived creative shell script count",
        ),
        (
            "manifest_accepted_adr_count_drift",
            "manifest",
            _mutate_accepted_adr_count,
            "CATALOG.md missing derived accepted ADR count",
        ),
        (
            "creative_installer_lc_all_c_removed",
            "installer",
            lambda txt: txt.replace("LC_ALL=C grep -rn -i -E", "grep -rn -i -E"),
            "missing forced locale guard 'LC_ALL=C grep -rn -i -E'",
        ),
    ],
)
def test_item437_adr_semantic_pin_and_count_drift_counterexamples(
    case_id: str,
    target: str,
    mutator: Callable[[Any], Any],
    expected_fragment: str,
) -> None:
    """PR #71 P2 negative control: mutating any governing count/pin/locale guard fails closed."""
    adr_texts = {
        f"{adr_id}.md": (ADR_DIR / f"{adr_id}.md").read_text(encoding="utf-8")
        for adr_id in EXPECTED_ADR_IDS
    }
    catalog_text = CATALOG_MD.read_text(encoding="utf-8")
    upstream_cfg = copy.deepcopy(
        tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    )
    manifest = copy.deepcopy(
        json.loads((REPO_ROOT / "MAC_SOTA_CONVERGENCE_MANIFEST.json").read_text(encoding="utf-8"))
    )
    installer_text = CREATIVE_INSTALLER.read_text(encoding="utf-8")
    creative_tests = _collected_creative_installer_test_names(
        Path(__file__).read_text(encoding="utf-8")
    )

    assert (
        _validate_adr_semantic_pin_and_count_parity(
            adr_texts=adr_texts,
            catalog_text=catalog_text,
            upstream_cfg=upstream_cfg,
            manifest=manifest,
            creative_installer_text=installer_text,
            xerj_scopes=xerj_scope_guard.PINNED_REPO_SCOPES,
            creative_test_names=creative_tests,
        )
        == []
    )

    if target == "upstream":
        mutator(upstream_cfg)
    elif target == "manifest":
        mutator(manifest)
    elif target == "installer":
        mutated_installer = mutator(installer_text)
        assert mutated_installer != installer_text, f"{case_id}: mutation was a no-op"
        installer_text = mutated_installer
    else:
        raise AssertionError(f"Unsupported mutation target: {target}")

    errors = _validate_adr_semantic_pin_and_count_parity(
        adr_texts=adr_texts,
        catalog_text=catalog_text,
        upstream_cfg=upstream_cfg,
        manifest=manifest,
        creative_installer_text=installer_text,
        xerj_scopes=xerj_scope_guard.PINNED_REPO_SCOPES,
        creative_test_names=creative_tests,
    )
    assert errors, f"{case_id}: derived parity validator failed to reject drift"
    assert any(expected_fragment in err for err in errors), (
        f"{case_id}: expected {expected_fragment!r} in errors, got {errors}"
    )


def test_creative_installer_preserves_forced_lc_all_c_non_ascii_rejection(tmp_path: Path) -> None:
    """PR #71 review 6314193542: forced LC_ALL=C keeps non-ASCII home-leak rejection intact."""
    installer_src = CREATIVE_INSTALLER.read_text(encoding="utf-8")
    assert "LC_ALL=C grep -rn -i -E" in installer_src

    repo_copy = tmp_path / "repo_lc_all_c"
    (repo_copy / "scripts").mkdir(parents=True)
    installer_copy = repo_copy / "scripts" / "install-mac-creative-plugins.sh"
    shutil.copy2(CREATIVE_INSTALLER, installer_copy)
    installer_copy.chmod(0o755)
    shutil.copytree(TD_PLUGIN, repo_copy / "plugins" / "touchdesigner-sota-mcp")
    shutil.copytree(AV_PLUGIN, repo_copy / "plugins" / "creative-av-sota-mcp")

    readme = repo_copy / "plugins" / "touchdesigner-sota-mcp" / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8") + f"\nHOME={_SYNTH_LINUX_UNICODE_HOME}\n",
        encoding="utf-8",
    )

    fake_home = tmp_path / "home_lc_all_c"
    fake_home.mkdir()
    offline_target = tmp_path / "target_lc_all_c"

    for outer_locale in ("C", "en_US.UTF-8"):
        env = _isolated_installer_env(fake_home)
        env["LC_ALL"] = outer_locale
        env["LANG"] = outer_locale
        res = subprocess.run(
            [
                BASH_BIN,
                str(installer_copy),
                f"--target-dir={offline_target}",
                "--skip-validate",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, (
            f"outer LC_ALL={outer_locale}: installer failed to reject non-ASCII home leak"
        )
        assert "home path detected" in res.stderr.lower()


@pytest.mark.parametrize(
    ("case_id", "adr_name", "mutate", "expected_fragment"),
    [
        (
            "missing_decision_drivers",
            "ADR-0001.md",
            lambda s: s.replace("\n## Decision Drivers\n", "\n"),
            "missing required MADR 4.0.0 heading(s)",
        ),
        (
            "missing_pros_and_cons",
            "ADR-0006.md",
            lambda s: s.replace("\n## Pros and Cons of the Options\n", "\n"),
            "## Pros and Cons of the Options",
        ),
        (
            "missing_more_information",
            "ADR-0002.md",
            lambda s: s.replace("\n## More Information\n", "\n"),
            "## More Information",
        ),
        (
            "out_of_order_considered_options_after_outcome",
            "ADR-0003.md",
            lambda s: (
                s.replace("## Considered Options", "## __TMP_OPT__", 1)
                .replace("## Decision Outcome", "## Considered Options", 1)
                .replace("## __TMP_OPT__", "## Decision Outcome", 1)
            ),
            "heading order mismatch",
        ),
        (
            "legacy_decision_heading",
            "ADR-0007.md",
            lambda s: s.replace("\n## Decision Outcome\n", "\n## Decision\n", 1),
            "unexpected or legacy heading(s)",
        ),
        (
            "orphaned_h3_under_considered_options",
            "ADR-0001.md",
            lambda s: s.replace(
                "\n## Considered Options\n",
                "\n## Considered Options\n\n### Orphan Option\n",
                1,
            ),
            "orphaned subheading",
        ),
        (
            "missing_actual_current_state",
            "ADR-0006.md",
            lambda s: s.replace("Actual Current State (Observed)", "Observed State"),
            "Actual Current State (Observed)",
        ),
        (
            "reversed_actual_and_planned",
            "ADR-0001.md",
            lambda s: (
                s.replace("Actual Current State (Observed)", "__TMP_ACTUAL__")
                .replace("Planned Target (Unshipped)", "Actual Current State (Observed)")
                .replace("__TMP_ACTUAL__", "Planned Target (Unshipped)")
            ),
            "must precede Planned Target (Unshipped)",
        ),
        (
            "missing_amendment_date_marker",
            "ADR-0003.md",
            lambda s: re.sub(r"\*\*Date:\*\*\s+`\d{4}-\d{2}-\d{2}`", "**When:** unknown", s),
            "dated amendment marker",
        ),
        (
            "missing_revisit_condition_marker",
            "ADR-0007.md",
            lambda s: s.replace("**Revisit condition:**", "**Later:**"),
            "**Revisit condition:**",
        ),
        (
            "missing_bad_cons_evaluation",
            "ADR-0004.md",
            lambda s: s.replace("Bad, because", "Note, because"),
            "'Good, because' and 'Bad, because'",
        ),
    ],
)
def test_item432_madr4_structure_validator_negative_control_mutations(
    case_id: str,
    adr_name: str,
    mutate: Callable[[str], str],
    expected_fragment: str,
) -> None:
    """Mutation negative control: validator fails closed on missing/reordered headings & markers."""
    baseline = (ADR_DIR / adr_name).read_text(encoding="utf-8")
    assert _validate_madr4_adr_structure(baseline, adr_label=adr_name) == []

    mutated = mutate(baseline)
    assert mutated != baseline, f"{case_id}: mutation was a no-op"
    errors = _validate_madr4_adr_structure(mutated, adr_label=adr_name)
    assert errors, f"{case_id}: validator failed to reject mutated {adr_name}"
    assert any(expected_fragment in err for err in errors), (
        f"{case_id}: expected {expected_fragment!r} in errors, got {errors}"
    )
