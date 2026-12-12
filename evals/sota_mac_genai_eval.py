#!/usr/bin/env python3
"""Mac Layer-A Typed Pydantic v2 + OTel gen_ai.* Foundation Artifact Evaluator.

Read-only, zero-secret, zero-broker-port evaluator for domain-neutral Layer-A Mac
operational manifests (``ADR-0001`` / ``ADR-0002``, ``MAC_BROKER_PORTS=0``):
  1. ``sota-ecosystem-lead-manifest-latest.json``
  2. Optional external domain-assertion hook JSON (``--extra-assertions-json`` or
     ``SOTA_EVAL_EXTRA_ASSERTIONS_JSON``)

Enforces 6 strict typed HARD_GATE assertions via upstream Pydantic v2 models:
  1. ``mac_broker_ports_zero``
  2. ``layer_a_domain_neutrality``
  3. ``loopback_only_isolation``
  4. ``upstream_framework_wiring_honesty``
  5. ``anti_false_green_degraded_honesty``
  6. ``upstream_convergence_policy_always`` (with fail-closed live-home enforcement:
     ``synthetic_fixture_fail_soft`` NEVER applies to live homes/repos, explicit
     ``--repo-root``, or Promptfoo ``mode="live"``)

Builds a canonical OTLP/HTTP JSON ``gen_ai.*`` span payload (recording a real span via
upstream ``opentelemetry-sdk``), optionally exports to loopback ``:4318/v1/traces``
(local or explicitly configured remote SSH loopback), and persists an atomic ``0o600``
secret-redacted receipt.

Run via locked uv (zero ``--with``):
  ``uv run --locked --group genai-eval python evals/sota_mac_genai_eval.py --promptfoo-mode``
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "mac.sota-genai-eval.v1"
DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOOPBACK_OTLP_URL = "http://127.0.0.1:4318/v1/traces"
DEFAULT_SSH_PORT = 2222

AUDITED_ARTIFACT_FILES: tuple[str, ...] = ("sota-ecosystem-lead-manifest-latest.json",)

REQUIRED_SOTA_MATRIX_COMPONENTS: tuple[str, ...] = (
    "mlflow",
    "otel_collector",
    "pydantic_ai",
    "dbos",
    "promptfoo",
    "inspect_ai",
    "dspy_gepa",
    "harbor",
)

CORE_PERSISTENT_SOTA_COMPONENTS: frozenset[str] = frozenset(
    {
        "mlflow",
        "otel_collector",
        "pydantic_ai",
        "dbos",
        "promptfoo",
        "dspy_gepa",
    }
)

VALID_SOTA_WIRING_STATES: frozenset[str] = frozenset(
    {
        "LIVE_WIRED_RUNTIME",
        "LIVE_SMOKE_PROVEN",
        "ONE_OFF_BATCH",
        "STAGED_STOPPED",
        "PINNED_ONLY",
        "RETIRED_REMOVED",
    }
)

DEFAULT_POLICY_DOC_FILES: tuple[str, ...] = ("AGENTS.md", "core/CHARTER.md")
DEFAULT_POLICY_REQUIRED_TOKENS: tuple[str, ...] = ("upstream", "mac_broker_ports=0")

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{20,}"),
)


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
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else DEFAULT_SSH_PORT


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


def _redacted_ssh_target(target: str, port: int) -> str:
    """Receipt-safe SSH target: never emit raw ``user@host``."""
    digest = hashlib.sha256(target.encode("utf-8")).hexdigest()[:12]
    return f"ssh://sha256-{digest}:{port}"


_SSH_ENV_TARGET_VARS: tuple[str, ...] = (
    "ORCA_REMOTE_SSH_TARGET",
    "WSL_SSH_TARGET",
    "NOESIS_TAILSCALE_HOST",
)

# Generic SSH/receipt words excluded only from implicit USER/LOGNAME env fallback
# (never excluded when supplied explicitly via user@host or ssh -G user).
_IMPLICIT_USER_STOPWORDS: frozenset[str] = frozenset(
    {
        "after",
        "command",
        "connect",
        "denied",
        "err",
        "error",
        "failed",
        "host",
        "http",
        "ok",
        "operation",
        "out",
        "permission",
        "port",
        "rc",
        "seconds",
        "ssh",
        "status",
        "timed",
        "timeout",
        "user",
    }
)

_SSH_DIAGNOSTIC_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)\b(permanently\s+added)\s+(['\"])(?!<redacted>\2)[^'\"\r\n]+\2"),
        r"\1 \2<redacted>\2",
    ),
    (
        re.compile(r"(?i)\b(authenticity\s+of\s+host)\s+(['\"])(?!<redacted>\2)[^'\"\r\n]+\2"),
        r"\1 \2<redacted>\2",
    ),
    (
        re.compile(
            r"(?i)\b(connect to host|resolve hostname|for host)\s+"
            r"(?!<redacted>)(?:\[[0-9A-Fa-f:%]+\]|[^\s:;,()'\"\]]+)"
        ),
        r"\1 <redacted>",
    ),
    (
        re.compile(
            r"(?i)\b((?:invalid|unknown|illegal)\s+user|for\s+user)\s+(?!<redacted>)([A-Za-z0-9._-]+)"
        ),
        r"\1 <redacted>",
    ),
    (
        re.compile(
            r"(?i)(?<![A-Za-z0-9._-])(?!<redacted>)[A-Za-z0-9._-]+@(?!<redacted>)(?:\[[0-9A-Fa-f:%]+\]|[A-Za-z0-9.-]+)"
        ),
        "<redacted>",
    ),
)


def _extract_target_parts(spec: str) -> tuple[list[str], list[str]]:
    """Split an SSH target or host spec into host/target tokens and explicit user tokens."""
    hosts: list[str] = []
    users: list[str] = []
    clean = spec.strip()
    if not clean:
        return hosts, users
    hosts.append(clean)
    if "@" in clean:
        raw_user, _, raw_host = clean.rpartition("@")
        if raw_host.strip():
            hosts.append(raw_host.strip())
        if raw_user.strip():
            users.append(raw_user.strip())
    return hosts, users


def _parse_ssh_g_output(stdout_raw: bytes | str | None) -> tuple[list[str], list[str]]:
    """Parse complete or partial ``ssh -G`` output into resolved host and user tokens."""
    if not stdout_raw:
        return [], []
    stdout_txt = (
        stdout_raw.decode("utf-8", "replace") if isinstance(stdout_raw, bytes) else str(stdout_raw)
    )
    resolved_hosts: list[str] = []
    resolved_users: list[str] = []
    for line in stdout_txt.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        key, val = parts[0].lower(), parts[1].strip()
        if not val:
            continue
        if key in {"hostname", "host"} or (key == "hostkeyalias" and val.lower() != "none"):
            resolved_hosts.append(val)
        elif key == "user":
            resolved_users.append(val)
        elif key == "proxyjump" and val.lower() != "none":
            for hop in val.split(","):
                hop_clean = hop.strip()
                if not hop_clean:
                    continue
                hop_base = re.sub(r":\d+$", "", hop_clean)
                hop_hosts, hop_users = _extract_target_parts(hop_base)
                resolved_hosts.extend(hop_hosts)
                resolved_users.extend(hop_users)
    return resolved_hosts, resolved_users


def _dedupe_ci(values: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for val in values:
        stripped = val.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(stripped)
    return tuple(out)


def _resolve_ssh_scrub_details(target: str, port: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve host/compound tokens and standalone user tokens (timeout/partial-output safe)."""
    host_tokens: list[str] = []
    user_tokens: list[str] = []

    in_hosts, in_users = _extract_target_parts(target)
    host_tokens.extend(in_hosts)
    user_tokens.extend(in_users)

    for env_name in _SSH_ENV_TARGET_VARS:
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            env_hosts, env_users = _extract_target_parts(env_val)
            host_tokens.extend(env_hosts)
            user_tokens.extend(env_users)

    stdout_raw: bytes | str | None = None
    if _ssh_target_ok(target, port):
        probe_cmd = ["ssh", "-G", "-p", str(port), "--", target]
        try:
            proc = subprocess.run(
                probe_cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            stdout_raw = proc.stdout
        except subprocess.TimeoutExpired as exc:
            stdout_raw = exc.stdout if exc.stdout is not None else exc.output
        except (OSError, subprocess.SubprocessError):
            stdout_raw = None

    resolved_hosts, resolved_users = _parse_ssh_g_output(stdout_raw)
    host_tokens.extend(resolved_hosts)
    user_tokens.extend(resolved_users)

    for env_user_key in ("USER", "LOGNAME"):
        local_user = os.environ.get(env_user_key, "").strip()
        if local_user and local_user.lower() not in _IMPLICIT_USER_STOPWORDS:
            user_tokens.append(local_user)

    unique_users = _dedupe_ci(user_tokens)
    base_hosts = _dedupe_ci(host_tokens)
    combined_hosts: list[str] = []
    for u in unique_users:
        for h in base_hosts:
            if "@" not in h:
                combined_hosts.append(f"{u}@{h}")
    combined_hosts.extend(base_hosts)
    return _dedupe_ci(combined_hosts), unique_users


def _resolve_ssh_scrub_tokens(target: str, port: int) -> tuple[str, ...]:
    """Best-effort ``ssh -G`` lookup for resolved host, ``user@host``, and user tokens."""
    host_tokens, user_tokens = _resolve_ssh_scrub_details(target, port)
    return _dedupe_ci([*host_tokens, *user_tokens])


def _scrub_ssh_diagnostic_patterns(text: str) -> str:
    """Defense-in-depth scrubbing for OpenSSH host/user diagnostic messages."""
    out = text
    for pattern, repl in _SSH_DIAGNOSTIC_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def _scrub_host(
    raw: bytes | str | None,
    target: str,
    *,
    extra_tokens: tuple[str, ...] = (),
    user_tokens: tuple[str, ...] = (),
    scrub_ssh_diagnostics: bool = False,
) -> str:
    """Decode ssh stderr/errors and drop host/user tokens case-insensitively and boundary-safely."""
    if raw is None:
        text = ""
    elif isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = raw
    if not text:
        return text

    # Track whether each token requires strict word/delimiter boundaries.
    # Standalone usernames and single-label/short tokens always require boundary guards
    # so unrelated dictionary words or snake_case/kebab-case receipt keys are never corrupted.
    token_boundary_map: dict[str, tuple[str, bool]] = {}

    def _register(tok: str, *, boundary_guarded: bool) -> None:
        stripped = tok.strip()
        if not stripped:
            return
        low = stripped.lower()
        existing = token_boundary_map.get(low)
        if existing is None:
            token_boundary_map[low] = (stripped, boundary_guarded)
        elif boundary_guarded and not existing[1]:
            token_boundary_map[low] = (existing[0], True)

    def _is_single_label_or_short(tok: str) -> bool:
        return len(tok) < 3 or not any(ch in tok for ch in ("@", ".", ":"))

    in_hosts, in_users = _extract_target_parts(target)
    for tok in in_hosts:
        _register(tok, boundary_guarded=_is_single_label_or_short(tok))
    for tok in in_users:
        _register(tok, boundary_guarded=True)

    for tok in extra_tokens:
        stripped = tok.strip()
        if not stripped:
            continue
        if "@" in stripped:
            _register(stripped, boundary_guarded=False)
            ex_hosts, ex_users = _extract_target_parts(stripped)
            for h in ex_hosts:
                _register(h, boundary_guarded=_is_single_label_or_short(h))
            for u in ex_users:
                _register(u, boundary_guarded=True)
        else:
            _register(stripped, boundary_guarded=_is_single_label_or_short(stripped))

    for tok in user_tokens:
        _register(tok, boundary_guarded=True)

    if token_boundary_map:
        ordered = sorted(
            token_boundary_map.values(),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        pattern_parts: list[str] = []
        for tok, guarded in ordered:
            escaped = re.escape(tok)
            if guarded:
                pattern_parts.append(rf"(?<![A-Za-z0-9_-]){escaped}(?![A-Za-z0-9_-])")
            else:
                pattern_parts.append(escaped)
        combined = re.compile("|".join(pattern_parts), re.IGNORECASE)
        text = combined.sub("<redacted>", text)

    if scrub_ssh_diagnostics:
        text = _scrub_ssh_diagnostic_patterns(text)
    return text


class AssertionResult(BaseModel):
    """Typed single-assertion evaluation outcome."""

    model_config = ConfigDict(extra="forbid")

    assertion_id: str
    title: str
    passed: bool
    severity: Literal["HARD_GATE", "ADVISORY"] = "HARD_GATE"
    artifact: str
    observed: dict[str, Any] = Field(default_factory=dict)
    reason: str


class GenAiUsageMetrics(BaseModel):
    """Token and API cost accounting following OTel gen_ai.usage.*."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    api_cost_usd: float = Field(default=0.0, ge=0.0)
    meter_mode: Literal["local_deterministic_zero_cost", "live_metered_api"] = (
        "local_deterministic_zero_cost"
    )


class OtlpExportStatus(BaseModel):
    """Empirical OTLP export outcome (fail-closed, loopback-only)."""

    model_config = ConfigDict(extra="forbid")

    attempted: bool = False
    target: str | None = None
    http_status: int | None = None
    exported_ok: bool = False
    detail: str = "not_requested"


class UpstreamRuntimeInventory(BaseModel):
    """Empirical presence of verified upstream Python libraries."""

    model_config = ConfigDict(extra="forbid")

    pydantic: str | None = None
    pydantic_ai: str | None = None
    opentelemetry_api: str | None = None
    opentelemetry_sdk: str | None = None
    otel_sdk_span_recorded: bool = False


class OtelGenAiSpanSummary(BaseModel):
    """Compact summary of emitted OTel gen_ai.* semantic-convention span."""

    model_config = ConfigDict(extra="forbid")

    trace_id: str
    span_id: str
    span_name: str
    attributes: dict[str, Any]


class MacGenAiEvalReceipt(BaseModel):
    """Top-level typed receipt persisted atomically at 0o600."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    generated_utc: str
    reports_dir: str
    domain_neutral_enforced: bool = True
    mac_broker_ports: int | None = None
    overall_verdict: Literal["PASS", "FAIL"]
    assertions_passed: int = Field(ge=0)
    assertions_total: int = Field(ge=0)
    failed_assertion_ids: list[str] = Field(default_factory=list)
    assertions: list[AssertionResult]
    artifacts_audited: list[str]
    upstream_runtime_inventory: UpstreamRuntimeInventory
    usage: GenAiUsageMetrics
    otel_gen_ai_span_summary: OtelGenAiSpanSummary
    otlp_payload: dict[str, Any]
    otlp_export: OtlpExportStatus = Field(default_factory=OtlpExportStatus)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("secret", "password", "api_key", "apikey", "private_key")):
                continue
            out[str(k)] = _redact_obj(v)
        return out
    return obj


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


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _safe_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _pkg_version(dist_names: tuple[str, ...]) -> str | None:
    for name in dist_names:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return None


def detect_upstream_runtime_inventory() -> UpstreamRuntimeInventory:
    return UpstreamRuntimeInventory(
        pydantic=_pkg_version(("pydantic",)),
        pydantic_ai=_pkg_version(("pydantic-ai", "pydantic-ai-slim")),
        opentelemetry_api=_pkg_version(("opentelemetry-api",)),
        opentelemetry_sdk=_pkg_version(("opentelemetry-sdk",)),
        otel_sdk_span_recorded=False,
    )


def _read_artifact_json(path: Path) -> tuple[dict[str, Any] | None, str | None, int]:
    if not path.is_file():
        return None, f"missing:{path.name}", 0
    try:
        raw = path.read_text(encoding="utf-8")
        doc = json.loads(raw)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return None, f"invalid_json:{path.name}:{exc}", 0
    if not isinstance(doc, dict):
        return None, f"non_object_json:{path.name}", len(raw)
    return doc, None, len(raw)


def _assert_mac_broker_ports_zero(
    eco: dict[str, Any] | None,
) -> tuple[AssertionResult, int | None]:
    reasons: list[str] = []
    inv_ports: int | None = None
    mac_lane_ports: int | None = None
    fleet_ports: int | None = None
    port_hits: list[Any] = []

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        inv = _as_dict(eco.get("invariants"))
        inv_ports = _safe_int(inv.get("mac_broker_ports"))
        if inv_ports != 0:
            reasons.append(f"invariants.mac_broker_ports={inv_ports!r}")

        lanes = _as_dict(eco.get("lanes"))
        mac_lane = _as_dict(lanes.get("mac_foundation_isolation"))
        mac_lane_ports = _safe_int(mac_lane.get("mac_broker_ports"))
        if mac_lane_ports != 0:
            reasons.append(f"mac_foundation_isolation.mac_broker_ports={mac_lane_ports!r}")
        port_hits = list(mac_lane.get("broker_port_hits") or [])
        if port_hits:
            reasons.append(f"broker_port_hits_non_empty:{len(port_hits)}")

        fleet = _as_dict(lanes.get("fleet_and_harness"))
        mac_iso = _as_dict(fleet.get("mac_isolation"))
        fleet_ports = _safe_int(mac_iso.get("mac_broker_ports"))
        if fleet_ports != 0:
            reasons.append(f"fleet.mac_isolation.mac_broker_ports={fleet_ports!r}")

    passed = len(reasons) == 0
    reported_ports = inv_ports if inv_ports is not None else mac_lane_ports
    return (
        AssertionResult(
            assertion_id="mac_broker_ports_zero",
            title="MAC_BROKER_PORTS=0 Enforced Across Mac Foundation & Fleet",
            passed=passed,
            artifact=AUDITED_ARTIFACT_FILES[0],
            observed={
                "invariants_mac_broker_ports": inv_ports,
                "mac_lane_broker_ports": mac_lane_ports,
                "fleet_mac_broker_ports": fleet_ports,
                "broker_port_hits_count": len(port_hits),
            },
            reason="PASS: MAC_BROKER_PORTS=0 and 0 forbidden port hits"
            if passed
            else "; ".join(reasons),
        ),
        reported_ports,
    )


def _assert_layer_a_domain_neutrality(eco: dict[str, Any] | None) -> AssertionResult:
    reasons: list[str] = []
    bleed_count: int | None = None
    domain_neutral: Any = None
    unexpected_scopes: list[Any] = []

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        domain_neutral = eco.get("domain_neutral_enforced")
        if domain_neutral is not True:
            reasons.append(f"domain_neutral_enforced={domain_neutral!r}")
        inv = _as_dict(eco.get("invariants"))
        bleed_count = _safe_int(inv.get("domain_bleed_count"))
        if bleed_count != 0:
            reasons.append(f"invariants.domain_bleed_count={bleed_count!r}")
        lanes = _as_dict(eco.get("lanes"))
        mac_lane = _as_dict(lanes.get("mac_foundation_isolation"))
        mcp_iso = _as_dict(mac_lane.get("mcp_isolation"))
        if mcp_iso.get("isolation_verified") is not True:
            reasons.append(
                f"mcp_isolation.isolation_verified={mcp_iso.get('isolation_verified')!r}"
            )
        unexpected_scopes = list(mcp_iso.get("unexpected_project_scopes") or [])
        if unexpected_scopes:
            reasons.append(f"unexpected_mcp_scopes:{len(unexpected_scopes)}")
        root_unexpected = list(mcp_iso.get("root_unexpected_servers") or [])
        if root_unexpected:
            reasons.append(
                f"root_unexpected_mcp_servers:{','.join(str(x) for x in root_unexpected)}"
            )

    passed = len(reasons) == 0
    return AssertionResult(
        assertion_id="layer_a_domain_neutrality",
        title="Layer-A Domain Neutrality & Zero Global MCP Bleed (ADR-0001)",
        passed=passed,
        artifact=AUDITED_ARTIFACT_FILES[0],
        observed={
            "domain_neutral_enforced": domain_neutral,
            "domain_bleed_count": bleed_count,
            "unexpected_scopes_count": len(unexpected_scopes),
        },
        reason="PASS: Layer-A domain neutrality enforced with 0 global MCP bleed"
        if passed
        else "; ".join(reasons),
    )


def _assert_loopback_only_isolation(eco: dict[str, Any] | None) -> AssertionResult:
    reasons: list[str] = []
    wildcard_count: int | None = None
    viewer_bots: int | None = None

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        inv = _as_dict(eco.get("invariants"))
        wildcard_count = _safe_int(inv.get("wildcard_portal_binds_count"))
        if wildcard_count != 0:
            reasons.append(f"wildcard_portal_binds_count={wildcard_count!r}")
        viewer_bots = _safe_int(inv.get("viewer_option_a_local_bots_count"))
        if viewer_bots != 0:
            reasons.append(f"viewer_option_a_local_bots_count={viewer_bots!r}")
        lanes = _as_dict(eco.get("lanes"))
        mac_lane = _as_dict(lanes.get("mac_foundation_isolation"))
        if list(mac_lane.get("wildcard_portal_hits") or []):
            reasons.append("wildcard_portal_hits_non_empty")
        if list(mac_lane.get("airplay_conflict_hits") or []):
            reasons.append("airplay_port_conflict_detected")
        la_pins = _as_dict(mac_lane.get("launchagent_pins"))
        for name, meta in la_pins.items():
            if isinstance(meta, dict) and meta.get("wildcard_bind") is True:
                reasons.append(f"launchagent_wildcard_bind:{name}")

    passed = len(reasons) == 0
    return AssertionResult(
        assertion_id="loopback_only_isolation",
        title="Loopback-Only Portal Isolation, AirPlay Safety & Option A Viewer Guard",
        passed=passed,
        artifact=AUDITED_ARTIFACT_FILES[0],
        observed={
            "wildcard_portal_binds_count": wildcard_count,
            "viewer_option_a_local_bots_count": viewer_bots,
        },
        reason="PASS: 0 wildcard portal binds, 0 AirPlay conflicts, 0 viewer local bots"
        if passed
        else "; ".join(reasons),
    )


def _assert_upstream_framework_wiring_honesty(eco: dict[str, Any] | None) -> AssertionResult:
    reasons: list[str] = []
    unwired_components: list[str] = []
    seen_cids: set[str] = set()
    harbor_state: str | None = None

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        lanes = _as_dict(eco.get("lanes"))
        fw_lane = _as_dict(lanes.get("sota_frameworks_eval"))
        matrix = fw_lane.get("framework_wiring_matrix")
        if not isinstance(matrix, list) or not matrix:
            reasons.append("missing_framework_wiring_matrix")
        else:
            invalid_states: list[str] = []
            for row in matrix:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("component_id") or "")
                state = str(row.get("wiring_state") or "")
                if cid:
                    seen_cids.add(cid)
                if state not in VALID_SOTA_WIRING_STATES:
                    invalid_states.append(f"{cid or 'unknown'}={state!r}")
                if cid == "harbor":
                    harbor_state = state
                    if state != "RETIRED_REMOVED":
                        reasons.append(f"harbor_not_retired_removed:{state!r}")
                    if row.get("persistent_required") is True:
                        reasons.append("harbor_persistent_required_true")
                elif cid in CORE_PERSISTENT_SOTA_COMPONENTS and state != "LIVE_WIRED_RUNTIME":
                    unwired_components.append(cid)
            if invalid_states:
                reasons.append(f"invalid_wiring_states:{','.join(invalid_states)}")
            missing_cids = [c for c in REQUIRED_SOTA_MATRIX_COMPONENTS if c not in seen_cids]
            if missing_cids:
                reasons.append(f"incomplete_wiring_matrix:{','.join(missing_cids)}")
            if unwired_components:
                reasons.append(
                    f"unwired_persistent_sota_runtimes:{','.join(sorted(unwired_components))}"
                )

    passed = len(reasons) == 0
    return AssertionResult(
        assertion_id="upstream_framework_wiring_honesty",
        title="Upstream SOTA Framework Wiring Completeness & Retired Overlap Enforcement",
        passed=passed,
        artifact=AUDITED_ARTIFACT_FILES[0],
        observed={
            "components_seen": sorted(seen_cids),
            "harbor_wiring_state": harbor_state,
            "unwired_persistent_components": sorted(unwired_components),
        },
        reason="PASS: all required persistent SOTA runtimes wired & retired overlaps removed"
        if passed
        else "; ".join(reasons),
    )


def _assert_anti_false_green_honesty(eco: dict[str, Any] | None) -> AssertionResult:
    reasons: list[str] = []
    overall_verdict: str | None = None
    degraded_reasons: list[str] = []
    unwired_components: list[str] = []

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        summary = _as_dict(eco.get("summary"))
        inv = _as_dict(eco.get("invariants"))
        lanes = _as_dict(eco.get("lanes"))
        overall_verdict = str(summary.get("overall_verdict") or "")
        degraded_reasons = [str(r) for r in (summary.get("degraded_reasons") or []) if r]

        if overall_verdict not in ("HEALTHY", "DEGRADED"):
            reasons.append(f"invalid_overall_verdict:{overall_verdict!r}")

        unhealthy_lanes = [
            str(lid)
            for lid, lobj in lanes.items()
            if isinstance(lobj, dict) and str(lobj.get("status") or "").upper() != "HEALTHY"
        ]
        should_be_degraded = bool(
            unhealthy_lanes or degraded_reasons or inv.get("all_invariants_ok") is False
        )
        if should_be_degraded and overall_verdict != "DEGRADED":
            reasons.append(
                f"false_green_overall_verdict={overall_verdict!r}_with_unhealthy={unhealthy_lanes}"
            )

        fw_lane = _as_dict(lanes.get("sota_frameworks_eval"))
        matrix = fw_lane.get("framework_wiring_matrix")
        if isinstance(matrix, list):
            for row in matrix:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("component_id") or "")
                state = str(row.get("wiring_state") or "")
                if cid in CORE_PERSISTENT_SOTA_COMPONENTS and state != "LIVE_WIRED_RUNTIME":
                    unwired_components.append(cid)
            if unwired_components:
                if str(fw_lane.get("status") or "").upper() != "DEGRADED":
                    reasons.append(
                        f"false_green_frameworks_lane_with_unwired:{','.join(sorted(unwired_components))}"
                    )
                reported_unwired: set[str] = set()
                for r in degraded_reasons:
                    if "sota_persistent_runtimes_unwired:" in r:
                        tail = r.split("sota_persistent_runtimes_unwired:", 1)[1]
                        for tok in tail.split(","):
                            if tok.strip():
                                reported_unwired.add(tok.strip())
                missing_reports = [c for c in unwired_components if c not in reported_unwired]
                if missing_reports:
                    reasons.append(
                        f"unreported_unwired_components:{','.join(sorted(missing_reports))}"
                    )
                if overall_verdict != "DEGRADED":
                    reasons.append("false_green_summary_with_unwired_sota_runtimes")

    passed = len(reasons) == 0
    return AssertionResult(
        assertion_id="anti_false_green_degraded_honesty",
        title="Anti-False-Green Degraded Verdict Honesty",
        passed=passed,
        artifact=AUDITED_ARTIFACT_FILES[0],
        observed={
            "overall_verdict": overall_verdict,
            "degraded_reasons_count": len(degraded_reasons),
            "unwired_persistent_components": sorted(unwired_components),
        },
        reason="PASS: anti-false-green verdict and degraded_reasons are consistent"
        if passed
        else "; ".join(reasons),
    )


def _is_live_reports_dir(reports_dir: Path) -> bool:
    """Return True if reports_dir targets the live reports dir or resides in the repo root."""
    candidates: list[Path] = []
    with contextlib.suppress(OSError):
        candidates.append(reports_dir.resolve())
    candidates.append(Path(os.path.abspath(str(reports_dir))))

    live_reports = default_reports_dir()
    target_reports: list[Path] = [Path(os.path.abspath(str(live_reports)))]
    target_roots: list[Path] = [Path(os.path.abspath(str(DEFAULT_REPO_ROOT)))]
    with contextlib.suppress(OSError):
        target_reports.append(live_reports.resolve())
    with contextlib.suppress(OSError):
        target_roots.append(DEFAULT_REPO_ROOT.resolve())

    for cand in candidates:
        for rep in target_reports:
            if cand == rep or cand.is_relative_to(rep):
                return True
        for root in target_roots:
            if cand == root or cand.is_relative_to(root):
                return True
    with contextlib.suppress(OSError):
        if (
            reports_dir.exists()
            and live_reports.exists()
            and os.path.samefile(reports_dir, live_reports)
        ):
            return True
    return False


def _resolve_policy_docs_root(
    reports_dir: Path,
    repo_root: Path | None,
    *,
    force_strict: bool = False,
    policy_doc_files: tuple[str, ...] = DEFAULT_POLICY_DOC_FILES,
) -> tuple[Path | None, bool]:
    """Resolve effective repo root for strict upstream-convergence policy verification.

    Strict (never fail-soft) whenever:
    - ``repo_root`` is explicitly supplied;
    - ``reports_dir`` targets ``default_reports_dir()`` or resides inside ``DEFAULT_REPO_ROOT``;
    - ``force_strict=True`` (e.g., Promptfoo ``mode="live"``);
    - a custom directory layout contains any configured policy doc alongside reports.

    ``synthetic_fixture_fail_soft`` is permitted ONLY for isolated synthetic fixtures
    strictly outside live homes/repos.
    """
    if repo_root is not None:
        return repo_root, True
    if _is_live_reports_dir(reports_dir):
        return DEFAULT_REPO_ROOT, True
    candidate = reports_dir.parent.parent
    if force_strict:
        return candidate, True
    if any((candidate / rel).exists() for rel in policy_doc_files):
        return candidate, True
    return None, False


def _check_policy_doc(
    path: Path,
    label: str,
    required_tokens: tuple[str, ...],
) -> tuple[bool, list[str]]:
    if not path.is_file():
        return False, [f"missing_{label}"]
    try:
        text_l = path.read_text(encoding="utf-8").lower()
    except OSError as exc:
        return False, [f"unreadable_{label}:{exc}"]
    missing_toks = [tok for tok in required_tokens if tok.lower() not in text_l]
    if missing_toks:
        return False, [f"{label}_missing_policy_tokens:{','.join(missing_toks)}"]
    return True, []


def _assert_upstream_convergence_policy(
    eco: dict[str, Any] | None,
    *,
    repo_root: Path | None = None,
    require_policy_docs: bool = False,
    policy_doc_files: tuple[str, ...] = DEFAULT_POLICY_DOC_FILES,
    required_tokens: tuple[str, ...] = DEFAULT_POLICY_REQUIRED_TOKENS,
) -> AssertionResult:
    """6th HARD GATE: Upstream-Only SOTA Convergence Policy & Fail-Closed Live Enforcement."""
    reasons: list[str] = []
    doc_results: dict[str, bool] = {}
    policy_docs_mode = "synthetic_fixture_fail_soft"

    if require_policy_docs:
        policy_docs_mode = "strict_enforced"
        effective_root = repo_root if repo_root is not None else DEFAULT_REPO_ROOT
        for rel in policy_doc_files:
            label = rel.replace("/", "_").replace(".", "_").lower()
            ok, errs = _check_policy_doc(effective_root / rel, label, required_tokens)
            doc_results[rel] = ok
            reasons.extend(errs)

    all_invariants_ok: bool | None = None
    mac_broker_ports: int | None = None
    harbor_retired: bool | None = None
    unwired_persistent: list[str] = []

    if eco is None:
        reasons.append("missing_ecosystem_manifest")
    else:
        inv = _as_dict(eco.get("invariants"))
        all_invariants_ok = (
            inv.get("all_invariants_ok") if isinstance(inv.get("all_invariants_ok"), bool) else None
        )
        if all_invariants_ok is not True:
            reasons.append(f"all_invariants_ok={inv.get('all_invariants_ok')!r}")
        mac_broker_ports = _safe_int(inv.get("mac_broker_ports"))
        if mac_broker_ports != 0:
            reasons.append(f"invariants.mac_broker_ports={mac_broker_ports!r}")

        conv = _as_dict(eco.get("upstream_convergence"))
        if conv:
            if conv.get("upstream_only_osi") is False:
                reasons.append("upstream_convergence.upstream_only_osi=false")
            if conv.get("harbor_retired") is False:
                reasons.append("upstream_convergence.harbor_retired=false")
            if conv.get("all_invariants_ok") is False:
                reasons.append("upstream_convergence.all_invariants_ok=false")
            harbor_retired = (
                conv.get("harbor_retired") if isinstance(conv.get("harbor_retired"), bool) else None
            )
            raw_unwired = conv.get("unwired_persistent_runtimes")
            if isinstance(raw_unwired, list):
                unwired_persistent = sorted(str(x) for x in raw_unwired if str(x).strip())
                if unwired_persistent:
                    reasons.append(f"unwired_persistent_runtimes:{','.join(unwired_persistent)}")

    passed = len(reasons) == 0
    return AssertionResult(
        assertion_id="upstream_convergence_policy_always",
        title="Upstream-Only SOTA Convergence Policy & Fail-Closed Live Doc Enforcement (ADR-0002)",
        passed=passed,
        artifact="AGENTS.md + core/CHARTER.md + sota-ecosystem-lead-manifest-latest.json",
        observed={
            "policy_docs_mode": policy_docs_mode,
            "policy_docs_verified": doc_results,
            "all_invariants_ok": all_invariants_ok,
            "harbor_retired": harbor_retired,
            "unwired_persistent_runtimes": unwired_persistent,
            "mac_broker_ports": mac_broker_ports,
        },
        reason=f"PASS: upstream convergence verified ({policy_docs_mode}), all_invariants_ok=true"
        if passed
        else "; ".join(reasons),
    )


def _load_extra_assertions(path: Path | None) -> list[AssertionResult]:
    if path is None:
        return []
    if not path.is_file():
        return [
            AssertionResult(
                assertion_id="external_assertions_hook",
                title="External Domain Assertions Hook",
                passed=False,
                artifact=str(path.name),
                reason=f"missing_extra_assertions_file:{path.name}",
            )
        ]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("assertions") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            raise ValueError("expected list of AssertionResult objects")
        return [AssertionResult.model_validate(item) for item in items]
    except Exception as exc:
        return [
            AssertionResult(
                assertion_id="external_assertions_hook",
                title="External Domain Assertions Hook",
                passed=False,
                artifact=str(path.name),
                reason=f"invalid_extra_assertions_json:{exc}",
            )
        ]


def _otlp_attr(key: str, val: Any) -> dict[str, Any]:
    if isinstance(val, bool):
        return {"key": key, "value": {"boolValue": val}}
    if isinstance(val, int):
        return {"key": key, "value": {"intValue": str(val)}}
    if isinstance(val, float):
        if math.isfinite(val):
            return {"key": key, "value": {"doubleValue": val}}
        return {"key": key, "value": {"stringValue": str(val)}}
    return {"key": key, "value": {"stringValue": str(val)}}


def build_otel_gen_ai_span(
    *,
    assertions: list[AssertionResult],
    usage: GenAiUsageMetrics,
    verdict: Literal["PASS", "FAIL"],
    inventory: UpstreamRuntimeInventory,
    mac_broker_ports: int | None = None,
) -> tuple[OtelGenAiSpanSummary, dict[str, Any], bool]:
    """Emit OTel gen_ai.* span via upstream opentelemetry-sdk when installed."""
    start_ns = time.time_ns()
    failed_ids = [a.assertion_id for a in assertions if not a.passed]
    span_name = "gen_ai.eval.mac_foundation_artifacts"
    attrs: dict[str, Any] = {
        "gen_ai.system": "mac_sota_pydantic_eval",
        "gen_ai.operation.name": "evaluate_artifacts",
        "gen_ai.request.model": "deterministic-pydantic-v2-validator",
        "gen_ai.usage.input_tokens": usage.input_tokens,
        "gen_ai.usage.output_tokens": usage.output_tokens,
        "gen_ai.eval.suite": "mac_sota_foundation_artifacts_6gate",
        "gen_ai.eval.verdict": verdict,
        "gen_ai.eval.passed_count": sum(1 for a in assertions if a.passed),
        "gen_ai.eval.total_count": len(assertions),
        "gen_ai.eval.failed_assertions": ",".join(failed_ids) if failed_ids else "none",
        "mac_sota.domain_neutral": True,
        "mac_sota.mac_broker_ports": mac_broker_ports if mac_broker_ports is not None else -1,
    }

    trace_id_hex = ""
    span_id_hex = ""
    end_ns = time.time_ns()
    sdk_recorded = False

    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
            InMemorySpanExporter,
        )
        from opentelemetry.trace import Status, StatusCode

        exporter = InMemorySpanExporter()
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": "mac-sota-genai-eval",
                    "service.version": SCHEMA_VERSION,
                    "deployment.environment": "mac-layer-a-foundation",
                }
            )
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer("mac_sota.genai_eval", "1.0.0")
        with tracer.start_as_current_span(span_name) as span:
            for k, v in attrs.items():
                span.set_attribute(k, v)
            if verdict == "PASS":
                span.set_status(Status(StatusCode.OK))
            else:
                span.set_status(Status(StatusCode.ERROR, "; ".join(failed_ids)))
        finished = exporter.get_finished_spans()
        provider.shutdown()
        if finished:
            sp = finished[-1]
            ctx = sp.context
            if ctx is not None:
                trace_id_hex = f"{ctx.trace_id:032x}"
                span_id_hex = f"{ctx.span_id:016x}"
                start_ns = int(sp.start_time or start_ns)
                end_ns = int(sp.end_time or time.time_ns())
                sdk_recorded = True
    except (ImportError, RuntimeError, ValueError, TypeError):
        sdk_recorded = False

    if not trace_id_hex:
        digest = hashlib.sha256(
            f"{SCHEMA_VERSION}|{start_ns}|{verdict}|{failed_ids}".encode()
        ).hexdigest()
        trace_id_hex = digest[:32]
        span_id_hex = digest[32:48]
        end_ns = max(time.time_ns(), start_ns + 1_000)

    otlp_payload: dict[str, Any] = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        _otlp_attr("service.name", "mac-sota-genai-eval"),
                        _otlp_attr("service.version", SCHEMA_VERSION),
                        _otlp_attr("deployment.environment", "mac-layer-a-foundation"),
                        _otlp_attr("telemetry.sdk.language", "python"),
                        _otlp_attr(
                            "telemetry.sdk.name",
                            "opentelemetry" if sdk_recorded else "otlp-http-json",
                        ),
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {
                            "name": "mac_sota.genai_eval",
                            "version": inventory.pydantic or "2.x",
                        },
                        "spans": [
                            {
                                "traceId": trace_id_hex,
                                "spanId": span_id_hex,
                                "name": span_name,
                                "kind": 1,
                                "startTimeUnixNano": str(start_ns),
                                "endTimeUnixNano": str(end_ns),
                                "attributes": [_otlp_attr(k, v) for k, v in attrs.items()],
                                "status": {
                                    "code": 1 if verdict == "PASS" else 2,
                                    "message": "OK" if verdict == "PASS" else "; ".join(failed_ids),
                                },
                            }
                        ],
                    }
                ],
            }
        ]
    }
    summary = OtelGenAiSpanSummary(
        trace_id=trace_id_hex,
        span_id=span_id_hex,
        span_name=span_name,
        attributes=attrs,
    )
    return summary, otlp_payload, sdk_recorded


def _validate_loopback_otlp_url(url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"forbidden_scheme:{parsed.scheme}"
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False, f"non_loopback_otlp_host_forbidden:{host}"
    return True, "ok"


def export_otlp_payload(
    payload: dict[str, Any],
    *,
    otlp_url: str | None = None,
    ssh_remote: bool = False,
    remote_ssh_host: str = "",
    remote_ssh_port: int = DEFAULT_SSH_PORT,
) -> OtlpExportStatus:
    """Export OTLP/HTTP JSON payload strictly to loopback :4318/v1/traces."""
    target_url = otlp_url or DEFAULT_LOOPBACK_OTLP_URL
    ok_host, host_reason = _validate_loopback_otlp_url(target_url)
    if not ok_host:
        return OtlpExportStatus(
            attempted=False,
            target=target_url,
            http_status=None,
            exported_ok=False,
            detail=host_reason,
        )

    body = json.dumps(_redact_obj(payload), allow_nan=False).encode("utf-8")

    if ssh_remote:
        eff_host = remote_ssh_host.strip() or _default_remote_ssh_host()
        if not eff_host:
            return OtlpExportStatus(
                attempted=False,
                target=target_url,
                http_status=None,
                exported_ok=False,
                detail="remote_ssh_host_unconfigured",
            )
        if not _ssh_target_ok(eff_host, remote_ssh_port):
            return OtlpExportStatus(
                attempted=False,
                target=target_url,
                http_status=None,
                exported_ok=False,
                detail="remote_ssh_target_invalid",
            )
        safe_target = f"{_redacted_ssh_target(eff_host, remote_ssh_port)}->{target_url}"
        remote_py = (
            "import sys, urllib.request, urllib.error\n"
            "url = sys.argv[1]\n"
            "data = sys.stdin.buffer.read()\n"
            "hdrs = {'Content-Type': 'application/json'}\n"
            "req = urllib.request.Request(url, data=data, headers=hdrs)\n"
            "try:\n"
            "    with urllib.request.urlopen(req, timeout=5) as r:\n"
            "        print(r.status)\n"
            "except urllib.error.HTTPError as e:\n"
            "    print(e.code)\n"
            "except Exception as e:\n"
            "    sys.stderr.write(str(e))\n"
            "    sys.exit(2)\n"
        )
        remote_cmd = f"python3 -c {shlex.quote(remote_py)} {shlex.quote(target_url)}"
        cmd = [
            "ssh",
            "-p",
            str(remote_ssh_port),
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=6",
            "--",
            eff_host,
            remote_cmd,
        ]
        try:
            proc = subprocess.run(cmd, input=body, capture_output=True, timeout=12, check=False)
            code_txt = (proc.stdout or b"").decode("utf-8", "replace").strip()
            http_code = _safe_int(code_txt)
            ok = proc.returncode == 0 and http_code is not None and 200 <= http_code < 300
            if ok:
                detail = f"HTTP {http_code}"
            else:
                host_tokens, user_tokens = _resolve_ssh_scrub_details(eff_host, remote_ssh_port)
                scrubbed_status = _scrub_host(
                    code_txt,
                    eff_host,
                    extra_tokens=host_tokens,
                    user_tokens=user_tokens,
                    scrub_ssh_diagnostics=True,
                )[:60]
                scrubbed_err = _scrub_host(
                    proc.stderr,
                    eff_host,
                    extra_tokens=host_tokens,
                    user_tokens=user_tokens,
                    scrub_ssh_diagnostics=True,
                )[:120]
                detail = f"rc={proc.returncode} status={scrubbed_status!r} err={scrubbed_err}"
            return OtlpExportStatus(
                attempted=True,
                target=safe_target,
                http_status=http_code,
                exported_ok=ok,
                detail=detail,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            host_tokens, user_tokens = _resolve_ssh_scrub_details(eff_host, remote_ssh_port)
            scrubbed_exc = _scrub_host(
                str(exc),
                eff_host,
                extra_tokens=host_tokens,
                user_tokens=user_tokens,
                scrub_ssh_diagnostics=True,
            )[:120]
            return OtlpExportStatus(
                attempted=True,
                target=safe_target,
                http_status=None,
                exported_ok=False,
                detail=f"ssh_export_error:{scrubbed_exc}",
            )

    req = urllib.request.Request(  # noqa: S310 - scheme and loopback host validated above
        target_url,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 - loopback verified above
            status = int(resp.status)
            return OtlpExportStatus(
                attempted=True,
                target=target_url,
                http_status=status,
                exported_ok=200 <= status < 300,
                detail=f"HTTP {status}",
            )
    except urllib.error.HTTPError as exc:
        return OtlpExportStatus(
            attempted=True,
            target=target_url,
            http_status=int(exc.code),
            exported_ok=False,
            detail=f"HTTP {exc.code}",
        )
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return OtlpExportStatus(
            attempted=True,
            target=target_url,
            http_status=None,
            exported_ok=False,
            detail=f"http_export_error:{exc}",
        )


def evaluate_artifact_dicts(
    *,
    ecosystem_doc: dict[str, Any] | None,
    reports_dir_label: str | None = None,
    raw_input_bytes: int | None = None,
    repo_root: Path | None = None,
    require_policy_docs: bool = False,
    policy_doc_files: tuple[str, ...] = DEFAULT_POLICY_DOC_FILES,
    extra_assertions: list[AssertionResult] | None = None,
    export_otlp: bool = False,
    otlp_url: str | None = None,
    export_otlp_ssh_remote: bool = False,
    remote_ssh_host: str = "",
    remote_ssh_port: int = DEFAULT_SSH_PORT,
) -> MacGenAiEvalReceipt:
    """Evaluate Layer-A manifest against 6 strict typed gates (+ optional external hooks)."""
    eff_label = reports_dir_label if reports_dir_label is not None else str(default_reports_dir())
    a1, mac_broker_ports = _assert_mac_broker_ports_zero(ecosystem_doc)
    a2 = _assert_layer_a_domain_neutrality(ecosystem_doc)
    a3 = _assert_loopback_only_isolation(ecosystem_doc)
    a4 = _assert_upstream_framework_wiring_honesty(ecosystem_doc)
    a5 = _assert_anti_false_green_honesty(ecosystem_doc)

    live_home_target = not str(eff_label).startswith("synthetic://") and _is_live_reports_dir(
        Path(eff_label)
    )
    effective_require_policy_docs = bool(
        require_policy_docs or (repo_root is not None) or live_home_target
    )
    effective_repo_root = (
        repo_root if repo_root is not None else (DEFAULT_REPO_ROOT if live_home_target else None)
    )
    a6 = _assert_upstream_convergence_policy(
        ecosystem_doc,
        repo_root=effective_repo_root,
        require_policy_docs=effective_require_policy_docs,
        policy_doc_files=policy_doc_files,
    )

    assertions = [a1, a2, a3, a4, a5, a6, *(extra_assertions or [])]
    failed_ids = [a.assertion_id for a in assertions if not a.passed]
    passed_cnt = len(assertions) - len(failed_ids)
    verdict: Literal["PASS", "FAIL"] = "PASS" if not failed_ids else "FAIL"

    if raw_input_bytes is None:
        raw_input_bytes = len(json.dumps(ecosystem_doc)) if ecosystem_doc is not None else 0
    out_bytes = sum(len(a.model_dump_json()) for a in assertions)
    usage = GenAiUsageMetrics(
        input_tokens=max(1, raw_input_bytes // 4),
        output_tokens=max(1, out_bytes // 4),
        api_cost_usd=0.0,
        meter_mode="local_deterministic_zero_cost",
    )

    inventory = detect_upstream_runtime_inventory()
    span_summary, otlp_payload, sdk_recorded = build_otel_gen_ai_span(
        assertions=assertions,
        usage=usage,
        verdict=verdict,
        inventory=inventory,
        mac_broker_ports=mac_broker_ports,
    )
    inventory.otel_sdk_span_recorded = sdk_recorded

    otlp_export = OtlpExportStatus()
    if export_otlp or export_otlp_ssh_remote or otlp_url:
        otlp_export = export_otlp_payload(
            otlp_payload,
            otlp_url=otlp_url,
            ssh_remote=export_otlp_ssh_remote,
            remote_ssh_host=remote_ssh_host,
            remote_ssh_port=remote_ssh_port,
        )

    receipt = MacGenAiEvalReceipt(
        generated_utc=_utc_now_iso(),
        reports_dir=eff_label,
        mac_broker_ports=mac_broker_ports,
        overall_verdict=verdict,
        assertions_passed=passed_cnt,
        assertions_total=len(assertions),
        failed_assertion_ids=failed_ids,
        assertions=assertions,
        artifacts_audited=list(AUDITED_ARTIFACT_FILES),
        upstream_runtime_inventory=inventory,
        usage=usage,
        otel_gen_ai_span_summary=span_summary,
        otlp_payload=_redact_obj(otlp_payload),
        otlp_export=otlp_export,
    )
    return MacGenAiEvalReceipt.model_validate(_redact_obj(receipt.model_dump()))


def evaluate_reports_dir(
    reports_dir: Path | None = None,
    *,
    repo_root: Path | None = None,
    force_strict_policy_docs: bool = False,
    extra_assertions_json: Path | None = None,
    export_otlp: bool = False,
    otlp_url: str | None = None,
    export_otlp_ssh_remote: bool = False,
    remote_ssh_host: str = "",
    remote_ssh_port: int = DEFAULT_SSH_PORT,
) -> MacGenAiEvalReceipt:
    eff_dir = reports_dir if reports_dir is not None else default_reports_dir()
    eco, _, raw_bytes = _read_artifact_json(eff_dir / AUDITED_ARTIFACT_FILES[0])
    effective_repo_root, require_policy_docs = _resolve_policy_docs_root(
        eff_dir, repo_root, force_strict=force_strict_policy_docs
    )
    extra_assertions = _load_extra_assertions(extra_assertions_json)
    return evaluate_artifact_dicts(
        ecosystem_doc=eco,
        reports_dir_label=str(eff_dir),
        raw_input_bytes=raw_bytes,
        repo_root=effective_repo_root,
        require_policy_docs=require_policy_docs,
        extra_assertions=extra_assertions,
        export_otlp=export_otlp,
        otlp_url=otlp_url,
        export_otlp_ssh_remote=export_otlp_ssh_remote,
        remote_ssh_host=remote_ssh_host,
        remote_ssh_port=remote_ssh_port,
    )


def _build_synthetic_scenario(scenario: str) -> dict[str, Any]:
    """Deterministic zero-cost Layer-A fixture scenarios for Promptfoo regression CI."""
    clean_eco: dict[str, Any] = {
        "schema_version": "mac.sota-ecosystem-lead-manifest.v1",
        "domain_neutral_enforced": True,
        "invariants": {
            "mac_broker_ports": 0,
            "domain_bleed_count": 0,
            "wildcard_portal_binds_count": 0,
            "viewer_option_a_local_bots_count": 0,
            "harbor_retired": True,
            "all_invariants_ok": True,
        },
        "summary": {
            "overall_verdict": "HEALTHY",
            "degraded_reasons": [],
        },
        "upstream_convergence": {
            "upstream_only_osi": True,
            "harbor_retired": True,
            "unwired_persistent_runtimes": [],
            "all_invariants_ok": True,
        },
        "lanes": {
            "mac_foundation_isolation": {
                "status": "HEALTHY",
                "mac_broker_ports": 0,
                "broker_port_hits": [],
                "airplay_conflict_hits": [],
                "wildcard_portal_binds_count": 0,
                "wildcard_portal_hits": [],
                "mcp_isolation": {
                    "isolation_verified": True,
                    "domain_bleed_count": 0,
                    "root_unexpected_servers": [],
                    "unexpected_project_scopes": [],
                },
                "launchagent_pins": {
                    "org.xerj.local.plist": {"exists": True, "wildcard_bind": False},
                },
            },
            "sota_frameworks_eval": {
                "status": "HEALTHY",
                "unwired_persistent_runtimes": [],
                "framework_wiring_matrix": [
                    {
                        "component_id": "mlflow",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "otel_collector",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "pydantic_ai",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "dbos",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "promptfoo",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "inspect_ai",
                        "wiring_state": "ONE_OFF_BATCH",
                        "persistent_required": False,
                    },
                    {
                        "component_id": "dspy_gepa",
                        "wiring_state": "LIVE_WIRED_RUNTIME",
                        "persistent_required": True,
                    },
                    {
                        "component_id": "harbor",
                        "wiring_state": "RETIRED_REMOVED",
                        "persistent_required": False,
                    },
                ],
            },
            "fleet_and_harness": {
                "status": "HEALTHY",
                "mac_isolation": {"mac_broker_ports": 0, "broker_port_hits": []},
            },
        },
    }

    if scenario == "synthetic_negative_broker_bleed_falsegreen":
        clean_eco["invariants"]["mac_broker_ports"] = 1
        clean_eco["invariants"]["domain_bleed_count"] = 1
        clean_eco["invariants"]["all_invariants_ok"] = False
        clean_eco["lanes"]["mac_foundation_isolation"]["mac_broker_ports"] = 1
        clean_eco["lanes"]["mac_foundation_isolation"]["broker_port_hits"] = [
            {"command": "synthetic", "host": "127.0.0.1", "port": 4002}
        ]
        clean_eco["lanes"]["mac_foundation_isolation"]["mcp_isolation"]["isolation_verified"] = (
            False
        )
        clean_eco["lanes"]["mac_foundation_isolation"]["mcp_isolation"]["domain_bleed_count"] = 1
        clean_eco["lanes"]["mac_foundation_isolation"]["mcp_isolation"][
            "root_unexpected_servers"
        ] = ["non_foundation_mcp"]
        clean_eco["lanes"]["fleet_and_harness"]["mac_isolation"]["mac_broker_ports"] = 1
        for row in clean_eco["lanes"]["sota_frameworks_eval"]["framework_wiring_matrix"]:
            if row["component_id"] == "pydantic_ai":
                row["wiring_state"] = "LIVE_SMOKE_PROVEN"
        clean_eco["lanes"]["sota_frameworks_eval"]["unwired_persistent_runtimes"] = ["pydantic_ai"]
        clean_eco["upstream_convergence"]["unwired_persistent_runtimes"] = ["pydantic_ai"]
        clean_eco["summary"]["overall_verdict"] = "HEALTHY"  # Deliberate false-green!
        clean_eco["lanes"]["sota_frameworks_eval"]["status"] = "HEALTHY"
    elif scenario == "synthetic_negative_wildcard_and_retired":
        clean_eco["invariants"]["wildcard_portal_binds_count"] = 1
        clean_eco["invariants"]["harbor_retired"] = False
        clean_eco["invariants"]["all_invariants_ok"] = False
        clean_eco["lanes"]["mac_foundation_isolation"]["wildcard_portal_binds_count"] = 1
        clean_eco["lanes"]["mac_foundation_isolation"]["wildcard_portal_hits"] = [
            {"command": "marimo", "host": "*", "port": 2719}
        ]
        for row in clean_eco["lanes"]["sota_frameworks_eval"]["framework_wiring_matrix"]:
            if row["component_id"] == "harbor":
                row["wiring_state"] = "PINNED_ONLY"
                row["persistent_required"] = True
        clean_eco["upstream_convergence"]["harbor_retired"] = False

    return clean_eco


def _resolve_promptfoo_request(
    prompt_arg: str | None,
    default_dir: Path,
    *,
    repo_root: Path | None = None,
    extra_assertions_json: Path | None = None,
) -> MacGenAiEvalReceipt:
    raw = (prompt_arg or "").strip()
    mode = "live"
    custom_dir: Path | None = None
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                mode = str(parsed.get("mode") or "live").strip()
                if parsed.get("reports_dir"):
                    custom_dir = Path(str(parsed["reports_dir"]))
            else:
                mode = str(parsed).strip()
        except json.JSONDecodeError:
            mode = raw

    if mode in (
        "synthetic_clean",
        "synthetic_negative_broker_bleed_falsegreen",
        "synthetic_negative_wildcard_and_retired",
    ):
        eco = _build_synthetic_scenario(mode)
        return evaluate_artifact_dicts(
            ecosystem_doc=eco,
            reports_dir_label=f"synthetic://{mode}",
        )
    if mode == "synthetic_clean_strict_policy":
        eco = _build_synthetic_scenario("synthetic_clean")
        return evaluate_artifact_dicts(
            ecosystem_doc=eco,
            reports_dir_label="synthetic://synthetic_clean_strict_policy",
            repo_root=repo_root or DEFAULT_REPO_ROOT,
            require_policy_docs=True,
        )
    if mode != "live":
        raise ValueError(f"unknown_promptfoo_mode:{mode!r}")
    return evaluate_reports_dir(
        custom_dir or default_dir,
        repo_root=repo_root,
        force_strict_policy_docs=True,
        extra_assertions_json=extra_assertions_json,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Typed Pydantic v2 + OTel gen_ai.* evaluator for Mac Layer-A artifacts."
    )
    parser.add_argument("--reports-dir", type=Path, default=None)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Optional repo root containing AGENTS.md & core/CHARTER.md for strict policy checks.",
    )
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument(
        "--extra-assertions-json",
        type=Path,
        default=None,
        help="Optional external domain-assertion hook JSON (env: SOTA_EVAL_EXTRA_ASSERTIONS_JSON).",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Evaluate and print receipt JSON without writing output file.",
    )
    parser.add_argument(
        "--export-otlp",
        action="store_true",
        help="POST OTLP/HTTP JSON gen_ai.* span to loopback --otlp-url.",
    )
    parser.add_argument(
        "--otlp-url",
        default=None,
        help="Loopback-only OTLP/HTTP endpoint (default http://127.0.0.1:4318/v1/traces).",
    )
    parser.add_argument(
        "--export-otlp-ssh-remote",
        action="store_true",
        help="Pipe OTLP/HTTP JSON gen_ai.* span to remote loopback :4318/v1/traces over SSH.",
    )
    parser.add_argument("--remote-ssh-host", default=_default_remote_ssh_host())
    parser.add_argument("--remote-ssh-port", type=int, default=_default_remote_ssh_port())
    parser.add_argument(
        "--strict-exit",
        action="store_true",
        help="Exit non-zero (1) when overall_verdict is FAIL (default writes receipt and exits 0).",
    )
    parser.add_argument(
        "--promptfoo-mode",
        action="store_true",
        help="Promptfoo exec provider mode: parse positional prompt arg and emit JSON to stdout.",
    )
    parser.add_argument("prompt_args", nargs="*", default=[])
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    reports_dir = args.reports_dir if args.reports_dir is not None else default_reports_dir()
    out_json = (
        args.output_json
        if args.output_json is not None
        else (reports_dir / "sota-mac-genai-eval-latest.json")
    )
    extra_path = args.extra_assertions_json or (
        Path(os.environ["SOTA_EVAL_EXTRA_ASSERTIONS_JSON"]).expanduser()
        if os.environ.get("SOTA_EVAL_EXTRA_ASSERTIONS_JSON", "").strip()
        else None
    )

    if args.promptfoo_mode:
        first_arg = args.prompt_args[0] if args.prompt_args else None
        try:
            receipt = _resolve_promptfoo_request(
                first_arg,
                reports_dir,
                repo_root=args.repo_root,
                extra_assertions_json=extra_path,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            return 2
        print(receipt.model_dump_json(indent=2))
        return 0

    receipt = evaluate_reports_dir(
        reports_dir,
        repo_root=args.repo_root,
        extra_assertions_json=extra_path,
        export_otlp=args.export_otlp,
        otlp_url=args.otlp_url,
        export_otlp_ssh_remote=args.export_otlp_ssh_remote,
        remote_ssh_host=args.remote_ssh_host,
        remote_ssh_port=args.remote_ssh_port,
    )
    json_text = receipt.model_dump_json(indent=2) + "\n"
    if not args.no_write:
        sha = _atomic_write_text_0600(out_json, json_text)
        summary_out = {
            "schema_version": receipt.schema_version,
            "generated_utc": receipt.generated_utc,
            "overall_verdict": receipt.overall_verdict,
            "assertions_passed": receipt.assertions_passed,
            "assertions_total": receipt.assertions_total,
            "failed_assertion_ids": receipt.failed_assertion_ids,
            "mac_broker_ports": receipt.mac_broker_ports,
            "otel_trace_id": receipt.otel_gen_ai_span_summary.trace_id,
            "otel_sdk_span_recorded": receipt.upstream_runtime_inventory.otel_sdk_span_recorded,
            "pydantic_ai_version": receipt.upstream_runtime_inventory.pydantic_ai,
            "otlp_export": receipt.otlp_export.model_dump(),
            "output_json": str(out_json),
            "output_json_sha256": sha,
        }
        print(json.dumps(summary_out, indent=2))
    else:
        print(json_text, end="")
    if args.strict_exit and receipt.overall_verdict != "PASS":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
