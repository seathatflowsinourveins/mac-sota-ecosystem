"""Contract tests for explicit v1 XERJ consumer scope pinning and ax* rejection."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from scripts import xerj_scope_guard as guard

REPO_ROOT = Path(__file__).resolve().parent.parent
GUARD_SCRIPT = REPO_ROOT / "scripts" / "xerj_scope_guard.py"


def test_pinned_v1_scopes_valid_and_bidirectional_disjoint_from_each_other_and_legacy() -> None:
    assert guard.PINNED_REPO_SCOPES == {
        "agy-sota-convergence": "v1-agy-sota-convergence",
        "mac-sota-ecosystem": "v1-mac-sota-ecosystem",
    }
    assert set(guard.LEGACY_PRESERVED_PREFIXES) == {
        "ax",
        "agy-convergence",
        "mac-sota-ecosystem",
    }
    assert guard.validate_scope_registry_disjointness() == []

    for repo, prefix in guard.PINNED_REPO_SCOPES.items():
        ok, reason = guard.validate_xerj_scope(prefix)
        assert ok is True and reason == "OK", f"{prefix} unexpectedly failed: {reason}"
        ok_repo, reason_repo = guard.validate_xerj_scope(prefix, repo=repo)
        assert ok_repo is True and reason_repo == "OK"
        assert guard.require_xerj_scope(prefix, repo=repo) == prefix

    # Explicit bidirectional non-overlap check between pinned v1 scopes and all legacy prefixes.
    v1_agy = "v1-agy-sota-convergence"
    v1_mac = "v1-mac-sota-ecosystem"
    assert not guard.has_bidirectional_prefix_overlap(v1_agy, v1_mac)
    assert not guard.has_bidirectional_prefix_overlap(v1_mac, v1_agy)
    for v1_scope in (v1_agy, v1_mac):
        for legacy in guard.LEGACY_PRESERVED_PREFIXES:
            assert not guard.has_bidirectional_prefix_overlap(v1_scope, legacy)
            assert not guard.has_bidirectional_prefix_overlap(legacy, v1_scope)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("ax", "ax-docs"),
        ("ax-code", "ax"),
        ("v1-mac", "v1-mac-sota-ecosystem"),
        ("v1-mac-sota-ecosystem", "v1-mac-sota-ecosystem-extra"),
        ("v1_mac_sota_ecosystem", "v1-mac-sota-ecosystem"),
        ("mac-sota-ecosystem", "mac-sota-ecosystem-v1"),
        ("agy-convergence", "agy-convergence-2"),
    ],
)
def test_bidirectional_prefix_overlap_catches_collisions(a: str, b: str) -> None:
    assert guard.has_bidirectional_prefix_overlap(a, b) is True
    assert guard.has_bidirectional_prefix_overlap(b, a) is True


@pytest.mark.parametrize(
    ("bad_scope", "expected_fragment"),
    [
        (None, "scope_missing_or_non_string"),
        (123, "scope_missing_or_non_string"),
        ("", "scope_empty_or_whitespace"),
        ("   ", "scope_empty_or_whitespace"),
        ("\t\n", "scope_empty_or_whitespace"),
        (" v1-mac-sota-ecosystem ", "scope_contains_whitespace"),
        ("v1-mac sota", "scope_contains_whitespace"),
        ("ax", "unscoped_default_ax_rejected"),
        ("ax-docs", "unscoped_default_ax_rejected"),
        ("ax-code", "unscoped_default_ax_rejected"),
        ("AX-default", "unscoped_default_ax_rejected"),
        ("ax_legacy", "unscoped_default_ax_rejected"),
        ("agy-convergence", "legacy_prefix_overlap_rejected"),
        ("agy-convergence-docs", "legacy_prefix_overlap_rejected"),
        ("mac-sota-ecosystem", "legacy_prefix_overlap_rejected"),
        ("mac-sota-ecosystem-v2", "legacy_prefix_overlap_rejected"),
        ("general-docs", "scope_must_be_canonical_v1_slug"),
        ("V1-mac-sota-ecosystem", "scope_must_be_canonical_v1_slug"),
        ("v1_mac_sota_ecosystem", "scope_must_be_canonical_v1_slug"),
        ("v1-mac", "unpinned_v1_scope_rejected"),
        ("v1-mac-sota-ecosystem-extra", "unpinned_v1_scope_rejected"),
        ("v1-other-project", "unpinned_v1_scope_rejected"),
    ],
)
def test_unscoped_ax_legacy_and_unpinned_scopes_rejected_fail_closed(
    bad_scope: object, expected_fragment: str
) -> None:
    ok, reason = guard.validate_xerj_scope(bad_scope)
    assert ok is False, f"{bad_scope!r} unexpectedly passed"
    assert expected_fragment in reason, f"{bad_scope!r}: expected {expected_fragment}, got {reason}"
    with pytest.raises(ValueError, match=expected_fragment):
        guard.require_xerj_scope(bad_scope)


def test_repo_scope_mismatch_and_sibling_overlap_registry_rejected() -> None:
    ok, reason = guard.validate_xerj_scope("v1-agy-sota-convergence", repo="mac-sota-ecosystem")
    assert ok is False
    assert "repo_scope_mismatch" in reason

    ok_unk, reason_unk = guard.validate_xerj_scope("v1-mac-sota-ecosystem", repo="unknown-repo")
    assert ok_unk is False
    assert "unknown_repo" in reason_unk

    reg_errs = guard.validate_scope_registry_disjointness(
        scopes={
            "mac-sota-ecosystem": "v1-mac-sota-ecosystem",
            "sibling-collision": "v1-mac",
        }
    )
    assert any("overlap" in err for err in reg_errs), reg_errs


def test_cli_invocation_validation_and_dry_run_throwaway_state_dir(tmp_path: Path) -> None:
    dryrun_state = str(tmp_path / "xerj-dryrun-state")
    # Valid canonical status, search, autoindex, and dry-run commands.
    for argv in (
        guard.build_scoped_cli_command("status", "mac-sota-ecosystem"),
        guard.build_scoped_cli_command("status", "agy-sota-convergence"),
        guard.build_scoped_cli_command("search", "mac-sota-ecosystem", query="loopback"),
        guard.build_scoped_cli_command("search", "agy-sota-convergence", query="ADR-0006"),
        guard.build_scoped_cli_command("autoindex", "mac-sota-ecosystem", target_path="."),
        guard.build_scoped_cli_command(
            "autoindex",
            "agy-sota-convergence",
            target_path=".",
            dry_run=True,
            dry_run_state_dir=dryrun_state,
        ),
    ):
        ok, reason = guard.validate_cli_invocation(argv)
        assert ok is True, f"{argv} failed: {reason}"

    # Rejected unscoped / ax* / legacy / missing-guard / non-throwaway dry-run commands.
    bad_cases = [
        (
            ["xerj", "status", "--url", "http://127.0.0.1:9200", "--json"],
            "unscoped_cli_missing_prefix",
        ),
        (["xerj", "search", "loopback"], "unscoped_cli_missing_prefix"),
        (["xerj", "search", "--prefix", "ax", "loopback"], "unscoped_default_ax_rejected"),
        (["xerj", "search", "--prefix=ax-docs", "loopback"], "unscoped_default_ax_rejected"),
        (["xerj", "status", "--prefix", "mac-sota-ecosystem"], "legacy_prefix_overlap_rejected"),
        (["xerj", "status", "--prefix", "agy-convergence"], "legacy_prefix_overlap_rejected"),
        (
            [
                "xerj",
                "autoindex",
                ".",
                "--prefix",
                "v1-mac-sota-ecosystem",
                "--state-dir",
                "~/.xerj/autoindex-v1/v1-mac-sota-ecosystem",
                "--disable-feedback",
            ],
            "autoindex_missing_no_graph",
        ),
        (
            [
                "xerj",
                "autoindex",
                ".",
                "--prefix",
                "v1-mac-sota-ecosystem",
                "--no-graph",
                "--state-dir",
                "~/.xerj/autoindex-v1/v1-mac-sota-ecosystem",
            ],
            "autoindex_missing_disable_feedback",
        ),
        (
            [
                "xerj",
                "autoindex",
                ".",
                "--prefix",
                "v1-mac-sota-ecosystem",
                "--no-graph",
                "--disable-feedback",
            ],
            "autoindex_missing_state_dir",
        ),
        (
            [
                "xerj",
                "autoindex",
                ".",
                "--prefix",
                "v1-mac-sota-ecosystem",
                "--no-graph",
                "--state-dir",
                "~/.xerj/autoindex-v1/v1-mac-sota-ecosystem",
                "--disable-feedback",
                "--dry-run",
            ],
            "dry_run_requires_throwaway_state_dir",
        ),
    ]
    for argv, expected in bad_cases:
        ok, reason = guard.validate_cli_invocation(argv)
        assert ok is False, f"Bad CLI command unexpectedly passed: {argv}"
        assert expected in reason, f"{argv}: expected {expected}, got {reason}"


def test_mcp_query_validation_accepts_v1_scopes_and_rejects_unscoped_or_ax() -> None:
    for good in (
        {"prefix": "v1-mac-sota-ecosystem", "query": "launchd"},
        {"prefix": "v1-agy-sota-convergence", "query": "handoff"},
        {"index": "v1-mac-sota-ecosystem-docs", "query": "launchd"},
        {"index": "v1-agy-sota-convergence-code", "query": "dispatch"},
        {
            "prefix": "v1-mac-sota-ecosystem",
            "index": "v1-mac-sota-ecosystem-docs",
            "query": "launchd",
        },
    ):
        ok, reason = guard.validate_mcp_query(good)
        assert ok is True, f"{good} failed: {reason}"

    bad_queries = [
        ({}, "unscoped_mcp_call_rejected"),
        ({"query": "launchd"}, "unscoped_mcp_call_rejected"),
        ({"prefix": None, "index": None, "query": "launchd"}, "unscoped_mcp_call_rejected"),
        ({"prefix": "", "query": "launchd"}, "scope_empty_or_whitespace"),
        ({"prefix": "   ", "query": "launchd"}, "scope_empty_or_whitespace"),
        ({"prefix": "ax", "query": "launchd"}, "unscoped_default_ax_rejected"),
        ({"prefix": "ax-docs", "query": "launchd"}, "unscoped_default_ax_rejected"),
        ({"index": "ax-code", "query": "launchd"}, "unscoped_default_ax_rejected"),
        ({"prefix": "agy-convergence", "query": "launchd"}, "legacy_prefix_overlap_rejected"),
        (
            {"index": "mac-sota-ecosystem-docs", "query": "launchd"},
            "legacy_prefix_overlap_rejected",
        ),
        (
            {
                "prefix": "v1-mac-sota-ecosystem",
                "index": "v1-agy-sota-convergence-docs",
                "query": "launchd",
            },
            "mcp_prefix_index_mismatch",
        ),
    ]
    for params, expected in bad_queries:
        ok, reason = guard.validate_mcp_query(params)
        assert ok is False, f"Unscoped/invalid MCP query unexpectedly passed: {params}"
        assert expected in reason, f"{params}: expected {expected}, got {reason}"


def test_repo_xerj_consumers_audit_passes_and_catches_regressions(tmp_path: Path) -> None:
    assert guard.audit_repo_xerj_consumers(REPO_ROOT) == []

    # Verify CLI entrypoint passes on real repo and fails closed on unscoped/ax* prefixes.
    proc_ok = subprocess.run(
        [sys.executable, str(GUARD_SCRIPT), "--check-repo"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr
    assert "XERJ_SCOPE_GUARD_OK=1" in proc_ok.stdout

    proc_valid = subprocess.run(
        [
            sys.executable,
            str(GUARD_SCRIPT),
            "--validate-prefix",
            "v1-mac-sota-ecosystem",
            "--repo",
            "mac-sota-ecosystem",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_valid.returncode == 0, proc_valid.stderr

    proc_bad = subprocess.run(
        [sys.executable, str(GUARD_SCRIPT), "--validate-prefix", "ax-docs"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bad.returncode != 0
    assert "unscoped_default_ax_rejected" in proc_bad.stderr

    # Negative regression check on synthetic repo copy with unscoped CLI command in SKILL.md.
    fake_repo = tmp_path / "repo"
    for rel in (
        "docs/adr/ADR-0003.md",
        "AGENTS.md",
        "README.md",
        "plugins/general-research-rag/README.md",
        "plugins/general-research-rag/rules/AGENTS.md",
        "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md",
    ):
        dst = fake_repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)

    assert guard.audit_repo_xerj_consumers(fake_repo) == []

    skill_path = fake_repo / "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md"
    skill_path.write_text(
        skill_path.read_text(encoding="utf-8")
        + '\n```bash\nxerj search --url http://127.0.0.1:9200 "unscoped query"\n```\n',
        encoding="utf-8",
    )
    errs_unscoped = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("unscoped_cli_missing_prefix" in err for err in errs_unscoped), errs_unscoped

    # Replace with dry-run using default ~/.xerj state dir -> must fail closed.
    shutil.copy2(
        REPO_ROOT / "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md", skill_path
    )
    dryrun_bad_cmd = (
        "\n```bash\nxerj autoindex . --prefix v1-mac-sota-ecosystem --no-graph "
        "--state-dir ~/.xerj/autoindex-v1/v1-mac-sota-ecosystem "
        "--disable-feedback --dry-run\n```\n"
    )
    skill_path.write_text(
        skill_path.read_text(encoding="utf-8") + dryrun_bad_cmd,
        encoding="utf-8",
    )
    errs_dryrun = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("dry_run_requires_throwaway_state_dir" in err for err in errs_dryrun), errs_dryrun
