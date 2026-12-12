#!/usr/bin/env python3
"""Deterministic XERJ v1 consumer scope pinning & unscoped-default (ax*) rejection guard.

Pure Python 3.13 stdlib (zero third-party runtime dependencies).
Enforces explicit repo-scoped `v1-*` XERJ prefixes (`v1-agy-sota-convergence`,
`v1-mac-sota-ecosystem`), zero bidirectional normalized prefix overlap with each other
or legacy preserved datasets (`ax`, `agy-convergence`, `mac-sota-ecosystem`), throwaway
`--state-dir` isolation on read-only `xerj autoindex --dry-run` probes, and fail-closed
rejection of unscoped / `ax` / `ax-*` CLI and MCP calls as single-project evidence.
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
import tempfile
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

PINNED_REPO_SCOPES: dict[str, str] = {
    "agy-sota-convergence": "v1-agy-sota-convergence",
    "mac-sota-ecosystem": "v1-mac-sota-ecosystem",
}
VALID_V1_PREFIXES: frozenset[str] = frozenset(PINNED_REPO_SCOPES.values())
LEGACY_PRESERVED_PREFIXES: frozenset[str] = frozenset(
    {
        "ax",
        "agy-convergence",
        "mac-sota-ecosystem",
    }
)
DEFAULT_AUTOINDEX_STATE_ROOT = "~/.xerj/autoindex-v1"

_CANONICAL_V1_PREFIX_RE = re.compile(r"^v1-[a-z0-9]+(?:-[a-z0-9]+)*$")
_INDEX_SUFFIX_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_XERJ_CLI_LINE_RE = re.compile(r"\bxerj\s+(status|search|autoindex)\b[^\n`]*")
_SCOPED_CLI_SUBCOMMANDS = frozenset({"status", "search", "autoindex"})


def normalize_prefix(raw: str) -> str:
    """Normalize a XERJ prefix into lowercase hyphen-delimited canonical form."""
    return re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")


def compact_prefix(raw: str) -> str:
    """Normalize a XERJ prefix by stripping all non-alphanumeric separators."""
    return re.sub(r"[^a-z0-9]+", "", raw.strip().lower())


def has_bidirectional_prefix_overlap(prefix_a: str, prefix_b: str) -> bool:
    """Return True iff two normalized prefixes overlap bidirectionally in either form."""
    norm_a = normalize_prefix(prefix_a)
    norm_b = normalize_prefix(prefix_b)
    if not norm_a or not norm_b:
        return True
    if norm_a == norm_b or norm_a.startswith(norm_b) or norm_b.startswith(norm_a):
        return True
    comp_a = compact_prefix(prefix_a)
    comp_b = compact_prefix(prefix_b)
    return comp_a == comp_b or comp_a.startswith(comp_b) or comp_b.startswith(comp_a)


def _is_unscoped_default_ax(raw: str) -> bool:
    norm = normalize_prefix(raw)
    lower = raw.strip().lower()
    return norm == "ax" or norm.startswith("ax-") or lower.startswith("ax_")


def validate_xerj_scope(
    scope: object,
    *,
    repo: str | None = None,
    allowed_scopes: Collection[str] | None = None,
    legacy_prefixes: Collection[str] = LEGACY_PRESERVED_PREFIXES,
) -> tuple[bool, str]:
    """Validate an explicit XERJ single-project consumer scope prefix fail-closed."""
    if not isinstance(scope, str):
        return False, "scope_missing_or_non_string"
    if not scope or not scope.strip():
        return False, "scope_empty_or_whitespace"
    if scope != scope.strip() or any(ch.isspace() for ch in scope):
        return False, "scope_contains_whitespace"
    if _is_unscoped_default_ax(scope):
        return False, "unscoped_default_ax_rejected"

    for legacy in sorted(legacy_prefixes):
        if has_bidirectional_prefix_overlap(scope, legacy):
            return False, f"legacy_prefix_overlap_rejected:{legacy}"

    if not _CANONICAL_V1_PREFIX_RE.fullmatch(scope):
        return False, "scope_must_be_canonical_v1_slug"

    if repo is not None:
        expected = PINNED_REPO_SCOPES.get(repo)
        if expected is None:
            return False, f"unknown_repo:{repo}"
        if scope != expected:
            return False, f"repo_scope_mismatch:expected={expected},got={scope}"

    allowlist = VALID_V1_PREFIXES if allowed_scopes is None else frozenset(allowed_scopes)
    if scope not in allowlist:
        return False, f"unpinned_v1_scope_rejected:{scope}"

    for sibling in sorted(allowlist):
        if sibling != scope and has_bidirectional_prefix_overlap(scope, sibling):
            return False, f"sibling_prefix_overlap_rejected:{sibling}"

    return True, "OK"


def require_xerj_scope(
    scope: object,
    *,
    repo: str | None = None,
    allowed_scopes: Collection[str] | None = None,
) -> str:
    """Return validated XERJ v1 scope or raise ValueError on any unscoped/invalid input."""
    ok, reason = validate_xerj_scope(scope, repo=repo, allowed_scopes=allowed_scopes)
    if not ok or not isinstance(scope, str):
        raise ValueError(f"Invalid XERJ consumer scope ({reason}): {scope!r}")
    return scope


def validate_scope_registry_disjointness(
    scopes: Mapping[str, str] = PINNED_REPO_SCOPES,
    legacy_prefixes: Collection[str] = LEGACY_PRESERVED_PREFIXES,
) -> list[str]:
    """Verify all pinned v1 repo scopes are valid and pairwise/legacy bidirectional-disjoint."""
    errors: list[str] = []
    if not scopes:
        return ["PINNED_REPO_SCOPES must not be empty"]

    items = sorted(scopes.items())
    allowlist = frozenset(scopes.values())

    for repo, prefix in items:
        ok, reason = validate_xerj_scope(
            prefix,
            allowed_scopes=allowlist,
            legacy_prefixes=legacy_prefixes,
        )
        if not ok:
            errors.append(f"repo={repo} prefix={prefix!r}: {reason}")

    for idx, (repo_a, pref_a) in enumerate(items):
        for repo_b, pref_b in items[idx + 1 :]:
            if has_bidirectional_prefix_overlap(pref_a, pref_b):
                errors.append(
                    f"bidirectional overlap between pinned scopes: "
                    f"{repo_a}={pref_a!r} <-> {repo_b}={pref_b!r}"
                )
        for legacy in sorted(legacy_prefixes):
            if has_bidirectional_prefix_overlap(pref_a, legacy):
                errors.append(
                    f"bidirectional overlap with legacy prefix: "
                    f"{repo_a}={pref_a!r} <-> legacy={legacy!r}"
                )

    return errors


def extract_scope_from_index_name(
    index_name: object,
    *,
    allowed_scopes: Collection[str] = VALID_V1_PREFIXES,
) -> tuple[str | None, str]:
    """Extract and validate a pinned v1 scope from an MCP `index` parameter."""
    if not isinstance(index_name, str):
        return None, "index_missing_or_non_string"
    if not index_name or not index_name.strip():
        return None, "index_empty_or_whitespace"
    if index_name != index_name.strip() or any(ch.isspace() for ch in index_name):
        return None, "index_contains_whitespace"
    if _is_unscoped_default_ax(index_name):
        return None, "unscoped_default_ax_rejected"

    for legacy in sorted(LEGACY_PRESERVED_PREFIXES):
        if has_bidirectional_prefix_overlap(index_name, legacy):
            return None, f"legacy_prefix_overlap_rejected:{legacy}"

    for candidate in sorted(allowed_scopes, key=len, reverse=True):
        if index_name == candidate:
            return candidate, "OK"
        if index_name.startswith(f"{candidate}-"):
            suffix = index_name[len(candidate) + 1 :]
            if _INDEX_SUFFIX_RE.fullmatch(suffix):
                return candidate, "OK"
            return None, f"invalid_index_suffix:{index_name}"

    return None, f"unpinned_index_scope_rejected:{index_name}"


def validate_mcp_query(
    params: Mapping[str, Any],
    *,
    repo: str | None = None,
    allowed_scopes: Collection[str] | None = None,
) -> tuple[bool, str]:
    """Validate MCP `xerj_search` parameters fail-closed against unscoped/ax* queries."""
    if not isinstance(params, Mapping):
        return False, "mcp_params_must_be_mapping"

    has_prefix = "prefix" in params and params["prefix"] is not None
    has_index = "index" in params and params["index"] is not None
    if not has_prefix and not has_index:
        return False, "unscoped_mcp_call_rejected"

    allowlist = VALID_V1_PREFIXES if allowed_scopes is None else frozenset(allowed_scopes)
    resolved_prefix: str | None = None
    resolved_index_scope: str | None = None

    if has_prefix:
        raw_prefix = params["prefix"]
        ok, reason = validate_xerj_scope(raw_prefix, repo=repo, allowed_scopes=allowlist)
        if not ok or not isinstance(raw_prefix, str):
            return False, reason
        resolved_prefix = raw_prefix

    if has_index:
        raw_index = params["index"]
        extracted, reason = extract_scope_from_index_name(raw_index, allowed_scopes=allowlist)
        if extracted is None:
            return False, reason
        ok_idx, reason_idx = validate_xerj_scope(extracted, repo=repo, allowed_scopes=allowlist)
        if not ok_idx:
            return False, reason_idx
        resolved_index_scope = extracted

    if (
        resolved_prefix is not None
        and resolved_index_scope is not None
        and resolved_prefix != resolved_index_scope
    ):
        return (
            False,
            f"mcp_prefix_index_mismatch:prefix={resolved_prefix},index={resolved_index_scope}",
        )

    return True, "OK"


def _is_default_xerj_state_dir(state_dir: str) -> bool:
    norm = state_dir.strip().replace("\\", "/")
    lower = norm.lower()
    if not norm:
        return True
    return "/.xerj/" in lower or lower.startswith(
        ("~/.xerj", "$home/.xerj", "${home}/.xerj", ".xerj")
    )


def _is_throwaway_state_dir(state_dir: str) -> bool:
    norm = state_dir.strip().replace("\\", "/")
    if _is_default_xerj_state_dir(norm):
        return False
    tmp_root = tempfile.gettempdir().rstrip("/").replace("\\", "/")
    if tmp_root and (norm == tmp_root or norm.startswith(f"{tmp_root}/")):
        return True
    parts = tuple(p for p in norm.split("/") if p)
    if norm.startswith("/") and (
        parts[:1] == ("tmp",) or parts[:2] in {("private", "tmp"), ("var", "tmp")}
    ):
        return True
    return (
        norm.startswith(("$TMPDIR/", "${TMPDIR}/", "${TMPDIR:-"))
        or "dryrun" in norm.lower()
        or "dry-run" in norm.lower()
        or "throwaway" in norm.lower()
    )


def validate_cli_invocation(
    argv: Sequence[str],
    *,
    repo: str | None = None,
    allowed_scopes: Collection[str] | None = None,
    allow_template_v1_placeholder: bool = False,
) -> tuple[bool, str]:
    """Validate a Layer-A `xerj status|search|autoindex` CLI command fail-closed."""
    tokens = list(argv)
    if not tokens:
        return False, "empty_argv"

    cmd = Path(tokens[0]).name
    if cmd != "xerj":
        return False, f"unexpected_executable:{tokens[0]}"
    if len(tokens) < 2:
        return False, "missing_subcommand"

    subcmd = tokens[1]
    if subcmd not in _SCOPED_CLI_SUBCOMMANDS:
        return False, f"unsupported_subcommand:{subcmd}"

    prefixes: list[str] = []
    state_dirs: list[str] = []
    has_no_graph = False
    has_disable_feedback = False
    has_dry_run = False

    idx = 2
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            break
        if tok == "--prefix":
            if idx + 1 >= len(tokens):
                return False, "missing_prefix_value"
            prefixes.append(tokens[idx + 1])
            idx += 2
            continue
        if tok.startswith("--prefix="):
            prefixes.append(tok.split("=", 1)[1])
            idx += 1
            continue
        if tok == "--state-dir":
            if idx + 1 >= len(tokens):
                return False, "missing_state_dir_value"
            state_dirs.append(tokens[idx + 1])
            idx += 2
            continue
        if tok.startswith("--state-dir="):
            state_dirs.append(tok.split("=", 1)[1])
            idx += 1
            continue
        if tok == "--no-graph":
            has_no_graph = True
        elif tok == "--disable-feedback":
            has_disable_feedback = True
        elif tok == "--dry-run":
            has_dry_run = True
        idx += 1

    if not prefixes:
        return False, "unscoped_cli_missing_prefix"
    if len(set(prefixes)) > 1:
        return False, f"conflicting_prefix_flags:{prefixes}"

    prefix = prefixes[0]
    if allow_template_v1_placeholder and prefix.startswith("v1-<") and prefix.endswith(">"):
        pass
    else:
        ok, reason = validate_xerj_scope(prefix, repo=repo, allowed_scopes=allowed_scopes)
        if not ok:
            return False, reason

    if subcmd == "autoindex":
        if not has_no_graph:
            return False, "autoindex_missing_no_graph"
        if not has_disable_feedback:
            return False, "autoindex_missing_disable_feedback"
        if not state_dirs:
            return False, "autoindex_missing_state_dir"
        if len(set(state_dirs)) > 1:
            return False, f"conflicting_state_dir_flags:{state_dirs}"
        state_dir = state_dirs[0]
        if not state_dir.strip():
            return False, "autoindex_empty_state_dir"
        if has_dry_run:
            if not _is_throwaway_state_dir(state_dir):
                return False, f"dry_run_requires_throwaway_state_dir:{state_dir}"
        else:
            norm_state = state_dir.rstrip("/").replace("\\", "/")
            if not norm_state.endswith(f"/{prefix}") and not (
                allow_template_v1_placeholder and norm_state.endswith("/<prefix>")
            ):
                return False, f"autoindex_state_dir_not_scoped_to_prefix:{state_dir}"

    return True, "OK"


def build_scoped_cli_command(
    subcommand: str,
    repo: str,
    *,
    target_path: str | None = None,
    query: str | None = None,
    url: str = "http://127.0.0.1:9200",
    dry_run: bool = False,
    dry_run_state_dir: str | None = None,
) -> list[str]:
    """Construct a canonical scoped Layer-A `xerj` CLI command for a pinned repo."""
    if repo not in PINNED_REPO_SCOPES:
        raise ValueError(f"Unknown pinned XERJ repo: {repo!r}")
    prefix = PINNED_REPO_SCOPES[repo]

    if subcommand == "status":
        return ["xerj", "status", "--url", url, "--prefix", prefix, "--json"]
    if subcommand == "search":
        if not query or not query.strip():
            raise ValueError("search subcommand requires a non-empty query")
        return ["xerj", "search", "--url", url, "--prefix", prefix, query]
    if subcommand == "autoindex":
        if not target_path or not target_path.strip():
            raise ValueError("autoindex subcommand requires target_path")
        if dry_run:
            if not dry_run_state_dir or not _is_throwaway_state_dir(dry_run_state_dir):
                raise ValueError(
                    "autoindex --dry-run requires an explicit throwaway dry_run_state_dir"
                )
            return [
                "xerj",
                "autoindex",
                target_path,
                "--url",
                url,
                "--prefix",
                prefix,
                "--no-graph",
                "--state-dir",
                dry_run_state_dir,
                "--disable-feedback",
                "--dry-run",
            ]
        return [
            "xerj",
            "autoindex",
            target_path,
            "--url",
            url,
            "--prefix",
            prefix,
            "--no-graph",
            "--state-dir",
            f"{DEFAULT_AUTOINDEX_STATE_ROOT}/{prefix}",
            "--disable-feedback",
        ]
    raise ValueError(f"Unsupported subcommand: {subcommand!r}")


_PROSE_ONLY_CLI_SHORTHANDS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("xerj", "status"),
        ("xerj", "search"),
        ("xerj", "autoindex"),
        ("xerj", "autoindex", "--dry-run"),
    }
)


def _split_shell_commands(segment: str) -> list[list[str]]:
    cmds: list[list[str]] = []
    for part in re.split(r"\s*(?:&&|\|\||;|\|)\s*", segment):
        cleaned = part.strip().rstrip(").,;")
        if not cleaned or not cleaned.startswith("xerj "):
            continue
        try:
            argv = shlex.split(cleaned)
        except ValueError:
            continue
        if len(argv) >= 2 and argv[0] == "xerj" and argv[1] in _SCOPED_CLI_SUBCOMMANDS:
            cmds.append(argv)
    return cmds


def _extract_cli_invocations_from_markdown(text: str) -> list[tuple[int, list[str]]]:
    """Extract `xerj status|search|autoindex` commands from fenced blocks and inline code spans."""
    found: list[tuple[int, list[str]]] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            if stripped.startswith("#"):
                continue
            for match in _XERJ_CLI_LINE_RE.finditer(line):
                for argv in _split_shell_commands(match.group(0)):
                    found.append((lineno, argv))
            continue
        for span_match in re.finditer(r"`([^`]+)`", line):
            span = span_match.group(1)
            for match in _XERJ_CLI_LINE_RE.finditer(span):
                for argv in _split_shell_commands(match.group(0)):
                    if tuple(argv) in _PROSE_ONLY_CLI_SHORTHANDS:
                        continue
                    found.append((lineno, argv))
    return found


def audit_repo_xerj_consumers(repo_root: Path = REPO_ROOT) -> list[str]:
    """Audit repository docs, skills, and rules for explicit v1 XERJ consumer scoping."""
    errors = validate_scope_registry_disjointness()

    required_tokens_by_file: dict[str, tuple[str, ...]] = {
        "docs/adr/ADR-0003.md": (
            "v1-agy-sota-convergence",
            "v1-mac-sota-ecosystem",
            "--no-graph",
            "--state-dir",
            "--disable-feedback",
            "--dry-run",
            "xerj_search",
            "agy-convergence",
        ),
        "AGENTS.md": (
            "v1-mac-sota-ecosystem",
            "v1-agy-sota-convergence",
            "--state-dir",
        ),
        "README.md": (
            "v1-mac-sota-ecosystem",
            "v1-agy-sota-convergence",
        ),
        "plugins/general-research-rag/README.md": (
            "v1-mac-sota-ecosystem",
            "v1-agy-sota-convergence",
        ),
        "plugins/general-research-rag/rules/AGENTS.md": (
            "v1-mac-sota-ecosystem",
            "v1-agy-sota-convergence",
        ),
        "plugins/general-research-rag/skills/local-rag-ingest/SKILL.md": (
            "v1-mac-sota-ecosystem",
            "v1-agy-sota-convergence",
            "--no-graph",
            "--state-dir",
            "--disable-feedback",
            "--dry-run",
            "xerj_search",
        ),
    }

    for rel, tokens in required_tokens_by_file.items():
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"missing required XERJ consumer doc: {rel}")
            continue
        text = path.read_text(encoding="utf-8")
        for tok in tokens:
            if tok not in text:
                errors.append(f"{rel}: missing required v1 XERJ scope token {tok!r}")

        for lineno, argv in _extract_cli_invocations_from_markdown(text):
            ok, reason = validate_cli_invocation(
                argv,
                allow_template_v1_placeholder=True,
            )
            if not ok:
                errors.append(
                    f"{rel}:{lineno}: invalid XERJ CLI consumer command ({reason}): "
                    f"{' '.join(argv)}"
                )

    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate explicit v1 XERJ consumer scopes and audit repository consumers."
    )
    parser.add_argument(
        "--check-repo",
        action="store_true",
        help="Audit repository docs, skills, and rules for pinned v1 XERJ consumer scopes.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    parser.add_argument(
        "--validate-prefix",
        default=None,
        help="Validate a single explicit XERJ consumer scope prefix.",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Optional repo key (agy-sota-convergence | mac-sota-ecosystem) for --validate-prefix.",
    )
    args = parser.parse_args(argv)

    if args.validate_prefix is not None:
        ok, reason = validate_xerj_scope(args.validate_prefix, repo=args.repo)
        if not ok:
            print(
                f"[FAIL] XERJ scope rejected ({reason}): {args.validate_prefix!r}", file=sys.stderr
            )
            return 1
        print(f"XERJ_SCOPE_VALID=1 prefix={args.validate_prefix}")
        return 0

    if args.check_repo or args.validate_prefix is None:
        errors = audit_repo_xerj_consumers(args.repo_root.resolve())
        if errors:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            return 1
        print(
            "XERJ_SCOPE_GUARD_OK=1 "
            f"pinned={','.join(sorted(VALID_V1_PREFIXES))} "
            f"legacy_preserved={','.join(sorted(LEGACY_PRESERVED_PREFIXES))}"
        )
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
