#!/usr/bin/env python3
"""Zero-token-idle Mac multi-account pre-reset & cross-host collision precheck.

Pure stdlib Python 3.13+, offline-resilient, fail-closed on peer/identity/local
uncertainty, zero raw emails/tokens/secrets ever emitted.

Reads local Mac ``orca account list --json`` (and read-only SSH
``orca account list --json`` from an explicitly configured remote peer via
``ORCA_REMOTE_SSH_TARGET`` or ``--remote-target``/``--wsl-target`` with a 5s connect
timeout, or offline JSON via ``--remote-json``/``--wsl-json``) to evaluate rotation
eligibility across ``antigravity``, ``claude``, and ``codex``:

- Distinguishes invalid local acquisition (CLI timeout, non-zero exit, ``ok: false``,
  corrupt/non-object JSON, missing/malformed local provider structure) as
  ``LOCAL_DATA_INVALID`` rather than ``NO_HEALTHY_ALTERNATE`` / ``NO_VIABLE_BACKUP``.
- Refuses ``ROTATE`` (fails closed with ``PEER_UNVERIFIED_HOLD``, ``rotate_needed=False``,
  ``target_account=None``) whenever cross-host non-collision cannot be verified for a
  provider (peer unreachable/timed-out/unconfigured/skipped, empty or incomplete peer
  payload, missing remote active identity hashes, an existing active account lacking
  verifiable peer-comparable identity hashes, or candidate accounts lacking comparable
  typed identity hashes).
- Note on identity capture time, clock policy & rounding (P2-D / NB-1):
  * Quota ``updatedAt`` reflects quota-snapshot observation age only; ``updatedAt`` age
    alone cannot prove when account identity metadata was captured.
  * Bucket provenance ``"measured"`` denotes a supplied non-elapsed/post-reset quota sample
    under the accepted clock policy (which checks only the upper staleness age bound
    ``now_ms - updatedAt > max_stale_ms`` and accepts future-dated observation timestamps).
    It makes NO producer/consumer as-of-evaluation-instant (``as-of-T``) attestation claim.
  * Bucket usage percentages use the internal 2-decimal rounding convention
    (``round(float(used), 2)``) uniformly across both live trigger threshold checks AND
    ``stale_unverified`` / ``stale_unverified_count`` classification (so ``81.99`` stays
    ``81.99`` < 82.0 while ``81.999`` rounds to ``82.0`` >= 82.0); this rounded
    snapshot-level convention may differ from an unrounded per-observation external
    predicate and does not claim exact external parity.
- Triggers rotation for a provider ONLY when:
  (A) Local acquisition is valid (strict boolean ``ok`` when present and valid
      active IDs), cross-host peer isolation is verified per independent peer
      principal without cross-row pooling, active target pointers, top-level
      provider quota, and joined records are binding/provider-consistent and
      conflict-free (never discarding orphan top-level active quota, collision,
      or ``extraUsage`` evidence when active pointers are missing), and any
      existing active account has verifiable peer-comparable identity hashes; AND
  (B) The active account is genuinely absent (``no_active_account`` with no
      conflicting ``currentAccount`` and no orphan top-level active quota
      evidence) OR has a verified live trigger:
      * any fresh (within ``max_stale_hours``) measured (non-``elapsed_unconfirmed``,
        non-``stale_unverified``, non-conflicting-reset) applicable quota bucket >=
        threshold (default 82% used / < 18% remaining), OR a single qualifying
        measured observation >= 100% carrying its own freshness or dated future
        reset (hard exhaustion — never borrowing another observation's future
        reset; ordinary stale high soft readings such as 96h-old 82% and
        elapsed-unconfirmed windows hold degraded/quiet without waking rotation), OR
      * explicit error status (``status`` not in ``{"ok", "unknown"}``), OR
      * ``extraUsage.enabled == True`` or ``extraUsageEnabled == True`` ($0 card guard), OR
      * cross-host pool collision with the remote peer's active account for the
        same provider (matched via typed one-way SHA-256 identity hashes — never
        emitting raw emails or org names);
  AND
  (C) At least one explicitly bound & independently authenticated (for ``system``,
      requiring explicit system binding AND independently established authority —
      a quota row can never authorize itself, and any explicit ``hasAuth=false`` /
      ``authenticated=false`` denial on any section, account, row, or nested quota
      record vetoes selection), verified-paid, ``$0``-card (``extraUsage != true`` /
      ``extraUsageEnabled != true``), valid provider-applicable non-elapsed
      measured-quota (preserving raw readings and per-window provenance ``measured``
      / ``elapsed_unconfirmed`` / ``unknown``, never certifying expired/elapsed
      capacity without post-reset confirmation ``updatedAt > resetsAt``, enforcing
      known Gemini/3p families and 10080-minute weekly consistency when Orca omits
      ``planType`` on Antigravity), non-``stale_unverified``, binding/identity
      conflict-free, comparably identity-disjoint alternate exists:
      * Tier 1 (``tier1_healthy``): fresh (within ``max_stale_hours``, including dual
        Gemini and ``3p-*`` bucket freshness for Antigravity) measured capacity
        with max used% < threshold (earliest positive future reset tie-breaker,
        then lowest max used%); OR
      * Tier 2 escape (``tier2_exhaustion_escape``): only when the active account is
        hard-blocked (verified live exhaustion >= 100%, explicit error status,
        extraUsage enabled, colliding, or missing) and no Tier 1 alternate exists,
        choosing a non-exhausted (< 100%) verified-paid ``$0``-card valid-measured-quota
        (non-``elapsed_unconfirmed``, non-``unknown``, non-conflicting-reset,
        non-``stale_unverified``) comparably-disjoint fallback (preferring fresh
        over ordinary stale).

Exit codes (Orca ``--precheck`` / ``precheck_guard.py`` contract):
  - ``0``: Actionable verified safe rotation needed for >= 1 provider
           (wakes automation to run ``orca account select``).
  - ``1``: Quiet / no rotation executed (``ALL_HEALTHY_IDLE``, ``NO_VIABLE_BACKUP``,
           ``PEER_UNVERIFIED_HOLD``, ``DEGRADED_HOLD``, or ``LOCAL_DATA_INVALID`` —
           clearly distinguished in structured JSON without causing alert storms).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeIs

SCHEMA_VERSION = "tier0.mac-account-rotation-precheck.v2"
PROVIDERS: tuple[str, ...] = ("antigravity", "claude", "codex")
DEFAULT_THRESHOLD_PCT = 82.0
DEFAULT_FABLE_THRESHOLD_PCT = 50.0
DEFAULT_MAX_STALE_HOURS = 72.0
SHORT_STALE_UNVERIFIED_HOURS = 24.0
DEFAULT_WSL_PORT = 2222
DEFAULT_WSL_CONNECT_TIMEOUT = 5
DEFAULT_WSL_CMD_TIMEOUT = 15
DEFAULT_LOCAL_TIMEOUT = 35
HOUR_MS = 3_600_000
SHORT_STALE_UNVERIFIED_MS = int(round(SHORT_STALE_UNVERIFIED_HOURS * HOUR_MS))
SYSTEM_ALIAS = "system"
SYSTEM_ACCOUNT_IDS = frozenset({"claude-system-default", "codex-system-default", "system"})
_SYSTEM_IDS_BY_PROVIDER: dict[str, frozenset[str]] = {
    "claude": frozenset({"claude-system-default", "system"}),
    "codex": frozenset({"codex-system-default", "system"}),
}
MASTER_STANDING_EXCLUSIONS: frozenset[str] = frozenset({SYSTEM_ALIAS})
EXCLUDE_PREFIXES_ENV = "ORCA_ACCOUNT_EXCLUDE_PREFIXES"
SUPPORTED_SELECTION_STRATEGIES: tuple[str, ...] = ("earliest-reset", "least-used", "idle-drain")
_SAFE_REMOTE_BIN_RE = re.compile(r"^[A-Za-z0-9_/][A-Za-z0-9._/-]{0,255}$")
_SAFE_SELECT_TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_EXCLUDE_PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

WEEKLY_WINDOW_MINUTES = 10_080
WEEKLY_WINDOW_SECONDS = 604_800

PROVENANCE_MEASURED = "measured"
PROVENANCE_ELAPSED_UNCONFIRMED = "elapsed_unconfirmed"
PROVENANCE_UNKNOWN = "unknown"

_COMMON_QUOTA_KEYS: frozenset[str] = frozenset(
    {
        "session",
        "weekly",
        "secondaryweekly",
        "secondary_weekly",
        "primary",
        "secondary",
        "fivehour",
        "five_hour",
        "5h",
        "sevenday",
        "seven_day",
        "sevendays",
        "seven_days",
        "7d",
        "1w",
        "daily",
        "monthly",
    }
)
_FABLE_QUOTA_KEYS: frozenset[str] = frozenset({"fableweekly", "fable_weekly"})
_CLAUDE_QUOTA_KEYS: frozenset[str] = (
    _COMMON_QUOTA_KEYS | frozenset({"opus", "sonnet", "haiku"}) | _FABLE_QUOTA_KEYS
)
_CODEX_QUOTA_KEYS: frozenset[str] = _COMMON_QUOTA_KEYS | frozenset({"codex", "spark"})
_KNOWN_TOP_LEVEL_QUOTA_KEYS: frozenset[str] = _CLAUDE_QUOTA_KEYS | _CODEX_QUOTA_KEYS

_RECOGNIZED_WEEKLY_ALIASES: frozenset[str] = frozenset(
    {
        "weekly",
        "secondaryweekly",
        "secondary_weekly",
        "sevenday",
        "seven_day",
        "sevendays",
        "seven_days",
        "7d",
        "1w",
    }
)
_RECOGNIZED_SHORT_ALIASES: frozenset[str] = frozenset(
    {
        "session",
        "fivehour",
        "five_hour",
        "5h",
        "hourly",
        "daily",
        "1d",
        "24h",
        "2d",
        "48h",
    }
)
_RECOGNIZED_LONG_EXTRA_ALIASES: frozenset[str] = frozenset(
    {
        "monthly",
        "30d",
        "long",
    }
)

SELECTION_TIER_HEALTHY = "tier1_healthy"
SELECTION_TIER_ESCAPE = "tier2_exhaustion_escape"

IdentityHash = tuple[str, str]

_PAID_PLANS_BY_PROVIDER: dict[str, frozenset[str]] = {
    "claude": frozenset(
        {
            "pro",
            "max",
            "max_5x",
            "max_20x",
            "team",
            "enterprise",
            "paid",
            "claude_pro",
            "claude_max",
            "claude_max_5x",
            "claude_max_20x",
            "claude_team",
            "claude_enterprise",
        }
    ),
    "codex": frozenset(
        {
            "plus",
            "pro",
            "prolite",
            "pro_lite",
            "team",
            "enterprise",
            "business",
            "edu",
            "paid",
            "chatgpt_plus",
            "chatgpt_pro",
            "chatgpt_prolite",
            "chatgpt_pro_lite",
            "chatgpt_team",
            "chatgpt_enterprise",
            "chatgpt_business",
            "chatgpt_edu",
        }
    ),
    "antigravity": frozenset(
        {
            "pro",
            "ultra",
            "plus",
            "max",
            "team",
            "enterprise",
            "business",
            "paid",
            "ai_pro",
            "ai_ultra",
            "google_ai_pro",
            "google_ai_ultra",
            "google_one_ai_pro",
            "google_one_ai_ultra",
            "one_ai_pro",
            "one_ai_ultra",
            "g1_pro_tier",
            "g1_ultra_tier",
            "pro_tier",
            "ultra_tier",
            "enterprise_tier",
        }
    ),
}
_CLAUDE_MAX_TIER_RE = re.compile(r"^(?:claude_)?max_[1-9]\d*x$")
_REJECTED_PLAN_TOKENS: tuple[str, ...] = (
    "free",
    "trial",
    "unknown",
    "unproven",
    "unverified",
    "legacy",
)
_IDENTITY_FIELD_SPECS: tuple[tuple[str, str], ...] = (
    ("email", "email"),
    ("systemDefaultEmail", "email"),
    ("organizationUuid", "org_uuid"),
    ("orgUuid", "org_uuid"),
    ("systemDefaultOrganizationUuid", "org_uuid"),
    ("subject", "subject"),
    ("providerAccountId", "provider_account_id"),
    ("provider_account_id", "provider_account_id"),
    ("workspaceAccountId", "workspace_account_id"),
    ("workspace_account_id", "workspace_account_id"),
)


def _default_remote_target() -> str:
    return (
        os.environ.get("ORCA_REMOTE_SSH_TARGET") or os.environ.get("WSL_SSH_TARGET") or ""
    ).strip()


def _default_remote_port() -> int | None:
    raw = (os.environ.get("ORCA_REMOTE_SSH_PORT") or os.environ.get("WSL_SSH_PORT") or "").strip()
    if raw.lower() in ("auto", "ssh-config", "default"):
        return None
    if raw.isdigit() and 1 <= int(raw) <= 65535:
        return int(raw)
    return DEFAULT_WSL_PORT


def _default_remote_orca_bin() -> str | None:
    raw = (os.environ.get("ORCA_REMOTE_ORCA_BIN") or "").strip()
    return raw if raw else None


def _remote_orca_bin_ok(remote_bin: str) -> bool:
    return (
        bool(remote_bin)
        and not remote_bin.startswith("-")
        and ".." not in remote_bin
        and bool(_SAFE_REMOTE_BIN_RE.fullmatch(remote_bin))
    )


def _ssh_target_ok(target: str, port: int | None) -> bool:
    """Reject option-looking SSH targets (``-oProxyCommand=...``) and out-of-range ports."""
    host = target.rpartition("@")[2]
    port_ok = port is None or (
        isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
    )
    return (
        bool(target)
        and not target.startswith("-")
        and not host.startswith("-")
        and not any(ch.isspace() for ch in target)
        and port_ok
    )


def _sanitize_error_token(err: str | None) -> str | None:
    if not err:
        return None
    cleaned = err.strip()
    if not cleaned:
        return None
    if "@" in cleaned:
        return "remote_error_redacted"
    return cleaned


@dataclass
class AccountSnapshot:
    provider: str
    target: str  # Exact value for `orca account select --account <target>` (UUID or "system")
    short_id: str  # Anonymized 8-char ID or "system"
    is_active: bool
    status: str
    plan_type: str | None
    is_paid: bool
    extra_usage_enabled: bool
    max_used_pct: float | None
    earliest_resets_at_ms: int | None
    identity_hashes: frozenset[IdentityHash] = field(default_factory=frozenset)
    has_identity_conflict: bool = False
    has_binding_conflict: bool = False
    is_selectable: bool = True
    updated_at_ms: int | None = None
    bucket_summary: dict[str, float] = field(default_factory=dict)
    bucket_provenance: dict[str, str] = field(default_factory=dict)
    verified_max_used_pct: float | None = None
    verified_hard_exhausted: bool = False
    has_valid_quota: bool = False
    is_stale: bool = False
    stale_reasons: tuple[str, ...] = ()
    stale_unverified: bool = False
    stale_unverified_reasons: tuple[str, ...] = ()
    has_elapsed_unconfirmed: bool = False
    elapsed_unconfirmed_reasons: tuple[str, ...] = ()
    has_unknown_provenance: bool = False
    has_conflicting_resets: bool = False
    gemini_max_used_pct: float | None = None
    third_party_max_used_pct: float | None = None
    dual_bucket_live: bool | None = None
    dual_weekly_live: bool | None = None
    antigravity_paid_shape: bool = False
    fable_max_used_pct: float | None = None
    fable_verified_max_used_pct: float | None = None
    standby_unread: bool = False


@dataclass(frozen=True)
class _PeerPrincipal:
    label: str
    identity_hashes: frozenset[IdentityHash]
    has_conflict: bool = False


@dataclass(frozen=True)
class _ProviderExtraction:
    snapshots: list[AccountSnapshot]
    active_target: str | None
    plausible_active_targets: frozenset[str]
    plausible_active_principals: tuple[_PeerPrincipal, ...]
    active_target_conflict: bool = False
    active_extra_usage_evidence: bool = False


def _hash_identity(id_type: str, raw: Any) -> IdentityHash | None:
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    if not norm:
        return None
    try:
        encoded = norm.encode("utf-8")
    except UnicodeEncodeError:
        encoded = norm.encode("utf-8", errors="surrogatepass")
    digest = hashlib.sha256(encoded).hexdigest()
    return (id_type, digest)


def _build_identity_hashes(
    *,
    email: Any = None,
    org_uuid: Any = None,
    subject: Any = None,
    provider_account_id: Any = None,
    workspace_account_id: Any = None,
) -> frozenset[IdentityHash]:
    hashes: set[IdentityHash] = set()
    for id_type, val in (
        ("email", email),
        ("org_uuid", org_uuid),
        ("subject", subject),
        ("provider_account_id", provider_account_id),
        ("workspace_account_id", workspace_account_id),
    ):
        h = _hash_identity(id_type, val)
        if h is not None:
            hashes.add(h)
    return frozenset(hashes)


def _extract_identity_hashes_from_dict(obj: Any) -> set[IdentityHash]:
    """Extract all typed cross-host identity hashes from an account, quota, or system row.

    Note (NB-1): quota ``updatedAt`` age alone cannot prove identity capture time;
    identity hashes are extracted verbatim from every associated row without discarding
    disjoint or duplicate values during joins.
    """
    if not isinstance(obj, dict):
        return set()
    hashes: set[IdentityHash] = set()
    for field_name, id_type in _IDENTITY_FIELD_SPECS:
        h = _hash_identity(id_type, obj.get(field_name))
        if h is not None:
            hashes.add(h)
    return hashes


def _has_same_type_conflict(hashes: frozenset[IdentityHash]) -> bool:
    """Return True when a principal carries >= 2 distinct digests for the same id_type."""
    seen: dict[str, str] = {}
    for id_type, digest in hashes:
        prev = seen.get(id_type)
        if prev is not None and prev != digest:
            return True
        seen[id_type] = digest
    return False


def _compare_identities(left: frozenset[IdentityHash], right: frozenset[IdentityHash]) -> str:
    """Compare two typed identity sets (collision checked first; rejects same-type conflicts).

    Returns:
      - ``"collision"``: at least one identical ``(id_type, digest)`` pair overlaps.
      - ``"missing"``: at least one side has no identity evidence at all.
      - ``"conflict"``: either side has incompatible same-type identity values across joined rows.
      - ``"incomparable"``: both sides have hashes, but share zero common ``id_type`` namespaces.
      - ``"disjoint"``: >= 1 common ``id_type`` exists on both sides AND zero values overlap.
    """
    if left & right:
        return "collision"
    if not left or not right:
        return "missing"
    if _has_same_type_conflict(left) or _has_same_type_conflict(right):
        return "conflict"
    left_types = {id_type for id_type, _ in left}
    right_types = {id_type for id_type, _ in right}
    if not (left_types & right_types):
        return "incomparable"
    return "disjoint"


def _compare_against_peer_principals(
    local_hashes: frozenset[IdentityHash],
    peer_principals: tuple[_PeerPrincipal, ...],
) -> str:
    """Compare a local principal independently against every asserted remote peer principal.

    NEVER pools/flattens identity types across separate peer rows: returns ``"disjoint"``
    ONLY when every asserted peer principal is individually verified disjoint and zero peer
    principal collides, conflicts, lacks identity, or lacks comparable identity types.
    """
    if not peer_principals:
        return "missing"
    # Always check collisions across ALL asserted peer principals first so collision evidence
    # is never masked by conflicts or missing/incomparable rows.
    for principal in peer_principals:
        if local_hashes & principal.identity_hashes:
            return "collision"
    if not local_hashes:
        return "missing"
    saw_conflict = _has_same_type_conflict(local_hashes)
    saw_missing = False
    saw_incomparable = False
    for principal in peer_principals:
        if principal.has_conflict:
            saw_conflict = True
        cmp = _compare_identities(local_hashes, principal.identity_hashes)
        if cmp == "collision":
            return "collision"
        if cmp == "conflict":
            saw_conflict = True
        elif cmp == "missing":
            saw_missing = True
        elif cmp == "incomparable":
            saw_incomparable = True
    if saw_conflict:
        return "conflict"
    if saw_missing:
        return "missing"
    if saw_incomparable:
        return "incomparable"
    return "disjoint"


def _short_id(target: str) -> str:
    if target in SYSTEM_ACCOUNT_IDS:
        return SYSTEM_ALIAS
    return target[:8]


def _normalize_explicit_target(provider: str, account_id: str | None) -> str | None:
    """Normalize an explicit non-empty account ID; NEVER binds missing/blank IDs to 'system'."""
    if not isinstance(account_id, str):
        return None
    cleaned = account_id.strip()
    if not cleaned:
        return None
    if cleaned in _SYSTEM_IDS_BY_PROVIDER.get(provider, frozenset()):
        return SYSTEM_ALIAS
    return cleaned


def _is_foreign_system_alias(provider: str, target: str) -> bool:
    # Keep the original ID for conflict checks, but never grant it named-account authority.
    return target in SYSTEM_ACCOUNT_IDS and target not in _SYSTEM_IDS_BY_PROVIDER.get(
        provider, frozenset()
    )


def _validate_payload_ok(payload: dict[str, Any]) -> str | None:
    """Validate optional top-level ``ok`` field strictly (boolean ``True`` or omitted only)."""
    if "ok" not in payload:
        return None
    raw_ok = payload["ok"]
    if raw_ok is True:
        return None
    if raw_ok is False:
        return "ok_false"
    return "ok_invalid"


def _validate_optional_id_field(obj: dict[str, Any], key: str) -> tuple[bool, str | None]:
    """Validate an optional ID field (omitted/None or non-empty non-whitespace string only)."""
    if key not in obj or obj[key] is None:
        return (True, None)
    raw = obj[key]
    if not isinstance(raw, str):
        return (False, None)
    cleaned = raw.strip()
    if not cleaned:
        return (False, None)
    return (True, cleaned)


def _normalize_plan_token(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return cleaned if cleaned else None


def _extract_plan_evidence(obj: Any) -> tuple[list[str], bool]:
    """Extract normalized explicit plan tokens and flag invalid explicit plan values."""
    if not isinstance(obj, dict):
        return ([], False)
    plans: list[str] = []
    has_invalid = False
    for key in ("planType", "tier", "plan"):
        if key not in obj or obj[key] is None:
            continue
        norm = _normalize_plan_token(obj[key])
        if norm is None:
            has_invalid = True
        else:
            plans.append(norm)
    return (plans, has_invalid)


def _has_extra_usage_enabled(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("extraUsageEnabled") is True:
        return True
    extra_raw = obj.get("extraUsage")
    return extra_raw is True or (isinstance(extra_raw, dict) and extra_raw.get("enabled") is True)


def _has_explicit_auth_denial(obj: Any) -> bool:
    """Return True if a record explicitly denies authentication via hasAuth/authenticated."""
    if not isinstance(obj, dict):
        return False
    return obj.get("hasAuth") is False or obj.get("authenticated") is False


def _provider_field_ok(provider: str, obj: Any) -> bool:
    """Return True if optional ``provider`` field is omitted/None or matches ``provider``."""
    if not provider or not isinstance(obj, dict):
        return True
    if "provider" not in obj or obj["provider"] is None:
        return True
    raw = obj["provider"]
    if not isinstance(raw, str):
        return False
    return raw.strip().lower() == provider


def _extract_consistent_id(provider: str, obj: Any) -> tuple[str | None, bool, frozenset[str]]:
    """Inspect optional ``accountId``, ``account_id``, and ``id`` and require full agreement.

    Returns ``(canonical_target, has_conflict_or_malformed, all_valid_targets)``.
    """
    if not isinstance(obj, dict):
        return (None, False, frozenset())
    has_bad = False
    valid_list: list[str] = []
    for key_name in ("accountId", "account_id", "id"):
        ok_field, raw_field = _validate_optional_id_field(obj, key_name)
        if not ok_field:
            has_bad = True
            continue
        norm_tgt = _normalize_explicit_target(provider, raw_field)
        if norm_tgt is not None:
            valid_list.append(norm_tgt)
    valid = frozenset(valid_list)
    if has_bad or len(valid) > 1:
        return (None, True, valid)
    tgt = next(iter(valid), None)
    return (tgt, False, valid)


def _has_top_rl_evidence(top_rl: dict[str, Any]) -> bool:
    """Return True if a top-level ``rateLimits[provider]`` dict carries any non-None field."""
    return any(val is not None for val in top_rl.values())


def _is_verified_paid_plan(provider: str, plan_type: str | None) -> bool:
    if not plan_type:
        return False
    pt = plan_type.strip().lower().replace("-", "_").replace(" ", "_")
    if not pt:
        return False
    if any(tok in pt for tok in _REJECTED_PLAN_TOKENS):
        return False
    allowed = _PAID_PLANS_BY_PROVIDER.get(provider, frozenset())
    if pt in allowed:
        return True
    return provider == "claude" and bool(_CLAUDE_MAX_TIER_RE.fullmatch(pt))


def _is_paid_account(
    provider: str,
    plan_type: str | None,
    workspace_label: str | None = None,
    *,
    extra_plans: tuple[str, ...] = (),
    has_invalid_explicit_plan: bool = False,
) -> bool:
    """Enforce paid eligibility across all providers.

    Whenever an explicit plan field is present on any provider (including synthetic
    Antigravity payloads), strictly validate against verified paid plans and reject
    free/unproven/unknown/empty values. When ``planType`` is omitted on Antigravity
    (live Orca 1.4.304/1.4.308 schema), do not reject merely for absent ``planType``
    (candidate eligibility still enforces dual-family paid weekly bucket shape and
    ``extraUsageEnabled`` guards).
    """
    if workspace_label and "(free)" in workspace_label.lower():
        return False
    if has_invalid_explicit_plan:
        return False
    candidates: list[str] = []
    if plan_type:
        candidates.append(plan_type)
    for ep in extra_plans:
        if ep and ep not in candidates:
            candidates.append(ep)
    if candidates:
        return all(_is_verified_paid_plan(provider, plan) for plan in candidates)
    return provider == "antigravity"


_TOKEN_3P_RE = re.compile(r"(?:^|[^a-z0-9])(?:3p|third[-_\s]?party)(?:$|[^a-z0-9])")
_TOKEN_GEMINI_RE = re.compile(r"(?:^|[^a-z0-9])gemini(?:$|[^a-z0-9])")
_NEGATED_FAMILY_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:non|not|no|anti|un)[-_\s]?(?:gemini|3p|third[-_\s]?party)(?:$|[^a-z0-9])"
)
_WEEKLY_TOKEN_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:(?:secondary[-_\s]?)?weekly|7d|7[-_\s]?day(?:s)?|seven[-_\s]?day(?:s)?|1w)(?:$|[^a-z0-9])"
)
_NEGATED_WEEKLY_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:bi|non|not|semi|sub)[-_\s]?"
    r"(?:weekly|7d|7[-_\s]?day(?:s)?|seven[-_\s]?day(?:s)?|1w)(?:$|[^a-z0-9])"
)
_SHORT_WINDOW_TOKEN_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:5h|5[-_\s]?hour(?:s)?|five[-_\s]?hour(?:s)?|"
    r"session|short|hourly|daily|1d|1[-_\s]?day|"
    r"24h|24[-_\s]?hour(?:s)?|2d|2[-_\s]?day(?:s)?|48h|48[-_\s]?hour(?:s)?)(?:$|[^a-z0-9])"
)
_LONG_EXTRA_TOKEN_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:monthly|30d|30[-_\s]?day(?:s)?|long)(?:$|[^a-z0-9])"
)


def _is_3p_bucket(label: str) -> bool:
    low = label.strip().lower()
    if not low or _NEGATED_FAMILY_RE.search(low):
        return False
    return bool(_TOKEN_3P_RE.search(low))


def _is_gemini_bucket(label: str) -> bool:
    low = label.strip().lower()
    if not low or _NEGATED_FAMILY_RE.search(low):
        return False
    return bool(_TOKEN_GEMINI_RE.search(low))


def _window_account_ok(provider: str, bucket: dict[str, Any], expected_target: str | None) -> bool:
    """Validate optional ``accountId`` / ``account_id`` on a quota window against expected_target.

    Explicitly preserves bucket ``id`` as the window label (e.g., ``5h``, ``weekly``).
    """
    for key_name in ("accountId", "account_id"):
        if key_name not in bucket or bucket[key_name] is None:
            continue
        ok_id, raw_id = _validate_optional_id_field(bucket, key_name)
        if not ok_id:
            return False
        win_tgt = _normalize_explicit_target(provider, raw_id)
        if win_tgt is None:
            return False
        if expected_target is not None and win_tgt != expected_target:
            return False
    return True


def _bucket_text_fields(name: str, bucket: dict[str, Any]) -> tuple[str, ...]:
    fields: list[str] = []
    for raw in (
        name,
        bucket.get("id"),
        bucket.get("group"),
        bucket.get("name"),
        bucket.get("family"),
    ):
        if isinstance(raw, str) and raw.strip():
            fields.append(raw.strip().lower())
    return tuple(fields)


def _classify_bucket_family(provider: str, name: str, bucket: dict[str, Any]) -> str | None:
    fields = _bucket_text_fields(name, bucket)
    if provider in ("claude", "codex"):
        allowed = _CLAUDE_QUOTA_KEYS if provider == "claude" else _CODEX_QUOTA_KEYS
        foreign = _KNOWN_TOP_LEVEL_QUOTA_KEYS - allowed
        if any(_canonical_alias_key(value) in foreign for value in fields):
            return "conflict"
    if any(_NEGATED_FAMILY_RE.search(val) for val in fields):
        return "conflict"
    has_3p = any(_is_3p_bucket(val) for val in fields)
    has_gemini = any(_is_gemini_bucket(val) for val in fields)
    if (has_3p and has_gemini) or (provider in ("claude", "codex") and (has_3p or has_gemini)):
        return "conflict"
    if has_3p:
        return "3p"
    if has_gemini:
        return "gemini"
    return None


def _is_finite_number(raw: Any) -> TypeIs[int | float]:
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return False
    try:
        return math.isfinite(float(raw))
    except OverflowError:
        return False


def _canonical_alias_key(raw: str) -> str:
    return raw.strip().lower().replace("-", "_").replace(" ", "_")


def _top_level_quota_keys(provider: str) -> frozenset[str]:
    if provider == "claude":
        return _CLAUDE_QUOTA_KEYS
    if provider == "codex":
        return _CODEX_QUOTA_KEYS
    if provider == "antigravity":
        return _COMMON_QUOTA_KEYS
    return _KNOWN_TOP_LEVEL_QUOTA_KEYS


def _is_applicable_non_agy_list_bucket(provider: str, label: str, bucket: dict[str, Any]) -> bool:
    """Validate that a ``buckets`` list entry is applicable to Claude/Codex (P2-A)."""
    if not _provider_field_ok(provider, bucket):
        return False
    allowed = _CLAUDE_QUOTA_KEYS if provider == "claude" else _CODEX_QUOTA_KEYS
    return _canonical_alias_key(label) in allowed


def _is_weekly_bucket(name: str, bucket: dict[str, Any]) -> bool:
    fields = _bucket_text_fields(name, bucket)
    canon_fields = tuple(_canonical_alias_key(low) for low in fields)
    is_recognized_weekly = any(c in _RECOGNIZED_WEEKLY_ALIASES for c in canon_fields)
    has_short_contradiction = any(
        c in _RECOGNIZED_SHORT_ALIASES or _SHORT_WINDOW_TOKEN_RE.search(low)
        for low, c in zip(fields, canon_fields, strict=True)
    )
    has_negated_weekly = any(_NEGATED_WEEKLY_RE.search(low) for low in fields)
    has_long_contradiction = any(
        c in _RECOGNIZED_LONG_EXTRA_ALIASES or _LONG_EXTRA_TOKEN_RE.search(low)
        for low, c in zip(fields, canon_fields, strict=True)
    )

    has_win_mins = "windowMinutes" in bucket and bucket["windowMinutes"] is not None
    has_win_secs = "windowSeconds" in bucket and bucket["windowSeconds"] is not None

    if has_win_mins or has_win_secs:
        if has_short_contradiction or has_negated_weekly or has_long_contradiction:
            return False
        if has_win_mins:
            win_mins = bucket["windowMinutes"]
            if (
                not _is_finite_number(win_mins)
                or abs(float(win_mins) - WEEKLY_WINDOW_MINUTES) > 1e-6
            ):
                return False
        if has_win_secs:
            win_secs = bucket["windowSeconds"]
            if (
                not _is_finite_number(win_secs)
                or abs(float(win_secs) - WEEKLY_WINDOW_SECONDS) > 1e-3
            ):
                return False
        return True

    if has_short_contradiction or has_negated_weekly or has_long_contradiction:
        return False
    if is_recognized_weekly:
        return True
    return any(_WEEKLY_TOKEN_RE.search(low) for low in fields)


def _has_contradictory_weekly_window(name: str, bucket: dict[str, Any]) -> bool:
    """Return True when textual or numeric weekly assertions disagree with window metadata."""
    fields = _bucket_text_fields(name, bucket)
    canon_fields = tuple(_canonical_alias_key(low) for low in fields)
    claims_weekly = any(
        (c in _RECOGNIZED_WEEKLY_ALIASES or _WEEKLY_TOKEN_RE.search(low))
        and not _NEGATED_WEEKLY_RE.search(low)
        for low, c in zip(fields, canon_fields, strict=True)
    )
    has_short_contradiction = any(
        c in _RECOGNIZED_SHORT_ALIASES or _SHORT_WINDOW_TOKEN_RE.search(low)
        for low, c in zip(fields, canon_fields, strict=True)
    )
    has_negated_weekly = any(_NEGATED_WEEKLY_RE.search(low) for low in fields)
    has_long_contradiction = any(
        c in _RECOGNIZED_LONG_EXTRA_ALIASES or _LONG_EXTRA_TOKEN_RE.search(low)
        for low, c in zip(fields, canon_fields, strict=True)
    )
    has_win_mins = "windowMinutes" in bucket and bucket["windowMinutes"] is not None
    has_win_secs = "windowSeconds" in bucket and bucket["windowSeconds"] is not None
    win_mins_is_weekly = (
        has_win_mins
        and _is_finite_number(bucket["windowMinutes"])
        and abs(float(bucket["windowMinutes"]) - WEEKLY_WINDOW_MINUTES) <= 1e-6
    )
    win_secs_is_weekly = (
        has_win_secs
        and _is_finite_number(bucket["windowSeconds"])
        and abs(float(bucket["windowSeconds"]) - WEEKLY_WINDOW_SECONDS) <= 1e-3
    )
    numeric_claims_weekly = win_mins_is_weekly or win_secs_is_weekly

    if not claims_weekly and not numeric_claims_weekly:
        return False
    if has_short_contradiction or has_negated_weekly or has_long_contradiction:
        return True
    if has_win_mins and not win_mins_is_weekly:
        return True
    return bool(has_win_secs and not win_secs_is_weekly)


def _is_long_bucket(name: str, bucket: dict[str, Any]) -> bool:
    if _is_weekly_bucket(name, bucket):
        return True
    win_mins = bucket.get("windowMinutes")
    if _is_finite_number(win_mins):
        return float(win_mins) >= WEEKLY_WINDOW_MINUTES
    win_secs = bucket.get("windowSeconds")
    if _is_finite_number(win_secs):
        return float(win_secs) >= WEEKLY_WINDOW_SECONDS
    fields = _bucket_text_fields(name, bucket)
    return any(
        _canonical_alias_key(low) in _RECOGNIZED_LONG_EXTRA_ALIASES
        or _LONG_EXTRA_TOKEN_RE.search(low)
        for low in fields
    )


def _parse_epoch_ms(raw: Any) -> int | None:
    if _is_finite_number(raw) and raw > 0:
        return int(raw)
    return None


@dataclass
class _BucketObservation:
    raw_rounded: float | None
    resets_ms: int | None
    has_invalid_reset: bool
    updated_ms: int | None
    missing_updated: bool
    stale_age: bool
    elapsed_unconfirmed: bool
    stale_unverified: bool
    family: str | None
    is_weekly: bool
    from_buckets_list: bool
    is_long: bool = False
    contradictory_weekly: bool = False
    is_invalid: bool = False


@dataclass
class _QuotaMetrics:
    status: str
    plan_type: str | None
    has_invalid_explicit_plan: bool
    extra_usage_enabled: bool
    max_used_pct: float | None
    verified_max_used_pct: float | None
    verified_hard_exhausted: bool
    has_valid_quota: bool
    antigravity_paid_shape: bool
    earliest_resets_at_ms: int | None
    updated_at_ms: int | None
    bucket_summary: dict[str, float]
    bucket_provenance: dict[str, str]
    is_stale: bool
    stale_reasons: tuple[str, ...]
    stale_unverified: bool
    stale_unverified_reasons: tuple[str, ...]
    has_elapsed_unconfirmed: bool
    elapsed_unconfirmed_reasons: tuple[str, ...]
    has_unknown_provenance: bool
    has_conflicting_resets: bool
    gemini_max_used_pct: float | None
    third_party_max_used_pct: float | None
    dual_bucket_live: bool | None
    dual_weekly_live: bool | None
    fable_max_used_pct: float | None = None
    fable_verified_max_used_pct: float | None = None


def _parse_reset_field(bucket: dict[str, Any]) -> tuple[int | None, bool]:
    """Parse optional ``resetsAt`` -> ``(epoch_ms, is_invalid)``; ``0``/``None`` means unset."""
    if "resetsAt" not in bucket or bucket["resetsAt"] is None:
        return (None, False)
    raw = bucket["resetsAt"]
    if _is_finite_number(raw):
        if raw == 0:
            return (None, False)
        if raw > 0:
            return (int(raw), False)
    return (None, True)


def _normalize_bucket_label(raw: Any, fallback: str) -> str:
    label = str(raw).strip().lower().replace(" ", "_") if raw is not None else ""
    if not label or "@" in label:
        return fallback
    return label


def _extract_quota_metrics(
    rate_limits: dict[str, Any] | list[dict[str, Any]] | None,
    now_ms: int,
    *,
    provider: str = "",
    expected_target: str | None = None,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
) -> _QuotaMetrics:
    rows: list[dict[str, Any]]
    if isinstance(rate_limits, dict):
        rows = [rate_limits]
    elif isinstance(rate_limits, list):
        rows = [r for r in rate_limits if isinstance(r, dict)]
    else:
        rows = []

    if not rows:
        return _QuotaMetrics(
            status="unknown",
            plan_type=None,
            has_invalid_explicit_plan=False,
            extra_usage_enabled=False,
            max_used_pct=None,
            verified_max_used_pct=None,
            verified_hard_exhausted=False,
            has_valid_quota=False,
            antigravity_paid_shape=False,
            earliest_resets_at_ms=None,
            updated_at_ms=None,
            bucket_summary={},
            bucket_provenance={},
            is_stale=True,
            stale_reasons=("missing_rate_limits",),
            stale_unverified=False,
            stale_unverified_reasons=(),
            has_elapsed_unconfirmed=False,
            elapsed_unconfirmed_reasons=(),
            has_unknown_provenance=False,
            has_conflicting_resets=False,
            gemini_max_used_pct=None,
            third_party_max_used_pct=None,
            dual_bucket_live=False if provider == "antigravity" else None,
            dual_weekly_live=False if provider == "antigravity" else None,
        )

    # Order-independent status aggregation across merged quota rows:
    # explicit valid string error statuses beat "unknown", which beats "ok".
    # Malformed non-string statuses (e.g., ["ok"]) fail closed as unverified/unknown
    # rather than manufacturing a hard error-triggered rotation (R5 P2).
    row_statuses: list[str] = []
    has_malformed_status = False
    for r in rows:
        raw_status = r.get("status")
        if raw_status is None:
            row_statuses.append("unknown")
        elif isinstance(raw_status, str):
            norm_status = raw_status.strip().lower()
            row_statuses.append(norm_status if norm_status else "unknown")
        else:
            has_malformed_status = True
            row_statuses.append("unknown")
    explicit_errors = sorted({s for s in row_statuses if s not in ("ok", "unknown")})
    if explicit_errors:
        status = explicit_errors[0]
    elif any(s == "unknown" for s in row_statuses):
        status = "unknown"
    else:
        status = "ok"

    all_rl_plans: list[str] = []
    has_invalid_explicit_plan = False
    extra_usage_enabled = False
    row_updated_values: list[int] = []
    any_row_missing_updated = False
    max_stale_ms = int(round(max_stale_hours * HOUR_MS))
    stale_reasons: list[str] = ["invalid_status_type"] if has_malformed_status else []
    stale_unverified_reasons: list[str] = []
    elapsed_unconfirmed_reasons: list[str] = []

    for r in rows:
        r_plans, r_invalid = _extract_plan_evidence(r)
        for p_tok in r_plans:
            if p_tok not in all_rl_plans:
                all_rl_plans.append(p_tok)
        if r_invalid:
            has_invalid_explicit_plan = True
        if _has_extra_usage_enabled(r):
            extra_usage_enabled = True
        r_upd = _parse_epoch_ms(r.get("updatedAt"))
        if r_upd is None:
            any_row_missing_updated = True
        else:
            row_updated_values.append(r_upd)

    plan_type = all_rl_plans[0] if all_rl_plans else None
    # Note (NB-1): updatedAt reflects quota observation age only, not identity capture time.
    # Across merged duplicate rows, take the oldest observation timestamp and preserve missingness.
    updated_at_ms = min(row_updated_values) if row_updated_values else None
    if any_row_missing_updated or updated_at_ms is None:
        stale_reasons.append("missing_updated_at")
    if updated_at_ms is not None and (now_ms - updated_at_ms) > max_stale_ms:
        stale_reasons.append("snapshot_stale")

    bucket_obs_by_label: dict[str, list[_BucketObservation]] = {}
    has_invalid_bucket = False

    def _collect_bucket(
        label: str,
        bucket: Any,
        row_updated_ms: int | None,
        *,
        from_buckets_list: bool,
    ) -> None:
        nonlocal has_invalid_bucket
        if not isinstance(bucket, dict):
            has_invalid_bucket = True
            stale_reasons.append(f"invalid_bucket_reading:{label}")
            bucket_obs_by_label.setdefault(label, []).append(
                _BucketObservation(
                    raw_rounded=None,
                    resets_ms=None,
                    has_invalid_reset=False,
                    updated_ms=row_updated_ms,
                    missing_updated=(row_updated_ms is None),
                    stale_age=(
                        row_updated_ms is not None and (now_ms - row_updated_ms) > max_stale_ms
                    ),
                    elapsed_unconfirmed=False,
                    stale_unverified=False,
                    family=None,
                    is_weekly=False,
                    from_buckets_list=from_buckets_list,
                    is_invalid=True,
                )
            )
            return

        # A contradictory family is not an unlabeled window. Reject it before
        # aggregation, even alongside valid readings or an explicit paid plan.
        family = _classify_bucket_family(provider, label, bucket)
        if family == "conflict":
            has_invalid_bucket = True
            stale_reasons.append(f"inapplicable_bucket:{label}")
            return
        if _has_contradictory_weekly_window(label, bucket):
            has_invalid_bucket = True
            stale_reasons.append(f"contradictory_weekly_bucket:{label}")
            return

        used = bucket.get("usedPercent")
        if not _is_finite_number(used) or float(used) < 0.0:
            has_invalid_bucket = True
            stale_reasons.append(f"invalid_bucket_reading:{label}")
            bucket_obs_by_label.setdefault(label, []).append(
                _BucketObservation(
                    raw_rounded=None,
                    resets_ms=None,
                    has_invalid_reset=False,
                    updated_ms=row_updated_ms,
                    missing_updated=(row_updated_ms is None),
                    stale_age=(
                        row_updated_ms is not None and (now_ms - row_updated_ms) > max_stale_ms
                    ),
                    elapsed_unconfirmed=False,
                    stale_unverified=False,
                    family=family,
                    is_weekly=_is_weekly_bucket(label, bucket),
                    from_buckets_list=from_buckets_list,
                    is_invalid=True,
                )
            )
            return

        resets_ms, has_invalid_reset = _parse_reset_field(bucket)
        # P2-D (Clock policy): prefers explicit per-bucket updatedAt over row updatedAt (null
        # treated as missing) and checks only an upper age bound (now_ms - updatedAt > max_stale_ms)
        # plus strict post-reset confirmation (updatedAt > resetsAt). Future-dated observations are
        # accepted under the pinned clock policy; "measured" makes no as-of-T attestation claim.
        has_explicit_bucket_upd = "updatedAt" in bucket
        bucket_updated_raw = bucket.get("updatedAt")
        bucket_updated_ms = (
            _parse_epoch_ms(bucket_updated_raw) if has_explicit_bucket_upd else row_updated_ms
        )
        missing_updated = bucket_updated_ms is None
        stale_age = bucket_updated_ms is not None and (now_ms - bucket_updated_ms) > max_stale_ms

        # Internal 2-decimal rounding policy (NB-1): applied uniformly across triggers AND
        # stale_unverified / stale_unverified_count (81.99 -> 81.99 < 82.0; 81.999 -> 82.0 >= 82.0).
        # Does not claim exact parity with an unrounded per-observation external predicate.
        raw_rounded = round(float(used), 2)
        is_long_bucket = _is_long_bucket(label, bucket)
        unverified_age_limit_ms = max_stale_ms if is_long_bucket else SHORT_STALE_UNVERIFIED_MS

        # P1-3: Preserve raw readings and classify elapsed_unconfirmed whenever resetsAt <= now_ms
        # without a confirming post-reset sample (updatedAt is None or updatedAt <= resetsAt).
        # NEVER fabricate 0.0 from clock passage alone.
        elapsed_unconfirmed = (
            resets_ms is not None
            and resets_ms <= now_ms
            and (bucket_updated_ms is None or bucket_updated_ms <= resets_ms)
        )
        bucket_stale_unverified = (
            elapsed_unconfirmed
            and bucket_updated_ms is not None
            and raw_rounded >= threshold_pct
            and (now_ms - bucket_updated_ms) > unverified_age_limit_ms
        )

        bucket_obs_by_label.setdefault(label, []).append(
            _BucketObservation(
                raw_rounded=raw_rounded,
                resets_ms=resets_ms,
                has_invalid_reset=has_invalid_reset,
                updated_ms=bucket_updated_ms,
                missing_updated=missing_updated,
                stale_age=stale_age,
                elapsed_unconfirmed=elapsed_unconfirmed,
                stale_unverified=bucket_stale_unverified,
                family=family,
                is_weekly=_is_weekly_bucket(label, bucket),
                from_buckets_list=from_buckets_list,
                is_long=is_long_bucket,
                contradictory_weekly=_has_contradictory_weekly_window(label, bucket),
                is_invalid=False,
            )
        )

    applicable_keys = _top_level_quota_keys(provider)
    for r in rows:
        if provider and not _provider_field_ok(provider, r):
            has_invalid_bucket = True
            stale_reasons.append("quota_provider_mismatch")
            continue
        row_upd = _parse_epoch_ms(r.get("updatedAt"))
        # Ignore unrelated metadata, but retain known foreign keys as veto evidence.
        for key, val in r.items():
            key_norm = str(key).strip().lower().replace(" ", "_")
            canonical = _canonical_alias_key(key_norm)
            if canonical not in _KNOWN_TOP_LEVEL_QUOTA_KEYS:
                continue
            if canonical not in applicable_keys:
                has_invalid_bucket = True
                stale_reasons.append(f"foreign_quota_key:{canonical}")
                continue
            if val is None:
                continue
            if not isinstance(val, dict):
                has_invalid_bucket = True
                stale_reasons.append(f"invalid_bucket_reading:{key_norm}")
                continue
            if not _provider_field_ok(provider, val):
                has_invalid_bucket = True
                stale_reasons.append(f"quota_provider_mismatch:{key_norm}")
                continue
            if not _window_account_ok(provider, val, expected_target):
                has_invalid_bucket = True
                stale_reasons.append(f"quota_account_mismatch:{key_norm}")
                continue
            if "usedPercent" in val:
                _collect_bucket(key_norm, val, row_upd, from_buckets_list=False)
            else:
                has_invalid_bucket = True
                stale_reasons.append(f"invalid_bucket_reading:{key_norm}")

        if "buckets" in r and r["buckets"] is not None:
            buckets_list = r["buckets"]
            if not isinstance(buckets_list, list):
                has_invalid_bucket = True
                stale_reasons.append("invalid_buckets_list")
            else:
                for idx, item in enumerate(buckets_list):
                    if not isinstance(item, dict):
                        has_invalid_bucket = True
                        stale_reasons.append(f"invalid_bucket_reading:bucket_{idx}")
                        continue
                    b_id: str | None = None
                    for label_key in ("id", "name", "group"):
                        cand_val = item.get(label_key)
                        if isinstance(cand_val, str) and cand_val.strip():
                            b_id = cand_val
                            break
                    label = _normalize_bucket_label(b_id, f"bucket_{idx}")
                    if provider in ("claude", "codex"):
                        if not _is_applicable_non_agy_list_bucket(provider, label, item):
                            has_invalid_bucket = True
                            stale_reasons.append(f"inapplicable_bucket:{label}")
                            continue
                    elif provider == "antigravity" and not _provider_field_ok(provider, item):
                        has_invalid_bucket = True
                        stale_reasons.append(f"quota_provider_mismatch:{label}")
                        continue
                    if not _window_account_ok(provider, item, expected_target):
                        has_invalid_bucket = True
                        stale_reasons.append(f"quota_account_mismatch:{label}")
                        continue
                    _collect_bucket(label, item, row_upd, from_buckets_list=True)

    # Reduce per normalized label using ONE uniform order-independent dedup rule across summary,
    # family maxima, verified triggers, provenance, and candidate eligibility (P2-4, ASTRA 1/2).
    bucket_summary: dict[str, float] = {}
    non_fable_summary: dict[str, float] = {}
    bucket_provenance: dict[str, str] = {}
    verified_fresh_values: list[float] = []
    verified_hard_values: list[float] = []
    fable_used_values: list[float] = []
    fable_verified_values: list[float] = []
    future_resets: list[int] = []
    gemini_used: list[float] = []
    third_party_used: list[float] = []
    gemini_has_weekly = False
    third_party_has_weekly = False
    gemini_live_bucket = False
    third_party_live_bucket = False
    gemini_live_weekly = False
    third_party_live_weekly = False
    antigravity_has_unknown_bucket_family = False
    antigravity_has_contradictory_weekly = False
    has_elapsed_unconfirmed = False
    has_unknown_provenance = False
    has_conflicting_resets = False

    for label in sorted(bucket_obs_by_label):
        obs_group = bucket_obs_by_label[label]
        valid_obs = [o for o in obs_group if not o.is_invalid and o.raw_rounded is not None]
        is_fable_label = provider == "claude" and _canonical_alias_key(label) in _FABLE_QUOTA_KEYS
        if any(o.is_invalid for o in obs_group):
            has_invalid_bucket = True
        if not valid_obs:
            bucket_provenance[label] = PROVENANCE_UNKNOWN
            has_unknown_provenance = True
            continue

        # 1. Maximum usage over duplicates (never rewritten to 0.0).
        agg_used = max(o.raw_rounded for o in valid_obs if o.raw_rounded is not None)
        # 2. Oldest applicable observation (updatedAt) & preserve unresolved stale/missing evidence.
        dated_obs = [o.updated_ms for o in obs_group if o.updated_ms is not None]
        agg_oldest_updated = min(dated_obs) if dated_obs else None
        agg_missing_updated = any(o.missing_updated for o in obs_group) or (
            agg_oldest_updated is None
        )
        agg_stale_age = any(o.stale_age for o in obs_group) or (
            agg_oldest_updated is not None and (now_ms - agg_oldest_updated) > max_stale_ms
        )
        # 3. Reset epoch consistency & earliest future reset.
        distinct_resets = {o.resets_ms for o in valid_obs if o.resets_ms is not None}
        agg_conflicting_resets = len(distinct_resets) > 1 or any(
            o.has_invalid_reset for o in valid_obs
        )
        label_future_resets = [
            o.resets_ms for o in valid_obs if o.resets_ms is not None and o.resets_ms > now_ms
        ]
        if label_future_resets and not agg_conflicting_resets and not is_fable_label:
            future_resets.append(min(label_future_resets))

        # 4. Elapsed-unconfirmed & stale-unverified evidence preserved across duplicates.
        agg_elapsed_unconfirmed = any(o.elapsed_unconfirmed for o in valid_obs)
        if len(distinct_resets) == 1:
            single_reset = next(iter(distinct_resets))
            if single_reset <= now_ms and (
                agg_missing_updated
                or agg_oldest_updated is None
                or agg_oldest_updated <= single_reset
            ):
                agg_elapsed_unconfirmed = True
        agg_unverified_age_limit_ms = (
            max_stale_ms if all(o.is_long for o in valid_obs) else SHORT_STALE_UNVERIFIED_MS
        )
        agg_stale_unverified = any(o.stale_unverified for o in valid_obs) or (
            agg_elapsed_unconfirmed
            and agg_oldest_updated is not None
            and agg_used >= threshold_pct
            and (now_ms - agg_oldest_updated) > agg_unverified_age_limit_ms
        )

        if not is_fable_label:
            if agg_missing_updated and not any_row_missing_updated and updated_at_ms is not None:
                stale_reasons.append(f"bucket_missing_updated_at:{label}")
            elif agg_stale_age and (
                updated_at_ms is None or (now_ms - updated_at_ms) <= max_stale_ms
            ):
                stale_reasons.append(f"bucket_stale:{label}")
        if agg_stale_unverified and not is_fable_label:
            stale_unverified_reasons.append(f"bucket_stale_unverified:{label}")
        if agg_elapsed_unconfirmed and not is_fable_label:
            has_elapsed_unconfirmed = True
            elapsed_unconfirmed_reasons.append(f"bucket_elapsed_unconfirmed:{label}")
        if agg_conflicting_resets:
            has_conflicting_resets = True
            stale_reasons.append(f"conflicting_reset_epochs:{label}")

        if agg_elapsed_unconfirmed:
            prov = PROVENANCE_ELAPSED_UNCONFIRMED
        elif agg_conflicting_resets or agg_missing_updated or any(o.is_invalid for o in obs_group):
            prov = PROVENANCE_UNKNOWN
            if (
                (not is_fable_label)
                or agg_conflicting_resets
                or any(o.is_invalid for o in obs_group)
            ):
                has_unknown_provenance = True
        else:
            prov = PROVENANCE_MEASURED

        bucket_summary[label] = agg_used
        bucket_provenance[label] = prov

        agg_fresh = (not agg_missing_updated) and (not agg_stale_age)

        if is_fable_label:
            # Decouple Claude Fable-only weekly pool from general Opus/Claude rotation triggers
            # (ADR-0006: <= 50% weekly Fable cap stays strictly independent of unthrottled Opus).
            fable_used_values.append(agg_used)
            if (
                prov == PROVENANCE_MEASURED
                and agg_fresh
                and not agg_conflicting_resets
                and not any(o.is_invalid for o in obs_group)
            ):
                fable_verified_values.append(agg_used)
            continue

        non_fable_summary[label] = agg_used

        # P1-3, P2-2 & R3 P2-B: Only fresh measured (non-elapsed, non-stale-unverified,
        # non-conflicting) buckets trigger soft thresholds; hard exhaustion (>= 100%) and its
        # freshness or dated future reset MUST come from ONE single qualifying observation
        # (never borrow a future reset from another low-usage observation in the same label group).
        if (
            prov == PROVENANCE_MEASURED
            and not agg_stale_unverified
            and not agg_conflicting_resets
            and not any(o.is_invalid for o in obs_group)
        ):
            if agg_fresh:
                verified_fresh_values.append(agg_used)
                if agg_used >= 100.0:
                    verified_hard_values.append(agg_used)
            else:
                qualifying_hard_obs = [
                    o.raw_rounded
                    for o in valid_obs
                    if o.raw_rounded is not None
                    and o.raw_rounded >= 100.0
                    and not o.missing_updated
                    and not o.elapsed_unconfirmed
                    and not o.stale_unverified
                    and not o.has_invalid_reset
                    and ((not o.stale_age) or (o.resets_ms is not None and o.resets_ms > now_ms))
                ]
                if qualifying_hard_obs:
                    verified_hard_values.append(max(qualifying_hard_obs))

        is_live = (
            status == "ok"
            and agg_fresh
            and prov == PROVENANCE_MEASURED
            and not agg_stale_unverified
            and not agg_conflicting_resets
            and agg_used < 100.0
        )

        families = {o.family for o in valid_obs}
        any_from_buckets = any(o.from_buckets_list for o in valid_obs)
        if (
            provider == "antigravity"
            and any_from_buckets
            and any(o.contradictory_weekly for o in valid_obs)
        ):
            antigravity_has_contradictory_weekly = True
        agg_is_weekly = all(o.is_weekly for o in valid_obs) and not agg_conflicting_resets
        if families == {"3p"}:
            third_party_used.append(agg_used)
            if agg_is_weekly:
                third_party_has_weekly = True
            if is_live:
                third_party_live_bucket = True
                if agg_is_weekly:
                    third_party_live_weekly = True
        elif families == {"gemini"}:
            gemini_used.append(agg_used)
            if agg_is_weekly:
                gemini_has_weekly = True
            if is_live:
                gemini_live_bucket = True
                if agg_is_weekly:
                    gemini_live_weekly = True
        elif provider == "antigravity" and any_from_buckets:
            antigravity_has_unknown_bucket_family = True

    if provider == "antigravity":
        if not gemini_used:
            stale_reasons.append("antigravity_missing_gemini_bucket")
        if not third_party_used:
            stale_reasons.append("antigravity_missing_3p_bucket")

    if not non_fable_summary:
        stale_reasons.append("missing_quota_buckets")

    # Never fabricate 0.0 for absent, null, or empty quota readings.
    max_used: float | None = max(non_fable_summary.values()) if non_fable_summary else None
    all_verified_triggers = verified_fresh_values + verified_hard_values
    verified_max_used: float | None = max(all_verified_triggers) if all_verified_triggers else None
    verified_hard_exhausted = bool(verified_hard_values)
    has_valid_quota = (
        (not has_malformed_status)
        and (not has_invalid_bucket)
        and (not has_conflicting_resets)
        and (
            (bool(gemini_used) and bool(third_party_used))
            if provider == "antigravity"
            else bool(non_fable_summary)
        )
    )
    antigravity_paid_shape = (
        provider == "antigravity"
        and has_valid_quota
        and (not antigravity_has_unknown_bucket_family)
        and (not antigravity_has_contradictory_weekly)
        and gemini_has_weekly
        and third_party_has_weekly
    )

    earliest_reset = min(future_resets) if future_resets else None
    dedup_stale = tuple(dict.fromkeys(stale_reasons))
    dedup_stale_unverified = tuple(dict.fromkeys(stale_unverified_reasons))
    dedup_elapsed = tuple(dict.fromkeys(elapsed_unconfirmed_reasons))
    return _QuotaMetrics(
        status=status,
        plan_type=plan_type,
        has_invalid_explicit_plan=has_invalid_explicit_plan,
        extra_usage_enabled=extra_usage_enabled,
        max_used_pct=max_used,
        verified_max_used_pct=verified_max_used,
        verified_hard_exhausted=verified_hard_exhausted,
        has_valid_quota=has_valid_quota,
        antigravity_paid_shape=antigravity_paid_shape,
        earliest_resets_at_ms=earliest_reset,
        updated_at_ms=updated_at_ms,
        bucket_summary=bucket_summary,
        bucket_provenance=bucket_provenance,
        is_stale=bool(dedup_stale),
        stale_reasons=dedup_stale,
        stale_unverified=bool(dedup_stale_unverified),
        stale_unverified_reasons=dedup_stale_unverified,
        has_elapsed_unconfirmed=has_elapsed_unconfirmed,
        elapsed_unconfirmed_reasons=dedup_elapsed,
        has_unknown_provenance=has_unknown_provenance,
        has_conflicting_resets=has_conflicting_resets,
        gemini_max_used_pct=max(gemini_used) if gemini_used else None,
        third_party_max_used_pct=max(third_party_used) if third_party_used else None,
        dual_bucket_live=(
            (gemini_live_bucket and third_party_live_bucket) if provider == "antigravity" else None
        ),
        dual_weekly_live=(
            (gemini_live_weekly and third_party_live_weekly) if provider == "antigravity" else None
        ),
        fable_max_used_pct=max(fable_used_values) if fable_used_values else None,
        fable_verified_max_used_pct=max(fable_verified_values) if fable_verified_values else None,
    )


def _unwrap_result(payload: dict[str, Any]) -> dict[str, Any]:
    res = payload.get("result")
    return res if isinstance(res, dict) else payload


def _validate_rl_active_id(prov_rl: Any) -> bool:
    """Validate optional ``accountId`` / ``id`` fields on top-level ``rateLimits[provider]``."""
    if not isinstance(prov_rl, dict):
        return True
    for key in ("accountId", "id"):
        ok_id, _ = _validate_optional_id_field(prov_rl, key)
        if not ok_id:
            return False
    return True


def _validate_provider_section(provider: str, section: dict[str, Any]) -> str | None:
    """Validate the optional provider tag and active/selected/currentAccount fields."""
    if not _provider_field_ok(provider, section):
        return "section_malformed"
    for id_key in ("activeAccountId", "selectedAccountId"):
        ok_id, _ = _validate_optional_id_field(section, id_key)
        if not ok_id:
            return "active_id_malformed"
    if "currentAccount" in section and section["currentAccount"] is not None:
        cur = section["currentAccount"]
        if not isinstance(cur, dict):
            return "section_malformed"
        for cur_key in ("id", "accountId"):
            ok_cid, _ = _validate_optional_id_field(cur, cur_key)
            if not ok_cid:
                return "active_id_malformed"
    return None


def _inspect_local_payload(
    local_payload: Any,
    *,
    local_error: str | None,
) -> tuple[bool, str | None, dict[str, str | None]]:
    """Validate local payload acquisition and structure, distinct from NO_HEALTHY_ALTERNATE."""
    clean_local_err = _sanitize_error_token(local_error)
    if local_payload is None:
        reason = clean_local_err or "local_payload_missing"
        return (False, reason, {p: reason for p in PROVIDERS})
    if not isinstance(local_payload, dict):
        reason = clean_local_err or "local_json_not_object"
        return (False, reason, {p: reason for p in PROVIDERS})
    ok_err = _validate_payload_ok(local_payload)
    if ok_err == "ok_false":
        reason = clean_local_err or "local_payload_ok_false"
        return (False, reason, {p: reason for p in PROVIDERS})
    if ok_err == "ok_invalid":
        reason = clean_local_err or "local_payload_ok_invalid"
        return (False, reason, {p: reason for p in PROVIDERS})

    if "result" in local_payload:
        raw_result = local_payload["result"]
        if not isinstance(raw_result, dict):
            reason = "local_result_not_object"
            return (False, reason, {p: reason for p in PROVIDERS})
        root = raw_result
    else:
        root = local_payload

    if not root:
        reason = clean_local_err or "local_payload_empty"
        return (False, reason, {p: reason for p in PROVIDERS})

    rate_limits_raw = root.get("rateLimits")
    if (
        "rateLimits" in root
        and rate_limits_raw is not None
        and not isinstance(rate_limits_raw, dict)
    ):
        reason = "local_rate_limits_malformed"
        return (False, reason, {p: reason for p in PROVIDERS})
    rl_root = rate_limits_raw if isinstance(rate_limits_raw, dict) else {}

    rl_list_keys: dict[str, str] = {
        "antigravity": "antigravityAccounts",
        "claude": "inactiveClaudeAccounts",
        "codex": "inactiveCodexAccounts",
    }

    provider_reasons: dict[str, str | None] = {}
    for provider in PROVIDERS:
        section = root.get(provider)
        if provider not in root or section is None:
            provider_reasons[provider] = "local_provider_missing"
        elif not isinstance(section, dict) or not section:
            provider_reasons[provider] = "local_provider_malformed"
        elif (
            "accounts" in section
            and section["accounts"] is not None
            and (
                not isinstance(section["accounts"], list)
                or any(not isinstance(item, dict) for item in section["accounts"])
            )
        ):
            provider_reasons[provider] = "local_provider_accounts_malformed"
        elif (
            "systemDefault" in section
            and section["systemDefault"] is not None
            and not isinstance(section["systemDefault"], dict)
        ):
            provider_reasons[provider] = "local_provider_malformed"
        else:
            sec_id_err = _validate_provider_section(provider, section)
            if sec_id_err == "active_id_malformed":
                provider_reasons[provider] = "local_active_id_malformed"
                continue
            if sec_id_err is not None:
                provider_reasons[provider] = "local_provider_malformed"
                continue
            prov_rl = rl_root.get(provider)
            list_key = rl_list_keys[provider]
            rl_list = rl_root.get(list_key)
            bad_prov_rl = (
                provider in rl_root and prov_rl is not None and not isinstance(prov_rl, dict)
            )
            bad_rl_list = (
                list_key in rl_root
                and rl_list is not None
                and (
                    not isinstance(rl_list, list)
                    or any(not isinstance(item, dict) for item in rl_list)
                )
            )
            bad_agy_unread_list = (
                provider == "antigravity"
                and "inactiveAntigravityReads" in rl_root
                and rl_root["inactiveAntigravityReads"] is not None
                and (
                    not isinstance(rl_root["inactiveAntigravityReads"], list)
                    or any(
                        not isinstance(item, dict) for item in rl_root["inactiveAntigravityReads"]
                    )
                )
            )
            if bad_prov_rl or bad_rl_list or bad_agy_unread_list:
                provider_reasons[provider] = "local_provider_rate_limits_malformed"
            elif not _validate_rl_active_id(prov_rl):
                provider_reasons[provider] = "local_active_id_malformed"
            else:
                provider_reasons[provider] = None

    invalid_reasons = [r for r in provider_reasons.values() if r is not None]
    if not invalid_reasons and clean_local_err is None:
        return (True, None, provider_reasons)
    top_err = clean_local_err or invalid_reasons[0]
    return (False, top_err, provider_reasons)


def _resolve_target_rl_rows(
    list_rows: list[dict[str, Any]],
    top_rl: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Combine list-level and top-level rateLimits rows deterministically (order-independent)."""
    if not list_rows:
        return [top_rl] if top_rl is not None else []
    if top_rl is None:
        return list(list_rows)
    if len(list_rows) == 1:
        top_upd = _parse_epoch_ms(top_rl.get("updatedAt"))
        list_upd = _parse_epoch_ms(list_rows[0].get("updatedAt"))
        if top_upd is not None and list_upd is not None:
            if top_upd > list_upd:
                return [top_rl]
            if list_upd > top_upd:
                return [list_rows[0]]
    return [*list_rows, top_rl]


def _extract_provider_accounts_detail(
    payload: dict[str, Any],
    provider: str,
    now_ms: int,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
    is_peer: bool = False,
) -> _ProviderExtraction:
    if not isinstance(payload, dict) or _validate_payload_ok(payload) is not None:
        return _ProviderExtraction([], None, frozenset(), (), False)
    if "result" in payload and not isinstance(payload["result"], dict):
        return _ProviderExtraction([], None, frozenset(), (), False)
    root = _unwrap_result(payload)
    section = root.get(provider)
    if not isinstance(section, dict) or _validate_provider_section(provider, section) is not None:
        return _ProviderExtraction([], None, frozenset(), (), False)
    rate_limits_root = root.get("rateLimits")
    if not isinstance(rate_limits_root, dict):
        rate_limits_root = {}
    if not _validate_rl_active_id(rate_limits_root.get(provider)):
        return _ProviderExtraction([], None, frozenset(), (), False)

    accounts_meta: dict[str, dict[str, Any]] = {}
    identity_by_target: dict[str, set[IdentityHash]] = {}
    plans_by_target: dict[str, list[str]] = {}
    invalid_plan_by_target: dict[str, bool] = {}
    extra_usage_by_target: dict[str, bool] = {}
    auth_denied_by_target: dict[str, bool] = {}
    binding_conflict_by_target: dict[str, bool] = {}
    foreign_quota_targets: set[str] = set()
    workspace_labels_by_target: dict[str, list[str]] = {}
    list_rl_by_target: dict[str, list[dict[str, Any]]] = {}
    top_rl_by_target: dict[str, dict[str, Any]] = {}

    def _merge_target(target: str, obj: Any) -> None:
        accounts_meta.setdefault(target, {"id": target})
        identity_by_target.setdefault(target, set()).update(_extract_identity_hashes_from_dict(obj))
        if not isinstance(obj, dict):
            return
        if _has_extra_usage_enabled(obj):
            extra_usage_by_target[target] = True
        if _has_explicit_auth_denial(obj):
            auth_denied_by_target[target] = True
        row_plans, row_invalid = _extract_plan_evidence(obj)
        if row_plans:
            plans_by_target.setdefault(target, []).extend(row_plans)
        if row_invalid:
            invalid_plan_by_target[target] = True
        ws_lbl = obj.get("workspaceLabel")
        if isinstance(ws_lbl, str) and ws_lbl.strip():
            workspace_labels_by_target.setdefault(target, []).append(ws_lbl.strip())

    raw_accounts = section.get("accounts")
    if isinstance(raw_accounts, list):
        for acc in raw_accounts:
            if not isinstance(acc, dict):
                continue
            acc_tgt, acc_id_conflict, acc_valid_ids = _extract_consistent_id(provider, acc)
            acc_prov_ok = _provider_field_ok(provider, acc)
            if _has_extra_usage_enabled(acc):
                for vid in acc_valid_ids:
                    extra_usage_by_target[vid] = True
            if _has_explicit_auth_denial(acc):
                for vid in acc_valid_ids:
                    auth_denied_by_target[vid] = True
            if acc_id_conflict or not acc_prov_ok:
                for vid in acc_valid_ids:
                    binding_conflict_by_target[vid] = True
                    identity_by_target.setdefault(vid, set()).update(
                        _extract_identity_hashes_from_dict(acc)
                    )
                continue
            if acc_tgt is None:
                continue
            _merge_target(acc_tgt, acc)

    # Freeze the registry before joining usage. Observed IDs may carry veto evidence
    # even when they have no authority to become a rotation target.
    registered = frozenset(accounts_meta)
    section_denied = _has_explicit_auth_denial(section)

    _, raw_act_id = _validate_optional_id_field(section, "activeAccountId")
    _, raw_sel_id = _validate_optional_id_field(section, "selectedAccountId")
    norm_act_id = _normalize_explicit_target(provider, raw_act_id)
    norm_sel_id = _normalize_explicit_target(provider, raw_sel_id)

    active_target: str | None = None
    active_target_conflict = is_peer and section_denied
    active_extra_usage_evidence = False
    plausible_active_targets: set[str] = set()
    extra_active_principals: list[_PeerPrincipal] = []
    system_authorized = False
    sys_def: dict[str, Any] | None = None

    top_rl_raw = rate_limits_root.get(provider)
    top_rl = (
        top_rl_raw if isinstance(top_rl_raw, dict) and _has_top_rl_evidence(top_rl_raw) else None
    )

    grant_matches = True
    if provider in ("claude", "codex"):
        sys_def = (
            section.get("systemDefault") if isinstance(section.get("systemDefault"), dict) else None
        )
        grant_target, grant_conflict, grant_valid_ids = _extract_consistent_id(provider, sys_def)
        grant_matches = (
            _provider_field_ok(provider, sys_def)
            and not grant_conflict
            and grant_target in (None, SYSTEM_ALIAS)
        )
        # Retain explicit veto evidence (denial, extra-usage, shared-subject, binding conflict)
        # against every named ID asserted on a systemDefault grant without granting authority.
        if sys_def is not None:
            if _has_extra_usage_enabled(sys_def):
                for vid in grant_valid_ids:
                    extra_usage_by_target[vid] = True
            if _has_explicit_auth_denial(sys_def):
                for vid in grant_valid_ids:
                    auth_denied_by_target[vid] = True
            if not grant_matches:
                sys_def_hashes = _extract_identity_hashes_from_dict(sys_def)
                for vid in grant_valid_ids:
                    binding_conflict_by_target[vid] = True
                    identity_by_target.setdefault(vid, set()).update(sys_def_hashes)

        system_meta_present = bool(
            (
                isinstance(section.get("systemDefaultEmail"), str)
                and section["systemDefaultEmail"].strip()
            )
            or (
                isinstance(section.get("systemDefaultOrganizationUuid"), str)
                and section["systemDefaultOrganizationUuid"].strip()
            )
        )
        sec_sys_has_auth_raw = section.get("systemDefaultHasAuth")
        system_auth_malformed = (
            (
                sys_def is not None
                and "hasAuth" in sys_def
                and not isinstance(sys_def["hasAuth"], bool)
            )
            or (
                sys_def is not None
                and "authenticated" in sys_def
                and not isinstance(sys_def["authenticated"], bool)
            )
            or ("systemDefaultHasAuth" in section and not isinstance(sec_sys_has_auth_raw, bool))
        )
        system_explicitly_denied = (
            auth_denied_by_target.get(SYSTEM_ALIAS, False)
            or _has_explicit_auth_denial(sys_def)
            or sec_sys_has_auth_raw is False
        )
        sys_grant_claims_auth = sys_def is not None and (
            sys_def.get("hasAuth") is True or sys_def.get("authenticated") is True
        )
        system_section_conflict = (
            sec_sys_has_auth_raw is True or sys_grant_claims_auth
        ) and system_explicitly_denied

        # A present grant must bind to this provider's system account with valid boolean auth.
        # Legacy section aliases, section-level affirmative auth, or registered system suffice
        # only when systemDefault is absent.
        if sys_def is not None:
            system_authorized = (
                grant_matches
                and not system_auth_malformed
                and (
                    sys_def.get("hasAuth") is True
                    or ("hasAuth" not in sys_def and sys_def.get("authenticated") is True)
                )
            )
        else:
            system_authorized = not system_auth_malformed and (
                system_meta_present or sec_sys_has_auth_raw is True or SYSTEM_ALIAS in registered
            )
        if system_explicitly_denied:
            system_authorized = False

        # A present systemDefault grant that is neither validly authorized nor explicitly denied
        # (e.g., hasAuth="true", empty {}, or null/contradictory section auth) is unresolved auth,
        # NOT proof of genuine absence.
        system_auth_unresolved = (
            not grant_matches
            or system_auth_malformed
            or system_section_conflict
            or (sys_def is not None and not system_authorized and not system_explicitly_denied)
        )

        # Check explicit active/selected pointer agreement.
        if norm_sel_id is not None and norm_act_id is not None and norm_sel_id != norm_act_id:
            active_target_conflict = True
            plausible_active_targets.update({norm_sel_id, norm_act_id})
            active_target = norm_act_id
        elif norm_act_id is not None or norm_sel_id is not None:
            active_target = norm_act_id or norm_sel_id
        elif system_authorized:
            active_target = SYSTEM_ALIAS
        elif system_auth_unresolved:
            # Misbound, malformed, or unconfirmed systemDefault auth is unresolved,
            # not proof that no account is active (R5 P1-3).
            active_target_conflict = True
            plausible_active_targets.add(SYSTEM_ALIAS)
            unresolved_sys_hashes = set(
                _extract_identity_hashes_from_dict(
                    {
                        "email": section.get("systemDefaultEmail"),
                        "organizationUuid": section.get("systemDefaultOrganizationUuid"),
                    }
                )
            )
            if sys_def is not None:
                unresolved_sys_hashes.update(_extract_identity_hashes_from_dict(sys_def))
            if unresolved_sys_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label="systemDefault:unresolved",
                        identity_hashes=frozenset(unresolved_sys_hashes),
                        has_conflict=True,
                    )
                )

        if active_target is not None:
            plausible_active_targets.add(active_target)

    elif provider == "antigravity":
        if norm_sel_id is not None and norm_act_id is not None and norm_sel_id != norm_act_id:
            active_target_conflict = True
            plausible_active_targets.update({norm_sel_id, norm_act_id})
            active_target = norm_sel_id
        else:
            active_target = norm_sel_id or norm_act_id
            if active_target is not None:
                plausible_active_targets.add(active_target)

    def _registered(target: str) -> bool:
        if _is_foreign_system_alias(provider, target):
            return False
        return system_authorized if target == SYSTEM_ALIAS else target in registered

    if active_target is not None and (
        active_target in binding_conflict_by_target or not _registered(active_target)
    ):
        active_target_conflict = True

    # Process provider account/quota list rows with strict outer + nested ID & provider consistency
    # (R3 P1-1, P1-2, P2-A).
    list_key_by_provider: dict[str, str] = {
        "antigravity": "antigravityAccounts",
        "claude": "inactiveClaudeAccounts",
        "codex": "inactiveCodexAccounts",
    }
    raw_list_items = rate_limits_root.get(list_key_by_provider[provider])
    if raw_list_items is not None and (
        not isinstance(raw_list_items, list)
        or any(not isinstance(item, dict) for item in raw_list_items)
    ):
        active_target_conflict = True
    if isinstance(raw_list_items, list):
        for item in raw_list_items:
            if not isinstance(item, dict):
                continue
            item_tgt, item_id_conflict, item_valid_ids = _extract_consistent_id(provider, item)
            item_prov_ok = _provider_field_ok(provider, item)
            raw_nested_rl = item.get("rateLimits")
            nested_rl_malformed = (
                "rateLimits" in item
                and raw_nested_rl is not None
                and not isinstance(raw_nested_rl, dict)
            )
            if nested_rl_malformed:
                active_target_conflict = True
                item_hashes = _extract_identity_hashes_from_dict(item)
                for vid in item_valid_ids:
                    binding_conflict_by_target[vid] = True
                    identity_by_target.setdefault(vid, set()).update(item_hashes)
            nested_rl = raw_nested_rl if isinstance(raw_nested_rl, dict) else None
            nested_tgt: str | None = None
            nested_id_conflict = False
            nested_valid_ids: frozenset[str] = frozenset()
            nested_prov_ok = True
            if nested_rl is not None:
                nested_tgt, nested_id_conflict, nested_valid_ids = _extract_consistent_id(
                    provider, nested_rl
                )
                nested_prov_ok = _provider_field_ok(provider, nested_rl)

            all_row_ids = item_valid_ids | nested_valid_ids
            id_conflict = (
                item_id_conflict
                or nested_id_conflict
                or (nested_tgt is not None and nested_tgt != item_tgt)
            )
            foreign = not item_prov_ok or not nested_prov_ok
            if id_conflict or foreign:
                # Neither side can grant capacity. Both sides retain every veto, even
                # when a different, well-formed row also names one of these IDs.
                hashes = _extract_identity_hashes_from_dict(
                    item
                ) | _extract_identity_hashes_from_dict(nested_rl)
                for vid in all_row_ids:
                    binding_conflict_by_target[vid] = True
                    if foreign:
                        foreign_quota_targets.add(vid)
                    if _has_extra_usage_enabled(item) or _has_extra_usage_enabled(nested_rl):
                        extra_usage_by_target[vid] = True
                    if _has_explicit_auth_denial(item) or _has_explicit_auth_denial(nested_rl):
                        auth_denied_by_target[vid] = True
                    if vid == active_target and vid not in item_valid_ids and not is_peer:
                        # A spare naming the local active ID cannot redefine that
                        # principal. Retain the disputed identities only for vetoes.
                        if hashes:
                            extra_active_principals.append(
                                _PeerPrincipal("disputed", frozenset(hashes), True)
                            )
                    else:
                        identity_by_target.setdefault(vid, set()).update(hashes)
                if active_target in all_row_ids and (is_peer or active_target in item_valid_ids):
                    active_target_conflict = True
                    plausible_active_targets.update(all_row_ids)
                continue
            if item_tgt is None:
                continue
            _merge_target(item_tgt, item)
            if nested_rl is not None:
                list_rl_by_target.setdefault(item_tgt, []).append(nested_rl)
                _merge_target(item_tgt, nested_rl)

    # Unified top-level rateLimits[provider] handling across all 3 providers (R3 P1-1).
    # NEVER discard orphan top-level active quota, peer-collision, or extraUsage/card evidence
    # when active pointers are missing or conflicting!
    if active_target is not None and active_target not in accounts_meta:
        accounts_meta[active_target] = {"id": active_target}
    if top_rl is not None:
        rl_tgt, rl_id_conflict, rl_valid_ids = _extract_consistent_id(provider, top_rl)
        rl_prov_ok = _provider_field_ok(provider, top_rl)
        rl_hashes = frozenset(_extract_identity_hashes_from_dict(top_rl))

        if _has_extra_usage_enabled(top_rl):
            active_extra_usage_evidence = True
            for vid in rl_valid_ids:
                extra_usage_by_target[vid] = True
        if _has_explicit_auth_denial(top_rl):
            if rl_valid_ids:
                for vid in rl_valid_ids:
                    auth_denied_by_target[vid] = True
            elif active_target is not None:
                auth_denied_by_target[active_target] = True

        if rl_id_conflict or not rl_prov_ok:
            # R3 P1-1 (competingTopIds / ambiguousCollision / wrong top-level provider).
            active_target_conflict = True
            plausible_active_targets.update(rl_valid_ids)
            if rl_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label=f"rateLimits:{provider}",
                        identity_hashes=rl_hashes,
                        has_conflict=True,
                    )
                )
        elif active_target is None:
            # R3 P1-1 (orphanQuotaCollisionCard / activeQuotaNamesSpare): top-level active
            # quota exists without any active/selected pointer -> fail closed, exclude ALL
            # plausible active targets, and retain collision & card evidence!
            active_target_conflict = True
            plausible_active_targets.update(rl_valid_ids)
            if rl_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label=f"rateLimits:{rl_tgt or provider}",
                        identity_hashes=rl_hashes,
                        has_conflict=_has_same_type_conflict(rl_hashes),
                    )
                )
        elif rl_tgt is not None and rl_tgt != active_target:
            active_target_conflict = True
            plausible_active_targets.add(rl_tgt)
            if rl_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label=f"rateLimits:{rl_tgt}",
                        identity_hashes=rl_hashes,
                        has_conflict=_has_same_type_conflict(rl_hashes),
                    )
                )
        else:
            top_rl_by_target[active_target] = top_rl
            if active_target in accounts_meta:
                if is_peer and rl_tgt is None:
                    # On peer, keep unbound top-level rateLimits identity separate for
                    # independent comparison while checking same-type conflict.
                    if rl_hashes:
                        extra_active_principals.append(
                            _PeerPrincipal(
                                label=f"rateLimits:{provider}",
                                identity_hashes=rl_hashes,
                                has_conflict=_has_same_type_conflict(rl_hashes),
                            )
                        )
                else:
                    _merge_target(active_target, top_rl)

    # P1-1: Principal-bound currentAccount handling (NO wrong-principal join onto active!).
    cur_acc = section.get("currentAccount")
    if isinstance(cur_acc, dict):
        cur_tgt, cur_id_conflict, cur_valid_ids = _extract_consistent_id(provider, cur_acc)
        cur_prov_ok = _provider_field_ok(provider, cur_acc)
        cur_hashes = frozenset(_extract_identity_hashes_from_dict(cur_acc))

        if _has_extra_usage_enabled(cur_acc):
            active_extra_usage_evidence = True
            for vid in cur_valid_ids:
                extra_usage_by_target[vid] = True
        if _has_explicit_auth_denial(cur_acc):
            if cur_valid_ids:
                for vid in cur_valid_ids:
                    auth_denied_by_target[vid] = True
            elif active_target is not None:
                auth_denied_by_target[active_target] = True

        if cur_id_conflict or not cur_prov_ok:
            active_target_conflict = True
            plausible_active_targets.update(cur_valid_ids)
            if cur_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label="currentAccount",
                        identity_hashes=cur_hashes,
                        has_conflict=True,
                    )
                )
        elif active_target is None:
            # noActiveCurrent: activeAccountId/selectedAccountId absent yet currentAccount set!
            active_target_conflict = True
            if cur_tgt is not None:
                plausible_active_targets.add(cur_tgt)
            if cur_hashes:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label=f"currentAccount:{cur_tgt or 'unbound'}",
                        identity_hashes=cur_hashes,
                        has_conflict=_has_same_type_conflict(cur_hashes),
                    )
                )
        elif cur_tgt is not None and cur_tgt != active_target:
            # wrongJoin / selectCurrent: NEVER merge different-ID currentAccount onto active!
            active_target_conflict = True
            plausible_active_targets.add(cur_tgt)
            combined_cur = set(cur_hashes)
            if cur_tgt in identity_by_target:
                combined_cur.update(identity_by_target[cur_tgt])
            frozen_cur = frozenset(combined_cur)
            if frozen_cur:
                extra_active_principals.append(
                    _PeerPrincipal(
                        label=f"currentAccount:{cur_tgt}",
                        identity_hashes=frozen_cur,
                        has_conflict=_has_same_type_conflict(frozen_cur),
                    )
                )
        elif cur_tgt is not None and cur_tgt == active_target:
            _merge_target(active_target, cur_acc)
        else:
            # ID-less currentAccount with a known active_target:
            # on local, merge into active (same-type conflict check still catches mismatches);
            # on peer, keep as independent peer record to prevent cross-row pooling
            # (peerPartial) while checking same-type conflict against active_target!
            if is_peer:
                if cur_hashes:
                    active_existing = frozenset(identity_by_target.get(active_target, set()))
                    cross_conflict = _has_same_type_conflict(active_existing | cur_hashes)
                    extra_active_principals.append(
                        _PeerPrincipal(
                            label="currentAccount",
                            identity_hashes=cur_hashes,
                            has_conflict=_has_same_type_conflict(cur_hashes) or cross_conflict,
                        )
                    )
            elif active_target in accounts_meta:
                _merge_target(active_target, cur_acc)

    if provider in ("claude", "codex") and (system_authorized or SYSTEM_ALIAS in accounts_meta):
        _merge_target(
            SYSTEM_ALIAS,
            {
                "email": section.get("systemDefaultEmail"),
                "organizationUuid": section.get("systemDefaultOrganizationUuid"),
            },
        )
        if sys_def is not None and grant_matches:
            _merge_target(SYSTEM_ALIAS, sys_def)

    # Orca 1.4.312 Issue #68348: track inactive Antigravity accounts explicitly reported as
    # clean `not-read` in `rateLimits.inactiveAntigravityReads` so they classify cleanly as
    # `standby_unread` rather than conflating with broken/stale auth errors. Fail closed
    # (keep as error) if ANY row carries error/auth/ownership/sign-out fault fields.
    _agy_fault_keys = (
        "error",
        "failureKind",
        "authFailureAccount",
        "signedOutAt",
        "unverifiableOwner",
        "ownerNotSetUp",
    )

    def _has_agy_fault(mapping: dict[str, Any]) -> bool:
        for fk in _agy_fault_keys:
            val = mapping.get(fk)
            if val is not None and val is not False and val != "":
                return True
        usage_meta = mapping.get("usageMetadata")
        if usage_meta is not None:
            if not isinstance(usage_meta, dict):
                return True
            for fk in _agy_fault_keys:
                val = usage_meta.get(fk)
                if val is not None and val is not False and val != "":
                    return True
        return False

    agy_unread_targets: set[str] = set()
    agy_unread_faulted: set[str] = set()
    if provider == "antigravity":
        raw_accounts = section.get("accounts")
        if isinstance(raw_accounts, list):
            for acc_item in raw_accounts:
                if not isinstance(acc_item, dict):
                    continue
                a_tgt, a_conflict, _ = _extract_consistent_id(provider, acc_item)
                if a_tgt is not None and (a_conflict or _has_agy_fault(acc_item)):
                    agy_unread_faulted.add(a_tgt)
        raw_inactive_reads = rate_limits_root.get("inactiveAntigravityReads")
        if isinstance(raw_inactive_reads, list):
            for read_item in raw_inactive_reads:
                if not isinstance(read_item, dict):
                    continue
                r_tgt, r_conflict, _ = _extract_consistent_id(provider, read_item)
                if r_conflict or r_tgt is None:
                    continue
                raw_r_status = read_item.get("status")
                is_clean_unread = (
                    isinstance(raw_r_status, str)
                    and raw_r_status.strip().lower() in ("not-read", "not_read")
                    and not _has_agy_fault(read_item)
                )
                if is_clean_unread:
                    agy_unread_targets.add(r_tgt)
                else:
                    agy_unread_faulted.add(r_tgt)
        agy_unread_targets -= agy_unread_faulted

    snapshots: list[AccountSnapshot] = []
    for target in accounts_meta:
        rl_rows = _resolve_target_rl_rows(
            list_rl_by_target.get(target, []), top_rl_by_target.get(target)
        )
        metrics = _extract_quota_metrics(
            rl_rows,
            now_ms,
            provider=provider,
            expected_target=target,
            threshold_pct=threshold_pct,
            max_stale_hours=max_stale_hours,
        )
        extra_plans = tuple(dict.fromkeys(plans_by_target.get(target, ())))
        has_invalid_plan = metrics.has_invalid_explicit_plan or invalid_plan_by_target.get(
            target, False
        )
        extra_usage_enabled = metrics.extra_usage_enabled or extra_usage_by_target.get(
            target, False
        )
        ws_labels = workspace_labels_by_target.get(target, ())
        free_ws_label = next((lbl for lbl in ws_labels if "(free)" in lbl.lower()), None)
        ws_label = free_ws_label or (ws_labels[0] if ws_labels else None)
        effective_plan = metrics.plan_type or (extra_plans[0] if extra_plans else None)
        is_paid = _is_paid_account(
            provider,
            metrics.plan_type,
            ws_label,
            extra_plans=extra_plans,
            has_invalid_explicit_plan=has_invalid_plan,
        )
        id_hashes = frozenset(identity_by_target.get(target, set()))
        id_conflict = _has_same_type_conflict(id_hashes)
        binding_conflict = binding_conflict_by_target.get(target, False)
        has_valid_quota = metrics.has_valid_quota and target not in foreign_quota_targets
        is_selectable = (
            not section_denied
            and _registered(target)
            and not auth_denied_by_target.get(target, False)
            and target not in foreign_quota_targets
        )
        is_standby_unread = (
            provider == "antigravity"
            and target != active_target
            and target in agy_unread_targets
            and not rl_rows
            and is_selectable
            and not binding_conflict
        )
        effective_status = "standby_unread" if is_standby_unread else metrics.status
        snapshots.append(
            AccountSnapshot(
                provider=provider,
                target=target,
                short_id=_short_id(target),
                is_active=(target == active_target),
                status=effective_status,
                plan_type=effective_plan,
                is_paid=is_paid,
                extra_usage_enabled=extra_usage_enabled,
                max_used_pct=metrics.max_used_pct,
                verified_max_used_pct=metrics.verified_max_used_pct,
                verified_hard_exhausted=metrics.verified_hard_exhausted,
                has_valid_quota=has_valid_quota,
                earliest_resets_at_ms=metrics.earliest_resets_at_ms,
                identity_hashes=id_hashes,
                has_identity_conflict=id_conflict,
                has_binding_conflict=binding_conflict,
                is_selectable=is_selectable,
                updated_at_ms=metrics.updated_at_ms,
                bucket_summary=metrics.bucket_summary,
                bucket_provenance=metrics.bucket_provenance,
                is_stale=metrics.is_stale,
                stale_reasons=metrics.stale_reasons,
                stale_unverified=metrics.stale_unverified,
                stale_unverified_reasons=metrics.stale_unverified_reasons,
                has_elapsed_unconfirmed=metrics.has_elapsed_unconfirmed,
                elapsed_unconfirmed_reasons=metrics.elapsed_unconfirmed_reasons,
                has_unknown_provenance=metrics.has_unknown_provenance,
                has_conflicting_resets=metrics.has_conflicting_resets,
                gemini_max_used_pct=metrics.gemini_max_used_pct,
                third_party_max_used_pct=metrics.third_party_max_used_pct,
                dual_bucket_live=metrics.dual_bucket_live,
                dual_weekly_live=metrics.dual_weekly_live,
                antigravity_paid_shape=metrics.antigravity_paid_shape,
                fable_max_used_pct=metrics.fable_max_used_pct,
                fable_verified_max_used_pct=metrics.fable_verified_max_used_pct,
                standby_unread=is_standby_unread,
            )
        )

    # Build independent principal records for EVERY plausible active target (never pooled!).
    principals: list[_PeerPrincipal] = []
    snaps_by_target = {s.target: s for s in snapshots}
    for tgt in sorted(plausible_active_targets):
        snap = snaps_by_target.get(tgt)
        if snap is not None:
            principals.append(
                _PeerPrincipal(
                    label=tgt,
                    identity_hashes=snap.identity_hashes,
                    has_conflict=snap.has_identity_conflict or snap.has_binding_conflict,
                )
            )
        else:
            principals.append(
                _PeerPrincipal(label=tgt, identity_hashes=frozenset(), has_conflict=False)
            )

    # For peer unbound rateLimits/currentAccount records, also check same-type conflict against
    # active_target's own identity hashes so conflictingPeer is always detected.
    active_snap = snaps_by_target.get(active_target) if active_target is not None else None
    for ep in extra_active_principals:
        ep_conflict = ep.has_conflict
        if (
            is_peer
            and active_snap is not None
            and ep.label.startswith("rateLimits:")
            and _has_same_type_conflict(active_snap.identity_hashes | ep.identity_hashes)
        ):
            ep_conflict = True
        principals.append(
            _PeerPrincipal(
                label=ep.label,
                identity_hashes=ep.identity_hashes,
                has_conflict=ep_conflict,
            )
        )

    return _ProviderExtraction(
        snapshots=snapshots,
        active_target=active_target,
        plausible_active_targets=frozenset(plausible_active_targets),
        plausible_active_principals=tuple(principals),
        active_target_conflict=active_target_conflict,
        active_extra_usage_evidence=active_extra_usage_evidence,
    )


def _extract_provider_accounts(
    payload: dict[str, Any],
    provider: str,
    now_ms: int,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
) -> list[AccountSnapshot]:
    return _extract_provider_accounts_detail(
        payload,
        provider,
        now_ms,
        threshold_pct=threshold_pct,
        max_stale_hours=max_stale_hours,
        is_peer=False,
    ).snapshots


def _extract_remote_peer_principals(
    wsl_payload: dict[str, Any] | None, now_ms: int
) -> tuple[dict[str, tuple[_PeerPrincipal, ...]], dict[str, bool]]:
    """Extract independent asserted peer active principals per provider (NEVER pooled)."""
    if not isinstance(wsl_payload, dict) or _validate_payload_ok(wsl_payload) is not None:
        return ({p: () for p in PROVIDERS}, {p: False for p in PROVIDERS})
    if "result" in wsl_payload and not isinstance(wsl_payload["result"], dict):
        return ({p: () for p in PROVIDERS}, {p: False for p in PROVIDERS})
    root = _unwrap_result(wsl_payload)
    if not isinstance(root, dict) or not root:
        return ({p: () for p in PROVIDERS}, {p: False for p in PROVIDERS})

    principals_by_provider: dict[str, tuple[_PeerPrincipal, ...]] = {}
    conflict_by_provider: dict[str, bool] = {}
    for provider in PROVIDERS:
        ext = _extract_provider_accounts_detail(wsl_payload, provider, now_ms, is_peer=True)
        non_empty_or_active = ext.plausible_active_principals
        principals_by_provider[provider] = non_empty_or_active
        all_peer_hashes = (
            frozenset().union(*(p.identity_hashes for p in non_empty_or_active))
            if non_empty_or_active
            else frozenset()
        )
        has_conflict = (
            ext.active_target_conflict
            or any(p.has_conflict for p in non_empty_or_active)
            or _has_same_type_conflict(all_peer_hashes)
        )
        conflict_by_provider[provider] = has_conflict
    return (principals_by_provider, conflict_by_provider)


def extract_wsl_active_hashes(
    wsl_payload: dict[str, Any] | None, now_ms: int
) -> dict[str, frozenset[IdentityHash]]:
    """Return per-provider union view of peer active hashes (internal comparisons stay per-peer)."""
    principals_by_provider, _ = _extract_remote_peer_principals(wsl_payload, now_ms)
    out: dict[str, frozenset[IdentityHash]] = {}
    for provider in PROVIDERS:
        merged: set[IdentityHash] = set()
        for principal in principals_by_provider[provider]:
            merged.update(principal.identity_hashes)
        out[provider] = frozenset(merged)
    return out


def _inspect_remote_peer(
    wsl_payload: dict[str, Any] | None,
    *,
    now_ms: int,
    wsl_reachable: bool | None,
) -> tuple[bool, dict[str, tuple[_PeerPrincipal, ...]], dict[str, str | None]]:
    """Inspect remote peer reachability & per-provider principal-bound verification."""
    empty_principals: dict[str, tuple[_PeerPrincipal, ...]] = {p: () for p in PROVIDERS}
    payload_is_dict = isinstance(wsl_payload, dict)
    effective_reachable = (
        payload_is_dict if wsl_reachable is None else (bool(wsl_reachable) and payload_is_dict)
    )
    if not effective_reachable or not isinstance(wsl_payload, dict):
        return (
            False,
            empty_principals,
            {p: "remote_peer_unreachable" for p in PROVIDERS},
        )

    ok_err = _validate_payload_ok(wsl_payload)
    if ok_err == "ok_false":
        return (
            True,
            empty_principals,
            {p: "remote_peer_payload_empty" for p in PROVIDERS},
        )
    if ok_err == "ok_invalid":
        return (
            True,
            empty_principals,
            {p: "remote_peer_ok_invalid" for p in PROVIDERS},
        )

    if "result" in wsl_payload:
        raw_result = wsl_payload["result"]
        if not isinstance(raw_result, dict):
            return (
                True,
                empty_principals,
                {p: "remote_peer_payload_malformed" for p in PROVIDERS},
            )
        root = raw_result
    else:
        root = wsl_payload

    if not isinstance(root, dict) or not root:
        return (
            True,
            empty_principals,
            {p: "remote_peer_payload_empty" for p in PROVIDERS},
        )

    principals_by_provider, conflict_by_provider = _extract_remote_peer_principals(
        wsl_payload, now_ms
    )
    rl_list_keys: dict[str, str] = {
        "antigravity": "antigravityAccounts",
        "claude": "inactiveClaudeAccounts",
        "codex": "inactiveCodexAccounts",
    }
    raw_rl_root = root.get("rateLimits")
    rl_root_malformed = (
        "rateLimits" in root and raw_rl_root is not None and not isinstance(raw_rl_root, dict)
    )
    rl_root = raw_rl_root if isinstance(raw_rl_root, dict) else {}
    reasons: dict[str, str | None] = {}
    for provider in PROVIDERS:
        section = root.get(provider)
        principals = principals_by_provider[provider]
        if rl_root_malformed:
            reasons[provider] = "remote_peer_payload_malformed"
            continue
        if not isinstance(section, dict) or not section:
            reasons[provider] = "remote_peer_payload_empty"
        elif (
            "accounts" in section
            and section["accounts"] is not None
            and (
                not isinstance(section["accounts"], list)
                or any(not isinstance(item, dict) for item in section["accounts"])
            )
        ) or (
            "systemDefault" in section
            and section["systemDefault"] is not None
            and not isinstance(section["systemDefault"], dict)
        ):
            reasons[provider] = "remote_peer_payload_malformed"
        else:
            sec_id_err = _validate_provider_section(provider, section)
            prov_rl = rl_root.get(provider)
            list_key = rl_list_keys[provider]
            rl_list = rl_root.get(list_key)
            bad_prov_rl = (
                provider in rl_root and prov_rl is not None and not isinstance(prov_rl, dict)
            )
            bad_rl_list = (
                list_key in rl_root
                and rl_list is not None
                and (
                    not isinstance(rl_list, list)
                    or any(not isinstance(item, dict) for item in rl_list)
                )
            )
            bad_nested_rl = isinstance(rl_list, list) and any(
                isinstance(item, dict)
                and "rateLimits" in item
                and item["rateLimits"] is not None
                and not isinstance(item["rateLimits"], dict)
                for item in rl_list
            )
            bad_current = (
                "currentAccount" in section
                and section["currentAccount"] is not None
                and not isinstance(section["currentAccount"], dict)
            )
            if bad_prov_rl or bad_rl_list or bad_nested_rl or bad_current:
                reasons[provider] = "remote_peer_payload_malformed"
            elif sec_id_err == "active_id_malformed" or not _validate_rl_active_id(prov_rl):
                reasons[provider] = "remote_peer_active_id_malformed"
            elif sec_id_err is not None:
                reasons[provider] = "remote_peer_payload_malformed"
            elif conflict_by_provider[provider]:
                reasons[provider] = "remote_peer_identity_conflict"
            elif not principals or any(not p.identity_hashes for p in principals):
                reasons[provider] = "remote_peer_identity_missing"
            else:
                reasons[provider] = None
    return (True, principals_by_provider, reasons)


def _parse_exclude_tokens(raw_text: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for line in raw_text.splitlines():
        body = line.split("#", 1)[0].strip()
        if not body:
            continue
        for part in re.split(r"[,\s]+", body):
            cleaned = part.strip()
            if cleaned:
                tokens.append(cleaned)
    return tuple(tokens)


def _default_exclude_prefixes_from_env() -> tuple[str, ...]:
    raw = os.environ.get(EXCLUDE_PREFIXES_ENV, "")
    return _parse_exclude_tokens(raw) if raw.strip() else ()


def _load_exclude_prefixes_file(path: Path) -> tuple[str, ...]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"exclude_file unreadable ({type(exc).__name__})") from exc
    return _parse_exclude_tokens(raw_text)


def _normalize_exclude_prefixes(
    exclude_prefixes: tuple[str, ...] | frozenset[str],
    *,
    enforce_master_exclusions: bool,
) -> frozenset[str]:
    prefixes: set[str] = set()
    if enforce_master_exclusions:
        prefixes.update(MASTER_STANDING_EXCLUSIONS)
    for raw in exclude_prefixes:
        if not isinstance(raw, str):
            raise ValueError(f"exclude_prefixes entries must be str, got {type(raw).__name__}")
        cleaned = raw.strip().lower()
        if not cleaned:
            raise ValueError("exclude_prefixes entries must be non-empty")
        if "@" in cleaned or not _SAFE_EXCLUDE_PREFIX_RE.fullmatch(cleaned):
            raise ValueError(
                "exclude_prefixes entry must be an account ID prefix or 'system' "
                "(no emails or whitespace)"
            )
        prefixes.add(cleaned)
    return frozenset(prefixes)


def _is_excluded_target(snap: AccountSnapshot, excluded_prefixes: frozenset[str]) -> bool:
    if not excluded_prefixes:
        return False
    tgt_low = snap.target.strip().lower()
    short_low = snap.short_id.strip().lower()
    if SYSTEM_ALIAS in excluded_prefixes and (
        tgt_low in SYSTEM_ACCOUNT_IDS or short_low == SYSTEM_ALIAS
    ):
        return True
    return any(
        tgt_low.startswith(pref) or short_low.startswith(pref)
        for pref in excluded_prefixes
        if pref != SYSTEM_ALIAS
    )


def _build_select_command(provider: str, target: str | None) -> tuple[list[str] | None, str | None]:
    if (
        provider not in PROVIDERS
        or not isinstance(target, str)
        or not _SAFE_SELECT_TARGET_RE.fullmatch(target)
    ):
        return (None, None)
    argv = ["orca", "account", "select", "--agent", provider, "--account", target, "--json"]
    return (argv, " ".join(argv))


def evaluate_rotation(
    local_payload: dict[str, Any] | None,
    wsl_payload: dict[str, Any] | None,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    fable_threshold_pct: float = DEFAULT_FABLE_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
    now_ms: int | None = None,
    wsl_reachable: bool | None = None,
    wsl_error: str | None = None,
    local_error: str | None = None,
    selection_strategy: str = "earliest-reset",
    exclude_prefixes: tuple[str, ...] | frozenset[str] = (),
    enforce_master_exclusions: bool = False,
    local_only: bool = False,
) -> dict[str, Any]:
    if (
        isinstance(threshold_pct, bool)
        or not math.isfinite(threshold_pct)
        or not (0.0 < threshold_pct <= 100.0)
    ):
        raise ValueError(f"threshold_pct must be in (0, 100], got {threshold_pct!r}")
    if (
        isinstance(fable_threshold_pct, bool)
        or not math.isfinite(fable_threshold_pct)
        or not (0.0 < fable_threshold_pct <= 100.0)
    ):
        raise ValueError(f"fable_threshold_pct must be in (0, 100], got {fable_threshold_pct!r}")
    if (
        isinstance(max_stale_hours, bool)
        or not math.isfinite(max_stale_hours)
        or max_stale_hours <= 0.0
    ):
        raise ValueError(f"max_stale_hours must be > 0, got {max_stale_hours!r}")
    if selection_strategy not in SUPPORTED_SELECTION_STRATEGIES:
        raise ValueError(
            f"selection_strategy must be one of {SUPPORTED_SELECTION_STRATEGIES}, "
            f"got {selection_strategy!r}"
        )

    effective_master_exclusions = enforce_master_exclusions or local_only
    effective_exclusions = _normalize_exclude_prefixes(
        exclude_prefixes, enforce_master_exclusions=effective_master_exclusions
    )

    ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    clean_error = _sanitize_error_token(wsl_error)
    local_ok, top_local_error, local_provider_reasons = _inspect_local_payload(
        local_payload, local_error=local_error
    )
    if local_only:
        wsl_ok = False
        peer_principals_by_prov: dict[str, tuple[_PeerPrincipal, ...]] = {p: () for p in PROVIDERS}
        peer_reasons: dict[str, str | None] = {p: None for p in PROVIDERS}
    else:
        wsl_ok, peer_principals_by_prov, peer_reasons = _inspect_remote_peer(
            wsl_payload, now_ms=ts_ms, wsl_reachable=wsl_reachable
        )

    providers_report: dict[str, Any] = {}
    any_rotate = False

    for provider in PROVIDERS:
        local_invalid_reason = local_provider_reasons[provider]
        peer_unverified_reason = (
            "local_only_no_remote_peer" if local_only else peer_reasons[provider]
        )
        peer_verified = (not local_only) and (peer_reasons[provider] is None)
        can_evaluate_candidates = local_only or peer_verified
        peer_principals = peer_principals_by_prov.get(provider, ())

        if local_invalid_reason is not None or not isinstance(local_payload, dict):
            local_reasons = [local_invalid_reason or top_local_error or "local_payload_invalid"]
            if not peer_verified and peer_unverified_reason is not None:
                local_reasons.append(peer_unverified_reason)
            providers_report[provider] = {
                "decision": "LOCAL_DATA_INVALID",
                "rotate_needed": False,
                "reasons": list(dict.fromkeys(local_reasons)),
                "local_valid": False,
                "peer_verified": peer_verified,
                "peer_unverified_reason": peer_unverified_reason,
                "active_short_id": None,
                "active_status": None,
                "active_plan": None,
                "active_max_used_pct": None,
                "active_gemini_max_used_pct": None,
                "active_3p_max_used_pct": None,
                "active_dual_bucket_live": False if provider == "antigravity" else None,
                "active_dual_weekly_live": False if provider == "antigravity" else None,
                "active_updated_at_ms": None,
                "active_is_stale": True,
                "active_stale_unverified": False,
                "active_has_elapsed_unconfirmed": False,
                "active_bucket_provenance": {},
                "active_buckets_fresh": False,
                "active_extra_usage_enabled": False,
                "active_wsl_collision": False,
                "active_remote_collision": False,
                "eligible_alternates_count": 0,
                "stale_alternates_count": 0,
                "stale_unverified_count": 0,
                "error_accounts_count": 0,
                "standby_unread_count": 0,
                "standby_unread_short_ids": [],
                "excluded_candidates_count": 0,
                "unverified_candidates_count": 0,
                "tier1_eligible_count": 0,
                "tier2_escape_count": 0,
                "selection_tier": None,
                "target_account": None,
                "target_short_id": None,
                "target_max_used_pct": None,
                "target_earliest_resets_at_ms": None,
                "target_is_stale": None,
                "select_command": None,
                "select_command_shell": None,
                "idle_healthy_alternates": [],
                "fable_threshold_pct": fable_threshold_pct if provider == "claude" else None,
                "active_fable_used_pct": None,
                "active_fable_eligible": False if provider == "claude" else None,
                "active_fable_over_cap": False if provider == "claude" else None,
                "fable_eligible_alternates_count": 0 if provider == "claude" else None,
                "total_accounts": 0,
            }
            continue

        extraction = _extract_provider_accounts_detail(
            local_payload,
            provider,
            ts_ms,
            threshold_pct=threshold_pct,
            max_stale_hours=max_stale_hours,
            is_peer=False,
        )
        snaps = extraction.snapshots
        # Internal v2 snapshot-level counter (NB-1): counts 1 per snapshot flagged stale_unverified
        # (including active) BEFORE candidate exclusions, using the rounded 2-decimal policy
        # (independent of external unrounded per-observation predicates). Non-ok snapshots counted
        # separately (may overlap); Orca 1.4.312 #68348 `standby_unread` rows tracked distinctly.
        stale_unverified_count = sum(1 for snap in snaps if snap.stale_unverified)
        standby_unread_snaps = [snap for snap in snaps if snap.standby_unread]
        standby_unread_count = len(standby_unread_snaps)
        standby_unread_short_ids = sorted(snap.short_id for snap in standby_unread_snaps)
        error_accounts_count = sum(
            1 for snap in snaps if snap.status not in ("ok", "standby_unread")
        )

        active = next((s for s in snaps if s.is_active), None)
        effective_active_extra_usage = (
            active.extra_usage_enabled if active is not None else False
        ) or extraction.active_extra_usage_evidence

        # P1-1: Validate active account identity & target pointers BEFORE entering Tier 1/Tier 2.
        # Always preserve explicit collision evidence across EVERY plausible active principal vs
        # EVERY asserted peer principal even when conflicts exist!
        active_identity_reasons: list[str] = []
        active_collides = False

        if peer_principals:
            for act_p in extraction.plausible_active_principals:
                for peer_p in peer_principals:
                    if act_p.identity_hashes & peer_p.identity_hashes:
                        active_collides = True
                        break
                if active_collides:
                    break

        # Disputed evidence can veto a candidate, but cannot by itself authorize
        # failover by manufacturing an active collision or card trigger.
        if extraction.active_target_conflict or (
            active is not None
            and active.has_binding_conflict
            and (active_collides or effective_active_extra_usage)
        ):
            active_identity_reasons.append("active_target_conflict")

        if active is not None:
            if not active.identity_hashes:
                active_identity_reasons.append("active_identity_missing")
            elif active.has_identity_conflict:
                active_identity_reasons.append("active_identity_conflict")
            elif peer_verified:
                active_peer_cmp = _compare_against_peer_principals(
                    active.identity_hashes, peer_principals
                )
                if active_peer_cmp == "collision":
                    active_collides = True
                elif active_peer_cmp == "conflict":
                    active_identity_reasons.append("active_identity_conflict")
                elif active_peer_cmp in ("missing", "incomparable"):
                    active_identity_reasons.append("active_identity_incomparable")

        triggers: list[str] = []
        if active is None:
            if not extraction.active_target_conflict:
                triggers.append("no_active_account")
            if effective_active_extra_usage:
                triggers.append("active_extra_usage_enabled")
            if active_collides:
                triggers.append("remote_active_pool_collision")
        else:
            # Explicit error statuses trigger failover; "unknown" (absent quota) holds degraded.
            if active.status not in ("ok", "unknown"):
                triggers.append(f"active_status_{active.status}")
            if effective_active_extra_usage:
                triggers.append("active_extra_usage_enabled")
            # P1-3 & P2-2: Only fresh measured readings (or dated future-reset >= 100%) trigger.
            if (
                active.verified_max_used_pct is not None
                and active.verified_max_used_pct >= threshold_pct
            ):
                triggers.append(
                    f"active_used_pct_{active.verified_max_used_pct:g}_ge_{threshold_pct:g}"
                )
            if active_collides:
                triggers.append("remote_active_pool_collision")

        is_hard_trigger = (
            (active is None and not extraction.active_target_conflict)
            or (active is not None and active.status not in ("ok", "unknown"))
            or effective_active_extra_usage
            or active_collides
            or (active is not None and active.verified_hard_exhausted)
        )

        tier1: list[AccountSnapshot] = []
        tier2: list[AccountSnapshot] = []
        stale_alternates_count = 0
        excluded_candidates_count = 0
        unverified_candidates_count = 0
        missing_id_candidates_count = 0
        conflicting_id_candidates_count = 0
        incomparable_id_candidates_count = 0

        if can_evaluate_candidates and not active_identity_reasons:
            for cand in snaps:
                # Exclude EVERY plausible active target ID from candidate selection (P1-1).
                if cand.target in extraction.plausible_active_targets:
                    continue
                if active is not None and cand.target == active.target:
                    continue
                if _is_excluded_target(cand, effective_exclusions):
                    excluded_candidates_count += 1
                    continue
                # Exclude unauthenticated / explicitly denied / unbound system targets (P1-2).
                if not cand.is_selectable:
                    continue
                if cand.extra_usage_enabled:
                    continue
                if cand.has_binding_conflict:
                    unverified_candidates_count += 1
                    conflicting_id_candidates_count += 1
                    continue
                if cand.status != "ok":
                    continue
                if not cand.is_paid:
                    continue

                if local_only:
                    remote_cmp = "disjoint"
                else:
                    remote_cmp = _compare_against_peer_principals(
                        cand.identity_hashes, peer_principals
                    )
                    if remote_cmp == "collision":
                        continue
                active_cmp = (
                    _compare_identities(cand.identity_hashes, active.identity_hashes)
                    if active is not None
                    else "disjoint"
                )
                if active_cmp == "collision" or any(
                    cand.identity_hashes & principal.identity_hashes
                    for principal in extraction.plausible_active_principals
                ):
                    continue

                cand_paid_shape_ok = (
                    provider != "antigravity"
                    or cand.plan_type is not None
                    or cand.antigravity_paid_shape
                )
                cand_measured_ok = (
                    cand.has_valid_quota
                    and cand_paid_shape_ok
                    and not cand.stale_unverified
                    and not cand.has_elapsed_unconfirmed
                    and not cand.has_unknown_provenance
                    and not cand.has_conflicting_resets
                    and cand.max_used_pct is not None
                )

                # Fail closed on candidates lacking comparable, conflict-free identity hashes.
                if remote_cmp != "disjoint" or active_cmp != "disjoint":
                    would_be_tier1 = (
                        cand_measured_ok
                        and not cand.is_stale
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < threshold_pct
                    )
                    would_be_tier2 = (
                        is_hard_trigger
                        and cand_measured_ok
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < 100.0
                    )
                    if would_be_tier1 or would_be_tier2:
                        unverified_candidates_count += 1
                        if not cand.identity_hashes:
                            missing_id_candidates_count += 1
                        elif (
                            remote_cmp == "conflict"
                            or active_cmp == "conflict"
                            or cand.has_identity_conflict
                        ):
                            conflicting_id_candidates_count += 1
                        else:
                            incomparable_id_candidates_count += 1
                    continue

                # P1-3 & P2-4: Exclude stale_unverified, elapsed_unconfirmed, and conflicting-reset
                # spares from BOTH Tier 1 and Tier 2.
                if (
                    cand.stale_unverified
                    or cand.has_elapsed_unconfirmed
                    or cand.has_conflicting_resets
                ):
                    continue

                if cand.is_stale:
                    stale_alternates_count += 1

                # Require complete, verified, non-elapsed measured capacity for Tier 1 and Tier 2.
                if not cand_measured_ok or cand.max_used_pct is None:
                    continue

                if not cand.is_stale and cand.max_used_pct < threshold_pct:
                    tier1.append(cand)
                elif cand.max_used_pct < 100.0:
                    tier2.append(cand)

        if selection_strategy in ("least-used", "idle-drain"):
            tier1.sort(
                key=lambda c: (
                    c.max_used_pct if c.max_used_pct is not None else 999.0,
                    0 if c.earliest_resets_at_ms is not None else 1,
                    c.earliest_resets_at_ms if c.earliest_resets_at_ms is not None else sys.maxsize,
                    c.target,
                )
            )
        else:
            tier1.sort(
                key=lambda c: (
                    0 if c.earliest_resets_at_ms is not None else 1,
                    c.earliest_resets_at_ms if c.earliest_resets_at_ms is not None else sys.maxsize,
                    c.max_used_pct if c.max_used_pct is not None else 999.0,
                    c.target,
                )
            )
        tier2.sort(
            key=lambda c: (
                0 if not c.is_stale else 1,
                c.max_used_pct if c.max_used_pct is not None else 999.0,
                0 if c.earliest_resets_at_ms is not None else 1,
                c.earliest_resets_at_ms if c.earliest_resets_at_ms is not None else sys.maxsize,
                c.target,
            )
        )

        # Surface stranded idle healthy seats sorted by lowest utilization first.
        idle_healthy_alternates: list[dict[str, Any]] = []
        for cand in sorted(
            tier1,
            key=lambda c: (
                c.max_used_pct if c.max_used_pct is not None else 999.0,
                0 if c.earliest_resets_at_ms is not None else 1,
                c.earliest_resets_at_ms if c.earliest_resets_at_ms is not None else sys.maxsize,
                c.target,
            ),
        ):
            _, cmd_shell = _build_select_command(provider, cand.target)
            idle_healthy_alternates.append(
                {
                    "short_id": cand.short_id,
                    "plan": cand.plan_type,
                    "max_used_pct": cand.max_used_pct,
                    "earliest_resets_at_ms": cand.earliest_resets_at_ms,
                    "select_command_shell": cmd_shell,
                }
            )

        reasons = list(triggers)
        for snap in snaps:
            if _is_foreign_system_alias(provider, snap.target):
                reasons.append("foreign_system_alias")
            reasons.extend(r for r in snap.stale_reasons if r.startswith("foreign_quota_key:"))
        rotate_needed = False
        selection_tier: str | None = None
        target_account: str | None = None
        target_short_id: str | None = None
        target_max_used: float | None = None
        target_resets_at_ms: int | None = None
        target_is_stale: bool | None = None
        eligible_count = len(tier1)

        active_degraded = active is not None and (
            active.status != "ok"
            or active.is_stale
            or active.stale_unverified
            or active.has_elapsed_unconfirmed
            or active.has_unknown_provenance
            or active.has_conflicting_resets
            or not active.has_valid_quota
            or active.max_used_pct is None
            or (provider == "antigravity" and active.dual_bucket_live is not True)
        )

        if not can_evaluate_candidates:
            decision = "PEER_UNVERIFIED_HOLD"
            if peer_unverified_reason is not None:
                reasons.append(peer_unverified_reason)
            reasons.extend(active_identity_reasons)
            if not wsl_ok and clean_error:
                reasons.append(f"remote_error:{clean_error}")
            eligible_count = 0
        elif active_identity_reasons:
            decision = "PEER_UNVERIFIED_HOLD"
            reasons.extend(active_identity_reasons)
            eligible_count = 0
        elif triggers:
            if tier1:
                any_rotate = True
                rotate_needed = True
                chosen = tier1[0]
                decision = "ROTATE"
                selection_tier = SELECTION_TIER_HEALTHY
                target_account = chosen.target
                target_short_id = chosen.short_id
                target_max_used = chosen.max_used_pct
                target_resets_at_ms = chosen.earliest_resets_at_ms
                target_is_stale = chosen.is_stale
                eligible_count = len(tier1)
            elif is_hard_trigger and tier2:
                any_rotate = True
                rotate_needed = True
                chosen = tier2[0]
                decision = "ROTATE"
                selection_tier = SELECTION_TIER_ESCAPE
                reasons.append("tier2_escape_selected")
                target_account = chosen.target
                target_short_id = chosen.short_id
                target_max_used = chosen.max_used_pct
                target_resets_at_ms = chosen.earliest_resets_at_ms
                target_is_stale = chosen.is_stale
                eligible_count = len(tier2)
            elif unverified_candidates_count > 0:
                decision = "PEER_UNVERIFIED_HOLD"
                if missing_id_candidates_count > 0:
                    reasons.append("candidate_identity_missing")
                if conflicting_id_candidates_count > 0:
                    reasons.append("candidate_identity_conflict")
                if incomparable_id_candidates_count > 0:
                    reasons.append("candidate_identity_incomparable")
                eligible_count = 0
            else:
                decision = "NO_HEALTHY_ALTERNATE"
                eligible_count = 0
        elif active_degraded and active is not None:
            decision = "DEGRADED_HOLD"
            if active.status != "ok":
                reasons.append(f"active_status_{active.status}")
            if active.stale_unverified:
                reasons.append("active_stale_unverified")
                reasons.extend(active.stale_unverified_reasons)
            if active.has_elapsed_unconfirmed:
                reasons.append("active_elapsed_unconfirmed")
                reasons.extend(active.elapsed_unconfirmed_reasons)
            if not active.has_valid_quota or active.max_used_pct is None:
                reasons.append("active_quota_missing")
            reasons.extend(active.stale_reasons)
            eligible_count = len(tier1)
        else:
            decision = "HEALTHY_HOLD"
            eligible_count = len(tier1)

        select_cmd_argv, select_cmd_shell = (
            _build_select_command(provider, target_account) if rotate_needed else (None, None)
        )
        if provider == "claude":
            active_fable_used = active.fable_max_used_pct if active else None
            active_fable_ver = active.fable_verified_max_used_pct if active else None
            active_fable_eligible: bool | None = (
                active is not None
                and active.status == "ok"
                and active.is_paid
                and not active.is_stale
                and not active.stale_unverified
                and not active.has_elapsed_unconfirmed
                and not active.has_conflicting_resets
                and not effective_active_extra_usage
                and active_fable_ver is not None
                and active_fable_ver <= fable_threshold_pct
                and (
                    active.verified_max_used_pct is None
                    or active.verified_max_used_pct < threshold_pct
                )
            )
            active_fable_over_cap: bool | None = (
                active_fable_ver is not None and active_fable_ver > fable_threshold_pct
            ) or (active_fable_used is not None and active_fable_used > fable_threshold_pct)
            fable_elig_alts: int | None = sum(
                1
                for cand in tier1
                if cand.fable_verified_max_used_pct is not None
                and cand.fable_verified_max_used_pct <= fable_threshold_pct
            )
        else:
            active_fable_used = None
            active_fable_eligible = None
            active_fable_over_cap = None
            fable_elig_alts = None

        providers_report[provider] = {
            "decision": decision,
            "rotate_needed": rotate_needed,
            "reasons": list(dict.fromkeys(reasons)),
            "local_valid": True,
            "peer_verified": peer_verified,
            "peer_unverified_reason": peer_unverified_reason,
            "active_short_id": active.short_id if active else None,
            "active_status": active.status if active else None,
            "active_plan": active.plan_type if active else None,
            "active_max_used_pct": active.max_used_pct if active else None,
            "active_gemini_max_used_pct": active.gemini_max_used_pct if active else None,
            "active_3p_max_used_pct": active.third_party_max_used_pct if active else None,
            "active_dual_bucket_live": (
                active.dual_bucket_live
                if active
                else (False if provider == "antigravity" else None)
            ),
            "active_dual_weekly_live": (
                active.dual_weekly_live
                if active
                else (False if provider == "antigravity" else None)
            ),
            "active_updated_at_ms": active.updated_at_ms if active else None,
            "active_is_stale": active.is_stale if active else True,
            "active_stale_unverified": active.stale_unverified if active else False,
            "active_has_elapsed_unconfirmed": (active.has_elapsed_unconfirmed if active else False),
            "active_bucket_provenance": dict(active.bucket_provenance) if active else {},
            "active_buckets_fresh": (
                (
                    not active.is_stale
                    and not active.stale_unverified
                    and not active.has_elapsed_unconfirmed
                    and not active.has_conflicting_resets
                )
                if active
                else False
            ),
            "active_extra_usage_enabled": effective_active_extra_usage,
            "active_wsl_collision": active_collides,
            "active_remote_collision": active_collides,
            "eligible_alternates_count": eligible_count,
            "stale_alternates_count": stale_alternates_count,
            "stale_unverified_count": stale_unverified_count,
            "error_accounts_count": error_accounts_count,
            "standby_unread_count": standby_unread_count,
            "standby_unread_short_ids": standby_unread_short_ids,
            "excluded_candidates_count": excluded_candidates_count,
            "unverified_candidates_count": unverified_candidates_count,
            "tier1_eligible_count": len(tier1),
            "tier2_escape_count": len(tier2),
            "selection_tier": selection_tier,
            "target_account": target_account,
            "target_short_id": target_short_id,
            "target_max_used_pct": target_max_used,
            "target_earliest_resets_at_ms": target_resets_at_ms,
            "target_is_stale": target_is_stale,
            "select_command": select_cmd_argv,
            "select_command_shell": select_cmd_shell,
            "idle_healthy_alternates": idle_healthy_alternates,
            "fable_threshold_pct": fable_threshold_pct if provider == "claude" else None,
            "active_fable_used_pct": active_fable_used,
            "active_fable_eligible": active_fable_eligible,
            "active_fable_over_cap": active_fable_over_cap,
            "fable_eligible_alternates_count": fable_elig_alts,
            "total_accounts": len(snaps),
        }

    local_invalid_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "LOCAL_DATA_INVALID"
    ]
    unverified_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "PEER_UNVERIFIED_HOLD"
    ]
    no_alternate_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "NO_HEALTHY_ALTERNATE"
    ]
    degraded_hold_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "DEGRADED_HOLD"
    ]
    degraded_providers = [
        prov
        for prov in PROVIDERS
        if providers_report[prov]["decision"]
        in ("LOCAL_DATA_INVALID", "PEER_UNVERIFIED_HOLD", "NO_HEALTHY_ALTERNATE", "DEGRADED_HOLD")
    ]
    all_healthy_idle = local_ok and (not any_rotate) and (not degraded_providers)

    active_degraded_categories = sum(
        1
        for group in (
            local_invalid_providers,
            unverified_providers,
            no_alternate_providers,
            degraded_hold_providers,
        )
        if group
    )
    if any_rotate:
        overall_status = "ROTATE_NEEDED"
    elif active_degraded_categories > 1:
        overall_status = "DEGRADED_HOLD"
    elif local_invalid_providers:
        overall_status = "LOCAL_DATA_INVALID"
    elif unverified_providers:
        overall_status = "PEER_UNVERIFIED_HOLD"
    elif no_alternate_providers:
        overall_status = "NO_VIABLE_BACKUP"
    elif degraded_hold_providers:
        overall_status = "DEGRADED_HOLD"
    elif not local_ok:
        overall_status = "LOCAL_DATA_INVALID"
    else:
        overall_status = "ALL_HEALTHY_IDLE"

    rotations: list[dict[str, Any]] = []
    rotation_commands: list[dict[str, Any]] = []
    seen_rotations: set[tuple[str, str]] = set()
    for prov in PROVIDERS:
        info = providers_report[prov]
        tgt = info["target_account"]
        if info["rotate_needed"] and isinstance(tgt, str) and tgt:
            key = (prov, tgt)
            if key not in seen_rotations:
                seen_rotations.add(key)
                rotations.append(
                    {
                        "provider": prov,
                        "from_short_id": info["active_short_id"],
                        "target_account": tgt,
                        "target_short_id": info["target_short_id"],
                        "selection_tier": info["selection_tier"],
                        "reasons": info["reasons"],
                    }
                )
                rotation_commands.append(
                    {
                        "provider": prov,
                        "from_short_id": info["active_short_id"],
                        "target_account": tgt,
                        "target_short_id": info["target_short_id"],
                        "selection_tier": info["selection_tier"],
                        "select_command": info["select_command"],
                        "select_command_shell": info["select_command_shell"],
                    }
                )

    all_peers_verified = (
        (not local_only)
        and wsl_ok
        and all(providers_report[prov]["peer_verified"] for prov in PROVIDERS)
        and not unverified_providers
    )
    peer_mode = (
        "local_only"
        if local_only
        else ("cross_host_verified" if all_peers_verified else "cross_host_unverified")
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "evaluated_at_ms": ts_ms,
        "threshold_pct": threshold_pct,
        "fable_threshold_pct": fable_threshold_pct,
        "max_stale_hours": max_stale_hours,
        "selection_strategy": selection_strategy,
        "peer_mode": peer_mode,
        "cross_host_collision_checked": all_peers_verified,
        "master_exclusions_enforced": effective_master_exclusions,
        "excluded_prefixes": sorted(effective_exclusions),
        "local_ok": local_ok,
        "local_error": top_local_error,
        "local_invalid_providers": local_invalid_providers,
        "wsl_reachable": wsl_ok,
        "remote_reachable": wsl_ok,
        "wsl_error": clean_error,
        "remote_error": clean_error,
        "overall_status": overall_status,
        "all_healthy_idle": all_healthy_idle,
        "degraded_providers": degraded_providers,
        "unverified_providers": unverified_providers,
        "rotate_needed": any_rotate,
        "rotations": rotations,
        "rotation_commands": rotation_commands,
        "providers": providers_report,
    }


def _fetch_local_orca(timeout_secs: int) -> dict[str, Any]:
    orca_bin = shutil.which("orca") or "orca"
    proc = subprocess.run(
        [orca_bin, "account", "list", "--json"],
        capture_output=True,
        text=True,
        timeout=timeout_secs,
        check=False,
    )
    if proc.returncode != 0:
        # Never echo raw CLI stderr/stdout: it may carry account emails or tokens.
        raise RuntimeError(f"local orca account list failed (rc={proc.returncode})")
    return json.loads(proc.stdout)


def _acquire_local_orca(timeout_secs: int) -> tuple[dict[str, Any] | None, str | None]:
    try:
        loaded = _fetch_local_orca(timeout_secs)
    except subprocess.TimeoutExpired:
        return (None, f"local_cli_timeout_{timeout_secs}s")
    except OSError as exc:
        return (None, f"local_cli_os_error:{type(exc).__name__}")
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return (None, "local_json_decode_error")
    except RuntimeError as exc:
        match = re.search(r"rc=(-?\d+)", str(exc))
        if match:
            return (None, f"local_cli_rc_{match.group(1)}")
        return (None, "local_cli_error")
    if not isinstance(loaded, dict):
        return (None, "local_json_not_object")
    return (loaded, None)


def _fetch_wsl_orca(
    target: str,
    port: int | None,
    connect_timeout: int,
    cmd_timeout: int,
    remote_orca_bin: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not target.strip():
        return (None, "remote_ssh_target_unconfigured")
    if not _ssh_target_ok(target.strip(), port):
        return (None, "remote_ssh_target_invalid")
    if remote_orca_bin is not None:
        cleaned_bin = remote_orca_bin.strip()
        if not _remote_orca_bin_ok(cleaned_bin):
            return (None, "remote_orca_bin_invalid")
        remote_cmd = f"{shlex.quote(cleaned_bin)} account list --json"
    else:
        remote_cmd = (
            "if command -v orca >/dev/null 2>&1; then orca account list --json; "
            'else "$HOME/.local/bin/orca" account list --json; fi'
        )
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={connect_timeout}",
        "-o",
        "ControlMaster=no",
    ]
    if port is not None:
        cmd.extend(["-p", str(port)])
    cmd.extend(["--", target.strip(), remote_cmd])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=cmd_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (None, f"remote_ssh_timeout_{cmd_timeout}s")
    except OSError as exc:
        return (None, f"remote_ssh_os_error:{type(exc).__name__}")
    except UnicodeDecodeError:
        return (None, "remote_json_decode_error")
    if proc.returncode != 0:
        return (None, f"remote_ssh_rc_{proc.returncode}")
    try:
        parsed = json.loads(proc.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return (None, "remote_json_decode_error")
    if not isinstance(parsed, dict):
        return (None, "remote_json_not_object")
    return (parsed, None)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mac multi-account rotation precheck (0-token idle, fail-closed isolation)."
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD_PCT,
        help="Max used%% cap (default 82).",
    )
    parser.add_argument(
        "--fable-threshold",
        type=float,
        default=DEFAULT_FABLE_THRESHOLD_PCT,
        help="Decoupled Claude Fable weekly used%% ceiling (default 50).",
    )
    parser.add_argument(
        "--strategy",
        choices=SUPPORTED_SELECTION_STRATEGIES,
        default="earliest-reset",
        help="Tier-1 healthy alternate ranking strategy (default: earliest-reset).",
    )
    parser.add_argument(
        "--exclude",
        dest="exclude_prefixes",
        action="append",
        default=[],
        help=(
            "Account ID prefix or 'system' to exclude from rotation targets "
            "(repeatable; also reads ORCA_ACCOUNT_EXCLUDE_PREFIXES env)."
        ),
    )
    parser.add_argument(
        "--exclude-file",
        type=Path,
        default=None,
        help=(
            "Optional local file of account ID prefixes to exclude "
            "(newline/comma-separated, # comments)."
        ),
    )
    parser.add_argument(
        "--enforce-master-exclusions",
        action="store_true",
        help=(
            "Enforce generic 'system' standing exclusion plus any host-local prefixes from "
            "ORCA_ACCOUNT_EXCLUDE_PREFIXES / --exclude-file / --exclude."
        ),
    )
    parser.add_argument(
        "--max-stale-hours",
        type=float,
        default=DEFAULT_MAX_STALE_HOURS,
        help="Max quota snapshot age in hours before marking stale (default 72).",
    )
    parser.add_argument(
        "--remote-target",
        "--wsl-target",
        dest="remote_target",
        default=_default_remote_target(),
        help="SSH user@host or alias for remote collision check (env: ORCA_REMOTE_SSH_TARGET).",
    )
    parser.add_argument(
        "--remote-port",
        "--wsl-port",
        dest="remote_port",
        type=int,
        default=_default_remote_port(),
        help="SSH port for remote peer (env: ORCA_REMOTE_SSH_PORT, default: 2222).",
    )
    parser.add_argument(
        "--use-ssh-config-port",
        action="store_true",
        help="Omit ssh -p so the target alias port from ~/.ssh/config is used.",
    )
    parser.add_argument(
        "--remote-orca-bin",
        default=_default_remote_orca_bin(),
        help="Explicit remote orca executable path (env: ORCA_REMOTE_ORCA_BIN).",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Evaluate local host pool without remote SSH peer (auto-enforces MASTER exclusions).",
    )
    parser.add_argument(
        "--remote-connect-timeout",
        "--wsl-connect-timeout",
        dest="remote_connect_timeout",
        type=int,
        default=DEFAULT_WSL_CONNECT_TIMEOUT,
        help="SSH ConnectTimeout seconds.",
    )
    parser.add_argument(
        "--remote-timeout",
        "--wsl-timeout",
        dest="remote_timeout",
        type=int,
        default=DEFAULT_WSL_CMD_TIMEOUT,
        help="Total remote SSH command timeout seconds.",
    )
    parser.add_argument(
        "--local-timeout",
        type=int,
        default=DEFAULT_LOCAL_TIMEOUT,
        help="Local orca account list timeout seconds.",
    )
    parser.add_argument(
        "--skip-remote",
        "--skip-wsl",
        dest="skip_remote",
        action="store_true",
        help="Skip remote SSH collision probe (fails closed on rotation).",
    )
    parser.add_argument(
        "--local-json", type=Path, default=None, help="Read local payload from JSON file."
    )
    parser.add_argument(
        "--remote-json",
        "--wsl-json",
        dest="remote_json",
        type=Path,
        default=None,
        help="Read remote payload from JSON file.",
    )
    parser.add_argument(
        "--now-ms", type=int, default=None, help="Override current epoch ms (deterministic tests)."
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser.parse_args(argv)


def _load_local_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return (None, f"local_json_os_error:{type(exc).__name__}")
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return (None, "local_json_decode_error")
    if not isinstance(loaded, dict):
        return (None, "local_json_not_object")
    return (loaded, None)


def _load_remote_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return (None, f"remote_json_os_error:{type(exc).__name__}")
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return (None, "remote_json_decode_error")
    if not isinstance(loaded, dict):
        return (None, "remote_json_not_object")
    return (loaded, None)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    local_payload: dict[str, Any] | None = None
    local_error: str | None = None
    remote_payload: dict[str, Any] | None = None
    remote_error: str | None = None

    effective_port = None if args.use_ssh_config_port else args.remote_port
    if args.local_json is not None:
        local_payload, local_error = _load_local_json(args.local_json)
        if args.local_only:
            remote_error = None
        elif args.skip_remote:
            remote_error = "skipped"
        elif args.remote_json is not None:
            remote_payload, remote_error = _load_remote_json(args.remote_json)
        else:
            remote_error = "remote_json_missing"
    elif args.local_only:
        local_payload, local_error = _acquire_local_orca(args.local_timeout)
        remote_error = None
    elif args.skip_remote:
        local_payload, local_error = _acquire_local_orca(args.local_timeout)
        remote_error = "skipped"
    elif args.remote_json is not None:
        local_payload, local_error = _acquire_local_orca(args.local_timeout)
        remote_payload, remote_error = _load_remote_json(args.remote_json)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_local = pool.submit(_acquire_local_orca, args.local_timeout)
            if args.remote_orca_bin is not None:
                fut_remote = pool.submit(
                    _fetch_wsl_orca,
                    args.remote_target,
                    effective_port,
                    args.remote_connect_timeout,
                    args.remote_timeout,
                    args.remote_orca_bin,
                )
            else:
                fut_remote = pool.submit(
                    _fetch_wsl_orca,
                    args.remote_target,
                    effective_port,
                    args.remote_connect_timeout,
                    args.remote_timeout,
                )
            local_payload, local_error = fut_local.result()
            remote_payload, remote_error = fut_remote.result()

    combined_excludes: list[str] = list(_default_exclude_prefixes_from_env())
    if args.exclude_file is not None:
        combined_excludes.extend(_load_exclude_prefixes_file(args.exclude_file))
    combined_excludes.extend(args.exclude_prefixes)

    report = evaluate_rotation(
        local_payload,
        remote_payload,
        threshold_pct=args.threshold,
        fable_threshold_pct=args.fable_threshold,
        max_stale_hours=args.max_stale_hours,
        now_ms=args.now_ms,
        wsl_reachable=(remote_payload is not None),
        wsl_error=remote_error,
        local_error=local_error,
        selection_strategy=args.strategy,
        exclude_prefixes=tuple(combined_excludes),
        enforce_master_exclusions=args.enforce_master_exclusions,
        local_only=args.local_only,
    )
    rendered = json.dumps(report, indent=2 if args.pretty else None, sort_keys=True)
    if "@" in rendered:
        raise RuntimeError("Refusing to emit output containing '@' (privacy fail-closed guard)")
    print(rendered)
    return 0 if report["rotate_needed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
