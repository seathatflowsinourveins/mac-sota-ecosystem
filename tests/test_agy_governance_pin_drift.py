"""Dual-form (short 8-char + full 40-char) AGY governance pin drift & counterexample tests.

Verifies that all tracked Mac downstream AGY governance consumers discovered dynamically via
`git grep` converge to settled signed AGY `main` (derived dynamically from `UPSTREAM_MAP.toml`
`[agy_governance]`), validates root `AGENTS.md`'s `[AGY guardrails]` parsed link destination
using locked Python-Markdown (`markdown.Markdown` + `Treeprocessor`), enforces strictly
prefix/cell-anchored plugin-stamp, historical, and rollback allowlists, retains required
governing consumer removal detection, and ties pinned upstream root-tree / manifest / canonical
root-seal digests directly to the assigned signed AGY Git commit via the native AGY verifier.

Separates three control categories explicitly per `AGENTS.md` L9 (never grading skips or partial
runs green):
1. Real signed-upstream verification (`test_upstream_agy_governance_identity_matches_commit_*`)
   checks actual pinned AGY Git objects when present and explicitly skips as `unverified` when
   absent (never substituting synthetic fixture pins).
2. Deterministic synthetic unit fixtures always verify helper/matrix logic in local & hosted CI.
3. Explicit absent-object and wrong-pin controls always assert `unverified` reporting on absent
   objects and fail-closed rejection on wrong commit/tree/manifest/seal/mode pins.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import types
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

import pytest
from markdown import Markdown
from markdown.treeprocessors import Treeprocessor

REPO_ROOT = Path(__file__).resolve().parent.parent
SELF_REL_PATH = "tests/test_agy_governance_pin_drift.py"
GIT_BIN = shutil.which("git") or "/usr/bin/git"

STALE_AGY_GOVERNANCE_FULL_SHAS: tuple[str, ...] = (
    "d367e1cab8f90563957e62be1bf633452fe106b0",  # AGY PR #80 (superseded; historical/rollback only)
    "27bb4ed47eceb50422906709fde1d72f104b6e7d",  # AGY PR #81 (superseded)
    "6b0d3ace6fa8c01ab03cfb1cccac2f82bc2c6aad",  # AGY PR #82 (superseded)
    "aa4c02c8cf17a4a5cf6e1309d48f870668313c1d",  # AGY PR #83 (superseded)
    "758473c6bc0d11ad018b3eb62090f3b9e08adff5",  # AGY PR #84 (superseded)
    "53cc7414ac2a1e357ca4ef76d15e99bddde9c608",  # AGY PR #85 (superseded)
    "d9281ccddc892c9bacec24273ae73af4c0e3fc97",  # AGY PR #86 (superseded)
    "358411886c778914fc09bdf7e881f6321a1dd470",  # AGY PR #87 (superseded)
    "9891ffed6d2a2d295ddff46c9ecdca1310198315",  # AGY PR #88 (superseded)
    "ea5f9a76b5b681fd72887f023118ef707fbddbf3",  # AGY PR #89 (superseded)
    "afae1dd418af1ddb517aa5fc8e32f2c8f33d0a77",  # AGY PR #91 (superseded; unchanged plugin-stamp)
    "820a5e180dd85badc6891844366ba4a6c563af58",  # AGY PR #90 (superseded)
    "b6c5f02e3063d4aaf41ae9dfbcc23e3a8e9d5c40",  # AGY PR #97 (superseded)
    "bbdfa49d89daa6b7f0b7bf8b3965211cd23aed4d",  # AGY PR #98 (superseded)
    "c5e42eff1700218289c45608fe2b23f378f56806",  # AGY PR #99 (superseded)
    "4a916aa655691871e2f18fbffd6534655bff4e08",  # AGY PR #100 (superseded)
    "411c21adcb459ef57eacd1a752691eb5772d3d78",  # AGY PR #101 (superseded)
    "17d5985084e1f820b3c5f12cf71c31681570348c",  # AGY PR #102 (superseded)
    "3fb0b940a370e98bc037e370247b372cfd5150af",  # AGY PR #103 (superseded)
    "9b0fbf9dbde1869bfe25d8599362b3d616b93211",  # AGY PR #104 (superseded)
    "fd226f947050b95fba08e66d96e20cbdd663cf29",  # AGY PR #105 (superseded)
    "8a1eb3943b1d320c6065cd9103344d609b0b4775",  # AGY PR #107 (superseded)
    "f7e7abedcc15a49a80553aa0c169abfd4f17b839",  # AGY PR #106 (superseded)
    "fd87714e7ade91f04b547516e142786dcd19a0e5",  # AGY PR #108 (superseded)
    "1cda3d75cafb6491ceb4b8b856e9832aad536efb",  # AGY PR #109 (superseded)
    "c6f6830178463bc2fdb3ea5c62920551de0b7221",  # AGY PR #110 (superseded)
    "0ba3e61517fd4568b63204e98deb17df9cce9c7e",  # AGY PR #111 (superseded)
    "c57290bb56ffa383cdd0f50c5a7cce0dc8a79f29",  # AGY PR #113 (superseded)
)
STALE_AGY_GOVERNANCE_SHORT_SHAS: tuple[str, ...] = tuple(
    sha[:8] for sha in STALE_AGY_GOVERNANCE_FULL_SHAS
)
STALE_AGY_ROOT_TREE_FULL_SHAS: tuple[str, ...] = (
    "5523a18b83dc9a4f360bbeb035cebe12c46428d8",  # AGY PR #80 root tree
    "e64a9a5dcfe39303836e93d8475248e532cb7b98",  # AGY PR #82 root tree
    "3f1aaaf3d5cfac240cba12ffaf9a4a6d2e316da6",  # AGY PR #83 root tree
    "46386e03f88094e0a9f6d1e905bd1fadc2b861b6",  # AGY PR #84 root tree
    "947fc0caf0741ed8cf3c01a480c615c3d43c36b3",  # AGY PR #85 root tree
    "a117510ca74c3c7211ca1418d383fe6f76d650dc",  # AGY PR #86 root tree
    "c26129d54a6360b01ac28e54ba5791a9406acf56",  # AGY PR #87 root tree
    "79a4307127f34d2dc77558c63f194bac7211a148",  # AGY PR #88 root tree
    "6cb7ba7fa186f804029589b03ef1e09a57af049a",  # AGY PR #89 root tree
    "646328592eb25d0d12f842768471b71bc145b7ca",  # AGY PR #91 root tree
    "761e22369b71ffa455e8958f37454018302e678c",  # AGY PR #90 root tree
    "c861a57286e6620b453c50b9b4216eb85f35490a",  # AGY PR #97 root tree
    "11773d128a4f712a448437117b5b5dbd9bdced79",  # AGY PR #98 root tree
    "dec6ba108776766faed8a392c69494208ddbab07",  # AGY PR #99 root tree
    "fc8b2ee805a34627d1435df352f262a7f5a9f6e7",  # AGY PR #100 root tree
    "2a3baf6cd0e252e21c01349e5ffb1b8750bda105",  # AGY PR #101 root tree
    "3073fc2a80095bdc2ad8538c5dcb5ac8821cbd86",  # AGY PR #102 root tree
    "0aac7e57fb6d9dfbbdf61e3129aecd35b3fbc297",  # AGY PR #103 root tree
    "b38ae52a49cb37bf1db9475e9c286de3a0729dfe",  # AGY PR #104 root tree
    "64964cace186581144e7b4f7bc16dde3b89d3dc6",  # AGY PR #105 root tree
    "8b03cfdf0d73920b081c5c22cfb7a727ff41b833",  # AGY PR #107 root tree
    "8e57237d73794e19435efb75d4b3d78c771c6d2a",  # AGY PR #106 root tree
    "b0ee2f9779c838b0fd8444ba2a7c8d8dfd01aebc",  # AGY PR #108 root tree
    "32e7dcfd1d1105fb783d1090c3a77ad9e15e8452",  # AGY PR #109 root tree
    "f054818e434b740c1dc29ddcdfe902512c8fd4b4",  # AGY PR #110 root tree
    "0fccdb0c0d2903b3667163293336512a811641ed",  # AGY PR #111 root tree
    "ac672f4bf0dcf174f907899b002fc8b70baae887",  # AGY PR #113 root tree
)
STALE_AGY_ROOT_TREE_SHORT_SHAS: tuple[str, ...] = tuple(
    sha[:8] for sha in STALE_AGY_ROOT_TREE_FULL_SHAS
)
HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA = "b3d6dba6674475d5fa7c2eb76b84b71da52c269e"
PRIOR_PR85_PLUGIN_TREE_SHA = "7ad0d870eebd4ee8a41d27df72e53ffa44d43453"
PRIOR_PR91_PLUGIN_TREE_SHA = "afc5f844c86dda5a09c6f5e2f73266977a53eed7"
PRIOR_PR105_PLUGIN_TREE_SHA = "70e9bc2a1cb02cd863eef66f89d413f96017329a"
PRIOR_PR107_PLUGIN_TREE_SHA = "0bab222b9e08594bf2e2d60d30b8de33d569d230"
PRIOR_PR106_PLUGIN_TREE_SHA = "da96670cc03daea3dcd00fb67fe32ca2da0faad0"
PRIOR_PR108_PLUGIN_TREE_SHA = "eb99b6b689d0357a92747a64935718f9f2ecadd3"
PRIOR_PR109_PLUGIN_TREE_SHA = "cc9a9a39e027ad15f20e07dd9edb9ae737cdd306"
PRIOR_PR111_PLUGIN_TREE_SHA = "81e1aeb85c814c86585a3a1185b5cd4440c482c0"
HISTORICAL_UNCHANGED_DISPATCH_ROUTE_SHA256 = (
    "e79e34da93da97ef210e105c212186b959d3cc476cb3917316617ed164fd85d8"
)
PRIOR_SIGNED_AGY_REVISIONS: tuple[str, ...] = (
    "6b0d3ace6fa8c01ab03cfb1cccac2f82bc2c6aad",  # AGY PR #82
    "aa4c02c8cf17a4a5cf6e1309d48f870668313c1d",  # AGY PR #83
    "758473c6bc0d11ad018b3eb62090f3b9e08adff5",  # AGY PR #84
    "53cc7414ac2a1e357ca4ef76d15e99bddde9c608",  # AGY PR #85 (plugin tree 7ad0d870)
    "d9281ccddc892c9bacec24273ae73af4c0e3fc97",  # AGY PR #86 (plugin tree 7ad0d870)
    "358411886c778914fc09bdf7e881f6321a1dd470",  # AGY PR #87 (plugin tree 7ad0d870)
    "9891ffed6d2a2d295ddff46c9ecdca1310198315",  # AGY PR #88 (plugin tree 7ad0d870)
    "ea5f9a76b5b681fd72887f023118ef707fbddbf3",  # AGY PR #89 (plugin tree 7ad0d870)
    "afae1dd418af1ddb517aa5fc8e32f2c8f33d0a77",  # AGY PR #91 (plugin tree afc5f844)
    "820a5e180dd85badc6891844366ba4a6c563af58",  # AGY PR #90 (plugin tree afc5f844)
    "b6c5f02e3063d4aaf41ae9dfbcc23e3a8e9d5c40",  # AGY PR #97 (plugin tree afc5f844)
    "bbdfa49d89daa6b7f0b7bf8b3965211cd23aed4d",  # AGY PR #98 (plugin tree afc5f844)
    "c5e42eff1700218289c45608fe2b23f378f56806",  # AGY PR #99 (plugin tree afc5f844)
    "4a916aa655691871e2f18fbffd6534655bff4e08",  # AGY PR #100 (plugin tree afc5f844)
    "411c21adcb459ef57eacd1a752691eb5772d3d78",  # AGY PR #101 (plugin tree afc5f844)
    "17d5985084e1f820b3c5f12cf71c31681570348c",  # AGY PR #102 (plugin tree afc5f844)
    "3fb0b940a370e98bc037e370247b372cfd5150af",  # AGY PR #103 (plugin tree afc5f844)
    "9b0fbf9dbde1869bfe25d8599362b3d616b93211",  # AGY PR #104 (plugin tree afc5f844)
    "fd226f947050b95fba08e66d96e20cbdd663cf29",  # AGY PR #105 (plugin tree 70e9bc2a)
    "8a1eb3943b1d320c6065cd9103344d609b0b4775",  # AGY PR #107 (plugin tree 0bab222b)
    "f7e7abedcc15a49a80553aa0c169abfd4f17b839",  # AGY PR #106 (plugin tree da96670c)
    "fd87714e7ade91f04b547516e142786dcd19a0e5",  # AGY PR #108 (plugin tree eb99b6b6)
    "1cda3d75cafb6491ceb4b8b856e9832aad536efb",  # AGY PR #109 (plugin tree cc9a9a39)
    "c6f6830178463bc2fdb3ea5c62920551de0b7221",  # AGY PR #110 (plugin tree cc9a9a39)
    "0ba3e61517fd4568b63204e98deb17df9cce9c7e",  # AGY PR #111 (plugin tree 81e1aeb8)
    "c57290bb56ffa383cdd0f50c5a7cce0dc8a79f29",  # AGY PR #113 (plugin tree 81e1aeb8)
)

# Minimum required governing consumers that must never silently disappear from dynamic discovery.
REQUIRED_SHORT_SHA_CONSUMERS: frozenset[str] = frozenset(
    {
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
    }
)
REQUIRED_FULL_SHA_CONSUMERS: frozenset[str] = frozenset(
    {
        "AGENTS.md",
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        "scripts/install-mac-foundation.sh",
        "tests/test_doctor_shim_parity.py",
        "docs/adr/ADR-0002.md",
        "docs/adr/ADR-0004.md",
        "docs/adr/ADR-0007.md",
        "docs/adr/ADR-0008.md",
    }
)
REQUIRED_DIGEST_CONSUMERS: frozenset[str] = frozenset(
    {
        "UPSTREAM.md",
        "docs/adr/CATALOG.md",
        "docs/adr/ADR-0001.md",
        "docs/adr/ADR-0002.md",
        "docs/adr/ADR-0004.md",
        "docs/adr/ADR-0008.md",
    }
)
REQUIRED_GOVERNANCE_CONSUMERS: frozenset[str] = (
    REQUIRED_SHORT_SHA_CONSUMERS | REQUIRED_FULL_SHA_CONSUMERS
)

_DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK: frozenset[str] = frozenset(
    {
        "docs/adr/ADR-0001.md",
        "docs/adr/ADR-0002.md",
        "docs/adr/ADR-0004.md",
        "docs/adr/ADR-0008.md",
    }
)

_ACTIVE_STALE_URL_RE = re.compile(
    r"github\.com/seathatflowsinourveins/agy-sota-convergence/(?:blob|commit|tree|raw)/"
    r"(?:"
    + "|".join((*STALE_AGY_GOVERNANCE_FULL_SHAS, *STALE_AGY_GOVERNANCE_SHORT_SHAS))
    + r")(?![0-9a-fA-F])"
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
_LIST_PREFIX_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+")
_NEGATED_PLUGIN_STAMP_RE = re.compile(
    r"\b(?:not\s+(?:a\s+)?plugin-stamp|non-plugin-stamp)\b", re.IGNORECASE
)
_ANCHORED_HISTORICAL_OR_ROLLBACK_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:\*\*|\*)?(?:Historical|Rollback)(?:\*\*|\*)?:(?!\s*(?i:none\b|n/a\b|disabled\b))\s+"
    r"|"
    r"\*\*Historical Parity Note\b[^*]*:\*\*"
    r"|"
    r"\*\*Plugin vs\. Manifest Provenance & "
    r"(?:Historical Superseded AGY Commits|Rollback Path) "
    r"\(Plugin-Stamp / (?:Historical|Rollback)\):\*\*"
    r"|"
    r"\*\*Delete-to-Add Replacement & Rollback Proof:\*\*"
    r"|"
    r"(?:\*\*|\*)Tested / Reproducible Rollback Path:(?:\*\*|\*)"
    r")"
)
_ANCHORED_CELL_PLUGIN_STAMP_PREFIX_RE = re.compile(
    r"^(?:\*\*|\*)?(?:Unchanged\s+)?(?:`?agy-sota-practice`?\s+)?"
    r"(?:`?v[0-9.]+`?\s+)?plugin-stamp(?:\s+(?:pin|commit|payload))?(?:\*\*|\*)?:?(?:\s|`|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class UpstreamIdentityCheckResult:
    status: str  # "verified", "failed", or "unverified"
    errors: tuple[str, ...]
    detail: str = ""


def _load_agy_governance_config(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    upstream_cfg = tomllib.loads((repo_root / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    raw = upstream_cfg["agy_governance"]
    return {str(k): str(v) for k, v in raw.items()}


def _discover_agy_governance_consumers(
    *,
    repo_root: Path = REPO_ROOT,
    gov_commit_sha: str,
    gov_short_sha: str,
    plugin_commit_sha: str,
    exclude_paths: frozenset[str] = frozenset({SELF_REL_PATH}),
) -> tuple[str, ...]:
    """Dynamically discover tracked repo files referencing active or stale AGY governance SHAs."""
    patterns = sorted(
        {
            re.escape(gov_commit_sha),
            re.escape(gov_short_sha),
            re.escape(plugin_commit_sha),
            re.escape(plugin_commit_sha[:8]),
            *(re.escape(s) for s in STALE_AGY_GOVERNANCE_FULL_SHAS),
            *(re.escape(s) for s in STALE_AGY_GOVERNANCE_SHORT_SHAS),
            *(re.escape(s) for s in STALE_AGY_ROOT_TREE_FULL_SHAS),
            *(re.escape(s) for s in STALE_AGY_ROOT_TREE_SHORT_SHAS),
            r"agy-sota-convergence/(blob|commit|tree|raw)/",
        }
    )
    proc = subprocess.run(
        [GIT_BIN, "-C", str(repo_root), "grep", "-l", "-E", "|".join(patterns)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in {0, 1}:
        raise RuntimeError(
            f"git grep consumer discovery failed (exit {proc.returncode}): {proc.stderr.strip()}"
        )
    discovered = sorted(
        rel
        for rel in proc.stdout.splitlines()
        if rel and rel not in exclude_paths and (repo_root / rel).is_file()
    )
    return tuple(discovered)


def _load_discovered_consumer_texts(
    *,
    repo_root: Path = REPO_ROOT,
    agy_gov: Mapping[str, str] | None = None,
) -> dict[str, str]:
    cfg = agy_gov if agy_gov is not None else _load_agy_governance_config(repo_root)
    discovered = _discover_agy_governance_consumers(
        repo_root=repo_root,
        gov_commit_sha=cfg["governance_commit_sha"],
        gov_short_sha=cfg["governance_short_sha"],
        plugin_commit_sha=cfg["practice_plugin_commit_sha"],
    )
    return {rel: (repo_root / rel).read_text(encoding="utf-8") for rel in discovered}


_BASELINE_CONSUMER_CACHE: dict[str, str] | None = None


def _load_baseline_consumer_texts_copy() -> dict[str, str]:
    """Return a mutable copy of dynamically discovered REPO_ROOT consumer texts."""
    global _BASELINE_CONSUMER_CACHE
    if _BASELINE_CONSUMER_CACHE is None:
        _BASELINE_CONSUMER_CACHE = _load_discovered_consumer_texts()
    return dict(_BASELINE_CONSUMER_CACHE)


def _strip_list_prefix(line: str) -> str:
    return _LIST_PREFIX_RE.sub("", line.strip(), count=1)


def _is_anchored_historical_or_rollback_line(line: str) -> bool:
    return _ANCHORED_HISTORICAL_OR_ROLLBACK_PREFIX_RE.match(_strip_list_prefix(line)) is not None


def _is_allowlisted_table_cell(
    *,
    rel_path: str,
    cell: str,
    cell_tokens: tuple[str, ...],
    plugin_commit_sha: str,
) -> bool:
    """Validate an individual Markdown table cell that actually holds stale SHA token(s)."""
    if _ACTIVE_STALE_URL_RE.search(cell):
        return False
    if _NEGATED_PLUGIN_STAMP_RE.search(cell):
        return False

    stripped_cell = cell.strip()
    plugin_short = plugin_commit_sha[:8]
    only_plugin_stamp_tokens = all(tok in {plugin_commit_sha, plugin_short} for tok in cell_tokens)

    if (
        only_plugin_stamp_tokens
        and rel_path in {"UPSTREAM.md", *_DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK}
        and _ANCHORED_CELL_PLUGIN_STAMP_PREFIX_RE.match(stripped_cell) is not None
    ):
        return True

    return (
        rel_path in _DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK
        and _ANCHORED_HISTORICAL_OR_ROLLBACK_PREFIX_RE.match(stripped_cell) is not None
    )


def _is_allowlisted_stale_reference_line(
    *,
    rel_path: str,
    line: str,
    matched_tokens: tuple[str, ...],
    plugin_commit_sha: str,
) -> bool:
    """Return True strictly for prefix/cell-anchored plugin-stamp, historical, or rollback lines."""
    if _ACTIVE_STALE_URL_RE.search(line):
        return False

    stripped = line.strip()

    # Markdown table rows: anchor strictly to the specific cell(s) holding stale SHA token(s).
    if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        cells_with_hits = [
            (cell, (*_STALE_FULL_RE.findall(cell), *_STALE_SHORT_RE.findall(cell)))
            for cell in cells
        ]
        stale_cells = [(cell, hits) for cell, hits in cells_with_hits if hits]
        if not stale_cells:
            return False
        return all(
            _is_allowlisted_table_cell(
                rel_path=rel_path,
                cell=cell,
                cell_tokens=hits,
                plugin_commit_sha=plugin_commit_sha,
            )
            for cell, hits in stale_cells
        )

    plugin_short = plugin_commit_sha[:8]
    only_plugin_stamp_tokens = all(
        tok in {plugin_commit_sha, plugin_short} for tok in matched_tokens
    )
    body = _strip_list_prefix(stripped)

    # Category A: unchanged agy-sota-practice v3.4.0 plugin payload stamp declarations
    if only_plugin_stamp_tokens and not _NEGATED_PLUGIN_STAMP_RE.search(line):
        if rel_path == "UPSTREAM_MAP.toml" and stripped == (
            f'practice_plugin_commit_sha = "{plugin_commit_sha}"'
        ):
            return True
        if rel_path == "scripts/install-mac-foundation.sh" and stripped == (
            f'readonly AGY_PRACTICE_COMMIT_SHA="{plugin_commit_sha}"'
        ):
            return True
        if (
            rel_path == "tests/test_doctor_shim_parity.py"
            and re.fullmatch(
                rf'sha\s*=\s*"{re.escape(plugin_commit_sha)}"'
                r"\s*#\s*unchanged plugin-stamp commit\b.*",
                stripped,
            )
            is not None
        ):
            return True
        if (
            rel_path == "UPSTREAM.md"
            and stripped.startswith("Unchanged Practice Plugin Payload Stamp:")
            and f"plugin-stamp `{plugin_commit_sha}`" in stripped
        ):
            return True
        if rel_path in _DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK:
            installer_pin_prefix = (
                "The Mac installer pins `agy-sota-practice` "
                "(`v3.4.0` unchanged plugin-stamp payload,"
            )
            if body.startswith(installer_pin_prefix):
                return True
            if body.startswith("Unchanged `agy-sota-practice` plugin-stamp "):
                return True
            confirm_pin_binding = (
                f"unchanged `agy-sota-practice` plugin-stamp pin `v3.4.0@{plugin_commit_sha}`"
            )
            if body.startswith("`bash scripts/doctor-mac-foundation.sh --json` verifies ") and (
                confirm_pin_binding in body
            ):
                remainder = body.replace(confirm_pin_binding, "")
                if not _STALE_FULL_RE.search(remainder) and not _STALE_SHORT_RE.search(remainder):
                    return True

    # Category A2: doctor negative-control list of explicitly superseded historical stamps
    if (
        rel_path == "tests/test_doctor_shim_parity.py"
        and re.fullmatch(
            r'"[0-9a-f]{40}\\n",\s*#\s*Historical:\s*superseded PR #[0-9]+ stamp',
            stripped,
        )
        is not None
    ):
        return True

    # Category B: strictly prefix-anchored historical / rollback records inside governing ADRs
    return rel_path in _DOCS_ALLOWING_HISTORICAL_OR_ROLLBACK and (
        _is_anchored_historical_or_rollback_line(line)
    )


def _extract_agents_md_guardrails_links(agents_md_text: str) -> list[str]:
    """Parse AGENTS.md with locked Python-Markdown and extract `[AGY guardrails*]` href targets."""
    links: list[str] = []

    class _GuardrailsLinks(Treeprocessor):
        def run(self, root: Element) -> Element | None:
            links.extend(
                node.get("href", "").partition("#")[0]
                for node in root.iter("a")
                if "".join(node.itertext()).startswith("AGY guardrails")
            )
            return None

    md = Markdown()
    md.treeprocessors.register(_GuardrailsLinks(md), "guardrails", -1)
    md.convert(agents_md_text)
    return links


# Verified independently by the Git-object matrix below. The map stores no byte count.
CANONICAL_BYTES = 200_501
# Expected active full pairs, abbreviated pairs and sizes, including count-only evidence.
RECEIPTS = {
    "UPSTREAM.md": (1, 0, 0),
    "CATALOG.md": (1, 0, 0),
    "ADR-0001.md": (2, 0, 0),
    "ADR-0002.md": (1, 1, 2),
    "ADR-0004.md": (1, 0, 1),
    "ADR-0008.md": (1, 1, 3),
}


def _receipt_errors(
    path: str,
    text: str,
    gov: Mapping[str, str],
    size: int,
    expected: tuple[int, int, int] | None = None,
) -> list[str]:
    """Bind named fields to the active revision, stopping at the next historical citation."""
    errors = []
    full = short = sizes = 0
    commit = gov["governance_commit_sha"]
    tree = gov["practice_plugin_tree_sha"]
    file = gov["manifest_file_sha256"]
    seal = gov["canonical_root_seal_sha256"]
    active = re.compile(rf"(?<![\da-f])(?:{commit}|{commit[:8]})(?![\da-f])")
    for number, line in enumerate(text.splitlines(), 1):
        location = f"{path}:{number}"
        if f"settled signed `v{gov['practice_plugin_version']}` (`" in line and (
            f"settled signed `v{gov['practice_plugin_version']}` (`{tree[:8]}`)" not in line
        ):
            errors.append(f"{location}: wrong settled plugin tree")
        for match in active.finditer(line):
            # A SHA alone also anchors a receipt. A repeated PR label for this
            # revision does not end its clause.
            clause = re.split(
                rf"(?:\bsuperseding\b|\bPR `#(?!{gov['governance_pr']}`)|{active.pattern})",
                line[match.end() :],
                maxsplit=1,
            )[0]
            for pair in re.finditer(
                r"(?:manifest|manifest\.v2\.json`(?: `v[\d.]+` / schema `[\d.]+`)?)"
                r" SHA-256 `([^`]+)`, canonical root seal `([^`]+)`",
                clause,
            ):
                full += 1
                if pair.groups() != (file, seal):
                    errors.append(f"{location}: manifest_file_sha256 / canonical_root_seal_sha256")
            for pair in re.finditer(r"manifest `([^`]+)` / `([^`]+)`", clause):
                short += 1
                if pair.groups() != (file[:8], seal[:8]):
                    errors.append(f"{location}: wrong short manifest file / seal")
            for count in re.findall(r"`([^`]+)` canonical B\b", clause):
                sizes += 1
                if count != f"{size:,}":
                    errors.append(f"{location}: wrong canonical byte count")
            for value in re.findall(r"(?:plugin tree|Git tree SHA) `([^`]+)`", clause):
                if value not in (tree, tree[:8]):
                    errors.append(f"{location}: wrong practice plugin tree")
            if (
                match[0] == commit[:8]
                and re.match(r"` / `[0-9a-f]+`\)", clause)
                and not clause.startswith(f"` / `{tree[:8]}`)")
            ):
                errors.append(f"{location}: wrong short plugin tree")
    if (full, short, sizes) != (expected or RECEIPTS[Path(path).name]):
        errors.append(f"{path}: missing or ambiguous active manifest pairs or canonical sizes")
    return errors


def _validate_agy_governance_pin_consumers(
    *,
    consumer_texts: Mapping[str, str],
    gov_commit_sha: str,
    gov_short_sha: str,
    plugin_commit_sha: str,
    gov_repo: str = "seathatflowsinourveins/agy-sota-convergence",
    gov_manifest_sha: str | None = None,
    gov_root_seal: str | None = None,
    required_short_consumers: frozenset[str] = REQUIRED_SHORT_SHA_CONSUMERS,
    required_full_consumers: frozenset[str] = REQUIRED_FULL_SHA_CONSUMERS,
) -> list[str]:
    """Validate dual-form AGY governance convergence, guardrails target, and required coverage."""
    errors: list[str] = []
    gov_short_re = re.compile(rf"(?<![0-9a-fA-F]){re.escape(gov_short_sha)}(?![0-9a-fA-F])")
    gov_full_re = re.compile(rf"(?<![0-9a-fA-F]){re.escape(gov_commit_sha)}(?![0-9a-fA-F])")

    required_all = required_short_consumers | required_full_consumers
    for rel_path in sorted(required_all):
        if rel_path not in consumer_texts:
            errors.append(
                f"{rel_path}: required AGY governance consumer missing from dynamic discovery"
            )

    if "AGENTS.md" in consumer_texts:
        expected_guardrails_href = (
            f"https://github.com/{gov_repo}/blob/{gov_commit_sha}/"
            "plugins/agy-sota-practice/rules/sota-harness-guardrails.md"
        )
        parsed_links = _extract_agents_md_guardrails_links(consumer_texts["AGENTS.md"])
        if parsed_links != [expected_guardrails_href]:
            errors.append(
                "AGENTS.md: AGY guardrails link destination mismatch against governance pin "
                f"(got {parsed_links!r}, expected {[expected_guardrails_href]!r})"
            )

    for rel_path in sorted(required_short_consumers):
        if rel_path not in consumer_texts:
            continue
        text = consumer_texts[rel_path]
        has_active_short = any(
            gov_short_re.search(line) and not _is_anchored_historical_or_rollback_line(line)
            for line in text.splitlines()
        )
        if not has_active_short:
            errors.append(
                f"{rel_path}: missing active short 8-char AGY governance pin {gov_short_sha!r}"
            )

    for rel_path in sorted(required_full_consumers):
        if rel_path not in consumer_texts:
            continue
        text = consumer_texts[rel_path]
        has_active_full = any(
            gov_full_re.search(line) and not _is_anchored_historical_or_rollback_line(line)
            for line in text.splitlines()
        )
        if not has_active_full:
            errors.append(
                f"{rel_path}: missing active full 40-char AGY governance pin {gov_commit_sha!r}"
            )

    if gov_manifest_sha and gov_root_seal:
        receipt = _load_agy_governance_config()
        receipt.update(
            manifest_file_sha256=gov_manifest_sha, canonical_root_seal_sha256=gov_root_seal
        )
        for path in sorted(REQUIRED_DIGEST_CONSUMERS):
            errors.extend(
                _receipt_errors(path, consumer_texts.get(path, ""), receipt, CANONICAL_BYTES)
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


def _git_has_commit(repo_dir: Path, commit_sha: str) -> bool:
    if not repo_dir.is_dir():
        return False
    proc = subprocess.run(
        [GIT_BIN, "-C", str(repo_dir), "cat-file", "-t", commit_sha],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def _find_local_agy_repo_with_commit(commit_sha: str, *extra_commits: str) -> Path | None:
    """Locate a local AGY Git checkout containing `commit_sha` (and any `extra_commits`)."""
    required_commits = (commit_sha, *extra_commits)
    candidates: list[Path] = []
    if "AGY_SOTA_CONVERGENCE_REPO" in os.environ:
        env_override = os.environ["AGY_SOTA_CONVERGENCE_REPO"].strip()
        if env_override:
            candidates.append(Path(env_override).expanduser())
    else:
        home = Path.home()
        candidates.extend(
            [
                REPO_ROOT.parent / "agy-sota-convergence",
                REPO_ROOT.parent.parent / "agy-sota-convergence",
                home / "Documents" / "agy-sota-convergence",
                home / "agy-sota-convergence",
            ]
        )
    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve() if cand.exists() else cand
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if all(_git_has_commit(resolved, sha) for sha in required_commits):
            return resolved
    return None


def _load_native_agy_verifier_from_commit(
    agy_repo: Path,
    commit_sha: str,
    staging_dir: Path,
) -> types.ModuleType:
    """Load the native AGY `scripts/verify_manifest.py` directly from the assigned Git commit."""
    source_bytes = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "show", f"{commit_sha}:scripts/verify_manifest.py"]
    )
    script_path = staging_dir / f"verify_manifest_{commit_sha[:8]}.py"
    script_path.write_bytes(source_bytes)
    spec = importlib.util.spec_from_file_location(
        f"agy_verify_manifest_{commit_sha[:8]}",
        script_path,
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_upstream_agy_commit_identity(
    agy_repo: Path,
    commit_sha: str,
    manifest_path: str,
) -> dict[str, Any]:
    """Compute root tree, plugin tree, file SHA-256, and canonical seal via Git + AGY verifier."""
    root_tree = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "rev-parse", f"{commit_sha}^{{tree}}"],
        text=True,
    ).strip()
    plugin_tree = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "rev-parse", f"{commit_sha}:plugins/agy-sota-practice"],
        text=True,
    ).strip()
    manifest_bytes = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "show", f"{commit_sha}:{manifest_path}"]
    )
    manifest_obj = json.loads(manifest_bytes.decode("utf-8"))
    with tempfile.TemporaryDirectory(prefix="agy-manifest-verify-") as td:
        staging = Path(td)
        verifier = _load_native_agy_verifier_from_commit(agy_repo, commit_sha, staging)
        tmp_manifest = staging / Path(manifest_path).name
        tmp_manifest.write_bytes(manifest_bytes)
        file_sha256 = str(verifier.compute_file_sha256(tmp_manifest))
        canonical_sha256, canonical_bytes = verifier.compute_canonical_digest(manifest_obj)
    stored_integrity_sha256 = str(manifest_obj.get("integrity", {}).get("sha256", ""))
    metadata = manifest_obj.get("metadata", {})
    return {
        "governance_commit_sha": commit_sha,
        "governance_root_tree_sha": root_tree,
        "practice_plugin_tree_sha": plugin_tree,
        "manifest_version": str(metadata.get("manifest_version", "")),
        "manifest_schema_version": str(metadata.get("schema_version", "")),
        "manifest_file_sha256": file_sha256,
        "canonical_root_seal_sha256": str(canonical_sha256),
        "canonical_bytes": int(canonical_bytes),
        "stored_integrity_sha256": stored_integrity_sha256,
    }


def _read_upstream_agy_plugin_identity(
    agy_repo: Path,
    plugin_commit_sha: str,
    subdir: str = "plugins/agy-sota-practice",
    route_rel: str = "skills/cross-session-handoff/scripts/dispatch_route.py",
) -> dict[str, Any]:
    """Read plugin subtree SHA, dispatch_route.py SHA-256/mode, and parent subtree independently."""
    plugin_tree = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "rev-parse", f"{plugin_commit_sha}:{subdir}"],
        text=True,
    ).strip()
    route_path = f"{subdir}/{route_rel}"
    route_bytes = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "show", f"{plugin_commit_sha}:{route_path}"]
    )
    route_ls = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "ls-tree", plugin_commit_sha, route_path],
        text=True,
    ).strip()
    route_mode = route_ls.split()[0] if route_ls else ""
    parent_tree_proc = subprocess.run(
        [GIT_BIN, "-C", str(agy_repo), "rev-parse", f"{plugin_commit_sha}^:{subdir}"],
        capture_output=True,
        text=True,
        check=False,
    )
    parent_plugin_tree = parent_tree_proc.stdout.strip() if parent_tree_proc.returncode == 0 else ""
    return {
        "practice_plugin_commit_sha": plugin_commit_sha,
        "practice_plugin_tree_sha": plugin_tree,
        "practice_plugin_dispatch_route_sha256": hashlib.sha256(route_bytes).hexdigest(),
        "dispatch_route_git_mode": route_mode,
        "parent_plugin_tree_sha": parent_plugin_tree,
        "plugin_subtree_changed_from_parent": bool(
            parent_plugin_tree and parent_plugin_tree != plugin_tree
        ),
    }


def _verify_upstream_agy_governance_identity(
    *,
    agy_gov: Mapping[str, str],
    agy_repo: Path | None,
) -> UpstreamIdentityCheckResult:
    """Verify governance root/file/seal and plugin subtree/dispatch_route.py independently."""
    gov_commit = agy_gov["governance_commit_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    if (
        agy_repo is None
        or not _git_has_commit(agy_repo, gov_commit)
        or not _git_has_commit(agy_repo, plugin_commit)
    ):
        return UpstreamIdentityCheckResult(
            status="unverified",
            errors=(),
            detail=(
                f"local AGY Git object(s) gov={gov_commit} / plugin={plugin_commit} absent; "
                "upstream comparison unverified"
            ),
        )

    actual_gov = _read_upstream_agy_commit_identity(agy_repo, gov_commit, agy_gov["manifest_path"])
    actual_plugin = _read_upstream_agy_plugin_identity(agy_repo, plugin_commit)
    errors: list[str] = []

    if actual_gov["stored_integrity_sha256"] != actual_gov["canonical_root_seal_sha256"]:
        errors.append(
            f"upstream commit {gov_commit[:8]} manifest integrity.sha256 self-check mismatch"
        )
    for field in (
        "governance_root_tree_sha",
        "manifest_version",
        "manifest_schema_version",
        "manifest_file_sha256",
        "canonical_root_seal_sha256",
    ):
        pinned_val = agy_gov[field]
        actual_val = str(actual_gov[field])
        if pinned_val != actual_val:
            errors.append(
                f"upstream {gov_commit[:8]} {field} mismatch: "
                f"pinned={pinned_val!r} != git_verified={actual_val!r}"
            )

    # Independently verify plugin subtree and dispatch_route.py against practice_plugin_commit_sha.
    for field in ("practice_plugin_tree_sha", "practice_plugin_dispatch_route_sha256"):
        pinned_val = agy_gov.get(field, "")
        actual_val = str(actual_plugin[field])
        if pinned_val != actual_val:
            errors.append(
                f"upstream plugin {plugin_commit[:8]} {field} mismatch: "
                f"pinned={pinned_val!r} != git_verified={actual_val!r}"
            )
    if actual_plugin["dispatch_route_git_mode"] != "100644":
        errors.append(
            f"upstream plugin {plugin_commit[:8]} dispatch_route.py mode mismatch: "
            f"got {actual_plugin['dispatch_route_git_mode']!r}, expected '100644'"
        )
    if actual_plugin["practice_plugin_tree_sha"] == actual_gov["governance_root_tree_sha"]:
        errors.append("practice_plugin_tree_sha must remain distinct from governance_root_tree_sha")
    if plugin_commit == gov_commit and not actual_plugin["plugin_subtree_changed_from_parent"]:
        errors.append(
            f"equal governance/plugin commit {gov_commit[:8]} did not change "
            "plugins/agy-sota-practice relative to parent"
        )

    if errors:
        return UpstreamIdentityCheckResult(status="failed", errors=tuple(errors))
    return UpstreamIdentityCheckResult(
        status="verified",
        errors=(),
        detail=(
            f"verified against gov={gov_commit[:8]} plugin={plugin_commit[:8]} "
            f"(canonical_bytes={actual_gov['canonical_bytes']}, "
            f"plugin_tree={actual_plugin['practice_plugin_tree_sha'][:8]}, "
            f"dispatch_route={actual_plugin['practice_plugin_dispatch_route_sha256'][:8]})"
        ),
    )


def test_agy_governance_pin_consumers_converged_and_provenance_distinct() -> None:
    """Dynamic `git grep` consumers converge to settled AGY main while preserving plugin stamp."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    gov_root_tree = agy_gov["governance_root_tree_sha"]
    gov_manifest_sha = agy_gov["manifest_file_sha256"]
    gov_root_seal = agy_gov["canonical_root_seal_sha256"]
    plugin_ver = agy_gov["practice_plugin_version"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    plugin_tree = agy_gov["practice_plugin_tree_sha"]
    plugin_route_sha256 = agy_gov["practice_plugin_dispatch_route_sha256"]

    assert re.fullmatch(r"[0-9a-f]{40}", gov_commit)
    assert gov_short == gov_commit[:8]
    assert re.fullmatch(r"[0-9a-f]{40}", gov_root_tree)
    assert re.fullmatch(r"[0-9a-f]{64}", gov_manifest_sha)
    assert re.fullmatch(r"[0-9a-f]{64}", gov_root_seal)
    assert re.fullmatch(r"[0-9a-f]{40}", plugin_commit)
    assert re.fullmatch(r"[0-9a-f]{40}", plugin_tree)
    assert re.fullmatch(r"[0-9a-f]{64}", plugin_route_sha256)
    # Plugin subtree SHA must always remain distinct from governance root tree SHA;
    # plugin_commit may equal gov_commit ONLY when that signed commit legitimately changed
    # plugins/agy-sota-practice/ (verified independently against Git objects when available).
    assert plugin_tree != gov_root_tree
    assert plugin_tree != HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA

    installer_text = (REPO_ROOT / "scripts" / "install-mac-foundation.sh").read_text(
        encoding="utf-8"
    )
    assert f'readonly AGY_PRACTICE_VERSION="{plugin_ver}"' in installer_text
    assert f'readonly AGY_PRACTICE_COMMIT_SHA="{plugin_commit}"' in installer_text
    assert f'readonly AGY_PRACTICE_TREE_SHA="{plugin_tree}"' in installer_text
    assert f'readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="{plugin_route_sha256}"' in installer_text

    consumer_texts = _load_discovered_consumer_texts(agy_gov=agy_gov)
    assert REQUIRED_GOVERNANCE_CONSUMERS.issubset(set(consumer_texts.keys()))
    assert SELF_REL_PATH not in consumer_texts

    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
        gov_manifest_sha=gov_manifest_sha,
        gov_root_seal=gov_root_seal,
    )
    assert errors == [], "AGY governance pin drift detected:\n" + "\n".join(errors)

    # Confirm UPSTREAM.md matches pinned root tree.
    assert gov_root_tree in consumer_texts["UPSTREAM.md"], (
        f"UPSTREAM.md missing pinned governance_root_tree_sha {gov_root_tree!r}"
    )

    # Confirm accepted ADR-0001 codifies Repository Authority & shared-skill safeguards.
    adr1_text = consumer_texts["docs/adr/ADR-0001.md"]
    for token in (
        "Repository Authority",
        "codex_skill_selection_20261212.md",
        "~/.agents/skills/",
        "7.0.2",
        "superpowers:*",
        "plugin-absent negative control",
        "tested rollback",
        "unreported_by_runtime",
    ):
        assert token in adr1_text, f"docs/adr/ADR-0001.md missing safeguard token {token!r}"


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
    """Counterexample (a): mutating an active short-SHA consumer to a stale 8-char SHA fails."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    consumer_texts = _load_baseline_consumer_texts_copy()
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
        gov_repo=gov_repo,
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
    """Counterexample (b): mutating an active full-SHA consumer to a stale 40-char SHA fails."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    consumer_texts = _load_baseline_consumer_texts_copy()
    baseline = consumer_texts[rel_path]
    mutated = baseline.replace(gov_commit, stale_full, 1)
    assert mutated != baseline, f"{rel_path}: full-SHA mutation was a no-op"
    consumer_texts[rel_path] = mutated

    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
    )
    assert any(
        rel_path in err and "stale 40-char AGY SHA" in err and stale_full in err for err in errors
    ), f"Expected stale 40-char error for {rel_path} -> {stale_full}, got {errors}"


def test_sentinel_pr72_p2_1_allowlist_anchor_and_url_counterexamples() -> None:
    """Close Sentinel PR #72 P2-1 with all 3 counterexample probes plus cell/prefix bypasses."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    stale_pr81_full = "27bb4ed47eceb50422906709fde1d72f104b6e7d"
    stale_pr82_short = "6b0d3ace"

    # Probe 1: Active ADR-0004 line containing stale SHA alongside "Rollback: none" MUST fail.
    for variant in (
        f"\n- Active governance pin `{stale_pr82_short}` (Rollback: none).\n",
        f"\n- Rollback: none — active governance pin `{stale_pr81_full[:8]}`.\n",
        f"\n- Rollback:   NONE — active governance pin `{stale_pr82_short}`.\n",
    ):
        texts_p1 = _load_baseline_consumer_texts_copy()
        texts_p1["docs/adr/ADR-0004.md"] += variant
        errs_p1 = _validate_agy_governance_pin_consumers(
            consumer_texts=texts_p1,
            gov_commit_sha=gov_commit,
            gov_short_sha=gov_short,
            plugin_commit_sha=plugin_commit,
            gov_repo=gov_repo,
        )
        assert any(
            "docs/adr/ADR-0004.md" in err and "stale 8-char AGY SHA" in err for err in errs_p1
        ), f"Probe 1 failed to reject {variant!r}: {errs_p1}"

    # Probe 2: Active UPSTREAM.md cell with stale SHA alongside "not a plugin-stamp" MUST fail,
    # and a marker in a DIFFERENT table cell must also never allowlist a stale SHA cell
    # (uses historical PR #80 SHA as synthetic plugin_commit_sha to keep the guard live).
    stale_pr80_full = "d367e1cab8f90563957e62be1bf633452fe106b0"
    for row in (
        f"\n| **M0** | `probe` | [x](https://example.invalid) | MIT | `1.0` | "
        f"`{stale_pr80_full[:8]}` not a plugin-stamp |\n",
        f"\n| **M0** | `probe` | [x](https://example.invalid) | MIT | `1.0` | "
        f"not a plugin-stamp `{stale_pr80_full}` |\n",
        f"\n| **M0** | plugin-stamp | [x](https://example.invalid) | MIT | `1.0` | "
        f"active pin `{stale_pr80_full[:8]}` |\n",
    ):
        texts_p2 = _load_baseline_consumer_texts_copy()
        texts_p2["UPSTREAM.md"] += row
        errs_p2 = _validate_agy_governance_pin_consumers(
            consumer_texts=texts_p2,
            gov_commit_sha=gov_commit,
            gov_short_sha=gov_short,
            plugin_commit_sha=stale_pr80_full,
            gov_repo=gov_repo,
        )
        assert any("UPSTREAM.md" in err and "stale " in err for err in errs_p2), (
            f"Probe 2 failed to reject {row!r}: {errs_p2}"
        )

    # Probe 3: Active /tree/ and /raw/ stale URLs next to "Historical:" MUST fail closed.
    for ref_kind in ("tree", "raw"):
        for line in (
            f"\n- Historical: https://github.com/{gov_repo}/{ref_kind}/{stale_pr81_full}\n",
            (
                f"\n- Active ref https://github.com/{gov_repo}/{ref_kind}/{stale_pr81_full} "
                "Historical: note\n"
            ),
        ):
            texts_p3 = _load_baseline_consumer_texts_copy()
            texts_p3["docs/adr/ADR-0004.md"] += line
            errs_p3 = _validate_agy_governance_pin_consumers(
                consumer_texts=texts_p3,
                gov_commit_sha=gov_commit,
                gov_short_sha=gov_short,
                plugin_commit_sha=plugin_commit,
                gov_repo=gov_repo,
            )
            assert any(
                "docs/adr/ADR-0004.md" in err
                and "stale 40-char AGY SHA" in err
                and stale_pr81_full in err
                for err in errs_p3
            ), f"Probe 3 failed to reject /{ref_kind}/ URL {line!r}: {errs_p3}"


def test_stale_plugin_stamp_override_and_allowlist_bypass_mutations_fail_closed() -> None:
    """Reject superseded SHA in installer plugin stamp and reject allowlist-bypass stale URLs."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    stale_pr81_full = "27bb4ed47eceb50422906709fde1d72f104b6e7d"

    # 1. Mutating installer AGY_PRACTICE_COMMIT_SHA to superseded PR #81 SHA fails closed.
    texts_installer = _load_baseline_consumer_texts_copy()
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
        gov_repo=gov_repo,
    )
    assert any(
        "scripts/install-mac-foundation.sh" in err and stale_pr81_full in err
        for err in errs_installer
    ), errs_installer

    # 2. Appending a historical keyword to a stale active AGENTS.md blob URL still fails closed.
    stale_pr80_full = "d367e1cab8f90563957e62be1bf633452fe106b0"
    texts_agents = _load_baseline_consumer_texts_copy()
    texts_agents["AGENTS.md"] = (
        texts_agents["AGENTS.md"].replace(gov_commit, stale_pr80_full, 1)
        + "\nHistorical: guardrails link above\n"
    )
    errs_agents = _validate_agy_governance_pin_consumers(
        consumer_texts=texts_agents,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
    )
    assert any("AGENTS.md" in err and "stale 40-char AGY SHA" in err for err in errs_agents), (
        errs_agents
    )


def test_valid_historical_rollback_and_plugin_stamp_lines_accepted_without_false_positives() -> (
    None
):
    """Positive control: prefix-anchored historical, rollback, and plugin-stamp lines pass."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    stale_pr81_full = "27bb4ed47eceb50422906709fde1d72f104b6e7d"
    stale_pr82_short = "6b0d3ace"

    consumer_texts = _load_baseline_consumer_texts_copy()
    consumer_texts["docs/adr/ADR-0001.md"] += (
        f"\n- Historical: prior PR #80 `{plugin_commit[:8]}`, PR #81 `{stale_pr81_full[:8]}`, "
        f"and PR #82 `{stale_pr82_short}`.\n"
        f"- Rollback: restore prior pin `{plugin_commit}` via `git revert`.\n"
        f"- Unchanged `agy-sota-practice` plugin-stamp `{plugin_commit}` preserved.\n"
    )
    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=consumer_texts,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
    )
    assert errors == [], f"Unexpected false positive on valid historical/rollback lines: {errors}"


def _init_disposable_git_repo(tmp_path: Path, files: Mapping[str, str]) -> Path:
    repo = tmp_path / "disposable_repo"
    repo.mkdir()
    subprocess.run([GIT_BIN, "init", "-q", str(repo)], check=True)
    for rel, content in files.items():
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")
    subprocess.run([GIT_BIN, "-C", str(repo), "add", "."], check=True)
    return repo


def test_dynamic_git_grep_discovers_new_tracked_consumer_with_stale_sha(tmp_path: Path) -> None:
    """Scope A positive control: brand-new tracked consumer with stale SHA caught dynamically."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    baseline_texts = _load_baseline_consumer_texts_copy()
    new_rel = "docs/synthetic_new_consumer.md"
    files = {
        **baseline_texts,
        new_rel: (
            "# Synthetic Consumer\n"
            "Pinned active governance: 6b0d3ace (27bb4ed47eceb50422906709fde1d72f104b6e7d)\n"
        ),
    }
    repo = _init_disposable_git_repo(tmp_path, files)
    discovered = _discover_agy_governance_consumers(
        repo_root=repo,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert new_rel in discovered, f"Dynamic git grep missed {new_rel}: {discovered}"

    loaded = {rel: (repo / rel).read_text(encoding="utf-8") for rel in discovered}
    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=loaded,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
    )
    assert any(new_rel in err and "6b0d3ace" in err for err in errors), errors
    stale_full_pr81 = "27bb4ed47eceb50422906709fde1d72f104b6e7d"
    assert any(new_rel in err and stale_full_pr81 in err for err in errors), errors


@pytest.mark.parametrize(
    "missing_rel",
    [
        "AGENTS.md",
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        "docs/adr/CATALOG.md",
        "docs/adr/ADR-0001.md",
    ],
)
def test_missing_required_governance_consumer_fails_closed(
    tmp_path: Path,
    missing_rel: str,
) -> None:
    """Scope A removal control: required governing consumer disappearing from discovery fails."""
    agy_gov = _load_agy_governance_config()
    gov_repo = agy_gov["repo"]
    gov_commit = agy_gov["governance_commit_sha"]
    gov_short = agy_gov["governance_short_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]

    # 1. Stripping AGY references from a required consumer in a tracked repo drops it from git grep.
    baseline_texts = _load_baseline_consumer_texts_copy()
    mutated_files = dict(baseline_texts)
    mutated_files[missing_rel] = "# Stripped placeholder without AGY governance pin\n"
    repo = _init_disposable_git_repo(tmp_path, mutated_files)

    discovered = _discover_agy_governance_consumers(
        repo_root=repo,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
    )
    assert missing_rel not in discovered, (
        f"Expected stripped {missing_rel} to drop out of dynamic git grep"
    )
    loaded = {rel: (repo / rel).read_text(encoding="utf-8") for rel in discovered}
    errors = _validate_agy_governance_pin_consumers(
        consumer_texts=loaded,
        gov_commit_sha=gov_commit,
        gov_short_sha=gov_short,
        plugin_commit_sha=plugin_commit,
        gov_repo=gov_repo,
    )
    missing_msg = "required AGY governance consumer missing from dynamic discovery"
    assert any(missing_rel in err and missing_msg in err for err in errors), (
        f"Expected missing-required-consumer error for {missing_rel}, got {errors}"
    )


def _mutate_agents_md_guardrails_target(change: str) -> list[str]:
    """Mutate only AGENTS.md `[AGY guardrails]` link destination while keeping SHA in text."""
    cfg = _load_agy_governance_config()
    sha = cfg["governance_commit_sha"]
    repo = cfg["repo"]
    texts = _load_baseline_consumer_texts_copy()
    initial = texts["AGENTS.md"]
    label = "[AGY guardrails]"
    path = "plugins/agy-sota-practice/rules/sota-harness-guardrails.md"
    target = f"https://github.com/{repo}/blob/{sha}/{path}"
    expected = f"{label}({target})"
    assert initial.count(expected) == 1
    display = f"[AGY guardrails at {sha}]"

    if change == "branch":
        result = f"{display}({target.replace(sha, 'main')})"
    elif change == "other-commit":
        other_sha = next(s for s in STALE_AGY_GOVERNANCE_FULL_SHAS if s != sha)
        result = f"{display}({target.replace(sha, other_sha)})"
    elif change == "different-repo":
        result = f"{label}({target.replace(repo, 'example/other')})"
    elif change == "different-file":
        result = f"{label}({target.replace(path, 'AGENTS.md')})"
    elif change == "reference-branch":
        result = f"{display}[active]"
        initial += f"\n[active]: {target.replace(sha, 'main')}\n"
    elif change == "reference-current":
        result = f"{label}[active]"
        initial += f"\n[active]: {target}\n"
    elif change == "code-only":
        result = f"`{expected}`"
    elif change == "missing":
        result = f"AGY guardrails at {sha}"
    elif change == "reference-only":
        result = f"{label}({target}#L1)"
    elif change == "explicit-label":
        result = f"{display}({target})"
    else:
        assert change == "original"
        result = expected

    texts["AGENTS.md"] = initial.replace(expected, result)
    if change != "original":
        assert texts["AGENTS.md"] != initial
    assert len(texts["AGENTS.md"]) <= 1600
    assert len(texts["AGENTS.md"].splitlines()) <= 45
    assert "<!--" not in texts["AGENTS.md"]
    assert sha in texts["AGENTS.md"]
    return _validate_agy_governance_pin_consumers(
        consumer_texts=texts,
        gov_commit_sha=sha,
        gov_short_sha=cfg["governance_short_sha"],
        plugin_commit_sha=cfg["practice_plugin_commit_sha"],
        gov_repo=repo,
    )


@pytest.mark.parametrize(
    "change",
    ["original", "explicit-label", "reference-only", "reference-current"],
)
def test_agents_md_guardrails_link_positive_controls(change: str) -> None:
    """All 4 valid `[AGY guardrails]` Markdown link forms pass Python-Markdown validation."""
    errors = _mutate_agents_md_guardrails_target(change)
    assert errors == [], f"Unexpected failure on positive guardrails control {change!r}: {errors}"


@pytest.mark.parametrize(
    "change",
    [
        "branch",
        "different-repo",
        "different-file",
        "missing",
        "reference-branch",
        "code-only",
        "other-commit",
    ],
)
def test_agents_md_guardrails_link_destination_drift_counterexamples(change: str) -> None:
    """All 6 destination-drift cases + other-commit fail even when current SHA appears in text."""
    errors = _mutate_agents_md_guardrails_target(change)
    assert any("AGENTS.md" in err for err in errors), (
        f"Expected AGENTS.md guardrails link failure for {change!r}, got {errors}"
    )


def test_active_receipts_reject_masked_drift() -> None:
    gov = _load_agy_governance_config()
    docs = _load_baseline_consumer_texts_copy()
    for path in REQUIRED_DIGEST_CONSUMERS:
        text = docs[path]
        assert not _receipt_errors(path, text, gov, CANONICAL_BYTES)
        for field, other in (
            ("manifest_file_sha256", "canonical_root_seal_sha256"),
            ("canonical_root_seal_sha256", "manifest_file_sha256"),
            ("practice_plugin_tree_sha", "governance_root_tree_sha"),
        ):
            value = gov[field]
            for hit in re.finditer(rf"`({value}|{value[:8]})`", text):
                width = len(hit[1])
                for wrong in (
                    hit[1] + "0",
                    gov[other][:width],
                    PRIOR_PR111_PLUGIN_TREE_SHA[:width],
                ):
                    mutated = text[: hit.start(1)] + wrong + text[hit.end(1) :]
                    assert _receipt_errors(
                        path, mutated + "\nUnrelated " + value, gov, CANONICAL_BYTES
                    )
        for hit in re.finditer(f"{CANONICAL_BYTES:,}", text):
            mutated = text[: hit.start()] + "194,800" + text[hit.end() :]
            assert _receipt_errors(path, mutated, gov, CANONICAL_BYTES)

    # SHA-only active rollback citation with valid older receipts in the same sentence.
    path = "docs/adr/ADR-0008.md"
    doc = docs[path].replace(f"AGY PR `#{gov['governance_pr']}` (", "(")
    assert not _receipt_errors(path, doc, gov, CANONICAL_BYTES)
    short = (
        f"manifest `{gov['manifest_file_sha256'][:8]}` / `{gov['canonical_root_seal_sha256'][:8]}`"
    )
    assert _receipt_errors(
        path, doc.replace(short, "manifest `69ea06cd` / `de7d7ee0`"), gov, CANONICAL_BYTES
    )


def test_local_document_disagreement_on_manifest_digests_fails_closed() -> None:
    """Local document-disagreement control: diverging UPSTREAM_MAP digests fails parity."""
    agy_gov = _load_agy_governance_config()
    baseline_texts = _load_baseline_consumer_texts_copy()
    for field in ("manifest_file_sha256", "canonical_root_seal_sha256"):
        bogus_val = "f" * 64
        assert bogus_val != agy_gov[field]
        errors = _validate_agy_governance_pin_consumers(
            consumer_texts=baseline_texts,
            gov_commit_sha=agy_gov["governance_commit_sha"],
            gov_short_sha=agy_gov["governance_short_sha"],
            plugin_commit_sha=agy_gov["practice_plugin_commit_sha"],
            gov_repo=agy_gov["repo"],
            gov_manifest_sha=(
                bogus_val if field == "manifest_file_sha256" else agy_gov["manifest_file_sha256"]
            ),
            gov_root_seal=(
                bogus_val
                if field == "canonical_root_seal_sha256"
                else agy_gov["canonical_root_seal_sha256"]
            ),
        )
        for rel in REQUIRED_DIGEST_CONSUMERS:
            assert any(rel in err and field in err for err in errors), (
                f"Expected local disagreement error for {rel} ({field}), got {errors}"
            )


def test_upstream_agy_governance_identity_marks_absent_commit_unverified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Absent-object control: absent local AGY Git objects report `unverified`, never fake-green."""
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    empty_repo = tmp_path / "empty_git_repo"
    empty_repo.mkdir()
    subprocess.run([GIT_BIN, "init", "-q", str(empty_repo)], check=True)

    res_none = _verify_upstream_agy_governance_identity(agy_gov=agy_gov, agy_repo=None)
    assert res_none.status == "unverified"
    assert "unverified" in res_none.detail

    res_absent = _verify_upstream_agy_governance_identity(agy_gov=agy_gov, agy_repo=empty_repo)
    assert res_absent.status == "unverified"
    assert gov_commit in res_absent.detail

    # Exercise the real signed-upstream control path directly with AGY objects explicitly absent:
    # it MUST skip with an explicit `unverified` reason and NEVER substitute synthetic fixture pins.
    for absent_override in ("", str(tmp_path / "nonexistent_agy_repo"), str(empty_repo)):
        monkeypatch.setenv("AGY_SOTA_CONVERGENCE_REPO", absent_override)
        assert _find_local_agy_repo_with_commit(gov_commit, plugin_commit) is None
        with pytest.raises(pytest.skip.Exception) as exc_info:
            test_upstream_agy_governance_identity_matches_commit_and_rejects_mixtures()
        reason = str(exc_info.value)
        assert "unverified" in reason.lower(), f"Expected explicit unverified skip, got {reason!r}"
        assert gov_commit in reason, f"Expected pinned commit {gov_commit} in skip, got {reason!r}"
        assert plugin_commit in reason, (
            f"Expected plugin commit {plugin_commit} in skip, got {reason!r}"
        )


_SYNTHETIC_AGY_VERIFIER_SRC = '''"""Minimal replica of AGY `scripts/verify_manifest.py` contract."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any


def compute_canonical_digest(manifest: dict[str, Any]) -> tuple[str, int]:
    payload = copy.deepcopy(manifest)
    integrity = payload.get("integrity")
    if not isinstance(integrity, dict):
        raise ValueError("Manifest missing object at root key 'integrity'")
    integrity.pop("sha256", None)
    canonical_bytes = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest(), len(canonical_bytes)


def compute_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
'''


def _build_deterministic_agy_governance_fixture_repo(
    tmp_path: Path,
    *,
    manifest_version: str,
    manifest_schema_version: str,
    manifest_path: str = "manifest/compounding_manifest.v2.json",
) -> tuple[Path, dict[str, str], dict[str, Any]]:
    """Build an isolated deterministic 7-commit AGY fixture repo mirroring PR #80..#87."""
    repo = tmp_path / "synthetic_agy_governance_repo"
    repo.mkdir()
    git_env = {
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_AUTHOR_NAME": "AGY Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.local",
        "GIT_COMMITTER_NAME": "AGY Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.local",
        "GIT_AUTHOR_DATE": "2026-12-13T05:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-13T05:00:00Z",
    }
    subprocess.run([GIT_BIN, "-C", str(repo), "init", "-q"], env=git_env, check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(repo), "config", "core.autocrlf", "false"], env=git_env, check=True
    )
    subprocess.run(
        [GIT_BIN, "-C", str(repo), "config", "core.filemode", "true"], env=git_env, check=True
    )

    verifier_file = repo / "scripts" / "verify_manifest.py"
    verifier_file.parent.mkdir(parents=True, exist_ok=True)
    verifier_file.write_text(_SYNTHETIC_AGY_VERIFIER_SRC, encoding="utf-8")

    plugin_dir = repo / "plugins" / "agy-sota-practice"
    route_rel = Path("skills/cross-session-handoff/scripts/dispatch_route.py")
    old_route_bytes = b"#!/usr/bin/env python3\nMAC_ORCA_VERSION = '1.4.304'\n"
    new_route_bytes = b"#!/usr/bin/env python3\nMAC_ORCA_VERSION = '1.4.308'\n"
    for rel, data, mode in (
        ("README.md", b"# agy-sota-practice fixture\n", 0o644),
        ("plugin.json", b'{"name":"agy-sota-practice","version":"3.4.0"}\n', 0o644),
        ("scripts/cross_session_hooks.py", b"#!/usr/bin/env python3\nprint('hooks')\n", 0o755),
        ("scripts/pre_tool_fail_closed.py", b"#!/usr/bin/env python3\nprint('guard')\n", 0o755),
        ("skills/cross-session-handoff/references/dispatch.md", b"# dispatch 1.4.304\n", 0o644),
        (route_rel.as_posix(), old_route_bytes, 0o644),
    ):
        dst = plugin_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(mode)

    manifest_file = repo / manifest_path
    manifest_file.parent.mkdir(parents=True, exist_ok=True)

    def _commit_revision(
        rev_tag: str,
        *,
        note: str,
        update_plugin: bool = False,
        route_exec_mode: int | None = None,
        corrupt_integrity_sha: str | None = None,
    ) -> dict[str, Any]:
        if update_plugin:
            (plugin_dir / route_rel).write_bytes(new_route_bytes)
            (plugin_dir / route_rel).chmod(0o644)
            (plugin_dir / "skills/cross-session-handoff/references/dispatch.md").write_bytes(
                b"# dispatch 1.4.308\n"
            )
        if route_exec_mode is not None:
            (plugin_dir / route_rel).chmod(route_exec_mode)
        payload: dict[str, Any] = {
            "metadata": {
                "manifest_id": "agy-sota-compounding-convergence-manifest",
                "manifest_version": manifest_version,
                "schema_version": manifest_schema_version,
                "revision_tag": rev_tag,
                "note": note,
            },
            "integrity": {
                "algorithm": "sha256",
                "canonicalization": "json-utf8-sort-keys-compact",
            },
        }
        canonical_payload = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        canonical_sha256 = hashlib.sha256(canonical_payload).hexdigest()
        payload["integrity"]["sha256"] = (
            corrupt_integrity_sha if corrupt_integrity_sha is not None else canonical_sha256
        )
        manifest_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        subprocess.run([GIT_BIN, "-C", str(repo), "add", "-A"], env=git_env, check=True)
        subprocess.run(
            [GIT_BIN, "-C", str(repo), "commit", "-q", "-m", f"fixture {rev_tag}"],
            env=git_env,
            check=True,
        )
        sha = subprocess.check_output(
            [GIT_BIN, "-C", str(repo), "rev-parse", "HEAD"], env=git_env, text=True
        ).strip()
        ident = _read_upstream_agy_commit_identity(repo, sha, manifest_path)
        ident["route_sha256"] = _read_upstream_agy_plugin_identity(repo, sha)[
            "practice_plugin_dispatch_route_sha256"
        ]
        return ident

    pr80 = _commit_revision("pr80", note="initial-historical-plugin")
    pr82 = _commit_revision("pr82", note="governance-only-pr82")
    pr83 = _commit_revision("pr83", note="same-length-note-a")
    pr84 = _commit_revision("pr84", note="same-length-note-b")
    pr85 = _commit_revision("pr85", note="plugin-bump-orca-1.4.308", update_plugin=True)
    pr86 = _commit_revision("pr86", note="governance-only-pr86-raw-tree")
    pr87 = _commit_revision("pr87", note="governance-only-pr87-gate18-indented-delim")
    # Separate negative-control commits for mode-100755 dispatch_route.py & tampered manifest seal.
    bad_mode_commit = _commit_revision(
        "bad-route-mode", note="bad-mode-control", route_exec_mode=0o755
    )
    bad_integrity_commit = _commit_revision(
        "bad-integrity-seal",
        note="bad-integrity-control",
        route_exec_mode=0o644,
        corrupt_integrity_sha="0" * 64,
    )

    synthetic_agy_gov: dict[str, str] = {
        "repo": "seathatflowsinourveins/agy-sota-convergence",
        "governance_pr": "87",
        "governance_commit_sha": pr87["governance_commit_sha"],
        "governance_short_sha": pr87["governance_commit_sha"][:8],
        "governance_root_tree_sha": pr87["governance_root_tree_sha"],
        "manifest_path": manifest_path,
        "manifest_version": manifest_version,
        "manifest_schema_version": manifest_schema_version,
        "manifest_file_sha256": pr87["manifest_file_sha256"],
        "canonical_root_seal_sha256": pr87["canonical_root_seal_sha256"],
        "practice_plugin_version": "3.4.0",
        "practice_plugin_commit_sha": pr85["governance_commit_sha"],
        "practice_plugin_tree_sha": pr85["practice_plugin_tree_sha"],
        "practice_plugin_dispatch_route_sha256": pr85["route_sha256"],
    }
    meta: dict[str, Any] = {
        "expected_canonical_bytes": pr87["canonical_bytes"],
        "historical_plugin_tree_sha": pr80["practice_plugin_tree_sha"],
        "historical_route_sha256": pr80["route_sha256"],
        "pr80_sha": pr80["governance_commit_sha"],
        "pr83_sha": pr83["governance_commit_sha"],
        "pr84_sha": pr84["governance_commit_sha"],
        "pr86_sha": pr86["governance_commit_sha"],
        "expected_pr83_84_canonical_bytes": pr83["canonical_bytes"],
        "prior_revisions": (
            pr82["governance_commit_sha"],
            pr83["governance_commit_sha"],
            pr84["governance_commit_sha"],
            pr85["governance_commit_sha"],
            pr86["governance_commit_sha"],
        ),
        "same_plugin_tree_priors": {
            pr85["governance_commit_sha"],
            pr86["governance_commit_sha"],
        },
        "bad_mode_commit": bad_mode_commit,
        "bad_integrity_commit": bad_integrity_commit,
    }
    return repo, synthetic_agy_gov, meta


def _assert_upstream_agy_governance_identity_matrix(
    *,
    agy_repo: Path,
    agy_gov: Mapping[str, str],
    expected_canonical_bytes: int,
    historical_plugin_tree_sha: str,
    historical_route_sha256: str,
    pr80_sha: str,
    pr83_sha: str,
    pr84_sha: str,
    expected_pr83_84_canonical_bytes: int,
    prior_revisions: tuple[str, ...],
    same_plugin_tree_priors: set[str],
    expected_prior_plugin_trees: Mapping[str, str] | None = None,
    expected_parent_plugin_tree_sha: str | None = None,
    same_manifest_priors: set[str] | None = None,
    unchanged_plugin_gov_sha: str | None = None,
) -> None:
    gov_commit = agy_gov["governance_commit_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    manifest_priors = same_manifest_priors or set()
    parent_plugin_expected = (
        expected_parent_plugin_tree_sha
        if expected_parent_plugin_tree_sha is not None
        else historical_plugin_tree_sha
    )

    # 1. Matched upstream positive against assigned signed AGY governance + plugin commit.
    matched = _verify_upstream_agy_governance_identity(agy_gov=agy_gov, agy_repo=agy_repo)
    assert matched.status == "verified", f"Assigned AGY commit mismatch: {matched}"
    assert matched.errors == ()
    assert f"canonical_bytes={expected_canonical_bytes}" in matched.detail

    actual_plugin = _read_upstream_agy_plugin_identity(agy_repo, plugin_commit)
    assert actual_plugin["plugin_subtree_changed_from_parent"] is True
    assert actual_plugin["parent_plugin_tree_sha"] == parent_plugin_expected
    assert actual_plugin["practice_plugin_tree_sha"] != parent_plugin_expected
    assert actual_plugin["practice_plugin_tree_sha"] != historical_plugin_tree_sha

    gov_plugin = _read_upstream_agy_plugin_identity(agy_repo, gov_commit)
    assert gov_plugin["practice_plugin_tree_sha"] == agy_gov["practice_plugin_tree_sha"]
    if plugin_commit == gov_commit:
        assert gov_plugin["plugin_subtree_changed_from_parent"] is True
    else:
        assert gov_plugin["plugin_subtree_changed_from_parent"] is False

    # Negative control: equal governance/plugin commit on an unchanged-plugin commit MUST fail.
    eq_ctrl_sha = unchanged_plugin_gov_sha or gov_commit
    eq_ctrl_gov = _read_upstream_agy_commit_identity(
        agy_repo, eq_ctrl_sha, agy_gov["manifest_path"]
    )
    eq_ctrl_plugin = _read_upstream_agy_plugin_identity(agy_repo, eq_ctrl_sha)
    assert eq_ctrl_plugin["plugin_subtree_changed_from_parent"] is False
    synthetic_eq_gov = {
        **agy_gov,
        "governance_commit_sha": eq_ctrl_sha,
        "governance_root_tree_sha": eq_ctrl_gov["governance_root_tree_sha"],
        "manifest_file_sha256": eq_ctrl_gov["manifest_file_sha256"],
        "canonical_root_seal_sha256": eq_ctrl_gov["canonical_root_seal_sha256"],
        "practice_plugin_commit_sha": eq_ctrl_sha,
        "practice_plugin_tree_sha": eq_ctrl_plugin["practice_plugin_tree_sha"],
        "practice_plugin_dispatch_route_sha256": eq_ctrl_plugin[
            "practice_plugin_dispatch_route_sha256"
        ],
    }
    res_eq_gov = _verify_upstream_agy_governance_identity(
        agy_gov=synthetic_eq_gov, agy_repo=agy_repo
    )
    assert res_eq_gov.status == "failed"
    assert any("did not change plugins/agy-sota-practice" in err for err in res_eq_gov.errors)

    # 2. Historical unchanged-plugin control: #80, #83, and #84 retain prior plugin tree & route
    #    SHA-256, while #83 and #84 share identical canonical bytes with distinct root tree /
    #    file SHA-256 / canonical seal, and equal-commit assignment on #84 fails closed.
    for hist_sha in (pr80_sha, pr83_sha, pr84_sha):
        assert _git_has_commit(agy_repo, hist_sha), f"Missing historical AGY commit {hist_sha}"
        hist_plugin = _read_upstream_agy_plugin_identity(agy_repo, hist_sha)
        assert hist_plugin["practice_plugin_tree_sha"] == historical_plugin_tree_sha
        assert hist_plugin["practice_plugin_dispatch_route_sha256"] == historical_route_sha256
    pr83_id = _read_upstream_agy_commit_identity(agy_repo, pr83_sha, agy_gov["manifest_path"])
    pr84_id = _read_upstream_agy_commit_identity(agy_repo, pr84_sha, agy_gov["manifest_path"])
    assert (
        pr83_id["canonical_bytes"] == pr84_id["canonical_bytes"] == expected_pr83_84_canonical_bytes
    )
    assert pr83_id["governance_root_tree_sha"] != pr84_id["governance_root_tree_sha"]
    assert pr83_id["manifest_file_sha256"] != pr84_id["manifest_file_sha256"]
    assert pr83_id["canonical_root_seal_sha256"] != pr84_id["canonical_root_seal_sha256"]

    # Negative control: equal governance/plugin commit on #84 (unchanged plugin) MUST fail.
    synthetic_eq_pr84 = {
        **agy_gov,
        "governance_commit_sha": pr84_sha,
        "governance_root_tree_sha": pr84_id["governance_root_tree_sha"],
        "manifest_file_sha256": pr84_id["manifest_file_sha256"],
        "canonical_root_seal_sha256": pr84_id["canonical_root_seal_sha256"],
        "practice_plugin_commit_sha": pr84_sha,
        "practice_plugin_tree_sha": historical_plugin_tree_sha,
        "practice_plugin_dispatch_route_sha256": historical_route_sha256,
    }
    res_eq_pr84 = _verify_upstream_agy_governance_identity(
        agy_gov=synthetic_eq_pr84, agy_repo=agy_repo
    )
    assert res_eq_pr84.status == "failed"
    assert any("did not change plugins/agy-sota-practice" in err for err in res_eq_pr84.errors)

    # 3. All cross-revision mixtures against prior signed AGY revisions.
    prior_tree_map = (
        dict(expected_prior_plugin_trees)
        if expected_prior_plugin_trees is not None
        else {
            sha: (
                agy_gov["practice_plugin_tree_sha"]
                if sha in same_plugin_tree_priors
                else historical_plugin_tree_sha
            )
            for sha in prior_revisions
        }
    )
    assert set(prior_tree_map.keys()) == set(prior_revisions), (
        "expected_prior_plugin_trees must cover every prior revision exactly"
    )
    checked_priors = 0
    for prior_sha in prior_revisions:
        if not _git_has_commit(agy_repo, prior_sha):
            continue
        checked_priors += 1
        prior_identity = _read_upstream_agy_commit_identity(
            agy_repo, prior_sha, agy_gov["manifest_path"]
        )
        assert prior_identity["governance_root_tree_sha"] != agy_gov["governance_root_tree_sha"]
        mixture_sets: list[tuple[str, ...]] = [("governance_root_tree_sha",)]
        if prior_sha in manifest_priors:
            assert prior_identity["manifest_file_sha256"] == agy_gov["manifest_file_sha256"]
            assert (
                prior_identity["canonical_root_seal_sha256"]
                == agy_gov["canonical_root_seal_sha256"]
            )
        else:
            assert prior_identity["manifest_file_sha256"] != agy_gov["manifest_file_sha256"]
            assert (
                prior_identity["canonical_root_seal_sha256"]
                != agy_gov["canonical_root_seal_sha256"]
            )
            mixture_sets.extend(
                [
                    ("manifest_file_sha256",),
                    ("canonical_root_seal_sha256",),
                    ("manifest_file_sha256", "canonical_root_seal_sha256"),
                ]
            )
        expected_prior_tree = prior_tree_map[prior_sha]
        assert prior_identity["practice_plugin_tree_sha"] == expected_prior_tree, (
            f"Prior revision {prior_sha[:8]} plugin tree mismatch: "
            f"got {prior_identity['practice_plugin_tree_sha']!r}, expected {expected_prior_tree!r}"
        )
        if prior_sha in same_plugin_tree_priors:
            assert prior_identity["practice_plugin_tree_sha"] == agy_gov["practice_plugin_tree_sha"]
        else:
            assert prior_identity["practice_plugin_tree_sha"] != agy_gov["practice_plugin_tree_sha"]
            mixture_sets.append(("practice_plugin_tree_sha",))

        for replaced_fields in mixture_sets:
            mixed = dict(agy_gov)
            for field in replaced_fields:
                mixed[field] = str(prior_identity[field])
            res = _verify_upstream_agy_governance_identity(agy_gov=mixed, agy_repo=agy_repo)
            assert res.status == "failed", (
                f"Cross-revision mixture ({prior_sha[:8]} -> {replaced_fields}) was not rejected"
            )
            for field in replaced_fields:
                assert any(field in err for err in res.errors), (
                    f"Expected {field!r} mismatch error for {prior_sha[:8]}, got {res.errors}"
                )

    assert checked_priors == len(prior_revisions), (
        f"Expected all prior signed AGY revisions in checkout, checked {checked_priors}"
    )

    # 4. Independent plugin-subtree & dispatch_route.py SHA-256 mismatches fail closed.
    bad_plugin = dict(agy_gov)
    bad_plugin["practice_plugin_tree_sha"] = "0" * 40
    res_plugin = _verify_upstream_agy_governance_identity(agy_gov=bad_plugin, agy_repo=agy_repo)
    assert res_plugin.status == "failed"
    assert any("practice_plugin_tree_sha" in err for err in res_plugin.errors), res_plugin.errors

    bad_route = dict(agy_gov)
    bad_route["practice_plugin_dispatch_route_sha256"] = historical_route_sha256
    res_route = _verify_upstream_agy_governance_identity(agy_gov=bad_route, agy_repo=agy_repo)
    assert res_route.status == "failed"
    assert any("practice_plugin_dispatch_route_sha256" in err for err in res_route.errors), (
        res_route.errors
    )


def test_upstream_agy_governance_identity_matches_commit_and_rejects_mixtures() -> None:
    """Real signed-upstream governance & plugin-subtree identity control (NO synthetic fallback).

    Verifies governance root tree, manifest file SHA-256, and canonical root seal against actual
    pinned AGY PR #114 commit (`d4340680`, `200,501` canonical B) AND independently verifies
    updated `v3.6.0` plugin subtree (`bca8f489`) + `dispatch_route.py` SHA-256 (`76ba8809...`, mode
    `100644`) against `practice_plugin_commit_sha` (`d4340680`), while running the unchanged-plugin
    equal-commit negative control against PR #104 (`9b0fbf9d`). When actual pinned AGY Git objects
    are unavailable (e.g., hosted CI checking out only `mac-sota-ecosystem`), NEVER substitutes
    synthetic fixture pins — explicitly skips as `unverified` per `AGENTS.md` L9.
    """
    agy_gov = _load_agy_governance_config()
    gov_commit = agy_gov["governance_commit_sha"]
    plugin_commit = agy_gov["practice_plugin_commit_sha"]
    agy_repo = _find_local_agy_repo_with_commit(gov_commit, plugin_commit)
    if agy_repo is None:
        pytest.skip(
            "unverified: pinned agy-sota-convergence git objects unavailable in this checkout "
            f"(gov={gov_commit}, plugin={plugin_commit})"
        )
    _assert_upstream_agy_governance_identity_matrix(
        agy_repo=agy_repo,
        agy_gov=agy_gov,
        expected_canonical_bytes=CANONICAL_BYTES,
        historical_plugin_tree_sha=HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA,
        historical_route_sha256=HISTORICAL_UNCHANGED_DISPATCH_ROUTE_SHA256,
        pr80_sha="d367e1cab8f90563957e62be1bf633452fe106b0",
        pr83_sha="aa4c02c8cf17a4a5cf6e1309d48f870668313c1d",
        pr84_sha="758473c6bc0d11ad018b3eb62090f3b9e08adff5",
        expected_pr83_84_canonical_bytes=179760,
        prior_revisions=PRIOR_SIGNED_AGY_REVISIONS,
        same_plugin_tree_priors=set(),
        expected_prior_plugin_trees={
            "6b0d3ace6fa8c01ab03cfb1cccac2f82bc2c6aad": HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA,
            "aa4c02c8cf17a4a5cf6e1309d48f870668313c1d": HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA,
            "758473c6bc0d11ad018b3eb62090f3b9e08adff5": HISTORICAL_UNCHANGED_PLUGIN_TREE_SHA,
            "53cc7414ac2a1e357ca4ef76d15e99bddde9c608": PRIOR_PR85_PLUGIN_TREE_SHA,
            "d9281ccddc892c9bacec24273ae73af4c0e3fc97": PRIOR_PR85_PLUGIN_TREE_SHA,
            "358411886c778914fc09bdf7e881f6321a1dd470": PRIOR_PR85_PLUGIN_TREE_SHA,
            "9891ffed6d2a2d295ddff46c9ecdca1310198315": PRIOR_PR85_PLUGIN_TREE_SHA,
            "ea5f9a76b5b681fd72887f023118ef707fbddbf3": PRIOR_PR85_PLUGIN_TREE_SHA,
            "afae1dd418af1ddb517aa5fc8e32f2c8f33d0a77": PRIOR_PR91_PLUGIN_TREE_SHA,
            "820a5e180dd85badc6891844366ba4a6c563af58": PRIOR_PR91_PLUGIN_TREE_SHA,
            "b6c5f02e3063d4aaf41ae9dfbcc23e3a8e9d5c40": PRIOR_PR91_PLUGIN_TREE_SHA,
            "bbdfa49d89daa6b7f0b7bf8b3965211cd23aed4d": PRIOR_PR91_PLUGIN_TREE_SHA,
            "c5e42eff1700218289c45608fe2b23f378f56806": PRIOR_PR91_PLUGIN_TREE_SHA,
            "4a916aa655691871e2f18fbffd6534655bff4e08": PRIOR_PR91_PLUGIN_TREE_SHA,
            "411c21adcb459ef57eacd1a752691eb5772d3d78": PRIOR_PR91_PLUGIN_TREE_SHA,
            "17d5985084e1f820b3c5f12cf71c31681570348c": PRIOR_PR91_PLUGIN_TREE_SHA,
            "3fb0b940a370e98bc037e370247b372cfd5150af": PRIOR_PR91_PLUGIN_TREE_SHA,
            "9b0fbf9dbde1869bfe25d8599362b3d616b93211": PRIOR_PR91_PLUGIN_TREE_SHA,
            "fd226f947050b95fba08e66d96e20cbdd663cf29": PRIOR_PR105_PLUGIN_TREE_SHA,
            "8a1eb3943b1d320c6065cd9103344d609b0b4775": PRIOR_PR107_PLUGIN_TREE_SHA,
            "f7e7abedcc15a49a80553aa0c169abfd4f17b839": PRIOR_PR106_PLUGIN_TREE_SHA,
            "fd87714e7ade91f04b547516e142786dcd19a0e5": PRIOR_PR108_PLUGIN_TREE_SHA,
            "1cda3d75cafb6491ceb4b8b856e9832aad536efb": PRIOR_PR109_PLUGIN_TREE_SHA,
            "c6f6830178463bc2fdb3ea5c62920551de0b7221": PRIOR_PR109_PLUGIN_TREE_SHA,
            "0ba3e61517fd4568b63204e98deb17df9cce9c7e": PRIOR_PR111_PLUGIN_TREE_SHA,
            "c57290bb56ffa383cdd0f50c5a7cce0dc8a79f29": PRIOR_PR111_PLUGIN_TREE_SHA,
        },
        expected_parent_plugin_tree_sha=PRIOR_PR111_PLUGIN_TREE_SHA,
        same_manifest_priors=set(),
        unchanged_plugin_gov_sha="9b0fbf9dbde1869bfe25d8599362b3d616b93211",
    )


def test_synthetic_unit_fixture_agy_governance_identity_matrix(tmp_path: Path) -> None:
    """Deterministic synthetic unit fixture verifying governance/plugin matrix helper logic.

    Always runs in both local and hosted CI without claiming to verify live/signed AGY objects.
    """
    agy_gov = _load_agy_governance_config()
    fixture_repo, fixture_gov, meta = _build_deterministic_agy_governance_fixture_repo(
        tmp_path,
        manifest_version=agy_gov["manifest_version"],
        manifest_schema_version=agy_gov["manifest_schema_version"],
        manifest_path=agy_gov["manifest_path"],
    )
    _assert_upstream_agy_governance_identity_matrix(
        agy_repo=fixture_repo,
        agy_gov=fixture_gov,
        expected_canonical_bytes=meta["expected_canonical_bytes"],
        historical_plugin_tree_sha=meta["historical_plugin_tree_sha"],
        historical_route_sha256=meta["historical_route_sha256"],
        pr80_sha=meta["pr80_sha"],
        pr83_sha=meta["pr83_sha"],
        pr84_sha=meta["pr84_sha"],
        expected_pr83_84_canonical_bytes=meta["expected_pr83_84_canonical_bytes"],
        prior_revisions=meta["prior_revisions"],
        same_plugin_tree_priors=meta["same_plugin_tree_priors"],
    )


def test_wrong_pin_agy_governance_commit_tree_manifest_seal_and_route_mode_fail_closed(
    tmp_path: Path,
) -> None:
    """Wrong-pin control: wrong commit/tree/manifest/seal/plugin/mode pins fail closed.

    Always runs in both local and hosted CI against an isolated deterministic fixture repository.
    """
    agy_gov = _load_agy_governance_config()
    fixture_repo, fixture_gov, meta = _build_deterministic_agy_governance_fixture_repo(
        tmp_path,
        manifest_version=agy_gov["manifest_version"],
        manifest_schema_version=agy_gov["manifest_schema_version"],
        manifest_path=agy_gov["manifest_path"],
    )

    # 1. Wrong governance_commit_sha pointing at an existing prior revision fails closed.
    wrong_commit = {**fixture_gov, "governance_commit_sha": meta["pr86_sha"]}
    res_wrong_commit = _verify_upstream_agy_governance_identity(
        agy_gov=wrong_commit, agy_repo=fixture_repo
    )
    assert res_wrong_commit.status == "failed"
    for field in (
        "governance_root_tree_sha",
        "manifest_file_sha256",
        "canonical_root_seal_sha256",
    ):
        assert any(field in err for err in res_wrong_commit.errors), res_wrong_commit.errors

    # 2. Unknown governance_commit_sha absent from repository reports explicit `unverified`.
    unknown_commit = {**fixture_gov, "governance_commit_sha": "a" * 40}
    res_unknown = _verify_upstream_agy_governance_identity(
        agy_gov=unknown_commit, agy_repo=fixture_repo
    )
    assert res_unknown.status == "unverified"

    # 3. Individually wrong tree, manifest SHA-256, canonical seal, version, schema & plugin pins.
    wrong_field_cases: tuple[tuple[str, str], ...] = (
        ("governance_root_tree_sha", "1" * 40),
        ("manifest_file_sha256", "2" * 64),
        ("canonical_root_seal_sha256", "3" * 64),
        ("manifest_version", "9.9.9"),
        ("manifest_schema_version", "9.9.9"),
        ("practice_plugin_tree_sha", "4" * 40),
        ("practice_plugin_dispatch_route_sha256", "5" * 64),
    )
    for field, bad_val in wrong_field_cases:
        mutated = {**fixture_gov, field: bad_val}
        res = _verify_upstream_agy_governance_identity(agy_gov=mutated, agy_repo=fixture_repo)
        assert res.status == "failed", f"Expected wrong {field} to fail closed, got {res}"
        assert any(field in err for err in res.errors), (
            f"Expected {field!r} in errors, got {res.errors}"
        )

    # 4. Wrong practice_plugin_commit_sha pointing to historical PR #80 fails closed.
    wrong_plugin_commit = {**fixture_gov, "practice_plugin_commit_sha": meta["pr80_sha"]}
    res_wrong_plugin = _verify_upstream_agy_governance_identity(
        agy_gov=wrong_plugin_commit, agy_repo=fixture_repo
    )
    assert res_wrong_plugin.status == "failed"
    assert any("practice_plugin_tree_sha" in err for err in res_wrong_plugin.errors)
    assert any("practice_plugin_dispatch_route_sha256" in err for err in res_wrong_plugin.errors)

    # 5. Wrong dispatch_route.py Git mode (100755 instead of 100644) fails closed.
    bad_mode = meta["bad_mode_commit"]
    bad_mode_gov = {
        **fixture_gov,
        "practice_plugin_commit_sha": bad_mode["governance_commit_sha"],
        "practice_plugin_tree_sha": bad_mode["practice_plugin_tree_sha"],
        "practice_plugin_dispatch_route_sha256": bad_mode["route_sha256"],
    }
    res_bad_mode = _verify_upstream_agy_governance_identity(
        agy_gov=bad_mode_gov, agy_repo=fixture_repo
    )
    assert res_bad_mode.status == "failed"
    assert any("dispatch_route.py mode mismatch" in err for err in res_bad_mode.errors)

    # 6. Tampered manifest integrity.sha256 self-check mismatch fails closed.
    bad_int = meta["bad_integrity_commit"]
    bad_int_gov = {
        **fixture_gov,
        "governance_commit_sha": bad_int["governance_commit_sha"],
        "governance_root_tree_sha": bad_int["governance_root_tree_sha"],
        "manifest_file_sha256": bad_int["manifest_file_sha256"],
        "canonical_root_seal_sha256": bad_int["canonical_root_seal_sha256"],
    }
    res_bad_int = _verify_upstream_agy_governance_identity(
        agy_gov=bad_int_gov, agy_repo=fixture_repo
    )
    assert res_bad_int.status == "failed"
    assert any("integrity.sha256 self-check mismatch" in err for err in res_bad_int.errors)
