#!/usr/bin/env bash
# Mechanical M0-M7 clean-install layer verifier for mac-sota-ecosystem.
# Bash 3.2+ compatible, zero hardcoded home paths, untrusted-mise-safe Python resolution.
# Checks UPSTREAM_MAP.toml <-> mise.toml <-> core/mise.config.toml <-> pyproject.toml <-> uv.lock
# <-> install-mac-foundation.sh <-> launchd/*.plist.template <-> plugins/* parity & cleanliness.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

resolve_python() {
  local cand
  for cand in \
    "${PYTHON_BIN:-}" \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${REPO_ROOT}/.venv/bin/python" \
    /opt/homebrew/bin/python3 \
    /usr/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import json, plistlib, tomllib' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  echo "ERROR: Python 3.11+ with stdlib tomllib/plistlib required" >&2
  exit 127
}

PYTHON_BIN="$(resolve_python)"

"${PYTHON_BIN}" - "${REPO_ROOT}" <<'PY'
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

repo_root = Path(sys.argv[1]).resolve()
errors: list[str] = []

upstream_cfg = tomllib.loads((repo_root / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
mise_root = tomllib.loads((repo_root / "mise.toml").read_text(encoding="utf-8"))
mise_core = tomllib.loads((repo_root / "core" / "mise.config.toml").read_text(encoding="utf-8"))
pyproject_cfg = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
uv_lock_cfg = tomllib.loads((repo_root / "uv.lock").read_text(encoding="utf-8"))
installer_text = (repo_root / "scripts" / "install-mac-foundation.sh").read_text(encoding="utf-8")

# 1. M0: mise.toml <-> core/mise.config.toml 1:1 parity & UPSTREAM_MAP CLI pins
if mise_root.get("tools") != mise_core.get("tools"):
    errors.append("M0: mise.toml [tools] != core/mise.config.toml [tools]")
if mise_root.get("env") != mise_core.get("env"):
    errors.append("M0: mise.toml [env] != core/mise.config.toml [env]")
if mise_root.get("env", {}).get("AGY_CLI_DISABLE_AUTO_UPDATE") != "true":
    errors.append('M0: mise.toml [env] missing AGY_CLI_DISABLE_AUTO_UPDATE = "true" (Item 110)')
if pyproject_cfg.get("tool", {}).get("uv", {}).get("exclude-newer") != "7 days":
    errors.append('M0: pyproject.toml [tool.uv] missing exclude-newer = "7 days"')

expected_mise_cli_winners = (
    "uv",
    "just",
    "fnox",
    "age",
    "prek",
    "ruff",
    "ty",
    "ast-grep",
    "gitleaks",
    "trivy",
    "zizmor",
    "osv-scanner",
    "syft",
    "shellcheck",
    "actionlint",
    "github:DeusData/codebase-memory-mcp",
)
for tool in expected_mise_cli_winners:
    if tool not in mise_root.get("tools", {}):
        errors.append(f"M0: missing CLI pin `{tool}` in mise.toml")

# 2. M0/M3: uv.lock zero banned packages (incl. bandit, trading libs & bmad-method) & research parity
def _pep503_norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _is_banned_bmad_token(raw: str) -> bool:
    s = raw.strip().lower()
    if not s:
        return False
    norm = re.sub(r"[-_.]+", "-", s)
    if (
        "@bmad/" in s
        or "bmad-method" in norm
        or "bmad-core" in norm
        or "bmad-code-org" in norm
    ):
        return True
    tail = norm.split(":")[-1].split("/")[-1].split("@")[0]
    return tail in {"bmad", "bmad-method", "bmad-core"}


def _iter_strings(obj: object):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _iter_strings(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def _strip_shell_comment(line: str) -> str:
    in_single = in_double = escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
        elif ch == "\\" and not in_single:
            escaped = True
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx]
    return line


_BMAD_EXEC_RE = re.compile(
    r"(?<![A-Za-z0-9_-])bmad[-_.]?(?:method|core)\b"
    r"|@bmad/"
    r"|bmad-code-org"
    r"|\b(?:npx|bunx|pnpx|(?:npm|pnpm|yarn|bun)\s+(?:i|install|add|dlx|exec))\b[^\n]*(?<![A-Za-z0-9._-])bmad(?![A-Za-z0-9._-])"
    r"|(?:^|[;&|]\s*)bmad(?:\s|$)",
    re.IGNORECASE,
)

locked_versions: dict[str, str] = {}
for pkg in uv_lock_cfg.get("package", []):
    name = _pep503_norm(str(pkg.get("name", "")))
    ver = str(pkg.get("version", "")).strip()
    if name:
        locked_versions[name] = ver

banned = {_pep503_norm(str(b)) for b in upstream_cfg["rules"]["banned_packages"]}
if "bmad-method" not in banned:
    errors.append("M0/M2: `bmad-method` must remain in UPSTREAM_MAP.toml [rules].banned_packages")
for cfg_label, mise_cfg in (("mise.toml", mise_root), ("core/mise.config.toml", mise_core)):
    for tool_key, tool_val in mise_cfg.get("tools", {}).items():
        if _is_banned_bmad_token(str(tool_key)) or any(
            _is_banned_bmad_token(tok) for tok in _iter_strings(tool_val)
        ):
            errors.append(f"M0/M2: banned BMAD-METHOD tool `{tool_key}` must not appear in {cfg_label}")
project_cfg = pyproject_cfg.get("project", {})
for dep_group in (
    project_cfg.get("dependencies", []),
    *project_cfg.get("optional-dependencies", {}).values(),
    *pyproject_cfg.get("dependency-groups", {}).values(),
    pyproject_cfg.get("build-system", {}).get("requires", []),
):
    for spec in dep_group:
        if not isinstance(spec, str):
            continue
        req_name = _pep503_norm(re.split(r"[<>=!~;\s\[@(]", spec.strip(), maxsplit=1)[0])
        url_tail = spec.split("@", 1)[1] if "@" in spec else ""
        if req_name in {"bmad", "bmad-method", "bmad-core"} or (
            url_tail and _is_banned_bmad_token(url_tail)
        ):
            errors.append(
                f"M0/M2: banned BMAD-METHOD dependency `{req_name or 'unnamed'}` must not appear in pyproject.toml"
            )
for entry in sorted(repo_root.iterdir(), key=lambda p: p.name):
    low = entry.name.lower()
    if low == "bmad" or low.startswith((".bmad", "_bmad", "bmad-")):
        errors.append(
            f"M0/M2: banned BMAD-METHOD npx project-install artifact `{entry.name}` present in repo root"
        )
pkg_json_path = repo_root / "package.json"
if pkg_json_path.exists() or pkg_json_path.is_symlink():
    try:
        resolved_pkg = pkg_json_path.resolve(strict=True)
        resolved_pkg.relative_to(repo_root)
    except (OSError, ValueError):
        errors.append("M0/M2: package.json symlink escapes repository root or is broken")
    else:
        if resolved_pkg.is_file():
            try:
                pkg_data = json.loads(resolved_pkg.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"M0/M2: unreadable or invalid package.json: {exc}")
            else:
                if not isinstance(pkg_data, dict):
                    errors.append("M0/M2: package.json top-level value must be a JSON object")
                else:
                    for dep_section in (
                        "dependencies",
                        "devDependencies",
                        "optionalDependencies",
                        "peerDependencies",
                    ):
                        sec = pkg_data.get(dep_section)
                        if isinstance(sec, dict):
                            for dep_name, dep_spec in sec.items():
                                if _is_banned_bmad_token(str(dep_name)) or (
                                    isinstance(dep_spec, str) and _is_banned_bmad_token(dep_spec)
                                ):
                                    errors.append(
                                        f"M0/M2: banned BMAD-METHOD npm dependency `{dep_name}` in package.json ({dep_section})"
                                    )
                    scripts_sec = pkg_data.get("scripts")
                    if isinstance(scripts_sec, dict):
                        for script_name, script_cmd in scripts_sec.items():
                            if isinstance(script_cmd, str) and _BMAD_EXEC_RE.search(script_cmd):
                                errors.append(
                                    f"M0/M2: banned BMAD-METHOD invocation in package.json script `{script_name}`"
                                )
banned_hits = sorted((banned | {"bmad", "bmad-method", "bmad-core"}) & set(locked_versions.keys()))
if banned_hits:
    errors.append(f"M0/M3: banned package(s) present in uv.lock: {banned_hits}")

research_deps_raw = pyproject_cfg.get("dependency-groups", {}).get("research", [])
research_dep_names = {
    re.split(r"[<>=!~;\s\[]", str(spec), maxsplit=1)[0].strip().lower().replace("_", "-")
    for spec in research_deps_raw
}
expected_research_pkgs = {
    "inspect-ai",
    "dspy",
    "gepa",
    "mlflow",
    "optuna",
    "optuna-dashboard",
    "marimo",
    "polars",
    "duckdb",
    "pydantic",
}
missing_research_decl = sorted(expected_research_pkgs - research_dep_names)
if missing_research_decl:
    errors.append(f"M3: missing research group declarations in pyproject.toml: {missing_research_decl}")
missing_research_lock = sorted(expected_research_pkgs - set(locked_versions.keys()))
if missing_research_lock:
    errors.append(f"M3: missing research packages in uv.lock: {missing_research_lock}")

# Verify UPSTREAM_MAP [pins.*] has synced Python pins and zero retired daemon or excluded peer harness pins
pins = upstream_cfg.get("pins", {})
for name, pin in pins.items():
    if not isinstance(pin, dict):
        continue
    identities = (
        name,
        str(pin.get("npm_package", "")),
        str(pin.get("pypi_package", "")),
        str(pin.get("repo", "")),
        str(pin.get("package", "")),
        str(pin.get("url", "")),
    )
    for identity in identities:
        norm_id = _pep503_norm(identity)
        retired_pin = norm_id.split(":")[-1].split("/")[-1]
        if retired_pin == "qmd":
            errors.append(
                f"M1/M2: retired pin `qmd` (`{name}`) must not appear in UPSTREAM_MAP.toml [pins.*]"
            )
            break
        if _is_banned_bmad_token(identity):
            errors.append(
                f"M1/M2: banned BMAD-METHOD pin `{name}` must not appear in UPSTREAM_MAP.toml [pins.*]"
            )
            break
for excluded_pin in ("oh-my-pi", "omp"):
    if excluded_pin in pins:
        errors.append(
            f"M2: excluded standalone peer harness `{excluded_pin}` (see ADR-0004) must not appear in UPSTREAM_MAP.toml [pins.*]"
        )

for py_pin in ("optuna", "optuna-dashboard", "mlflow", "dspy", "gepa", "inspect-ai", "zensical"):
    pin_ver = str(pins.get(py_pin, {}).get("version", "")).lstrip("v")
    lock_ver = locked_versions.get(py_pin, "")
    if not pin_ver:
        errors.append(f"M3/M7: missing [pins.{py_pin}] in UPSTREAM_MAP.toml")
    elif not lock_ver:
        errors.append(f"M3/M7: pinned package `{py_pin}` missing from uv.lock")
    elif tuple(int(p) for p in re.findall(r"\d+", lock_ver)[:3]) < tuple(int(p) for p in re.findall(r"\d+", pin_ver)[:3]):
        errors.append(f"M3/M7: uv.lock {py_pin}=={lock_ver} older than UPSTREAM_MAP pin {pin_ver}")

# 3. M1/M2: install-mac-foundation.sh pins match UPSTREAM_MAP.toml + zero retired global npm installs
bifrost_pin = pins.get("bifrost", {})
bifrost_transport_tag = str(bifrost_pin.get("version", "")).removeprefix("transports/")
cbm_ver = str(pins["codebase-memory-mcp"]["version"]).lstrip("v")
expected_installer_tokens = [
    f'XERJ_VERSION="{str(pins["xerj"]["version"]).lstrip("v")}"',
    f'readonly CODEBASE_MEMORY_VERSION="{cbm_ver}"',
    'readonly CODEBASE_MEMORY_VERSION_LINE="codebase-memory-mcp ${CODEBASE_MEMORY_VERSION}"',
    'readonly CODEBASE_MEMORY_MISE_SPEC="github:DeusData/codebase-memory-mcp@v${CODEBASE_MEMORY_VERSION}"',
    f'zensical=={pins["zensical"]["version"]}',
    f'skillevaluator[tier2,tier3]=={pins["skillevaluator"]["version"]}',
    f'aqua:earendil-works/pi@{pins["pi"]["version"]}',
    f'BIFROST_SHA256="{bifrost_pin.get("darwin_arm64_sha256", "")}"',
    f'BIFROST_TRANSPORT_VERSION="{bifrost_transport_tag}"',
    f'promptfoo@{pins["promptfoo"]["version"]}',
    "mise reshim",
]
for token in expected_installer_tokens:
    if token not in installer_text:
        errors.append(f"M1/M2: scripts/install-mac-foundation.sh missing expected pin/step: {token}")
exec_lines = [
    ln.strip()
    for ln in installer_text.splitlines()
    if ln.strip() and not ln.strip().startswith("#")
]
mise_use_exec_lines = [
    ln for ln in exec_lines if re.match(r"^(?:run_cmd\s+)?mise\s+use\s+-g\b", ln)
]
if 'mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"' not in mise_use_exec_lines:
    errors.append(
        'M1/M2: scripts/install-mac-foundation.sh missing executable binding: mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"'
    )
for ln in mise_use_exec_lines:
    if "codebase-memory-mcp" in ln:
        errors.append(
            "M1/M2: scripts/install-mac-foundation.sh executable `mise use -g` must bind "
            f'"${{CODEBASE_MEMORY_MISE_SPEC}}" rather than hardcoded spec: {ln}'
        )
if not any(
    ln.startswith("printf '[dry-run]") and '"${CODEBASE_MEMORY_MISE_SPEC}"' in ln
    for ln in exec_lines
):
    errors.append(
        'M1/M2: scripts/install-mac-foundation.sh dry-run output must reference "${CODEBASE_MEMORY_MISE_SPEC}"'
    )
doctor_text = (repo_root / "scripts" / "doctor-mac-foundation.sh").read_text(encoding="utf-8")
if f'readonly CODEBASE_MEMORY_VERSION="{cbm_ver}"' not in doctor_text:
    errors.append(
        f'M1/M2: scripts/doctor-mac-foundation.sh missing pin token: readonly CODEBASE_MEMORY_VERSION="{cbm_ver}"'
    )
for banned_install in ("@tobilu/qmd", "com.mac-sota."):
    if banned_install in installer_text:
        errors.append(f"M1/M2: scripts/install-mac-foundation.sh must not install retired artifact: {banned_install}")
if any(_BMAD_EXEC_RE.search(_strip_shell_comment(line)) for line in exec_lines):
    errors.append("M1/M2: scripts/install-mac-foundation.sh must not execute or install banned BMAD-METHOD / bmad-method")
if any("org.omniroute.local" in line and
       re.search(r"\b(?:install_launchagent|bootstrap|kickstart)\b", line) for line in exec_lines):
    errors.append("M2: installer may only inspect or retire the legacy LaunchAgent")

for excluded_install in ("@oh-my-pi/pi-coding-agent",):
    if excluded_install in installer_text:
        errors.append(
            f"M2: scripts/install-mac-foundation.sh must not install excluded standalone peer harness (see ADR-0004): {excluded_install}"
        )

# 4. M4/M5: All 4 off-repo AGY plugins have logos, executable launchers, and 0-finding strict agy validation
expected_plugins = (
    "creative-av-sota-mcp",
    "general-research-rag",
    "noesis-remote-bridge",
    "touchdesigner-sota-mcp",
)
agy_bin = shutil.which("agy")
agy_validated = 0
agy_prefix_warn_only = 0


def _is_agy_prefix_length_warning(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    return (
        str(item.get("severity", "")).lower() == "warning"
        and str(item.get("file", "")) == "mcp_config.json"
        and "and a tool name can have at most 64" in str(item.get("message", ""))
    )


for pname in expected_plugins:
    pdir = repo_root / "plugins" / pname
    manifest_p = pdir / "plugin.json"
    if not manifest_p.is_file():
        errors.append(f"M4/M5: missing plugin.json in {pdir}")
        continue
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    logo_rel = manifest.get("logo")
    if not logo_rel or not (pdir / logo_rel).is_file():
        errors.append(f"M4/M5: plugin `{pname}` missing logo asset ({logo_rel!r})")
    else:
        try:
            ET.fromstring((pdir / logo_rel).read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"M4/M5: plugin `{pname}` invalid SVG logo: {exc}")
    for launcher in sorted((pdir / "bin").glob("*.sh")):
        if not os.access(launcher, os.X_OK):
            errors.append(f"M4/M5: launcher not executable (+x): {launcher.relative_to(repo_root)}")
    if agy_bin:
        proc = subprocess.run(
            [agy_bin, "plugin", "validate", "--strict", "--json", str(pdir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            prefix_only = False
            try:
                res = json.loads(proc.stdout)
                findings = res.get("findings") if isinstance(res, dict) else None
                if isinstance(findings, list) and findings and all(
                    _is_agy_prefix_length_warning(item) for item in findings
                ):
                    prefix_only = True
                    agy_prefix_warn_only += 1
            except Exception:
                prefix_only = False
            if not prefix_only:
                errors.append(
                    f"M4/M5: agy plugin validate --strict failed for {pname}: {proc.stdout} {proc.stderr}"
                )
        else:
            try:
                res = json.loads(proc.stdout)
                findings = res.get("findings", [])
                if findings:
                    errors.append(f"M4/M5: agy plugin validate reported findings for {pname}: {findings}")
                else:
                    agy_validated += 1
            except Exception as exc:
                errors.append(f"M4/M5: unparseable agy validate JSON for {pname}: {exc}")

# 5. M6: 2 loopback-only native LaunchAgents (org.bifrost.local, org.xerj.local), zero custom com.mac-sota.* cron plists
if (repo_root / "core" / "org.xerj.local.plist.template").exists():
    errors.append("M6: orphan duplicate core/org.xerj.local.plist.template must not exist")

plists = sorted((repo_root / "launchd").glob("*.plist.template"))
expected_plists = ["org.bifrost.local.plist.template", "org.xerj.local.plist.template"]
if [p.name for p in plists] != expected_plists:
    errors.append(f"M6: expected strictly {expected_plists}, found {[p.name for p in plists]}")
for tpl in plists:
    rendered = (
        tpl.read_text(encoding="utf-8")
        .replace("__HOME__", "/opt/mac-sota-home")
        .replace("__REPO_DIR__", "/opt/mac-sota-repo")
    )
    doc = plistlib.loads(rendered.encode("utf-8"))
    if doc.get("KeepAlive") is True:
        ti = doc.get("ThrottleInterval")
        if not isinstance(ti, int) or ti < 10:
            errors.append(f"M6: {tpl.name} KeepAlive agent missing ThrottleInterval >= 10 (got {ti!r})")
    if ".".join(["0"] * 4) in rendered:
        errors.append(f"M6: {tpl.name} contains wildcard bind")
    if tpl.name == "org.bifrost.local.plist.template":
        if bifrost_transport_tag not in rendered:
            errors.append(f"M6: {tpl.name} missing pinned Bifrost transport version {bifrost_transport_tag}")
        if bifrost_transport_tag == "v2.7.0":
            if doc.get("Disabled") is not True or doc.get("RunAtLoad") is not False or doc.get("KeepAlive") is not False:
                errors.append(
                    f"M6: {tpl.name} must stay Disabled=true, RunAtLoad=false, KeepAlive=false for pinned v2.7.0 until upstream adds a Codex relay disablement control"
                )

# 6. M5/M7: Cross-layer forbidden broker port parity across contract, scripts & evals + 8 ADRs + M1 v1 XERJ scopes
xerj_guard_proc = subprocess.run(
    [sys.executable, str(repo_root / "scripts" / "xerj_scope_guard.py"), "--check-repo", "--repo-root", str(repo_root)],
    capture_output=True,
    text=True,
    check=False,
)
if xerj_guard_proc.returncode != 0:
    errors.append(
        f"M1: scripts/xerj_scope_guard.py --check-repo failed: "
        f"{(xerj_guard_proc.stderr or xerj_guard_proc.stdout).strip()}"
    )
contract = json.loads((repo_root / "templates" / "noesis_federation_contract.json").read_text(encoding="utf-8"))
rules_cfg = upstream_cfg.get("rules", {})
claude_tpl_path = repo_root / "core" / "runtime-configs" / "claude-settings.json"
if (repo_root / "core" / "runtime-configs").is_dir() or claude_tpl_path.exists():
    claude_tpl = json.loads(claude_tpl_path.read_text(encoding="utf-8"))
    if claude_tpl.get("model") != "claude-opus-5-5" or claude_tpl.get("model") == "claude-fable-5-2":
        errors.append(
            f"M2: core/runtime-configs/claude-settings.json default model must be 'claude-opus-5-5' (got {claude_tpl.get('model')!r})"
        )
    if claude_tpl.get("fastMode") is not False:
        errors.append("M2: core/runtime-configs/claude-settings.json fastMode must be false")
if rules_cfg.get("claude_default_model") != "claude-opus-5-5":
    errors.append("M2: UPSTREAM_MAP.toml rules.claude_default_model must be 'claude-opus-5-5'")
fable_scope = rules_cfg.get("claude_fable_weekly_cap_scope")
if fable_scope != "fable_only":
    errors.append(
        f"M2: UPSTREAM_MAP.toml rules.claude_fable_weekly_cap_scope must be 'fable_only' (got {fable_scope!r})"
    )
fable_cap = rules_cfg.get("claude_fable_weekly_cap_pct")
if not isinstance(fable_cap, int) or isinstance(fable_cap, bool) or not (0 < fable_cap <= 50):
    errors.append(f"M2: UPSTREAM_MAP.toml rules.claude_fable_weekly_cap_pct must stay <= 50 (got {fable_cap!r})")
orca_pools = rules_cfg.get("orca_managed_account_pools", {})
claude_pool_max = orca_pools.get("claude") if isinstance(orca_pools, dict) else None
if not isinstance(claude_pool_max, int) or isinstance(claude_pool_max, bool) or claude_pool_max < 1:
    errors.append(f"M2: UPSTREAM_MAP.toml rules.orca_managed_account_pools.claude invalid ({claude_pool_max!r})")
    claude_pool_max = 8
op_accts = rules_cfg.get("claude_active_accounts_operational_default")
if not isinstance(op_accts, int) or isinstance(op_accts, bool) or not (1 <= op_accts <= claude_pool_max):
    errors.append(
        f"M2: UPSTREAM_MAP.toml rules.claude_active_accounts_operational_default must stay 1..{claude_pool_max} (got {op_accts!r})"
    )
if rules_cfg.get("omniroute_loopback_url") != "http://127.0.0.1:20128" or rules_cfg.get("omniroute_emergency_fallback") is not False or rules_cfg.get("omniroute_combo_routing_permitted") is not False:
    errors.append("M2: UPSTREAM_MAP.toml omniroute loopback / emergency_fallback / combo_routing invariants violated")
contract_ports = sorted(contract["peers"]["mac"]["invariants"]["forbidden_broker_ports"])
map_ports = sorted(upstream_cfg["rules"]["forbidden_broker_ports"])
if contract_ports != map_ports:
    errors.append(
        f"M5: templates/noesis_federation_contract.json forbidden_broker_ports {contract_ports} != UPSTREAM_MAP {map_ports}"
    )
for rel_guard in (
    "scripts/research_portals.sh",
    "scripts/doctor-mac-foundation.sh",
    "scripts/noesis_dispatch.sh",
    "scripts/run_mac_convergence_loop.sh",
    "evals/mac_harness_eval.py",
):
    guard_text = (repo_root / rel_guard).read_text(encoding="utf-8")
    missing_ports = [p for p in map_ports if str(p) not in guard_text]
    if missing_ports:
        errors.append(f"M5/M6: {rel_guard} missing forbidden broker/CDP port(s): {missing_ports}")

adrs = sorted((repo_root / "docs" / "adr").glob("ADR-*.md"))
expected_adr_ids = [f"ADR-{i:04d}" for i in range(1, 9)]
if [p.stem for p in adrs] != expected_adr_ids:
    errors.append(f"M7: expected ADR IDs {expected_adr_ids}, found {[p.stem for p in adrs]}")
for adr_p in adrs:
    adr_txt = adr_p.read_text(encoding="utf-8").replace("\r\n", "\n")
    if not adr_txt.startswith("---\n") or "\n---\n" not in adr_txt[4:]:
        errors.append(f"M7: {adr_p.name} missing valid YAML frontmatter")
        continue
    fm_block = adr_txt[4 : adr_txt.index("\n---\n", 4)]
    if f"id: {adr_p.stem}" not in fm_block:
        errors.append(f"M7: {adr_p.name} frontmatter id mismatch")
    if "schema: mac.adr.v1" not in fm_block:
        errors.append(f"M7: {adr_p.name} missing schema: mac.adr.v1")
    if "status: accepted" not in fm_block:
        errors.append(f"M7: {adr_p.name} missing status: accepted")
    fc_lines = [ln for ln in fm_block.splitlines() if ln.startswith("  - ") and "owner" not in ln]
    if "fitness-checks:" not in fm_block or len(fc_lines) < 2:
        errors.append(f"M7: {adr_p.name} must declare >=2 fitness-checks")

if errors:
    for err in errors:
        print(f"[FAIL] {err}", file=sys.stderr)
    sys.exit(1)

summary = {
    "schema": "mac.clean-install-layers.v1",
    "m0_mise_tools": len(mise_root.get("tools", {})),
    "m3_locked_packages": len(locked_versions),
    "m3_banned_hits": 0,
    "m4_m5_plugins": len(expected_plugins),
    "m4_m5_agy_zero_finding_validated": agy_validated if agy_bin else None,
    "m4_m5_agy_prefix_warning_only": agy_prefix_warn_only if agy_bin else None,
    "m6_launchd_templates": len(plists),
    "m7_adrs": len(adrs),
    "verdict": "PASS",
}
print(json.dumps(summary, indent=2))
print("VERIFY_CLEAN_INSTALL_LAYERS_OK=1")
PY
