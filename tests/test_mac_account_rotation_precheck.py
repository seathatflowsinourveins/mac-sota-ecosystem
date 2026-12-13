"""Unit and negative-control tests for scripts/mac_account_rotation_precheck.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from scripts import mac_account_rotation_precheck as mod

NOW_MS = 1_796_780_000_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000


def _make_payload(
    *,
    agy_active: str = "agy-1111-aaaa",
    agy_active_3p_wk: int = 76,
    agy_active_gem_wk: int = 64,
    agy_active_status: str = "ok",
    agy_alt1_wk: int = 50,
    agy_alt1_3p_wk: int = 28,
    agy_alt1_reset: int = NOW_MS + 4 * DAY_MS,
    agy_alt1_updated: int = NOW_MS - 10_000,
    agy_alt2_wk: int = 76,
    agy_alt2_reset: int = NOW_MS - DAY_MS,
    agy_alt2_updated: int = NOW_MS - 4 * DAY_MS,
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
    assert cla["selection_tier"] == "tier1"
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
    assert agy["selection_tier"] == "tier1"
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
            "selection_tier": "tier1",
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
    assert report_relaxed["providers"]["antigravity"]["selection_tier"] == "tier1"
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
    assert agy_t2["selection_tier"] == "tier2_escape"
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
    assert agy_st2["selection_tier"] == "tier2_escape"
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
