"""Dual-form (short 8-char + full 40-char) AGY governance pin drift & counterexample tests.

Verifies that all active Mac downstream AGY governance consumers converge to settled signed
AGY `main` (derived dynamically from `UPSTREAM_MAP.toml` `[agy_governance]`), while explicitly
preserving the unchanged `agy-sota-practice` v3.4.0 plugin payload stamp (`d367e1ca...` /
tree `b3d6dba6...`) and clearly labeled historical / rollback records per AGY PR #81/#82.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

STALE_AGY_GOVERNANCE_FULL_SHAS: tuple[str, ...] = (
    "d367e1cab8f90563957e62be1bf633452fe106b0",  # AGY PR #80 (valid only as plugin-stamp/history)
    "27bb4ed47eceb50422906709fde1d72f104b6e7d",  # AGY PR #81 (superseded by PR #82)
)
STALE_AGY_GOVERNANCE_SHORT_SHAS: tuple[str, ...] = tuple(
    sha[:8] for sha in STALE_AGY_GOVERNANCE_FULL_SHAS
)
STALE_AGY_ROOT_TREE_FULL_SHAS: tuple[str, ...] = (
    "5523a18b83dc9a4f360bbeb035cebe12c46428d8",  # AGY PR #80 root tree (superseded by e64a9a5d...)
)
STALE_AGY_ROOT_TREE_SHORT_SHAS: tuple[str, ...] = tuple(
    sha[:8] for sha in STALE_AGY_ROOT_TREE_FULL_SHAS
)

SHORT_SHA_GOVERNANCE_CONSUMERS: tuple[str, ...] = (
    "UPSTREAM_MAP.toml",
    "UPSTREAM.md",
    "templates/host_registry.dual_machine.json",
    "docs/adr/ADR-0001.md",
    "docs/adr/ADR-0002.md",
    "docs/adr/ADR-0004.md",
    "docs/adr/ADR-0005.md",
    "docs/adr/ADR-0007.md",
    "docs/adr/ADR-0008.md",
    "docs/adr/CATALOG.md",
)

FULL_SHA_GOVERNANCE_CONSUMERS: tuple[str, ...] = (
    "AGENTS.md",
    "UPSTREAM_MAP.toml",
    "UPSTREAM.md",
    "scripts/install-mac-foundation.sh",
    "tests/test_doctor_shim_parity.py",
    "docs/adr/ADR-0002.md",
    "docs/adr/ADR-0004.md",
    "docs/adr/ADR-0007.md",
    "docs/adr/ADR-0008.md",
)

ALL_AUDITED_CONSUMERS: tuple[str, ...] = tuple(
    sorted(
        {
            *SHORT_SHA_GOVERNANCE_CONSUMERS,
            *FULL_SHA_GOVERNANCE_CONSUMERS,
            "tests/test_creative_plugins_and_adrs.py",
        }
    )
)

_DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK: frozenset[str] = frozenset(
    {
        "docs/adr/ADR-0001.md",
        "docs/adr/ADR-0002.md",
        "docs/adr/ADR-0004.md",
        "docs/adr/ADR-0008.md",
    }
)
_HISTORICAL_OR_ROLLBACK_MARKERS: tuple[str, ...] = (
    "Historical Parity Note",
    "(Plugin-Stamp / Historical)",
    "(Plugin-Stamp / Rollback)",
    "Rollback Proof",
    "Reproducible Rollback Path",
    "Historical:",
    "Rollback:",
)
_ACTIVE_STALE_URL_RE = re.compile(
    r"github\.com/seathatflowsinourveins/agy-sota-convergence/(?:blob|commit)/"
    r"(?:" + "|".join(STALE_AGY_GOVERNANCE_FULL_SHAS) + r")\b"
)
_STALE_FULL_RE = re.compile(
    r"(?<![0-9a-fA-F])(?:"
    + "|".join((*STALE_AGY_GOVERNANCE_FULL_SHAS, *STALE_AGY_ROOT_TREE_FULL_SHAS))
    + r")(?![0-9a-fA-F])"
)
_STALE_SHORT_RE = re.compile(
    r"(?<![0-9a-fA-F])(?:"
    + "|".join((*STALE_AGY_GOVERNANCE_SHORT_SHAS, *STALE_AGY_ROOT_TREE_SHORT_SHAS))
    + r")(?![0-9a-fA-F])"
)


def _load_agy_governance_config() -> dict[str, str]:
    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    raw = upstream_cfg["agy_governance"]
    return {str(k): str(v) for k, v in raw.items()}


def _load_consumer_texts() -> dict[str, str]:
    return {rel: (REPO_ROOT / rel).read_text(encoding="utf-8") for rel in ALL_AUDITED_CONSUMERS}


def _is_allowlisted_stale_reference_line(
    *,
    rel_path: str,
    line: str,
    matched_tokens: tuple[str, ...],
    plugin_commit_sha: str,
) -> bool:
    """Return True strictly for explicitly labeled plugin-stamp, historical, or rollback lines."""
    if _ACTIVE_STALE_URL_RE.search(line):
        return False

    plugin_short = plugin_commit_sha[:8]
    only_plugin_stamp_tokens = all(
        tok in {plugin_commit_sha, plugin_short} for tok in matched_tokens
    )

    # Category A: unchanged agy-sota-practice v3.4.0 plugin payload stamp declarations
    if only_plugin_stamp_tokens:
        if rel_path == "UPSTREAM_MAP.toml" and line.strip() == (
            f'practice_plugin_commit_sha = "{plugin_commit_sha}"'
        ):
            return True
        if rel_path == "scripts/install-mac-foundation.sh" and line.strip() == (
            f'readonly AGY_PRACTICE_COMMIT_SHA="{plugin_commit_sha}"'
        ):
            return True
        if (
            rel_path == "tests/test_doctor_shim_parity.py"
            and f'sha = "{plugin_commit_sha}"' in line
            and "plugin-stamp" in line.lower()
        ):
            return True
        if rel_path in {"UPSTREAM.md", *_DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK} and (
            "plugin-stamp" in line.lower() or "pins `agy-sota-practice`" in line
        ):
            return True

    # Category B: explicitly labeled historical / rollback records inside governing ADRs
    return rel_path in _DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK and any(
        marker in line for marker in _HISTORICAL_OR_ROLLBACK_MARKERS
    )


def _validate_agy_governance_pin_consumers(
    *,
    consumer_texts: Mapping[str, str],
    gov_commit_sha: str,
    gov_short_sha: str,
    plugin_commit_sha: str,
) -> list[str]:
    """Validate dual-form (8-char short + 40-char full) AGY governance convergence across files."""
    errors: list[str] = []
    gov_short_re = re.compile(rf"(?<![0-9a-fA-F]){re.escape(gov_short_sha)}(?![0-9a-fA-F])")
    gov_full_re = re.compile(rf"(?<![0-9a-fA-F]){re.escape(gov_commit_sha)}(?![0-9a-fA-F])")

    for rel_path in SHORT_SHA_GOVERNANCE_CONSUMERS:
        text = consumer_texts[rel_path]
        has_active_short = any(
            gov_short_re.search(line)
            and not any(m in line for m in _HISTORICAL_OR_ROLLBACK_MARKERS)
            for line in text.splitlines()
        )
        if not has_active_short:
            errors.append(
                f"{rel_path}: missing active short 8-char AGY governance pin {gov_short_sha!r}"
            )

    for rel_path in FULL_SHA_GOVERNANCE_CONSUMERS:
        text = consumer_texts[rel_path]
        has_active_full = any(
            gov_full_re.search(line) and not any(m in line for m in _HISTORICAL_OR_ROLLBACK_MARKERS)
            for line in text.splitlines()
        )
        if not has_active_full:
            errors.append(
                f"{rel_path}: missing active full 40-char AGY governance pin {gov_commit_sha!r}"
            )

    for rel_path, text in sorted(consumer_texts.items()):
        for lineno, line in enumerate(text.splitlines(), start=1):
            full_hits = tuple(_STALE_FULL_RE.findall(line))
            short_hits = tuple(_STALE_SHORT_RE.findall(line))
            all_hits = (*full_hits, *short_hits)
            if not all_hits:
                continue
            if _is_allowlisted_stale_reference_line(
                rel_path=rel_path,
                line=line,
                matched_tokens=all_hits,
                plugin_commit_sha=plugin_commit_sha,
            ):
                continue
            if full_hits:
                errors.append(
                    f"{rel_path}:{lineno}: un-allowlisted stale 40-char AGY SHA(s) "
                    f"{list(full_hits)}"
                )
            if short_hits:
                errors.append(
                    f"{rel_path}:{lineno}: un-allowlisted stale 8-char AGY SHA(s) "
                    f"{list(short_hits)}"
                )

    return errors


def test_agy_governance_pin_consumers_converged_and_provenance_distinct() -> None:
    """All 14 AGY consumer files converge to governance main while preserving plugin stamp."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    gov_root_tree = agy_gov["governance_root_tree_sha"]
    gov_manifest_sha = agy_gov["manifest_file_sha256"]
    gov_root_seal = agy_gov["canonical_root_seal_sha256"]
    plugin_ver = agy_gov["practice_plugin_version"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    plugin_tree = agy_gov["practice_plugin_tree_sha"]

    assert re.fullmatch(r"[0-9a-f]{40}", gov_commit)
    assert gov_short == gov_commit[:8]
    assert re.fullmatch(r"[0-9a-f]{40}", gov_root_tree)
    assert re.fullmatch(r"[0-9a-f]{64}", gov_manifest_sha)
    assert re.fullmatch(r"[0-9a-f]{64}", gov_root_seal)
    assert re.fullmatch(r"[0-9a-f]{40}", plugin_commit)
    assert re.fullmatch(r"[0-9a-f]{40}", plugin_tree)
    # AGY PR #81/#82 provenance rule: unchanged plugin stamp stays distinct from governance main.
    assert plugin_commit != gov_commit
    assert plugin_tree != gov_root_tree

    installer_text = (REPO_ROOT / "scripts" / "install-mac-foundation.sh").read_text(
        encoding="utf-8"
    )
    assert f'readonly AGY_PRACTICE_VERSION="{plugin_ver}"' in installer_text
    assert f'readonly AGY_PRACTICE_COMMIT_SHA="{plugin_commit}"' in installer_text
    assert f'readonly AGY_PRACTICE_TREE_SHA="{plugin_tree}"' in installer_text

    consumer_texts = _load_consumer_texts()
    assert len(consumer_texts) == 14
    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert errors == [], "AGY governance pin drift detected:\n" + "\n".join(errors)


@pytest.mark.parametrize(
    "rel_path",
    [
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        "templates/host_registry.dual_machine.json",
        "docs/adr/ADR-0001.md",
        "docs/adr/ADR-0005.md",
        "docs/adr/CATALOG.md",
    ],
)
@pytest.mark.parametrize("stale_short", STALE_AGY_GOVERNANCE_SHORT_SHAS)
def test_short_sha_consumer_stale_mutation_counterexamples(
    rel_path: str,
    stale_short: str,
) -> None:
    """Counterexample (a): mutating a short-SHA consumer back to a stale 8-char SHA fails."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    consumer_texts = _load_consumer_texts()
    baseline = consumer_texts[rel_path]
    mutated = re.sub(
        rf"(?<![0-9a-fA-F]){re.escape(gov_short)}(?![0-9a-fA-F])",
        stale_short,
        baseline,
        count=1,
    )
    assert mutated != baseline, f"{rel_path}: short-SHA mutation was a no-op"
    consumer_texts[rel_path] = mutated

    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert any(
        rel_path in err and "stale 8-char AGY SHA" in err and stale_short in err for err in errors
    ), f"Expected stale 8-char error for {rel_path} -> {stale_short}, got {errors}"


@pytest.mark.parametrize(
    "rel_path",
    [
        "AGENTS.md",
        "scripts/install-mac-foundation.sh",
        "tests/test_doctor_shim_parity.py",
        "docs/adr/ADR-0002.md",
        "docs/adr/ADR-0007.md",
        "UPSTREAM_MAP.toml",
    ],
)
@pytest.mark.parametrize("stale_full", STALE_AGY_GOVERNANCE_FULL_SHAS)
def test_full_sha_consumer_stale_mutation_counterexamples(
    rel_path: str,
    stale_full: str,
) -> None:
    """Counterexample (b): mutating a full-SHA consumer back to a stale 40-char SHA fails."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    consumer_texts = _load_consumer_texts()
    baseline = consumer_texts[rel_path]
    mutated = baseline.replace(gov_commit, stale_full, 1)
    assert mutated != baseline, f"{rel_path}: full-SHA mutation was a no-op"
    consumer_texts[rel_path] = mutated

    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert any(
        rel_path in err and "stale 40-char AGY SHA" in err and stale_full in err for err in errors
    ), f"Expected stale 40-char error for {rel_path} -> {stale_full}, got {errors}"


def test_stale_plugin_stamp_override_and_allowlist_bypass_mutations_fail_closed() -> None:
    """Reject PR #81 SHA in installer plugin stamp and reject allowlist-bypass stale URLs."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    stale_pr81_full = "27bb4ed47eceb50422906709fde1d72f104b6e7d"

    # 1. Mutating installer AGY_PRACTICE_COMMIT_SHA to superseded PR #81 SHA fails closed.
    texts_installer = _load_consumer_texts()
    texts_installer["scripts/install-mac-foundation.sh"] = texts_installer[
        "scripts/install-mac-foundation.sh"
    ].replace(
        f'readonly AGY_PRACTICE_COMMIT_SHA="{plugin_commit}"',
        f'readonly AGY_PRACTICE_COMMIT_SHA="{stale_pr81_full}"',
        1,
    )
    errs_installer = _validate_agy_governance_pin_consumers(
        consumer_texts=texts_installer,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert any(
        "scripts/install-mac-foundation.sh" in err and stale_pr81_full in err
        for err in errs_installer
    ), errs_installer

    # 2. Appending a historical keyword to a stale active AGENTS.md blob URL still fails closed.
    texts_agents = _load_consumer_texts()
    texts_agents["AGENTS.md"] = (
        texts_agents["AGENTS.md"].replace(gov_commit, plugin_commit, 1)
        + "\nHistorical: guardrails link above\n"
    )
    errs_agents = _validate_agy_governance_pin_consumers(
        consumer_texts=texts_agents,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert any("AGENTS.md" in err and "stale 40-char AGY SHA" in err for err in errs_agents), (
        errs_agents
    )


def test_valid_historical_rollback_and_plugin_stamp_lines_accepted_without_false_positives() -> (
    None
):
    """Positive control (c): clearly labeled historical, rollback, and plugin-stamp lines pass."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    stale_pr81_full = "27bb4ed47eceb50422906709fde1d72f104b6e7d"

    consumer_texts = _load_consumer_texts()
    consumer_texts["docs/adr/ADR-0001.md"] += (
        f"\n- Historical: prior PR #80 `{plugin_commit[:8]}` and PR #81 `{stale_pr81_full[:8]}`.\n"
        f"- Rollback: restore prior pin `{plugin_commit}` via `git revert`.\n"
        f"- Unchanged `agy-sota-practice` plugin-stamp `{plugin_commit}` preserved.\n"
    )
    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert errors == [], f"Unexpected false positive on valid historical/rollback lines: {errors}"
