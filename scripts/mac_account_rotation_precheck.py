#!/usr/bin/env python3
"""Zero-token-idle Mac multi-account pre-reset & cross-host collision precheck.

Pure stdlib Python 3.13+, offline-resilient, zero raw emails/tokens/secrets ever emitted.

Reads local Mac ``orca account list --json`` (and best-effort read-only SSH
``orca account list --json`` from an explicitly configured remote peer via
``ORCA_REMOTE_SSH_TARGET`` or ``--wsl-target`` with a 5s connect timeout) to
evaluate rotation eligibility across ``antigravity``, ``claude``, and ``codex``:

- Triggers rotation for a provider ONLY when:
  (A) The active account has:
      * any quota bucket >= threshold (default 82% used / < 18% remaining), OR
      * status != "ok", OR
      * extraUsage.enabled == True ($0 card guard), OR
      * cross-host pool collision with the remote peer's active account for the
        same provider (matched via one-way SHA-256 identity hashes — never
        emitting raw emails or org names);
  AND
  (B) At least one healthy, paid, ``$0``-card (``extraUsage != true``), remote-disjoint alternate
      exists with max used% < threshold (earliest positive future reset tie-breaker, then lowest
      max used%).

Exit codes (Orca ``--precheck`` contract):
  - ``0``: Rotation needed for >= 1 provider (wakes automation to run ``orca account select``).
  - ``1``: No rotation possible/needed (all active pools healthy & disjoint, or no healthy paid
           alternate) -> Orca records ``skipped_precheck`` with 0 LLM tokens.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "mac.account-rotation-precheck.v1"
PROVIDERS: tuple[str, ...] = ("antigravity", "claude", "codex")
DEFAULT_THRESHOLD_PCT = 82.0
DEFAULT_WSL_PORT = 2222
DEFAULT_WSL_CONNECT_TIMEOUT = 5
DEFAULT_WSL_CMD_TIMEOUT = 15
DEFAULT_LOCAL_TIMEOUT = 35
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


def _extract_quota_metrics(
    rate_limits: dict[str, Any] | None,
    now_ms: int,
) -> tuple[str, str | None, bool, float | None, int | None, int | None, dict[str, float]]:
    if not isinstance(rate_limits, dict):
        return ("unknown", None, False, None, None, None, {})

    status = str(rate_limits.get("status") or "unknown").strip().lower()
    plan_raw = rate_limits.get("planType")
    plan_type = (
        str(plan_raw).strip().lower() if isinstance(plan_raw, str) and plan_raw.strip() else None
    )

    extra_raw = rate_limits.get("extraUsage")
    extra_usage_enabled = isinstance(extra_raw, dict) and extra_raw.get("enabled") is True

    updated_raw = rate_limits.get("updatedAt")
    updated_at_ms = (
        int(updated_raw) if isinstance(updated_raw, (int, float)) and updated_raw > 0 else None
    )

    bucket_summary: dict[str, float] = {}
    future_resets: list[int] = []

    def _record_bucket(name: str, bucket: Any) -> None:
        if not isinstance(bucket, dict):
            return
        used = bucket.get("usedPercent")
        if not isinstance(used, (int, float)) or isinstance(used, bool):
            return
        resets_raw = bucket.get("resetsAt")
        resets_ms = (
            int(resets_raw)
            if isinstance(resets_raw, (int, float))
            and not isinstance(resets_raw, bool)
            and resets_raw > 0
            else None
        )
        # If a cached bucket's reset window already passed after it was recorded, it reset to 0%.
        if (
            resets_ms is not None
            and resets_ms <= now_ms
            and (updated_at_ms is None or updated_at_ms <= resets_ms)
        ):
            effective_used = 0.0
        else:
            effective_used = float(used)
            if resets_ms is not None and resets_ms > now_ms:
                future_resets.append(resets_ms)
        bucket_summary[name] = round(effective_used, 2)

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

    if bucket_summary:
        max_used: float | None = max(bucket_summary.values())
    elif status == "ok":
        max_used = 0.0
    else:
        max_used = None

    earliest_reset = min(future_resets) if future_resets else None
    return (
        status,
        plan_type,
        extra_usage_enabled,
        max_used,
        earliest_reset,
        updated_at_ms,
        bucket_summary,
    )


def _unwrap_result(payload: dict[str, Any]) -> dict[str, Any]:
    res = payload.get("result")
    return res if isinstance(res, dict) else payload


def _extract_provider_accounts(
    payload: dict[str, Any], provider: str, now_ms: int
) -> list[AccountSnapshot]:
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
        status, plan_type, extra_enabled, max_used, earliest_reset, updated_at, buckets = (
            _extract_quota_metrics(rl, now_ms)
        )
        ws_label = (
            meta.get("workspaceLabel") if isinstance(meta.get("workspaceLabel"), str) else None
        )
        is_paid = _is_paid_account(provider, plan_type, ws_label)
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
                status=status,
                plan_type=plan_type,
                is_paid=is_paid,
                extra_usage_enabled=extra_enabled,
                max_used_pct=max_used,
                earliest_resets_at_ms=earliest_reset,
                identity_hashes=id_hashes,
                updated_at_ms=updated_at,
                bucket_summary=buckets,
            )
        )
    return snapshots


def extract_wsl_active_hashes(
    wsl_payload: dict[str, Any] | None, now_ms: int
) -> dict[str, frozenset[str]]:
    if not isinstance(wsl_payload, dict):
        return {p: frozenset() for p in PROVIDERS}
    root = _unwrap_result(wsl_payload)
    out: dict[str, frozenset[str]] = {}
    for provider in PROVIDERS:
        hashes: set[str] = set()
        for snap in _extract_provider_accounts(wsl_payload, provider, now_ms):
            if snap.is_active:
                hashes.update(snap.identity_hashes)
        # Also include antigravity.currentAccount if populated on the remote peer
        if provider == "antigravity":
            agy = root.get("antigravity")
            if isinstance(agy, dict) and isinstance(agy.get("currentAccount"), dict):
                cur = agy["currentAccount"]
                hashes.update(
                    _build_identity_hashes(email=cur.get("email"), subject=cur.get("subject"))
                )
        out[provider] = frozenset(hashes)
    return out


def evaluate_rotation(
    local_payload: dict[str, Any],
    wsl_payload: dict[str, Any] | None,
    *,
    threshold_pct: float = DEFAULT_THRESHOLD_PCT,
    now_ms: int | None = None,
    wsl_reachable: bool | None = None,
    wsl_error: str | None = None,
) -> dict[str, Any]:
    ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    wsl_ok = (wsl_payload is not None) if wsl_reachable is None else wsl_reachable
    wsl_hashes = extract_wsl_active_hashes(wsl_payload, ts_ms)

    providers_report: dict[str, Any] = {}
    any_rotate = False

    for provider in PROVIDERS:
        snaps = _extract_provider_accounts(local_payload, provider, ts_ms)
        active = next((s for s in snaps if s.is_active), None)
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
            if active.identity_hashes and (active.identity_hashes & wsl_active_set):
                active_collides = True
                triggers.append("remote_active_pool_collision")

        eligible: list[AccountSnapshot] = []
        for cand in snaps:
            if active is not None and cand.target == active.target:
                continue
            if cand.status != "ok":
                continue
            if not cand.is_paid:
                continue
            if cand.extra_usage_enabled:
                continue
            if cand.identity_hashes and (cand.identity_hashes & wsl_active_set):
                continue
            if cand.max_used_pct is None or cand.max_used_pct >= threshold_pct:
                continue
            eligible.append(cand)

        eligible.sort(
            key=lambda c: (
                0 if c.earliest_resets_at_ms is not None else 1,
                c.earliest_resets_at_ms if c.earliest_resets_at_ms is not None else sys.maxsize,
                c.max_used_pct if c.max_used_pct is not None else 999.0,
                c.target,
            )
        )

        rotate_needed = bool(triggers) and bool(eligible)
        if rotate_needed:
            any_rotate = True
            chosen = eligible[0]
            decision = "ROTATE"
            target_account: str | None = chosen.target
            target_short_id: str | None = chosen.short_id
            target_max_used: float | None = chosen.max_used_pct
            target_resets_at_ms: int | None = chosen.earliest_resets_at_ms
        elif triggers:
            decision = "NO_HEALTHY_ALTERNATE"
            target_account = None
            target_short_id = None
            target_max_used = None
            target_resets_at_ms = None
        else:
            decision = "HEALTHY_HOLD"
            target_account = None
            target_short_id = None
            target_max_used = None
            target_resets_at_ms = None

        providers_report[provider] = {
            "decision": decision,
            "rotate_needed": rotate_needed,
            "reasons": triggers,
            "active_short_id": active.short_id if active else None,
            "active_status": active.status if active else None,
            "active_plan": active.plan_type if active else None,
            "active_max_used_pct": active.max_used_pct if active else None,
            "active_extra_usage_enabled": active.extra_usage_enabled if active else False,
            "active_remote_collision": active_collides,
            "eligible_alternates_count": len(eligible),
            "target_account": target_account,
            "target_short_id": target_short_id,
            "target_max_used_pct": target_max_used,
            "target_earliest_resets_at_ms": target_resets_at_ms,
            "total_accounts": len(snaps),
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "evaluated_at_ms": ts_ms,
        "threshold_pct": threshold_pct,
        "remote_reachable": wsl_ok,
        "remote_error": wsl_error,
        "rotate_needed": any_rotate,
        "rotations": [
            {
                "provider": prov,
                "from_short_id": info["active_short_id"],
                "target_account": info["target_account"],
                "target_short_id": info["target_short_id"],
                "reasons": info["reasons"],
            }
            for prov, info in providers_report.items()
            if info["rotate_needed"]
        ],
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
        return (json.loads(proc.stdout), None)
    except json.JSONDecodeError:
        return (None, "remote_json_decode_error")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mac multi-account rotation precheck (0-token idle)."
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD_PCT,
        help="Max used%% cap (default 82).",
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
        help="Skip remote SSH collision probe (offline mode).",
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


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    local_payload: dict[str, Any]
    remote_payload: dict[str, Any] | None = None
    remote_error: str | None = None

    if args.local_json is not None:
        local_payload = json.loads(args.local_json.read_text(encoding="utf-8"))
        if args.remote_json is not None:
            remote_payload = json.loads(args.remote_json.read_text(encoding="utf-8"))
        elif args.skip_remote:
            remote_error = "skipped"
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fut_local = pool.submit(_fetch_local_orca, args.local_timeout)
            fut_remote = (
                None
                if args.skip_remote
                else pool.submit(
                    _fetch_wsl_orca,
                    args.remote_target,
                    args.remote_port,
                    args.remote_connect_timeout,
                    args.remote_timeout,
                )
            )
            local_payload = fut_local.result()
            if fut_remote is not None:
                remote_payload, remote_error = fut_remote.result()
            else:
                remote_error = "skipped"

    report = evaluate_rotation(
        local_payload,
        remote_payload,
        threshold_pct=args.threshold,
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
