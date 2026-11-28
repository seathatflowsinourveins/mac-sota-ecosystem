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

export PATH="${PATH}:${HOME}/.local/share/mise/shims:${HOME}/.local/bin:/opt/homebrew/bin"

PYTHON_BIN=""
for _py in "$(command -v python3 2>/dev/null || true)" "/usr/bin/python3"; do
  if [[ -n "${_py}" && -x "${_py}" ]] && "${_py}" -c '' >/dev/null 2>&1; then
    PYTHON_BIN="${_py}"
    break
  fi
done
[[ -n "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

# 1. Hard invariant: MAC_BROKER_PORTS=0 & zero wildcard binds on local foundation ports
check_broker_ports() {
  local forbidden=':(4001|4002|7496|7497|8796|8798|9223)\b'
  local hits=""
  if command -v lsof >/dev/null 2>&1; then
    hits="$(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -E "${forbidden}" || true)"
  elif command -v ss >/dev/null 2>&1; then
    hits="$(ss -lntH 2>/dev/null | grep -E "${forbidden}" || true)"
  else
    warn "Neither lsof nor ss available; cannot probe listening ports"
    return 0
  fi

  if [[ -n "${hits}" ]]; then
    fail "MAC_BROKER_PORTS=0 violated: forbidden port listening"
  else
    pass "MAC_BROKER_PORTS=0 (ports 4001/4002/7496/7497/8796/8798/9223 closed)"
  fi

  local wildcard_hits=""
  if command -v lsof >/dev/null 2>&1; then
    wildcard_hits="$(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -E '(\*|0\.0\.0\.0|\[::\]):(9200|8181|20128|11434)\b' || true)"
  elif command -v ss >/dev/null 2>&1; then
    wildcard_hits="$(ss -lntH 2>/dev/null | grep -E '(0\.0\.0\.0|\*|\[::\]):(9200|8181|20128|11434)\b' || true)"
  fi
  if [[ -n "${wildcard_hits}" ]]; then
    fail "Wildcard non-loopback listener detected on local port (9200/8181/20128/11434)"
  else
    pass "Local service ports (9200/8181/20128/11434) strictly loopback-only"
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
    http_code="$(curl -sS --max-time 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:9200/ 2>/dev/null || echo "000")"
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
    "${HOME}/.omp/agent/AGENTS.md" \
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
    pass "6/6 runtime global charter symlinks match ~/.agents/CHARTER.md"
  fi

  local bleed_regex='nautilus-engine|edgartools|alpaca-sota|tradingview-sota|quant-research-sota|TIER0_|SOTA_DATA_ROOT|ALPACA_|IBKR_|/mnt/z/|/home/[a-zA-Z0-9._-]+/'
  local sunset_regex='gemini-3\.8-flash|Gemini 3\.8 Flash|Gemini 4 Argon|gemini-4-argon|gpt-oss-120b|GPT-OSS-120b|claude-(sonnet|opus)-4\.6|Claude (Sonnet|Opus) 4\.6'

  local bleed_hits=0
  local sunset_hits=0
  local cfg
  for cfg in \
    "${HOME}/.agents/CHARTER.md" \
    "${HOME}/.gemini/config/mcp_config.json" \
    "${HOME}/.gemini/antigravity-cli/settings.json" \
    "${HOME}/.claude/settings.json" \
    "${HOME}/.codex/config.toml" \
    "${HOME}/.config/opencode/opencode.json" \
    "${HOME}/.omp/agent/mcp.json" \
    "${HOME}/.omp/agent/models.yml"; do
    [[ -f "${cfg}" ]] || continue
    if grep -qE "${bleed_regex}" "${cfg}"; then
      fail "Global domain/host bleed detected in ${cfg}"
      bleed_hits=$((bleed_hits + 1))
    fi
    if grep -qE "${sunset_regex}" "${cfg}"; then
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

  if [[ -d "${HOME}/.gemini/skills" ]] && [[ -n "$(ls -A "${HOME}/.gemini/skills" 2>/dev/null || true)" ]]; then
    warn "${HOME}/.gemini/skills is non-empty and shadows ~/.agents/skills"
  else
    pass "Single canonical skill root (~/.agents/skills) with zero ~/.gemini/skills shadowing"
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
  for bin in agy qmd zensical skillevaluator; do
    if command -v "${bin}" >/dev/null 2>&1; then
      pass "Optional/harness CLI present: ${bin}"
    else
      warn "Harness CLI not found in PATH: ${bin}"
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
