#!/usr/bin/env python3
"""Offline parity & online upstream drift auditor for mac-sota-ecosystem.

Pure Python 3.13 stdlib (zero third-party imports, zero shell=True, zero trading/broker symbols).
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
import http.client
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

UPSTREAM_ROW_RE = re.compile(
    r"^\|\s*\*\*(M[0-7])\*\*\s*\|\s*`([^`]+)`\s*\|\s*\[[^\]]+\]\((https://github\.com/([^)]+))\)\s*\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|$"
)
USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)['\"]?(?:\s*#\s*(.+?))?\s*$")
SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
PRERELEASE_RE = re.compile(r"(?:-rc|-alpha|-beta|\d+(?:a|b)\d+)", re.IGNORECASE)
PEP508_MIN_RE = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:\[[^\]]+\])?\s*(==|~=|>=)\s*([^\s,;]+)")
PEP508_HEAD_RE = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:\[[^\]]*\])?\s*(.*)$")
PEP508_CLAUSE_RE = re.compile(r"^(===|==|~=|!=|<=|>=|<|>)\s*([^\s,()]+)$")


def _parse_pep508_specifiers(spec: str) -> tuple[str, list[tuple[str, str]], list[str]] | None:
    """Parse a PEP 508 requirement into (norm_pkg, [(op, ver), ...], parse_errors)."""
    head = spec.split(";", 1)[0].strip()
    if not head:
        return None
    m = PEP508_HEAD_RE.match(head)
    if not m:
        return None
    pkg_norm = _norm_pkg(m.group(1))
    rest = m.group(2).strip()
    if not rest or rest.startswith("@"):
        return pkg_norm, [], []
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1].strip()
        if not rest:
            return pkg_norm, [], []
    clauses: list[tuple[str, str]] = []
    parse_errors: list[str] = []
    for raw_clause in rest.split(","):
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
        clauses.append((cm.group(1), cm.group(2)))
    return pkg_norm, clauses, parse_errors


def _norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _ver_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver)
    return tuple(int(n) for n in nums[:4])


def _semver_key(ver: str) -> tuple[tuple[int, ...], int, tuple[int, ...]]:
    cleaned = ver.strip().lstrip("v")
    pre_match = PRERELEASE_RE.search(cleaned)
    if pre_match:
        base_str = cleaned[: pre_match.start()]
        pre_str = cleaned[pre_match.start() :]
        is_stable = 0
        pre_nums = tuple(int(n) for n in re.findall(r"\d+", pre_str)[:4])
    else:
        base_str = cleaned
        is_stable = 1
        pre_nums = ()
    base_nums = tuple(int(n) for n in re.findall(r"\d+", base_str)[:4])
    return (base_nums, is_stable, pre_nums)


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
    for tool_name, tool_ver in sorted(mise_tools.items()):
        if tool_name in ("python", "node"):
            continue
        if tool_name not in pins:
            errors.append(f"mise.toml tool {tool_name!r} missing from UPSTREAM_MAP.toml [pins.*]")
            continue
        if str(tool_ver) != str(pins[tool_name].get("version", "")):
            expected_ver = pins[tool_name].get("version")
            errors.append(
                f"mise.toml {tool_name}={tool_ver!r} != UPSTREAM_MAP.toml {expected_ver!r}"
            )

    # 3. uv.lock <-> pyproject.toml <-> UPSTREAM_MAP.toml
    uv_lock = tomllib.loads(uv_lock_path.read_text(encoding="utf-8"))
    locked_py: dict[str, str] = {}
    for pkg in uv_lock.get("package", []):
        name = _norm_pkg(str(pkg.get("name", "")))
        ver = str(pkg.get("version", "")).strip()
        if name and ver:
            locked_py[name] = ver

    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    dep_specs: list[Any] = []
    project_tbl = pyproject.get("project", {})
    if isinstance(project_tbl, dict):
        proj_deps = project_tbl.get("dependencies", [])
        if isinstance(proj_deps, list):
            dep_specs.extend(proj_deps)
        opt_deps = project_tbl.get("optional-dependencies", {})
        if isinstance(opt_deps, dict):
            for _opt_grp, specs in sorted(opt_deps.items()):
                if isinstance(specs, list):
                    dep_specs.extend(specs)
    dep_groups = pyproject.get("dependency-groups", {})
    if isinstance(dep_groups, dict):
        for _grp, specs in sorted(dep_groups.items()):
            if isinstance(specs, list):
                dep_specs.extend(specs)

    bounds: dict[str, list[tuple[str, str]]] = {}
    for spec in dep_specs:
        if not isinstance(spec, str):
            continue
        parsed = _parse_pep508_specifiers(spec)
        if parsed is None:
            continue
        pkg_norm, clauses, parse_errors = parsed
        errors.extend(parse_errors)
        pkg_clauses = bounds.setdefault(pkg_norm, [])
        for op, req_ver in clauses:
            if op == "==" and "*" in req_ver:
                errors.append(
                    f"pyproject.toml wildcard exact pin not allowed: {pkg_norm}=={req_ver}"
                )
                continue
            pkg_clauses.append((op, req_ver))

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
            for op, req_ver in bounds.get(norm_name, []):
                if op == "==":
                    if _semver_key(lock_ver) != _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} != "
                            f"pyproject.toml exact pin =={req_ver}"
                        )
                elif op == "===":
                    if lock_ver != req_ver:
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} != "
                            f"pyproject.toml arbitrary pin ==={req_ver}"
                        )
                elif op == "~=":
                    req_t = _ver_tuple(req_ver)
                    lock_t = _ver_tuple(lock_ver)
                    prefix_len = max(1, len(req_t) - 1)
                    if (
                        _semver_key(lock_ver) < _semver_key(req_ver)
                        or lock_t[:prefix_len] != req_t[:prefix_len]
                    ):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} violates pyproject.toml ~={req_ver}"
                        )
                elif op == ">=":
                    if _semver_key(lock_ver) < _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} < "
                            f"pyproject.toml lower bound >={req_ver}"
                        )
                elif op == ">":
                    if _semver_key(lock_ver) <= _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} violates "
                            f"pyproject.toml lower bound >{req_ver}"
                        )
                elif op == "<=":
                    if _semver_key(lock_ver) > _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} violates "
                            f"pyproject.toml upper bound <={req_ver}"
                        )
                elif op == "<":
                    if _semver_key(lock_ver) >= _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} violates "
                            f"pyproject.toml upper bound <{req_ver}"
                        )
                elif op == "!=":
                    if "*" in req_ver:
                        req_t = _ver_tuple(req_ver)
                        if _ver_tuple(lock_ver)[: len(req_t)] == req_t:
                            errors.append(
                                f"uv.lock {norm_name}=={lock_ver} violates "
                                f"pyproject.toml exclusion !={req_ver}"
                            )
                    elif _semver_key(lock_ver) == _semver_key(req_ver):
                        errors.append(
                            f"uv.lock {norm_name}=={lock_ver} violates "
                            f"pyproject.toml exclusion !={req_ver}"
                        )
        elif norm_name in bounds:
            errors.append(
                f"uv.lock missing pyproject.toml-pinned pypi_package {norm_name!r} "
                f"(declared in UPSTREAM_MAP [pins.{key}])"
            )

    # 4. install-mac-foundation.sh & plugins/*/bin/*.sh pins
    installer_text = installer_path.read_text(encoding="utf-8")
    expected_installer_tokens = (
        f'MISE_VERSION_PIN="v{pins["mise"]["version"]}"',
        f'XERJ_VERSION="{str(pins["xerj"]["version"]).lstrip("v")}"',
        f"codebase-memory-mcp=={pins['codebase-memory-mcp']['version']}",
        f"zensical=={pins['zensical']['version']}",
        f"skillevaluator=={pins['skillevaluator']['version']}",
        f"aqua:earendil-works/pi@{pins['pi']['version']}",
        f"omniroute@{pins['omniroute']['version']}",
        f"promptfoo@{pins['promptfoo']['version']}",
    )
    for tok in expected_installer_tokens:
        if tok not in installer_text:
            errors.append(f"scripts/install-mac-foundation.sh missing pin token: {tok}")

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

    # 5. .github/workflows/ci.yml tool pins & 40-char SHA pinning across all workflows
    ci_text = ci_yml_path.read_text(encoding="utf-8")
    expected_ci_tokens = (
        f'version: "{pins["uv"]["version"]}"',
        f'version: "{pins["mise"]["version"]}"',
        f'GITLEAKS_VERSION: "{pins["gitleaks"]["version"]}"',
        f'version: "{pins["zizmor"]["version"]}"',
        f'version: "v{pins["trivy"]["version"]}"',
    )
    for tok in expected_ci_tokens:
        if tok not in ci_text:
            errors.append(f".github/workflows/ci.yml missing expected tool pin: {tok}")

    wf_dir = repo_root / ".github" / "workflows"
    for wf in sorted(wf_dir.glob("*.y*ml")):
        for lineno, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), start=1):
            um = USES_RE.match(line)
            if not um:
                continue
            target = um.group(1).strip()
            if target.startswith("./") or target.startswith("docker://"):
                continue
            if "@" not in target or not SHA40_RE.fullmatch(target.split("@", 1)[1]):
                errors.append(
                    f"{wf.name}:{lineno}: unpinned GitHub Action (40-char SHA required): {target!r}"
                )

    return errors, pins


def _query_github(repo: str, pinned: str, gh_bin: str | None) -> tuple[str, str]:
    is_prerelease = bool(PRERELEASE_RE.search(pinned))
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


def _normalize_gh_tag(tag: str) -> str:
    t = tag.strip()
    if "@" in t and not t.startswith("v"):
        t = t.rsplit("@", 1)[-1]
    for prefix in ("rust-v", "py-v", "py-", "v"):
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
        pypi_pkg = str(entry.get("pypi_package", "")).strip()
        npm_pkg = str(entry.get("npm_package", "")).strip()

        latest_github, github_pub = _query_github(repo, pinned, gh_bin) if repo else ("unknown", "")
        latest_pypi, pypi_pub = _query_pypi(pypi_pkg) if pypi_pkg else ("", "")
        latest_npm, npm_pub = _query_npm(npm_pkg) if npm_pkg else ("", "")

        norm_pinned = pinned.lstrip("v")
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
            authoritative_latest = _normalize_gh_tag(latest_github)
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
        report = run_online_checks(pins, cooldown_days=args.cooldown_days)
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        md = render_markdown(report)
        if args.markdown_out is not None:
            args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
            args.markdown_out.write_text(md, encoding="utf-8")
        print(md)
        if args.fail_on_drift and report["drift_count"] > 0:
            return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
