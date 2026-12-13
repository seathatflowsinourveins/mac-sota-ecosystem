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
- Note on identity capture time (NB-1): quota ``updatedAt`` reflects quota-snapshot
  observation age only; ``updatedAt`` age alone cannot prove when account identity
  metadata was captured.
- Triggers rotation for a provider ONLY when:
  (A) Local acquisition is valid, cross-host peer isolation is verified, and any
      existing active account has verifiable peer-comparable identity hashes; AND
  (B) The active account is absent (``no_active_account``) OR has a verified live
      trigger:
      * any non-``stale_unverified`` quota bucket >= threshold (default 82% used /
        < 18% remaining), OR
      * explicit error status (``status`` not in ``{"ok", "unknown"}``), OR
      * ``extraUsage.enabled == True`` or ``extraUsageEnabled == True`` ($0 card guard), OR
      * cross-host pool collision with the remote peer's active account for the
        same provider (matched via typed one-way SHA-256 identity hashes — never
        emitting raw emails or org names);
  AND
  (C) At least one verified-paid, ``$0``-card (``extraUsage != true`` /
      ``extraUsageEnabled != true``), valid-measured-quota (including both Gemini
      and Third-Party families for Antigravity, with paid dual-family weekly shape
      when Orca omits ``planType`` on Antigravity), non-``stale_unverified``,
      comparably identity-disjoint alternate exists:
      * Tier 1 (``tier1_healthy``): fresh (within ``max_stale_hours``, including dual
        Gemini and ``3p-*`` bucket freshness for Antigravity) with max used% < threshold
        (earliest positive future reset tie-breaker, then lowest max used%); OR
      * Tier 2 escape (``tier2_exhaustion_escape``): only when the active account is
        hard-blocked (verified live exhaustion >= 100%, explicit error status,
        extraUsage enabled, colliding, or missing) and no Tier 1 alternate exists,
        choosing a non-exhausted (< 100%) verified-paid ``$0``-card valid-measured-quota
        non-``stale_unverified`` comparably-disjoint fallback (preferring fresh over
        ordinary stale).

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
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "tier0.mac-account-rotation-precheck.v2"
PROVIDERS: tuple[str, ...] = ("antigravity", "claude", "codex")
DEFAULT_THRESHOLD_PCT = 82.0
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
            "team",
            "enterprise",
            "business",
            "edu",
            "paid",
            "chatgpt_plus",
            "chatgpt_pro",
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


def _default_remote_port() -> int:
    raw = (os.environ.get("ORCA_REMOTE_SSH_PORT") or os.environ.get("WSL_SSH_PORT") or "").strip()
    if raw.isdigit() and 1 <= int(raw) <= 65535:
        return int(raw)
    return DEFAULT_WSL_PORT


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
    updated_at_ms: int | None = None
    bucket_summary: dict[str, float] = field(default_factory=dict)
    verified_max_used_pct: float | None = None
    has_valid_quota: bool = False
    is_stale: bool = False
    stale_reasons: tuple[str, ...] = ()
    stale_unverified: bool = False
    stale_unverified_reasons: tuple[str, ...] = ()
    gemini_max_used_pct: float | None = None
    third_party_max_used_pct: float | None = None
    dual_bucket_live: bool | None = None
    dual_weekly_live: bool | None = None
    antigravity_paid_shape: bool = False


def _hash_identity(id_type: str, raw: Any) -> IdentityHash | None:
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    if not norm:
        return None
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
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


def _compare_identities(left: frozenset[IdentityHash], right: frozenset[IdentityHash]) -> str:
    """Compare two typed identity sets.

    Returns:
      - ``"collision"``: at least one identical ``(id_type, digest)`` pair overlaps.
      - ``"missing"``: at least one side has no identity evidence at all.
      - ``"incomparable"``: both sides have hashes, but share zero common ``id_type`` namespaces.
      - ``"disjoint"``: >= 1 common ``id_type`` exists on both sides AND zero values overlap.
    """
    if left & right:
        return "collision"
    if not left or not right:
        return "missing"
    left_types = {id_type for id_type, _ in left}
    right_types = {id_type for id_type, _ in right}
    if not (left_types & right_types):
        return "incomparable"
    return "disjoint"


def _short_id(target: str) -> str:
    if target in SYSTEM_ACCOUNT_IDS:
        return SYSTEM_ALIAS
    return target[:8]


def _normalize_target(account_id: str | None) -> str:
    if not account_id or account_id in SYSTEM_ACCOUNT_IDS:
        return SYSTEM_ALIAS
    return account_id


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


_WORD_3P_RE = re.compile(r"(?:^|[^a-z0-9])3p(?:$|[^a-z0-9])")


def _is_3p_bucket(label: str) -> bool:
    low = label.strip().lower()
    if not low:
        return False
    return (
        low.startswith("3p")
        or bool(_WORD_3P_RE.search(low))
        or "third-party" in low
        or "third_party" in low
        or "third party" in low
    )


def _is_gemini_bucket(label: str) -> bool:
    low = label.strip().lower()
    return bool(low) and not _is_3p_bucket(low) and "gemini" in low


def _bucket_text_fields(name: str, bucket: dict[str, Any]) -> tuple[str, ...]:
    fields: list[str] = []
    for raw in (name, bucket.get("id"), bucket.get("group"), bucket.get("name")):
        if isinstance(raw, str) and raw.strip():
            fields.append(raw.strip().lower())
    return tuple(fields)


def _classify_antigravity_bucket_family(name: str, bucket: dict[str, Any]) -> str | None:
    fields = _bucket_text_fields(name, bucket)
    if any(_is_3p_bucket(val) for val in fields):
        return "3p"
    if any(_is_gemini_bucket(val) for val in fields):
        return "gemini"
    return None


def _is_weekly_bucket(name: str, bucket: dict[str, Any]) -> bool:
    for low in _bucket_text_fields(name, bucket):
        if any(tok in low for tok in ("weekly", "week", "7d")):
            return True
    win_mins = bucket.get("windowMinutes")
    if (
        isinstance(win_mins, (int, float))
        and not isinstance(win_mins, bool)
        and math.isfinite(win_mins)
        and win_mins >= 2880
    ):
        return True
    win_secs = bucket.get("windowSeconds")
    return (
        isinstance(win_secs, (int, float))
        and not isinstance(win_secs, bool)
        and math.isfinite(win_secs)
        and win_secs >= 172_800
    )


def _is_long_bucket(name: str, bucket: dict[str, Any]) -> bool:
    for low in _bucket_text_fields(name, bucket):
        if any(tok in low for tok in ("weekly", "week", "7d", "monthly", "30d", "long")):
            return True
    win_mins = bucket.get("windowMinutes")
    if (
        isinstance(win_mins, (int, float))
        and not isinstance(win_mins, bool)
        and math.isfinite(win_mins)
        and win_mins >= 2880
    ):
        return True
    win_secs = bucket.get("windowSeconds")
    return (
        isinstance(win_secs, (int, float))
        and not isinstance(win_secs, bool)
        and math.isfinite(win_secs)
        and win_secs >= 172_800
    )


def _parse_epoch_ms(raw: Any) -> int | None:
    if (
        isinstance(raw, (int, float))
        and not isinstance(raw, bool)
        and math.isfinite(raw)
        and raw > 0
    ):
        return int(raw)
    return None


@dataclass
class _QuotaMetrics:
    status: str
    plan_type: str | None
    has_invalid_explicit_plan: bool
    extra_usage_enabled: bool
    max_used_pct: float | None
    verified_max_used_pct: float | None
    has_valid_quota: bool
    antigravity_paid_shape: bool
    earliest_resets_at_ms: int | None
    updated_at_ms: int | None
    bucket_summary: dict[str, float]
    is_stale: bool
    stale_reasons: tuple[str, ...]
    stale_unverified: bool
    stale_unverified_reasons: tuple[str, ...]
    gemini_max_used_pct: float | None
    third_party_max_used_pct: float | None
    dual_bucket_live: bool | None
    dual_weekly_live: bool | None


def _extract_quota_metrics(
    rate_limits: dict[str, Any] | None,
    now_ms: int,
    *,
    provider: str = "",
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
) -> _QuotaMetrics:
    if not isinstance(rate_limits, dict):
        return _QuotaMetrics(
            status="unknown",
            plan_type=None,
            has_invalid_explicit_plan=False,
            extra_usage_enabled=False,
            max_used_pct=None,
            verified_max_used_pct=None,
            has_valid_quota=False,
            antigravity_paid_shape=False,
            earliest_resets_at_ms=None,
            updated_at_ms=None,
            bucket_summary={},
            is_stale=True,
            stale_reasons=("missing_rate_limits",),
            stale_unverified=False,
            stale_unverified_reasons=(),
            gemini_max_used_pct=None,
            third_party_max_used_pct=None,
            dual_bucket_live=False if provider == "antigravity" else None,
            dual_weekly_live=False if provider == "antigravity" else None,
        )

    status = str(rate_limits.get("status") or "unknown").strip().lower()
    rl_plans, has_invalid_explicit_plan = _extract_plan_evidence(rate_limits)
    plan_type = rl_plans[0] if rl_plans else None

    extra_usage_enabled = _has_extra_usage_enabled(rate_limits)

    # Note (NB-1): updatedAt reflects quota observation age only, not identity capture time.
    updated_at_ms = _parse_epoch_ms(rate_limits.get("updatedAt"))
    max_stale_ms = int(round(max_stale_hours * HOUR_MS))

    stale_reasons: list[str] = []
    stale_unverified_reasons: list[str] = []
    if updated_at_ms is None:
        stale_reasons.append("missing_updated_at")
    elif (now_ms - updated_at_ms) > max_stale_ms:
        stale_reasons.append("snapshot_stale")

    bucket_summary: dict[str, float] = {}
    verified_bucket_values: list[float] = []
    future_resets: list[int] = []
    gemini_used: list[float] = []
    third_party_used: list[float] = []
    has_invalid_bucket = False
    gemini_has_weekly = False
    third_party_has_weekly = False
    gemini_live_bucket = False
    third_party_live_bucket = False
    gemini_live_weekly = False
    third_party_live_weekly = False

    def _record_bucket(name: str, bucket: Any) -> None:
        nonlocal has_invalid_bucket
        nonlocal gemini_has_weekly, third_party_has_weekly
        nonlocal gemini_live_bucket, third_party_live_bucket
        nonlocal gemini_live_weekly, third_party_live_weekly
        if not isinstance(bucket, dict):
            return
        used = bucket.get("usedPercent")
        if (
            not isinstance(used, (int, float))
            or isinstance(used, bool)
            or not math.isfinite(used)
            or used < 0
        ):
            has_invalid_bucket = True
            stale_reasons.append(f"invalid_bucket_reading:{name}")
            return
        resets_ms = _parse_epoch_ms(bucket.get("resetsAt"))
        bucket_updated_raw = bucket.get("updatedAt")
        bucket_updated_ms = (
            _parse_epoch_ms(bucket_updated_raw) if bucket_updated_raw is not None else updated_at_ms
        )
        bucket_fresh = (
            bucket_updated_ms is not None and (now_ms - bucket_updated_ms) <= max_stale_ms
        )
        if bucket_updated_raw is not None:
            if bucket_updated_ms is None:
                stale_reasons.append(f"bucket_missing_updated_at:{name}")
            elif (now_ms - bucket_updated_ms) > max_stale_ms:
                stale_reasons.append(f"bucket_stale:{name}")

        raw_rounded = round(float(used), 2)
        unverified_age_limit_ms = (
            max_stale_ms if _is_long_bucket(name, bucket) else SHORT_STALE_UNVERIFIED_MS
        )

        # Classify stale_unverified BEFORE any reset-based inference:
        # past reset with no newer post-reset sample, raw usedPercent >= threshold, and known age
        # strictly > 24h (short bucket) or > max_stale_hours (long/weekly bucket).
        bucket_stale_unverified = (
            resets_ms is not None
            and resets_ms <= now_ms
            and bucket_updated_ms is not None
            and bucket_updated_ms <= resets_ms
            and raw_rounded >= threshold_pct
            and (now_ms - bucket_updated_ms) > unverified_age_limit_ms
        )

        if bucket_stale_unverified:
            stale_unverified_reasons.append(f"bucket_stale_unverified:{name}")
            # Preserve raw measured evidence; never rewrite expired stale-unverified samples to 0.0.
            effective_used = float(used)
        elif (
            resets_ms is not None
            and resets_ms <= now_ms
            and bucket_updated_ms is not None
            and bucket_updated_ms <= resets_ms
        ):
            # Non-stale-unverified cached bucket whose reset window already passed.
            effective_used = 0.0
        else:
            effective_used = float(used)
            if resets_ms is not None and resets_ms > now_ms:
                future_resets.append(resets_ms)

        rounded = round(effective_used, 2)
        bucket_summary[name] = rounded
        undated_past_reset = (
            bucket_updated_ms is None and resets_ms is not None and resets_ms <= now_ms
        )
        if not bucket_stale_unverified and not undated_past_reset:
            verified_bucket_values.append(rounded)

        is_live = (
            status == "ok" and bucket_fresh and not bucket_stale_unverified and rounded < 100.0
        )
        is_weekly = _is_weekly_bucket(name, bucket)
        family = _classify_antigravity_bucket_family(name, bucket)
        if family == "3p":
            third_party_used.append(rounded)
            if is_weekly:
                third_party_has_weekly = True
            if is_live:
                third_party_live_bucket = True
                if is_weekly:
                    third_party_live_weekly = True
        elif family == "gemini":
            gemini_used.append(rounded)
            if is_weekly:
                gemini_has_weekly = True
            if is_live:
                gemini_live_bucket = True
                if is_weekly:
                    gemini_live_weekly = True

    # Record standard and provider-specific top-level quota bucket dicts.
    for key, val in rate_limits.items():
        if key in ("extraUsage", "buckets"):
            continue
        if isinstance(val, dict) and "usedPercent" in val:
            label = str(key).strip()
            if "@" not in label:
                _record_bucket(label, val)

    buckets_list = rate_limits.get("buckets")
    if isinstance(buckets_list, list):
        for idx, item in enumerate(buckets_list):
            if not isinstance(item, dict):
                continue
            b_id = item.get("id") or item.get("name") or item.get("group") or f"bucket_{idx}"
            label = str(b_id).strip().lower().replace(" ", "_")
            # Strip any accidental email-like text from bucket labels just in case.
            if "@" in label:
                label = f"bucket_{idx}"
            _record_bucket(label, item)

    if provider == "antigravity":
        if not gemini_used:
            stale_reasons.append("antigravity_missing_gemini_bucket")
        if not third_party_used:
            stale_reasons.append("antigravity_missing_3p_bucket")

    if not bucket_summary:
        stale_reasons.append("missing_quota_buckets")

    # Never fabricate 0.0 for absent, null, or empty quota readings.
    max_used: float | None = max(bucket_summary.values()) if bucket_summary else None
    verified_max_used: float | None = (
        max(verified_bucket_values) if verified_bucket_values else None
    )
    has_valid_quota = (not has_invalid_bucket) and (
        (bool(gemini_used) and bool(third_party_used))
        if provider == "antigravity"
        else bool(bucket_summary)
    )
    antigravity_paid_shape = (
        provider == "antigravity"
        and has_valid_quota
        and gemini_has_weekly
        and third_party_has_weekly
    )

    earliest_reset = min(future_resets) if future_resets else None
    dedup_stale = tuple(dict.fromkeys(stale_reasons))
    dedup_stale_unverified = tuple(dict.fromkeys(stale_unverified_reasons))
    return _QuotaMetrics(
        status=status,
        plan_type=plan_type,
        has_invalid_explicit_plan=has_invalid_explicit_plan,
        extra_usage_enabled=extra_usage_enabled,
        max_used_pct=max_used,
        verified_max_used_pct=verified_max_used,
        has_valid_quota=has_valid_quota,
        antigravity_paid_shape=antigravity_paid_shape,
        earliest_resets_at_ms=earliest_reset,
        updated_at_ms=updated_at_ms,
        bucket_summary=bucket_summary,
        is_stale=bool(dedup_stale),
        stale_reasons=dedup_stale,
        stale_unverified=bool(dedup_stale_unverified),
        stale_unverified_reasons=dedup_stale_unverified,
        gemini_max_used_pct=max(gemini_used) if gemini_used else None,
        third_party_max_used_pct=max(third_party_used) if third_party_used else None,
        dual_bucket_live=(
            (gemini_live_bucket and third_party_live_bucket) if provider == "antigravity" else None
        ),
        dual_weekly_live=(
            (gemini_live_weekly and third_party_live_weekly) if provider == "antigravity" else None
        ),
    )


def _unwrap_result(payload: dict[str, Any]) -> dict[str, Any]:
    res = payload.get("result")
    return res if isinstance(res, dict) else payload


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
    if local_payload.get("ok") is False:
        reason = clean_local_err or "local_payload_ok_false"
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
            if bad_prov_rl or bad_rl_list:
                provider_reasons[provider] = "local_provider_rate_limits_malformed"
            else:
                provider_reasons[provider] = None

    invalid_reasons = [r for r in provider_reasons.values() if r is not None]
    if not invalid_reasons and clean_local_err is None:
        return (True, None, provider_reasons)
    top_err = clean_local_err or invalid_reasons[0]
    return (False, top_err, provider_reasons)


def _extract_provider_accounts(
    payload: dict[str, Any],
    provider: str,
    now_ms: int,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
) -> list[AccountSnapshot]:
    if not isinstance(payload, dict) or payload.get("ok") is False:
        return []
    root = _unwrap_result(payload)
    section = root.get(provider)
    if not isinstance(section, dict):
        return []
    rate_limits_root = root.get("rateLimits")
    if not isinstance(rate_limits_root, dict):
        rate_limits_root = {}

    accounts_meta: dict[str, dict[str, Any]] = {}
    identity_by_target: dict[str, set[IdentityHash]] = {}
    plans_by_target: dict[str, list[str]] = {}
    invalid_plan_by_target: dict[str, bool] = {}
    extra_usage_by_target: dict[str, bool] = {}
    workspace_labels_by_target: dict[str, list[str]] = {}
    rl_by_target: dict[str, dict[str, Any]] = {}

    def _merge_target(target: str, obj: Any) -> None:
        accounts_meta.setdefault(target, {"id": target})
        identity_by_target.setdefault(target, set()).update(_extract_identity_hashes_from_dict(obj))
        if not isinstance(obj, dict):
            return
        if _has_extra_usage_enabled(obj):
            extra_usage_by_target[target] = True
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
            raw_id = acc.get("id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                continue
            clean_id = raw_id.strip()
            tgt = _normalize_target(clean_id) if provider in ("claude", "codex") else clean_id
            _merge_target(tgt, acc)

    active_target: str | None = None

    if provider == "claude":
        active_id = section.get("activeAccountId")
        clean_active_id = (
            active_id.strip() if isinstance(active_id, str) and active_id.strip() else None
        )
        active_target = _normalize_target(clean_active_id)

        sys_def = (
            section.get("systemDefault") if isinstance(section.get("systemDefault"), dict) else None
        )
        has_system = bool(
            section.get("systemDefaultEmail")
            or section.get("systemDefaultOrganizationUuid")
            or (sys_def and sys_def.get("hasAuth") is not False)
            or active_target == SYSTEM_ALIAS
            or SYSTEM_ALIAS in accounts_meta
        )
        raw_inactive_claude = rate_limits_root.get("inactiveClaudeAccounts")
        if isinstance(raw_inactive_claude, list):
            for item in raw_inactive_claude:
                if not isinstance(item, dict):
                    continue
                raw_item_id = (
                    item.get("accountId")
                    if isinstance(item.get("accountId"), str)
                    else (item.get("id") if isinstance(item.get("id"), str) else None)
                )
                tgt = _normalize_target(raw_item_id.strip() if raw_item_id else None)
                if tgt == SYSTEM_ALIAS:
                    has_system = True
                _merge_target(tgt, item)
                if isinstance(item.get("rateLimits"), dict):
                    rl_by_target[tgt] = item["rateLimits"]
                    _merge_target(tgt, item["rateLimits"])

        if has_system:
            _merge_target(
                SYSTEM_ALIAS,
                {
                    "email": section.get("systemDefaultEmail"),
                    "organizationUuid": section.get("systemDefaultOrganizationUuid"),
                },
            )
            if sys_def is not None:
                _merge_target(SYSTEM_ALIAS, sys_def)

        active_rl = rate_limits_root.get("claude")
        if clean_active_id is not None and active_target not in accounts_meta:
            _merge_target(active_target, active_rl if isinstance(active_rl, dict) else {})
        if isinstance(active_rl, dict):
            rl_by_target[active_target] = active_rl
            if active_target in accounts_meta:
                _merge_target(active_target, active_rl)

    elif provider == "codex":
        active_id = section.get("activeAccountId")
        clean_active_id = (
            active_id.strip() if isinstance(active_id, str) and active_id.strip() else None
        )
        active_target = _normalize_target(clean_active_id)

        sys_def = (
            section.get("systemDefault") if isinstance(section.get("systemDefault"), dict) else None
        )
        has_system = (
            bool(sys_def and sys_def.get("hasAuth"))
            or active_target == SYSTEM_ALIAS
            or SYSTEM_ALIAS in accounts_meta
        )

        raw_inactive_codex = rate_limits_root.get("inactiveCodexAccounts")
        if isinstance(raw_inactive_codex, list):
            for item in raw_inactive_codex:
                if not isinstance(item, dict):
                    continue
                raw_item_id = (
                    item.get("accountId")
                    if isinstance(item.get("accountId"), str)
                    else (item.get("id") if isinstance(item.get("id"), str) else None)
                )
                tgt = _normalize_target(raw_item_id.strip() if raw_item_id else None)
                if tgt == SYSTEM_ALIAS:
                    has_system = True
                _merge_target(tgt, item)
                if isinstance(item.get("rateLimits"), dict):
                    rl_by_target[tgt] = item["rateLimits"]
                    _merge_target(tgt, item["rateLimits"])

        if has_system:
            _merge_target(
                SYSTEM_ALIAS,
                {"email": section.get("systemDefaultEmail")},
            )
            _merge_target(SYSTEM_ALIAS, sys_def or {})

        active_rl = rate_limits_root.get("codex")
        if clean_active_id is not None and active_target not in accounts_meta:
            _merge_target(active_target, active_rl if isinstance(active_rl, dict) else {})
        if isinstance(active_rl, dict):
            rl_by_target[active_target] = active_rl
            if active_target in accounts_meta:
                _merge_target(active_target, active_rl)

    elif provider == "antigravity":
        sel_id = section.get("selectedAccountId")
        act_id = section.get("activeAccountId")
        chosen = (
            sel_id.strip()
            if isinstance(sel_id, str) and sel_id.strip()
            else (act_id.strip() if isinstance(act_id, str) and act_id.strip() else None)
        )
        active_target = chosen

        raw_agy_accounts = rate_limits_root.get("antigravityAccounts")
        if isinstance(raw_agy_accounts, list):
            for item in raw_agy_accounts:
                if not isinstance(item, dict):
                    continue
                raw_acc_id = item.get("accountId")
                if not isinstance(raw_acc_id, str) or not raw_acc_id.strip():
                    raw_acc_id = item.get("id")
                if isinstance(raw_acc_id, str) and raw_acc_id.strip():
                    clean_acc_id = raw_acc_id.strip()
                    _merge_target(clean_acc_id, item)
                    if isinstance(item.get("rateLimits"), dict):
                        rl_by_target[clean_acc_id] = item["rateLimits"]
                        _merge_target(clean_acc_id, item["rateLimits"])

        top_rl = rate_limits_root.get("antigravity")
        if active_target is not None:
            _merge_target(active_target, top_rl if isinstance(top_rl, dict) else {})
        if active_target and isinstance(top_rl, dict):
            existing = rl_by_target.get(active_target)
            raw_top_upd = top_rl.get("updatedAt")
            top_upd = (
                float(raw_top_upd)
                if isinstance(raw_top_upd, (int, float)) and not isinstance(raw_top_upd, bool)
                else 0.0
            )
            raw_ex_upd = existing.get("updatedAt") if isinstance(existing, dict) else None
            ex_upd = (
                float(raw_ex_upd)
                if isinstance(raw_ex_upd, (int, float)) and not isinstance(raw_ex_upd, bool)
                else -1.0
            )
            if existing is None or (top_rl.get("status") == "ok" and top_upd >= ex_upd):
                rl_by_target[active_target] = top_rl

    # Merge fallback currentAccount row identity evidence into matching or active target.
    cur_acc = section.get("currentAccount")
    if isinstance(cur_acc, dict):
        raw_cur_id = cur_acc.get("id") or cur_acc.get("accountId")
        if isinstance(raw_cur_id, str) and raw_cur_id.strip():
            clean_cur = raw_cur_id.strip()
            cur_tgt = _normalize_target(clean_cur) if provider in ("claude", "codex") else clean_cur
            if cur_tgt in accounts_meta or cur_tgt == active_target:
                _merge_target(cur_tgt, cur_acc)
            elif active_target is not None and active_target in accounts_meta:
                _merge_target(active_target, cur_acc)
        elif active_target is not None and active_target in accounts_meta:
            _merge_target(active_target, cur_acc)

    snapshots: list[AccountSnapshot] = []
    for target in accounts_meta:
        rl = rl_by_target.get(target)
        metrics = _extract_quota_metrics(
            rl,
            now_ms,
            provider=provider,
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
        snapshots.append(
            AccountSnapshot(
                provider=provider,
                target=target,
                short_id=_short_id(target),
                is_active=(target == active_target),
                status=metrics.status,
                plan_type=effective_plan,
                is_paid=is_paid,
                extra_usage_enabled=extra_usage_enabled,
                max_used_pct=metrics.max_used_pct,
                verified_max_used_pct=metrics.verified_max_used_pct,
                has_valid_quota=metrics.has_valid_quota,
                earliest_resets_at_ms=metrics.earliest_resets_at_ms,
                identity_hashes=id_hashes,
                updated_at_ms=metrics.updated_at_ms,
                bucket_summary=metrics.bucket_summary,
                is_stale=metrics.is_stale,
                stale_reasons=metrics.stale_reasons,
                stale_unverified=metrics.stale_unverified,
                stale_unverified_reasons=metrics.stale_unverified_reasons,
                gemini_max_used_pct=metrics.gemini_max_used_pct,
                third_party_max_used_pct=metrics.third_party_max_used_pct,
                dual_bucket_live=metrics.dual_bucket_live,
                dual_weekly_live=metrics.dual_weekly_live,
                antigravity_paid_shape=metrics.antigravity_paid_shape,
            )
        )
    return snapshots


def extract_wsl_active_hashes(
    wsl_payload: dict[str, Any] | None, now_ms: int
) -> dict[str, frozenset[IdentityHash]]:
    if not isinstance(wsl_payload, dict) or wsl_payload.get("ok") is False:
        return {p: frozenset() for p in PROVIDERS}
    root = _unwrap_result(wsl_payload)
    if not isinstance(root, dict) or not root:
        return {p: frozenset() for p in PROVIDERS}
    out: dict[str, frozenset[IdentityHash]] = {}
    rate_limits_root = root.get("rateLimits")
    for provider in PROVIDERS:
        hashes: set[IdentityHash] = set()
        snaps = _extract_provider_accounts(wsl_payload, provider, now_ms)
        for snap in snaps:
            if snap.is_active:
                hashes.update(snap.identity_hashes)
        section = root.get(provider)
        if isinstance(section, dict):
            # Include both selectedAccountId/activeAccountId for antigravity and fallback rows.
            if provider == "antigravity":
                extra_active_ids = {
                    val
                    for val in (section.get("selectedAccountId"), section.get("activeAccountId"))
                    if isinstance(val, str) and val
                }
                for snap in snaps:
                    if snap.target in extra_active_ids:
                        hashes.update(snap.identity_hashes)
            cur = section.get("currentAccount")
            if isinstance(cur, dict):
                hashes.update(_extract_identity_hashes_from_dict(cur))
        if isinstance(rate_limits_root, dict):
            hashes.update(_extract_identity_hashes_from_dict(rate_limits_root.get(provider)))
        out[provider] = frozenset(hashes)
    return out


def _inspect_remote_peer(
    wsl_payload: dict[str, Any] | None,
    *,
    now_ms: int,
    wsl_reachable: bool | None,
) -> tuple[bool, dict[str, frozenset[IdentityHash]], dict[str, str | None]]:
    """Inspect remote peer reachability & per-provider identity verification (fail-closed)."""
    payload_is_dict = isinstance(wsl_payload, dict)
    effective_reachable = (
        payload_is_dict if wsl_reachable is None else (bool(wsl_reachable) and payload_is_dict)
    )
    if not effective_reachable or not isinstance(wsl_payload, dict):
        return (
            False,
            {p: frozenset() for p in PROVIDERS},
            {p: "remote_peer_unreachable" for p in PROVIDERS},
        )

    if wsl_payload.get("ok") is False:
        return (
            True,
            {p: frozenset() for p in PROVIDERS},
            {p: "remote_peer_payload_empty" for p in PROVIDERS},
        )

    root = _unwrap_result(wsl_payload)
    if not isinstance(root, dict) or not root:
        return (
            True,
            {p: frozenset() for p in PROVIDERS},
            {p: "remote_peer_payload_empty" for p in PROVIDERS},
        )

    wsl_hashes = extract_wsl_active_hashes(wsl_payload, now_ms)
    reasons: dict[str, str | None] = {}
    for provider in PROVIDERS:
        section = root.get(provider)
        if not isinstance(section, dict) or not section:
            reasons[provider] = "remote_peer_payload_empty"
        elif (
            "accounts" in section
            and section["accounts"] is not None
            and not isinstance(section["accounts"], list)
        ):
            reasons[provider] = "remote_peer_payload_malformed"
        elif not wsl_hashes.get(provider):
            reasons[provider] = "remote_peer_identity_missing"
        else:
            reasons[provider] = None
    return (True, wsl_hashes, reasons)


def evaluate_rotation(
    local_payload: dict[str, Any] | None,
    wsl_payload: dict[str, Any] | None,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
    now_ms: int | None = None,
    wsl_reachable: bool | None = None,
    wsl_error: str | None = None,
    local_error: str | None = None,
) -> dict[str, Any]:
    if not math.isfinite(threshold_pct) or not (0.0 < threshold_pct <= 100.0):
        raise ValueError(f"threshold_pct must be in (0, 100], got {threshold_pct!r}")
    if not math.isfinite(max_stale_hours) or max_stale_hours <= 0.0:
        raise ValueError(f"max_stale_hours must be > 0, got {max_stale_hours!r}")

    ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    clean_error = _sanitize_error_token(wsl_error)
    local_ok, top_local_error, local_provider_reasons = _inspect_local_payload(
        local_payload, local_error=local_error
    )
    wsl_ok, wsl_hashes, peer_reasons = _inspect_remote_peer(
        wsl_payload, now_ms=ts_ms, wsl_reachable=wsl_reachable
    )

    providers_report: dict[str, Any] = {}
    any_rotate = False

    for provider in PROVIDERS:
        local_invalid_reason = local_provider_reasons[provider]
        peer_unverified_reason = peer_reasons[provider]
        peer_verified = peer_unverified_reason is None
        wsl_active_set = wsl_hashes.get(provider, frozenset())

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
                "active_buckets_fresh": False,
                "active_extra_usage_enabled": False,
                "active_wsl_collision": False,
                "active_remote_collision": False,
                "eligible_alternates_count": 0,
                "stale_alternates_count": 0,
                "stale_unverified_count": 0,
                "error_accounts_count": 0,
                "unverified_candidates_count": 0,
                "tier1_eligible_count": 0,
                "tier2_escape_count": 0,
                "selection_tier": None,
                "target_account": None,
                "target_short_id": None,
                "target_max_used_pct": None,
                "target_earliest_resets_at_ms": None,
                "target_is_stale": None,
                "total_accounts": 0,
            }
            continue

        snaps = _extract_provider_accounts(
            local_payload,
            provider,
            ts_ms,
            threshold_pct=threshold_pct,
            max_stale_hours=max_stale_hours,
        )
        # Deployed v2 parity: sum 1 per snapshot flagged stale_unverified, including active,
        # BEFORE any candidate exclusions. Non-ok/error snapshots counted separately (may overlap).
        stale_unverified_count = sum(1 for snap in snaps if snap.stale_unverified)
        error_accounts_count = sum(1 for snap in snaps if snap.status != "ok")

        active = next((s for s in snaps if s.is_active), None)

        # P1-1: Validate active account identity reliability BEFORE entering Tier 1 or Tier 2.
        # Retains distinct no-active (active is None) semantics.
        active_identity_reason: str | None = None
        active_collides = False
        if active is not None:
            if not active.identity_hashes:
                active_identity_reason = "active_identity_missing"
            elif peer_verified:
                active_peer_cmp = _compare_identities(active.identity_hashes, wsl_active_set)
                if active_peer_cmp == "collision":
                    active_collides = True
                elif active_peer_cmp in ("missing", "incomparable"):
                    active_identity_reason = "active_identity_incomparable"

        triggers: list[str] = []
        if active is None:
            triggers.append("no_active_account")
        else:
            # Explicit error statuses trigger failover; "unknown" (absent quota) holds degraded.
            if active.status not in ("ok", "unknown"):
                triggers.append(f"active_status_{active.status}")
            if active.extra_usage_enabled:
                triggers.append("active_extra_usage_enabled")
            # Only non-stale-unverified live readings trigger quota rotation (P1-4).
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
            active is None
            or active.status not in ("ok", "unknown")
            or active.extra_usage_enabled
            or active_collides
            or (active.verified_max_used_pct is not None and active.verified_max_used_pct >= 100.0)
        )

        tier1: list[AccountSnapshot] = []
        tier2: list[AccountSnapshot] = []
        stale_alternates_count = 0
        unverified_candidates_count = 0
        missing_id_candidates_count = 0
        incomparable_id_candidates_count = 0

        if peer_verified and active_identity_reason is None:
            for cand in snaps:
                if active is not None and cand.target == active.target:
                    continue
                if cand.status != "ok":
                    continue
                if not cand.is_paid:
                    continue
                if cand.extra_usage_enabled:
                    continue

                remote_cmp = _compare_identities(cand.identity_hashes, wsl_active_set)
                if remote_cmp == "collision":
                    continue
                active_cmp = (
                    _compare_identities(cand.identity_hashes, active.identity_hashes)
                    if active is not None
                    else "disjoint"
                )
                if active_cmp == "collision":
                    continue

                cand_paid_shape_ok = (
                    provider != "antigravity"
                    or cand.plan_type is not None
                    or cand.antigravity_paid_shape
                )

                # Fail closed on candidates lacking comparable typed identity hashes (P1-3).
                if remote_cmp != "disjoint" or active_cmp != "disjoint":
                    would_be_tier1 = (
                        cand.has_valid_quota
                        and cand_paid_shape_ok
                        and not cand.stale_unverified
                        and not cand.is_stale
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < threshold_pct
                    )
                    would_be_tier2 = (
                        is_hard_trigger
                        and cand.has_valid_quota
                        and cand_paid_shape_ok
                        and not cand.stale_unverified
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < 100.0
                    )
                    if would_be_tier1 or would_be_tier2:
                        unverified_candidates_count += 1
                        if not cand.identity_hashes:
                            missing_id_candidates_count += 1
                        else:
                            incomparable_id_candidates_count += 1
                    continue

                # Exclude stale_unverified spares from BOTH Tier 1 and Tier 2 (P1-4).
                if cand.stale_unverified:
                    continue

                if cand.is_stale:
                    stale_alternates_count += 1

                # Require valid applicable measured quota (and paid dual-family weekly shape when
                # planType is omitted on Antigravity) for BOTH Tier 1 and Tier 2 (P1-2, P2-3).
                if not cand.has_valid_quota or not cand_paid_shape_ok or cand.max_used_pct is None:
                    continue

                if not cand.is_stale and cand.max_used_pct < threshold_pct:
                    tier1.append(cand)
                elif cand.max_used_pct < 100.0:
                    tier2.append(cand)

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

        reasons = list(triggers)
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
            or not active.has_valid_quota
            or active.max_used_pct is None
            or (provider == "antigravity" and active.dual_bucket_live is not True)
        )

        if not peer_verified:
            decision = "PEER_UNVERIFIED_HOLD"
            if peer_unverified_reason is not None:
                reasons.append(peer_unverified_reason)
            if active_identity_reason is not None:
                reasons.append(active_identity_reason)
            if not wsl_ok and clean_error:
                reasons.append(f"remote_error:{clean_error}")
            eligible_count = 0
        elif active_identity_reason is not None:
            decision = "PEER_UNVERIFIED_HOLD"
            reasons.append(active_identity_reason)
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
            if not active.has_valid_quota or active.max_used_pct is None:
                reasons.append("active_quota_missing")
            reasons.extend(active.stale_reasons)
            eligible_count = len(tier1)
        else:
            decision = "HEALTHY_HOLD"
            eligible_count = len(tier1)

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
            "active_buckets_fresh": (
                (not active.is_stale and not active.stale_unverified) if active else False
            ),
            "active_extra_usage_enabled": active.extra_usage_enabled if active else False,
            "active_wsl_collision": active_collides,
            "active_remote_collision": active_collides,
            "eligible_alternates_count": eligible_count,
            "stale_alternates_count": stale_alternates_count,
            "stale_unverified_count": stale_unverified_count,
            "error_accounts_count": error_accounts_count,
            "unverified_candidates_count": unverified_candidates_count,
            "tier1_eligible_count": len(tier1),
            "tier2_escape_count": len(tier2),
            "selection_tier": selection_tier,
            "target_account": target_account,
            "target_short_id": target_short_id,
            "target_max_used_pct": target_max_used,
            "target_earliest_resets_at_ms": target_resets_at_ms,
            "target_is_stale": target_is_stale,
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

    return {
        "schema_version": SCHEMA_VERSION,
        "evaluated_at_ms": ts_ms,
        "threshold_pct": threshold_pct,
        "max_stale_hours": max_stale_hours,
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
    except json.JSONDecodeError:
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
    port: int,
    connect_timeout: int,
    cmd_timeout: int,
) -> tuple[dict[str, Any] | None, str | None]:
    if not target.strip():
        return (None, "remote_ssh_target_unconfigured")
    if not _ssh_target_ok(target.strip(), port):
        return (None, "remote_ssh_target_invalid")
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={connect_timeout}",
        "-o",
        "ControlMaster=no",
        "-p",
        str(port),
        "--",
        target.strip(),
        "orca account list --json",
    ]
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
    if proc.returncode != 0:
        return (None, f"remote_ssh_rc_{proc.returncode}")
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError:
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
        help="SSH user@host for remote active-pool collision check (env: ORCA_REMOTE_SSH_TARGET).",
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
    except json.JSONDecodeError:
        return (None, "local_json_decode_error")
    if not isinstance(loaded, dict):
        return (None, "local_json_not_object")
    return (loaded, None)


def _load_remote_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return (None, f"remote_json_os_error:{type(exc).__name__}")
    except json.JSONDecodeError:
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

    if args.local_json is not None:
        local_payload, local_error = _load_local_json(args.local_json)
        if args.skip_remote:
            remote_error = "skipped"
        elif args.remote_json is not None:
            remote_payload, remote_error = _load_remote_json(args.remote_json)
        else:
            remote_error = "remote_json_missing"
    elif args.skip_remote:
        local_payload, local_error = _acquire_local_orca(args.local_timeout)
        remote_error = "skipped"
    elif args.remote_json is not None:
        local_payload, local_error = _acquire_local_orca(args.local_timeout)
        remote_payload, remote_error = _load_remote_json(args.remote_json)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_local = pool.submit(_acquire_local_orca, args.local_timeout)
            fut_remote = pool.submit(
                _fetch_wsl_orca,
                args.remote_target,
                args.remote_port,
                args.remote_connect_timeout,
                args.remote_timeout,
            )
            local_payload, local_error = fut_local.result()
            remote_payload, remote_error = fut_remote.result()

    report = evaluate_rotation(
        local_payload,
        remote_payload,
        threshold_pct=args.threshold,
        max_stale_hours=args.max_stale_hours,
        now_ms=args.now_ms,
        wsl_reachable=(remote_payload is not None),
        wsl_error=remote_error,
        local_error=local_error,
    )
    rendered = json.dumps(report, indent=2 if args.pretty else None, sort_keys=True)
    if "@" in rendered:
        raise RuntimeError("Refusing to emit output containing '@' (privacy fail-closed guard)")
    print(rendered)
    return 0 if report["rotate_needed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
