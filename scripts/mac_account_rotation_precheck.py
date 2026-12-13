#!/usr/bin/env python3
"""Zero-token-idle Mac multi-account pre-reset & cross-host collision precheck.

Pure stdlib Python 3.13+, offline-resilient, fail-closed on peer/identity uncertainty,
zero raw emails/tokens/secrets ever emitted.

Reads local Mac ``orca account list --json`` (and read-only SSH
``orca account list --json`` from an explicitly configured remote peer via
``ORCA_REMOTE_SSH_TARGET`` or ``--remote-target``/``--wsl-target`` with a 5s connect
timeout, or offline JSON via ``--remote-json``/``--wsl-json``) to evaluate rotation
eligibility across ``antigravity``, ``claude``, and ``codex``:

- Refuses ``ROTATE`` (fails closed with ``PEER_UNVERIFIED_HOLD``, ``rotate_needed=False``,
  ``target_account=None``) whenever cross-host non-collision cannot be verified for a
  provider (peer unreachable/timed-out/unconfigured/skipped, empty or incomplete peer
  payload, missing remote active identity hashes, or candidate accounts lacking
  verifiable identity hashes).
- Triggers rotation for a provider ONLY when:
  (A) Cross-host peer isolation is verified for that provider; AND
  (B) The active account has:
      * any quota bucket >= threshold (default 82% used / < 18% remaining), OR
      * status != "ok", OR
      * extraUsage.enabled == True ($0 card guard), OR
      * cross-host pool collision with the remote peer's active account for the
        same provider (matched via one-way SHA-256 identity hashes — never
        emitting raw emails or org names);
  AND
  (C) At least one paid, ``$0``-card (``extraUsage != true``), identity-verified,
      remote-disjoint alternate exists:
      * Tier 1 (``tier1``): fresh (within ``max_stale_hours``, including dual Gemini
        and ``3p-*`` bucket freshness for Antigravity) with max used% < threshold
        (earliest positive future reset tie-breaker, then lowest max used%); OR
      * Tier 2 escape (``tier2_escape``): only when the active account is hard-blocked
        (exhausted >= 100%, status != "ok", extraUsage enabled, colliding, or missing)
        and no Tier 1 alternate exists, choosing a non-exhausted (< 100%) paid
        ``$0``-card verified-disjoint fallback (preferring fresh over stale).

Exit codes (Orca ``--precheck`` / ``precheck_guard.py`` contract):
  - ``0``: Actionable verified safe rotation needed for >= 1 provider
           (wakes automation to run ``orca account select``).
  - ``1``: Quiet / no rotation executed (``ALL_HEALTHY_IDLE``, ``NO_VIABLE_BACKUP``,
           ``PEER_UNVERIFIED_HOLD``, or ``DEGRADED_HOLD`` — clearly distinguished in
           structured JSON without causing alert storms).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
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
DEFAULT_WSL_PORT = 2222
DEFAULT_WSL_CONNECT_TIMEOUT = 5
DEFAULT_WSL_CMD_TIMEOUT = 15
DEFAULT_LOCAL_TIMEOUT = 35
HOUR_MS = 3_600_000
SYSTEM_ALIAS = "system"
SYSTEM_ACCOUNT_IDS = frozenset({"claude-system-default", "codex-system-default", "system"})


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
    identity_hashes: frozenset[str] = field(default_factory=frozenset)
    updated_at_ms: int | None = None
    bucket_summary: dict[str, float] = field(default_factory=dict)
    is_stale: bool = False
    stale_reasons: tuple[str, ...] = ()
    gemini_max_used_pct: float | None = None
    third_party_max_used_pct: float | None = None
    dual_bucket_live: bool | None = None
    dual_weekly_live: bool | None = None


def _hash_identity(prefix: str, raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    if not norm:
        return None
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{digest}"


def _build_identity_hashes(
    *,
    email: Any = None,
    org_uuid: Any = None,
    subject: Any = None,
    provider_account_id: Any = None,
    workspace_account_id: Any = None,
) -> frozenset[str]:
    hashes: set[str] = set()
    for prefix, val in (
        ("e", email),
        ("o", org_uuid),
        ("s", subject),
        ("p", provider_account_id),
        ("w", workspace_account_id),
    ):
        h = _hash_identity(prefix, val)
        if h is not None:
            hashes.add(h)
    return frozenset(hashes)


def _short_id(target: str) -> str:
    if target in SYSTEM_ACCOUNT_IDS:
        return SYSTEM_ALIAS
    return target[:8]


def _normalize_target(account_id: str | None) -> str:
    if not account_id or account_id in SYSTEM_ACCOUNT_IDS:
        return SYSTEM_ALIAS
    return account_id


def _is_paid_account(
    provider: str, plan_type: str | None, workspace_label: str | None = None
) -> bool:
    if provider == "antigravity":
        return True
    pt = (plan_type or "").strip().lower()
    if not pt or pt == "free":
        return False
    return not (provider == "codex" and workspace_label and "(free)" in workspace_label.lower())


def _is_3p_bucket(label: str) -> bool:
    low = label.strip().lower()
    return low.startswith(("3p-", "3p_", "3p")) or "third-party" in low or "third_party" in low


def _is_gemini_bucket(label: str) -> bool:
    low = label.strip().lower()
    return not _is_3p_bucket(low) and "gemini" in low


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
    extra_usage_enabled: bool
    max_used_pct: float | None
    earliest_resets_at_ms: int | None
    updated_at_ms: int | None
    bucket_summary: dict[str, float]
    is_stale: bool
    stale_reasons: tuple[str, ...]
    gemini_max_used_pct: float | None
    third_party_max_used_pct: float | None
    dual_bucket_live: bool | None
    dual_weekly_live: bool | None


def _extract_quota_metrics(
    rate_limits: dict[str, Any] | None,
    now_ms: int,
    *,
    provider: str = "",
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
) -> _QuotaMetrics:
    if not isinstance(rate_limits, dict):
        return _QuotaMetrics(
            status="unknown",
            plan_type=None,
            extra_usage_enabled=False,
            max_used_pct=None,
            earliest_resets_at_ms=None,
            updated_at_ms=None,
            bucket_summary={},
            is_stale=True,
            stale_reasons=("missing_rate_limits",),
            gemini_max_used_pct=None,
            third_party_max_used_pct=None,
            dual_bucket_live=False if provider == "antigravity" else None,
            dual_weekly_live=False if provider == "antigravity" else None,
        )

    status = str(rate_limits.get("status") or "unknown").strip().lower()
    plan_raw = rate_limits.get("planType")
    plan_type = (
        str(plan_raw).strip().lower() if isinstance(plan_raw, str) and plan_raw.strip() else None
    )

    extra_raw = rate_limits.get("extraUsage")
    extra_usage_enabled = isinstance(extra_raw, dict) and extra_raw.get("enabled") is True

    updated_at_ms = _parse_epoch_ms(rate_limits.get("updatedAt"))
    max_stale_ms = int(round(max_stale_hours * HOUR_MS))

    stale_reasons: list[str] = []
    if updated_at_ms is None:
        stale_reasons.append("missing_updated_at")
    elif (now_ms - updated_at_ms) > max_stale_ms:
        stale_reasons.append("snapshot_stale")

    bucket_summary: dict[str, float] = {}
    future_resets: list[int] = []
    gemini_used: list[float] = []
    third_party_used: list[float] = []
    gemini_live_bucket = False
    third_party_live_bucket = False
    gemini_live_weekly = False
    third_party_live_weekly = False

    def _record_bucket(name: str, bucket: Any) -> None:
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

        # If a cached bucket's reset window already passed after it was recorded, it reset to 0%.
        if (
            resets_ms is not None
            and resets_ms <= now_ms
            and (bucket_updated_ms is None or bucket_updated_ms <= resets_ms)
        ):
            effective_used = 0.0
        else:
            effective_used = float(used)
            if resets_ms is not None and resets_ms > now_ms:
                future_resets.append(resets_ms)
        rounded = round(effective_used, 2)
        bucket_summary[name] = rounded
        is_live = status == "ok" and bucket_fresh and rounded < 100.0
        is_weekly = "weekly" in name.lower()
        if _is_3p_bucket(name):
            third_party_used.append(rounded)
            if is_live:
                third_party_live_bucket = True
                if is_weekly:
                    third_party_live_weekly = True
        elif _is_gemini_bucket(name):
            gemini_used.append(rounded)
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
            b_id = item.get("id") or item.get("name") or f"bucket_{idx}"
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

    if bucket_summary:
        max_used: float | None = max(bucket_summary.values())
    elif status == "ok":
        max_used = 0.0
    else:
        max_used = None

    earliest_reset = min(future_resets) if future_resets else None
    dedup_stale = tuple(dict.fromkeys(stale_reasons))
    return _QuotaMetrics(
        status=status,
        plan_type=plan_type,
        extra_usage_enabled=extra_usage_enabled,
        max_used_pct=max_used,
        earliest_resets_at_ms=earliest_reset,
        updated_at_ms=updated_at_ms,
        bucket_summary=bucket_summary,
        is_stale=bool(dedup_stale),
        stale_reasons=dedup_stale,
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


def _extract_provider_accounts(
    payload: dict[str, Any],
    provider: str,
    now_ms: int,
    *,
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
    for acc in section.get("accounts") or []:
        if isinstance(acc, dict) and isinstance(acc.get("id"), str):
            accounts_meta[acc["id"]] = acc

    rl_by_target: dict[str, dict[str, Any]] = {}
    active_target: str | None = None

    if provider == "claude":
        active_id = section.get("activeAccountId")
        active_target = _normalize_target(active_id if isinstance(active_id, str) else None)

        has_system = bool(
            section.get("systemDefaultEmail")
            or section.get("systemDefaultOrganizationUuid")
            or active_target == SYSTEM_ALIAS
        )
        for item in rate_limits_root.get("inactiveClaudeAccounts") or []:
            if not isinstance(item, dict):
                continue
            tgt = _normalize_target(item.get("accountId"))
            if tgt == SYSTEM_ALIAS:
                has_system = True
            if isinstance(item.get("rateLimits"), dict):
                rl_by_target[tgt] = item["rateLimits"]

        if has_system and SYSTEM_ALIAS not in accounts_meta:
            accounts_meta[SYSTEM_ALIAS] = {
                "id": SYSTEM_ALIAS,
                "email": section.get("systemDefaultEmail"),
                "organizationUuid": section.get("systemDefaultOrganizationUuid"),
            }

        active_rl = rate_limits_root.get("claude")
        if isinstance(active_rl, dict):
            rl_by_target[active_target] = active_rl

    elif provider == "codex":
        active_id = section.get("activeAccountId")
        active_target = _normalize_target(active_id if isinstance(active_id, str) else None)

        sys_def = (
            section.get("systemDefault") if isinstance(section.get("systemDefault"), dict) else None
        )
        has_system = bool(sys_def and sys_def.get("hasAuth")) or active_target == SYSTEM_ALIAS

        for item in rate_limits_root.get("inactiveCodexAccounts") or []:
            if not isinstance(item, dict):
                continue
            tgt = _normalize_target(item.get("accountId"))
            if tgt == SYSTEM_ALIAS:
                has_system = True
            if isinstance(item.get("rateLimits"), dict):
                rl_by_target[tgt] = item["rateLimits"]

        if has_system and SYSTEM_ALIAS not in accounts_meta:
            accounts_meta[SYSTEM_ALIAS] = {
                "id": SYSTEM_ALIAS,
                "email": (sys_def or {}).get("email"),
                "providerAccountId": (sys_def or {}).get("providerAccountId"),
                "workspaceAccountId": (sys_def or {}).get("workspaceAccountId"),
                "workspaceLabel": (sys_def or {}).get("workspaceLabel"),
            }

        active_rl = rate_limits_root.get("codex")
        if isinstance(active_rl, dict):
            rl_by_target[active_target] = active_rl

    elif provider == "antigravity":
        sel_id = section.get("selectedAccountId")
        act_id = section.get("activeAccountId")
        chosen = (
            sel_id
            if isinstance(sel_id, str) and sel_id
            else (act_id if isinstance(act_id, str) else None)
        )
        active_target = chosen

        for item in rate_limits_root.get("antigravityAccounts") or []:
            if not isinstance(item, dict):
                continue
            acc_id = item.get("accountId")
            if isinstance(acc_id, str) and isinstance(item.get("rateLimits"), dict):
                rl_by_target[acc_id] = item["rateLimits"]
                if acc_id not in accounts_meta:
                    accounts_meta[acc_id] = {"id": acc_id, "email": item.get("email")}

        top_rl = rate_limits_root.get("antigravity")
        if active_target and isinstance(top_rl, dict):
            existing = rl_by_target.get(active_target)
            raw_top_upd = top_rl.get("updatedAt")
            top_upd = float(raw_top_upd) if isinstance(raw_top_upd, (int, float)) else 0.0
            raw_ex_upd = existing.get("updatedAt") if isinstance(existing, dict) else None
            ex_upd = float(raw_ex_upd) if isinstance(raw_ex_upd, (int, float)) else -1.0
            if existing is None or (top_rl.get("status") == "ok" and top_upd >= ex_upd):
                rl_by_target[active_target] = top_rl

    snapshots: list[AccountSnapshot] = []
    for target, meta in accounts_meta.items():
        rl = rl_by_target.get(target)
        metrics = _extract_quota_metrics(
            rl, now_ms, provider=provider, max_stale_hours=max_stale_hours
        )
        ws_label = (
            meta.get("workspaceLabel") if isinstance(meta.get("workspaceLabel"), str) else None
        )
        is_paid = _is_paid_account(provider, metrics.plan_type, ws_label)
        id_hashes = _build_identity_hashes(
            email=meta.get("email"),
            org_uuid=meta.get("organizationUuid"),
            subject=meta.get("subject"),
            provider_account_id=meta.get("providerAccountId"),
            workspace_account_id=meta.get("workspaceAccountId"),
        )
        snapshots.append(
            AccountSnapshot(
                provider=provider,
                target=target,
                short_id=_short_id(target),
                is_active=(target == active_target),
                status=metrics.status,
                plan_type=metrics.plan_type,
                is_paid=is_paid,
                extra_usage_enabled=metrics.extra_usage_enabled,
                max_used_pct=metrics.max_used_pct,
                earliest_resets_at_ms=metrics.earliest_resets_at_ms,
                identity_hashes=id_hashes,
                updated_at_ms=metrics.updated_at_ms,
                bucket_summary=metrics.bucket_summary,
                is_stale=metrics.is_stale,
                stale_reasons=metrics.stale_reasons,
                gemini_max_used_pct=metrics.gemini_max_used_pct,
                third_party_max_used_pct=metrics.third_party_max_used_pct,
                dual_bucket_live=metrics.dual_bucket_live,
                dual_weekly_live=metrics.dual_weekly_live,
            )
        )
    return snapshots


def extract_wsl_active_hashes(
    wsl_payload: dict[str, Any] | None, now_ms: int
) -> dict[str, frozenset[str]]:
    if not isinstance(wsl_payload, dict) or wsl_payload.get("ok") is False:
        return {p: frozenset() for p in PROVIDERS}
    root = _unwrap_result(wsl_payload)
    if not isinstance(root, dict) or not root:
        return {p: frozenset() for p in PROVIDERS}
    out: dict[str, frozenset[str]] = {}
    for provider in PROVIDERS:
        hashes: set[str] = set()
        snaps = _extract_provider_accounts(wsl_payload, provider, now_ms)
        for snap in snaps:
            if snap.is_active:
                hashes.update(snap.identity_hashes)
        # Also include both activeAccountId/selectedAccountId and currentAccount for antigravity.
        if provider == "antigravity":
            agy = root.get("antigravity")
            if isinstance(agy, dict):
                extra_active_ids = {
                    val
                    for val in (agy.get("selectedAccountId"), agy.get("activeAccountId"))
                    if isinstance(val, str) and val
                }
                for snap in snaps:
                    if snap.target in extra_active_ids:
                        hashes.update(snap.identity_hashes)
                if isinstance(agy.get("currentAccount"), dict):
                    cur = agy["currentAccount"]
                    hashes.update(
                        _build_identity_hashes(email=cur.get("email"), subject=cur.get("subject"))
                    )
        out[provider] = frozenset(hashes)
    return out


def _inspect_remote_peer(
    wsl_payload: dict[str, Any] | None,
    *,
    now_ms: int,
    wsl_reachable: bool | None,
) -> tuple[bool, dict[str, frozenset[str]], dict[str, str | None]]:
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
        elif not wsl_hashes.get(provider):
            reasons[provider] = "remote_peer_identity_missing"
        else:
            reasons[provider] = None
    return (True, wsl_hashes, reasons)


def evaluate_rotation(
    local_payload: dict[str, Any],
    wsl_payload: dict[str, Any] | None,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    max_stale_hours: float = DEFAULT_MAX_STALE_HOURS,
    now_ms: int | None = None,
    wsl_reachable: bool | None = None,
    wsl_error: str | None = None,
) -> dict[str, Any]:
    if not math.isfinite(threshold_pct) or not (0.0 < threshold_pct <= 100.0):
        raise ValueError(f"threshold_pct must be in (0, 100], got {threshold_pct!r}")
    if not math.isfinite(max_stale_hours) or max_stale_hours <= 0.0:
        raise ValueError(f"max_stale_hours must be > 0, got {max_stale_hours!r}")

    ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    clean_error = _sanitize_error_token(wsl_error)
    wsl_ok, wsl_hashes, peer_reasons = _inspect_remote_peer(
        wsl_payload, now_ms=ts_ms, wsl_reachable=wsl_reachable
    )

    providers_report: dict[str, Any] = {}
    any_rotate = False

    for provider in PROVIDERS:
        snaps = _extract_provider_accounts(
            local_payload, provider, ts_ms, max_stale_hours=max_stale_hours
        )
        active = next((s for s in snaps if s.is_active), None)
        peer_unverified_reason = peer_reasons[provider]
        peer_verified = peer_unverified_reason is None
        wsl_active_set = wsl_hashes.get(provider, frozenset())

        triggers: list[str] = []
        active_collides = False
        if active is None:
            triggers.append("no_active_account")
        else:
            if active.status != "ok":
                triggers.append(f"active_status_{active.status}")
            if active.extra_usage_enabled:
                triggers.append("active_extra_usage_enabled")
            if active.max_used_pct is not None and active.max_used_pct >= threshold_pct:
                triggers.append(f"active_used_pct_{active.max_used_pct:g}_ge_{threshold_pct:g}")
            if (
                peer_verified
                and active.identity_hashes
                and (active.identity_hashes & wsl_active_set)
            ):
                active_collides = True
                triggers.append("remote_active_pool_collision")

        is_hard_trigger = (
            active is None
            or active.status != "ok"
            or active.extra_usage_enabled
            or active_collides
            or (active.max_used_pct is not None and active.max_used_pct >= 100.0)
        )

        tier1: list[AccountSnapshot] = []
        tier2: list[AccountSnapshot] = []
        stale_alternates_count = 0
        unverified_candidates_count = 0

        if peer_verified:
            for cand in snaps:
                if active is not None and cand.target == active.target:
                    continue
                if cand.status != "ok":
                    continue
                if not cand.is_paid:
                    continue
                if cand.extra_usage_enabled:
                    continue
                # Fail closed on candidates lacking verifiable identity hashes.
                if not cand.identity_hashes:
                    would_be_tier1 = (
                        not cand.is_stale
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < threshold_pct
                    )
                    would_be_tier2 = (
                        is_hard_trigger
                        and cand.max_used_pct is not None
                        and cand.max_used_pct < 100.0
                    )
                    if would_be_tier1 or would_be_tier2:
                        unverified_candidates_count += 1
                    continue
                if cand.identity_hashes & wsl_active_set:
                    continue
                if cand.is_stale:
                    stale_alternates_count += 1
                if (
                    not cand.is_stale
                    and cand.max_used_pct is not None
                    and cand.max_used_pct < threshold_pct
                ):
                    tier1.append(cand)
                elif cand.max_used_pct is not None and cand.max_used_pct < 100.0:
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

        if not peer_verified:
            decision = "PEER_UNVERIFIED_HOLD"
            if peer_unverified_reason is not None:
                reasons.append(peer_unverified_reason)
            if not wsl_ok and clean_error:
                reasons.append(f"remote_error:{clean_error}")
            eligible_count = 0
        elif triggers:
            if tier1:
                any_rotate = True
                rotate_needed = True
                chosen = tier1[0]
                decision = "ROTATE"
                selection_tier = "tier1"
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
                selection_tier = "tier2_escape"
                reasons.append("tier2_escape_selected")
                target_account = chosen.target
                target_short_id = chosen.short_id
                target_max_used = chosen.max_used_pct
                target_resets_at_ms = chosen.earliest_resets_at_ms
                target_is_stale = chosen.is_stale
                eligible_count = len(tier2)
            elif unverified_candidates_count > 0:
                decision = "PEER_UNVERIFIED_HOLD"
                reasons.append("candidate_identity_missing")
                eligible_count = 0
            else:
                decision = "NO_HEALTHY_ALTERNATE"
                eligible_count = 0
        elif active is not None and not active.identity_hashes:
            decision = "PEER_UNVERIFIED_HOLD"
            reasons.append("active_identity_missing")
            eligible_count = len(tier1)
        else:
            decision = "HEALTHY_HOLD"
            eligible_count = len(tier1)

        providers_report[provider] = {
            "decision": decision,
            "rotate_needed": rotate_needed,
            "reasons": list(dict.fromkeys(reasons)),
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
            "active_buckets_fresh": (not active.is_stale) if active else False,
            "active_extra_usage_enabled": active.extra_usage_enabled if active else False,
            "active_wsl_collision": active_collides,
            "active_remote_collision": active_collides,
            "eligible_alternates_count": eligible_count,
            "stale_alternates_count": stale_alternates_count,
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

    unverified_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "PEER_UNVERIFIED_HOLD"
    ]
    no_alternate_providers = [
        prov for prov in PROVIDERS if providers_report[prov]["decision"] == "NO_HEALTHY_ALTERNATE"
    ]
    degraded_providers = [
        prov
        for prov in PROVIDERS
        if providers_report[prov]["decision"] in ("PEER_UNVERIFIED_HOLD", "NO_HEALTHY_ALTERNATE")
    ]
    all_healthy_idle = (not any_rotate) and (not degraded_providers)

    if any_rotate:
        overall_status = "ROTATE_NEEDED"
    elif unverified_providers and no_alternate_providers:
        overall_status = "DEGRADED_HOLD"
    elif unverified_providers:
        overall_status = "PEER_UNVERIFIED_HOLD"
    elif no_alternate_providers:
        overall_status = "NO_VIABLE_BACKUP"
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

    local_payload: dict[str, Any]
    remote_payload: dict[str, Any] | None = None
    remote_error: str | None = None

    if args.local_json is not None:
        local_payload = json.loads(args.local_json.read_text(encoding="utf-8"))
        if args.skip_remote:
            remote_error = "skipped"
        elif args.remote_json is not None:
            remote_payload, remote_error = _load_remote_json(args.remote_json)
        else:
            remote_error = "remote_json_missing"
    elif args.skip_remote:
        local_payload = _fetch_local_orca(args.local_timeout)
        remote_error = "skipped"
    elif args.remote_json is not None:
        local_payload = _fetch_local_orca(args.local_timeout)
        remote_payload, remote_error = _load_remote_json(args.remote_json)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_local = pool.submit(_fetch_local_orca, args.local_timeout)
            fut_remote = pool.submit(
                _fetch_wsl_orca,
                args.remote_target,
                args.remote_port,
                args.remote_connect_timeout,
                args.remote_timeout,
            )
            local_payload = fut_local.result()
            remote_payload, remote_error = fut_remote.result()

    report = evaluate_rotation(
        local_payload,
        remote_payload,
        threshold_pct=args.threshold,
        max_stale_hours=args.max_stale_hours,
        now_ms=args.now_ms,
        wsl_reachable=(remote_payload is not None),
        wsl_error=remote_error,
    )
    rendered = json.dumps(report, indent=2 if args.pretty else None, sort_keys=True)
    if "@" in rendered:
        raise RuntimeError("Refusing to emit output containing '@' (privacy fail-closed guard)")
    print(rendered)
    return 0 if report["rotate_needed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
