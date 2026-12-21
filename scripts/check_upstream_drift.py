#!/usr/bin/env python3
"""Offline parity & online upstream drift auditor for mac-sota-ecosystem.

Uses locked upstream `packaging` (PEP 440/508/markers) and `pyyaml` (GitHub Actions YAML)
from `uv.lock`; zero shell=True, zero trading/broker symbols.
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
from typing import Any

import yaml
from packaging.markers import UndefinedComparison, UndefinedEnvironmentName
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

UPSTREAM_ROW_RE = re.compile(
    r"^\|\s*\*\*(M[0-7])\*\*\s*\|\s*`([^`]+)`\s*\|\s*\[[^\]]+\]\((https://github\.com/([^)]+))\)\s*\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|$"
)
PINNED_ACTION_ROW_RE = re.compile(
    r"^\|\s*`([^`]+)`\s*\|\s*`(v[0-9]+(?:\.[0-9]+)*)`\s*\|\s*`([0-9a-f]{40})`\s*\|\s*(.+?)\s*\|$"
)
SHA40_LOWER_RE = re.compile(r"^[0-9a-f]{40}$")
PRERELEASE_RE = re.compile(r"(?:-rc|-alpha|-beta|\d+(?:a|b)\d+)", re.IGNORECASE)
_YAML_ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "tag:yaml.org,2002:map",
        "tag:yaml.org,2002:seq",
        "tag:yaml.org,2002:str",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:float",
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:null",
    }
)
_STRICT_CI_ROOT_KEYS: frozenset[str] = frozenset(
    {"name", "on", "concurrency", "permissions", "env", "jobs"}
)
_STRICT_CI_JOB_KEYS: frozenset[str] = frozenset(
    {"name", "runs-on", "timeout-minutes", "permissions", "steps"}
)
_STRICT_CI_STEP_KEYS: frozenset[str] = frozenset({"name", "uses", "with", "env", "shell", "run"})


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
    return canonicalize_name(name.strip())


def _fallback_version_key(ver: str) -> tuple[tuple[int, ...], tuple[int, int]]:
    stripped = ver.strip().lstrip("v")
    pre_match = PRERELEASE_RE.search(stripped)
    if pre_match:
        base_str = stripped[: pre_match.start()]
        pre_nums = [int(n) for n in re.findall(r"[0-9]+", stripped[pre_match.start() :])[:4]]
        pre_key = (0, pre_nums[0] if pre_nums else 0)
    else:
        base_str = stripped
        pre_key = (1, 0)
    rel = [int(n) for n in re.findall(r"[0-9]+", base_str)[:4]]
    while rel and rel[-1] == 0:
        rel.pop()
    return tuple(rel), pre_key


def _compare_versions(latest: str, pinned: str) -> str:
    try:
        latest_v, pinned_v = Version(latest.strip()), Version(pinned.strip())
    except InvalidVersion:
        latest_k, pinned_k = _fallback_version_key(latest), _fallback_version_key(pinned)
        if latest_k > pinned_k:
            return "drift-available"
        if pinned_k > latest_k:
            return "ahead"
        return "current"
    if latest_v > pinned_v:
        return "drift-available"
    if pinned_v > latest_v:
        return "ahead"
    return "current"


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


class _WorkflowSafeLoader(yaml.SafeLoader):
    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.saw_anchor = False

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            self.saw_anchor = True
        else:
            ev = self.peek_event()
            if getattr(ev, "anchor", None) is not None:
                self.saw_anchor = True
        return super().compose_node(parent, index)


def _node_line(node: yaml.Node) -> int:
    return node.start_mark.line + 1 if node.start_mark is not None else 0


def _node_map(node: yaml.MappingNode) -> dict[str, yaml.Node]:
    return {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}


def _validate_yaml_node(node: yaml.Node, *, strict_ci: bool) -> None:
    if node.tag not in _YAML_ALLOWED_TAGS:
        raise ValueError(f"unsupported YAML tag {node.tag!r} at line {_node_line(node)}")
    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for k_node, v_node in node.value:
            if not isinstance(k_node, yaml.ScalarNode):
                raise ValueError(f"non-scalar YAML key at line {_node_line(k_node)}")
            if k_node.value == "<<" or k_node.tag == "tag:yaml.org,2002:merge":
                raise ValueError(f"unsupported YAML merge key at line {_node_line(k_node)}")
            if strict_ci and k_node.style is not None:
                raise ValueError(f"quoted CI mapping key at line {_node_line(k_node)}")
            folded = k_node.value.casefold()
            if folded in seen:
                raise ValueError(f"duplicate YAML field at line {_node_line(k_node)}")
            seen.add(folded)
            _validate_yaml_node(v_node, strict_ci=strict_ci)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _validate_yaml_node(item, strict_ci=strict_ci)


def _inline_comment(lines: list[str], scalar: yaml.ScalarNode) -> str:
    sm, em = scalar.start_mark, scalar.end_mark
    if sm is None or em is None or sm.line != em.line or em.line >= len(lines):
        return ""
    tail = lines[em.line][em.column :].strip()
    return tail[1:].strip() if tail.startswith("#") else ""


def _scalar_mapping(node: yaml.Node, *, strict_ci: bool, label: str) -> dict[str, str]:
    if isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:null":
        if strict_ci:
            raise ValueError(f"empty CI {label} block at line {_node_line(node)}")
        return {}
    if not isinstance(node, yaml.MappingNode):
        raise ValueError(f"expected mapping for {label} at line {_node_line(node)}")
    out: dict[str, str] = {}
    for k_node, v_node in node.value:
        if not isinstance(k_node, yaml.ScalarNode) or not isinstance(v_node, yaml.ScalarNode):
            raise ValueError(f"expected scalar entry in {label} at line {_node_line(k_node)}")
        out[k_node.value] = v_node.value
    return out


def parse_workflow_steps(
    wf_text: str,
    *,
    strict_ci: bool = False,
) -> tuple[list[dict[str, Any]], list[tuple[int, str, str, str]]]:
    """PyYAML-backed GitHub Actions job/step parser for Action inputs and literal run blocks."""
    steps: list[dict[str, Any]] = []
    uses_entries: list[tuple[int, str, str, str]] = []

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

    loader = _WorkflowSafeLoader(wf_text)
    try:
        root = loader.get_single_node()
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid workflow YAML: {exc}") from exc
    finally:
        loader.dispose()

    if not isinstance(root, yaml.MappingNode):
        raise ValueError("expected YAML mapping at workflow root")
    if loader.saw_anchor:
        raise ValueError("unsupported YAML anchor or alias in workflow")
    _validate_yaml_node(root, strict_ci=strict_ci)

    raw_lines = wf_text.splitlines()
    root_map = _node_map(root)
    if strict_ci:
        extra_root = set(root_map) - _STRICT_CI_ROOT_KEYS
        if extra_root:
            raise ValueError(f"unsupported CI root field(s): {sorted(extra_root)}")
        env_node = root_map.get("env")
        root_env = (
            _scalar_mapping(env_node, strict_ci=True, label="env") if env_node is not None else {}
        )
        if root_env != {"PYTHONDONTWRITEBYTECODE": "1"}:
            raise ValueError("unexpected workflow-level CI environment")

    jobs_node = root_map.get("jobs")
    if not isinstance(jobs_node, yaml.MappingNode):
        if strict_ci:
            raise ValueError("missing CI jobs mapping")
        return steps, uses_entries

    for job_k, job_v in jobs_node.value:
        if not isinstance(job_k, yaml.ScalarNode) or not isinstance(job_v, yaml.MappingNode):
            if strict_ci:
                raise ValueError(f"unsupported CI job at line {_node_line(job_k)}")
            continue
        job_name = job_k.value
        job_map = _node_map(job_v)
        if strict_ci:
            extra_job = set(job_map) - _STRICT_CI_JOB_KEYS
            if extra_job:
                raise ValueError(f"unsupported CI job field(s) in {job_name}: {sorted(extra_job)}")
            perm_node = job_map.get("permissions")
            if isinstance(perm_node, yaml.MappingNode):
                perm_keys = {k.value for k, _ in perm_node.value if isinstance(k, yaml.ScalarNode)}
                if perm_keys - {"contents"}:
                    raise ValueError(
                        f"unsupported CI permissions in {job_name}: {sorted(perm_keys)}"
                    )
            elif perm_node is not None:
                raise ValueError(f"unsupported CI permissions in {job_name}")

        job_uses = job_map.get("uses")
        if isinstance(job_uses, yaml.ScalarNode) and job_uses.value.strip():
            uses_entries.append(
                (
                    _node_line(job_uses),
                    job_name,
                    job_uses.value.strip(),
                    _inline_comment(raw_lines, job_uses),
                )
            )

        steps_node = job_map.get("steps")
        if not isinstance(steps_node, yaml.SequenceNode):
            if strict_ci:
                raise ValueError(f"missing CI steps sequence in {job_name}")
            continue

        for step_node in steps_node.value:
            if not isinstance(step_node, yaml.MappingNode):
                if strict_ci:
                    raise ValueError(f"unsupported CI step at line {_node_line(step_node)}")
                continue
            step_map = _node_map(step_node)
            if strict_ci:
                extra_step = set(step_map) - _STRICT_CI_STEP_KEYS
                if extra_step:
                    raise ValueError(
                        f"unsupported CI step field(s) at line {_node_line(step_node)}: "
                        f"{sorted(extra_step)}"
                    )
            step: dict[str, Any] = {
                "job": job_name,
                "lineno": _node_line(step_node),
                "uses_lineno": None,
                "uses_target": None,
                "uses_comment": "",
                "with": {},
                "env": {},
            }
            for field in ("name", "shell", "if", "continue-on-error"):
                val_node = step_map.get(field)
                if isinstance(val_node, yaml.ScalarNode):
                    step[field] = val_node.value
            if "with" in step_map:
                step["with"] = _scalar_mapping(step_map["with"], strict_ci=strict_ci, label="with")
            if "env" in step_map:
                step["env"] = _scalar_mapping(step_map["env"], strict_ci=strict_ci, label="env")
            uses_node = step_map.get("uses")
            if uses_node is not None:
                if not isinstance(uses_node, yaml.ScalarNode):
                    raise ValueError(f"unsupported uses field at line {_node_line(uses_node)}")
                if uses_node.value.strip():
                    uses_lineno = _node_line(uses_node)
                    target = uses_node.value.strip()
                    comment = _inline_comment(raw_lines, uses_node)
                    uses_entries.append((uses_lineno, job_name, target, comment))
                    step["uses_lineno"] = uses_lineno
                    step["uses_target"] = target
                    step["uses_comment"] = comment
            run_node = step_map.get("run")
            if run_node is not None:
                if not isinstance(run_node, yaml.ScalarNode):
                    raise ValueError(f"unsupported run field at line {_node_line(run_node)}")
                if strict_ci and run_node.style not in (None, "|"):
                    raise ValueError(f"unsupported CI run style at line {_node_line(run_node)}")
                if run_node.style == "|":
                    step["run"] = [ln.strip() for ln in run_node.value.splitlines() if ln.strip()]
            steps.append(step)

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

    active_pkg_specs: dict[str, list[Any]] = {}
    for spec, extra_name in dep_entries:
        if not isinstance(spec, str):
            continue
        try:
            req = Requirement(spec)
        except InvalidRequirement as exc:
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
                marker_env = {"extra": extra_name, "platform_release": platform.release()}
                marker_active = req.marker.evaluate(marker_env)
            except (UndefinedComparison, UndefinedEnvironmentName) as exc:
                errors.append(f"pyproject.toml invalid marker in {spec!r}: {exc}")
                continue
            if not marker_active:
                continue
        active_pkg_specs.setdefault(pkg_norm, []).extend(req.specifier)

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
            for sp in active_pkg_specs.get(norm_name, []):
                try:
                    matched = sp.contains(lock_ver, prereleases=True)
                except InvalidVersion:
                    matched = False
                if not matched:
                    errors.append(
                        _format_clause_error(norm_name, lock_ver, sp.operator, sp.version)
                    )
        elif norm_name in active_pkg_specs:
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
    weekly_steps: list[dict[str, Any]] | None = None

    for wf in workflow_files:
        try:
            wf_steps, uses_entries = parse_workflow_steps(
                wf.read_text(encoding="utf-8"), strict_ci=wf.name == "ci.yml"
            )
        except ValueError as exc:
            prefix = "ci.yml linux-gates gitleaks" if wf.name == "ci.yml" else wf.name
            return [f"{prefix}: {exc}"], pins
        if wf.name == "ci.yml":
            ci_steps = wf_steps
        elif wf.name == "weekly-upstream-drift.yml":
            weekly_steps = wf_steps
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

    if weekly_steps is not None:
        weekly_uv = [
            s
            for s in weekly_steps
            if isinstance(s.get("uses_target"), str)
            and s["uses_target"].split("@", 1)[0] == "astral-sh/setup-uv"
        ]
        if not weekly_uv:
            errors.append(
                ".github/workflows/weekly-upstream-drift.yml: missing required "
                "astral-sh/setup-uv step with Linux with.checksum"
            )
        for step in weekly_uv:
            actual_ver = step.get("with", {}).get("version")
            if actual_ver != str(pins["uv"]["version"]):
                errors.append(
                    f"weekly-upstream-drift.yml:{step['uses_lineno']} (job {step['job']}): "
                    f"astral-sh/setup-uv with.version={actual_ver!r} != UPSTREAM_MAP [pins.uv] "
                    f"expected {str(pins['uv']['version'])!r}"
                )
            actual_sha = step.get("with", {}).get("checksum")
            if actual_sha != expected_uv_checksums["linux-gates"]:
                errors.append(
                    f"weekly-upstream-drift.yml:{step['uses_lineno']} (job {step['job']}): "
                    f"astral-sh/setup-uv with.checksum={actual_sha!r} != expected "
                    f"{expected_uv_checksums['linux-gates']!r}"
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
            status = _compare_versions(authoritative_latest, norm_pinned)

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
