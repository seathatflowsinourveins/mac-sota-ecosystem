#!/usr/bin/env python3
"""Consolidated 3-Plane Domain-Neutral Ecosystem Lead Manifest Collector.

Read-only aggregator that gathers empirical telemetry across the domain-neutral
Layer-A Mac foundation, SOTA frameworks/eval stack, and 3-plane bot/harness fleet,
plus optional external plugin lane JSON descriptors supplied via CLI or environment.

Zero hardcoded personal paths, zero hardcoded private Tailscale/LAN IPs, zero raw
secrets, and zero domain-specific trading/broker logic (ADR-0001 / ADR-0002).

Core lanes covered:
  1. ``mac_foundation_isolation`` — MAC_BROKER_PORTS=0, loopback-only portal binds,
     user-scope MCP allowlist isolation, and LaunchAgent Python interpreter pins.
  2. ``sota_frameworks_eval`` — Upstream SOTA framework wiring matrix (MLflow, OTel,
     Pydantic AI, DBOS, Promptfoo, Inspect AI, DSPy/GEPA, retired overlaps), local
     GenAI eval receipt adoption, and optional dynamic wave telemetry JSON.
  3. ``fleet_and_harness`` — 3-plane Orca bot roster, reachability, agent distribution,
     configurable lead-ownership groups, and thin-client Option A zero-local-bot check.
  4. Optional external plugin lanes (``--plugin-lane-json`` / ``SOTA_MANIFEST_PLUGIN_DIR``).

Outputs (atomic ``0o600``, secret-redacted):
  - ``<reports-dir>/sota-ecosystem-lead-manifest-latest.json``
  - ``<reports-dir>/sota-ecosystem-lead-manifest-latest.md``
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import plistlib
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "mac.sota-ecosystem-lead-manifest.v1"

FORBIDDEN_MAC_BROKER_PORTS: frozenset[int] = frozenset({4001, 4002, 7496, 7497, 8796, 8798, 9223})
FORBIDDEN_AIRPLAY_PORTS: frozenset[int] = frozenset({5000, 7000})
MANAGED_PORTAL_PORTS: tuple[int, ...] = (2718, 2719, 2918, 5250, 8280, 12718)

DEFAULT_ALLOWED_GLOBAL_MCP_SERVERS: frozenset[str] = frozenset(
    {
        "codebase-memory",
        "codebase-memory-mcp",
        "context7",
        "docling-mcp",
        "fetch",
        "markitdown-mcp",
        "mcp-server-fetch",
        "xerj",
    }
)

SOTA_WIRING_STATES: tuple[str, ...] = (
    "LIVE_WIRED_RUNTIME",
    "LIVE_SMOKE_PROVEN",
    "ONE_OFF_BATCH",
    "STAGED_STOPPED",
    "PINNED_ONLY",
    "RETIRED_REMOVED",
)

CORE_PERSISTENT_SOTA_COMPONENTS: tuple[str, ...] = (
    "mlflow",
    "otel_collector",
    "pydantic_ai",
    "dbos",
    "promptfoo",
    "dspy_gepa",
)

OPTIONAL_BATCH_SOTA_COMPONENTS: tuple[str, ...] = ("inspect_ai",)
RETIRED_OVERLAP_COMPONENTS: tuple[str, ...] = ("harbor",)

DEFAULT_LEAD_GROUP_METADATA: list[dict[str, str]] = [
    {
        "lead": "REMOTE-INFRA-LEAD",
        "plane": "Plane 1 (Remote Headless Peer — Infra, PRs & Ops)",
        "scope": "Remote peer infrastructure, PR merges, CI hygiene, and eval orchestration",
    },
    {
        "lead": "MAC-FOUNDATION-LEAD",
        "plane": "Plane 2 (Mac Apple Silicon — Layer-A SSOT & Studios)",
        "scope": "Domain-neutral Layer-A SOTA foundation harness and local studios",
    },
    {
        "lead": "CROSS-PLANE-BRIDGE-LEAD",
        "plane": "Plane 3 (Cross-Plane Bridge & Thin-Client Viewer)",
        "scope": "Cross-plane orchestration, verification bridge, and Option A viewer",
    },
]

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{20,}"),
)

_FORBIDDEN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "api_secret",
        "secret_key",
        "client_secret",
        "access_token",
        "refresh_token",
        "password",
        "passwd",
        "authorization",
        "private_key",
    }
)

REMOTE_READONLY_PROBE_PY = r"""
import json, subprocess

out = {
    "remote_reachable": True,
    "services": {},
    "mlflow_http_status": None,
    "otel_traces_http_status": None,
    "inspect_logs_count": None,
    "sota_runtime_probes": {},
    "errors": [],
}

def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", str(exc)

for unit in ("orca-serve.service",):
    _, act, _ = _run(["systemctl", "--user", "is-active", unit])
    _, sub, _ = _run(["systemctl", "--user", "show", "-p", "SubState", "--value", unit])
    out["services"][unit] = {"active": act or "unknown", "sub_state": sub or "unknown"}

print(json.dumps(out))
"""


def default_reports_dir() -> Path:
    env_dir = os.environ.get("SOTA_REPORTS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "mac-sota" / "reports"


def _default_remote_ssh_host() -> str:
    return (
        os.environ.get("ORCA_REMOTE_SSH_TARGET") or os.environ.get("WSL_SSH_TARGET") or ""
    ).strip()


def _default_remote_ssh_port() -> int:
    raw = (os.environ.get("ORCA_REMOTE_SSH_PORT") or os.environ.get("WSL_SSH_PORT") or "").strip()
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else 2222


def _ssh_target_ok(target: str, port: int) -> bool:
    """Reject option-looking SSH targets (``-oProxyCommand=...``) and out-of-range ports."""
    host = target.rpartition("@")[2]
    return (
        bool(target)
        and not target.startswith("-")
        and not host.startswith("-")
        and not any(ch.isspace() for ch in target)
        and 1 <= port <= 65535
    )


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _as_list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _as_strict_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _redact_string(value: str) -> str:
    cleaned = value
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _redact_string(obj)
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _FORBIDDEN_SECRET_KEYS or any(
                tok in kl for tok in ("secret", "password", "api_key", "apikey", "private_key")
            ):
                continue
            cleaned[str(k)] = _redact_obj(v)
        return cleaned
    return obj


def _read_json_safe(path: Path, errors: list[str], label: str) -> dict[str, Any] | None:
    if not path.is_file():
        errors.append(f"missing:{label}:{path.name}")
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        errors.append(f"invalid_json:{label}:{exc}")
        return None
    if not isinstance(raw, dict):
        errors.append(f"non_object_json:{label}")
        return None
    return raw


def _atomic_write_text_0600(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_cmd(cmd: list[str], timeout: int = 12) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)


_WILDCARD_IPV4 = ".".join(["0"] * 4)
_WILDCARD_IPV6 = ":" * 2
_WILDCARD_HOSTS: frozenset[str] = frozenset(
    {"*", _WILDCARD_IPV4, f"[{_WILDCARD_IPV6}]", _WILDCARD_IPV6}
)


def parse_lsof_ports(lsof_text: str) -> dict[str, Any]:
    """Parse ``lsof -nP -iTCP -sTCP:LISTEN`` output for broker/AirPlay/wildcard violations."""
    broker_hits: list[dict[str, Any]] = []
    airplay_hits: list[dict[str, Any]] = []
    wildcard_portal_hits: list[dict[str, Any]] = []
    portal_loopback: dict[str, bool] = {str(p): False for p in MANAGED_PORTAL_PORTS}
    listen_rows = 0

    for raw_line in lsof_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("COMMAND "):
            continue
        parts = line.split()
        if len(parts) < 9:
            continue
        listen_rows += 1
        cmd_name = parts[0]
        pid = _as_strict_int(parts[1])
        name_field = parts[-2] if parts[-1] == "(LISTEN)" else parts[-1]
        if ":" not in name_field:
            continue
        host_part, _, port_str = name_field.rpartition(":")
        port_num = _as_strict_int(port_str)
        if port_num is None:
            continue
        is_loopback = host_part in ("127.0.0.1", "[::1]", "localhost")
        is_wildcard = host_part in _WILDCARD_HOSTS

        if port_num in FORBIDDEN_MAC_BROKER_PORTS:
            broker_hits.append(
                {
                    "command": cmd_name,
                    "pid": pid,
                    "host": host_part,
                    "port": port_num,
                }
            )
        if port_num in FORBIDDEN_AIRPLAY_PORTS and cmd_name.lower() not in (
            "controlce",
            "airplayxp",
        ):
            airplay_hits.append(
                {
                    "command": cmd_name,
                    "pid": pid,
                    "host": host_part,
                    "port": port_num,
                }
            )
        if port_num in MANAGED_PORTAL_PORTS:
            if is_wildcard:
                wildcard_portal_hits.append(
                    {
                        "command": cmd_name,
                        "pid": pid,
                        "host": host_part,
                        "port": port_num,
                    }
                )
            elif is_loopback:
                portal_loopback[str(port_num)] = True

    return {
        "listen_rows_scanned": listen_rows,
        "mac_broker_ports": len(broker_hits),
        "broker_port_hits": broker_hits,
        "airplay_conflict_hits": airplay_hits,
        "wildcard_portal_binds_count": len(wildcard_portal_hits),
        "wildcard_portal_hits": wildcard_portal_hits,
        "portal_loopback": portal_loopback,
    }


def inspect_mcp_config_isolation(
    config_path: Path | None,
    errors: list[str],
    *,
    allowed_global_servers: frozenset[str] = DEFAULT_ALLOWED_GLOBAL_MCP_SERVERS,
    allowed_project_scopes: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Audit user-scope MCP config JSON against Layer-A domain-neutrality allowlist."""
    if config_path is None or not config_path.is_file():
        return {
            "config_present": False,
            "root_unexpected_servers": [],
            "unexpected_project_scopes": [],
            "domain_bleed_count": 0,
            "isolation_verified": True,
        }

    doc = _read_json_safe(config_path, errors, "mcp_config")
    if doc is None:
        return {
            "config_present": True,
            "root_unexpected_servers": [],
            "unexpected_project_scopes": [],
            "domain_bleed_count": 1,
            "isolation_verified": False,
        }

    root_servers_raw = doc.get("mcpServers")
    root_servers = root_servers_raw if isinstance(root_servers_raw, dict) else {}
    root_unexpected = sorted(
        str(name)
        for name in root_servers
        if str(name).strip().lower() not in allowed_global_servers
    )

    projects_raw = doc.get("projects")
    projects = projects_raw if isinstance(projects_raw, dict) else {}
    unexpected_scopes: list[dict[str, Any]] = []
    for scope_path, scope_cfg in sorted(projects.items()):
        if not isinstance(scope_cfg, dict):
            continue
        scope_mcp = scope_cfg.get("mcpServers")
        if not isinstance(scope_mcp, dict) or not scope_mcp:
            continue
        non_foundation = sorted(
            str(name)
            for name in scope_mcp
            if str(name).strip().lower() not in allowed_global_servers
        )
        if non_foundation and str(scope_path) not in allowed_project_scopes:
            unexpected_scopes.append(
                {
                    "scope_hash": hashlib.sha256(str(scope_path).encode("utf-8")).hexdigest()[:12],
                    "servers": non_foundation,
                }
            )

    bleed_count = len(root_unexpected) + len(unexpected_scopes)
    return {
        "config_present": True,
        "root_unexpected_servers": root_unexpected,
        "unexpected_project_scopes": unexpected_scopes,
        "domain_bleed_count": bleed_count,
        "isolation_verified": bleed_count == 0,
    }


def inspect_launchagent_python_pins(
    launch_agents_dir: Path | None = None,
    *,
    labels: tuple[str, ...] = ("org.xerj.local.plist", "org.bifrost.local.plist"),
) -> dict[str, Any]:
    """Read-only inspection of managed LaunchAgent plist templates or installed plists."""
    la_dir = launch_agents_dir or (Path.home() / "Library" / "LaunchAgents")
    results: dict[str, Any] = {}
    for fname in labels:
        path = la_dir / fname
        try:
            if not path.is_file():
                results[fname] = {"exists": False, "python_pin": None, "wildcard_bind": False}
                continue
            raw_bytes = path.read_bytes()
            data = plistlib.loads(raw_bytes)
            prog_args = data.get("ProgramArguments") if isinstance(data, dict) else None
            args_list = [str(a) for a in prog_args] if isinstance(prog_args, list) else []
            exe = args_list[0] if args_list else ""
            joined = " ".join(args_list)
            ver_m = re.search(r"python/([0-9]+\.[0-9]+\.[0-9]+)", joined) or re.search(
                r"\b(3\.\d+\.\d+)\b", joined
            )
            has_wildcard = bool(re.search(r"(?:^|\s|=)(?:0\.0\.0\.0|::)(?:\s|$|:)", joined))
            results[fname] = {
                "exists": True,
                "executable_basename": Path(exe).name if exe else None,
                "python_pin": ver_m.group(1) if ver_m else None,
                "wildcard_bind": has_wildcard,
            }
        except (OSError, ValueError):
            results[fname] = {
                "exists": None,
                "python_pin": "unreadable_in_sandbox",
                "wildcard_bind": False,
            }
    return results


def probe_remote_readonly(
    ssh_host: str,
    ssh_port: int,
    errors: list[str],
) -> dict[str, Any]:
    """Run strictly read-only remote telemetry probe when SSH target is explicitly configured."""
    if not ssh_host.strip():
        return {"remote_reachable": False, "reason": "remote_ssh_target_unconfigured"}
    if not _ssh_target_ok(ssh_host.strip(), ssh_port):
        errors.append("remote_ssh_target_invalid")
        return {"remote_reachable": False, "reason": "remote_ssh_target_invalid"}
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "ControlMaster=no",
        "-p",
        str(ssh_port),
        "--",
        ssh_host.strip(),
        "python3",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=REMOTE_READONLY_PROBE_PY,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f"remote_ssh_probe_error:{exc}")
        return {"remote_reachable": False, "reason": f"ssh_error:{type(exc).__name__}"}
    if proc.returncode != 0:
        errors.append(f"remote_ssh_probe_rc:{proc.returncode}")
        return {"remote_reachable": False, "reason": f"ssh_rc_{proc.returncode}"}
    try:
        parsed = json.loads(proc.stdout)
        return parsed if isinstance(parsed, dict) else {"remote_reachable": False}
    except json.JSONDecodeError as exc:
        errors.append(f"remote_ssh_probe_json_error:{exc}")
        return {"remote_reachable": False, "reason": "invalid_json"}


def _probe_mac_genai_eval_adoption(reports_dir: Path) -> dict[str, Any]:
    receipt_path = reports_dir / "sota-mac-genai-eval-latest.json"
    if not receipt_path.is_file():
        return {
            "present": False,
            "overall_verdict": None,
            "assertions_passed": 0,
            "assertions_total": 0,
            "otel_sdk_span_recorded": False,
        }
    try:
        doc = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {
            "present": True,
            "overall_verdict": "UNREADABLE",
            "assertions_passed": 0,
            "assertions_total": 0,
            "otel_sdk_span_recorded": False,
        }
    if not isinstance(doc, dict):
        return {
            "present": True,
            "overall_verdict": "INVALID",
            "assertions_passed": 0,
            "assertions_total": 0,
            "otel_sdk_span_recorded": False,
        }
    inv = (
        doc.get("upstream_runtime_inventory")
        if isinstance(doc.get("upstream_runtime_inventory"), dict)
        else {}
    )
    return {
        "present": True,
        "generated_utc": doc.get("generated_utc"),
        "overall_verdict": doc.get("overall_verdict"),
        "assertions_passed": _as_strict_int(doc.get("assertions_passed")) or 0,
        "assertions_total": _as_strict_int(doc.get("assertions_total")) or 0,
        "failed_assertion_ids": list(doc.get("failed_assertion_ids") or []),
        "otel_sdk_span_recorded": bool(inv.get("otel_sdk_span_recorded")),
    }


def _build_lane_mac_foundation(
    lsof_info: dict[str, Any],
    mcp_isolation: dict[str, Any],
    launchagent_pins: dict[str, Any],
) -> dict[str, Any]:
    degraded_reasons: list[str] = []
    mac_broker_ports = int(lsof_info.get("mac_broker_ports") or 0)
    wildcard_binds = int(lsof_info.get("wildcard_portal_binds_count") or 0)
    airplay_hits = list(lsof_info.get("airplay_conflict_hits") or [])
    bleed_count = int(mcp_isolation.get("domain_bleed_count") or 0)
    la_wildcards = [
        name
        for name, meta in launchagent_pins.items()
        if isinstance(meta, dict) and meta.get("wildcard_bind") is True
    ]

    if mac_broker_ports != 0:
        degraded_reasons.append(f"mac_broker_ports={mac_broker_ports}")
    if wildcard_binds > 0:
        degraded_reasons.append(f"wildcard_portal_binds={wildcard_binds}")
    if airplay_hits:
        degraded_reasons.append(f"airplay_port_conflicts={len(airplay_hits)}")
    if bleed_count != 0:
        degraded_reasons.append(f"domain_mcp_bleed={bleed_count}")
    if la_wildcards:
        degraded_reasons.append(f"launchagent_wildcard_bind:{','.join(sorted(la_wildcards))}")

    status = "HEALTHY" if not degraded_reasons else "DEGRADED"
    return {
        "lane_id": "MAC_FOUNDATION_ISOLATION",
        "name": "Mac Layer-A Foundation & Loopback Isolation",
        "status": status,
        "degraded_reasons": degraded_reasons,
        "lead_owner": "MAC-FOUNDATION-LEAD",
        "mac_broker_ports": mac_broker_ports,
        "broker_port_hits": lsof_info.get("broker_port_hits") or [],
        "airplay_conflict_hits": airplay_hits,
        "wildcard_portal_binds_count": wildcard_binds,
        "wildcard_portal_hits": lsof_info.get("wildcard_portal_hits") or [],
        "portal_loopback": lsof_info.get("portal_loopback") or {},
        "mcp_isolation": mcp_isolation,
        "launchagent_pins": launchagent_pins,
    }


def _build_framework_wiring_matrix(
    remote_probe: dict[str, Any],
    mac_genai_eval: dict[str, Any],
    eval_wave_doc: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    probes = _as_dict(remote_probe.get("sota_runtime_probes"))
    wave_matrix_raw = (
        eval_wave_doc.get("framework_wiring_matrix") if isinstance(eval_wave_doc, dict) else None
    )
    wave_matrix = wave_matrix_raw if isinstance(wave_matrix_raw, list) else None
    if wave_matrix:
        cleaned_rows: list[dict[str, Any]] = []
        for row in wave_matrix:
            if isinstance(row, dict) and row.get("component_id"):
                cleaned_rows.append(
                    {
                        "component_id": str(row["component_id"]),
                        "wiring_state": str(row.get("wiring_state") or "PINNED_ONLY"),
                        "persistent_required": bool(row.get("persistent_required", False)),
                        "live_proof_or_gap": str(row.get("live_proof_or_gap") or ""),
                    }
                )
        if cleaned_rows:
            return cleaned_rows

    def _state_from_bool(live_ok: bool, smoke_ok: bool = False) -> str:
        if live_ok:
            return "LIVE_WIRED_RUNTIME"
        if smoke_ok:
            return "LIVE_SMOKE_PROVEN"
        return "PINNED_ONLY"

    mlflow_live = _as_strict_int(remote_probe.get("mlflow_http_status")) == 200 or bool(
        probes.get("mlflow_live")
    )
    otel_live = (
        _as_strict_int(remote_probe.get("otel_traces_http_status")) == 200
        or bool(probes.get("otel_live"))
        or bool(mac_genai_eval.get("otel_sdk_span_recorded"))
    )
    pydantic_live = bool(probes.get("pydantic_ai_scheduled_active")) or (
        mac_genai_eval.get("present") is True and mac_genai_eval.get("overall_verdict") == "PASS"
    )
    dbos_live = bool(probes.get("dbos_scheduled_active"))
    promptfoo_live = bool(probes.get("promptfoo_scheduled_active")) or (
        mac_genai_eval.get("present") is True
    )
    dspy_live = bool(probes.get("dspy_runtime_active") or probes.get("dspy_scheduled_active"))
    inspect_logs = _as_strict_int(remote_probe.get("inspect_logs_count")) or 0
    harbor_retired = not bool(probes.get("harbor_runtime_wired"))

    return [
        {
            "component_id": "mlflow",
            "wiring_state": _state_from_bool(mlflow_live),
            "persistent_required": True,
            "live_proof_or_gap": "MLflow tracking server HTTP 200"
            if mlflow_live
            else "MLflow tracking server not active in probe",
        },
        {
            "component_id": "otel_collector",
            "wiring_state": _state_from_bool(otel_live),
            "persistent_required": True,
            "live_proof_or_gap": "OTel gen_ai.* span recording / loopback OTLP verified"
            if otel_live
            else "OTel loopback collector/span not observed",
        },
        {
            "component_id": "pydantic_ai",
            "wiring_state": _state_from_bool(pydantic_live),
            "persistent_required": True,
            "live_proof_or_gap": "Pydantic v2 / Pydantic AI runtime active"
            if pydantic_live
            else "Pydantic AI runtime not active in probe",
        },
        {
            "component_id": "dbos",
            "wiring_state": _state_from_bool(dbos_live),
            "persistent_required": True,
            "live_proof_or_gap": "DBOS scheduled workflow active"
            if dbos_live
            else "DBOS runtime not scheduled in probe",
        },
        {
            "component_id": "promptfoo",
            "wiring_state": _state_from_bool(promptfoo_live),
            "persistent_required": True,
            "live_proof_or_gap": "Promptfoo locked offline eval suite active"
            if promptfoo_live
            else "Promptfoo suite not yet executed",
        },
        {
            "component_id": "inspect_ai",
            "wiring_state": "ONE_OFF_BATCH" if inspect_logs >= 0 else "PINNED_ONLY",
            "persistent_required": False,
            "live_proof_or_gap": f"Inspect AI on-demand eval suite (logs={inspect_logs})",
        },
        {
            "component_id": "dspy_gepa",
            "wiring_state": _state_from_bool(dspy_live),
            "persistent_required": True,
            "live_proof_or_gap": "DSPy/GEPA optimization runtime active"
            if dspy_live
            else "DSPy/GEPA runtime not active in probe",
        },
        {
            "component_id": "harbor",
            "wiring_state": "RETIRED_REMOVED" if harbor_retired else "PINNED_ONLY",
            "persistent_required": False,
            "live_proof_or_gap": "Retired under Delete-to-Add (superseded by Inspect AI)"
            if harbor_retired
            else "Legacy harbor runtime still wired",
        },
        {
            "component_id": "omniroute",
            "wiring_state": "STAGED_STOPPED",
            "persistent_required": False,
            "live_proof_or_gap": (
                "Admitted on demand for Lane-2 API-key-only loopback omniroute-direct "
                "(:20128, OMNIROUTE_EMERGENCY_FALLBACK=false); consumer-OAuth proxying "
                "remains hard-banned per ADR-0004"
            ),
        },
    ]


def _build_lane_sota_frameworks(
    remote_probe: dict[str, Any],
    mac_genai_eval: dict[str, Any],
    eval_wave_doc: dict[str, Any] | None,
) -> dict[str, Any]:
    matrix = _build_framework_wiring_matrix(remote_probe, mac_genai_eval, eval_wave_doc)
    unwired: list[str] = []
    invalid_states: list[str] = []
    for row in matrix:
        cid = str(row.get("component_id") or "")
        st = str(row.get("wiring_state") or "")
        if st not in SOTA_WIRING_STATES:
            invalid_states.append(f"{cid}={st}")
        if bool(row.get("persistent_required")) and st != "LIVE_WIRED_RUNTIME":
            unwired.append(cid)

    degraded_reasons: list[str] = []
    if invalid_states:
        degraded_reasons.append(f"invalid_wiring_states:{','.join(invalid_states)}")
    if unwired:
        degraded_reasons.append(f"sota_persistent_runtimes_unwired:{','.join(sorted(unwired))}")
    if mac_genai_eval.get("present") and mac_genai_eval.get("overall_verdict") != "PASS":
        degraded_reasons.append(
            f"mac_genai_eval_verdict={mac_genai_eval.get('overall_verdict') or 'FAIL'}"
        )

    wave_summary: dict[str, Any] = {}
    if isinstance(eval_wave_doc, dict):
        for k in (
            "active_wave",
            "batches_settled",
            "batches_total",
            "eval_accuracy_pct",
            "cases_passed",
            "cases_total",
            "reconcile_verdict",
        ):
            if k in eval_wave_doc:
                wave_summary[k] = eval_wave_doc[k]

    status = "HEALTHY" if not degraded_reasons else "DEGRADED"
    return {
        "lane_id": "SOTA_FRAMEWORKS_EVAL",
        "name": "SOTA Frameworks, Observability & Eval Quality",
        "status": status,
        "degraded_reasons": degraded_reasons,
        "lead_owner": "REMOTE-INFRA-LEAD / MAC-FOUNDATION-LEAD",
        "framework_wiring_matrix": matrix,
        "unwired_persistent_runtimes": sorted(unwired),
        "mac_genai_eval": mac_genai_eval,
        "eval_wave_summary": wave_summary,
        "observability_stack": {
            "mlflow_http_status": remote_probe.get("mlflow_http_status"),
            "otel_traces_http_status": remote_probe.get("otel_traces_http_status"),
            "inspect_logs_count": remote_probe.get("inspect_logs_count"),
        },
    }


def _classify_lead_group(
    bot_name: str,
    plane: str,
    bot_map: dict[str, str],
) -> str:
    if bot_name in bot_map:
        return bot_map[bot_name]
    if plane.startswith("Remote"):
        return "REMOTE-INFRA-LEAD"
    return "MAC-FOUNDATION-LEAD"


def _build_lane_fleet(
    bots_payload: dict[str, Any] | None,
    lsof_info: dict[str, Any],
    mcp_isolation: dict[str, Any],
    *,
    lead_group_metadata: list[dict[str, str]] | None = None,
    bot_to_lead_map: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    root = (
        _as_dict(bots_payload.get("result"))
        if isinstance(bots_payload, dict) and isinstance(bots_payload.get("result"), dict)
        else _as_dict(bots_payload)
    )
    bots = _as_list(root.get("bots"))
    unreachable = _as_list(root.get("unreachable"))
    clients = _as_list(root.get("clients"))

    groups_meta = lead_group_metadata or DEFAULT_LEAD_GROUP_METADATA
    bot_map = bot_to_lead_map or {}

    agent_counts: dict[str, int] = {}
    mac_count = 0
    remote_count = 0
    paused_count = 0
    bot_roster: list[dict[str, Any]] = []
    group_buckets: dict[str, list[str]] = {g["lead"]: [] for g in groups_meta}

    for bot in bots:
        if not isinstance(bot, dict):
            continue
        name = str(bot.get("name") or "")
        agent = str(bot.get("agent") or "unknown")
        paused = bool(bot.get("paused"))
        srv = bot.get("server") if isinstance(bot.get("server"), dict) else {}
        srv_name = str(srv.get("name") or "").strip()
        plane = f"Remote ({srv_name})" if srv_name else "Mac"
        if srv_name:
            remote_count += 1
        else:
            mac_count += 1
        if paused:
            paused_count += 1
        agent_counts[agent] = agent_counts.get(agent, 0) + 1
        lead_group = _classify_lead_group(name, plane, bot_map)
        group_buckets.setdefault(lead_group, []).append(name)
        bot_roster.append(
            {
                "name": name,
                "plane": plane,
                "agent": agent,
                "paused": paused,
                "lead_group": lead_group,
                "specialty": str(bot.get("specialty") or "")[:140],
            }
        )

    codex_count = agent_counts.get("codex", 0)
    viewer_local_bots = sum(len(c.get("bots") or []) for c in clients if isinstance(c, dict))
    paired_clients = [
        {"name": str(c.get("name") or ""), "local_bots": len(c.get("bots") or [])}
        for c in clients
        if isinstance(c, dict)
    ]

    lead_groups: list[dict[str, Any]] = []
    for meta in groups_meta:
        lead = meta["lead"]
        members = group_buckets.get(lead, [])
        lead_groups.append(
            {
                "lead": lead,
                "plane": meta["plane"],
                "scope": meta["scope"],
                "bot_count": len(members),
                "bots": members,
            }
        )
    for extra_lead, members in sorted(group_buckets.items()):
        if all(g["lead"] != extra_lead for g in lead_groups):
            lead_groups.append(
                {
                    "lead": extra_lead,
                    "plane": "Custom",
                    "scope": "External lead group",
                    "bot_count": len(members),
                    "bots": members,
                }
            )

    total = len(bots)
    reachable = max(0, total - len(unreachable))
    mac_broker_ports = int(lsof_info.get("mac_broker_ports") or 0)
    bleed_count = int(mcp_isolation.get("domain_bleed_count") or 0)

    degraded_reasons: list[str] = []
    if total == 0:
        degraded_reasons.append("fleet_bots_unavailable")
    if len(unreachable) > 0:
        degraded_reasons.append(f"unreachable_bots={len(unreachable)}")
    if paused_count > 0:
        degraded_reasons.append(f"paused_bots={paused_count}")
    if viewer_local_bots > 0:
        degraded_reasons.append(f"viewer_local_bots={viewer_local_bots}")
    if mac_broker_ports != 0:
        degraded_reasons.append(f"mac_broker_ports={mac_broker_ports}")
    if bleed_count != 0:
        degraded_reasons.append(f"domain_mcp_bleed={bleed_count}")

    status = "HEALTHY" if not degraded_reasons else ("DEGRADED" if total > 0 else "UNAVAILABLE")
    lane_fleet = {
        "lane_id": "FLEET_AND_HARNESS",
        "name": "Consolidated 3-Plane Bot & Harness Fleet",
        "status": status,
        "degraded_reasons": degraded_reasons,
        "lead_owner": "CROSS-PLANE-BRIDGE-LEAD / REMOTE-INFRA-LEAD / MAC-FOUNDATION-LEAD",
        "bots_total": total,
        "bots_reachable": reachable,
        "unreachable_count": len(unreachable),
        "paused_count": paused_count,
        "mac_bots_count": mac_count,
        "remote_bots_count": remote_count,
        "viewer_option_a_local_bots_count": viewer_local_bots,
        "paired_clients": paired_clients,
        "agent_breakdown": agent_counts,
        "codex_bots_count": codex_count,
        "mac_isolation": {
            "mac_broker_ports": mac_broker_ports,
            "broker_port_hits": lsof_info.get("broker_port_hits") or [],
            "wildcard_portal_binds_count": int(lsof_info.get("wildcard_portal_binds_count") or 0),
            "domain_bleed_count": bleed_count,
            "mcp_isolation": mcp_isolation,
        },
    }
    return lane_fleet, lead_groups, bot_roster


def _load_plugin_lanes(
    plugin_paths: list[Path],
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for p in plugin_paths:
        doc = _read_json_safe(p, errors, f"plugin_lane:{p.name}")
        if doc is None:
            continue
        lane_id = str(doc.get("lane_id") or p.stem).strip()
        key = re.sub(r"[^a-z0-9_]+", "_", lane_id.lower()).strip("_") or "plugin_lane"
        if not key.startswith("plugin_"):
            key = f"plugin_{key}"
        raw_status = str(doc.get("status") or "DEGRADED").strip().upper()
        if raw_status not in ("HEALTHY", "DEGRADED", "UNAVAILABLE"):
            raw_status = "DEGRADED"
        loaded[key] = {
            "lane_id": lane_id.upper(),
            "name": str(doc.get("name") or lane_id),
            "status": raw_status,
            "primary_metric": str(doc.get("primary_metric") or "n/a"),
            "guardrail": str(doc.get("guardrail") or "external-plugin"),
            "lead_owner": str(doc.get("lead_owner") or "EXTERNAL"),
            "degraded_reasons": [str(r) for r in (doc.get("degraded_reasons") or []) if r],
            "details": _redact_obj(doc.get("details") or {}),
        }
    return loaded


def _build_lane_rows(lanes: dict[str, Any]) -> list[dict[str, Any]]:
    mac_iso = lanes["mac_foundation_isolation"]
    fw = lanes["sota_frameworks_eval"]
    fleet = lanes["fleet_and_harness"]
    rows: list[dict[str, Any]] = [
        {
            "lane_id": mac_iso["lane_id"],
            "name": mac_iso["name"],
            "status": mac_iso["status"],
            "primary_metric": (
                f"broker_ports={mac_iso['mac_broker_ports']}, "
                f"bleed={mac_iso['mcp_isolation']['domain_bleed_count']}"
            ),
            "guardrail": "MAC_BROKER_PORTS=0, loopback-only",
            "lead_owner": mac_iso["lead_owner"],
        },
        {
            "lane_id": fw["lane_id"],
            "name": fw["name"],
            "status": fw["status"],
            "primary_metric": f"unwired={len(fw['unwired_persistent_runtimes'])}",
            "guardrail": "OSI upstream-only, zero false-green",
            "lead_owner": fw["lead_owner"],
        },
        {
            "lane_id": fleet["lane_id"],
            "name": fleet["name"],
            "status": fleet["status"],
            "primary_metric": f"{fleet['bots_reachable']}/{fleet['bots_total']} reachable",
            "guardrail": "Option A viewer_local_bots=0",
            "lead_owner": fleet["lead_owner"],
        },
    ]
    for key, lane in sorted(lanes.items()):
        if not key.startswith("plugin_"):
            continue
        rows.append(
            {
                "lane_id": lane["lane_id"],
                "name": lane["name"],
                "status": lane["status"],
                "primary_metric": lane.get("primary_metric", "n/a"),
                "guardrail": lane.get("guardrail", "external-plugin"),
                "lead_owner": lane.get("lead_owner", "EXTERNAL"),
            }
        )
    return rows


def render_markdown_report(manifest: dict[str, Any]) -> str:
    summary = manifest["summary"]
    invariants = manifest["invariants"]
    lines = [
        "# Consolidated 3-Plane SOTA Ecosystem Lead Manifest",
        "",
        f"- **Schema:** `{manifest['schema_version']}`",
        f"- **Generated UTC:** `{manifest['generated_utc']}`",
        f"- **Overall Verdict:** `{summary['overall_verdict']}` "
        f"(`{summary['lanes_healthy']}/{summary['lanes_present']}` lanes healthy)",
        f"- **Invariants:** `all_invariants_ok={invariants['all_invariants_ok']}`, "
        f"`mac_broker_ports={invariants['mac_broker_ports']}`, "
        f"`domain_bleed_count={invariants['domain_bleed_count']}`, "
        f"`wildcard_portal_binds={invariants['wildcard_portal_binds_count']}`",
        "",
        "## Consolidated Telemetry Matrix",
        "",
        "| Lane | Status | Primary Metric | Guardrail | Lead Owner |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in manifest.get("lane_rows", []):
        lines.append(
            f"| {row['lane_id']} | {row['status']} | {row['primary_metric']} | "
            f"{row['guardrail']} | {row['lead_owner']} |"
        )
    lines.extend(
        [
            "",
            "## Lead Ownership Groups",
            "",
            "| Lead | Plane | Bots | Scope |",
            "| --- | --- | --- | --- |",
        ]
    )
    for grp in manifest.get("lead_ownership_groups", []):
        lines.append(f"| {grp['lead']} | {grp['plane']} | {grp['bot_count']} | {grp['scope']} |")
    degraded = summary.get("degraded_reasons") or []
    if degraded:
        lines.extend(["", "## Degraded Reasons (Anti-False-Green)", ""])
        for reason in degraded:
            lines.append(f"- `{reason}`")
    return "\n".join(lines) + "\n"


def build_manifest(
    *,
    reports_dir: Path | None = None,
    offline: bool = False,
    remote_ssh_host: str = "",
    remote_ssh_port: int = 2222,
    remote_probe_json: Path | None = None,
    orca_bots_json: Path | None = None,
    eval_wave_json: Path | None = None,
    lead_groups_json: Path | None = None,
    claude_config_path: Path | None = None,
    allowed_mcp_scopes: frozenset[str] = frozenset(),
    lsof_fixture: Path | None = None,
    launch_agents_dir: Path | None = None,
    plugin_lane_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Collect read-only telemetry and return the redacted manifest dict."""
    eff_reports = reports_dir or default_reports_dir()
    errors: list[str] = []

    if lsof_fixture is not None:
        if lsof_fixture.is_file():
            lsof_raw = lsof_fixture.read_text(encoding="utf-8", errors="replace")
        else:
            errors.append(f"missing:lsof_fixture:{lsof_fixture.name}")
            lsof_raw = ""
    elif offline:
        lsof_raw = ""
    else:
        rc, out_s, err_s = _run_cmd(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], timeout=8)
        if rc == 0:
            lsof_raw = out_s
        else:
            errors.append(f"lsof_failed:rc={rc}:{err_s[:80]}")
            lsof_raw = ""
    lsof_info = parse_lsof_ports(lsof_raw)

    eff_claude = (
        claude_config_path if claude_config_path is not None else (Path.home() / ".claude.json")
    )
    mcp_isolation = inspect_mcp_config_isolation(
        eff_claude,
        errors,
        allowed_project_scopes=allowed_mcp_scopes,
    )
    launchagent_pins = inspect_launchagent_python_pins(launch_agents_dir)

    if remote_probe_json is not None:
        remote_probe = _read_json_safe(remote_probe_json, errors, "remote_probe") or {}
    elif offline:
        remote_probe = {"remote_reachable": False, "reason": "offline_mode"}
    else:
        remote_probe = probe_remote_readonly(remote_ssh_host, remote_ssh_port, errors)

    if orca_bots_json is not None:
        bots_payload = _read_json_safe(orca_bots_json, errors, "orca_bots")
    elif offline:
        bots_payload = None
    else:
        rc, out_s, err_s = _run_cmd(["orca", "bot", "list", "--json"], timeout=10)
        if rc == 0:
            try:
                parsed = json.loads(out_s)
                bots_payload = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError as exc:
                errors.append(f"orca_bots_json_decode:{exc}")
                bots_payload = None
        else:
            errors.append(f"orca_bot_list_rc={rc}:{err_s[:80]}")
            bots_payload = None

    eval_wave_doc = (
        _read_json_safe(eval_wave_json, errors, "eval_wave") if eval_wave_json is not None else None
    )

    lead_meta: list[dict[str, str]] | None = None
    bot_map: dict[str, str] | None = None
    if lead_groups_json is not None:
        lg_doc = _read_json_safe(lead_groups_json, errors, "lead_groups")
        if isinstance(lg_doc, dict):
            if isinstance(lg_doc.get("groups"), list):
                lead_meta = [
                    {
                        "lead": str(g.get("lead") or ""),
                        "plane": str(g.get("plane") or ""),
                        "scope": str(g.get("scope") or ""),
                    }
                    for g in lg_doc["groups"]
                    if isinstance(g, dict) and g.get("lead")
                ]
            if isinstance(lg_doc.get("bot_to_lead"), dict):
                bot_map = {str(k): str(v) for k, v in lg_doc["bot_to_lead"].items()}

    mac_genai_eval = _probe_mac_genai_eval_adoption(eff_reports)

    lane_mac = _build_lane_mac_foundation(lsof_info, mcp_isolation, launchagent_pins)
    lane_fw = _build_lane_sota_frameworks(remote_probe, mac_genai_eval, eval_wave_doc)
    lane_fleet, lead_groups, bot_roster = _build_lane_fleet(
        bots_payload,
        lsof_info,
        mcp_isolation,
        lead_group_metadata=lead_meta,
        bot_to_lead_map=bot_map,
    )

    lanes: dict[str, Any] = {
        "mac_foundation_isolation": lane_mac,
        "sota_frameworks_eval": lane_fw,
        "fleet_and_harness": lane_fleet,
    }
    if plugin_lane_paths:
        lanes.update(_load_plugin_lanes(plugin_lane_paths, errors))

    all_degraded: list[str] = []
    for lane in lanes.values():
        lid = lane["lane_id"]
        for r in lane.get("degraded_reasons") or []:
            all_degraded.append(f"{lid}:{r}")

    harbor_row = next(
        (row for row in lane_fw["framework_wiring_matrix"] if row.get("component_id") == "harbor"),
        {},
    )
    harbor_retired = harbor_row.get("wiring_state") == "RETIRED_REMOVED"
    all_invariants_ok = (
        lane_mac["mac_broker_ports"] == 0
        and lane_mac["wildcard_portal_binds_count"] == 0
        and lane_mac["mcp_isolation"]["domain_bleed_count"] == 0
        and lane_fleet["viewer_option_a_local_bots_count"] == 0
        and harbor_retired
    )

    lanes_healthy = sum(1 for lane in lanes.values() if lane.get("status") == "HEALTHY")
    overall_verdict = (
        "HEALTHY"
        if (lanes_healthy == len(lanes) and not all_degraded and all_invariants_ok)
        else "DEGRADED"
    )

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_utc": _utc_now_iso(),
        "domain_neutral_enforced": True,
        "invariants": {
            "mac_broker_ports": lane_mac["mac_broker_ports"],
            "domain_bleed_count": lane_mac["mcp_isolation"]["domain_bleed_count"],
            "wildcard_portal_binds_count": lane_mac["wildcard_portal_binds_count"],
            "viewer_option_a_local_bots_count": lane_fleet["viewer_option_a_local_bots_count"],
            "codex_bots_count": lane_fleet["codex_bots_count"],
            "harbor_retired": harbor_retired,
            "all_invariants_ok": all_invariants_ok,
        },
        "summary": {
            "overall_verdict": overall_verdict,
            "lanes_present": len(lanes),
            "lanes_healthy": lanes_healthy,
            "degraded_reasons": all_degraded,
            "fleet_bots_total": lane_fleet["bots_total"],
            "fleet_bots_reachable": lane_fleet["bots_reachable"],
        },
        "upstream_convergence": {
            "upstream_only_osi": True,
            "harbor_retired": harbor_retired,
            "unwired_persistent_runtimes": lane_fw["unwired_persistent_runtimes"],
            "all_invariants_ok": all_invariants_ok,
        },
        "lanes": lanes,
        "lane_rows": _build_lane_rows(lanes),
        "lead_ownership_groups": lead_groups,
        "bot_roster": bot_roster,
        "collection_errors": errors,
    }
    return _redact_obj(manifest)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Domain-neutral 3-plane Mac SOTA ecosystem lead manifest collector."
    )
    parser.add_argument("--reports-dir", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--output-md", type=Path, default=None)
    parser.add_argument("--offline", action="store_true", help="Do not invoke SSH or live CLIs.")
    parser.add_argument(
        "--no-write", action="store_true", help="Print JSON summary without writing."
    )
    parser.add_argument("--remote-ssh-host", default=_default_remote_ssh_host())
    parser.add_argument("--remote-ssh-port", type=int, default=_default_remote_ssh_port())
    parser.add_argument("--remote-probe-json", type=Path, default=None)
    parser.add_argument("--orca-bots-json", type=Path, default=None)
    parser.add_argument("--eval-wave-json", type=Path, default=None)
    parser.add_argument("--lead-groups-json", type=Path, default=None)
    parser.add_argument("--claude-config-path", type=Path, default=None)
    parser.add_argument(
        "--allowed-mcp-scope",
        action="append",
        default=[],
        help="Approved project scope path permitted to carry project-local MCP servers.",
    )
    parser.add_argument("--lsof-fixture", type=Path, default=None)
    parser.add_argument("--launch-agents-dir", type=Path, default=None)
    parser.add_argument(
        "--plugin-lane-json",
        action="append",
        type=Path,
        default=[],
        help="Optional external plugin lane JSON file (repeatable).",
    )
    parser.add_argument(
        "--plugin-dir",
        type=Path,
        default=None,
        help="Optional directory of *.json external plugin lane descriptors.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    reports_dir = args.reports_dir or default_reports_dir()
    out_json = args.output_json or (reports_dir / "sota-ecosystem-lead-manifest-latest.json")
    out_md = args.output_md or (reports_dir / "sota-ecosystem-lead-manifest-latest.md")

    env_scopes = [
        s.strip() for s in os.environ.get("SOTA_ALLOWED_MCP_SCOPES", "").split(",") if s.strip()
    ]
    allowed_scopes = frozenset([*env_scopes, *args.allowed_mcp_scope])

    plugin_paths: list[Path] = list(args.plugin_lane_json)
    eff_plugin_dir = args.plugin_dir or (
        Path(os.environ["SOTA_MANIFEST_PLUGIN_DIR"]).expanduser()
        if os.environ.get("SOTA_MANIFEST_PLUGIN_DIR", "").strip()
        else None
    )
    if eff_plugin_dir is not None and eff_plugin_dir.is_dir():
        plugin_paths.extend(sorted(eff_plugin_dir.glob("*.json")))

    manifest = build_manifest(
        reports_dir=reports_dir,
        offline=args.offline,
        remote_ssh_host=args.remote_ssh_host,
        remote_ssh_port=args.remote_ssh_port,
        remote_probe_json=args.remote_probe_json,
        orca_bots_json=args.orca_bots_json,
        eval_wave_json=args.eval_wave_json,
        lead_groups_json=args.lead_groups_json,
        claude_config_path=args.claude_config_path,
        allowed_mcp_scopes=allowed_scopes,
        lsof_fixture=args.lsof_fixture,
        launch_agents_dir=args.launch_agents_dir,
        plugin_lane_paths=plugin_paths,
    )

    if args.no_write:
        print(json.dumps(manifest, indent=2))
        return 0

    json_text = json.dumps(manifest, indent=2) + "\n"
    md_text = render_markdown_report(manifest)
    json_sha = _atomic_write_text_0600(out_json, json_text)
    md_sha = _atomic_write_text_0600(out_md, md_text)
    print(
        json.dumps(
            {
                "schema_version": manifest["schema_version"],
                "overall_verdict": manifest["summary"]["overall_verdict"],
                "lanes_healthy": manifest["summary"]["lanes_healthy"],
                "lanes_present": manifest["summary"]["lanes_present"],
                "output_json": str(out_json),
                "output_json_sha256": json_sha,
                "output_md": str(out_md),
                "output_md_sha256": md_sha,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
