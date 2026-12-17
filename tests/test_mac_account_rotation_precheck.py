"""Unit and negative-control tests for scripts/mac_account_rotation_precheck.py."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from scripts import mac_account_rotation_precheck as mod
from scripts import precheck_guard

REPO_ROOT = Path(__file__).resolve().parent.parent
PRECHECK_SCRIPT = REPO_ROOT / "scripts" / "mac_account_rotation_precheck.py"

NOW_MS = 1_796_780_000_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000


def _make_payload(
    *,
    agy_active: str | None = "agy-1111-aaaa",
    agy_active_3p_wk: int = 76,
    agy_active_gem_wk: int = 64,
    agy_active_status: str = "ok",
    agy_active_plan: str | None = None,
    agy_alt1_wk: int = 50,
    agy_alt1_3p_wk: int = 28,
    agy_alt1_reset: int = NOW_MS + 4 * DAY_MS,
    agy_alt1_updated: int = NOW_MS - 10_000,
    agy_alt1_plan: str | None = None,
    agy_alt2_wk: int = 76,
    agy_alt2_reset: int = NOW_MS + 3 * DAY_MS,
    agy_alt2_updated: int = NOW_MS - 4 * DAY_MS,
    agy_alt2_plan: str | None = None,
    agy_remote_plan: str | None = None,
    claude_active: str | None = "cla-1111-aaaa",
    claude_active_email: str = "shared-pool@example.invalid",
    claude_active_org: str = "org-shared-1",
    claude_active_wk: int = 27,
    claude_active_secondary: int = 33,
    claude_active_status: str = "ok",
    claude_sys_wk: int = 17,
    claude_sys_5h: int = 2,
    claude_sys_reset: int = NOW_MS + 3 * DAY_MS,
    claude_sys_status: str = "ok",
    claude_sys_extra: bool = False,
    codex_active_wk: int = 24,
    codex_active_extra: bool = False,
    codex_alt_wk: int = 15,
    codex_alt_reset: int = NOW_MS + 2 * DAY_MS,
    codex_alt_extra: bool = False,
) -> dict[str, Any]:
    def _opt_plan(plan: str | None) -> dict[str, Any]:
        return {"planType": plan} if plan is not None else {}

    return {
        "ok": True,
        "result": {
            "antigravity": {
                "accounts": [
                    {
                        "id": "agy-1111-aaaa",
                        "email": "mac-only@example.invalid",
                        "subject": "sub-mac-only",
                    },
                    {
                        "id": "agy-2222-bbbb",
                        "email": "alt-one@example.invalid",
                        "subject": "sub-alt-1",
                    },
                    {
                        "id": "agy-3333-cccc",
                        "email": "alt-two@example.invalid",
                        "subject": "sub-alt-2",
                    },
                    {
                        "id": "agy-4444-dddd",
                        "email": "remote-agy@example.invalid",
                        "subject": "sub-remote-agy",
                    },
                ],
                "activeAccountId": agy_active,
                "selectedAccountId": agy_active,
            },
            "claude": {
                "accounts": [
                    {
                        "id": "cla-1111-aaaa",
                        "email": claude_active_email,
                        "organizationUuid": claude_active_org,
                    },
                    {
                        "id": "cla-2222-bbbb",
                        "email": "exhausted-claude@example.invalid",
                        "organizationUuid": "org-exhausted",
                    },
                ],
                "activeAccountId": claude_active,
                "systemDefaultEmail": "sys-disjoint@example.invalid",
                "systemDefaultOrganizationUuid": "org-sys-disjoint",
            },
            "codex": {
                "accounts": [
                    {
                        "id": "cdx-1111-aaaa",
                        "email": "codex-active@example.invalid",
                        "providerAccountId": "prov-cdx-1",
                        "workspaceLabel": "Personal (Pro)",
                    },
                    {
                        "id": "cdx-2222-bbbb",
                        "email": "codex-alt@example.invalid",
                        "providerAccountId": "prov-cdx-2",
                        "workspaceLabel": "Personal (Pro)",
                    },
                    {
                        "id": "cdx-3333-free",
                        "email": "codex-free@example.invalid",
                        "providerAccountId": "prov-cdx-free",
                        "workspaceLabel": "Personal (Free)",
                    },
                ],
                "activeAccountId": "cdx-1111-aaaa",
            },
            "rateLimits": {
                "antigravity": {
                    "provider": "antigravity",
                    "status": agy_active_status,
                    **_opt_plan(agy_active_plan),
                    "updatedAt": NOW_MS - 1000,
                    "buckets": [
                        {
                            "id": "gemini-weekly",
                            "usedPercent": agy_active_gem_wk,
                            "resetsAt": NOW_MS + 4 * DAY_MS,
                        },
                        {
                            "id": "3p-weekly",
                            "usedPercent": agy_active_3p_wk,
                            "resetsAt": NOW_MS + 5 * DAY_MS,
                        },
                    ],
                },
                "antigravityAccounts": [
                    {
                        "accountId": "agy-1111-aaaa",
                        "email": "mac-only@example.invalid",
                        "rateLimits": {
                            "status": agy_active_status,
                            **_opt_plan(agy_active_plan),
                            "updatedAt": NOW_MS - 5000,
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "usedPercent": agy_active_gem_wk,
                                    "resetsAt": NOW_MS + 4 * DAY_MS,
                                },
                                {
                                    "id": "3p-weekly",
                                    "usedPercent": agy_active_3p_wk,
                                    "resetsAt": NOW_MS + 5 * DAY_MS,
                                },
                            ],
                        },
                    },
                    {
                        "accountId": "agy-2222-bbbb",
                        "email": "alt-one@example.invalid",
                        "rateLimits": {
                            "status": "ok",
                            **_opt_plan(agy_alt1_plan),
                            "updatedAt": agy_alt1_updated,
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "usedPercent": agy_alt1_wk,
                                    "resetsAt": agy_alt1_reset,
                                },
                                {
                                    "id": "3p-weekly",
                                    "usedPercent": agy_alt1_3p_wk,
                                    "resetsAt": agy_alt1_reset,
                                },
                            ],
                        },
                    },
                    {
                        "accountId": "agy-3333-cccc",
                        "email": "alt-two@example.invalid",
                        "rateLimits": {
                            "status": "ok",
                            **_opt_plan(agy_alt2_plan),
                            "updatedAt": agy_alt2_updated,
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "usedPercent": agy_alt2_wk,
                                    "resetsAt": agy_alt2_reset,
                                },
                                {"id": "3p-weekly", "usedPercent": 0, "resetsAt": 0},
                            ],
                        },
                    },
                    {
                        "accountId": "agy-4444-dddd",
                        "email": "remote-agy@example.invalid",
                        "rateLimits": {
                            "status": "ok",
                            **_opt_plan(agy_remote_plan),
                            "updatedAt": NOW_MS - 10_000,
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "usedPercent": 10,
                                    "resetsAt": NOW_MS + DAY_MS,
                                },
                                {
                                    "id": "3p-weekly",
                                    "usedPercent": 10,
                                    "resetsAt": NOW_MS + DAY_MS,
                                },
                            ],
                        },
                    },
                ],
                "claude": {
                    "provider": "claude",
                    "status": claude_active_status
                    if claude_active is not None
                    else claude_sys_status,
                    "planType": "max_20x",
                    "updatedAt": NOW_MS - 1000,
                    "session": {"usedPercent": claude_sys_5h, "resetsAt": NOW_MS + 3 * HOUR_MS}
                    if claude_active is None
                    else None,
                    "weekly": {
                        "usedPercent": claude_active_wk
                        if claude_active is not None
                        else claude_sys_wk,
                        "resetsAt": NOW_MS + 5 * DAY_MS
                        if claude_active is not None
                        else claude_sys_reset,
                    },
                    "secondaryWeekly": (
                        {"usedPercent": claude_active_secondary, "resetsAt": NOW_MS + 5 * DAY_MS}
                        if claude_active is not None
                        else None
                    ),
                    "extraUsage": {"enabled": claude_sys_extra if claude_active is None else False},
                },
                "inactiveClaudeAccounts": [
                    {
                        "accountId": "claude-system-default"
                        if claude_active is not None
                        else "cla-1111-aaaa",
                        "rateLimits": {
                            "status": claude_sys_status
                            if claude_active is not None
                            else claude_active_status,
                            "planType": "max_20x",
                            "updatedAt": NOW_MS - 1000,
                            "session": {
                                "usedPercent": claude_sys_5h,
                                "resetsAt": NOW_MS + 3 * HOUR_MS,
                            },
                            "weekly": {
                                "usedPercent": claude_sys_wk
                                if claude_active is not None
                                else claude_active_wk,
                                "resetsAt": claude_sys_reset
                                if claude_active is not None
                                else NOW_MS + 5 * DAY_MS,
                            },
                            "extraUsage": {
                                "enabled": claude_sys_extra if claude_active is not None else False
                            },
                        },
                    },
                    {
                        "accountId": "cla-2222-bbbb",
                        "rateLimits": {
                            "status": "ok",
                            "planType": "max_20x",
                            "updatedAt": NOW_MS - 1000,
                            "weekly": {"usedPercent": 81, "resetsAt": NOW_MS + 4 * DAY_MS},
                            "secondaryWeekly": {
                                "usedPercent": 100,
                                "resetsAt": NOW_MS + 4 * DAY_MS,
                            },
                        },
                    },
                ],
                "codex": {
                    "provider": "codex",
                    "status": "ok",
                    "planType": "pro",
                    "updatedAt": NOW_MS - 1000,
                    "weekly": {"usedPercent": codex_active_wk, "resetsAt": NOW_MS + 3 * DAY_MS},
                    "extraUsage": {"enabled": codex_active_extra},
                },
                "inactiveCodexAccounts": [
                    {
                        "accountId": "cdx-2222-bbbb",
                        "rateLimits": {
                            "status": "ok",
                            "planType": "pro",
                            "updatedAt": NOW_MS - 1000,
                            "weekly": {"usedPercent": codex_alt_wk, "resetsAt": codex_alt_reset},
                            "extraUsage": {"enabled": codex_alt_extra},
                        },
                    },
                    {
                        "accountId": "cdx-3333-free",
                        "rateLimits": {
                            "status": "ok",
                            "planType": "free",
                            "updatedAt": NOW_MS - 1000,
                            "session": {"usedPercent": 3, "resetsAt": NOW_MS + HOUR_MS},
                        },
                    },
                ],
            },
        },
    }


def _make_remote_payload(
    *,
    remote_claude_email: str = "shared-pool@example.invalid",
    remote_claude_org: str = "org-shared-1",
    remote_agy_email: str = "remote-agy@example.invalid",
    remote_agy_sub: str = "sub-remote-agy",
) -> dict[str, Any]:
    return {
        "ok": True,
        "result": {
            "antigravity": {
                "accounts": [
                    {
                        "id": "rem-agy-uuid",
                        "email": remote_agy_email,
                        "subject": remote_agy_sub,
                    }
                ],
                "activeAccountId": "rem-agy-uuid",
                "selectedAccountId": "rem-agy-uuid",
            },
            "claude": {
                "accounts": [
                    {
                        "id": "rem-cla-uuid",
                        "email": remote_claude_email,
                        "organizationUuid": remote_claude_org,
                    }
                ],
                "activeAccountId": "rem-cla-uuid",
            },
            "codex": {
                "accounts": [
                    {
                        "id": "rem-cdx-uuid",
                        "email": "remote-cdx@example.invalid",
                        "providerAccountId": "prov-rem-cdx",
                    }
                ],
                "activeAccountId": "rem-cdx-uuid",
            },
            "rateLimits": {},
        },
    }


def test_claude_remote_collision_rotates_to_disjoint_system_and_codex_stays_degraded() -> None:
    report = mod.evaluate_rotation(
        _make_payload(codex_active_wk=100, codex_alt_wk=100),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report["schema_version"] == "tier0.mac-account-rotation-precheck.v2"
    assert report["schema_version"] == mod.SCHEMA_VERSION
    assert report["rotate_needed"] is True
    assert report["wsl_reachable"] is True
    assert report["remote_reachable"] is True
    assert report["wsl_error"] is None
    assert report["remote_error"] is None
    assert report["threshold_pct"] == 82.0
    assert "threshold" not in report
    assert report["max_stale_hours"] == 72.0
    assert report["max_stale_hours"] == mod.DEFAULT_MAX_STALE_HOURS
    assert report["overall_status"] == "ROTATE_NEEDED"
    assert report["all_healthy_idle"] is False
    assert report["degraded_providers"] == ["codex"]
    assert report["unverified_providers"] == []

    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "HEALTHY_HOLD"
    assert agy["rotate_needed"] is False
    assert agy["peer_verified"] is True
    assert agy["active_gemini_max_used_pct"] == 64.0
    assert agy["active_3p_max_used_pct"] == 76.0
    assert agy["active_dual_bucket_live"] is True
    assert agy["active_dual_weekly_live"] is True
    assert agy["active_buckets_fresh"] is True

    cla = report["providers"]["claude"]
    assert cla["decision"] == "ROTATE"
    assert cla["rotate_needed"] is True
    assert cla["active_wsl_collision"] is True
    assert cla["active_remote_collision"] is True
    assert cla["selection_tier"] == "tier1_healthy"
    assert cla["tier1_eligible_count"] == 1
    assert cla["target_account"] == "system"
    assert cla["target_short_id"] == "system"

    cdx = report["providers"]["codex"]
    assert cdx["decision"] == "NO_HEALTHY_ALTERNATE"
    assert cdx["rotate_needed"] is False
    assert cdx["eligible_alternates_count"] == 0
    assert cdx["tier1_eligible_count"] == 0
    assert cdx["tier2_escape_count"] == 0

    assert len(report["rotations"]) == 1
    assert report["rotations"][0]["provider"] == "claude"
    assert report["rotations"][0]["target_account"] == "system"

    raw = json.dumps(report)
    assert "@" not in raw
    assert "example.invalid" not in raw


def test_all_healthy_and_disjoint_exits_nonzero_for_zero_token_idle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local_p = tmp_path / "local.json"
    remote_p = tmp_path / "remote.json"
    local_p.write_text(json.dumps(_make_payload(claude_active=None)), encoding="utf-8")
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    rc = mod.main(
        ["--local-json", str(local_p), "--wsl-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    assert rc == 1
    out = capsys.readouterr().out
    assert "@" not in out
    parsed = json.loads(out)
    assert parsed["schema_version"] == "tier0.mac-account-rotation-precheck.v2"
    assert parsed["rotate_needed"] is False
    assert parsed["overall_status"] == "ALL_HEALTHY_IDLE"
    assert parsed["all_healthy_idle"] is True
    assert parsed["degraded_providers"] == []
    assert parsed["unverified_providers"] == []
    assert parsed["rotations"] == []
    for prov in mod.PROVIDERS:
        assert parsed["providers"][prov]["decision"] == "HEALTHY_HOLD"
        assert parsed["providers"][prov]["peer_verified"] is True
    assert parsed["providers"]["claude"]["active_short_id"] == "system"


def test_no_healthy_alternate_vs_all_healthy_idle_clearly_distinguished_with_quiet_exit1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    remote_p = tmp_path / "remote.json"
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    healthy_p = tmp_path / "healthy.json"
    healthy_p.write_text(json.dumps(_make_payload(claude_active=None)), encoding="utf-8")
    rc_healthy = mod.main(
        ["--local-json", str(healthy_p), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    doc_healthy = json.loads(capsys.readouterr().out)

    exhausted_p = tmp_path / "exhausted.json"
    exhausted_p.write_text(
        json.dumps(_make_payload(claude_active=None, codex_active_wk=100, codex_alt_wk=100)),
        encoding="utf-8",
    )
    rc_exhausted = mod.main(
        ["--local-json", str(exhausted_p), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    doc_exhausted = json.loads(capsys.readouterr().out)

    # Both exit 1 to preserve the quiet Orca --precheck / precheck_guard.py wrapper contract.
    assert rc_healthy == 1
    assert rc_exhausted == 1
    assert doc_healthy["overall_status"] == "ALL_HEALTHY_IDLE"
    assert doc_healthy["all_healthy_idle"] is True
    assert doc_healthy["degraded_providers"] == []

    assert doc_exhausted["overall_status"] == "NO_VIABLE_BACKUP"
    assert doc_exhausted["all_healthy_idle"] is False
    assert doc_exhausted["degraded_providers"] == ["codex"]
    assert doc_exhausted["unverified_providers"] == []
    assert doc_exhausted["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert doc_exhausted["providers"]["antigravity"]["decision"] == "HEALTHY_HOLD"
    assert doc_exhausted["providers"]["claude"]["decision"] == "HEALTHY_HOLD"


def test_antigravity_crosses_82_excludes_remote_active_and_uses_earliest_reset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Make alt-two fresh with a LATER reset than alt-one, while remote active has earliest reset.
    payload = _make_payload(
        agy_active_3p_wk=82,
        agy_alt1_reset=NOW_MS + 3 * DAY_MS,
        agy_alt2_wk=15,
        agy_alt2_reset=NOW_MS + 5 * DAY_MS,
        agy_alt2_updated=NOW_MS - 10_000,
        claude_active=None,
    )
    local_p = tmp_path / "local.json"
    remote_p = tmp_path / "remote.json"
    local_p.write_text(json.dumps(payload), encoding="utf-8")
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    rc = mod.main(
        ["--local-json", str(local_p), "--wsl-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "@" not in out
    report = json.loads(out)

    assert report["rotate_needed"] is True
    assert report["overall_status"] == "ROTATE_NEEDED"
    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "ROTATE"
    assert agy["selection_tier"] == "tier1_healthy"
    assert agy["target_account"] == "agy-2222-bbbb"
    assert agy["target_earliest_resets_at_ms"] == NOW_MS + 3 * DAY_MS
    assert agy["tier1_eligible_count"] == 2
    assert agy["eligible_alternates_count"] == 2
    assert agy["stale_alternates_count"] == 0
    assert report["rotations"] == [
        {
            "provider": "antigravity",
            "from_short_id": "agy-1111",
            "target_account": "agy-2222-bbbb",
            "target_short_id": "agy-2222",
            "selection_tier": "tier1_healthy",
            "reasons": agy["reasons"],
        }
    ]


def test_antigravity_dual_gemini_and_3p_bucket_freshness_and_stale_handling() -> None:
    # 1. Default alt-two is 96h old (> 72h max_stale_hours) -> excluded from Tier 1, counted stale.
    report_stale = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=85, agy_alt1_wk=100, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    agy_stale = report_stale["providers"]["antigravity"]
    assert agy_stale["decision"] == "NO_HEALTHY_ALTERNATE"
    assert agy_stale["rotate_needed"] is False
    assert agy_stale["tier1_eligible_count"] == 0
    assert agy_stale["stale_alternates_count"] == 1
    assert agy_stale["tier2_escape_count"] == 1
    assert agy_stale["active_dual_bucket_live"] is True
    assert agy_stale["active_dual_weekly_live"] is True

    # 2. Increasing max_stale_hours=120 makes 96h alt-two fresh and Tier 1 eligible.
    report_relaxed = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=85, agy_alt1_wk=100, claude_active=None),
        _make_remote_payload(),
        max_stale_hours=120.0,
        now_ms=NOW_MS,
    )
    assert report_relaxed["max_stale_hours"] == 120.0
    assert report_relaxed["providers"]["antigravity"]["decision"] == "ROTATE"
    assert report_relaxed["providers"]["antigravity"]["selection_tier"] == "tier1_healthy"
    assert report_relaxed["providers"]["antigravity"]["target_account"] == "agy-3333-cccc"

    # 3. Missing 3p-* bucket on a fresh Antigravity alternate excludes it from Tier 1.
    payload_no_3p = _make_payload(agy_active_3p_wk=85, claude_active=None)
    payload_no_3p["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
        {"id": "gemini-weekly", "usedPercent": 12, "resetsAt": NOW_MS + 3 * DAY_MS}
    ]
    report_no_3p = mod.evaluate_rotation(payload_no_3p, _make_remote_payload(), now_ms=NOW_MS)
    agy_no_3p = report_no_3p["providers"]["antigravity"]
    assert agy_no_3p["decision"] == "NO_HEALTHY_ALTERNATE"
    assert agy_no_3p["tier1_eligible_count"] == 0
    assert agy_no_3p["stale_alternates_count"] == 2

    # 4. Fresh gemini-weekly + stale per-bucket 3p-weekly (> 72h) excludes alt from Tier 1.
    payload_stale_3p = _make_payload(agy_active_3p_wk=85, claude_active=None)
    payload_stale_3p["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
        {
            "id": "gemini-weekly",
            "usedPercent": 12,
            "resetsAt": NOW_MS + 3 * DAY_MS,
            "updatedAt": NOW_MS - 10_000,
        },
        {
            "id": "3p-weekly",
            "usedPercent": 10,
            "resetsAt": NOW_MS + 3 * DAY_MS,
            "updatedAt": NOW_MS - 80 * HOUR_MS,
        },
    ]
    report_stale_3p = mod.evaluate_rotation(payload_stale_3p, _make_remote_payload(), now_ms=NOW_MS)
    assert report_stale_3p["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report_stale_3p["providers"]["antigravity"]["tier1_eligible_count"] == 0
    assert report_stale_3p["providers"]["antigravity"]["stale_alternates_count"] == 2

    # 5. Missing gemini-* bucket (only 3p-weekly present) also excludes alt from Tier 1.
    payload_no_gem = _make_payload(agy_active_3p_wk=85, claude_active=None)
    payload_no_gem["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
        {"id": "3p-weekly", "usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS}
    ]
    report_no_gem = mod.evaluate_rotation(payload_no_gem, _make_remote_payload(), now_ms=NOW_MS)
    assert report_no_gem["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report_no_gem["providers"]["antigravity"]["tier1_eligible_count"] == 0

    # 6. Exhausted active 3p-weekly (100%) turns active_dual_*_live False.
    report_exhausted_3p = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=100, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report_exhausted_3p["providers"]["antigravity"]["active_dual_bucket_live"] is False
    assert report_exhausted_3p["providers"]["antigravity"]["active_dual_weekly_live"] is False

    # 7. Non-weekly live dual buckets (session) -> dual_bucket_live=True, dual_weekly_live=False.
    payload_session_only = _make_payload(claude_active=None)
    session_buckets = [
        {"id": "gemini-session", "usedPercent": 20, "resetsAt": NOW_MS + 3 * HOUR_MS},
        {"id": "3p-session", "usedPercent": 15, "resetsAt": NOW_MS + 3 * HOUR_MS},
    ]
    payload_session_only["result"]["rateLimits"]["antigravity"]["buckets"] = session_buckets
    payload_session_only["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"][
        "buckets"
    ] = session_buckets
    report_sess = mod.evaluate_rotation(payload_session_only, _make_remote_payload(), now_ms=NOW_MS)
    assert report_sess["providers"]["antigravity"]["active_dual_bucket_live"] is True
    assert report_sess["providers"]["antigravity"]["active_dual_weekly_live"] is False

    # 8. Active status != "ok" marks dual bucket live flags False even if cached buckets < 100%.
    report_err = mod.evaluate_rotation(
        _make_payload(agy_active_status="error", claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report_err["providers"]["antigravity"]["active_dual_bucket_live"] is False
    assert report_err["providers"]["antigravity"]["active_dual_weekly_live"] is False


def test_tier2_escape_activates_only_on_hard_trigger_and_prefers_fresh_over_stale() -> None:
    # Active hard-exhausted (100%), alt1 fresh at 90% (Tier 2), alt2 stale measured 76% (Tier 2).
    report_fresh_t2 = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=100, agy_alt1_wk=90, agy_alt1_3p_wk=40, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    agy_t2 = report_fresh_t2["providers"]["antigravity"]
    assert agy_t2["decision"] == "ROTATE"
    assert agy_t2["selection_tier"] == "tier2_exhaustion_escape"
    assert agy_t2["tier1_eligible_count"] == 0
    assert agy_t2["tier2_escape_count"] == 2
    assert agy_t2["target_account"] == "agy-2222-bbbb"
    assert agy_t2["target_is_stale"] is False
    assert "tier2_escape_selected" in agy_t2["reasons"]

    # Active hard-exhausted (100%), alt1 also 100%, only stale non-exhausted alt2 remains -> Tier 2.
    report_stale_t2 = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=100, agy_alt1_wk=100, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    agy_st2 = report_stale_t2["providers"]["antigravity"]
    assert agy_st2["decision"] == "ROTATE"
    assert agy_st2["selection_tier"] == "tier2_exhaustion_escape"
    assert agy_st2["target_account"] == "agy-3333-cccc"
    assert agy_st2["target_is_stale"] is True

    # Soft trigger (85% < 100%) MUST NOT activate Tier 2 escape.
    report_soft = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=85, agy_alt1_wk=90, agy_alt1_3p_wk=40, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report_soft["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report_soft["providers"]["antigravity"]["rotate_needed"] is False
    assert report_soft["providers"]["antigravity"]["selection_tier"] is None


def test_codex_extra_usage_card_guard_and_free_plan_exclusion() -> None:
    # Active exhausted (100%), paid alt has extraUsage=True, free alt is 3% -> MUST NOT rotate.
    report = mod.evaluate_rotation(
        _make_payload(
            claude_active=None,
            codex_active_wk=100,
            codex_alt_wk=10,
            codex_alt_extra=True,
        ),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report["providers"]["codex"]["rotate_needed"] is False
    assert report["providers"]["codex"]["tier1_eligible_count"] == 0
    assert report["providers"]["codex"]["tier2_escape_count"] == 0

    # Active has extraUsage=True ($0 card guard) -> immediate rotation to clean paid alternate.
    report_active_extra = mod.evaluate_rotation(
        _make_payload(
            claude_active=None,
            codex_active_wk=10,
            codex_active_extra=True,
            codex_alt_wk=10,
            codex_alt_extra=False,
        ),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    cdx = report_active_extra["providers"]["codex"]
    assert cdx["decision"] == "ROTATE"
    assert "active_extra_usage_enabled" in cdx["reasons"]
    assert cdx["target_account"] == "cdx-2222-bbbb"


def test_negative_peer_unreachable_ssh_timeout_fails_closed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    report = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=85, codex_active_wk=100, codex_alt_wk=10),
        None,
        now_ms=NOW_MS,
        wsl_reachable=False,
        wsl_error="remote_ssh_timeout_15s",
    )
    assert report["wsl_reachable"] is False
    assert report["remote_reachable"] is False
    assert report["wsl_error"] == "remote_ssh_timeout_15s"
    assert report["remote_error"] == "remote_ssh_timeout_15s"
    assert report["rotate_needed"] is False
    assert report["rotations"] == []
    assert report["overall_status"] == "PEER_UNVERIFIED_HOLD"
    assert report["all_healthy_idle"] is False
    assert report["unverified_providers"] == ["antigravity", "claude", "codex"]
    assert report["degraded_providers"] == ["antigravity", "claude", "codex"]

    for prov in mod.PROVIDERS:
        info = report["providers"][prov]
        assert info["decision"] == "PEER_UNVERIFIED_HOLD"
        assert info["decision"] != "ROTATE"
        assert info["rotate_needed"] is False
        assert info["target_account"] is None
        assert info["peer_verified"] is False
        assert info["peer_unverified_reason"] == "remote_peer_unreachable"
        assert "remote_peer_unreachable" in info["reasons"]

    # CLI live-path timeout also exits 1 (quiet wrapper) with structured PEER_UNVERIFIED_HOLD.
    monkeypatch.setattr(
        mod,
        "_fetch_local_orca",
        lambda _timeout: _make_payload(agy_active_3p_wk=85, codex_active_wk=100, codex_alt_wk=10),
    )
    monkeypatch.setattr(
        mod,
        "_fetch_wsl_orca",
        lambda _tgt, _port, _ct, _cmdt: (None, "remote_ssh_timeout_15s"),
    )
    rc = mod.main(["--now-ms", str(NOW_MS)])
    assert rc == 1
    cli_report = json.loads(capsys.readouterr().out)
    assert cli_report["rotate_needed"] is False
    assert cli_report["wsl_reachable"] is False
    assert cli_report["wsl_error"] == "remote_ssh_timeout_15s"
    assert cli_report["overall_status"] == "PEER_UNVERIFIED_HOLD"


def test_negative_unconfigured_remote_and_skip_remote_cli_fail_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ORCA_REMOTE_SSH_TARGET", raising=False)
    monkeypatch.delenv("WSL_SSH_TARGET", raising=False)
    payload, err = mod._fetch_wsl_orca("", 2222, 5, 15)
    assert payload is None
    assert err == "remote_ssh_target_unconfigured"

    report_unconf = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=90),
        payload,
        now_ms=NOW_MS,
        wsl_reachable=False,
        wsl_error=err,
    )
    assert report_unconf["rotate_needed"] is False
    assert report_unconf["overall_status"] == "PEER_UNVERIFIED_HOLD"
    assert report_unconf["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert report_unconf["providers"]["antigravity"]["target_account"] is None

    local_p = tmp_path / "local.json"
    local_p.write_text(json.dumps(_make_payload(agy_active_3p_wk=90)), encoding="utf-8")

    for extra_flags in (["--skip-remote"], ["--skip-wsl"], []):
        rc = mod.main(["--local-json", str(local_p), "--now-ms", str(NOW_MS), *extra_flags])
        assert rc == 1
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["rotate_needed"] is False
        assert parsed["wsl_reachable"] is False
        assert parsed["overall_status"] == "PEER_UNVERIFIED_HOLD"
        assert parsed["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
        assert parsed["providers"]["antigravity"]["target_account"] is None


def test_negative_empty_peer_payload_with_reachable_true_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for empty_payload in ({}, {"ok": True, "result": {}}, {"ok": False, "result": {"claude": {}}}):
        report = mod.evaluate_rotation(
            _make_payload(agy_active_3p_wk=90, codex_active_wk=100, codex_alt_wk=10),
            empty_payload,
            now_ms=NOW_MS,
            wsl_reachable=True,
        )
        assert report["wsl_reachable"] is True
        assert report["remote_reachable"] is True
        assert report["rotate_needed"] is False
        assert report["overall_status"] == "PEER_UNVERIFIED_HOLD"
        assert report["unverified_providers"] == ["antigravity", "claude", "codex"]
        for prov in mod.PROVIDERS:
            info = report["providers"][prov]
            assert info["decision"] == "PEER_UNVERIFIED_HOLD"
            assert info["peer_verified"] is False
            assert info["peer_unverified_reason"] == "remote_peer_payload_empty"
            assert "remote_peer_payload_empty" in info["reasons"]
            assert info["target_account"] is None

    # CLI end-to-end with empty remote JSON file.
    local_p = tmp_path / "local.json"
    empty_p = tmp_path / "empty.json"
    local_p.write_text(json.dumps(_make_payload(agy_active_3p_wk=90)), encoding="utf-8")
    empty_p.write_text("{}", encoding="utf-8")
    rc = mod.main(
        ["--local-json", str(local_p), "--wsl-json", str(empty_p), "--now-ms", str(NOW_MS)]
    )
    assert rc == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["rotate_needed"] is False
    assert parsed["wsl_reachable"] is True
    assert parsed["overall_status"] == "PEER_UNVERIFIED_HOLD"


def test_negative_missing_peer_active_identity_hashes_fails_closed() -> None:
    remote_missing_agy = _make_remote_payload()
    remote_missing_agy["result"]["antigravity"]["accounts"] = [{"id": "rem-agy-uuid"}]

    report = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=90, claude_active=None),
        remote_missing_agy,
        now_ms=NOW_MS,
        wsl_reachable=True,
    )
    assert report["wsl_reachable"] is True
    assert report["remote_reachable"] is True
    assert report["rotate_needed"] is False
    assert report["overall_status"] == "PEER_UNVERIFIED_HOLD"
    assert report["unverified_providers"] == ["antigravity"]
    assert report["degraded_providers"] == ["antigravity"]

    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy["peer_verified"] is False
    assert agy["peer_unverified_reason"] == "remote_peer_identity_missing"
    assert "remote_peer_identity_missing" in agy["reasons"]
    assert agy["target_account"] is None

    # Providers whose peer identities ARE present stay verified and healthy.
    assert report["providers"]["claude"]["decision"] == "HEALTHY_HOLD"
    assert report["providers"]["claude"]["peer_verified"] is True
    assert report["providers"]["codex"]["decision"] == "HEALTHY_HOLD"
    assert report["providers"]["codex"]["peer_verified"] is True

    # Mixed PEER_UNVERIFIED_HOLD + NO_HEALTHY_ALTERNATE surfaces overall_status=DEGRADED_HOLD.
    report_mixed = mod.evaluate_rotation(
        _make_payload(
            agy_active_3p_wk=90, claude_active=None, codex_active_wk=100, codex_alt_wk=100
        ),
        remote_missing_agy,
        now_ms=NOW_MS,
        wsl_reachable=True,
    )
    assert report_mixed["rotate_needed"] is False
    assert report_mixed["overall_status"] == "DEGRADED_HOLD"
    assert report_mixed["all_healthy_idle"] is False
    assert report_mixed["unverified_providers"] == ["antigravity"]
    assert report_mixed["degraded_providers"] == ["antigravity", "codex"]
    assert report_mixed["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert report_mixed["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report_mixed["providers"]["claude"]["decision"] == "HEALTHY_HOLD"


def test_negative_missing_candidate_identity_hashes_excluded_and_fails_closed() -> None:
    # Case A: All non-remote alternates lack identity hashes -> fail closed.
    payload_all_unverified = _make_payload(agy_active_3p_wk=90, claude_active=None)
    payload_all_unverified["result"]["antigravity"]["accounts"][1] = {"id": "agy-2222-bbbb"}
    payload_all_unverified["result"]["antigravity"]["accounts"][2] = {"id": "agy-3333-cccc"}
    for item in payload_all_unverified["result"]["rateLimits"]["antigravityAccounts"]:
        if item["accountId"] in ("agy-2222-bbbb", "agy-3333-cccc"):
            item.pop("email", None)

    report = mod.evaluate_rotation(
        payload_all_unverified,
        _make_remote_payload(),
        now_ms=NOW_MS,
        wsl_reachable=True,
    )
    assert report["rotate_needed"] is False
    assert report["overall_status"] == "PEER_UNVERIFIED_HOLD"
    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy["peer_verified"] is True
    assert agy["unverified_candidates_count"] == 1
    assert agy["tier1_eligible_count"] == 0
    assert agy["target_account"] is None
    assert "candidate_identity_missing" in agy["reasons"]

    # Case B: One candidate lacks identity hashes (even with earlier reset), another is verified ->
    # unverified candidate is skipped and verified candidate is safely chosen.
    payload_partial = _make_payload(
        agy_active_3p_wk=90,
        agy_alt1_reset=NOW_MS + 2 * DAY_MS,
        agy_alt2_wk=20,
        agy_alt2_reset=NOW_MS + 4 * DAY_MS,
        agy_alt2_updated=NOW_MS - 10_000,
        claude_active=None,
    )
    payload_partial["result"]["antigravity"]["accounts"][1] = {"id": "agy-2222-bbbb"}
    payload_partial["result"]["rateLimits"]["antigravityAccounts"][1].pop("email", None)

    report_partial = mod.evaluate_rotation(
        payload_partial,
        _make_remote_payload(),
        now_ms=NOW_MS,
        wsl_reachable=True,
    )
    assert report_partial["rotate_needed"] is True
    agy_p = report_partial["providers"]["antigravity"]
    assert agy_p["decision"] == "ROTATE"
    assert agy_p["unverified_candidates_count"] == 1
    assert agy_p["target_account"] == "agy-3333-cccc"

    # Case C: Locally healthy active account missing identity hashes cannot verify non-collision.
    payload_no_active_id = _make_payload(claude_active=None)
    payload_no_active_id["result"]["antigravity"]["accounts"][0] = {"id": "agy-1111-aaaa"}
    payload_no_active_id["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
    report_no_act = mod.evaluate_rotation(
        payload_no_active_id, _make_remote_payload(), now_ms=NOW_MS, wsl_reachable=True
    )
    assert report_no_act["rotate_needed"] is False
    assert report_no_act["overall_status"] == "PEER_UNVERIFIED_HOLD"
    assert report_no_act["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert "active_identity_missing" in report_no_act["providers"]["antigravity"]["reasons"]


def test_active_error_status_rotates_only_when_peer_verified() -> None:
    report_ok = mod.evaluate_rotation(
        _make_payload(claude_active="cla-1111-aaaa", claude_active_status="error"),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    cla = report_ok["providers"]["claude"]
    assert cla["decision"] == "ROTATE"
    assert "active_status_error" in cla["reasons"]
    assert cla["target_account"] == "system"

    report_offline = mod.evaluate_rotation(
        _make_payload(claude_active="cla-1111-aaaa", claude_active_status="error"),
        None,
        now_ms=NOW_MS,
    )
    cla_off = report_offline["providers"]["claude"]
    assert cla_off["decision"] == "PEER_UNVERIFIED_HOLD"
    assert cla_off["rotate_needed"] is False
    assert cla_off["target_account"] is None
    assert "active_status_error" in cla_off["reasons"]
    assert "remote_peer_unreachable" in cla_off["reasons"]


def test_multi_provider_rotations_unique_and_privacy_at_guard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _make_payload(agy_active_3p_wk=88, codex_active_wk=92, codex_alt_wk=15)
    local_p = tmp_path / "local.json"
    remote_p = tmp_path / "remote.json"
    local_p.write_text(json.dumps(payload), encoding="utf-8")
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    rc = mod.main(
        ["--local-json", str(local_p), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "@" not in out
    parsed = json.loads(out)
    rot_pairs = [(r["provider"], r["target_account"]) for r in parsed["rotations"]]
    assert len(rot_pairs) == len(set(rot_pairs)) == 3
    assert rot_pairs == [
        ("antigravity", "agy-2222-bbbb"),
        ("claude", "system"),
        ("codex", "cdx-2222-bbbb"),
    ]

    # Error strings containing '@' are redacted before output.
    redacted = mod.evaluate_rotation(
        _make_payload(claude_active=None),
        None,
        now_ms=NOW_MS,
        wsl_reachable=False,
        wsl_error="ssh failed for secret@example.invalid",
    )
    assert redacted["wsl_error"] == "remote_error_redacted"
    assert "@" not in json.dumps(redacted)

    # Privacy fail-closed guard refuses to print JSON containing '@'.
    bad_payload = _make_payload(agy_active_3p_wk=90, claude_active=None)
    bad_payload["result"]["antigravity"]["accounts"][1]["id"] = "leak@example.invalid"
    bad_payload["result"]["rateLimits"]["antigravityAccounts"][1]["accountId"] = (
        "leak@example.invalid"
    )
    bad_p = tmp_path / "bad.json"
    bad_p.write_text(json.dumps(bad_payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="privacy fail-closed guard"):
        mod.main(
            ["--local-json", str(bad_p), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
        )


def test_unconfigured_remote_target_and_invalid_bounds_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ORCA_REMOTE_SSH_TARGET", raising=False)
    monkeypatch.delenv("WSL_SSH_TARGET", raising=False)
    args = mod._parse_args([])
    assert args.remote_target == ""
    payload, err = mod._fetch_wsl_orca("", 2222, 5, 15)
    assert payload is None
    assert err == "remote_ssh_target_unconfigured"

    with pytest.raises(ValueError, match="threshold_pct"):
        mod.evaluate_rotation(_make_payload(), _make_remote_payload(), threshold_pct=0.0)
    with pytest.raises(ValueError, match="max_stale_hours"):
        mod.evaluate_rotation(_make_payload(), _make_remote_payload(), max_stale_hours=0.0)


def test_live_local_with_offline_wsl_json_skips_ssh_and_fails_closed_on_corrupt_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _forbid_ssh(*_args: Any, **_kwargs: Any) -> tuple[dict[str, Any] | None, str | None]:
        raise AssertionError("SSH must not be invoked when --wsl-json is supplied")

    monkeypatch.setattr(mod, "_fetch_wsl_orca", _forbid_ssh)
    monkeypatch.setattr(
        mod,
        "_fetch_local_orca",
        lambda _timeout: _make_payload(agy_active_3p_wk=88, claude_active=None),
    )

    remote_p = tmp_path / "wsl.json"
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")
    rc = mod.main(["--wsl-json", str(remote_p), "--now-ms", str(NOW_MS)])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["rotate_needed"] is True
    assert parsed["wsl_reachable"] is True
    assert parsed["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"

    # Corrupt or non-object --wsl-json fails closed cleanly (exit 1, no traceback).
    corrupt_p = tmp_path / "corrupt.json"
    corrupt_p.write_text("{not-valid-json", encoding="utf-8")
    rc_corrupt = mod.main(["--wsl-json", str(corrupt_p), "--now-ms", str(NOW_MS)])
    assert rc_corrupt == 1
    parsed_corrupt = json.loads(capsys.readouterr().out)
    assert parsed_corrupt["rotate_needed"] is False
    assert parsed_corrupt["wsl_reachable"] is False
    assert parsed_corrupt["wsl_error"] == "remote_json_decode_error"
    assert parsed_corrupt["overall_status"] == "PEER_UNVERIFIED_HOLD"

    list_p = tmp_path / "list.json"
    list_p.write_text("[]", encoding="utf-8")
    rc_list = mod.main(["--remote-json", str(list_p), "--now-ms", str(NOW_MS)])
    assert rc_list == 1
    parsed_list = json.loads(capsys.readouterr().out)
    assert parsed_list["rotate_needed"] is False
    assert parsed_list["wsl_reachable"] is False
    assert parsed_list["wsl_error"] == "remote_json_not_object"
    assert parsed_list["overall_status"] == "PEER_UNVERIFIED_HOLD"


# --- Item 472 R1 regressions: P1-1..P1-4, P2-1..P2-4, NB-1, ASTRA usage-health ---


def test_p1_1_active_without_reliable_identity_fails_closed_before_tier1_and_tier2() -> None:
    # Existing active account lacking identity hashes MUST fail closed at 20%, 82%, 85%,
    # 100% (Tier 2 candidate available), status="error", and extraUsage=True.
    scenarios: list[dict[str, Any]] = [
        {"agy_active_3p_wk": 20, "agy_active_gem_wk": 20},
        {"agy_active_3p_wk": 82, "agy_active_gem_wk": 60},
        {"agy_active_3p_wk": 85, "agy_active_gem_wk": 60},
        {"agy_active_3p_wk": 100, "agy_alt1_wk": 90, "agy_alt1_3p_wk": 40},
        {"agy_active_status": "error"},
    ]
    for kwargs in scenarios:
        payload = _make_payload(claude_active=None, **kwargs)
        payload["result"]["antigravity"]["accounts"][0] = {"id": "agy-1111-aaaa"}
        payload["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
        report = mod.evaluate_rotation(payload, _make_remote_payload(), now_ms=NOW_MS)
        assert report["rotate_needed"] is False, kwargs
        assert report["all_healthy_idle"] is False, kwargs
        assert report["overall_status"] != "ALL_HEALTHY_IDLE", kwargs
        assert "antigravity" in report["degraded_providers"], kwargs
        assert "antigravity" in report["unverified_providers"], kwargs
        agy = report["providers"]["antigravity"]
        assert agy["decision"] == "PEER_UNVERIFIED_HOLD", kwargs
        assert agy["rotate_needed"] is False, kwargs
        assert agy["selection_tier"] is None, kwargs
        assert agy["target_account"] is None, kwargs
        assert "active_identity_missing" in agy["reasons"], kwargs

    # Hard trigger via extraUsage=True on an unverified Codex active also fails closed.
    cdx_unverified = _make_payload(claude_active=None, codex_active_extra=True)
    cdx_unverified["result"]["codex"]["accounts"][0] = {
        "id": "cdx-1111-aaaa",
        "workspaceLabel": "Personal (Pro)",
    }
    report_cdx = mod.evaluate_rotation(cdx_unverified, _make_remote_payload(), now_ms=NOW_MS)
    assert report_cdx["rotate_needed"] is False
    assert report_cdx["providers"]["codex"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert report_cdx["providers"]["codex"]["selection_tier"] is None
    assert "active_identity_missing" in report_cdx["providers"]["codex"]["reasons"]

    # Active with identity hashes that share NO common identifier type with remote peer
    # fails closed BEFORE Tier 1 or Tier 2 (both healthy 20% and 100% hard trigger).
    for used in (20, 100):
        payload_incomp = _make_payload(
            claude_active=None,
            agy_active_3p_wk=used,
            agy_active_gem_wk=20,
        )
        payload_incomp["result"]["antigravity"]["accounts"][0] = {
            "id": "agy-1111-aaaa",
            "subject": "sub-mac-only",
        }
        payload_incomp["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
        remote_email_only = _make_remote_payload()
        remote_email_only["result"]["antigravity"]["accounts"] = [
            {"id": "rem-agy-uuid", "email": "remote-agy@example.invalid"}
        ]
        rep_incomp = mod.evaluate_rotation(payload_incomp, remote_email_only, now_ms=NOW_MS)
        assert rep_incomp["rotate_needed"] is False
        assert rep_incomp["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
        assert rep_incomp["providers"]["antigravity"]["selection_tier"] is None
        assert "active_identity_incomparable" in rep_incomp["providers"]["antigravity"]["reasons"]

    # Orphan explicit selectedAccountId missing from accounts[] still exists -> fail closed,
    # NOT misclassified as no_active_account.
    payload_orphan = _make_payload(agy_active="agy-orphan-9999", claude_active=None)
    rep_orphan = mod.evaluate_rotation(payload_orphan, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_orphan["rotate_needed"] is False
    assert rep_orphan["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_orphan["providers"]["antigravity"]["selection_tier"] is None
    assert "active_identity_missing" in rep_orphan["providers"]["antigravity"]["reasons"]

    # Distinct true no-active (active pointer AND top-level active quota genuinely absent)
    # semantics remain preserved and rotate safely.
    payload_no_active = _make_payload(agy_active=None, claude_active=None)
    payload_no_active["result"]["rateLimits"].pop("antigravity", None)
    rep_no_active = mod.evaluate_rotation(payload_no_active, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_no_active["rotate_needed"] is True
    agy_na = rep_no_active["providers"]["antigravity"]
    assert agy_na["decision"] == "ROTATE"
    assert agy_na["selection_tier"] == "tier1_healthy"
    assert "no_active_account" in agy_na["reasons"]
    assert agy_na["target_account"] in ("agy-1111-aaaa", "agy-2222-bbbb")


def test_p1_2_absent_null_empty_quota_never_zero_and_weekly_only_preserved() -> None:
    # 1. Active Antigravity with empty buckets or null rateLimits -> max_used_pct is None,
    # degraded quiet hold (NOT HEALTHY_HOLD / NOT ALL_HEALTHY_IDLE).
    for mode in ("empty_buckets", "null_rate_limits", "null_used_percent"):
        p_act = _make_payload(claude_active=None)
        if mode == "empty_buckets":
            p_act["result"]["rateLimits"]["antigravity"]["buckets"] = []
            p_act["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = []
        elif mode == "null_rate_limits":
            p_act["result"]["rateLimits"].pop("antigravity", None)
            p_act["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"] = None
        else:
            bad_b = [
                {"id": "gemini-weekly", "usedPercent": None, "resetsAt": NOW_MS + DAY_MS},
                {"id": "3p-weekly", "usedPercent": None, "resetsAt": NOW_MS + DAY_MS},
            ]
            p_act["result"]["rateLimits"]["antigravity"]["buckets"] = bad_b
            p_act["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = bad_b
        rep = mod.evaluate_rotation(p_act, _make_remote_payload(), now_ms=NOW_MS)
        assert rep["rotate_needed"] is False, mode
        assert rep["all_healthy_idle"] is False, mode
        assert rep["overall_status"] != "ALL_HEALTHY_IDLE", mode
        assert "antigravity" in rep["degraded_providers"], mode
        agy = rep["providers"]["antigravity"]
        assert agy["active_max_used_pct"] is None, mode
        assert agy["decision"] != "HEALTHY_HOLD", mode
        assert agy["selection_tier"] is None, mode

    # 2. Active Codex with null weekly and no session -> max_used_pct is None, degraded quiet.
    p_cdx_null = _make_payload(claude_active=None)
    p_cdx_null["result"]["rateLimits"]["codex"]["weekly"] = None
    rep_cdx_null = mod.evaluate_rotation(p_cdx_null, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cdx_null["rotate_needed"] is False
    assert rep_cdx_null["all_healthy_idle"] is False
    assert "codex" in rep_cdx_null["degraded_providers"]
    assert rep_cdx_null["providers"]["codex"]["active_max_used_pct"] is None
    assert rep_cdx_null["providers"]["codex"]["decision"] != "HEALTHY_HOLD"

    # 3. Spares with empty/null/incomplete quota (including AGY missing either Gemini or 3p)
    # are excluded from BOTH Tier 1 and Tier 2, even on a 100% hard trigger.
    for spare_mode in ("empty", "missing_3p", "missing_gemini"):
        p_sp = _make_payload(agy_active_3p_wk=100, claude_active=None)
        for idx in (1, 2):
            rl = p_sp["result"]["rateLimits"]["antigravityAccounts"][idx]["rateLimits"]
            rl["updatedAt"] = NOW_MS - 10_000
            if spare_mode == "empty":
                rl["buckets"] = []
            elif spare_mode == "missing_3p":
                rl["buckets"] = [
                    {"id": "gemini-weekly", "usedPercent": 10, "resetsAt": NOW_MS + DAY_MS}
                ]
            else:
                rl["buckets"] = [
                    {"id": "3p-weekly", "usedPercent": 10, "resetsAt": NOW_MS + DAY_MS}
                ]
        rep_sp = mod.evaluate_rotation(p_sp, _make_remote_payload(), now_ms=NOW_MS)
        agy_sp = rep_sp["providers"]["antigravity"]
        assert agy_sp["decision"] == "NO_HEALTHY_ALTERNATE", spare_mode
        assert agy_sp["rotate_needed"] is False, spare_mode
        assert agy_sp["tier1_eligible_count"] == 0, spare_mode
        assert agy_sp["tier2_escape_count"] == 0, spare_mode

    # Codex spare with null weekly / absent quota or invalid null session usedPercent is excluded
    # from BOTH Tier 1 and Tier 2.
    p_cdx_sp = _make_payload(claude_active=None, codex_active_wk=100)
    p_cdx_sp["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["weekly"] = None
    rep_cdx_sp = mod.evaluate_rotation(p_cdx_sp, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cdx_sp["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_cdx_sp["providers"]["codex"]["tier1_eligible_count"] == 0
    assert rep_cdx_sp["providers"]["codex"]["tier2_escape_count"] == 0

    p_cdx_bad_sess = _make_payload(claude_active=None, codex_active_wk=100, codex_alt_wk=10)
    p_cdx_bad_sess["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["session"] = {
        "usedPercent": None,
        "resetsAt": NOW_MS + HOUR_MS,
    }
    rep_cdx_bad = mod.evaluate_rotation(p_cdx_bad_sess, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cdx_bad["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_cdx_bad["providers"]["codex"]["tier1_eligible_count"] == 0
    assert rep_cdx_bad["providers"]["codex"]["tier2_escape_count"] == 0

    # 4. Legitimate weekly-only Claude & Codex plans (valid weekly bucket, no 5h/session bucket)
    # remain healthy when active AND Tier 1 eligible when spare.
    p_weekly = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=12)
    p_weekly["result"]["rateLimits"]["claude"].pop("session", None)
    p_weekly["result"]["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"].pop("session", None)
    rep_weekly = mod.evaluate_rotation(p_weekly, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_weekly["providers"]["claude"]["decision"] == "HEALTHY_HOLD"
    assert rep_weekly["providers"]["claude"]["active_is_stale"] is False
    assert rep_weekly["providers"]["codex"]["decision"] == "ROTATE"
    assert rep_weekly["providers"]["codex"]["selection_tier"] == "tier1_healthy"
    assert rep_weekly["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"

    # 5. Real measured zero (0.0) active AND spare controls stay fresh, healthy, and eligible.
    p_zero_act = _make_payload(
        agy_active_3p_wk=0,
        agy_active_gem_wk=0,
        claude_active=None,
        claude_sys_wk=0,
        claude_sys_5h=0,
        codex_active_wk=0,
    )
    rep_zero_act = mod.evaluate_rotation(p_zero_act, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_zero_act["all_healthy_idle"] is True
    assert rep_zero_act["overall_status"] == "ALL_HEALTHY_IDLE"
    assert rep_zero_act["degraded_providers"] == []
    for prov in mod.PROVIDERS:
        assert rep_zero_act["providers"][prov]["decision"] == "HEALTHY_HOLD"
        assert rep_zero_act["providers"][prov]["active_max_used_pct"] == 0.0
        assert rep_zero_act["providers"][prov]["active_is_stale"] is False
    assert rep_zero_act["providers"]["antigravity"]["active_dual_bucket_live"] is True

    p_zero_spare = _make_payload(
        agy_active_3p_wk=90,
        agy_alt1_wk=0,
        agy_alt1_3p_wk=0,
        claude_active=None,
    )
    rep_zero_sp = mod.evaluate_rotation(p_zero_spare, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_zero_sp["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_zero_sp["providers"]["antigravity"]["selection_tier"] == "tier1_healthy"
    assert rep_zero_sp["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"
    assert rep_zero_sp["providers"]["antigravity"]["target_max_used_pct"] == 0.0


def test_p1_3_identity_joins_preserve_row_evidence_and_require_comparable_disjointness() -> None:
    # 1a. Quota row-only collision on Antigravity (shared email present ONLY on quota row while
    # accounts[] entry has a different email and subject) -> blocked!
    p_row_agy = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    p_row_agy["result"]["rateLimits"]["antigravityAccounts"][1]["email"] = (
        "remote-agy@example.invalid"
    )
    rep_row_agy = mod.evaluate_rotation(p_row_agy, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_row_agy["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_row_agy["providers"]["antigravity"]["rotate_needed"] is False
    assert rep_row_agy["providers"]["antigravity"]["target_account"] is None

    # 1b. Quota row-only collision on inactiveCodexAccounts (workspaceAccountId only on quota row).
    p_row_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=10)
    p_row_cdx["result"]["rateLimits"]["inactiveCodexAccounts"][0]["workspaceAccountId"] = (
        "ws-shared-remote"
    )
    remote_ws = _make_remote_payload()
    remote_ws["result"]["codex"]["accounts"][0]["workspaceAccountId"] = "ws-shared-remote"
    rep_row_cdx = mod.evaluate_rotation(p_row_cdx, remote_ws, now_ms=NOW_MS)
    assert rep_row_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_row_cdx["providers"]["codex"]["rotate_needed"] is False

    # 1c. System row collision when accounts[] ALREADY contains "codex-system-default" / "system"
    # and systemDefault holds the colliding workspaceAccountId -> merged, never dropped!
    p_sys_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=100)
    p_sys_cdx["result"]["codex"]["accounts"].append(
        {
            "id": "codex-system-default",
            "email": "sys-local-only@example.invalid",
            "providerAccountId": "prov-sys-local",
            "workspaceLabel": "Personal (Pro)",
        }
    )
    p_sys_cdx["result"]["codex"]["systemDefault"] = {
        "hasAuth": True,
        "workspaceAccountId": "ws-shared-remote",
    }
    p_sys_cdx["result"]["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "accountId": "codex-system-default",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 2 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    )
    rep_sys_cdx = mod.evaluate_rotation(p_sys_cdx, remote_ws, now_ms=NOW_MS)
    assert rep_sys_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_sys_cdx["providers"]["codex"]["rotate_needed"] is False

    # 1d. Fallback row (currentAccount) collision on active Antigravity detects collision even if
    # accounts[0] carries a disjoint subject only:
    # - Without a conflicting explicit ID, currentAccount binds to active and triggers ROTATE.
    # - With a DIFFERENT explicit ID, R2 P1-1 refuses wrong-principal merge, preserves explicit
    #   collision evidence, and fails closed with PEER_UNVERIFIED_HOLD.
    p_cur_noid = _make_payload(claude_active=None)
    p_cur_noid["result"]["antigravity"]["accounts"][0] = {
        "id": "agy-1111-aaaa",
        "subject": "sub-mac-only",
    }
    p_cur_noid["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
    p_cur_noid["result"]["antigravity"]["currentAccount"] = {"email": "remote-agy@example.invalid"}
    rep_cur_noid = mod.evaluate_rotation(p_cur_noid, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cur_noid["providers"]["antigravity"]["active_remote_collision"] is True
    assert rep_cur_noid["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_cur_noid["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"

    p_cur_diff = _make_payload(claude_active=None)
    p_cur_diff["result"]["antigravity"]["accounts"][0] = {
        "id": "agy-1111-aaaa",
        "subject": "sub-mac-only",
    }
    p_cur_diff["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
    p_cur_diff["result"]["antigravity"]["currentAccount"] = {
        "id": "fallback-different-id",
        "email": "remote-agy@example.invalid",
    }
    rep_cur_diff = mod.evaluate_rotation(p_cur_diff, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cur_diff["providers"]["antigravity"]["active_remote_collision"] is True
    assert rep_cur_diff["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_cur_diff["providers"]["antigravity"]["rotate_needed"] is False
    assert rep_cur_diff["providers"]["antigravity"]["target_account"] is None
    assert "remote_active_pool_collision" in rep_cur_diff["providers"]["antigravity"]["reasons"]
    assert "active_target_conflict" in rep_cur_diff["providers"]["antigravity"]["reasons"]

    # 1e. Claude system-row & quota-row collisions when accounts[] already contains
    # "claude-system-default" and systemDefaultOrganizationUuid collides with remote.
    p_sys_cla = _make_payload(claude_active="cla-1111-aaaa")
    p_sys_cla["result"]["claude"]["accounts"].append(
        {"id": "claude-system-default", "email": "local-sys-only@example.invalid"}
    )
    p_sys_cla["result"]["claude"]["systemDefaultOrganizationUuid"] = "org-shared-1"
    rep_sys_cla = mod.evaluate_rotation(p_sys_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_sys_cla["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_sys_cla["providers"]["claude"]["rotate_needed"] is False

    # 1f. Local candidate duplicating active's email under a different local UUID is blocked.
    p_dup_act = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=10)
    p_dup_act["result"]["codex"]["accounts"][1]["email"] = "codex-active@example.invalid"
    rep_dup_act = mod.evaluate_rotation(p_dup_act, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_dup_act["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_dup_act["providers"]["codex"]["rotate_needed"] is False

    # 2. No common identifier type between peer and candidate (peer has ONLY email,
    # candidate has ONLY providerAccountId) -> fail closed, blocked!
    p_no_common = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=10)
    p_no_common["result"]["codex"]["accounts"][1] = {
        "id": "cdx-2222-bbbb",
        "providerAccountId": "prov-cdx-2-only",
        "workspaceLabel": "Personal (Pro)",
    }
    remote_email_only = _make_remote_payload()
    remote_email_only["result"]["codex"]["accounts"] = [
        {"id": "rem-cdx-uuid", "email": "remote-cdx@example.invalid"}
    ]
    rep_no_common = mod.evaluate_rotation(p_no_common, remote_email_only, now_ms=NOW_MS)
    cdx_nc = rep_no_common["providers"]["codex"]
    assert cdx_nc["decision"] == "PEER_UNVERIFIED_HOLD"
    assert cdx_nc["rotate_needed"] is False
    assert cdx_nc["target_account"] is None
    assert cdx_nc["unverified_candidates_count"] == 1
    assert "candidate_identity_incomparable" in cdx_nc["reasons"]

    # 3. Verified disjoint control with different local IDs and comparable identifier types
    # rotates cleanly onto the verified candidate.
    p_disjoint = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=12)
    p_disjoint["result"]["codex"]["accounts"][0] = {
        "id": "mac-local-active-id",
        "providerAccountId": "prov-mac-act",
        "workspaceLabel": "Personal (Pro)",
    }
    p_disjoint["result"]["codex"]["accounts"][1] = {
        "id": "mac-local-alt-id",
        "providerAccountId": "prov-mac-alt",
        "workspaceLabel": "Personal (Pro)",
    }
    p_disjoint["result"]["codex"]["activeAccountId"] = "mac-local-active-id"
    p_disjoint["result"]["rateLimits"]["inactiveCodexAccounts"][0]["accountId"] = "mac-local-alt-id"
    remote_prov_only = _make_remote_payload()
    remote_prov_only["result"]["codex"]["accounts"] = [
        {"id": "wsl-different-local-id", "providerAccountId": "prov-wsl-act"}
    ]
    remote_prov_only["result"]["codex"]["activeAccountId"] = "wsl-different-local-id"
    rep_disjoint = mod.evaluate_rotation(p_disjoint, remote_prov_only, now_ms=NOW_MS)
    cdx_d = rep_disjoint["providers"]["codex"]
    assert cdx_d["decision"] == "ROTATE"
    assert cdx_d["selection_tier"] == "tier1_healthy"
    assert cdx_d["target_account"] == "mac-local-alt-id"


def test_p1_4_stale_unverified_classified_before_reset_and_companion_controls() -> None:
    # Companion Control 1: 30h passed-reset 100% Codex short bucket active (stale_unverified=True).
    # MUST NOT be presumed live 100% (no false escape rotation) AND MUST NOT be presumed live 0%
    # (NOT ALL_HEALTHY_IDLE, raw 100.0 preserved, stale_unverified_count >= 1, degraded hold).
    p_30h = _make_payload(claude_active=None, codex_active_wk=20, codex_alt_wk=90)
    p_30h["result"]["rateLimits"]["codex"] = {
        "provider": "codex",
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 30 * HOUR_MS,
        "session": {"usedPercent": 100, "resetsAt": NOW_MS - 25 * HOUR_MS},
        "weekly": {"usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
        "extraUsage": {"enabled": False},
    }
    rep_30h = mod.evaluate_rotation(p_30h, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_30h["rotate_needed"] is False
    assert rep_30h["all_healthy_idle"] is False
    assert rep_30h["overall_status"] == "DEGRADED_HOLD"
    assert rep_30h["degraded_providers"] == ["codex"]
    cdx_30h = rep_30h["providers"]["codex"]
    assert cdx_30h["decision"] == "DEGRADED_HOLD"
    assert cdx_30h["rotate_needed"] is False
    assert cdx_30h["selection_tier"] is None
    assert cdx_30h["target_account"] is None
    assert cdx_30h["active_max_used_pct"] == 100.0
    assert cdx_30h["active_stale_unverified"] is True
    assert cdx_30h["active_buckets_fresh"] is False
    assert cdx_30h["stale_unverified_count"] == 1
    assert "active_stale_unverified" in cdx_30h["reasons"]

    # Companion Control 2: future-reset 100% Codex active (truly exhausted, NOT stale_unverified)
    # MUST STILL exercise legitimate tier2_exhaustion_escape onto eligible measured spare.
    p_live100 = _make_payload(claude_active=None, codex_active_wk=20, codex_alt_wk=90)
    p_live100["result"]["rateLimits"]["codex"] = {
        "provider": "codex",
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 30 * HOUR_MS,
        "session": {"usedPercent": 100, "resetsAt": NOW_MS + 2 * HOUR_MS},
        "weekly": {"usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
        "extraUsage": {"enabled": False},
    }
    rep_live100 = mod.evaluate_rotation(p_live100, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_live100["rotate_needed"] is True
    cdx_live = rep_live100["providers"]["codex"]
    assert cdx_live["decision"] == "ROTATE"
    assert cdx_live["selection_tier"] == "tier2_exhaustion_escape"
    assert cdx_live["target_account"] == "cdx-2222-bbbb"
    assert cdx_live["stale_unverified_count"] == 0
    assert rep_live100["rotations"][0]["selection_tier"] == "tier2_exhaustion_escape"

    # 73h weekly past-reset high spare (> 72h) is stale_unverified -> excluded from BOTH Tier 1
    # and Tier 2 even on 100% future-reset hard trigger (whereas ordinary-stale 76% spare stays).
    p_73h_spare = _make_payload(claude_active=None, codex_active_wk=100)
    p_73h_spare["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"] = {
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 73 * HOUR_MS,
        "weekly": {"usedPercent": 90, "resetsAt": NOW_MS - 10 * HOUR_MS},
        "extraUsage": {"enabled": False},
    }
    rep_73h_sp = mod.evaluate_rotation(p_73h_spare, _make_remote_payload(), now_ms=NOW_MS)
    cdx_73h = rep_73h_sp["providers"]["codex"]
    assert cdx_73h["decision"] == "NO_HEALTHY_ALTERNATE"
    assert cdx_73h["rotate_needed"] is False
    assert cdx_73h["tier1_eligible_count"] == 0
    assert cdx_73h["tier2_escape_count"] == 0
    assert cdx_73h["stale_unverified_count"] == 1

    # Boundary controls: strictly > 24h for short and strictly > 72h for weekly.
    for age_ms, is_long, expect_su in (
        (24 * HOUR_MS, False, False),
        (24 * HOUR_MS + 1, False, True),
        (72 * HOUR_MS, True, False),
        (72 * HOUR_MS + 1, True, True),
    ):
        p_b = _make_payload(claude_active=None, codex_active_wk=20)
        b_key = "weekly" if is_long else "session"
        p_b["result"]["rateLimits"]["codex"] = {
            "provider": "codex",
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - age_ms,
            b_key: {"usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS},
            "extraUsage": {"enabled": False},
        }
        rep_b = mod.evaluate_rotation(p_b, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_b["providers"]["codex"]["active_stale_unverified"] is expect_su, (
            age_ms,
            is_long,
        )
        assert rep_b["providers"]["codex"]["stale_unverified_count"] == (1 if expect_su else 0), (
            age_ms,
            is_long,
        )


def test_p2_1_deployed_v2_selection_tier_and_stale_unverified_count_parity() -> None:
    # 1. Verify stale_unverified_count sums 1 per snapshot (multiple stale buckets on one snapshot
    # count once), includes active account, counts BEFORE exclusions (even when peer is offline or
    # snapshot has status="error" / missing identity), and does NOT count error or missing-identity
    # snapshots that are NOT independently stale_unverified.
    p = _make_payload(claude_active=None)
    # Active Codex: TWO stale-unverified buckets -> must count as 1 (not 2).
    p["result"]["rateLimits"]["codex"] = {
        "provider": "codex",
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 80 * HOUR_MS,
        "session": {"usedPercent": 100, "resetsAt": NOW_MS - 75 * HOUR_MS},
        "weekly": {"usedPercent": 95, "resetsAt": NOW_MS - 10 * HOUR_MS},
        "extraUsage": {"enabled": False},
    }
    # Spare 1 (cdx-2222-bbbb): status="error" AND independently stale_unverified -> counts 1 each.
    p["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"] = {
        "status": "error",
        "planType": "pro",
        "updatedAt": NOW_MS - 30 * HOUR_MS,
        "session": {"usedPercent": 88, "resetsAt": NOW_MS - 20 * HOUR_MS},
        "extraUsage": {"enabled": False},
    }
    # Spare 2 (cdx-3333-free): status="error" ALONE (fresh) + missing identity -> must count 0!
    p["result"]["codex"]["accounts"][2] = {"id": "cdx-3333-free"}
    p["result"]["rateLimits"]["inactiveCodexAccounts"][1]["rateLimits"] = {
        "status": "error",
        "planType": "free",
        "updatedAt": NOW_MS - 1000,
        "session": {"usedPercent": 10, "resetsAt": NOW_MS + HOUR_MS},
    }

    # Even with peer offline (before any candidate exclusions), stale_unverified_count == 2!
    rep_offline = mod.evaluate_rotation(p, None, now_ms=NOW_MS, wsl_reachable=False)
    for prov in mod.PROVIDERS:
        assert "stale_unverified_count" in rep_offline["providers"][prov]
        assert rep_offline["providers"][prov]["selection_tier"] is None
    assert rep_offline["providers"]["codex"]["stale_unverified_count"] == 2
    assert rep_offline["providers"]["codex"]["error_accounts_count"] == 2
    assert rep_offline["providers"]["antigravity"]["stale_unverified_count"] == 0
    assert rep_offline["providers"]["claude"]["stale_unverified_count"] == 0


@pytest.mark.parametrize("pretty", [False, True], ids=["compact", "pretty"])
@pytest.mark.parametrize("remote_flag", ["--remote-json", "--wsl-json"])
def test_p2_2_astra_usage_health_controls_compact_pretty_and_both_remote_flags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    pretty: bool,
    remote_flag: str,
) -> None:
    def _forbid(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("only explicit offline inputs permitted")

    monkeypatch.setattr(mod, "_fetch_local_orca", _forbid)
    monkeypatch.setattr(mod, "_fetch_wsl_orca", _forbid)

    remote_p = tmp_path / "peer.json"
    remote_p.write_text(json.dumps(_make_remote_payload(), allow_nan=False), encoding="utf-8")

    def _run_kind(kind: str) -> tuple[int, dict[str, Any], dict[str, Any]]:
        p = _make_payload(claude_active=None)
        r = p["result"]["rateLimits"]
        for d in (r["antigravity"], r["antigravityAccounts"][0]["rateLimits"]):
            if kind == "empty":
                d["buckets"] = []
            elif kind == "one":
                d["buckets"] = d["buckets"][:1]
            elif kind == "zero":
                for b in d["buckets"]:
                    b["usedPercent"] = 0.0
            elif kind == "old":
                d["updatedAt"] = NOW_MS - 80 * DAY_MS
            elif kind == "undated":
                d.pop("updatedAt", None)
            elif kind == "future":
                d["updatedAt"] = NOW_MS + 5 * DAY_MS
            elif kind in ("lower", "near", "boundary"):
                d["buckets"][0]["usedPercent"] = {
                    "lower": 81.99,
                    "near": 81.999,
                    "boundary": 82.0,
                }[kind]
            else:
                assert kind == "control"
        local_p = tmp_path / f"local-{kind}.json"
        local_p.write_text(json.dumps(p, allow_nan=False), encoding="utf-8")
        argv = [
            "--local-json",
            str(local_p),
            remote_flag,
            str(remote_p),
            "--now-ms",
            str(NOW_MS),
        ]
        if pretty:
            argv.append("--pretty")
        rc = mod.main(argv)
        out = capsys.readouterr().out
        assert "@" not in out
        doc = json.loads(out)
        return rc, doc, doc["providers"]["antigravity"]

    # Positive controls: control (76.0) and measured zero (0.0).
    for kind, expected_pct in (("control", 76.0), ("zero", 0.0)):
        rc, doc, row = _run_kind(kind)
        assert rc == 1
        assert doc["rotate_needed"] is False
        assert doc["all_healthy_idle"] is True
        assert doc["overall_status"] == "ALL_HEALTHY_IDLE"
        assert doc["degraded_providers"] == []
        assert row["decision"] == "HEALTHY_HOLD"
        assert row["selection_tier"] is None
        assert row["active_max_used_pct"] == expected_pct
        assert row["active_is_stale"] is False
        assert row["active_dual_bucket_live"] is True

    # Degraded active readings: NEVER ALL_HEALTHY_IDLE, NEVER HEALTHY_HOLD, quiet exit 1.
    for kind, expected_pct in (("empty", None), ("one", 64.0), ("old", 76.0), ("undated", 76.0)):
        rc, doc, row = _run_kind(kind)
        assert rc == 1, kind
        assert doc["rotate_needed"] is False, kind
        assert doc["all_healthy_idle"] is False, kind
        assert doc["overall_status"] != "ALL_HEALTHY_IDLE", kind
        assert "antigravity" in doc["degraded_providers"], kind
        assert row["decision"] == "DEGRADED_HOLD", kind
        assert row["selection_tier"] is None, kind
        assert row["active_max_used_pct"] == expected_pct, kind
        assert row["active_is_stale"] is True, kind
        assert row["active_dual_bucket_live"] is False, kind

    # Distinctness: empty active reading (None) != measured zero (0.0).
    assert (
        _run_kind("empty")[2]["active_max_used_pct"] != _run_kind("zero")[2]["active_max_used_pct"]
    )

    # Untouched policy boundaries (Hard Boundary #4): +5d future timestamp and 2-decimal rounding.
    rc_fut, doc_fut, row_fut = _run_kind("future")
    assert rc_fut == 1 and row_fut["active_dual_bucket_live"] is True
    assert doc_fut["overall_status"] == "ALL_HEALTHY_IDLE"

    prec = [_run_kind(k) for k in ("lower", "near", "boundary")]
    assert [row["active_max_used_pct"] for _, _, row in prec] == [81.99, 82.0, 82.0]
    assert [doc["rotate_needed"] for _, doc, _ in prec] == [False, True, True]


def _make_live_orca_14308_antigravity_payload(
    *,
    active_3p_wk: int = 86,
    alt1_gem_wk: int = 35,
    alt1_3p_wk: int = 22,
    alt1_subject: str = "google-sub-alt-1",
    remote_subject: str = "google-sub-remote",
) -> dict[str, Any]:
    """Real Mac Orca 1.4.308 / WSL 1.4.304 Antigravity shape (no planType, no extraUsageEnabled)."""
    payload = _make_payload(claude_active=None)
    payload["result"]["antigravity"] = {
        "accounts": [
            {
                "id": "agy-live-1111",
                "email": "live-active@example.invalid",
                "subject": "google-sub-active",
                "authMethod": "oauth",
                "createdAt": NOW_MS - 30 * DAY_MS,
                "updatedAt": NOW_MS - 60_000,
            },
            {
                "id": "agy-live-2222",
                "email": "live-alt1@example.invalid",
                "subject": alt1_subject,
                "authMethod": "oauth",
                "createdAt": NOW_MS - 20 * DAY_MS,
                "updatedAt": NOW_MS - 60_000,
            },
            {
                "id": "agy-live-3333",
                "email": "live-remote@example.invalid",
                "subject": remote_subject,
                "authMethod": "oauth",
                "createdAt": NOW_MS - 10 * DAY_MS,
                "updatedAt": NOW_MS - 60_000,
            },
        ],
        "activeAccountId": "agy-live-1111",
        "selectedAccountId": "agy-live-1111",
    }

    def _live_rl(
        gem_wk: int, gem_5h: int, tp_wk: int, tp_5h: int, reset_days: int
    ) -> dict[str, Any]:
        return {
            "provider": "antigravity",
            "status": "ok",
            "updatedAt": NOW_MS - 5000,
            "session": {"usedPercent": max(gem_5h, tp_5h), "resetsAt": NOW_MS + 3 * HOUR_MS},
            "weekly": {"usedPercent": max(gem_wk, tp_wk), "resetsAt": NOW_MS + reset_days * DAY_MS},
            "buckets": [
                {
                    "id": "gemini-weekly",
                    "group": "Gemini",
                    "name": "Gemini Weekly",
                    "windowMinutes": 10080,
                    "usedPercent": gem_wk,
                    "resetsAt": NOW_MS + reset_days * DAY_MS,
                },
                {
                    "id": "gemini-5h",
                    "group": "Gemini",
                    "name": "Gemini 5h",
                    "windowMinutes": 300,
                    "usedPercent": gem_5h,
                    "resetsAt": NOW_MS + 3 * HOUR_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "name": "Third-Party Weekly",
                    "windowMinutes": 10080,
                    "usedPercent": tp_wk,
                    "resetsAt": NOW_MS + reset_days * DAY_MS,
                },
                {
                    "id": "3p-5h",
                    "group": "Third-Party",
                    "name": "Third-Party 5h",
                    "windowMinutes": 300,
                    "usedPercent": tp_5h,
                    "resetsAt": NOW_MS + 3 * HOUR_MS,
                },
            ],
        }

    active_rl = _live_rl(50, 20, active_3p_wk, 15, 4)
    payload["result"]["rateLimits"]["antigravity"] = active_rl
    payload["result"]["rateLimits"]["antigravityAccounts"] = [
        {
            "accountId": "agy-live-1111",
            "email": "live-active@example.invalid",
            "rateLimits": active_rl,
        },
        {
            "accountId": "agy-live-2222",
            "email": "live-alt1@example.invalid",
            "rateLimits": _live_rl(alt1_gem_wk, 10, alt1_3p_wk, 8, 3),
        },
        {
            "accountId": "agy-live-3333",
            "email": "live-remote@example.invalid",
            "rateLimits": _live_rl(5, 2, 5, 2, 1),
        },
    ]
    return payload


def test_p2_3_strict_paid_eligibility_all_providers_including_antigravity_and_extra_usage() -> None:
    # 1. Live Mac Orca 1.4.308 / WSL 1.4.304 Antigravity payload (NO planType, NO extraUsageEnabled,
    # dual-window 4 buckets with id/group/name/windowMinutes alongside session/weekly, and subject
    # on antigravity.accounts) MUST rotate cleanly without silently excluding real accounts!
    remote_live = _make_remote_payload(
        remote_agy_email="live-remote@example.invalid",
        remote_agy_sub="google-sub-remote",
    )
    p_live = _make_live_orca_14308_antigravity_payload()
    rep_live = mod.evaluate_rotation(p_live, remote_live, now_ms=NOW_MS)
    agy_live = rep_live["providers"]["antigravity"]
    assert rep_live["rotate_needed"] is True
    assert agy_live["decision"] == "ROTATE"
    assert agy_live["selection_tier"] == "tier1_healthy"
    assert agy_live["target_account"] == "agy-live-2222"
    assert agy_live["active_dual_bucket_live"] is True
    assert agy_live["active_dual_weekly_live"] is True
    assert agy_live["active_gemini_max_used_pct"] == 50.0
    assert agy_live["active_3p_max_used_pct"] == 86.0

    # 1b. Merging `subject` from antigravity.accounts catches subject-only collision even when
    # emails differ, AND allows comparable subject-only disjoint rotation.
    p_sub_col = _make_live_orca_14308_antigravity_payload(alt1_subject="google-sub-remote")
    rep_sub_col = mod.evaluate_rotation(p_sub_col, remote_live, now_ms=NOW_MS)
    assert rep_sub_col["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_sub_col["providers"]["antigravity"]["rotate_needed"] is False

    p_sub_only = _make_live_orca_14308_antigravity_payload()
    for acc in p_sub_only["result"]["antigravity"]["accounts"]:
        acc.pop("email", None)
    for row in p_sub_only["result"]["rateLimits"]["antigravityAccounts"]:
        row.pop("email", None)
    remote_sub_only = _make_remote_payload(remote_agy_sub="google-sub-remote")
    remote_sub_only["result"]["antigravity"]["accounts"] = [
        {"id": "rem-agy-uuid", "subject": "google-sub-remote"}
    ]
    rep_sub_ok = mod.evaluate_rotation(p_sub_only, remote_sub_only, now_ms=NOW_MS)
    assert rep_sub_ok["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_sub_ok["providers"]["antigravity"]["target_account"] == "agy-live-2222"

    # 2. Classify Antigravity bucket families via display group/name & windowMinutes even when
    # bucket id is opaque (omitted planType).
    p_disp = _make_live_orca_14308_antigravity_payload()
    p_disp["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
        {
            "id": "slot-a",
            "group": "Gemini",
            "name": "Gemini Pro",
            "windowMinutes": 10080,
            "usedPercent": 22,
            "resetsAt": NOW_MS + 3 * DAY_MS,
        },
        {
            "id": "slot-b",
            "group": "Third Party",
            "name": "Partner Models",
            "windowMinutes": 10080,
            "usedPercent": 18,
            "resetsAt": NOW_MS + 3 * DAY_MS,
        },
    ]
    rep_disp = mod.evaluate_rotation(p_disp, remote_live, now_ms=NOW_MS)
    assert rep_disp["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_disp["providers"]["antigravity"]["target_account"] == "agy-live-2222"

    # 3. Omitted planType on Antigravity WITHOUT valid paid dual-family weekly shape (e.g.
    # session-only 5h buckets, missing 3p, missing gemini) is rejected in BOTH Tier 1 and Tier 2.
    for incomplete_buckets in (
        [
            {
                "id": "gemini-5h",
                "group": "Gemini",
                "windowMinutes": 300,
                "usedPercent": 10,
                "resetsAt": NOW_MS + 3 * HOUR_MS,
            },
            {
                "id": "3p-5h",
                "group": "3p",
                "windowMinutes": 300,
                "usedPercent": 10,
                "resetsAt": NOW_MS + 3 * HOUR_MS,
            },
        ],
        [
            {
                "id": "gemini-weekly",
                "group": "Gemini",
                "windowMinutes": 10080,
                "usedPercent": 10,
                "resetsAt": NOW_MS + 3 * DAY_MS,
            }
        ],
    ):
        p_inc = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
        p_inc["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = (
            incomplete_buckets
        )
        rep_inc = mod.evaluate_rotation(p_inc, remote_live, now_ms=NOW_MS)
        assert rep_inc["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
        assert rep_inc["providers"]["antigravity"]["tier1_eligible_count"] == 0
        assert rep_inc["providers"]["antigravity"]["tier2_escape_count"] == 0

    # 4. Whenever planType IS present on Antigravity, strictly reject free / non-paid / unproven /
    # empty values in BOTH Tier 1 and Tier 2 — EVEN WITH all 4 live buckets!
    for bad_plan in ("free", "free-tier", "legacy-tier", "unproven", "", "unknown", "trial"):
        p = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
        p["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["planType"] = bad_plan
        rep = mod.evaluate_rotation(p, remote_live, now_ms=NOW_MS)
        agy = rep["providers"]["antigravity"]
        assert agy["decision"] == "NO_HEALTHY_ALTERNATE", bad_plan
        assert agy["rotate_needed"] is False, bad_plan
        assert agy["tier1_eligible_count"] == 0, bad_plan
        assert agy["tier2_escape_count"] == 0, bad_plan

    # 5. Reject missing/None/free/unproven/unknown plans on Claude and Codex.
    for bad_plan in ("unknown", "unproven", "trial", "", None, "free"):
        p_cc = _make_payload(claude_active=None, codex_active_wk=100, codex_alt_wk=10)
        p_cc["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["planType"] = (
            bad_plan
        )
        rep_cc = mod.evaluate_rotation(p_cc, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_cc["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE", bad_plan
        assert rep_cc["providers"]["codex"]["tier1_eligible_count"] == 0, bad_plan
        assert rep_cc["providers"]["codex"]["tier2_escape_count"] == 0, bad_plan

    # 6. Verified explicit paid Antigravity plans succeed when extraUsage is absent/False.
    for paid_plan in ("ai_pro", "ai_ultra", "pro", "ultra", "g1-pro-tier"):
        p_ok = _make_payload(
            agy_active_3p_wk=90,
            agy_alt1_plan=paid_plan,
            agy_alt2_plan="free",
            claude_active=None,
        )
        rep_ok = mod.evaluate_rotation(p_ok, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_ok["providers"]["antigravity"]["decision"] == "ROTATE", paid_plan
        assert rep_ok["providers"]["antigravity"]["selection_tier"] == "tier1_healthy", paid_plan
        assert rep_ok["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb", paid_plan

    # 7. $0-card guard: BOTH extraUsage.enabled=True AND extraUsageEnabled=True (on rateLimits or
    # outer account row) hard-reject candidates AND trigger immediate failover when active.
    for extra_mode in ("nested_rl", "flat_rl", "flat_outer"):
        p_extra = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
        alt_entry = p_extra["result"]["rateLimits"]["antigravityAccounts"][1]
        if extra_mode == "nested_rl":
            alt_entry["rateLimits"]["extraUsage"] = {"enabled": True}
        elif extra_mode == "flat_rl":
            alt_entry["rateLimits"]["extraUsageEnabled"] = True
        else:
            alt_entry["extraUsageEnabled"] = True
        rep_extra = mod.evaluate_rotation(p_extra, remote_live, now_ms=NOW_MS)
        assert rep_extra["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE", (
            extra_mode
        )
        assert rep_extra["providers"]["antigravity"]["rotate_needed"] is False, extra_mode

    p_act_extra = _make_live_orca_14308_antigravity_payload(active_3p_wk=20)
    p_act_extra["result"]["rateLimits"]["antigravity"]["extraUsageEnabled"] = True
    rep_act_extra = mod.evaluate_rotation(p_act_extra, remote_live, now_ms=NOW_MS)
    assert rep_act_extra["providers"]["antigravity"]["decision"] == "ROTATE"
    assert "active_extra_usage_enabled" in rep_act_extra["providers"]["antigravity"]["reasons"]
    assert rep_act_extra["providers"]["antigravity"]["target_account"] == "agy-live-2222"


def test_p2_4_invalid_local_acquisition_distinct_from_no_healthy_alternate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    remote_p = tmp_path / "remote.json"
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    # 1. Direct evaluate_rotation on ok:false, empty {}, result not dict, missing provider,
    # malformed accounts -> LOCAL_DATA_INVALID (distinct from NO_HEALTHY_ALTERNATE).
    for invalid_payload in (
        {"ok": False, "error": "auth_failed"},
        {},
        {"ok": True, "result": {}},
        {"ok": True, "result": []},
    ):
        rep = mod.evaluate_rotation(invalid_payload, _make_remote_payload(), now_ms=NOW_MS)
        assert rep["rotate_needed"] is False, invalid_payload
        assert rep["local_ok"] is False, invalid_payload
        assert rep["local_error"] is not None, invalid_payload
        assert rep["overall_status"] == "LOCAL_DATA_INVALID", invalid_payload
        assert rep["all_healthy_idle"] is False, invalid_payload
        for prov in mod.PROVIDERS:
            assert rep["providers"][prov]["decision"] == "LOCAL_DATA_INVALID", invalid_payload
            assert rep["providers"][prov]["selection_tier"] is None, invalid_payload
            assert rep["providers"][prov]["stale_unverified_count"] == 0, invalid_payload

    # Partial malformed local provider (codex accounts not a list) flags codex LOCAL_DATA_INVALID.
    p_bad_cdx = _make_payload(claude_active=None)
    p_bad_cdx["result"]["codex"]["accounts"] = "not-a-list"
    rep_bad_cdx = mod.evaluate_rotation(p_bad_cdx, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_bad_cdx["rotate_needed"] is False
    assert rep_bad_cdx["local_ok"] is False
    assert rep_bad_cdx["overall_status"] == "LOCAL_DATA_INVALID"
    assert rep_bad_cdx["local_invalid_providers"] == ["codex"]
    assert rep_bad_cdx["providers"]["codex"]["decision"] == "LOCAL_DATA_INVALID"
    assert "local_provider_accounts_malformed" in rep_bad_cdx["providers"]["codex"]["reasons"]

    # 2. CLI corrupt JSON and non-object JSON via --local-json -> exit 1, LOCAL_DATA_INVALID.
    for fname, body, expected_err in (
        ("corrupt.json", "{broken-json", "local_json_decode_error"),
        ("array.json", "[]", "local_json_not_object"),
        ("ok_false.json", '{"ok": false}', "local_payload_ok_false"),
    ):
        lp = tmp_path / fname
        lp.write_text(body, encoding="utf-8")
        rc = mod.main(
            ["--local-json", str(lp), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
        )
        assert rc == 1, fname
        out = capsys.readouterr().out
        assert "@" not in out
        doc = json.loads(out)
        assert doc["rotate_needed"] is False, fname
        assert doc["local_ok"] is False, fname
        assert doc["local_error"] == expected_err, fname
        assert doc["overall_status"] == "LOCAL_DATA_INVALID", fname
        assert doc["providers"]["codex"]["decision"] == "LOCAL_DATA_INVALID", fname

    # 3. Live CLI timeout and non-zero exit -> quiet exit 1, LOCAL_DATA_INVALID (no traceback).
    def _raise_timeout(_timeout: int) -> dict[str, Any]:
        raise subprocess.TimeoutExpired(cmd=["orca"], timeout=5)

    monkeypatch.setattr(mod, "_fetch_local_orca", _raise_timeout)
    rc_to = mod.main(
        ["--remote-json", str(remote_p), "--local-timeout", "5", "--now-ms", str(NOW_MS)]
    )
    assert rc_to == 1
    doc_to = json.loads(capsys.readouterr().out)
    assert doc_to["local_ok"] is False
    assert doc_to["local_error"] == "local_cli_timeout_5s"
    assert doc_to["overall_status"] == "LOCAL_DATA_INVALID"

    def _raise_rc(_timeout: int) -> dict[str, Any]:
        raise RuntimeError("local orca account list failed (rc=7)")

    monkeypatch.setattr(mod, "_fetch_local_orca", _raise_rc)
    rc_nz = mod.main(["--remote-json", str(remote_p), "--now-ms", str(NOW_MS)])
    assert rc_nz == 1
    doc_nz = json.loads(capsys.readouterr().out)
    assert doc_nz["local_ok"] is False
    assert doc_nz["local_error"] == "local_cli_rc_7"
    assert doc_nz["overall_status"] == "LOCAL_DATA_INVALID"


def test_precheck_guard_wrapper_end_to_end_controls_and_invalid_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fault_dir = tmp_path / "faults"
    monkeypatch.setenv("ORCA_PRECHECK_FAULT_DIR", str(fault_dir))
    monkeypatch.setenv("PRECHECK_GUARD_NO_NOTIFY", "1")
    env = {
        **os.environ,
        "ORCA_PRECHECK_FAULT_DIR": str(fault_dir),
        "PRECHECK_GUARD_NO_NOTIFY": "1",
    }

    remote_p = tmp_path / "remote.json"
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    def _run_guarded(
        name: str, local_p: Path, remote_flag: str = "--remote-json", pretty: bool = False
    ) -> tuple[int, dict[str, Any]]:
        cmd = [
            sys.executable,
            str(REPO_ROOT / "scripts" / "precheck_guard.py"),
            name,
            "--",
            sys.executable,
            str(PRECHECK_SCRIPT),
            "--local-json",
            str(local_p),
            remote_flag,
            str(remote_p),
            "--now-ms",
            str(NOW_MS),
        ]
        if pretty:
            cmd.append("--pretty")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        assert "@" not in proc.stdout
        assert not (fault_dir / f"precheck-fault-{name}.json").exists(), proc.stderr
        return proc.returncode, json.loads(proc.stdout)

    # 1. Tier 1 rotation (--remote-json, --pretty) -> exit 0.
    t1_p = tmp_path / "t1.json"
    t1_p.write_text(
        json.dumps(_make_payload(agy_active_3p_wk=88, claude_active=None)), encoding="utf-8"
    )
    rc1, d1 = _run_guarded("rot-t1", t1_p, "--remote-json", pretty=True)
    assert rc1 == 0
    assert d1["providers"]["antigravity"]["selection_tier"] == "tier1_healthy"
    assert d1["rotations"][0]["selection_tier"] == "tier1_healthy"

    # 2. Tier 2 escape rotation (--wsl-json, compact) -> exit 0.
    t2_p = tmp_path / "t2.json"
    t2_p.write_text(
        json.dumps(
            _make_payload(
                agy_active_3p_wk=100, agy_alt1_wk=90, agy_alt1_3p_wk=40, claude_active=None
            )
        ),
        encoding="utf-8",
    )
    rc2, d2 = _run_guarded("rot-t2", t2_p, "--wsl-json", pretty=False)
    assert rc2 == 0
    assert d2["providers"]["antigravity"]["selection_tier"] == "tier2_exhaustion_escape"
    assert d2["rotations"][0]["selection_tier"] == "tier2_exhaustion_escape"

    # 3. Healthy measured zero idle -> exit 1, ALL_HEALTHY_IDLE.
    z_p = tmp_path / "zero.json"
    z_p.write_text(
        json.dumps(
            _make_payload(
                agy_active_3p_wk=0,
                agy_active_gem_wk=0,
                claude_active=None,
                claude_sys_wk=0,
                claude_sys_5h=0,
                codex_active_wk=0,
            )
        ),
        encoding="utf-8",
    )
    rcz, dz = _run_guarded("rot-zero", z_p, "--remote-json")
    assert rcz == 1
    assert dz["overall_status"] == "ALL_HEALTHY_IDLE"
    assert dz["all_healthy_idle"] is True

    # 4. 30h stale-unverified Codex active -> exit 1, DEGRADED_HOLD, stale_unverified_count >= 1.
    su = _make_payload(claude_active=None, codex_active_wk=20, codex_alt_wk=90)
    su["result"]["rateLimits"]["codex"] = {
        "provider": "codex",
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 30 * HOUR_MS,
        "session": {"usedPercent": 100, "resetsAt": NOW_MS - 25 * HOUR_MS},
        "weekly": {"usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
        "extraUsage": {"enabled": False},
    }
    su_p = tmp_path / "su.json"
    su_p.write_text(json.dumps(su), encoding="utf-8")
    rcsu, dsu = _run_guarded("rot-su", su_p, "--wsl-json")
    assert rcsu == 1
    assert dsu["overall_status"] == "DEGRADED_HOLD"
    assert dsu["providers"]["codex"]["stale_unverified_count"] == 1

    # 5. Corrupt local JSON -> exit 1, LOCAL_DATA_INVALID, zero crash fault file.
    bad_p = tmp_path / "bad-local.json"
    bad_p.write_text("{not-json", encoding="utf-8")
    rcb, db = _run_guarded("rot-bad", bad_p, "--remote-json")
    assert rcb == 1
    assert db["overall_status"] == "LOCAL_DATA_INVALID"
    assert db["local_ok"] is False

    # 6. Live Mac Orca 1.4.308 omitted-planType 4-bucket Antigravity payload via guarded CLI.
    live_remote_p = tmp_path / "live-remote.json"
    live_remote_p.write_text(
        json.dumps(
            _make_remote_payload(
                remote_agy_email="live-remote@example.invalid",
                remote_agy_sub="google-sub-remote",
            )
        ),
        encoding="utf-8",
    )
    live_local_p = tmp_path / "live-local.json"
    live_local_p.write_text(
        json.dumps(_make_live_orca_14308_antigravity_payload()), encoding="utf-8"
    )
    live_cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "precheck_guard.py"),
        "rot-live-agy",
        "--",
        sys.executable,
        str(PRECHECK_SCRIPT),
        "--local-json",
        str(live_local_p),
        "--remote-json",
        str(live_remote_p),
        "--now-ms",
        str(NOW_MS),
        "--pretty",
    ]
    live_proc = subprocess.run(live_cmd, env=env, capture_output=True, text=True, check=False)
    assert live_proc.returncode == 0, live_proc.stderr
    assert "@" not in live_proc.stdout
    assert not (fault_dir / "precheck-fault-rot-live-agy.json").exists()
    live_doc = json.loads(live_proc.stdout)
    assert live_doc["providers"]["antigravity"]["decision"] == "ROTATE"
    assert live_doc["providers"]["antigravity"]["selection_tier"] == "tier1_healthy"
    assert live_doc["providers"]["antigravity"]["target_account"] == "agy-live-2222"

    # Verify in-process precheck_guard helper import stays used cleanly and NB-1 note is documented.
    assert precheck_guard.DEFAULT_LIMIT > 0
    assert mod.__doc__ is not None
    assert "identity capture time" in mod.__doc__.lower()


# --- Item 472 R2 regressions (Sentinel 956 R2: P1-1..P1-3, P2-1..P2-4, NB-1, ASTRA 1/2/3) ---


def test_r2_p1_1_wrong_join_blocked_across_all_three_providers() -> None:
    # Active has ONLY explicit ID (no identity hashes) while currentAccount carries a DIFFERENT
    # explicit ID and a disjoint email -> NEVER merge currentAccount onto active!
    # 1. Antigravity
    p_agy = _make_payload(agy_active_3p_wk=90, claude_active=None)
    p_agy["result"]["antigravity"]["accounts"][0] = {"id": "agy-1111-aaaa"}
    p_agy["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
    p_agy["result"]["antigravity"]["currentAccount"] = {
        "id": "agy-other-9999",
        "email": "other-disjoint@example.invalid",
    }
    rep_agy = mod.evaluate_rotation(p_agy, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_agy["rotate_needed"] is False
    agy = rep_agy["providers"]["antigravity"]
    assert agy["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy["rotate_needed"] is False
    assert agy["target_account"] is None

    # 2. Claude
    p_cla = _make_payload(
        claude_active="cla-1111-aaaa",
        claude_active_wk=90,
        claude_active_secondary=90,
    )
    p_cla["result"]["claude"]["accounts"][0] = {"id": "cla-1111-aaaa"}
    p_cla["result"]["claude"]["currentAccount"] = {
        "id": "cla-other-9999",
        "email": "other-cla@example.invalid",
        "organizationUuid": "org-other-cla",
    }
    rep_cla = mod.evaluate_rotation(p_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cla["rotate_needed"] is False
    cla = rep_cla["providers"]["claude"]
    assert cla["decision"] == "PEER_UNVERIFIED_HOLD"
    assert cla["rotate_needed"] is False
    assert cla["target_account"] is None

    # 3. Codex
    p_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=10)
    p_cdx["result"]["codex"]["accounts"][0] = {
        "id": "cdx-1111-aaaa",
        "workspaceLabel": "Personal (Pro)",
    }
    p_cdx["result"]["codex"]["currentAccount"] = {
        "id": "cdx-other-9999",
        "email": "other-cdx@example.invalid",
        "providerAccountId": "prov-other-cdx",
    }
    rep_cdx = mod.evaluate_rotation(p_cdx, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cdx["rotate_needed"] is False
    cdx = rep_cdx["providers"]["codex"]
    assert cdx["decision"] == "PEER_UNVERIFIED_HOLD"
    assert cdx["rotate_needed"] is False
    assert cdx["target_account"] is None


def test_r2_p1_1_peer_partial_independent_per_peer_comparison_and_positive_control() -> None:
    # Peer splits identity types across separate peer rows: one row has email-only and another
    # row has subject-only. Candidate with subject-only MUST NOT pass via cross-row pooling!
    p_cand_sub_only = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    p_cand_sub_only["result"]["antigravity"]["accounts"][1] = {
        "id": "agy-2222-bbbb",
        "subject": "sub-alt-1",
    }
    p_cand_sub_only["result"]["rateLimits"]["antigravityAccounts"][1].pop("email", None)

    # Variant A: peer splits email-only (selectedAccountId) vs subject-only (activeAccountId).
    remote_split_ids = _make_remote_payload()
    remote_split_ids["result"]["antigravity"] = {
        "accounts": [
            {"id": "rem-agy-email-only", "email": "remote-agy@example.invalid"},
            {"id": "rem-agy-sub-only", "subject": "sub-remote-agy"},
        ],
        "selectedAccountId": "rem-agy-email-only",
        "activeAccountId": "rem-agy-sub-only",
    }
    rep_a = mod.evaluate_rotation(p_cand_sub_only, remote_split_ids, now_ms=NOW_MS)
    assert rep_a["rotate_needed"] is False
    assert rep_a["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_a["providers"]["antigravity"]["target_account"] is None

    # Variant B: peer active row has email-only and unbound currentAccount has subject-only.
    remote_split_cur = _make_remote_payload()
    remote_split_cur["result"]["antigravity"] = {
        "accounts": [{"id": "rem-agy-uuid", "email": "remote-agy@example.invalid"}],
        "activeAccountId": "rem-agy-uuid",
        "selectedAccountId": "rem-agy-uuid",
        "currentAccount": {"subject": "sub-remote-agy"},
    }
    rep_b = mod.evaluate_rotation(p_cand_sub_only, remote_split_cur, now_ms=NOW_MS)
    assert rep_b["rotate_needed"] is False
    assert rep_b["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_b["providers"]["antigravity"]["target_account"] is None

    # Positive control: when candidate carries BOTH comparable disjoint email & subject against
    # every asserted unbound peer record, rotation succeeds cleanly.
    p_cand_both = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    rep_pos = mod.evaluate_rotation(p_cand_both, remote_split_cur, now_ms=NOW_MS)
    assert rep_pos["rotate_needed"] is True
    assert rep_pos["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_pos["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"


def test_r2_p1_1_conflicts_select_current_no_active_current_and_collision_preservation() -> None:
    # 1. conflictingSpare: spare has incompatible same-type emails across accounts[] and quota row.
    p_cs = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    p_cs["result"]["rateLimits"]["antigravityAccounts"][1]["email"] = (
        "different-alt-one@example.invalid"
    )
    rep_cs = mod.evaluate_rotation(p_cs, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cs["rotate_needed"] is False
    agy_cs = rep_cs["providers"]["antigravity"]
    assert agy_cs["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_cs["target_account"] is None
    assert "candidate_identity_conflict" in agy_cs["reasons"]

    # 2. conflictingActive: active has incompatible same-type emails across joined records.
    p_ca = _make_payload(agy_active_3p_wk=90, claude_active=None)
    p_ca["result"]["rateLimits"]["antigravityAccounts"][0]["email"] = (
        "contradictory-active@example.invalid"
    )
    rep_ca = mod.evaluate_rotation(p_ca, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_ca["rotate_needed"] is False
    agy_ca = rep_ca["providers"]["antigravity"]
    assert agy_ca["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_ca["target_account"] is None
    assert "active_identity_conflict" in agy_ca["reasons"]

    # 3. conflictingPeer: peer active has incompatible same-type emails across joined records.
    remote_cp = _make_remote_payload()
    remote_cp["result"]["rateLimits"] = {
        "antigravity": {"email": "different-remote@example.invalid"}
    }
    rep_cp = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=90, claude_active=None), remote_cp, now_ms=NOW_MS
    )
    assert rep_cp["rotate_needed"] is False
    agy_cp = rep_cp["providers"]["antigravity"]
    assert agy_cp["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_cp["peer_verified"] is False
    assert agy_cp["target_account"] is None
    assert "remote_peer_identity_conflict" in agy_cp["reasons"]

    # 4. twoConflicts: BOTH active and peer have incompatible same-type emails, AND one collides
    # with peer -> MUST fail closed while preserving collision & conflict evidence!
    p_tc = _make_payload(agy_active_3p_wk=90, claude_active=None)
    p_tc["result"]["rateLimits"]["antigravityAccounts"][0]["email"] = "remote-agy@example.invalid"
    rep_tc = mod.evaluate_rotation(p_tc, remote_cp, now_ms=NOW_MS)
    assert rep_tc["rotate_needed"] is False
    agy_tc = rep_tc["providers"]["antigravity"]
    assert agy_tc["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_tc["target_account"] is None
    assert agy_tc["active_remote_collision"] is True
    assert "remote_active_pool_collision" in agy_tc["reasons"]
    assert "remote_peer_identity_conflict" in agy_tc["reasons"]
    assert "active_identity_conflict" in agy_tc["reasons"]

    # 5. selectCurrent: activeAccountId conflicts with currentAccount.id (or selectedAccountId)
    # where the second ID is a low-usage account in accounts[] -> MUST exclude EVERY plausible
    # active target ID and hold PEER_UNVERIFIED_HOLD (NEVER select currentAccount!).
    p_sc = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    p_sc["result"]["antigravity"]["currentAccount"] = {
        "id": "agy-2222-bbbb",
        "email": "alt-one@example.invalid",
    }
    rep_sc = mod.evaluate_rotation(p_sc, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_sc["rotate_needed"] is False
    agy_sc = rep_sc["providers"]["antigravity"]
    assert agy_sc["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_sc["target_account"] is None
    assert agy_sc["tier1_eligible_count"] == 0
    assert "active_target_conflict" in agy_sc["reasons"]

    # Also test selectedAccountId != activeAccountId on Antigravity (selectCurrent variant).
    p_sc2 = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
    p_sc2["result"]["antigravity"]["selectedAccountId"] = "agy-1111-aaaa"
    p_sc2["result"]["antigravity"]["activeAccountId"] = "agy-2222-bbbb"
    rep_sc2 = mod.evaluate_rotation(p_sc2, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_sc2["rotate_needed"] is False
    agy_sc2 = rep_sc2["providers"]["antigravity"]
    assert agy_sc2["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_sc2["target_account"] is None
    assert agy_sc2["tier1_eligible_count"] == 0
    assert "active_target_conflict" in agy_sc2["reasons"]

    # 6. noActiveCurrent: activeAccountId/selectedAccountId are None yet currentAccount is present
    # -> NEVER rotate as clean no_active_account, exclude currentAccount id, preserve collisions!
    p_nac = _make_payload(agy_active=None, claude_active=None)
    p_nac["result"]["antigravity"]["currentAccount"] = {
        "id": "agy-2222-bbbb",
        "email": "remote-agy@example.invalid",
    }
    rep_nac = mod.evaluate_rotation(p_nac, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_nac["rotate_needed"] is False
    agy_nac = rep_nac["providers"]["antigravity"]
    assert agy_nac["decision"] == "PEER_UNVERIFIED_HOLD"
    assert agy_nac["target_account"] is None
    assert agy_nac["active_remote_collision"] is True
    assert "remote_active_pool_collision" in agy_nac["reasons"]
    assert "active_target_conflict" in agy_nac["reasons"]

    # 7. Positive control: matching consistent active/selected/currentAccount IDs rotate cleanly.
    p_pos = _make_payload(agy_active_3p_wk=90, claude_active=None)
    p_pos["result"]["antigravity"]["currentAccount"] = {
        "id": "agy-1111-aaaa",
        "email": "mac-only@example.invalid",
    }
    rep_pos = mod.evaluate_rotation(p_pos, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_pos["rotate_needed"] is True
    assert rep_pos["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_pos["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"


def test_r2_p1_2_system_target_explicit_binding_auth_and_sysorg_alignment() -> None:
    # 1. noIdSystem (Claude & Codex): inactive quota row missing accountId alongside
    # systemDefault.hasAuth=false MUST NOT bind to "system" or select "system".
    p_noid_cla = _make_payload(claude_active="cla-1111-aaaa")
    p_noid_cla["result"]["claude"].pop("systemDefaultEmail", None)
    p_noid_cla["result"]["claude"].pop("systemDefaultOrganizationUuid", None)
    p_noid_cla["result"]["claude"]["systemDefault"] = {"hasAuth": False}
    p_noid_cla["result"]["rateLimits"]["inactiveClaudeAccounts"] = [
        {
            "email": "orphan-cla@example.invalid",
            "organizationUuid": "org-orphan-cla",
            "rateLimits": {
                "status": "ok",
                "planType": "max_20x",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 3 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    ]
    rep_noid_cla = mod.evaluate_rotation(p_noid_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_noid_cla["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_noid_cla["providers"]["claude"]["rotate_needed"] is False
    assert rep_noid_cla["providers"]["claude"]["target_account"] is None

    p_noid_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=100)
    p_noid_cdx["result"]["codex"]["systemDefault"] = {"hasAuth": False}
    p_noid_cdx["result"]["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "email": "orphan-cdx@example.invalid",
            "providerAccountId": "prov-orphan-cdx",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 2 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    )
    rep_noid_cdx = mod.evaluate_rotation(p_noid_cdx, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_noid_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_noid_cdx["providers"]["codex"]["rotate_needed"] is False
    assert rep_noid_cdx["providers"]["codex"]["target_account"] is None

    # 2. systemFalse: explicit systemDefault.hasAuth=false MUST NEVER be selectable as "system"
    # even when explicit claude-system-default / codex-system-default quota rows exist!
    p_sf_cla = _make_payload(claude_active="cla-1111-aaaa")
    p_sf_cla["result"]["claude"]["systemDefault"] = {"hasAuth": False}
    rep_sf_cla = mod.evaluate_rotation(p_sf_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_sf_cla["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_sf_cla["providers"]["claude"]["rotate_needed"] is False
    assert rep_sf_cla["providers"]["claude"]["target_account"] is None

    p_sf_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=100)
    p_sf_cdx["result"]["codex"]["systemDefault"] = {
        "hasAuth": False,
        "email": "sys-cdx@example.invalid",
        "providerAccountId": "prov-sys-cdx",
    }
    p_sf_cdx["result"]["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "accountId": "codex-system-default",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 2 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    )
    rep_sf_cdx = mod.evaluate_rotation(p_sf_cdx, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_sf_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_sf_cdx["providers"]["codex"]["rotate_needed"] is False
    assert rep_sf_cdx["providers"]["codex"]["target_account"] is None

    # 3. sysOrg: matching peer organizationUuid via systemDefaultOrganizationUuid MUST block
    # BOTH Claude AND Codex!
    p_org_cla = _make_payload(claude_active="cla-1111-aaaa")
    p_org_cla["result"]["claude"]["systemDefault"] = {"hasAuth": True}
    p_org_cla["result"]["claude"]["systemDefaultOrganizationUuid"] = "org-shared-1"
    rep_org_cla = mod.evaluate_rotation(p_org_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_org_cla["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_org_cla["providers"]["claude"]["rotate_needed"] is False

    remote_cdx_org = _make_remote_payload()
    remote_cdx_org["result"]["codex"]["accounts"][0]["organizationUuid"] = "org-shared-cdx"
    p_org_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=100)
    p_org_cdx["result"]["codex"]["systemDefault"] = {
        "hasAuth": True,
        "email": "sys-cdx-disjoint@example.invalid",
        "providerAccountId": "prov-sys-cdx",
    }
    p_org_cdx["result"]["codex"]["systemDefaultOrganizationUuid"] = "org-shared-cdx"
    p_org_cdx["result"]["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "accountId": "codex-system-default",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 2 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    )
    rep_org_cdx = mod.evaluate_rotation(p_org_cdx, remote_cdx_org, now_ms=NOW_MS)
    assert rep_org_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_org_cdx["providers"]["codex"]["rotate_needed"] is False
    assert rep_org_cdx["providers"]["codex"]["target_account"] is None

    # 3b. Colliding/matching system target (email matches remote or local active) is blocked.
    p_col_sys = _make_payload(claude_active="cla-1111-aaaa")
    p_col_sys["result"]["claude"]["systemDefault"] = {"hasAuth": True}
    p_col_sys["result"]["claude"]["systemDefaultEmail"] = "shared-pool@example.invalid"
    rep_col_sys = mod.evaluate_rotation(p_col_sys, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_col_sys["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_col_sys["providers"]["claude"]["rotate_needed"] is False

    # 4. Genuine authenticated disjoint "system" positive controls on BOTH Claude and Codex.
    p_pos_cdx = _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=100)
    p_pos_cdx["result"]["codex"]["systemDefault"] = {
        "hasAuth": True,
        "email": "sys-cdx-disjoint@example.invalid",
        "providerAccountId": "prov-sys-cdx",
    }
    p_pos_cdx["result"]["codex"]["systemDefaultOrganizationUuid"] = "org-sys-cdx-disjoint"
    p_pos_cdx["result"]["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "accountId": "codex-system-default",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 5, "resetsAt": NOW_MS + 2 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    )
    rep_pos_cdx = mod.evaluate_rotation(p_pos_cdx, remote_cdx_org, now_ms=NOW_MS)
    assert rep_pos_cdx["providers"]["codex"]["decision"] == "ROTATE"
    assert rep_pos_cdx["providers"]["codex"]["target_account"] == "system"

    p_pos_cla = _make_payload(claude_active="cla-1111-aaaa")
    p_pos_cla["result"]["claude"]["systemDefault"] = {"hasAuth": True}
    rep_pos_cla = mod.evaluate_rotation(p_pos_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_pos_cla["providers"]["claude"]["decision"] == "ROTATE"
    assert rep_pos_cla["providers"]["claude"]["target_account"] == "system"


def test_r2_p1_3_past_no_date_elapsed_unconfirmed_and_astra_item3() -> None:
    # 1. pastNoDate across ALL 3 providers: fresh 100% active + 90% alternate whose resets passed
    # 1h earlier with NO updatedAt -> MUST be rejected from BOTH Tier 1 and Tier 2!
    # Antigravity:
    p_pnd_agy = _make_payload(agy_active_3p_wk=100, agy_alt2_wk=100, claude_active=None)
    rl_alt1 = p_pnd_agy["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]
    rl_alt1.pop("updatedAt", None)
    rl_alt1["buckets"] = [
        {"id": "gemini-weekly", "usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS},
        {"id": "3p-weekly", "usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS},
    ]
    rep_pnd_agy = mod.evaluate_rotation(p_pnd_agy, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_pnd_agy["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_pnd_agy["providers"]["antigravity"]["rotate_needed"] is False
    assert rep_pnd_agy["providers"]["antigravity"]["tier1_eligible_count"] == 0
    assert rep_pnd_agy["providers"]["antigravity"]["tier2_escape_count"] == 0

    # Claude:
    p_pnd_cla = _make_payload(claude_active="cla-1111-aaaa", claude_active_wk=100)
    rl_cla_sys = p_pnd_cla["result"]["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"]
    rl_cla_sys.pop("updatedAt", None)
    rl_cla_sys["session"] = {"usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS}
    rl_cla_sys["weekly"] = {"usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS}
    rep_pnd_cla = mod.evaluate_rotation(p_pnd_cla, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_pnd_cla["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_pnd_cla["providers"]["claude"]["rotate_needed"] is False
    assert rep_pnd_cla["providers"]["claude"]["tier1_eligible_count"] == 0
    assert rep_pnd_cla["providers"]["claude"]["tier2_escape_count"] == 0

    # Codex:
    p_pnd_cdx = _make_payload(claude_active=None, codex_active_wk=100)
    rl_cdx_alt = p_pnd_cdx["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]
    rl_cdx_alt.pop("updatedAt", None)
    rl_cdx_alt["weekly"] = {"usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS}
    rep_pnd_cdx = mod.evaluate_rotation(p_pnd_cdx, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_pnd_cdx["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_pnd_cdx["providers"]["codex"]["rotate_needed"] is False
    assert rep_pnd_cdx["providers"]["codex"]["tier1_eligible_count"] == 0
    assert rep_pnd_cdx["providers"]["codex"]["tier2_escape_count"] == 0

    # 2. Observation N-20s with reset N-10s (elapsed_unconfirmed -> raw 76.0 preserved, distinct
    # from measured zero, DEGRADED_HOLD, all_healthy_idle=False) vs reset N-30s (confirming
    # post-reset sample -> measured 76.0, HEALTHY_HOLD, all_healthy_idle=True).
    p_elap = _make_payload(claude_active=None)
    for d in (
        p_elap["result"]["rateLimits"]["antigravity"],
        p_elap["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"],
    ):
        d["updatedAt"] = NOW_MS - 20_000
        d["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": "3p-weekly", "usedPercent": 76, "resetsAt": NOW_MS - 10_000},
        ]
    rep_elap = mod.evaluate_rotation(p_elap, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_elap["rotate_needed"] is False
    assert rep_elap["all_healthy_idle"] is False
    assert rep_elap["overall_status"] == "DEGRADED_HOLD"
    agy_elap = rep_elap["providers"]["antigravity"]
    assert agy_elap["decision"] == "DEGRADED_HOLD"
    assert agy_elap["active_max_used_pct"] == 76.0
    assert agy_elap["active_buckets_fresh"] is False
    assert agy_elap["active_has_elapsed_unconfirmed"] is True
    assert agy_elap["active_bucket_provenance"]["3p-weekly"] == "elapsed_unconfirmed"
    assert agy_elap["active_bucket_provenance"]["gemini-weekly"] == "measured"

    p_post = _make_payload(claude_active=None)
    for d in (
        p_post["result"]["rateLimits"]["antigravity"],
        p_post["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"],
    ):
        d["updatedAt"] = NOW_MS - 20_000
        d["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": "3p-weekly", "usedPercent": 76, "resetsAt": NOW_MS - 30_000},
        ]
    rep_post = mod.evaluate_rotation(p_post, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_post["rotate_needed"] is False
    assert rep_post["all_healthy_idle"] is True
    assert rep_post["overall_status"] == "ALL_HEALTHY_IDLE"
    agy_post = rep_post["providers"]["antigravity"]
    assert agy_post["decision"] == "HEALTHY_HOLD"
    assert agy_post["active_max_used_pct"] == 76.0
    assert agy_post["active_has_elapsed_unconfirmed"] is False
    assert agy_post["active_bucket_provenance"]["3p-weekly"] == "measured"

    # 2b. Future reset and genuine measured zero (0.0 fresh, future reset) stay measured/healthy.
    p_zero = _make_payload(
        agy_active_3p_wk=0,
        agy_active_gem_wk=0,
        claude_active=None,
        claude_sys_wk=0,
        claude_sys_5h=0,
        codex_active_wk=0,
    )
    rep_zero = mod.evaluate_rotation(p_zero, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_zero["all_healthy_idle"] is True
    assert rep_zero["overall_status"] == "ALL_HEALTHY_IDLE"
    assert rep_zero["providers"]["antigravity"]["active_max_used_pct"] == 0.0
    assert rep_zero["providers"]["antigravity"]["active_bucket_provenance"]["3p-weekly"] == (
        "measured"
    )
    assert (
        agy_elap["active_max_used_pct"]
        != rep_zero["providers"]["antigravity"]["active_max_used_pct"]
    )

    # 3. ASTRA item 3: 4-window Orca 1.4.308 cached 100% elapsed spare (updatedAt N-2h,
    # resetsAt N-1h) MUST NOT become selectable Tier-1 0.0 and MUST be rejected from Tier 1 & 2!
    remote_live = _make_remote_payload(
        remote_agy_email="live-remote@example.invalid",
        remote_agy_sub="google-sub-remote",
    )
    p_a3 = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
    alt_rl = p_a3["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]
    alt_rl["updatedAt"] = NOW_MS - 2 * HOUR_MS
    alt_rl["session"] = {"usedPercent": 100, "resetsAt": NOW_MS - HOUR_MS}
    alt_rl["weekly"] = {"usedPercent": 100, "resetsAt": NOW_MS - HOUR_MS}
    for b in alt_rl["buckets"]:
        b["usedPercent"] = 100
        b["resetsAt"] = NOW_MS - HOUR_MS
    rep_a3 = mod.evaluate_rotation(p_a3, remote_live, now_ms=NOW_MS)
    agy_a3 = rep_a3["providers"]["antigravity"]
    assert agy_a3["decision"] == "NO_HEALTHY_ALTERNATE"
    assert agy_a3["rotate_needed"] is False
    assert agy_a3["tier1_eligible_count"] == 0
    assert agy_a3["tier2_escape_count"] == 0

    # 4. Positive control: verified measured-spare Tier-2 hard-trigger escape still succeeds.
    p_t2_ok = _make_live_orca_14308_antigravity_payload(
        active_3p_wk=100, alt1_gem_wk=90, alt1_3p_wk=85
    )
    rep_t2_ok = mod.evaluate_rotation(p_t2_ok, remote_live, now_ms=NOW_MS)
    assert rep_t2_ok["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_t2_ok["providers"]["antigravity"]["selection_tier"] == "tier2_exhaustion_escape"
    assert rep_t2_ok["providers"]["antigravity"]["target_account"] == "agy-live-2222"


def test_r2_p2_1_strict_antigravity_no_plan_family_and_weekly_validation() -> None:
    remote_live = _make_remote_payload(
        remote_agy_email="live-remote@example.invalid",
        remote_agy_sub="google-sub-remote",
    )
    # Reject 2880-minute "weekly", contradictory 300-minute "weekly", misleading substrings,
    # contradictory family metadata, and unknown family buckets on omitted-planType Antigravity.
    bad_bucket_sets: list[tuple[str, list[dict[str, Any]]]] = [
        (
            "2880m_window",
            [
                {
                    "id": "gemini-weekly",
                    "group": "Gemini",
                    "windowMinutes": 2880,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 2 * DAY_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 2880,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 2 * DAY_MS,
                },
            ],
        ),
        (
            "contradictory_300m_weekly",
            [
                {
                    "id": "gemini-weekly",
                    "group": "Gemini",
                    "name": "Gemini Weekly",
                    "windowMinutes": 300,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * HOUR_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "name": "Third-Party Weekly",
                    "windowMinutes": 300,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * HOUR_MS,
                },
            ],
        ),
        (
            "misleading_substrings",
            [
                {"id": "mygemini-weekend", "usedPercent": 10, "resetsAt": NOW_MS + DAY_MS},
                {"id": "3phase-biweekly", "usedPercent": 10, "resetsAt": NOW_MS + DAY_MS},
            ],
        ),
        (
            "contradictory_family_meta",
            [
                {
                    "id": "gemini-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
            ],
        ),
        (
            "unknown_family_bucket",
            [
                {
                    "id": "gemini-weekly",
                    "group": "Gemini",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "mystery-weekly",
                    "group": "Other",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
            ],
        ),
    ]
    for label, buckets in bad_bucket_sets:
        p = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
        p["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = buckets
        rep = mod.evaluate_rotation(p, remote_live, now_ms=NOW_MS)
        agy = rep["providers"]["antigravity"]
        assert agy["decision"] == "NO_HEALTHY_ALTERNATE", label
        assert agy["rotate_needed"] is False, label
        assert agy["tier1_eligible_count"] == 0, label
        assert agy["tier2_escape_count"] == 0, label

    # Genuine Orca 1.4.308 shape (gemini-weekly 10080, gemini-5h 300, 3p-weekly 10080, 3p-5h 300)
    # stays accepted cleanly.
    rep_ok = mod.evaluate_rotation(
        _make_live_orca_14308_antigravity_payload(), remote_live, now_ms=NOW_MS
    )
    assert rep_ok["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_ok["providers"]["antigravity"]["target_account"] == "agy-live-2222"


def test_r2_p2_2_stale_soft_signal_guard_old_trigger_no_reset_and_active_old_trigger() -> None:
    # 1. oldTriggerNoReset: 96h-old 82% (and 100%) active with NO resetsAt -> DEGRADED_HOLD.
    for used in (82, 100):
        p_no_reset = _make_payload(claude_active=None, codex_alt_wk=10)
        p_no_reset["result"]["rateLimits"]["codex"] = {
            "provider": "codex",
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - 96 * HOUR_MS,
            "weekly": {"usedPercent": used},
            "extraUsage": {"enabled": False},
        }
        rep_nr = mod.evaluate_rotation(p_no_reset, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_nr["rotate_needed"] is False, used
        assert rep_nr["all_healthy_idle"] is False, used
        assert rep_nr["providers"]["codex"]["decision"] == "DEGRADED_HOLD", used
        assert rep_nr["providers"]["codex"]["target_account"] is None, used

    # 2. activeOldTrigger: 96h-old 82% / 90% soft reading WITH future resetsAt -> DEGRADED_HOLD.
    for used in (82, 90):
        p_old = _make_payload(claude_active=None, codex_alt_wk=10)
        p_old["result"]["rateLimits"]["codex"] = {
            "provider": "codex",
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - 96 * HOUR_MS,
            "weekly": {"usedPercent": used, "resetsAt": NOW_MS + 3 * DAY_MS},
            "extraUsage": {"enabled": False},
        }
        rep_old = mod.evaluate_rotation(p_old, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_old["rotate_needed"] is False, used
        assert rep_old["all_healthy_idle"] is False, used
        assert rep_old["providers"]["codex"]["decision"] == "DEGRADED_HOLD", used
        assert rep_old["providers"]["codex"]["target_account"] is None, used

    # 3. Positive control: fresh 82% active still triggers rotation cleanly.
    rep_fresh = mod.evaluate_rotation(
        _make_payload(claude_active=None, codex_active_wk=82, codex_alt_wk=10),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert rep_fresh["rotate_needed"] is True
    assert rep_fresh["providers"]["codex"]["decision"] == "ROTATE"
    assert rep_fresh["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"


def test_r2_p2_3_strict_ok_and_active_id_validation_local_and_peer() -> None:
    # 1. Reject non-boolean ok values on BOTH local and peer payloads.
    for bad_ok in ("false", "true", 0, 1, [], None):
        p_local = _make_payload(agy_active_3p_wk=90, claude_active=None)
        p_local["ok"] = bad_ok
        rep_l = mod.evaluate_rotation(p_local, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_l["rotate_needed"] is False, bad_ok
        assert rep_l["local_ok"] is False, bad_ok
        assert rep_l["overall_status"] == "LOCAL_DATA_INVALID", bad_ok

        p_remote = _make_remote_payload()
        p_remote["ok"] = bad_ok
        rep_r = mod.evaluate_rotation(
            _make_payload(agy_active_3p_wk=90, claude_active=None), p_remote, now_ms=NOW_MS
        )
        assert rep_r["rotate_needed"] is False, bad_ok
        assert rep_r["overall_status"] == "PEER_UNVERIFIED_HOLD", bad_ok
        for prov in mod.PROVIDERS:
            assert rep_r["providers"][prov]["peer_verified"] is False, (bad_ok, prov)

    # 2. Reject malformed activeAccountId / selectedAccountId on BOTH local and peer payloads.
    for bad_id in (["agy-1111-aaaa"], 123, "", "   ", True, {"id": "x"}):
        p_l_id = _make_payload(agy_active_3p_wk=90, claude_active=None)
        p_l_id["result"]["antigravity"]["activeAccountId"] = bad_id
        rep_lid = mod.evaluate_rotation(p_l_id, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_lid["rotate_needed"] is False, bad_id
        assert rep_lid["providers"]["antigravity"]["decision"] == "LOCAL_DATA_INVALID", bad_id

        p_r_id = _make_remote_payload()
        p_r_id["result"]["codex"]["activeAccountId"] = bad_id
        rep_rid = mod.evaluate_rotation(
            _make_payload(claude_active=None, codex_active_wk=90, codex_alt_wk=10),
            p_r_id,
            now_ms=NOW_MS,
        )
        assert rep_rid["rotate_needed"] is False, bad_id
        assert rep_rid["providers"]["codex"]["peer_verified"] is False, bad_id
        assert rep_rid["providers"]["codex"]["decision"] == "PEER_UNVERIFIED_HOLD", bad_id

    # 3. Retain bare valid payloads (valid boolean ok=True AND omitted ok on local and peer).
    bare_local = _make_payload(agy_active_3p_wk=90, claude_active=None)["result"]
    bare_remote = _make_remote_payload()["result"]
    rep_bare = mod.evaluate_rotation(bare_local, bare_remote, now_ms=NOW_MS)
    assert rep_bare["local_ok"] is True
    assert rep_bare["rotate_needed"] is True
    assert rep_bare["providers"]["antigravity"]["decision"] == "ROTATE"
    assert rep_bare["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"


def test_r2_p2_4_duplicate_labels_equal_ts_quota_arbitrary_used_and_astra_1_2() -> None:
    # 1. overwritten100: 100% then 10% under the same label -> max is ALWAYS 100.0 (both orders).
    for pair in ([100, 10], [10, 100]):
        p_o100 = _make_payload(agy_active_3p_wk=100, agy_alt2_wk=100, claude_active=None)
        p_o100["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 10, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": "3p-weekly", "usedPercent": pair[0], "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": "3p-weekly", "usedPercent": pair[1], "resetsAt": NOW_MS + 4 * DAY_MS},
        ]
        rep_o100 = mod.evaluate_rotation(p_o100, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_o100["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE", pair
        assert rep_o100["providers"]["antigravity"]["tier1_eligible_count"] == 0, pair
        assert rep_o100["providers"]["antigravity"]["tier2_escape_count"] == 0, pair

    # 2. duplicateQuota: equal-timestamp duplicate rows in inactiveCodexAccounts (100% vs 10%)
    # MUST return NO_VIABLE_BACKUP identically in BOTH orderings!
    row_100 = {
        "accountId": "cdx-2222-bbbb",
        "rateLimits": {
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - 1000,
            "weekly": {"usedPercent": 100, "resetsAt": NOW_MS + 2 * DAY_MS},
            "extraUsage": {"enabled": False},
        },
    }
    row_10 = {
        "accountId": "cdx-2222-bbbb",
        "rateLimits": {
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - 1000,
            "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 2 * DAY_MS},
            "extraUsage": {"enabled": False},
        },
    }
    for rows in ([row_100, row_10], [row_10, row_100]):
        p_dq = _make_payload(claude_active=None, codex_active_wk=90)
        p_dq["result"]["rateLimits"]["inactiveCodexAccounts"] = rows
        rep_dq = mod.evaluate_rotation(p_dq, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_dq["rotate_needed"] is False
        assert rep_dq["overall_status"] == "NO_VIABLE_BACKUP"
        assert rep_dq["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
        assert rep_dq["providers"]["codex"]["target_account"] is None

    # 3. Arbitrary objects carrying usedPercent=0 & malformed usedPercent values rejected!
    p_arb = _make_payload(claude_active=None, codex_active_wk=100)
    p_arb["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"] = {
        "status": "ok",
        "planType": "pro",
        "updatedAt": NOW_MS - 1000,
        "weekly": None,
        "arbitraryMeta": {"usedPercent": 0, "resetsAt": NOW_MS + 2 * DAY_MS},
        "extraUsage": {"enabled": False},
    }
    rep_arb = mod.evaluate_rotation(p_arb, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_arb["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_arb["providers"]["codex"]["tier1_eligible_count"] == 0
    assert rep_arb["providers"]["codex"]["tier2_escape_count"] == 0

    for bad_val in ({"usedPercent": 0}, [0], "0", False, True, float("nan"), float("inf"), -1):
        p_bad_u = _make_payload(claude_active=None, codex_active_wk=100)
        p_bad_u["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["weekly"] = {
            "usedPercent": bad_val,
            "resetsAt": NOW_MS + 2 * DAY_MS,
        }
        rep_bu = mod.evaluate_rotation(p_bad_u, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_bu["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE", bad_val

    # 4. Conflicting reset epochs across duplicate labels -> DEGRADED_HOLD (active) & skip spare.
    p_cre = _make_payload(claude_active=None)
    for d in (
        p_cre["result"]["rateLimits"]["antigravity"],
        p_cre["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"],
    ):
        d["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": "3p-weekly", "usedPercent": 30, "resetsAt": NOW_MS + 2 * DAY_MS},
            {"id": "3P-WEEKLY", "usedPercent": 40, "resetsAt": NOW_MS + 5 * DAY_MS},
        ]
    rep_cre = mod.evaluate_rotation(p_cre, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cre["rotate_needed"] is False
    assert rep_cre["all_healthy_idle"] is False
    assert rep_cre["providers"]["antigravity"]["decision"] == "DEGRADED_HOLD"

    p_cre_sp = _make_payload(agy_active_3p_wk=100, agy_alt2_wk=100, claude_active=None)
    p_cre_sp["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
        {"id": "gemini-weekly", "usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
        {"id": "3p-weekly", "usedPercent": 10, "resetsAt": NOW_MS + 2 * DAY_MS},
        {"id": "3P-WEEKLY", "usedPercent": 15, "resetsAt": NOW_MS + 5 * DAY_MS},
    ]
    rep_cre_sp = mod.evaluate_rotation(p_cre_sp, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_cre_sp["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_cre_sp["providers"]["antigravity"]["tier1_eligible_count"] == 0
    assert rep_cre_sp["providers"]["antigravity"]["tier2_escape_count"] == 0

    # 5. ASTRA 1/2: BOTH input orderings of 3p-weekly / 3P-WEEKLY at 88 and 12 with Gemini 64
    # (active -> aggregate max ALWAYS 88.0, ROTATE) and candidate Gemini 50 (BOTH orderings agree
    # identically on eligibility & max 88.0), PLUS distinct-label controls.
    active_results: list[dict[str, Any]] = []
    for order in (
        [("3p-weekly", 88), ("3P-WEEKLY", 12)],
        [("3P-WEEKLY", 12), ("3p-weekly", 88)],
    ):
        p_a1 = _make_payload(claude_active=None)
        buckets = [
            {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": order[0][0], "usedPercent": order[0][1], "resetsAt": NOW_MS + 5 * DAY_MS},
            {"id": order[1][0], "usedPercent": order[1][1], "resetsAt": NOW_MS + 5 * DAY_MS},
        ]
        p_a1["result"]["rateLimits"]["antigravity"]["buckets"] = buckets
        p_a1["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = buckets
        rep_a1 = mod.evaluate_rotation(p_a1, _make_remote_payload(), now_ms=NOW_MS)
        agy_a1 = rep_a1["providers"]["antigravity"]
        assert agy_a1["active_max_used_pct"] == 88.0, order
        assert agy_a1["active_3p_max_used_pct"] == 88.0, order
        assert agy_a1["active_gemini_max_used_pct"] == 64.0, order
        assert agy_a1["decision"] == "ROTATE", order
        active_results.append(agy_a1)
    assert active_results[0] == active_results[1]

    cand_results: list[dict[str, Any]] = []
    for order in (
        [("3p-weekly", 88), ("3P-WEEKLY", 12)],
        [("3P-WEEKLY", 12), ("3p-weekly", 88)],
    ):
        p_a2 = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
        p_a2["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 50, "resetsAt": NOW_MS + 4 * DAY_MS},
            {"id": order[0][0], "usedPercent": order[0][1], "resetsAt": NOW_MS + 5 * DAY_MS},
            {"id": order[1][0], "usedPercent": order[1][1], "resetsAt": NOW_MS + 5 * DAY_MS},
        ]
        rep_a2 = mod.evaluate_rotation(p_a2, _make_remote_payload(), now_ms=NOW_MS)
        agy_a2 = rep_a2["providers"]["antigravity"]
        assert agy_a2["decision"] == "NO_HEALTHY_ALTERNATE", order
        assert agy_a2["tier1_eligible_count"] == 0, order
        assert agy_a2["tier2_escape_count"] == 1, order
        cand_results.append(agy_a2)
    assert cand_results[0] == cand_results[1]

    # 5. Distinct-label positive control: 3p-weekly (12%) & 3p-5h (20%) with different resets
    # do NOT conflict and stay healthy / Tier-1 eligible!
    p_dist = _make_payload(claude_active=None)
    dist_buckets = [
        {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
        {"id": "3p-weekly", "usedPercent": 12, "resetsAt": NOW_MS + 5 * DAY_MS},
        {"id": "3p-5h", "usedPercent": 20, "resetsAt": NOW_MS + 3 * HOUR_MS},
    ]
    p_dist["result"]["rateLimits"]["antigravity"]["buckets"] = dist_buckets
    p_dist["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = dist_buckets
    rep_dist = mod.evaluate_rotation(p_dist, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_dist["all_healthy_idle"] is True
    assert rep_dist["providers"]["antigravity"]["decision"] == "HEALTHY_HOLD"
    assert rep_dist["providers"]["antigravity"]["active_max_used_pct"] == 64.0

    # 6. Duplicate labels with differing observation ages preserve oldest updatedAt / stale
    # evidence in BOTH input orderings!
    for dup_order in (
        [
            {
                "id": "3p-weekly",
                "usedPercent": 20,
                "resetsAt": NOW_MS + 5 * DAY_MS,
                "updatedAt": NOW_MS - 80 * HOUR_MS,
            },
            {
                "id": "3P-WEEKLY",
                "usedPercent": 15,
                "resetsAt": NOW_MS + 5 * DAY_MS,
                "updatedAt": NOW_MS - 10_000,
            },
        ],
        [
            {
                "id": "3P-WEEKLY",
                "usedPercent": 15,
                "resetsAt": NOW_MS + 5 * DAY_MS,
                "updatedAt": NOW_MS - 10_000,
            },
            {
                "id": "3p-weekly",
                "usedPercent": 20,
                "resetsAt": NOW_MS + 5 * DAY_MS,
                "updatedAt": NOW_MS - 80 * HOUR_MS,
            },
        ],
    ):
        p_age = _make_payload(agy_active_3p_wk=90, agy_alt2_wk=100, claude_active=None)
        p_age["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = [
            {"id": "gemini-weekly", "usedPercent": 10, "resetsAt": NOW_MS + 4 * DAY_MS},
            *dup_order,
        ]
        rep_age = mod.evaluate_rotation(p_age, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_age["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE"
        assert rep_age["providers"]["antigravity"]["tier1_eligible_count"] == 0
        assert rep_age["providers"]["antigravity"]["stale_alternates_count"] >= 1


def test_r2_nb1_rounding_81_999_boundary_for_stale_unverified_count_and_trigger() -> None:
    # Clarified 2-decimal (round(..., 2)) convention applies uniformly to BOTH live trigger
    # threshold AND stale_unverified_count (81.99 -> 81.99 < 82; 81.999 -> 82.0; 82.0 -> 82.0).
    for used, expect_su, expect_count, expect_pct in (
        (81.99, False, 0, 81.99),
        (81.999, True, 1, 82.0),
        (82.0, True, 1, 82.0),
    ):
        p_su = _make_payload(claude_active=None, codex_alt_wk=10)
        p_su["result"]["rateLimits"]["codex"] = {
            "provider": "codex",
            "status": "ok",
            "planType": "pro",
            "updatedAt": NOW_MS - 30 * HOUR_MS,
            "session": {"usedPercent": used, "resetsAt": NOW_MS - 25 * HOUR_MS},
            "weekly": {"usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
            "extraUsage": {"enabled": False},
        }
        rep_su = mod.evaluate_rotation(p_su, _make_remote_payload(), now_ms=NOW_MS)
        cdx = rep_su["providers"]["codex"]
        assert cdx["active_max_used_pct"] == expect_pct, used
        assert cdx["active_stale_unverified"] is expect_su, used
        assert cdx["stale_unverified_count"] == expect_count, used
        assert cdx["decision"] == "DEGRADED_HOLD", used
        assert cdx["rotate_needed"] is False, used

        # Matching live trigger boundary control (fresh future reset).
        p_live = _make_payload(claude_active=None, codex_alt_wk=10)
        p_live["result"]["rateLimits"]["codex"]["weekly"]["usedPercent"] = used
        rep_live = mod.evaluate_rotation(p_live, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_live["providers"]["codex"]["active_max_used_pct"] == expect_pct, used
        assert rep_live["providers"]["codex"]["rotate_needed"] is expect_su, used


@pytest.mark.parametrize("pretty", [False, True], ids=["compact", "pretty"])
@pytest.mark.parametrize("remote_flag", ["--remote-json", "--wsl-json"])
def test_r2_cli_mocked_fetch_and_precheck_guard_end_to_end(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    pretty: bool,
    remote_flag: str,
) -> None:
    fault_dir = tmp_path / "faults"
    env = {
        **os.environ,
        "ORCA_PRECHECK_FAULT_DIR": str(fault_dir),
        "PRECHECK_GUARD_NO_NOTIFY": "1",
    }
    remote_p = tmp_path / "remote.json"
    remote_p.write_text(json.dumps(_make_remote_payload()), encoding="utf-8")

    # 1. Direct CLI (compact/--pretty + --remote-json/--wsl-json) on pastNoDate -> exit 1.
    p_pnd = _make_payload(claude_active=None, codex_active_wk=100)
    rl_alt = p_pnd["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]
    rl_alt.pop("updatedAt", None)
    rl_alt["weekly"] = {"usedPercent": 90, "resetsAt": NOW_MS - HOUR_MS}
    pnd_p = tmp_path / "pnd.json"
    pnd_p.write_text(json.dumps(p_pnd), encoding="utf-8")

    argv = [
        "--local-json",
        str(pnd_p),
        remote_flag,
        str(remote_p),
        "--now-ms",
        str(NOW_MS),
    ]
    if pretty:
        argv.append("--pretty")
    rc = mod.main(argv)
    assert rc == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["overall_status"] == "NO_VIABLE_BACKUP"
    assert doc["providers"]["codex"]["tier2_escape_count"] == 0

    # 2. Mocked normal fetch path on wrongJoin -> exit 1, PEER_UNVERIFIED_HOLD.
    p_wj = _make_payload(agy_active_3p_wk=90, claude_active=None)
    p_wj["result"]["antigravity"]["accounts"][0] = {"id": "agy-1111-aaaa"}
    p_wj["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
    p_wj["result"]["antigravity"]["currentAccount"] = {
        "id": "agy-other-9999",
        "email": "other-disjoint@example.invalid",
    }
    monkeypatch.setattr(mod, "_fetch_local_orca", lambda _t: p_wj)
    monkeypatch.setattr(mod, "_fetch_wsl_orca", lambda *_a: (_make_remote_payload(), None))
    mock_argv = ["--now-ms", str(NOW_MS)] + (["--pretty"] if pretty else [])
    rc_mock = mod.main(mock_argv)
    assert rc_mock == 1
    doc_mock = json.loads(capsys.readouterr().out)
    assert doc_mock["rotate_needed"] is False
    assert doc_mock["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"

    # 3. precheck_guard.py wrapper on ASTRA 1/2 duplicate case-folded active (88 then 12) -> exit 0.
    p_a1 = _make_payload(claude_active=None)
    b_a1 = [
        {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
        {"id": "3p-weekly", "usedPercent": 88, "resetsAt": NOW_MS + 5 * DAY_MS},
        {"id": "3P-WEEKLY", "usedPercent": 12, "resetsAt": NOW_MS + 5 * DAY_MS},
    ]
    p_a1["result"]["rateLimits"]["antigravity"]["buckets"] = b_a1
    p_a1["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = b_a1
    a1_p = tmp_path / "a1.json"
    a1_p.write_text(json.dumps(p_a1), encoding="utf-8")

    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "precheck_guard.py"),
        "r2-astra1",
        "--",
        sys.executable,
        str(PRECHECK_SCRIPT),
        "--local-json",
        str(a1_p),
        remote_flag,
        str(remote_p),
        "--now-ms",
        str(NOW_MS),
    ]
    if pretty:
        cmd.append("--pretty")
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "@" not in proc.stdout
    assert not (fault_dir / "precheck-fault-r2-astra1.json").exists()
    gdoc = json.loads(proc.stdout)
    assert gdoc["providers"]["antigravity"]["active_max_used_pct"] == 88.0
    assert gdoc["providers"]["antigravity"]["decision"] == "ROTATE"
    assert gdoc["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb"

    # 4. precheck_guard.py wrapper on quiet exit-1 pastNoDate -> exit 1, zero fault file!
    cmd_quiet = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "precheck_guard.py"),
        "r2-pnd-quiet",
        "--",
        sys.executable,
        str(PRECHECK_SCRIPT),
        "--local-json",
        str(pnd_p),
        remote_flag,
        str(remote_p),
        "--now-ms",
        str(NOW_MS),
    ]
    if pretty:
        cmd_quiet.append("--pretty")
    proc_q = subprocess.run(cmd_quiet, env=env, capture_output=True, text=True, check=False)
    assert proc_q.returncode == 1, proc_q.stderr
    assert "@" not in proc_q.stdout
    assert not (fault_dir / "precheck-fault-r2-pnd-quiet.json").exists()
    qdoc = json.loads(proc_q.stdout)
    assert qdoc["overall_status"] == "NO_VIABLE_BACKUP"
    assert qdoc["providers"]["codex"]["tier2_escape_count"] == 0


def test_r2_hardening_orphan_wrong_rl_peer_cross_conflict_and_contradictory_weekly() -> None:
    # 1. Orphan activeAccountId with a DIFFERENT explicit accountId on top-level rateLimits must
    # NOT merge the conflicting rateLimits identity onto the orphan active target.
    p_orphan_rl = _make_payload(
        agy_active="agy-orphan-9999", agy_active_3p_wk=90, claude_active=None
    )
    p_orphan_rl["result"]["rateLimits"]["antigravity"]["accountId"] = "agy-other-8888"
    p_orphan_rl["result"]["rateLimits"]["antigravity"]["email"] = "other-disjoint@example.invalid"
    rep_orphan_rl = mod.evaluate_rotation(p_orphan_rl, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_orphan_rl["rotate_needed"] is False
    agy_orl = rep_orphan_rl["providers"]["antigravity"]
    assert agy_orl["decision"] == "PEER_UNVERIFIED_HOLD"
    assert "active_target_conflict" in agy_orl["reasons"]
    assert "active_identity_missing" in agy_orl["reasons"]

    # 2. Peer cross-unbound-row conflict: active account has email-only, while unbound
    # currentAccount and unbound rateLimits carry incompatible same-type subjects -> conflict!
    remote_cross = _make_remote_payload()
    remote_cross["result"]["antigravity"]["accounts"] = [
        {"id": "rem-agy-uuid", "email": "remote-agy@example.invalid"}
    ]
    remote_cross["result"]["antigravity"]["currentAccount"] = {"subject": "sub-peer-a"}
    remote_cross["result"]["rateLimits"] = {"antigravity": {"subject": "sub-peer-b"}}
    rep_cross = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=90, claude_active=None), remote_cross, now_ms=NOW_MS
    )
    assert rep_cross["rotate_needed"] is False
    assert rep_cross["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_cross["providers"]["antigravity"]["peer_verified"] is False
    assert "remote_peer_identity_conflict" in rep_cross["providers"]["antigravity"]["reasons"]

    # 3. Duplicate labels with mixed post-reset high usage + old pre-reset low usage aggregate
    # uniformly to stale_unverified=True in BOTH input orderings.
    dups = [
        {
            "id": "3p-weekly",
            "usedPercent": 90,
            "resetsAt": NOW_MS - HOUR_MS,
            "updatedAt": NOW_MS - 10_000,
        },
        {
            "id": "3P-WEEKLY",
            "usedPercent": 20,
            "resetsAt": NOW_MS - HOUR_MS,
            "updatedAt": NOW_MS - 80 * HOUR_MS,
        },
    ]
    for order in (dups, list(reversed(dups))):
        p_mix = _make_payload(claude_active=None)
        for d in (
            p_mix["result"]["rateLimits"]["antigravity"],
            p_mix["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"],
        ):
            d["buckets"] = [
                {"id": "gemini-weekly", "usedPercent": 20, "resetsAt": NOW_MS + 4 * DAY_MS},
                *order,
            ]
        rep_mix = mod.evaluate_rotation(p_mix, _make_remote_payload(), now_ms=NOW_MS)
        agy_m = rep_mix["providers"]["antigravity"]
        assert agy_m["decision"] == "DEGRADED_HOLD"
        assert agy_m["active_stale_unverified"] is True
        assert agy_m["stale_unverified_count"] == 1
        assert agy_m["active_max_used_pct"] == 90.0

    # 4. Antigravity omitted-planType rejects monthly-labeled 10080m buckets and extra
    # contradictory 300m "weekly" buckets even alongside valid 10080m weekly buckets.
    remote_live = _make_remote_payload(
        remote_agy_email="live-remote@example.invalid",
        remote_agy_sub="google-sub-remote",
    )
    for bad_label, bad_buckets in (
        (
            "monthly_10080m",
            [
                {
                    "id": "gemini-monthly",
                    "group": "Gemini",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
            ],
        ),
        (
            "extra_contradictory_weekly_300m",
            [
                {
                    "id": "gemini-weekly",
                    "group": "Gemini",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "3p-weekly",
                    "group": "Third-Party",
                    "windowMinutes": 10080,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * DAY_MS,
                },
                {
                    "id": "3p-weekly-fake",
                    "group": "Third-Party",
                    "windowMinutes": 300,
                    "usedPercent": 10,
                    "resetsAt": NOW_MS + 3 * HOUR_MS,
                },
            ],
        ),
    ):
        p_cw = _make_live_orca_14308_antigravity_payload(active_3p_wk=100)
        p_cw["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"] = (
            bad_buckets
        )
        rep_cw = mod.evaluate_rotation(p_cw, remote_live, now_ms=NOW_MS)
        assert rep_cw["providers"]["antigravity"]["decision"] == "NO_HEALTHY_ALTERNATE", bad_label
        assert rep_cw["providers"]["antigravity"]["tier1_eligible_count"] == 0, bad_label
        assert rep_cw["providers"]["antigravity"]["tier2_escape_count"] == 0, bad_label

    # 5. Whitespace-only bucket id falls back to name for normalized duplicate aggregation.
    p_ws = _make_payload(claude_active=None)
    ws_buckets = [
        {"id": "gemini-weekly", "usedPercent": 64, "resetsAt": NOW_MS + 4 * DAY_MS},
        {"id": "   ", "name": "3p-weekly", "usedPercent": 88, "resetsAt": NOW_MS + 5 * DAY_MS},
        {"id": "3P-WEEKLY", "usedPercent": 12, "resetsAt": NOW_MS + 5 * DAY_MS},
    ]
    p_ws["result"]["rateLimits"]["antigravity"]["buckets"] = ws_buckets
    p_ws["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"] = ws_buckets
    rep_ws = mod.evaluate_rotation(p_ws, _make_remote_payload(), now_ms=NOW_MS)
    assert rep_ws["providers"]["antigravity"]["active_max_used_pct"] == 88.0
    assert rep_ws["providers"]["antigravity"]["decision"] == "ROTATE"

    # 6. Malformed rateLimits[provider].accountId rejected on BOTH local and peer payloads.
    for bad_id in (["bad"], "", "   ", 42):
        p_lrl = _make_payload(agy_active_3p_wk=90, claude_active=None)
        p_lrl["result"]["rateLimits"]["antigravity"]["accountId"] = bad_id
        rep_lrl = mod.evaluate_rotation(p_lrl, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_lrl["providers"]["antigravity"]["decision"] == "LOCAL_DATA_INVALID", bad_id

        p_rrl = _make_remote_payload()
        p_rrl["result"]["rateLimits"] = {"antigravity": {"accountId": bad_id}}
        rep_rrl = mod.evaluate_rotation(
            _make_payload(agy_active_3p_wk=90, claude_active=None), p_rrl, now_ms=NOW_MS
        )
        assert rep_rrl["providers"]["antigravity"]["decision"] == "PEER_UNVERIFIED_HOLD", bad_id
        assert rep_rrl["providers"]["antigravity"]["peer_verified"] is False, bad_id
        assert (
            rep_rrl["providers"]["antigravity"]["peer_unverified_reason"]
            == "remote_peer_active_id_malformed"
        ), bad_id


# --- Item 472 R3 regressions (Sentinel 961 R3: P1-1, P1-2, P2-A..P2-D, NB-1) ---


def _make_r3_provider_pair(
    provider: str,
    *,
    active_used: float = 82.0,
    spare_used: float = 10.0,
) -> tuple[dict[str, Any], dict[str, Any], str, str, str]:
    """Build clean 3-provider synthetic local & remote payloads with focus on ``provider``."""
    local = _make_payload(
        agy_active_3p_wk=10,
        agy_active_gem_wk=10,
        agy_alt1_wk=10,
        agy_alt1_3p_wk=10,
        agy_alt2_wk=100,
        claude_active="cla-1111-aaaa",
        claude_active_email="cla-active-disjoint@example.invalid",
        claude_active_org="org-cla-active-disjoint",
        claude_active_wk=10,
        claude_active_secondary=10,
        codex_active_wk=10,
        codex_alt_wk=10,
    )
    # Replace Claude's spare pool with a clean paid disjoint account B (no implicit system).
    local["result"]["claude"]["accounts"] = [
        {
            "id": "cla-1111-aaaa",
            "email": "cla-active-disjoint@example.invalid",
            "organizationUuid": "org-cla-active-disjoint",
        },
        {
            "id": "cla-2222-bbbb",
            "email": "cla-spare-b@example.invalid",
            "organizationUuid": "org-cla-spare-b",
        },
    ]
    local["result"]["claude"].pop("systemDefaultEmail", None)
    local["result"]["claude"].pop("systemDefaultOrganizationUuid", None)
    local["result"]["rateLimits"]["inactiveClaudeAccounts"] = [
        {
            "accountId": "cla-2222-bbbb",
            "email": "cla-spare-b@example.invalid",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "session": {"usedPercent": 10, "resetsAt": NOW_MS + HOUR_MS},
                "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    ]
    # Trim Antigravity accounts to clean active A + healthy paid spare B.
    local["result"]["antigravity"]["accounts"] = local["result"]["antigravity"]["accounts"][:2]
    local["result"]["rateLimits"]["antigravityAccounts"] = local["result"]["rateLimits"][
        "antigravityAccounts"
    ][:2]
    local["result"]["rateLimits"]["antigravity"]["planType"] = "pro"
    local["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["planType"] = "pro"
    local["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["planType"] = "pro"

    remote = _make_remote_payload()
    peer_email_by_prov = {
        "antigravity": "remote-agy@example.invalid",
        "claude": "shared-pool@example.invalid",
        "codex": "remote-cdx@example.invalid",
    }

    if provider == "antigravity":
        a_id, b_id = "agy-1111-aaaa", "agy-2222-bbbb"
        for d in (
            local["result"]["rateLimits"]["antigravity"],
            local["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"],
        ):
            for bkt in d["buckets"]:
                bkt["usedPercent"] = active_used
        for bkt in local["result"]["rateLimits"]["antigravityAccounts"][1]["rateLimits"]["buckets"]:
            bkt["usedPercent"] = spare_used
    elif provider == "claude":
        a_id, b_id = "cla-1111-aaaa", "cla-2222-bbbb"
        local["result"]["rateLimits"]["claude"]["weekly"]["usedPercent"] = active_used
        local["result"]["rateLimits"]["claude"]["secondaryWeekly"]["usedPercent"] = active_used
        local["result"]["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"]["weekly"][
            "usedPercent"
        ] = spare_used
        local["result"]["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"]["session"][
            "usedPercent"
        ] = spare_used
    else:
        a_id, b_id = "cdx-1111-aaaa", "cdx-2222-bbbb"
        local["result"]["rateLimits"]["codex"]["weekly"]["usedPercent"] = active_used
        local["result"]["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["weekly"][
            "usedPercent"
        ] = spare_used
    return local, remote, a_id, b_id, peer_email_by_prov[provider]


def test_r3_p1_1_orphan_active_quota_collision_card_and_absence_across_all_providers() -> None:
    for prov in ("antigravity", "claude", "codex"):
        # 1. orphanQuotaCollisionCard: no active/selected pointer, top-level quota names B with
        # peer-colliding email and extraUsageEnabled=True -> NEVER recommend B as no_active_account,
        # retain collision & card evidence, hold fail-closed!
        local, remote, a_id, b_id, peer_email = _make_r3_provider_pair(
            prov, active_used=0, spare_used=10
        )
        sec = local["result"][prov]
        sec.pop("activeAccountId", None)
        sec.pop("selectedAccountId", None)
        if prov != "antigravity":
            sec["systemDefault"] = {"hasAuth": False}
        top_rl = local["result"]["rateLimits"][prov]
        top_rl.update(accountId=b_id, email=peer_email, extraUsageEnabled=True)

        rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
        assert rep["rotate_needed"] is False, prov
        row = rep["providers"][prov]
        assert row["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert row["rotate_needed"] is False, prov
        assert row["target_account"] is None, prov
        assert row["active_remote_collision"] is True, prov
        assert row["active_wsl_collision"] is True, prov
        assert row["active_extra_usage_enabled"] is True, prov
        assert "no_active_account" not in row["reasons"], prov
        assert "active_target_conflict" in row["reasons"], prov
        assert "remote_active_pool_collision" in row["reasons"], prov
        assert "active_extra_usage_enabled" in row["reasons"], prov
        assert row["tier1_eligible_count"] == 0, prov

        # 2. activeQuotaNamesSpare: top-level quota names B alone (no peer email or card flag) ->
        # still MUST hold fail-closed and NEVER recommend B as no_active_account!
        local_name, remote_name, _, b_id_n, _ = _make_r3_provider_pair(
            prov, active_used=0, spare_used=10
        )
        sec_n = local_name["result"][prov]
        sec_n.pop("activeAccountId", None)
        sec_n.pop("selectedAccountId", None)
        if prov != "antigravity":
            sec_n["systemDefault"] = {"hasAuth": False}
        local_name["result"]["rateLimits"][prov]["accountId"] = b_id_n

        rep_n = mod.evaluate_rotation(local_name, remote_name, now_ms=NOW_MS)
        assert rep_n["rotate_needed"] is False, prov
        row_n = rep_n["providers"][prov]
        assert row_n["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert row_n["target_account"] is None, prov
        assert "no_active_account" not in row_n["reasons"], prov
        assert "active_target_conflict" in row_n["reasons"], prov

        # 3. Orphan top-level quota without activeAccountId and without accountId on Claude/Codex
        # (systemDefault.hasAuth=False) or Antigravity -> MUST still hold fail-closed!
        local_unb, remote_unb, _, _, _ = _make_r3_provider_pair(prov, active_used=0, spare_used=10)
        sec_u = local_unb["result"][prov]
        sec_u.pop("activeAccountId", None)
        sec_u.pop("selectedAccountId", None)
        if prov != "antigravity":
            sec_u["systemDefault"] = {"hasAuth": False}
        rep_u = mod.evaluate_rotation(local_unb, remote_unb, now_ms=NOW_MS)
        assert rep_u["rotate_needed"] is False, prov
        assert rep_u["providers"][prov]["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert "no_active_account" not in rep_u["providers"][prov]["reasons"], prov

        # 4. True absence positive control (fullyAbsent): no active/selected pointer AND no
        # top-level rateLimits[prov] -> cleanly rotates to healthy disjoint spare B!
        local_abs, remote_abs, _, b_id_abs, _ = _make_r3_provider_pair(
            prov, active_used=0, spare_used=10
        )
        sec_abs = local_abs["result"][prov]
        sec_abs.pop("activeAccountId", None)
        sec_abs.pop("selectedAccountId", None)
        if prov != "antigravity":
            sec_abs["systemDefault"] = {"hasAuth": False}
        local_abs["result"]["rateLimits"].pop(prov, None)
        if prov == "antigravity":
            # Make B strictly better than A so target is deterministic.
            local_abs["result"]["rateLimits"]["antigravityAccounts"][0]["rateLimits"]["buckets"][0][
                "usedPercent"
            ] = 95
        rep_abs = mod.evaluate_rotation(local_abs, remote_abs, now_ms=NOW_MS)
        assert rep_abs["rotate_needed"] is True, prov
        row_abs = rep_abs["providers"][prov]
        assert row_abs["decision"] == "ROTATE", prov
        assert row_abs["selection_tier"] == "tier1_healthy", prov
        assert "no_active_account" in row_abs["reasons"], prov
        assert row_abs["target_account"] == b_id_abs, prov
        assert a_id != b_id_abs


def test_r3_p1_1_competing_top_ids_nested_wrong_id_outer_two_ids_and_positives() -> None:
    list_key_map = {
        "antigravity": "antigravityAccounts",
        "claude": "inactiveClaudeAccounts",
        "codex": "inactiveCodexAccounts",
    }
    spare_idx_map = {"antigravity": 1, "claude": 0, "codex": 0}

    for prov in ("antigravity", "claude", "codex"):
        list_key = list_key_map[prov]
        sp_idx = spare_idx_map[prov]

        # 1. competingTopIds: top-level accountId=A and id=B -> fail closed, NEVER recommend B!
        local, remote, a_id, b_id, peer_email = _make_r3_provider_pair(
            prov, active_used=82, spare_used=10
        )
        local["result"]["rateLimits"][prov]["accountId"] = a_id
        local["result"]["rateLimits"][prov]["id"] = b_id
        rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
        assert rep["rotate_needed"] is False, prov
        assert rep["providers"][prov]["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert rep["providers"][prov]["target_account"] is None, prov
        assert "active_target_conflict" in rep["providers"][prov]["reasons"], prov

        # 1b. ambiguousCollision: competing top IDs + peer email + extraUsageEnabled preserves both!
        local["result"]["rateLimits"][prov]["email"] = peer_email
        local["result"]["rateLimits"][prov]["extraUsageEnabled"] = True
        rep_ac = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
        assert rep_ac["rotate_needed"] is False, prov
        assert rep_ac["providers"][prov]["active_remote_collision"] is True, prov
        assert rep_ac["providers"][prov]["active_extra_usage_enabled"] is True, prov

        # 1c. matchingTopIds positive control: agreeing accountId=A and id=A rotates to B!
        local_ok, remote_ok, a_ok, b_ok, _ = _make_r3_provider_pair(
            prov, active_used=82, spare_used=10
        )
        local_ok["result"]["rateLimits"][prov]["accountId"] = a_ok
        local_ok["result"]["rateLimits"][prov]["id"] = a_ok
        rep_ok = mod.evaluate_rotation(local_ok, remote_ok, now_ms=NOW_MS)
        assert rep_ok["rotate_needed"] is True, prov
        assert rep_ok["providers"][prov]["decision"] == "ROTATE", prov
        assert rep_ok["providers"][prov]["target_account"] == b_ok, prov

        # 1d. Peer-side competing top IDs (ambiguous-peer) fails closed with peer conflict!
        local_p, remote_p, _, _, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        rem_act_id = remote_p["result"][prov].get("activeAccountId") or "rem-peer-id"
        remote_p["result"].setdefault("rateLimits", {})[prov] = {
            "accountId": rem_act_id,
            "id": b_id,
        }
        rep_p = mod.evaluate_rotation(local_p, remote_p, now_ms=NOW_MS)
        assert rep_p["rotate_needed"] is False, prov
        assert rep_p["providers"][prov]["peer_verified"] is False, prov
        assert rep_p["providers"][prov]["peer_unverified_reason"] == "remote_peer_identity_conflict"

        # 2. nestedQuotaWrongId: outer accountId=B, nested rateLimits.accountId=A -> NEVER select B!
        local_n, remote_n, a_n, b_n, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        local_n["result"]["rateLimits"][list_key][sp_idx]["rateLimits"]["accountId"] = a_n
        rep_n = mod.evaluate_rotation(local_n, remote_n, now_ms=NOW_MS)
        assert rep_n["rotate_needed"] is False, prov
        assert rep_n["providers"][prov]["target_account"] is None, prov
        assert rep_n["providers"][prov]["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert "candidate_identity_conflict" in rep_n["providers"][prov]["reasons"], prov

        # 2b. Valid disjoint spare C remains actionable even when spare B has nestedQuotaWrongId!
        c_id = f"{prov[:3]}-9999-clean"
        local_n["result"][prov]["accounts"].append(
            {
                "id": c_id,
                "email": f"{prov}-clean-c@example.invalid",
                "organizationUuid": f"org-{prov}-clean-c",
                "providerAccountId": f"prov-{prov}-clean-c",
                "subject": f"sub-{prov}-clean-c",
            }
        )
        clean_rl = (
            {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "buckets": [
                    {"id": "gemini-weekly", "usedPercent": 15, "resetsAt": NOW_MS + 3 * DAY_MS},
                    {"id": "3p-weekly", "usedPercent": 15, "resetsAt": NOW_MS + 3 * DAY_MS},
                ],
            }
            if prov == "antigravity"
            else {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 15, "resetsAt": NOW_MS + 3 * DAY_MS},
                "extraUsage": {"enabled": False},
            }
        )
        local_n["result"]["rateLimits"][list_key].append(
            {"accountId": c_id, "rateLimits": clean_rl}
        )
        rep_c = mod.evaluate_rotation(local_n, remote_n, now_ms=NOW_MS)
        assert rep_c["rotate_needed"] is True, prov
        assert rep_c["providers"][prov]["decision"] == "ROTATE", prov
        assert rep_c["providers"][prov]["target_account"] == c_id, prov

        # 2c. nestedQuotaRightId positive control: outer accountId=B, nested accountId=B -> ROTATE!
        local_r, remote_r, _, b_r, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        local_r["result"]["rateLimits"][list_key][sp_idx]["rateLimits"]["accountId"] = b_r
        rep_r = mod.evaluate_rotation(local_r, remote_r, now_ms=NOW_MS)
        assert rep_r["rotate_needed"] is True, prov
        assert rep_r["providers"][prov]["decision"] == "ROTATE", prov
        assert rep_r["providers"][prov]["target_account"] == b_r, prov

        # 3. outerTwoIds: outer row has accountId=B AND id=A -> fail closed!
        local_o, remote_o, a_o, _, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        local_o["result"]["rateLimits"][list_key][sp_idx]["id"] = a_o
        rep_o = mod.evaluate_rotation(local_o, remote_o, now_ms=NOW_MS)
        assert rep_o["rotate_needed"] is False, prov
        assert rep_o["providers"][prov]["decision"] == "PEER_UNVERIFIED_HOLD", prov
        assert rep_o["providers"][prov]["target_account"] is None, prov

        # 4. wrongProvider: nested rateLimits.provider names another provider -> reject spare!
        other_prov = "codex" if prov == "claude" else "claude"
        local_wp, remote_wp, _, _, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        local_wp["result"]["rateLimits"][list_key][sp_idx]["rateLimits"]["provider"] = other_prov
        rep_wp = mod.evaluate_rotation(local_wp, remote_wp, now_ms=NOW_MS)
        assert rep_wp["rotate_needed"] is False, prov
        assert rep_wp["providers"][prov]["decision"] == "NO_HEALTHY_ALTERNATE", prov
        assert rep_wp["providers"][prov]["target_account"] is None, prov


def test_r3_p1_2_system_independent_authority_and_explicit_denial_veto() -> None:
    for prov, list_key, sys_alias in (
        ("claude", "inactiveClaudeAccounts", "claude-system-default"),
        ("codex", "inactiveCodexAccounts", "codex-system-default"),
    ):
        for target_alias in ("system", sys_alias):
            # 1. rawFalse & rawTrue & rowAuthMissing: NO systemDefault object, NO section aliases,
            # NOT in accounts[] -> quota row NEVER self-authorizes (False, True, or omitted)!
            for auth_mode in ("false", "authenticated_false", "true", "omitted"):
                local, remote, _, _, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
                local["result"][prov]["accounts"] = local["result"][prov]["accounts"][:1]
                local["result"][prov].pop("systemDefault", None)
                local["result"][prov].pop("systemDefaultEmail", None)
                local["result"][prov].pop("systemDefaultOrganizationUuid", None)
                row_item: dict[str, Any] = {
                    "accountId": target_alias,
                    "email": f"sys-row-{prov}@example.invalid",
                    "organizationUuid": f"org-sys-row-{prov}",
                    "providerAccountId": f"prov-sys-row-{prov}",
                    "rateLimits": {
                        "status": "ok",
                        "planType": "pro",
                        "updatedAt": NOW_MS - 1000,
                        "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                        "extraUsage": {"enabled": False},
                    },
                }
                if auth_mode == "false":
                    row_item["hasAuth"] = False
                elif auth_mode == "authenticated_false":
                    row_item["authenticated"] = False
                elif auth_mode == "true":
                    row_item["hasAuth"] = True
                local["result"]["rateLimits"][list_key] = [row_item]

                rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                assert rep["rotate_needed"] is False, (prov, target_alias, auth_mode)
                assert rep["providers"][prov]["target_account"] is None, (
                    prov,
                    target_alias,
                    auth_mode,
                )
                assert rep["providers"][prov]["decision"] == "NO_HEALTHY_ALTERNATE", (
                    prov,
                    target_alias,
                    auth_mode,
                )

            # 2. explicitFalse-{row,account,quota} AND authConflict-{row,account,quota}:
            # explicit hasAuth=False or authenticated=False on ANY record vetoes selection even
            # against contradictory systemDefault.hasAuth=True!
            for carrier_kind in ("row", "account", "quota"):
                for deny_key in ("hasAuth", "authenticated"):
                    for with_positive_section in (False, True):
                        local, remote, _, _, _ = _make_r3_provider_pair(
                            prov, active_used=82, spare_used=10
                        )
                        sys_acc: dict[str, Any] = {
                            "id": target_alias,
                            "email": f"sys-auth-{prov}@example.invalid",
                            "organizationUuid": f"org-sys-auth-{prov}",
                            "providerAccountId": f"prov-sys-auth-{prov}",
                        }
                        local["result"][prov]["accounts"] = [
                            local["result"][prov]["accounts"][0],
                            sys_acc,
                        ]
                        sys_rl: dict[str, Any] = {
                            "status": "ok",
                            "planType": "pro",
                            "updatedAt": NOW_MS - 1000,
                            "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                            "extraUsage": {"enabled": False},
                        }
                        sys_row: dict[str, Any] = {
                            "accountId": target_alias,
                            "rateLimits": sys_rl,
                        }
                        local["result"]["rateLimits"][list_key] = [sys_row]
                        if with_positive_section:
                            local["result"][prov]["systemDefault"] = {
                                "hasAuth": True,
                                "email": f"sys-auth-{prov}@example.invalid",
                            }
                        else:
                            local["result"][prov].pop("systemDefault", None)
                        carrier = {"row": sys_row, "account": sys_acc, "quota": sys_rl}[
                            carrier_kind
                        ]
                        carrier[deny_key] = False

                        rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                        assert rep["rotate_needed"] is False, (
                            prov,
                            target_alias,
                            carrier_kind,
                            deny_key,
                            with_positive_section,
                        )
                        assert rep["providers"][prov]["target_account"] is None

                        # Positive control when section hasAuth=True and carrier also True.
                        if with_positive_section:
                            carrier[deny_key] = True
                            rep_pos = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                            assert rep_pos["rotate_needed"] is True, (
                                prov,
                                target_alias,
                                carrier_kind,
                            )
                            assert rep_pos["providers"][prov]["decision"] == "ROTATE"
                            assert rep_pos["providers"][prov]["target_account"] == "system"

        # 3. Documented legacy metadata positive control (section aliases without systemDefault).
        local_leg, remote_leg, _, _, _ = _make_r3_provider_pair(prov, active_used=82, spare_used=10)
        local_leg["result"][prov]["accounts"] = local_leg["result"][prov]["accounts"][:1]
        local_leg["result"][prov].pop("systemDefault", None)
        local_leg["result"][prov]["systemDefaultEmail"] = f"legacy-sys-{prov}@example.invalid"
        local_leg["result"][prov]["systemDefaultOrganizationUuid"] = f"org-legacy-sys-{prov}"
        local_leg["result"]["rateLimits"][list_key] = [
            {
                "accountId": sys_alias,
                "providerAccountId": f"prov-legacy-sys-{prov}",
                "rateLimits": {
                    "status": "ok",
                    "planType": "pro",
                    "updatedAt": NOW_MS - 1000,
                    "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                    "extraUsage": {"enabled": False},
                },
            }
        ]
        rep_leg = mod.evaluate_rotation(local_leg, remote_leg, now_ms=NOW_MS)
        assert rep_leg["rotate_needed"] is True, prov
        assert rep_leg["providers"][prov]["decision"] == "ROTATE", prov
        assert rep_leg["providers"][prov]["target_account"] == "system", prov


def test_r3_p2_a_reject_foreign_and_arbitrary_list_buckets_on_claude_and_codex() -> None:
    for prov, list_key in (
        ("claude", "inactiveClaudeAccounts"),
        ("codex", "inactiveCodexAccounts"),
    ):
        for pos, active_used in (("active", 0), ("spare", 82), ("hard", 100)):
            for shape in ("foreignPair", "foreign100", "arbitraryList", "crossProvider"):
                local, remote, _, _, _ = _make_r3_provider_pair(
                    prov, active_used=active_used, spare_used=10
                )
                target_rl = (
                    local["result"]["rateLimits"][prov]
                    if pos == "active"
                    else local["result"]["rateLimits"][list_key][0]["rateLimits"]
                )
                target_rl.clear()
                target_rl.update(status="ok", planType="pro", updatedAt=NOW_MS - 1000)
                if shape in ("foreignPair", "foreign100"):
                    pct = 100 if shape == "foreign100" else 0
                    target_rl["buckets"] = [
                        {"id": "gemini-weekly", "usedPercent": pct, "resetsAt": NOW_MS + DAY_MS},
                        {"id": "3p-weekly", "usedPercent": pct, "resetsAt": NOW_MS + DAY_MS},
                    ]
                elif shape == "arbitraryList":
                    target_rl["buckets"] = [
                        {"id": "irrelevant", "usedPercent": 0, "resetsAt": NOW_MS + DAY_MS}
                    ]
                else:
                    foreign_key = "codex" if prov == "claude" else "opus"
                    target_rl["buckets"] = [
                        {"id": foreign_key, "usedPercent": 0, "resetsAt": NOW_MS + DAY_MS}
                    ]

                rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                assert rep["rotate_needed"] is False, (prov, pos, shape)
                row = rep["providers"][prov]
                if pos == "active":
                    assert row["decision"] == "DEGRADED_HOLD", (prov, pos, shape)
                    assert row["active_max_used_pct"] is None, (prov, pos, shape)
                else:
                    assert row["decision"] == "NO_HEALTHY_ALTERNATE", (prov, pos, shape)
                    assert row["tier1_eligible_count"] == 0, (prov, pos, shape)
                    assert row["tier2_escape_count"] == 0, (prov, pos, shape)

        # Positive controls: top-level weekly-only AND list buckets=[{"id": "weekly", ...}] pass!
        for container in ("top_weekly", "list_weekly"):
            local_ok, remote_ok, _, b_id, _ = _make_r3_provider_pair(
                prov, active_used=82, spare_used=10
            )
            sp_rl = local_ok["result"]["rateLimits"][list_key][0]["rateLimits"]
            sp_rl.clear()
            sp_rl.update(status="ok", planType="pro", updatedAt=NOW_MS - 1000)
            if container == "top_weekly":
                sp_rl["weekly"] = {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS}
            else:
                sp_rl["buckets"] = [
                    {"id": "weekly", "usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS}
                ]
            rep_ok = mod.evaluate_rotation(local_ok, remote_ok, now_ms=NOW_MS)
            assert rep_ok["rotate_needed"] is True, (prov, container)
            assert rep_ok["providers"][prov]["decision"] == "ROTATE", (prov, container)
            assert rep_ok["providers"][prov]["target_account"] == b_id, (prov, container)


def test_r3_p2_b_no_borrowed_reset_for_stale_100_across_all_providers_and_orders() -> None:
    list_key_map = {
        "antigravity": "antigravityAccounts",
        "claude": "inactiveClaudeAccounts",
        "codex": "inactiveCodexAccounts",
    }
    spare_idx_map = {"antigravity": 1, "claude": 0, "codex": 0}

    for prov in ("antigravity", "claude", "codex"):
        label = "3p-weekly" if prov == "antigravity" else "weekly"
        for kind in ("mixed", "staleOnly", "noFuture", "conflicting", "genuine"):
            results: list[dict[str, Any]] = []
            for rev in (False, True):
                local, remote, _, b_id, _ = _make_r3_provider_pair(
                    prov, active_used=0, spare_used=90
                )
                high: dict[str, Any] = {
                    "id": label,
                    "usedPercent": 100,
                    "updatedAt": NOW_MS - 96 * HOUR_MS,
                    "resetsAt": None,
                }
                low: dict[str, Any] = {
                    "id": label.upper(),
                    "usedPercent": 12,
                    "updatedAt": NOW_MS - 1000,
                    "resetsAt": NOW_MS + HOUR_MS,
                }
                if kind == "genuine":
                    high["resetsAt"] = low["resetsAt"]
                elif kind == "noFuture":
                    low["resetsAt"] = None
                elif kind == "conflicting":
                    high["resetsAt"] = NOW_MS + 2 * HOUR_MS
                pair = [low, high] if rev else [high, low]
                if kind == "staleOnly":
                    pair = [high]

                buckets = (
                    [
                        {
                            "id": "gemini-weekly",
                            "usedPercent": 30,
                            "updatedAt": NOW_MS - 1000,
                            "resetsAt": NOW_MS + 3 * DAY_MS,
                        }
                    ]
                    if prov == "antigravity"
                    else []
                ) + pair

                top_rl = local["result"]["rateLimits"][prov]
                top_rl.clear()
                top_rl.update(status="ok", planType="pro", updatedAt=NOW_MS - 1000, buckets=buckets)
                if prov == "antigravity":
                    act_list_rl = local["result"]["rateLimits"]["antigravityAccounts"][0][
                        "rateLimits"
                    ]
                    act_list_rl.clear()
                    act_list_rl.update(
                        status="ok", planType="pro", updatedAt=NOW_MS - 1000, buckets=buckets
                    )

                rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                row = rep["providers"][prov]
                results.append(row)
                if kind == "genuine":
                    assert rep["rotate_needed"] is True, (prov, kind, rev)
                    assert row["decision"] == "ROTATE", (prov, kind, rev)
                    assert row["selection_tier"] == "tier2_exhaustion_escape", (prov, kind, rev)
                    assert row["target_account"] == b_id, (prov, kind, rev)
                else:
                    assert rep["rotate_needed"] is False, (prov, kind, rev)
                    assert row["decision"] == "DEGRADED_HOLD", (prov, kind, rev)
                    assert row["target_account"] is None, (prov, kind, rev)
            assert results[0] == results[1], (prov, kind)

        # Conservative spare exclusion preserved: mixed 96h 100% + fresh 12% on spare stays
        # excluded from BOTH Tier 1 and Tier 2 in both orders!
        for rev in (False, True):
            local_sp, remote_sp, _, _, _ = _make_r3_provider_pair(
                prov, active_used=100, spare_used=10
            )
            high_sp = {
                "id": label,
                "usedPercent": 100,
                "updatedAt": NOW_MS - 96 * HOUR_MS,
                "resetsAt": None,
            }
            low_sp = {
                "id": label.upper(),
                "usedPercent": 12,
                "updatedAt": NOW_MS - 1000,
                "resetsAt": NOW_MS + HOUR_MS,
            }
            pair_sp = [low_sp, high_sp] if rev else [high_sp, low_sp]
            sp_buckets = (
                [
                    {
                        "id": "gemini-weekly",
                        "usedPercent": 20,
                        "updatedAt": NOW_MS - 1000,
                        "resetsAt": NOW_MS + 3 * DAY_MS,
                    }
                ]
                if prov == "antigravity"
                else []
            ) + pair_sp
            sp_rl = local_sp["result"]["rateLimits"][list_key_map[prov]][spare_idx_map[prov]][
                "rateLimits"
            ]
            sp_rl.clear()
            sp_rl.update(status="ok", planType="pro", updatedAt=NOW_MS - 1000, buckets=sp_buckets)
            rep_sp = mod.evaluate_rotation(local_sp, remote_sp, now_ms=NOW_MS)
            assert rep_sp["rotate_needed"] is False, (prov, rev)
            assert rep_sp["providers"][prov]["decision"] == "NO_HEALTHY_ALTERNATE", (prov, rev)
            assert rep_sp["providers"][prov]["tier1_eligible_count"] == 0, (prov, rev)
            assert rep_sp["providers"][prov]["tier2_escape_count"] == 0, (prov, rev)


def test_r3_p2_c_secondary_weekly_and_seven_day_long_stale_threshold() -> None:
    # 1. Long windows (secondaryWeekly, secondary_weekly, weekly, sevenDay, seven_day) use 72h
    # threshold -> 24/30/72/73h yields stale_unverified_count 0/0/0/1; session uses 24h -> 0/1/1/1.
    expected_by_key = {
        "secondaryWeekly": [0, 0, 0, 1],
        "secondary_weekly": [0, 0, 0, 1],
        "weekly": [0, 0, 0, 1],
        "sevenDay": [0, 0, 0, 1],
        "seven_day": [0, 0, 0, 1],
        "session": [0, 1, 1, 1],
    }
    for key, expected_counts in expected_by_key.items():
        observed: list[int] = []
        for age_h in (24, 30, 72, 73):
            local, remote, _, _, _ = _make_r3_provider_pair("claude", active_used=0, spare_used=10)
            t = local["result"]["rateLimits"]["claude"]
            t.clear()
            t.update(
                status="ok",
                planType="pro",
                updatedAt=NOW_MS - age_h * HOUR_MS,
                **{key: {"usedPercent": 88, "resetsAt": NOW_MS - 10_000}},
            )
            rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
            cla = rep["providers"]["claude"]
            assert cla["decision"] == "DEGRADED_HOLD", (key, age_h)
            assert cla["rotate_needed"] is False, (key, age_h)
            observed.append(cla["stale_unverified_count"])
        assert observed == expected_counts, key

    # 2. Combined primary (fresh weekly=10%) + secondary (elapsed secondaryWeekly=82%) on Claude
    # and Codex across active, soft spare, and hard spare: count=0 at 30h and count=1 at 73h!
    for prov, list_key in (
        ("claude", "inactiveClaudeAccounts"),
        ("codex", "inactiveCodexAccounts"),
    ):
        for pos, active_used in (("active", 0), ("spare", 82), ("hard", 100)):
            for age_h, expect_count in ((30, 0), (73, 1)):
                local, remote, _, _, _ = _make_r3_provider_pair(
                    prov, active_used=active_used, spare_used=10
                )
                q = (
                    local["result"]["rateLimits"][prov]
                    if pos == "active"
                    else local["result"]["rateLimits"][list_key][0]["rateLimits"]
                )
                q.clear()
                q.update(
                    status="ok",
                    planType="pro",
                    updatedAt=NOW_MS - 1000,
                    weekly={"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                    secondaryWeekly={
                        "usedPercent": 82,
                        "resetsAt": NOW_MS - 10_000,
                        "updatedAt": NOW_MS - age_h * HOUR_MS,
                    },
                )
                rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
                row = rep["providers"][prov]
                assert rep["rotate_needed"] is False, (prov, pos, age_h)
                assert row["stale_unverified_count"] == expect_count, (prov, pos, age_h)
                if pos == "active":
                    assert row["decision"] == "DEGRADED_HOLD"
                else:
                    assert row["decision"] == "NO_HEALTHY_ALTERNATE"


def test_r3_p2_d_and_nb1_documented_clock_policy_and_rounding_preserved() -> None:
    doc = mod.__doc__ or ""
    assert "as-of-t" in doc.lower() or "as-of-evaluation" in doc.lower()
    assert "exact external parity" in doc.lower()

    # Rounding policy preserved: 81.99 < 82, 81.999 -> 82.0, 99.99 < 100, 99.999 -> 100.0.
    for used, expect_rot, expect_tier in (
        (81.99, False, None),
        (81.999, True, "tier1_healthy"),
        (99.99, False, None),
        (99.999, True, "tier2_exhaustion_escape"),
    ):
        spare_used = 85.0 if used > 90.0 else 10.0
        local, remote, _, _, _ = _make_r3_provider_pair(
            "codex", active_used=used, spare_used=spare_used
        )
        rep = mod.evaluate_rotation(local, remote, now_ms=NOW_MS)
        cdx = rep["providers"]["codex"]
        assert cdx["rotate_needed"] is expect_rot, used
        assert cdx["selection_tier"] == expect_tier, used


@pytest.mark.parametrize("pretty", [False, True], ids=["compact", "pretty"])
@pytest.mark.parametrize("remote_flag", ["--remote-json", "--wsl-json"])
def test_r3_cli_and_precheck_guard_end_to_end_matrix(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    pretty: bool,
    remote_flag: str,
) -> None:
    fault_dir = tmp_path / "faults"
    env = {
        **os.environ,
        "ORCA_PRECHECK_FAULT_DIR": str(fault_dir),
        "PRECHECK_GUARD_NO_NOTIFY": "1",
    }

    def _run_both(
        name: str, local: dict[str, Any], remote: dict[str, Any], expect_rc: int
    ) -> dict[str, Any]:
        lp = tmp_path / f"{name}-local.json"
        rp = tmp_path / f"{name}-remote.json"
        lp.write_text(json.dumps(local), encoding="utf-8")
        rp.write_text(json.dumps(remote), encoding="utf-8")
        argv = ["--local-json", str(lp), remote_flag, str(rp), "--now-ms", str(NOW_MS)]
        if pretty:
            argv.append("--pretty")
        rc_direct = mod.main(argv)
        out_direct = capsys.readouterr().out
        assert rc_direct == expect_rc, name
        assert "@" not in out_direct, name
        doc_direct = json.loads(out_direct)

        cmd = [
            sys.executable,
            str(REPO_ROOT / "scripts" / "precheck_guard.py"),
            f"r3-{name}",
            "--",
            sys.executable,
            str(PRECHECK_SCRIPT),
            *argv,
        ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        assert proc.returncode == expect_rc, (name, proc.stderr)
        assert "@" not in proc.stdout, name
        assert not (fault_dir / f"precheck-fault-r3-{name}.json").exists(), name
        doc_guard = json.loads(proc.stdout)
        assert doc_guard == doc_direct, name
        return doc_direct

    # 1. Failing negative: orphanQuotaCollisionCard (exit 1, collision & card preserved).
    loc_o, rem_o, _, b_o, peer_o = _make_r3_provider_pair("codex", active_used=0, spare_used=10)
    loc_o["result"]["codex"].pop("activeAccountId", None)
    loc_o["result"]["codex"]["systemDefault"] = {"hasAuth": False}
    loc_o["result"]["rateLimits"]["codex"].update(
        accountId=b_o, email=peer_o, extraUsageEnabled=True
    )
    doc_o = _run_both("orphan", loc_o, rem_o, expect_rc=1)
    assert doc_o["providers"]["codex"]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert doc_o["providers"]["codex"]["active_remote_collision"] is True
    assert doc_o["providers"]["codex"]["active_extra_usage_enabled"] is True

    # 2. Genuine Tier-1 positive: fullyAbsent (exit 0, tier1_healthy).
    loc_a, rem_a, _, b_a, _ = _make_r3_provider_pair("codex", active_used=0, spare_used=10)
    loc_a["result"]["codex"].pop("activeAccountId", None)
    loc_a["result"]["codex"]["systemDefault"] = {"hasAuth": False}
    loc_a["result"]["rateLimits"].pop("codex", None)
    doc_a = _run_both("absent-t1", loc_a, rem_a, expect_rc=0)
    assert doc_a["providers"]["codex"]["decision"] == "ROTATE"
    assert doc_a["providers"]["codex"]["selection_tier"] == "tier1_healthy"
    assert doc_a["providers"]["codex"]["target_account"] == b_a

    # 3. Failing negative (both input orders): joinEpoch-mixed (exit 1, DEGRADED_HOLD).
    for rev in (False, True):
        loc_m, rem_m, _, _, _ = _make_r3_provider_pair("claude", active_used=0, spare_used=90)
        high = {
            "id": "weekly",
            "usedPercent": 100,
            "updatedAt": NOW_MS - 96 * HOUR_MS,
            "resetsAt": None,
        }
        low = {
            "id": "WEEKLY",
            "usedPercent": 12,
            "updatedAt": NOW_MS - 1000,
            "resetsAt": NOW_MS + HOUR_MS,
        }
        t_m = loc_m["result"]["rateLimits"]["claude"]
        t_m.clear()
        t_m.update(
            status="ok",
            planType="pro",
            updatedAt=NOW_MS - 1000,
            buckets=[low, high] if rev else [high, low],
        )
        doc_m = _run_both(f"mixed-{int(rev)}", loc_m, rem_m, expect_rc=1)
        assert doc_m["providers"]["claude"]["decision"] == "DEGRADED_HOLD"

    # 4. Genuine Tier-2 positive (both input orders): joinEpoch-genuine -> tier2_exhaustion_escape!
    for rev in (False, True):
        loc_g, rem_g, _, b_g, _ = _make_r3_provider_pair("claude", active_used=0, spare_used=90)
        high_g = {
            "id": "weekly",
            "usedPercent": 100,
            "updatedAt": NOW_MS - 96 * HOUR_MS,
            "resetsAt": NOW_MS + HOUR_MS,
        }
        low_g = {
            "id": "WEEKLY",
            "usedPercent": 12,
            "updatedAt": NOW_MS - 1000,
            "resetsAt": NOW_MS + HOUR_MS,
        }
        t_g = loc_g["result"]["rateLimits"]["claude"]
        t_g.clear()
        t_g.update(
            status="ok",
            planType="pro",
            updatedAt=NOW_MS - 1000,
            buckets=[low_g, high_g] if rev else [high_g, low_g],
        )
        doc_g = _run_both(f"genuine-t2-{int(rev)}", loc_g, rem_g, expect_rc=0)
        assert doc_g["providers"]["claude"]["decision"] == "ROTATE"
        assert doc_g["providers"]["claude"]["selection_tier"] == "tier2_exhaustion_escape"
        assert doc_g["providers"]["claude"]["target_account"] == b_g

    # 5. P1-2 CLI/guard negative (rawFalse -> exit 1) & positive (sectionTrue -> exit 0).
    loc_rf, rem_rf, _, _, _ = _make_r3_provider_pair("claude", active_used=82, spare_used=10)
    loc_rf["result"]["claude"]["accounts"] = loc_rf["result"]["claude"]["accounts"][:1]
    loc_rf["result"]["claude"].pop("systemDefault", None)
    loc_rf["result"]["rateLimits"]["inactiveClaudeAccounts"] = [
        {
            "accountId": "system",
            "email": "sys-raw@example.invalid",
            "organizationUuid": "org-sys-raw",
            "hasAuth": False,
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 1000,
                "weekly": {"usedPercent": 10, "resetsAt": NOW_MS + 3 * DAY_MS},
                "extraUsage": {"enabled": False},
            },
        }
    ]
    doc_rf = _run_both("raw-false", loc_rf, rem_rf, expect_rc=1)
    assert doc_rf["providers"]["claude"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert doc_rf["providers"]["claude"]["target_account"] is None

    loc_rf["result"]["claude"]["systemDefault"] = {"hasAuth": True}
    loc_rf["result"]["rateLimits"]["inactiveClaudeAccounts"][0].pop("hasAuth", None)
    doc_st = _run_both("section-true", loc_rf, rem_rf, expect_rc=0)
    assert doc_st["providers"]["claude"]["decision"] == "ROTATE"
    assert doc_st["providers"]["claude"]["target_account"] == "system"


_R4_LISTS = {
    "antigravity": "antigravityAccounts",
    "claude": "inactiveClaudeAccounts",
    "codex": "inactiveCodexAccounts",
}
_R4_ROUTES = [(provider, "named") for provider in _R4_LISTS] + [
    (provider, route) for provider in ("claude", "codex") for route in ("system", "legacy")
]


def _r4_pair(
    provider: str, route: str = "named", spare: int = 10
) -> tuple[dict[str, Any], dict[str, Any], str]:
    local, remote, _, target, _ = _make_r3_provider_pair(
        provider, active_used=100, spare_used=spare
    )
    root = local["result"]
    section = root[provider]
    rows = root["rateLimits"][_R4_LISTS[provider]]
    row = rows[1 if provider == "antigravity" else 0]
    rows[:] = [row]
    account = section["accounts"][1]
    section["accounts"] = section["accounts"][:2]
    row.update(email=account["email"], hasAuth=True)
    if route != "named":
        target = "system"
        alias = f"{provider}-system-default"
        row["accountId"] = alias
        section["accounts"].pop()
        if route == "system":
            section["systemDefault"] = {
                "provider": provider,
                "hasAuth": True,
                "id": alias,
                "accountId": target,
                "email": row["email"],
            }
        else:
            section["systemDefaultEmail"] = row["email"]
            section["systemDefaultOrganizationUuid"] = "synthetic-system-org"
    return root, remote["result"], target


def _r4_orders(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return payload, json.loads(
        json.dumps(payload), object_pairs_hook=lambda pairs: dict(reversed(pairs))
    )


def _r4_hold(local: dict[str, Any], peer: dict[str, Any], provider: str) -> None:
    for ordered in _r4_orders(local):
        report = mod.evaluate_rotation(ordered, peer, now_ms=NOW_MS)
        info = report["providers"][provider]
        assert not report["rotate_needed"] and not report["rotations"]
        assert info["target_account"] is None
        assert info["tier1_eligible_count"] == info["tier2_escape_count"] == 0


@pytest.mark.parametrize(("provider", "route"), _R4_ROUTES)
@pytest.mark.parametrize(
    ("spare", "tier"), [(10, "tier1_healthy"), (90, "tier2_exhaustion_escape")]
)
def test_r4_positive_registered_routes(provider: str, route: str, spare: int, tier: str) -> None:
    local, peer, target = _r4_pair(provider, route, spare)
    for ordered in _r4_orders(local):
        info = mod.evaluate_rotation(ordered, peer, now_ms=NOW_MS)["providers"][provider]
        assert (info["decision"], info["target_account"], info["selection_tier"]) == (
            "ROTATE",
            target,
            tier,
        )


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("veto", [{"subject": "shared"}, {"extraUsageEnabled": True}])
def test_r4_monotonic_disputed_spare_cannot_trigger_rotation(
    provider: str, veto: dict[str, Any]
) -> None:
    local, peer, active, _, _ = _make_r3_provider_pair(provider, active_used=10)
    peer["result"][provider]["accounts"][0]["subject"] = "shared"
    rows = local["result"]["rateLimits"][_R4_LISTS[provider]]
    nested = dict(veto)
    rows.append({"id": "x", "rateLimits": nested})
    before = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert before["decision"] == "HEALTHY_HOLD"
    nested["id"] = active
    for ordered in _r4_orders(local):
        info = mod.evaluate_rotation(ordered, peer, now_ms=NOW_MS)["providers"][provider]
        assert not info["rotate_needed"]
        assert info["active_remote_collision"] or info["active_extra_usage_enabled"]


@pytest.mark.parametrize("provider", _R4_LISTS)
def test_r4_monotonic_peer_nested_provider_cannot_erase_collision(provider: str) -> None:
    local, peer, _ = _r4_pair(provider)
    local[provider]["accounts"][1]["subject"] = "shared"
    peer[provider]["accounts"][0].pop("subject", None)
    nested = {"subject": "shared"}
    peer["rateLimits"][_R4_LISTS[provider]] = [
        {"accountId": peer[provider]["activeAccountId"], "rateLimits": nested}
    ]
    _r4_hold(local, peer, provider)
    nested["provider"] = "foreign"
    _r4_hold(local, peer, provider)
    assert (
        mod._hash_identity("subject", "shared")
        in mod.extract_wsl_active_hashes(peer, NOW_MS)[provider]
    )


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("carrier", ["outer", "nested"])
def test_r4_monotonic_provider_conflict_preserves_peer_veto(provider: str, carrier: str) -> None:
    local, peer, target = _r4_pair(provider)
    rows = local["rateLimits"][_R4_LISTS[provider]]
    shared = "shared-synthetic-subject"
    peer[provider]["accounts"][0]["subject"] = shared
    disputed: dict[str, Any] = {"accountId": target, "rateLimits": {"subject": shared}}
    rows.append(disputed)
    _r4_hold(local, peer, provider)
    record = disputed if carrier == "outer" else disputed["rateLimits"]
    record["provider"] = "foreign"
    _r4_hold(local, peer, provider)
    snap = next(
        s
        for s in mod._extract_provider_accounts_detail(local, provider, NOW_MS).snapshots
        if s.target == target
    )
    assert snap.has_binding_conflict
    assert mod._hash_identity("subject", shared) in snap.identity_hashes


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("foreign", [False, True])
def test_r4_negative_outer_x_nested_b_and_disjoint_third(provider: str, foreign: bool) -> None:
    local, peer, target = _r4_pair(provider)
    rows = local["rateLimits"][_R4_LISTS[provider]]
    accounts = local[provider]["accounts"]
    clean_quota = rows[0]["rateLimits"]
    accounts.append({"id": "x", "email": "synthetic-x"})
    rows.append({"id": "x", "rateLimits": clean_quota})
    nested = {"id": target, "subject": "disputed"}
    if foreign:
        nested["provider"] = "foreign"
    rows.append({"id": "x", "rateLimits": nested})
    for reverse in (False, True):
        if reverse:
            rows.reverse()
        _r4_hold(local, peer, provider)
        for active in ("x", target):
            local[provider]["activeAccountId"] = local[provider]["selectedAccountId"] = active
            hashes = mod.extract_wsl_active_hashes(local, NOW_MS)
            assert mod._hash_identity("subject", "disputed") in hashes[provider]
        local[provider]["activeAccountId"] = local[provider]["selectedAccountId"] = accounts[0][
            "id"
        ]
    accounts.append({"id": "third", "email": "synthetic-third"})
    rows.append({"id": "third", "rateLimits": clean_quota})
    info = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert info["target_account"] == "third"
    assert info["tier1_eligible_count"] == 1


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("id_key", ["accountId", "id"])
def test_r4_negative_quota_cannot_register_spare(provider: str, id_key: str) -> None:
    local, peer, target = _r4_pair(provider)
    row = local["rateLimits"][_R4_LISTS[provider]][0]
    row.pop("accountId")
    row[id_key] = target
    assert (
        mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]["target_account"]
        == target
    )
    local[provider]["accounts"].pop()
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("alias", [None, "system", "qualified"])
def test_r4_negative_top_quota_cannot_register_active_system(
    provider: str, alias: str | None
) -> None:
    local, peer, _ = _r4_pair(provider)
    local[provider].pop("activeAccountId")
    top = local["rateLimits"][provider]
    top["email"] = "synthetic-top"
    if alias:
        top["id"] = "system" if alias == "system" else f"{provider}-system-default"
    _r4_hold(local, peer, provider)
    info = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert info["active_short_id"] is None
    assert info["decision"] == "PEER_UNVERIFIED_HOLD"


@pytest.mark.parametrize(("provider", "route"), _R4_ROUTES)
@pytest.mark.parametrize("denial", ["hasAuth", "authenticated"])
def test_r4_negative_section_denial(provider: str, route: str, denial: str) -> None:
    for spare in (10, 90):
        local, peer, _ = _r4_pair(provider, route, spare)
        local[provider][denial] = False
        _r4_hold(local, peer, provider)


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize(
    "mutation",
    [
        {"provider": "foreign"},
        {"id": "other", "accountId": "other"},
        {"id": "other"},
        {"accountId": "other"},
        {"id": []},
        {"accountId": " "},
    ],
)
def test_r4_negative_misbound_system_grant(provider: str, mutation: dict[str, Any]) -> None:
    local, peer, _ = _r4_pair(provider, "system")
    local[provider]["systemDefault"].update(mutation)
    local[provider]["systemDefaultEmail"] = local[provider]["systemDefault"]["email"]
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize(("provider", "route"), _R4_ROUTES)
def test_r4_monotonic_multiple_defects(provider: str, route: str) -> None:
    local, peer, _ = _r4_pair(provider, route)
    row = local["rateLimits"][_R4_LISTS[provider]][0]
    row["rateLimits"]["subject"] = "shared"
    peer[provider]["accounts"][0]["subject"] = "shared"
    _r4_hold(local, peer, provider)
    if route == "system":
        grant = local[provider]["systemDefault"]
        grant["id"] = "other"
        _r4_hold(local, peer, provider)
        grant["provider"] = "foreign"
    elif route == "named":
        local[provider]["accounts"].pop()
    else:
        local[provider].pop("systemDefaultEmail")
        local[provider].pop("systemDefaultOrganizationUuid")
    _r4_hold(local, peer, provider)
    for key in ("hasAuth", "authenticated"):
        local[provider][key] = False
        _r4_hold(local, peer, provider)
    row["rateLimits"].update(provider="foreign", accountId="other")
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("field", ["id", "accountId", "provider"])
def test_r4_monotonic_invalid_grant_is_not_absence(provider: str, field: str) -> None:
    local, peer, _ = _r4_pair(provider)
    local[provider].pop("activeAccountId")
    local["rateLimits"].pop(provider)
    grant = {"hasAuth": True, "email": "synthetic-active", "provider": provider}
    local[provider]["systemDefault"] = grant
    before = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert before["decision"] == "DEGRADED_HOLD"
    grant[field] = "other"
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("denial", ["hasAuth", "authenticated"])
def test_r4_negative_peer_section_denial(provider: str, denial: str) -> None:
    local, peer, _ = _r4_pair(provider)
    peer[provider]["accounts"][0]["hasAuth"] = True
    peer[provider][denial] = False
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize(("provider", "family"), [("claude", "codex"), ("codex", "opus")])
@pytest.mark.parametrize("key", ["name", "group", "id", "family"])
def test_r4_negative_foreign_window_family(provider: str, family: str, key: str) -> None:
    local, peer, _ = _r4_pair(provider)
    quota = local["rateLimits"][_R4_LISTS[provider]][0]["rateLimits"]
    quota["weekly"][key] = family
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("container", ["top", "list"])
def test_r4_negative_contradictory_window_family(provider: str, container: str) -> None:
    local, peer, _ = _r4_pair(provider)
    quota = local["rateLimits"][_R4_LISTS[provider]][0]["rateLimits"]
    bad = {
        "id": "weekly",
        "group": "Gemini",
        "name": "Third-party",
        "usedPercent": 5,
        "resetsAt": NOW_MS + DAY_MS,
    }
    if container == "top":
        quota["weekly"] = bad
    else:
        quota.pop("weekly", None)
        quota.setdefault("buckets", []).append(bad)
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize(
    ("decision", "exit_code"),
    [("HEALTHY_HOLD", 1), ("NO_HEALTHY_ALTERNATE", 1), ("PEER_UNVERIFIED_HOLD", 1), ("ROTATE", 0)],
)
def test_r4_quiet_v2_guard_exit(tmp_path: Path, decision: str, exit_code: int) -> None:
    local, peer, _ = _r4_pair("codex")
    if decision == "HEALTHY_HOLD":
        local["rateLimits"]["codex"]["weekly"]["usedPercent"] = 10
    elif decision == "NO_HEALTHY_ALTERNATE":
        local["codex"]["authenticated"] = False
    elif decision == "PEER_UNVERIFIED_HOLD":
        peer.pop("codex")
    lp, rp = tmp_path / "local.json", tmp_path / "peer.json"
    lp.write_text(json.dumps(local))
    rp.write_text(json.dumps(peer))
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "precheck_guard.py"),
            "r4",
            "--",
            sys.executable,
            str(PRECHECK_SCRIPT),
            "--local-json",
            str(lp),
            "--remote-json",
            str(rp),
            "--now-ms",
            str(NOW_MS),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "ORCA_PRECHECK_FAULT_DIR": str(tmp_path),
            "PRECHECK_GUARD_NO_NOTIFY": "1",
        },
    )
    assert proc.returncode == exit_code, proc.stderr
    report = json.loads(proc.stdout)
    assert report["schema_version"] == "tier0.mac-account-rotation-precheck.v2"
    assert report["providers"]["codex"]["decision"] == decision
    assert not list(tmp_path.glob("precheck-fault*"))


# ---------------------------------------------------------------------------
# R5 Regression Controls (4 P1 + 3 P2 from independent Codex R5 review)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_r5_p1_1_malformed_peer_quota_container_holds_unverified(provider: str, spare: int) -> None:
    local, peer, _ = _r4_pair(provider, spare=spare)
    list_key = _R4_LISTS[provider]
    peer_active_id = peer[provider].get("activeAccountId") or peer[provider].get(
        "selectedAccountId"
    )
    peer[provider]["accounts"][0].pop("subject", None)
    shared_subject = "shared-peer-spare-sub"
    local["rateLimits"][list_key][0]["rateLimits"]["subject"] = shared_subject
    collision_row = {
        "accountId": peer_active_id,
        "subject": shared_subject,
        "rateLimits": {"status": "ok", "updatedAt": NOW_MS - 1000},
    }

    # Well-formed list preserves shared-subject collision veto -> NO_HEALTHY_ALTERNATE.
    peer["rateLimits"][list_key] = [collision_row]
    rep_list = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_list["providers"][provider]["peer_verified"] is True
    assert rep_list["providers"][provider]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert rep_list["providers"][provider]["rotate_needed"] is False

    # Malformed non-list quota container (single dict) MUST hold PEER_UNVERIFIED_HOLD.
    peer["rateLimits"][list_key] = collision_row
    rep_bad = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row_bad = rep_bad["providers"][provider]
    assert row_bad["decision"] == "PEER_UNVERIFIED_HOLD"
    assert row_bad["peer_verified"] is False
    assert row_bad["rotate_needed"] is False
    assert row_bad["target_account"] is None

    # Malformed non-dict top-level provider rateLimits container also holds PEER_UNVERIFIED_HOLD.
    peer["rateLimits"][list_key] = []
    peer["rateLimits"][provider] = ["not-a-dict"]
    rep_bad_top = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_bad_top["providers"][provider]["decision"] == "PEER_UNVERIFIED_HOLD"
    assert rep_bad_top["providers"][provider]["peer_verified"] is False


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("veto_kind", ["denied", "shared_subject", "extra_usage"])
def test_r5_p1_2_misbound_system_grant_retains_named_account_vetoes(
    provider: str, spare: int, veto_kind: str
) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    grant: dict[str, Any] = {"id": "system", "accountId": target}
    if veto_kind == "denied":
        grant["hasAuth"] = False
    elif veto_kind == "shared_subject":
        grant["subject"] = "shared-peer-sub"
        peer[provider]["accounts"][0]["subject"] = "shared-peer-sub"
    else:
        grant["extraUsageEnabled"] = True
    local[provider]["systemDefault"] = grant

    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] in ("NO_HEALTHY_ALTERNATE", "PEER_UNVERIFIED_HOLD")

    # An unrelated third registered disjoint spare remains selectable.
    third_id = f"{provider[:3]}-3333-cccc"
    local[provider]["accounts"].append(
        {"id": third_id, "email": f"{provider}-third@example.invalid", "hasAuth": True}
    )
    spare_row = copy.deepcopy(local["rateLimits"][_R4_LISTS[provider]][0])
    spare_row["accountId"] = third_id
    spare_row["email"] = f"{provider}-third@example.invalid"
    local["rateLimits"][_R4_LISTS[provider]].append(spare_row)
    rep_third = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_third["providers"][provider]["decision"] == "ROTATE"
    assert rep_third["providers"][provider]["target_account"] == third_id


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("variant", ["string_has_auth", "empty_grant_with_legacy"])
def test_r5_p1_3_unresolved_system_auth_does_not_manufacture_absence(
    provider: str, spare: int, variant: str
) -> None:
    local, peer, _ = _r4_pair(provider, spare=spare)
    local[provider].pop("activeAccountId", None)
    local["rateLimits"].pop(provider, None)
    spare_email = local[provider]["accounts"][1]["email"]
    if variant == "string_has_auth":
        local[provider]["systemDefault"] = {"hasAuth": "true", "email": spare_email}
    else:
        local[provider]["systemDefault"] = {}
        local[provider]["systemDefaultEmail"] = spare_email

    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] in ("DEGRADED_HOLD", "PEER_UNVERIFIED_HOLD")
    assert "active_target_conflict" in row["reasons"]
    assert "no_active_account" not in row["reasons"]

    # Positive control: explicit boolean denial (hasAuth=False) with no active pointer is absence.
    local[provider]["systemDefault"] = {"hasAuth": False}
    local[provider].pop("systemDefaultEmail", None)
    rep_pos = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_pos["providers"][provider]["decision"] == "ROTATE"
    assert "no_active_account" in rep_pos["providers"][provider]["reasons"]


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("container", ["top", "list"])
def test_r5_p1_4_quota_window_account_binding_validated(
    provider: str, spare: int, container: str
) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    active_id = local[provider].get("activeAccountId") or local[provider].get("selectedAccountId")
    quota = local["rateLimits"][_R4_LISTS[provider]][0]["rateLimits"]

    if container == "top":
        if provider == "antigravity":
            # Antigravity buckets live in buckets[]; test top-level weekly with foreign accountId.
            quota["weekly"] = {
                "usedPercent": spare,
                "resetsAt": NOW_MS + DAY_MS,
                "family": "gemini",
                "accountId": active_id,
            }
        else:
            quota["weekly"]["accountId"] = active_id
    else:
        if provider == "antigravity":
            quota["buckets"][0]["accountId"] = active_id
        else:
            win = dict(quota.pop("weekly"))
            win["id"] = "weekly"
            win["accountId"] = active_id
            quota["buckets"] = [win]

    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] in ("NO_HEALTHY_ALTERNATE", "PEER_UNVERIFIED_HOLD")

    # Positive control: window accountId matching spare target (preserving bucket id) succeeds.
    if container == "top":
        quota["weekly"]["accountId"] = target
    elif provider == "antigravity":
        quota["buckets"][0]["accountId"] = target
    else:
        quota["buckets"][0]["accountId"] = target
    rep_ok = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_ok["providers"][provider]["decision"] == "ROTATE"
    assert rep_ok["providers"][provider]["target_account"] == target


@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_r5_p2_1_contradictory_weekly_family_metadata_rejected(spare: int) -> None:
    local, peer, _ = _r4_pair("antigravity", spare=spare)
    quota = local["rateLimits"]["antigravityAccounts"][0]["rateLimits"]
    quota.pop("planType", None)
    quota.pop("buckets", None)
    quota["weekly"] = {
        "usedPercent": spare,
        "resetsAt": NOW_MS + DAY_MS,
        "family": "gemini-daily",
    }
    quota["secondaryWeekly"] = {
        "usedPercent": spare,
        "resetsAt": NOW_MS + DAY_MS,
        "family": "3p-daily",
    }
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"]["antigravity"]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] == "NO_HEALTHY_ALTERNATE"


@pytest.mark.parametrize("provider", _R4_LISTS)
def test_r5_p2_2_malformed_status_does_not_manufacture_hard_trigger(provider: str) -> None:
    local, peer, _ = _r4_pair(provider, spare=10)
    top_rl = local["rateLimits"][provider]
    top_rl["status"] = ["ok"]
    for val in top_rl.values():
        if isinstance(val, dict) and "usedPercent" in val:
            val["usedPercent"] = 10
    for b in top_rl.get("buckets", []):
        if isinstance(b, dict) and "usedPercent" in b:
            b["usedPercent"] = 10

    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] == "DEGRADED_HOLD"
    assert row["active_status"] == "unknown"


def test_r5_p2_3_corrupt_utf8_and_overflow_int_preserve_structured_quiet_v2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local, peer, _ = _r4_pair("codex", spare=10)
    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    good_peer = tmp_path / "peer.json"
    good_peer.write_text(json.dumps(peer), encoding="utf-8")

    # 1. Invalid UTF-8 in local JSON returns exit 1 + structured v2 LOCAL_DATA_INVALID.
    rc_utf8 = mod.main(
        ["--local-json", str(bad_utf8), "--remote-json", str(good_peer), "--now-ms", str(NOW_MS)]
    )
    out_utf8 = capsys.readouterr().out
    assert rc_utf8 == 1
    doc_utf8 = json.loads(out_utf8)
    assert doc_utf8["schema_version"] == "tier0.mac-account-rotation-precheck.v2"
    assert doc_utf8["overall_status"] == "LOCAL_DATA_INVALID"

    # 2. Invalid UTF-8 in remote JSON returns exit 1 + structured v2 PEER_UNVERIFIED_HOLD.
    good_local = tmp_path / "local.json"
    good_local.write_text(json.dumps(local), encoding="utf-8")
    rc_rem = mod.main(
        ["--local-json", str(good_local), "--remote-json", str(bad_utf8), "--now-ms", str(NOW_MS)]
    )
    out_rem = capsys.readouterr().out
    assert rc_rem == 1
    doc_rem = json.loads(out_rem)
    assert doc_rem["overall_status"] == "PEER_UNVERIFIED_HOLD"

    # 3. Overflow integer (10**400) in usedPercent returns exit 1 + structured v2 quiet JSON.
    overflow_local = copy.deepcopy(local)
    overflow_local["rateLimits"]["codex"]["weekly"]["usedPercent"] = 10**400
    ov_path = tmp_path / "overflow.json"
    ov_path.write_text(json.dumps(overflow_local), encoding="utf-8")
    rc_ov = mod.main(
        ["--local-json", str(ov_path), "--remote-json", str(good_peer), "--now-ms", str(NOW_MS)]
    )
    out_ov = capsys.readouterr().out
    assert rc_ov == 1
    doc_ov = json.loads(out_ov)
    assert doc_ov["schema_version"] == "tier0.mac-account-rotation-precheck.v2"
    assert doc_ov["rotate_needed"] is False
    assert doc_ov["providers"]["codex"]["decision"] == "DEGRADED_HOLD"


# ---------------------------------------------------------------------------
# R6 Regression Controls (5 residual edge cases from independent Codex R6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", _R4_LISTS)
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_r6_p1_1_malformed_nested_peer_rate_limits_holds_unverified(
    provider: str, spare: int
) -> None:
    local, peer, _ = _r4_pair(provider, spare=spare)
    list_key = _R4_LISTS[provider]
    peer_active_id = peer[provider].get("activeAccountId") or peer[provider].get(
        "selectedAccountId"
    )
    peer[provider]["accounts"][0].pop("subject", None)
    shared_subject = "nested-peer-shared-sub"
    local["rateLimits"][list_key][0]["rateLimits"]["subject"] = shared_subject

    # Well-formed nested dict preserves collision veto -> NO_HEALTHY_ALTERNATE.
    peer["rateLimits"][list_key] = [
        {"accountId": peer_active_id, "rateLimits": {"subject": shared_subject}}
    ]
    rep_ok = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_ok["providers"][provider]["peer_verified"] is True
    assert rep_ok["providers"][provider]["decision"] == "NO_HEALTHY_ALTERNATE"

    # Malformed nested list MUST hold PEER_UNVERIFIED_HOLD (never rotate!).
    peer["rateLimits"][list_key] = [
        {"accountId": peer_active_id, "rateLimits": [{"subject": shared_subject}]}
    ]
    rep_bad = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row_bad = rep_bad["providers"][provider]
    assert row_bad["decision"] == "PEER_UNVERIFIED_HOLD"
    assert row_bad["peer_verified"] is False
    assert row_bad["rotate_needed"] is False
    assert row_bad["target_account"] is None


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_r6_p1_2_misbound_system_grant_snake_case_account_id_veto(
    provider: str, spare: int
) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    local[provider]["systemDefault"] = {
        "id": "system",
        "account_id": target,
        "hasAuth": False,
        "extraUsageEnabled": True,
    }
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] in ("NO_HEALTHY_ALTERNATE", "PEER_UNVERIFIED_HOLD")

    # Unrelated third disjoint spare remains selectable.
    third_id = f"{provider[:3]}-4444-dddd"
    local[provider]["accounts"].append(
        {"id": third_id, "email": f"{provider}-third-r6@example.invalid", "hasAuth": True}
    )
    spare_row = copy.deepcopy(local["rateLimits"][_R4_LISTS[provider]][0])
    spare_row["accountId"] = third_id
    spare_row["email"] = f"{provider}-third-r6@example.invalid"
    local["rateLimits"][_R4_LISTS[provider]].append(spare_row)
    rep_third = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_third["providers"][provider]["decision"] == "ROTATE"
    assert rep_third["providers"][provider]["target_account"] == third_id


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("flag_val", [True, None], ids=["true_no_id", "null_flag"])
def test_r6_p1_3_section_level_system_default_has_auth_holds_without_absence(
    provider: str, spare: int, flag_val: Any
) -> None:
    local, peer, _ = _r4_pair(provider, spare=spare)
    local[provider].pop("activeAccountId", None)
    local[provider].pop("systemDefault", None)
    local[provider].pop("systemDefaultEmail", None)
    local[provider].pop("systemDefaultOrganizationUuid", None)
    local["rateLimits"].pop(provider, None)
    local[provider]["systemDefaultHasAuth"] = flag_val

    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert "no_active_account" not in row["reasons"]

    # Positive control: explicit boolean denial (False) remains valid absence.
    local[provider]["systemDefaultHasAuth"] = False
    rep_pos = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_pos["providers"][provider]["decision"] == "ROTATE"
    assert "no_active_account" in rep_pos["providers"][provider]["reasons"]


@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("mode", ["alongside_valid_buckets", "explicit_paid_plan", "active_100"])
def test_r6_p2_1_contradictory_weekly_family_rejected_before_aggregation(
    spare: int, mode: str
) -> None:
    local, peer, _ = _r4_pair("antigravity", spare=spare)
    if mode == "active_100":
        # Active has healthy buckets plus a contradictory 100% weekly window -> MUST NOT rotate.
        top_rl = local["rateLimits"]["antigravity"]
        for b in top_rl.get("buckets", []):
            b["usedPercent"] = 10
        top_rl["weekly"] = {
            "usedPercent": 100,
            "resetsAt": NOW_MS + DAY_MS,
            "family": "gemini-daily",
        }
        rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
        row = rep["providers"]["antigravity"]
        assert row["rotate_needed"] is False
        assert row["target_account"] is None
        assert row["decision"] == "DEGRADED_HOLD"
        return

    quota = local["rateLimits"]["antigravityAccounts"][0]["rateLimits"]
    if mode == "alongside_valid_buckets":
        quota.pop("planType", None)
    else:
        quota["planType"] = "pro"
        quota.pop("buckets", None)
    quota["weekly"] = {
        "usedPercent": spare,
        "resetsAt": NOW_MS + DAY_MS,
        "family": "gemini-daily",
    }
    quota["secondaryWeekly"] = {
        "usedPercent": spare,
        "resetsAt": NOW_MS + DAY_MS,
        "family": "3p-daily",
    }
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"]["antigravity"]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] == "NO_HEALTHY_ALTERNATE"


def test_r6_p2_3_live_acquisition_decode_errors_and_unpaired_surrogate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Live local acquisition UnicodeDecodeError -> structured local_json_decode_error.
    def _raise_utf8(*_args: Any, **_kwargs: Any) -> Any:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")

    monkeypatch.setattr(mod.subprocess, "run", _raise_utf8)
    loc_p, loc_err = mod._acquire_local_orca(5)
    assert loc_p is None
    assert loc_err == "local_json_decode_error"

    rem_p, rem_err = mod._fetch_wsl_orca("user@100.64.0.1", 22, 5, 5)
    assert rem_p is None
    assert rem_err == "remote_json_decode_error"

    # 2. Oversized int string (>4300 digits) in live stdout -> structured decode error.
    huge_json = '{"ok": true, "x": ' + ("9" * 5000) + "}"
    fake_proc = subprocess.CompletedProcess(
        args=["orca"], returncode=0, stdout=huge_json, stderr=""
    )
    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: fake_proc)
    loc_p2, loc_err2 = mod._acquire_local_orca(5)
    assert loc_p2 is None
    assert loc_err2 == "local_json_decode_error"

    rem_p2, rem_err2 = mod._fetch_wsl_orca("user@100.64.0.1", 22, 5, 5)
    assert rem_p2 is None
    assert rem_err2 == "remote_json_decode_error"

    # 3. Escaped unpaired surrogate in identity field never raises UnicodeEncodeError.
    local, peer, _ = _r4_pair("codex", spare=10)
    local["codex"]["accounts"][1]["subject"] = "surrogate-\ud800-id"
    peer["codex"]["accounts"][0]["subject"] = "surrogate-\ud800-id"
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep["providers"]["codex"]["rotate_needed"] is False
    assert rep["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"


# ---------------------------------------------------------------------------
# R7 Regression Controls (bidirectional system auth, numeric weekly & currentAccount)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_r7_p1_bidirectional_contradictory_system_auth_holds(provider: str, spare: int) -> None:
    local, peer, _ = _r4_pair(provider, spare=spare)
    local[provider].pop("activeAccountId", None)
    local[provider].pop("systemDefaultEmail", None)
    local[provider].pop("systemDefaultOrganizationUuid", None)
    local["rateLimits"].pop(provider, None)
    spare_email = local[provider]["accounts"][1]["email"]

    # Direction A: section False vs grant hasAuth=True -> MUST hold (no_active_account blocked).
    local[provider]["systemDefaultHasAuth"] = False
    local[provider]["systemDefault"] = {"hasAuth": True, "email": spare_email}
    rep_a = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row_a = rep_a["providers"][provider]
    assert row_a["rotate_needed"] is False
    assert row_a["target_account"] is None
    assert "no_active_account" not in row_a["reasons"]

    # Direction B: grant hasAuth=True vs grant authenticated=False -> MUST hold.
    local[provider].pop("systemDefaultHasAuth", None)
    local[provider]["systemDefault"] = {
        "hasAuth": True,
        "authenticated": False,
        "email": spare_email,
    }
    rep_b = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_b["providers"][provider]["rotate_needed"] is False
    assert "no_active_account" not in rep_b["providers"][provider]["reasons"]

    # Positive control: standalone systemDefaultHasAuth=False without grant -> genuine absence.
    local[provider].pop("systemDefault", None)
    local[provider]["systemDefaultHasAuth"] = False
    rep_pos = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    assert rep_pos["providers"][provider]["decision"] == "ROTATE"
    assert "no_active_account" in rep_pos["providers"][provider]["reasons"]


@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
@pytest.mark.parametrize("mode", ["alongside_valid_buckets", "explicit_paid_plan", "active_100"])
@pytest.mark.parametrize(
    "bad_id",
    ["gemini-daily", "gemini-not-7d", "gemini-short", "gemini-5-hour", "gemini-30-days"],
)
@pytest.mark.parametrize(
    ("unit_key", "unit_val"),
    [("windowMinutes", 10080), ("windowSeconds", 604800)],
)
def test_r7_p2_numeric_weekly_contradicting_daily_text_rejected(
    spare: int, mode: str, bad_id: str, unit_key: str, unit_val: int
) -> None:
    local, peer, _ = _r4_pair("antigravity", spare=spare)
    bad_bucket = {
        "id": bad_id,
        "group": "Gemini",
        unit_key: unit_val,
        "usedPercent": 100 if mode == "active_100" else spare,
        "resetsAt": NOW_MS + DAY_MS,
    }
    if mode == "active_100":
        top_rl = local["rateLimits"]["antigravity"]
        for b in top_rl.get("buckets", []):
            b["usedPercent"] = 10
        top_rl.setdefault("buckets", []).append(bad_bucket)
        rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
        row = rep["providers"]["antigravity"]
        assert row["rotate_needed"] is False
        assert row["target_account"] is None
        assert row["decision"] == "DEGRADED_HOLD"
        return

    quota = local["rateLimits"]["antigravityAccounts"][0]["rateLimits"]
    if mode == "alongside_valid_buckets":
        quota.pop("planType", None)
    else:
        quota["planType"] = "pro"
    quota.setdefault("buckets", []).append(bad_bucket)
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"]["antigravity"]
    assert row["rotate_needed"] is False
    assert row["target_account"] is None
    assert row["decision"] == "NO_HEALTHY_ALTERNATE"


@pytest.mark.parametrize("provider", _R4_LISTS)
def test_r7_nb_malformed_peer_current_account_holds_unverified(provider: str) -> None:
    local, peer, _ = _r4_pair(provider, spare=10)
    peer[provider]["currentAccount"] = ["not-a-dict"]
    rep = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    row = rep["providers"][provider]
    assert row["decision"] == "PEER_UNVERIFIED_HOLD"
    assert row["peer_verified"] is False
    assert row["rotate_needed"] is False
    assert row["target_account"] is None


@pytest.mark.parametrize(
    ("provider", "foreign"), [("antigravity", "claude"), ("claude", "codex"), ("codex", "claude")]
)
@pytest.mark.parametrize(
    ("spare", "tier"), [(10, "tier1_healthy"), (90, "tier2_exhaustion_escape")]
)
@pytest.mark.parametrize("side", ["local", "peer"])
def test_item472_foreign_section(
    provider: str,
    foreign: str,
    spare: int,
    tier: str,
    side: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    local[provider]["provider"] = peer[provider]["provider"] = provider

    def run() -> tuple[int, dict[str, Any]]:
        args = ["--now-ms", str(NOW_MS)]
        for name, payload in (("local", local), ("remote", peer)):
            path = tmp_path / f"{name}.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            args.extend([f"--{name}-json", str(path)])
        rc = mod.main(args)
        return rc, json.loads(capsys.readouterr().out)

    rc, report = run()
    info = report["providers"][provider]
    assert (rc, info["decision"], info["selection_tier"]) == (0, "ROTATE", tier)
    assert info["target_account"] == target

    section = local[provider] if side == "local" else peer[provider]
    section["provider"] = foreign
    rc, report = run()
    info = report["providers"][provider]
    expected = "LOCAL_DATA_INVALID" if side == "local" else "PEER_UNVERIFIED_HOLD"
    assert (rc, info["decision"]) == (1, expected)
    assert info["target_account"] is None
    assert not report["rotate_needed"] and not report["rotations"]


@pytest.mark.parametrize(
    ("provider", "native", "foreign"),
    [
        ("claude", "opus", "codex"),
        ("claude", "sonnet", "spark"),
        ("codex", "codex", "opus"),
        ("codex", "spark", "sonnet"),
        ("codex", "codex", "haiku"),
        ("antigravity", "weekly", "codex"),
        ("antigravity", "weekly", "opus"),
    ],
)
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_item472_foreign_quota_key(provider: str, native: str, foreign: str, spare: int) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    quota = local["rateLimits"][_R4_LISTS[provider]][0]["rateLimits"]
    quota[native] = {"usedPercent": spare, "resetsAt": NOW_MS + DAY_MS}
    control = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert control["target_account"] == target

    quota[foreign] = dict(quota[native])
    info = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert info["decision"] == "NO_HEALTHY_ALTERNATE"
    assert f"foreign_quota_key:{foreign}" in info["reasons"]
    _r4_hold(local, peer, provider)


@pytest.mark.parametrize(
    ("provider", "alias"),
    [
        ("claude", "codex-system-default"),
        ("codex", "claude-system-default"),
        ("antigravity", "claude-system-default"),
        ("antigravity", "codex-system-default"),
    ],
)
@pytest.mark.parametrize("spare", [10, 90], ids=["tier1", "tier2"])
def test_item472_foreign_system_alias(provider: str, alias: str, spare: int) -> None:
    local, peer, target = _r4_pair(provider, spare=spare)
    control = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert control["target_account"] == target

    local[provider]["accounts"][1]["id"] = alias
    local["rateLimits"][_R4_LISTS[provider]][0]["accountId"] = alias
    info = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"][provider]
    assert info["decision"] == "NO_HEALTHY_ALTERNATE"
    assert "foreign_system_alias" in info["reasons"]
    _r4_hold(local, peer, provider)


def test_w43e_codex_prolite_plan_recognized_and_free_rejected() -> None:
    local, peer, target = _r4_pair("codex", spare=37)
    local["codex"]["accounts"][1]["planType"] = "prolite"
    local["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["planType"] = "prolite"
    report = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)
    cdx = report["providers"]["codex"]
    assert cdx["decision"] == "ROTATE"
    assert cdx["target_account"] == target
    assert cdx["tier1_eligible_count"] == 1
    assert cdx["select_command"] == [
        "orca",
        "account",
        "select",
        "--agent",
        "codex",
        "--account",
        target,
        "--json",
    ]
    assert cdx["select_command_shell"] == (
        f"orca account select --agent codex --account {target} --json"
    )

    # Negative control: prolite_free must still be rejected as unpaid.
    local["codex"]["accounts"][1]["planType"] = "prolite_free"
    local["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["planType"] = "prolite_free"
    neg = mod.evaluate_rotation(local, peer, now_ms=NOW_MS)["providers"]["codex"]
    assert neg["decision"] == "NO_HEALTHY_ALTERNATE"
    assert neg["tier1_eligible_count"] == 0


def test_w43e_claude_fable_weekly_decoupled_50pct_cap() -> None:
    # Active Claude weekly=78% (< 82%) with fableWeekly=100% MUST keep Opus healthy (no rotation),
    # while reporting Fable over-cap independently.
    local = _make_payload(
        claude_active_wk=78,
        claude_sys_wk=20,
        claude_active_email="mac-opus-only@example.invalid",
        claude_active_org="org-mac-opus-only",
    )
    r = local["result"]
    r["rateLimits"]["claude"]["fableWeekly"] = {
        "usedPercent": 100,
        "windowMinutes": 10080,
        "resetsAt": NOW_MS + 2 * DAY_MS,
    }
    r["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"]["fableWeekly"] = {
        "usedPercent": 10,
        "windowMinutes": 10080,
        "resetsAt": NOW_MS + 4 * DAY_MS,
    }
    report = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)
    cla = report["providers"]["claude"]
    assert cla["decision"] == "HEALTHY_HOLD"
    assert cla["rotate_needed"] is False
    assert cla["active_max_used_pct"] == 78.0
    assert cla["active_fable_used_pct"] == 100.0
    assert cla["active_fable_over_cap"] is True
    assert cla["active_fable_eligible"] is False
    assert cla["fable_threshold_pct"] == 50.0
    assert cla["fable_eligible_alternates_count"] == 1

    # Exact 50.0% boundary is eligible; 50.01% is over cap.
    r["rateLimits"]["claude"]["fableWeekly"]["usedPercent"] = 50.0
    at_cap = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "claude"
    ]
    assert at_cap["active_fable_eligible"] is True
    assert at_cap["active_fable_over_cap"] is False

    r["rateLimits"]["claude"]["fableWeekly"]["usedPercent"] = 50.01
    over_cap = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "claude"
    ]
    assert over_cap["active_fable_eligible"] is False
    assert over_cap["active_fable_over_cap"] is True

    # Standby with fableWeekly=80% stays in Opus tier1, excluded from fable_eligible_alternates.
    r["rateLimits"]["inactiveClaudeAccounts"][0]["rateLimits"]["fableWeekly"]["usedPercent"] = 80
    alt_over = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "claude"
    ]
    assert alt_over["tier1_eligible_count"] >= 1
    assert alt_over["fable_eligible_alternates_count"] == 0

    # Negative control: stale fableWeekly sub-bucket must NOT taint Opus is_stale,
    # while failing closed on active_fable_eligible and flagging over-cap > 50%.
    r["rateLimits"]["claude"]["fableWeekly"] = {
        "usedPercent": 90,
        "windowMinutes": 10080,
        "updatedAt": NOW_MS - 10 * DAY_MS,
        "resetsAt": NOW_MS + 2 * DAY_MS,
    }
    stale_fable = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "claude"
    ]
    assert stale_fable["decision"] == "HEALTHY_HOLD"
    assert stale_fable["active_is_stale"] is False
    assert stale_fable["active_fable_eligible"] is False
    assert stale_fable["active_fable_over_cap"] is True

    # Negative control: fableWeekly on Codex is rejected as a foreign quota key.
    cdx_local, cdx_peer, _ = _r4_pair("codex", spare=10)
    cdx_local["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["fableWeekly"] = {
        "usedPercent": 10,
        "resetsAt": NOW_MS + DAY_MS,
    }
    cdx_neg = mod.evaluate_rotation(cdx_local, cdx_peer, now_ms=NOW_MS)["providers"]["codex"]
    assert cdx_neg["decision"] == "NO_HEALTHY_ALTERNATE"
    assert "foreign_quota_key:fableweekly" in cdx_neg["reasons"]

    for bad_fable in (0.0, -5.0, 100.1, True, float("nan")):
        with pytest.raises(ValueError, match="fable_threshold_pct"):
            mod.evaluate_rotation(
                local, _make_remote_payload(), fable_threshold_pct=bad_fable, now_ms=NOW_MS
            )


def test_w43e_antigravity_14312_issue68348_standby_unread_distinct_from_errors() -> None:
    local = _make_payload(agy_active_3p_wk=100, claude_active=None, codex_active_wk=20)
    r = local["result"]
    # Replace inactive AGY rows with Orca 1.4.312 #68348 null rateLimits + inactiveAntigravityReads.
    r["antigravity"]["accounts"] = [
        {"id": "agy-1111-aaaa", "email": "mac-agy-1@example.invalid", "subject": "sub-agy-1"},
        {"id": "agy-2222-bbbb", "email": "mac-agy-2@example.invalid", "subject": "sub-agy-2"},
        {"id": "agy-3333-cccc", "email": "mac-agy-3@example.invalid", "subject": "sub-agy-3"},
    ]
    r["rateLimits"]["antigravityAccounts"] = [
        {
            "accountId": "agy-1111-aaaa",
            "active": True,
            "selected": True,
            "rateLimits": r["rateLimits"]["antigravity"],
        },
        {"accountId": "agy-2222-bbbb", "active": False, "rateLimits": None},
        {"accountId": "agy-3333-cccc", "active": False, "rateLimits": None},
    ]
    r["rateLimits"]["inactiveAntigravityReads"] = [
        {"accountId": "agy-2222-bbbb", "status": "not-read"},
        {"accountId": "agy-3333-cccc", "status": "not-read"},
    ]
    report = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)
    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "NO_HEALTHY_ALTERNATE"
    assert agy["rotate_needed"] is False
    assert agy["error_accounts_count"] == 0
    assert agy["standby_unread_count"] == 2
    assert agy["standby_unread_short_ids"] == ["agy-2222", "agy-3333"]
    assert agy["tier1_eligible_count"] == 0

    # Negative control: explicit hasAuth=False is a real auth error, not standby_unread.
    r["antigravity"]["accounts"][2]["hasAuth"] = False
    neg_auth = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "antigravity"
    ]
    assert neg_auth["standby_unread_count"] == 1
    assert neg_auth["standby_unread_short_ids"] == ["agy-2222"]
    assert neg_auth["error_accounts_count"] == 1

    # Negative control: inactiveAntigravityReads status="error" is NOT standby_unread.
    r["antigravity"]["accounts"][2]["hasAuth"] = True
    r["rateLimits"]["inactiveAntigravityReads"][1]["status"] = "error"
    neg_err_status = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)[
        "providers"
    ]["antigravity"]
    assert neg_err_status["standby_unread_count"] == 1
    assert neg_err_status["error_accounts_count"] == 1

    # Negative control (R1 P1): `not-read` row carrying failureKind / signedOutAt / error /
    # usageMetadata fault keys MUST NOT be classified as clean standby_unread.
    r["rateLimits"]["inactiveAntigravityReads"][1] = {
        "accountId": "agy-3333-cccc",
        "status": "not-read",
        "failureKind": "stale-token",
        "signedOutAt": "2026-12-16T00:00:00Z",
    }
    neg_fault = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "antigravity"
    ]
    assert neg_fault["standby_unread_count"] == 1
    assert neg_fault["standby_unread_short_ids"] == ["agy-2222"]
    assert neg_fault["error_accounts_count"] == 1

    # usageMetadata fault keys on a `not-read` row also stay in error_accounts_count.
    r["rateLimits"]["inactiveAntigravityReads"][1] = {
        "accountId": "agy-3333-cccc",
        "status": "not-read",
        "usageMetadata": {"authFailureAccount": "agy-3333-cccc", "unverifiableOwner": True},
    }
    neg_meta = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "antigravity"
    ]
    assert neg_meta["standby_unread_count"] == 1
    assert neg_meta["error_accounts_count"] == 1

    # Duplicate rows for same account (clean + faulted) fail closed regardless of order.
    r["rateLimits"]["inactiveAntigravityReads"] = [
        {"accountId": "agy-2222-bbbb", "status": "not-read"},
        {"accountId": "agy-3333-cccc", "status": "not-read"},
        {"accountId": "agy-3333-cccc", "status": "not-read", "error": "token_expired"},
    ]
    neg_dup = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "antigravity"
    ]
    assert neg_dup["standby_unread_count"] == 1
    assert neg_dup["error_accounts_count"] == 1

    # Negative control: malformed inactiveAntigravityReads fails closed as LOCAL_DATA_INVALID.
    r["rateLimits"]["inactiveAntigravityReads"] = "bad-type"
    neg_bad = mod.evaluate_rotation(local, _make_remote_payload(), now_ms=NOW_MS)["providers"][
        "antigravity"
    ]
    assert neg_bad["decision"] == "LOCAL_DATA_INVALID"


def test_w43e_idle_drain_strategy_master_exclusions_and_select_command() -> None:
    local = _make_payload(codex_active_wk=90, codex_alt_wk=37)
    r = local["result"]
    # alt1 is 37% (+2d), idle alt2 is 0% (+6d), and excluded synthetic seat cdx-excl is 0% (+1d).
    r["codex"]["accounts"].extend(
        [
            {
                "id": "e4a11dc2-4ea0-4d8f-b5c7-deadb99c4f9e",
                "email": "cdx-idle-pro@example.invalid",
                "providerAccountId": "prov-cdx-idle-pro",
            },
            {
                "id": "cdx-excl-9999-aaaa",
                "email": "cdx-master-excl@example.invalid",
                "providerAccountId": "prov-cdx-master-excl",
            },
        ]
    )
    r["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["planType"] = "prolite"
    r["rateLimits"]["inactiveCodexAccounts"][0]["rateLimits"]["weekly"]["resetsAt"] = (
        NOW_MS + 2 * DAY_MS
    )
    r["rateLimits"]["inactiveCodexAccounts"].extend(
        [
            {
                "accountId": "e4a11dc2-4ea0-4d8f-b5c7-deadb99c4f9e",
                "rateLimits": {
                    "status": "ok",
                    "planType": "pro",
                    "updatedAt": NOW_MS - 30_000,
                    "weekly": {"usedPercent": 0, "resetsAt": NOW_MS + 6 * DAY_MS},
                },
            },
            {
                "accountId": "cdx-excl-9999-aaaa",
                "rateLimits": {
                    "status": "ok",
                    "planType": "pro",
                    "updatedAt": NOW_MS - 30_000,
                    "weekly": {"usedPercent": 0, "resetsAt": NOW_MS + DAY_MS},
                },
            },
        ]
    )

    # With host-supplied exclusions enforced: cdx-excl is blocked despite 0% and earliest reset.
    earliest = mod.evaluate_rotation(
        local,
        _make_remote_payload(),
        now_ms=NOW_MS,
        selection_strategy="earliest-reset",
        exclude_prefixes=("cdx-excl",),
        enforce_master_exclusions=True,
    )
    assert earliest["master_exclusions_enforced"] is True
    assert earliest["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"
    assert earliest["providers"]["codex"]["excluded_candidates_count"] >= 1
    assert earliest["providers"]["claude"]["target_account"] != "system"

    # With idle-drain strategy: 0% Pro e4a11dc2 beats 37% ProLite cdx-2222-bbbb!
    idle = mod.evaluate_rotation(
        local,
        _make_remote_payload(),
        now_ms=NOW_MS,
        selection_strategy="idle-drain",
        exclude_prefixes=("cdx-excl",),
        enforce_master_exclusions=True,
    )
    cdx_idle = idle["providers"]["codex"]
    assert cdx_idle["decision"] == "ROTATE"
    assert cdx_idle["target_account"] == "e4a11dc2-4ea0-4d8f-b5c7-deadb99c4f9e"
    assert cdx_idle["target_short_id"] == "e4a11dc2"
    assert cdx_idle["target_max_used_pct"] == 0.0
    assert cdx_idle["select_command_shell"] == (
        "orca account select --agent codex --account e4a11dc2-4ea0-4d8f-b5c7-deadb99c4f9e --json"
    )
    assert [alt["short_id"] for alt in cdx_idle["idle_healthy_alternates"]] == [
        "e4a11dc2",
        "cdx-2222",
    ]
    assert any(
        cmd["provider"] == "codex"
        and cmd["target_short_id"] == "e4a11dc2"
        and cmd["select_command_shell"] == cdx_idle["select_command_shell"]
        for cmd in idle["rotation_commands"]
    )

    with pytest.raises(ValueError, match="selection_strategy"):
        mod.evaluate_rotation(
            local, _make_remote_payload(), now_ms=NOW_MS, selection_strategy="invalid-mode"
        )
    with pytest.raises(ValueError, match="exclude_prefixes"):
        mod.evaluate_rotation(
            local,
            _make_remote_payload(),
            now_ms=NOW_MS,
            exclude_prefixes=("user@example.invalid",),
        )
    assert mod._build_select_command("codex", "-malicious-flag") == (None, None)


def test_w43e_clean_perspective_zero_hardcoded_owner_uuids_and_env_file_exclusions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Layer-A clean-perspective invariant: standing default contains only generic 'system'.
    standing = mod.MASTER_STANDING_EXCLUSIONS
    assert standing == frozenset({"system"})

    local = _make_payload(codex_active_wk=90, codex_alt_wk=37)
    r = local["result"]
    r["codex"]["accounts"].append(
        {
            "id": "cdx-excl-9999-aaaa",
            "email": "cdx-env-excl@example.invalid",
            "providerAccountId": "prov-cdx-env-excl",
        }
    )
    r["rateLimits"]["inactiveCodexAccounts"].append(
        {
            "accountId": "cdx-excl-9999-aaaa",
            "rateLimits": {
                "status": "ok",
                "planType": "pro",
                "updatedAt": NOW_MS - 30_000,
                "weekly": {"usedPercent": 0, "resetsAt": NOW_MS + DAY_MS},
            },
        }
    )
    local_p = tmp_path / "env_excl.json"
    local_p.write_text(json.dumps(local), encoding="utf-8")

    # 1. Host-supplied env var ORCA_ACCOUNT_EXCLUDE_PREFIXES excludes synthetic prefix cleanly.
    monkeypatch.setenv("ORCA_ACCOUNT_EXCLUDE_PREFIXES", "cdx-excl, system")
    rc_env = mod.main(
        [
            "--local-json",
            str(local_p),
            "--local-only",
            "--strategy",
            "idle-drain",
            "--now-ms",
            str(NOW_MS),
        ]
    )
    assert rc_env == 0
    rep_env = json.loads(capsys.readouterr().out)
    assert rep_env["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"
    assert "cdx-excl" in rep_env["excluded_prefixes"]
    monkeypatch.delenv("ORCA_ACCOUNT_EXCLUDE_PREFIXES", raising=False)

    # 2. --exclude-file supports comments & newline/comma lists and rejects emails fail-closed.
    excl_file = tmp_path / "exclusions.txt"
    excl_file.write_text("# local standing exclusions\ncdx-excl\n", encoding="utf-8")
    rc_file = mod.main(
        [
            "--local-json",
            str(local_p),
            "--local-only",
            "--exclude-file",
            str(excl_file),
            "--strategy",
            "idle-drain",
            "--now-ms",
            str(NOW_MS),
        ]
    )
    assert rc_file == 0
    rep_file = json.loads(capsys.readouterr().out)
    assert rep_file["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"
    assert "cdx-excl" in rep_file["excluded_prefixes"]

    bad_file = tmp_path / "bad_exclusions.txt"
    bad_file.write_text("bad@example.invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="exclude_prefixes"):
        mod.main(
            [
                "--local-json",
                str(local_p),
                "--local-only",
                "--exclude-file",
                str(bad_file),
                "--now-ms",
                str(NOW_MS),
            ]
        )

    with pytest.raises(ValueError, match="exclude_file unreadable"):
        mod.main(
            [
                "--local-json",
                str(local_p),
                "--local-only",
                "--exclude-file",
                str(tmp_path / "missing.txt"),
                "--now-ms",
                str(NOW_MS),
            ]
        )


def test_w43e_local_only_mode_and_ssh_config_port_remote_orca_bin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _forbid_ssh(*_a: Any, **_kw: Any) -> tuple[dict[str, Any] | None, str | None]:
        raise AssertionError("SSH must not run in --local-only mode")

    monkeypatch.setattr(mod, "_fetch_wsl_orca", _forbid_ssh)
    payload = _make_payload(codex_active_wk=95, codex_alt_wk=0, claude_active_wk=95)
    local_p = tmp_path / "local_only.json"
    local_p.write_text(json.dumps(payload), encoding="utf-8")

    rc = mod.main(
        [
            "--local-json",
            str(local_p),
            "--local-only",
            "--strategy",
            "idle-drain",
            "--now-ms",
            str(NOW_MS),
        ]
    )
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["peer_mode"] == "local_only"
    assert report["cross_host_collision_checked"] is False
    assert report["master_exclusions_enforced"] is True
    assert report["providers"]["codex"]["peer_verified"] is False
    assert report["providers"]["codex"]["peer_unverified_reason"] == "local_only_no_remote_peer"
    assert report["providers"]["codex"]["decision"] == "ROTATE"
    assert report["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"
    # Local-only auto-enforces MASTER exclusions, so claude-system-default is excluded!
    assert report["providers"]["claude"]["target_account"] != "system"

    # Negative control (R1 P0): unverified cross-host peer MUST report cross_host_unverified
    # and cross_host_collision_checked=False (never false-green cross_host_verified).
    unverified = mod.evaluate_rotation(
        payload,
        None,
        now_ms=NOW_MS,
        wsl_reachable=False,
        wsl_error="remote_ssh_target_unconfigured",
        local_only=False,
    )
    assert unverified["overall_status"] == "PEER_UNVERIFIED_HOLD"
    assert unverified["peer_mode"] == "cross_host_unverified"
    assert unverified["cross_host_collision_checked"] is False
    assert unverified["providers"]["codex"]["peer_verified"] is False

    # Restore _fetch_wsl_orca and verify port=None omits -p and uses $HOME/.local/bin/orca.
    monkeypatch.undo()
    seen_cmds: list[list[str]] = []

    class _DummyProc:
        returncode = 0
        stdout = '{"ok": true}'

    def _fake_run(cmd: list[str], **_kw: Any) -> _DummyProc:
        seen_cmds.append(cmd)
        return _DummyProc()

    monkeypatch.setattr(mod.subprocess, "run", _fake_run)
    loaded, err = mod._fetch_wsl_orca("noesis", None, 5, 15)
    assert err is None and loaded == {"ok": True}
    assert "-p" not in seen_cmds[-1]
    assert "$HOME/.local/bin/orca" in seen_cmds[-1][-1]

    # Explicit safe remote_orca_bin works; shell-injection payload is rejected fail-closed!
    loaded2, err2 = mod._fetch_wsl_orca(
        "noesis", None, 5, 15, remote_orca_bin="/usr/local/bin/orca"
    )
    assert err2 is None and loaded2 == {"ok": True}
    assert seen_cmds[-1][-1] == "/usr/local/bin/orca account list --json"

    bad_loaded, bad_err = mod._fetch_wsl_orca(
        "noesis", None, 5, 15, remote_orca_bin="orca; rm -rf /"
    )
    assert bad_loaded is None and bad_err == "remote_orca_bin_invalid"

    tilde_loaded, tilde_err = mod._fetch_wsl_orca(
        "noesis", None, 5, 15, remote_orca_bin="~otheruser/bin/orca"
    )
    assert tilde_loaded is None and tilde_err == "remote_orca_bin_invalid"
