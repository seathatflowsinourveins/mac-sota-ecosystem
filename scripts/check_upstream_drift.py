#!/usr/bin/env python3
"""Offline parity & online upstream drift auditor for mac-sota-ecosystem.

Pure Python 3.13 stdlib (uses optional upstream `packaging` for PEP 440/508 when present;
zero required third-party dependencies, zero shell=True, zero trading/broker symbols).
Verifies 1:1 parity across:
  - UPSTREAM.md <-> UPSTREAM_MAP.toml
  - mise.toml <-> core/mise.config.toml <-> UPSTREAM_MAP.toml
  - uv.lock <-> pyproject.toml <-> UPSTREAM_MAP.toml
  - scripts/install-mac-foundation.sh & plugins/*/bin/*.sh <-> UPSTREAM_MAP.toml
  - .github/workflows/*.yml tool pins & 40-char commit SHAs

Optionally queries live GitHub Releases/Tags, PyPI JSON API, and npm Registry (--online).
"""

from __future__ import annotations

import argparse
import ast
import http.client
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

try:
    from packaging.markers import UndefinedComparison as _UndefinedComparison
    from packaging.markers import UndefinedEnvironmentName as _UndefinedEnvironmentName
    from packaging.requirements import InvalidRequirement as _InvalidRequirement
    from packaging.requirements import Requirement as _PackagingRequirement
    from packaging.version import InvalidVersion as _InvalidVersion

    _HAS_PACKAGING = True
except ImportError:
    _UndefinedComparison = None
    _UndefinedEnvironmentName = None
    _InvalidRequirement = None
    _PackagingRequirement = None
    _InvalidVersion = None
    _HAS_PACKAGING = False

UPSTREAM_ROW_RE = re.compile(
    r"^\|\s*\*\*(M[0-7])\*\*\s*\|\s*`([^`]+)`\s*\|\s*\[[^\]]+\]\((https://github\.com/([^)]+))\)\s*\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|$"
)
PINNED_ACTION_ROW_RE = re.compile(
    r"^\|\s*`([^`]+)`\s*\|\s*`(v[0-9]+(?:\.[0-9]+)*)`\s*\|\s*`([0-9a-f]{40})`\s*\|\s*(.+?)\s*\|$"
)
USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)['\"]?(?:\s*#\s*(.+?))?\s*$")
SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SHA40_LOWER_RE = re.compile(r"^[0-9a-f]{40}$")
_YAML_BLOCK_SCALAR_RE = re.compile(r"^[^#:\n]+:\s*[|>][+-]?\d*\s*(?:#.*)?$")
_YAML_KV_RE = re.compile(r"^([A-Za-z0-9_.-]+):\s*(.*)$")
PRERELEASE_RE = re.compile(r"(?:-rc|-alpha|-beta|\d+(?:a|b)\d+)", re.IGNORECASE)
PEP508_MIN_RE = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:\[[^\]]+\])?\s*(==|~=|>=)\s*([^\s,;]+)")
PEP508_HEAD_RE = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:\[[^\]]*\])?\s*(.*)$")
PEP508_CLAUSE_RE = re.compile(r"^(===|==|~=|!=|<=|>=|<|>)\s*([^\s,;)]+)\Z")
_ARBITRARY_VER_RE = re.compile(r"^[^\s;)]+\Z")
_PEP440_VER_RE = re.compile(
    r"^v?"
    r"(?:(?P<epoch>[0-9]+)!)?"
    r"(?P<release>[0-9]+(?:\.[0-9]+)*)"
    r"(?:[-_.]?(?P<pre_l>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?P<pre_n>[0-9]+)?)?"
    r"(?:(?:-(?P<post_n1>[0-9]+))|(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n2>[0-9]+)?))?"
    r"(?:[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>[0-9]+)?)?"
    r"(?:\+(?P<local>[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*))?\Z",
    re.IGNORECASE | re.ASCII,
)
_PEP440_PREFIX_RE = re.compile(
    r"^v?(?:(?P<epoch>[0-9]+)!)?(?P<release>[0-9]+(?:\.[0-9]+)*)\.\*\Z",
    re.IGNORECASE | re.ASCII,
)
_PRE_STAGE_MAP: dict[str, int] = {
    "a": 0,
    "alpha": 0,
    "b": 1,
    "beta": 1,
    "c": 2,
    "pre": 2,
    "preview": 2,
    "rc": 2,
}
_MARKER_TOKEN_RE = re.compile(
    r"(?:"
    r"(?P<lparen>\()"
    r"|(?P<rparen>\))"
    r"|(?P<op>===|==|!=|<=|>=|~=|<(?!>)|>|\bnot[ \t]+in\b|\bin\b)"
    r"|(?P<bool>\band\b|\bor\b)"
    r"|(?P<str>'[^']*'|\"[^\"]*\")"
    r"|(?P<ident>[A-Za-z_][A-Za-z0-9_.]*)"
    r")",
    re.ASCII,
)
_MARKER_VAR_ALIASES: dict[str, str] = {
    "python_version": "python_version",
    "python_full_version": "python_full_version",
    "os_name": "os_name",
    "os.name": "os_name",
    "sys_platform": "sys_platform",
    "sys.platform": "sys_platform",
    "platform_release": "platform_release",
    "platform_system": "platform_system",
    "platform_version": "platform_version",
    "platform.version": "platform_version",
    "platform_machine": "platform_machine",
    "platform.machine": "platform_machine",
    "platform_python_implementation": "platform_python_implementation",
    "platform.python_implementation": "platform_python_implementation",
    "python_implementation": "platform_python_implementation",
    "implementation_name": "implementation_name",
    "implementation_version": "implementation_version",
    "extra": "extra",
}
_VERSION_MARKER_VARS: frozenset[str] = frozenset(
    {"python_version", "python_full_version", "implementation_version", "platform_release"}
)


class _Pep440Version(NamedTuple):
    epoch: int
    raw_release: tuple[int, ...]
    release: tuple[int, ...]
    pre: tuple[int, int] | None
    post: int | None
    dev: int | None
    local: tuple[tuple[int, int, str], ...]
    public_key: tuple[int, tuple[int, ...], tuple[int, int, int], tuple[int, int], tuple[int, int]]


def _strip_trailing_zeros(nums: tuple[int, ...]) -> tuple[int, ...]:
    end = len(nums)
    while end > 0 and nums[end - 1] == 0:
        end -= 1
    return nums[:end]


def _parse_pep440_version(ver: str) -> _Pep440Version | None:
    m = _PEP440_VER_RE.fullmatch(ver.strip())
    if not m:
        return None
    epoch = int(m.group("epoch")) if m.group("epoch") else 0
    raw_release = tuple(int(part) for part in m.group("release").split("."))
    release = _strip_trailing_zeros(raw_release)
    pre_l = m.group("pre_l")
    pre: tuple[int, int] | None = (
        (_PRE_STAGE_MAP[pre_l.lower()], int(m.group("pre_n")) if m.group("pre_n") else 0)
        if pre_l is not None
        else None
    )
    post_raw = m.group("post_n1") if m.group("post_n1") is not None else m.group("post_n2")
    has_post = m.group("post_n1") is not None or m.group("post_l") is not None
    post: int | None = (int(post_raw) if post_raw else 0) if has_post else None
    has_dev = m.group("dev_l") is not None
    dev: int | None = (int(m.group("dev_n")) if m.group("dev_n") else 0) if has_dev else None

    local_raw = m.group("local")
    local_parts: list[tuple[int, int, str]] = []
    if local_raw:
        for seg in re.split(r"[._-]+", local_raw):
            if seg.isascii() and seg.isdigit():
                local_parts.append((1, int(seg), ""))
            else:
                local_parts.append((0, 0, seg.lower()))

    if pre is None and post is None and dev is not None:
        pre_key = (-1, 0, 0)
    elif pre is None:
        pre_key = (1, 0, 0)
    else:
        pre_key = (0, pre[0], pre[1])
    post_key = (0, post) if post is not None else (-1, 0)
    dev_key = (0, dev) if dev is not None else (1, 0)
    public_key = (epoch, release, pre_key, post_key, dev_key)
    return _Pep440Version(
        epoch=epoch,
        raw_release=raw_release,
        release=release,
        pre=pre,
        post=post,
        dev=dev,
        local=tuple(local_parts),
        public_key=public_key,
    )


def _prefix_matches(
    cand: _Pep440Version, prefix_epoch: int, prefix_release: tuple[int, ...]
) -> bool:
    if cand.epoch != prefix_epoch:
        return False
    prefix_len = len(prefix_release)
    padded_cand = (cand.raw_release + (0,) * prefix_len)[:prefix_len]
    return padded_cand == prefix_release


def _is_valid_pep440_specifier(op: str, req_ver: str) -> bool:
    cleaned = req_ver.strip()
    if op == "===":
        return _ARBITRARY_VER_RE.fullmatch(cleaned) is not None
    if op in ("==", "!=") and _PEP440_PREFIX_RE.fullmatch(cleaned) is not None:
        return True
    parsed = _parse_pep440_version(cleaned)
    if parsed is None:
        return False
    if op in (">=", ">", "<=", "<", "~=") and parsed.local:
        return False
    if op == "~=" and len(parsed.raw_release) < 2:
        return False
    return op in ("==", "!=", "~=", ">=", ">", "<=", "<")


def _decode_marker_str(raw_quoted: str) -> str:
    if "\\" not in raw_quoted and raw_quoted.isprintable():
        return raw_quoted[1:-1]
    try:
        decoded = ast.literal_eval(raw_quoted)
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f"invalid quoted string in marker: {raw_quoted!r}") from exc
    if not isinstance(decoded, str):
        raise ValueError(f"invalid quoted string in marker: {raw_quoted!r}")
    return decoded


def _parse_pep508_specifiers(
    spec: str,
) -> tuple[str, list[tuple[str, str]], str | None, list[str]] | None:
    """Stdlib PEP 508 parser -> (norm_pkg, [(op, ver), ...], marker_or_none, parse_errors)."""
    head_raw, sep, marker_raw = spec.partition(";")
    head = head_raw.strip()
    parse_errors: list[str] = []
    marker: str | None = None
    if sep:
        marker_trimmed = marker_raw.strip(" \t")
        if not marker_trimmed:
            parse_errors.append(f"pyproject.toml malformed empty marker in {spec!r}")
        else:
            marker = marker_trimmed
    if not head:
        return None
    m = PEP508_HEAD_RE.match(head)
    if not m:
        return None
    pkg_norm = _norm_pkg(m.group(1))
    rest = m.group(2).strip()
    if not rest or rest.startswith("@"):
        return pkg_norm, [], marker, parse_errors
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1].strip()
        if not rest:
            return pkg_norm, [], marker, parse_errors
    raw_clauses = rest.split(",")
    # PEP 508 permits a single trailing comma at the end of a non-empty specifier list.
    if len(raw_clauses) > 1 and raw_clauses[-1].strip() == "":
        raw_clauses = raw_clauses[:-1]
    clauses: list[tuple[str, str]] = []
    for raw_clause in raw_clauses:
        clause = raw_clause.strip()
        if not clause:
            parse_errors.append(
                f"pyproject.toml malformed empty version clause for {pkg_norm}: {spec!r}"
            )
            continue
        cm = PEP508_CLAUSE_RE.match(clause)
        if not cm:
            parse_errors.append(
                f"pyproject.toml malformed version specifier for {pkg_norm}: {clause!r}"
            )
            continue
        op, req_ver = cm.group(1), cm.group(2)
        if not _is_valid_pep440_specifier(op, req_ver):
            parse_errors.append(
                f"pyproject.toml malformed version specifier for {pkg_norm}: {clause!r}"
            )
            continue
        clauses.append((op, req_ver))
    return pkg_norm, clauses, marker, parse_errors


def _stdlib_marker_env(extra: str = "") -> dict[str, str]:
    impl_vi = sys.implementation.version
    impl_ver = f"{impl_vi.major}.{impl_vi.minor}.{impl_vi.micro}"
    if impl_vi.releaselevel != "final":
        impl_ver += f"{impl_vi.releaselevel[0]}{impl_vi.serial}"
    py_full_ver = platform.python_version()
    if py_full_ver.endswith("+"):
        py_full_ver = f"{py_full_ver}local"
    return {
        "os_name": os.name,
        "sys_platform": sys.platform,
        "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "python_full_version": py_full_ver,
        "implementation_name": sys.implementation.name,
        "implementation_version": impl_ver,
        "extra": extra,
    }


def _eval_stdlib_marker(
    marker: str,
    *,
    extra: str = "",
    env: dict[str, str] | None = None,
) -> bool:
    """Evaluate a PEP 508 environment marker using stdlib only (no eval); raises ValueError."""
    tokens: list[tuple[str, str]] = []
    pos = 0
    length = len(marker)
    while pos < length:
        if marker[pos] in (" ", "\t"):
            pos += 1
            continue
        m = _MARKER_TOKEN_RE.match(marker, pos)
        if not m or m.end() == pos:
            raise ValueError(f"unexpected token in marker at position {pos}: {marker[pos:]!r}")
        kind = m.lastgroup
        if kind is None:
            raise ValueError(f"invalid token in marker at position {pos}: {marker[pos:]!r}")
        tokens.append((kind, m.group(kind)))
        pos = m.end()
    if not tokens:
        raise ValueError("empty marker expression")

    marker_env = _stdlib_marker_env(extra=extra)
    if env is not None:
        marker_env.update(env)
    py_full = marker_env.get("python_full_version", "")
    if py_full.endswith("+"):
        marker_env["python_full_version"] = f"{py_full}local"
    idx = 0

    def _peek() -> tuple[str, str] | None:
        return tokens[idx] if idx < len(tokens) else None

    def _resolve_var(ident: str) -> str:
        canonical = _MARKER_VAR_ALIASES.get(ident)
        if canonical is None:
            raise ValueError(f"unknown marker variable {ident!r}")
        return canonical

    def _compare(lhs_tok: tuple[str, str], op_raw: str, rhs_tok: tuple[str, str]) -> bool:
        op = re.sub(r"[ \t]+", " ", op_raw.strip(" \t"))
        lhs_kind, lhs_val = lhs_tok
        rhs_kind, rhs_val = rhs_tok

        if lhs_kind == "ident":
            env_key = _resolve_var(lhs_val)
            lhs = marker_env[env_key]
            rhs = _resolve_var(rhs_val) if rhs_kind == "ident" else _decode_marker_str(rhs_val)
        elif rhs_kind == "ident":
            env_key = _resolve_var(rhs_val)
            lhs = _decode_marker_str(lhs_val)
            rhs = marker_env[env_key]
        else:
            raise ValueError(f"marker expression requires an environment variable: {marker!r}")

        if env_key == "extra":
            lhs = _norm_extra(lhs)
            rhs = _norm_extra(rhs)

        if env_key in _VERSION_MARKER_VARS and _is_valid_pep440_specifier(op, rhs):
            return _stdlib_clause_satisfied(lhs, op, rhs)

        if op == "in":
            return lhs in rhs
        if op == "not in":
            return lhs not in rhs
        if op == "==":
            return lhs == rhs
        if op == "!=":
            return lhs != rhs
        if op in ("<=", ">="):
            return lhs == rhs
        if op in ("<", ">"):
            return False
        raise ValueError(f"undefined marker comparison {op!r} on {lhs!r} and {rhs!r}")

    def _parse_or() -> bool:
        nonlocal idx
        val = _parse_and()
        while (tok := _peek()) is not None and tok == ("bool", "or"):
            idx += 1
            rhs = _parse_and()
            val = val or rhs
        return val

    def _parse_and() -> bool:
        nonlocal idx
        val = _parse_expr()
        while (tok := _peek()) is not None and tok == ("bool", "and"):
            idx += 1
            rhs = _parse_expr()
            val = val and rhs
        return val

    def _parse_expr() -> bool:
        nonlocal idx
        tok = _peek()
        if tok is None:
            raise ValueError("unexpected end of marker")
        if tok[0] == "lparen":
            idx += 1
            val = _parse_or()
            close_tok = _peek()
            if close_tok is None or close_tok[0] != "rparen":
                raise ValueError("unclosed parenthesis in marker")
            idx += 1
            return val
        if tok[0] not in ("ident", "str"):
            raise ValueError(f"unexpected token {tok!r}")
        lhs_tok = tok
        idx += 1
        op_tok = _peek()
        if op_tok is None or op_tok[0] != "op":
            raise ValueError(f"expected operator after {lhs_tok!r}")
        idx += 1
        rhs_tok = _peek()
        if rhs_tok is None or rhs_tok[0] not in ("ident", "str"):
            raise ValueError(f"expected value after {op_tok!r}")
        idx += 1
        return _compare(lhs_tok, op_tok[1], rhs_tok)

    result = _parse_or()
    if idx != len(tokens):
        raise ValueError(f"unexpected trailing token in marker: {tokens[idx]!r}")
    return result


def _stdlib_clause_satisfied(lock_ver: str, op: str, req_ver: str) -> bool:
    if op == "===":
        req_clean = req_ver.strip()
        if _ARBITRARY_VER_RE.fullmatch(req_clean) is None:
            return False
        return lock_ver.lower() == req_clean.lower()

    cand = _parse_pep440_version(lock_ver)
    if cand is None:
        return False

    req_clean = req_ver.strip()
    if op == "==":
        pm = _PEP440_PREFIX_RE.fullmatch(req_clean)
        if pm:
            prefix_epoch = int(pm.group("epoch")) if pm.group("epoch") else 0
            prefix_release = tuple(int(part) for part in pm.group("release").split("."))
            return _prefix_matches(cand, prefix_epoch, prefix_release)
        spec = _parse_pep440_version(req_clean)
        if spec is None:
            return False
        if cand.public_key != spec.public_key:
            return False
        if spec.local:
            return cand.local == spec.local
        return True

    if op == "!=":
        pm = _PEP440_PREFIX_RE.fullmatch(req_clean)
        if pm:
            prefix_epoch = int(pm.group("epoch")) if pm.group("epoch") else 0
            prefix_release = tuple(int(part) for part in pm.group("release").split("."))
            return not _prefix_matches(cand, prefix_epoch, prefix_release)
        spec = _parse_pep440_version(req_clean)
        if spec is None:
            return False
        if cand.public_key != spec.public_key:
            return True
        if spec.local:
            return cand.local != spec.local
        return False

    spec = _parse_pep440_version(req_clean)
    if spec is None or spec.local:
        return False

    if op == "~=":
        if len(spec.raw_release) < 2:
            return False
        return cand.public_key >= spec.public_key and _prefix_matches(
            cand, spec.epoch, spec.raw_release[:-1]
        )
    if op == ">=":
        return cand.public_key >= spec.public_key
    if op == "<=":
        return cand.public_key <= spec.public_key
    if op == ">":
        if spec.dev is not None or spec.post is not None:
            return cand.public_key > spec.public_key
        return cand.public_key > spec.public_key and (
            cand.epoch,
            cand.release,
            cand.pre,
        ) != (spec.epoch, spec.release, spec.pre)
    if op == "<":
        if spec.pre is None and spec.dev is None:
            # PEP 440 <V excludes pre/dev releases of V when V is not a pre-release.
            bound_pre_key = (-1, 0, 0) if spec.post is None else (1, 0, 0)
            bound_post_key = (-1, 0) if spec.post is None else (0, spec.post)
            bound_key = (spec.epoch, spec.release, bound_pre_key, bound_post_key, (0, 0))
            return cand.public_key < bound_key
        return cand.public_key < spec.public_key
    return False


def _format_clause_error(norm_name: str, lock_ver: str, op: str, req_ver: str) -> str:
    if op == "==":
        return f"uv.lock {norm_name}=={lock_ver} != pyproject.toml exact pin =={req_ver}"
    if op == "===":
        return f"uv.lock {norm_name}=={lock_ver} != pyproject.toml arbitrary pin ==={req_ver}"
    if op == "~=":
        return f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml ~={req_ver}"
    if op == ">=":
        return f"uv.lock {norm_name}=={lock_ver} < pyproject.toml lower bound >={req_ver}"
    if op == ">":
        return f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml lower bound >{req_ver}"
    if op in ("<=", "<"):
        return f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml upper bound {op}{req_ver}"
    if op == "!=":
        return f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml exclusion !={req_ver}"
    return f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml specifier {op}{req_ver}"


def _norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _norm_extra(name: str) -> str:
    # PEP 685: normalize case and [-_.] runs WITHOUT stripping whitespace inside literals.
    return re.sub(r"[-_.]+", "-", name).lower()


def _semver_key(
    ver: str,
) -> tuple[int, tuple[int, ...], tuple[int, int, int], tuple[int, int], tuple[int, int]]:
    parsed = _parse_pep440_version(ver)
    if parsed is not None:
        return parsed.public_key

    cleaned = ver.strip()
    stripped = cleaned.lstrip("v")
    pre_match = PRERELEASE_RE.search(stripped)
    if pre_match:
        base_str = stripped[: pre_match.start()]
        pre_str = stripped[pre_match.start() :]
        pre_nums = tuple(int(n) for n in re.findall(r"[0-9]+", pre_str)[:4])
        pre_key = (0, 2, pre_nums[0] if pre_nums else 0)
    else:
        base_str = stripped
        pre_key = (1, 0, 0)
    release = _strip_trailing_zeros(tuple(int(n) for n in re.findall(r"[0-9]+", base_str)[:4]))
    return (0, release, pre_key, (-1, 0), (1, 0))


def _https_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> Any:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS upstream URL: {url!r}")
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "mac-sota-ecosystem-upstream-watch/1.0",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def parse_pinned_actions_table(
    md_text: str,
) -> tuple[dict[str, tuple[str, str, set[str]]], list[str]]:
    """Parse `## Pinned GitHub Actions` table from UPSTREAM.md."""
    errors: list[str] = []
    registered: dict[str, tuple[str, str, set[str]]] = {}
    in_section = False
    section_found = False

    for lineno, raw_line in enumerate(md_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("## "):
            if in_section:
                break
            if stripped == "## Pinned GitHub Actions":
                in_section = True
                section_found = True
            continue
        if not in_section or not stripped.startswith("|"):
            continue
        if stripped.startswith("| Action |") or stripped.startswith("| :---"):
            continue
        m = PINNED_ACTION_ROW_RE.match(stripped)
        if not m:
            errors.append(f"UPSTREAM.md:{lineno}: malformed Pinned GitHub Actions row")
            continue
        action_repo, tag, sha, wf_col = (part.strip() for part in m.groups())
        wf_names = [w.strip() for w in re.findall(r"`([^`]+)`", wf_col) if w.strip()]
        leftover = re.sub(r"`[^`]+`", "", wf_col).replace(",", "").strip()
        if not wf_names or leftover or any(not w.endswith((".yml", ".yaml")) for w in wf_names):
            errors.append(
                f"UPSTREAM.md:{lineno}: malformed workflow list for {action_repo!r}: {wf_col!r}"
            )
            continue
        if action_repo in registered:
            errors.append(f"UPSTREAM.md:{lineno}: duplicate Pinned GitHub Action {action_repo!r}")
            continue
        registered[action_repo] = (tag, sha, set(wf_names))

    if not section_found:
        errors.append("UPSTREAM.md missing '## Pinned GitHub Actions' section")
    elif not registered:
        errors.append("UPSTREAM.md '## Pinned GitHub Actions' table has zero registered actions")
    return registered, errors


def _unquote_yaml_scalar(raw: str) -> str:
    val = raw.strip()
    if not val:
        return ""
    if val[0] in ("'", '"'):
        q = val[0]
        end = val.find(q, 1)
        if end != -1:
            return val[1:end]
        return val.strip(q)
    if " #" in val:
        val = val.split(" #", 1)[0].rstrip()
    return val


def parse_workflow_steps(
    wf_text: str,
    *,
    strict_ci: bool = False,
) -> tuple[list[dict[str, Any]], list[tuple[int, str, str, str]]]:
    """Pure-stdlib GitHub Actions job/step parser for Action inputs and literal run blocks."""
    steps: list[dict[str, Any]] = []
    uses_entries: list[tuple[int, str, str, str]] = []

    # Linux provisions actionlint. macOS runs parity before mise, and the
    # weekly job runs bare Python, so neither can require the executable.
    actionlint = shutil.which("actionlint") if strict_ci else None
    if actionlint:
        try:
            subprocess.run(
                [actionlint, "-shellcheck=", "-pyflakes=", "-"],
                input=wf_text,
                text=True,
                capture_output=True,
                check=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("actionlint rejected CI workflow or could not run") from exc
    bare_keys: dict[int, set[str]] = {}
    root_key = ""
    root_env: dict[str, str] = {}
    in_jobs = False
    job_indent: int | None = None
    current_job: str | None = None
    in_steps = False
    steps_indent: int | None = None
    step_indent: int | None = None
    current_step: dict[str, Any] | None = None
    sub_block: str | None = None
    sub_indent: int | None = None
    block_scalar_indent: int | None = None
    run_lines: list[str] | None = None

    for lineno, raw_line in enumerate(wf_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            if (
                strict_ci
                and run_lines is not None
                and stripped.startswith("#")
                and block_scalar_indent is not None
                and len(raw_line) - len(raw_line.lstrip()) > block_scalar_indent
            ):
                run_lines.append(stripped)
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))

        if block_scalar_indent is not None:
            if indent > block_scalar_indent:
                if run_lines is not None:
                    run_lines.append(stripped)
                continue
            block_scalar_indent = None
            run_lines = None

        if strict_ci:
            # Weekly parity runs on bare Python. Only admit the CI file's block
            # mappings, plain keys and block steps. Never ignore unknown syntax.
            is_step = indent == 6 and stripped.startswith(("- name: ", "- uses: ", "- run: "))
            field = _YAML_KV_RE.fullmatch(stripped[2:] if is_step else stripped)
            if not field or indent % 2:
                raise ValueError(f"unsupported CI mapping at line {lineno}")
            key, value = field.groups()
            if not actionlint:
                # In the bare subset, "- key:" belongs to the mapping two
                # columns past the dash, just like the rest of that step.
                while bare_keys and max(bare_keys) > indent:
                    bare_keys.pop(max(bare_keys))
                keys = bare_keys.setdefault(indent + 2 if is_step else indent, set())
                if key.casefold() in keys:
                    raise ValueError(f"duplicate CI field at line {lineno}")
                keys.add(key.casefold())
            if indent == 0:
                root_key = key
            elif root_key == "env":
                if indent != 2:
                    raise ValueError(f"unsupported CI environment at line {lineno}")
                root_env[key] = _unquote_yaml_scalar(value)
            if (
                key == "defaults"
                or value.startswith(("&", "*", "!"))
                or (value.startswith(("{", "[")) and value not in {"{}", "[main]"})
                or (key in {"env", "with", "steps"} and value)
                or (
                    in_jobs
                    and (
                        (indent == 2 and value)
                        or (
                            indent == 4
                            and key
                            not in {"name", "runs-on", "timeout-minutes", "permissions", "steps"}
                        )
                        or (indent == 6 and not is_step and key != "contents")
                        or (indent == 8 and key not in {"uses", "with", "env", "shell", "run"})
                        or indent > 10
                    )
                )
            ):
                raise ValueError(f"unsupported CI field at line {lineno}")

        if indent == 0:
            if re.match(r"^jobs:\s*(?:#.*)?$", stripped):
                in_jobs = True
                job_indent = None
                current_job = None
                in_steps = False
                steps_indent = None
                step_indent = None
                current_step = None
                sub_block = None
                sub_indent = None
            elif re.match(r"^[A-Za-z0-9_.-]+:", stripped):
                in_jobs = False
                job_indent = None
                current_job = None
                in_steps = False
                steps_indent = None
                step_indent = None
                current_step = None
                sub_block = None
                sub_indent = None
            if _YAML_BLOCK_SCALAR_RE.match(stripped):
                block_scalar_indent = indent
            continue

        if in_jobs:
            if job_indent is None and re.match(r"^[A-Za-z0-9_-]+:\s*(?:#.*)?$", stripped):
                job_indent = indent
            if job_indent is not None and indent == job_indent:
                jm = re.match(r"^([A-Za-z0-9_-]+):\s*(?:#.*)?$", stripped)
                if jm:
                    current_job = jm.group(1)
                    in_steps = False
                    steps_indent = None
                    step_indent = None
                    current_step = None
                    sub_block = None
                    sub_indent = None
                    continue

            if current_job is not None and job_indent is not None and indent > job_indent:
                if not in_steps and re.match(r"^steps:\s*(?:#.*)?$", stripped):
                    in_steps = True
                    steps_indent = indent
                    step_indent = None
                    current_step = None
                    sub_block = None
                    sub_indent = None
                    continue
                if in_steps and steps_indent is not None and indent <= steps_indent:
                    in_steps = False
                    steps_indent = None
                    step_indent = None
                    current_step = None
                    sub_block = None
                    sub_indent = None

        effective_indent = indent
        effective_stripped = stripped
        if (
            in_steps
            and (stripped.startswith("- ") or stripped == "-")
            and (step_indent is None or indent == step_indent)
        ):
            step_indent = indent
            current_step = {
                "job": current_job or "<workflow>",
                "lineno": lineno,
                "uses_lineno": None,
                "uses_target": None,
                "uses_comment": "",
                "with": {},
                "env": {},
            }
            steps.append(current_step)
            sub_block = None
            sub_indent = None
            effective_stripped = stripped[1:].strip()
            effective_indent = indent + 2
            if not effective_stripped:
                continue

        um = USES_RE.match(raw_line)
        if um:
            target = um.group(1).strip()
            comment = (um.group(2) or "").strip()
            uses_entries.append((lineno, current_job or "<workflow>", target, comment))
            if current_step is not None:
                current_step["uses_lineno"] = lineno
                current_step["uses_target"] = target
                current_step["uses_comment"] = comment
            continue

        if current_step is not None:
            if sub_block is not None and sub_indent is not None:
                if effective_indent <= sub_indent:
                    sub_block = None
                    sub_indent = None
                else:
                    kv = _YAML_KV_RE.match(effective_stripped)
                    if kv:
                        current_step[sub_block][kv.group(1)] = _unquote_yaml_scalar(kv.group(2))
                    if _YAML_BLOCK_SCALAR_RE.match(effective_stripped):
                        block_scalar_indent = effective_indent
                    continue

            sub_m = re.match(r"^(with|env):\s*(?:#.*)?$", effective_stripped)
            if sub_m:
                sub_block = sub_m.group(1)
                sub_indent = effective_indent
                continue

            if step_indent is not None and effective_indent == step_indent + 2:
                kv = _YAML_KV_RE.match(effective_stripped)
                if kv and kv.group(1) == "run" and re.fullmatch(r"\|-?(?:\s+#.*)?", kv.group(2)):
                    run_lines = []
                    current_step["run"] = run_lines
                elif kv and kv.group(1) in ("name", "shell", "if", "continue-on-error"):
                    current_step[kv.group(1)] = _unquote_yaml_scalar(kv.group(2))

        if _YAML_BLOCK_SCALAR_RE.match(effective_stripped):
            block_scalar_indent = effective_indent

    if strict_ci and root_env != {"PYTHONDONTWRITEBYTECODE": "1"}:
        raise ValueError("unexpected workflow-level CI environment")
    return steps, uses_entries


def check_parity(repo_root: Path) -> tuple[list[str], dict[str, dict[str, Any]]]:
    errors: list[str] = []
    upstream_map_path = repo_root / "UPSTREAM_MAP.toml"
    upstream_md_path = repo_root / "UPSTREAM.md"
    mise_path = repo_root / "mise.toml"
    core_mise_path = repo_root / "core" / "mise.config.toml"
    pyproject_path = repo_root / "pyproject.toml"
    uv_lock_path = repo_root / "uv.lock"
    installer_path = repo_root / "scripts" / "install-mac-foundation.sh"
    ci_yml_path = repo_root / ".github" / "workflows" / "ci.yml"

    for req_file in (
        upstream_map_path,
        upstream_md_path,
        mise_path,
        core_mise_path,
        pyproject_path,
        uv_lock_path,
        installer_path,
        ci_yml_path,
    ):
        if not req_file.is_file():
            errors.append(f"Missing required parity file: {req_file.relative_to(repo_root)}")
    if errors:
        return errors, {}

    cfg = tomllib.loads(upstream_map_path.read_text(encoding="utf-8"))
    pins_raw = cfg.get("pins", {})
    if not isinstance(pins_raw, dict) or not pins_raw:
        return ["UPSTREAM_MAP.toml missing non-empty [pins] table"], {}
    for key, entry in pins_raw.items():
        if not isinstance(entry, dict):
            return [f"UPSTREAM_MAP.toml [pins.{key}] must be a table"], {}
        if "mise_tool" in entry and (
            not isinstance(entry["mise_tool"], str) or not entry["mise_tool"].strip()
        ):
            return [f"Invalid mise_tool in [pins.{key}]"], {}
    pins: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in pins_raw.items()}

    # 1. UPSTREAM.md <-> UPSTREAM_MAP.toml 1:1 bijection
    md_rows: dict[str, tuple[str, str, str, str]] = {}
    for lineno, raw_line in enumerate(
        upstream_md_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        stripped = raw_line.strip()
        if not stripped.startswith("| **M"):
            continue
        m = UPSTREAM_ROW_RE.match(stripped)
        if not m:
            errors.append(f"UPSTREAM.md:{lineno}: malformed layer table row")
            continue
        layer, winner_id, _url, gh_repo, spdx, version, _role = m.groups()
        if winner_id in md_rows:
            errors.append(f"UPSTREAM.md:{lineno}: duplicate winner id {winner_id!r}")
            continue
        md_rows[winner_id] = (layer, gh_repo.strip(), spdx.strip(), version.strip())

    missing_in_md = sorted(set(pins) - set(md_rows))
    extra_in_md = sorted(set(md_rows) - set(pins))
    if missing_in_md:
        errors.append(f"UPSTREAM.md missing [pins.*] entries: {missing_in_md}")
    if extra_in_md:
        errors.append(f"UPSTREAM.md has extra entries absent from UPSTREAM_MAP.toml: {extra_in_md}")
    for key in sorted(set(pins) & set(md_rows)):
        p = pins[key]
        m_layer, m_repo, m_lic, m_ver = md_rows[key]
        if (m_layer, m_repo, m_lic, m_ver) != (
            str(p.get("layer", "")),
            str(p.get("repo", "")),
            str(p.get("license", "")),
            str(p.get("version", "")),
        ):
            errors.append(
                f"UPSTREAM.md drift for {key!r}: md={(m_layer, m_repo, m_lic, m_ver)!r} "
                f"!= toml={(p.get('layer'), p.get('repo'), p.get('license'), p.get('version'))!r}"
            )

    # 2. mise.toml <-> core/mise.config.toml <-> UPSTREAM_MAP.toml
    mise_tools = tomllib.loads(mise_path.read_text(encoding="utf-8")).get("tools", {})
    core_mise_tools = tomllib.loads(core_mise_path.read_text(encoding="utf-8")).get("tools", {})
    if mise_tools != core_mise_tools:
        errors.append("mise.toml [tools] != core/mise.config.toml [tools]")
    mise_alias_to_pin: dict[str, str] = {}
    for pin_key, pin_entry in pins.items():
        mise_alias = str(pin_entry.get("mise_tool", "")).strip()
        if mise_alias:
            mise_alias_to_pin[mise_alias] = pin_key
            if mise_alias not in mise_tools:
                errors.append(
                    f"mise.toml missing UPSTREAM_MAP [pins.{pin_key}] mise_tool {mise_alias!r}"
                )
    for tool_name, tool_ver in sorted(mise_tools.items()):
        if tool_name in ("python", "node"):
            continue
        pin_key = mise_alias_to_pin.get(tool_name, tool_name)
        if pin_key not in pins:
            errors.append(f"mise.toml tool {tool_name!r} missing from UPSTREAM_MAP.toml [pins.*]")
            continue
        expected_ver = str(pins[pin_key].get("version", ""))
        if str(tool_ver).lstrip("v") != expected_ver.lstrip("v"):
            errors.append(
                f"mise.toml {tool_name}={tool_ver!r} != UPSTREAM_MAP.toml {expected_ver!r}"
            )

    # 3. uv.lock <-> pyproject.toml <-> UPSTREAM_MAP.toml
    uv_lock = tomllib.loads(uv_lock_path.read_text(encoding="utf-8"))
    locked_py: dict[str, str] = {}
    for pkg in uv_lock.get("package", []):
        name = _norm_pkg(str(pkg.get("name", "")))
        raw_ver = pkg.get("version", "")
        ver = raw_ver if isinstance(raw_ver, str) else str(raw_ver)
        if name and ver.strip():
            locked_py[name] = ver

    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    dep_entries: list[tuple[Any, str]] = []
    project_tbl = pyproject.get("project", {})
    if isinstance(project_tbl, dict):
        proj_deps = project_tbl.get("dependencies", [])
        if isinstance(proj_deps, list):
            dep_entries.extend((spec, "") for spec in proj_deps)
        opt_deps = project_tbl.get("optional-dependencies", {})
        if isinstance(opt_deps, dict):
            for opt_grp, specs in sorted(opt_deps.items()):
                if isinstance(specs, list):
                    extra_name = str(opt_grp)
                    dep_entries.extend((spec, extra_name) for spec in specs)
    dep_groups = pyproject.get("dependency-groups", {})
    if isinstance(dep_groups, dict):
        for _grp, specs in sorted(dep_groups.items()):
            if isinstance(specs, list):
                dep_entries.extend((spec, "") for spec in specs)

    packaging_req = _PackagingRequirement if _HAS_PACKAGING else None
    invalid_req = _InvalidRequirement if _HAS_PACKAGING else None
    invalid_ver = _InvalidVersion if _HAS_PACKAGING else None
    undefined_cmp = _UndefinedComparison if _HAS_PACKAGING else None
    undefined_env = _UndefinedEnvironmentName if _HAS_PACKAGING else None
    use_packaging = (
        packaging_req is not None
        and invalid_req is not None
        and invalid_ver is not None
        and undefined_cmp is not None
        and undefined_env is not None
    )

    active_pkg_specs: dict[str, list[Any]] = {}
    active_stdlib_bounds: dict[str, list[tuple[str, str]]] = {}
    for spec, extra_name in dep_entries:
        if not isinstance(spec, str):
            continue
        if (
            use_packaging
            and packaging_req is not None
            and invalid_req is not None
            and undefined_cmp is not None
            and undefined_env is not None
        ):
            try:
                req = packaging_req(spec)
            except invalid_req as exc:
                errors.append(f"pyproject.toml malformed requirement {spec!r}: {exc}")
                continue
            pkg_norm = _norm_pkg(req.name)
            has_wildcard_eq = False
            for sp in req.specifier:
                if sp.operator == "==" and "*" in sp.version:
                    errors.append(
                        f"pyproject.toml wildcard exact pin not allowed: {pkg_norm}=={sp.version}"
                    )
                    has_wildcard_eq = True
            if has_wildcard_eq:
                continue
            if req.marker is not None:
                try:
                    marker_active = req.marker.evaluate({"extra": extra_name})
                except (undefined_cmp, undefined_env) as exc:
                    errors.append(f"pyproject.toml invalid marker in {spec!r}: {exc}")
                    continue
                if not marker_active:
                    continue
            active_pkg_specs.setdefault(pkg_norm, []).extend(req.specifier)
        else:
            parsed = _parse_pep508_specifiers(spec)
            if parsed is None:
                errors.append(f"pyproject.toml malformed requirement {spec!r}")
                continue
            pkg_norm, clauses, marker, parse_errors = parsed
            errors.extend(parse_errors)
            has_wildcard_eq = False
            for op, req_ver in clauses:
                if op == "==" and "*" in req_ver:
                    errors.append(
                        f"pyproject.toml wildcard exact pin not allowed: {pkg_norm}=={req_ver}"
                    )
                    has_wildcard_eq = True
            if has_wildcard_eq:
                continue
            if marker is not None:
                try:
                    marker_active = _eval_stdlib_marker(marker, extra=extra_name)
                except ValueError as exc:
                    errors.append(f"pyproject.toml invalid marker in {spec!r}: {exc}")
                    continue
                if not marker_active:
                    continue
            active_stdlib_bounds.setdefault(pkg_norm, []).extend(clauses)

    for key, p in sorted(pins.items()):
        pypi_pkg = p.get("pypi_package")
        if not pypi_pkg:
            continue
        norm_name = _norm_pkg(str(pypi_pkg))
        if norm_name in locked_py:
            pinned_ver = str(p.get("version", ""))
            lock_ver = locked_py[norm_name]
            if lock_ver != pinned_ver:
                errors.append(
                    f"uv.lock {norm_name}=={lock_ver} != "
                    f"UPSTREAM_MAP [pins.{key}].version={pinned_ver}"
                )
            if use_packaging and invalid_ver is not None:
                specs_for_pkg = active_pkg_specs.get(norm_name, [])
                for sp in specs_for_pkg:
                    try:
                        matched = sp.contains(lock_ver, prereleases=True)
                    except invalid_ver:
                        matched = False
                    if not matched:
                        errors.append(
                            _format_clause_error(norm_name, lock_ver, sp.operator, sp.version)
                        )
            else:
                for op, req_ver in active_stdlib_bounds.get(norm_name, []):
                    if not _stdlib_clause_satisfied(lock_ver, op, req_ver):
                        errors.append(_format_clause_error(norm_name, lock_ver, op, req_ver))
        elif (use_packaging and norm_name in active_pkg_specs) or (
            not use_packaging and norm_name in active_stdlib_bounds
        ):
            errors.append(
                f"uv.lock missing pyproject.toml-pinned pypi_package {norm_name!r} "
                f"(declared in UPSTREAM_MAP [pins.{key}])"
            )

    # 4. install-mac-foundation.sh, doctor-mac-foundation.sh & plugins/*/bin/*.sh pins
    installer_text = installer_path.read_text(encoding="utf-8")
    bifrost_pin = pins.get("bifrost", {})
    bifrost_transport_tag = str(bifrost_pin.get("version", "")).removeprefix("transports/")
    cbm_ver = str(pins["codebase-memory-mcp"]["version"]).lstrip("v")
    expected_installer_tokens = (
        f'MISE_VERSION_PIN="v{pins["mise"]["version"]}"',
        f'XERJ_VERSION="{str(pins["xerj"]["version"]).lstrip("v")}"',
        f'readonly CODEBASE_MEMORY_VERSION="{cbm_ver}"',
        'readonly CODEBASE_MEMORY_VERSION_LINE="codebase-memory-mcp ${CODEBASE_MEMORY_VERSION}"',
        (
            "readonly CODEBASE_MEMORY_MISE_SPEC="
            '"github:DeusData/codebase-memory-mcp@v${CODEBASE_MEMORY_VERSION}"'
        ),
        f"zensical=={pins['zensical']['version']}",
        f"skillevaluator[tier2,tier3]=={pins['skillevaluator']['version']}",
        f"aqua:earendil-works/pi@{pins['pi']['version']}",
        f'BIFROST_SHA256="{bifrost_pin.get("darwin_arm64_sha256", "")}"',
        f'BIFROST_TRANSPORT_VERSION="{bifrost_transport_tag}"',
        f"promptfoo@{pins['promptfoo']['version']}",
    )
    for tok in expected_installer_tokens:
        if tok not in installer_text:
            errors.append(f"scripts/install-mac-foundation.sh missing pin token: {tok}")

    # Verify executable `mise use -g` binds directly to canonical CODEBASE_MEMORY_MISE_SPEC
    # (never accepts a stale dry-run echo or comment masking a drifted executable command).
    exec_lines = [
        ln.strip()
        for ln in installer_text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    mise_use_exec_lines = [
        ln for ln in exec_lines if re.match(r"^(?:run_cmd\s+)?mise\s+use\s+-g\b", ln)
    ]
    pi_args = [line for line in mise_use_exec_lines if "aqua:earendil-works/pi@" in line]
    if pi_args != [f'run_cmd mise use -g "aqua:earendil-works/pi@{pins["pi"]["version"]}"']:
        errors.append(
            "scripts/install-mac-foundation.sh: executable Pi mise argument must match [pins.pi]"
        )
    if 'mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"' not in mise_use_exec_lines:
        errors.append(
            "scripts/install-mac-foundation.sh missing executable binding: "
            'mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"'
        )
    for ln in mise_use_exec_lines:
        if "codebase-memory-mcp" in ln:
            errors.append(
                "scripts/install-mac-foundation.sh executable `mise use -g` must bind "
                f'"${{CODEBASE_MEMORY_MISE_SPEC}}" rather than hardcoded spec: {ln}'
            )
    if not any(
        ln.startswith("printf '[dry-run]") and '"${CODEBASE_MEMORY_MISE_SPEC}"' in ln
        for ln in exec_lines
    ):
        errors.append(
            "scripts/install-mac-foundation.sh dry-run output must reference "
            '"${CODEBASE_MEMORY_MISE_SPEC}"'
        )

    doctor_path = repo_root / "scripts" / "doctor-mac-foundation.sh"
    if doctor_path.is_file():
        doctor_text = doctor_path.read_text(encoding="utf-8")
        expected_doc_cbm = f'readonly CODEBASE_MEMORY_VERSION="{cbm_ver}"'
        if expected_doc_cbm not in doctor_text:
            errors.append(f"scripts/doctor-mac-foundation.sh missing pin token: {expected_doc_cbm}")

    plugin_expected_tokens = (
        (
            "plugins/general-research-rag/bin/launch_docling.sh",
            f'DOCLING_MCP_VERSION="{pins["docling-mcp"]["version"]}"',
        ),
        (
            "plugins/general-research-rag/bin/launch_markitdown.sh",
            f'MARKITDOWN_MCP_VERSION="{pins["markitdown-mcp"]["version"]}"',
        ),
        (
            "plugins/general-research-rag/bin/launch_fetch.sh",
            f'FETCH_MCP_VERSION="{pins["mcp-server-fetch"]["version"]}"',
        ),
        (
            "plugins/touchdesigner-sota-mcp/bin/launch_td_bridge.sh",
            f"touchdesigner-mcp-server@{pins['8beeeaaat/touchdesigner-mcp']['version']}",
        ),
        (
            "plugins/touchdesigner-sota-mcp/bin/launch_td_docs.sh",
            f"@bottobot/td-mcp@{pins['@bottobot/td-mcp']['version']}",
        ),
        (
            "plugins/creative-av-sota-mcp/bin/launch_threejs_mcp.sh",
            f"threejs-devtools-mcp@{pins['threejs-devtools-mcp']['version']}",
        ),
        (
            "plugins/creative-av-sota-mcp/bin/launch_supercollider_mcp.sh",
            f"supercollider-mcp=={pins['supercollider-mcp']['version']}",
        ),
        (
            "plugins/creative-av-sota-mcp/bin/launch_ffmpeg_mcp.sh",
            f"ffmpeg-mcp-lite=={pins['ffmpeg-mcp-lite']['version']}",
        ),
        (
            "plugins/creative-av-sota-mcp/bin/launch_blender_mcp.sh",
            f"mcp-for-blender=={pins['mcp-for-blender']['version']}",
        ),
        (
            "plugins/creative-av-sota-mcp/bin/launch_ableton_mcp.sh",
            f"ableton-mcp=={pins['ableton-mcp']['version']}",
        ),
    )
    for rel_script, tok in plugin_expected_tokens:
        sp = repo_root / rel_script
        if not sp.is_file():
            errors.append(f"Missing plugin launcher: {rel_script}")
        elif tok not in sp.read_text(encoding="utf-8"):
            errors.append(f"{rel_script} missing expected pin token: {tok}")

    # 5. .github/workflows/*.yml registered GitHub Action SHA + release tag parity
    #    and per-job / per-step tool version parity across .github/workflows/ci.yml
    upstream_md_text = upstream_md_path.read_text(encoding="utf-8")
    pinned_actions, action_table_errors = parse_pinned_actions_table(upstream_md_text)
    errors.extend(action_table_errors)

    wf_dir = repo_root / ".github" / "workflows"
    workflow_files = sorted(wf_dir.glob("*.y*ml"))
    workflow_names = {wf.name for wf in workflow_files}
    observed_action_workflows: dict[str, set[str]] = {}
    ci_steps: list[dict[str, Any]] = []

    for wf in workflow_files:
        try:
            wf_steps, uses_entries = parse_workflow_steps(
                wf.read_text(encoding="utf-8"), strict_ci=wf.name == "ci.yml"
            )
        except ValueError as exc:
            return [f"ci.yml linux-gates gitleaks: {exc}"], pins
        if wf.name == "ci.yml":
            ci_steps = wf_steps
        for lineno, job_label, target, raw_comment in uses_entries:
            if target.startswith("./") or target.startswith("docker://"):
                continue
            if "@" not in target:
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): unpinned GitHub Action "
                    f"(40-char SHA required): {target!r}"
                )
                continue
            action_repo, action_sha = target.split("@", 1)
            if not SHA40_LOWER_RE.fullmatch(action_sha):
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): unpinned GitHub Action "
                    f"(40-char lowercase SHA required): {target!r}"
                )
                continue
            if action_repo not in pinned_actions:
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): unregistered GitHub Action "
                    f"{action_repo!r} absent from UPSTREAM.md Pinned GitHub Actions table"
                )
                continue
            reg_tag, reg_sha, reg_workflows = pinned_actions[action_repo]
            observed_action_workflows.setdefault(action_repo, set()).add(wf.name)
            if wf.name not in reg_workflows:
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): GitHub Action {action_repo!r} "
                    f"used in {wf.name} but UPSTREAM.md lists {sorted(reg_workflows)}"
                )
            if action_sha != reg_sha:
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): GitHub Action {action_repo!r} "
                    f"SHA {action_sha} != UPSTREAM.md {reg_sha} ({reg_tag})"
                )
            comment_tag = raw_comment.split()[0] if raw_comment else ""
            if comment_tag != reg_tag:
                errors.append(
                    f"{wf.name}:{lineno} (job {job_label}): GitHub Action {action_repo!r} "
                    f"release tag comment {raw_comment!r} != UPSTREAM.md {reg_tag!r}"
                )

    for action_repo, (_reg_tag, _reg_sha, reg_workflows) in sorted(pinned_actions.items()):
        for wf_name in sorted(reg_workflows):
            if wf_name not in workflow_names:
                errors.append(
                    f"UPSTREAM.md Pinned GitHub Actions lists missing workflow "
                    f"{wf_name!r} for {action_repo!r}"
                )
            elif wf_name not in observed_action_workflows.get(action_repo, set()):
                errors.append(
                    f"UPSTREAM.md Pinned GitHub Actions lists {action_repo!r} for "
                    f"{wf_name!r}, but {wf_name!r} does not use it"
                )

    # The CLI is MIT licensed. Reject the separately licensed Action even if re-registered.
    for action_repo in pinned_actions:
        if action_repo.casefold() == f"{pins['gitleaks']['repo']}-action".casefold():
            errors.append(f"UPSTREAM.md: use the pinned CLI instead of {action_repo}")

    expected_scan = r'''set -euo pipefail
test "$(gitleaks version)" = "VERSION"
failed=0
if test "$(git rev-parse --is-shallow-repository)" = false && git log -p -U0 --all >/dev/null; then
  history=$(gitleaks git --redact --config .gitleaks.toml --no-banner \
    --no-color -v --log-opts="--all" . 2>&1) || failed=1
  printf '%s\n' "$history"
  grep -Eq ' INF [1-9][0-9]* commits scanned\.$' <<<"$history" || failed=1
  grep -Eq ' INF no leaks found$' <<<"$history" || failed=1
  if grep -Eq '(^| )(ERR|FTL|WRN)( |$)' <<<"$history"; then failed=1; fi
else
  echo "Full Git history traversal required" >&2
  failed=1
fi
directory=$(gitleaks dir --redact --config .gitleaks.toml --no-banner \
  --no-color -v . 2>&1) || failed=1
printf '%s\n' "$directory"
grep -Eq ' INF no leaks found$' <<<"$directory" || failed=1
if grep -Eq '(^| )(ERR|FTL|WRN)( |$)' <<<"$directory"; then failed=1; fi
exit "$failed"'''.replace("VERSION", pins["gitleaks"]["version"])
    linux = [step for step in ci_steps if step["job"] == "linux-gates"]
    checkouts = [
        s for s in linux if (s["uses_target"] or "").lower().startswith("actions/checkout@")
    ]
    setups = [s for s in linux if (s["uses_target"] or "").lower().startswith("jdx/mise-action@")]
    scans = [
        s
        for s in linux
        if s.get("name") == "Scan history and working tree with Gitleaks"
        or any("gitleaks " in line for line in s.get("run", []))
    ]
    if not (
        len(checkouts) == len(setups) == len(scans) == 1
        and checkouts[0]["lineno"] < setups[0]["lineno"] < scans[0]["lineno"]
        and checkouts[0]["with"] == {"fetch-depth": "0", "persist-credentials": "false"}
        and set(setups[0]["with"]) == {"version", "install_args"}
        and {"gitleaks", "just"} <= set(setups[0]["with"]["install_args"].split())
        and all(not step["env"] for step in (checkouts[0], setups[0], scans[0]))
        and scans[0].get("shell") == "bash"
        and scans[0].get("run") == [line.strip() for line in expected_scan.splitlines()]
    ):
        errors.append(
            f"ci.yml (job linux-gates): require full checkout, mise install of gitleaks "
            f"{pins['gitleaks']['version']} and both redacted CLI scans in order"
        )

    # Validate EVERY job/step tool version pin in .github/workflows/ci.yml
    # (prevents a stale second job or second step from passing via a single substring match).
    ci_tool_expectations: dict[str, tuple[str, str, str, str]] = {
        "astral-sh/setup-uv": ("with", "version", str(pins["uv"]["version"]), "uv"),
        "jdx/mise-action": ("with", "version", str(pins["mise"]["version"]), "mise"),
        "zizmorcore/zizmor-action": ("with", "version", str(pins["zizmor"]["version"]), "zizmor"),
        "aquasecurity/trivy-action": (
            "with",
            "version",
            f"v{pins['trivy']['version']}",
            "trivy",
        ),
    }
    expected_uv_checksums: dict[str, str] = {
        "linux-gates": "7102a7a85acbd33cd847451ead0b1e955ce28029e17ddb6bcc2bbc35f8fa2595",
        "macos-arm64-native": "698daab0890891db80485b6f400c1952b322c651f0a2a0213ce933da91e6a368",
    }
    just_jobs: set[str] = set()
    observed_uv_jobs: set[str] = set()
    observed_ci_tool_counts: dict[str, int] = dict.fromkeys(ci_tool_expectations, 0)
    for step in ci_steps:
        uses_target = step.get("uses_target")
        if not isinstance(uses_target, str) or "@" not in uses_target:
            continue
        action_repo = uses_target.split("@", 1)[0]
        if action_repo not in ci_tool_expectations:
            continue
        if (
            action_repo == "jdx/mise-action"
            and "just" in step["with"].get("install_args", "").split()
        ):
            just_jobs.add(step["job"])
        observed_ci_tool_counts[action_repo] += 1
        section, field, expected_val, pin_key = ci_tool_expectations[action_repo]
        actual_val = step.get(section, {}).get(field)
        if actual_val != expected_val:
            errors.append(
                f"ci.yml:{step['uses_lineno']} (job {step['job']}): {action_repo} "
                f"{section}.{field}={actual_val!r} != UPSTREAM_MAP [pins.{pin_key}] "
                f"expected {expected_val!r}"
            )
        if action_repo == "astral-sh/setup-uv":
            job_name = str(step.get("job"))
            observed_uv_jobs.add(job_name)
            actual_checksum = step.get("with", {}).get("checksum")
            expected_checksum = expected_uv_checksums.get(job_name)
            if expected_checksum is None:
                errors.append(
                    f"ci.yml:{step['uses_lineno']} (job {job_name}): astral-sh/setup-uv "
                    f"missing expected per-OS checksum mapping"
                )
            elif not actual_checksum:
                errors.append(
                    f"ci.yml:{step['uses_lineno']} (job {job_name}): astral-sh/setup-uv "
                    f"missing required with.checksum for uv {expected_val}"
                )
            elif actual_checksum != expected_checksum:
                errors.append(
                    f"ci.yml:{step['uses_lineno']} (job {job_name}): astral-sh/setup-uv "
                    f"with.checksum={actual_checksum!r} != expected {expected_checksum!r}"
                )
    for missing_job in sorted(set(expected_uv_checksums) - just_jobs):
        errors.append(f"ci.yml (job {missing_job}): missing pinned just in mise install_args")
    for missing_uv_job in sorted(set(expected_uv_checksums) - observed_uv_jobs):
        errors.append(
            f".github/workflows/ci.yml (job {missing_uv_job}): missing required "
            f"astral-sh/setup-uv step with per-OS with.checksum"
        )
    for action_repo, count in sorted(observed_ci_tool_counts.items()):
        if count == 0:
            section, field, expected_val, _pin_key = ci_tool_expectations[action_repo]
            errors.append(
                f".github/workflows/ci.yml missing expected tool-pinning step for "
                f"{action_repo} ({section}.{field}={expected_val!r})"
            )

    return errors, pins


def _select_prefixed_release(
    releases: Any,
    tag_prefix: str,
    *,
    is_prerelease: bool,
) -> tuple[str, str] | None:
    if not isinstance(releases, list):
        return None
    for item in releases:
        if not isinstance(item, dict):
            continue
        if item.get("draft") is True:
            continue
        if not is_prerelease and item.get("prerelease") is True:
            continue
        tag = str(item.get("tag_name") or "").strip()
        if tag.startswith(tag_prefix):
            return tag, str(item.get("published_at") or "").strip()
    return None


def _query_github(
    repo: str,
    pinned: str,
    gh_bin: str | None,
    *,
    tag_prefix: str = "",
) -> tuple[str, str]:
    is_prerelease = bool(PRERELEASE_RE.search(pinned))
    if tag_prefix:
        if gh_bin:
            try:
                proc = subprocess.run(
                    [gh_bin, "api", f"repos/{repo}/releases?per_page=50"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    matched = _select_prefixed_release(
                        json.loads(proc.stdout), tag_prefix, is_prerelease=is_prerelease
                    )
                    if matched is not None:
                        return matched
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            data = _https_get_json(
                f"https://api.github.com/repos/{repo}/releases?per_page=50",
                headers=headers,
            )
            matched = _select_prefixed_release(data, tag_prefix, is_prerelease=is_prerelease)
            if matched is not None:
                return matched
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            TimeoutError,
            ValueError,
        ):
            pass
        return "unknown", ""

    if gh_bin:
        try:
            endpoint = (
                f"repos/{repo}/releases?per_page=1"
                if is_prerelease
                else f"repos/{repo}/releases/latest"
            )
            jq_expr = (
                ".[0] | [.tag_name, .published_at] | @tsv"
                if is_prerelease
                else "[.tag_name, .published_at] | @tsv"
            )
            proc = subprocess.run(
                [gh_bin, "api", endpoint, "--jq", jq_expr],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if (
                proc.returncode == 0
                and proc.stdout.strip()
                and not proc.stdout.strip().startswith("null")
            ):
                parts = proc.stdout.strip().split("\t")
                return parts[0], parts[1] if len(parts) > 1 else ""
            if not is_prerelease:
                pre_proc = subprocess.run(
                    [
                        gh_bin,
                        "api",
                        f"repos/{repo}/releases?per_page=1",
                        "--jq",
                        ".[0] | [.tag_name, .published_at] | @tsv",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if (
                    pre_proc.returncode == 0
                    and pre_proc.stdout.strip()
                    and not pre_proc.stdout.strip().startswith("null")
                ):
                    parts = pre_proc.stdout.strip().split("\t")
                    return parts[0], parts[1] if len(parts) > 1 else ""
            tag_proc = subprocess.run(
                [gh_bin, "api", f"repos/{repo}/tags?per_page=1", "--jq", ".[0].name"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if tag_proc.returncode == 0 and tag_proc.stdout.strip():
                return tag_proc.stdout.strip(), ""
        except (subprocess.TimeoutExpired, OSError):
            pass

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    urls = (
        [
            f"https://api.github.com/repos/{repo}/releases?per_page=1",
            f"https://api.github.com/repos/{repo}/tags?per_page=1",
        ]
        if is_prerelease
        else [
            f"https://api.github.com/repos/{repo}/releases/latest",
            f"https://api.github.com/repos/{repo}/releases?per_page=1",
            f"https://api.github.com/repos/{repo}/tags?per_page=1",
        ]
    )
    for url in urls:
        try:
            data = _https_get_json(url, headers=headers)
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            TimeoutError,
            ValueError,
        ):
            continue
        if isinstance(data, list) and data:
            item = data[0]
            if isinstance(item, dict):
                tag = str(item.get("tag_name") or item.get("name") or "")
                pub = str(item.get("published_at") or "")
                if tag:
                    return tag, pub
        elif isinstance(data, dict):
            tag = str(data.get("tag_name") or data.get("name") or "")
            pub = str(data.get("published_at") or "")
            if tag:
                return tag, pub
    return "unknown", ""


ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?$"
)


def _parse_utc_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or not ISO_DATETIME_RE.fullmatch(text):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_utc_iso(dt: datetime) -> str:
    utc_dt = dt.astimezone(UTC)
    if utc_dt.microsecond:
        frac = f"{utc_dt.microsecond:06d}".rstrip("0")
        return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _query_pypi(pkg: str) -> tuple[str, str]:
    try:
        data = _https_get_json(f"https://pypi.org/pypi/{pkg}/json")
        if isinstance(data, dict):
            info = data.get("info", {})
            if isinstance(info, dict):
                ver = str(info.get("version", "")).strip()
                if ver:
                    if info.get("yanked") is True:
                        return ver, ""
                    pub = ""
                    files: Any = None
                    releases = data.get("releases")
                    if isinstance(releases, dict) and ver in releases:
                        files = releases.get(ver)
                    elif isinstance(data.get("urls"), list):
                        files = data.get("urls")
                    if isinstance(files, list):
                        parsed_times = [
                            dt
                            for f in files
                            if isinstance(f, dict)
                            and f.get("yanked") is not True
                            and isinstance(f.get("upload_time_iso_8601"), str)
                            and (dt := _parse_utc_iso(f["upload_time_iso_8601"])) is not None
                        ]
                        if parsed_times:
                            pub = _format_utc_iso(min(parsed_times))
                    return ver, pub
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        TimeoutError,
        ValueError,
    ):
        pass
    return "unknown", ""


def _query_npm(pkg: str) -> tuple[str, str]:
    try:
        encoded = pkg.replace("/", "%2F")
        data = _https_get_json(f"https://registry.npmjs.org/{encoded}")
        if isinstance(data, dict):
            dist_tags = data.get("dist-tags")
            ver = ""
            if isinstance(dist_tags, dict):
                ver = str(dist_tags.get("latest", "")).strip()
            if not ver:
                ver = str(data.get("version", "")).strip()
            if ver:
                pub = ""
                time_map = data.get("time")
                if isinstance(time_map, dict):
                    raw_ts = time_map.get(ver)
                    if isinstance(raw_ts, str):
                        parsed = _parse_utc_iso(raw_ts)
                        if parsed is not None:
                            pub = _format_utc_iso(parsed)
                return ver, pub
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        TimeoutError,
        ValueError,
    ):
        pass
    return "unknown", ""


def _normalize_gh_tag(tag: str, *, tag_prefix: str = "") -> str:
    t = tag.strip()
    if tag_prefix and t.startswith(tag_prefix):
        return t[len(tag_prefix) :]
    if "@" in t and not t.startswith("v"):
        t = t.rsplit("@", 1)[-1]
    for prefix in ("transports/v", "rust-v", "py-v", "py-", "v"):
        if t.startswith(prefix):
            t = t[len(prefix) :]
            break
    return t


def _evaluate_cooldown(
    published_at: str | None,
    *,
    cooldown_days: int,
    now: datetime,
) -> tuple[float | None, bool | None, str]:
    pub_dt = _parse_utc_iso(published_at)
    if pub_dt is None:
        return None, None, ""
    age_delta = now - pub_dt
    raw_days = age_delta.total_seconds() / 86400.0
    # Floor to 2 decimals so an un-cleared release (age < cooldown_days) never rounds up to 7.0d.
    age_days = math.floor(raw_days * 100.0) / 100.0
    clears_at = _format_utc_iso(pub_dt + timedelta(days=cooldown_days))
    return age_days, age_delta >= timedelta(days=cooldown_days), clears_at


def run_online_checks(
    pins: dict[str, dict[str, Any]],
    *,
    cooldown_days: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    if now is None:
        check_now = datetime.now(UTC)
    elif now.tzinfo is None:
        check_now = now.replace(tzinfo=UTC)
    else:
        check_now = now.astimezone(UTC)
    gh_bin = shutil.which("gh")
    items: list[dict[str, Any]] = []
    for key in sorted(pins.keys()):
        entry = pins[key]
        repo = str(entry.get("repo", "")).strip()
        pinned = str(entry.get("version", "")).strip()
        tag_prefix = str(entry.get("github_tag_prefix", "")).strip()
        pypi_pkg = str(entry.get("pypi_package", "")).strip()
        npm_pkg = str(entry.get("npm_package", "")).strip()

        latest_github, github_pub = (
            _query_github(repo, pinned, gh_bin, tag_prefix=tag_prefix) if repo else ("unknown", "")
        )
        latest_pypi, pypi_pub = _query_pypi(pypi_pkg) if pypi_pkg else ("", "")
        latest_npm, npm_pub = _query_npm(npm_pkg) if npm_pkg else ("", "")

        norm_pinned = _normalize_gh_tag(pinned, tag_prefix=tag_prefix)
        authoritative_latest: str | None = None
        published_at = ""
        # Registry-backed pins (PyPI/npm) never fall back to GitHub tag/date when registry
        # lookup fails or returns empty metadata; GitHub metadata stays informational only.
        if pypi_pkg:
            if latest_pypi and latest_pypi != "unknown":
                authoritative_latest = latest_pypi
                published_at = pypi_pub
        elif npm_pkg:
            if latest_npm and latest_npm != "unknown":
                authoritative_latest = latest_npm
                published_at = npm_pub
        elif latest_github and latest_github != "unknown":
            authoritative_latest = _normalize_gh_tag(latest_github, tag_prefix=tag_prefix)
            published_at = github_pub

        if authoritative_latest is None:
            status = "lookup-failed"
        else:
            latest_key = _semver_key(authoritative_latest)
            pinned_key = _semver_key(norm_pinned)
            if latest_key > pinned_key:
                status = "drift-available"
            elif pinned_key > latest_key:
                status = "ahead"
            else:
                status = "current"

        release_age_days, cooldown_cleared, cooldown_clears_at = _evaluate_cooldown(
            published_at, cooldown_days=cooldown_days, now=check_now
        )

        items.append(
            {
                "name": key,
                "layer": str(entry.get("layer", "")),
                "repo": repo,
                "pypi_package": pypi_pkg or None,
                "npm_package": npm_pkg or None,
                "pinned": pinned,
                "latest_github": latest_github,
                "latest_pypi": latest_pypi or None,
                "latest_npm": latest_npm or None,
                "published_at": published_at or None,
                "release_age_days": release_age_days,
                "cooldown_cleared": cooldown_cleared,
                "cooldown_clears_at": cooldown_clears_at or None,
                "status": status,
            }
        )

    return {
        "schema": "mac.upstream-drift.v2",
        "cooldown_days": cooldown_days,
        "checked_count": len(items),
        "current_count": sum(1 for r in items if r["status"] == "current"),
        "ahead_count": sum(1 for r in items if r["status"] == "ahead"),
        "drift_count": sum(1 for r in items if r["status"] == "drift-available"),
        "drift_ready_count": sum(
            1 for r in items if r["status"] == "drift-available" and r["cooldown_cleared"] is True
        ),
        "drift_cooldown_count": sum(
            1 for r in items if r["status"] == "drift-available" and r["cooldown_cleared"] is False
        ),
        "drift_unknown_count": sum(
            1 for r in items if r["status"] == "drift-available" and r["cooldown_cleared"] is None
        ),
        "lookup_failed_count": sum(1 for r in items if r["status"] == "lookup-failed"),
        "items": items,
    }


LIFECYCLE_NEGATIVE = (
    "archived",
    "disabled",
    "missing",
    "withdrawn",
    "unpinned",
    "identity-mismatch",
    "tag-moved",
)
# GitHub workflow-command annotation, rendered visibly on the run and as plain stderr locally.
GITHUB_ANNOTATION = "::{level} title=Upstream lifecycle {verdict}::{subject}"
# Evidence that exists but cannot settle the question. It keeps the verdict inconclusive.
LIFECYCLE_INCONCLUSIVE = ("unknown", "restricted", "identity-ambiguous")
# Registry fields that name the source repository. Homepage, documentation and tracker links
# only support identity when no source field exists.
_AUTHORITATIVE_URL_KEYS = {
    "source",
    "sources",
    "sourcecode",
    "repository",
    "repo",
    "code",
    "github",
}
GITHUB_REPO_URL_RE = re.compile(
    r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/#?]|$)", re.IGNORECASE
)
_GITHUB_NON_REPO_OWNERS = {"sponsors", "orgs", "apps", "marketplace", "settings", "features"}


def _lookup_json(url: str, headers: dict[str, str] | None = None) -> tuple[str, Any]:
    """Return ``("ok", data)``, ``("not-found", None)`` or ``("unavailable", None)``.

    Only an explicit 404/410 from the authority counts as conclusive absence. Every other
    failure leaves the answer unknown rather than healthy or drifted.
    """
    try:
        return "ok", _https_get_json(url, headers=headers)
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return "not-found", None
        return ("forbidden" if exc.code in (401, 403) else "unavailable"), None
    except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, ValueError):
        return "unavailable", None


def _github_lookup(path: str, gh_bin: str | None) -> tuple[str, Any]:
    if gh_bin:
        try:
            proc = subprocess.run(
                [gh_bin, "api", path],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return "unavailable", None
        if proc.returncode == 0:
            try:
                return "ok", json.loads(proc.stdout)
            except ValueError:
                return "unavailable", None
        if "(HTTP 404)" in proc.stderr or "(HTTP 410)" in proc.stderr:
            return "not-found", None
        if "(HTTP 403)" in proc.stderr or "(HTTP 401)" in proc.stderr:
            return "forbidden", None
        return "unavailable", None
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return _lookup_json(f"https://api.github.com/{path}", headers=headers)


def _registry_repos(urls: list[Any]) -> list[str]:
    found: list[str] = []
    for raw in urls:
        if not isinstance(raw, str):
            continue
        m = GITHUB_REPO_URL_RE.search(raw)
        if m and m.group(1).lower() not in _GITHUB_NON_REPO_OWNERS:
            slug = f"{m.group(1)}/{m.group(2)}"
            if slug.lower() not in {f.lower() for f in found}:
                found.append(slug)
    return found


RegistryEvidence = tuple[list[str], list[str]]


def _pypi_artifact(pkg: str, version: str) -> tuple[str, RegistryEvidence]:
    state, data = _lookup_json(f"https://pypi.org/pypi/{pkg}/{version}/json")
    if state == "not-found":
        return "missing", ([], [])
    if state != "ok" or not isinstance(data, dict) or not isinstance(data.get("info"), dict):
        return "unknown", ([], [])
    info = data["info"]
    project_urls = info.get("project_urls")
    source_urls: list[Any] = []
    support_urls: list[Any] = [info.get("home_page"), info.get("download_url")]
    for label, url in project_urls.items() if isinstance(project_urls, dict) else []:
        key = re.sub(r"[^a-z]", "", str(label).lower())
        (source_urls if key in _AUTHORITATIVE_URL_KEYS else support_urls).append(url)
    evidence = (_registry_repos(source_urls), _registry_repos(support_urls))
    files = data.get("urls")
    if not isinstance(files, list) or not files:
        return "missing", evidence
    if info.get("yanked") is True or all(
        isinstance(f, dict) and f.get("yanked") is True for f in files
    ):
        return "withdrawn", evidence
    return "present", evidence


def _npm_artifact(pkg: str, version: str) -> tuple[str, RegistryEvidence]:
    state, data = _lookup_json(f"https://registry.npmjs.org/{pkg.replace('/', '%2F')}/{version}")
    if state == "not-found":
        return "missing", ([], [])
    if state != "ok" or not isinstance(data, dict):
        return "unknown", ([], [])

    def url_of(value: Any) -> Any:
        return value.get("url") if isinstance(value, dict) else value

    evidence = (
        _registry_repos([url_of(data.get("repository"))]),
        _registry_repos([data.get("homepage"), url_of(data.get("bugs"))]),
    )
    if data.get("deprecated"):
        return "withdrawn", evidence
    return "present", evidence


def _github_tag_artifact(
    repo: str, pinned: str, tag_prefix: str, gh_bin: str | None
) -> tuple[str, dict[str, str] | None]:
    """Find the immutable upstream tag for a GitHub-only pin.

    Tries the pin as written, then the tag schemes the release check already normalizes,
    then schemes seen on recent releases (for example ``@scope/pkg@`` or ``mcpb-v``).
    Returns the tag name and the Git object it points to, so a moved tag can be detected.
    """
    norm = _normalize_gh_tag(pinned, tag_prefix=tag_prefix)
    schemes = [tag_prefix] if tag_prefix else ["v", "", "rust-v", "py-v", "py-"]
    tried: set[str] = set()
    found: dict[str, Any] = {}

    def probe(tags: list[str]) -> str | None:
        for tag in tags:
            if tag in tried:
                continue
            tried.add(tag)
            state, data = _github_lookup(f"repos/{repo}/git/ref/tags/{tag}", gh_bin)
            if state == "ok" and isinstance(data, dict):
                obj = data.get("object") if isinstance(data.get("object"), dict) else {}
                found["identity"] = {
                    "tag": tag,
                    "sha": str(obj.get("sha") or ""),
                    "type": str(obj.get("type") or ""),
                }
                return "present"
            if state != "not-found":
                return "unknown"
        return None

    result = probe([pinned] + [f"{scheme}{norm}" for scheme in schemes])
    if result:
        return result, found.get("identity")
    state, releases = _github_lookup(f"repos/{repo}/releases?per_page=30", gh_bin)
    if state != "ok" or not isinstance(releases, list):
        return ("unknown" if state != "not-found" else "unpinned"), None
    derived = []
    for item in releases:
        tag = str(item.get("tag_name") or "") if isinstance(item, dict) else ""
        tail = _normalize_gh_tag(tag, tag_prefix=tag_prefix)
        if tag and tail and tag.endswith(tail):
            derived.append(f"{tag[: len(tag) - len(tail)]}{norm}")
    return (probe(derived) or "unpinned"), found.get("identity")


def _registry_identity(
    repo: str, canonical: str, evidence: RegistryEvidence, gh_bin: str | None
) -> tuple[str, str | None, list[str]]:
    """Compare registry source evidence with the pinned repository.

    Source fields decide when present; supporting links count only without them. All
    candidates must resolve (after GitHub redirects) to the pinned repository for a match.
    Mixed or unresolvable evidence stays reviewable instead of becoming a match.
    """
    authoritative, supporting = evidence
    basis = "source" if authoritative else ("supporting" if supporting else None)
    candidates = authoritative or supporting
    if not candidates:
        return "unknown", None, []
    wanted = {repo.lower(), canonical.lower()}
    outcomes = []
    for candidate in candidates:
        if candidate.lower() in wanted:
            outcomes.append("match")
            continue
        state, meta = _github_lookup(f"repos/{candidate}", gh_bin)
        if state == "ok" and isinstance(meta, dict):
            outcomes.append(
                "match" if str(meta.get("full_name", "")).lower() in wanted else "other"
            )
        elif state == "not-found":
            outcomes.append("other")
        else:
            outcomes.append("unavailable")
    if all(o == "match" for o in outcomes):
        return "match", basis, candidates
    if "match" in outcomes and "other" in outcomes:
        return "identity-ambiguous", basis, candidates
    if "unavailable" in outcomes:
        return "unknown", basis, candidates
    return "identity-mismatch", basis, candidates


def run_lifecycle_checks(
    pins: dict[str, dict[str, Any]],
    previous: dict[str, dict[str, str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Check maintenance, the pinned artifact and official identity for every pin.

    ``previous`` maps pin names to an earlier report's pinned tag object, so a tag that now
    points elsewhere for the same pin is reported as ``tag-moved``.
    """
    gh_bin = shutil.which("gh")
    rows: dict[str, dict[str, Any]] = {}
    for key in sorted(pins):
        entry = pins[key]
        repo = str(entry.get("repo", "")).strip()
        pinned = str(entry.get("version", "")).strip()
        tag_prefix = str(entry.get("github_tag_prefix", "")).strip()
        pypi_pkg = str(entry.get("pypi_package", "")).strip()
        npm_pkg = str(entry.get("npm_package", "")).strip()

        state, meta = _github_lookup(f"repos/{repo}", gh_bin) if repo else ("unavailable", None)
        canonical = repo
        pushed_at = None
        if state == "not-found":
            repo_state = "missing"
        elif state == "forbidden":
            repo_state = "restricted"
        elif state != "ok" or not isinstance(meta, dict) or not meta.get("full_name"):
            repo_state = "unknown"
        else:
            canonical = str(meta["full_name"])
            pushed_at = meta.get("pushed_at")
            if meta.get("archived") is True:
                repo_state = "archived"
            elif meta.get("disabled") is True:
                repo_state = "disabled"
            elif meta.get("private") is True or meta.get("visibility") not in (None, "public"):
                # Readable but not public: availability, not permitted deployment scope.
                repo_state = "restricted"
            else:
                # Public, unarchived and enabled. Recency is evidence, not a verdict.
                repo_state = "maintained"

        evidence: RegistryEvidence = ([], [])
        identity = basis = None
        registry_repos: list[str] = []
        pinned_object = None
        if pypi_pkg:
            artifact, evidence = _pypi_artifact(pypi_pkg, pinned)
        elif npm_pkg:
            artifact, evidence = _npm_artifact(npm_pkg, pinned)
        elif repo:
            artifact, pinned_object = _github_tag_artifact(repo, pinned, tag_prefix, gh_bin)
            expected = (previous or {}).get(key)
            if (
                artifact == "present"
                and pinned_object
                and expected
                and expected.get("pinned") == pinned
                and expected.get("tag") == pinned_object["tag"]
                and expected.get("sha")
                and expected["sha"] != pinned_object["sha"]
            ):
                artifact = "tag-moved"
        else:
            artifact = "unknown"
        if pypi_pkg or npm_pkg:
            identity, basis, registry_repos = _registry_identity(repo, canonical, evidence, gh_bin)

        facets = [repo_state, artifact] + ([identity] if identity else [])
        negatives = [f for f in facets if f in LIFECYCLE_NEGATIVE]
        inconclusive = [f for f in facets if f in LIFECYCLE_INCONCLUSIVE]
        if negatives:
            lifecycle = negatives[0]
        elif inconclusive:
            lifecycle = inconclusive[0]
        else:
            lifecycle = "maintained"
        rows[key] = {
            "lifecycle": lifecycle,
            "repo_state": repo_state,
            "repo_canonical": canonical if repo_state not in ("unknown", "restricted") else None,
            "repo_pushed_at": pushed_at,
            "pinned_artifact": artifact,
            "pinned_object": pinned_object,
            "registry_identity": identity,
            "registry_identity_basis": basis,
            "registry_repos": registry_repos,
        }
    return rows


def attach_lifecycle(
    report: dict[str, Any], lifecycle: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Merge lifecycle evidence and a verdict that is ``clear`` only on complete evidence."""
    for item in report["items"]:
        item.update(
            lifecycle.get(item["name"])
            or {"lifecycle": "unknown", "pinned_artifact": "unknown", "repo_state": "unknown"}
        )
    negative = sum(1 for i in report["items"] if i["lifecycle"] in LIFECYCLE_NEGATIVE)
    unknown = sum(1 for i in report["items"] if i["lifecycle"] in LIFECYCLE_INCONCLUSIVE)
    report["schema"] = "mac.upstream-drift.v3"
    report["lifecycle_negative_count"] = negative
    report["lifecycle_unknown_count"] = unknown
    if negative:
        report["verdict"] = "attention"
    elif unknown or report.get("lookup_failed_count", 0) or not report["items"]:
        report["verdict"] = "inconclusive"
    else:
        report["verdict"] = "clear"
    return report


def render_markdown(report: dict[str, Any]) -> str:
    cooldown_days = report.get("cooldown_days", 7)
    drift_ready = report.get("drift_ready_count", 0)
    drift_cooldown = report.get("drift_cooldown_count", 0)
    drift_unknown = report.get("drift_unknown_count", 0)
    lines = [
        "### Weekly Upstream Release Drift Report",
        "",
        f"- Checked: `{report['checked_count']}` | Current: `{report['current_count']}` | "
        f"Drift Available: `{report['drift_count']}` "
        f"(Ready >=`{cooldown_days}d`: `{drift_ready}`, "
        f"In Cooldown: `{drift_cooldown}`, Unknown: `{drift_unknown}`) | "
        f"Lookup Failed: `{report['lookup_failed_count']}`",
        "",
        "| Package | Layer | Pinned | GitHub Latest | PyPI Latest | npm Latest "
        "| Published | Cooldown | Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    has_lifecycle = "verdict" in report
    if has_lifecycle:
        banner = {
            "attention": "**ATTENTION:** a lifecycle negative needs its pin owner's decision.",
            "inconclusive": "**INCONCLUSIVE:** evidence is incomplete; this is not a clear result.",
            "clear": "Clear: every lookup succeeded and no pin is negative.",
        }.get(report["verdict"], "")
        lines[2:2] = [
            f"- {banner}",
            f"- Verdict: `{report['verdict']}` | Lifecycle negatives: "
            f"`{report['lifecycle_negative_count']}` | Lifecycle unknown: "
            f"`{report['lifecycle_unknown_count']}` (`clear` requires complete evidence)",
        ]
        lines[-2] = lines[-2] + " Lifecycle |"
        lines[-1] = lines[-1] + "---|"
    for item in report["items"]:
        pub_short = str(item.get("published_at") or "")[:10] or "-"
        cleared = item.get("cooldown_cleared")
        if item["status"] != "drift-available":
            cd_cell = "-"
        elif cleared is True:
            cd_cell = "ready"
        elif cleared is False:
            clears_short = str(item.get("cooldown_clears_at") or "")[:10]
            cd_cell = f"wait ({clears_short})" if clears_short else "wait"
        else:
            cd_cell = "unknown"
        lines.append(
            f"| `{item['name']}` | `{item['layer']}` | `{item['pinned']}` | "
            f"`{item['latest_github']}` | `{item['latest_pypi'] or '-'}` | "
            f"`{item['latest_npm'] or '-'}` | `{pub_short}` | `{cd_cell}` | `{item['status']}` |"
            + (f" `{item.get('lifecycle', 'unknown')}` |" if has_lifecycle else "")
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify offline upstream parity and online drift.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument(
        "--check-parity", action="store_true", help="Run fail-closed offline parity checks"
    )
    parser.add_argument(
        "--online", action="store_true", help="Query live GitHub, PyPI, and npm endpoints"
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=7,
        help="Minimum release age in days to classify drift-available pins as ready (default: 7)",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--markdown-out", type=Path, default=None)
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="Exit 2 if any pin reports drift-available (regardless of cooldown status)",
    )
    parser.add_argument(
        "--lifecycle-gate",
        choices=("report", "negative", "strict"),
        default="report",
        help=(
            "After writing reports: 'negative' exits 3 on any lifecycle negative and flags an "
            "inconclusive verdict as a warning; 'strict' also exits 4 when inconclusive"
        ),
    )
    parser.add_argument(
        "--previous-report",
        type=Path,
        default=None,
        help="Earlier --json-out report; a pinned tag now at another object is tag-moved",
    )
    args = parser.parse_args(argv)

    if args.cooldown_days < 0:
        print("[FAIL] --cooldown-days must be >= 0", file=sys.stderr)
        return 2

    if not args.check_parity and not args.online:
        args.check_parity = True

    repo_root = args.repo_root.resolve()
    errors, pins = check_parity(repo_root)
    if args.check_parity:
        if errors:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            return 1
        print(f"CHECK_UPSTREAM_PARITY_OK=1 pins={len(pins)}")

    if args.online:
        if errors and not pins:
            for err in errors:
                print(f"[FAIL] {err}", file=sys.stderr)
            return 1
        previous: dict[str, dict[str, str]] = {}
        if args.previous_report is not None:
            try:
                prior = json.loads(args.previous_report.read_text(encoding="utf-8"))
                for item in prior.get("items", []):
                    obj = item.get("pinned_object") or {}
                    if obj.get("sha"):
                        previous[item["name"]] = {"pinned": item.get("pinned"), **obj}
            except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
                print(f"[FAIL] unreadable --previous-report: {exc}", file=sys.stderr)
                return 1
        report = attach_lifecycle(
            run_online_checks(pins, cooldown_days=args.cooldown_days),
            run_lifecycle_checks(pins, previous),
        )
        report["lifecycle_gate"] = args.lifecycle_gate
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        md = render_markdown(report)
        if args.markdown_out is not None:
            args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
            args.markdown_out.write_text(md, encoding="utf-8")
        print(md)
        verdict = report["verdict"]
        if args.lifecycle_gate != "report" and verdict != "clear":
            # GitHub renders this as a visible annotation; locally it is a plain stderr line.
            names = [i["name"] for i in report["items"] if i["lifecycle"] != "maintained"]
            level = "error" if verdict == "attention" else "warning"
            subject = ", ".join(names) or "release lookups"
            print(
                GITHUB_ANNOTATION.format(level=level, verdict=verdict, subject=subject),
                file=sys.stderr,
            )
        if args.lifecycle_gate != "report" and verdict == "attention":
            return 3
        if args.lifecycle_gate == "strict" and verdict == "inconclusive":
            return 4
        if args.fail_on_drift and report["drift_count"] > 0:
            return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
