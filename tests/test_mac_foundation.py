"""Contract and hygiene tests for the sovereign Mac Layer-A foundation and general-research-rag."""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
BASH_BIN = shutil.which("bash") or "/bin/bash"
WILDCARD_BIND = ".".join(["0"] * 4)

SUNSET_RE = re.compile(
    r"gemini-3\.8-flash|Gemini 3\.8 Flash|Gemini 4 Argon|gemini-4-argon|"
    r"gpt-oss-120b|GPT-OSS-120b|claude-(?:sonnet|opus)-4\.6|Claude (?:Sonnet|Opus) 4\.6"
)
TRADING_BLEED_RE = re.compile(
    r"nautilus-engine|edgartools|alpaca-sota|tradingview-sota|quant-research-sota|"
    r"TIER0_|SOTA_DATA_ROOT|ALPACA_|IBKR_|/mnt/z/"
)
FORBIDDEN_LINUX_HOME_RE = re.compile(r"/home/[a-zA-Z0-9._-]+/")


def test_charter_within_strict_budget_and_domain_neutral() -> None:
    charter = REPO_ROOT / "core" / "CHARTER.md"
    assert charter.is_file()
    text = charter.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 30, f"Charter exceeds 30 lines: {len(lines)}"
    assert len(text) <= 1200, f"Charter exceeds 1,200 chars: {len(text)}"
    assert "<!--" not in text
    assert not TRADING_BLEED_RE.search(text)
    assert "MAC_BROKER_PORTS=0" in text


def test_all_four_launchd_plists_valid_xml_and_loopback_only() -> None:
    expected = {
        "org.xerj.local.plist.template": ("org.xerj.local", True),
        "com.mac-sota.qmd-daemon.plist.template": ("com.mac-sota.qmd-daemon", True),
        "com.mac-sota.omniroute-local.plist.template": ("com.mac-sota.omniroute-local", True),
        "com.mac-sota.sync-and-doctor.plist.template": ("com.mac-sota.sync-and-doctor", False),
    }
    launchd_dir = REPO_ROOT / "launchd"
    found = sorted(p.name for p in launchd_dir.glob("*.plist.template"))
    assert found == sorted(expected.keys())

    for fname, (expected_label, requires_loopback) in expected.items():
        raw = (launchd_dir / fname).read_bytes()
        parsed = plistlib.loads(raw)
        assert parsed["Label"] == expected_label
        assert parsed["ProgramArguments"]
        text = raw.decode("utf-8")
        assert WILDCARD_BIND not in text
        if requires_loopback:
            assert "127.0.0.1" in text, f"{fname} must explicitly bind 127.0.0.1"
        else:
            assert "StartCalendarInterval" in parsed
            assert "__REPO_DIR__/scripts/sync_and_doctor_launchd.sh" in parsed["ProgramArguments"]


def test_mise_and_core_configs_parse_cleanly_with_zero_bleed() -> None:
    mise_root = tomllib.loads((REPO_ROOT / "mise.toml").read_text(encoding="utf-8"))
    mise_core = tomllib.loads((REPO_ROOT / "core" / "mise.config.toml").read_text(encoding="utf-8"))
    assert mise_root["tools"] == mise_core["tools"]
    for req_tool in (
        "python",
        "node",
        "uv",
        "just",
        "fnox",
        "age",
        "prek",
        "ruff",
        "ty",
        "ast-grep",
    ):
        assert req_tool in mise_root["tools"]

    tomllib.loads((REPO_ROOT / "core" / "fnox.toml.template").read_text(encoding="utf-8"))
    tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "codex-config.toml.template").read_text(
            encoding="utf-8"
        )
    )
    local_models = tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "local-models.example.toml").read_text(
            encoding="utf-8"
        )
    )
    assert local_models["routing"]["interactive_native_oauth_preserved"] is True
    assert local_models["endpoints"]["local_omniroute"]["loopback_only"] is True

    omp_models = yaml.safe_load(
        (REPO_ROOT / "core" / "runtime-configs" / "omp-models.yml.template").read_text(
            encoding="utf-8"
        )
    )
    assert "omniroute" in omp_models["providers"]

    mcp_global = json.loads(
        (REPO_ROOT / "core" / "mcp_config.global.json.template").read_text(encoding="utf-8")
    )
    assert sorted(mcp_global["mcpServers"].keys()) == ["codebase-memory", "xerj"]

    for rel in (
        "core/runtime-configs/antigravity-cli-settings.json",
        "core/runtime-configs/claude-settings.json",
        "core/runtime-configs/opencode.json.template",
        "core/runtime-configs/omp-mcp.json.template",
    ):
        json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))

    for path in (REPO_ROOT / "core").rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert not TRADING_BLEED_RE.search(text), f"Trading bleed in {path}"
        assert not SUNSET_RE.search(text), f"Nov-30 sunset model in {path}"
        assert not FORBIDDEN_LINUX_HOME_RE.search(text), f"Hardcoded Linux home in {path}"


def test_general_research_rag_plugin_schema_and_fail_closed_launchers() -> None:
    plugin_dir = REPO_ROOT / "plugins" / "general-research-rag"
    manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    allowed_keys = {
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
    assert set(manifest.keys()).issubset(allowed_keys)
    assert manifest["name"] == "general-research-rag"
    assert len(manifest["suggestedPrompts"]) <= 3

    ET.fromstring((plugin_dir / "assets" / "logo.svg").read_text(encoding="utf-8"))  # noqa: S314

    mcp = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert sorted(mcp["mcpServers"].keys()) == [
        "rag-context7",
        "rag-docling",
        "rag-fetch",
        "rag-markitdown",
        "rag-qmd",
    ]
    for srv in mcp["mcpServers"].values():
        assert "type" not in srv

    # Negative fail-closed exit-78 checks
    res_qmd = subprocess.run(
        [str(plugin_dir / "bin" / "launch_qmd.sh")],
        env={**os.environ, "QMD_HOST": WILDCARD_BIND},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_qmd.returncode == 78

    res_fetch = subprocess.run(
        [str(plugin_dir / "bin" / "launch_fetch.sh"), "--allow-private-ips"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fetch.returncode == 78

    res_md = subprocess.run(
        [str(plugin_dir / "bin" / "launch_markitdown.sh"), "--http"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_md.returncode == 78

    res_doc = subprocess.run(
        [str(plugin_dir / "bin" / "launch_docling.sh")],
        env={
            **os.environ,
            "DOCLING_MCP_CONVERSION_MODE": "remote",
            "DOCLING_MCP_SERVICE_URL": "http://untrusted.example",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_doc.returncode == 78


def test_scripts_zero_hardcoded_home_and_dry_run_smoke() -> None:
    owned_scripts = [
        REPO_ROOT / "scripts" / "install-mac-foundation.sh",
        REPO_ROOT / "scripts" / "doctor-mac-foundation.sh",
        REPO_ROOT / "scripts" / "model_router_probe.sh",
        REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh",
    ]
    for script in owned_scripts:
        text = script.read_text(encoding="utf-8")
        assert not FORBIDDEN_LINUX_HOME_RE.search(text), f"Hardcoded Linux home in {script}"

    res_install = subprocess.run(
        [
            BASH_BIN,
            str(REPO_ROOT / "scripts" / "install-mac-foundation.sh"),
            "--dry-run",
            "--with-research",
            "--with-launchd",
            "--skip-doctor",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "com.mac-sota.qmd-daemon.plist" in res_install.stdout
    assert "com.mac-sota.omniroute-local.plist" in res_install.stdout
    assert "com.mac-sota.sync-and-doctor.plist" in res_install.stdout
    assert "uv sync --locked --group research" in res_install.stdout

    res_probe = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "model_router_probe.sh"), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    probe_data = json.loads(res_probe.stdout)
    assert probe_data["schema_version"] == "mac-sota.model-router-probe.v1"
    assert probe_data["active_route"] == "native_oauth"
    assert probe_data["interactive_native_oauth_preserved"] is True

    res_sync = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh"), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    sync_data = json.loads(res_sync.stdout)
    assert sync_data["schema_version"] == "mac-sota.sync-doctor-receipt.v1"
    assert sync_data["dry_run"] is True
