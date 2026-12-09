"""Unit tests for scripts/mac_account_rotation_precheck.py."""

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
    agy_alt1_reset: int = NOW_MS + 4 * DAY_MS,
    agy_alt2_wk: int = 76,
    agy_alt2_reset: int = NOW_MS - DAY_MS,
    agy_alt2_updated: int = NOW_MS - 2 * DAY_MS,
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
    codex_active_wk: int = 100,
    codex_alt_wk: int = 100,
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
                            "updatedAt": NOW_MS - 10_000,
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "usedPercent": agy_alt1_wk,
                                    "resetsAt": agy_alt1_reset,
                                },
                                {
                                    "id": "3p-weekly",
                                    "usedPercent": 28,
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


def test_claude_remote_collision_rotates_to_disjoint_system_and_codex_stays_idle() -> None:
    report = mod.evaluate_rotation(_make_payload(), _make_remote_payload(), now_ms=NOW_MS)
    assert report["schema_version"] == mod.SCHEMA_VERSION
    assert report["rotate_needed"] is True
    assert report["remote_reachable"] is True

    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "HEALTHY_HOLD"
    assert agy["rotate_needed"] is False

    cla = report["providers"]["claude"]
    assert cla["decision"] == "ROTATE"
    assert cla["rotate_needed"] is True
    assert cla["active_remote_collision"] is True
    assert cla["target_account"] == "system"
    assert cla["target_short_id"] == "system"

    cdx = report["providers"]["codex"]
    assert cdx["decision"] == "NO_HEALTHY_ALTERNATE"
    assert cdx["rotate_needed"] is False
    assert cdx["eligible_alternates_count"] == 0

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
        ["--local-json", str(local_p), "--remote-json", str(remote_p), "--now-ms", str(NOW_MS)]
    )
    assert rc == 1
    out = capsys.readouterr().out
    assert "@" not in out
    parsed = json.loads(out)
    assert parsed["rotate_needed"] is False
    assert parsed["providers"]["claude"]["decision"] == "HEALTHY_HOLD"
    assert parsed["providers"]["claude"]["active_short_id"] == "system"
    assert parsed["providers"]["antigravity"]["decision"] == "HEALTHY_HOLD"


def test_antigravity_crosses_82_excludes_remote_active_and_uses_earliest_reset() -> None:
    report = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=82, claude_active=None),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report["rotate_needed"] is True
    agy = report["providers"]["antigravity"]
    assert agy["decision"] == "ROTATE"
    assert agy["target_account"] == "agy-2222-bbbb"
    assert agy["eligible_alternates_count"] == 2


def test_codex_extra_usage_card_guard_excludes_paid_card_candidate() -> None:
    report = mod.evaluate_rotation(
        _make_payload(claude_active=None, codex_alt_wk=10, codex_alt_extra=True),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report["providers"]["codex"]["decision"] == "NO_HEALTHY_ALTERNATE"
    assert report["providers"]["codex"]["rotate_needed"] is False

    report_ok = mod.evaluate_rotation(
        _make_payload(claude_active=None, codex_alt_wk=10, codex_alt_extra=False),
        _make_remote_payload(),
        now_ms=NOW_MS,
    )
    assert report_ok["providers"]["codex"]["decision"] == "ROTATE"
    assert report_ok["providers"]["codex"]["target_account"] == "cdx-2222-bbbb"


def test_offline_remote_unreachable_graceful_fallback() -> None:
    report = mod.evaluate_rotation(
        _make_payload(agy_active_3p_wk=85),
        None,
        now_ms=NOW_MS,
        wsl_reachable=False,
        wsl_error="remote_ssh_timeout_15s",
    )
    assert report["remote_reachable"] is False
    assert report["remote_error"] == "remote_ssh_timeout_15s"
    assert report["providers"]["claude"]["decision"] == "HEALTHY_HOLD"
    assert report["providers"]["antigravity"]["decision"] == "ROTATE"


def test_active_error_status_triggers_rotation() -> None:
    report = mod.evaluate_rotation(
        _make_payload(claude_active="cla-1111-aaaa", claude_active_status="error"),
        None,
        now_ms=NOW_MS,
    )
    cla = report["providers"]["claude"]
    assert cla["decision"] == "ROTATE"
    assert "active_status_error" in cla["reasons"]
    assert cla["target_account"] == "system"


def test_unconfigured_remote_target_never_uses_hardcoded_private_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ORCA_REMOTE_SSH_TARGET", raising=False)
    monkeypatch.delenv("WSL_SSH_TARGET", raising=False)
    args = mod._parse_args([])
    assert args.remote_target == ""
    payload, err = mod._fetch_wsl_orca("", 2222, 5, 15)
    assert payload is None
    assert err == "remote_ssh_target_unconfigured"
