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
    # Valid canonical native `xerj --prefix <v1-scope>` commands (status/search/autoindex/dry-run).
    for argv in (
        [
            "xerj",
            "status",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-mac-sota-ecosystem",
            "--json",
        ],
        [
            "xerj",
            "status",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-agy-sota-convergence",
            "--json",
        ],
        [
            "xerj",
            "search",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-mac-sota-ecosystem",
            "loopback",
        ],
        [
            "xerj",
            "search",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-agy-sota-convergence",
            "ADR-0006",
        ],
        [
            "xerj",
            "autoindex",
            ".",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-mac-sota-ecosystem",
            "--no-graph",
            "--state-dir",
            "~/.xerj/autoindex-v1/v1-mac-sota-ecosystem",
            "--disable-feedback",
        ],
        [
            "xerj",
            "autoindex",
            ".",
            "--url",
            "http://127.0.0.1:9200",
            "--prefix",
            "v1-agy-sota-convergence",
            "--no-graph",
            "--state-dir",
            dryrun_state,
            "--disable-feedback",
            "--dry-run",
        ],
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


def _copy_audited_consumer_docs(dst_repo: Path) -> None:
    for rel in (
        "docs/adr/ADR-0003.md",
        "AGENTS.md",
        "README.md",
        "plugins/general-research-rag/README.md",
        "plugins/general-research-rag/rules/AGENTS.md",
        "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md",
    ):
        dst = dst_repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)


def test_audit_repo_rejects_bare_prose_mentions_and_requires_scoped_code_usage(
    tmp_path: Path,
) -> None:
    """PR #68 follow-up P2 #2: bare narrative prose must NOT satisfy --check-repo."""
    fake_repo = tmp_path / "repo"
    _copy_audited_consumer_docs(fake_repo)
    assert guard.audit_repo_xerj_consumers(fake_repo) == []

    # 1. Bare narrative prose (no code spans/blocks) in AGENTS.md must fail closed.
    agents_md = fake_repo / "AGENTS.md"
    agents_md.write_text(
        "Use v1-mac-sota-ecosystem and v1-agy-sota-convergence with --state-dir on --dry-run.\n",
        encoding="utf-8",
    )
    errs_agents = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("AGENTS.md" in err and "v1-mac-sota-ecosystem" in err for err in errs_agents), (
        errs_agents
    )
    shutil.copy2(REPO_ROOT / "AGENTS.md", agents_md)

    # 2. Substring-extended token in code span must NOT satisfy exact token check.
    agents_md.write_text(
        agents_md.read_text(encoding="utf-8").replace(
            "`v1-mac-sota-ecosystem`", "`v1-mac-sota-ecosystem-extra`"
        ),
        encoding="utf-8",
    )
    errs_sub = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("AGENTS.md" in err and "v1-mac-sota-ecosystem" in err for err in errs_sub), errs_sub
    shutil.copy2(REPO_ROOT / "AGENTS.md", agents_md)

    # 3. Bare narrative prose in SKILL.md (mentioning every token without code/CLI) must fail.
    skill_md = fake_repo / "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md"
    skill_md.write_text(
        "Remember v1-mac-sota-ecosystem, v1-agy-sota-convergence, --prefix, --no-graph, "
        "--state-dir, --disable-feedback, --dry-run, and xerj_search.\n",
        encoding="utf-8",
    )
    errs_skill_prose = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("SKILL.md" in err for err in errs_skill_prose), errs_skill_prose
    assert any("missing required scoped XERJ CLI" in err for err in errs_skill_prose), (
        errs_skill_prose
    )

    # 4. Backticked standalone tokens in SKILL.md with zero real CLI invocations must also fail.
    skill_md.write_text(
        "Tokens: `v1-mac-sota-ecosystem` `v1-agy-sota-convergence` `--prefix` "
        "`--no-graph` `--state-dir` `--disable-feedback` `--dry-run` `xerj_search`.\n",
        encoding="utf-8",
    )
    errs_skill_nocli = guard.audit_repo_xerj_consumers(fake_repo)
    assert any("missing required scoped XERJ CLI" in err for err in errs_skill_nocli), (
        errs_skill_nocli
    )

    # 5. Backticked standalone tokens in ADR-0003.md without real CLI invocations must fail.
    adr3_md = fake_repo / "docs/adr/ADR-0003.md"
    shutil.copy2(
        REPO_ROOT / "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md", skill_md
    )
    adr3_md.write_text(
        "Tokens: `--prefix v1-mac-sota-ecosystem` `--prefix v1-agy-sota-convergence` "
        "`--no-graph` `--state-dir` `--disable-feedback` `--dry-run` `xerj_search` "
        "`agy-convergence`.\n",
        encoding="utf-8",
    )
    errs_adr3_nocli = guard.audit_repo_xerj_consumers(fake_repo)
    assert any(
        "ADR-0003.md" in err and "missing required scoped XERJ CLI" in err
        for err in errs_adr3_nocli
    ), errs_adr3_nocli
    shutil.copy2(REPO_ROOT / "docs/adr/ADR-0003.md", adr3_md)

    # 6. Minimal valid SKILL.md with real scoped CLI invocations passes cleanly.
    skill_md.write_text(
        "```bash\n"
        "xerj status --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem --json\n"
        "xerj status --url http://127.0.0.1:9200 --prefix v1-agy-sota-convergence --json\n"
        'xerj search --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem "query"\n'
        "xerj autoindex . --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem "
        "--no-graph --state-dir ~/.xerj/autoindex-v1/v1-mac-sota-ecosystem --disable-feedback\n"
        "xerj autoindex . --url http://127.0.0.1:9200 --prefix v1-agy-sota-convergence "
        "--no-graph --state-dir /tmp/xerj-dryrun-state --disable-feedback --dry-run\n"
        "```\n"
        "MCP queries use `xerj_search` with explicit `prefix`.\n",
        encoding="utf-8",
    )
    assert guard.audit_repo_xerj_consumers(fake_repo) == []
