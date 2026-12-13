"""Unit and negative-control tests for scripts/mac_account_rotation_precheck.py."""

from __future__ import annotations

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
    agy_alt2_reset: int = NOW_MS - DAY_MS,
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
    # Active hard-exhausted (100%), alt1 fresh at 90% (Tier 2), alt2 stale at 0% (Tier 2).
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

    # Distinct no-active (active is None) semantics remain preserved and rotate safely.
    payload_no_active = _make_payload(agy_active=None, claude_active=None)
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
    # accounts[0] carries a disjoint subject only (both without and with a different local id).
    for cur_row in (
        {"email": "remote-agy@example.invalid"},
        {"id": "fallback-different-id", "email": "remote-agy@example.invalid"},
    ):
        p_cur = _make_payload(claude_active=None)
        p_cur["result"]["antigravity"]["accounts"][0] = {
            "id": "agy-1111-aaaa",
            "subject": "sub-mac-only",
        }
        p_cur["result"]["rateLimits"]["antigravityAccounts"][0].pop("email", None)
        p_cur["result"]["antigravity"]["currentAccount"] = cur_row
        rep_cur = mod.evaluate_rotation(p_cur, _make_remote_payload(), now_ms=NOW_MS)
        assert rep_cur["providers"]["antigravity"]["active_remote_collision"] is True, cur_row
        assert rep_cur["providers"]["antigravity"]["decision"] == "ROTATE", cur_row
        assert rep_cur["providers"]["antigravity"]["target_account"] == "agy-2222-bbbb", cur_row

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
