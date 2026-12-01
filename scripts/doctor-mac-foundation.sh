#!/usr/bin/env bash
# Read-only verification doctor for the macOS Apple Silicon General-Purpose AGY 2.0 Foundation.
# Zero mutations, zero raw secret reads/echoes. Supports --json output for scheduled automation.
set -euo pipefail

JSON_MODE=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON_MODE=true ;;
    -h|--help)
      printf 'Usage: doctor-mac-foundation.sh [--json]\n'
      exit 0
      ;;
    *)
      printf 'ERROR: unknown option: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0
FAILURES=()
WARNINGS=()

pass() {
  PASS_COUNT=$((PASS_COUNT + 1))
  if [[ "${JSON_MODE}" != true ]]; then
    printf '[PASS] %s\n' "$*"
  fi
}

warn() {
  WARN_COUNT=$((WARN_COUNT + 1))
  WARNINGS+=("$*")
  if [[ "${JSON_MODE}" != true ]]; then
    printf '[WARN] %s\n' "$*"
  fi
}

fail() {
  FAIL_COUNT=$((FAIL_COUNT + 1))
  FAILURES+=("$*")
  if [[ "${JSON_MODE}" != true ]]; then
    printf '[FAIL] %s\n' "$*" >&2
  fi
}

export PATH="${PATH}:${HOME}/.local/share/mise/shims:${HOME}/.local/bin:/opt/homebrew/bin:/usr/sbin:/sbin"

PYTHON_BIN=""
for _py in "$(command -v python3 2>/dev/null || true)" "/usr/bin/python3"; do
  if [[ -n "${_py}" && -x "${_py}" ]] && "${_py}" -c '' >/dev/null 2>&1; then
    PYTHON_BIN="${_py}"
    break
  fi
done
[[ -n "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

# 1. Hard invariant: MAC_BROKER_PORTS=0 & strictly loopback-only binds on local foundation ports
check_broker_ports() {
  local probe_tool=""
  local raw_listeners=""
  local probe_rc=0
  if command -v lsof >/dev/null 2>&1; then
    probe_tool="lsof"
    set +e
    raw_listeners="$(lsof -nP -iTCP -sTCP:LISTEN 2>&1)"
    probe_rc=$?
    set -e
    # lsof returns 1 with empty output when zero TCP listeners exist; rc>1 OR rc==1 with output indicates probe failure.
    if [[ "${probe_rc}" -gt 1 ]] || [[ "${probe_rc}" -eq 1 && -n "${raw_listeners}" ]]; then
      fail "Listener probe failed (lsof exit=${probe_rc}); refusing to assume MAC_BROKER_PORTS=0"
      return 0
    fi
  elif command -v ss >/dev/null 2>&1; then
    probe_tool="ss"
    set +e
    raw_listeners="$(ss -lntH 2>&1)"
    probe_rc=$?
    set -e
    if [[ "${probe_rc}" -ne 0 ]]; then
      fail "Listener probe failed (ss exit=${probe_rc}); refusing to assume MAC_BROKER_PORTS=0"
      return 0
    fi
  else
    fail "Neither lsof nor ss available; cannot verify MAC_BROKER_PORTS=0 or loopback binds"
    return 0
  fi

  local check_out
  check_out="$("${PYTHON_BIN}" - "${probe_tool}" "${raw_listeners}" <<'PY'
import json, re, sys

tool, raw = sys.argv[1], sys.argv[2]
forbidden_ports = {4001, 4002, 7496, 7497, 8796, 8798, 9223}
loopback_only_ports = {
    9200, 8181, 20128, 11434,
    8210, 5250, 8280, 7775, 2918,
    9981, 9870, 13316, 9876, 9877,
}
loopback_hosts = {"127.0.0.1", "::1", "[::1]", "localhost"}

broker_hits = []
non_loopback_hits = []

def split_host_port(addr: str):
    addr = addr.strip()
    if addr.startswith("["):
        m = re.match(r"^(\[[^\]]+\]):(\d+)$", addr)
        if m:
            return m.group(1).lower(), int(m.group(2))
        return None, None
    if ":" not in addr:
        return None, None
    host, _, port_s = addr.rpartition(":")
    if not port_s.isdigit():
        return None, None
    return host.lower(), int(port_s)

for line in raw.splitlines():
    line = line.strip()
    if not line or line.startswith("COMMAND "):
        continue
    addr = ""
    if tool == "lsof":
        m = re.search(r"TCP\s+(\S+)\s+\(LISTEN\)", line)
        if not m:
            continue
        addr = m.group(1)
    else:
        parts = line.split()
        if len(parts) < 4:
            continue
        addr = parts[3]
    host, port = split_host_port(addr)
    if port is None:
        continue
    if port in forbidden_ports:
        broker_hits.append(f"{host}:{port}")
    if port in loopback_only_ports and host not in loopback_hosts:
        non_loopback_hits.append(f"{host}:{port}")

print(json.dumps({"broker_hits": sorted(set(broker_hits)), "non_loopback_hits": sorted(set(non_loopback_hits))}))
PY
)"

  local broker_count non_loopback_count
  broker_count="$("${PYTHON_BIN}" -c 'import json,sys; print(len(json.loads(sys.argv[1])["broker_hits"]))' "${check_out}")"
  non_loopback_count="$("${PYTHON_BIN}" -c 'import json,sys; print(len(json.loads(sys.argv[1])["non_loopback_hits"]))' "${check_out}")"

  if [[ "${broker_count}" -gt 0 ]]; then
    fail "MAC_BROKER_PORTS=0 violated: forbidden port listening (${check_out})"
  else
    pass "MAC_BROKER_PORTS=0 (ports 4001/4002/7496/7497/8796/8798/9223 closed via ${probe_tool})"
  fi

  if [[ "${non_loopback_count}" -gt 0 ]]; then
    fail "Non-loopback listener detected on local foundation/research/creative port: ${check_out}"
  else
    pass "Local foundation, research, and TD ports (9200/8181/20128/11434/8210/5250/8280/7775/2918/9981) strictly loopback-only"
  fi
}

# 2. Local Mac XERJ loopback health (127.0.0.1:9200) — never echoes admin.key
check_xerj_health() {
  local admin_key="${HOME}/.local/share/xerj/data/admin.key"
  local http_code="000"
  if [[ -r "${admin_key}" ]]; then
    http_code="$("${PYTHON_BIN}" - "${admin_key}" <<'PY'
import pathlib, sys, urllib.error, urllib.request
key = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").strip()
req = urllib.request.Request("http://127.0.0.1:9200/", headers={"Authorization": f"ApiKey {key}"})
try:
    with urllib.request.urlopen(req, timeout=2) as r:
        print(r.status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("000")
PY
)"
  else
    http_code="$(curl -sS --noproxy '*' --max-time 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:9200/ 2>/dev/null || echo "000")"
  fi

  if [[ "${http_code}" == "200" ]]; then
    pass "Local Mac XERJ healthy at http://127.0.0.1:9200/ (HTTP 200)"
  elif [[ "${http_code}" == "401" ]]; then
    warn "Local Mac XERJ responding on 127.0.0.1:9200 (HTTP 401; verify ${admin_key})"
  else
    fail "Local Mac XERJ unreachable at http://127.0.0.1:9200/ (HTTP ${http_code})"
  fi
}

# 3. Domain-neutral global charter budget, symlink parity, zero trading bleed & zero Nov-30 sunset models
check_charter_and_hygiene() {
  local charter="${HOME}/.agents/CHARTER.md"
  if [[ ! -f "${charter}" ]]; then
    fail "Canonical charter missing: ${charter}"
    return 0
  fi

  local lines chars
  lines="$(wc -l < "${charter}" | tr -d ' ')"
  chars="$(wc -c < "${charter}" | tr -d ' ')"
  if [[ "${lines}" -le 30 && "${chars}" -le 1200 ]]; then
    pass "Global charter within strict budget (${lines}L / ${chars}c <= 30L / 1200c)"
  else
    fail "Global charter exceeds budget (${lines}L / ${chars}c > 30L / 1200c)"
  fi

  local target_real p
  target_real="$("${PYTHON_BIN}" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${charter}")"
  local missing_links=0
  for p in \
    "${HOME}/.gemini/GEMINI.md" \
    "${HOME}/.claude/CLAUDE.md" \
    "${HOME}/.codex/AGENTS.md" \
    "${HOME}/.config/opencode/AGENTS.md" \
    "${HOME}/.pi/agent/AGENTS.md"; do
    if [[ -e "${p}" ]]; then
      local p_real
      p_real="$("${PYTHON_BIN}" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${p}")"
      if [[ "${p_real}" != "${target_real}" ]]; then
        fail "Charter drift: ${p} does not resolve to ${charter}"
        missing_links=$((missing_links + 1))
      fi
    else
      fail "Missing runtime charter link: ${p}"
      missing_links=$((missing_links + 1))
    fi
  done
  if [[ "${missing_links}" -eq 0 ]]; then
    pass "5/5 runtime global charter symlinks match ~/.agents/CHARTER.md"
  fi

  local bleed_regex='nautilus-engine|edgartools|alpaca|ibkr|tradingview|quant-research|tier0_|sota_data_root|/mnt/z/|/home/[a-zA-Z0-9._-]+/'
  local sunset_regex='gemini[-_ ]?4[-_ ]?argon([-_ ]?(low|medium|high|xhigh))?|argon[-_ ]?(low|medium|high|xhigh)|gemini[-_ ]?3[._-]8([-_ ]?flash)?|gpt[-_ ]?oss[-_ ]?120b|(claude[-_ ]?)?(sonnet|opus)[-_ ]?4[._-]6|claude[-_ ]?4[._-]6'

  local global_mcp="${HOME}/.gemini/config/mcp_config.json"
  if [[ ! -f "${global_mcp}" ]]; then
    fail "Required Layer-A global MCP config missing: ${global_mcp}"
  else
    local mcp_check
    mcp_check="$("${PYTHON_BIN}" - "${global_mcp}" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    keys = sorted(doc.get("mcpServers", {}).keys())
    if keys in (["codebase-memory", "xerj"], ["codebase-memory-mcp", "xerj"]):
        print("OK")
    else:
        print(f"DRIFT:{keys}")
except Exception as exc:
    print(f"ERR:{exc}")
PY
)"
    if [[ "${mcp_check}" == "OK" ]]; then
      pass "Global MCP config declares strictly 2 domain-neutral servers (codebase-memory[-mcp], xerj)"
    else
      fail "Global MCP config mismatch (${global_mcp}): ${mcp_check}"
    fi
  fi

  local claude_user_cfg="${HOME}/.claude.json"
  if [[ -f "${claude_user_cfg}" ]]; then
    local claude_mcp_check
    claude_mcp_check="$("${PYTHON_BIN}" - "${claude_user_cfg}" <<'PY'
import json, re, sys
bleed_re = re.compile(r"nautilus-engine|edgartools|alpaca|ibkr|tradingview|quant-research|tier0", re.I)
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    servers = doc.get("mcpServers", {})
    if isinstance(servers, dict):
        bad = [k for k, v in servers.items() if bleed_re.search(str(k)) or bleed_re.search(json.dumps(v))]
        if bad:
            print("BLEED:" + ",".join(sorted(bad)))
            sys.exit(0)
    print("OK")
except Exception as exc:
    print(f"ERR:{exc}")
PY
)"
    if [[ "${claude_mcp_check}" == "OK" ]]; then
      pass "Claude Code user-scope MCP registry (~/.claude.json) has zero trading bleed"
    else
      fail "Claude Code user-scope MCP registry bleed (${claude_user_cfg}): ${claude_mcp_check}"
    fi
  fi

  local bleed_hits=0
  local sunset_hits=0
  local cfg
  for cfg in \
    "${HOME}/.agents/CHARTER.md" \
    "${HOME}/.gemini/config/mcp_config.json" \
    "${HOME}/.gemini/antigravity-cli/settings.json" \
    "${HOME}/.claude/settings.json" \
    "${HOME}/.codex/config.toml" \
    "${HOME}/.config/opencode/opencode.json"; do
    [[ -f "${cfg}" ]] || continue
    if grep -qiE "${bleed_regex}" "${cfg}"; then
      fail "Global domain/host bleed detected in ${cfg}"
      bleed_hits=$((bleed_hits + 1))
    fi
    if grep -qiE "${sunset_regex}" "${cfg}"; then
      fail "Retiring 2026-11-30 model slug detected in ${cfg}"
      sunset_hits=$((sunset_hits + 1))
    fi
  done
  if [[ "${bleed_hits}" -eq 0 ]]; then
    pass "Zero global trading/WSL2 bleed across Layer-A configs"
  fi
  if [[ "${sunset_hits}" -eq 0 ]]; then
    pass "Zero retiring 2026-11-30 model slugs across global runtime configs"
  fi

  local codex_cfg="${HOME}/.codex/config.toml"
  if [[ -f "${codex_cfg}" ]]; then
    local codex_hooks_check
    codex_hooks_check="$("${PYTHON_BIN}" - "${codex_cfg}" <<'PY'
import re, sys
path = sys.argv[1]
try:
    import tomllib
except ImportError:
    tomllib = None
try:
    text = open(path, encoding="utf-8").read()
    if tomllib is not None:
        doc = tomllib.loads(text)
        features = doc.get("features")
        if isinstance(features, dict) and features.get("hooks") is False:
            print("DISABLED")
        else:
            print("OK")
    else:
        in_features = False
        disabled = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                in_features = line[1:-1].strip() == "features"
                continue
            if in_features and re.match(r"^hooks\s*=\s*false$", line):
                disabled = True
                break
            if not in_features and re.match(r"^features\.hooks\s*=\s*false$", line):
                disabled = True
                break
        print("DISABLED" if disabled else "OK")
except Exception as exc:
    print(f"ERR:{exc}")
PY
)"
    if [[ "${codex_hooks_check}" == "OK" ]]; then
      pass "Codex config (~/.codex/config.toml) preserves Orca-managed hooks (features.hooks not disabled)"
    elif [[ "${codex_hooks_check}" == "DISABLED" ]]; then
      fail "Codex config (${codex_cfg}) sets features.hooks = false, disabling Orca-managed Codex hooks"
    else
      fail "Codex config (${codex_cfg}) parse error while checking features.hooks: ${codex_hooks_check}"
    fi
  fi

  if [[ -d "${HOME}/.gemini/skills" ]] && [[ -n "$(ls -A "${HOME}/.gemini/skills" 2>/dev/null || true)" ]]; then
    warn "${HOME}/.gemini/skills is non-empty and shadows ~/.agents/skills"
  else
    pass "Zero ~/.gemini/skills shadowing of canonical ~/.agents/skills"
  fi

  local canonical_skills="${HOME}/.agents/skills"
  if [[ ! -d "${canonical_skills}" ]]; then
    fail "Canonical skill root missing: ${canonical_skills}"
  else
    local skills_real missing_skill_links=0 sdir s_real
    skills_real="$("${PYTHON_BIN}" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${canonical_skills}")"
    for sdir in \
      "${HOME}/.claude/skills" \
      "${HOME}/.codex/skills" \
      "${HOME}/.config/opencode/skills" \
      "${HOME}/.pi/agent/skills"; do
      if [[ -e "${sdir}" ]]; then
        s_real="$("${PYTHON_BIN}" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${sdir}")"
        if [[ "${s_real}" != "${skills_real}" ]]; then
          fail "Skill root drift: ${sdir} does not resolve to ${canonical_skills}"
          missing_skill_links=$((missing_skill_links + 1))
        fi
      else
        fail "Missing runtime skill root link: ${sdir}"
        missing_skill_links=$((missing_skill_links + 1))
      fi
    done
    if [[ "${missing_skill_links}" -eq 0 ]]; then
      pass "4/4 runtime skill symlinks match ~/.agents/skills (ADR-0004)"
    fi
  fi
}

# 4. AGY plugin strict validation across all installed off-repo plugins
check_agy_plugins() {
  local plugins_dir="${HOME}/.gemini/config/plugins"
  if ! command -v agy >/dev/null 2>&1; then
    warn "agy CLI not in PATH; skipping agy plugin validate --strict"
    return 0
  fi
  if [[ ! -d "${plugins_dir}" ]]; then
    warn "No plugins directory at ${plugins_dir}"
    return 0
  fi
  local count=0
  local plugin_dir
  for plugin_dir in "${plugins_dir}"/*; do
    [[ -d "${plugin_dir}" ]] || continue
    count=$((count + 1))
    local pname
    pname="$(basename "${plugin_dir}")"
    if agy plugin validate --strict --json "${plugin_dir}" >/dev/null 2>&1; then
      pass "agy plugin validate --strict PASS: ${pname}"
    else
      fail "agy plugin validate --strict FAILED: ${pname}"
    fi
  done
  if [[ "${count}" -eq 0 ]]; then
    warn "Zero off-repo plugins installed in ${plugins_dir}"
  fi
}

# 5. Core CLI pins
check_core_bins() {
  local bin
  for bin in mise uv fnox age prek ruff ty ast-grep gitleaks just codebase-memory-mcp xerj; do
    if command -v "${bin}" >/dev/null 2>&1; then
      pass "CLI present: ${bin}"
    else
      fail "Required Layer-A CLI missing: ${bin}"
    fi
  done
  for bin in agy zensical skillevaluator; do
    if command -v "${bin}" >/dev/null 2>&1; then
      pass "Optional/harness CLI present: ${bin}"
    else
      warn "Harness CLI not found in PATH: ${bin}"
    fi
  done
  local retired_bin
  for retired_bin in qmd omp; do
    if [[ -e "${HOME}/.local/share/mise/shims/${retired_bin}" || -e "${HOME}/.local/bin/${retired_bin}" ]]; then
      fail "Retired global shim present: ${retired_bin}"
    fi
  done
  local rogue_plist
  for rogue_plist in "${HOME}"/Library/LaunchAgents/com.mac-sota.*.plist; do
    if [[ -e "${rogue_plist}" ]]; then
      fail "Retired custom LaunchAgent present: ${rogue_plist}"
    fi
  done
}

emit_json() {
  local fail_joined warn_joined
  fail_joined="$(printf '%s\n' "${FAILURES[@]:-}")"
  warn_joined="$(printf '%s\n' "${WARNINGS[@]:-}")"
  "${PYTHON_BIN}" - "${PASS_COUNT}" "${WARN_COUNT}" "${FAIL_COUNT}" "${fail_joined}" "${warn_joined}" <<'PY'
import datetime, json, sys
p, w, f = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
fails = [x for x in sys.argv[4].splitlines() if x]
warns = [x for x in sys.argv[5].splitlines() if x]
print(json.dumps({
    "schema_version": "mac-sota.doctor.v1",
    "checked_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "verdict": "PASS" if f == 0 else "FAIL",
    "passed": f == 0,
    "pass_count": p,
    "warn_count": w,
    "fail_count": f,
    "warnings": warns,
    "failures": fails,
}, indent=2))
PY
}

main() {
  if [[ "${JSON_MODE}" != true ]]; then
    printf '=== Mac Foundation Doctor ===\n'
  fi
  check_broker_ports
  check_xerj_health
  check_charter_and_hygiene
  check_agy_plugins
  check_core_bins
  if [[ "${JSON_MODE}" == true ]]; then
    emit_json
  else
    printf '=== Summary: PASS=%d WARN=%d FAIL=%d ===\n' "${PASS_COUNT}" "${WARN_COUNT}" "${FAIL_COUNT}"
  fi
  [[ "${FAIL_COUNT}" -eq 0 ]]
}

main
