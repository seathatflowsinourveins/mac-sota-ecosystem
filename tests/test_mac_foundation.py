"""Contract and hygiene tests for the sovereign Mac Layer-A foundation and general-research-rag."""

from __future__ import annotations

import argparse
import functools
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
WILDCARD_BIND = ".".join(["0"] * 4)

SUNSET_RE = re.compile(
    r"\b(?:gemini[-_ ]?4[-_ ]?argon(?:[-_ ]?(?:low|medium|high|xhigh))?|"
    r"argon[-_ ]?(?:low|medium|high|xhigh)|"
    r"(?:gemini[-_ ]pro[-_ ]orchestrator[-_ ]|orchestrator *[(])argon|"
    r"gemini[-_ ]?3[._-]8(?:[-_ ]?flash)?|"
    r"gpt[-_ ]?oss[-_ ]?120b|"
    r"(?:claude[-_ ]?)?(?:sonnet|opus)[-_ ]?4[._-]6|"
    r"claude[-_ ]?4[._-]6)(?:\b|_)",
    re.IGNORECASE,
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


def test_root_agents_md_within_strict_budget_and_domain_neutral() -> None:
    agents_md = REPO_ROOT / "AGENTS.md"
    assert agents_md.is_file()
    text = agents_md.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 45, f"AGENTS.md exceeds 45 lines: {len(lines)}"
    assert len(text) <= 1600, f"AGENTS.md exceeds 1,600 chars: {len(text)}"
    assert "<!--" not in text
    assert not TRADING_BLEED_RE.search(text)
    assert "MAC_BROKER_PORTS=0" in text


def test_root_agents_md_substance_rule_and_zero_layer_b_bleed() -> None:
    """Enforce ADR-0002 Dual-Plane Firewall + exact Rule 4 SOTA Substance wording in AGENTS.md."""
    expected_rule_4 = (
        "4. **SOTA Substance Over Name-Only:** Upstream names/`0`-error builds never suffice; "
        "prove empirical functional substance, unobstructed ergonomic UI clarity via direct "
        "`read_file` visual audit, zero shims over OSI upstreams, & defer domain rules to Layer-B."
    )
    layer_b_bleed_re = re.compile(
        r"(?<![A-Za-z0-9])(?:"
        r"tradingview|trading|pinescript|pine|charting|svp|"
        r"i_plot_[a-z0-9_]*|i_show_card|i_svp_[a-z0-9_]*|"
        r"volume\s+delta|rel(?:ative)?\s+vol(?:ume)?|"
        r"sub-pane|leading-signal|dup\s+plots|obstructing\s+cards|"
        r"institutional\s+2-pane|pixel\s+audit"
        r")(?![A-Za-z0-9])|>=65%|<=20%\s*overlays",
        re.IGNORECASE,
    )

    def _validate(agents_text: str) -> None:
        assert agents_text.splitlines().count(expected_rule_4) == 1, (
            "AGENTS.md must carry exact uniquely numbered Rule 4 (SOTA Substance Over Name-Only)"
        )
        match = layer_b_bleed_re.search(agents_text)
        if match is not None:
            raise AssertionError(
                f"ADR-0002 Layer-B bleed detected in AGENTS.md: {match.group(0)!r}"
            )

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    _validate(agents_text)

    # Negative controls: mutated/reordered Rule 4 and injected Layer-B domain leaks MUST fail.
    for mutated in (
        agents_text.replace(expected_rule_4, "1" + expected_rule_4),
        agents_text.replace("never suffice", "may suffice"),
        agents_text.replace("defer domain rules to Layer-B", "inline domain rules"),
    ):
        with pytest.raises(AssertionError):
            _validate(mutated)
    for bleed_token in (
        "trading_strategy",
        "pine_script",
        "TradingView",
        "charting_canvas",
        "svp_mode",
        "i_plot_delta",
        "i_show_card",
        "Volume delta",
        "sub-pane",
        ">=65%",
        "<=20% overlays",
        "pixel audit",
    ):
        with pytest.raises(AssertionError):
            _validate(agents_text + f"\n{bleed_token}\n")


def launchd_service(template: Path) -> tuple[dict[str, Any], list[str], list[int]]:
    """Validate each service's arguments and supply its hosts and ports to OPA."""
    raw = template.read_bytes()
    if WILDCARD_BIND in raw.decode("utf-8"):
        raise ValueError(f"{template.name}: wildcard bind in template")
    service = plistlib.loads(raw)
    args = service["ProgramArguments"]
    if not isinstance(args, list) or not args or not all(isinstance(arg, str) for arg in args):
        raise ValueError(f"{template.name}: invalid ProgramArguments")
    forbidden = {WILDCARD_BIND, "::", "[::]", "::1", "localhost"}
    if args[0].startswith("-") or any(arg.rsplit("=", 1)[-1].lower() in forbidden for arg in args):
        raise ValueError(f"{template.name}: forbidden launch argument")
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    if service["Label"] == "org.xerj.local":
        bind_flags = ("-b", "--bind")
        port_flag = "--port"
        parser.add_argument("--data-dir")
        parser.add_argument("--disable-feedback", action="store_true")
    elif service["Label"] == "org.bifrost.local":
        bind_flags = ("-host",)
        port_flag = "-port"
        parser.add_argument("-app-dir")
    else:
        raise ValueError(f"{template.name}: unknown LaunchAgent")
    parser.add_argument(
        *bind_flags, dest="bind", action="append", required=True, choices=["127.0.0.1"]
    )
    parser.add_argument(port_flag, action="append", type=int, default=[])
    try:
        options = parser.parse_args(args[1:])
    except argparse.ArgumentError as exc:
        raise ValueError(f"{template.name}: {exc}") from exc
    return service, options.bind, options.port


@pytest.mark.parametrize(
    ("bind", "valid"),
    [
        (["-b", "192.0.2.10"], False),
        (["--bind=192.0.2.10"], False),
        (["--bind", "192.0.2.10"], False),
        (["-b=192.0.2.10"], False),
        (["-b192.0.2.10"], False),
        (["--bind", WILDCARD_BIND], False),
        (["--bind", "127.0.0.1", "-b192.0.2.10"], False),
        (["--bind"], False),
        (["-b", ""], False),
        (["--bind="], False),
        ([], False),
        (["--bind", "127.0.0.1"], True),
        (["-b", "127.0.0.1"], True),
        (["--bind=127.0.0.1"], True),
        (["-b=127.0.0.1"], True),
        (["-b127.0.0.1"], True),
        (["-b=localhost"], False),
        (["-b::1"], False),
        (["--listen", WILDCARD_BIND, "--bind", "127.0.0.1"], False),
        (["-H", WILDCARD_BIND, "--bind", "127.0.0.1"], False),
        ([f"--address={WILDCARD_BIND}", "--bind", "127.0.0.1"], False),
        (["-xb", WILDCARD_BIND, "--bind", "127.0.0.1"], False),
        (["--bind", "127.0.0.1", "--", "--bind", WILDCARD_BIND], False),
        (["--bind", "127.0.0.1", "--", "--bind", "192.0.2.10"], False),
        (["--listen", "127.0.0.1", "--bind", "127.0.0.1"], False),
        (["-H", "192.0.2.10", "--bind", "127.0.0.1"], False),
        (["--address=192.0.2.10", "--bind", "127.0.0.1"], False),
        (["--bind-address=127.0.0.1", "--bind", "127.0.0.1"], False),
        (["-xb127.0.0.1", "--bind", "127.0.0.1"], False),
        (["--bind", "127.0.0.1", "::"], False),
        (["--bind", "127.0.0.1", "[::]"], False),
        (["--bind", "127.0.0.1", "localhost"], False),
        (["--bind", "127.0.0.1", "--data-dir", "::"], False),
        (["--bind", "127.0.0.1", "--data-dir=[::]"], False),
        (["--bind", "127.0.0.1", "--data-dir=localhost"], False),
    ],
)
def test_launchd_bind_arguments(tmp_path: Path, bind: list[str], valid: bool) -> None:
    template = tmp_path / "org.xerj.local.plist.template"
    raw = (REPO_ROOT / "launchd" / template.name).read_text()
    original = "<string>--bind</string>\n    <string>127.0.0.1</string>"
    assert original in raw and "127.0.0.1" in raw.split("<plist", 1)[0]
    template.write_text(raw.replace(original, "".join(f"<string>{arg}</string>" for arg in bind)))
    if valid:
        assert launchd_service(template)[1:] == (["127.0.0.1"], [9200])
    else:
        with pytest.raises(ValueError, match=template.name):
            launchd_service(template)


def test_launchd_bind_arguments_reject_raw_wildcard(tmp_path: Path) -> None:
    template = tmp_path / "org.xerj.local.plist.template"
    raw = (REPO_ROOT / "launchd" / template.name).read_text()
    template.write_text(raw.replace("127.0.0.1:9200", f"{WILDCARD_BIND}:9200"))
    with pytest.raises(ValueError, match=template.name):
        launchd_service(template)


def test_launchd_plist_valid_xml_and_loopback_only() -> None:
    expected = {
        "org.xerj.local.plist.template": ("org.xerj.local", True),
        "org.bifrost.local.plist.template": ("org.bifrost.local", False),
    }
    launchd_dir = REPO_ROOT / "launchd"
    found = sorted(p.name for p in launchd_dir.glob("*.plist.template"))
    assert found == sorted(expected.keys())
    assert not any(name.startswith("com.mac-sota.") for name in found)
    assert "org.omniroute.local.plist.template" not in found
    assert not (REPO_ROOT / "core" / "org.xerj.local.plist.template").exists()

    for fname, (expected_label, is_keepalive) in expected.items():
        parsed, bind_hosts, _ = launchd_service(launchd_dir / fname)
        assert bind_hosts == ["127.0.0.1"]
        assert parsed["Label"] == expected_label
        if is_keepalive:
            assert parsed.get("KeepAlive") is True
            assert parsed.get("ThrottleInterval") == 30
        if expected_label == "org.bifrost.local":
            assert parsed.get("Disabled") is True
            assert parsed.get("RunAtLoad") is False
            assert parsed.get("KeepAlive") is False
            args = parsed["ProgramArguments"]
            assert args == [
                "__HOME__/.local/share/mac-sota/bifrost/v2.7.0/launch_bifrost.py",
                "-host",
                "127.0.0.1",
                "-port",
                "8080",
                "-app-dir",
                "__HOME__/.config/bifrost",
            ]


def test_mise_and_core_configs_parse_cleanly_with_zero_bleed() -> None:
    mise_root = tomllib.loads((REPO_ROOT / "mise.toml").read_text(encoding="utf-8"))
    mise_core = tomllib.loads((REPO_ROOT / "core" / "mise.config.toml").read_text(encoding="utf-8"))
    assert mise_root["tools"] == mise_core["tools"]
    assert mise_root["env"] == mise_core["env"]
    assert mise_root["env"].get("AGY_CLI_DISABLE_AUTO_UPDATE") == "true"
    for env_key in (
        "PROMPTFOO_DISABLE_TELEMETRY",
        "PROMPTFOO_DISABLE_UPDATE",
        "PROMPTFOO_DISABLE_REMOTE_GENERATION",
    ):
        assert mise_root["env"].get(env_key) == "1"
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
        "github:DeusData/codebase-memory-mcp",
    ):
        assert req_tool in mise_root["tools"]
    assert mise_root["tools"]["github:DeusData/codebase-memory-mcp"] == "v0.13.0"

    tomllib.loads((REPO_ROOT / "core" / "fnox.toml.template").read_text(encoding="utf-8"))
    codex_cfg = tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "codex-config.toml.template").read_text(
            encoding="utf-8"
        )
    )
    assert codex_cfg["model"] == "gpt-6.3-astra"
    assert codex_cfg["model_reasoning_effort"] == "high"
    assert codex_cfg["service_tier"] == "default"
    assert codex_cfg["approval_policy"] == "never"
    assert codex_cfg["sandbox_mode"] == "workspace-write"
    features = codex_cfg.get("features", {})
    assert isinstance(features, dict)
    assert "hooks" not in features
    assert features.get("fast_mode") is False
    assert features.get("ultrafast_mode") is not True
    goals_tbl = codex_cfg.get("goals", {})
    assert isinstance(goals_tbl, dict)
    assert goals_tbl.get("max_goal_token_budget") == 2000000
    agents_tbl = codex_cfg.get("agents", {})
    assert isinstance(agents_tbl, dict)
    assert agents_tbl.get("default_subagent_model") == "gpt-6.3-astra"
    assert agents_tbl.get("max_concurrent_threads_per_session") == 6

    local_models = tomllib.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "local-models.example.toml").read_text(
            encoding="utf-8"
        )
    )
    assert local_models["routing"]["interactive_native_oauth_preserved"] is True
    assert local_models["routing"]["consumer_oauth_proxy_banned"] is True
    assert local_models["routing"]["banked_api_transport_switch"] == ["direct", "omniroute-direct"]
    assert local_models["routing"]["omniroute_direct_loopback_url"] == "http://127.0.0.1:20128"
    assert local_models["routing"]["omniroute_direct_api_key_only"] is True
    assert local_models["routing"]["omniroute_emergency_fallback_required_false"] is True
    assert local_models["endpoints"]["local_bifrost"]["loopback_only"] is True
    assert local_models["endpoints"]["local_bifrost"]["launch_admitted"] is False
    assert local_models["endpoints"]["local_bifrost"]["admitted_gateway_inference"] is False
    assert local_models["endpoints"]["local_bifrost"]["local_backends_only"] is True
    assert local_models["endpoints"]["local_bifrost"]["direct_cloud_providers_allowed"] is False
    assert local_models["endpoints"]["local_bifrost"]["consumer_oauth_proxy_allowed"] is False
    assert local_models["endpoints"]["local_bifrost"]["transport_version"] == "v2.7.0"
    assert (
        local_models["endpoints"]["local_bifrost"]["app_config"]
        == "__HOME__/.config/bifrost/config.json"
    )
    assert local_models["endpoints"]["local_ollama"]["loopback_only"] is True
    assert "local_omniroute" not in local_models["endpoints"]
    assert "noesis_omniroute" not in local_models["endpoints"]

    assert not (REPO_ROOT / "core" / "runtime-configs" / "omp-models.yml.template").exists()
    assert not (REPO_ROOT / "core" / "runtime-configs" / "omp-mcp.json.template").exists()

    assert codex_cfg["mcp_servers"]["codebase-memory"]["command"] == (
        "__HOME__/.local/share/mise/shims/codebase-memory-mcp"
    )

    mcp_global = json.loads(
        (REPO_ROOT / "core" / "mcp_config.global.json.template").read_text(encoding="utf-8")
    )
    expected_mcp_ids = sorted(mcp_global["mcpServers"].keys())
    assert expected_mcp_ids == ["codebase-memory", "xerj"]
    assert mcp_global["mcpServers"]["codebase-memory"]["command"] == (
        "__HOME__/.local/share/mise/shims/codebase-memory-mcp"
    )

    agy_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "antigravity-cli-settings.json").read_text(
            encoding="utf-8"
        )
    )
    assert agy_cfg["model"] == "Gemini 4 Neon (XHigh)"
    assert agy_cfg["agentMode"] == "auto"
    assert agy_cfg["artifactReviewPolicy"] == "always-proceed"
    assert agy_cfg["enableTerminalSandbox"] is True
    assert agy_cfg["permissions"]["allow"] == [f"mcp({srv_id}/*)" for srv_id in expected_mcp_ids]

    claude_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "claude-settings.json").read_text(
            encoding="utf-8"
        )
    )
    assert claude_cfg["fastMode"] is False
    assert claude_cfg["permissions"]["defaultMode"] == "auto"
    assert claude_cfg["skipDangerousModePermissionPrompt"] is True

    opencode_cfg = json.loads(
        (REPO_ROOT / "core" / "runtime-configs" / "opencode.json.template").read_text(
            encoding="utf-8"
        )
    )
    # OpenCode v2.4.3 natively uses mcp.servers.<name> (optional disabled:false) and also
    # normalizes flat mcp.<name> (enabled:true) into mcp.servers.<name>. Accept both valid shapes.
    opencode_mcp_raw = opencode_cfg["mcp"]
    opencode_servers = (
        opencode_mcp_raw["servers"]
        if isinstance(opencode_mcp_raw.get("servers"), dict)
        else opencode_mcp_raw
    )
    assert sorted(opencode_servers.keys()) == expected_mcp_ids
    for srv_name, srv in opencode_servers.items():
        assert srv["type"] == "local", f"OpenCode MCP {srv_name} must be type=local"
        assert srv.get("disabled") is not True, f"OpenCode MCP {srv_name} must not be disabled"
        assert srv.get("enabled") is not False, f"OpenCode MCP {srv_name} must not be disabled"
        assert isinstance(srv["command"], list) and srv["command"]
    assert opencode_servers["codebase-memory"]["command"] == [
        mcp_global["mcpServers"]["codebase-memory"]["command"]
    ]
    assert opencode_servers["codebase-memory"]["command"] == [
        "__HOME__/.local/share/mise/shims/codebase-memory-mcp"
    ]
    assert opencode_servers["xerj"]["command"] == [
        mcp_global["mcpServers"]["xerj"]["command"],
        *mcp_global["mcpServers"]["xerj"]["args"],
    ]
    assert opencode_servers["xerj"]["environment"] == {
        "XERJ_URL": "http://127.0.0.1:9200",
        "XERJ_DISABLE_FEEDBACK": "true",
    }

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
    ]
    assert not (plugin_dir / "bin" / "launch_qmd.sh").exists()
    for srv in mcp["mcpServers"].values():
        assert "type" not in srv

    # Negative fail-closed exit-78 checks

    res_fetch = subprocess.run(
        [BASH_BIN, str(plugin_dir / "bin" / "launch_fetch.sh"), "--allow-private-ips"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fetch.returncode == 78

    res_md = subprocess.run(
        [BASH_BIN, str(plugin_dir / "bin" / "launch_markitdown.sh"), "--http"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_md.returncode == 78

    for bad_doc_url in (
        "http://untrusted.example",
        "http://localhost.evil.com:8000",
        "http://127.0.0.1:4001",
    ):
        res_doc = subprocess.run(
            [BASH_BIN, str(plugin_dir / "bin" / "launch_docling.sh")],
            env={
                **os.environ,
                "DOCLING_MCP_CONVERSION_MODE": "remote",
                "DOCLING_MCP_SERVICE_URL": bad_doc_url,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_doc.returncode == 78, f"Expected exit 78 for {bad_doc_url}"


def test_scripts_zero_hardcoded_home_and_dry_run_smoke(tmp_path: Path) -> None:
    owned_scripts = [
        REPO_ROOT / "scripts" / "install-mac-foundation.sh",
        REPO_ROOT / "scripts" / "doctor-mac-foundation.sh",
        REPO_ROOT / "scripts" / "model_router_probe.sh",
        REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh",
        REPO_ROOT / "scripts" / "verify_clean_install_layers.sh",
    ]
    for script in owned_scripts:
        text = script.read_text(encoding="utf-8")
        assert not FORBIDDEN_LINUX_HOME_RE.search(text), f"Hardcoded Linux home in {script}"

    # Stub launchctl so native host org.xerj.node does not mask fallback LaunchAgent dry-run smoke.
    smoke_home = tmp_path / "smoke_home"
    smoke_home.mkdir()
    smoke_bin = tmp_path / "smoke_bin"
    smoke_bin.mkdir()
    (smoke_bin / "launchctl").write_text("#!/usr/bin/env bash\nexit 113\n", encoding="utf-8")
    (smoke_bin / "launchctl").chmod(0o755)
    smoke_env = {
        **os.environ,
        "HOME": str(smoke_home),
        "PATH": f"{smoke_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }

    res_install = subprocess.run(
        [
            BASH_BIN,
            str(REPO_ROOT / "scripts" / "install-mac-foundation.sh"),
            "--dry-run",
            "--with-research",
            "--with-launchd",
            "--skip-doctor",
        ],
        env=smoke_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "org.xerj.local.plist" in res_install.stdout
    assert "org.bifrost.local.plist" in res_install.stdout
    assert "github:DeusData/codebase-memory-mcp@v0.13.0" in res_install.stdout
    for retired_tok in ("com.mac-sota.", "@tobilu/qmd", "org.omniroute.local"):
        assert retired_tok not in res_install.stdout
    for excluded_tok in ("@oh-my-pi/pi-coding-agent",):
        assert excluded_tok not in res_install.stdout
    assert "aqua:earendil-works/pi@1.7.0" in res_install.stdout
    assert "darwin/arm64/bifrost-http" in res_install.stdout
    assert "promptfoo@0.127.0" in res_install.stdout
    assert "mise reshim" in res_install.stdout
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
    assert probe_data["consumer_oauth_proxy_banned"] is True

    # Non-default base URLs must be honored (loopback Bifrost, Ollama & omniroute-direct).
    res_probe_custom = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "model_router_probe.sh"), "--dry-run"],
        env={
            **os.environ,
            "LOCAL_BIFROST_URL": "http://127.0.0.1:18080/v1",
            "LOCAL_OLLAMA_URL": "http://127.0.0.1:12434",
            "LOCAL_OMNIROUTE_URL": "http://127.0.0.1:20128/v1",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    custom_data = json.loads(res_probe_custom.stdout)
    assert custom_data["banked_api_transport_switch"] == ["direct", "omniroute-direct"]
    assert sorted(custom_data["probes"].keys()) == [
        "local_bifrost",
        "local_ollama",
        "native_oauth",
        "omniroute_direct",
    ]
    assert custom_data["probes"]["local_bifrost"]["health_url"] == "http://127.0.0.1:18080/health"
    assert custom_data["probes"]["local_bifrost"]["base_url"] == "http://127.0.0.1:18080/v1"
    assert custom_data["probes"]["local_ollama"]["health_url"] == "http://127.0.0.1:12434/api/tags"
    assert custom_data["probes"]["local_ollama"]["base_url"] == "http://127.0.0.1:12434"
    assert (
        custom_data["probes"]["omniroute_direct"]["health_url"]
        == "http://127.0.0.1:20128/api/health"
    )
    assert custom_data["probes"]["omniroute_direct"]["base_url"] == "http://127.0.0.1:20128/v1"
    assert custom_data["probes"]["omniroute_direct"]["api_key_only"] is True
    assert custom_data["probes"]["omniroute_direct"]["interactive_oauth_admitted"] is False
    assert custom_data["probes"]["omniroute_direct"]["emergency_fallback_required_false"] is True
    assert probe_data["probes"]["native_oauth"]["status"] == "unchecked"
    assert custom_data["probes"]["native_oauth"]["status"] == "unchecked"

    res_sync = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh"), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    sync_data = json.loads(res_sync.stdout)
    assert sync_data["schema_version"] == "mac-sota.sync-doctor-receipt.v1"
    assert sync_data["dry_run"] is True

    res_layers = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "verify_clean_install_layers.sh")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "VERIFY_CLEAN_INSTALL_LAYERS_OK=1" in res_layers.stdout


def test_model_router_probe_enforces_fail_closed_url_policy() -> None:
    probe_script = REPO_ROOT / "scripts" / "model_router_probe.sh"
    bad_cases = [
        {"LOCAL_BIFROST_URL": "https://public.example.com/v1"},
        {"LOCAL_OLLAMA_URL": "http://192.168.1.50:11434"},
        {"LOCAL_BIFROST_URL": "http://user@127.0.0.1:8080/v1"},
        {"LOCAL_BIFROST_URL": "http://127.0.0.1:4002/v1"},
        {"LOCAL_BIFROST_URL": "http://127.0.0.1:20128/v1"},
        {"LOCAL_OMNIROUTE_URL": "https://public.example.com:20128/v1"},
        {"LOCAL_OMNIROUTE_URL": "http://user@127.0.0.1:20128/v1"},
        {"LOCAL_OMNIROUTE_URL": "http://127.0.0.1:4002/v1"},
        {"LOCAL_OMNIROUTE_URL": "http://127.0.0.1"},
        {"LOCAL_OMNIROUTE_URL": "http://127.0.0.1:8080/v1"},
        {"LOCAL_OMNIROUTE_URL": "http://127.0.0.1:11434"},
        {"LOCAL_OMNIROUTE_URL": "http://127.0.0.1:9200"},
        {"LOCAL_OLLAMA_URL": "http://127.0.0.1:5000"},
        {"LOCAL_OLLAMA_URL": "http://127.0.0.1:20128"},
        {"LOCAL_OLLAMA_URL": "http://127.0.0.1"},
        {"LOCAL_OLLAMA_URL": "http://127.0.0.1:8080"},
        {"LOCAL_BIFROST_URL": "http://127.0.0.1"},
        {"LOCAL_BIFROST_URL": "http://127.0.0.1:9200"},
        {"LOCAL_BIFROST_URL": "http://127.0.0.1:11434"},
        {"LOCAL_OLLAMA_URL": "http://127.0.0.1:9223"},
        {"LOCAL_OLLAMA_URL": "ftp://127.0.0.1:11434"},
    ]
    for override in bad_cases:
        proc = subprocess.run(
            [BASH_BIN, str(probe_script), "--dry-run"],
            env={**os.environ, **override},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 78, f"Expected exit 78 for {override}, got {proc.returncode}"
        assert "FAIL-CLOSED" in proc.stderr

    # Non-dry-run with offline loopback endpoints falls back cleanly to native_oauth.
    # Held Bifrost is refused before dialing :8080/health (status="unchecked", admission="refused").
    proc_offline = subprocess.run(
        [BASH_BIN, str(probe_script)],
        env={
            **os.environ,
            "LOCAL_BIFROST_URL": "http://127.0.0.1:1/v1",
            "LOCAL_OLLAMA_URL": "http://127.0.0.1:1",
            "LOCAL_OMNIROUTE_URL": "http://127.0.0.1:1",
            "PROBE_TIMEOUT_SECS": "0.5",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    pdata = json.loads(proc_offline.stdout)
    assert pdata["active_route"] == "native_oauth"
    assert pdata["probes"]["local_bifrost"]["status"] == "unchecked"
    assert pdata["probes"]["local_bifrost"]["admission"] == "refused"
    assert pdata["probes"]["local_ollama"]["status"] == "down"
    assert pdata["probes"]["omniroute_direct"]["status"] == "down"
    assert pdata["probes"]["native_oauth"]["status"] == "unchecked"
    assert pdata["banked_api_transport_switch"] == ["direct", "omniroute-direct"]

    assert "curl --disable " in probe_script.read_text(encoding="utf-8")

    # Every loopback/tailnet curl probe must set --noproxy so ambient proxy env cannot hijack it.
    for rel_script in (
        "scripts/model_router_probe.sh",
        "scripts/doctor-mac-foundation.sh",
        "scripts/run_mac_convergence_loop.sh",
        "scripts/noesis_dispatch.sh",
        "plugins/noesis-remote-bridge/bin/launch_noesis_xerj.sh",
    ):
        assert "--noproxy" in (REPO_ROOT / rel_script).read_text(encoding="utf-8"), (
            f"Missing --noproxy on curl probe in {rel_script}"
        )


@pytest.mark.parametrize(
    "addition",
    [
        '[pins.qmd]\nversion = "2.0.1"',
        '[pins.alias_npm]\nnpm_package = "@tobilu/qmd"\nversion = "2.0.1"',
        '[pins.alias_pypi]\npypi_package = "qmd"\nversion = "2.0.1"',
        '[pins.alias_repo]\nrepo = "tobi/qmd"\nversion = "2.0.1"',
    ],
)
def test_clean_layers_refuse_retired_qmd_pin_aliases(tmp_path: Path, addition: str) -> None:
    """UPSTREAM_MAP [pins.*] alias scan rejects retired qmd via key, npm/pypi package, or repo."""
    for item in (
        "AGENTS.md",
        "README.md",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "core",
        "plugins",
        "launchd",
        "templates",
        "docs",
        "evals",
    ):
        (tmp_path / item).symlink_to(REPO_ROOT / item)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    verifier = scripts / "verify_clean_install_layers.sh"
    shutil.copy2(REPO_ROOT / "scripts" / verifier.name, verifier)
    for item in (REPO_ROOT / "scripts").iterdir():
        if item.name != verifier.name:
            (scripts / item.name).symlink_to(item)
    target = tmp_path / "UPSTREAM_MAP.toml"
    shutil.copy2(REPO_ROOT / "UPSTREAM_MAP.toml", target)
    env = {"HOME": str(tmp_path), "PYTHON_BIN": sys.executable, "PATH": os.defpath}
    clean = subprocess.run([BASH_BIN, str(verifier)], env=env, capture_output=True, text=True)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    with target.open("a", encoding="utf-8") as stream:
        stream.write(f"\n{addition}\n")
    bad = subprocess.run([BASH_BIN, str(verifier)], env=env, capture_output=True, text=True)
    assert bad.returncode != 0
    assert "qmd" in bad.stdout + bad.stderr


@pytest.mark.parametrize(
    ("mut_kind", "rel_path", "payload"),
    [
        ("append", "UPSTREAM_MAP.toml", '[pins.bmad-method]\nversion = "6.0.0"'),
        (
            "append",
            "UPSTREAM_MAP.toml",
            '[pins.alias_bmad]\nnpm_package = "@bmad/core"\nversion = "6.0.0"',
        ),
        (
            "append",
            "UPSTREAM_MAP.toml",
            '[pins.alias_bmad_repo]\nrepo = "bmad-code-org/BMAD-METHOD"\nversion = "6.0.0"',
        ),
        ("append", "mise.toml", '[tools."npm:bmad-method"]\nversion = "6.0.0"'),
        (
            "append",
            "mise.toml",
            '[tools.custom_alias]\nbackend = "npm:@bmad/core"\nversion = "6.0.0"',
        ),
        ("append", "scripts/install-mac-foundation.sh", "npx bmad-\\\nmethod install"),
        ("append", "scripts/install-mac-foundation.sh", 'npx "bmad-"method install'),
        ("append", "scripts/install-mac-foundation.sh", "echo ok; env bmad install"),
        ("append", "mise.toml", '[alias.node]\nbackend="npm:bmad-method"'),
        ("append", "mise.toml", '[alias]\nnode="npm:bmad-method"'),
        ("append", "mise.toml", '[alias]\nnode={backend="npm:bmad-method"}'),
        ("append", "mise.toml", '[tasks.setup]\nrun=["echo ok", "npx bmad-method install"]'),
        (
            "append",
            "pyproject.toml",
            '[tool.uv.sources]\npytest={git="https://example.org/bmad-code-org/BMAD-METHOD"}',
        ),
        (
            "append",
            "uv.lock",
            '[[package]]\nname="alias"\nsource={git="https://example.org/bmad-code-org/BMAD-METHOD"}',
        ),
        ("create_file", "package.json", '{"scripts":{"prepare":"env bmad install"}}'),
        ("create_file", "package.json", '{"overrides":{"parent":{"child":"npm:bmad-method@6"}}}'),
        ("create_file", "package.json", '{"peerDependencies":{"alias":"npm:bmad@6"}}'),
        (
            "pyproject_dep",
            "pyproject.toml",
            "foo @ https://example.com/bmad_method-6.0.0-py3-none-any.whl",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            "foo @ git+https://github.com/someone/bmad-method.git@main",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            "foo @ git+https://github.com/someone/bmad-method.git#egg=foo",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            "foo @ https://example.org/BMAD.Core-7.0.zip?download=1",
        ),
        (
            "create_file",
            "package.json",
            '{"dependencies":{"alias":"git+https://example.org/org/bmad-method.git#v6"}}',
        ),
        (
            "append",
            "scripts/install-mac-foundation.sh",
            "# policy note ending with backslash \\\nnpx bmad-method install",
        ),
        (
            "append",
            "scripts/install-mac-foundation.sh",
            "echo ok # note \\\nnpx bmad-method install",
        ),
        ("append", "scripts/install-mac-foundation.sh", 'npx "bmad-\\\nmethod" install'),
        ("append", "scripts/install-mac-foundation.sh", 'echo "#" && npx \\\nbmad-method install'),
        ("append", "scripts/install-mac-foundation.sh", "npx bmad-method install"),
        ("append", "scripts/install-mac-foundation.sh", "npx @bmad/core init"),
        ("append", "scripts/install-mac-foundation.sh", "npm install bmad"),
        ("append", "scripts/install-mac-foundation.sh", "bmad install"),
        (
            "append",
            "scripts/install-mac-foundation.sh",
            'echo "step #1" && npx bmad-method install',
        ),
        ("append", "uv.lock", '[[package]]\nname = "BMAD_Method"\nversion = "6.0.0"'),
        ("append", "uv.lock", '[[package]]\nname = "bmad.method"\nversion = "6.0.0"'),
        (
            "pyproject_dep",
            "pyproject.toml",
            "BMAD_Method>=6.0.0",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            " bmad-method>=6.0.0",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            "bmad-method(>=6.0.0)",
        ),
        (
            "pyproject_dep",
            "pyproject.toml",
            "bmad.method @ https://user:secret-tok-999@example.com/bmad.whl",
        ),
        ("create_file", "package.json", r'{"devDependencies": {"bmad\u002dmethod": "6.0.0"}}'),
        ("create_file", "package.json", '{"dependencies": {"@bmad/core": "6.0.0"}}'),
        ("create_file", "package.json", '{"scripts": {"setup": "npx bmad install"}}'),
        ("escape_symlink", "package.json", ""),
        ("create_dir", "_bmad", ""),
        ("create_dir", ".bmad-method", ""),
        ("create_dir", ".bmad-core", ""),
        ("create_dir", "_bmad-output", ""),
        ("create_dir", "BMAD", ""),
    ],
)
def test_clean_layers_refuse_bmad_method_pins_and_npx_artifacts(
    tmp_path: Path, mut_kind: str, rel_path: str, payload: str
) -> None:
    """Close #168 C11: reject BMAD-METHOD / bmad-method pins, bypasses, and npx root artifacts."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for item in (
        "AGENTS.md",
        "README.md",
        "UPSTREAM_MAP.toml",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "core",
        "plugins",
        "launchd",
        "templates",
        "docs",
        "evals",
    ):
        if item == "core" and rel_path == "mise.toml":
            (repo / item).mkdir()
            (repo / item / "mise.config.toml").symlink_to(repo / rel_path)
        elif item != rel_path:
            (repo / item).symlink_to(REPO_ROOT / item)
    scripts = repo / "scripts"
    scripts.mkdir()
    verifier = scripts / "verify_clean_install_layers.sh"
    shutil.copy2(REPO_ROOT / "scripts" / verifier.name, verifier)
    for item in (REPO_ROOT / "scripts").iterdir():
        if item.name != verifier.name and str(item.relative_to(REPO_ROOT)) != rel_path:
            (scripts / item.name).symlink_to(item)
    if mut_kind in {"append", "pyproject_dep"}:
        target = repo / rel_path
        shutil.copy2(REPO_ROOT / rel_path, target)
    env = {"HOME": str(tmp_path), "PYTHON_BIN": sys.executable, "PATH": os.defpath}
    clean = subprocess.run([BASH_BIN, str(verifier)], env=env, capture_output=True, text=True)
    assert clean.returncode == 0, clean.stdout + clean.stderr

    if mut_kind == "append":
        with (repo / rel_path).open("a", encoding="utf-8") as stream:
            stream.write(f"\n{payload}\n")
    elif mut_kind == "pyproject_dep":
        text = (repo / rel_path).read_text(encoding="utf-8")
        mutated = text.replace("dependencies = [", f'dependencies = [\n  "{payload}",', 1)
        assert mutated != text
        (repo / rel_path).write_text(mutated, encoding="utf-8")
    elif mut_kind == "create_file":
        (repo / rel_path).write_text(payload + "\n", encoding="utf-8")
    elif mut_kind == "escape_symlink":
        outside = tmp_path / "outside-package.json"
        outside.write_text('{"name": "outside"}\n', encoding="utf-8")
        (repo / rel_path).symlink_to(outside)
    elif mut_kind == "create_dir":
        (repo / rel_path).mkdir()
    bad = subprocess.run([BASH_BIN, str(verifier)], env=env, capture_output=True, text=True)
    assert bad.returncode != 0
    combined = bad.stdout + bad.stderr
    assert "secret-tok-999" not in combined
    if mut_kind == "escape_symlink":
        assert "escapes repository root" in combined
    else:
        assert "bmad" in combined.lower()


@pytest.mark.parametrize(
    "raw",
    [
        "directory",
        "directory-link",
        "broken",
        "",
        "{",
        "[]",
        '{"dependencies":[]}',
        '{"dependencies":{"alias":[]}}',
        '{"scripts":{"prepare":[]}}',
        '{"overrides":{"a":1}}',
        '{"scripts":{},"scripts":{}}',
        '{"x":NaN}',
        "{}",
    ],
)
def test_package_shape(tmp_path: Path, raw: str) -> None:
    root = tmp_path / "root"
    root.mkdir()
    for rel in (
        "core",
        "docs",
        "plugins",
        "launchd",
        "templates",
        "evals",
        "UPSTREAM_MAP.toml",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "AGENTS.md",
    ):
        (root / rel).symlink_to(REPO_ROOT / rel)
    shutil.copytree(REPO_ROOT / "scripts", root / "scripts")
    path = root / "package.json"
    if raw == "directory":
        path.mkdir()
    elif raw in {"directory-link", "broken"}:
        path.symlink_to(root if raw == "directory-link" else root / "missing")
    else:
        path.write_text(raw)
    res = subprocess.run(
        [BASH_BIN, str(root / "scripts/verify_clean_install_layers.sh")],
        env={"HOME": str(tmp_path), "PATH": os.defpath, "PYTHON_BIN": sys.executable},
        capture_output=True,
        text=True,
    )
    assert res.returncode == (0 if raw == "{}" else 1)
    if raw != "{}":
        assert "package.json" in res.stderr and "Traceback" not in res.stderr


@pytest.mark.parametrize("case", ["genuine", "scalar", "list", "backend", "missing", "pi-exec"])
def test_offline_pin_errors(tmp_path: Path, case: str) -> None:
    for rel in (
        "core",
        "docs",
        "plugins",
        "launchd",
        "templates",
        "evals",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "AGENTS.md",
        "UPSTREAM.md",
        ".github",
    ):
        (tmp_path / rel).symlink_to(REPO_ROOT / rel)
    shutil.copytree(REPO_ROOT / "scripts", tmp_path / "scripts")
    pins = (REPO_ROOT / "UPSTREAM_MAP.toml").read_text()
    if case == "scalar":
        pins += '\n[pins]\nbmad-method="6"\n'
    if case == "list":
        pins += '\n[[pins.bmad-method]]\nversion="6"\n'
    if case in {"backend", "missing"}:
        replacement = 'mise_tool = "npm:bmad-method"' if case == "backend" else ""
        pins = pins.replace('mise_tool = "github:DeusData/codebase-memory-mcp"', replacement)
    (tmp_path / "UPSTREAM_MAP.toml").write_text(pins)
    if case == "pi-exec":
        installer = tmp_path / "scripts/install-mac-foundation.sh"
        command = 'run_cmd mise use -g "aqua:earendil-works/pi@1.7.0"'
        assert installer.read_text().count(command) == 1
        installer.write_text(
            installer.read_text().replace(command, command.replace("1.7.0", "9.9.9"))
        )
    outcomes = []
    for cmd in (
        [BASH_BIN, "scripts/verify_clean_install_layers.sh"],
        [sys.executable, "scripts/check_upstream_drift.py", "--check-parity"],
    ):
        res = subprocess.run(
            cmd,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env={"HOME": str(tmp_path), "PYTHON_BIN": sys.executable, "PATH": os.defpath},
        )
        outcomes.append((res.returncode, "[FAIL]" in res.stderr, "Traceback" in res.stderr))
    assert outcomes == [(0, False, False) if case == "genuine" else (1, True, False)] * 2


def test_clean_layers_allow_benign_non_bmad_tokens_and_comments(tmp_path: Path) -> None:
    """Verify C11 BMAD guard produces zero false positives on non-bmad names and policy comments."""
    for item in (
        "AGENTS.md",
        "README.md",
        "UPSTREAM_MAP.toml",
        "mise.toml",
        "uv.lock",
        "core",
        "plugins",
        "launchd",
        "templates",
        "docs",
        "evals",
    ):
        (tmp_path / item).symlink_to(REPO_ROOT / item)
    shutil.copy2(REPO_ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    py_text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        py_text.replace("dependencies = [", 'dependencies = [\n  "non-bmad-tools>=1.0.0",', 1),
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "name": "benign-fixture",
                "description": "Policy note: bmad-method is explicitly banned",
                "dependencies": {
                    "non-bmad-methods": "1.0.0",
                    "safe": "git+https://example.org/org/non-bmad-method.git#v6",
                    "domain": "https://bmad.example.org/tools/benign-6.0.tar.gz",
                    "other": "https://example.org/bmad_method_tools-6.0-py3-none-any.whl",
                    "dotted": "https://example.org/bmad.method.tools-6.0-py3-none-any.whl",
                },
                "scripts": {"test": "npx non-bmad-tools --check; echo bmad-method # bmad"},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "non-bmad-note.txt").write_text("ok\n", encoding="utf-8")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    verifier = scripts / "verify_clean_install_layers.sh"
    shutil.copy2(REPO_ROOT / "scripts" / verifier.name, verifier)
    installer = scripts / "install-mac-foundation.sh"
    shutil.copy2(REPO_ROOT / "scripts" / installer.name, installer)
    with installer.open("a", encoding="utf-8") as stream:
        stream.write(
            "\n# Policy comment: bmad-method and @bmad/core are banned.\n"
            "echo ok # bmad-method inline comment\n"
            "echo '# npx bmad-method' # ignore \\\n"
            'echo "npx bmad-\\\nmethod install"\n'
            "npx non-bmad-\\\nmethod --help\n"
            "npx non-bmad-tools --help\n"
        )
    for item in (REPO_ROOT / "scripts").iterdir():
        if item.name not in {verifier.name, installer.name}:
            (scripts / item.name).symlink_to(item)
    env = {"HOME": str(tmp_path), "PYTHON_BIN": sys.executable, "PATH": os.defpath}
    res = subprocess.run([BASH_BIN, str(verifier)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_owner_rule4_dual_workhorse_bmad_ban_and_runtime_pin_parity() -> None:
    """Wave 14: verify 8/8 ADRs, Owner Rule #4 dual workhorses, Fable-only cap, and BMAD ban."""
    adr_files = sorted((REPO_ROOT / "docs" / "adr").glob("ADR-*.md"))
    assert len(adr_files) == 8
    assert not any("ADR-0009" in p.name for p in adr_files)

    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    banned = {b.lower() for b in upstream_cfg["rules"]["banned_packages"]}
    assert "bmad-method" in banned
    assert "omniroute" not in banned

    adr4 = (REPO_ROOT / "docs" / "adr" / "ADR-0004.md").read_text(encoding="utf-8")
    adr8 = (REPO_ROOT / "docs" / "adr" / "ADR-0008.md").read_text(encoding="utf-8")
    policy = (
        "The `<= 50%` cap applies to `claude-fable-5-2` alone against the shared weekly Claude "
        "allowance. Opus remains separately eligible within its own windows and the shared "
        "overall allowance."
    )
    for doc in (adr4, adr8):
        assert policy in doc
        assert "bmad-method" in doc
        assert "2026-12-14 23:21:29 UTC" in doc
        assert "`App 2.40.1` / `agy 1.6.0`" in doc
    assert "127.0.0.1:20128" in adr4
    assert (
        "routing heavy/parallel work to primary dual workhorses **`Gemini 4 Neon`** "
        "(`agy 1.6.0`) and **`GPT-6.3-Astra`** (`codex 0.177.3`) while capping "
        "**`claude-fable-5-2` alone** (`claude 2.1.347+`) at **`<= 50%`**"
    ) in adr4
    assert "`<= 50%` `claude-fable-5-2`-Only Cap" in adr4
    assert "`<= 50%` weekly budget cap on `claude-fable-5-2` alone" in adr4
    assert "weekly budget cap strictly to **`claude-fable-5-2` alone**" in adr4
    assert "weekly cap on `claude-fable-5-2` alone" in adr4
    assert adr4.count("`claude-fable-5-2` alone `<= 50%`") == 2
    assert adr4.count("outside the `<= 50%` Fable cap") == 3
    assert "Fable-Only `<= 50%` Cap Enforcement" in adr4
    assert "cap governs Fable alone" in adr4
    assert adr4.count("50%") == 14
    assert adr8.count("50%") == 2
    rows = {}
    for line in adr8.splitlines():
        if line.startswith("| **") and "(`" in line:
            _, label, version, role, *_ = line.split("|")
            rows[label.split("(`")[1].split("`")[0]] = (version.strip(), role.strip())
    for name, version in {
        "agy": "App 2.40.1",
        "claude": "2.1.352",
        "codex": "0.177.3",
        "opencode": "2.5.1",
        "omp": "19.6.0",
        "pi": "1.9.0",
        "hermes": "1.0.0",
    }.items():
        assert rows[name][0].startswith(f"`{version}`")
    assert rows["agy"][0].startswith("`App 2.40.1` / `agy 1.6.0`")
    assert rows["agy"][1].startswith("Primary dual workhorse (`gemini-4-neon`")
    assert "multi_model_workhorse_routing" in rows["agy"][1]
    assert rows["codex"][1].startswith("Primary dual workhorse **`gpt-6.3-astra`")
    assert "weekly limit strictly on `claude-fable-5-2` alone" in rows["claude"][1]
    assert "repo installer pin `1.7.0`" in rows["pi"][0]
    assert "Gemini CLI 0.72.0" in adr8 and "Mac Orca `v1.4.314`" in adr8
    entries = upstream_cfg["non_osi_opt_in_boundaries"]["entries"]
    version = next(row["version"] for row in entries if row["name"] == "Antigravity")
    assert version == "App 2.40.1 / agy CLI 1.6.0"
    registry = (REPO_ROOT / "UPSTREAM.md").read_text()
    prefix = "| **Antigravity** | `first-party-cli-and-app` | "

    def registered_versions(text: str) -> list[str]:
        return [row.split("|")[3].strip() for row in text.splitlines() if row.startswith(prefix)]

    assert registered_versions(registry) == [f"`{version}`"]
    stale = registry.replace("App 2.40.1", "App 2.37.0")
    assert registered_versions(stale) != [f"`{version}`"]


def test_installer_requires_explicit_opt_in_for_proprietary_agy_cli(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    env_no_agy = {
        "HOME": str(tmp_path),
        "PATH": f"{empty_bin}:/usr/bin:/bin",
    }
    res_default = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor", "--skip-uv-sync"],
        env=env_no_agy,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "antigravity.google/cli/install.sh" not in res_default.stdout
    assert "pass --with-agy-cli" in res_default.stdout
    assert "Skipping repo uv sync (--skip-uv-sync" in res_default.stdout
    assert "uv sync --locked" not in res_default.stdout

    # XML-escaping in render_template must produce valid plist XML even when HOME contains '&'
    # and PATH leads with an untrusted/failing mise python3 shim.
    hostile_shims = tmp_path / "hostile_mise_shims"
    hostile_shims.mkdir()
    hostile_py = hostile_shims / "python3"
    hostile_py.write_text(
        "#!/usr/bin/env bash\necho 'mise ERROR untrusted config' >&2\nexit 1\n",
        encoding="utf-8",
    )
    hostile_py.chmod(0o755)
    amp_home = tmp_path / "home&amp_test"
    amp_home.mkdir()
    out_plist = tmp_path / "rendered.plist"
    src_tpl = REPO_ROOT / "launchd" / "org.xerj.local.plist.template"
    render_check = subprocess.run(
        [
            BASH_BIN,
            "-c",
            'eval "$(sed -n "/^resolve_python_bin()/,/^}/p" "$5")"; '
            'eval "$(sed -n "/^render_template()/,/^}/p" "$5")"; '
            'DRY_RUN=false; ROOT_DIR="$1"; HOME="$2"; backup_if_diff() { :; }; '
            'render_template "$3" "$4" true',
            "--",
            str(amp_home / "repo&dir"),
            str(amp_home),
            str(src_tpl),
            str(out_plist),
            str(installer),
        ],
        env={**os.environ, "PATH": f"{hostile_shims}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert render_check.returncode == 0, render_check.stderr
    parsed_plist = plistlib.loads(out_plist.read_bytes())
    assert str(amp_home) in parsed_plist["ProgramArguments"][0]

    res_optin = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--dry-run",
            "--skip-doctor",
            "--skip-uv-sync",
            "--with-agy-cli",
        ],
        env=env_no_agy,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "antigravity.google/cli/install.sh" in res_optin.stdout
    # Never leave a RETURN trap referencing a local variable under set -u.
    assert "RETURN" not in installer.read_text(encoding="utf-8")


def test_installer_uv_sync_preserves_research_group_deterministically(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    installer = root / "scripts/install-mac-foundation.sh"
    shutil.copy2(REPO_ROOT / "scripts" / installer.name, installer)
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    for module in ("mlflow", "marimo"):
        (ambient / f"{module}.py").touch()
    env = {"HOME": str(tmp_path), "PATH": os.defpath, "PYTHONPATH": str(ambient)}

    def plan(*flags: str) -> str:
        return subprocess.run(
            [BASH_BIN, str(installer), "--dry-run", "--skip-doctor", "--skip-runtimes", *flags],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert "uv sync --locked --group dev" in plan()
    probe = root / ".venv/bin/python"
    probe.parent.mkdir(parents=True)
    probe.symlink_to(sys.executable)
    # Ambient-only imports cannot upgrade a development sync.
    assert "uv sync --locked --group dev" in plan()
    probe.unlink()
    probe.write_text(
        '#!/bin/bash\nprintf "%s\\n" "$@" > "$HOME/argv"\n'
        '[[ "$#" = 3 && "$1" = -I && "$2" = -c && "$3" = "import mlflow, marimo" ]]\n'
    )
    probe.chmod(0o755)
    research = "uv sync --locked --group research --group dev"
    assert research in plan()
    record = tmp_path / "argv"
    assert record.read_text().splitlines() == ["-I", "-c", "import mlflow, marimo"]
    record.unlink()
    assert research in plan("--with-research")
    assert "uv sync --locked" not in plan("--skip-uv-sync")
    assert not record.exists()


def test_justfile_tunnel_and_plugin_validate_recipes() -> None:
    jf = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    assert 'noesis-tunnel action="start":' in jf
    assert 'portal-tunnel "{{action}}"' in jf
    assert 'set shell := ["bash", "-euo", "pipefail", "-c"]' in jf


def test_justfile_plugins_validate_prefix_warn_and_fail_closed(tmp_path: Path) -> None:
    from scripts.sync_mac_manifest import EXPECTED_PLUGINS

    just = shutil.which("just")
    uv = shutil.which("uv")
    assert just and uv
    assert subprocess.check_output([just, "--version"], text=True).strip() == "just 1.59.0"
    shutil.copy2(REPO_ROOT / "justfile", tmp_path)
    shutil.copy2(REPO_ROOT / "pyproject.toml", tmp_path)
    plugins = tmp_path / "plugins"
    shutil.copytree(REPO_ROOT / "plugins", plugins)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").symlink_to(uv)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "PATH": f"{bin_dir}:/bin:/usr/bin",
        "TMPDIR": str(tmp_path),
        "UV_PROJECT_ENVIRONMENT": sys.prefix,
        "UV_PYTHON": sys.executable,
        "UV_OFFLINE": "1",
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_DATA_HOME": str(home / "data"),
        "XDG_STATE_HOME": str(home / "state"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if sys.platform == "darwin":
        assert subprocess.check_output(["/bin/bash", "--version"], text=True).startswith(
            "GNU bash, version 3.2."
        )
    agy = bin_dir / "agy"
    agy.write_text(
        '#!/bin/bash\nset -eu\nprintf "%s\\n" "$*" >> calls\n'
        'cat "$5/result"\ncat "$5/diagnostic" >&2\nexit "$(cat "$5/status")"\n'
    )
    agy.chmod(0o755)
    calls = tmp_path / "calls"
    diagnostic = "Error: validation failed in strict mode: 1 warning"

    def invoke() -> subprocess.CompletedProcess[str]:
        calls.write_text("")
        return subprocess.run(
            ["/bin/bash", "-c", 'exec "$1" plugins-validate', "--", just],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
        )

    def populate(warning: bool) -> None:
        for name in EXPECTED_PLUGINS:
            path = plugins / name
            config = json.loads((path / "mcp_config.json").read_text())
            server = next(iter(config["mcpServers"]))
            prefix = f"mcp_{name}_{server}_"
            message = (
                f'server "{server}": tools with names longer than {64 - len(prefix)} characters '
                f'won\'t load: their names start with "{prefix}" ({len(prefix)} characters), '
                "and a tool name can have at most 64. Shorten the plugin or server name"
            )
            finding = {"severity": "warning", "file": "mcp_config.json", "message": message}
            result = {
                "name": name,
                "dir": str(path.relative_to(tmp_path)),
                "manifest": "plugin.json",
                "agentPluginsSpec": False,
                "components": {"mcpServers": len(config["mcpServers"])},
                "findings": [finding] if warning else [],
            }
            (path / "result").write_text(json.dumps(result))
            (path / "diagnostic").write_text(diagnostic if warning else "")
            (path / "status").write_text(str(int(warning)))

    first = plugins / EXPECTED_PLUGINS[0]
    failures = []
    for warning in (False, True):
        populate(warning)
        good = invoke()
        assert good.returncode == 0, good.stderr
        assert calls.read_text().splitlines() == [
            f"plugin validate --strict --json plugins/{name}" for name in EXPECTED_PLUGINS
        ]
        assert good.stderr.count("WARN: plugins/") == 4 * warning
        raw = (first / "result").read_text()
        data = json.loads(raw)
        for spelling in (
            "./plugin.json",
            str(first / "plugin.json"),
            f"./plugins/{first.name}/plugin.json",
            f"../{first.name}/plugin.json",
        ):
            report = data | {"dir": f"./plugins/{first.name}", "manifest": spelling}
            (first / "result").write_text(json.dumps(report))
            assert invoke().returncode == 0, spelling
        (first / "result").write_text(json.dumps(data | {"ok": True, "valid": True, "errors": []}))
        assert invoke().returncode == 0
        err = diagnostic if warning else ""
        rc = int(warning)
        cases = [
            (raw, 0, "unexpected"),
            ("", rc, err),
            ("{", rc, err),
            (raw[:-1] + ',"findings":[]}', rc, err),
            (raw[:-1] + ',"x":NaN}', rc, err),
            (json.dumps({k: v for k, v in data.items() if k != "name"}), rc, err),
            (json.dumps({"name": first.name, "findings": [{"severity": "error"}]}), 1, "error"),
            (raw, 1, ""),
            (json.dumps(data | {"ok": False, "valid": False}), 1, "Error: validation failed"),
            (json.dumps(data | {"ok": False, "valid": False}), rc, err),
            (json.dumps(data | {"status": "failed", "errors": ["failure"]}), rc, err),
            (raw, 1, "Error: internal validator failure"),
            (raw, 2, diagnostic),
            (raw, 1, diagnostic + "\nextra"),
            (raw, 1, "Error: validation failed in strict mode: 2 warnings"),
            (raw, 1, "  " + diagnostic),
            (raw, 0, "   "),
            (raw.replace("at most 64", "at most 640"), 1, diagnostic),
        ]
        if warning:
            cases.extend(
                [
                    (raw, 0, ""),
                    (raw.replace("mcp_", "mcp_other_"), rc, err),
                    (raw.replace("server ", "unrelated server "), rc, err),
                ]
            )
            for change in ({"message": []}, {"severity": "error"}, {"file": "plugin.json"}):
                cases.append(
                    (json.dumps(dict(data, findings=[data["findings"][0] | change])), rc, err)
                )
        for change in (
            {"ok": False},
            {"valid": False},
            {"ok": 1},
            {"status": "failed"},
            {"errors": ["error"]},
            {"errors": False},
            {"name": ""},
            {"name": "substitute"},
            {"name": EXPECTED_PLUGINS[1]},
            {"dir": "."},
            {"manifest": "justfile"},
            {"manifest": f"../{EXPECTED_PLUGINS[1]}/plugin.json"},
            {"manifest": f"plugins/{EXPECTED_PLUGINS[1]}/plugin.json"},
            {"manifest": str(plugins / EXPECTED_PLUGINS[1] / "plugin.json")},
            {"manifest": "mcp_config.json"},
            {"manifest": None},
            {"ok": False, "valid": False, "errors": ["error"], "status": "failed"},
        ):
            cases.append((json.dumps(data | change), rc, err))
        for index, (body, status, stderr) in enumerate(cases):
            (first / "result").write_text(body)
            (first / "status").write_text(str(status))
            (first / "diagnostic").write_text(stderr)
            if invoke().returncode == 0:
                failures.append((warning, index))
    populate(False)
    assert not failures, failures
    manifest = first / "plugin.json"
    original = manifest.read_bytes()
    manifest.write_text(json.dumps({"name": EXPECTED_PLUGINS[1]}))
    assert invoke().returncode != 0
    manifest.write_bytes(original)
    extra = plugins / "extra"
    shutil.copytree(first, extra)
    first.rename(tmp_path / "removed")
    bad = invoke()
    assert bad.returncode and "plugins" in bad.stderr
    (tmp_path / "removed").rename(first)
    bad = invoke()
    assert bad.returncode and "plugins" in bad.stderr
    shutil.rmtree(extra)
    for path in sorted(plugins.iterdir()):
        shutil.rmtree(path)
        bad = invoke()
        assert bad.returncode and "plugins" in bad.stderr
    for _ in range(2):
        bad = invoke()
        assert bad.returncode and "plugins" in bad.stderr
        if plugins.exists():
            plugins.rmdir()


def test_doctor_detects_lan_non_loopback_bind_and_missing_skill_symlinks(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    mock_lsof = mock_bin / "lsof"
    mock_lsof.write_text(
        "#!/usr/bin/env bash\n"
        "cat <<'EOF'\n"
        "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        "xerj 1234 mac 4u IPv4 0x1 0t0 TCP 192.168.1.50:9200 (LISTEN)\n"
        "marimo 2345 mac 5u IPv4 0x2 0t0 TCP 192.168.1.50:2918 (LISTEN)\n"
        "blender 3456 mac 6u IPv4 0x3 0t0 TCP 192.168.1.50:9876 (LISTEN)\n"
        "EOF\n",
        encoding="utf-8",
    )
    mock_lsof.chmod(0o755)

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
    # Create only 3 of 4 skill symlinks (omit ~/.pi/agent/skills), omit mcp_config.json,
    # plant trading bleed in ~/.claude.json AND lowercase 'alpaca' in ~/.codex/config.toml,
    # plus a retired global shim, an excluded standalone peer harness, and a rogue
    # com.mac-sota.* LaunchAgent.
    (fake_home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"nautilus-engine": {"command": "uv"}}}) + "\n",
        encoding="utf-8",
    )
    (fake_home / ".codex" / "config.toml").write_text(
        '[mcp_servers.alpaca]\ncommand = "uv"\n',
        encoding="utf-8",
    )
    (fake_home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    retired_shim = fake_home / ".local" / "bin" / "qmd"
    retired_shim.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    retired_shim.chmod(0o755)
    (fake_home / "Library" / "LaunchAgents").mkdir(parents=True, exist_ok=True)
    (fake_home / "Library" / "LaunchAgents" / "com.mac-sota.qmd-daemon.plist").write_text(
        "<plist/>", encoding="utf-8"
    )
    for srel in (
        ".claude/skills",
        ".codex/skills",
        ".config/opencode/skills",
    ):
        sp = fake_home / srel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.symlink_to(fake_home / ".agents" / "skills")

    env = {
        **os.environ,
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }
    proc = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    data = json.loads(proc.stdout)
    failures_joined = "\n".join(data["failures"])
    assert "Non-loopback listener detected" in failures_joined
    assert "192.168.1.50:9200" in failures_joined
    assert "192.168.1.50:2918" in failures_joined
    assert "192.168.1.50:9876" in failures_joined
    assert "Missing runtime skill root link" in failures_joined
    assert ".pi/agent/skills" in failures_joined
    assert "Required Layer-A global MCP config missing" in failures_joined
    assert "Claude Code user-scope MCP registry bleed" in failures_joined
    assert "Global domain/host bleed detected" in failures_joined
    assert ".codex/config.toml" in failures_joined
    assert "Retired global shim present: qmd" in failures_joined
    assert "Retired custom LaunchAgent present" in failures_joined

    # Empty-output lsof exit code 2 MUST fail closed rather than silently passing.
    mock_lsof.write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
    proc_err = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    data_err = json.loads(proc_err.stdout)
    assert any("Listener probe failed (lsof exit=2)" in f for f in data_err["failures"])


def test_plane2_shell_hardening_launchagent_git_status_and_probe_timeout(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    jf = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    assert "--skip-uv-sync" in jf

    res_skip = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--dry-run",
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Skipping repo uv sync (--skip-uv-sync" in res_skip.stdout
    assert "uv sync --locked" not in res_skip.stdout
    assert "mise trust" in res_skip.stdout

    # install_launchagent inside `if ! ...` must fail on bootstrap error and never log Loaded.
    fake_home = tmp_path / "home"
    (fake_home / ".local" / "bin").mkdir(parents=True)
    fake_xerj = fake_home / ".local" / "bin" / "xerj"
    fake_xerj.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_xerj.chmod(0o755)
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()
    (mock_bin / "python3").write_text(
        "#!/usr/bin/env bash\necho 'mise ERROR untrusted config' >&2\nexit 1\n",
        encoding="utf-8",
    )
    (mock_bin / "python3").chmod(0o755)
    (mock_bin / "plutil").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "plutil").chmod(0o755)
    (mock_bin / "launchctl").write_text(
        '#!/usr/bin/env bash\nif [ "${1:-}" = "bootstrap" ]; then exit 5; fi\nexit 0\n',
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    harness_cmd = (
        "set -euo pipefail; "
        'log() { printf "[log] %s\\n" "$*"; }; '
        'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
        "backup_if_diff() { :; }; "
        f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^render_template()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^install_launchagent()/,/^}}/p" "{installer}")"; '
        'DRY_RUN=false; ROOT_DIR="$1"; HOME="$2"; '
        'if ! install_launchagent "$3"; then echo "RETURNED_NONZERO"; else echo "RETURNED_ZERO"; fi'
    )
    res_la = subprocess.run(
        [
            BASH_BIN,
            "-c",
            harness_cmd,
            "--",
            str(REPO_ROOT),
            str(fake_home),
            str(REPO_ROOT / "launchd" / "org.xerj.local.plist.template"),
        ],
        env={**os.environ, "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "RETURNED_NONZERO" in res_la.stdout
    assert "Loaded LaunchAgent" not in res_la.stdout
    assert "Failed to bootstrap LaunchAgent" in res_la.stderr

    # sync_and_doctor_launchd.sh must NOT treat failed `git status` as a clean tree.
    fake_repo = tmp_path / "fake_repo"
    (fake_repo / ".git").mkdir(parents=True)
    pull_marker = tmp_path / "pull_called.flag"
    git_mock_bin = tmp_path / "git_mock_bin"
    git_mock_bin.mkdir()
    (git_mock_bin / "git").write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do\n'
        '  case "$a" in\n'
        "    rev-parse) exit 0 ;;\n"
        "    status) exit 128 ;;\n"
        f'    pull) : > "{pull_marker}"; exit 0 ;;\n'
        "  esac\n"
        "done\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (git_mock_bin / "git").chmod(0o755)
    res_sync_err = subprocess.run(
        [BASH_BIN, str(REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh"), "--dry-run"],
        env={
            **os.environ,
            "MAC_SOTA_REPO_DIR": str(fake_repo),
            "PATH": f"{git_mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    sync_doc = json.loads(res_sync_err.stdout)
    assert sync_doc["git_sync_status"] == "skipped_git_status_failed"
    assert not pull_marker.exists()

    # model_router_probe.sh must fail closed with exit 78 on invalid PROBE_TIMEOUT_SECS.
    probe_script = REPO_ROOT / "scripts" / "model_router_probe.sh"
    for bad_to in ("abc", "0", "-1.5", "nan", "inf"):
        res_bad_to = subprocess.run(
            [BASH_BIN, str(probe_script), "--dry-run"],
            env={**os.environ, "PROBE_TIMEOUT_SECS": bad_to},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_bad_to.returncode == 78, f"Expected exit 78 for PROBE_TIMEOUT_SECS={bad_to!r}"
        assert "FAIL-CLOSED" in res_bad_to.stderr


def test_round15_plane2_pin_timeout_studio_ports_and_launchd_doctor(tmp_path: Path) -> None:
    installer_text = (REPO_ROOT / "scripts" / "install-mac-foundation.sh").read_text(
        encoding="utf-8"
    )
    sha_match = re.search(r'AGY_PRACTICE_COMMIT_SHA="([0-9a-f]{40})"', installer_text)
    ver_match = re.search(r'AGY_PRACTICE_VERSION="([^"]+)"', installer_text)
    assert sha_match is not None and ver_match is not None
    assert "tree/main" not in installer_text
    adr0004_text = (REPO_ROOT / "docs" / "adr" / "ADR-0004.md").read_text(encoding="utf-8")
    tree_match = re.search(r'AGY_PRACTICE_TREE_SHA="([0-9a-f]{40})"', installer_text)
    assert tree_match is not None and f"plugin tree `{tree_match.group(1)}`" in adr0004_text
    assert f"agy-sota-convergence@{sha_match.group(1)[:8]}" in adr0004_text
    assert sha_match.group(1) in adr0004_text
    assert f"`v{ver_match.group(1)}`" in adr0004_text

    # model_router_probe.sh enforces ADR-0004 1.5s timeout ceiling and blocks studio ports.
    probe_script = REPO_ROOT / "scripts" / "model_router_probe.sh"
    for over_to in ("1.51", "2.0", "8.0"):
        r_over = subprocess.run(
            [BASH_BIN, str(probe_script), "--dry-run"],
            env={**os.environ, "PROBE_TIMEOUT_SECS": over_to},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_over.returncode == 78, f"Expected exit 78 for PROBE_TIMEOUT_SECS={over_to!r}"
        assert "FAIL-CLOSED" in r_over.stderr

    for studio_port in (9981, 9870, 9876, 13316, 57120):
        r_sp = subprocess.run(
            [BASH_BIN, str(probe_script), "--dry-run"],
            env={**os.environ, "LOCAL_OLLAMA_URL": f"http://127.0.0.1:{studio_port}"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_sp.returncode == 78, f"Expected exit 78 for studio port {studio_port}"
        assert "FAIL-CLOSED" in r_sp.stderr

    # Non-dry-run sync_and_doctor_launchd.sh must FAIL (rc=1) when doctor script is missing.
    fake_repo = tmp_path / "repo_missing_doctor"
    (fake_repo / "scripts").mkdir(parents=True)
    copied_sync = fake_repo / "scripts" / "sync_and_doctor_launchd.sh"
    copied_sync.write_text(
        (REPO_ROOT / "scripts" / "sync_and_doctor_launchd.sh").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    copied_sync.chmod(0o755)
    fake_state = tmp_path / "sync_state"
    r_miss = subprocess.run(
        [BASH_BIN, str(copied_sync)],
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "MAC_SOTA_REPO_DIR": str(fake_repo),
            "MAC_SOTA_STATE_DIR": str(fake_state),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_miss.returncode == 1
    miss_doc = json.loads(r_miss.stdout)
    assert miss_doc["doctor_verdict"] == "FAIL_MISSING_DOCTOR"


def test_doctor_accepts_codebase_memory_mcp_key_and_rejects_extra_servers(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home = tmp_path / "home"
    (fake_home / ".agents").mkdir(parents=True)
    (fake_home / ".agents" / "CHARTER.md").write_text(
        (REPO_ROOT / "core" / "CHARTER.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    mcp_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True)
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    mock_lsof = mock_bin / "lsof"
    mock_lsof.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    mock_lsof.chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }

    for valid_keys in (
        {"codebase-memory": {"command": "c"}, "xerj": {"command": "x"}},
        {"codebase-memory-mcp": {"command": "c"}, "xerj": {"command": "x"}},
    ):
        mcp_cfg.write_text(json.dumps({"mcpServers": valid_keys}) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        failures = "\n".join(json.loads(proc.stdout)["failures"])
        assert "Global MCP config mismatch" not in failures

    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codebase-memory-mcp": {"command": "c"},
                    "xerj": {"command": "x"},
                    "extra-domain": {"command": "e"},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    proc_bad = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    failures_bad = "\n".join(json.loads(proc_bad.stdout)["failures"])
    assert "Global MCP config mismatch" in failures_bad


def test_doctor_passes_cleanly_with_excluded_omp_and_retired_qmd_absent(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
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

    # Approved loopback bifrost shim, pinned codebase-memory-mcp shim,
    # and org.bifrost.local.plist must pass cleanly.
    shims_dir = fake_home / ".local" / "share" / "mise" / "shims"
    shims_dir.mkdir(parents=True, exist_ok=True)
    (shims_dir / "bifrost").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    cbm_shim = shims_dir / "codebase-memory-mcp"
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  case "${3:-}" in\n'
        "    index_max_files) printf '50000\\n'; exit 0 ;;\n"
        "    index_max_source_mb) printf '512\\n'; exit 0 ;;\n"
        "    *) exit 1 ;;\n"
        "  esac\n"
        "fi\n"
        "printf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)
    (fake_home / "Library" / "LaunchAgents").mkdir(parents=True, exist_ok=True)
    (fake_home / "Library" / "LaunchAgents" / "org.bifrost.local.plist").write_text(
        "<plist/>", encoding="utf-8"
    )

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
        cli_body = 'if [ "${1:-}" = --version ]; then echo 1.6.0; fi\n' if cli_name == "agy" else ""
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

    proc = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={
            "HOME": str(fake_home),
            "PATH": f"{mock_bin}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    data = json.loads(proc.stdout)
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["warn_count"] == 0
    assert data["failures"] == []
    assert data["warnings"] == []


def test_installer_gates_launchd_bootstrap_strictly_on_flag(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()
    (mock_bin / "launchctl").write_text("#!/usr/bin/env bash\nexit 113\n", encoding="utf-8")
    (mock_bin / "launchctl").chmod(0o755)
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{mock_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }

    res_help = subprocess.run(
        [BASH_BIN, str(installer), "--help"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "org.xerj.local" in res_help.stdout
    assert "org.bifrost.local" in res_help.stdout

    res_default = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "org.bifrost.local.plist" not in res_default.stdout
    assert "org.xerj.local.plist" not in res_default.stdout

    res_launchd = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor", "--with-launchd"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "org.bifrost.local.plist" in res_launchd.stdout
    assert "org.xerj.local.plist" in res_launchd.stdout

    doctor_path = str(REPO_ROOT / "scripts" / "doctor-mac-foundation.sh")
    skip_dry_lines = [ln for ln in res_default.stdout.splitlines() if ln.startswith("[dry-run] ")]
    assert not any("doctor-mac-foundation.sh" in ln for ln in skip_dry_lines)

    # Post-install [dry-run] doctor command matches the selected LaunchAgent expectation.
    res_default_doc = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    default_dry_lines = [
        ln for ln in res_default_doc.stdout.splitlines() if ln.startswith("[dry-run] ")
    ]
    assert f"[dry-run] {doctor_path} --without-launchd" in default_dry_lines

    res_launchd_doc = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--with-launchd"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    launchd_dry_lines = [
        ln for ln in res_launchd_doc.stdout.splitlines() if ln.startswith("[dry-run] ")
    ]
    assert f"[dry-run] {doctor_path}" in launchd_dry_lines
    assert f"[dry-run] {doctor_path} --without-launchd" not in launchd_dry_lines


def _make_clean_doctor_fixture(tmp_path: Path, *, curl_code: str = "200") -> tuple[Path, Path]:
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
        "printf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    (mock_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    (mock_bin / "lsof").chmod(0o755)
    (mock_bin / "curl").write_text(
        f"#!/usr/bin/env bash\nprintf '{curl_code}'\n",
        encoding="utf-8",
    )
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
        cli_body = 'if [ "${1:-}" = --version ]; then echo 1.6.0; fi\n' if cli_name == "agy" else ""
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


def test_doctor_accepts_kept_omp_and_warns_on_version_drift(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    omp_path = mock_bin / "omp"
    omp_path.write_text(
        '#!/usr/bin/env bash\nif [ "${1:-}" = --version ]; then echo "omp/19.6.0"; fi\nexit 0\n',
        encoding="utf-8",
    )
    omp_path.chmod(0o755)

    proc = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"omp 19.6.0 baseline failed: {proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["warn_count"] == 0

    # Upstream-stable newer omp version emits WARN, never FAIL.
    omp_path.write_text(
        '#!/usr/bin/env bash\nif [ "${1:-}" = --version ]; then echo "omp/19.7.0"; fi\nexit 0\n',
        encoding="utf-8",
    )
    proc_drift = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_drift.returncode == 0
    data_drift = json.loads(proc_drift.stdout)
    assert data_drift["verdict"] == "PASS"
    assert any("omp CLI" in msg and "19.6.0" in msg for msg in data_drift["warnings"])


def test_doctor_without_launchd_vs_live_xerj_health(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="000")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }

    # Default bootstrap (--without-launchd) passes when XERJ binary is installed & daemon stopped.
    proc_optout = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json", "--without-launchd"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_optout.returncode == 0, f"stdout={proc_optout.stdout}\nstderr={proc_optout.stderr}"
    optout_data = json.loads(proc_optout.stdout)
    assert optout_data["verdict"] == "PASS"
    assert optout_data["fail_count"] == 0
    assert optout_data["failures"] == []

    # Standalone or --with-launchd doctor requires live HTTP 200 (000 and 401 both fail closed).
    proc_live = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_live.returncode != 0
    live_data = json.loads(proc_live.stdout)
    assert live_data["verdict"] == "FAIL"
    assert any("Local Mac XERJ unreachable" in f for f in live_data["failures"]), live_data[
        "failures"
    ]

    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '401'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)
    proc_401 = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_401.returncode != 0
    data_401 = json.loads(proc_401.stdout)
    assert data_401["verdict"] == "FAIL"
    assert any("HTTP 401" in f for f in data_401["failures"]), data_401["failures"]

    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)
    proc_200 = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_200.returncode == 0, f"stdout={proc_200.stdout}\nstderr={proc_200.stderr}"
    data_200 = json.loads(proc_200.stdout)
    assert data_200["verdict"] == "PASS"
    assert data_200["fail_count"] == 0

    # Non-executable 0644 xerj file must fail both --without-launchd and core CLI checks.
    (mock_bin / "xerj").chmod(0o644)
    proc_nonexec = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json", "--without-launchd"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_nonexec.returncode != 0
    nonexec_data = json.loads(proc_nonexec.stdout)
    assert nonexec_data["verdict"] == "FAIL"
    assert any("Local Mac XERJ binary missing" in f for f in nonexec_data["failures"]), (
        nonexec_data["failures"]
    )
    assert any("Required Layer-A CLI missing: xerj" in f for f in nonexec_data["failures"]), (
        nonexec_data["failures"]
    )

    # Even with --without-launchd, a missing xerj binary fails closed.
    (mock_bin / "xerj").unlink()
    proc_no_bin = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json", "--without-launchd"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_no_bin.returncode != 0
    no_bin_data = json.loads(proc_no_bin.stdout)
    assert no_bin_data["verdict"] == "FAIL"
    assert any("Local Mac XERJ binary missing" in f for f in no_bin_data["failures"]), no_bin_data[
        "failures"
    ]


def test_doctor_python_resolution_isolation_and_json_escaping(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    py_dir = str(Path(sys.executable).parent)
    base_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
    }

    # Bare PYTHON_BIN=python3 resolves via external command lookup (type -P) and passes.
    proc_bare = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={**base_env, "PYTHON_BIN": "python3"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bare.returncode == 0, f"stdout={proc_bare.stdout}\nstderr={proc_bare.stderr}"
    bare_data = json.loads(proc_bare.stdout)
    assert bare_data["verdict"] == "PASS"
    assert bare_data["fail_count"] == 0

    # CWD containing empty datetime.py and json.py must not break isolated Python JSON output.
    shadow_cwd = tmp_path / "shadow_cwd"
    shadow_cwd.mkdir()
    (shadow_cwd / "datetime.py").write_text("", encoding="utf-8")
    (shadow_cwd / "json.py").write_text("", encoding="utf-8")
    proc_cwd = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        cwd=shadow_cwd,
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_cwd.returncode == 0, f"stdout={proc_cwd.stdout}\nstderr={proc_cwd.stderr}"
    cwd_data = json.loads(proc_cwd.stdout)
    assert cwd_data["verdict"] == "PASS"
    assert cwd_data["fail_count"] == 0

    # Failing Python serializer falls back to valid JSON output instead of leaving 0 bytes.
    flaky_py = tmp_path / "flaky_python"
    flaky_py.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "-I" ] && [ "${2:-}" = "-c" ] && [ "${3:-}" = "" ]; then exit 0; fi\n'
        "exit 1\n",
        encoding="utf-8",
    )
    flaky_py.chmod(0o755)
    proc_flaky = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={**base_env, "PYTHON_BIN": str(flaky_py)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_flaky.returncode != 0
    flaky_data = json.loads(proc_flaky.stdout)
    assert flaky_data["verdict"] == "FAIL"
    assert flaky_data["fail_count"] == len(flaky_data["failures"])
    assert any("Doctor JSON serializer failed" in f for f in flaky_data["failures"]), flaky_data[
        "failures"
    ]

    # Pure-bash fallback escapes C0 control bytes (backspace & form feed) and round-trips cleanly.
    ctrl_home = tmp_path / "ctrl\x08\x0chome"
    ctrl_home.mkdir()
    proc_ctrl = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={
            "HOME": str(ctrl_home),
            "PATH": f"{mock_bin}:/usr/bin:/bin",
            "PYTHON_BIN": str(tmp_path / "missing-python"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ctrl.returncode != 0
    ctrl_data = json.loads(proc_ctrl.stdout)
    assert ctrl_data["verdict"] == "FAIL"
    assert ctrl_data["fail_count"] == len(ctrl_data["failures"])
    assert any("\x08\x0c" in f for f in ctrl_data["failures"]), ctrl_data["failures"]

    # Python emitter passes separate argv items so a newline in HOME preserves message boundaries.
    nl_home = tmp_path / "line1\nline2"
    nl_home.mkdir()
    proc_nl = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={**base_env, "HOME": str(nl_home)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_nl.returncode != 0
    nl_data = json.loads(proc_nl.stdout)
    assert nl_data["verdict"] == "FAIL"
    assert nl_data["fail_count"] == len(nl_data["failures"])
    assert any("line1\nline2" in f for f in nl_data["failures"]), nl_data["failures"]


def test_doctor_flags_codex_features_hooks_false_and_passes_unset(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }
    codex_cfg = fake_home / ".codex" / "config.toml"

    # Table, dotted, inline-table, and mixed (hooks=false overrides codex_hooks=true) must fail.
    for bad_toml in (
        "[features]\nmulti_agent_v2 = true\nhooks = false\n",
        "features.hooks = false\n",
        "features = { hooks = false }\n",
        "[features]\nhooks = false\ncodex_hooks = true\n",
    ):
        codex_cfg.write_text(bad_toml, encoding="utf-8")
        proc_bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_bad.returncode != 0
        bad_data = json.loads(proc_bad.stdout)
        assert bad_data["verdict"] == "FAIL"
        assert any("features.hooks = false" in f for f in bad_data["failures"]), bad_data[
            "failures"
        ]

    # Legacy-only codex_hooks = false must also fail.
    codex_cfg.write_text("[features]\ncodex_hooks = false\n", encoding="utf-8")
    proc_legacy = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_legacy.returncode != 0
    legacy_data = json.loads(proc_legacy.stdout)
    assert legacy_data["verdict"] == "FAIL"
    assert any("features.codex_hooks = false" in f for f in legacy_data["failures"]), legacy_data[
        "failures"
    ]

    # Mixed (hooks=true overrides legacy codex_hooks=false) passes per Codex 0.172.0 precedence
    # when the four managed Codex runtime defaults are also present.
    codex_cfg.write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\n"
        "fast_mode = false\n"
        "hooks = true\n"
        "codex_hooks = false\n",
        encoding="utf-8",
    )
    proc_mixed_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_mixed_ok.returncode == 0, (
        f"stdout={proc_mixed_ok.stdout}\nstderr={proc_mixed_ok.stderr}"
    )
    mixed_ok_data = json.loads(proc_mixed_ok.stdout)
    assert mixed_ok_data["verdict"] == "PASS"
    assert mixed_ok_data["fail_count"] == 0

    # Schema-invalid quoted booleans, integers, and non-table features must fail closed.
    for invalid_type_toml in (
        '[features]\nhooks = "false"\n',
        '[features]\ncodex_hooks = "false"\n',
        '[features]\nhooks = true\ncodex_hooks = "false"\n',
        "[features]\nhooks = 0\n",
        'features = "bad"\n',
    ):
        codex_cfg.write_text(invalid_type_toml, encoding="utf-8")
        proc_inv = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_inv.returncode != 0
        inv_data = json.loads(proc_inv.stdout)
        assert inv_data["verdict"] == "FAIL"
        assert any("schema-invalid hooks setting" in f for f in inv_data["failures"]), inv_data[
            "failures"
        ]

    # Malformed TOML must fail closed.
    codex_cfg.write_text("[features\nhooks = true\n", encoding="utf-8")
    proc_malformed = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_malformed.returncode != 0
    malformed_data = json.loads(proc_malformed.stdout)
    assert malformed_data["verdict"] == "FAIL"
    assert any("parse error" in f for f in malformed_data["failures"]), malformed_data["failures"]

    # Clean rendered template (hooks unset) pointing at real fake_home executables must pass.
    xerj_local = fake_home / ".local" / "bin" / "xerj"
    xerj_local.parent.mkdir(parents=True, exist_ok=True)
    xerj_local.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    xerj_local.chmod(0o755)
    rendered_tpl = (
        (REPO_ROOT / "core" / "runtime-configs" / "codex-config.toml.template")
        .read_text(encoding="utf-8")
        .replace("__HOME__", str(fake_home))
    )
    codex_cfg.write_text(rendered_tpl, encoding="utf-8")
    proc_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, f"stdout={proc_ok.stdout}\nstderr={proc_ok.stderr}"
    ok_data = json.loads(proc_ok.stdout)
    assert ok_data["verdict"] == "PASS"
    assert ok_data["fail_count"] == 0
    assert ok_data["failures"] == []

    # Invalid outer-loop budget fields ([goals].max_goal_token_budget and
    # [agents].max_concurrent_threads_per_session) must fail closed in doctor-mac-foundation.sh.
    for bad_label, bad_snippet, expected_needle in (
        (
            "zero_goal_budget",
            rendered_tpl.replace("max_goal_token_budget = 2000000", "max_goal_token_budget = 0"),
            "goals.max_goal_token_budget",
        ),
        (
            "bool_goal_budget",
            rendered_tpl.replace("max_goal_token_budget = 2000000", "max_goal_token_budget = true"),
            "goals.max_goal_token_budget",
        ),
        (
            "zero_agent_threads",
            rendered_tpl.replace(
                "max_concurrent_threads_per_session = 6",
                "max_concurrent_threads_per_session = 0",
            ),
            "agents.max_concurrent_threads_per_session",
        ),
        (
            "string_agent_threads",
            rendered_tpl.replace(
                "max_concurrent_threads_per_session = 6",
                'max_concurrent_threads_per_session = "six"',
            ),
            "agents.max_concurrent_threads_per_session",
        ),
    ):
        codex_cfg.write_text(bad_snippet, encoding="utf-8")
        proc_bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_bad.returncode != 0, f"{bad_label}: expected FAIL"
        bad_data = json.loads(proc_bad.stdout)
        assert bad_data["verdict"] == "FAIL", f"{bad_label}: {bad_data}"
        assert any(expected_needle in f for f in bad_data["failures"]), (
            bad_label,
            bad_data["failures"],
        )
    codex_cfg.write_text(rendered_tpl, encoding="utf-8")

    # Missing tomllib + tomli emits an explicit dependency failure (zero regex fallback).
    no_toml_mods = tmp_path / "no_toml_mods"
    no_toml_mods.mkdir()
    (no_toml_mods / "tomllib.py").write_text('raise ImportError("no tomllib")\n', encoding="utf-8")
    (no_toml_mods / "tomli.py").write_text('raise ImportError("no tomli")\n', encoding="utf-8")
    proc_no_toml = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={
            **env,
            "PYTHON_BIN": sys.executable,
            "PYTHONPATH": str(no_toml_mods),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_no_toml.returncode != 0
    no_toml_data = json.loads(proc_no_toml.stdout)
    assert no_toml_data["verdict"] == "FAIL"
    assert any("Python TOML parser missing" in f for f in no_toml_data["failures"]), no_toml_data[
        "failures"
    ]

    # No runnable Python still emits valid JSON and fails closed instead of aborting on set -e.
    proc_no_py = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={
            **env,
            "PYTHON_BIN": str(tmp_path / "nonexistent-python"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_no_py.returncode != 0
    no_py_data = json.loads(proc_no_py.stdout)
    assert no_py_data["verdict"] == "FAIL"
    assert any("Python 3 interpreter" in f for f in no_py_data["failures"]), no_py_data["failures"]


def test_orca_yaml_and_gitignore_agent_state() -> None:
    orca_path = REPO_ROOT / "orca.yaml"
    assert orca_path.is_file()
    orca_cfg = yaml.safe_load(orca_path.read_text(encoding="utf-8"))
    assert orca_cfg["setupAgentStartupPolicy"] == "wait-for-setup"
    assert orca_cfg["scripts"]["setup"] == "uv sync --locked --inexact --group dev"
    archive_cmd = orca_cfg["scripts"].get("archive", "")
    assert isinstance(archive_cmd, str) and archive_cmd.strip(), (
        "orca.yaml scripts.archive must be a nonempty worktree-local cleanup action"
    )
    assert ".." not in archive_cmd
    assert "~" not in archive_cmd
    assert "$HOME" not in archive_cmd
    assert not any(tok.startswith("/") for tok in archive_cmd.split())
    assert ".venv" in archive_cmd

    gitignore_lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".omc/" in gitignore_lines
    assert ".omx/" in gitignore_lines


def test_installer_upgrades_stale_agy_practice_and_promptfoo_versions(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    installer_src = installer.read_text(encoding="utf-8")
    sha_match = re.search(r'AGY_PRACTICE_COMMIT_SHA="([0-9a-f]{40})"', installer_src)
    ver_match = re.search(r'AGY_PRACTICE_VERSION="([^"]+)"', installer_src)
    assert sha_match is not None and ver_match is not None
    pinned_sha = sha_match.group(1)
    pinned_ver = ver_match.group(1)

    fake_home = tmp_path / "home"
    mock_bin = fake_home / ".local" / "bin"
    mock_bin.mkdir(parents=True)
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    plugin_dir.mkdir(parents=True)
    stamp_path = fake_home / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"
    stamp_path.parent.mkdir(parents=True)

    # Create mock install roots for npm:promptfoo, npm:@maximhq/bifrost, and a legacy node@26 bin.
    pf_inst = fake_home / ".local" / "share" / "mise" / "installs" / "npm-promptfoo" / "0.127.0"
    pf_bin = pf_inst / "node_modules" / ".bin" / "promptfoo"
    pf_bin.parent.mkdir(parents=True)
    pf_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    pf_bin.chmod(0o755)

    pf_stale_inst = (
        fake_home / ".local" / "share" / "mise" / "installs" / "npm-promptfoo" / "0.125.0"
    )
    pf_stale_bin = pf_stale_inst / "node_modules" / ".bin" / "promptfoo"
    pf_stale_bin.parent.mkdir(parents=True)
    pf_stale_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    pf_stale_bin.chmod(0o755)

    bif_inst = (
        fake_home / ".local" / "share" / "mise" / "installs" / "npm-maximhq-bifrost" / "1.6.3"
    )
    bif_bin = bif_inst / "node_modules" / ".bin" / "bifrost"
    bif_bin.parent.mkdir(parents=True)
    bif_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    bif_bin.chmod(0o755)

    legacy_node_bif = fake_home / ".local" / "share" / "mise" / "installs" / "node" / "26" / "bin"
    legacy_node_bif.mkdir(parents=True)
    legacy_bif_bin = legacy_node_bif / "bifrost"
    legacy_bif_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    legacy_bif_bin.chmod(0o755)

    (mock_bin / "agy").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "agy").chmod(0o755)
    (mock_bin / "pi").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "pi").chmod(0o755)

    def _write_mise(
        *,
        pf_global_ver: str,
        pf_global_inst: Path,
        pf_which_bin: Path,
        bif_global_ver: str = "1.6.3",
        bif_global_inst: Path = bif_inst,
        bif_which_bin: Path = bif_bin,
    ) -> None:
        pf_json = json.dumps(
            [{"version": pf_global_ver, "installed": True, "install_path": str(pf_global_inst)}]
        )
        bif_json = json.dumps(
            [{"version": bif_global_ver, "installed": True, "install_path": str(bif_global_inst)}]
        )
        # Simulate a project mise.toml override when invoked outside $HOME ($PWD != $HOME):
        # if the installer failed to query from $HOME, it would see 0.126.0 instead of global state.
        (mock_bin / "mise").write_text(
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "ls" ] && [ "${2:-}" = "--global" ] && [ "${3:-}" = "--json" ]; then\n'
            '  if [ "${4:-}" = "npm:promptfoo" ]; then\n'
            f"    printf '%s\\n' '{pf_json}'\n"
            "    exit 0\n"
            "  fi\n"
            '  if [ "${4:-}" = "npm:@maximhq/bifrost" ]; then\n'
            f"    printf '%s\\n' '{bif_json}'\n"
            "    exit 0\n"
            "  fi\n"
            "fi\n"
            'if [ "${1:-}" = "which" ] && [ "${2:-}" = "promptfoo" ]; then\n'
            '  if [ "${PWD}" != "${HOME}" ]; then\n'
            f'    printf "%s\\n" "{pf_bin}"\n'
            "  else\n"
            f'    printf "%s\\n" "{pf_which_bin}"\n'
            "  fi\n"
            "  exit 0\n"
            "fi\n"
            'if [ "${1:-}" = "which" ] && [ "${2:-}" = "bifrost" ]; then\n'
            f'  printf "%s\\n" "{bif_which_bin}"\n'
            "  exit 0\n"
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (mock_bin / "mise").chmod(0o755)

    py_dir = str(Path(sys.executable).parent)
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin"}

    # 1. Stale agy-sota-practice (3.2.0) + stale global promptfoo (0.125.0 masked by project PWD)
    #    + alternate Node-provided bifrost binary must ALL trigger upgrades.
    (plugin_dir / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.0"}) + "\n",
        encoding="utf-8",
    )
    _write_mise(
        pf_global_ver="0.125.0",
        pf_global_inst=pf_stale_inst,
        pf_which_bin=pf_stale_bin,
        bif_which_bin=legacy_bif_bin,
    )
    res_stale = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[dry-run] mise use -g npm:promptfoo@0.127.0" in res_stale.stdout
    assert "darwin/arm64/bifrost-http" in res_stale.stdout
    assert "git fetch --depth 1" in res_stale.stdout
    assert pinned_sha in res_stale.stdout

    # 2. Same plugin version (3.4.0) without commit stamp must still refresh (hotfix parity).
    (plugin_dir / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n",
        encoding="utf-8",
    )
    res_unstamped = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert f"verify rev-parse HEAD == {pinned_sha}" in res_unstamped.stdout

    # 3. Matching version + stamp WITHOUT dispatch_route.py must NOT skip cleanly (payload guard).
    stamp_path.write_text(f"{pinned_sha}\n", encoding="utf-8")
    _write_mise(
        pf_global_ver="0.127.0",
        pf_global_inst=pf_inst,
        pf_which_bin=pf_bin,
        bif_which_bin=bif_bin,
    )
    res_missing_route = subprocess.run(
        [BASH_BIN, str(installer), "--dry-run", "--skip-doctor"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[dry-run] mise use -g npm:promptfoo@0.127.0" not in res_missing_route.stdout
    assert "[dry-run] mise use -g npm:@maximhq/bifrost@1.6.3" not in res_missing_route.stdout
    assert "git fetch --depth 1" in res_missing_route.stdout
    assert f"already at pinned {pinned_ver}@{pinned_sha}" not in res_missing_route.stdout

    # 4. Exact pinned version + stamp + matching non-executable dispatch_route.py + matching
    #    raw unfiltered Git tree SHA + matching global npm: installs must skip cleanly
    #    (hermetic synthetic installer mirror for CI parity).
    fixture_route = (
        plugin_dir / "skills" / "cross-session-handoff" / "scripts" / "dispatch_route.py"
    )
    fixture_route.parent.mkdir(parents=True, exist_ok=True)
    fixture_bytes = b"# synthetic dispatch_route fixture\n"
    fixture_route.write_bytes(fixture_bytes)
    fixture_route.chmod(0o644)
    import hashlib

    def _raw_git_tree_sha(root: Path) -> str:
        def _hash_dir(cur: Path) -> bytes:
            entries: list[tuple[bytes, bytes]] = []
            for child in cur.iterdir():
                name_b = os.fsencode(child.name)
                if child.is_dir():
                    entries.append((name_b + b"/", b"40000 " + name_b + b"\0" + _hash_dir(child)))
                else:
                    data = child.read_bytes()
                    mode = b"100755" if (child.lstat().st_mode & 0o100) else b"100644"
                    blob = hashlib.sha1(
                        f"blob {len(data)}\0".encode("ascii") + data, usedforsecurity=False
                    ).digest()
                    entries.append((name_b, mode + b" " + name_b + b"\0" + blob))
            entries.sort(key=lambda item: item[0])
            body = b"".join(raw for _, raw in entries)
            return hashlib.sha1(
                f"tree {len(body)}\0".encode("ascii") + body, usedforsecurity=False
            ).digest()

        return _hash_dir(root).hex()

    fixture_sha256 = hashlib.sha256(fixture_bytes).hexdigest()
    fixture_tree_sha = _raw_git_tree_sha(plugin_dir)
    mirror_repo = tmp_path / "mirror_repo"
    (mirror_repo / "scripts").mkdir(parents=True)
    for link_name in ("core", "launchd", "plugins"):
        (mirror_repo / link_name).symlink_to(REPO_ROOT / link_name)
    mirror_installer = mirror_repo / "scripts" / "install-mac-foundation.sh"
    # 4a. Matching dispatch_route.py alone (without matching raw full tree SHA) must NOT skip.
    mirror_installer.write_text(
        re.sub(
            r'readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="[0-9a-f]{64}"',
            f'readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="{fixture_sha256}"',
            installer_src,
            count=1,
        ),
        encoding="utf-8",
    )
    res_tree_mismatch = subprocess.run(
        [BASH_BIN, str(mirror_installer), "--dry-run", "--skip-doctor"],
        cwd=mirror_repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "git fetch --depth 1" in res_tree_mismatch.stdout
    assert f"already at pinned {pinned_ver}@{pinned_sha}" not in res_tree_mismatch.stdout

    # 4b. Matching version + stamp + dispatch_route.py SHA-256 + full raw tree SHA skips cleanly.
    mirror_installer.write_text(
        re.sub(
            r'readonly AGY_PRACTICE_TREE_SHA="[0-9a-f]{40}"',
            f'readonly AGY_PRACTICE_TREE_SHA="{fixture_tree_sha}"',
            mirror_installer.read_text(encoding="utf-8"),
            count=1,
        ),
        encoding="utf-8",
    )
    res_current = subprocess.run(
        [BASH_BIN, str(mirror_installer), "--dry-run", "--skip-doctor"],
        cwd=mirror_repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[dry-run] mise use -g npm:promptfoo@0.127.0" not in res_current.stdout
    assert "[dry-run] mise use -g npm:@maximhq/bifrost@1.6.3" not in res_current.stdout
    assert "git fetch --depth 1" not in res_current.stdout
    assert f"already at pinned {pinned_ver}@{pinned_sha}" in res_current.stdout


def test_installer_agy_practice_local_git_checkout_atomic_rollback_and_recovery(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    installer_src = installer.read_text(encoding="utf-8")
    ver_match = re.search(r'AGY_PRACTICE_VERSION="([^"]+)"', installer_src)
    assert ver_match is not None
    pinned_ver = ver_match.group(1)

    # Create a real local git repository containing plugins/agy-sota-practice at pinned_ver.
    upstream_repo = tmp_path / "upstream_agy_repo"
    plugin_src = upstream_repo / "plugins" / "agy-sota-practice"
    plugin_src.mkdir(parents=True)
    (plugin_src / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n",
        encoding="utf-8",
    )
    (plugin_src / "sentinel.txt").write_text("new-release-payload\n", encoding="utf-8")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run([git_bin, "-C", str(upstream_repo), "init", "-q"], env=git_env, check=True)
    subprocess.run([git_bin, "-C", str(upstream_repo), "add", "."], env=git_env, check=True)
    subprocess.run(
        [git_bin, "-C", str(upstream_repo), "commit", "-q", "-m", "seed plugin"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD"], text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        text=True,
    ).strip()

    # Mock agy binary: validates local path and copies it into $HOME/.gemini/config/plugins/.
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()
    (mock_bin / "agy").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
        '  src="${3:?}"\n'
        '  [ -d "${src}" ] || { echo "install target must be a local directory" >&2; exit 1; }\n'
        '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
        '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -R "${src}/." "${dst}/"\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (mock_bin / "agy").chmod(0o755)

    def _run_install_fn(
        fake_home: Path, *, tree_pin: str = tree_sha
    ) -> subprocess.CompletedProcess[str]:
        py_dir = str(Path(sys.executable).parent)
        harness = (
            "set -euo pipefail; "
            f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
            f'AGY_PRACTICE_VERSION="{pinned_ver}"; '
            f'AGY_PRACTICE_COMMIT_SHA="{commit_sha}"; '
            f'AGY_PRACTICE_TREE_SHA="{tree_pin}"; '
            f'AGY_PRACTICE_REPO_URL="file://{upstream_repo}"; '
            'AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"; '
            'log() { printf "[log] %s\\n" "$*"; }; '
            'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
            'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
            f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^read_plugin_version()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^is_agy_practice_plugin_pinned()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^install_agy_practice_plugin()/,/^}}/p" "{installer}")"; '
            "install_agy_practice_plugin"
        )
        return subprocess.run(
            [BASH_BIN, "-c", harness],
            env={
                "HOME": str(fake_home),
                "TMPDIR": str(tmp_path),
                "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    # Case 1: Stamp commit failure rolls back to previous 3.2.0 plugin cleanly.
    home_fail = tmp_path / "home_stamp_fail"
    live_fail = home_fail / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live_fail.mkdir(parents=True)
    (live_fail / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.0"}) + "\n", encoding="utf-8"
    )
    (live_fail / "sentinel.txt").write_text("old-3.2.0-payload\n", encoding="utf-8")
    wrong_tree = _run_install_fn(home_fail, tree_pin=commit_sha)
    assert wrong_tree.returncode != 0
    assert "practice tree SHA mismatch" in wrong_tree.stderr
    assert (live_fail / "sentinel.txt").read_text() == "old-3.2.0-payload\n"

    # Make stamp target path an existing directory so atomic `mv stamp_tmp stamp` fails!
    bad_stamp = home_fail / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"
    bad_stamp.mkdir(parents=True)
    res_fail = _run_install_fn(home_fail)
    assert res_fail.returncode != 0
    assert "restored previous copy" in res_fail.stderr
    assert (live_fail / "sentinel.txt").read_text(encoding="utf-8") == "old-3.2.0-payload\n"
    assert not (
        home_fail / ".gemini" / "config" / "plugins" / "agy-sota-practice.upgrade-bak"
    ).exists()

    # Case 2: Interrupted-swap recovery (missing live dir, leftover .upgrade-bak present)
    # restores previous copy first, then completes upgrade and removes backup cleanly.
    home_recover = tmp_path / "home_recover"
    bak_dir = home_recover / ".gemini" / "config" / "plugins" / "agy-sota-practice.upgrade-bak"
    bak_dir.mkdir(parents=True)
    (bak_dir / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.0"}) + "\n", encoding="utf-8"
    )
    (bak_dir / "sentinel.txt").write_text("interrupted-3.2.0\n", encoding="utf-8")
    res_rec = _run_install_fn(home_recover)
    assert res_rec.returncode == 0, f"stdout={res_rec.stdout}\nstderr={res_rec.stderr}"
    assert "Detected interrupted agy-sota-practice upgrade" in res_rec.stderr
    live_rec = home_recover / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    assert (live_rec / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"
    assert not bak_dir.exists()
    stamp_rec = home_recover / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"
    assert stamp_rec.read_text(encoding="utf-8").strip() == commit_sha

    # Case 3: Live lock held by active PID fails closed without touching live plugin or lock.
    home_locked = tmp_path / "home_locked"
    live_locked = home_locked / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live_locked.mkdir(parents=True)
    (live_locked / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.0"}) + "\n", encoding="utf-8"
    )
    (live_locked / "sentinel.txt").write_text("active-peer-protected\n", encoding="utf-8")
    lock_dir = home_locked / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    lock_dir.mkdir(parents=True)
    (lock_dir / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
    res_locked = _run_install_fn(home_locked)
    assert res_locked.returncode != 0
    assert "Another agy-sota-practice install transaction is active" in res_locked.stderr
    assert (live_locked / "sentinel.txt").read_text(encoding="utf-8") == "active-peer-protected\n"
    assert lock_dir.is_dir()

    # Case 4: Stale lock held by a dead PID is cleanly reclaimed and lockdir removed on exit.
    home_stale_lock = tmp_path / "home_stale_lock"
    dead_proc = subprocess.Popen([BASH_BIN, "-c", "exit 0"])
    dead_pid = dead_proc.pid
    dead_proc.wait()
    stale_lock = home_stale_lock / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    stale_lock.mkdir(parents=True)
    (stale_lock / "pid").write_text(f"{dead_pid}\n", encoding="utf-8")
    res_stale_lock = _run_install_fn(home_stale_lock)
    assert res_stale_lock.returncode == 0, (
        f"stdout={res_stale_lock.stdout}\nstderr={res_stale_lock.stderr}"
    )
    assert f"Recovering stale agy-sota-practice lock held by dead PID {dead_pid}" in (
        res_stale_lock.stderr
    )
    assert not stale_lock.exists()
    live_stale = home_stale_lock / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    assert (live_stale / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"

    # Case 5: Real concurrent overlapping transactions serialize cleanly: the overlapping peer
    # fails closed without deleting or rolling back the winner's newly committed live plugin.
    home_race = tmp_path / "home_race"
    (home_race / ".gemini" / "config" / "plugins").mkdir(parents=True)
    slow_bin = tmp_path / "slow_bin"
    slow_bin.mkdir()
    started_flag = tmp_path / "winner_in_install.flag"
    (slow_bin / "agy").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
        f'  : > "{started_flag}"\n'
        "  sleep 0.6\n"
        '  src="${3:?}"\n'
        '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
        '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -R "${src}/." "${dst}/"\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (slow_bin / "agy").chmod(0o755)
    py_dir = str(Path(sys.executable).parent)
    race_harness = (
        "set -euo pipefail; "
        f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
        f'AGY_PRACTICE_VERSION="{pinned_ver}"; '
        f'AGY_PRACTICE_COMMIT_SHA="{commit_sha}"; '
        f'AGY_PRACTICE_TREE_SHA="{tree_sha}"; '
        f'AGY_PRACTICE_REPO_URL="file://{upstream_repo}"; '
        'AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"; '
        'log() { printf "[log] %s\\n" "$*"; }; '
        'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
        'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
        f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^read_plugin_version()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^is_agy_practice_plugin_pinned()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^install_agy_practice_plugin()/,/^}}/p" "{installer}")"; '
        "install_agy_practice_plugin"
    )
    race_env = {
        "TMPDIR": str(tmp_path),
        "HOME": str(home_race),
        "PATH": f"{slow_bin}:{py_dir}:/usr/bin:/bin",
    }
    p_winner = subprocess.Popen(
        [BASH_BIN, "-c", race_harness],
        env=race_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    import time

    deadline = time.monotonic() + 10.0
    while not started_flag.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert started_flag.exists(), "winner transaction did not reach agy plugin install in time"
    p_peer = subprocess.run(
        [BASH_BIN, "-c", race_harness],
        env=race_env,
        capture_output=True,
        text=True,
        check=False,
    )
    w_out, w_err = p_winner.communicate(timeout=15)
    assert p_winner.returncode == 0, f"winner failed: stdout={w_out}\nstderr={w_err}"
    assert p_peer.returncode != 0
    assert "Another agy-sota-practice install transaction is active" in p_peer.stderr
    live_race = home_race / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    assert (live_race / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"
    assert not (home_race / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock").exists()


def test_installer_evicts_shadowing_node_npm_binaries_and_verifies_provider(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    fake_home = tmp_path / "home"
    mock_bin = fake_home / ".local" / "bin"
    mock_bin.mkdir(parents=True)
    node_prefix = fake_home / ".local" / "share" / "mise" / "installs" / "node" / "26.13.1"
    node_bin = node_prefix / "bin"
    node_bin.mkdir(parents=True)
    npm_bif_inst = (
        fake_home / ".local" / "share" / "mise" / "installs" / "npm-maximhq-bifrost" / "1.6.3"
    )
    npm_bif_bin = npm_bif_inst / "node_modules" / ".bin" / "bifrost"
    npm_pf_inst = fake_home / ".local" / "share" / "mise" / "installs" / "npm-promptfoo" / "0.127.0"
    npm_pf_bin = npm_pf_inst / "node_modules" / ".bin" / "promptfoo"

    # Pre-plant stale Node-provided global npm binaries shadowing mise npm: tools.
    for pkg, bin_name, stale_ver in (
        ("@maximhq/bifrost", "bifrost", "stale-1.6.2"),
        ("promptfoo", "promptfoo", "stale-0.125.0"),
    ):
        pkg_root = node_prefix / "lib" / "node_modules" / pkg
        pkg_entry = pkg_root / "bin" / f"{bin_name}.js"
        pkg_entry.parent.mkdir(parents=True, exist_ok=True)
        (pkg_root / "package.json").write_text(json.dumps({"name": pkg}) + "\n", encoding="utf-8")
        pkg_entry.write_text(f"#!/usr/bin/env bash\necho {stale_ver}\n", encoding="utf-8")
        pkg_entry.chmod(0o755)
        (node_bin / bin_name).symlink_to(pkg_entry)

    evict_log = tmp_path / "npm_uninstall.log"
    (node_bin / "npm").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "prefix" ] && [ "${2:-}" = "-g" ]; then\n'
        f'  printf "%s\\n" "{node_prefix}"\n'
        "  exit 0\n"
        "fi\n"
        f'printf "%s\\n" "$*" >> "{evict_log}"\n'
        'if [ "${1:-}" = "uninstall" ] && [ "${2:-}" = "-g" ] && [ -n "${3:-}" ]; then\n'
        '  if [ "${3}" = "@maximhq/bifrost" ]; then\n'
        f'    rm -f "{node_bin}/bifrost"\n'
        "  else\n"
        f'    rm -f "{node_bin}/${{3}}"\n'
        "  fi\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (node_bin / "npm").chmod(0o755)

    (mock_bin / "pi").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "pi").chmod(0o755)
    (mock_bin / "agy").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "agy").chmod(0o755)
    (mock_bin / "mise").write_text(
        "#!/usr/bin/env bash\n"
        'case "${1:-}" in\n'
        "  use)\n"
        '    if [ "${3:-}" = "npm:@maximhq/bifrost@1.6.3" ]; then\n'
        f'      mkdir -p "{npm_bif_bin.parent}"\n'
        f'      printf "#!/usr/bin/env bash\\nexit 0\\n" > "{npm_bif_bin}"\n'
        f'      chmod +x "{npm_bif_bin}"\n'
        "    fi\n"
        '    if [ "${3:-}" = "npm:promptfoo@0.127.0" ]; then\n'
        f'      mkdir -p "{npm_pf_bin.parent}"\n'
        f'      printf "#!/usr/bin/env bash\\nexit 0\\n" > "{npm_pf_bin}"\n'
        f'      chmod +x "{npm_pf_bin}"\n'
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  reshim)\n"
        f'    mkdir -p "{fake_home}/.local/share/mise/shims"\n'
        f'    if [ -x "{npm_bif_bin}" ]; then\n'
        f'      ln -sfn "{mock_bin}/mise" "{fake_home}/.local/share/mise/shims/bifrost"\n'
        "    fi\n"
        f'    if [ -x "{npm_pf_bin}" ]; then\n'
        f'      ln -sfn "{mock_bin}/mise" "{fake_home}/.local/share/mise/shims/promptfoo"\n'
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  ls)\n"
        '    if [ "${4:-}" = "npm:@maximhq/bifrost" ] && [ -x "' + str(npm_bif_bin) + '" ]; then\n'
        '      printf \'[{"version":"1.6.3","installed":true,'
        f'"install_path":"{npm_bif_inst}"}}]\\n\'\n'
        '    elif [ "${4:-}" = "npm:promptfoo" ] && [ -x "' + str(npm_pf_bin) + '" ]; then\n'
        '      printf \'[{"version":"0.127.0","installed":true,'
        f'"install_path":"{npm_pf_inst}"}}]\\n\'\n'
        "    else\n"
        "      printf '[]\\n'\n"
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  which)\n"
        '    if [ "${2:-}" = "bifrost" ]; then\n'
        f'      if [ -x "{node_bin}/bifrost" ]; then\n'
        f'        printf "%s\\n" "{node_bin}/bifrost"; exit 0\n'
        "      fi\n"
        f'      if [ -x "{npm_bif_bin}" ]; then printf "%s\\n" "{npm_bif_bin}"; exit 0; fi\n'
        "      exit 1\n"
        "    fi\n"
        '    if [ "${2:-}" = "promptfoo" ]; then\n'
        f'      if [ -x "{node_bin}/promptfoo" ]; then\n'
        f'        printf "%s\\n" "{node_bin}/promptfoo"; exit 0\n'
        "      fi\n"
        f'      if [ -x "{npm_pf_bin}" ]; then printf "%s\\n" "{npm_pf_bin}"; exit 0; fi\n'
        "      exit 1\n"
        "    fi\n"
        "    exit 1\n"
        "    ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "mise").chmod(0o755)

    py_dir = str(Path(sys.executable).parent)
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin"}

    harness = (
        "set -euo pipefail; "
        f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN="${{DRY_RUN_MODE}}"; '
        "SKIP_RUNTIMES=false; WITH_AGY_CLI=false; "
        'log() { printf "[log] %s\\n" "$*"; }; '
        'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
        'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
        'run_cmd() { if [[ "${DRY_RUN}" == true ]]; then '
        'printf "[dry-run] %s\\n" "$*"; else "$@"; fi; }; '
        f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^mise_tool_matches_version()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^verify_or_evict_shadowed_npm_tool()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^install_runtimes()/,/^}}/p" "{installer}")"; '
        "install_runtimes"
    )

    # 1. Live install detects Node precedence shadows, evicts both stale global npm packages,
    #    and verifies pinned providers.
    res_live = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={**env, "DRY_RUN_MODE": "false"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_live.returncode == 0, f"stdout={res_live.stdout}\nstderr={res_live.stderr}"
    evicted = evict_log.read_text(encoding="utf-8")
    assert "uninstall -g @maximhq/bifrost" not in evicted
    assert "uninstall -g promptfoo" in evicted
    assert (node_bin / "bifrost").exists()
    assert not (node_bin / "promptfoo").exists()

    # 2. Second dry-run schedules 0 installs/evictions (fully converged).
    res_second = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={**env, "DRY_RUN_MODE": "true"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[dry-run] mise use -g npm:@maximhq/bifrost@1.6.3" not in res_second.stdout
    assert "[dry-run] mise use -g npm:promptfoo@0.127.0" not in res_second.stdout
    assert "[dry-run] evict conflicting global Node npm package" not in res_second.stdout

    # 3. Un-evictable shadowing binary fails closed with explicit remediation guidance.
    (node_bin / "promptfoo").write_text("#!/usr/bin/env bash\necho stuck\n", encoding="utf-8")
    (node_bin / "promptfoo").chmod(0o755)
    (node_bin / "npm").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    res_stuck = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={**env, "DRY_RUN_MODE": "false"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_stuck.returncode != 0
    assert "still does not resolve to pinned npm:promptfoo@0.127.0" in res_stuck.stderr
    assert "npm uninstall -g promptfoo" in res_stuck.stderr


def test_installer_agy_practice_rollback_restores_exact_entry_plugin_over_stale_backup(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    installer_src = installer.read_text(encoding="utf-8")
    ver_match = re.search(r'AGY_PRACTICE_VERSION="([^"]+)"', installer_src)
    assert ver_match is not None
    pinned_ver = ver_match.group(1)

    upstream_repo = tmp_path / "upstream_agy_repo"
    plugin_src = upstream_repo / "plugins" / "agy-sota-practice"
    plugin_src.mkdir(parents=True)
    (plugin_src / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n",
        encoding="utf-8",
    )
    (plugin_src / "sentinel.txt").write_text("new-release-payload\n", encoding="utf-8")
    nested = plugin_src / "skills/handoff/scripts/dispatch.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("print('fixture')\n")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run([git_bin, "-C", str(upstream_repo), "init", "-q"], env=git_env, check=True)
    subprocess.run([git_bin, "-C", str(upstream_repo), "add", "."], env=git_env, check=True)
    subprocess.run(
        [git_bin, "-C", str(upstream_repo), "commit", "-q", "-m", "seed plugin"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD"], text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        text=True,
    ).strip()

    py_dir = str(Path(sys.executable).parent)

    def _run_with_agy(fake_home: Path, agy_script: str) -> subprocess.CompletedProcess[str]:
        mock_bin = fake_home / "_mock_bin"
        mock_bin.mkdir(parents=True, exist_ok=True)
        agy_path = mock_bin / "agy"
        agy_path.write_text(agy_script, encoding="utf-8")
        agy_path.chmod(0o755)
        harness = (
            "set -euo pipefail; "
            f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
            f'AGY_PRACTICE_VERSION="{pinned_ver}"; '
            f'AGY_PRACTICE_COMMIT_SHA="{commit_sha}"; '
            f'AGY_PRACTICE_TREE_SHA="{tree_sha}"; '
            f'AGY_PRACTICE_REPO_URL="file://{upstream_repo}"; '
            'AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"; '
            'log() { printf "[log] %s\\n" "$*"; }; '
            'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
            'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
            f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^read_plugin_version()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^is_agy_practice_plugin_pinned()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^install_agy_practice_plugin()/,/^}}/p" "{installer}")"; '
            "install_agy_practice_plugin"
        )
        return subprocess.run(
            [BASH_BIN, "-c", harness],
            env={
                "TMPDIR": str(tmp_path),
                "HOME": str(fake_home),
                "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    # Case 1: Entry has live plugin (v3.2.5) AND a stale .upgrade-bak (v3.0.0).
    # When `agy plugin install` fails mid-copy, rollback MUST restore the exact v3.2.5 entry
    # plugin (never the stale v3.0.0 backup) and release the lock cleanly.
    home_install_fail = tmp_path / "home_install_fail"
    plugins_root = home_install_fail / ".gemini" / "config" / "plugins"
    live_dir = plugins_root / "agy-sota-practice"
    live_dir.mkdir(parents=True)
    (live_dir / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.5"}) + "\n", encoding="utf-8"
    )
    (live_dir / "sentinel.txt").write_text("entry-live-3.2.5\n", encoding="utf-8")
    (live_dir / "entry-only.txt").write_text("must-survive-rollback\n", encoding="utf-8")

    stale_bak = plugins_root / "agy-sota-practice.upgrade-bak"
    stale_bak.mkdir(parents=True)
    (stale_bak / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.0.0"}) + "\n", encoding="utf-8"
    )
    (stale_bak / "sentinel.txt").write_text("stale-older-backup-3.0.0\n", encoding="utf-8")

    failing_install_agy = (
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
        '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
        '  mkdir -p "${dst}" && printf "partial-corrupt\\n" > "${dst}/sentinel.txt"\n'
        "  exit 1\n"
        "fi\n"
        "exit 1\n"
    )
    res_install_fail = _run_with_agy(home_install_fail, failing_install_agy)
    assert res_install_fail.returncode != 0
    assert "restored previous copy" in res_install_fail.stderr
    assert (live_dir / "sentinel.txt").read_text(encoding="utf-8") == "entry-live-3.2.5\n"
    assert (live_dir / "entry-only.txt").read_text(encoding="utf-8") == "must-survive-rollback\n"
    assert not (
        home_install_fail / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    ).exists()

    # Case 2: Stamp failure with both live plugin AND stale .upgrade-bak.* also restores
    # the exact entry plugin directory, never the stale backup.
    home_stamp_fail = tmp_path / "home_stamp_fail_with_stale"
    plugins_root2 = home_stamp_fail / ".gemini" / "config" / "plugins"
    live_dir2 = plugins_root2 / "agy-sota-practice"
    live_dir2.mkdir(parents=True)
    (live_dir2 / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.9"}) + "\n", encoding="utf-8"
    )
    (live_dir2 / "sentinel.txt").write_text("entry-live-3.2.9\n", encoding="utf-8")
    stale_bak2 = plugins_root2 / "agy-sota-practice.upgrade-bak.12345.1"
    stale_bak2.mkdir(parents=True)
    (stale_bak2 / "sentinel.txt").write_text("stale-tokenized-backup\n", encoding="utf-8")
    # Force stamp move to fail by placing a directory at the stamp file path.
    (home_stamp_fail / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha").mkdir(
        parents=True
    )

    succeeding_install_agy = (
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
        '  src="${3:?}"\n'
        '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
        '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -R "${src}/." "${dst}/"\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n"
    )
    # A native install that omits a nested helper must also roll back its stamp.
    old_stamp = home_install_fail / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    old_stamp.write_text("0" * 40 + "\n")
    partial_install_agy = succeeding_install_agy.replace(
        'cp -R "${src}/." "${dst}/"',
        'cp -R "${src}/." "${dst}/" && rm "${dst}/skills/handoff/scripts/dispatch.py"',
    )
    partial = _run_with_agy(home_install_fail, partial_install_agy)
    assert partial.returncode != 0
    assert (live_dir / "entry-only.txt").read_text() == "must-survive-rollback\n"
    assert old_stamp.read_text() == "0" * 40 + "\n"

    res_stamp_fail = _run_with_agy(home_stamp_fail, succeeding_install_agy)
    assert res_stamp_fail.returncode != 0
    assert (live_dir2 / "sentinel.txt").read_text(encoding="utf-8") == "entry-live-3.2.9\n"
    assert not (
        home_stamp_fail / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    ).exists()

    # Case 3: Staging validation failure leaves exact entry plugin untouched and releases lock.
    home_stage_fail = tmp_path / "home_stage_fail"
    live_dir3 = home_stage_fail / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live_dir3.mkdir(parents=True)
    (live_dir3 / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.5"}) + "\n", encoding="utf-8"
    )
    (live_dir3 / "sentinel.txt").write_text("entry-before-stage-fail\n", encoding="utf-8")
    failing_validate_agy = (
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        '  printf \'{"findings":[{"severity":"HIGH"}]}\\n\'\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n"
    )
    res_stage_fail = _run_with_agy(home_stage_fail, failing_validate_agy)
    assert res_stage_fail.returncode != 0
    assert (live_dir3 / "sentinel.txt").read_text(encoding="utf-8") == "entry-before-stage-fail\n"
    assert not (
        home_stage_fail / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    ).exists()


def test_installer_post_apply_unqualified_cli_resolution_rejects_and_evicts_path_shadows(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    fake_home = tmp_path / "home"
    mock_bin = fake_home / ".local" / "bin"
    mock_bin.mkdir(parents=True)
    shims_dir = fake_home / ".local" / "share" / "mise" / "shims"
    shims_dir.mkdir(parents=True)
    npm_bif_inst = (
        fake_home / ".local" / "share" / "mise" / "installs" / "npm-maximhq-bifrost" / "1.6.3"
    )
    npm_bif_bin = npm_bif_inst / "node_modules" / ".bin" / "bifrost"
    npm_bif_bin.parent.mkdir(parents=True)
    npm_bif_bin.write_text("#!/usr/bin/env bash\necho bifrost-1.6.3\n", encoding="utf-8")
    npm_bif_bin.chmod(0o755)

    npm_pf_inst = fake_home / ".local" / "share" / "mise" / "installs" / "npm-promptfoo" / "0.127.0"
    npm_pf_bin = npm_pf_inst / "node_modules" / ".bin" / "promptfoo"
    npm_pf_bin.parent.mkdir(parents=True)
    npm_pf_bin.write_text("#!/usr/bin/env bash\necho pf-0.127.0\n", encoding="utf-8")
    npm_pf_bin.chmod(0o755)

    (mock_bin / "pi").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "pi").chmod(0o755)
    (mock_bin / "agy").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "agy").chmod(0o755)

    # Mock mise ALREADY reports pinned npm:@maximhq/bifrost@1.6.3 and npm:promptfoo@0.126.0 via `ls`
    # and `which`, simulating a host where mise itself is converged yet PATH still has stale bins.
    skip_reshim_flag = tmp_path / "skip_reshim.flag"
    (mock_bin / "mise").write_text(
        "#!/usr/bin/env bash\n"
        'case "${1:-}" in\n'
        "  reshim)\n"
        f'    if [ ! -f "{skip_reshim_flag}" ]; then\n'
        f'      mkdir -p "{shims_dir}"\n'
        f'      ln -sfn "{mock_bin}/mise" "{shims_dir}/bifrost"\n'
        f'      ln -sfn "{mock_bin}/mise" "{shims_dir}/promptfoo"\n'
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  ls)\n"
        '    if [ "${4:-}" = "npm:@maximhq/bifrost" ]; then\n'
        '      printf \'[{"version":"1.6.3","installed":true,'
        f'"install_path":"{npm_bif_inst}"}}]\\n\'\n'
        '    elif [ "${4:-}" = "npm:promptfoo" ]; then\n'
        '      printf \'[{"version":"0.127.0","installed":true,'
        f'"install_path":"{npm_pf_inst}"}}]\\n\'\n'
        "    else\n"
        "      printf '[]\\n'\n"
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  which)\n"
        '    if [ "${2:-}" = "bifrost" ]; then\n'
        f'      printf "%s\\n" "{npm_bif_bin}"; exit 0\n'
        "    fi\n"
        '    if [ "${2:-}" = "promptfoo" ]; then\n'
        f'      printf "%s\\n" "{npm_pf_bin}"; exit 0\n'
        "    fi\n"
        "    exit 1\n"
        "    ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "mise").chmod(0o755)

    py_dir = str(Path(sys.executable).parent)
    harness = (
        "set -euo pipefail; "
        f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
        "SKIP_RUNTIMES=false; WITH_AGY_CLI=false; "
        'log() { printf "[log] %s\\n" "$*"; }; '
        'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
        'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
        'run_cmd() { "$@"; }; '
        f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^mise_tool_matches_version()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^verify_or_evict_shadowed_npm_tool()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^install_runtimes()/,/^}}/p" "{installer}")"; '
        "install_runtimes; "
        'printf "RESOLVED_PF=%s\\n" "$(type -P promptfoo)"'
    )

    # Case 1: Stale Node bin directory ahead of mise/shims in INITIAL_PATH is evicted via its
    # adjacent npm (after prefix+ownership verification), and post-apply unqualified
    # bifrost/promptfoo resolve cleanly to mise shims.
    stale_node_prefix = tmp_path / "node_26_prefix"
    stale_node_bin = stale_node_prefix / "bin"
    stale_node_bin.mkdir(parents=True)
    for pkg, bin_name in (("@maximhq/bifrost", "bifrost"), ("promptfoo", "promptfoo")):
        pkg_root = stale_node_prefix / "lib" / "node_modules" / pkg
        pkg_entry = pkg_root / "bin" / f"{bin_name}.js"
        pkg_entry.parent.mkdir(parents=True, exist_ok=True)
        (pkg_root / "package.json").write_text(json.dumps({"name": pkg}) + "\n", encoding="utf-8")
        pkg_entry.write_text("#!/usr/bin/env bash\necho stale\n", encoding="utf-8")
        pkg_entry.chmod(0o755)
        (stale_node_bin / bin_name).symlink_to(pkg_entry)
    evict_log = tmp_path / "path_evict.log"
    (stale_node_bin / "npm").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "prefix" ] && [ "${2:-}" = "-g" ]; then\n'
        f'  printf "%s\\n" "{stale_node_prefix}"\n'
        "  exit 0\n"
        "fi\n"
        f'printf "%s\\n" "$*" >> "{evict_log}"\n'
        'if [ "${1:-}" = "uninstall" ] && [ "${2:-}" = "-g" ] && [ -n "${3:-}" ]; then\n'
        '  if [ "${3}" = "@maximhq/bifrost" ]; then\n'
        f'    rm -f "{stale_node_bin}/bifrost"\n'
        "  else\n"
        f'    rm -f "{stale_node_bin}/${{3}}"\n'
        "  fi\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (stale_node_bin / "npm").chmod(0o755)

    res_evict = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={
            "HOME": str(fake_home),
            "INITIAL_PATH": f"{stale_node_bin}:{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
            "PATH": f"{shims_dir}:{stale_node_bin}:{mock_bin}:{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_evict.returncode == 0, f"stdout={res_evict.stdout}\nstderr={res_evict.stderr}"
    assert "uninstall -g @maximhq/bifrost" not in evict_log.read_text(encoding="utf-8")
    assert "uninstall -g promptfoo" in evict_log.read_text(encoding="utf-8")
    assert (stale_node_bin / "bifrost").exists()
    assert not (stale_node_bin / "promptfoo").exists()
    assert f"RESOLVED_PF={shims_dir}/promptfoo" in res_evict.stdout

    # Case 2: Non-evictable shadowing binary ahead of mise/shims in caller PATH fails closed.
    rogue_bin = tmp_path / "rogue_bin"
    rogue_bin.mkdir()
    (rogue_bin / "promptfoo").write_text("#!/usr/bin/env bash\necho rogue\n", encoding="utf-8")
    (rogue_bin / "promptfoo").chmod(0o755)
    res_rogue = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={
            "HOME": str(fake_home),
            "INITIAL_PATH": f"{rogue_bin}:{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
            "PATH": f"{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_rogue.returncode != 0
    assert f"shadowing binary {rogue_bin}/promptfoo" in res_rogue.stderr

    # Case 3: Missing shim after reshim (post-apply unqualified CLI unresolved) fails closed.
    (shims_dir / "bifrost").unlink()
    (shims_dir / "promptfoo").unlink()
    skip_reshim_flag.write_text("1\n", encoding="utf-8")
    res_missing_shim = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={
            "HOME": str(fake_home),
            "INITIAL_PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
            "PATH": f"{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_missing_shim.returncode != 0
    assert "Post-apply unqualified promptfoo (<unresolved>)" in res_missing_shim.stderr


def test_installer_refuses_wrong_prefix_or_unowned_npm_uninstall(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    fake_home = tmp_path / "home"
    mock_bin = fake_home / ".local" / "bin"
    mock_bin.mkdir(parents=True)
    shims_dir = fake_home / ".local" / "share" / "mise" / "shims"
    shims_dir.mkdir(parents=True)

    npm_bif_inst = (
        fake_home / ".local" / "share" / "mise" / "installs" / "npm-maximhq-bifrost" / "1.6.3"
    )
    npm_bif_bin = npm_bif_inst / "node_modules" / ".bin" / "bifrost"
    npm_bif_bin.parent.mkdir(parents=True)
    npm_bif_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    npm_bif_bin.chmod(0o755)

    npm_pf_inst = fake_home / ".local" / "share" / "mise" / "installs" / "npm-promptfoo" / "0.127.0"
    npm_pf_bin = npm_pf_inst / "node_modules" / ".bin" / "promptfoo"
    npm_pf_bin.parent.mkdir(parents=True)
    npm_pf_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    npm_pf_bin.chmod(0o755)

    (mock_bin / "pi").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "pi").chmod(0o755)
    (mock_bin / "agy").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (mock_bin / "agy").chmod(0o755)
    (mock_bin / "mise").write_text(
        "#!/usr/bin/env bash\n"
        'case "${1:-}" in\n'
        "  reshim)\n"
        f'    ln -sfn "{mock_bin}/mise" "{shims_dir}/bifrost"\n'
        f'    ln -sfn "{mock_bin}/mise" "{shims_dir}/promptfoo"\n'
        "    exit 0\n"
        "    ;;\n"
        "  ls)\n"
        '    if [ "${4:-}" = "npm:@maximhq/bifrost" ]; then\n'
        '      printf \'[{"version":"1.6.3","installed":true,'
        f'"install_path":"{npm_bif_inst}"}}]\\n\'\n'
        '    elif [ "${4:-}" = "npm:promptfoo" ]; then\n'
        '      printf \'[{"version":"0.127.0","installed":true,'
        f'"install_path":"{npm_pf_inst}"}}]\\n\'\n'
        "    else\n"
        "      printf '[]\\n'\n"
        "    fi\n"
        "    exit 0\n"
        "    ;;\n"
        "  which)\n"
        f'    if [ "${{2:-}}" = "bifrost" ]; then printf "%s\\n" "{npm_bif_bin}"; exit 0; fi\n'
        f'    if [ "${{2:-}}" = "promptfoo" ]; then printf "%s\\n" "{npm_pf_bin}"; exit 0; fi\n'
        "    exit 1\n"
        "    ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "mise").chmod(0o755)
    (shims_dir / "bifrost").symlink_to(mock_bin / "mise")
    (shims_dir / "promptfoo").symlink_to(mock_bin / "mise")

    py_dir = str(Path(sys.executable).parent)
    harness = (
        "set -euo pipefail; "
        f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
        "SKIP_RUNTIMES=false; WITH_AGY_CLI=false; "
        'log() { printf "[log] %s\\n" "$*"; }; '
        'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
        'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
        'run_cmd() { "$@"; }; '
        f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^mise_tool_matches_version()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^verify_or_evict_shadowed_npm_tool()/,/^}}/p" "{installer}")"; '
        f'eval "$(sed -n "/^install_runtimes()/,/^}}/p" "{installer}")"; '
        "install_runtimes"
    )

    # Case 1: Shadow binary lives in prefix A, adjacent npm has prefix B != A.
    # Installer MUST fail closed before invoking `npm uninstall -g` with ZERO mutation to prefix B.
    prefix_a = tmp_path / "prefix_a"
    prefix_b = tmp_path / "prefix_b"
    (prefix_a / "bin").mkdir(parents=True)
    pkg_a_entry = prefix_a / "lib" / "node_modules" / "promptfoo" / "bin" / "cli.js"
    pkg_a_entry.parent.mkdir(parents=True)
    (pkg_a_entry.parent.parent / "package.json").write_text(
        json.dumps({"name": "promptfoo"}) + "\n", encoding="utf-8"
    )
    pkg_a_entry.write_text("#!/usr/bin/env bash\necho shadow-a\n", encoding="utf-8")
    pkg_a_entry.chmod(0o755)
    (prefix_a / "bin" / "promptfoo").symlink_to(pkg_a_entry)

    pkg_b_root = prefix_b / "lib" / "node_modules" / "promptfoo"
    pkg_b_root.mkdir(parents=True)
    (prefix_b / "bin").mkdir(parents=True)
    pkg_b_sentinel = pkg_b_root / "sentinel.txt"
    pkg_b_sentinel.write_text("prefix-b-must-stay-untouched\n", encoding="utf-8")
    (pkg_b_root / "package.json").write_text(
        json.dumps({"name": "promptfoo"}) + "\n", encoding="utf-8"
    )

    uninstall_log = tmp_path / "wrong_prefix_uninstall.log"
    (prefix_a / "bin" / "npm").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "prefix" ] && [ "${2:-}" = "-g" ]; then\n'
        f'  printf "%s\\n" "{prefix_b}"\n'
        "  exit 0\n"
        "fi\n"
        f'printf "%s\\n" "$*" >> "{uninstall_log}"\n'
        f'rm -rf "{pkg_b_root}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (prefix_a / "bin" / "npm").chmod(0o755)

    res_wrong_prefix = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={
            "HOME": str(fake_home),
            "INITIAL_PATH": f"{prefix_a / 'bin'}:{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
            "PATH": f"{shims_dir}:{prefix_a / 'bin'}:{mock_bin}:{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_wrong_prefix.returncode != 0
    assert "Refusing to run" in res_wrong_prefix.stderr
    assert "npm global prefix" in res_wrong_prefix.stderr
    assert not uninstall_log.exists(), "npm uninstall -g was called despite prefix mismatch"
    assert pkg_b_sentinel.read_text(encoding="utf-8") == "prefix-b-must-stay-untouched\n"
    assert (prefix_a / "bin" / "promptfoo").is_symlink()

    # Case 2: Same prefix, but shadow binary is NOT owned by npm package (e.g. Homebrew Cellar
    # binary sitting beside Homebrew npm). Must also fail closed with zero uninstall mutation.
    prefix_c = tmp_path / "prefix_c"
    (prefix_c / "bin").mkdir(parents=True)
    cellar_bin = prefix_c / "Cellar" / "promptfoo" / "0.125.0" / "bin" / "promptfoo"
    cellar_bin.parent.mkdir(parents=True)
    cellar_bin.write_text("#!/usr/bin/env bash\necho cellar\n", encoding="utf-8")
    cellar_bin.chmod(0o755)
    (prefix_c / "bin" / "promptfoo").symlink_to(cellar_bin)
    pkg_c_root = prefix_c / "lib" / "node_modules" / "promptfoo"
    pkg_c_root.mkdir(parents=True)
    (pkg_c_root / "package.json").write_text(
        json.dumps({"name": "promptfoo"}) + "\n", encoding="utf-8"
    )
    uninstall_log_c = tmp_path / "unowned_uninstall.log"
    (prefix_c / "bin" / "npm").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "prefix" ] && [ "${2:-}" = "-g" ]; then\n'
        f'  printf "%s\\n" "{prefix_c}"\n'
        "  exit 0\n"
        "fi\n"
        f'printf "%s\\n" "$*" >> "{uninstall_log_c}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (prefix_c / "bin" / "npm").chmod(0o755)

    res_unowned = subprocess.run(
        [BASH_BIN, "-c", harness],
        env={
            "HOME": str(fake_home),
            "INITIAL_PATH": f"{prefix_c / 'bin'}:{shims_dir}:{mock_bin}:{py_dir}:/usr/bin:/bin",
            "PATH": f"{shims_dir}:{prefix_c / 'bin'}:{mock_bin}:{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_unowned.returncode != 0
    assert "Refusing to run" in res_unowned.stderr
    assert not uninstall_log_c.exists(), "npm uninstall -g was called on non-npm-owned binary"


def test_installer_agy_practice_term_signal_races_preserve_payload_and_stamp_agreement(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    installer_src = installer.read_text(encoding="utf-8")
    ver_match = re.search(r'AGY_PRACTICE_VERSION="([^"]+)"', installer_src)
    assert ver_match is not None
    pinned_ver = ver_match.group(1)

    upstream_repo = tmp_path / "upstream_agy_repo"
    plugin_src = upstream_repo / "plugins" / "agy-sota-practice"
    plugin_src.mkdir(parents=True)
    (plugin_src / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n",
        encoding="utf-8",
    )
    (plugin_src / "sentinel.txt").write_text("new-release-payload\n", encoding="utf-8")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run([git_bin, "-C", str(upstream_repo), "init", "-q"], env=git_env, check=True)
    subprocess.run([git_bin, "-C", str(upstream_repo), "add", "."], env=git_env, check=True)
    subprocess.run(
        [git_bin, "-C", str(upstream_repo), "commit", "-q", "-m", "seed plugin"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD"], text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [git_bin, "-C", str(upstream_repo), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        text=True,
    ).strip()

    real_mv = shutil.which("mv") or "/bin/mv"
    py_dir = str(Path(sys.executable).parent)

    def _run_case(
        fake_home: Path,
        *,
        term_on_dst_glob: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        mock_bin = fake_home / "_mock_bin"
        mock_bin.mkdir(parents=True, exist_ok=True)
        (mock_bin / "agy").write_text(
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
            "  printf '{\"findings\":[]}\\n'\n"
            "  exit 0\n"
            "fi\n"
            'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
            '  src="${3:?}"\n'
            '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
            '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -R "${src}/." "${dst}/"\n'
            "  exit 0\n"
            "fi\n"
            "exit 1\n",
            encoding="utf-8",
        )
        (mock_bin / "agy").chmod(0o755)

        mv_wrapper = mock_bin / "mv"
        if term_on_dst_glob is not None:
            fired_flag = fake_home / "_term_fired.flag"
            if fired_flag.exists():
                fired_flag.unlink()
            mv_wrapper.write_text(
                "#!/usr/bin/env bash\n"
                f'"{real_mv}" "$@"\n'
                "rc=$?\n"
                'last_arg=""\n'
                'for a in "$@"; do last_arg="$a"; done\n'
                f'if [ "${{rc}}" -eq 0 ] && [ ! -f "{fired_flag}" ]; then\n'
                '  case "${last_arg}" in\n'
                f"    {term_on_dst_glob})\n"
                f'      : > "{fired_flag}"\n'
                '      kill -TERM "${PPID}"\n'
                "      ;;\n"
                "  esac\n"
                "fi\n"
                'exit "${rc}"\n',
                encoding="utf-8",
            )
            mv_wrapper.chmod(0o755)
        elif mv_wrapper.exists():
            mv_wrapper.unlink()

        harness = (
            "set -euo pipefail; "
            f'ROOT_DIR="{REPO_ROOT}"; DRY_RUN=false; '
            f'AGY_PRACTICE_VERSION="{pinned_ver}"; '
            f'AGY_PRACTICE_COMMIT_SHA="{commit_sha}"; '
            f'AGY_PRACTICE_TREE_SHA="{tree_sha}"; '
            f'AGY_PRACTICE_REPO_URL="file://{upstream_repo}"; '
            'AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"; '
            'log() { printf "[log] %s\\n" "$*"; }; '
            'warn() { printf "[warn] %s\\n" "$*" >&2; }; '
            'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }; '
            f'eval "$(sed -n "/^resolve_python_bin()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^read_plugin_version()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^is_agy_practice_plugin_pinned()/,/^}}/p" "{installer}")"; '
            f'eval "$(sed -n "/^install_agy_practice_plugin()/,/^}}/p" "{installer}")"; '
            "install_agy_practice_plugin"
        )
        return subprocess.run(
            [BASH_BIN, "-c", harness],
            env={
                "TMPDIR": str(tmp_path),
                "HOME": str(fake_home),
                "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    # Case 1: SIGTERM right after `mv live -> tx_backup_dir` restores exact entry live dir & stamp,
    # leaves zero stale locks/backups, and retry cleanly upgrades to new release + stamp.
    home_bak_term = tmp_path / "home_term_after_backup_rename"
    live1 = home_bak_term / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live1.mkdir(parents=True)
    (live1 / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": "3.2.5"}) + "\n", encoding="utf-8"
    )
    (live1 / "sentinel.txt").write_text("entry-v3.2.5\n", encoding="utf-8")
    stamp1 = home_bak_term / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"
    stamp1.parent.mkdir(parents=True)
    stamp1.write_text("old-entry-sha-0001\n", encoding="utf-8")

    res_t1 = _run_case(home_bak_term, term_on_dst_glob="*.upgrade-bak.*")
    assert res_t1.returncode != 0
    assert (live1 / "sentinel.txt").read_text(encoding="utf-8") == "entry-v3.2.5\n"
    assert stamp1.read_text(encoding="utf-8").strip() == "old-entry-sha-0001"
    assert not (home_bak_term / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock").exists()
    assert not list((home_bak_term / ".gemini" / "config" / "plugins").glob("*.upgrade-bak*"))

    res_retry1 = _run_case(home_bak_term, term_on_dst_glob=None)
    assert res_retry1.returncode == 0, f"stdout={res_retry1.stdout}\nstderr={res_retry1.stderr}"
    assert (live1 / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"
    assert stamp1.read_text(encoding="utf-8").strip() == commit_sha

    # Case 2: SIGTERM right after `mv -f stamp_tmp commit-sha` (BEFORE durable commit marker)
    # rolls back BOTH live payload AND commit stamp so same-version hotfix payload & stamp AGREE,
    # and retry cleanly completes the upgrade.
    home_stamp_term = tmp_path / "home_term_after_stamp_write"
    live2 = home_stamp_term / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live2.mkdir(parents=True)
    (live2 / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n", encoding="utf-8"
    )
    (live2 / "sentinel.txt").write_text("old-hotfix-payload\n", encoding="utf-8")
    stamp2 = home_stamp_term / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"
    stamp2.parent.mkdir(parents=True)
    stamp2.write_text("old-hotfix-sha-0002\n", encoding="utf-8")

    res_t2 = _run_case(home_stamp_term, term_on_dst_glob="*agy-sota-practice.commit-sha")
    assert res_t2.returncode != 0
    assert (live2 / "sentinel.txt").read_text(encoding="utf-8") == "old-hotfix-payload\n"
    assert stamp2.read_text(encoding="utf-8").strip() == "old-hotfix-sha-0002"
    assert not (
        home_stamp_term / ".local" / "state" / "mac-sota" / "agy-sota-practice.lock"
    ).exists()

    res_retry2 = _run_case(home_stamp_term, term_on_dst_glob=None)
    assert res_retry2.returncode == 0, f"stdout={res_retry2.stdout}\nstderr={res_retry2.stderr}"
    assert (live2 / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"
    assert stamp2.read_text(encoding="utf-8").strip() == commit_sha

    # Case 3: Unstamped entry + SIGTERM right after stamp write removes uncommitted target stamp
    # while restoring entry payload, and retry cleanly converges.
    home_unstamped = tmp_path / "home_term_unstamped"
    live3 = home_unstamped / ".gemini" / "config" / "plugins" / "agy-sota-practice"
    live3.mkdir(parents=True)
    (live3 / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": pinned_ver}) + "\n", encoding="utf-8"
    )
    (live3 / "sentinel.txt").write_text("unstamped-entry-payload\n", encoding="utf-8")
    stamp3 = home_unstamped / ".local" / "state" / "mac-sota" / "agy-sota-practice.commit-sha"

    res_t3 = _run_case(home_unstamped, term_on_dst_glob="*agy-sota-practice.commit-sha")
    assert res_t3.returncode != 0
    assert (live3 / "sentinel.txt").read_text(encoding="utf-8") == "unstamped-entry-payload\n"
    assert not stamp3.exists(), "uncommitted target commit stamp was not reverted on TERM"

    res_retry3 = _run_case(home_unstamped, term_on_dst_glob=None)
    assert res_retry3.returncode == 0, f"stdout={res_retry3.stdout}\nstderr={res_retry3.stderr}"
    assert (live3 / "sentinel.txt").read_text(encoding="utf-8") == "new-release-payload\n"
    assert stamp3.read_text(encoding="utf-8").strip() == commit_sha


def test_sunset_matchers_and_doctor_reject_effective_aliases_and_allow_controls(
    tmp_path: Path,
) -> None:
    banned_aliases = (
        "gemini-pro-orchestrator-argon",
        "Orchestrator (Argon)",
        "gemini_3_8_flash",
        "gemini_3_8_flash_high",
        "gemini-3.8-flash",
        "gemini-4-argon",
        "gemini-4-argon-high",
        "argon-high",
        "gpt-oss-120b",
        "claude-sonnet-4.6",
        "claude-opus-4.6",
        "Claude Sonnet 4.6",
        "Claude Opus 4.6",
        "claude-4.6",
    )
    allowed_controls = (
        "gemini-pro-orchestrator-neon",
        "Orchestrator (Neon)",
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "claude-sonnet-5.5",
        "claude-opus-5.5",
        "argon2id",
    )

    for alias in banned_aliases:
        assert SUNSET_RE.search(alias), f"SUNSET_RE must reject banned alias: {alias!r}"
    for control in allowed_controls:
        assert not SUNSET_RE.search(control), (
            f"SUNSET_RE false-positived on allowed control: {control!r}"
        )

    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }
    agy_cfg = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    agy_cfg.parent.mkdir(parents=True, exist_ok=True)

    for alias in (
        "gemini-pro-orchestrator-argon",
        "Orchestrator (Argon)",
        "gemini_3_8_flash",
        "gemini_3_8_flash_high",
        "gemini-3.8-flash",
    ):
        agy_cfg.write_text(json.dumps({"defaultModel": alias}) + "\n", encoding="utf-8")
        proc_bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_bad.returncode != 0, f"doctor must fail on banned alias {alias!r}"
        bad_data = json.loads(proc_bad.stdout)
        assert bad_data["verdict"] == "FAIL"
        assert any("Sunset 2026-11-30 model slug detected" in f for f in bad_data["failures"]), (
            f"Missing sunset failure for {alias!r}: {bad_data['failures']}"
        )

    agy_cfg.write_text(
        json.dumps({"allowedModels": list(allowed_controls)}) + "\n",
        encoding="utf-8",
    )
    proc_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, f"stdout={proc_ok.stdout}\nstderr={proc_ok.stderr}"
    ok_data = json.loads(proc_ok.stdout)
    assert ok_data["verdict"] == "PASS"
    assert ok_data["fail_count"] == 0
    assert ok_data["failures"] == []

    proc_text = subprocess.run(
        [BASH_BIN, str(doctor_script)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_text.returncode == 0, f"stdout={proc_text.stdout}\nstderr={proc_text.stderr}"
    assert "[PASS] Zero 2026-11-30 sunset model slugs across global runtime configs" in (
        proc_text.stdout
    )


def test_installer_xerj_frictionless_exact_version_install(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    def _run_xerj_install(home_dir: Path) -> subprocess.CompletedProcess[str]:
        env = {
            "HOME": str(home_dir),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        return subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--dry-run",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

    # 1. Missing binary plans frictionless verified download with zero extra env vars.
    home_missing = tmp_path / "home_missing"
    home_missing.mkdir()
    res_missing = _run_xerj_install(home_missing)
    assert "github.com/xerj-org/xerj/releases/download/v1.0.0-rc.105" in res_missing.stdout
    assert "verify --version==xerj v1.0.0-rc.105" in res_missing.stdout
    assert "Owner decision required" not in res_missing.stdout

    # 2. Substring-only (rc.1050), older (rc.100), or broken (exit 73) binary does NOT match
    #    and immediately plans frictionless verified upgrade to pinned v1.0.0-rc.105.
    for label, stub_body in (
        ("substring", "#!/usr/bin/env bash\nprintf 'xerj v1.0.0-rc.1050\\n'\n"),
        ("older", "#!/usr/bin/env bash\nprintf 'xerj v1.0.0-rc.100\\n'\n"),
        ("broken", "#!/usr/bin/env bash\nexit 73\n"),
    ):
        home_case = tmp_path / f"home_{label}"
        xerj_case = home_case / ".local" / "bin" / "xerj"
        xerj_case.parent.mkdir(parents=True)
        xerj_case.write_text(stub_body, encoding="utf-8")
        xerj_case.chmod(0o755)
        res_case = _run_xerj_install(home_case)
        assert "already installed" not in res_case.stdout, label
        assert "github.com/xerj-org/xerj/releases/download/v1.0.0-rc.105" in res_case.stdout, label
        assert "verify --version==xerj v1.0.0-rc.105" in res_case.stdout, label

    # 3. Exact full-line match ('xerj v1.0.0-rc.105') skips download cleanly.
    home_exact = tmp_path / "home_exact"
    xerj_exact = home_exact / ".local" / "bin" / "xerj"
    xerj_exact.parent.mkdir(parents=True)
    xerj_exact.write_text("#!/usr/bin/env bash\nprintf 'xerj v1.0.0-rc.105\\n'\n", encoding="utf-8")
    xerj_exact.chmod(0o755)
    res_exact = _run_xerj_install(home_exact)
    assert "already installed" in res_exact.stdout
    assert "exact version verified" in res_exact.stdout
    assert "github.com/xerj-org/xerj/releases/download" not in res_exact.stdout


def test_doctor_verifies_exact_codebase_memory_mcp_version(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }

    # Exact pinned output passes.
    proc_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr
    assert json.loads(proc_ok.stdout)["verdict"] == "PASS"

    # Substring-only or mismatched version outputs fail closed on the configured mise shim.
    cbm = fake_home / ".local" / "share" / "mise" / "shims" / "codebase-memory-mcp"
    for bad_script in (
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.12.10\\n'\n",
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.11.0\\n'\n",
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.12.1-dirty\\n'\n",
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.13.00\\n'\n",
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.13.0-dirty\\n'\n",
        "#!/usr/bin/env bash\nexit 1\n",
    ):
        cbm.write_text(bad_script, encoding="utf-8")
        cbm.chmod(0o755)
        proc_bad = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_bad.returncode != 0, f"doctor must fail for {bad_script!r}"
        bad_data = json.loads(proc_bad.stdout)
        assert bad_data["verdict"] == "FAIL"
        assert any(
            "Layer-A CLI version mismatch for codebase-memory-mcp" in f
            for f in bad_data["failures"]
        ), bad_data["failures"]


def test_installer_preserves_native_org_xerj_node_over_org_xerj_local(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    # Case 1: valid org.xerj.node.plist on disk -> preserve native, skip org.xerj.local.
    home_plist = tmp_path / "home_plist"
    (home_plist / "Library" / "LaunchAgents").mkdir(parents=True)
    valid_native_plist = plistlib.dumps(
        {
            "Label": "org.xerj.node",
            "ProgramArguments": [str(home_plist / ".local" / "bin" / "xerj"), "serve"],
            "RunAtLoad": True,
        }
    )
    (home_plist / "Library" / "LaunchAgents" / "org.xerj.node.plist").write_bytes(
        valid_native_plist
    )
    mock_bin_unloaded = tmp_path / "bin_unloaded"
    mock_bin_unloaded.mkdir()
    (mock_bin_unloaded / "launchctl").write_text(
        "#!/usr/bin/env bash\nexit 113\n", encoding="utf-8"
    )
    (mock_bin_unloaded / "launchctl").chmod(0o755)

    res_plist = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--dry-run",
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            "HOME": str(home_plist),
            "PATH": f"{mock_bin_unloaded}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Detected verified upstream native XERJ LaunchAgent (org.xerj.node)" in res_plist.stdout
    assert "org.xerj.local.plist" not in res_plist.stdout
    assert "org.bifrost.local.plist" in res_plist.stdout

    # Case 2: org.xerj.node is loaded in launchd -> preserve native, skip competing org.xerj.local.
    home_loaded = tmp_path / "home_loaded"
    home_loaded.mkdir()
    mock_bin_loaded = tmp_path / "bin_loaded"
    mock_bin_loaded.mkdir()
    (mock_bin_loaded / "launchctl").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "print" ] && [[ "${2:-}" == */org.xerj.node ]]; then\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (mock_bin_loaded / "launchctl").chmod(0o755)

    res_loaded = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--dry-run",
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            "HOME": str(home_loaded),
            "PATH": f"{mock_bin_loaded}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Detected verified upstream native XERJ LaunchAgent (org.xerj.node)" in res_loaded.stdout
    assert "org.xerj.local.plist" not in res_loaded.stdout
    assert "org.bifrost.local.plist" in res_loaded.stdout

    # Case 3: org.xerj.node absent and unloaded -> fallback org.xerj.local is planned.
    res_fallback = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--dry-run",
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            "HOME": str(home_loaded),
            "PATH": f"{mock_bin_unloaded}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert "org.xerj.local.plist" in res_fallback.stdout
    assert "org.bifrost.local.plist" in res_fallback.stdout


def test_v343_orca_target_status_and_domain_neutral_global_rag_scoping() -> None:
    for rel in (
        "docs/adr/ADR-0007.md",
        "plugins/noesis-remote-bridge/skills/noesis-orca-dispatch/SKILL.md",
        "templates/host_registry.dual_machine.json",
        "templates/noesis_federation_contract.json",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "post-close" not in txt.lower(), f"Stale post-close claim in {rel}"
        assert "2026-12-04" in txt, f"Missing date of host verification in {rel}"
        assert "wsl headless cutover awaits owner verification" in txt.lower(), (
            f"Missing WSL owner verification status in {rel}"
        )

    rag_skill = (
        REPO_ROOT / "plugins" / "general-research-rag" / "skills" / "local-rag-ingest" / "SKILL.md"
    ).read_text(encoding="utf-8")
    rag_rules = (REPO_ROOT / "plugins" / "general-research-rag" / "rules" / "AGENTS.md").read_text(
        encoding="utf-8"
    )
    for forbidden in ("~/Notes", "audio shader architecture"):
        assert forbidden not in rag_skill, f"Broad domain bleed example {forbidden!r} in SKILL.md"
    assert "project-scoped" in rag_skill.lower()
    assert "curated domain-neutral" in rag_skill.lower()
    assert "project-scoped" in rag_rules.lower()
    assert "curated domain-neutral" in rag_rules.lower()


def test_doctor_keyless_xerj_and_fail_closed_unreadable_config_grep(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    doctor_src = doctor_script.read_text(encoding="utf-8")
    assert "admin.key" not in doctor_src, "doctor must never read XERJ admin.key"

    # 1. Even if an unreadable admin.key exists in ~/.local/share/xerj/data, keyless probe passes.
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path / "keyless", curl_code="200")
    admin_key = fake_home / ".local" / "share" / "xerj" / "data" / "admin.key"
    admin_key.parent.mkdir(parents=True, exist_ok=True)
    admin_key.write_text("dummy-placeholder-not-read\n", encoding="utf-8")
    admin_key.chmod(0o000)
    try:
        proc_keyless = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env={
                "HOME": str(fake_home),
                "PATH": f"{mock_bin}:/usr/bin:/bin",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_keyless.returncode == 0, proc_keyless.stdout + proc_keyless.stderr
        assert json.loads(proc_keyless.stdout)["verdict"] == "PASS"
    finally:
        admin_key.chmod(0o600)

    # 2. Simulate grep exit status >= 2 on a config file: must FAIL closed and NEVER print [PASS].
    fake_home2, mock_bin2 = _make_clean_doctor_fixture(tmp_path / "grep_err", curl_code="200")
    claude_settings = fake_home2 / ".claude" / "settings.json"
    claude_settings.parent.mkdir(parents=True, exist_ok=True)
    claude_settings.write_text('{"permissions": {"defaultMode": "auto"}}\n', encoding="utf-8")

    real_grep = shutil.which("grep") or "/usr/bin/grep"
    mock_grep = mock_bin2 / "grep"
    mock_grep.write_text(
        "#!/usr/bin/env bash\n"
        'for arg in "$@"; do\n'
        f'  if [ "$arg" = "{claude_settings}" ]; then exit 2; fi\n'
        "done\n"
        f'exec "{real_grep}" "$@"\n',
        encoding="utf-8",
    )
    mock_grep.chmod(0o755)

    env_err = {
        "HOME": str(fake_home2),
        "PATH": f"{mock_bin2}:/usr/bin:/bin",
    }
    proc_err_text = subprocess.run(
        [BASH_BIN, str(doctor_script)],
        env=env_err,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err_text.returncode != 0
    assert "[PASS] Zero global trading/WSL2 bleed across Layer-A configs" not in (
        proc_err_text.stdout
    )
    assert "[PASS] Zero 2026-11-30 sunset model slugs across global runtime configs" not in (
        proc_err_text.stdout
    )
    assert "Unable to scan" in proc_err_text.stderr
    assert "grep exit=2" in proc_err_text.stderr

    proc_err_json = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env_err,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err_json.returncode != 0
    err_data = json.loads(proc_err_json.stdout)
    assert err_data["verdict"] == "FAIL"
    assert any("grep exit=2" in f for f in err_data["failures"]), err_data["failures"]

    # 3. Real permission-denied chmod 000 config file (when non-root) also fails closed.
    if os.geteuid() != 0:
        fake_home3, mock_bin3 = _make_clean_doctor_fixture(tmp_path / "chmod000", curl_code="200")
        unreadable_cfg = fake_home3 / ".claude" / "settings.json"
        unreadable_cfg.parent.mkdir(parents=True, exist_ok=True)
        unreadable_cfg.write_text('{"permissions": {"defaultMode": "auto"}}\n', encoding="utf-8")
        unreadable_cfg.chmod(0o000)
        try:
            proc_perm = subprocess.run(
                [BASH_BIN, str(doctor_script)],
                env={
                    "HOME": str(fake_home3),
                    "PATH": f"{mock_bin3}:/usr/bin:/bin",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc_perm.returncode != 0
            assert "[PASS] Zero global trading/WSL2 bleed across Layer-A configs" not in (
                proc_perm.stdout
            )
            assert (
                "[PASS] Zero 2026-11-30 sunset model slugs across global runtime configs"
                not in (proc_perm.stdout)
            )
            assert "Unable to scan" in proc_perm.stderr
        finally:
            unreadable_cfg.chmod(0o600)


def _setup_non_dry_run_installer_env(
    tmp_path: Path,
    *,
    mise_log: Path | None = None,
    launchctl_state: Path | None = None,
) -> tuple[Path, dict[str, str]]:
    """Build an isolated offline $HOME with stub CLIs for non-dry-run installer tests."""
    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    shims_dir = fake_home / ".local" / "share" / "mise" / "shims"
    local_bin.mkdir(parents=True, exist_ok=True)
    shims_dir.mkdir(parents=True, exist_ok=True)

    # Stub uname so non-dry-run installer passes Darwin/arm64 guards on Linux CI too.
    (local_bin / "uname").write_text(
        "#!/usr/bin/env bash\n"
        'case "${1:-}" in\n'
        '  -s) printf "Darwin\\n" ;;\n'
        '  -m) printf "arm64\\n" ;;\n'
        '  *) printf "Darwin\\n" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    (local_bin / "uname").chmod(0o755)

    # Stub mise: logs exact argv as JSON lines and creates the pinned codebase-memory-mcp shim.
    py_exe = sys.executable
    log_snippet = ""
    if mise_log is not None:
        log_path_json = json.dumps(str(mise_log))
        log_snippet = (
            f'"{py_exe}" -c '
            "'import json, sys; "
            f'open({log_path_json}, "a", encoding="utf-8")'
            '.write(json.dumps(sys.argv[1:]) + "\\n")\''
            ' "$@"\n'
        )
    (local_bin / "mise").write_text(
        "#!/usr/bin/env bash\n" + log_snippet + 'if [ "${1:-}" = "reshim" ]; then\n'
        '  mkdir -p "${HOME}/.local/share/mise/shims"\n'
        "  cat > \"${HOME}/.local/share/mise/shims/codebase-memory-mcp\" <<'EOF'\n"
        "#!/usr/bin/env bash\n"
        'cfg_dir="${HOME}/.cache/codebase-memory-mcp"\n'
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  f="${cfg_dir}/${3:-}"\n'
        '  if [ -f "${f}" ]; then cat "${f}"; else printf "off\\n"; fi\n'
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "set" ]; then\n'
        '  mkdir -p "${cfg_dir}"\n'
        '  printf "%s\\n" "${4:-}" > "${cfg_dir}/${3:-}"\n'
        "  exit 0\n"
        "fi\n"
        "printf 'codebase-memory-mcp 0.13.0\\n'\n"
        "exit 0\n"
        "EOF\n"
        '  chmod 755 "${HOME}/.local/share/mise/shims/codebase-memory-mcp"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (local_bin / "mise").chmod(0o755)

    (local_bin / "uv").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (local_bin / "uv").chmod(0o755)

    (local_bin / "age-keygen").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "-o" ]; then\n'
        '  printf "# mock age key\\nAGE-SECRET-KEY-MOCK\\n" > "$2"\n'
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "-y" ]; then\n'
        "  printf 'age1mockpublicrecipient000000000000000000000000000000000000000\\n'\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (local_bin / "age-keygen").chmod(0o755)

    (local_bin / "xerj").write_text(
        "#!/usr/bin/env bash\nprintf 'xerj v1.0.0-rc.105\\n'\nexit 0\n",
        encoding="utf-8",
    )
    (local_bin / "xerj").chmod(0o755)

    (shims_dir / "bifrost").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (shims_dir / "bifrost").chmod(0o755)

    # Stub plutil using Python plistlib so plist validation works identically on macOS and Linux.
    (local_bin / "plutil").write_text(
        f"#!{py_exe}\n"
        "import plistlib, sys\n"
        'if len(sys.argv) >= 3 and sys.argv[1] == "-lint":\n'
        "    try:\n"
        '        with open(sys.argv[2], "rb") as fh:\n'
        "            plistlib.load(fh)\n"
        "        sys.exit(0)\n"
        "    except Exception:\n"
        "        sys.exit(1)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    (local_bin / "plutil").chmod(0o755)

    if launchctl_state is not None:
        (local_bin / "launchctl").write_text(
            f"#!{py_exe}\n"
            "import json, os, pathlib, plistlib, sys\n"
            f"state_p = pathlib.Path({str(launchctl_state)!r})\n"
            "loaded = (\n"
            "    set(json.loads(state_p.read_text(encoding='utf-8')))\n"
            "    if state_p.is_file()\n"
            "    else set()\n"
            ")\n"
            "cmd = sys.argv[1] if len(sys.argv) > 1 else ''\n"
            "log_p = os.environ.get('MOCK_LAUNCHCTL_LOG', '')\n"
            "if log_p:\n"
            "    with open(log_p, 'a', encoding='utf-8') as lfh:\n"
            "        lfh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "if cmd == 'print' and len(sys.argv) >= 3:\n"
            "    label = sys.argv[2].rsplit('/', 1)[-1]\n"
            "    sys.exit(0 if label in loaded else 113)\n"
            "if cmd == 'bootstrap' and len(sys.argv) >= 4:\n"
            "    with open(sys.argv[3], 'rb') as fh:\n"
            "        doc = plistlib.load(fh)\n"
            "    label = str(doc['Label'])\n"
            "    fail_lbl = os.environ.get('MOCK_LAUNCHCTL_FAIL_BOOTSTRAP_LABEL', '')\n"
            "    if fail_lbl and label == fail_lbl:\n"
            "        sys.exit(5)\n"
            "    loaded.add(label)\n"
            "    state_p.write_text(json.dumps(sorted(loaded)), encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "if cmd == 'bootout' and len(sys.argv) >= 3:\n"
            "    if len(sys.argv) >= 4 and pathlib.Path(sys.argv[3]).is_file():\n"
            "        with open(sys.argv[3], 'rb') as fh:\n"
            "            label = str(plistlib.load(fh)['Label'])\n"
            "    else:\n"
            "        label = sys.argv[2].rsplit('/', 1)[-1]\n"
            "    loaded.discard(label)\n"
            "    state_p.write_text(json.dumps(sorted(loaded)), encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        (local_bin / "launchctl").chmod(0o755)

    py_dir = str(Path(py_exe).parent)
    env = {
        "HOME": str(fake_home),
        "TMPDIR": str(tmp_path),
        "PATH": f"{shims_dir}:{local_bin}:{py_dir}:/usr/bin:/bin",
        "PYTHON_BIN": py_exe,
    }
    return fake_home, env


def test_p1_1_doctor_xerj_health_ready_and_curl_exit_code(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }

    # 1. Authenticated root `/` returns 401 while `/health/ready` returns 200 -> PASS.
    (mock_bin / "curl").write_text(
        "#!/usr/bin/env bash\n"
        'url="${!#}"\n'
        'if [ "${url}" = "http://127.0.0.1:9200/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '401'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "curl").chmod(0o755)
    proc_ready = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ready.returncode == 0, proc_ready.stdout + proc_ready.stderr
    assert json.loads(proc_ready.stdout)["verdict"] == "PASS"

    # 2. HTTP 200 combined with curl transfer error (exit 18) MUST fail closed.
    (mock_bin / "curl").write_text(
        "#!/usr/bin/env bash\nprintf '200'\nexit 18\n",
        encoding="utf-8",
    )
    (mock_bin / "curl").chmod(0o755)
    proc_rc18 = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_rc18.returncode != 0, proc_rc18.stdout
    data_rc18 = json.loads(proc_rc18.stdout)
    assert data_rc18["verdict"] == "FAIL"
    assert any("curl_rc=18" in f for f in data_rc18["failures"]), data_rc18["failures"]

    # 3. Non-ready 503 on /health/ready fails closed.
    (mock_bin / "curl").write_text(
        "#!/usr/bin/env bash\nprintf '503'\nexit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "curl").chmod(0o755)
    proc_503 = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_503.returncode != 0
    assert json.loads(proc_503.stdout)["verdict"] == "FAIL"

    # 4. Configured loopback transport (XERJ_URL) probes `<transport>/health/ready`,
    #    and non-loopback XERJ_URL fails closed.
    (mock_bin / "curl").write_text(
        "#!/usr/bin/env bash\n"
        'url="${!#}"\n'
        'if [ "${url}" = "https://127.0.0.1:9201/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '000'\n"
        "exit 7\n",
        encoding="utf-8",
    )
    (mock_bin / "curl").chmod(0o755)
    proc_tls = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={**env, "XERJ_URL": "https://127.0.0.1:9201"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_tls.returncode == 0, proc_tls.stdout + proc_tls.stderr
    assert json.loads(proc_tls.stdout)["verdict"] == "PASS"

    proc_nonloop = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={**env, "XERJ_URL": "http://example.com:9200"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_nonloop.returncode != 0
    data_nonloop = json.loads(proc_nonloop.stdout)
    assert any("non-loopback" in f for f in data_nonloop["failures"]), data_nonloop["failures"]


def test_p1_2_doctor_claude_registry_container_types_and_env_key_bleed(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }
    claude_cfg = fake_home / ".claude.json"

    # 1. Neutral command with trading env key name (IBKR_CLIENT_ID / ALPACA_API_KEY) MUST fail
    #    with BLEED:demo and NEVER emit the env value.
    for env_key in ("IBKR_CLIENT_ID", "ALPACA_API_KEY"):
        opaque_sentinel = "opaque-value-must-never-appear-in-logs-94821"
        claude_cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "demo": {
                            "command": "/usr/bin/env",
                            "args": ["node", "neutral.js"],
                            "env": {env_key: opaque_sentinel},
                        }
                    }
                }
            )
            + "\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"Expected BLEED failure for {env_key}: {proc.stdout}"
        data = json.loads(proc.stdout)
        assert data["verdict"] == "FAIL"
        assert any("BLEED:demo" in f for f in data["failures"]), data["failures"]
        assert opaque_sentinel not in proc.stdout
        assert opaque_sentinel not in proc.stderr

    # 2. Invalid container / descriptor types (e.g. mcpServers as array) MUST fail closed.
    for payload, expected_err in (
        ({"mcpServers": []}, "ERR:invalid_mcpServers_type"),
        ([], "ERR:invalid_root_type"),
        ({"mcpServers": {"demo": ["not-an-object"]}}, "ERR:invalid_descriptor_type:demo"),
        (
            {"mcpServers": {"demo": {"command": "node", "env": ["not-a-dict"]}}},
            "ERR:invalid_env_type:demo",
        ),
    ):
        claude_cfg.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"Expected fail-closed for {payload!r}: {proc.stdout}"
        data = json.loads(proc.stdout)
        assert data["verdict"] == "FAIL"
        assert any(expected_err in f for f in data["failures"]), data["failures"]

    # 3. Clean domain-neutral user-scope MCP entry passes cleanly.
    claude_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docs-helper": {
                        "command": "/usr/bin/env",
                        "args": ["node"],
                        "env": {"LOG_LEVEL": "info"},
                    }
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    proc_ok = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr
    assert json.loads(proc_ok.stdout)["verdict"] == "PASS"


def test_p1_3_doctor_and_installer_runtime_commands_and_migration(tmp_path: Path) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    # (a) Doctor must verify the configured mise shim, NOT merely another binary on PATH.
    fake_home_a, mock_bin_a = _make_clean_doctor_fixture(tmp_path / "case_a", curl_code="200")
    path_cbm = mock_bin_a / "codebase-memory-mcp"
    path_cbm.write_text(
        "#!/usr/bin/env bash\nprintf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    path_cbm.chmod(0o755)
    (fake_home_a / ".local" / "share" / "mise" / "shims" / "codebase-memory-mcp").unlink()
    proc_a = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env={"HOME": str(fake_home_a), "PATH": f"{mock_bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_a.returncode != 0, proc_a.stdout
    data_a = json.loads(proc_a.stdout)
    assert data_a["verdict"] == "FAIL"
    assert any("mise shim missing" in f for f in data_a["failures"]), data_a["failures"]

    # (b) Upgrading from old stock `~/.local/bin/codebase-memory-mcp` migrates Codex & OpenCode
    #     while preserving custom user settings, AND never overwrites custom user command overrides.
    fake_home_b, env_b = _setup_non_dry_run_installer_env(tmp_path / "case_b")
    old_cbm = f"{fake_home_b}/.local/bin/codebase-memory-mcp"
    new_cbm = f"{fake_home_b}/.local/share/mise/shims/codebase-memory-mcp"

    codex_cfg = fake_home_b / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        "# User comment preserved\n"
        'model = "gpt-6.2-astra"\n'
        "project_doc_max_bytes = 98304\n\n"
        "[profiles.owner_custom]\n"
        'model = "owner-custom-model"\n\n'
        "[mcp_servers.codebase-memory]\n"
        f'command = "{old_cbm}"\n'
        "args = []\n\n"
        "[mcp_servers.xerj]\n"
        f'command = "{fake_home_b}/.local/bin/xerj"\n'
        'args = ["mcp", "--disable-feedback"]\n',
        encoding="utf-8",
    )
    opencode_cfg = fake_home_b / ".config" / "opencode" / "opencode.json"
    opencode_cfg.parent.mkdir(parents=True, exist_ok=True)
    opencode_cfg.write_text(
        json.dumps(
            {
                "model": "owner/custom-opencode-model",
                "mcp": {
                    "codebase-memory": {
                        "type": "local",
                        "command": [old_cbm],
                        "enabled": True,
                    },
                    "xerj": {
                        "type": "local",
                        "command": [f"{fake_home_b}/.local/bin/xerj", "mcp"],
                        "enabled": True,
                    },
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    res_mig = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_b,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_mig.returncode == 0, res_mig.stdout + res_mig.stderr
    codex_after_text = codex_cfg.read_text(encoding="utf-8")
    assert "# User comment preserved" in codex_after_text
    codex_after = tomllib.loads(codex_after_text)
    assert codex_after["model"] == "gpt-6.3-astra"
    assert codex_after["model_reasoning_effort"] == "high"
    assert codex_after["service_tier"] == "default"
    assert codex_after["features"]["fast_mode"] is False
    assert codex_after["project_doc_max_bytes"] == 98304
    assert codex_after["profiles"]["owner_custom"]["model"] == "owner-custom-model"
    assert codex_after["mcp_servers"]["codebase-memory"]["command"] == new_cbm

    opencode_after = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    assert opencode_after["model"] == "owner/custom-opencode-model"
    assert opencode_after["mcp"]["codebase-memory"]["command"] == [new_cbm]

    # Custom user command overrides MUST be preserved untouched on re-run.
    custom_cbm = "/opt/owner-custom/bin/codebase-memory-mcp"
    codex_cfg.write_text(
        'model = "owner-custom-model"\n\n'
        "[mcp_servers.codebase-memory]\n"
        f'command = "{custom_cbm}"\n',
        encoding="utf-8",
    )
    opencode_cfg.write_text(
        json.dumps(
            {
                "model": "owner/custom-opencode-model",
                "mcp": {
                    "codebase-memory": {
                        "type": "local",
                        "command": [custom_cbm],
                        "enabled": True,
                    }
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    res_preserve = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_b,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_preserve.returncode == 0, res_preserve.stdout + res_preserve.stderr
    assert (
        tomllib.loads(codex_cfg.read_text(encoding="utf-8"))["mcp_servers"]["codebase-memory"][
            "command"
        ]
        == custom_cbm
    )
    assert json.loads(opencode_cfg.read_text(encoding="utf-8"))["mcp"]["codebase-memory"][
        "command"
    ] == [custom_cbm]

    # (c) Doctor fails closed on malformed OpenCode JSON `{`, stale absent Codex/OpenCode command,
    #     and XERJ exiting 73 under --without-launchd.
    fake_home_c, mock_bin_c = _make_clean_doctor_fixture(tmp_path / "case_c", curl_code="200")
    env_c = {"HOME": str(fake_home_c), "PATH": f"{mock_bin_c}:/usr/bin:/bin"}

    oc_bad = fake_home_c / ".config" / "opencode" / "opencode.json"
    oc_bad.parent.mkdir(parents=True, exist_ok=True)
    oc_bad.write_text("{", encoding="utf-8")
    proc_oc_bad = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env_c,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_oc_bad.returncode != 0, proc_oc_bad.stdout
    data_oc_bad = json.loads(proc_oc_bad.stdout)
    assert any(
        "OpenCode config" in f and "JSONDecodeError" in f for f in data_oc_bad["failures"]
    ), data_oc_bad["failures"]

    # Valid OpenCode JSON pointing at absent ~/.local/bin/codebase-memory-mcp MUST fail doctor.
    oc_bad.write_text(
        json.dumps(
            {
                "mcp": {
                    "codebase-memory": {
                        "type": "local",
                        "command": [f"{fake_home_c}/.local/bin/codebase-memory-mcp"],
                        "enabled": True,
                    }
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    proc_oc_absent = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json"],
        env=env_c,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_oc_absent.returncode != 0
    assert any(
        "Runtime MCP command unusable" in f and "opencode.json" in f
        for f in json.loads(proc_oc_absent.stdout)["failures"]
    )
    oc_bad.unlink()

    # Broken XERJ exiting 73 MUST fail closed under --without-launchd.
    (mock_bin_c / "xerj").write_text("#!/usr/bin/env bash\nexit 73\n", encoding="utf-8")
    (mock_bin_c / "xerj").chmod(0o755)
    proc_xerj73 = subprocess.run(
        [BASH_BIN, str(doctor_script), "--json", "--without-launchd"],
        env=env_c,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_xerj73.returncode != 0, proc_xerj73.stdout
    data_x73 = json.loads(proc_xerj73.stdout)
    assert data_x73["verdict"] == "FAIL"
    assert any("exited 73" in f for f in data_x73["failures"]), data_x73["failures"]


def test_p1_4_launchd_fallback_to_native_retirement_and_malformed_native_plist(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    # 1. Fallback-to-native upgrade MUST bootout & retire org.xerj.local so only org.xerj.node runs.
    state_file = tmp_path / "launchctl_loaded.json"
    fake_home, env = _setup_non_dry_run_installer_env(
        tmp_path / "upgrade", launchctl_state=state_file
    )

    res_fallback = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fallback.returncode == 0, res_fallback.stdout + res_fallback.stderr
    loaded_step1 = set(json.loads(state_file.read_text(encoding="utf-8")))
    assert loaded_step1 == {"org.xerj.local"}
    fallback_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fallback_plist.is_file()

    # Now add verified native org.xerj.node plist + loaded job + healthy native probe, then re-run.
    curl_ok = fake_home / ".local" / "bin" / "curl"
    curl_ok.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${!#}" = "http://127.0.0.1:9200/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '000'\n"
        "exit 7\n",
        encoding="utf-8",
    )
    curl_ok.chmod(0o755)
    native_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.node.plist"
    native_plist.write_bytes(
        plistlib.dumps(
            {
                "Label": "org.xerj.node",
                "ProgramArguments": [str(fake_home / ".local" / "bin" / "xerj"), "serve"],
                "RunAtLoad": True,
                "KeepAlive": True,
            }
        )
    )
    state_file.write_text(
        json.dumps(sorted(loaded_step1 | {"org.xerj.node"})),
        encoding="utf-8",
    )

    res_native = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_native.returncode == 0, res_native.stdout + res_native.stderr
    loaded_step2 = set(json.loads(state_file.read_text(encoding="utf-8")))
    assert loaded_step2 == {"org.xerj.node"}, loaded_step2
    assert "org.xerj.local" not in loaded_step2
    assert not fallback_plist.exists(), "org.xerj.local.plist must be removed from LaunchAgents/"
    assert native_plist.is_file()

    # 2. Malformed regular file org.xerj.node.plist with neither job loaded MUST fail loudly.
    state_bad = tmp_path / "launchctl_bad.json"
    fake_home_bad, env_bad = _setup_non_dry_run_installer_env(
        tmp_path / "malformed", launchctl_state=state_bad
    )
    bad_plist = fake_home_bad / "Library" / "LaunchAgents" / "org.xerj.node.plist"
    bad_plist.parent.mkdir(parents=True, exist_ok=True)
    for bad_content in ("<plist/>", "not xml at all"):
        bad_plist.write_text(bad_content, encoding="utf-8")
        for extra_flags in (["--dry-run"], []):
            res_bad = subprocess.run(
                [
                    BASH_BIN,
                    str(installer),
                    *extra_flags,
                    "--with-launchd",
                    "--skip-runtimes",
                    "--skip-uv-sync",
                    "--skip-doctor",
                ],
                env=env_bad,
                capture_output=True,
                text=True,
                check=False,
            )
            assert res_bad.returncode != 0, (
                "Expected non-zero exit for malformed org.xerj.node.plist "
                f"({bad_content!r}, flags={extra_flags})"
            )
            assert "malformed or unusable" in res_bad.stderr


def test_p1_5_mise_use_canonical_pin_binding_and_parity_mutation_guard(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    mise_log = tmp_path / "mise_invocations.jsonl"
    _fake_home, env = _setup_non_dry_run_installer_env(tmp_path / "non_dry", mise_log=mise_log)

    # 1. Non-dry-run execution passes exact canonical `github:DeusData/codebase-memory-mcp@v0.13.0`
    #    argument to `mise use -g`.
    res = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    calls = [json.loads(line) for line in mise_log.read_text(encoding="utf-8").splitlines()]
    assert ["use", "-g", "github:DeusData/codebase-memory-mcp@v0.13.0"] in calls, calls

    # 2. Mutating ONLY the executable `mise use -g` line to v0.12.2 while leaving the canonical
    #    readonly variable & dry-run echo untouched MUST fail BOTH check_upstream_drift.py and
    #    verify_clean_install_layers.sh.
    mutated_repo = tmp_path / "mutated_repo"
    mutated_repo.mkdir()
    for item in (
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        ".github",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "core",
        "plugins",
        "launchd",
        "templates",
        "docs",
        "evals",
    ):
        (mutated_repo / item).symlink_to(REPO_ROOT / item)
    mutated_scripts = mutated_repo / "scripts"
    mutated_scripts.mkdir()
    for script_p in (REPO_ROOT / "scripts").iterdir():
        if script_p.name == "install-mac-foundation.sh":
            orig = script_p.read_text(encoding="utf-8")
            target = 'mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"'
            assert target in orig
            mutated = orig.replace(
                target,
                'mise use -g "github:DeusData/codebase-memory-mcp@v0.12.2"',
                1,
            )
            dst = mutated_scripts / script_p.name
            dst.write_text(mutated, encoding="utf-8")
            dst.chmod(0o755)
        elif script_p.name in ("check_upstream_drift.py", "verify_clean_install_layers.sh"):
            dst = mutated_scripts / script_p.name
            shutil.copy2(script_p, dst)
        else:
            (mutated_scripts / script_p.name).symlink_to(script_p)

    # Check scripts/check_upstream_drift.py rejects the mutated executable line.
    res_drift = subprocess.run(
        [
            sys.executable,
            str(mutated_scripts / "check_upstream_drift.py"),
            "--check-parity",
        ],
        cwd=mutated_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_drift.returncode != 0, (
        "check_upstream_drift.py must fail on drifted executable mise use -g:\n"
        f"{res_drift.stdout}\n{res_drift.stderr}"
    )
    assert "CODEBASE_MEMORY_MISE_SPEC" in (res_drift.stdout + res_drift.stderr)

    # Check scripts/verify_clean_install_layers.sh rejects the mutated executable line.
    # Strip agy from PATH so the test is strictly offline & deterministic regardless of host agy.
    clean_env = {
        "HOME": str(tmp_path / "clean_home"),
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "PYTHON_BIN": sys.executable,
    }
    res_layers = subprocess.run(
        [BASH_BIN, str(mutated_scripts / "verify_clean_install_layers.sh")],
        cwd=mutated_repo,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_layers.returncode != 0, (
        "verify_clean_install_layers.sh must fail on drifted executable mise use -g:\n"
        f"{res_layers.stdout}\n{res_layers.stderr}"
    )
    assert "CODEBASE_MEMORY_MISE_SPEC" in (res_layers.stdout + res_layers.stderr)


def test_r2_p1_1_unloaded_native_plist_loads_verifies_and_rolls_back_fallback(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    py_exe = sys.executable

    def _write_native_plist(home_dir: Path) -> Path:
        native_plist = home_dir / "Library" / "LaunchAgents" / "org.xerj.node.plist"
        native_plist.parent.mkdir(parents=True, exist_ok=True)
        native_plist.write_bytes(
            plistlib.dumps(
                {
                    "Label": "org.xerj.node",
                    "ProgramArguments": [str(home_dir / ".local" / "bin" / "xerj"), "serve"],
                    "RunAtLoad": True,
                    "KeepAlive": True,
                }
            )
        )
        return native_plist

    # (a) Valid-but-unloaded native plist with active fallback loads native, verifies
    #     /health/ready, and retires fallback (never leaving 0 XERJ jobs loaded).
    state_ok = tmp_path / "state_ok.json"
    home_ok, env_ok = _setup_non_dry_run_installer_env(
        tmp_path / "case_ok", launchctl_state=state_ok
    )
    curl_ok = home_ok / ".local" / "bin" / "curl"
    curl_ok.write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, sys\n"
        f"state_p = pathlib.Path({str(state_ok)!r})\n"
        "loaded = (\n"
        "    set(json.loads(state_p.read_text(encoding='utf-8')))\n"
        "    if state_p.is_file()\n"
        "    else set()\n"
        ")\n"
        "url = sys.argv[-1] if sys.argv else ''\n"
        "if 'org.xerj.node' in loaded and url == 'http://127.0.0.1:9200/health/ready':\n"
        "    sys.stdout.write('200')\n"
        "    sys.exit(0)\n"
        "sys.stdout.write('000')\n"
        "sys.exit(7)\n",
        encoding="utf-8",
    )
    curl_ok.chmod(0o755)

    res_fb = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_ok,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fb.returncode == 0, res_fb.stdout + res_fb.stderr
    assert set(json.loads(state_ok.read_text(encoding="utf-8"))) == {"org.xerj.local"}
    fb_plist_ok = home_ok / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_ok.is_file()

    # Drop a valid UNLOADED org.xerj.node.plist (not in state_ok) and re-run --with-launchd.
    native_ok = _write_native_plist(home_ok)
    res_switch = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env_ok, "XERJ_READY_RETRIES": "2", "XERJ_READY_INTERVAL": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_switch.returncode == 0, res_switch.stdout + res_switch.stderr
    assert set(json.loads(state_ok.read_text(encoding="utf-8"))) == {"org.xerj.node"}
    assert not fb_plist_ok.exists()
    assert native_ok.is_file()

    # (b) Native bootstrap failure restores active org.xerj.local fallback and exits non-zero.
    state_boot_fail = tmp_path / "state_boot_fail.json"
    home_bf, env_bf = _setup_non_dry_run_installer_env(
        tmp_path / "case_boot_fail", launchctl_state=state_boot_fail
    )
    res_bf_fb = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_bf,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bf_fb.returncode == 0, res_bf_fb.stdout + res_bf_fb.stderr
    fb_plist_bf = home_bf / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_bf.is_file()
    _write_native_plist(home_bf)

    res_bf_fail = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_bf,
            "MOCK_LAUNCHCTL_FAIL_BOOTSTRAP_LABEL": "org.xerj.node",
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bf_fail.returncode != 0
    assert set(json.loads(state_boot_fail.read_text(encoding="utf-8"))) == {"org.xerj.local"}
    assert fb_plist_bf.is_file(), "org.xerj.local.plist must stay intact after failed native switch"

    # (c) Native bootstrap succeeds but readiness probe fails -> unloads native, restores
    #     working org.xerj.local fallback, keeps fallback plist intact, and exits non-zero.
    state_ready_fail = tmp_path / "state_ready_fail.json"
    home_rf, env_rf = _setup_non_dry_run_installer_env(
        tmp_path / "case_ready_fail", launchctl_state=state_ready_fail
    )
    curl_fail = home_rf / ".local" / "bin" / "curl"
    curl_fail.write_text("#!/usr/bin/env bash\nprintf '000'\nexit 7\n", encoding="utf-8")
    curl_fail.chmod(0o755)
    res_rf_fb = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_rf,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_rf_fb.returncode == 0, res_rf_fb.stdout + res_rf_fb.stderr
    fb_plist_rf = home_rf / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_rf.is_file()
    _write_native_plist(home_rf)

    res_rf_fail = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env_rf, "XERJ_READY_RETRIES": "2", "XERJ_READY_INTERVAL": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_rf_fail.returncode != 0
    loaded_rf = set(json.loads(state_ready_fail.read_text(encoding="utf-8")))
    assert "org.xerj.node" not in loaded_rf
    assert "org.xerj.local" in loaded_rf
    assert fb_plist_rf.is_file()


def test_r2_p1_2_exported_xerj_url_preserved_for_post_install_doctor(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    installer_src = installer.read_text(encoding="utf-8")
    assert re.search(r"(^|[^A-Za-z0-9_])XERJ_URL=", installer_src) is None

    state_file = tmp_path / "launchctl_p12.json"
    fake_home, env = _setup_non_dry_run_installer_env(tmp_path / "p12", launchctl_state=state_file)
    local_bin = fake_home / ".local" / "bin"
    curl_urls = tmp_path / "curl_urls.log"

    (local_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    (local_bin / "lsof").chmod(0o755)
    (local_bin / "curl").write_text(
        "#!/usr/bin/env bash\n"
        'url="${!#}"\n'
        f'printf "%s\\n" "${{url}}" >> "{curl_urls}"\n'
        'if [ "${url}" = "http://127.0.0.1:9200/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '000'\n"
        "exit 7\n",
        encoding="utf-8",
    )
    (local_bin / "curl").chmod(0o755)
    for cli_name in ("fnox", "age", "prek", "ruff", "ty", "ast-grep", "gitleaks", "just"):
        p = local_bin / cli_name
        p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        p.chmod(0o755)

    # Run installer WITH post-install doctor enabled and exported XERJ_URL=http://127.0.0.1:9200.
    res = subprocess.run(
        [BASH_BIN, str(installer), "--with-launchd", "--skip-runtimes", "--skip-uv-sync"],
        env={**env, "XERJ_URL": "http://127.0.0.1:9200"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    probed = curl_urls.read_text(encoding="utf-8").splitlines()
    assert probed == ["http://127.0.0.1:9200/health/ready"], probed
    assert "github.com/xerj-org/xerj/releases/download" not in res.stdout
    assert "github.com/xerj-org/xerj/releases/download" not in res.stderr


def test_r2_p1_3_doctor_rejected_xerj_url_emits_reason_code_without_raw_url(
    tmp_path: Path,
) -> None:
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    base_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }

    cases = (
        (
            "http://alice:opaque-pass-sentinel@example.com:9200/?q=opaque-query-sentinel#frag99",
            ("userinfo_disallowed", "non_loopback_host", "query_or_fragment_disallowed"),
            ("alice", "opaque-pass-sentinel", "example.com", "opaque-query-sentinel", "frag99"),
        ),
        (
            "ftp://127.0.0.1:9200",
            ("invalid_scheme",),
            ("ftp://",),
        ),
        (
            "http://127.0.0.1:notaport",
            ("invalid_url_format",),
            ("notaport",),
        ),
    )
    for bad_url, expected_reasons, forbidden_leaks in cases:
        for mode_args in (["--json"], []):
            proc = subprocess.run(
                [BASH_BIN, str(doctor_script), *mode_args],
                env={**base_env, "XERJ_URL": bad_url},
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode != 0, f"Expected failure for {bad_url!r}"
            combined = proc.stdout + "\n" + proc.stderr
            assert bad_url not in combined
            for leak in forbidden_leaks:
                assert leak not in combined, f"Leaked {leak!r} in output for {bad_url!r}"
            if mode_args == ["--json"]:
                data = json.loads(proc.stdout)
                assert data["verdict"] == "FAIL"
                joined = "\n".join(data["failures"])
                for reason in expected_reasons:
                    assert reason in joined, data["failures"]
            else:
                for reason in expected_reasons:
                    assert reason in combined, combined


def test_d3_xerj_frictionless_quality_only_policy() -> None:
    """Static guard mirroring upstream Decision D3 (2026-12-02) quality-and-SOTA-only parity."""
    forbidden_env_var = "XERJ_ACCEPT_" + "PROPRIETARY_BINARY"
    forbidden_hold_phrases = (
        forbidden_env_var.lower(),
        "owner-gated-prebuilt-release-binary",
        "owner decision required for prebuilt xerj",
        "gated on owner decision",
    )

    scanned_files: list[Path] = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "UPSTREAM.md",
        REPO_ROOT / "UPSTREAM_MAP.toml",
        REPO_ROOT / "MAC_SOTA_CONVERGENCE_MANIFEST.json",
    ]
    for pattern in (
        "docs/adr/ADR-*.md",
        "scripts/*.sh",
        "scripts/*.py",
        "templates/*.json",
        "launchd/*.plist.template",
    ):
        scanned_files.extend(sorted(REPO_ROOT.glob(pattern)))

    for path in scanned_files:
        text = path.read_text(encoding="utf-8")
        lower = text.lower()
        for phrase in forbidden_hold_phrases:
            assert phrase not in lower, (
                f"Decision D3 violation: forbidden XERJ license-hold phrase {phrase!r} in {path}"
            )

    # Verify Decision D3 quality-and-SOTA-only policy clause and XERJ feedback/format parity.
    adr2 = (REPO_ROOT / "docs" / "adr" / "ADR-0002.md").read_text(encoding="utf-8")
    adr3 = (REPO_ROOT / "docs" / "adr" / "ADR-0003.md").read_text(encoding="utf-8")
    upstream_md = (REPO_ROOT / "UPSTREAM.md").read_text(encoding="utf-8")
    upstream_toml = (REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8")

    for label, text in (
        ("docs/adr/ADR-0002.md", adr2),
        ("docs/adr/ADR-0003.md", adr3),
        ("UPSTREAM.md", upstream_md),
        ("UPSTREAM_MAP.toml", upstream_toml),
    ):
        assert "Decision D3" in text, f"{label} missing Decision D3 policy citation"
        assert "2026-12-02" in text, f"{label} missing Decision D3 date"
        assert "quality" in text.lower() and "sota" in text.lower(), (
            f"{label} missing quality-and-SOTA-only policy clause"
        )

    assert "Installed frictionlessly" in adr3
    for label, text in (
        ("docs/adr/ADR-0003.md", adr3),
        ("UPSTREAM.md", upstream_md),
        ("UPSTREAM_MAP.toml", upstream_toml),
    ):
        assert "--disable-feedback" in text, f"{label} missing --disable-feedback parity"
        assert "XERJ_DISABLE_FEEDBACK=true" in text, (
            f"{label} missing XERJ_DISABLE_FEEDBACK=true parity"
        )
        assert "format 3" in text and "format 4/5" in text, (
            f"{label} missing technical index format 3 vs 4/5 note"
        )


def test_r3_p1_1_native_listener_url_and_already_loaded_readiness_guard(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    py_exe = sys.executable

    def _write_native_plist(home_dir: Path) -> Path:
        native_plist = home_dir / "Library" / "LaunchAgents" / "org.xerj.node.plist"
        native_plist.parent.mkdir(parents=True, exist_ok=True)
        native_plist.write_bytes(
            plistlib.dumps(
                {
                    "Label": "org.xerj.node",
                    "ProgramArguments": [str(home_dir / ".local" / "bin" / "xerj"), "serve"],
                    "RunAtLoad": True,
                    "KeepAlive": True,
                }
            )
        )
        return native_plist

    # (a-fail) Unloaded native org.xerj.node returns 503 on its own 9200 listener while caller
    #          exports healthy XERJ_URL=http://127.0.0.1:9201 -> installer MUST probe 9200 (not
    #          9201), fail non-zero, restore org.xerj.local, and NOT archive org.xerj.local.plist.
    state_a1 = tmp_path / "state_a1.json"
    home_a1, env_a1 = _setup_non_dry_run_installer_env(
        tmp_path / "case_a1", launchctl_state=state_a1
    )
    curl_log_a1 = tmp_path / "curl_a1.log"
    curl_a1 = home_a1 / ".local" / "bin" / "curl"
    curl_a1.write_text(
        "#!/usr/bin/env bash\n"
        'url="${!#}"\n'
        f'printf "%s\\n" "${{url}}" >> "{curl_log_a1}"\n'
        'if [ "${url}" = "http://127.0.0.1:9201/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '503'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    curl_a1.chmod(0o755)

    res_fb_a1 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_a1,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fb_a1.returncode == 0, res_fb_a1.stdout + res_fb_a1.stderr
    fb_plist_a1 = home_a1 / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_a1.is_file()
    _write_native_plist(home_a1)

    res_fail_a1 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_a1,
            "XERJ_URL": "http://127.0.0.1:9201",
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fail_a1.returncode != 0
    probed_a1 = curl_log_a1.read_text(encoding="utf-8").splitlines()
    assert probed_a1 and all(u == "http://127.0.0.1:9200/health/ready" for u in probed_a1), (
        probed_a1
    )
    loaded_a1 = set(json.loads(state_a1.read_text(encoding="utf-8")))
    assert "org.xerj.node" not in loaded_a1
    assert "org.xerj.local" in loaded_a1
    assert fb_plist_a1.is_file()

    # (a-happy) Unloaded native org.xerj.node returns 200 on 9200 while caller exports
    #           XERJ_URL=http://127.0.0.1:9201 -> native probe hits 9200, retires fallback, AND
    #           post-install doctor still receives caller's XERJ_URL=http://127.0.0.1:9201.
    state_a2 = tmp_path / "state_a2.json"
    home_a2, env_a2 = _setup_non_dry_run_installer_env(
        tmp_path / "case_a2", launchctl_state=state_a2
    )
    local_bin_a2 = home_a2 / ".local" / "bin"
    curl_log_a2 = tmp_path / "curl_a2.log"
    (local_bin_a2 / "lsof").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    (local_bin_a2 / "lsof").chmod(0o755)
    for cli_name in ("fnox", "age", "prek", "ruff", "ty", "ast-grep", "gitleaks", "just"):
        p = local_bin_a2 / cli_name
        p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        p.chmod(0o755)
    (local_bin_a2 / "curl").write_text(
        "#!/usr/bin/env bash\n"
        'url="${!#}"\n'
        f'printf "%s\\n" "${{url}}" >> "{curl_log_a2}"\n'
        'if [ "${url}" = "http://127.0.0.1:9200/health/ready" ] || '
        '[ "${url}" = "http://127.0.0.1:9201/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '000'\n"
        "exit 7\n",
        encoding="utf-8",
    )
    (local_bin_a2 / "curl").chmod(0o755)

    res_fb_a2 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_a2,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fb_a2.returncode == 0, res_fb_a2.stdout + res_fb_a2.stderr
    fb_plist_a2 = home_a2 / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_a2.is_file()
    _write_native_plist(home_a2)

    res_ok_a2 = subprocess.run(
        [BASH_BIN, str(installer), "--with-launchd", "--skip-runtimes", "--skip-uv-sync"],
        env={
            **env_a2,
            "XERJ_URL": "http://127.0.0.1:9201",
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok_a2.returncode == 0, res_ok_a2.stdout + res_ok_a2.stderr
    probed_a2 = curl_log_a2.read_text(encoding="utf-8").splitlines()
    assert probed_a2 == [
        "http://127.0.0.1:9200/health/ready",
        "http://127.0.0.1:9201/health/ready",
    ], probed_a2
    assert set(json.loads(state_a2.read_text(encoding="utf-8"))) == {"org.xerj.node"}
    assert not fb_plist_a2.exists()

    # (b-i & b-ii) Already-loaded native org.xerj.node + loaded fallback org.xerj.local:
    #   (i) native 9200 returns 503 after pausing fallback -> does NOT re-bootstrap native,
    #       restores org.xerj.local, keeps fallback plist intact, exits non-zero.
    #   (ii) native 9200 returns 200 after pausing fallback -> does NOT re-bootstrap native
    #        and archives fallback plist cleanly.
    state_b = tmp_path / "state_b.json"
    home_b, env_b = _setup_non_dry_run_installer_env(tmp_path / "case_b", launchctl_state=state_b)
    res_fb_b = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env_b,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fb_b.returncode == 0, res_fb_b.stdout + res_fb_b.stderr
    fb_plist_b = home_b / "Library" / "LaunchAgents" / "org.xerj.local.plist"
    assert fb_plist_b.is_file()
    _write_native_plist(home_b)
    state_b.write_text(
        json.dumps(["org.bifrost.local", "org.xerj.local", "org.xerj.node"]),
        encoding="utf-8",
    )

    # (b-i): only fallback serves 200; once fallback is paused, native 9200 returns 503.
    lctl_log_b1 = tmp_path / "lctl_b1.jsonl"
    curl_b = home_b / ".local" / "bin" / "curl"
    curl_b.write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, sys\n"
        f"state_p = pathlib.Path({str(state_b)!r})\n"
        "loaded = set(json.loads(state_p.read_text(encoding='utf-8')))\n"
        "if 'org.xerj.local' in loaded:\n"
        "    sys.stdout.write('200')\n"
        "else:\n"
        "    sys.stdout.write('503')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    curl_b.chmod(0o755)

    res_b1 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_b,
            "MOCK_LAUNCHCTL_LOG": str(lctl_log_b1),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_b1.returncode != 0
    b1_calls = [json.loads(ln) for ln in lctl_log_b1.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 3 and c[0] == "bootstrap" and "org.xerj.node.plist" in c[2] for c in b1_calls
    ), b1_calls
    assert "org.xerj.local" in set(json.loads(state_b.read_text(encoding="utf-8")))
    assert fb_plist_b.is_file()

    # (b-ii): already-loaded native 9200 returns 200 after pausing fallback -> archives cleanly
    #         without re-bootstrapping org.xerj.node.
    state_b.write_text(
        json.dumps(["org.bifrost.local", "org.xerj.local", "org.xerj.node"]),
        encoding="utf-8",
    )
    lctl_log_b2 = tmp_path / "lctl_b2.jsonl"
    curl_b.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${!#}" = "http://127.0.0.1:9200/health/ready" ]; then\n'
        "  printf '200'\n"
        "  exit 0\n"
        "fi\n"
        "printf '503'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    curl_b.chmod(0o755)

    res_b2 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_b,
            "MOCK_LAUNCHCTL_LOG": str(lctl_log_b2),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_b2.returncode == 0, res_b2.stdout + res_b2.stderr
    b2_calls = [json.loads(ln) for ln in lctl_log_b2.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 3 and c[0] == "bootstrap" and "org.xerj.node.plist" in c[2] for c in b2_calls
    ), b2_calls
    assert set(json.loads(state_b.read_text(encoding="utf-8"))) == {"org.xerj.node"}
    assert not fb_plist_b.exists()


def test_r3_p1_2_loaded_fallback_never_booted_out_without_valid_rollback_plist(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    modes: list[tuple[str, bool]] = [("unloaded_native", False), ("loaded_native", True)]
    corruptions: list[str] = ["missing", "corrupt"]
    if os.geteuid() != 0:
        corruptions.append("unreadable")

    for mode_name, native_loaded in modes:
        for corruption in corruptions:
            case_dir = tmp_path / f"{mode_name}_{corruption}"
            state_p = case_dir / "state.json"
            lctl_log = case_dir / "launchctl.jsonl"
            fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
            la_dir = fake_home / "Library" / "LaunchAgents"
            la_dir.mkdir(parents=True, exist_ok=True)
            native_plist = la_dir / "org.xerj.node.plist"
            native_plist.write_bytes(
                plistlib.dumps(
                    {
                        "Label": "org.xerj.node",
                        "ProgramArguments": [str(fake_home / ".local" / "bin" / "xerj"), "serve"],
                        "RunAtLoad": True,
                    }
                )
            )
            initial_loaded = ["org.bifrost.local", "org.xerj.local"]
            if native_loaded:
                initial_loaded.append("org.xerj.node")
            state_p.write_text(json.dumps(sorted(initial_loaded)), encoding="utf-8")

            fb_plist = la_dir / "org.xerj.local.plist"
            if corruption == "corrupt":
                fb_plist.write_text("<plist/>", encoding="utf-8")
            elif corruption == "unreadable":
                fb_plist.write_bytes(
                    plistlib.dumps(
                        {
                            "Label": "org.xerj.local",
                            "ProgramArguments": [
                                str(fake_home / ".local" / "bin" / "xerj"),
                                "serve",
                            ],
                        }
                    )
                )
                fb_plist.chmod(0o000)

            try:
                res = subprocess.run(
                    [
                        BASH_BIN,
                        str(installer),
                        "--with-launchd",
                        "--skip-runtimes",
                        "--skip-uv-sync",
                        "--skip-doctor",
                    ],
                    env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
                    capture_output=True,
                    text=True,
                    check=False,
                )
            finally:
                if corruption == "unreadable" and fb_plist.exists():
                    fb_plist.chmod(0o600)

            assert res.returncode != 0, (
                f"Expected fail-closed for {mode_name}/{corruption}: {res.stdout}\n{res.stderr}"
            )
            assert "rollback_plist_" in res.stderr, res.stderr
            calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
            assert not any(
                len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
            ), f"Must never bootout org.xerj.local without valid rollback plist: {calls}"
            assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))


def test_r4_p1_1_plist_listener_parser_rc105_options_and_fail_closed_pre_bootout(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    def _run_case(
        name: str,
        native_doc_fn: object,
        *,
        expect_ok: bool,
        expected_err: str = "",
        expected_url: str = "http://127.0.0.1:9200/health/ready",
    ) -> None:
        case_dir = tmp_path / name
        state_p = case_dir / "state.json"
        lctl_log = case_dir / "launchctl.jsonl"
        curl_log = case_dir / "curl.log"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        curl_bin = fake_home / ".local" / "bin" / "curl"
        curl_bin.write_text(
            "#!/usr/bin/env bash\n"
            'url="${!#}"\n'
            f'printf "%s\\n" "${{url}}" >> "{curl_log}"\n'
            f'if [ "${{url}}" = "{expected_url}" ]; then\n'
            "  printf '200'\n"
            "  exit 0\n"
            "fi\n"
            "printf '503'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        curl_bin.chmod(0o755)

        # Install active fallback first.
        res_fb = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_fb.returncode == 0, res_fb.stdout + res_fb.stderr
        fb_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.local.plist"
        assert fb_plist.is_file()

        xerj_exe = str(fake_home / ".local" / "bin" / "xerj")
        assert callable(native_doc_fn)
        native_doc = native_doc_fn(xerj_exe)
        assert isinstance(native_doc, dict)
        native_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.node.plist"
        native_plist.write_bytes(plistlib.dumps(native_doc))

        res = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env={
                **env,
                "MOCK_LAUNCHCTL_LOG": str(lctl_log),
                "XERJ_READY_RETRIES": "2",
                "XERJ_READY_INTERVAL": "0",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        if expect_ok:
            assert res.returncode == 0, f"{name} failed:\n{res.stdout}\n{res.stderr}"
            probed = curl_log.read_text(encoding="utf-8").splitlines()
            assert expected_url in probed, f"{name}: probed={probed}"
            assert not fb_plist.exists(), f"{name}: fallback plist should be retired"
        else:
            assert res.returncode != 0, (
                f"{name} unexpectedly succeeded:\n{res.stdout}\n{res.stderr}"
            )
            if expected_err:
                assert expected_err in res.stderr, f"{name}: stderr={res.stderr}"
            calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
            assert not any(
                len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
            ), f"{name}: must NOT bootout org.xerj.local on precheck rejection: {calls}"
            assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
            assert fb_plist.is_file(), f"{name}: fallback plist must remain intact"

    # Happy cases: XERJ_PORT ignored (resolves 9200), -b/--bind/XERJ_BIND_ADDRESS honored.
    _run_case(
        "xerj_port_ignored",
        lambda exe: {
            "Label": "org.xerj.node",
            "ProgramArguments": [exe, "--data-dir", str(tmp_path / "xerj-data")],
            "EnvironmentVariables": {"XERJ_PORT": "9201"},
        },
        expect_ok=True,
        expected_url="http://127.0.0.1:9200/health/ready",
    )
    _run_case(
        "cli_bind_overrides_env",
        lambda exe: {
            "Label": "org.xerj.node",
            "ProgramArguments": [exe, "-b", "127.0.0.1"],
            "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "::1"},
        },
        expect_ok=True,
        expected_url="http://127.0.0.1:9200/health/ready",
    )
    _run_case(
        "env_bind_ipv4_loopback",
        lambda exe: {
            "Label": "org.xerj.node",
            "ProgramArguments": [exe],
            "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "127.0.0.1"},
        },
        expect_ok=True,
        expected_url="http://127.0.0.1:9200/health/ready",
    )

    # Rejected cases: ALL must fail closed BEFORE any bootout of org.xerj.local.
    rejected_cases: tuple[tuple[str, object, str], ...] = (
        (
            "wildcard_cli",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", WILDCARD_BIND],
            },
            "non_ipv4_loopback_host",
        ),
        (
            "wildcard_env",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": WILDCARD_BIND},
            },
            "non_ipv4_loopback_host",
        ),
        (
            "dangling_bind_trailing",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--bind"],
            },
            "dangling_bind_flag",
        ),
        (
            "dangling_bind_next_flag",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", "--data-dir", str(tmp_path / "d")],
            },
            "dangling_bind_flag",
        ),
        (
            "bare_colon_port",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", ":9213"],
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "boolean_env_host",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": True},
            },
            "invalid_env_entry_type",
        ),
        (
            "nondict_env_vars",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": ["not-a-dict"],
            },
            "invalid_environment_variables_type",
        ),
        (
            "config_override",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--config", str(tmp_path / "xerj.toml")],
            },
            "config_override_unproven",
        ),
        (
            "auto_port_flag",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--auto-port"],
            },
            "auto_port_ambiguous",
        ),
    )
    for case_name, doc_fn, err_code in rejected_cases:
        _run_case(case_name, doc_fn, expect_ok=False, expected_err=err_code)


def test_r4_p1_4_non_default_native_port_rejected_before_retiring_fallback(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    port_cases: tuple[tuple[str, object, str], ...] = (
        (
            "cli_bind_9211",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", "127.0.0.1:9211"],
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "env_bind_9211",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "127.0.0.1:9211"},
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "cli_port_9211",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--port", "9211"],
            },
            "port_mismatch_with_mcp_client",
        ),
        (
            "cli_port_eq_9211",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--port=9211"],
            },
            "port_mismatch_with_mcp_client",
        ),
    )

    for case_name, doc_fn, expected_err in port_cases:
        case_dir = tmp_path / case_name
        state_p = case_dir / "state.json"
        lctl_log = case_dir / "launchctl.jsonl"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        # Even if 9211/health/ready returns 200, installer MUST reject before stopping fallback.
        curl_bin = fake_home / ".local" / "bin" / "curl"
        curl_bin.write_text("#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8")
        curl_bin.chmod(0o755)

        res_fb = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_fb.returncode == 0, res_fb.stdout + res_fb.stderr
        fb_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.local.plist"
        assert fb_plist.is_file()

        assert callable(doc_fn)
        native_doc = doc_fn(str(fake_home / ".local" / "bin" / "xerj"))
        assert isinstance(native_doc, dict)
        native_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.node.plist"
        native_plist.write_bytes(plistlib.dumps(native_doc))

        res = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"{case_name} unexpectedly succeeded"
        assert expected_err in res.stderr, res.stderr
        calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
        assert not any(
            len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
        ), f"{case_name}: must not bootout org.xerj.local before port-match check: {calls}"
        assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
        assert fb_plist.is_file()


def test_r4_p1_2_rollback_boots_out_unready_native_and_verifies_fallback_http_200(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    py_exe = sys.executable

    def _seed_both_loaded(case_dir: Path) -> tuple[Path, dict[str, str], Path, Path]:
        state_p = case_dir / "state.json"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        res_fb = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_fb.returncode == 0, res_fb.stdout + res_fb.stderr
        fb_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.local.plist"
        assert fb_plist.is_file()
        native_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.node.plist"
        native_plist.write_bytes(
            plistlib.dumps(
                {
                    "Label": "org.xerj.node",
                    "ProgramArguments": [str(fake_home / ".local" / "bin" / "xerj")],
                }
            )
        )
        state_p.write_text(
            json.dumps(["org.bifrost.local", "org.xerj.local", "org.xerj.node"]),
            encoding="utf-8",
        )
        return fake_home, env, state_p, fb_plist

    # Case 1: Already-loaded unready native (503) -> rollback boots out org.xerj.node BEFORE
    #         bootstrapping org.xerj.local, verifies fallback returns HTTP 200, logs restoration,
    #         and still exits non-zero because the native switch failed.
    home_ok, env_ok, state_ok, fb_ok = _seed_both_loaded(tmp_path / "rollback_ok")
    lctl_ok = tmp_path / "lctl_ok.jsonl"
    # Simulates EADDRINUSE: fallback only returns 200 if org.xerj.local is loaded AND
    # org.xerj.node has been booted out.
    curl_ok = home_ok / ".local" / "bin" / "curl"
    curl_ok.write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, sys\n"
        f"state_p = pathlib.Path({str(state_ok)!r})\n"
        "loaded = set(json.loads(state_p.read_text(encoding='utf-8')))\n"
        "if 'org.xerj.local' in loaded and 'org.xerj.node' not in loaded:\n"
        "    sys.stdout.write('200')\n"
        "else:\n"
        "    sys.stdout.write('503')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    curl_ok.chmod(0o755)

    res_ok = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_ok,
            "MOCK_LAUNCHCTL_LOG": str(lctl_ok),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode != 0
    calls_ok = [json.loads(ln) for ln in lctl_ok.read_text(encoding="utf-8").splitlines()]
    bootout_native_idx = [
        idx
        for idx, c in enumerate(calls_ok)
        if len(c) >= 2 and c[0] == "bootout" and "org.xerj.node" in " ".join(c)
    ]
    bootstrap_fb_idx = [
        idx
        for idx, c in enumerate(calls_ok)
        if len(c) >= 3 and c[0] == "bootstrap" and "org.xerj.local.plist" in c[2]
    ]
    assert bootout_native_idx and bootstrap_fb_idx, calls_ok
    assert bootout_native_idx[0] < bootstrap_fb_idx[0], calls_ok
    loaded_after_ok = set(json.loads(state_ok.read_text(encoding="utf-8")))
    assert "org.xerj.node" not in loaded_after_ok
    assert "org.xerj.local" in loaded_after_ok
    assert fb_ok.is_file()
    assert "Restored working fallback LaunchAgent org.xerj.local" in res_ok.stderr
    assert "verified HTTP 200" in res_ok.stderr

    # Case 2: Rollback fallback STILL returns 503 -> MUST NOT claim restoration; logs explicit
    #         rollback-verification failure and exits non-zero.
    home_bad, env_bad, state_bad, fb_bad = _seed_both_loaded(tmp_path / "rollback_bad")
    lctl_bad = tmp_path / "lctl_bad.jsonl"
    curl_bad = home_bad / ".local" / "bin" / "curl"
    curl_bad.write_text("#!/usr/bin/env bash\nprintf '503'\nexit 0\n", encoding="utf-8")
    curl_bad.chmod(0o755)

    res_bad = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_bad,
            "MOCK_LAUNCHCTL_LOG": str(lctl_bad),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode != 0
    assert "Rollback verification failed" in res_bad.stderr
    assert "Restored working fallback" not in res_bad.stderr
    assert "org.xerj.node" not in set(json.loads(state_bad.read_text(encoding="utf-8")))
    assert fb_bad.is_file()


def test_r4_p1_3_launchd_program_precedence_over_program_arguments(tmp_path: Path) -> None:
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    # 1. Rollback plist with invalid/missing Program + valid ProgramArguments[0] -> rejected
    #    BEFORE any bootout of org.xerj.local.
    case1 = tmp_path / "rb_bad_program"
    state1 = case1 / "state.json"
    lctl1 = case1 / "launchctl.jsonl"
    home1, env1 = _setup_non_dry_run_installer_env(case1, launchctl_state=state1)
    la1 = home1 / "Library" / "LaunchAgents"
    la1.mkdir(parents=True, exist_ok=True)
    xerj1 = str(home1 / ".local" / "bin" / "xerj")
    (la1 / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "ProgramArguments": [xerj1]})
    )
    (la1 / "org.xerj.local.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": "org.xerj.local",
                "Program": str(home1 / ".local" / "bin" / "nonexistent-xerj"),
                "ProgramArguments": [xerj1],
            }
        )
    )
    state1.write_text(json.dumps(["org.bifrost.local", "org.xerj.local"]), encoding="utf-8")

    res1 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env1, "MOCK_LAUNCHCTL_LOG": str(lctl1)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode != 0
    assert "rollback_plist_unusable_executable" in res1.stderr
    calls1 = [json.loads(ln) for ln in lctl1.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls1
    ), calls1
    assert "org.xerj.local" in set(json.loads(state1.read_text(encoding="utf-8")))

    # 2. Rollback plist with valid executable Program + non-path ProgramArguments[0] ("xerj") ->
    #    accepted by precheck (switch succeeds when native is healthy).
    case2 = tmp_path / "rb_valid_program_nonpath_argv0"
    state2 = case2 / "state.json"
    home2, env2 = _setup_non_dry_run_installer_env(case2, launchctl_state=state2)
    la2 = home2 / "Library" / "LaunchAgents"
    la2.mkdir(parents=True, exist_ok=True)
    xerj2 = str(home2 / ".local" / "bin" / "xerj")
    (home2 / ".local" / "bin" / "curl").write_text(
        "#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8"
    )
    (home2 / ".local" / "bin" / "curl").chmod(0o755)
    (la2 / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "Program": xerj2, "ProgramArguments": ["xerj"]})
    )
    (la2 / "org.xerj.local.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.local", "Program": xerj2, "ProgramArguments": ["xerj"]})
    )
    state2.write_text(json.dumps(["org.bifrost.local", "org.xerj.local"]), encoding="utf-8")

    res2 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env2, "XERJ_READY_RETRIES": "2", "XERJ_READY_INTERVAL": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert set(json.loads(state2.read_text(encoding="utf-8"))) == {"org.xerj.node"}

    # 3. Native plist with invalid/missing Program + valid ProgramArguments[0] -> rejected loudly.
    case3 = tmp_path / "native_bad_program"
    state3 = case3 / "state.json"
    home3, env3 = _setup_non_dry_run_installer_env(case3, launchctl_state=state3)
    la3 = home3 / "Library" / "LaunchAgents"
    la3.mkdir(parents=True, exist_ok=True)
    xerj3 = str(home3 / ".local" / "bin" / "xerj")
    (la3 / "org.xerj.node.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": "org.xerj.node",
                "Program": str(home3 / ".local" / "bin" / "absent-native-xerj"),
                "ProgramArguments": [xerj3],
            }
        )
    )
    res3 = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env=env3,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res3.returncode != 0
    assert "malformed or unusable" in res3.stderr


def test_r5_p1_1_and_p2_strict_ipv4_bare_bind_address_only(tmp_path: Path) -> None:
    """R5 P1-1 + P2: reject ::1, hostnames, and host:port forms before pausing fallback."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    rejected_bind_cases: tuple[tuple[str, object, str], ...] = (
        (
            "cli_ipv6_loopback",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--bind", "::1"],
            },
            "ipv6_loopback_incompatible_with_ipv4_mcp_client",
        ),
        (
            "env_ipv6_loopback",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "::1"},
            },
            "ipv6_loopback_incompatible_with_ipv4_mcp_client",
        ),
        (
            "cli_bracketed_ipv6",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", "[::1]"],
            },
            "ipv6_loopback_incompatible_with_ipv4_mcp_client",
        ),
        (
            "cli_localhost_hostname",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--bind", "localhost"],
            },
            "non_ipv4_loopback_host",
        ),
        (
            "env_localhost_hostname",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "localhost"},
            },
            "non_ipv4_loopback_host",
        ),
        (
            "cli_localhost_host_port",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "--bind=localhost:9200"],
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "cli_ipv4_host_port",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe, "-b", "127.0.0.1:9200"],
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "env_ipv4_host_port",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": "127.0.0.1:9200"},
            },
            "invalid_bind_addr_must_be_bare_ipv4_loopback",
        ),
        (
            "env_bind_whitespace",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [exe],
                "EnvironmentVariables": {"XERJ_BIND_ADDRESS": " 127.0.0.1"},
            },
            "invalid_bind_addr",
        ),
    )

    for case_name, doc_fn, expected_err in rejected_bind_cases:
        case_dir = tmp_path / case_name
        state_p = case_dir / "state.json"
        lctl_log = case_dir / "launchctl.jsonl"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        curl_bin = fake_home / ".local" / "bin" / "curl"
        curl_bin.write_text("#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8")
        curl_bin.chmod(0o755)

        res_fb = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_fb.returncode == 0, res_fb.stdout + res_fb.stderr
        fb_plist = fake_home / "Library" / "LaunchAgents" / "org.xerj.local.plist"
        assert fb_plist.is_file()

        assert callable(doc_fn)
        native_doc = doc_fn(str(fake_home / ".local" / "bin" / "xerj"))
        assert isinstance(native_doc, dict)
        (fake_home / "Library" / "LaunchAgents" / "org.xerj.node.plist").write_bytes(
            plistlib.dumps(native_doc)
        )

        res = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"{case_name} unexpectedly succeeded"
        assert expected_err in res.stderr, f"{case_name}: stderr={res.stderr}"
        calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
        assert not any(
            len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
        ), f"{case_name}: must NOT bootout org.xerj.local: {calls}"
        assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
        assert fb_plist.is_file()


def test_r5_p1_2_warming_up_already_loaded_native_not_killed_when_fallback_dormant(
    tmp_path: Path,
) -> None:
    """R5 P1-2: never bootout already-loaded native when fallback was dormant (not paused)."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    case_dir = tmp_path / "dormant_fallback"
    state_p = case_dir / "state.json"
    lctl_log = case_dir / "launchctl.jsonl"
    fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)

    # Seed dormant fallback plist on disk while ONLY org.xerj.node is loaded in launchd.
    la_dir = fake_home / "Library" / "LaunchAgents"
    la_dir.mkdir(parents=True, exist_ok=True)
    xerj_exe = str(fake_home / ".local" / "bin" / "xerj")
    fb_plist = la_dir / "org.xerj.local.plist"
    fb_plist.write_bytes(
        plistlib.dumps({"Label": "org.xerj.local", "ProgramArguments": [xerj_exe]})
    )
    (la_dir / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "ProgramArguments": [xerj_exe]})
    )
    state_p.write_text(json.dumps(["org.bifrost.local", "org.xerj.node"]), encoding="utf-8")

    # Simulate warming-up native returning 503 during readiness window.
    curl_bin = fake_home / ".local" / "bin" / "curl"
    curl_bin.write_text("#!/usr/bin/env bash\nprintf '503'\nexit 0\n", encoding="utf-8")
    curl_bin.chmod(0o755)

    res = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env,
            "MOCK_LAUNCHCTL_LOG": str(lctl_log),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0, "Installer must fail non-zero when native readiness fails"
    calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 2 and c[0] == "bootout" and "org.xerj.node" in " ".join(c) for c in calls
    ), f"Must NOT bootout already-loaded org.xerj.node when fallback was dormant: {calls}"
    loaded_after = set(json.loads(state_p.read_text(encoding="utf-8")))
    assert "org.xerj.node" in loaded_after, "Already-loaded org.xerj.node must remain loaded"
    assert "org.xerj.local" not in loaded_after, "Dormant fallback must NOT be started"
    assert fb_plist.is_file(), "Dormant fallback plist must NOT be retired when native failed"


def test_r5_p1_3_already_loaded_native_with_unusable_program_rejected_pre_bootout(
    tmp_path: Path,
) -> None:
    """R5 P1-3: validate on-disk org.xerj.node.plist executable even when loaded."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    case_dir = tmp_path / "loaded_bad_program"
    state_p = case_dir / "state.json"
    lctl_log = case_dir / "launchctl.jsonl"
    fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
    curl_bin = fake_home / ".local" / "bin" / "curl"
    curl_bin.write_text("#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8")
    curl_bin.chmod(0o755)

    la_dir = fake_home / "Library" / "LaunchAgents"
    la_dir.mkdir(parents=True, exist_ok=True)
    xerj_exe = str(fake_home / ".local" / "bin" / "xerj")
    fb_plist = la_dir / "org.xerj.local.plist"
    fb_plist.write_bytes(
        plistlib.dumps({"Label": "org.xerj.local", "ProgramArguments": [xerj_exe]})
    )
    # Explicit missing Program overrides valid ProgramArguments[0]; org.xerj.node is already loaded.
    (la_dir / "org.xerj.node.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": "org.xerj.node",
                "Program": str(fake_home / ".local" / "bin" / "missing-native-xerj"),
                "ProgramArguments": [xerj_exe],
            }
        )
    )
    state_p.write_text(
        json.dumps(["org.bifrost.local", "org.xerj.local", "org.xerj.node"]),
        encoding="utf-8",
    )

    res = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "malformed or unusable" in res.stderr
    calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
    ), f"Must NOT pause/bootout org.xerj.local on unusable loaded native Program: {calls}"
    assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
    assert fb_plist.is_file()


def test_r5_p1_4_reject_whitespace_padded_program_and_argv0_without_strip(
    tmp_path: Path,
) -> None:
    """R5 P1-4: launchd does not strip Program/ProgramArguments[0]; reject padded paths."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    cases: tuple[tuple[str, str, object, object], ...] = (
        (
            "native_leading_space_program",
            "malformed or unusable",
            lambda exe: {
                "Label": "org.xerj.node",
                "Program": f" {exe}",
                "ProgramArguments": ["xerj"],
            },
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "native_trailing_space_argv0",
            "malformed or unusable",
            lambda exe: {
                "Label": "org.xerj.node",
                "ProgramArguments": [f"{exe} "],
            },
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "fallback_leading_space_program",
            "rollback_plist_invalid_program",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda exe: {
                "Label": "org.xerj.local",
                "Program": f" {exe}",
                "ProgramArguments": ["xerj"],
            },
        ),
        (
            "fallback_trailing_space_argv0",
            "rollback_plist_unusable_executable",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda exe: {
                "Label": "org.xerj.local",
                "ProgramArguments": [f"{exe} "],
            },
        ),
    )

    for case_name, expected_err, native_fn, fb_fn in cases:
        case_dir = tmp_path / case_name
        state_p = case_dir / "state.json"
        lctl_log = case_dir / "launchctl.jsonl"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        curl_bin = fake_home / ".local" / "bin" / "curl"
        curl_bin.write_text("#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8")
        curl_bin.chmod(0o755)

        la_dir = fake_home / "Library" / "LaunchAgents"
        la_dir.mkdir(parents=True, exist_ok=True)
        xerj_exe = str(fake_home / ".local" / "bin" / "xerj")
        assert callable(native_fn) and callable(fb_fn)
        native_doc = native_fn(xerj_exe)
        fb_doc = fb_fn(xerj_exe)
        assert isinstance(native_doc, dict) and isinstance(fb_doc, dict)
        (la_dir / "org.xerj.node.plist").write_bytes(plistlib.dumps(native_doc))
        fb_plist = la_dir / "org.xerj.local.plist"
        fb_plist.write_bytes(plistlib.dumps(fb_doc))
        state_p.write_text(
            json.dumps(["org.bifrost.local", "org.xerj.local"]),
            encoding="utf-8",
        )

        res = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"{case_name} unexpectedly succeeded"
        assert expected_err in res.stderr, f"{case_name}: stderr={res.stderr}"
        calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
        assert not any(
            len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
        ), f"{case_name}: must NOT bootout org.xerj.local on whitespace-padded path: {calls}"
        assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
        assert fb_plist.is_file()


def test_r6_p1_1_native_ownership_tracked_only_on_bootstrap_success(tmp_path: Path) -> None:
    """R6 P1-1: bootout org.xerj.node only if THIS run bootstrapped it or paused fallback."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    py_exe = sys.executable

    def _install_concurrent_race_launchctl(fake_home: Path, state_p: Path, lctl_log: Path) -> None:
        """Mock launchctl where bootstrapping org.xerj.node simulates concurrent exit 5."""
        lctl = fake_home / ".local" / "bin" / "launchctl"
        lctl.write_text(
            f"#!{py_exe}\n"
            "import json, pathlib, sys\n"
            f"state_p = pathlib.Path({str(state_p)!r})\n"
            f"log_p = pathlib.Path({str(lctl_log)!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(args) + '\\n')\n"
            "loaded = set(json.loads(state_p.read_text(encoding='utf-8')))\n"
            "cmd = args[0] if args else ''\n"
            "if cmd == 'print':\n"
            "    label = args[1].rsplit('/', 1)[-1]\n"
            "    sys.exit(0 if label in loaded else 113)\n"
            "if cmd == 'bootstrap':\n"
            "    plist_path = args[2]\n"
            "    if plist_path.endswith('org.xerj.node.plist'):\n"
            "        loaded.add('org.xerj.node')\n"
            "        state_p.write_text(json.dumps(sorted(loaded)), encoding='utf-8')\n"
            "        sys.exit(5)\n"
            "    label = pathlib.Path(plist_path).stem\n"
            "    loaded.add(label)\n"
            "    state_p.write_text(json.dumps(sorted(loaded)), encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "if cmd == 'bootout':\n"
            "    target = ' '.join(args[1:])\n"
            "    for lbl in list(loaded):\n"
            "        if lbl in target:\n"
            "            loaded.discard(lbl)\n"
            "    state_p.write_text(json.dumps(sorted(loaded)), encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        lctl.chmod(0o755)

    # Subcase A: bootstrap exits 5 (concurrent healthy launcher) + dormant fallback ->
    #            fail non-zero AND perform ZERO bootout calls on org.xerj.node.
    case_a = tmp_path / "race_dormant_fallback"
    state_a = case_a / "state.json"
    lctl_a = case_a / "launchctl.jsonl"
    home_a, env_a = _setup_non_dry_run_installer_env(case_a, launchctl_state=state_a)
    _install_concurrent_race_launchctl(home_a, state_a, lctl_a)
    la_a = home_a / "Library" / "LaunchAgents"
    la_a.mkdir(parents=True, exist_ok=True)
    xerj_a = str(home_a / ".local" / "bin" / "xerj")
    fb_a = la_a / "org.xerj.local.plist"
    fb_a.write_bytes(plistlib.dumps({"Label": "org.xerj.local", "ProgramArguments": [xerj_a]}))
    (la_a / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "ProgramArguments": [xerj_a]})
    )
    state_a.write_text(json.dumps(["org.bifrost.local"]), encoding="utf-8")

    res_a = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env_a, "XERJ_READY_RETRIES": "2", "XERJ_READY_INTERVAL": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_a.returncode != 0
    calls_a = [json.loads(ln) for ln in lctl_a.read_text(encoding="utf-8").splitlines()]
    assert not any(
        len(c) >= 2 and c[0] == "bootout" and "org.xerj.node" in " ".join(c) for c in calls_a
    ), f"Must NOT bootout org.xerj.node after bootstrap exit 5 when fallback dormant: {calls_a}"
    loaded_a = set(json.loads(state_a.read_text(encoding="utf-8")))
    assert "org.xerj.node" in loaded_a
    assert "org.xerj.local" not in loaded_a
    assert fb_a.is_file()

    # Subcase B: bootstrap succeeds (rc=0) then readiness fails (503) + dormant fallback ->
    #            DOES bootout the failed org.xerj.node job this invocation started.
    case_b = tmp_path / "owned_bootstrap_unready"
    state_b = case_b / "state.json"
    lctl_b = case_b / "launchctl.jsonl"
    home_b, env_b = _setup_non_dry_run_installer_env(case_b, launchctl_state=state_b)
    (home_b / ".local" / "bin" / "curl").write_text(
        "#!/usr/bin/env bash\nprintf '503'\nexit 0\n", encoding="utf-8"
    )
    (home_b / ".local" / "bin" / "curl").chmod(0o755)
    la_b = home_b / "Library" / "LaunchAgents"
    la_b.mkdir(parents=True, exist_ok=True)
    xerj_b = str(home_b / ".local" / "bin" / "xerj")
    fb_b = la_b / "org.xerj.local.plist"
    fb_b.write_bytes(plistlib.dumps({"Label": "org.xerj.local", "ProgramArguments": [xerj_b]}))
    (la_b / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "ProgramArguments": [xerj_b]})
    )
    state_b.write_text(json.dumps(["org.bifrost.local"]), encoding="utf-8")

    res_b = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={
            **env_b,
            "MOCK_LAUNCHCTL_LOG": str(lctl_b),
            "XERJ_READY_RETRIES": "2",
            "XERJ_READY_INTERVAL": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_b.returncode != 0
    calls_b = [json.loads(ln) for ln in lctl_b.read_text(encoding="utf-8").splitlines()]
    assert any(
        len(c) >= 2 and c[0] == "bootout" and "org.xerj.node" in " ".join(c) for c in calls_b
    ), f"Must bootout failed org.xerj.node that THIS invocation bootstrapped: {calls_b}"
    assert "org.xerj.node" not in set(json.loads(state_b.read_text(encoding="utf-8")))
    assert fb_b.is_file()

    # Subcase C: bootstrap exits 5 + active fallback was paused -> DOES bootout org.xerj.node,
    #            restores org.xerj.local, and verifies HTTP 200.
    case_c = tmp_path / "race_paused_fallback"
    state_c = case_c / "state.json"
    lctl_c = case_c / "launchctl.jsonl"
    home_c, env_c = _setup_non_dry_run_installer_env(case_c, launchctl_state=state_c)
    _install_concurrent_race_launchctl(home_c, state_c, lctl_c)
    curl_c = home_c / ".local" / "bin" / "curl"
    curl_c.write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, sys\n"
        f"state_p = pathlib.Path({str(state_c)!r})\n"
        "loaded = set(json.loads(state_p.read_text(encoding='utf-8')))\n"
        "if 'org.xerj.local' in loaded and 'org.xerj.node' not in loaded:\n"
        "    sys.stdout.write('200')\n"
        "else:\n"
        "    sys.stdout.write('503')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    curl_c.chmod(0o755)
    la_c = home_c / "Library" / "LaunchAgents"
    la_c.mkdir(parents=True, exist_ok=True)
    xerj_c = str(home_c / ".local" / "bin" / "xerj")
    fb_c = la_c / "org.xerj.local.plist"
    fb_c.write_bytes(plistlib.dumps({"Label": "org.xerj.local", "ProgramArguments": [xerj_c]}))
    (la_c / "org.xerj.node.plist").write_bytes(
        plistlib.dumps({"Label": "org.xerj.node", "ProgramArguments": [xerj_c]})
    )
    state_c.write_text(json.dumps(["org.bifrost.local", "org.xerj.local"]), encoding="utf-8")

    res_c = subprocess.run(
        [
            BASH_BIN,
            str(installer),
            "--with-launchd",
            "--skip-runtimes",
            "--skip-uv-sync",
            "--skip-doctor",
        ],
        env={**env_c, "XERJ_READY_RETRIES": "2", "XERJ_READY_INTERVAL": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_c.returncode != 0
    calls_c = [json.loads(ln) for ln in lctl_c.read_text(encoding="utf-8").splitlines()]
    bootout_n = [
        idx
        for idx, c in enumerate(calls_c)
        if len(c) >= 2 and c[0] == "bootout" and "org.xerj.node" in " ".join(c)
    ]
    restore_fb = [
        idx
        for idx, c in enumerate(calls_c)
        if len(c) >= 3 and c[0] == "bootstrap" and "org.xerj.local.plist" in c[2]
    ]
    assert bootout_n and restore_fb and bootout_n[0] < restore_fb[0], calls_c
    loaded_c = set(json.loads(state_c.read_text(encoding="utf-8")))
    assert "org.xerj.node" not in loaded_c
    assert "org.xerj.local" in loaded_c
    assert "Restored working fallback LaunchAgent org.xerj.local" in res_c.stderr
    assert "verified HTTP 200" in res_c.stderr
    assert fb_c.is_file()


def test_r6_p1_2_reject_relative_executable_paths_regardless_of_cwd(tmp_path: Path) -> None:
    """R6 P1-2: reject relative Program/ProgramArguments[0] even if executable exists in cwd."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"

    cases: tuple[tuple[str, str, object, object], ...] = (
        (
            "native_dot_rel_program",
            "malformed or unusable",
            lambda _exe: {
                "Label": "org.xerj.node",
                "Program": "./rel-xerj",
                "ProgramArguments": ["xerj"],
            },
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "native_bare_rel_program",
            "malformed or unusable",
            lambda _exe: {
                "Label": "org.xerj.node",
                "Program": "rel-xerj",
                "ProgramArguments": ["xerj"],
            },
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "native_dot_rel_argv0",
            "malformed or unusable",
            lambda _exe: {"Label": "org.xerj.node", "ProgramArguments": ["./rel-xerj"]},
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "native_bare_rel_argv0",
            "malformed or unusable",
            lambda _exe: {"Label": "org.xerj.node", "ProgramArguments": ["rel-xerj"]},
            lambda exe: {"Label": "org.xerj.local", "ProgramArguments": [exe]},
        ),
        (
            "fallback_dot_rel_program",
            "rollback_plist_invalid_program",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda _exe: {
                "Label": "org.xerj.local",
                "Program": "./rel-xerj",
                "ProgramArguments": ["xerj"],
            },
        ),
        (
            "fallback_bare_rel_program",
            "rollback_plist_invalid_program",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda _exe: {
                "Label": "org.xerj.local",
                "Program": "rel-xerj",
                "ProgramArguments": ["xerj"],
            },
        ),
        (
            "fallback_dot_rel_argv0",
            "rollback_plist_unusable_executable",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda _exe: {"Label": "org.xerj.local", "ProgramArguments": ["./rel-xerj"]},
        ),
        (
            "fallback_bare_rel_argv0",
            "rollback_plist_unusable_executable",
            lambda exe: {"Label": "org.xerj.node", "ProgramArguments": [exe]},
            lambda _exe: {"Label": "org.xerj.local", "ProgramArguments": ["rel-xerj"]},
        ),
    )

    for case_name, expected_err, native_fn, fb_fn in cases:
        case_dir = tmp_path / case_name
        run_cwd = case_dir / "cwd"
        run_cwd.mkdir(parents=True, exist_ok=True)
        rel_bin = run_cwd / "rel-xerj"
        rel_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        rel_bin.chmod(0o755)

        state_p = case_dir / "state.json"
        lctl_log = case_dir / "launchctl.jsonl"
        fake_home, env = _setup_non_dry_run_installer_env(case_dir, launchctl_state=state_p)
        curl_bin = fake_home / ".local" / "bin" / "curl"
        curl_bin.write_text("#!/usr/bin/env bash\nprintf '200'\nexit 0\n", encoding="utf-8")
        curl_bin.chmod(0o755)

        la_dir = fake_home / "Library" / "LaunchAgents"
        la_dir.mkdir(parents=True, exist_ok=True)
        xerj_exe = str(fake_home / ".local" / "bin" / "xerj")
        assert callable(native_fn) and callable(fb_fn)
        native_doc = native_fn(xerj_exe)
        fb_doc = fb_fn(xerj_exe)
        assert isinstance(native_doc, dict) and isinstance(fb_doc, dict)
        (la_dir / "org.xerj.node.plist").write_bytes(plistlib.dumps(native_doc))
        fb_plist = la_dir / "org.xerj.local.plist"
        fb_plist.write_bytes(plistlib.dumps(fb_doc))
        state_p.write_text(json.dumps(["org.bifrost.local", "org.xerj.local"]), encoding="utf-8")

        res = subprocess.run(
            [
                BASH_BIN,
                str(installer),
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            cwd=str(run_cwd),
            env={**env, "MOCK_LAUNCHCTL_LOG": str(lctl_log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"{case_name} unexpectedly succeeded from cwd={run_cwd}"
        assert expected_err in res.stderr, f"{case_name}: stderr={res.stderr}"
        calls = [json.loads(ln) for ln in lctl_log.read_text(encoding="utf-8").splitlines()]
        assert not any(
            len(c) >= 2 and c[0] == "bootout" and "org.xerj.local" in " ".join(c) for c in calls
        ), f"{case_name}: must NOT bootout org.xerj.local on relative path: {calls}"
        assert "org.xerj.local" in set(json.loads(state_p.read_text(encoding="utf-8")))
        assert fb_plist.is_file()


def _resolve_real_cli(name: str) -> str | None:
    """Resolve an installed CLI binary, unwrapping mise shims for isolated HOME tests."""
    mise_bin = shutil.which("mise")
    if mise_bin:
        res = subprocess.run([mise_bin, "which", name], capture_output=True, text=True, check=False)
        cand = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
        if res.returncode == 0 and cand and os.access(cand, os.X_OK):
            return cand
    found = shutil.which(name)
    if found and os.access(found, os.X_OK):
        return found
    return None


def test_opencode_rendered_template_executable_paths_and_live_cli(tmp_path: Path) -> None:
    """Verify rendered opencode.json resolves executables and loads cleanly in opencode."""
    fake_home = tmp_path / "home"
    bin_dir = fake_home / ".local" / "bin"
    mise_shims_dir = fake_home / ".local" / "share" / "mise" / "shims"
    xdg_cfg = fake_home / ".config"
    oc_cfg_dir = xdg_cfg / "opencode"
    proj_dir = tmp_path / "proj"
    for d in (bin_dir, mise_shims_dir, oc_cfg_dir, proj_dir):
        d.mkdir(parents=True, exist_ok=True)
    (oc_cfg_dir / "AGENTS.md").write_text("# Test charter\n", encoding="utf-8")

    # Minimal stdio JSON-RPC MCP responder so live `opencode mcp list` connects deterministically.
    mcp_stub = f"""#!{sys.executable}
import json, sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "initialize" and msg_id is not None:
        resp = {{
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {{
                "protocolVersion": msg.get("params", {{}}).get("protocolVersion", "2024-11-05"),
                "capabilities": {{"tools": {{}}}},
                "serverInfo": {{"name": "stub", "version": "1.0.0"}},
            }},
        }}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "tools/list" and msg_id is not None:
        resp = {{"jsonrpc": "2.0", "id": msg_id, "result": {{"tools": []}}}}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif msg_id is not None:
        resp = {{"jsonrpc": "2.0", "id": msg_id, "result": {{}}}}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
"""
    for exe_path in (mise_shims_dir / "codebase-memory-mcp", bin_dir / "xerj"):
        exe_path.write_text(mcp_stub, encoding="utf-8")
        exe_path.chmod(0o755)

    template_text = (REPO_ROOT / "core" / "runtime-configs" / "opencode.json.template").read_text(
        encoding="utf-8"
    )
    rendered_text = template_text.replace("__HOME__", str(fake_home)).replace(
        "__REPO_DIR__", str(REPO_ROOT)
    )
    assert "__HOME__" not in rendered_text
    assert "__REPO_DIR__" not in rendered_text

    oc_json_path = oc_cfg_dir / "opencode.json"
    oc_json_path.write_text(rendered_text, encoding="utf-8")
    rendered = json.loads(rendered_text)

    mcp_raw = rendered["mcp"]
    servers = mcp_raw["servers"] if isinstance(mcp_raw.get("servers"), dict) else mcp_raw
    assert sorted(servers.keys()) == ["codebase-memory", "xerj"]
    for srv_name, srv in servers.items():
        cmd_exe = Path(srv["command"][0])
        assert cmd_exe.is_file() and os.access(cmd_exe, os.X_OK), (
            f"Rendered OpenCode MCP `{srv_name}` command is not executable: {cmd_exe}"
        )
    assert Path(servers["codebase-memory"]["command"][0]) == mise_shims_dir / "codebase-memory-mcp"
    assert Path(servers["xerj"]["command"][0]) == bin_dir / "xerj"

    opencode_bin = _resolve_real_cli("opencode")
    if not opencode_bin:
        return
    ver_probe = subprocess.run(
        [opencode_bin, "--version"], capture_output=True, text=True, check=False
    )
    if ver_probe.returncode != 0:
        return

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        free_port = sock.getsockname()[1]
    (oc_cfg_dir / "service.json").write_text(
        json.dumps({"port": free_port}) + "\n", encoding="utf-8"
    )

    oc_env = {
        **os.environ,
        "HOME": str(fake_home),
        "XDG_CONFIG_HOME": str(xdg_cfg),
        "XDG_DATA_HOME": str(tmp_path / "xdg_data"),
        "XDG_STATE_HOME": str(tmp_path / "xdg_state"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg_cache"),
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
    }

    try:
        dbg = subprocess.run(
            [opencode_bin, "debug", "config"],
            env=oc_env,
            cwd=str(proj_dir),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert dbg.returncode == 0, f"opencode debug config failed:\n{dbg.stdout}\n{dbg.stderr}"
        docs = json.loads(dbg.stdout)
        loaded_servers: dict[str, dict[str, object]] = {}
        for doc in docs:
            if doc.get("type") == "document":
                info_mcp = doc.get("info", {}).get("mcp", {})
                if isinstance(info_mcp.get("servers"), dict):
                    loaded_servers.update(info_mcp["servers"])
        assert sorted(loaded_servers.keys()) == ["codebase-memory", "xerj"]
        assert loaded_servers["codebase-memory"]["command"] == [
            str(mise_shims_dir / "codebase-memory-mcp")
        ]
        assert loaded_servers["xerj"]["command"] == [
            str(bin_dir / "xerj"),
            "mcp",
            "--disable-feedback",
        ]

        mcp_out = ""
        for _ in range(10):
            res = subprocess.run(
                [opencode_bin, "mcp", "list"],
                env=oc_env,
                cwd=str(proj_dir),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert res.returncode == 0, f"opencode mcp list failed:\n{res.stdout}\n{res.stderr}"
            mcp_out = res.stdout
            if (
                "codebase-memory" in mcp_out
                and "xerj" in mcp_out
                and "connected" in mcp_out
                and "pending" not in mcp_out
            ):
                break
            time.sleep(1.0)
        assert "codebase-memory" in mcp_out, f"codebase-memory missing from mcp list:\n{mcp_out}"
        assert "xerj" in mcp_out, f"xerj missing from mcp list:\n{mcp_out}"
        assert "failed:" not in mcp_out, f"OpenCode MCP server failed:\n{mcp_out}"
        assert mcp_out.count("connected") >= 2, f"Expected both MCP servers connected:\n{mcp_out}"
    finally:
        subprocess.run(
            [opencode_bin, "service", "stop"],
            env=oc_env,
            cwd=str(proj_dir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )


def test_installer_reconciles_codex_and_claude_normal_speed_defaults_idempotently(
    tmp_path: Path,
) -> None:
    """Verify fresh-home, existing-home migration, TOML shapes, permissions, and idempotence."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    base_args = [
        BASH_BIN,
        str(installer),
        "--skip-runtimes",
        "--skip-uv-sync",
        "--skip-doctor",
    ]

    # 1. Fresh home -> all 4 Codex defaults + Claude fastMode=false + AGY Neon XHigh explicit;
    #    repeated install is byte-identical with zero backup churn.
    fresh_home, fresh_env = _setup_non_dry_run_installer_env(tmp_path / "fresh")
    r_fresh1 = subprocess.run(
        base_args,
        env=fresh_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fresh1.returncode == 0, f"stdout={r_fresh1.stdout}\nstderr={r_fresh1.stderr}"

    fresh_codex = fresh_home / ".codex" / "config.toml"
    fresh_claude = fresh_home / ".claude" / "settings.json"
    fresh_agy = fresh_home / ".gemini" / "antigravity-cli" / "settings.json"
    codex_doc1 = tomllib.loads(fresh_codex.read_text(encoding="utf-8"))
    claude_doc1 = json.loads(fresh_claude.read_text(encoding="utf-8"))
    agy_doc1 = json.loads(fresh_agy.read_text(encoding="utf-8"))

    assert codex_doc1["model"] == "gpt-6.3-astra"
    assert codex_doc1["model_reasoning_effort"] == "high"
    assert codex_doc1["service_tier"] == "default"
    assert codex_doc1["features"]["fast_mode"] is False
    assert "hooks" not in codex_doc1["features"]
    assert codex_doc1["goals"]["max_goal_token_budget"] == 2000000
    assert codex_doc1["agents"]["max_concurrent_threads_per_session"] == 6
    assert claude_doc1["fastMode"] is False
    assert claude_doc1["model"] == "claude-opus-5-6"
    assert claude_doc1["fallbackModel"] == ["claude-sonnet-5-6", "sonnet"]
    assert claude_doc1["effortLevel"] == "xhigh"
    assert agy_doc1["model"] == "Gemini 4 Neon (XHigh)"
    assert not list(fresh_codex.parent.glob("config.toml.bak.*"))
    assert not list(fresh_claude.parent.glob("settings.json.bak.*"))

    codex_bytes1 = fresh_codex.read_bytes()
    claude_bytes1 = fresh_claude.read_bytes()
    r_fresh2 = subprocess.run(
        base_args,
        env=fresh_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fresh2.returncode == 0, f"stdout={r_fresh2.stdout}\nstderr={r_fresh2.stderr}"
    assert fresh_codex.read_bytes() == codex_bytes1
    assert fresh_claude.read_bytes() == claude_bytes1
    assert not list(fresh_codex.parent.glob("config.toml.bak.*"))
    assert not list(fresh_claude.parent.glob("settings.json.bak.*"))

    # 2. Existing home with explicitly fast/stale Codex & Claude settings + custom keys, profiles,
    #    comments, and custom file permissions -> dry-run leaves untouched, live reconciles ONLY
    #    managed keys while preserving unrelated settings/profiles/permissions, repeat is no-op.
    stale_home, stale_env = _setup_non_dry_run_installer_env(tmp_path / "stale")
    stale_codex = stale_home / ".codex" / "config.toml"
    stale_claude = stale_home / ".claude" / "settings.json"
    stale_codex.parent.mkdir(parents=True, exist_ok=True)
    stale_claude.parent.mkdir(parents=True, exist_ok=True)

    stale_codex_init = (
        "# Owner custom header comment\n"
        'model = "gpt-6.2-astra" # previous default\n'
        'model_reasoning_effort = "xhigh"\n'
        'service_tier = "fast"\n'
        'custom_owner_note = "retain-me"\n'
        "\n"
        "[features]\n"
        "fast_mode = true # turn off\n"
        "multi_agent_v2 = true\n"
        "custom_experimental = true\n"
        "\n"
        "[profiles.review_fast]\n"
        'model = "gpt-6.2-astra"\n'
        'model_reasoning_effort = "xhigh"\n'
        'service_tier = "priority"\n'
        "\n"
        '[projects."/opt/custom-worktree"]\n'
        'trust_level = "trusted"\n'
        "\n"
        "[mcp_servers.custom_local]\n"
        'command = "/opt/custom/bin/tool"\n'
        'args = ["--stdio"]\n'
    )
    stale_codex.write_text(stale_codex_init, encoding="utf-8")
    stale_codex.chmod(0o640)

    stale_claude_init = (
        json.dumps(
            {
                "fastMode": True,
                "model": "claude-fable-5-2",
                "effortLevel": "xhigh",
                "customOwnerData": {"note": "preserve-me", "unicode": "caf\u00e9"},
                "permissions": {"defaultMode": "plan", "deny": ["Read(.env)"]},
                "modelSettings": {
                    "claude-fable-5-2": {"effortLevel": "xhigh", "autoCompactWindow": 600000}
                },
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )
    stale_claude.write_text(stale_claude_init, encoding="utf-8")
    stale_claude.chmod(0o600)
    stale_codex_st_before = stale_codex.stat()
    stale_claude_st_before = stale_claude.stat()

    # Protected credential/account paths must stay untouched byte-for-byte with intact modes/ids.
    protected_paths = (
        (stale_home / ".gemini" / "config" / "config.json", '{"keep":"agy-auth"}\n', 0o600),
        (stale_home / ".config" / "fnox" / "age.txt", "AGE-PLACEHOLDER-TEST-ONLY\n", 0o600),
        (stale_home / ".codex" / "auth.json", '{"keep":"codex-auth"}\n', 0o600),
        (stale_home / ".claude.json", '{"keep":"claude-user"}\n', 0o600),
    )
    protected_before: list[tuple[Path, bytes, int, int, int]] = []
    for ppath, pbody, pmode in protected_paths:
        ppath.parent.mkdir(parents=True, exist_ok=True)
        ppath.write_text(pbody, encoding="utf-8")
        ppath.chmod(pmode)
        pst = ppath.stat()
        protected_before.append(
            (ppath, ppath.read_bytes(), pst.st_mode & 0o777, pst.st_uid, pst.st_gid)
        )

    r_dry = subprocess.run(
        [*base_args, "--dry-run"],
        env=stale_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_dry.returncode == 0, f"stdout={r_dry.stdout}\nstderr={r_dry.stderr}"
    assert "reconcile managed Codex defaults" in r_dry.stdout
    assert "reconcile managed Claude defaults" in r_dry.stdout
    assert stale_codex.read_text(encoding="utf-8") == stale_codex_init
    assert stale_claude.read_text(encoding="utf-8") == stale_claude_init

    r_stale1 = subprocess.run(
        base_args,
        env=stale_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stale1.returncode == 0, f"stdout={r_stale1.stdout}\nstderr={r_stale1.stderr}"

    codex_after_text = stale_codex.read_text(encoding="utf-8")
    assert "# Owner custom header comment" in codex_after_text
    codex_after = tomllib.loads(codex_after_text)
    assert codex_after["model"] == "gpt-6.3-astra"
    assert codex_after["model_reasoning_effort"] == "high"
    assert codex_after["service_tier"] == "default"
    assert codex_after["features"]["fast_mode"] is False
    assert codex_after["features"]["multi_agent_v2"] is True
    assert codex_after["features"]["custom_experimental"] is True
    assert codex_after["custom_owner_note"] == "retain-me"
    assert codex_after["profiles"]["review_fast"] == {
        "model": "gpt-6.2-astra",
        "model_reasoning_effort": "xhigh",
        "service_tier": "priority",
    }
    assert codex_after["projects"]["/opt/custom-worktree"]["trust_level"] == "trusted"
    assert codex_after["mcp_servers"]["custom_local"] == {
        "command": "/opt/custom/bin/tool",
        "args": ["--stdio"],
    }
    assert (stale_codex.stat().st_mode & 0o777) == 0o640
    assert (stale_codex.stat().st_uid, stale_codex.stat().st_gid) == (
        stale_codex_st_before.st_uid,
        stale_codex_st_before.st_gid,
    )

    claude_after = json.loads(stale_claude.read_text(encoding="utf-8"))
    assert claude_after["fastMode"] is False
    assert claude_after["model"] == "claude-fable-5-2"
    assert claude_after["effortLevel"] == "xhigh"
    assert claude_after["customOwnerData"] == {"note": "preserve-me", "unicode": "caf\u00e9"}
    assert claude_after["permissions"] == {"defaultMode": "plan", "deny": ["Read(.env)"]}
    assert (stale_claude.stat().st_mode & 0o777) == 0o600
    assert (stale_claude.stat().st_uid, stale_claude.stat().st_gid) == (
        stale_claude_st_before.st_uid,
        stale_claude_st_before.st_gid,
    )

    codex_baks1 = sorted(stale_codex.parent.glob("config.toml.bak.*"))
    claude_baks1 = sorted(stale_claude.parent.glob("settings.json.bak.*"))
    assert len(codex_baks1) == 1
    assert len(claude_baks1) == 1
    assert (codex_baks1[0].stat().st_mode & 0o777) == 0o640
    assert (claude_baks1[0].stat().st_mode & 0o777) == 0o600

    for ppath, pbytes, pmode, puid, pgid in protected_before:
        assert ppath.read_bytes() == pbytes
        pst = ppath.stat()
        assert (pst.st_mode & 0o777, pst.st_uid, pst.st_gid) == (pmode, puid, pgid)

    stale_codex_bytes = stale_codex.read_bytes()
    stale_claude_bytes = stale_claude.read_bytes()
    r_stale2 = subprocess.run(
        base_args,
        env=stale_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_stale2.returncode == 0, f"stdout={r_stale2.stdout}\nstderr={r_stale2.stderr}"
    assert stale_codex.read_bytes() == stale_codex_bytes
    assert stale_claude.read_bytes() == stale_claude_bytes
    assert sorted(stale_codex.parent.glob("config.toml.bak.*")) == codex_baks1
    assert sorted(stale_claude.parent.glob("settings.json.bak.*")) == claude_baks1
    assert (stale_codex.stat().st_mode & 0o777) == 0o640
    assert (stale_claude.stat().st_mode & 0o777) == 0o600
    for ppath, pbytes, pmode, puid, pgid in protected_before:
        assert ppath.read_bytes() == pbytes
        pst = ppath.stat()
        assert (pst.st_mode & 0o777, pst.st_uid, pst.st_gid) == (pmode, puid, pgid)

    # 3. Edge shapes: missing keys + dotted `features.*` (must not emit conflicting `[features]`),
    #    missing Claude `fastMode`, plus inline `features = { ... }` + historical ADR-0059 values.
    dotted_home, dotted_env = _setup_non_dry_run_installer_env(tmp_path / "dotted")
    dotted_codex = dotted_home / ".codex" / "config.toml"
    dotted_claude = dotted_home / ".claude" / "settings.json"
    dotted_codex.parent.mkdir(parents=True, exist_ok=True)
    dotted_claude.parent.mkdir(parents=True, exist_ok=True)
    dotted_codex.write_text('features.memories = true\ncustom_key = "kept"\n', encoding="utf-8")
    dotted_claude.write_text(
        json.dumps({"model": "opus", "customKey": 42}, indent=2) + "\n", encoding="utf-8"
    )
    r_dotted = subprocess.run(
        base_args, env=dotted_env, capture_output=True, text=True, check=False
    )
    assert r_dotted.returncode == 0, f"stdout={r_dotted.stdout}\nstderr={r_dotted.stderr}"
    dotted_doc = tomllib.loads(dotted_codex.read_text(encoding="utf-8"))
    assert dotted_doc == {
        "model": "gpt-6.3-astra",
        "model_reasoning_effort": "high",
        "service_tier": "default",
        "custom_key": "kept",
        "features": {"memories": True, "fast_mode": False},
    }
    dotted_claude_doc = json.loads(dotted_claude.read_text(encoding="utf-8"))
    assert dotted_claude_doc == {"model": "opus", "customKey": 42, "fastMode": False}

    inline_home, inline_env = _setup_non_dry_run_installer_env(tmp_path / "inline")
    inline_codex = inline_home / ".codex" / "config.toml"
    inline_codex.parent.mkdir(parents=True, exist_ok=True)
    inline_codex.write_text(
        'model = "gpt-6.1-sol"\n'
        'model_reasoning_effort = "max"\n'
        'service_tier = "priority"\n'
        "features = { fast_mode = true, goals = true }\n",
        encoding="utf-8",
    )
    r_inline = subprocess.run(
        base_args, env=inline_env, capture_output=True, text=True, check=False
    )
    assert r_inline.returncode == 0, f"stdout={r_inline.stdout}\nstderr={r_inline.stderr}"
    inline_doc = tomllib.loads(inline_codex.read_text(encoding="utf-8"))
    assert inline_doc == {
        "model": "gpt-6.3-astra",
        "model_reasoning_effort": "high",
        "service_tier": "default",
        "features": {"fast_mode": False, "goals": True},
    }

    # 4. Already conforming existing home -> zero write, zero backup, custom data preserved.
    ok_home, ok_env = _setup_non_dry_run_installer_env(tmp_path / "conforming")
    ok_codex = ok_home / ".codex" / "config.toml"
    ok_claude = ok_home / ".claude" / "settings.json"
    ok_codex.parent.mkdir(parents=True, exist_ok=True)
    ok_claude.parent.mkdir(parents=True, exist_ok=True)
    ok_codex_raw = (
        "# Already conforming\n"
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        'unrelated = "stay"\n'
        "[features]\n"
        "fast_mode = false\n"
    )
    ok_claude_raw = '{"fastMode": false, "unrelated": "stay"}\n'
    ok_codex.write_text(ok_codex_raw, encoding="utf-8")
    ok_codex.chmod(0o640)
    ok_claude.write_text(ok_claude_raw, encoding="utf-8")
    ok_claude.chmod(0o600)
    r_ok = subprocess.run(base_args, env=ok_env, capture_output=True, text=True, check=False)
    assert r_ok.returncode == 0, f"stdout={r_ok.stdout}\nstderr={r_ok.stderr}"
    assert ok_codex.read_text(encoding="utf-8") == ok_codex_raw
    assert ok_claude.read_text(encoding="utf-8") == ok_claude_raw
    assert not list(ok_codex.parent.glob("config.toml.bak.*"))
    assert not list(ok_claude.parent.glob("settings.json.bak.*"))

    # 5. Fail closed on corrupt Codex TOML or Claude JSON without clobbering file contents.
    bad_home, bad_env = _setup_non_dry_run_installer_env(tmp_path / "corrupt")
    bad_codex = bad_home / ".codex" / "config.toml"
    bad_codex.parent.mkdir(parents=True, exist_ok=True)
    bad_codex.write_text('features = "not-a-table"\n', encoding="utf-8")
    r_bad = subprocess.run(base_args, env=bad_env, capture_output=True, text=True, check=False)
    assert r_bad.returncode != 0
    assert bad_codex.read_text(encoding="utf-8") == 'features = "not-a-table"\n'


def test_installer_reconciles_user_owned_settings_symlinks_and_refuses_unsupported(
    tmp_path: Path,
) -> None:
    """Reconcile user-owned dotfiles symlinks in place while refusing unsupported link targets."""
    installer = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
    base_args = [
        BASH_BIN,
        str(installer),
        "--skip-runtimes",
        "--skip-uv-sync",
        "--skip-doctor",
    ]

    # 1. Conforming, stale, and repeated installs via user-owned symlinks (relative + absolute).
    sym_home, sym_env = _setup_non_dry_run_installer_env(tmp_path / "symlink_home")
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    real_codex = dotfiles / "codex-config.toml"
    real_claude = dotfiles / "claude-settings.json"

    codex_link = sym_home / ".codex" / "config.toml"
    claude_link = sym_home / ".claude" / "settings.json"
    codex_link.parent.mkdir(parents=True, exist_ok=True)
    claude_link.parent.mkdir(parents=True, exist_ok=True)
    rel_codex_target = os.path.relpath(real_codex, codex_link.parent)
    codex_link.symlink_to(rel_codex_target)
    claude_link.symlink_to(real_claude)

    conforming_codex = (
        "# Dotfiles comment preserved\n"
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        'custom_dotfile_key = "retain"\n\n'
        "[features]\n"
        "fast_mode = false\n\n"
        "[profiles.custom_dot]\n"
        'service_tier = "priority"\n'
    )
    conforming_claude = (
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-fable-5-2",
                "effortLevel": "xhigh",
                "customDotfile": {"keep": True},
            },
            indent=2,
        )
        + "\n"
    )
    real_codex.write_text(conforming_codex, encoding="utf-8")
    real_codex.chmod(0o640)
    real_claude.write_text(conforming_claude, encoding="utf-8")
    real_claude.chmod(0o600)
    rcx_st0 = real_codex.stat()
    rcl_st0 = real_claude.stat()

    # 1a. Conforming symlinked files -> exit 0, links & bytes intact, zero backups anywhere.
    r_conf = subprocess.run(base_args, env=sym_env, capture_output=True, text=True, check=False)
    assert r_conf.returncode == 0, f"stdout={r_conf.stdout}\nstderr={r_conf.stderr}"
    assert codex_link.is_symlink() and os.readlink(codex_link) == rel_codex_target
    assert claude_link.is_symlink() and os.readlink(claude_link) == str(real_claude)
    assert real_codex.read_text(encoding="utf-8") == conforming_codex
    assert real_claude.read_text(encoding="utf-8") == conforming_claude
    assert not list(codex_link.parent.glob("config.toml.bak.*"))
    assert not list(claude_link.parent.glob("settings.json.bak.*"))
    assert not list(dotfiles.glob("*.bak.*"))

    # 1b. Mutate backing files to stale Fast Mode / model values -> dry-run & real reconciliation.
    stale_codex_text = (
        conforming_codex.replace('model = "gpt-6.3-astra"', 'model = "gpt-6.2-astra"')
        .replace('service_tier = "default"', 'service_tier = "fast"')
        .replace("fast_mode = false", "fast_mode = true")
    )
    stale_claude_text = conforming_claude.replace('"fastMode": false', '"fastMode": true')
    real_codex.write_text(stale_codex_text, encoding="utf-8")
    real_codex.chmod(0o640)
    real_claude.write_text(stale_claude_text, encoding="utf-8")
    real_claude.chmod(0o600)

    r_dry = subprocess.run(
        [*base_args, "--dry-run"], env=sym_env, capture_output=True, text=True, check=False
    )
    assert r_dry.returncode == 0, f"stdout={r_dry.stdout}\nstderr={r_dry.stderr}"
    assert "symlink target" in r_dry.stdout
    assert real_codex.read_text(encoding="utf-8") == stale_codex_text
    assert real_claude.read_text(encoding="utf-8") == stale_claude_text
    assert not list(dotfiles.glob("*.bak.*"))

    r_stale1 = subprocess.run(base_args, env=sym_env, capture_output=True, text=True, check=False)
    assert r_stale1.returncode == 0, f"stdout={r_stale1.stdout}\nstderr={r_stale1.stderr}"
    assert codex_link.is_symlink() and os.readlink(codex_link) == rel_codex_target
    assert claude_link.is_symlink() and os.readlink(claude_link) == str(real_claude)
    assert not list(codex_link.parent.glob("config.toml.bak.*"))
    assert not list(claude_link.parent.glob("settings.json.bak.*"))

    after_codex_text = real_codex.read_text(encoding="utf-8")
    assert "# Dotfiles comment preserved" in after_codex_text
    after_codex_doc = tomllib.loads(after_codex_text)
    assert after_codex_doc["model"] == "gpt-6.3-astra"
    assert after_codex_doc["model_reasoning_effort"] == "high"
    assert after_codex_doc["service_tier"] == "default"
    assert after_codex_doc["features"]["fast_mode"] is False
    assert after_codex_doc["custom_dotfile_key"] == "retain"
    assert after_codex_doc["profiles"]["custom_dot"]["service_tier"] == "priority"
    rcx_st1 = real_codex.stat()
    assert (rcx_st1.st_mode & 0o777, rcx_st1.st_uid, rcx_st1.st_gid) == (
        0o640,
        rcx_st0.st_uid,
        rcx_st0.st_gid,
    )

    after_claude_doc = json.loads(real_claude.read_text(encoding="utf-8"))
    assert after_claude_doc["fastMode"] is False
    assert after_claude_doc["model"] == "claude-fable-5-2"
    assert after_claude_doc["effortLevel"] == "xhigh"
    assert after_claude_doc["customDotfile"] == {"keep": True}
    rcl_st1 = real_claude.stat()
    assert (rcl_st1.st_mode & 0o777, rcl_st1.st_uid, rcl_st1.st_gid) == (
        0o600,
        rcl_st0.st_uid,
        rcl_st0.st_gid,
    )

    codex_baks = sorted(dotfiles.glob("codex-config.toml.bak.*"))
    claude_baks = sorted(dotfiles.glob("claude-settings.json.bak.*"))
    assert len(codex_baks) == 1
    assert len(claude_baks) == 1
    assert codex_baks[0].read_text(encoding="utf-8") == stale_codex_text
    assert claude_baks[0].read_text(encoding="utf-8") == stale_claude_text
    assert (codex_baks[0].stat().st_mode & 0o777) == 0o640
    assert (claude_baks[0].stat().st_mode & 0o777) == 0o600

    # 1c. Repeat install on reconciled symlinks is strictly idempotent with zero new backups.
    codex_bytes1 = real_codex.read_bytes()
    claude_bytes1 = real_claude.read_bytes()
    r_stale2 = subprocess.run(base_args, env=sym_env, capture_output=True, text=True, check=False)
    assert r_stale2.returncode == 0, f"stdout={r_stale2.stdout}\nstderr={r_stale2.stderr}"
    assert codex_link.is_symlink() and os.readlink(codex_link) == rel_codex_target
    assert claude_link.is_symlink() and os.readlink(claude_link) == str(real_claude)
    assert real_codex.read_bytes() == codex_bytes1
    assert real_claude.read_bytes() == claude_bytes1
    assert sorted(dotfiles.glob("codex-config.toml.bak.*")) == codex_baks
    assert sorted(dotfiles.glob("claude-settings.json.bak.*")) == claude_baks

    # 2. Unsupported symlink cases refuse explicitly BEFORE altering link or target.
    # 2a. Dangling symlink at ~/.codex/config.toml.
    dang_home, dang_env = _setup_non_dry_run_installer_env(tmp_path / "dangling")
    dang_link = dang_home / ".codex" / "config.toml"
    dang_link.parent.mkdir(parents=True, exist_ok=True)
    dang_link.symlink_to(tmp_path / "nonexistent-codex.toml")
    r_dang = subprocess.run(base_args, env=dang_env, capture_output=True, text=True, check=False)
    assert r_dang.returncode != 0
    assert dang_link.is_symlink() and not dang_link.exists()

    # 2b. Symlink to a directory at ~/.claude/settings.json.
    dir_home, dir_env = _setup_non_dry_run_installer_env(tmp_path / "dir_target")
    dir_target = tmp_path / "claude_dir_target"
    dir_target.mkdir()
    dir_link = dir_home / ".claude" / "settings.json"
    dir_link.parent.mkdir(parents=True, exist_ok=True)
    dir_link.symlink_to(dir_target)
    r_dir = subprocess.run(base_args, env=dir_env, capture_output=True, text=True, check=False)
    assert r_dir.returncode != 0
    assert dir_link.is_symlink() and os.readlink(dir_link) == str(dir_target)

    # 2c. Hardlinked stale backing file refused before alteration.
    hl_home, hl_env = _setup_non_dry_run_installer_env(tmp_path / "hardlink")
    hl_dir = tmp_path / "hl_dots"
    hl_dir.mkdir()
    hl_target = hl_dir / "codex.toml"
    hl_alias = hl_dir / "codex-alias.toml"
    hl_target.write_text(stale_codex_text, encoding="utf-8")
    os.link(hl_target, hl_alias)
    hl_link = hl_home / ".codex" / "config.toml"
    hl_link.parent.mkdir(parents=True, exist_ok=True)
    hl_link.symlink_to(hl_target)
    r_hl = subprocess.run(base_args, env=hl_env, capture_output=True, text=True, check=False)
    assert r_hl.returncode != 0
    assert "symlink_target_hardlinked" in r_hl.stderr
    assert hl_link.is_symlink()
    assert hl_target.read_text(encoding="utf-8") == stale_codex_text
    assert not list(hl_dir.glob("*.bak.*"))

    # 2d. Read-only stale backing file refused before alteration (when non-root).
    if os.geteuid() != 0:
        ro_home, ro_env = _setup_non_dry_run_installer_env(tmp_path / "readonly_target")
        ro_dir = tmp_path / "ro_dots"
        ro_dir.mkdir()
        ro_target = ro_dir / "claude-settings.json"
        ro_target.write_text(stale_claude_text, encoding="utf-8")
        ro_target.chmod(0o444)
        ro_link = ro_home / ".claude" / "settings.json"
        ro_link.parent.mkdir(parents=True, exist_ok=True)
        ro_link.symlink_to(ro_target)
        try:
            r_ro = subprocess.run(
                base_args, env=ro_env, capture_output=True, text=True, check=False
            )
            assert r_ro.returncode != 0
            assert "target_not_writable" in r_ro.stderr
            assert ro_link.is_symlink()
            assert ro_target.read_text(encoding="utf-8") == stale_claude_text
            assert not list(ro_dir.glob("*.bak.*"))
        finally:
            ro_target.chmod(0o600)


def test_doctor_validates_codex_four_defaults_and_claude_fast_mode_false(tmp_path: Path) -> None:
    """Doctor enforces managed Codex/Claude presence, 4 Codex defaults, and Claude fastMode."""
    doctor_script = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
    fake_home, mock_bin = _make_clean_doctor_fixture(tmp_path, curl_code="200")
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"}

    codex_cfg = fake_home / ".codex" / "config.toml"
    claude_cfg = fake_home / ".claude" / "settings.json"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    claude_cfg.parent.mkdir(parents=True, exist_ok=True)

    conforming_codex = (
        "# owner comment\n"
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        'custom_user_key = "kept"\n'
        "[features]\n"
        "fast_mode = false\n"
        "[profiles.custom]\n"
        'service_tier = "priority"\n'
    )
    conforming_claude = json.dumps(
        {"fastMode": False, "model": "claude-fable-5-2", "customUserKey": "kept"}
    )
    codex_cfg.write_text(conforming_codex, encoding="utf-8")
    codex_cfg.chmod(0o640)
    claude_cfg.write_text(conforming_claude + "\n", encoding="utf-8")
    claude_cfg.chmod(0o600)

    def _run_readonly_doctor(*extra_args: str) -> tuple[int, dict[str, object]]:
        before = {
            p.relative_to(fake_home).as_posix(): (
                p.lstat().st_mode,
                p.lstat().st_uid,
                p.lstat().st_gid,
                p.read_bytes() if (p.is_file() and not p.is_symlink()) else None,
            )
            for p in sorted(fake_home.rglob("*"))
        }
        proc = subprocess.run(
            [BASH_BIN, str(doctor_script), "--json", *extra_args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        after = {
            p.relative_to(fake_home).as_posix(): (
                p.lstat().st_mode,
                p.lstat().st_uid,
                p.lstat().st_gid,
                p.read_bytes() if (p.is_file() and not p.is_symlink()) else None,
            )
            for p in sorted(fake_home.rglob("*"))
        }
        assert before == after, "doctor must remain strictly read-only"
        return proc.returncode, json.loads(proc.stdout)

    # 1. Conforming case passes cleanly under both ordinary --without-launchd and live modes.
    for extra in (("--without-launchd",), ()):
        rc_pass, pass_data = _run_readonly_doctor(*extra)
        assert rc_pass == 0, f"extra={extra} data={pass_data}"
        assert pass_data["verdict"] == "PASS"
        assert pass_data["fail_count"] == 0

    # 2. Missing managed Codex config alone -> actionable file-specific FAIL, Claude stays clean.
    codex_cfg.unlink()
    rc_miss_codex, miss_codex = _run_readonly_doctor("--without-launchd")
    assert rc_miss_codex != 0
    assert miss_codex["verdict"] == "FAIL"
    assert miss_codex["fail_count"] == 1
    miss_codex_failures = miss_codex["failures"]
    assert isinstance(miss_codex_failures, list)
    assert any(
        "Missing managed Codex config" in f
        and str(codex_cfg) in f
        and "ADR-0004" in f
        and "scripts/install-mac-foundation.sh" in f
        for f in miss_codex_failures
    ), miss_codex_failures
    assert not any("Claude config" in f for f in miss_codex_failures), miss_codex_failures

    # 3. Missing managed Claude config alone -> actionable file-specific FAIL, Codex stays clean.
    codex_cfg.write_text(conforming_codex, encoding="utf-8")
    codex_cfg.chmod(0o640)
    claude_cfg.unlink()
    rc_miss_claude, miss_claude = _run_readonly_doctor("--without-launchd")
    assert rc_miss_claude != 0
    assert miss_claude["verdict"] == "FAIL"
    assert miss_claude["fail_count"] == 1
    miss_claude_failures = miss_claude["failures"]
    assert isinstance(miss_claude_failures, list)
    assert any(
        "Missing managed Claude config" in f
        and str(claude_cfg) in f
        and "ADR-0004" in f
        and "scripts/install-mac-foundation.sh" in f
        for f in miss_claude_failures
    ), miss_claude_failures
    assert not any("Codex config" in f for f in miss_claude_failures), miss_claude_failures

    # 4. Both managed configs missing -> FAIL with BOTH distinct file-specific actionable reasons.
    codex_cfg.unlink()
    rc_miss_both, miss_both = _run_readonly_doctor("--without-launchd")
    assert rc_miss_both != 0
    assert miss_both["verdict"] == "FAIL"
    assert miss_both["fail_count"] == 2
    miss_both_failures = miss_both["failures"]
    assert isinstance(miss_both_failures, list)
    assert any(
        "Missing managed Codex config" in f and str(codex_cfg) in f for f in miss_both_failures
    ), miss_both_failures
    assert any(
        "Missing managed Claude config" in f and str(claude_cfg) in f for f in miss_both_failures
    ), miss_both_failures

    # 5. Non-regular paths (dangling symlink / directory) fail closed explicitly for each file.
    codex_cfg.symlink_to(fake_home / ".codex" / "dangling-target.toml")
    claude_cfg.mkdir()
    try:
        rc_nonreg, nonreg = _run_readonly_doctor("--without-launchd")
        assert rc_nonreg != 0
        assert nonreg["verdict"] == "FAIL"
        nonreg_failures = nonreg["failures"]
        assert isinstance(nonreg_failures, list)
        assert any(
            "Managed Codex config" in f and "not a readable regular file" in f
            for f in nonreg_failures
        ), nonreg_failures
        assert any(
            "Managed Claude config" in f and "not a readable regular file" in f
            for f in nonreg_failures
        ), nonreg_failures
    finally:
        codex_cfg.unlink()
        claude_cfg.rmdir()

    # Restore conforming files for wrong-value controls.
    codex_cfg.write_text(conforming_codex, encoding="utf-8")
    codex_cfg.chmod(0o640)
    claude_cfg.write_text(conforming_claude + "\n", encoding="utf-8")
    claude_cfg.chmod(0o600)

    for label, drifted_toml, expected_token in (
        (
            "stale_model",
            conforming_codex.replace('model = "gpt-6.3-astra"', 'model = "gpt-6.2-astra"'),
            "model=",
        ),
        (
            "rejected_fast_model",
            conforming_codex.replace('model = "gpt-6.3-astra"', 'model = "gpt-6.3-astra-fast"'),
            "model=gpt-6.3-astra-fast!=gpt-6.3-astra",
        ),
        (
            "historical_model",
            conforming_codex.replace('model = "gpt-6.3-astra"', 'model = "gpt-6.1-sol"'),
            "model=",
        ),
        (
            "missing_model",
            conforming_codex.replace('model = "gpt-6.3-astra"\n', ""),
            "model=",
        ),
        (
            "stale_effort",
            conforming_codex.replace(
                'model_reasoning_effort = "high"', 'model_reasoning_effort = "xhigh"'
            ),
            "model_reasoning_effort=",
        ),
        (
            "priority_tier",
            conforming_codex.replace('service_tier = "default"', 'service_tier = "priority"', 1),
            "service_tier=priority!=default",
        ),
        (
            "fast_tier",
            conforming_codex.replace('service_tier = "default"', 'service_tier = "fast"', 1),
            "service_tier=fast!=default",
        ),
        (
            "missing_tier",
            conforming_codex.replace('service_tier = "default"\n', "", 1),
            "service_tier=",
        ),
        (
            "fast_mode_true",
            conforming_codex.replace("fast_mode = false", "fast_mode = true"),
            "features.fast_mode=true!=false",
        ),
        (
            "missing_fast_mode",
            conforming_codex.replace("fast_mode = false\n", ""),
            "features.fast_mode=",
        ),
        (
            "quoted_fast_mode",
            conforming_codex.replace("fast_mode = false", 'fast_mode = "false"'),
            "features.fast_mode=",
        ),
        (
            "ultrafast_mode_true",
            conforming_codex.replace(
                "fast_mode = false", "fast_mode = false\nultrafast_mode = true"
            ),
            "features.ultrafast_mode=",
        ),
    ):
        codex_cfg.write_text(drifted_toml, encoding="utf-8")
        codex_cfg.chmod(0o640)
        rc_bad, bad_data = _run_readonly_doctor("--without-launchd")
        assert rc_bad != 0, f"Expected doctor FAIL for Codex {label}"
        assert bad_data["verdict"] == "FAIL"
        bad_failures = bad_data["failures"]
        assert isinstance(bad_failures, list)
        assert any("Codex config" in f and expected_token in f for f in bad_failures), (
            f"{label}: missing {expected_token} in {bad_failures}"
        )

    # Restore conforming Codex and test every Claude fastMode drift/invalid case.
    codex_cfg.write_text(conforming_codex, encoding="utf-8")
    codex_cfg.chmod(0o640)
    for label, bad_claude_raw, expected_substr in (
        (
            "fastMode_true",
            '{"fastMode": true, "model": "claude-fable-5-2"}\n',
            "fastMode=true!=false",
        ),
        ("fastMode_missing", '{"model": "claude-fable-5-2"}\n', "fastMode=<unset>"),
        ("fastMode_string", '{"fastMode": "false"}\n', "fastMode"),
        ("fastMode_zero", '{"fastMode": 0}\n', "fastMode"),
        ("malformed_json", "{\n", "Claude config"),
    ):
        claude_cfg.write_text(bad_claude_raw, encoding="utf-8")
        claude_cfg.chmod(0o600)
        rc_bad_c, bad_c_data = _run_readonly_doctor("--without-launchd")
        assert rc_bad_c != 0, f"Expected doctor FAIL for Claude {label}"
        assert bad_c_data["verdict"] == "FAIL"
        bad_c_failures = bad_c_data["failures"]
        assert isinstance(bad_c_failures, list)
        assert any("Claude config" in f and expected_substr in f for f in bad_c_failures), (
            f"{label}: missing {expected_substr} in {bad_c_failures}"
        )


# ---------------------------------------------------------------------------------------------
# ADR-0001 Layer C: project-scoped official MCP servers (GitHub, Chrome DevTools, Playwright).
#
# The contract has three parts, all evaluated per supported client descriptor:
#   1. identity: which registrations are the official servers (documented names, bins,
#      packages, image repository and publisher endpoint; never substrings);
#   2. isolation: browser isolation, effective listener addresses and the seven protected
#      ports, evaluated on the server's own arguments and declared environment after the
#      launcher (npx, npm exec, docker run) has been parsed at its documented boundary;
#   3. release binding: one release or deployment per governed registration, checked in the
#      client's effective launch directory.
# Inputs the rule cannot interpret deterministically are refused, not ignored. Source
# conformance only: installed discovery, inherited host environment, service ownership and
# entitlement stay with the installed-host acceptance owner (Home 79).
# ---------------------------------------------------------------------------------------------
PROJECT_MCP_CLIENTS = {".mcp.json": "claude-code", ".agents/mcp_config.json": "agy"}
PROJECT_MCP_FILES = tuple(PROJECT_MCP_CLIENTS)
PROJECT_MCP_EVIDENCE_REL = ".agents/mcp_release_evidence.json"
PROJECT_MCP_EVIDENCE_SCHEMA = "mac.project-mcp-evidence.v1"
PROTECTED_PORTS = frozenset({4001, 4002, 7496, 7497, 8796, 8798, 9223})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
HTTP_SCHEMES = ("http", "https")
WS_SCHEMES = ("ws", "wss")
# Claude Code 2.1.337 project transports that take a url (descriptor schemas sse, http with its
# "streamable-http" alias, and ws) and the URL schemes each connects with.
CLAUDE_URL_SCHEMES = {"sse": HTTP_SCHEMES, "http": HTTP_SCHEMES, "ws": WS_SCHEMES}
OFFICIAL_SERVER_NAMES = {
    "github": "github",
    "github-mcp-server": "github",
    "chrome-devtools": "chrome-devtools",
    "chrome-devtools-mcp": "chrome-devtools",
    "playwright": "playwright",
    "playwright-mcp": "playwright",
}
# kind -> (npm package, official server bin declared by that package)
OFFICIAL_NPM_PACKAGES = {
    "chrome-devtools": ("chrome-devtools-mcp", "chrome-devtools-mcp"),
    "playwright": ("@playwright/mcp", "playwright-mcp"),
}
# Other bins the same official packages declare; they are not the MCP server entry point.
OFFICIAL_PACKAGE_OTHER_BINS = {"chrome-devtools": "chrome-devtools"}
# Official npm releases (canonical registry metadata, 2026-12-05): the registry tarball, its
# dist.integrity and the gitHead the release was published from.
NPM_OFFICIAL_REGISTRY = "https://registry.npmjs.org/"
OFFICIAL_NPM_RELEASES = {
    ("chrome-devtools-mcp", "1.15.0"): {
        "tarball": "https://registry.npmjs.org/chrome-devtools-mcp/-/chrome-devtools-mcp-1.15.0.tgz",
        "integrity": "sha512-aTzn91oqq4e/uHE8NJvXF21yGS4svisILdBisKJ1jx1BZEuxRbuZTokCAYe2"
        "cD7KimB3MY/PTJH4gkIPMu67Pw==",
        "git_head": "73a2583e5c78860e73e3ec23f30a75463643a307",
    },
    ("@playwright/mcp", "0.0.86"): {
        "tarball": "https://registry.npmjs.org/@playwright/mcp/-/mcp-0.0.86.tgz",
        "integrity": "sha512-4SL9OSINmik3+EObCYJIxH8BkhcqqGU6CM8XIgztW015iBVR9WR6Q0xF180"
        "Ery+xuEVyyK5r6nC2bOg3zjgCoA==",
        "git_head": "2337aff0213d28db41d3e3daf48cee19b3d0bd82",
    },
}
# npm 11.19.1 (@npmcli/config): besides the (scoped) registry, these keys change where a
# fetched release comes from or which installed tree npm exec consults.
NPM_FETCH_ORIGIN_KEYS = frozenset(
    {
        "ca",
        "cache",
        "cafile",
        "cert",
        "global",
        "globalconfig",
        "https-proxy",
        "key",
        "local-address",
        "location",
        "noproxy",
        "prefix",
        "proxy",
        "replace-registry-host",
        "strict-ssl",
        "userconfig",
    }
)
GITHUB_EXECUTABLE = "github-mcp-server"
GITHUB_IMAGE_REPOSITORY = "ghcr.io/github/github-mcp-server"
# Official image (Dockerfile at c6b62954): ENTRYPOINT github-mcp-server, CMD stdio, EXPOSE 8082.
GITHUB_IMAGE_DEFAULT_ARGS = ("stdio",)
GITHUB_HTTP_DEFAULT_PORT = "8082"
# github-mcp-server v2.3.0 (cmd/github-mcp-server/main.go at c6b62954): viper reads each bound
# key from GITHUB_<KEY> ("-" -> "_", AutomaticEnv, empty values unset) unless the flag is given,
# and pflag normalizes "_" to "-" in flag names.
GITHUB_LISTENER_ENV = {"--listen-host": "GITHUB_LISTEN_HOST", "--port": "GITHUB_PORT"}
# Publisher-managed endpoints: no client-selected release; the owner is named.
PUBLISHER_MANAGED_MCP_URLS = {"https://api.githubcopilot.com/mcp/": ("github", "GitHub")}
# Verified GitHub release metadata per target (2026-12-05): tag commit, the official archive and
# checksum-file digests, and the digest of the executable extracted from that archive.
GITHUB_VERIFIED_RELEASES: dict[tuple[str, str], dict[str, str]] = {
    ("v2.3.0", "darwin-arm64"): {
        "commit": "c6b62954c062b3ad779f4e208716e09cb4a723e0",
        "archive": "github-mcp-server_Darwin_arm64.tar.gz",
        "archive_sha256": "dbe8322b27ab50af8e378e0ceebabb98512ac481e498bd5d239d95a8c2a8a93e",
        "checksums_sha256": "4fe27608425f45d788cfad9f80b922c713f29c6fa7544aa17df71b2188dee349",
        "executable_sha256": "4d7072dd50e048ce78d919d0d45f66237157d66a3ec67ec8cf2ab137b6f20fc8",
    },
}
# OCI index digest that ghcr.io serves for the release tag (registry HEAD, 2026-12-05).
GITHUB_VERIFIED_IMAGES = {
    "v2.3.0": "sha256:f8ee4dedc7d5c8cb32854ab91cc92a31c55a8a5510708cf8742e9f9427588ca6"
}
# Chrome DevTools MCP attach and persistent-profile settings.
CHROME_FORBIDDEN_ARGS = (
    "--autoConnect",
    "--auto-connect",
    "--browserUrl",
    "--browser-url",
    "--wsEndpoint",
    "--ws-endpoint",
    "--user-data-dir",
    "--userDataDir",
)
# Playwright MCP 0.0.86 options (README at 2337aff0, "Configuration" table). Value-taking,
# variadic and boolean options are parsed as the CLI does; anything else is refused.
PW_VALUE_OPTIONS = frozenset(
    {
        "--allowed-origins",
        "--blocked-origins",
        "--browser",
        "--caps",
        "--cdp-endpoint",
        "--cdp-timeout",
        "--codegen",
        "--config",
        "--console-level",
        "--device",
        "--endpoint",
        "--executable-path",
        "--file-paths",
        "--host",
        "--idle-timeout",
        "--image-responses",
        "--output-dir",
        "--output-max-size",
        "--port",
        "--profile-dir-name",
        "--proxy-bypass",
        "--proxy-server",
        "--redact-url-params",
        "--secrets",
        "--session-color",
        "--session-name",
        "--snapshot-mode",
        "--storage-state",
        "--test-id-attribute",
        "--timeout-action",
        "--timeout-navigation",
        "--timeout-settle",
        "--user-agent",
        "--user-data-dir",
        "--viewport-size",
    }
)
PW_VARIADIC_OPTIONS = frozenset(
    {"--allowed-hosts", "--cdp-header", "--grant-permissions", "--init-page", "--init-script"}
)
PW_FLAG_OPTIONS = frozenset(
    {
        "--allow-unrestricted-file-access",
        "--background",
        "--block-service-workers",
        "--extension",
        "--headless",
        "--ignore-https-errors",
        "--ignore-roots",
        "--isolated",
        "--mobile",
        "--no-sandbox",
        "--no-tab-group",
        "--no-webmcp",
        "--sandbox",
        "--save-session",
        "--shared-browser-context",
        "--snapshot-boxes",
    }
)
# Attach, persistent-profile and file-based configuration inputs: refused in argv and env.
PW_FORBIDDEN_OPTIONS = frozenset(
    {
        "--cdp-endpoint",
        "--cdp-header",
        "--config",
        "--endpoint",
        "--extension",
        "--profile-dir-name",
        "--user-data-dir",
    }
)
PW_ENV_PREFIX = "PLAYWRIGHT_MCP_"
# README "env" column: each documented variable and the option it sets.
PW_ENV_OPTIONS = {
    "PLAYWRIGHT_MCP_ALLOWED_HOSTS": "--allowed-hosts",
    "PLAYWRIGHT_MCP_ALLOWED_ORIGINS": "--allowed-origins",
    "PLAYWRIGHT_MCP_ALLOW_UNRESTRICTED_FILE_ACCESS": "--allow-unrestricted-file-access",
    "PLAYWRIGHT_MCP_BLOCKED_ORIGINS": "--blocked-origins",
    "PLAYWRIGHT_MCP_BLOCK_SERVICE_WORKERS": "--block-service-workers",
    "PLAYWRIGHT_MCP_BROWSER": "--browser",
    "PLAYWRIGHT_MCP_CAPS": "--caps",
    "PLAYWRIGHT_MCP_CDP_ENDPOINT": "--cdp-endpoint",
    "PLAYWRIGHT_MCP_CDP_HEADERS": "--cdp-header",
    "PLAYWRIGHT_MCP_CDP_TIMEOUT": "--cdp-timeout",
    "PLAYWRIGHT_MCP_CODEGEN": "--codegen",
    "PLAYWRIGHT_MCP_CONFIG": "--config",
    "PLAYWRIGHT_MCP_CONSOLE_LEVEL": "--console-level",
    "PLAYWRIGHT_MCP_DEVICE": "--device",
    "PLAYWRIGHT_MCP_MOBILE": "--mobile",
    "PLAYWRIGHT_MCP_EXECUTABLE_PATH": "--executable-path",
    "PLAYWRIGHT_MCP_EXTENSION": "--extension",
    "PLAYWRIGHT_MCP_FILE_PATHS": "--file-paths",
    "PLAYWRIGHT_MCP_GRANT_PERMISSIONS": "--grant-permissions",
    "PLAYWRIGHT_MCP_HEADLESS": "--headless",
    "PLAYWRIGHT_MCP_HOST": "--host",
    "PLAYWRIGHT_MCP_IDLE_TIMEOUT": "--idle-timeout",
    "PLAYWRIGHT_MCP_IGNORE_HTTPS_ERRORS": "--ignore-https-errors",
    "PLAYWRIGHT_MCP_IGNORE_ROOTS": "--ignore-roots",
    "PLAYWRIGHT_MCP_INIT_PAGE": "--init-page",
    "PLAYWRIGHT_MCP_INIT_SCRIPT": "--init-script",
    "PLAYWRIGHT_MCP_ISOLATED": "--isolated",
    "PLAYWRIGHT_MCP_IMAGE_RESPONSES": "--image-responses",
    "PLAYWRIGHT_MCP_BACKGROUND": "--background",
    "PLAYWRIGHT_MCP_NO_TAB_GROUP": "--no-tab-group",
    "PLAYWRIGHT_MCP_SESSION_NAME": "--session-name",
    "PLAYWRIGHT_MCP_SESSION_COLOR": "--session-color",
    "PLAYWRIGHT_MCP_OUTPUT_DIR": "--output-dir",
    "PLAYWRIGHT_MCP_OUTPUT_MAX_SIZE": "--output-max-size",
    "PLAYWRIGHT_MCP_PORT": "--port",
    "PLAYWRIGHT_MCP_PROFILE_DIR_NAME": "--profile-dir-name",
    "PLAYWRIGHT_MCP_PROXY_BYPASS": "--proxy-bypass",
    "PLAYWRIGHT_MCP_PROXY_SERVER": "--proxy-server",
    "PLAYWRIGHT_MCP_REDACT_URL_PARAMS": "--redact-url-params",
    "PLAYWRIGHT_MCP_SANDBOX": "--sandbox",
    "PLAYWRIGHT_MCP_SECRETS_FILE": "--secrets",
    "PLAYWRIGHT_MCP_STORAGE_STATE": "--storage-state",
    "PLAYWRIGHT_MCP_TEST_ID_ATTRIBUTE": "--test-id-attribute",
    "PLAYWRIGHT_MCP_TIMEOUT_ACTION": "--timeout-action",
    "PLAYWRIGHT_MCP_TIMEOUT_NAVIGATION": "--timeout-navigation",
    "PLAYWRIGHT_MCP_TIMEOUT_SETTLE": "--timeout-settle",
    "PLAYWRIGHT_MCP_USER_AGENT": "--user-agent",
    "PLAYWRIGHT_MCP_USER_DATA_DIR": "--user-data-dir",
    "PLAYWRIGHT_MCP_VIEWPORT_SIZE": "--viewport-size",
}
# Playwright MCP 0.0.86 envToBoolean (playwright-core lib/coreBundle.js, tools/mcp/config.ts):
# exactly "true" and "1" are true, "false" and "0" are false; any other value leaves the
# setting unset, so it is not isolation. The CLI value overrides env (mergeConfig).
PW_ENV_BOOLEANS = {"true": "true", "1": "true", "false": "false", "0": "false"}
# npx and npm exec launcher options the rule models (npm 11.19.1).
NPX_OPTIONS = {
    "--yes": "yes",
    "-y": "yes",
    "--no": "no",
    "--no-install": "no",
    "--offline": "offline",
    "--prefer-offline": "prefer-offline",
}
NPM_EXEC_OPTIONS = {
    "--yes": "yes",
    "-y": "yes",
    "--no": "no",
    "--offline": "offline",
    "--prefer-offline": "prefer-offline",
}
# docker/podman run options the rule models before the image operand.
CONTAINER_FLAGS = frozenset({"-i", "--interactive", "--rm", "--init"})
CONTAINER_VALUE_OPTIONS = frozenset({"-e", "--env", "-p", "--publish", "--name", "--pull"})
EXACT_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SRI_SHA512_RE = re.compile(r"^sha512-[A-Za-z0-9+/]{86}==$")


def _sha256_path(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _split_npm_spec(spec: str) -> tuple[str, str | None]:
    at = spec.rfind("@")
    if at > 0:
        return spec[:at], spec[at + 1 :]
    return spec, None


def _normalize_descriptor(client: str, desc: object) -> tuple[dict, str | None]:
    """Read one descriptor the way its client does; refuse fields the rule does not model."""
    if not isinstance(desc, dict):
        return {}, "descriptor is not an object"
    norm: dict = {
        "command": str(desc.get("command", "") or ""),
        "args": [str(a) for a in (desc.get("args") or [])],
        "env": {str(k): str(v) for k, v in (desc.get("env") or {}).items()},
        "url": None,
        "cwd": None,
        "transport": None,
    }
    if client == "claude-code":
        for field in ("serverUrl", "httpUrl"):
            if field in desc:
                return norm, f"{field} is not a Claude Code project field"
        if "cwd" in desc:
            return norm, "cwd in .mcp.json is not modelled; refused"
        norm["url"] = desc.get("url")
        # Claude Code 2.1.337: type selects the transport (stdio, sse, http or its
        # "streamable-http" alias, ws); an entry without type is a stdio entry, which needs a
        # command. sse/http take http(s) URLs and ws takes ws(s) URLs (CLAUDE_URL_SCHEMES).
        kind = desc.get("type")
        norm["transport"] = "http" if kind == "streamable-http" else kind
        if norm["transport"] is None and norm["url"] is not None and not norm["command"]:
            norm["transport"] = "missing"
        if norm["transport"] in CLAUDE_URL_SCHEMES and norm["url"] is None:
            return norm, f"type {kind} needs a url"
    else:
        # AGY 1.5.25 .agents/mcp_config.json: stdio, or Streamable HTTP at an http(s) `url`
        # (legacy key `serverUrl` accepted); no SSE and no WebSocket transport.
        if "httpUrl" in desc:
            return norm, "httpUrl is not an AGY project field"
        server_url, url = desc.get("serverUrl"), desc.get("url")
        if server_url is not None and url is not None and server_url != url:
            return norm, "serverUrl and url disagree"
        norm["url"] = server_url if server_url is not None else url
        norm["cwd"] = desc.get("cwd")
        norm["transport"] = "http" if norm["url"] is not None else "stdio"
    if norm["url"] is not None:
        norm["url"] = str(norm["url"])
    return norm, None


def _image_reference(arg: str) -> tuple[str, str | None, str | None]:
    """(repository, tag, digest) of an OCI reference."""
    ref, _, digest = arg.partition("@")
    last = ref.rsplit("/", 1)[-1]
    tag = None
    if ":" in last:
        ref, tag = ref.rsplit(":", 1)
    return ref, tag, digest or None


def _npm_launch(command: str, args: list[str]) -> tuple[dict | None, str | None]:
    """Parse `npx [options] <spec> [server args]` and `npm exec [options] -- <spec> [args]`.

    npx stops reading its own options at the first positional (npm 11 `npx-cli.js`), so later
    tokens belong to the server. `npm exec` parses options anywhere before `--`, so the rule
    requires `--` before the package.
    """
    base = Path(command).name
    if base == "npx":
        options: set[str] = set()
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "--":
                i += 1
                break
            if not arg.startswith("-"):
                break
            if arg not in NPX_OPTIONS:
                return None, f"unsupported npx option {arg.split('=', 1)[0]}"
            options.add(NPX_OPTIONS[arg])
            i += 1
        if i >= len(args):
            return None, "npx names no package"
        selected, server_args = args[i], args[i + 1 :]
    elif base == "npm":
        if args[:1] != ["exec"]:
            return None, "only npm exec is modelled"
        rest = args[1:]
        if "--" not in rest:
            return None, "npm exec needs -- before the package so npm keeps the server arguments"
        boundary = rest.index("--")
        options = set()
        for arg in rest[:boundary]:
            if arg not in NPM_EXEC_OPTIONS:
                return None, f"unsupported npm exec option {arg.split('=', 1)[0]}"
            options.add(NPM_EXEC_OPTIONS[arg])
        if boundary + 1 >= len(rest):
            return None, "npm exec names no package"
        selected, server_args = rest[boundary + 1], rest[boundary + 2 :]
    else:
        return None, None
    if {"yes", "no"} <= options:
        return None, "launcher asks both to install and not to install"
    if selected.startswith("-"):
        return None, f"launcher selects an option, not a package: {selected}"
    return {"options": options, "spec": selected, "server_args": server_args}, None


def _container_launch(command: str, args: list[str]) -> tuple[dict | None, str | None]:
    """Parse `docker|podman run [modelled options] IMAGE [COMMAND ARGS...]`."""
    base = Path(command).name
    if base not in ("docker", "podman"):
        return None, None
    if args[:1] != ["run"]:
        return None, f"only {base} run is modelled"
    env: dict[str, str | None] = {}
    publish: list[str] = []
    i = 1
    while i < len(args) and args[i].startswith("-"):
        key, sep, value = args[i].partition("=")
        if key in CONTAINER_FLAGS and not sep:
            i += 1
            continue
        if key not in CONTAINER_VALUE_OPTIONS:
            return None, f"unsupported {base} run option {key}"
        if not sep:
            if i + 1 >= len(args):
                return None, f"{key} has no value"
            value = args[i + 1]
            i += 2
        else:
            i += 1
        if key in ("-e", "--env"):
            name, has_value, env_value = value.partition("=")
            env[name] = env_value if has_value else None
        elif key in ("-p", "--publish"):
            publish.append(value)
        elif key == "--pull" and value not in ("never", "missing", "always"):
            return None, f"--pull {value} is not modelled"
    if i >= len(args):
        return None, f"{base} run names no image"
    tail = args[i + 1 :] or list(GITHUB_IMAGE_DEFAULT_ARGS)
    return {"image": args[i], "server_args": tail, "env": env, "publish": publish}, None


def _official_project_mcp_kind(desc: dict) -> str | None:
    """Identity by documented executable, npm package or bin, image repository or endpoint.

    A launcher that names an official package or image anywhere is governed; the launcher
    parsers decide whether that token is the selected program or an ambiguous argument.
    """
    url = desc.get("url") or desc.get("serverUrl")
    if url and str(url) in PUBLISHER_MANAGED_MCP_URLS:
        return PUBLISHER_MANAGED_MCP_URLS[str(url)][0]
    command = str(desc.get("command", "") or "")
    args = [str(a) for a in (desc.get("args") or [])]
    base = Path(command).name
    if base == GITHUB_EXECUTABLE:
        return "github"
    for kind, (package, bin_name) in OFFICIAL_NPM_PACKAGES.items():
        if base in (bin_name, OFFICIAL_PACKAGE_OTHER_BINS.get(kind)):
            return kind
        if base in ("npx", "npm", "pnpm", "bunx", "yarn") and any(
            _split_npm_spec(a.partition("=")[2] or a)[0] == package for a in args
        ):
            return kind
    if base in ("docker", "podman") and any(
        _image_reference(a.partition("=")[2] or a)[0].rsplit("/", 1)[-1] == GITHUB_EXECUTABLE
        for a in args
    ):
        return "github"
    return None


def _url_endpoint(url: str, schemes: tuple[str, ...] = HTTP_SCHEMES) -> tuple[str, str, int] | None:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in schemes or not parts.hostname or parts.username:
        return None
    return parts.scheme, parts.hostname, port or (443 if parts.scheme in ("https", "wss") else 80)


def _url_scheme_violation(client: str, transport: str | None) -> tuple[tuple[str, ...], str]:
    """The URL schemes the client reads for this transport, and the refusal otherwise."""
    if client == "claude-code":
        schemes = CLAUDE_URL_SCHEMES.get(transport or "", HTTP_SCHEMES)
        if schemes == WS_SCHEMES:
            return schemes, "type ws needs a ws:// or wss:// url"
        return schemes, "url is not a plain http(s) endpoint"
    return HTTP_SCHEMES, "AGY reads url as an http(s) Streamable HTTP endpoint"


def _listener_violations(host: str, port: str) -> list[str]:
    problems: list[str] = []
    if host not in LOOPBACK_HOSTS:
        problems.append(f"listener host {host or '<all interfaces>'} is not loopback")
    if not port.isdigit() or not 0 < int(port) < 65536:
        problems.append(f"listener port {port!r} is invalid")
    elif int(port) in PROTECTED_PORTS:
        problems.append(f"listener port {port} is protected")
    return problems


def _playwright_settings(args: list[str], env: dict[str, str]) -> tuple[dict, list[str]]:
    """Effective Playwright MCP settings from server argv plus declared env, or refusals."""
    problems: list[str] = []
    seen: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        key, sep, value = arg.partition("=")
        if not key.startswith("--"):
            problems.append(f"unexpected Playwright operand {arg}")
            i += 1
            continue
        if key in PW_FLAG_OPTIONS:
            if sep:
                problems.append(f"Playwright flag {key} takes no value")
            value = "true"
            i += 1
        elif key in PW_VALUE_OPTIONS:
            if not sep:
                if i + 1 >= len(args) or args[i + 1].startswith("--"):
                    problems.append(f"Playwright option {key} has no value")
                    i += 1
                    continue
                value = args[i + 1]
                i += 2
            else:
                i += 1
        elif key in PW_VARIADIC_OPTIONS:
            values = [value] if sep else []
            i += 1
            while not sep and i < len(args) and not args[i].startswith("-"):
                values.append(args[i])
                i += 1
            value = ",".join(values)
        else:
            problems.append(f"unrecognized Playwright option {key}")
            i += 1
            continue
        if key in seen and seen[key] != value:
            problems.append(f"ambiguous Playwright {key}")
        seen[key] = value
    for name, value in env.items():
        if not name.startswith(PW_ENV_PREFIX):
            continue
        option = PW_ENV_OPTIONS.get(name)
        if option is None:
            problems.append(f"unrecognized Playwright setting {name}")
            continue
        if option in PW_FLAG_OPTIONS:
            if value == "":
                continue  # unset, as the pinned release reads it
            if value not in PW_ENV_BOOLEANS:
                problems.append(
                    f"{name}={value!r} is unset in Playwright MCP 0.0.86, which reads only "
                    "true, 1, false or 0"
                )
                continue
            value = PW_ENV_BOOLEANS[value]
            if value == "false":
                if option in seen:
                    problems.append(f"ambiguous Playwright {option} and {name}")
                continue
        if option in seen and seen[option] != value:
            problems.append(f"ambiguous Playwright {option} and {name}")
        seen[option] = value
    for option in sorted(PW_FORBIDDEN_OPTIONS & set(seen)):
        problems.append(f"forbidden {option}")
    if seen.get("--isolated") != "true":
        problems.append("missing --isolated")
    settings = {"host": seen.get("--host", "localhost"), "port": seen.get("--port")}
    return settings, problems


def _server_invocation(kind: str, desc: dict) -> tuple[list[str], dict[str, str], str | None]:
    """The server's own argv and effective declared env after the launcher, or a refusal.

    `docker|podman run -e NAME` passes NAME from the launcher's own environment: the
    descriptor's env when it declares NAME, otherwise the inherited host environment, which a
    project file cannot show; a listener setting inherited that way is refused."""
    npm, problem = _npm_launch(desc["command"], desc["args"])
    if problem:
        return [], desc["env"], problem
    if npm is not None:
        if (
            kind in OFFICIAL_NPM_PACKAGES
            and _split_npm_spec(npm["spec"])[0] != (OFFICIAL_NPM_PACKAGES[kind][0])
        ):
            return [], desc["env"], "official package is not the launcher's selected package"
        return npm["server_args"], desc["env"], None
    container, problem = _container_launch(desc["command"], desc["args"])
    if problem:
        return [], desc["env"], problem
    if container is not None:
        if _image_reference(container["image"])[0].rsplit("/", 1)[-1] != GITHUB_EXECUTABLE:
            return [], desc["env"], "official image is not the container's selected image"
        env: dict[str, str] = {}
        for name, value in container["env"].items():
            if value is None and name in desc["env"]:
                value = desc["env"][name]
            if value is not None:
                env[name] = value
            elif name in GITHUB_LISTENER_ENV.values():
                return [], env, f"container inherits {name} from the host environment"
        return container["server_args"], env, None
    return desc["args"], desc["env"], None


def _github_listener(
    server_args: list[str], env: dict[str, str]
) -> tuple[tuple[str, str] | None, list[str]]:
    """The effective (listen-host, port) of `github-mcp-server http`, or None for stdio.

    v2.3.0 resolves each setting as viper does: the flag when given (pflag reads "_" as "-"),
    else a non-empty GITHUB_LISTEN_HOST / GITHUB_PORT, else the default (all interfaces, 8082).
    The subcommand must come first; flags before it are not modelled."""
    if not server_args or server_args[0] == "stdio":
        return None, []
    if server_args[0].startswith("-"):
        return None, ["GitHub server option before the subcommand is not modelled"]
    if server_args[0] != "http":
        return None, [
            f"GitHub server subcommand {server_args[0]} is not modelled; use stdio or http"
        ]
    flags: dict[str, str] = {}
    problems: list[str] = []
    for i, arg in enumerate(server_args[1:], start=1):
        if not arg.startswith("--"):
            continue
        key, sep, value = arg.partition("=")
        key = "--" + key[2:].replace("_", "-")
        if key not in GITHUB_LISTENER_ENV:
            continue
        if not sep:
            value = server_args[i + 1] if i + 1 < len(server_args) else ""
        if key in flags and flags[key] != value:
            problems.append(f"ambiguous GitHub {key}")
        flags[key] = value
    effective: dict[str, str] = {}
    for key, name in GITHUB_LISTENER_ENV.items():
        from_env = env.get(name, "")
        if key in flags and from_env and from_env != flags[key]:
            problems.append(f"ambiguous GitHub {key} and {name}")
        effective[key] = flags.get(key) or from_env
    host = effective["--listen-host"]
    return (host, effective["--port"] or GITHUB_HTTP_DEFAULT_PORT), problems


def _container_publish_violations(
    publish: list[str], server_args: list[str], env: dict[str, str]
) -> list[str]:
    """Host exposure of the official container: stdio publishes nothing; http publishes its
    effective server port once, on a loopback host address and an unprotected host port."""
    listener, problems = _github_listener(server_args, env)
    if problems:
        return problems
    if listener is None:
        return ["stdio container publishes a port"] if publish else []
    if len(publish) != 1:
        return ["http container needs exactly one loopback -p HOST_IP:HOST_PORT:PORT"]
    parts = publish[0].removesuffix("/tcp").rsplit(":", 2)
    if len(parts) != 3 or not parts[0]:
        return ["http container publish names no host address"]
    host_ip, host_port, container_port = parts
    if container_port != listener[1]:
        problems.append("published container port is not the server's effective port")
    problems += [f"published {p}" for p in _listener_violations(host_ip.strip("[]"), host_port)]
    return problems


def _project_mcp_isolation_violations(servers: dict, client: str = "claude-code") -> list[str]:
    """Browser isolation, effective listeners and protected ports for every descriptor."""
    violations: list[str] = []
    for name, raw in servers.items():
        desc, problem = _normalize_descriptor(client, raw)
        if problem:
            violations.append(f"{name}:{problem}")
            continue
        if desc["url"]:
            schemes, refusal = _url_scheme_violation(client, desc["transport"])
            endpoint = _url_endpoint(desc["url"], schemes)
            if endpoint is None:
                violations.append(f"{name}:{refusal}")
            elif endpoint[2] in PROTECTED_PORTS:
                violations.append(f"{name}:url port {endpoint[2]} is protected")
        kind = _official_project_mcp_kind(desc)
        if kind is None or desc["url"]:
            continue
        server_args, env, problem = _server_invocation(kind, desc)
        if problem:
            violations.append(f"{name}:{problem}")
            continue
        container, _ = _container_launch(desc["command"], desc["args"])
        violations += [
            f"{name}:{p}"
            for p in _server_isolation_violations(
                kind, server_args, env, in_container=container is not None
            )
        ]
        if container is not None:
            violations += [
                f"{name}:{p}"
                for p in _container_publish_violations(container["publish"], server_args, env)
            ]
    return violations


def _server_isolation_violations(
    kind: str, args: list[str], env: dict[str, str], *, in_container: bool = False
) -> list[str]:
    """The isolation rule for one server process, given its own argv and declared env.

    A container's listener is exposed only through its port publication, which is checked
    separately; a host process's listener is checked here."""
    if kind == "playwright":
        settings, problems = _playwright_settings(args, env)
        if settings["port"] is not None:
            problems += _listener_violations(settings["host"], settings["port"])
        return problems
    problems = []
    if kind == "chrome-devtools":
        if "--isolated" not in args:
            problems.append("missing --isolated")
        for arg in args:
            if arg.split("=", 1)[0] in CHROME_FORBIDDEN_ARGS:
                problems.append(f"forbidden {arg.split('=', 1)[0]}")
        for flag in ("--no-usage-statistics", "--no-performance-crux"):
            if flag not in args:
                problems.append(f"missing {flag}")
        if env.get("CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS") in (None, "", "0", "false"):
            problems.append("missing CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS")
    if kind == "github" and not in_container:
        listener, problems = _github_listener(args, env)
        if listener is not None and not problems:
            problems += _listener_violations(*listener)
    return problems


def _launch_dir(root: Path, desc: dict) -> tuple[Path | None, str | None]:
    """The directory the client launches a stdio server in (AGY honours an absolute cwd)."""
    cwd = desc.get("cwd")
    if cwd is None:
        return root.resolve(), None
    path = Path(str(cwd))
    if not path.is_absolute():
        return None, "relative AGY cwd is not modelled; refused"
    resolved = path.resolve()
    if resolved != root.resolve() and root.resolve() not in resolved.parents:
        return None, "AGY cwd is outside the project"
    return resolved, None


NODE_BIN = shutil.which("node")
NPM_BIN = shutil.which("npm")
NPX_BIN = shutil.which("npx")


@functools.lru_cache(maxsize=1)
def _npm_package_dir() -> Path | None:
    """Locate pinned npm's package root (for @npmcli/map-workspaces and @npmcli/arborist)."""
    if NPM_BIN is None or NODE_BIN is None:
        return None
    resolved = Path(NPM_BIN).resolve()
    for candidate in (
        resolved.parent.parent / "lib" / "node_modules" / "npm",
        resolved.parent.parent / "node_modules" / "npm",
        resolved.parent.parent,
    ):
        if (candidate / "node_modules" / "@npmcli" / "map-workspaces").is_dir():
            return candidate
    res = subprocess.run(
        [NPM_BIN, "root", "-g"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode == 0:
        candidate = Path(res.stdout.strip()) / "npm"
        if (candidate / "node_modules" / "@npmcli" / "map-workspaces").is_dir():
            return candidate
    return None


def _npm_workspace_member_of(ancestor: Path, local_prefix: Path) -> tuple[bool, str | None]:
    """True when ancestor/package.json declares local_prefix as a workspace member using pinned
    npm's own @npmcli/package-json and @npmcli/map-workspaces (npm 11.19.1 @npmcli/config
    loadLocalPrefix)."""
    try:
        pkg = json.loads((ancestor / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(pkg, dict) or not pkg.get("workspaces"):
        return False, None
    npm_dir = _npm_package_dir()
    if npm_dir is None or NODE_BIN is None:
        return False, "cannot resolve ancestor package.json workspaces without pinned npm"
    pkg_json_mod = npm_dir / "node_modules" / "@npmcli" / "package-json"
    map_ws_mod = npm_dir / "node_modules" / "@npmcli" / "map-workspaces"
    if not pkg_json_mod.is_dir() or not map_ws_mod.is_dir():
        return False, "cannot resolve ancestor package.json workspaces without pinned npm"
    script = (
        "const fs=require('node:fs'),path=require('node:path');"
        "const pkgJson=require(process.argv[1]);"
        "const mapWorkspaces=require(process.argv[2]);"
        "const cwd=process.argv[3];"
        "const real=p=>{try{return fs.realpathSync(p)}catch{return path.resolve(p)}};"
        "(async()=>{"
        "try{"
        "const {content:pkg}=await pkgJson.normalize(cwd).catch(()=>({content:{}}));"
        "if(!pkg||!pkg.workspaces){console.log(JSON.stringify({ok:true,workspaces:[]}));return;}"
        "const ws=await mapWorkspaces({cwd,pkg});"
        "console.log(JSON.stringify({ok:true,workspaces:[...ws.values()].map(real)}));"
        "}catch(err){"
        "console.log(JSON.stringify({ok:false,code:err&&err.code||'ERR',"
        "message:String(err&&err.message||err)}));"
        "}})();"
    )
    res = subprocess.run(
        [NODE_BIN, "-e", script, str(pkg_json_mod), str(map_ws_mod), str(ancestor.resolve())],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return (
            False,
            f"pinned @npmcli/map-workspaces failed on ancestor package.json: {res.stderr.strip()}",
        )
    payload = json.loads(res.stdout)
    if not payload.get("ok"):
        return (
            False,
            "workspace root package.json has invalid workspaces declaration: "
            f"{payload.get('message', 'unknown error')}",
        )
    return str(local_prefix.resolve()) in set(payload.get("workspaces") or []), None


def _npm_arborist_exact_matches(
    project: Path, package: str, version: str
) -> tuple[list[dict[str, Any]], str | None]:
    """Query pinned npm's @npmcli/arborist actual inventory for exact package@version matches
    (npm 11.19.1 npm/lib/commands/exec.js + libnpmexec/lib/index.js missingFromTree)."""
    npm_dir = _npm_package_dir()
    if npm_dir is None or NODE_BIN is None:
        return [], "cannot verify npm local package inventory without pinned npm"
    arborist_mod = npm_dir / "node_modules" / "@npmcli" / "arborist"
    if not arborist_mod.is_dir():
        return [], "cannot verify npm local package inventory without pinned @npmcli/arborist"
    script = (
        "const fs=require('node:fs'),path=require('node:path');"
        "const Arborist=require(process.argv[1]);"
        "const rootPath=process.argv[2],pkgName=process.argv[3],reqSpec=process.argv[4];"
        "const real=p=>{try{return fs.realpathSync(p)}catch{return path.resolve(p)}};"
        "(async()=>{"
        "try{"
        "const tree=await new Arborist({path:rootPath}).loadActual();"
        "const matches=[];"
        "for(const node of tree.inventory.query('packageName',pkgName)){"
        "if(node.pkgid===reqSpec){"
        "matches.push({"
        "path:real(node.path),"
        "location:node.location||'',"
        "install_dir:node.parent?real(node.parent.path):null,"
        "name:node.package&&node.package.name||'',"
        "version:node.package&&node.package.version||'',"
        "pkgid:node.pkgid||'',"
        "is_link:Boolean(node.isLink),"
        "});}"
        "}"
        "console.log(JSON.stringify({ok:true,matches}));"
        "}catch(err){"
        "console.log(JSON.stringify({ok:false,message:String(err&&err.message||err)}));"
        "}})();"
    )
    res = subprocess.run(
        [
            NODE_BIN,
            "-e",
            script,
            str(arborist_mod),
            str(project.resolve()),
            package,
            f"{package}@{version}",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return (
            [],
            f"pinned @npmcli/arborist failed to load actual inventory: {res.stderr.strip()}",
        )
    payload = json.loads(res.stdout)
    if not payload.get("ok"):
        return [], f"pinned @npmcli/arborist failed: {payload.get('message', 'unknown error')}"
    return list(payload.get("matches") or []), None


def _npm_first_selected_executable(
    launch_dir: Path, bin_name: str
) -> tuple[dict[str, Any], str | None]:
    """Resolve the first executable npm 11.19.1 selects for `bin_name` in its ordered
    run-script PATH (`@npmcli/run-script/lib/set-path.js`) without executing it."""
    npm_dir = _npm_package_dir()
    if npm_dir is None or NODE_BIN is None:
        return {}, "cannot resolve npm executable search path without pinned npm"
    set_path_mod = npm_dir / "node_modules" / "@npmcli" / "run-script" / "lib" / "set-path.js"
    if not set_path_mod.is_file():
        return {}, "cannot resolve npm executable search path without pinned @npmcli/run-script"
    script = (
        "const fs=require('node:fs'),path=require('node:path');"
        "const setPATH=require(process.argv[1]);"
        "const launchDir=process.argv[2],binName=process.argv[3];"
        "const real=p=>{try{return fs.realpathSync(p)}catch{return path.resolve(p)}};"
        "try{"
        "const env=setPATH(launchDir,[],{PATH:''});"
        "const dirs=(env.PATH||'').split(path.delimiter).filter(Boolean);"
        "let selected={found:false};"
        "for(const dir of dirs){"
        "const entry=path.join(dir,binName);"
        "let lst=null;"
        "try{lst=fs.lstatSync(entry)}catch{lst=null}"
        "if(!lst){continue;}"
        "let st=null;"
        "try{st=fs.statSync(entry)}catch{st=null}"
        "const installDir=real(path.dirname(path.dirname(dir)));"
        "if(st&&st.isFile()&&(st.mode&0o111)){"
        "selected={found:true,executable:true,bin_dir:real(dir),entry,"
        "target:real(entry),install_dir:installDir};"
        "}else{"
        "selected={found:true,executable:false,bin_dir:real(dir),entry,"
        "target:null,install_dir:installDir};"
        "}"
        "break;"
        "}"
        "console.log(JSON.stringify({ok:true,selected}));"
        "}catch(err){"
        "console.log(JSON.stringify({ok:false,message:String(err&&err.message||err)}));"
        "}"
    )
    res = subprocess.run(
        [NODE_BIN, "-e", script, str(set_path_mod), str(launch_dir.resolve()), bin_name],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return (
            {},
            f"pinned @npmcli/run-script set-path failed: {res.stderr.strip()}",
        )
    payload = json.loads(res.stdout)
    if not payload.get("ok"):
        return {}, f"pinned @npmcli/run-script set-path failed: {payload.get('message', 'unknown')}"
    return dict(payload.get("selected") or {}), None


def _npm_validated_bin_target(
    install_dir: Path, package: str, bin_name: str, *, expected_version: str | None = None
) -> tuple[Path | None, str | None]:
    """Validate lock/integrity/containment at install_dir and return the declared bin target."""
    err = _npm_lock_violation(install_dir, package, bin_name, expected_version=expected_version)
    if err is not None:
        return None, err
    pkg_dir = install_dir / "node_modules" / package
    installed = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    bins = installed.get("bin")
    if isinstance(bins, str):
        bins = {package.rsplit("/", 1)[-1]: bins}
    declared = (bins or {}).get(bin_name) if isinstance(bins, dict) else None
    if not declared:
        return None, f"installed package declares no {bin_name} bin"
    return (pkg_dir / declared).resolve(), None


def _npm_pre_inventory_short_circuit(
    launch_dir: Path, project: Path, selector: str, *, force_npm: bool = False
) -> tuple[dict[str, Any], str | None]:
    """Model pinned npm 11.19.1 libnpmexec pre-inventory short-circuits without executing targets:
    1) hasPkgBin(pkgPath, selector) via pacote.manifest + @npmcli/package-json binDir across
       launch_dir through project (covering implicit workspace members and workspace root)
    2) localFileExists(startDir, selector, '/') via libnpmexec/lib/file-exists.js starting from
       launch_dir (matching npm execWorkspaces member-first dispatch) through project up to '/'."""
    npm_dir = _npm_package_dir()
    if npm_dir is None or NODE_BIN is None:
        return {}, "cannot resolve npm pre-inventory short-circuits without pinned npm"
    pacote_mod = npm_dir / "node_modules" / "pacote"
    pkg_json_mod = npm_dir / "node_modules" / "@npmcli" / "package-json"
    file_exists_mod = npm_dir / "node_modules" / "libnpmexec" / "lib" / "file-exists.js"
    if not pacote_mod.is_dir() or not pkg_json_mod.is_dir() or not file_exists_mod.is_file():
        return {}, "cannot resolve npm pre-inventory short-circuits without pinned libnpmexec"
    launch_res = launch_dir.resolve()
    project_res = project.resolve()
    pkg_dirs: list[Path] = []
    cur = launch_res
    while True:
        pkg_dirs.append(cur)
        if cur == project_res or cur.parent == cur:
            break
        cur = cur.parent
    if project_res not in pkg_dirs:
        pkg_dirs.append(project_res)
    search_roots = list(dict.fromkeys((launch_res, project_res)))
    if not force_npm:
        maybe_pkg_bin = False
        for d in pkg_dirs:
            pkg_json = d / "package.json"
            if not pkg_json.is_file():
                continue
            try:
                doc = json.loads(pkg_json.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                maybe_pkg_bin = True
                break
            if isinstance(doc, dict) and ("bin" in doc or "directories" in doc):
                maybe_pkg_bin = True
                break
        maybe_local_bin = any(
            (anc / "node_modules" / ".bin" / selector).is_file()
            for root_dir in search_roots
            for anc in (root_dir, *root_dir.parents)
        )
        if not maybe_pkg_bin and not maybe_local_bin:
            return {"found": False}, None
    script = (
        "const fs=require('node:fs'),path=require('node:path');"
        "const pacote=require(process.argv[1]);"
        "const PackageJson=require(process.argv[2]);"
        "const {localFileExists}=require(process.argv[3]);"
        "const searchRoots=JSON.parse(process.argv[4]),selector=process.argv[5];"
        "const pkgDirs=JSON.parse(process.argv[6]);"
        "const real=p=>{try{return fs.realpathSync(p)}catch{return path.resolve(p)}};"
        "(async()=>{"
        "for(const p of pkgDirs){"
        "if(!fs.existsSync(path.join(p,'package.json'))){continue;}"
        "const mani=await pacote.manifest(p,{allowDirectory:'all'}).catch(()=>null);"
        "const norm=typeof PackageJson.normalize==='function'?"
        "await PackageJson.normalize(p,{steps:['binDir',...(PackageJson.normalizeSteps||[])]})"
        ".then(x=>x.content).catch(()=>null):null;"
        "const bins={...((norm&&norm.bin)||{}),...((mani&&mani.bin)||{})};"
        "if(Object.prototype.hasOwnProperty.call(bins,selector)){"
        "const rel=bins[selector];"
        "console.log(JSON.stringify({ok:true,result:{found:true,kind:'pkg_bin',"
        "pkg_dir:real(p),selector,bin_target:rel,target:real(path.resolve(p,rel))}}));"
        "return;}}"
        "for(const sdir of searchRoots){"
        "const binDir=await localFileExists(sdir,selector,'/');"
        "if(binDir){"
        "const entry=path.resolve(binDir,selector);"
        "console.log(JSON.stringify({ok:true,result:{found:true,kind:'local_bin_selector',"
        "bin_dir:real(binDir),entry,target:real(entry),"
        "install_dir:real(path.dirname(path.dirname(binDir))),selector}}));"
        "return;}}"
        "console.log(JSON.stringify({ok:true,result:{found:false}}));"
        "})().catch(err=>{"
        "console.log(JSON.stringify({ok:false,message:String(err&&err.message||err)}));"
        "});"
    )
    res = subprocess.run(
        [
            NODE_BIN,
            "-e",
            script,
            str(pacote_mod),
            str(pkg_json_mod),
            str(file_exists_mod),
            json.dumps([str(d) for d in search_roots]),
            selector,
            json.dumps([str(d) for d in pkg_dirs]),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return (
            {},
            f"pinned libnpmexec pre-inventory check failed: {res.stderr.strip()}",
        )
    payload = json.loads(res.stdout)
    if not payload.get("ok"):
        return (
            {},
            f"pinned libnpmexec pre-inventory check failed: {payload.get('message', 'unknown')}",
        )
    return dict(payload.get("result") or {}), None


def _npm_project_bin_shadow(
    launch_dir: Path, project: Path, package: str, bin_name: str
) -> str | None:
    """Detect a project/workspace package.json bin entry that libnpmexec hasPkgBin would run."""
    names = {package, bin_name}
    for pkg_root in dict.fromkeys((launch_dir.resolve(), project)):
        pkg_path = pkg_root / "package.json"
        if not pkg_path.is_file():
            continue
        try:
            doc = json.loads(pkg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        bins = doc.get("bin")
        if isinstance(bins, str) and doc.get("name") in names:
            return f"project package.json declares {bin_name}, shadowing the locked release"
        if isinstance(bins, dict) and any(k in bins for k in names):
            return f"project package.json declares {bin_name}, shadowing the locked release"
    return None


def _npm_project(launch_dir: Path, root: Path) -> tuple[Path, str | None]:
    """npm 11.19.1 @npmcli/config loadLocalPrefix: nearest ancestor with package.json or
    node_modules, promoted to the enclosing workspace root when declared in workspaces."""
    _ = root
    launch = launch_dir.resolve()
    local_prefix: Path | None = None
    for candidate in (launch, *launch.parents):
        has_pkg = (candidate / "package.json").is_file()
        if local_prefix is None:
            if has_pkg or (candidate / "node_modules").is_dir():
                local_prefix = candidate
                continue
        elif has_pkg:
            is_member, problem = _npm_workspace_member_of(candidate, local_prefix)
            if problem:
                return local_prefix, problem
            if is_member:
                return candidate, None
    return local_prefix or launch, None


def _npm_lock_violation(
    project: Path, package: str, bin_name: str, *, expected_version: str | None = None
) -> str | None:
    """Lock, npm's hidden lockfile, installed package and its declared bin must agree, and the
    bin must resolve to an executable file inside the installed package directory."""
    lock_path = project / "package-lock.json"
    if not lock_path.is_file():
        return "no package-lock.json binds the launched package in the launch directory"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    key = f"node_modules/{package}"
    entry = (lock.get("packages") or {}).get(key)
    if lock.get("lockfileVersion", 0) < 2 or not isinstance(entry, dict):
        return "package-lock.json has no lockfileVersion>=2 entry for the package"
    if entry.get("link"):
        return "locked package is a link, not an installed package"
    version = str(entry.get("version", ""))
    if not EXACT_SEMVER_RE.match(version):
        return "locked version is not exact"
    if expected_version is not None and version != expected_version:
        return f"locked version {version} differs from requested {expected_version}"
    if not SRI_SHA512_RE.match(str(entry.get("integrity", ""))):
        return "locked entry has no sha512 integrity"
    official = OFFICIAL_NPM_RELEASES.get((package, version))
    if official is None:
        return f"no official release evidence for locked {package}@{version}"
    if entry.get("resolved") != official["tarball"]:
        return "locked entry is not resolved from the official registry tarball"
    if entry["integrity"] != official["integrity"]:
        return "locked integrity is not the official release integrity"
    hidden_path = project / "node_modules" / ".package-lock.json"
    hidden = json.loads(hidden_path.read_text(encoding="utf-8")) if hidden_path.is_file() else {}
    hidden_entry = (hidden.get("packages") or {}).get(key) or {}
    if (hidden_entry.get("version"), hidden_entry.get("integrity")) != (
        version,
        entry["integrity"],
    ):
        return "installed tree was not extracted from the locked integrity"
    pkg_dir = project / "node_modules" / package
    if pkg_dir.is_symlink():
        return "installed package directory is a link"
    pkg_json = pkg_dir / "package.json"
    if not pkg_json.is_file():
        return "locked package is not installed in the project"
    installed = json.loads(pkg_json.read_text(encoding="utf-8"))
    if (installed.get("name"), installed.get("version")) != (package, version):
        return "installed package differs from the lock"
    bins = installed.get("bin")
    if isinstance(bins, str):
        bins = {package.rsplit("/", 1)[-1]: bins}
    declared = (bins or {}).get(bin_name) if isinstance(bins, dict) else None
    if not declared:
        return f"installed package declares no {bin_name} bin"
    locked_bins = entry.get("bin")
    locked_target = locked_bins.get(bin_name) if isinstance(locked_bins, dict) else None
    # npm records bin targets normalized (no leading "./") in its locks.
    if locked_target is not None and os.path.normpath(locked_target) != os.path.normpath(declared):
        return "locked bin declaration differs from the installed package"
    package_root = pkg_dir.resolve()
    target = (pkg_dir / declared).resolve()
    if package_root not in target.parents:
        return f"declared {bin_name} bin resolves outside the installed package"
    link = project / "node_modules" / ".bin" / bin_name
    if not link.exists() or link.resolve() != target:
        return f"{bin_name} does not resolve to the package's declared bin"
    if not target.is_file() or not os.access(target, os.X_OK):
        return f"declared {bin_name} bin is not an executable file"
    return None


def _npm_ini_unsafe(val: str) -> str:
    """Decode one INI key or value using npm 11.19.1's bundled `ini` unsafe() semantics."""
    val = val.strip()
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        if val.startswith("'"):
            val = val[1:-1]
        try:
            parsed = json.loads(val)
        except json.JSONDecodeError:
            return val
        return parsed if isinstance(parsed, str) else json.dumps(parsed)
    esc = False
    unesc: list[str] = []
    for ch in val:
        if esc:
            unesc.append(ch if ch in "\\;#" else "\\" + ch)
            esc = False
        elif ch in ";#":
            break
        elif ch == "\\":
            esc = True
        else:
            unesc.append(ch)
    if esc:
        unesc.append("\\")
    return "".join(unesc).strip()


def _npm_project_config(project: Path, env: dict[str, str]) -> tuple[dict[str, str], str | None]:
    """The npm configuration a project declares: `.npmrc` at npm's effective local prefix (parsed
    with npm 11.19.1 `ini` semantics), overridden by `npm_config_*` in the descriptor env
    (@npmcli/config loadProjectConfig and loadEnv: case-insensitive prefix, "_" read as "-",
    empty values ignored)."""
    conf: dict[str, str] = {}
    rc = project / ".npmrc"
    if rc.is_file():
        for raw in re.split(r"[\r\n]+", rc.read_text(encoding="utf-8")):
            stripped = raw.strip()
            if not stripped or stripped[0] in "#;":
                continue
            if stripped.startswith("["):
                return {}, "project .npmrc sections are not modelled"
            raw_key, sep, raw_value = raw.partition("=")
            if not raw_key:
                continue
            key = _npm_ini_unsafe(raw_key)
            if len(key) > 2 and key.endswith("[]"):
                key = key[:-2]
            if not key or key == "__proto__":
                continue
            value = _npm_ini_unsafe(raw_value).strip() if sep else "true"
            conf[key] = value
    for name, value in env.items():
        if name.lower().startswith("npm_config_") and value != "":
            key = name[len("npm_config_") :]
            if not key.startswith("//"):
                key = re.sub(r"(?!^)_", "-", key).lower()
            conf[key] = value.strip()
    return conf, None


def _npm_fetch_origin_violation(project: Path, package: str, env: dict[str, str]) -> str | None:
    """A fetched release is the official one only when the project selects the official
    registry for it (scoped `@scope:registry` before `registry`) and changes nothing else about
    where or how npm fetches it. Inherited user, global and host settings belong to Home 79."""
    conf, problem = _npm_project_config(project, env)
    if problem:
        return problem
    scope = package.split("/", 1)[0] if package.startswith("@") else None
    key = f"{scope}:registry" if scope and f"{scope}:registry" in conf else "registry"
    value = conf.get(key)
    if value is not None:
        if "${" in value:
            return f"project npm {key} depends on the inherited environment; origin unproven"
        if value.rstrip("/") + "/" != NPM_OFFICIAL_REGISTRY:
            return (
                f"project npm {key}={value} selects another origin for {package}; "
                "official release origin unproven"
            )
    for key in sorted(conf):
        if key in NPM_FETCH_ORIGIN_KEYS or "${" in key:
            return f"project npm config sets {key}, which changes how {package} is fetched"
    return None


def _npm_release_violation(root: Path, launch_dir: Path, kind: str, desc: dict) -> str | None:
    package, bin_name = OFFICIAL_NPM_PACKAGES[kind]
    command = desc["command"]
    base = Path(command).name
    if base == OFFICIAL_PACKAGE_OTHER_BINS.get(kind):
        return f"{base} is not the package's {bin_name} server bin"
    if base == bin_name:
        if command not in (f"node_modules/.bin/{bin_name}", f"./node_modules/.bin/{bin_name}"):
            return f"{bin_name} must be launched as node_modules/.bin/{bin_name}"
        return _npm_lock_violation(launch_dir, package, bin_name)
    launch, problem = _npm_launch(command, desc["args"])
    if problem or launch is None:
        return problem or f"unsupported npm launcher {base or '<none>'}"
    name, version = _split_npm_spec(launch["spec"])
    if name != package:
        return "official package is not the launcher's selected package"
    project, project_problem = _npm_project(launch_dir, root)
    if project_problem:
        return project_problem
    if version is not None:
        if not EXACT_SEMVER_RE.match(version):
            return f"npm selector {version!r} is not an exact version"
        short_circuit, sc_err = _npm_pre_inventory_short_circuit(
            launch_dir, project, launch["spec"]
        )
        if sc_err is not None:
            return sc_err
        if short_circuit.get("found"):
            if short_circuit.get("kind") == "pkg_bin":
                return (
                    f"project package.json bin ({short_circuit['pkg_dir']}/package.json -> "
                    f"{short_circuit['bin_target']}) matches exact selector {launch['spec']!r}, "
                    f"short-circuiting before {package}@{version} ownership verification"
                )
            return (
                f"pre-inventory local bin ({short_circuit['entry']}) matches exact selector "
                f"{launch['spec']!r}, short-circuiting before {package}@{version} "
                "ownership verification"
            )
        install_dirs: list[Path] = []
        cur = launch_dir.resolve()
        while True:
            install_dirs.append(cur)
            if cur == project or cur.parent == cur:
                break
            cur = cur.parent
        if project not in install_dirs:
            install_dirs.append(project)
        project_has_workspaces = False
        root_pkg_path = project / "package.json"
        if root_pkg_path.is_file():
            try:
                root_pkg_doc = json.loads(root_pkg_path.read_text(encoding="utf-8"))
                project_has_workspaces = isinstance(root_pkg_doc, dict) and bool(
                    root_pkg_doc.get("workspaces")
                )
            except (OSError, json.JSONDecodeError):
                project_has_workspaces = False
        needs_inventory = project_has_workspaces or any(
            (d / "node_modules").is_dir() for d in install_dirs
        )
        matched_local = False
        if needs_inventory:
            matches, inv_problem = _npm_arborist_exact_matches(project, package, version)
            if inv_problem:
                return inv_problem
            if matches:
                reachable_dirs = set(install_dirs)
                in_path_matches = [
                    m
                    for m in matches
                    if m.get("install_dir") is not None and Path(m["install_dir"]) in reachable_dirs
                ]
                if not in_path_matches:
                    return (
                        f"local {package}@{version} in workspace is outside the launch "
                        "directory's module path"
                    )
                validated_targets: dict[Path, Path] = {}
                for match in in_path_matches:
                    install_dir = Path(match["install_dir"])
                    if match.get("is_link"):
                        return "installed package directory is a link"
                    expected_pkg_dir = (install_dir / "node_modules" / package).resolve()
                    if Path(match["path"]) != expected_pkg_dir:
                        return "local package candidate is not a locked node_modules install"
                    # npx prefers a satisfying local install and trusts npm's hidden lockfile, so
                    # the matched candidate must agree with its lock for both package and version.
                    target, local_err = _npm_validated_bin_target(
                        install_dir, package, bin_name, expected_version=version
                    )
                    if local_err is not None or target is None:
                        return local_err or f"{bin_name} target could not be validated"
                    validated_targets[install_dir] = target
                # Bind the first executable npm's ordered run-script PATH selects from launch_dir
                # to a validated in-package target for the requested exact release.
                selected, sel_err = _npm_first_selected_executable(launch_dir, bin_name)
                if sel_err is not None:
                    return sel_err
                if not selected.get("found"):
                    return (
                        f"no executable {bin_name} found in npm's ordered search path for "
                        f"{package}@{version}"
                    )
                if not selected.get("executable"):
                    return (
                        f"first {bin_name} entry in npm's ordered search path "
                        f"({selected['entry']}) is ambiguous or not executable"
                    )
                winner_dir = Path(selected["install_dir"])
                winner_target = Path(selected["target"])
                expected_target = validated_targets.get(winner_dir)
                if expected_target is None and winner_dir in reachable_dirs:
                    # A valid dual-install at winner_dir may not appear in root's hidden lockfile;
                    # verify winner_dir's own lock, integrity and exact version directly.
                    target, local_err = _npm_validated_bin_target(
                        winner_dir, package, bin_name, expected_version=version
                    )
                    if local_err is None and target is not None:
                        expected_target = target
                if expected_target is None or winner_target != expected_target:
                    return (
                        f"first executable selected in npm's ordered search ({selected['entry']} "
                        f"-> {winner_target}) does not resolve to the validated "
                        f"{package}@{version} {bin_name} bin"
                    )
                matched_local = True
        lock_path = project / "package-lock.json"
        if lock_path.is_file():
            entry = (json.loads(lock_path.read_text(encoding="utf-8")).get("packages") or {}).get(
                f"node_modules/{package}"
            )
            if isinstance(entry, dict) and entry.get("version") != version:
                return "launcher version differs from the package-lock.json"
        if matched_local:
            return None  # npm exec runs the validated local node whose bin wins ordered search
        # Nothing local satisfies package@version: npm exec fetches the release (or reuses its
        # cache) from the registry the effective npm configuration selects for the package.
        if (package, version) not in OFFICIAL_NPM_RELEASES:
            return f"no official release evidence for {package}@{version}"
        return _npm_fetch_origin_violation(project, package, desc["env"])
    if "no" not in launch["options"]:
        return "version omitted and the launcher may fetch an unlocked release"
    short_circuit_no, sc_no_err = _npm_pre_inventory_short_circuit(
        launch_dir, project, launch["spec"]
    )
    if sc_no_err is not None:
        return sc_no_err
    if short_circuit_no.get("found"):
        if short_circuit_no.get("kind") == "pkg_bin":
            return f"project package.json declares {launch['spec']}, shadowing the locked release"
        if launch["spec"] != bin_name:
            return (
                f"pre-inventory local bin ({short_circuit_no['entry']}) matches selector "
                f"{launch['spec']!r}, short-circuiting before {package} ownership verification"
            )
    shadow = _npm_project_bin_shadow(launch_dir, project, package, bin_name)
    if shadow is not None:
        return shadow
    install_dirs_no: list[Path] = []
    cur_no = launch_dir.resolve()
    while True:
        install_dirs_no.append(cur_no)
        if cur_no == project or cur_no.parent == cur_no:
            break
        cur_no = cur_no.parent
    if project not in install_dirs_no:
        install_dirs_no.append(project)
    selected_no, sel_no_err = _npm_first_selected_executable(launch_dir, bin_name)
    if sel_no_err is not None:
        return sel_no_err
    if selected_no.get("found"):
        if not selected_no.get("executable"):
            winner_no_dir = Path(selected_no["install_dir"])
            if winner_no_dir == project:
                return _npm_lock_violation(project, package, bin_name)
            return (
                f"first {bin_name} entry in npm's ordered search path "
                f"({selected_no['entry']}) is ambiguous or not executable"
            )
        winner_no_dir = Path(selected_no["install_dir"])
        winner_no_target = Path(selected_no["target"])
        if winner_no_dir not in set(install_dirs_no):
            return (
                f"first executable selected in npm's ordered search ({selected_no['entry']} -> "
                f"{winner_no_target}) is outside the project's locked module path"
            )
        target_no, err_no = _npm_validated_bin_target(winner_no_dir, package, bin_name)
        if err_no is not None or target_no is None:
            return err_no or f"{bin_name} target could not be validated"
        if winner_no_target != target_no:
            return (
                f"first executable selected in npm's ordered search ({selected_no['entry']} -> "
                f"{winner_no_target}) does not resolve to the validated {package} {bin_name} bin"
            )
        return None
    return _npm_lock_violation(project, package, bin_name)


def _github_artifact_violation(
    root: Path, launch_dir: Path, command: str, ev: dict, releases: dict
) -> str | None:
    """The command must select one file whose digest is the verified release target's."""
    if "/" not in command:
        return "bare command is selected through PATH, not a bound artifact"
    selected = Path(command) if Path(command).is_absolute() else (launch_dir / command)
    selected = selected.resolve()
    if not selected.is_file() or not os.access(selected, os.X_OK):
        return "selected executable does not exist or is not executable"
    ev_path = Path(str(ev.get("path", "")))
    if (ev_path if ev_path.is_absolute() else root / ev_path).resolve() != selected:
        return "evidence names a different file than the command selects"
    meta = releases.get((str(ev.get("release", "")), str(ev.get("target", ""))))
    if meta is None:
        return "release and target are not in the verified GitHub release metadata"
    if ev.get("sha256") != meta["executable_sha256"]:
        return "evidence digest differs from the verified release target"
    if _sha256_path(selected) != meta["executable_sha256"]:
        return "selected executable is not the verified release target"
    return None


def _github_image_violation(image: str, ev: dict | None, images: dict) -> str | None:
    """The container's selected image: official repository, verified release digest."""
    repository, _tag, digest = _image_reference(image)
    if repository != GITHUB_IMAGE_REPOSITORY:
        return f"image origin {repository} is not {GITHUB_IMAGE_REPOSITORY}"
    if not digest or not SHA256_RE.match(digest.removeprefix("sha256:")):
        return "container image is not pinned by digest"
    if ev is None:
        return "container image has no release evidence"
    verified = images.get(str(ev.get("release", "")))
    if verified is None:
        return "release is not in the verified image metadata"
    if digest != verified or ev.get("image_digest") != verified:
        return "image digest is not the verified release image"
    return None


def _url_deployment_violation(
    root: Path, name: str, url: str, ev: dict | None, releases: dict
) -> str | None:
    """A URL binds no client-selected release; evidence names the deployment behind it."""
    if ev is None:
        return "URL descriptor without deployment evidence"
    if ev.get("url") != url:
        return "deployment evidence is for a different URL"
    deployment = ev.get("deployment")
    if deployment == "publisher-managed":
        publisher = PUBLISHER_MANAGED_MCP_URLS.get(url)
        if publisher is None:
            return "URL is not a recognized publisher-managed deployment"
        if ev.get("owner") != publisher[1]:
            return "publisher-managed evidence names a different owner"
        return None
    if deployment != "local-release":
        return "deployment evidence has no recognized deployment kind"
    endpoint = _url_endpoint(url)
    if endpoint is None or endpoint[0] != "http" or endpoint[1] not in LOOPBACK_HOSTS:
        return "local-release URL is not a loopback http endpoint"
    server = ev.get("server")
    if server not in ("github", "playwright"):
        return "local-release evidence names no official HTTP server"
    if OFFICIAL_SERVER_NAMES.get(name.lower(), server) != server:
        return "registration name and declared server differ"
    if ev.get("owner") != "project":
        return "local-release evidence names no project owner"
    producer = ev.get("producer") or {}
    expected_kind = "executable" if server == "github" else "npm-lock"
    if producer.get("kind") != expected_kind or (
        server == "playwright" and producer.get("package") != "@playwright/mcp"
    ):
        return "producer artifact is not the declared server's release"
    args = [str(a) for a in producer.get("args") or []]
    env = {str(k): str(v) for k, v in (producer.get("env") or {}).items()}
    # The producer is a server process too: the same isolation rule applies to its inputs.
    problems = _server_isolation_violations(str(server), args, env)
    if problems:
        return f"producer {problems[0]}"
    if server == "playwright":
        settings, _ = _playwright_settings(args, env)
        listener = (settings["host"], settings["port"]) if settings["port"] else None
    else:
        listener = _github_listener(args, env)[0]
    if listener is None or listener != (endpoint[1], str(endpoint[2])):
        return "producer launch does not listen on the URL endpoint"
    if server == "github":
        return _github_artifact_violation(
            root, root.resolve(), str(producer.get("path", "")), producer, releases
        )
    return _npm_lock_violation(root.resolve(), *OFFICIAL_NPM_PACKAGES["playwright"])


def _project_mcp_pin_violations(
    servers: dict,
    root: Path,
    client: str = "claude-code",
    *,
    releases: dict = GITHUB_VERIFIED_RELEASES,
    images: dict = GITHUB_VERIFIED_IMAGES,
) -> list[str]:
    """Each governed registration binds one release or deployment in its launch directory."""
    ev_path = root / PROJECT_MCP_EVIDENCE_REL
    evidence: dict = {}
    if ev_path.is_file():
        doc = json.loads(ev_path.read_text(encoding="utf-8"))
        if doc.get("schema") == PROJECT_MCP_EVIDENCE_SCHEMA:
            evidence = doc.get("servers") or {}
    violations: list[str] = []
    for name, raw in servers.items():
        desc, problem = _normalize_descriptor(client, raw)
        if problem:
            continue  # reported once by the isolation pass
        kind = _official_project_mcp_kind(desc)
        ev = evidence.get(name) if isinstance(evidence.get(name), dict) else None
        url = desc["url"]
        if url:
            # Governed: official endpoint, documented official name, or explicit evidence.
            if kind is None and name.lower() not in OFFICIAL_SERVER_NAMES and ev is None:
                continue
            if desc["transport"] == "missing":
                problem = "Claude Code skips a url entry without type; use type http"
            elif desc["transport"] == "sse":
                problem = "SSE transport is outside the measured server evidence; use type http"
            elif desc["transport"] != "http":
                problem = f"type {desc['transport']} is not an HTTP transport"
            else:
                problem = _url_deployment_violation(root, name, url, ev, releases)
        elif kind is not None:
            launch_dir, problem = _launch_dir(root, desc)
            container, container_problem = _container_launch(desc["command"], desc["args"])
            if launch_dir is None:
                pass
            elif kind in OFFICIAL_NPM_PACKAGES:
                problem = _npm_release_violation(root, launch_dir, kind, desc)
            elif container_problem:
                problem = container_problem
            elif container is not None:
                problem = _server_invocation(kind, desc)[2] or _github_image_violation(
                    container["image"], ev, images
                )
            elif ev is None:
                problem = "no release evidence for the executable"
            else:
                problem = _github_artifact_violation(
                    root, launch_dir, desc["command"], ev, releases
                )
        if problem:
            violations.append(f"{name}:{problem}")
    return violations


def _project_mcp_registration_violations(
    root: Path,
    *,
    releases: dict = GITHUB_VERIFIED_RELEASES,
    images: dict = GITHUB_VERIFIED_IMAGES,
) -> list[str]:
    """Isolation and release binding for both supported project MCP files under root."""
    violations: list[str] = []
    for rel, client in PROJECT_MCP_CLIENTS.items():
        path = root / rel
        if path.exists():
            servers = json.loads(path.read_text(encoding="utf-8")).get("mcpServers", {})
            isolation = _project_mcp_isolation_violations(servers, client)
            violations += [f"{rel}:{v}" for v in isolation]
            pins = _project_mcp_pin_violations(
                servers, root, client, releases=releases, images=images
            )
            # One launcher refusal is reported once, by the isolation pass.
            violations += [f"{rel}:{v}" for v in pins if v not in isolation]
    return violations


def _layer_b_mcp_configs() -> list[Path]:
    """Default plugin MCP files plus every installer-selectable variant."""
    return sorted(
        [
            *(REPO_ROOT / "plugins").glob("*/mcp_config*.json*"),
            *(REPO_ROOT / "plugins").glob("*/variants/*.json"),
        ]
    )


def test_adr0001_project_scoped_official_mcp_servers_stay_out_of_layers_a_and_b() -> None:
    # Layer A keeps exactly the two ADR-0003 stdio servers in every governed runtime template.
    layer_a_templates = {
        "core/mcp_config.global.json.template": lambda d: d["mcpServers"],
        "core/runtime-configs/opencode.json.template": lambda d: (
            d["mcp"]["servers"] if isinstance(d["mcp"].get("servers"), dict) else d["mcp"]
        ),
    }
    for rel, pick in layer_a_templates.items():
        servers = pick(json.loads((REPO_ROOT / rel).read_text(encoding="utf-8")))
        assert len(servers) == 2, rel
        assert all(_official_project_mcp_kind(v) is None for v in servers.values()), rel
    codex = tomllib.loads(
        (REPO_ROOT / "core/runtime-configs/codex-config.toml.template").read_text(encoding="utf-8")
    )
    assert sorted(codex["mcp_servers"]) == ["codebase-memory", "xerj"]
    assert all(_official_project_mcp_kind(v) is None for v in codex["mcp_servers"].values())

    # Layer-B bundles, including the three installer-selected variants, carry none of them.
    configs = _layer_b_mcp_configs()
    variants = {p.relative_to(REPO_ROOT).as_posix() for p in configs if p.parent.name == "variants"}
    assert variants == {
        "plugins/creative-av-sota-mcp/variants/mcp_config.with_blender_ableton.json",
        "plugins/touchdesigner-sota-mcp/variants/mcp_config.embody.json",
        "plugins/touchdesigner-sota-mcp/variants/mcp_config.official_tdmcp.json",
    }
    installer = (REPO_ROOT / "scripts" / "install-mac-creative-plugins.sh").read_text(
        encoding="utf-8"
    )
    for variant in variants:
        assert Path(variant).name in installer, variant
    for config in configs:
        servers = json.loads(config.read_text(encoding="utf-8")).get("mcpServers", {})
        assert all(_official_project_mcp_kind(v) is None for v in servers.values()), config

    # Any project registration in this repository passes isolation and release binding.
    assert _project_mcp_registration_violations(REPO_ROOT) == []

    # The governed GitHub metadata matches the verified archive and registry receipts.
    meta = GITHUB_VERIFIED_RELEASES[("v2.3.0", "darwin-arm64")]
    assert meta["archive_sha256"].startswith("dbe8322b") and meta["commit"].startswith("c6b62954")
    assert GITHUB_VERIFIED_IMAGES["v2.3.0"].startswith("sha256:f8ee4ded")

    # ADR-0001 records the measured Layer-C contract and its evidence boundary.
    adr = (REPO_ROOT / "docs" / "adr" / "ADR-0001.md").read_text(encoding="utf-8")
    for needle in (
        "Project-scoped official MCP servers",
        "registers 0 of the 3",
        "--isolated",
        "--no-usage-statistics",
        "--no-performance-crux",
        "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS=1",
        "--listen-host 127.0.0.1",
        "eager-tool cap of 3",
        "Release binding for project registrations",
        "Evidence boundary",
        PROJECT_MCP_EVIDENCE_REL,
        PROJECT_MCP_EVIDENCE_SCHEMA,
    ):
        assert needle in adr, needle


# ---------------------------------------------------------------------------------------------
# Synthetic paired cases. Each pair keeps transport, isolation flags and environment identical
# and varies only the property under test. The npm integrity strings are the measured
# dist.integrity values; executables are synthetic files bound through a fixture release table.
# ---------------------------------------------------------------------------------------------
PIN_CDM_INTEGRITY = (
    "sha512-aTzn91oqq4e/uHE8NJvXF21yGS4svisILdBisKJ1jx1BZEuxRbuZTokCAYe2"
    "cD7KimB3MY/PTJH4gkIPMu67Pw=="
)
PIN_PW_INTEGRITY = (
    "sha512-4SL9OSINmik3+EObCYJIxH8BkhcqqGU6CM8XIgztW015iBVR9WR6Q0xF180"
    "Ery+xuEVyyK5r6nC2bOg3zjgCoA=="
)
PIN_CDM_FLAGS = ["--isolated", "--headless", "--no-usage-statistics", "--no-performance-crux"]
PIN_CDM_ENV = {"CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"}
PIN_PW_FLAGS = ["--isolated", "--headless"]
PIN_GH_STDIO = ["stdio", "--read-only"]
PIN_GH_HTTP = ["http", "--read-only", "--listen-host", "127.0.0.1", "--port", "18492"]
PIN_GH_EXE_BYTES = b"#!/bin/sh\necho 'GitHub MCP Server synthetic fixture v2.3.0'\n"
PIN_GH_IMAGE_DIGEST = GITHUB_VERIFIED_IMAGES["v2.3.0"]
PIN_GH_IMAGE = f"{GITHUB_IMAGE_REPOSITORY}@{PIN_GH_IMAGE_DIGEST}"


def _fixture_releases() -> dict:
    import hashlib

    digest = hashlib.sha256(PIN_GH_EXE_BYTES).hexdigest()
    return {
        **GITHUB_VERIFIED_RELEASES,
        ("v2.3.0", "synthetic-fixture"): {"executable_sha256": digest},
        ("v2.2.0", "synthetic-other"): {"executable_sha256": "1" * 64},
    }


def _pin_npm_install(
    root: Path,
    package: str,
    bin_name: str,
    version: str,
    integrity: str,
    *,
    installed_version: str | None = None,
    hidden_integrity: str | None = None,
    lock: bool = True,
    bins: dict[str, str] | None = None,
    link_target: str | None = None,
    plain_files: tuple[str, ...] = ("index.js",),
) -> None:
    """Synthetic npm install mirroring a package's declared bin map and member files."""
    declared = bins or {bin_name: "cli.js"}
    pkg_dir = root / "node_modules" / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps(
            {
                "name": package,
                "version": installed_version or version,
                "main": "index.js",
                "bin": declared,
            }
        ),
        encoding="utf-8",
    )
    for name, rel in declared.items():
        member = pkg_dir / rel
        member.parent.mkdir(parents=True, exist_ok=True)
        suffix = "" if name == bin_name else f" {name}"
        require = os.path.relpath(pkg_dir, member.parent) + "/package.json"
        member.write_text(
            "#!/usr/bin/env node\n"
            f"const p = require({json.dumps(require)});\n"
            f"console.log(p.name + '@' + p.version + {json.dumps(suffix)});\n",
            encoding="utf-8",
        )
        member.chmod(0o755)
    for rel in plain_files:
        member = pkg_dir / rel
        member.parent.mkdir(parents=True, exist_ok=True)
        member.write_text("module.exports = {};\n", encoding="utf-8")
        member.chmod(0o644)
    bin_dir = root / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, rel in declared.items():
        target_rel = link_target if (name == bin_name and link_target) else rel
        (bin_dir / name).unlink(missing_ok=True)
        (bin_dir / name).symlink_to(os.path.relpath(pkg_dir / target_rel, bin_dir))
    tail = package.split("/")[-1]
    entry = {
        "version": version,
        "resolved": f"https://registry.npmjs.org/{package}/-/{tail}-{version}.tgz",
        "integrity": integrity,
        "bin": {name: os.path.normpath(rel) for name, rel in declared.items()},
    }
    hidden_entry = {**entry, "integrity": hidden_integrity or integrity}
    (root / "node_modules" / ".package-lock.json").write_text(
        json.dumps({"lockfileVersion": 3, "packages": {f"node_modules/{package}": hidden_entry}}),
        encoding="utf-8",
    )
    manifest = {"name": "pin-fixture", "version": "0.0.0", "dependencies": {package: version}}
    (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    if lock:
        (root / "package-lock.json").write_text(
            json.dumps(
                {
                    "name": "pin-fixture",
                    "lockfileVersion": 3,
                    "requires": True,
                    "packages": {"": manifest, f"node_modules/{package}": entry},
                }
            ),
            encoding="utf-8",
        )


def _pin_executable(root: Path, rel: str = "tools/github-mcp-server") -> str:
    exe = root / rel
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(PIN_GH_EXE_BYTES)
    exe.chmod(0o755)
    return _sha256_path(exe)


def _pin_evidence(root: Path, servers: dict) -> None:
    path = root / PROJECT_MCP_EVIDENCE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema": PROJECT_MCP_EVIDENCE_SCHEMA, "servers": servers}), encoding="utf-8"
    )


def _gh_exe_evidence(
    root: Path,
    *,
    release: str = "v2.3.0",
    target: str = "synthetic-fixture",
    path: str = "tools/github-mcp-server",
    digest: str | None = None,
) -> dict:
    real = _pin_executable(root)
    return {"release": release, "target": target, "path": path, "sha256": digest or real}


# Genuine chrome-devtools-mcp 1.15.0 layout (package.json bin map, 181/e6143): two executable
# bins plus non-executable members in the same directory.
CDM_BINS = {
    "chrome-devtools-mcp": "./out/Default/gen/src/bin/chrome-devtools-mcp.js",
    "chrome-devtools": "./out/Default/gen/src/bin/chrome-devtools.js",
}
CDM_PLAIN = ("index.js", "out/Default/gen/src/bin/chrome-devtools-mcp-main.js")


def _setup_cdm_lock(root: Path, **kw: Any) -> None:
    kw.setdefault("bins", CDM_BINS)
    kw.setdefault("plain_files", CDM_PLAIN)
    _pin_npm_install(
        root, "chrome-devtools-mcp", "chrome-devtools-mcp", "1.15.0", PIN_CDM_INTEGRITY, **kw
    )


def _setup_pw_lock(root: Path, **kw: Any) -> None:
    _pin_npm_install(root, "@playwright/mcp", "playwright-mcp", "0.0.86", PIN_PW_INTEGRITY, **kw)


def _cdm(args_head: list[str], command: str = "npx") -> dict:
    return {"command": command, "args": [*args_head, *PIN_CDM_FLAGS], "env": dict(PIN_CDM_ENV)}


def _pw(args_head: list[str], command: str = "npx", tail: list[str] | None = None) -> dict:
    return {"command": command, "args": [*args_head, *PIN_PW_FLAGS, *(tail or [])]}


def _url(client: str, url: str) -> dict:
    """The client's own HTTP schema: Claude Code `url`, AGY canonical `serverUrl`."""
    return {"type": "http", "url": url} if client == "claude-code" else {"serverUrl": url}


def _local_gh_ev(root: Path, url: str, **producer: Any) -> dict:
    exe = _gh_exe_evidence(root)
    return {
        "url": url,
        "deployment": "local-release",
        "server": "github",
        "owner": "project",
        "producer": {"kind": "executable", **exe, "args": list(PIN_GH_HTTP), **producer},
    }


def _local_pw_ev(url: str, port: str = "18491", **over: Any) -> dict:
    return {
        "url": url,
        "deployment": "local-release",
        "server": "playwright",
        "owner": "project",
        "producer": {
            "kind": "npm-lock",
            "package": "@playwright/mcp",
            "args": ["--isolated", "--headless", "--host", "127.0.0.1", "--port", port],
        },
        **over,
    }


def _no_setup(root: Path) -> None:
    return None


LOCAL_GH = "http://127.0.0.1:18492/"
LOCAL_PW = "http://127.0.0.1:18491/mcp"
PUBLISHER_GH = "https://api.githubcopilot.com/mcp/"


@dataclass(frozen=True)
class PinCase:
    case_id: str
    finding: str
    name: str
    descriptor: Callable[[str, Path], dict]
    setup: Callable[[Path], object]
    expected: str | tuple[str, ...] | None
    clients: tuple[str, ...] = ("claude-code", "agy")


def _d(desc: dict) -> Callable[[str, Path], dict]:
    return lambda _client, _root: desc


def _u(url: str) -> Callable[[str, Path], dict]:
    return lambda client, _root: _url(client, url)


PIN_CASES: list[PinCase] = [
    # Release binding retained from 181/e6026 (exact npm, root lock, executable, image, URLs).
    PinCase(
        "cdm-npx-exact",
        "binding",
        "chrome-devtools",
        _d(_cdm(["chrome-devtools-mcp@1.15.0"])),
        _no_setup,
        None,
    ),
    PinCase(
        "cdm-npx-omitted",
        "binding",
        "chrome-devtools",
        _d(_cdm(["chrome-devtools-mcp"])),
        _no_setup,
        "version omitted",
    ),
    PinCase(
        "cdm-npx-latest",
        "binding",
        "chrome-devtools",
        _d(_cdm(["chrome-devtools-mcp@latest"])),
        _no_setup,
        "not an exact version",
    ),
    PinCase(
        "cdm-npx-range",
        "binding",
        "chrome-devtools",
        _d(_cdm(["chrome-devtools-mcp@^1.15.0"])),
        _no_setup,
        "not an exact version",
    ),
    PinCase(
        "cdm-npx-exact-local-drift",
        "binding",
        "chrome-devtools",
        _d(_cdm(["chrome-devtools-mcp@1.15.0"])),
        lambda r: _setup_cdm_lock(r, installed_version="0.0.1"),
        "installed package differs",
    ),
    PinCase(
        "cdm-npx-no-locked",
        "binding",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        _setup_cdm_lock,
        None,
    ),
    PinCase(
        "cdm-npx-no-unlocked",
        "binding",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        lambda r: _setup_cdm_lock(r, lock=False),
        "no package-lock.json",
    ),
    PinCase(
        "cdm-npx-no-lock-elsewhere",
        "binding",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        lambda r: (_setup_cdm_lock(r / "sub"), (r / "node_modules").mkdir()),
        "no package-lock.json",
    ),
    PinCase(
        "cdm-npx-no-integrity-drift",
        "binding",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        lambda r: _setup_cdm_lock(r, hidden_integrity=PIN_PW_INTEGRITY),
        "locked integrity",
    ),
    PinCase(
        "cdm-dot-bin-no-package",
        "binding",
        "project-example",
        _d(_cdm([], "./node_modules/.bin/chrome-devtools-mcp")),
        _no_setup,
        "no package-lock.json",
    ),
    PinCase(
        "pw-npx-exact",
        "binding",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.86"])),
        _no_setup,
        None,
    ),
    PinCase(
        "pw-npx-omitted",
        "binding",
        "playwright",
        _d(_pw(["@playwright/mcp"])),
        _no_setup,
        "version omitted",
    ),
    PinCase(
        "pw-npx-exact-lock-differs",
        "binding",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.85"])),
        _setup_pw_lock,
        "differs from the package-lock.json",
    ),
    PinCase(
        "pw-npm-exec-locked",
        "binding",
        "playwright",
        _d(_pw(["exec", "--no", "--", "@playwright/mcp"], "npm")),
        _setup_pw_lock,
        None,
    ),
    PinCase(
        "pw-npm-exec-unlocked",
        "binding",
        "playwright",
        _d(_pw(["exec", "--no", "--", "@playwright/mcp"], "npm")),
        lambda r: _setup_pw_lock(r, lock=False),
        "no package-lock.json",
    ),
    PinCase(
        "pw-bin-locked",
        "binding",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        _setup_pw_lock,
        None,
    ),
    PinCase(
        "pw-dot-bin-locked",
        "binding",
        "project-example",
        _d(_pw([], "./node_modules/.bin/playwright-mcp")),
        _setup_pw_lock,
        None,
    ),
    PinCase(
        "pw-dot-bin-no-package",
        "binding",
        "project-example",
        _d(_pw([], "./node_modules/.bin/playwright-mcp")),
        _no_setup,
        "no package-lock.json",
    ),
    PinCase(
        "pw-bin-absolute-path",
        "binding",
        "project-example",
        lambda _c, r: _pw([], str(r / "node_modules/.bin/playwright-mcp")),
        _setup_pw_lock,
        "must be launched as node_modules/.bin/playwright-mcp",
    ),
    # P1-3: the bin must be the package's declared executable, not another member file.
    PinCase(
        "pw-bin-declared-target",
        "P1-3",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        _setup_pw_lock,
        None,
    ),
    PinCase(
        "pw-bin-library-target",
        "P1-3",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        lambda r: _setup_pw_lock(r, link_target="index.js"),
        "does not resolve to the package's declared bin",
    ),
    PinCase(
        "cdm-npx-no-library-target",
        "P1-3",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        lambda r: _setup_cdm_lock(r, link_target="index.js"),
        "does not resolve to the package's declared bin",
    ),
    PinCase(
        "cdm-bin-genuine-layout",
        "P1-3",
        "project-example",
        _d(_cdm([], "node_modules/.bin/chrome-devtools-mcp")),
        _setup_cdm_lock,
        None,
    ),
    PinCase(
        "cdm-bin-points-at-other-declared-bin",
        "P1-3",
        "project-example",
        _d(_cdm([], "node_modules/.bin/chrome-devtools-mcp")),
        lambda r: _setup_cdm_lock(r, link_target=CDM_BINS["chrome-devtools"]),
        "does not resolve to the package's declared bin",
    ),
    PinCase(
        "cdm-bin-points-at-plain-member",
        "P1-3",
        "project-example",
        _d(_cdm([], "node_modules/.bin/chrome-devtools-mcp")),
        lambda r: _setup_cdm_lock(r, link_target=CDM_PLAIN[1]),
        "does not resolve to the package's declared bin",
    ),
    PinCase(
        "cdm-other-bin-selected",
        "P1-3",
        "project-example",
        _d(_cdm([], "node_modules/.bin/chrome-devtools")),
        _setup_cdm_lock,
        "chrome-devtools is not the package's chrome-devtools-mcp server bin",
    ),
    PinCase(
        "pw-bin-not-executable",
        "P1-3",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        lambda r: (_setup_pw_lock(r), (r / "node_modules/@playwright/mcp/cli.js").chmod(0o644)),
        "is not an executable file",
    ),
    # GitHub executable: selected file, verified release target and digest (P2-1).
    PinCase(
        "gh-stdio-bound",
        "P2-1",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        None,
    ),
    PinCase(
        "gh-stdio-stale-tag",
        "P2-1",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r, release="v2.2.0")}),
        "not in the verified GitHub release metadata",
    ),
    PinCase(
        "gh-stdio-other-target-bytes",
        "P2-1",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_evidence(
            r, {"github": _gh_exe_evidence(r, release="v2.2.0", target="synthetic-other")}
        ),
        "evidence digest differs from the verified release target",
    ),
    PinCase(
        "gh-stdio-darwin-claim-on-synthetic-bytes",
        "P2-1",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_evidence(
            r,
            {
                "github": _gh_exe_evidence(
                    r,
                    target="darwin-arm64",
                    digest=GITHUB_VERIFIED_RELEASES[("v2.3.0", "darwin-arm64")][
                        "executable_sha256"
                    ],
                )
            },
        ),
        "selected executable is not the verified release target",
    ),
    PinCase(
        "gh-stdio-bare-path",
        "binding",
        "github",
        _d({"command": "github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        "bare command",
    ),
    PinCase(
        "gh-stdio-no-evidence",
        "binding",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}),
        lambda r: _pin_executable(r),
        "no release evidence",
    ),
    PinCase(
        "gh-http-launch-bound",
        "binding",
        "github",
        _d({"command": "tools/github-mcp-server", "args": PIN_GH_HTTP}),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        None,
    ),
    # GitHub container: verified registry origin and release image digest (P2-1).
    PinCase(
        "gh-image-verified",
        "P2-1",
        "github",
        _d({"command": "docker", "args": ["run", "-i", "--rm", PIN_GH_IMAGE, *PIN_GH_STDIO]}),
        lambda r: _pin_evidence(
            r, {"github": {"release": "v2.3.0", "image_digest": PIN_GH_IMAGE_DIGEST}}
        ),
        None,
    ),
    PinCase(
        "gh-image-tag-only",
        "P2-1",
        "github",
        _d(
            {
                "command": "docker",
                "args": ["run", "-i", "--rm", f"{GITHUB_IMAGE_REPOSITORY}:v2.3.0", *PIN_GH_STDIO],
            }
        ),
        lambda r: _pin_evidence(
            r, {"github": {"release": "v2.3.0", "image_digest": PIN_GH_IMAGE_DIGEST}}
        ),
        "not pinned by digest",
    ),
    PinCase(
        "gh-image-foreign-origin",
        "P2-1",
        "github",
        _d(
            {
                "command": "docker",
                "args": [
                    "run",
                    "-i",
                    "--rm",
                    f"registry.example.invalid/github-mcp-server@{PIN_GH_IMAGE_DIGEST}",
                    *PIN_GH_STDIO,
                ],
            }
        ),
        lambda r: _pin_evidence(
            r, {"github": {"release": "v2.3.0", "image_digest": PIN_GH_IMAGE_DIGEST}}
        ),
        "is not ghcr.io/github/github-mcp-server",
    ),
    PinCase(
        "gh-image-asserted-digest",
        "P2-1",
        "github",
        _d(
            {
                "command": "docker",
                "args": [
                    "run",
                    "-i",
                    "--rm",
                    f"{GITHUB_IMAGE_REPOSITORY}@sha256:{'ab' * 32}",
                    *PIN_GH_STDIO,
                ],
            }
        ),
        lambda r: _pin_evidence(
            r, {"github": {"release": "v2.3.0", "image_digest": f"sha256:{'ab' * 32}"}}
        ),
        "not the verified release image",
    ),
    # P1-1: each client's HTTP schema; publisher-managed endpoint.
    PinCase(
        "gh-url-publisher",
        "P1-1",
        "github",
        _u(PUBLISHER_GH),
        lambda r: _pin_evidence(
            r,
            {"github": {"url": PUBLISHER_GH, "deployment": "publisher-managed", "owner": "GitHub"}},
        ),
        None,
    ),
    PinCase(
        "gh-url-publisher-no-evidence",
        "P1-1",
        "github",
        _u(PUBLISHER_GH),
        _no_setup,
        "without deployment evidence",
    ),
    PinCase(
        "gh-url-publisher-neutral-name",
        "P1-1",
        "project-example",
        _u(PUBLISHER_GH),
        _no_setup,
        "without deployment evidence",
    ),
    PinCase(
        "gh-url-publisher-wrong-owner",
        "P1-1",
        "github",
        _u(PUBLISHER_GH),
        lambda r: _pin_evidence(
            r,
            {
                "github": {
                    "url": PUBLISHER_GH,
                    "deployment": "publisher-managed",
                    "owner": "Microsoft",
                }
            },
        ),
        "different owner",
    ),
    PinCase(
        "agy-url-alias-no-evidence",
        "P1-1",
        "github",
        _d({"url": PUBLISHER_GH}),
        _no_setup,
        "without deployment evidence",
        ("agy",),
    ),
    PinCase(
        "agy-serverurl-and-url-disagree",
        "P1-1",
        "github",
        _d({"serverUrl": PUBLISHER_GH, "url": LOCAL_GH}),
        _no_setup,
        "serverUrl and url disagree",
        ("agy",),
    ),
    PinCase(
        "claude-serverurl-refused",
        "P1-1",
        "github",
        _d({"serverUrl": PUBLISHER_GH}),
        _no_setup,
        "serverUrl is not a Claude Code project field",
        ("claude-code",),
    ),
    # P1-6: local HTTP producer identity bound to artifact and endpoint.
    PinCase(
        "gh-local-bound",
        "P1-6",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_evidence(r, {"github": _local_gh_ev(r, LOCAL_GH)}),
        None,
    ),
    PinCase(
        "gh-local-no-evidence",
        "P1-6",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_executable(r),
        "without deployment evidence",
    ),
    PinCase(
        "gh-local-producer-other-port",
        "P1-6",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_evidence(
            r,
            {
                "github": _local_gh_ev(
                    r,
                    LOCAL_GH,
                    args=["http", "--read-only", "--listen-host", "127.0.0.1", "--port", "18493"],
                )
            },
        ),
        "does not listen on the URL endpoint",
    ),
    PinCase(
        "gh-local-stale-tag",
        "P1-6",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_evidence(r, {"github": _local_gh_ev(r, LOCAL_GH, release="v2.2.0")}),
        "not in the verified GitHub release metadata",
    ),
    PinCase(
        "pw-local-locked",
        "P1-6",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (_setup_pw_lock(r), _pin_evidence(r, {"playwright": _local_pw_ev(LOCAL_PW)})),
        None,
    ),
    PinCase(
        "pw-local-unlocked",
        "P1-6",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r, lock=False),
            _pin_evidence(r, {"playwright": _local_pw_ev(LOCAL_PW)}),
        ),
        "no package-lock.json",
    ),
    PinCase(
        "pw-local-github-producer",
        "P1-6",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": {
                        **_local_gh_ev(
                            r,
                            LOCAL_PW,
                            args=["http", "--listen-host", "127.0.0.1", "--port", "18491"],
                        ),
                        "server": "playwright",
                    }
                },
            ),
        ),
        "producer artifact is not the declared server's release",
    ),
    PinCase(
        "pw-local-declared-github",
        "P1-6",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(r, {"playwright": {**_local_pw_ev(LOCAL_PW), "server": "github"}}),
        ),
        "registration name and declared server differ",
    ),
    PinCase(
        "pw-local-chrome-claim",
        "P1-6",
        "local-example",
        _u(LOCAL_PW),
        lambda r: (
            _setup_cdm_lock(r),
            _pin_evidence(
                r, {"local-example": {**_local_pw_ev(LOCAL_PW), "server": "chrome-devtools"}}
            ),
        ),
        "names no official HTTP server",
    ),
    # P1-4: effective listener and protected ports in command and URL forms.
    PinCase(
        "pw-listener-loopback",
        "P1-4",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.86"], tail=["--host", "127.0.0.1", "--port", "18491"])),
        _no_setup,
        None,
    ),
    PinCase(
        "pw-listener-all-interfaces",
        "P1-4",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.86"], tail=["--host", WILDCARD_BIND, "--port", "18491"])),
        _no_setup,
        f"listener host {WILDCARD_BIND} is not loopback",
    ),
    PinCase(
        "pw-listener-joined-all-interfaces",
        "P1-4",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.86"], tail=["--host=::", "--port=18491"])),
        _no_setup,
        "listener host :: is not loopback",
    ),
    PinCase(
        "pw-listener-protected-port",
        "P1-4",
        "playwright",
        _d(_pw(["@playwright/mcp@0.0.86"], tail=["--host", "127.0.0.1", "--port", "9223"])),
        _no_setup,
        "listener port 9223 is protected",
    ),
    PinCase(
        "pw-listener-env-all-interfaces",
        "P1-4",
        "playwright",
        _d(
            {
                **_pw(["@playwright/mcp@0.0.86"], tail=["--port", "18491"]),
                "env": {"PLAYWRIGHT_MCP_HOST": WILDCARD_BIND},
            }
        ),
        _no_setup,
        f"listener host {WILDCARD_BIND} is not loopback",
    ),
    PinCase(
        "gh-listener-joined-loopback",
        "P1-4",
        "github",
        _d(
            {
                "command": "tools/github-mcp-server",
                "args": ["http", "--read-only", "--listen-host=127.0.0.1", "--port=18492"],
            }
        ),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        None,
    ),
    PinCase(
        "gh-listener-default-all-interfaces",
        "P1-4",
        "github",
        _d(
            {
                "command": "tools/github-mcp-server",
                "args": ["http", "--read-only", "--port", "18492"],
            }
        ),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        "listener host <all interfaces> is not loopback",
    ),
    PinCase(
        "gh-listener-protected-port",
        "P1-4",
        "github",
        _d(
            {
                "command": "tools/github-mcp-server",
                "args": ["http", "--read-only", "--listen-host", "127.0.0.1", "--port=4002"],
            }
        ),
        lambda r: _pin_evidence(r, {"github": _gh_exe_evidence(r)}),
        "listener port 4002 is protected",
    ),
    PinCase(
        "pw-url-protected-port-with-evidence",
        "P1-4",
        "playwright",
        _u("http://127.0.0.1:9223/mcp"),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r, {"playwright": _local_pw_ev("http://127.0.0.1:9223/mcp", port="9223")}
            ),
        ),
        ("url port 9223 is protected", "producer listener port 9223 is protected"),
    ),
    PinCase(
        "unrelated-url-protected-port",
        "P1-4",
        "project-example",
        _u("http://127.0.0.1:7497/mcp"),
        _no_setup,
        "url port 7497 is protected",
    ),
    # P2-2: only documented names are claimed; unrelated project URLs stay with their owners.
    PinCase(
        "unrelated-https-url",
        "P2-2",
        "project-example",
        _u("https://example.invalid/mcp"),
        _no_setup,
        None,
    ),
    PinCase(
        "unrelated-name-with-official-substring",
        "P2-2",
        "github-release-notes",
        _u("https://example.invalid/mcp"),
        _no_setup,
        None,
    ),
    PinCase("unrelated-loopback-url", "P2-2", "project-example", _u(LOCAL_PW), _no_setup, None),
    PinCase(
        "official-name-loopback-unbound",
        "P2-2",
        "playwright",
        _u(LOCAL_PW),
        _no_setup,
        "without deployment evidence",
    ),
    PinCase(
        "unrelated-command-with-official-substring",
        "P2-2",
        "notes",
        _d({"command": "node", "args": ["tools/my-playwright-mcp-notes.js"]}),
        _no_setup,
        None,
    ),
    PinCase(
        "unrelated-url-with-invalid-claim",
        "P2-2",
        "project-example",
        _u("https://example.invalid/mcp"),
        lambda r: _pin_evidence(
            r,
            {
                "project-example": {
                    "url": "https://example.invalid/mcp",
                    "deployment": "publisher-managed",
                    "owner": "Example",
                }
            },
        ),
        "not a recognized publisher",
    ),
]


# ---- Second Sentinel 516 review (a7fc6204): S2-P1-1..4 and S2-P2 -------------------------------
PW_EXACT = "@playwright/mcp@0.0.86"
GH_IMG = PIN_GH_IMAGE
GH_IMG_EV = {"github": {"release": "v2.3.0", "image_digest": PIN_GH_IMAGE_DIGEST}}
LOOP_PUBLISH = "127.0.0.1:18492:8082"


def _img_ev(root: Path) -> None:
    _pin_evidence(root, GH_IMG_EV)


def _docker(*opts: str, tail: tuple[str, ...] = ("stdio", "--read-only"), image: str = GH_IMG):
    return _d({"command": "docker", "args": ["run", *opts, image, *tail]})


def _producer_ev(url: str, args: list[str], env: dict | None = None) -> dict:
    ev = _local_pw_ev(url)
    ev["producer"] = {**ev["producer"], "args": args, **({"env": env} if env else {})}
    return ev


def _setup_pw_outside_bin(root: Path) -> None:
    _setup_pw_lock(root, bins={"playwright-mcp": "../outside-mcp/cli.js"})


def _setup_pw_linked_package(root: Path) -> None:
    store = root / "store"
    _setup_pw_lock(store)
    _setup_pw_lock(root)
    pkg = root / "node_modules" / "@playwright" / "mcp"
    shutil.rmtree(pkg)
    pkg.symlink_to(store / "node_modules" / "@playwright" / "mcp")
    (root / "node_modules" / ".bin" / "playwright-mcp").unlink()
    (root / "node_modules" / ".bin" / "playwright-mcp").symlink_to(
        os.path.relpath(pkg / "cli.js", root / "node_modules" / ".bin")
    )


def _setup_pw_lock_link_entry(root: Path) -> None:
    _setup_pw_lock(root)
    lock = json.loads((root / "package-lock.json").read_text(encoding="utf-8"))
    lock["packages"]["node_modules/@playwright/mcp"]["link"] = True
    (root / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")


def _claude_or_agy(desc_claude: dict, desc_agy: dict) -> Callable[[str, Path], dict]:
    return lambda client, _root: desc_claude if client == "claude-code" else desc_agy


PUB_EV = {"github": {"url": PUBLISHER_GH, "deployment": "publisher-managed", "owner": "GitHub"}}
PIN_CASES += [
    # S2-P1-1: effective Playwright isolation from argv and declared env, direct and producer.
    PinCase(
        "s2-pw-env-isolated",
        "S2-P1-1",
        "playwright",
        _d(
            {
                "command": "npx",
                "args": [PW_EXACT, "--headless"],
                "env": {"PLAYWRIGHT_MCP_ISOLATED": "true"},
            }
        ),
        _no_setup,
        None,
    ),
    PinCase(
        "s2-pw-env-cdp-endpoint",
        "S2-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9333"}}),
        _no_setup,
        "forbidden --cdp-endpoint",
    ),
    PinCase(
        "s2-pw-config-file",
        "S2-P1-1",
        "playwright",
        _d(_pw([PW_EXACT], tail=["--config", "playwright-mcp.json"])),
        _no_setup,
        "forbidden --config",
    ),
    PinCase(
        "s2-pw-env-config",
        "S2-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_CONFIG": "playwright-mcp.json"}}),
        _no_setup,
        "forbidden --config",
    ),
    PinCase(
        "s2-pw-endpoint-attach",
        "S2-P1-1",
        "playwright",
        _d(_pw([PW_EXACT], tail=["--endpoint", "ws://127.0.0.1:3000/"])),
        _no_setup,
        "forbidden --endpoint",
    ),
    PinCase(
        "s2-pw-isolated-flag-env-false",
        "S2-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_ISOLATED": "false"}}),
        _no_setup,
        "ambiguous Playwright --isolated and PLAYWRIGHT_MCP_ISOLATED",
    ),
    PinCase(
        "s2-pw-port-repeated",
        "S2-P1-1",
        "playwright",
        _d(_pw([PW_EXACT], tail=["--port", "18491", "--port=18492"])),
        _no_setup,
        "ambiguous Playwright --port",
    ),
    PinCase(
        "s2-pw-host-arg-env-differ",
        "S2-P1-1",
        "playwright",
        _d(
            {
                **_pw([PW_EXACT], tail=["--host", "127.0.0.1", "--port", "18491"]),
                "env": {"PLAYWRIGHT_MCP_HOST": "localhost"},
            }
        ),
        _no_setup,
        "ambiguous Playwright --host and PLAYWRIGHT_MCP_HOST",
    ),
    PinCase(
        "s2-pw-unknown-option",
        "S2-P1-1",
        "playwright",
        _d(_pw([PW_EXACT], tail=["--remote-debugging-port=9333"])),
        _no_setup,
        "unrecognized Playwright option --remote-debugging-port",
    ),
    PinCase(
        "s2-pw-unknown-env",
        "S2-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_ATTACH": "1"}}),
        _no_setup,
        "unrecognized Playwright setting PLAYWRIGHT_MCP_ATTACH",
    ),
    PinCase(
        "s2-producer-isolated",
        "S2-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": _producer_ev(
                        LOCAL_PW, ["--isolated", "--host", "127.0.0.1", "--port", "18491"]
                    )
                },
            ),
        ),
        None,
    ),
    PinCase(
        "s2-producer-not-isolated",
        "S2-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {"playwright": _producer_ev(LOCAL_PW, ["--host", "127.0.0.1", "--port", "18491"])},
            ),
        ),
        "producer missing --isolated",
    ),
    PinCase(
        "s2-producer-env-cdp",
        "S2-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": _producer_ev(
                        LOCAL_PW,
                        ["--isolated", "--host", "127.0.0.1", "--port", "18491"],
                        {"PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9333"},
                    )
                },
            ),
        ),
        "producer forbidden --cdp-endpoint",
    ),
    PinCase(
        "s2-producer-env-listener",
        "S2-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": _producer_ev(
                        LOCAL_PW,
                        ["--isolated"],
                        {"PLAYWRIGHT_MCP_HOST": "127.0.0.1", "PLAYWRIGHT_MCP_PORT": "18491"},
                    )
                },
            ),
        ),
        None,
    ),
    # S2-P1-2: container image operand, server argument tail and published listener.
    PinCase(
        "s2-docker-genuine-stdio-default-cmd",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", tail=()),
        _img_ev,
        None,
    ),
    PinCase(
        "s2-docker-http-loopback-publish",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-p", LOOP_PUBLISH, tail=("http", "--read-only")),
        _img_ev,
        None,
    ),
    PinCase(
        "s2-docker-http-all-interfaces-publish",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-p", "0.0.0.0:18492:8082", tail=("http", "--read-only")),
        _img_ev,
        "published listener host 0.0.0.0 is not loopback",
    ),
    PinCase(
        "s2-docker-http-publish-no-host-ip",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "--publish=18492:8082", tail=("http", "--read-only")),
        _img_ev,
        "publish names no host address",
    ),
    PinCase(
        "s2-docker-http-protected-host-port",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-p", "127.0.0.1:9223:8082", tail=("http", "--read-only")),
        _img_ev,
        "published listener port 9223 is protected",
    ),
    PinCase(
        "s2-docker-http-unpublished",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", tail=("http", "--read-only")),
        _img_ev,
        "exactly one loopback -p",
    ),
    PinCase(
        "s2-docker-http-port-mismatch",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-p", LOOP_PUBLISH, tail=("http", "--port", "9000")),
        _img_ev,
        "published container port is not the server's effective port",
    ),
    PinCase(
        "s2-docker-stdio-publishes",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "-p", LOOP_PUBLISH),
        _img_ev,
        "stdio container publishes a port",
    ),
    PinCase(
        "s2-docker-host-network",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", "--network", "host", tail=("http", "--read-only")),
        _img_ev,
        "unsupported docker run option --network",
    ),
    PinCase(
        "s2-docker-official-image-as-argument",
        "S2-P1-2",
        "github",
        _docker("-i", "--rm", image="docker.io/library/alpine:3", tail=(GH_IMG, "stdio")),
        _img_ev,
        "official image is not the container's selected image",
    ),
    PinCase(
        "s2-docker-combined-short-flags",
        "S2-P1-2",
        "github",
        _docker("-it", "--rm"),
        _img_ev,
        "unsupported docker run option -it",
    ),
    # S2-P1-3: npm launcher boundary; launcher options precede the package, server args follow.
    PinCase(
        "s2-npx-yes-exact", "S2-P1-3", "playwright", _d(_pw(["-y", PW_EXACT])), _no_setup, None
    ),
    PinCase(
        "s2-npx-no-after-package",
        "S2-P1-3",
        "playwright",
        _d(_pw(["@playwright/mcp", "--no"])),
        _setup_pw_lock,
        ("unrecognized Playwright option --no", "version omitted"),
    ),
    PinCase(
        "s2-npx-other-package-selected",
        "S2-P1-3",
        "playwright",
        _d(_pw(["mcp-wrapper@1.0.0", PW_EXACT])),
        _no_setup,
        "official package is not the launcher's selected package",
    ),
    PinCase(
        "s2-npx-package-option",
        "S2-P1-3",
        "playwright",
        _d(_pw(["-p", "@playwright/mcp@0.0.86", "playwright-mcp"])),
        _no_setup,
        "unsupported npx option -p",
    ),
    PinCase(
        "s2-npx-yes-and-no",
        "S2-P1-3",
        "playwright",
        _d(_pw(["--yes", "--no", PW_EXACT])),
        _no_setup,
        "both to install and not to install",
    ),
    PinCase(
        "s2-npm-exec-without-boundary",
        "S2-P1-3",
        "playwright",
        _d(_pw(["exec", "--no", "@playwright/mcp"], "npm")),
        _setup_pw_lock,
        "npm exec needs -- before the package",
    ),
    PinCase(
        "s2-npm-exec-exact-boundary",
        "S2-P1-3",
        "playwright",
        _d(_pw(["exec", "--", PW_EXACT], "npm")),
        _no_setup,
        None,
    ),
    PinCase(
        "s2-npx-server-flag-before-package",
        "S2-P1-3",
        "chrome-devtools",
        _d(
            {
                "command": "npx",
                "args": ["--isolated", "chrome-devtools-mcp@1.15.0", *PIN_CDM_FLAGS[1:]],
                "env": dict(PIN_CDM_ENV),
            }
        ),
        _no_setup,
        "unsupported npx option --isolated",
    ),
    # S2-P1-4: the declared bin resolves inside the installed (non-linked) package directory.
    PinCase(
        "s2-bin-outside-package-direct",
        "S2-P1-4",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        _setup_pw_outside_bin,
        "resolves outside the installed package",
    ),
    PinCase(
        "s2-bin-outside-package-dot-direct",
        "S2-P1-4",
        "project-example",
        _d(_pw([], "./node_modules/.bin/playwright-mcp")),
        _setup_pw_outside_bin,
        "resolves outside the installed package",
    ),
    PinCase(
        "s2-bin-outside-package-npx",
        "S2-P1-4",
        "playwright",
        _d(_pw(["--no", "@playwright/mcp"])),
        _setup_pw_outside_bin,
        "resolves outside the installed package",
    ),
    PinCase(
        "s2-bin-outside-package-npm-exec",
        "S2-P1-4",
        "playwright",
        _d(_pw(["exec", "--no", "--", "@playwright/mcp"], "npm")),
        _setup_pw_outside_bin,
        "resolves outside the installed package",
    ),
    PinCase(
        "s2-linked-package-directory",
        "S2-P1-4",
        "project-example",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        _setup_pw_linked_package,
        "installed package directory is a link",
    ),
    PinCase(
        "s2-locked-link-entry",
        "S2-P1-4",
        "playwright",
        _d(_pw(["--no", "@playwright/mcp"])),
        _setup_pw_lock_link_entry,
        "locked package is a link",
    ),
    PinCase(
        "s2-bin-inside-package-npm-exec",
        "S2-P1-4",
        "playwright",
        _d(_pw(["exec", "--no", "--", "@playwright/mcp"], "npm")),
        _setup_pw_lock,
        None,
    ),
    # S2-P2: Claude Code's transport discriminator (2.1.337 parser) on governed URL entries.
    PinCase(
        "s2-claude-streamable-http-alias",
        "S2-P2",
        "github",
        _d({"type": "streamable-http", "url": PUBLISHER_GH}),
        lambda r: _pin_evidence(r, PUB_EV),
        None,
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-sse",
        "S2-P2",
        "github",
        _d({"type": "sse", "url": PUBLISHER_GH}),
        lambda r: _pin_evidence(r, PUB_EV),
        "SSE transport is outside the measured server evidence",
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-url-without-type",
        "S2-P2",
        "github",
        _d({"url": PUBLISHER_GH}),
        lambda r: _pin_evidence(r, PUB_EV),
        "Claude Code skips a url entry without type",
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-ws",
        "S2-P2",
        "github",
        _d({"type": "ws", "url": "wss://api.githubcopilot.com/mcp/"}),
        _no_setup,
        "type ws is not an HTTP transport",
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-http-without-url",
        "S2-P2",
        "github",
        _d({"type": "http", "command": "tools/github-mcp-server"}),
        _no_setup,
        "type http needs a url",
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-generated-stdio",
        "S2-P2",
        "playwright",
        _d({"type": "stdio", "command": "npx", "args": [PW_EXACT, "--isolated"], "env": {}}),
        _no_setup,
        None,
        ("claude-code",),
    ),
    PinCase(
        "s2-claude-unrelated-url-without-type",
        "S2-P2",
        "project-example",
        _d({"url": "https://example.invalid/mcp"}),
        _no_setup,
        None,
        ("claude-code",),
    ),
    PinCase(
        "s2-agy-url-alias-with-evidence",
        "S2-P2",
        "github",
        _d({"url": PUBLISHER_GH}),
        lambda r: _pin_evidence(r, PUB_EV),
        None,
        ("agy",),
    ),
]


# ---- Third Sentinel 516 review (0e69457a): S3-P1-1..3 and S3-P2 -----------------------------
# Native Claude Code 2.1.337 `claude mcp add-json --scope project` output for an unrelated
# secure WebSocket server (Home 181/e6555 native-claude-unrelated-wss.json, network denied,
# zero server invocations).
NATIVE_WSS_NAME = "neutral-preview"
NATIVE_WSS_DESCRIPTOR = {"type": "ws", "url": "wss://neutral-project.invalid/mcp"}
GH_HTTP_TAIL = ("http", "--read-only")
LOCAL_MIRROR = "http://127.0.0.1:4873/"
CDM_EXACT = "chrome-devtools-mcp@1.15.0"


def _gh_exe(args: list[str], env: dict | None = None) -> Callable[[str, Path], dict]:
    return _d({"command": "tools/github-mcp-server", "args": args, **({"env": env} if env else {})})


def _gh_exe_setup(root: Path) -> None:
    _pin_evidence(root, {"github": _gh_exe_evidence(root)})


def _npmrc(text: str, then: Callable[[Path], object] = _no_setup) -> Callable[[Path], None]:
    def setup(root: Path) -> None:
        then(root)
        (root / ".npmrc").write_text(text, encoding="utf-8")

    return setup


def _setup_pw_lock_entry(root: Path, **entry: str) -> None:
    """Locked install whose lock and hidden lockfile record other resolved/integrity values."""
    _setup_pw_lock(root)
    for rel in ("package-lock.json", "node_modules/.package-lock.json"):
        doc = json.loads((root / rel).read_text(encoding="utf-8"))
        doc["packages"]["node_modules/@playwright/mcp"].update(entry)
        (root / rel).write_text(json.dumps(doc), encoding="utf-8")


OTHER_SHA512 = "sha512-" + "A" * 86 + "=="
PIN_CASES += [
    # S3-P1-1: Playwright MCP 0.0.86 envToBoolean reads only true/1/false/0.
    PinCase(
        "s3-pw-env-isolated-one",
        "S3-P1-1",
        "playwright",
        _d(
            {
                **_pw([PW_EXACT]),
                "args": [PW_EXACT, "--headless"],
                "env": {"PLAYWRIGHT_MCP_ISOLATED": "1"},
            }
        ),
        _no_setup,
        None,
    ),
    *(
        PinCase(
            f"s3-pw-env-isolated-{label}",
            "S3-P1-1",
            "playwright",
            _d(
                {
                    "command": "npx",
                    "args": [PW_EXACT, "--headless"],
                    "env": {"PLAYWRIGHT_MCP_ISOLATED": value},
                }
            ),
            _no_setup,
            (
                f"PLAYWRIGHT_MCP_ISOLATED={value!r} is unset in Playwright MCP 0.0.86",
                "missing --isolated",
            ),
        )
        for label, value in (("yes", "yes"), ("on", "on"), ("uppercase-true", "TRUE"))
    ),
    PinCase(
        "s3-pw-env-isolated-empty-with-flag",
        "S3-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_ISOLATED": ""}}),
        _no_setup,
        None,
    ),
    PinCase(
        "s3-pw-env-isolated-empty-alone",
        "S3-P1-1",
        "playwright",
        _d(
            {
                "command": "npx",
                "args": [PW_EXACT, "--headless"],
                "env": {"PLAYWRIGHT_MCP_ISOLATED": ""},
            }
        ),
        _no_setup,
        "missing --isolated",
    ),
    PinCase(
        "s3-pw-env-unread-boolean",
        "S3-P1-1",
        "playwright",
        _d({**_pw([PW_EXACT]), "env": {"PLAYWRIGHT_MCP_HEADLESS": "yes"}}),
        _no_setup,
        "PLAYWRIGHT_MCP_HEADLESS='yes' is unset in Playwright MCP 0.0.86",
    ),
    PinCase(
        "s3-producer-env-isolated-one",
        "S3-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": _producer_ev(
                        LOCAL_PW,
                        ["--headless", "--host", "127.0.0.1", "--port", "18491"],
                        {"PLAYWRIGHT_MCP_ISOLATED": "1"},
                    )
                },
            ),
        ),
        None,
    ),
    PinCase(
        "s3-producer-env-isolated-yes",
        "S3-P1-1",
        "playwright",
        _u(LOCAL_PW),
        lambda r: (
            _setup_pw_lock(r),
            _pin_evidence(
                r,
                {
                    "playwright": _producer_ev(
                        LOCAL_PW,
                        ["--headless", "--host", "127.0.0.1", "--port", "18491"],
                        {"PLAYWRIGHT_MCP_ISOLATED": "yes"},
                    )
                },
            ),
        ),
        "producer PLAYWRIGHT_MCP_ISOLATED='yes' is unset in Playwright MCP 0.0.86",
    ),
    # S3-P1-2: the GitHub listener resolves flag, then GITHUB_LISTEN_HOST / GITHUB_PORT.
    PinCase(
        "s3-gh-env-loopback-listener",
        "S3-P1-2",
        "github",
        _gh_exe(list(GH_HTTP_TAIL), {"GITHUB_LISTEN_HOST": "127.0.0.1", "GITHUB_PORT": "18492"}),
        _gh_exe_setup,
        None,
    ),
    PinCase(
        "s3-gh-env-protected-port",
        "S3-P1-2",
        "github",
        _gh_exe([*GH_HTTP_TAIL, "--listen-host", "127.0.0.1"], {"GITHUB_PORT": "4002"}),
        _gh_exe_setup,
        "listener port 4002 is protected",
    ),
    PinCase(
        "s3-gh-env-all-interfaces",
        "S3-P1-2",
        "github",
        _gh_exe([*GH_HTTP_TAIL, "--port", "18492"], {"GITHUB_LISTEN_HOST": WILDCARD_BIND}),
        _gh_exe_setup,
        "listener host 0.0.0.0 is not loopback",
    ),
    PinCase(
        "s3-gh-flag-and-env-differ",
        "S3-P1-2",
        "github",
        _gh_exe(list(PIN_GH_HTTP), {"GITHUB_PORT": "18493"}),
        _gh_exe_setup,
        "ambiguous GitHub --port and GITHUB_PORT",
    ),
    PinCase(
        "s3-gh-env-empty-is-unset",
        "S3-P1-2",
        "github",
        _gh_exe(list(PIN_GH_HTTP), {"GITHUB_PORT": "", "GITHUB_LISTEN_HOST": ""}),
        _gh_exe_setup,
        None,
    ),
    PinCase(
        "s3-gh-underscore-flag-loopback",
        "S3-P1-2",
        "github",
        _gh_exe([*GH_HTTP_TAIL, "--listen_host=127.0.0.1", "--port=18492"]),
        _gh_exe_setup,
        None,
    ),
    PinCase(
        "s3-gh-underscore-flag-all-interfaces",
        "S3-P1-2",
        "github",
        _gh_exe([*GH_HTTP_TAIL, "--listen_host", WILDCARD_BIND, "--port", "18492"]),
        _gh_exe_setup,
        "listener host 0.0.0.0 is not loopback",
    ),
    PinCase(
        "s3-gh-option-before-subcommand",
        "S3-P1-2",
        "github",
        _gh_exe(["--toolsets", "repos", "http", "--port", "4002"]),
        _gh_exe_setup,
        "GitHub server option before the subcommand is not modelled",
    ),
    PinCase(
        "s3-docker-env-port-published",
        "S3-P1-2",
        "github",
        _docker("-e", "GITHUB_PORT=18493", "-p", "127.0.0.1:18492:18493", tail=GH_HTTP_TAIL),
        _img_ev,
        None,
    ),
    PinCase(
        "s3-docker-env-port-not-published",
        "S3-P1-2",
        "github",
        _docker("-e", "GITHUB_PORT=18493", "-p", LOOP_PUBLISH, tail=GH_HTTP_TAIL),
        _img_ev,
        "published container port is not the server's effective port",
    ),
    PinCase(
        "s3-docker-env-port-from-descriptor",
        "S3-P1-2",
        "github",
        _d(
            {
                "command": "docker",
                "args": [
                    "run",
                    "-i",
                    "--rm",
                    "-e",
                    "GITHUB_PORT",
                    "-p",
                    "127.0.0.1:18492:18493",
                    GH_IMG,
                    *GH_HTTP_TAIL,
                ],
                "env": {"GITHUB_PORT": "18493"},
            }
        ),
        _img_ev,
        None,
    ),
    PinCase(
        "s3-docker-env-port-inherited",
        "S3-P1-2",
        "github",
        _docker("-e", "GITHUB_PORT", "-p", LOOP_PUBLISH, tail=GH_HTTP_TAIL),
        _img_ev,
        "container inherits GITHUB_PORT from the host environment",
    ),
    PinCase(
        "s3-gh-producer-env-listener",
        "S3-P1-2",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_evidence(
            r,
            {
                "github": _local_gh_ev(
                    r,
                    LOCAL_GH,
                    args=list(GH_HTTP_TAIL),
                    env={"GITHUB_LISTEN_HOST": "127.0.0.1", "GITHUB_PORT": "18492"},
                )
            },
        ),
        None,
    ),
    PinCase(
        "s3-gh-producer-env-port-differs",
        "S3-P1-2",
        "github",
        _u(LOCAL_GH),
        lambda r: _pin_evidence(
            r, {"github": _local_gh_ev(r, LOCAL_GH, env={"GITHUB_PORT": "4002"})}
        ),
        "producer ambiguous GitHub --port and GITHUB_PORT",
    ),
    # S3-P1-3: the selected npm artifact is the official release, by lock or by fetch origin.
    PinCase(
        "s3-npm-fetch-official-registry",
        "S3-P1-3",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY}\nsave-exact=true\n"),
        None,
    ),
    PinCase(
        "s3-npm-fetch-scoped-mirror",
        "S3-P1-3",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(f"@playwright:registry={LOCAL_MIRROR}\n"),
        f"project npm @playwright:registry={LOCAL_MIRROR} selects another origin",
    ),
    PinCase(
        "s3-npm-fetch-scoped-official-over-mirror",
        "S3-P1-3",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(f"registry={LOCAL_MIRROR}\n@playwright:registry={NPM_OFFICIAL_REGISTRY}\n"),
        None,
    ),
    PinCase(
        "s3-npm-fetch-env-registry",
        "S3-P1-3",
        "chrome-devtools",
        _d(
            {**_cdm(["-y", CDM_EXACT]), "env": {**PIN_CDM_ENV, "NPM_CONFIG_REGISTRY": LOCAL_MIRROR}}
        ),
        _no_setup,
        f"project npm registry={LOCAL_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    PinCase(
        "s3-npm-fetch-env-official-registry",
        "S3-P1-3",
        "chrome-devtools",
        _d(
            {
                **_cdm(["-y", CDM_EXACT]),
                "env": {**PIN_CDM_ENV, "npm_config_registry": NPM_OFFICIAL_REGISTRY},
            }
        ),
        _no_setup,
        None,
    ),
    PinCase(
        "s3-npm-fetch-env-over-project",
        "S3-P1-3",
        "playwright",
        _d({**_pw(["-y", PW_EXACT]), "env": {"npm_config_registry": LOCAL_MIRROR}}),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY}\n"),
        f"project npm registry={LOCAL_MIRROR} selects another origin for @playwright/mcp",
    ),
    PinCase(
        "s3-npm-fetch-project-cache",
        "S3-P1-3",
        "playwright",
        _d(_pw(["--offline", PW_EXACT])),
        _npmrc("cache=.npm-cache\n"),
        "project npm config sets cache, which changes how @playwright/mcp is fetched",
    ),
    PinCase(
        "s3-npm-fetch-offline-official",
        "S3-P1-3",
        "playwright",
        _d(_pw(["--offline", PW_EXACT])),
        _no_setup,
        None,
    ),
    PinCase(
        "s3-npm-fetch-interpolated-registry",
        "S3-P1-3",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc("registry=${NPM_MIRROR}\n"),
        "project npm registry depends on the inherited environment",
    ),
    PinCase(
        "s3-npm-fetch-unevidenced-version",
        "S3-P1-3",
        "playwright",
        _d(_pw(["-y", "@playwright/mcp@0.0.85"])),
        _no_setup,
        "no official release evidence for @playwright/mcp@0.0.85",
    ),
    PinCase(
        "s3-npm-locked-with-mirror-config",
        "S3-P1-3",
        "playwright",
        _d(_pw(["--no", "@playwright/mcp"])),
        _npmrc(f"registry={LOCAL_MIRROR}\n", _setup_pw_lock),
        None,
    ),
    PinCase(
        "s3-npm-lock-mirror-tarball",
        "S3-P1-3",
        "playwright",
        _d(_pw(["--no", "@playwright/mcp"])),
        lambda r: _setup_pw_lock_entry(
            r, resolved=f"{LOCAL_MIRROR}@playwright/mcp/-/mcp-0.0.86.tgz"
        ),
        "locked entry is not resolved from the official registry tarball",
    ),
    PinCase(
        "s3-npm-lock-other-integrity",
        "S3-P1-3",
        "playwright",
        _d(_pw([], "node_modules/.bin/playwright-mcp")),
        lambda r: _setup_pw_lock_entry(r, integrity=OTHER_SHA512),
        "locked integrity is not the official release integrity",
    ),
    PinCase(
        "s3-npm-lock-unevidenced-version",
        "S3-P1-3",
        "chrome-devtools",
        _d(_cdm(["--no", "chrome-devtools-mcp"])),
        lambda r: _pin_npm_install(
            r,
            "chrome-devtools-mcp",
            "chrome-devtools-mcp",
            "1.14.0",
            PIN_CDM_INTEGRITY,
            bins=CDM_BINS,
            plain_files=CDM_PLAIN,
        ),
        "no official release evidence for locked chrome-devtools-mcp@1.14.0",
    ),
    # S3-P2: Claude Code reads type ws with a ws(s) URL; AGY has no WebSocket transport.
    PinCase(
        "s3-claude-native-unrelated-wss",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d(dict(NATIVE_WSS_DESCRIPTOR)),
        _no_setup,
        None,
        ("claude-code",),
    ),
    PinCase(
        "s3-claude-unrelated-ws-loopback",
        "S3-P2",
        "project-example",
        _d({"type": "ws", "url": "ws://127.0.0.1:18493/mcp"}),
        _no_setup,
        None,
        ("claude-code",),
    ),
    PinCase(
        "s3-claude-ws-with-https-url",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d({"type": "ws", "url": "https://neutral-project.invalid/mcp"}),
        _no_setup,
        "type ws needs a ws:// or wss:// url",
        ("claude-code",),
    ),
    PinCase(
        "s3-claude-wss-protected-port",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d({"type": "ws", "url": "wss://127.0.0.1:9223/mcp"}),
        _no_setup,
        "url port 9223 is protected",
        ("claude-code",),
    ),
    PinCase(
        "s3-claude-ws-without-url",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d({"type": "ws"}),
        _no_setup,
        "type ws needs a url",
        ("claude-code",),
    ),
    PinCase(
        "s3-agy-unrelated-wss",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d({"url": "wss://neutral-project.invalid/mcp"}),
        _no_setup,
        "AGY reads url as an http(s) Streamable HTTP endpoint",
        ("agy",),
    ),
    PinCase(
        "s3-agy-unrelated-https",
        "S3-P2",
        NATIVE_WSS_NAME,
        _d({"url": "https://neutral-project.invalid/mcp"}),
        _no_setup,
        None,
        ("agy",),
    ),
]


# ---- Fourth Sentinel 516 review (5cd5f240): S4-P1 (npm workspace config) & S4-P2 (INI) ------
FIXTURE_MIRROR = "https://registry-fixture.invalid/"


def _setup_npm_workspace(
    root: Path,
    *,
    workspaces: object = ("packages/*",),
    root_npmrc: str | None = None,
    member_rel: str = "packages/member",
    member_npmrc: str | None = None,
) -> Path:
    """Create a disposable npm root and child package with independent package.json/.npmrc."""
    root.mkdir(parents=True, exist_ok=True)
    root_pkg: dict[str, Any] = {"name": "fixture-root", "private": True}
    if workspaces is not None:
        root_pkg["workspaces"] = list(workspaces) if isinstance(workspaces, tuple) else workspaces
    (root / "package.json").write_text(json.dumps(root_pkg), encoding="utf-8")
    if root_npmrc is not None:
        (root / ".npmrc").write_text(root_npmrc, encoding="utf-8")
    member = root / member_rel
    member.mkdir(parents=True, exist_ok=True)
    (member / "package.json").write_text(
        json.dumps({"name": f"fixture-{member.name}", "version": "1.0.0"}), encoding="utf-8"
    )
    if member_npmrc is not None:
        (member / ".npmrc").write_text(member_npmrc, encoding="utf-8")
    return member


PIN_CASES += [
    # S4-P2: npm 11.19.1 INI inline comments (# and ;), quoting and escapes on registry entries.
    PinCase(
        "s4-npm-ini-official-hash-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY} # official npm registry\n"),
        None,
    ),
    PinCase(
        "s4-npm-ini-official-semicolon-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY} ; official npm registry\n"),
        None,
    ),
    PinCase(
        "s4-npm-ini-official-hash-no-space",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY}#official\n"),
        None,
    ),
    PinCase(
        "s4-npm-ini-official-semicolon-no-space",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY};official\n"),
        None,
    ),
    PinCase(
        "s4-npm-ini-scoped-official-hash-comment",
        "S4-P2",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(
            f"registry={FIXTURE_MIRROR}\n"
            f"@playwright:registry={NPM_OFFICIAL_REGISTRY} # scoped official\n"
        ),
        None,
    ),
    PinCase(
        "s4-npm-ini-scoped-official-semicolon-comment",
        "S4-P2",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(
            f"registry={FIXTURE_MIRROR}\n"
            f"@playwright:registry={NPM_OFFICIAL_REGISTRY} ; scoped official\n"
        ),
        None,
    ),
    PinCase(
        "s4-npm-ini-official-comment-with-env-syntax",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY} # not ${{NPM_MIRROR}}\n"),
        None,
    ),
    PinCase(
        "s4-npm-ini-mirror-with-official-hash-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={FIXTURE_MIRROR} # {NPM_OFFICIAL_REGISTRY}\n"),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    PinCase(
        "s4-npm-ini-mirror-with-official-semicolon-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={FIXTURE_MIRROR} ; {NPM_OFFICIAL_REGISTRY}\n"),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    PinCase(
        "s4-npm-ini-scoped-mirror-with-semicolon-comment",
        "S4-P2",
        "playwright",
        _d(_pw(["-y", PW_EXACT])),
        _npmrc(f"@playwright:registry={FIXTURE_MIRROR} ; {NPM_OFFICIAL_REGISTRY}\n"),
        f"project npm @playwright:registry={FIXTURE_MIRROR} selects another origin",
    ),
    PinCase(
        "s4-npm-ini-quoted-hash-preserved",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f'registry="{NPM_OFFICIAL_REGISTRY}#frag"\n'),
        f"project npm registry={NPM_OFFICIAL_REGISTRY}#frag selects another origin",
    ),
    PinCase(
        "s4-npm-ini-escaped-hash-preserved",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f"registry={NPM_OFFICIAL_REGISTRY}\\#frag\n"),
        f"project npm registry={NPM_OFFICIAL_REGISTRY}#frag selects another origin",
    ),
    PinCase(
        "s4-npm-ini-quoted-then-trailing-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc(f'registry="{NPM_OFFICIAL_REGISTRY}" # trailing comment\n'),
        f'project npm registry="{NPM_OFFICIAL_REGISTRY}" selects another origin',
    ),
    PinCase(
        "s4-npm-ini-empty-value-with-comment",
        "S4-P2",
        "chrome-devtools",
        _d(_cdm(["-y", CDM_EXACT])),
        _npmrc("registry= # comment\n"),
        "project npm registry= selects another origin for chrome-devtools-mcp",
    ),
    PinCase(
        "s4-npm-ini-bracketed-cache-key",
        "S4-P2",
        "playwright",
        _d(_pw(["--offline", PW_EXACT])),
        _npmrc("cache[]=.npm-cache # comment\n"),
        "project npm config sets cache, which changes how @playwright/mcp is fetched",
    ),
    # S4-P1 (AGY cwd): workspace member reads workspace root .npmrc; excluded standalone keeps own.
    PinCase(
        "s4-agy-cwd-workspace-mirror-root-over-official-member",
        "S4-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "member")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/*",),
            root_npmrc=f"registry={FIXTURE_MIRROR}\n",
            member_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        ("agy",),
    ),
    PinCase(
        "s4-agy-cwd-workspace-official-root-over-mirror-member",
        "S4-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "member")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/*",),
            root_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
            member_npmrc=f"registry={FIXTURE_MIRROR}\n",
        ),
        None,
        ("agy",),
    ),
    PinCase(
        "s4-agy-cwd-standalone-excluded-keeps-own-mirror",
        "S4-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "standalone")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/*", "!packages/standalone"),
            root_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
            member_rel="packages/standalone",
            member_npmrc=f"registry={FIXTURE_MIRROR}\n",
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        ("agy",),
    ),
    PinCase(
        "s4-agy-cwd-standalone-excluded-keeps-own-official",
        "S4-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "standalone")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/*", "!packages/standalone"),
            root_npmrc=f"registry={FIXTURE_MIRROR}\n",
            member_rel="packages/standalone",
            member_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
        ),
        None,
        ("agy",),
    ),
    # S5-P1-1 & S5-P1-2 (AGY cwd): equivalent grouped workspaces and member-local selector matching.
    PinCase(
        "s5-agy-cwd-extglob-group-ignores-member-cache",
        "S5-P1-1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/@(alpha|beta)",),
            root_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
            member_rel="packages/alpha",
            member_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\ncache=.private-cache\n",
        ),
        None,
        ("agy",),
    ),
    PinCase(
        "s5-agy-cwd-extglob-group-enforces-root-mirror",
        "S5-P1-1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_npm_workspace(
            r,
            workspaces=("packages/@(alpha|beta)",),
            root_npmrc=f"registry={FIXTURE_MIRROR}\n",
            member_rel="packages/alpha",
            member_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        ("agy",),
    ),
    PinCase(
        "s5-agy-cwd-extglob-nested-sub-enforces-root-mirror",
        "S5-P1-1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "alpha" / "sub")},
        lambda r: (
            _setup_npm_workspace(
                r,
                workspaces=("packages/@(alpha|beta)",),
                root_npmrc=f"registry={FIXTURE_MIRROR}\n",
                member_rel="packages/alpha",
                member_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
            ),
            (r / "packages" / "alpha" / "sub").mkdir(parents=True, exist_ok=True),
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        ("agy",),
    ),
    PinCase(
        "s5-agy-cwd-member-local-exact-match-no-root-lock",
        "S5-P1-2",
        "playwright",
        lambda _c, r: {**_pw(["-y", PW_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_pw_lock(
            _setup_npm_workspace(
                r,
                workspaces=("packages/*",),
                root_npmrc=f"registry={FIXTURE_MIRROR}\n",
                member_rel="packages/alpha",
            )
        ),
        None,
        ("agy",),
    ),
    PinCase(
        "s5-agy-cwd-member-local-version-mismatch-refused",
        "S5-P1-2",
        "playwright",
        lambda _c, r: {
            **_pw(["-y", "@playwright/mcp@0.0.85"]),
            "cwd": str(r / "packages" / "alpha"),
        },
        lambda r: _setup_pw_lock(
            _setup_npm_workspace(
                r,
                workspaces=("packages/*",),
                root_npmrc=f"registry={NPM_OFFICIAL_REGISTRY}\n",
                member_rel="packages/alpha",
            )
        ),
        "no official release evidence for @playwright/mcp@0.0.85",
        ("agy",),
    ),
    # S6-P1 (AGY cwd): ordered run-script executable selection from launch_dir through root.
    PinCase(
        "s6-agy-cwd-dual-install-genuine-accepted",
        "S6-P1",
        "playwright",
        lambda _c, r: {**_pw(["-y", PW_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s6_workspace(r, root_pw=True, member_pw=True),
        None,
        ("agy",),
    ),
    PinCase(
        "s6-agy-cwd-root-086-shadowed-by-member-085-refused",
        "S6-P1",
        "playwright",
        lambda _c, r: {**_pw(["-y", PW_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s6_workspace(
            r,
            root_pw=True,
            member_inert_bin=("@playwright/mcp", "0.0.85", "playwright-mcp", "cli.js"),
        ),
        "first executable selected in npm's ordered search",
        ("agy",),
    ),
    PinCase(
        "s6-agy-cwd-nested-subdir-shadow-bin-refused",
        "S6-P1",
        "playwright",
        lambda _c, r: {**_pw(["-y", PW_EXACT]), "cwd": str(r / "packages" / "alpha" / "sub")},
        lambda r: (
            _setup_s6_workspace(
                r,
                root_pw=True,
                member_inert_bin=("@playwright/mcp", "0.0.85", "playwright-mcp", "cli.js"),
            ),
            (r / "packages" / "alpha" / "sub").mkdir(parents=True, exist_ok=True),
        ),
        "first executable selected in npm's ordered search",
        ("agy",),
    ),
    # S7-P1 (AGY cwd): pre-inventory libnpmexec selector short-circuits at localPrefix.
    PinCase(
        "s7-agy-cwd-workspace-root-local-bin-selector-refused",
        "S7-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s7_workspace(r, root_cdm=True, root_local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
        ("agy",),
    ),
    PinCase(
        "s7-agy-cwd-workspace-root-pkg-bin-selector-refused",
        "S7-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm(["-y", CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s7_workspace(r, root_pkg_bin_selector=CDM_EXACT),
        "project package.json bin",
        ("agy",),
    ),
    PinCase(
        "s7-agy-cwd-pw-scoped-local-bin-selector-refused",
        "S7-P1",
        "playwright",
        lambda _c, r: {**_pw(["-y", PW_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s7_workspace(r, root_local_bin_selector=PW_EXACT),
        "pre-inventory local bin",
        ("agy",),
    ),
    # S8-P1 (AGY cwd): member-level pre-inventory selector short-circuits in implicit workspaces.
    PinCase(
        "s8-agy-cwd-member-clean-fetch-accepted",
        "S8-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm([CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s8_member_workspace(r),
        None,
        ("agy",),
    ),
    PinCase(
        "s8-agy-cwd-member-local-bin-selector-refused",
        "S8-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm([CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s8_member_workspace(r, member_local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
        ("agy",),
    ),
    PinCase(
        "s8-agy-cwd-member-pkg-bin-selector-refused",
        "S8-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm([CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s8_member_workspace(r, member_pkg_bin_selector=CDM_EXACT),
        "project package.json bin",
        ("agy",),
    ),
    PinCase(
        "s8-agy-cwd-member-directories-bin-selector-refused",
        "S8-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm([CDM_EXACT]), "cwd": str(r / "packages" / "alpha")},
        lambda r: _setup_s8_member_workspace(r, member_directories_bin_selector=CDM_EXACT),
        "project package.json bin",
        ("agy",),
    ),
    PinCase(
        "s8-agy-cwd-nested-subdir-member-local-bin-selector-refused",
        "S8-P1",
        "chrome-devtools",
        lambda _c, r: {**_cdm([CDM_EXACT]), "cwd": str(r / "packages" / "alpha" / "sub")},
        lambda r: _setup_s8_member_workspace(
            r, member_local_bin_selector=CDM_EXACT, subdir_rel="sub"
        ),
        "pre-inventory local bin",
        ("agy",),
    ),
]


PIN_PARAMS = [
    pytest.param(project_file, case, id=f"{case.case_id}-{project_file}")
    for case in PIN_CASES
    for project_file in PROJECT_MCP_FILES
    if PROJECT_MCP_CLIENTS[project_file] in case.clients
]


@pytest.mark.parametrize(("project_file", "case"), PIN_PARAMS)
def test_adr0001_project_mcp_registration_pairs(
    tmp_path: Path, project_file: str, case: PinCase
) -> None:
    client = PROJECT_MCP_CLIENTS[project_file]
    case.setup(tmp_path)
    target = tmp_path / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"mcpServers": {case.name: case.descriptor(client, tmp_path)}}),
        encoding="utf-8",
    )
    violations = _project_mcp_registration_violations(tmp_path, releases=_fixture_releases())
    if case.expected is None:
        assert violations == [], (case.case_id, violations)
    else:
        expected = (case.expected,) if isinstance(case.expected, str) else case.expected
        assert len(violations) == len(expected), (case.case_id, violations)
        for want, got in zip(expected, violations, strict=True):
            assert want in got, (case.case_id, violations)
            assert got.startswith(f"{project_file}:{case.name}:"), violations


def test_adr0001_agy_cwd_selects_the_launch_directory(tmp_path: Path) -> None:
    """P1-2: AGY's cwd selects which npm project and relative executable the launch uses."""
    _setup_pw_lock(tmp_path)  # root: locked 0.0.86
    unlocked = tmp_path / "pkg-085"
    _setup_pw_lock(unlocked, lock=False)  # other directory: installed, no lock
    locked_sub = tmp_path / "pkg-locked"
    _setup_pw_lock(locked_sub)
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    _setup_pw_lock(outside)
    target = tmp_path / ".agents" / "mcp_config.json"
    target.parent.mkdir(parents=True, exist_ok=True)

    def check(desc: dict) -> list[str]:
        target.write_text(json.dumps({"mcpServers": {"playwright": desc}}), encoding="utf-8")
        return _project_mcp_registration_violations(tmp_path, releases=_fixture_releases())

    direct = _pw([], "node_modules/.bin/playwright-mcp")
    npx_no = _pw(["--no", "@playwright/mcp"])
    for desc in (direct, npx_no):
        assert check(desc) == []
        assert check({**desc, "cwd": str(locked_sub)}) == []
        cwd_unlocked = check({**desc, "cwd": str(unlocked)})
        assert len(cwd_unlocked) == 1 and "no package-lock.json" in cwd_unlocked[0], cwd_unlocked
        cwd_outside = check({**desc, "cwd": str(outside)})
        assert cwd_outside == [".agents/mcp_config.json:playwright:AGY cwd is outside the project"]
        relative = check({**desc, "cwd": "pkg-locked"})
        assert relative == [
            ".agents/mcp_config.json:playwright:relative AGY cwd is not modelled; refused"
        ]

    # Relative GitHub executable paths resolve from the same launch directory.
    _pin_executable(tmp_path)
    _pin_evidence(tmp_path, {"github": _gh_exe_evidence(tmp_path)})
    gh = {"command": "tools/github-mcp-server", "args": PIN_GH_STDIO}
    target.write_text(json.dumps({"mcpServers": {"github": gh}}), encoding="utf-8")
    assert _project_mcp_registration_violations(tmp_path, releases=_fixture_releases()) == []
    target.write_text(
        json.dumps({"mcpServers": {"github": {**gh, "cwd": str(locked_sub)}}}), encoding="utf-8"
    )
    moved = _project_mcp_registration_violations(tmp_path, releases=_fixture_releases())
    assert len(moved) == 1 and "does not exist" in moved[0], moved

    # Claude Code descriptors carry no modelled cwd: the field is refused, not ignored.
    claude = tmp_path / ".mcp.json"
    target.unlink()
    claude.write_text(
        json.dumps({"mcpServers": {"playwright": {**direct, "cwd": str(locked_sub)}}}),
        encoding="utf-8",
    )
    assert _project_mcp_registration_violations(tmp_path) == [
        ".mcp.json:playwright:cwd in .mcp.json is not modelled; refused"
    ]


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
def test_adr0001_project_mcp_isolation_failure_and_empty_project_stay_separate(
    tmp_path: Path, project_file: str
) -> None:
    # Empty project: no files, then an empty server map, both pass.
    assert _project_mcp_registration_violations(tmp_path) == []
    target = tmp_path / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    assert _project_mcp_registration_violations(tmp_path) == []
    # Pinned registrations without browser isolation fail only on isolation.
    for name, desc in (
        ("playwright", {"command": "npx", "args": ["@playwright/mcp@0.0.86"]}),
        (
            "chrome-devtools",
            {**_cdm(["chrome-devtools-mcp@1.15.0"]), "args": ["chrome-devtools-mcp@1.15.0"]},
        ),
    ):
        target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        found = _project_mcp_registration_violations(tmp_path)
        assert f"{project_file}:{name}:missing --isolated" in found, found
        assert all("lock" not in v and "version" not in v for v in found), found
    _setup_pw_lock(tmp_path)
    for command in ("node_modules/.bin/playwright-mcp", "./node_modules/.bin/playwright-mcp"):
        target.write_text(
            json.dumps({"mcpServers": {"project-example": {"command": command, "args": []}}}),
            encoding="utf-8",
        )
        assert _project_mcp_registration_violations(tmp_path) == [
            f"{project_file}:project-example:missing --isolated"
        ]
    # Attach and extension modes stay refused with a pinned release.
    target.write_text(
        json.dumps(
            {"mcpServers": {"playwright": _pw(["@playwright/mcp@0.0.86"], tail=["--extension"])}}
        ),
        encoding="utf-8",
    )
    assert _project_mcp_registration_violations(tmp_path) == [
        f"{project_file}:playwright:forbidden --extension"
    ]


def _offline_npm_env(tmp_path: Path) -> dict[str, str]:
    """npm in offline mode with a private cache and no user or global npmrc."""
    for rc in ("user-npmrc", "global-npmrc"):
        (tmp_path / rc).write_text("", encoding="utf-8")
    return {
        **os.environ,
        "npm_config_offline": "true",
        "npm_config_cache": str(tmp_path / "npm-cache"),
        "npm_config_userconfig": str(tmp_path / "user-npmrc"),
        "npm_config_globalconfig": str(tmp_path / "global-npmrc"),
        "npm_config_update_notifier": "false",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_loglevel": "http",
    }


@pytest.mark.skipif(NPM_BIN is None or NPX_BIN is None, reason="npm and npx are required")
def test_adr0001_project_mcp_npm_launcher_resolves_the_locked_package(tmp_path: Path) -> None:
    """Offline npm selects the locked install, runs drift under `npx --no`, and refuses fetches."""
    npm, npx = NPM_BIN, NPX_BIN
    assert npm is not None and npx is not None
    env = _offline_npm_env(tmp_path)

    def run(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv), cwd=root, env=env, capture_output=True, text=True, timeout=120, check=False
        )

    for package, bin_name, version, integrity, bins in (
        ("chrome-devtools-mcp", "chrome-devtools-mcp", "1.15.0", PIN_CDM_INTEGRITY, CDM_BINS),
        ("@playwright/mcp", "playwright-mcp", "0.0.86", PIN_PW_INTEGRITY, None),
    ):
        locked = tmp_path / f"locked-{bin_name}"
        _pin_npm_install(locked, package, bin_name, version, integrity, bins=bins)
        assert _npm_lock_violation(locked, package, bin_name) is None
        for other in set(bins or {}) - {bin_name}:
            # A second declared bin is a different command: npm resolves it separately.
            res = run(locked, str(locked / "node_modules" / ".bin" / other))
            assert res.stdout.strip() == f"{package}@{version} {other}", res
        for argv in (
            (npx, "--no", package),
            (npx, f"{package}@{version}"),
            (npm, "exec", "--no", "--", f"{package}@{version}"),
            (str(locked / "node_modules" / ".bin" / bin_name),),
            (f"node_modules/.bin/{bin_name}",),
            (f"./node_modules/.bin/{bin_name}",),
        ):
            res = run(locked, *argv)
            assert res.returncode == 0, (argv, res.stdout, res.stderr)
            assert res.stdout.strip() == f"{package}@{version}", (argv, res.stdout)
        assert run(locked, npm, "ls", "--json").returncode == 0

        # A declared bin outside the package directory still runs under `npx --no` and the
        # direct path; containment is enforced by the lock comparison, not by the launcher.
        outside = tmp_path / f"outside-{bin_name}"
        _pin_npm_install(
            outside, package, bin_name, version, integrity, bins={bin_name: "../escaped/cli.js"}
        )
        assert "resolves outside the installed package" in str(
            _npm_lock_violation(outside, package, bin_name)
        )
        escaped = run(outside, npx, "--no", package)
        assert escaped.returncode == 0 and escaped.stdout.strip() == f"{package}@{version}", escaped

        # Installed drift with no hidden lockfile: `npx --no` still runs it, so the launcher binds
        # nothing; the exact selector and `npm ls` refuse it offline; the lock comparison rejects.
        drift = tmp_path / f"drift-{bin_name}"
        _pin_npm_install(
            drift, package, bin_name, version, integrity, installed_version="0.0.1", bins=bins
        )
        (drift / "node_modules" / ".package-lock.json").unlink()
        assert _npm_lock_violation(drift, package, bin_name) is not None
        loose = run(drift, npx, "--no", package)
        assert loose.returncode == 0 and loose.stdout.strip() == f"{package}@0.0.1", loose
        exact = run(drift, npx, f"{package}@{version}")
        assert exact.returncode != 0 and "ENOTCACHED" in exact.stderr, exact.stderr
        assert run(drift, npm, "ls", "--json").returncode != 0

        # Unbound directory: offline npm refuses to fetch; the outcome names the offline cache.
        unbound = tmp_path / f"unbound-{bin_name}"
        unbound.mkdir()
        missing = run(unbound, npx, "--no", package)
        assert missing.returncode != 0, missing.stdout
        assert "ENOTCACHED" in missing.stderr and "only-if-cached" in missing.stderr
    # No request left the machine: npm logs every network fetch as "http fetch".
    logs = list((tmp_path / "npm-cache" / "_logs").glob("*.log"))
    assert logs and not any("http fetch" in p.read_text(encoding="utf-8") for p in logs)


@pytest.mark.skipif(NPX_BIN is None, reason="npx is required")
def test_adr0001_project_mcp_npm_fetch_origin_is_the_registry_npm_selects(tmp_path: Path) -> None:
    """S3-P1-3: for a fetched exact release, the rule accepts exactly the projects whose npm
    configuration selects the official registry. npm runs offline with an empty cache, empty
    user/global config and an empty global prefix, so it requests nothing and runs nothing; its
    ENOTCACHED error names the URL the project would fetch."""
    npx = NPX_BIN
    assert npx is not None
    base = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
    for rc in ("user-npmrc", "global-npmrc"):
        (tmp_path / rc).write_text("", encoding="utf-8")
    base |= {
        "HOME": str(tmp_path),
        "npm_config_offline": "true",
        "npm_config_cache": str(tmp_path / "npm-cache"),
        "npm_config_userconfig": str(tmp_path / "user-npmrc"),
        "npm_config_globalconfig": str(tmp_path / "global-npmrc"),
        "npm_config_prefix": str(tmp_path / "global-prefix"),
        "npm_config_update_notifier": "false",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_loglevel": "http",
    }
    official = NPM_OFFICIAL_REGISTRY
    cases = (
        ("official-default", _pw(["-y", PW_EXACT]), None, official),
        ("scoped-mirror", _pw(["-y", PW_EXACT]), f"@playwright:registry={LOCAL_MIRROR}\n", None),
        (
            "scoped-official-over-mirror",
            _pw(["-y", PW_EXACT]),
            f"registry={LOCAL_MIRROR}\n@playwright:registry={official}\n",
            official,
        ),
        (
            "env-mirror",
            {
                **_cdm(["-y", CDM_EXACT]),
                "env": {**PIN_CDM_ENV, "NPM_CONFIG_REGISTRY": LOCAL_MIRROR},
            },
            None,
            None,
        ),
        (
            "env-official",
            {**_cdm(["-y", CDM_EXACT]), "env": {**PIN_CDM_ENV, "npm_config_registry": official}},
            None,
            official,
        ),
        (
            "env-over-project",
            {**_pw(["-y", PW_EXACT]), "env": {"npm_config_registry": LOCAL_MIRROR}},
            f"registry={official}\n",
            None,
        ),
    )
    for label, desc, npmrc, accepted_origin in cases:
        root = tmp_path / label
        root.mkdir()
        if npmrc is not None:
            (root / ".npmrc").write_text(npmrc, encoding="utf-8")
        name = "playwright" if PW_EXACT in desc["args"] else "chrome-devtools"
        for project_file in PROJECT_MCP_FILES:
            target = root / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        found = _project_mcp_registration_violations(root)
        for project_file in PROJECT_MCP_FILES:
            mine = [v for v in found if v.startswith(f"{project_file}:")]
            if accepted_origin:
                assert mine == [], (label, mine)
            else:
                assert len(mine) == 1 and "selects another origin" in mine[0], (label, mine)
        res = subprocess.run(
            [npx, *desc["args"]],
            cwd=root,
            env={**base, **desc.get("env", {})},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert res.returncode != 0 and "ENOTCACHED" in res.stderr, (label, res.stderr)
        match = re.search(r"request to (\S+) failed", res.stderr)
        assert match, (label, res.stderr)
        requested = match.group(1)
        assert requested.startswith(official if accepted_origin else LOCAL_MIRROR), (
            label,
            requested,
        )
    logs = list((tmp_path / "npm-cache" / "_logs").glob("*.log"))
    assert logs and not any("http fetch" in p.read_text(encoding="utf-8") for p in logs)


@dataclass(frozen=True)
class NpmWorkspaceCase:
    case_id: str
    workspaces: object
    root_npmrc: str | None
    member_rel: str
    member_npmrc: str | None
    expected: str | None
    env_override: dict[str, str] | None = None


NPM_WORKSPACE_CASES: tuple[NpmWorkspaceCase, ...] = (
    NpmWorkspaceCase(
        "ws-member-root-mirror-member-official",
        ("packages/*",),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    NpmWorkspaceCase(
        "ws-member-root-official-member-mirror",
        ("packages/*",),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-root-official-hash-comment-member-mirror",
        ("packages/*",),
        f"registry={NPM_OFFICIAL_REGISTRY} # workspace official\n",
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-root-official-semicolon-comment-member-mirror",
        ("packages/*",),
        f"registry={NPM_OFFICIAL_REGISTRY} ; workspace official\n",
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-root-mirror-hash-comment-member-official",
        ("packages/*",),
        f"registry={FIXTURE_MIRROR} # {NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    NpmWorkspaceCase(
        "ws-member-root-absent-member-mirror",
        ("packages/*",),
        None,
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-root-cache-member-official",
        ("packages/*",),
        "cache=.npm-cache\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "project npm config sets cache, which changes how chrome-devtools-mcp is fetched",
    ),
    NpmWorkspaceCase(
        "ws-member-root-official-member-cache",
        ("packages/*",),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        "cache=.npm-cache\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-object-workspaces-root-mirror",
        {"packages": ["packages/*"]},
        f"registry={FIXTURE_MIRROR}\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    NpmWorkspaceCase(
        "ws-member-object-workspaces-root-official",
        {"packages": ["packages/*"]},
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-env-official-overrides-root-mirror",
        ("packages/*",),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/member",
        f"registry={FIXTURE_MIRROR}\n",
        None,
        {"npm_config_registry": NPM_OFFICIAL_REGISTRY},
    ),
    NpmWorkspaceCase(
        "ws-member-env-mirror-overrides-root-official",
        ("packages/*",),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        {"npm_config_registry": FIXTURE_MIRROR},
    ),
    NpmWorkspaceCase(
        "standalone-inside-nonws-parent-own-mirror",
        None,
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/standalone",
        f"registry={FIXTURE_MIRROR}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    NpmWorkspaceCase(
        "standalone-inside-nonws-parent-own-official",
        None,
        f"registry={FIXTURE_MIRROR}\n",
        "packages/standalone",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        None,
    ),
    NpmWorkspaceCase(
        "standalone-negated-from-workspace-own-mirror",
        ("packages/*", "!packages/standalone"),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/standalone",
        f"registry={FIXTURE_MIRROR}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
    ),
    NpmWorkspaceCase(
        "standalone-negated-from-workspace-own-official",
        ("packages/*", "!packages/standalone"),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/standalone",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        None,
    ),
    NpmWorkspaceCase(
        "standalone-hash-comment-official",
        None,
        f"registry={FIXTURE_MIRROR}\n",
        "packages/standalone",
        f"registry={NPM_OFFICIAL_REGISTRY} # standalone official\n",
        None,
    ),
    NpmWorkspaceCase(
        "standalone-semicolon-comment-official",
        None,
        f"registry={FIXTURE_MIRROR}\n",
        "packages/standalone",
        f"registry={NPM_OFFICIAL_REGISTRY} ; standalone official\n",
        None,
    ),
    NpmWorkspaceCase(
        "ws-member-invalid-root-workspaces",
        "packages/*",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/member",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "workspace root package.json has invalid workspaces declaration",
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c.case_id) for c in NPM_WORKSPACE_CASES])
def test_adr0001_project_mcp_npm_workspace_and_standalone_config_pairs(
    tmp_path: Path, project_file: str, case: NpmWorkspaceCase
) -> None:
    """S4-P1 & S4-P2: both client formats read npm's effective project config for workspace
    members and standalone projects, including inline # and ; comments."""
    member = _setup_npm_workspace(
        tmp_path / "repo",
        workspaces=case.workspaces,
        root_npmrc=case.root_npmrc,
        member_rel=case.member_rel,
        member_npmrc=case.member_npmrc,
    )
    desc = _cdm(["-y", CDM_EXACT])
    if case.env_override:
        desc = {**desc, "env": {**desc["env"], **case.env_override}}
    target = member / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"mcpServers": {"chrome-devtools": desc}}), encoding="utf-8")
    violations = _project_mcp_registration_violations(member, releases=_fixture_releases())
    if case.expected is None:
        assert violations == [], (case.case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case.case_id, project_file, violations)
        assert case.expected in violations[0], (case.case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:chrome-devtools:"), violations


@pytest.mark.skipif(NPM_BIN is None or NPX_BIN is None, reason="npm and npx are required")
def test_adr0001_project_mcp_npm_workspace_and_comment_selection_matches_native_npm(
    tmp_path: Path,
) -> None:
    """S4-P1 & S4-P2: native offline npm/npx selection matches the ordinary gate in both client
    files across workspace members, standalone projects and inline #/; comments."""
    npm, npx = NPM_BIN, NPX_BIN
    assert npm is not None and npx is not None
    base = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
    for rc in ("user-npmrc", "global-npmrc"):
        (tmp_path / rc).write_text("", encoding="utf-8")
    base |= {
        "HOME": str(tmp_path),
        "npm_config_offline": "true",
        "npm_config_userconfig": str(tmp_path / "user-npmrc"),
        "npm_config_globalconfig": str(tmp_path / "global-npmrc"),
        "npm_config_prefix": str(tmp_path / "global-prefix"),
        "npm_config_update_notifier": "false",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_loglevel": "http",
    }
    official = NPM_OFFICIAL_REGISTRY
    mirror = FIXTURE_MIRROR
    # Mirrors the eight preserved native npm 11.19.1 observations plus opposing mirror-comment
    # and workspace-excluded standalone controls.
    cases: tuple[tuple[str, object, str | None, str, str | None, str], ...] = (
        (
            "workspace-selects-root",
            ("packages/*",),
            f"registry={mirror}\n",
            "packages/member",
            f"registry={official}\n",
            mirror,
        ),
        (
            "workspace-selects-official-root",
            ("packages/*",),
            f"registry={official}\n",
            "packages/member",
            f"registry={mirror}\n",
            official,
        ),
        (
            "standalone-selects-own-registry",
            None,
            f"registry={official}\n",
            "packages/standalone",
            f"registry={mirror}\n",
            mirror,
        ),
        (
            "standalone-official-registry",
            None,
            f"registry={mirror}\n",
            "packages/standalone",
            f"registry={official}\n",
            official,
        ),
        (
            "standalone-hash-comment",
            None,
            f"registry={mirror}\n",
            "packages/standalone",
            f"registry={official} # official npm registry\n",
            official,
        ),
        (
            "standalone-semicolon-comment",
            None,
            f"registry={mirror}\n",
            "packages/standalone",
            f"registry={official} ; official npm registry\n",
            official,
        ),
        (
            "workspace-root-hash-comment",
            ("packages/*",),
            f"registry={official} # workspace root official\n",
            "packages/member",
            f"registry={mirror}\n",
            official,
        ),
        (
            "workspace-root-semicolon-comment",
            ("packages/*",),
            f"registry={official} ; workspace root official\n",
            "packages/member",
            f"registry={mirror}\n",
            official,
        ),
        (
            "workspace-root-mirror-hash-comment",
            ("packages/*",),
            f"registry={mirror} # {official}\n",
            "packages/member",
            f"registry={official}\n",
            mirror,
        ),
        (
            "standalone-excluded-from-workspace-official",
            ("packages/*", "!packages/standalone"),
            f"registry={mirror}\n",
            "packages/standalone",
            f"registry={official}\n",
            official,
        ),
    )
    desc = _cdm(["-y", CDM_EXACT])
    for label, workspaces, root_npmrc, member_rel, member_npmrc, expected_origin in cases:
        repo = tmp_path / label
        member = _setup_npm_workspace(
            repo,
            workspaces=workspaces,
            root_npmrc=root_npmrc,
            member_rel=member_rel,
            member_npmrc=member_npmrc,
        )
        # Ordinary gate with project file directly in the launch directory (both clients).
        for project_file in PROJECT_MCP_FILES:
            target = member / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps({"mcpServers": {"chrome-devtools": desc}}), encoding="utf-8"
            )
        found = _project_mcp_registration_violations(member)
        # Ordinary gate with AGY cwd from the enclosing repo root pointing to member.
        agy_root = repo / ".agents" / "mcp_config.json"
        agy_root.parent.mkdir(parents=True, exist_ok=True)
        agy_root.write_text(
            json.dumps({"mcpServers": {"chrome-devtools": {**desc, "cwd": str(member)}}}),
            encoding="utf-8",
        )
        found_agy_cwd = _project_mcp_registration_violations(repo)
        for project_file in PROJECT_MCP_FILES:
            mine = [v for v in found if v.startswith(f"{project_file}:")]
            if expected_origin == official:
                assert mine == [], (label, project_file, mine)
            else:
                assert len(mine) == 1 and "selects another origin" in mine[0], (
                    label,
                    project_file,
                    mine,
                )
        if expected_origin == official:
            assert found_agy_cwd == [], (label, found_agy_cwd)
        else:
            assert len(found_agy_cwd) == 1 and "selects another origin" in found_agy_cwd[0], (
                label,
                found_agy_cwd,
            )

        # Native offline observations (empty per-case cache): npm view and npx both select the
        # same origin and emit ENOTCACHED without any network request.
        cache_dir = tmp_path / f"cache-{label}"
        case_env = {**base, "npm_config_cache": str(cache_dir)}
        for argv in (
            [npm, "view", CDM_EXACT, "version", "--offline"],
            [npx, *desc["args"]],
        ):
            res = subprocess.run(
                argv,
                cwd=member,
                env={**case_env, **desc.get("env", {})},
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            assert res.returncode == 1 and "ENOTCACHED" in res.stderr, (label, argv, res.stderr)
            match = re.search(r"request to (\S+) failed", res.stderr)
            assert match, (label, argv, res.stderr)
            assert match.group(1).startswith(expected_origin), (label, argv, match.group(1))
        logs = list((cache_dir / "_logs").glob("*.log"))
        assert logs and not any("http fetch" in p.read_text(encoding="utf-8") for p in logs), label


# ---- Fifth Sentinel 516 review (9f8254f1): S5-P1-1 (workspace parity) & S5-P1-2 (local) -----
S5_GROUPED_WORKSPACE_CASES: tuple[tuple[str, object, str, str, str, str | None, bool], ...] = (
    (
        "s5-ws-explicit-list-ignores-member-cache",
        ("packages/alpha", "packages/beta"),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\ncache=.private-cache\n",
        None,
        False,
    ),
    (
        "s5-ws-extglob-at-group-ignores-member-cache",
        ("packages/@(alpha|beta)",),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\ncache=.private-cache\n",
        None,
        False,
    ),
    (
        "s5-ws-extglob-plus-group-enforces-root-mirror",
        ("packages/+(alpha|beta)",),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        False,
    ),
    (
        "s5-ws-nested-braces-enforces-root-mirror",
        ("packages/{alpha,{beta,gamma}}",),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        False,
    ),
    (
        "s5-ws-extglob-excluded-keeps-own-cache",
        ("packages/@(alpha|beta)", "!packages/alpha"),
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\ncache=.private-cache\n",
        "project npm config sets cache, which changes how chrome-devtools-mcp is fetched",
        False,
    ),
    (
        "s5-ws-extglob-excluded-keeps-own-official",
        ("packages/@(alpha|beta)", "!packages/alpha"),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        None,
        False,
    ),
    (
        "s5-ws-nested-subdir-of-extglob-member-enforces-root-mirror",
        ("packages/@(alpha|beta)",),
        f"registry={FIXTURE_MIRROR}\n",
        "packages/alpha",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        f"project npm registry={FIXTURE_MIRROR} selects another origin for chrome-devtools-mcp",
        True,
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c[0]) for c in S5_GROUPED_WORKSPACE_CASES])
def test_adr0001_project_mcp_npm_grouped_workspace_config_pairs(
    tmp_path: Path,
    project_file: str,
    case: tuple[str, object, str, str, str, str | None, bool],
) -> None:
    """S5-P1-1: equivalent npm workspace declarations (explicit, extglob, nested braces,
    exclusions, nested subdir) select the same project config as pinned npm 11.19.1."""
    case_id, workspaces, root_npmrc, member_rel, member_npmrc, expected, use_subdir = case
    repo = tmp_path / "repo"
    member = _setup_npm_workspace(
        repo,
        workspaces=workspaces,
        root_npmrc=root_npmrc,
        member_rel=member_rel,
        member_npmrc=member_npmrc,
    )
    # Create sibling package beta so grouped declarations match multiple real workspaces.
    sibling = repo / "packages" / "beta"
    sibling.mkdir(parents=True, exist_ok=True)
    (sibling / "package.json").write_text(
        json.dumps({"name": "fixture-beta", "version": "1.0.0"}), encoding="utf-8"
    )
    launch = member / "sub" if use_subdir else member
    launch.mkdir(parents=True, exist_ok=True)
    target = launch / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"mcpServers": {"chrome-devtools": _cdm(["-y", CDM_EXACT])}}),
        encoding="utf-8",
    )
    violations = _project_mcp_registration_violations(launch, releases=_fixture_releases())
    if expected is None:
        assert violations == [], (case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case_id, project_file, violations)
        assert expected in violations[0], (case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:chrome-devtools:"), violations


def _write_inert_metadata_pkg(
    parent_dir: Path,
    folder_pkg: str,
    *,
    declared_name: str,
    declared_version: str,
) -> None:
    """Write an inert metadata-only package directory (no executable payload)."""
    pkg_dir = parent_dir / "node_modules" / folder_pkg
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps({"name": declared_name, "version": declared_version}),
        encoding="utf-8",
    )


def _setup_pw_lock_name_mismatch(repo: Path, mem: Path) -> None:
    """Member lock + forged root hidden lockfile whose on-disk package.json names another pkg."""
    _setup_pw_lock(mem)
    (mem / "node_modules" / "@playwright" / "mcp" / "package.json").write_text(
        json.dumps(
            {
                "name": "inert-other-pkg",
                "version": "0.0.86",
                "main": "index.js",
                "bin": {"playwright-mcp": "cli.js"},
            }
        ),
        encoding="utf-8",
    )
    (repo / "node_modules").mkdir(exist_ok=True)
    ws_link = repo / "node_modules" / "fixture-alpha"
    ws_link.unlink(missing_ok=True)
    ws_link.symlink_to("../packages/alpha")
    hidden_root = repo / "node_modules" / ".package-lock.json"
    hidden_root.write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "node_modules/fixture-alpha": {"resolved": "packages/alpha", "link": True},
                    "packages/alpha": {"name": "fixture-alpha", "version": "1.0.0"},
                    "packages/alpha/node_modules/@playwright/mcp": {
                        "version": "0.0.86",
                        "resolved": "https://registry.npmjs.org/@playwright/mcp/-/mcp-0.0.86.tgz",
                        "integrity": PIN_PW_INTEGRITY,
                        "bin": {"playwright-mcp": "cli.js"},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    # Ensure Arborist's hidden-lockfile freshness check (assertNoNewer, 10ms window) is
    # deterministic regardless of filesystem mtime granularity or runner load.
    newer = time.time() + 2.0
    os.utime(hidden_root, (newer, newer))


S5_MEMBER_LOCAL_CASES: tuple[
    tuple[str, str, str, Callable[[Path, Path], None], str | None], ...
] = (
    (
        "s5-local-exact-match-member-lock-no-root-lock",
        PW_EXACT,
        f"registry={FIXTURE_MIRROR}\n",
        lambda _repo, mem: _setup_pw_lock(mem),
        None,
    ),
    (
        "s5-local-version-mismatch-unevidenced-selector",
        "@playwright/mcp@0.0.85",
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        lambda _repo, mem: _setup_pw_lock(mem),
        "no official release evidence for @playwright/mcp@0.0.85",
    ),
    (
        "s5-local-inert-version-mismatch-falls-through-mirror",
        PW_EXACT,
        f"registry={FIXTURE_MIRROR}\n",
        lambda _repo, mem: _write_inert_metadata_pkg(
            mem, "@playwright/mcp", declared_name="@playwright/mcp", declared_version="0.0.85"
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for @playwright/mcp",
    ),
    (
        "s5-local-inert-version-mismatch-falls-through-official",
        PW_EXACT,
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        lambda _repo, mem: _write_inert_metadata_pkg(
            mem, "@playwright/mcp", declared_name="@playwright/mcp", declared_version="0.0.85"
        ),
        None,
    ),
    (
        "s5-local-inert-package-name-mismatch-falls-through-mirror",
        PW_EXACT,
        f"registry={FIXTURE_MIRROR}\n",
        lambda _repo, mem: _write_inert_metadata_pkg(
            mem, "@playwright/mcp", declared_name="inert-other-pkg", declared_version="0.0.86"
        ),
        f"project npm registry={FIXTURE_MIRROR} selects another origin for @playwright/mcp",
    ),
    (
        "s5-local-forged-hidden-lock-name-mismatch-refused",
        PW_EXACT,
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        lambda repo, mem: _setup_pw_lock_name_mismatch(repo, mem),
        "installed package differs from the lock",
    ),
    (
        "s5-local-exact-match-unlocked-member-refused",
        PW_EXACT,
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        lambda _repo, mem: _setup_pw_lock(mem, lock=False),
        "no package-lock.json",
    ),
    (
        "s5-local-sibling-member-outside-module-path-refused",
        PW_EXACT,
        f"registry={NPM_OFFICIAL_REGISTRY}\n",
        lambda repo, _mem: _setup_pw_lock(repo / "packages" / "beta"),
        "outside the launch directory's module path",
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c[0]) for c in S5_MEMBER_LOCAL_CASES])
def test_adr0001_project_mcp_npm_member_local_selector_pairs(
    tmp_path: Path,
    project_file: str,
    case: tuple[str, str, str, Callable[[Path, Path], None], str | None],
) -> None:
    """S5-P1-2: member-local installs earn local credit only when Arborist selects a candidate
    matching both requested package name and exact version on the launch module path and its
    lock/integrity/bin checks pass; mismatches fall through to release and origin policy."""
    case_id, spec, root_npmrc, setup_fn, expected = case
    repo = tmp_path / "repo"
    member = _setup_npm_workspace(
        repo,
        workspaces=("packages/*",),
        root_npmrc=root_npmrc,
        member_rel="packages/alpha",
    )
    sibling = repo / "packages" / "beta"
    sibling.mkdir(parents=True, exist_ok=True)
    (sibling / "package.json").write_text(
        json.dumps({"name": "fixture-beta", "version": "1.0.0"}), encoding="utf-8"
    )
    target = member / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"mcpServers": {"playwright": _pw(["-y", spec])}}),
        encoding="utf-8",
    )
    setup_fn(repo, member)
    violations = _project_mcp_registration_violations(member, releases=_fixture_releases())
    if expected is None:
        assert violations == [], (case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case_id, project_file, violations)
        assert expected in violations[0], (case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:playwright:"), violations


@pytest.mark.skipif(NPM_BIN is None or NPX_BIN is None, reason="npm and npx are required")
def test_adr0001_project_mcp_npm_grouped_workspaces_and_member_local_match_native_npm(
    tmp_path: Path,
) -> None:
    """S5-P1-1 & S5-P1-2: compare equivalent grouped workspace declarations and member-local
    exact-match vs inert mismatch cases directly against pinned offline native npm/npx."""
    npm, npx = NPM_BIN, NPX_BIN
    assert npm is not None and npx is not None
    base = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
    for rc in ("user-npmrc", "global-npmrc"):
        (tmp_path / rc).write_text("", encoding="utf-8")
    base |= {
        "HOME": str(tmp_path),
        "npm_config_offline": "true",
        "npm_config_userconfig": str(tmp_path / "user-npmrc"),
        "npm_config_globalconfig": str(tmp_path / "global-npmrc"),
        "npm_config_prefix": str(tmp_path / "global-prefix"),
        "npm_config_update_notifier": "false",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_loglevel": "http",
    }
    official = NPM_OFFICIAL_REGISTRY
    mirror = FIXTURE_MIRROR

    # Part A (S5-P1-1): explicit list, extglob groupings, nested braces, excluded, standalone.
    prefix_cases: tuple[tuple[str, object, bool], ...] = (
        ("explicit-list", ("packages/alpha", "packages/beta"), True),
        ("extglob-at", ("packages/@(alpha|beta)",), True),
        ("extglob-plus", ("packages/+(alpha|beta)",), True),
        ("nested-braces", ("packages/{alpha,{beta,gamma}}",), True),
        ("excluded-extglob", ("packages/@(alpha|beta)", "!packages/alpha"), False),
        ("standalone", None, False),
    )
    desc_cdm = _cdm(["-y", CDM_EXACT])
    for label, workspaces, expects_root in prefix_cases:
        repo = tmp_path / f"p1-{label}"
        member = _setup_npm_workspace(
            repo,
            workspaces=workspaces,
            root_npmrc=f"registry={official}\n",
            member_rel="packages/alpha",
            member_npmrc=f"registry={official}\ncache=.private-cache\n",
        )
        sibling = repo / "packages" / "beta"
        sibling.mkdir(parents=True, exist_ok=True)
        (sibling / "package.json").write_text(
            json.dumps({"name": "fixture-beta", "version": "1.0.0"}), encoding="utf-8"
        )
        # Native npm prefix must match our gate's workspace/standalone selection.
        pref = subprocess.run(
            [npm, "prefix"], cwd=member, env=base, capture_output=True, text=True, timeout=60
        )
        assert pref.returncode == 0, (label, pref.stderr)
        expected_prefix = repo.resolve() if expects_root else member.resolve()
        assert Path(pref.stdout.strip()).resolve() == expected_prefix, (label, pref.stdout)

        for project_file in PROJECT_MCP_FILES:
            target = member / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps({"mcpServers": {"chrome-devtools": desc_cdm}}), encoding="utf-8"
            )
        found = _project_mcp_registration_violations(member)
        agy_root = repo / ".agents" / "mcp_config.json"
        agy_root.parent.mkdir(parents=True, exist_ok=True)
        agy_root.write_text(
            json.dumps({"mcpServers": {"chrome-devtools": {**desc_cdm, "cwd": str(member)}}}),
            encoding="utf-8",
        )
        found_agy_cwd = _project_mcp_registration_violations(repo)
        if expects_root:
            assert found == [] and found_agy_cwd == [], (label, found, found_agy_cwd)
        else:
            for project_file in PROJECT_MCP_FILES:
                mine = [v for v in found if v.startswith(f"{project_file}:")]
                assert len(mine) == 1 and "project npm config sets cache" in mine[0], (label, mine)
            assert (
                len(found_agy_cwd) == 1 and "project npm config sets cache" in found_agy_cwd[0]
            ), (label, found_agy_cwd)

    # Part B (S5-P1-2): genuine member-local exact match vs inert version/name mismatches.
    # 1. Genuine exact match (member lock, no root lock, mirror root): npx runs locally.
    repo_ok = tmp_path / "p2-exact"
    mem_ok = _setup_npm_workspace(
        repo_ok,
        workspaces=("packages/*",),
        root_npmrc=f"registry={mirror}\n",
        member_rel="packages/alpha",
    )
    _setup_pw_lock(mem_ok)
    cache_ok = tmp_path / "cache-p2-exact"
    res_ok = subprocess.run(
        [npx, "-y", PW_EXACT],
        cwd=mem_ok,
        env={**base, "npm_config_cache": str(cache_ok)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert res_ok.returncode == 0 and res_ok.stdout.strip() == PW_EXACT, (
        res_ok.returncode,
        res_ok.stdout,
        res_ok.stderr,
    )
    for project_file in PROJECT_MCP_FILES:
        target = mem_ok / project_file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"mcpServers": {"playwright": _pw(["-y", PW_EXACT])}}), encoding="utf-8"
        )
    assert _project_mcp_registration_violations(mem_ok) == []

    # 2. Version mismatch & package-name mismatch: npx falls through to mirror fetch (ENOTCACHED),
    #    zero HTTP requests, and gate refuses in both clients and AGY cwd.
    mismatch_specs = (
        (
            "p2-version-mismatch-085",
            "@playwright/mcp@0.0.85",
            lambda m: _setup_pw_lock(m),
            "no official release evidence for @playwright/mcp@0.0.85",
        ),
        (
            "p2-inert-version-mismatch-086",
            PW_EXACT,
            lambda m: _write_inert_metadata_pkg(
                m, "@playwright/mcp", declared_name="@playwright/mcp", declared_version="0.0.85"
            ),
            f"project npm registry={mirror} selects another origin for @playwright/mcp",
        ),
        (
            "p2-inert-name-mismatch-086",
            PW_EXACT,
            lambda m: _write_inert_metadata_pkg(
                m, "@playwright/mcp", declared_name="inert-other-pkg", declared_version="0.0.86"
            ),
            f"project npm registry={mirror} selects another origin for @playwright/mcp",
        ),
    )
    for label, spec, setup_mem, expected_err in mismatch_specs:
        repo_m = tmp_path / label
        mem_m = _setup_npm_workspace(
            repo_m,
            workspaces=("packages/*",),
            root_npmrc=f"registry={mirror}\n",
            member_rel="packages/alpha",
        )
        setup_mem(mem_m)
        cache_m = tmp_path / f"cache-{label}"
        res_m = subprocess.run(
            [npx, "-y", spec],
            cwd=mem_m,
            env={**base, "npm_config_cache": str(cache_m)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert res_m.returncode == 1 and "ENOTCACHED" in res_m.stderr, (label, res_m.stderr)
        match = re.search(r"request to (\S+) failed", res_m.stderr)
        assert match and match.group(1).startswith(mirror), (label, res_m.stderr)
        logs = list((cache_m / "_logs").glob("*.log"))
        assert logs and not any("http fetch" in p.read_text(encoding="utf-8") for p in logs), label

        desc_m = _pw(["-y", spec])
        for project_file in PROJECT_MCP_FILES:
            target = mem_m / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {"playwright": desc_m}}), encoding="utf-8")
        found_m = _project_mcp_registration_violations(mem_m)
        for project_file in PROJECT_MCP_FILES:
            mine = [v for v in found_m if v.startswith(f"{project_file}:")]
            assert len(mine) == 1 and expected_err in mine[0], (label, project_file, mine)
        agy_m = repo_m / ".agents" / "mcp_config.json"
        agy_m.parent.mkdir(parents=True, exist_ok=True)
        agy_m.write_text(
            json.dumps({"mcpServers": {"playwright": {**desc_m, "cwd": str(mem_m)}}}),
            encoding="utf-8",
        )
        found_agy_m = _project_mcp_registration_violations(repo_m)
        assert len(found_agy_m) == 1 and expected_err in found_agy_m[0], (label, found_agy_m)


# ---- Sixth Sentinel 516 review (e1d5c5ed): S6-P1 (ordered executable selection binding) -----
def _write_inert_bin_pkg(
    parent_dir: Path,
    pkg_name: str,
    version: str,
    bin_name: str,
    rel_target: str,
    *,
    executable: bool = True,
) -> Path:
    """Create a harmless, never-executed inert package + .bin symlink for path-identity checks."""
    pkg_dir = parent_dir / "node_modules" / pkg_name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps({"name": pkg_name, "version": version, "bin": {bin_name: rel_target}}),
        encoding="utf-8",
    )
    target = pkg_dir / rel_target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "#!/bin/sh\n# inert data-only fixture; never executed\nexit 99\n", encoding="utf-8"
    )
    target.chmod(0o755 if executable else 0o644)
    bin_dir = parent_dir / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / bin_name
    link.unlink(missing_ok=True)
    link.symlink_to(os.path.relpath(target, bin_dir))
    return target.resolve()


def _setup_ws_root_lock(repo: Path, setup_lock: Callable[[Path], None]) -> None:
    """Install a genuine locked package at workspace root while preserving workspaces."""
    ws_doc = json.loads((repo / "package.json").read_text(encoding="utf-8"))
    setup_lock(repo)
    installed_root = json.loads((repo / "package.json").read_text(encoding="utf-8"))
    installed_root["workspaces"] = ws_doc["workspaces"]
    (repo / "package.json").write_text(json.dumps(installed_root), encoding="utf-8")


def _setup_s6_workspace(
    repo: Path,
    *,
    root_pw: bool = False,
    member_pw: bool = False,
    root_cdm: bool = False,
    member_cdm: bool = False,
    member_inert_bin: tuple[str, str, str, str] | None = None,
    member_unattributed_bin: tuple[str, bool] | None = None,
    member_pkg_bin_shadow: str | None = None,
) -> Path:
    """Build a disposable workspace for S6-P1 ordered executable-selection tests."""
    member = _setup_npm_workspace(
        repo,
        workspaces=("packages/*",),
        root_npmrc=f"registry={FIXTURE_MIRROR}\n",
        member_rel="packages/alpha",
    )
    if root_pw:
        _setup_ws_root_lock(repo, _setup_pw_lock)
    if root_cdm:
        _setup_ws_root_lock(repo, _setup_cdm_lock)
    if member_pw:
        _setup_pw_lock(member)
    if member_cdm:
        _setup_cdm_lock(member)
    if member_inert_bin is not None:
        pkg_name, version, bin_name, rel_target = member_inert_bin
        _write_inert_bin_pkg(member, pkg_name, version, bin_name, rel_target)
    if member_unattributed_bin is not None:
        bin_name, is_exec = member_unattributed_bin
        bin_dir = member / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        shadow = bin_dir / bin_name
        shadow.write_text(
            "#!/bin/sh\n# inert unattributed fixture; never executed\nexit 99\n", encoding="utf-8"
        )
        shadow.chmod(0o755 if is_exec else 0o644)
    if member_pkg_bin_shadow is not None:
        pkg_doc = json.loads((member / "package.json").read_text(encoding="utf-8"))
        pkg_doc["bin"] = {member_pkg_bin_shadow: "./shadow.js"}
        (member / "package.json").write_text(json.dumps(pkg_doc), encoding="utf-8")
    return member


S6_ORDERED_BIN_CASES: tuple[tuple[str, str, dict, Callable[[Path], Path], str | None], ...] = (
    (
        "s6-pw-root-only-genuine-selected",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(r, root_pw=True),
        None,
    ),
    (
        "s6-pw-member-only-genuine-selected",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(r, member_pw=True),
        None,
    ),
    (
        "s6-pw-dual-install-genuine-member-wins",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(r, root_pw=True, member_pw=True),
        None,
    ),
    (
        "s6-cdm-dual-install-genuine-member-wins",
        "chrome-devtools",
        _cdm(["-y", CDM_EXACT]),
        lambda r: _setup_s6_workspace(r, root_cdm=True, member_cdm=True),
        None,
    ),
    (
        "s6-pw-root-086-shadowed-by-member-085-bin",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(
            r,
            root_pw=True,
            member_inert_bin=("@playwright/mcp", "0.0.85", "playwright-mcp", "cli.js"),
        ),
        "first executable selected in npm's ordered search",
    ),
    (
        "s6-cdm-root-1150-shadowed-by-member-other-pkg-bin",
        "chrome-devtools",
        _cdm(["-y", CDM_EXACT]),
        lambda r: _setup_s6_workspace(
            r,
            root_cdm=True,
            member_inert_bin=("inert-other-pkg", "1.0.0", "chrome-devtools-mcp", "bin/shadow.js"),
        ),
        "first executable selected in npm's ordered search",
    ),
    (
        "s6-pw-root-086-shadowed-by-unattributed-member-file",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(
            r, root_pw=True, member_unattributed_bin=("playwright-mcp", True)
        ),
        "first executable selected in npm's ordered search",
    ),
    (
        "s6-pw-root-086-shadowed-by-ambiguous-nonexec-member-entry",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s6_workspace(
            r, root_pw=True, member_unattributed_bin=("playwright-mcp", False)
        ),
        "ambiguous or not executable",
    ),
    (
        "s6-pw-npx-no-root-086-shadowed-by-member-085-bin",
        "playwright",
        _pw(["--no", "@playwright/mcp"]),
        lambda r: _setup_s6_workspace(
            r,
            root_pw=True,
            member_inert_bin=("@playwright/mcp", "0.0.85", "playwright-mcp", "cli.js"),
        ),
        "no package-lock.json",
    ),
    (
        "s6-cdm-npx-no-shadowed-by-project-package-bin",
        "chrome-devtools",
        _cdm(["--no", "chrome-devtools-mcp"]),
        lambda r: _setup_s6_workspace(
            r, root_cdm=True, member_pkg_bin_shadow="chrome-devtools-mcp"
        ),
        "project package.json declares chrome-devtools-mcp, shadowing the locked release",
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c[0]) for c in S6_ORDERED_BIN_CASES])
def test_adr0001_project_mcp_npm_ordered_executable_selection_pairs(
    tmp_path: Path,
    project_file: str,
    case: tuple[str, str, dict, Callable[[Path], Path], str | None],
) -> None:
    """S6-P1: bind the first executable selected in npm's ordered run-script search path to
    the validated declared server bin for both .mcp.json and .agents/mcp_config.json."""
    case_id, name, desc, setup_fn, expected = case
    member = setup_fn(tmp_path / "repo")
    target = member / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
    violations = _project_mcp_registration_violations(member, releases=_fixture_releases())
    if expected is None:
        assert violations == [], (case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case_id, project_file, violations)
        assert expected in violations[0], (case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:{name}:"), violations


@pytest.mark.skipif(NPM_BIN is None or NODE_BIN is None, reason="npm and node are required")
def test_adr0001_project_mcp_npm_ordered_executable_path_identity_matches_npm(
    tmp_path: Path,
) -> None:
    """S6-P1: harmless offline path/identity observation comparing pinned npm's
    @npmcli/run-script/lib/set-path.js selection with the ordinary gate across both clients
    and AGY cwd without executing any unattributed program."""
    cases = (
        (
            "root-only-pw",
            "playwright",
            "playwright-mcp",
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s6_workspace(r, root_pw=True),
            lambda r, _m: (r / "node_modules" / "@playwright" / "mcp" / "cli.js").resolve(),
            True,
        ),
        (
            "member-only-pw",
            "playwright",
            "playwright-mcp",
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s6_workspace(r, member_pw=True),
            lambda _r, m: (m / "node_modules" / "@playwright" / "mcp" / "cli.js").resolve(),
            True,
        ),
        (
            "dual-genuine-pw",
            "playwright",
            "playwright-mcp",
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s6_workspace(r, root_pw=True, member_pw=True),
            lambda _r, m: (m / "node_modules" / "@playwright" / "mcp" / "cli.js").resolve(),
            True,
        ),
        (
            "dual-genuine-cdm",
            "chrome-devtools",
            "chrome-devtools-mcp",
            _cdm(["-y", CDM_EXACT]),
            lambda r: _setup_s6_workspace(r, root_cdm=True, member_cdm=True),
            lambda _r, m: (
                m / "node_modules" / "chrome-devtools-mcp" / CDM_BINS["chrome-devtools-mcp"]
            ).resolve(),
            True,
        ),
        (
            "root-086-member-085-shadow",
            "playwright",
            "playwright-mcp",
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s6_workspace(
                r,
                root_pw=True,
                member_inert_bin=("@playwright/mcp", "0.0.85", "playwright-mcp", "cli.js"),
            ),
            lambda _r, m: (m / "node_modules" / "@playwright" / "mcp" / "cli.js").resolve(),
            False,
        ),
        (
            "root-1150-member-other-shadow",
            "chrome-devtools",
            "chrome-devtools-mcp",
            _cdm(["-y", CDM_EXACT]),
            lambda r: _setup_s6_workspace(
                r,
                root_cdm=True,
                member_inert_bin=(
                    "inert-other-pkg",
                    "1.0.0",
                    "chrome-devtools-mcp",
                    "bin/shadow.js",
                ),
            ),
            lambda _r, m: (m / "node_modules" / "inert-other-pkg" / "bin" / "shadow.js").resolve(),
            False,
        ),
    )
    for label, name, bin_name, desc, setup_fn, expected_winner_fn, should_accept in cases:
        repo = tmp_path / label
        member = setup_fn(repo)
        selected, sel_err = _npm_first_selected_executable(member, bin_name)
        assert sel_err is None and selected.get("found") and selected.get("executable"), (
            label,
            selected,
            sel_err,
        )
        assert Path(selected["target"]) == expected_winner_fn(repo, member), (label, selected)

        for project_file in PROJECT_MCP_FILES:
            target = member / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        found = _project_mcp_registration_violations(member)

        agy_root = repo / ".agents" / "mcp_config.json"
        agy_root.parent.mkdir(parents=True, exist_ok=True)
        agy_root.write_text(
            json.dumps({"mcpServers": {name: {**desc, "cwd": str(member)}}}), encoding="utf-8"
        )
        found_agy_cwd = _project_mcp_registration_violations(repo)

        if should_accept:
            assert found == [] and found_agy_cwd == [], (label, found, found_agy_cwd)
        else:
            for project_file in PROJECT_MCP_FILES:
                mine = [v for v in found if v.startswith(f"{project_file}:{name}:")]
                assert (
                    len(mine) == 1
                    and "first executable selected in npm's ordered search" in mine[0]
                ), (
                    label,
                    project_file,
                    mine,
                )
            assert (
                len(found_agy_cwd) == 1
                and "first executable selected in npm's ordered search" in found_agy_cwd[0]
            ), (label, found_agy_cwd)


def _write_inert_selector_file(path: Path) -> Path:
    """Write a harmless inert placeholder file for offline selector-ownership tests (never run)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n# inert fixture; never executed\nexit 99\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _setup_s7_project(
    root: Path,
    *,
    locked_cdm: bool = False,
    locked_pw: bool = False,
    local_bin_selector: str | None = None,
    cwd_relative_selector: str | None = None,
    pkg_bin_selector: str | None = None,
    directories_bin_selector: str | None = None,
) -> Path:
    """Build a disposable project for S7-P1 pre-inventory selector-ownership tests."""
    root.mkdir(parents=True, exist_ok=True)
    if locked_cdm:
        _setup_cdm_lock(root)
    if locked_pw:
        _setup_pw_lock(root)
    pkg_path = root / "package.json"
    pkg_doc: dict[str, Any] = (
        json.loads(pkg_path.read_text(encoding="utf-8"))
        if pkg_path.is_file()
        else {"name": "s7-fixture", "version": "1.0.0"}
    )
    if pkg_bin_selector is not None:
        _write_inert_selector_file(root / "inert.sh")
        pkg_doc["bin"] = {pkg_bin_selector: "./inert.sh"}
    if directories_bin_selector is not None:
        _write_inert_selector_file(root / "scripts" / directories_bin_selector)
        pkg_doc["directories"] = {"bin": "scripts"}
    pkg_path.write_text(json.dumps(pkg_doc), encoding="utf-8")
    if local_bin_selector is not None:
        _write_inert_selector_file(root / "node_modules" / ".bin" / local_bin_selector)
    if cwd_relative_selector is not None:
        _write_inert_selector_file(root / cwd_relative_selector)
    return root


def _setup_s7_workspace(
    repo: Path,
    *,
    root_cdm: bool = False,
    root_local_bin_selector: str | None = None,
    root_pkg_bin_selector: str | None = None,
) -> Path:
    """Build a workspace whose root plants a pre-inventory selector short-circuit."""
    member = _setup_npm_workspace(
        repo,
        workspaces=("packages/*",),
        member_rel="packages/alpha",
    )
    if root_cdm:
        _setup_ws_root_lock(repo, _setup_cdm_lock)
    if root_local_bin_selector is not None:
        _write_inert_selector_file(repo / "node_modules" / ".bin" / root_local_bin_selector)
    if root_pkg_bin_selector is not None:
        _write_inert_selector_file(repo / "inert.sh")
        root_pkg = json.loads((repo / "package.json").read_text(encoding="utf-8"))
        root_pkg["bin"] = {root_pkg_bin_selector: "./inert.sh"}
        (repo / "package.json").write_text(json.dumps(root_pkg), encoding="utf-8")
    return member


S7_OWNERSHIP_CASES: tuple[tuple[str, str, dict, Callable[[Path], Path], str | None], ...] = (
    (
        "s7-cdm-absent-plant-genuine-fetch-accepted",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r),
        None,
    ),
    (
        "s7-cdm-genuine-locked-install-accepted",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, locked_cdm=True),
        None,
    ),
    (
        "s7-cdm-local-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s7-cdm-pkg-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, pkg_bin_selector=CDM_EXACT),
        "project package.json bin",
    ),
    (
        "s7-cdm-pkg-directories-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, directories_bin_selector=CDM_EXACT),
        "project package.json bin",
    ),
    (
        "s7-cdm-genuine-install-plus-local-bin-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, locked_cdm=True, local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s7-cdm-genuine-install-plus-pkg-bin-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s7_project(r, locked_cdm=True, pkg_bin_selector=CDM_EXACT),
        "project package.json bin",
    ),
    (
        "s7-pw-local-bin-scoped-exact-selector-refused",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s7_project(r, local_bin_selector=PW_EXACT, cwd_relative_selector=PW_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s7-pw-scoped-pkg-bin-normalized-away-accepted",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s7_project(r, pkg_bin_selector=PW_EXACT),
        None,
    ),
    (
        "s7-pw-npx-no-local-bin-scoped-selector-refused",
        "playwright",
        _pw(["--no", "@playwright/mcp"]),
        lambda r: _setup_s7_project(
            r,
            locked_pw=True,
            local_bin_selector="@playwright/mcp",
            cwd_relative_selector="@playwright/mcp",
        ),
        "pre-inventory local bin",
    ),
    (
        "s7-cdm-npm-exec-local-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm(["exec", "--yes", "--", CDM_EXACT], command="npm"),
        lambda r: _setup_s7_project(r, local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s7-cdm-absent-pin-refused",
        "chrome-devtools",
        _cdm(["chrome-devtools-mcp"]),
        lambda r: _setup_s7_project(r, locked_cdm=True),
        "version omitted",
    ),
    (
        "s7-cdm-absent-lock-npx-no-refused",
        "chrome-devtools",
        _cdm(["--no", "chrome-devtools-mcp"]),
        lambda r: _setup_s7_project(r),
        "no package-lock.json",
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c[0]) for c in S7_OWNERSHIP_CASES])
def test_adr0001_project_mcp_npm_pre_inventory_ownership_pairs(
    tmp_path: Path,
    project_file: str,
    case: tuple[str, str, dict, Callable[[Path], Path], str | None],
) -> None:
    """S7-P1: refuse libnpmexec pre-inventory selector short-circuits and preserve exact-release
    positives/controls across both .mcp.json and .agents/mcp_config.json."""
    case_id, name, desc, setup_fn, expected = case
    proj = setup_fn(tmp_path / "proj")
    target = proj / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
    violations = _project_mcp_registration_violations(proj, releases=_fixture_releases())
    if expected is None:
        assert violations == [], (case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case_id, project_file, violations)
        assert expected in violations[0], (case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:{name}:"), violations


@pytest.mark.skipif(NPM_BIN is None or NODE_BIN is None, reason="npm and node are required")
def test_adr0001_project_mcp_npm_pre_inventory_ownership_matches_npm(
    tmp_path: Path,
) -> None:
    """S7-P1: offline observation asserting which effective executable pinned libnpmexec covers
    (genuine in-package bin vs pre-inventory selector short-circuit) across .mcp.json,
    .agents/mcp_config.json, and AGY cwd without executing any unverified executable."""
    # 1. Genuine locked exact-release installs: no pre-inventory short-circuit, ordered executable
    #    binds directly to the verified in-package server bin.
    genuine_cases = (
        (
            "genuine-cdm",
            "chrome-devtools",
            CDM_EXACT,
            "chrome-devtools-mcp",
            _cdm([CDM_EXACT]),
            lambda r: _setup_s7_project(r, locked_cdm=True),
            lambda r: (
                r / "node_modules" / "chrome-devtools-mcp" / CDM_BINS["chrome-devtools-mcp"]
            ).resolve(),
        ),
        (
            "genuine-pw",
            "playwright",
            PW_EXACT,
            "playwright-mcp",
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s7_project(r, locked_pw=True),
            lambda r: (r / "node_modules" / "@playwright" / "mcp" / "cli.js").resolve(),
        ),
    )
    for label, name, selector, bin_name, desc, setup_fn, expected_bin_fn in genuine_cases:
        proj = setup_fn(tmp_path / label)
        sc, sc_err = _npm_pre_inventory_short_circuit(proj, proj, selector, force_npm=True)
        assert sc_err is None and not sc.get("found"), (label, sc, sc_err)
        sel, sel_err = _npm_first_selected_executable(proj, bin_name)
        assert sel_err is None and sel.get("found") and sel.get("executable"), (label, sel, sel_err)
        assert Path(sel["target"]) == expected_bin_fn(proj), (label, sel)
        for project_file in PROJECT_MCP_FILES:
            target = proj / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        assert _project_mcp_registration_violations(proj) == [], label

    # 2. Pre-inventory short-circuit plants: assert exact planted file identified by pinned
    #    libnpmexec helpers and refused with matching reason in both clients and AGY cwd.
    shadow_cases = (
        (
            "shadow-cdm-local-bin",
            "chrome-devtools",
            CDM_EXACT,
            _cdm([CDM_EXACT]),
            lambda r: _setup_s7_workspace(r, root_cdm=True, root_local_bin_selector=CDM_EXACT),
            "local_bin_selector",
            lambda r: (r / "node_modules" / ".bin" / CDM_EXACT).resolve(),
            "pre-inventory local bin",
        ),
        (
            "shadow-cdm-pkg-bin",
            "chrome-devtools",
            CDM_EXACT,
            _cdm([CDM_EXACT]),
            lambda r: _setup_s7_workspace(r, root_cdm=True, root_pkg_bin_selector=CDM_EXACT),
            "pkg_bin",
            lambda r: (r / "inert.sh").resolve(),
            "project package.json bin",
        ),
        (
            "shadow-pw-scoped-local-bin",
            "playwright",
            PW_EXACT,
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s7_workspace(r, root_local_bin_selector=PW_EXACT),
            "local_bin_selector",
            lambda r: (r / "node_modules" / ".bin" / PW_EXACT).resolve(),
            "pre-inventory local bin",
        ),
    )
    for (
        label,
        name,
        selector,
        desc,
        setup_fn,
        expected_kind,
        expected_planted_fn,
        expected_reason,
    ) in shadow_cases:
        repo = tmp_path / label
        member = setup_fn(repo)
        sc, sc_err = _npm_pre_inventory_short_circuit(member, repo, selector, force_npm=True)
        assert sc_err is None and sc.get("found") and sc.get("kind") == expected_kind, (
            label,
            sc,
            sc_err,
        )
        assert Path(sc["target"]) == expected_planted_fn(repo), (label, sc)
        for project_file in PROJECT_MCP_FILES:
            target = member / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        found = _project_mcp_registration_violations(member)
        for project_file in PROJECT_MCP_FILES:
            mine = [v for v in found if v.startswith(f"{project_file}:{name}:")]
            assert len(mine) == 1 and expected_reason in mine[0], (label, project_file, mine)
        agy_root = repo / ".agents" / "mcp_config.json"
        agy_root.parent.mkdir(parents=True, exist_ok=True)
        agy_root.write_text(
            json.dumps({"mcpServers": {name: {**desc, "cwd": str(member)}}}), encoding="utf-8"
        )
        found_agy_cwd = _project_mcp_registration_violations(repo)
        assert len(found_agy_cwd) == 1 and expected_reason in found_agy_cwd[0], (
            label,
            found_agy_cwd,
        )


def _write_inert_data_file(path: Path) -> Path:
    """Write a non-executable mode-0644 inert data fixture (never executed)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("inert data fixture; never executed\n", encoding="utf-8")
    path.chmod(0o644)
    return path


def _setup_s8_member_workspace(
    repo: Path,
    *,
    root_cdm: bool = False,
    member_cdm: bool = False,
    member_pw: bool = False,
    member_local_bin_selector: str | None = None,
    member_cwd_relative_selector: str | None = None,
    member_pkg_bin_selector: str | None = None,
    member_directories_bin_selector: str | None = None,
    subdir_rel: str | None = None,
) -> Path:
    """Build a workspace with member-level pre-inventory selector fixtures (inert, never run)."""
    member = _setup_npm_workspace(
        repo,
        workspaces=("packages/*",),
        member_rel="packages/alpha",
    )
    if root_cdm:
        _setup_ws_root_lock(repo, _setup_cdm_lock)
    if member_cdm:
        _setup_cdm_lock(member)
    if member_pw:
        _setup_pw_lock(member)
    if member_pkg_bin_selector is not None or member_directories_bin_selector is not None:
        member_pkg_path = member / "package.json"
        member_pkg: dict[str, Any] = json.loads(member_pkg_path.read_text(encoding="utf-8"))
        if member_pkg_bin_selector is not None:
            _write_inert_data_file(member / "inert-member.sh")
            member_pkg["bin"] = {member_pkg_bin_selector: "./inert-member.sh"}
        if member_directories_bin_selector is not None:
            _write_inert_data_file(member / "scripts" / member_directories_bin_selector)
            member_pkg["directories"] = {"bin": "scripts"}
        member_pkg_path.write_text(json.dumps(member_pkg), encoding="utf-8")
    if member_local_bin_selector is not None:
        _write_inert_data_file(member / "node_modules" / ".bin" / member_local_bin_selector)
    if member_cwd_relative_selector is not None:
        _write_inert_data_file(member / member_cwd_relative_selector)
    if subdir_rel is not None:
        (member / subdir_rel).mkdir(parents=True, exist_ok=True)
    return member


S8_MEMBER_OWNERSHIP_CASES: tuple[tuple[str, str, dict, Callable[[Path], Path], str | None], ...] = (
    (
        "s8-member-cdm-clean-fetch-accepted",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r),
        None,
    ),
    (
        "s8-member-cdm-genuine-locked-accepted",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r, member_cdm=True),
        None,
    ),
    (
        "s8-member-pw-genuine-locked-accepted",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s8_member_workspace(r, member_pw=True),
        None,
    ),
    (
        "s8-member-cdm-local-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r, member_local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s8-member-cdm-root-locked-plus-member-local-bin-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r, root_cdm=True, member_local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
    (
        "s8-member-cdm-pkg-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r, member_pkg_bin_selector=CDM_EXACT),
        "project package.json bin",
    ),
    (
        "s8-member-cdm-directories-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm([CDM_EXACT]),
        lambda r: _setup_s8_member_workspace(r, member_directories_bin_selector=CDM_EXACT),
        "project package.json bin",
    ),
    (
        "s8-member-pw-scoped-local-bin-exact-selector-refused",
        "playwright",
        _pw(["-y", PW_EXACT]),
        lambda r: _setup_s8_member_workspace(
            r, member_local_bin_selector=PW_EXACT, member_cwd_relative_selector=PW_EXACT
        ),
        "pre-inventory local bin",
    ),
    (
        "s8-member-pw-npx-no-scoped-local-bin-refused",
        "playwright",
        _pw(["--no", "@playwright/mcp"]),
        lambda r: _setup_s8_member_workspace(
            r,
            member_pw=True,
            member_local_bin_selector="@playwright/mcp",
            member_cwd_relative_selector="@playwright/mcp",
        ),
        "pre-inventory local bin",
    ),
    (
        "s8-member-cdm-npm-exec-local-bin-exact-selector-refused",
        "chrome-devtools",
        _cdm(["exec", "--yes", "--", CDM_EXACT], command="npm"),
        lambda r: _setup_s8_member_workspace(r, member_local_bin_selector=CDM_EXACT),
        "pre-inventory local bin",
    ),
)


@pytest.mark.parametrize("project_file", PROJECT_MCP_FILES)
@pytest.mark.parametrize("case", [pytest.param(c, id=c[0]) for c in S8_MEMBER_OWNERSHIP_CASES])
def test_adr0001_project_mcp_npm_member_pre_inventory_ownership_pairs(
    tmp_path: Path,
    project_file: str,
    case: tuple[str, str, dict, Callable[[Path], Path], str | None],
) -> None:
    """S8-P1: refuse member-level libnpmexec pre-inventory selector short-circuits across
    both .mcp.json and .agents/mcp_config.json while preserving member exact-release positives."""
    case_id, name, desc, setup_fn, expected = case
    member = setup_fn(tmp_path / "repo")
    target = member / project_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
    violations = _project_mcp_registration_violations(member, releases=_fixture_releases())
    if expected is None:
        assert violations == [], (case_id, project_file, violations)
    else:
        assert len(violations) == 1, (case_id, project_file, violations)
        assert expected in violations[0], (case_id, project_file, violations)
        assert violations[0].startswith(f"{project_file}:{name}:"), violations


@pytest.mark.skipif(NPM_BIN is None or NODE_BIN is None, reason="npm and node are required")
def test_adr0001_project_mcp_npm_member_pre_inventory_ownership_matches_npm(
    tmp_path: Path,
) -> None:
    """S8-P1: non-executing offline pinned-npm resolver observation covering all five client
    entries (Claude root, Claude member, AGY root, AGY member, AGY configured cwd) for genuine
    exact-release installs vs member-level pre-inventory selector plants."""
    # 1. Genuine locked exact-release installs at workspace root and workspace member.
    repo_gen = tmp_path / "genuine-ws"
    member_gen = _setup_s8_member_workspace(repo_gen, root_cdm=True, member_cdm=True)
    for launch_dir, expected_pkg_root in ((repo_gen, repo_gen), (member_gen, member_gen)):
        sc, sc_err = _npm_pre_inventory_short_circuit(
            launch_dir, repo_gen, CDM_EXACT, force_npm=True
        )
        assert sc_err is None and not sc.get("found"), (launch_dir, sc, sc_err)
        sel, sel_err = _npm_first_selected_executable(launch_dir, "chrome-devtools-mcp")
        assert sel_err is None and sel.get("found") and sel.get("executable"), (sel, sel_err)
        expected_bin = (
            expected_pkg_root
            / "node_modules"
            / "chrome-devtools-mcp"
            / CDM_BINS["chrome-devtools-mcp"]
        ).resolve()
        assert Path(sel["target"]) == expected_bin, (launch_dir, sel, expected_bin)
        for project_file in PROJECT_MCP_FILES:
            target = launch_dir / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps({"mcpServers": {"chrome-devtools": _cdm([CDM_EXACT])}}),
                encoding="utf-8",
            )
        assert _project_mcp_registration_violations(launch_dir) == [], launch_dir
    agy_cwd_gen = repo_gen / ".agents" / "mcp_config.json"
    agy_cwd_gen.write_text(
        json.dumps(
            {"mcpServers": {"chrome-devtools": {**_cdm([CDM_EXACT]), "cwd": str(member_gen)}}}
        ),
        encoding="utf-8",
    )
    assert _project_mcp_registration_violations(repo_gen) == []

    # 2. Member-level inert data plants: assert pinned npm detects the member file and refuses
    #    in Claude member (.mcp.json), AGY member (.agents/mcp_config.json), and AGY cwd.
    member_plants = (
        (
            "member-local-bin-cdm",
            "chrome-devtools",
            CDM_EXACT,
            _cdm([CDM_EXACT]),
            lambda r: _setup_s8_member_workspace(r, member_local_bin_selector=CDM_EXACT),
            "local_bin_selector",
            lambda _r, m: (m / "node_modules" / ".bin" / CDM_EXACT).resolve(),
            "pre-inventory local bin",
        ),
        (
            "member-local-bin-pw-scoped",
            "playwright",
            PW_EXACT,
            _pw(["-y", PW_EXACT]),
            lambda r: _setup_s8_member_workspace(r, member_local_bin_selector=PW_EXACT),
            "local_bin_selector",
            lambda _r, m: (m / "node_modules" / ".bin" / PW_EXACT).resolve(),
            "pre-inventory local bin",
        ),
        (
            "member-pkg-bin-cdm",
            "chrome-devtools",
            CDM_EXACT,
            _cdm([CDM_EXACT]),
            lambda r: _setup_s8_member_workspace(r, member_pkg_bin_selector=CDM_EXACT),
            "pkg_bin",
            lambda _r, m: (m / "inert-member.sh").resolve(),
            "project package.json bin",
        ),
        (
            "member-directories-bin-cdm",
            "chrome-devtools",
            CDM_EXACT,
            _cdm([CDM_EXACT]),
            lambda r: _setup_s8_member_workspace(r, member_directories_bin_selector=CDM_EXACT),
            "pkg_bin",
            lambda _r, m: (m / "scripts" / CDM_EXACT).resolve(),
            "project package.json bin",
        ),
    )
    for (
        label,
        name,
        selector,
        desc,
        setup_fn,
        expected_kind,
        expected_target_fn,
        expected_reason,
    ) in member_plants:
        repo = tmp_path / label
        member = setup_fn(repo)
        sc, sc_err = _npm_pre_inventory_short_circuit(member, repo, selector, force_npm=True)
        assert sc_err is None and sc.get("found") and sc.get("kind") == expected_kind, (
            label,
            sc,
            sc_err,
        )
        assert Path(sc["target"]) == expected_target_fn(repo, member), (label, sc)
        # Workspace root itself does not see the member-level plant (confirms why member-first
        # lookup is required for member launches).
        sc_root, sc_root_err = _npm_pre_inventory_short_circuit(
            repo, repo, selector, force_npm=True
        )
        assert sc_root_err is None and not sc_root.get("found"), (label, sc_root, sc_root_err)
        for project_file in PROJECT_MCP_FILES:
            target = member / project_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {name: desc}}), encoding="utf-8")
        found_member = _project_mcp_registration_violations(member)
        for project_file in PROJECT_MCP_FILES:
            mine = [v for v in found_member if v.startswith(f"{project_file}:{name}:")]
            assert len(mine) == 1 and expected_reason in mine[0], (label, project_file, mine)
        agy_root = repo / ".agents" / "mcp_config.json"
        agy_root.parent.mkdir(parents=True, exist_ok=True)
        agy_root.write_text(
            json.dumps({"mcpServers": {name: {**desc, "cwd": str(member)}}}), encoding="utf-8"
        )
        found_agy_cwd = _project_mcp_registration_violations(repo)
        assert len(found_agy_cwd) == 1 and expected_reason in found_agy_cwd[0], (
            label,
            found_agy_cwd,
        )
