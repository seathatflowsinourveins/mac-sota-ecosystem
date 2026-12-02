"""Contract tests for M4 Creative Studio plugins and M7 MADR 4.0 ADRs / Zensical docs."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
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
        assert str(fm["date"]) == "2026-11-28", f"{adr_id}: unexpected date {fm['date']}"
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
        "`L2`/`L3`/`L5`/`L7`/`L8`",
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
    ):
        assert required_token in adr0004, (
            f"ADR-0004.md missing verified rationale token: {required_token}"
        )

    upstream_map = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    m2_rejected = upstream_map["layers"]["M2"]["rejected_overlaps"]
    assert "retired-oh-my-pi-wrapper" not in m2_rejected
    assert "excluded-oh-my-pi-peer-harness" in m2_rejected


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
        (TD_PLUGIN, "touchdesigner-sota-mcp", False, {"bridge", "docs"}),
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
    for token in (
        "`v3.4.0`",
        "1086d874832ae0d7b17b71b50d74ae2e2c69aad4",
        "agy-sota-convergence@1086d874",
        "Manifest `v3.4.4`",
        "4186c7ae",
        "f9851501",
        "orca mcp env",
        "read_file",
        "`rtk` hygiene parity",
    ):
        assert token in adr0004, f"ADR-0004.md missing Wave 4 verification token: {token}"
