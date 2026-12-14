#!/usr/bin/env bash
# Idempotent, zero-sudo macOS Apple Silicon (arm64) Layer-A Foundation + Layer-B general-research-rag installer.
# Never mutates ~/.gemini/config/config.json (atomic AGY Language Server state); never touches trading keys/repos.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CORE_DIR="${ROOT_DIR}/core"
LAUNCHD_DIR="${ROOT_DIR}/launchd"
PLUGIN_SRC_DIR="${ROOT_DIR}/plugins/general-research-rag"
INITIAL_PATH="${INITIAL_PATH:-${PATH}}"

readonly MISE_VERSION_PIN="v2026.12.4"
readonly CODEBASE_MEMORY_VERSION="0.12.1"
readonly CODEBASE_MEMORY_VERSION_LINE="codebase-memory-mcp ${CODEBASE_MEMORY_VERSION}"
readonly CODEBASE_MEMORY_MISE_SPEC="github:DeusData/codebase-memory-mcp@v${CODEBASE_MEMORY_VERSION}"
readonly XERJ_VERSION="1.0.0-rc.105"
readonly XERJ_TAG="v${XERJ_VERSION}"
readonly XERJ_VERSION_LINE="xerj ${XERJ_TAG}"
readonly XERJ_TARBALL="xerj-${XERJ_VERSION}-aarch64-apple-darwin.tar.gz"
readonly XERJ_SHA256="2eb5834b859bdbeef39122f53a260007ec60f444927deddfd0dd7f6451d4ce15"
readonly XERJ_RELEASE_URL="https://github.com/xerj-org/xerj/releases/download/${XERJ_TAG}/${XERJ_TARBALL}"
# Settled AGY governance main: c5e42eff1700218289c45608fe2b23f378f56806 (PR #99, root tree dec6ba108776766faed8a392c69494208ddbab07).
# Unchanged agy-sota-practice v3.4.0 plugin payload stamp (unchanged from AGY PR #91 through PR #90, PR #97, PR #99, and PR #99), subtree (afc5f844, 25 files, 247,018 bytes), and dispatch_route.py SHA-256 (Git mode 100644, owner-execute bit unset):
readonly AGY_PRACTICE_VERSION="3.4.0"
readonly AGY_PRACTICE_COMMIT_SHA="afae1dd418af1ddb517aa5fc8e32f2c8f33d0a77"
readonly AGY_PRACTICE_TREE_SHA="afc5f844c86dda5a09c6f5e2f73266977a53eed7"
readonly AGY_PRACTICE_DISPATCH_ROUTE_REL="skills/cross-session-handoff/scripts/dispatch_route.py"
readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="dc62bb32d2422603b0107e6341ff99c92d8a9a993fed60b72a7dca874af45a2a"
readonly AGY_PRACTICE_REPO_URL="${AGY_PRACTICE_REPO_URL:-https://github.com/seathatflowsinourveins/agy-sota-convergence.git}"
readonly AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"
readonly BIFROST_TRANSPORT_VERSION="v2.7.0"
readonly BIFROST_SHA256="68e74bd068542af482c6f8a7c38cf74d587c13da94ceed74893a1df5b09b16bd"
readonly BIFROST_DIR="${HOME}/.local/share/mac-sota/bifrost/${BIFROST_TRANSPORT_VERSION}"
readonly BIFROST_URL="https://downloads.getmaxim.ai/bifrost/${BIFROST_TRANSPORT_VERSION}/darwin/arm64/bifrost-http"

WITH_RESEARCH=false
WITH_LAUNCHD=false
WITH_CREATIVE=false
WITH_NOESIS_BRIDGE=false
WITH_AGY_CLI=false
SKIP_RUNTIMES=false
SKIP_UV_SYNC=false
SKIP_DOCTOR=false
FORCE_RUNTIME_CONFIGS=false
DRY_RUN=false
PRACTICE_ONLY=false

# Approved Mac foundation daemon resource caps (persisted idempotently; never mutates other caches)
readonly CODEBASE_MEMORY_INDEX_MAX_FILES="50000"
readonly CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB="512"
readonly OLLAMA_MAX_LOADED_MODELS_CAP="1"
readonly OLLAMA_KEEP_ALIVE_CAP="2m"
readonly OLLAMA_NUM_PARALLEL_CAP="1"

# Approved Mac durable normal-speed runtime defaults (ADR-0004; Owner 2026-12-11 22:57 EST)
readonly CODEX_DEFAULT_MODEL="gpt-6.3-astra"
readonly CODEX_DEFAULT_REASONING_EFFORT="high"
readonly CODEX_DEFAULT_SERVICE_TIER="default"

usage() {
  cat <<'EOF'
Usage: install-mac-foundation.sh [OPTIONS]

Idempotent, zero-sudo installer for macOS Apple Silicon (arm64) Layer-A Foundation
and Layer-B general-research-rag off-repo Antigravity plugin.

Options:
  --practice-only          Run only the pinned native AGY plugin transaction (may combine with --dry-run)
  --with-research          Run `uv sync --locked --group research` in repo root
  --with-launchd           Install & bootstrap loopback-only native LaunchAgents (preserves upstream org.xerj.node if present/loaded; org.xerj.local fallback + org.bifrost.local; zero custom cron daemons)
  --with-creative          Also run scripts/install-mac-creative-plugins.sh
  --with-noesis-bridge     Also run scripts/noesis_dispatch.sh install-plugin
  --with-agy-cli           Explicit opt-in to install first-party proprietary Antigravity CLI (agy) if absent
  --skip-runtimes          Skip native CLI runtime installs (pi via mise/npm)
  --skip-uv-sync           Skip repo `uv sync` (preserves existing optional research packages)
  --force-runtime-configs  Overwrite existing sibling runtime config files (with timestamped backups)
  --skip-doctor            Skip doctor-mac-foundation.sh at the end
  --dry-run                Print planned actions without modifying $HOME
  -h, --help               Show this help message
EOF
}

option_count=$#
while [[ $# -gt 0 ]]; do
  case "$1" in
    --practice-only) PRACTICE_ONLY=true ;;
    --with-research) WITH_RESEARCH=true ;;
    --with-launchd) WITH_LAUNCHD=true ;;
    --with-creative) WITH_CREATIVE=true ;;
    --with-noesis-bridge) WITH_NOESIS_BRIDGE=true ;;
    --with-agy-cli) WITH_AGY_CLI=true ;;
    --skip-runtimes) SKIP_RUNTIMES=true ;;
    --skip-uv-sync) SKIP_UV_SYNC=true ;;
    --force-runtime-configs) FORCE_RUNTIME_CONFIGS=true ;;
    --skip-doctor) SKIP_DOCTOR=true ;;
    --dry-run) DRY_RUN=true ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'ERROR: unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

log() {
  printf '[mac-foundation] %s\n' "$*"
}

warn() {
  printf '[mac-foundation] WARN: %s\n' "$*" >&2
}

die() {
  printf '[mac-foundation] ERROR: %s\n' "$*" >&2
  exit 1
}

run_cmd() {
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] %s\n' "$*"
    return 0
  fi
  "$@"
}

# Zero-sudo & macOS Apple Silicon guards
if [[ "${EUID}" -eq 0 ]]; then
  die "do not run as root / sudo; this installer is strictly user-space"
fi

if [[ "${DRY_RUN}" != true ]]; then
  [[ "$(uname -s)" == "Darwin" ]] || die "macOS (Darwin) required; detected $(uname -s)"
  [[ "$(uname -m)" == "arm64" ]] || die "Apple Silicon (arm64) required; detected $(uname -m)"
fi

backup_if_diff() {
  local src="$1"
  local dst="$2"
  if [[ -f "${dst}" ]] && ! cmp -s "${src}" "${dst}"; then
    local ts
    ts="$(date +%Y%m%d%H%M%S)"
    run_cmd cp -p "${dst}" "${dst}.bak.${ts}"
    log "Backed up existing ${dst} -> ${dst}.bak.${ts}"
  fi
}

render_template() {
  local src="$1"
  local dst="$2"
  local force="${3:-true}"
  local age_recipient="${4:-}"

  if [[ ( -e "${dst}" || -L "${dst}" ) && ! -f "${dst}" && "${force}" != true ]]; then
    die "Refusing to overwrite non-regular or broken symlink path ${dst} (fix target or pass --force-runtime-configs)"
  fi
  if [[ -f "${dst}" && "${force}" != true ]]; then
    log "Preserving existing ${dst} (pass --force-runtime-configs to replace)"
    return 0
  fi
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] render %s -> %s (__HOME__=%s __REPO_DIR__=%s)\n' "${src}" "${dst}" "${HOME}" "${ROOT_DIR}"
    return 0
  fi

  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf '[mac-foundation] WARN: Python 3 interpreter unavailable to render template %s\n' "${src}" >&2
    return 1
  fi

  local tmp
  tmp="$(mktemp)"
  if ! "${py_bin}" -I - "${src}" "${tmp}" "${HOME}" "${ROOT_DIR}" "${age_recipient}" "${dst}" <<'PY'
import pathlib, sys
from xml.sax.saxutils import escape

src, tmp_dst, home_dir, repo_dir, recipient, final_dst = sys.argv[1:7]
if src.endswith(".plist.template") or final_dst.endswith(".plist"):
    home_dir = escape(home_dir)
    repo_dir = escape(repo_dir)
    recipient = escape(recipient)
text = pathlib.Path(src).read_text(encoding="utf-8")
text = text.replace("__HOME__", home_dir).replace("__REPO_DIR__", repo_dir)
if recipient:
    text = text.replace("__AGE_RECIPIENT__", recipient)
pathlib.Path(tmp_dst).write_text(text, encoding="utf-8")
PY
  then
    rm -f "${tmp}"
    return 1
  fi
  mkdir -p "$(dirname "${dst}")"
  backup_if_diff "${tmp}" "${dst}"
  mv "${tmp}" "${dst}"
}

link_safe() {
  local target="$1"
  local link_path="$2"
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] ln -sfn %s %s\n' "${target}" "${link_path}"
    return 0
  fi
  mkdir -p "$(dirname "${link_path}")"
  if [[ -e "${link_path}" && ! -L "${link_path}" ]]; then
    if [[ -d "${link_path}" ]]; then
      if [[ -z "$(ls -A "${link_path}" 2>/dev/null || true)" ]]; then
        rmdir "${link_path}"
      else
        warn "Refusing to overwrite non-empty directory ${link_path}; merge into ${target} manually"
        return 0
      fi
    else
      local ts
      ts="$(date +%Y%m%d%H%M%S)"
      mv "${link_path}" "${link_path}.bak.${ts}"
      log "Backed up regular file ${link_path} -> ${link_path}.bak.${ts}"
    fi
  fi
  ln -sfn "${target}" "${link_path}"
}

ensure_dirs() {
  local d
  for d in \
    "${HOME}/.local/bin" \
    "${HOME}/.local/share/xerj/data" \
    "${HOME}/.local/state/mac-sota" \
    "${HOME}/.config/mise" \
    "${HOME}/.config/fnox" \
    "${HOME}/.config/bifrost" \
    "${HOME}/.config/opencode" \
    "${HOME}/.agents/skills" \
    "${HOME}/.gemini/config/plugins" \
    "${HOME}/.gemini/antigravity-cli" \
    "${HOME}/.claude" \
    "${HOME}/.codex" \
    "${HOME}/.pi/agent" \
    "${HOME}/Library/LaunchAgents" \
    "${HOME}/Library/Logs"; do
    run_cmd mkdir -p "${d}"
  done
  run_cmd chmod 700 "${HOME}/.local/share/xerj/data" "${HOME}/.config/fnox" "${HOME}/.config/bifrost"
}

install_mise_toolchain() {
  export PATH="${HOME}/.local/share/mise/shims:${HOME}/.local/bin:/opt/homebrew/bin:${PATH}"
  if ! command -v mise >/dev/null 2>&1; then
    log "Installing pinned jdx/mise ${MISE_VERSION_PIN} (user-space, zero sudo)..."
    if [[ "${DRY_RUN}" == true ]]; then
      printf '[dry-run] curl -fsSL https://mise.run | MISE_VERSION=%s sh\n' "${MISE_VERSION_PIN}"
    else
      curl -fsSL https://mise.run | MISE_VERSION="${MISE_VERSION_PIN}" sh
    fi
  fi

  local mise_dst="${HOME}/.config/mise/config.toml"
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] install %s -> %s && mise trust && mise install && mise use -g %s && mise reshim\n' "${CORE_DIR}/mise.config.toml" "${mise_dst}" "${CODEBASE_MEMORY_MISE_SPEC}"
  else
    backup_if_diff "${CORE_DIR}/mise.config.toml" "${mise_dst}"
    cp "${CORE_DIR}/mise.config.toml" "${mise_dst}"
    mise trust --quiet "${ROOT_DIR}/mise.toml" 2>/dev/null || true
    mise trust --quiet "${mise_dst}" 2>/dev/null || true
    mise install
    mise use -g "${CODEBASE_MEMORY_MISE_SPEC}"
    mise reshim
    local cbm_ver_out=""
    if ! cbm_ver_out="$("${HOME}/.local/share/mise/shims/codebase-memory-mcp" --version 2>/dev/null </dev/null)" \
      || ! grep -Fxq "${CODEBASE_MEMORY_VERSION_LINE}" <<< "${cbm_ver_out}"; then
      die "codebase-memory-mcp shim failed exact version check (expected '${CODEBASE_MEMORY_VERSION_LINE}')"
    fi
  fi
}

read_canonical_cbm_persisted_cap() {
  local key="$1"
  local db_path="${HOME}/.cache/codebase-memory-mcp/_config.db"
  if [[ -L "${db_path}" || ! -f "${db_path}" || ! -r "${db_path}" ]]; then
    return 1
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    return 1
  fi
  local val=""
  if ! val="$("${py_bin}" -I - "${db_path}" "${key}" <<'PY' 2>/dev/null
import sqlite3, sys
from urllib.parse import quote

db_path, key = sys.argv[1], sys.argv[2]
uri = "file:" + quote(db_path, safe="/:") + "?mode=ro"
try:
    con = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        row = con.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    finally:
        con.close()
except Exception:
    sys.exit(1)
if row is None or row[0] is None:
    sys.exit(1)
print(str(row[0]).strip())
PY
)"; then
    return 1
  fi
  printf '%s' "${val}"
  return 0
}

configure_codebase_memory_caps() {
  local cbm_shim="${HOME}/.local/share/mise/shims/codebase-memory-mcp"
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] env -u CBM_CACHE_DIR -u XDG_CACHE_HOME %s config set index_max_files %s && env -u CBM_CACHE_DIR -u XDG_CACHE_HOME %s config set index_max_source_mb %s\n' \
      "${cbm_shim}" "${CODEBASE_MEMORY_INDEX_MAX_FILES}" \
      "${cbm_shim}" "${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB}"
    return 0
  fi

  if [[ ! -f "${cbm_shim}" || ! -x "${cbm_shim}" ]]; then
    die "codebase-memory-mcp shim missing or not executable (${cbm_shim}); cannot persist resource caps"
  fi
  local cbm_ver_out=""
  if ! cbm_ver_out="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" --version 2>/dev/null </dev/null)" \
    || ! grep -Fxq "${CODEBASE_MEMORY_VERSION_LINE}" <<< "${cbm_ver_out}"; then
    die "codebase-memory-mcp shim failed exact version check before config set (expected '${CODEBASE_MEMORY_VERSION_LINE}')"
  fi

  local pair key want cur_raw cur_rc cur rb_raw rb_rc readback fb_val
  for pair in \
    "index_max_files:${CODEBASE_MEMORY_INDEX_MAX_FILES}" \
    "index_max_source_mb:${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB}"; do
    key="${pair%%:*}"
    want="${pair#*:}"
    cur_raw=""
    cur_rc=0
    set +e
    cur_raw="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" config get "${key}" 2>/dev/null </dev/null)"
    cur_rc=$?
    set -e
    cur="$(printf '%s\n' "${cur_raw}" | awk 'NF { line = $0 } END { gsub(/^[[:space:]]+|[[:space:]]+$/, "", line); print line }')"
    if [[ "${cur_rc}" -eq 0 && "${cur}" == "${want}" ]]; then
      log "codebase-memory-mcp ${key} already persisted as ${want}"
      continue
    fi
    if [[ "${cur_rc}" -ne 0 ]]; then
      fb_val=""
      if fb_val="$(read_canonical_cbm_persisted_cap "${key}")" && [[ "${fb_val}" == "${want}" ]]; then
        log "codebase-memory-mcp ${key} already persisted as ${want} (verified via canonical _config.db fallback)"
        continue
      fi
    fi
    if ! env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" config set "${key}" "${want}" >/dev/null </dev/null; then
      die "Failed to set codebase-memory-mcp ${key}=${want} via native config set"
    fi
    rb_raw=""
    rb_rc=0
    set +e
    rb_raw="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" config get "${key}" 2>/dev/null </dev/null)"
    rb_rc=$?
    set -e
    readback="$(printf '%s\n' "${rb_raw}" | awk 'NF { line = $0 } END { gsub(/^[[:space:]]+|[[:space:]]+$/, "", line); print line }')"
    if [[ "${rb_rc}" -eq 0 ]]; then
      if [[ "${readback}" != "${want}" ]]; then
        die "codebase-memory-mcp ${key} read-back mismatch after config set (got '${readback:-<empty>}', expected '${want}')"
      fi
      log "Persisted codebase-memory-mcp ${key}=${want} via native config set (verified read-back)"
    else
      fb_val=""
      if fb_val="$(read_canonical_cbm_persisted_cap "${key}")" && [[ "${fb_val}" == "${want}" ]]; then
        log "Persisted codebase-memory-mcp ${key}=${want} via native config set (verified via canonical _config.db fallback)"
      else
        die "codebase-memory-mcp ${key} read-back failed after config set (CLI rc=${rb_rc}, canonical _config.db='${fb_val:-<unset>}', expected '${want}')"
      fi
    fi
  done
}

resolve_lsof_bin() {
  local cand=""
  cand="$(command -v lsof 2>/dev/null || true)"
  if [[ -n "${cand}" && -x "${cand}" ]]; then
    printf '%s' "${cand}"
    return 0
  fi
  if [[ -x "/usr/sbin/lsof" ]]; then
    printf '%s' "/usr/sbin/lsof"
    return 0
  fi
  return 1
}

resolve_ss_bin() {
  local cand=""
  cand="$(command -v ss 2>/dev/null || true)"
  if [[ -n "${cand}" && -x "${cand}" ]]; then
    printf '%s' "${cand}"
    return 0
  fi
  local fallback=""
  for fallback in /usr/sbin/ss /sbin/ss /usr/bin/ss; do
    if [[ -x "${fallback}" ]]; then
      printf '%s' "${fallback}"
      return 0
    fi
  done
  return 1
}

get_launchd_service_meta() {
  local uid_num="$1"
  local label="$2"
  local print_out=""
  local print_rc=0
  set +e
  print_out="$(launchctl print "gui/${uid_num}/${label}" 2>&1)"
  print_rc=$?
  set -e
  if [[ "${print_rc}" -ne 0 ]]; then
    if [[ "${print_rc}" -eq 113 ]] || grep -qi "Could not find service" <<< "${print_out}"; then
      printf 'ABSENT'
    else
      printf 'UNKNOWN_ERROR'
    fi
    return 0
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'UNESTABLISHED'
    return 0
  fi
  printf '%s\n' "${print_out}" | "${py_bin}" -I -c '
import sys

lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
outer_depth = 1 if (lines and lines[0].endswith("= {")) else 0
depth = outer_depth
env_depth = None
loaded_path = None
loaded_prog = None
loaded_pid = None
for s in lines[outer_depth:]:
    if env_depth is not None:
        if s == "}":
            depth = max(0, depth - 1)
            if depth < env_depth:
                env_depth = None
            continue
        if depth == env_depth and "=>" in s:
            continue
        if s.endswith("{") and not s.endswith("{}"):
            depth += 1
        continue
    if s == "}":
        depth = max(0, depth - 1)
        continue
    if s.endswith("{") and not s.endswith("{}"):
        if depth == outer_depth and s == "environment = {":
            depth += 1
            env_depth = depth
        else:
            depth += 1
        continue
    if depth != outer_depth:
        continue
    if s.startswith("path = "):
        loaded_path = s[len("path = "):].strip()
    elif s.startswith("program = "):
        loaded_prog = s[len("program = "):].strip()
    elif s.startswith("pid = "):
        raw_pid = s[len("pid = "):].strip()
        if raw_pid.isdigit() and int(raw_pid) > 0:
            loaded_pid = raw_pid
if not loaded_path or not loaded_prog or "|" in loaded_path or "|" in loaded_prog:
    print("UNESTABLISHED")
else:
    print(f"LOADED|{loaded_path}|{loaded_prog}|{loaded_pid or '\''NO_PID'\''}")
' 2>/dev/null || printf 'UNESTABLISHED'
}

check_launchd_service_ownership() {
  local uid_num="$1"
  local label="$2"
  local expected_plist="$3"
  local expected_program="$4"
  local expected_pid_mode="${5:-}"
  local print_out=""
  local print_rc=0
  set +e
  print_out="$(launchctl print "gui/${uid_num}/${label}" 2>&1)"
  print_rc=$?
  set -e
  if [[ "${print_rc}" -ne 0 ]]; then
    if [[ "${print_rc}" -eq 113 ]] || grep -qi "Could not find service" <<< "${print_out}"; then
      printf 'ABSENT'
    else
      printf 'UNKNOWN_ERROR'
    fi
    return 0
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'UNESTABLISHED'
    return 0
  fi
  printf '%s\n' "${print_out}" | "${py_bin}" -I -c '
import os, sys

want_plist, want_prog, want_pid = sys.argv[1:4]
lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
outer_depth = 1 if (lines and lines[0].endswith("= {")) else 0
depth = outer_depth
env_depth = None
loaded_path = None
loaded_prog = None
loaded_pid = None
for s in lines[outer_depth:]:
    if env_depth is not None:
        if s == "}":
            depth = max(0, depth - 1)
            if depth < env_depth:
                env_depth = None
            continue
        if depth == env_depth and "=>" in s:
            continue
        if s.endswith("{") and not s.endswith("{}"):
            depth += 1
        continue
    if s == "}":
        depth = max(0, depth - 1)
        continue
    if s.endswith("{") and not s.endswith("{}"):
        if depth == outer_depth and s == "environment = {":
            depth += 1
            env_depth = depth
        else:
            depth += 1
        continue
    if depth != outer_depth:
        continue
    if s.startswith("path = "):
        loaded_path = s[len("path = "):].strip()
    elif s.startswith("program = "):
        loaded_prog = s[len("program = "):].strip()
    elif s.startswith("pid = "):
        raw_pid = s[len("pid = "):].strip()
        if raw_pid.isdigit() and int(raw_pid) > 0:
            loaded_pid = raw_pid
if not loaded_path or not loaded_prog:
    print("UNESTABLISHED")
elif (
    os.path.realpath(loaded_path) == os.path.realpath(want_plist)
    and os.path.realpath(loaded_prog) == os.path.realpath(want_prog)
):
    if not want_pid:
        print("OWNED")
    elif want_pid == "NO_PID":
        print("OWNED" if loaded_pid is None else "CONCURRENT_OWNER")
    else:
        print("OWNED" if loaded_pid == want_pid else "CONCURRENT_OWNER")
else:
    print("FOREIGN_OWNER")
' "${expected_plist}" "${expected_program}" "${expected_pid_mode}" 2>/dev/null || printf 'UNESTABLISHED'
}

write_ollama_recovery_pending() {
  local plist_path="$1"
  local prog_path="$2"
  local orig_url="$3"
  local target_url="$4"
  local reason="$5"
  local state_dir="${HOME}/.local/state/mac-sota"
  local marker="${state_dir}/ollama-recovery-pending.json"
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  mkdir -p "${state_dir}"
  local tmp_marker=""
  tmp_marker="$(mktemp "${state_dir}/.ollama-recovery-pending.tmp.XXXXXX")"
  if [[ -n "${py_bin}" ]]; then
    "${py_bin}" -I - "${tmp_marker}" "${plist_path}" "${prog_path}" "${orig_url}" "${target_url}" "${reason}" <<'PY'
import json, pathlib, sys
tmp_p, plist_p, prog_p, orig_u, target_u, reason = sys.argv[1:7]
payload = {
    "schema_version": "mac-sota.ollama-recovery-pending.v1",
    "label": "local.knowledge.ollama",
    "plist_path": plist_p,
    "program": prog_p,
    "original_ready_url": orig_u,
    "target_ready_url": target_u,
    "reason": reason,
}
pathlib.Path(tmp_p).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
  else
    printf '{"schema_version":"mac-sota.ollama-recovery-pending.v1","label":"local.knowledge.ollama","reason":"%s"}\n' "${reason}" > "${tmp_marker}"
  fi
  mv -f "${tmp_marker}" "${marker}"
}

read_ollama_recovery_pending() {
  local marker="${HOME}/.local/state/mac-sota/ollama-recovery-pending.json"
  if [[ ! -e "${marker}" && ! -L "${marker}" ]]; then
    printf 'NONE'
    return 0
  fi
  if [[ -L "${marker}" || ! -f "${marker}" || ! -r "${marker}" ]]; then
    printf 'CORRUPT:unreadable_or_symlink'
    return 0
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'CORRUPT:python3_unavailable'
    return 0
  fi
  "${py_bin}" -I - "${marker}" <<'PY' 2>/dev/null || printf 'CORRUPT:parse_failed'
import json, os, sys
from urllib.parse import urlsplit

try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
except Exception as exc:
    print(f"CORRUPT:{type(exc).__name__}")
    sys.exit(0)
if not isinstance(doc, dict) or doc.get("label") != "local.knowledge.ollama":
    print("CORRUPT:invalid_marker_schema")
    sys.exit(0)
plist_p = str(doc.get("plist_path", "")).strip()
prog_p = str(doc.get("program", "")).strip()
orig_u = str(doc.get("original_ready_url", "")).strip()
reason = str(doc.get("reason", "")).strip() or "unresolved"
if not plist_p or not prog_p or not orig_u or not os.path.isabs(plist_p) or not os.path.isabs(prog_p):
    print("CORRUPT:missing_fields")
    sys.exit(0)
try:
    parsed = urlsplit(orig_u)
    _ = parsed.port
except ValueError:
    print("CORRUPT:invalid_url")
    sys.exit(0)
if parsed.scheme != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
    print("CORRUPT:non_loopback_url")
    sys.exit(0)
if any("|" in s or "\n" in s for s in (plist_p, prog_p, orig_u, reason)):
    print("CORRUPT:invalid_chars")
    sys.exit(0)
print(f"PENDING|{plist_p}|{prog_p}|{orig_u}|{reason}")
PY
}

clear_ollama_recovery_pending() {
  local marker="${HOME}/.local/state/mac-sota/ollama-recovery-pending.json"
  if [[ -e "${marker}" || -L "${marker}" ]]; then
    rm -f "${marker}"
  fi
}

verify_listener_pid_for_url() {
  local job_pid="$1"
  local ready_url="$2"
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    return 1
  fi
  local lsof_bin=""
  lsof_bin="$(resolve_lsof_bin || true)"
  local ss_bin=""
  if [[ -z "${lsof_bin}" ]]; then
    ss_bin="$(resolve_ss_bin || true)"
  fi
  if [[ -z "${lsof_bin}" && -z "${ss_bin}" ]]; then
    return 1
  fi
  local check_res=""
  check_res="$("${py_bin}" -I - "${job_pid}" "${ready_url}" "${lsof_bin}" "${ss_bin}" <<'PY' 2>/dev/null || echo "FAIL:python_error"
import re, subprocess, sys
from urllib.parse import urlsplit

raw_pid, ready_url, lsof_bin, ss_bin = sys.argv[1:5]
if not raw_pid.isdigit() or int(raw_pid) <= 0:
    print("FAIL:invalid_pid")
    sys.exit(0)
target_pid = int(raw_pid)

try:
    parsed = urlsplit(ready_url)
    target_port = parsed.port if parsed.port is not None else 11434
except ValueError:
    print("FAIL:invalid_url")
    sys.exit(0)
target_host = (parsed.hostname or "").lower()
if (
    parsed.scheme != "http"
    or target_host not in ("127.0.0.1", "localhost", "::1")
    or target_port < 1
    or target_port > 65535
):
    print("FAIL:non_loopback_url")
    sys.exit(0)

def is_owned_pid(cand_pid: int) -> bool:
    if cand_pid == target_pid:
        return True
    if cand_pid <= 1 or target_pid <= 1:
        return False
    cur = cand_pid
    seen = {cur}
    for _ in range(16):
        p = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(cur)],
            capture_output=True,
            text=True,
            check=False,
        )
        if p.returncode != 0:
            return False
        raw = p.stdout.strip()
        if not raw.isdigit():
            return False
        parent = int(raw)
        if parent == target_pid:
            return True
        if parent <= 1 or parent in seen:
            return False
        seen.add(parent)
        cur = parent
    return False

def addr_matches(bind_host: str, bind_port: int) -> bool:
    if bind_port != target_port:
        return False
    bh = bind_host.strip().strip("[]").lower()
    if bh in ("*", "0.0.0.0", "::", ""):
        return True
    if target_host == "127.0.0.1":
        return bh == "127.0.0.1"
    if target_host == "::1":
        return bh == "::1"
    if target_host == "localhost":
        return bh in ("127.0.0.1", "::1")
    return False

def is_loopback_bind(bind_host: str) -> bool:
    bh = bind_host.strip().strip("[]").lower()
    if target_host == "127.0.0.1":
        return bh == "127.0.0.1"
    if target_host == "::1":
        return bh == "::1"
    if target_host == "localhost":
        return bh in ("127.0.0.1", "::1")
    return False

listeners = []
if lsof_bin:
    proc = subprocess.run(
        [lsof_bin, "-nP", f"-iTCP:{target_port}", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 4 or not parts[1].isdigit():
            continue
        if parts[-1] != "(LISTEN)" or "TCP" not in parts:
            continue
        name_tok = parts[-2]
        if ":" not in name_tok:
            continue
        bhost, bport_s = name_tok.rsplit(":", 1)
        if not bport_s.isdigit():
            continue
        listeners.append((int(parts[1]), bhost, int(bport_s)))
elif ss_bin:
    proc = subprocess.run(
        [ss_bin, "-H", "-lntp", f"sport = :{target_port}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print("FAIL:ss_error")
        sys.exit(0)
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 4 or ":" not in parts[3]:
            continue
        bhost, bport_s = parts[3].rsplit(":", 1)
        if not bport_s.isdigit():
            continue
        bport = int(bport_s)
        if not addr_matches(bhost, bport):
            continue
        pids = re.findall(r"pid=(\d+)", line)
        if not pids:
            print("FAIL:unestablished_listener_pid")
            sys.exit(0)
        for p_s in pids:
            listeners.append((int(p_s), bhost, bport))

matched = [(pid, bh, bp) for (pid, bh, bp) in listeners if addr_matches(bh, bp)]
if not matched:
    print("FAIL:no_matching_listener")
    sys.exit(0)
owned = [(pid, bh, bp) for (pid, bh, bp) in matched if is_owned_pid(pid)]
foreign = [(pid, bh, bp) for (pid, bh, bp) in matched if not is_owned_pid(pid)]
if foreign:
    print("FAIL:foreign_listener")
    sys.exit(0)
if not owned or not any(is_loopback_bind(bh) for (_, bh, _) in owned):
    print("FAIL:no_owned_loopback_listener")
    sys.exit(0)
print("OK")
PY
)"
  [[ "${check_res}" == "OK" ]]
}

verify_launchd_service_identity() {
  local print_out="$1"
  local expected_plist="${2:-}"
  local expected_program="${3:-}"
  local expected_pid="${4:-}"
  local ready_url="${5:-}"
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'MISMATCH:python3_unavailable'
    return 1
  fi
  local id_res=""
  id_res="$(printf '%s\n' "${print_out}" | "${py_bin}" -I -c '
import os, sys
from urllib.parse import urlsplit

want_plist, want_prog, want_pid, ready_url = sys.argv[1:5]
lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
outer_depth = 1 if (lines and lines[0].endswith("= {")) else 0
depth = outer_depth
env_depth = None
loaded_path = None
loaded_prog = None
loaded_pid = None
loaded_state = None
live_host = None
for s in lines[outer_depth:]:
    if env_depth is not None:
        if s == "}":
            depth = max(0, depth - 1)
            if depth < env_depth:
                env_depth = None
            continue
        if depth == env_depth and "=>" in s:
            k, v = s.split("=>", 1)
            if k.strip() == "OLLAMA_HOST":
                live_host = v.strip()
            continue
        if s.endswith("{") and not s.endswith("{}"):
            depth += 1
        continue
    if s == "}":
        depth = max(0, depth - 1)
        continue
    if s.endswith("{") and not s.endswith("{}"):
        if depth == outer_depth and s == "environment = {":
            depth += 1
            env_depth = depth
        else:
            depth += 1
        continue
    if depth != outer_depth:
        continue
    if s.startswith("path = "):
        loaded_path = s[len("path = "):].strip()
    elif s.startswith("program = "):
        loaded_prog = s[len("program = "):].strip()
    elif s.startswith("pid = "):
        raw_pid = s[len("pid = "):].strip()
        if raw_pid.isdigit() and int(raw_pid) > 0:
            loaded_pid = raw_pid
    elif s.startswith("state = "):
        loaded_state = s[len("state = "):].strip().lower()
if want_plist:
    if not loaded_path or os.path.realpath(loaded_path) != os.path.realpath(want_plist):
        print("MISMATCH:path")
        sys.exit(0)
if want_prog:
    if not loaded_prog or os.path.realpath(loaded_prog) != os.path.realpath(want_prog):
        print("MISMATCH:program")
        sys.exit(0)
if loaded_state is not None and loaded_state != "running":
    print(f"MISMATCH:state:{loaded_state}")
    sys.exit(0)
if not loaded_pid:
    print("MISMATCH:missing_pid")
    sys.exit(0)
if want_pid and loaded_pid != want_pid:
    print("MISMATCH:pid")
    sys.exit(0)
if ready_url and live_host:
    raw_host = live_host.strip()
    host_url = raw_host if "://" in raw_host else f"http://{raw_host}"
    try:
        lp = urlsplit(host_url)
        rp = urlsplit(ready_url)
        lport = lp.port if lp.port is not None else 11434
        rport = rp.port if rp.port is not None else 11434
    except ValueError:
        print("MISMATCH:live_host_parse")
        sys.exit(0)
    lhost = (lp.hostname or "").lower()
    rhost = (rp.hostname or "").lower()
    if lhost != rhost or lport != rport:
        print("MISMATCH:live_host")
        sys.exit(0)
print(f"OK|{loaded_pid}")
' "${expected_plist}" "${expected_program}" "${expected_pid}" "${ready_url}" 2>/dev/null || echo "MISMATCH:parse")"
  printf '%s' "${id_res}"
  [[ "${id_res}" == OK\|* ]]
}

probe_loopback_http_ready() {
  local uid_num="$1"
  local label="$2"
  local ready_url="$3"
  local expected_plist="${4:-}"
  local expected_program="${5:-}"
  local expected_pid="${6:-}"
  if ! command -v curl >/dev/null 2>&1; then
    warn "curl unavailable; cannot verify ${label} readiness"
    return 1
  fi
  local max_attempts="${OLLAMA_READY_RETRIES:-5}"
  local sleep_secs="${OLLAMA_READY_INTERVAL:-0.2}"
  local attempt=1
  while [[ "${attempt}" -le "${max_attempts}" ]]; do
    local print_out=""
    local id_out=""
    if print_out="$(launchctl print "gui/${uid_num}/${label}" 2>/dev/null)" && \
       id_out="$(verify_launchd_service_identity "${print_out}" "${expected_plist}" "${expected_program}" "${expected_pid}" "${ready_url}")"; then
      local job_pid="${id_out#OK|}"
      if verify_listener_pid_for_url "${job_pid}" "${ready_url}"; then
        local http_code="000"
        local curl_rc=0
        set +e
        http_code="$(curl -sS --noproxy '*' --max-time 2 -o /dev/null -w '%{http_code}' "${ready_url}" 2>/dev/null)"
        curl_rc=$?
        set -e
        if [[ "${curl_rc}" -eq 0 && "${http_code}" == "200" ]]; then
          local post_print=""
          local post_id=""
          if post_print="$(launchctl print "gui/${uid_num}/${label}" 2>/dev/null)" && \
             post_id="$(verify_launchd_service_identity "${post_print}" "${expected_plist}" "${expected_program}" "${job_pid}" "${ready_url}")" && \
             [[ "${post_id}" == "OK|${job_pid}" ]] && \
             verify_listener_pid_for_url "${job_pid}" "${ready_url}"; then
            return 0
          fi
        fi
      fi
    fi
    if [[ "${attempt}" -lt "${max_attempts}" ]]; then
      sleep "${sleep_secs}"
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

OLLAMA_LOCK_HOLDER_PID=""
OLLAMA_LOCK_TMP_DIR=""

acquire_ollama_caps_lock() {
  local label="$1"
  local py_bin="$2"
  local state_dir="${HOME}/.local/state/mac-sota"
  local lock_file="${state_dir}/${label}.lock"
  local lock_timeout="${OLLAMA_LOCK_TIMEOUT:-30}"
  if [[ -L "${state_dir}" || -L "${lock_file}" ]]; then
    warn "Refusing to acquire ${label} installer lock: symlink detected at ${lock_file}"
    return 1
  fi
  mkdir -p "${state_dir}"
  if [[ -L "${lock_file}" || ( -e "${lock_file}" && ! -f "${lock_file}" ) ]]; then
    warn "Refusing to acquire ${label} installer lock: non-regular file at ${lock_file}"
    return 1
  fi
  local tmp_dir=""
  tmp_dir="$(mktemp -d)"
  local ready_fifo="${tmp_dir}/ready"
  if ! mkfifo "${ready_fifo}"; then
    rm -rf "${tmp_dir}"
    warn "Unable to create lock synchronization fifo for ${label}"
    return 1
  fi
  "${py_bin}" -I -c '
import fcntl, os, signal, sys, time

lock_path, ready_path, timeout_s = sys.argv[1:4]
orig_ppid = os.getppid()
stop_requested = False

def _on_term(_signum, _frame):
    global stop_requested
    stop_requested = True

signal.signal(signal.SIGTERM, _on_term)
signal.signal(signal.SIGINT, _on_term)

try:
    timeout = max(0.1, float(timeout_s))
except ValueError:
    timeout = 30.0

def notify(msg: str) -> None:
    try:
        with open(ready_path, "w", encoding="utf-8") as fh:
            fh.write(msg + "\n")
            fh.flush()
    except OSError:
        pass

open_flags = os.O_CREAT | os.O_RDWR
if hasattr(os, "O_NOFOLLOW"):
    open_flags |= os.O_NOFOLLOW
try:
    fd = os.open(lock_path, open_flags, 0o600)
except OSError as exc:
    notify(f"ERR:open:{type(exc).__name__}")
    sys.exit(1)

deadline = time.monotonic() + timeout
acquired = False
while not stop_requested:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        acquired = True
        break
    except BlockingIOError:
        if time.monotonic() >= deadline or os.getppid() != orig_ppid:
            break
        time.sleep(0.02)
    except OSError as exc:
        os.close(fd)
        notify(f"ERR:flock:{type(exc).__name__}")
        sys.exit(1)

if not acquired:
    os.close(fd)
    notify("ERR:timeout")
    sys.exit(1)

notify("LOCKED")
while not stop_requested and os.getppid() == orig_ppid:
    time.sleep(0.05)
try:
    fcntl.flock(fd, fcntl.LOCK_UN)
except OSError:
    pass
os.close(fd)
' "${lock_file}" "${ready_fifo}" "${lock_timeout}" </dev/null >/dev/null 2>&1 &
  local holder_pid=$!
  local lock_status=""
  if ! IFS= read -r lock_status < "${ready_fifo}"; then
    lock_status="ERR:fifo_eof"
  fi
  if [[ "${lock_status}" != "LOCKED" ]]; then
    kill "${holder_pid}" 2>/dev/null || true
    wait "${holder_pid}" 2>/dev/null || true
    rm -rf "${tmp_dir}"
    warn "Failed to acquire ${label} installer lock (${lock_file}: ${lock_status}); refusing concurrent modification"
    return 1
  fi
  OLLAMA_LOCK_HOLDER_PID="${holder_pid}"
  OLLAMA_LOCK_TMP_DIR="${tmp_dir}"
  return 0
}

release_ollama_caps_lock() {
  if [[ -n "${OLLAMA_LOCK_HOLDER_PID:-}" ]]; then
    kill "${OLLAMA_LOCK_HOLDER_PID}" 2>/dev/null || true
    wait "${OLLAMA_LOCK_HOLDER_PID}" 2>/dev/null || true
    OLLAMA_LOCK_HOLDER_PID=""
  fi
  if [[ -n "${OLLAMA_LOCK_TMP_DIR:-}" ]]; then
    rm -rf "${OLLAMA_LOCK_TMP_DIR}"
    OLLAMA_LOCK_TMP_DIR=""
  fi
}

configure_ollama_resource_caps() {
  if [[ "${WITH_LAUNCHD}" != true ]]; then
    log "Skipping Ollama LaunchAgent resource cap persistence (pass --with-launchd to manage LaunchAgents)"
    return 0
  fi

  local ollama_label="local.knowledge.ollama"
  local ollama_plist="${HOME}/Library/LaunchAgents/${ollama_label}.plist"
  if [[ ! -e "${ollama_plist}" && ! -L "${ollama_plist}" ]]; then
    log "Existing ${ollama_label} LaunchAgent plist absent (${ollama_plist}); skipping Ollama resource cap persistence"
    return 0
  fi

  if [[ "${DRY_RUN}" == true ]]; then
    _configure_ollama_resource_caps_locked "${ollama_label}" "${ollama_plist}"
    return $?
  fi

  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    warn "Python 3 interpreter unavailable; cannot inspect or update ${ollama_plist}"
    return 1
  fi

  if ! acquire_ollama_caps_lock "${ollama_label}" "${py_bin}"; then
    return 1
  fi
  local rc=0
  set +e
  _configure_ollama_resource_caps_locked "${ollama_label}" "${ollama_plist}"
  rc=$?
  set -e
  release_ollama_caps_lock
  return "${rc}"
}

_configure_ollama_resource_caps_locked() {
  local ollama_label="$1"
  local ollama_plist="$2"
  if [[ ! -e "${ollama_plist}" && ! -L "${ollama_plist}" ]]; then
    log "Existing ${ollama_label} LaunchAgent plist absent (${ollama_plist}); skipping Ollama resource cap persistence"
    return 0
  fi
  if [[ -L "${ollama_plist}" || ! -f "${ollama_plist}" || ! -r "${ollama_plist}" ]]; then
    warn "Refusing to update ${ollama_plist}: must be a readable regular file (not a symlink)"
    return 1
  fi
  if command -v plutil >/dev/null 2>&1; then
    if ! plutil -lint "${ollama_plist}" >/dev/null 2>&1; then
      warn "Refusing to update ${ollama_plist}: plutil -lint failed"
      return 1
    fi
  fi

  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    warn "Python 3 interpreter unavailable; cannot inspect or update ${ollama_plist}"
    return 1
  fi

  local tmp_plist=""
  tmp_plist="$(mktemp)"
  local py_res=""
  py_res="$("${py_bin}" -I - \
    "${ollama_plist}" \
    "${tmp_plist}" \
    "${DRY_RUN}" \
    "${OLLAMA_MAX_LOADED_MODELS_CAP}" \
    "${OLLAMA_KEEP_ALIVE_CAP}" \
    "${OLLAMA_NUM_PARALLEL_CAP}" <<'PY' 2>/dev/null || echo "INVALID:plist_update_failed"
import os, plistlib, sys
from urllib.parse import urlsplit

src_path, tmp_path, dry_run_s, cap_max_models, cap_keep_alive, cap_num_parallel = sys.argv[1:7]
dry_run = dry_run_s == "true"

try:
    with open(src_path, "rb") as fh:
        doc = plistlib.load(fh)
except Exception as exc:
    print(f"INVALID:plist_parse_error:{type(exc).__name__}")
    sys.exit(0)

if not isinstance(doc, dict):
    print("INVALID:plist_root_not_dict")
    sys.exit(0)

if doc.get("Label") != "local.knowledge.ollama":
    print("INVALID:unexpected_label")
    sys.exit(0)

if "Program" in doc:
    prog = doc["Program"]
    if (
        type(prog) is not str
        or not prog
        or prog != prog.strip()
        or any(ch in prog for ch in ("\n", "\r", "\x00"))
        or not os.path.isabs(prog)
    ):
        print("INVALID:invalid_program")
        sys.exit(0)
    exe = prog
else:
    prog_args = doc.get("ProgramArguments")
    if not isinstance(prog_args, list) or not prog_args or not all(type(x) is str for x in prog_args):
        print("INVALID:missing_program_arguments")
        sys.exit(0)
    exe = prog_args[0]
    if (
        not exe
        or exe != exe.strip()
        or any(ch in exe for ch in ("\n", "\r", "\x00"))
        or not os.path.isabs(exe)
    ):
        print("INVALID:invalid_program_arguments")
        sys.exit(0)

if os.path.basename(exe) != "ollama":
    print("INVALID:unexpected_executable_identity")
    sys.exit(0)
if not dry_run and not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
    print("INVALID:ollama_executable_missing_or_not_executable")
    sys.exit(0)

env_vars = doc.get("EnvironmentVariables")
if env_vars is None:
    env_vars = {}
elif not isinstance(env_vars, dict) or not all(type(k) is str and type(v) is str for k, v in env_vars.items()):
    print("INVALID:invalid_environment_variables")
    sys.exit(0)

raw_host = env_vars.get("OLLAMA_HOST", "127.0.0.1:11434").strip()
if not raw_host:
    raw_host = "127.0.0.1:11434"
if any(ch.isspace() for ch in raw_host):
    print("INVALID:invalid_ollama_host")
    sys.exit(0)
host_url = raw_host if "://" in raw_host else f"http://{raw_host}"
try:
    parsed = urlsplit(host_url)
    port = parsed.port if parsed.port is not None else 11434
except ValueError:
    print("INVALID:invalid_ollama_host")
    sys.exit(0)
host = (parsed.hostname or "").lower()
if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
    print("INVALID:invalid_ollama_host")
    sys.exit(0)
if host not in ("127.0.0.1", "localhost", "::1"):
    print("INVALID:non_loopback_ollama_host")
    sys.exit(0)
if port < 1 or port > 65535:
    print("INVALID:invalid_ollama_port")
    sys.exit(0)
ready_host = f"[{host}]" if ":" in host else host
ready_url = f"http://{ready_host}:{port}/api/tags"

desired = {
    "OLLAMA_MAX_LOADED_MODELS": cap_max_models,
    "OLLAMA_KEEP_ALIVE": cap_keep_alive,
    "OLLAMA_NUM_PARALLEL": cap_num_parallel,
}
if all(env_vars.get(k) == v for k, v in desired.items()):
    print(f"UNCHANGED:{ready_url}|{exe}")
    sys.exit(0)

if dry_run:
    print(f"DRY_RUN:{ready_url}|{exe}")
    sys.exit(0)

new_env = dict(env_vars)
new_env.update(desired)
new_doc = dict(doc)
new_doc["EnvironmentVariables"] = new_env
with open(tmp_path, "wb") as out_fh:
    plistlib.dump(new_doc, out_fh, fmt=plistlib.FMT_XML, sort_keys=True)
print(f"UPDATED:{ready_url}|{exe}")
PY
)"

  if [[ "${py_res}" == INVALID:* ]]; then
    rm -f "${tmp_plist}"
    warn "Refusing to update ${ollama_plist} (${py_res#INVALID:})"
    return 1
  fi

  local py_payload="${py_res#*:}"
  local ready_url="${py_payload%%|*}"
  local ollama_exe="${py_payload#*|}"

  local recovery_pending=false
  local pending_plist="${ollama_plist}"
  local pending_prog="${ollama_exe}"
  local pending_orig_url="${ready_url}"
  local pending_reason=""
  local marker_res=""
  marker_res="$(read_ollama_recovery_pending)"
  if [[ "${marker_res}" == CORRUPT:* ]]; then
    rm -f "${tmp_plist}"
    warn "Unreadable or corrupt Ollama recovery marker (${marker_res#CORRUPT:}); refusing to hide unresolved recovery state"
    return 1
  elif [[ "${marker_res}" == PENDING\|* ]]; then
    recovery_pending=true
    local rest="${marker_res#PENDING|}"
    pending_plist="${rest%%|*}"
    rest="${rest#*|}"
    pending_prog="${rest%%|*}"
    rest="${rest#*|}"
    pending_orig_url="${rest%%|*}"
    pending_reason="${rest#*|}"
  fi

  if [[ "${py_res}" == DRY_RUN:* ]]; then
    rm -f "${tmp_plist}"
    if [[ "${recovery_pending}" == true ]]; then
      printf '[dry-run] unresolved Ollama recovery pending (original_ready_url=%s; reason=%s)\n' \
        "${pending_orig_url}" "${pending_reason}"
      return 1
    fi
    printf '[dry-run] persist OLLAMA_MAX_LOADED_MODELS=%s OLLAMA_KEEP_ALIVE=%s OLLAMA_NUM_PARALLEL=%s in %s (preserving unrelated keys)\n' \
      "${OLLAMA_MAX_LOADED_MODELS_CAP}" "${OLLAMA_KEEP_ALIVE_CAP}" "${OLLAMA_NUM_PARALLEL_CAP}" "${ollama_plist}"
    return 0
  fi

  local uid_num=""
  uid_num="$(id -u)"
  local was_loaded=false
  local live_state="UNLOADED"
  local orig_plist="${ollama_plist}"
  local orig_prog="${ollama_exe}"
  local orig_ready_url="${ready_url}"
  local orig_pid="NO_PID"
  if [[ "${DRY_RUN}" != true ]] && command -v launchctl >/dev/null 2>&1; then
    local print_out=""
    local print_rc=0
    set +e
    print_out="$(launchctl print "gui/${uid_num}/${ollama_label}" 2>&1)"
    print_rc=$?
    set -e
    if [[ "${print_rc}" -eq 0 ]]; then
      local live_inspect=""
      live_inspect="$(printf '%s\n' "${print_out}" | "${py_bin}" -I -c '
import os, sys
from urllib.parse import urlsplit

want_plist, want_prog, cap_max_models, cap_keep_alive, cap_num_parallel = sys.argv[1:6]
lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
outer_depth = 1 if (lines and lines[0].endswith("= {")) else 0
depth = outer_depth
env_depth = None
loaded_path = None
loaded_prog = None
loaded_pid = None
found = {}
live_host = None
wanted = {
    "OLLAMA_MAX_LOADED_MODELS": cap_max_models,
    "OLLAMA_KEEP_ALIVE": cap_keep_alive,
    "OLLAMA_NUM_PARALLEL": cap_num_parallel,
}
for s in lines[outer_depth:]:
    if env_depth is not None:
        if s == "}":
            depth = max(0, depth - 1)
            if depth < env_depth:
                env_depth = None
            continue
        if depth == env_depth and "=>" in s:
            k, v = s.split("=>", 1)
            k = k.strip()
            v = v.strip()
            if k in wanted:
                found[k] = v
            elif k == "OLLAMA_HOST":
                live_host = v
            continue
        if s.endswith("{") and not s.endswith("{}"):
            depth += 1
        continue
    if s == "}":
        depth = max(0, depth - 1)
        continue
    if s.endswith("{") and not s.endswith("{}"):
        if depth == outer_depth and s == "environment = {":
            depth += 1
            env_depth = depth
        else:
            depth += 1
        continue
    if depth != outer_depth:
        continue
    if s.startswith("path = "):
        loaded_path = s[len("path = "):].strip()
    elif s.startswith("program = "):
        loaded_prog = s[len("program = "):].strip()
    elif s.startswith("pid = "):
        raw_pid = s[len("pid = "):].strip()
        if raw_pid.isdigit() and int(raw_pid) > 0:
            loaded_pid = raw_pid
if loaded_path and os.path.realpath(loaded_path) != os.path.realpath(want_plist):
    print("OTHER_HOME")
    sys.exit(0)
if loaded_prog and want_prog and os.path.realpath(loaded_prog) != os.path.realpath(want_prog):
    print("INVALID_IDENTITY")
    sys.exit(0)
if not loaded_path or not loaded_prog:
    print("UNESTABLISHED")
    sys.exit(0)
raw_host = (live_host or "127.0.0.1:11434").strip() or "127.0.0.1:11434"
if any(ch.isspace() for ch in raw_host):
    print("INVALID_LIVE_HOST")
    sys.exit(0)
host_url = raw_host if "://" in raw_host else f"http://{raw_host}"
try:
    parsed = urlsplit(host_url)
    port = parsed.port if parsed.port is not None else 11434
except ValueError:
    print("INVALID_LIVE_HOST")
    sys.exit(0)
host = (parsed.hostname or "").lower()
if (
    parsed.scheme != "http"
    or parsed.username is not None
    or parsed.password is not None
    or host not in ("127.0.0.1", "localhost", "::1")
    or port < 1
    or port > 65535
):
    print("INVALID_LIVE_HOST")
    sys.exit(0)
rhost = f"[{host}]" if ":" in host else host
orig_url = f"http://{rhost}:{port}/api/tags"
state = "MATCH" if all(found.get(k) == v for k, v in wanted.items()) else "MISMATCH"
print(f"{state}|{loaded_path}|{loaded_prog}|{orig_url}|{loaded_pid or '\''NO_PID'\''}")
' "${ollama_plist}" "${ollama_exe}" "${OLLAMA_MAX_LOADED_MODELS_CAP}" "${OLLAMA_KEEP_ALIVE_CAP}" "${OLLAMA_NUM_PARALLEL_CAP}" 2>/dev/null || echo "UNESTABLISHED")"
      case "${live_inspect}" in
        INVALID_IDENTITY)
          rm -f "${tmp_plist}"
          warn "Refusing to manage ${ollama_label}: loaded launchd service program identity does not match ${ollama_exe}"
          return 1
          ;;
        INVALID_LIVE_HOST)
          rm -f "${tmp_plist}"
          warn "Refusing to manage ${ollama_label}: loaded launchd service has invalid or non-loopback OLLAMA_HOST"
          return 1
          ;;
        UNESTABLISHED)
          rm -f "${tmp_plist}"
          warn "Refusing to manage ${ollama_label}: unable to establish current launchd service ownership"
          return 1
          ;;
        OTHER_HOME)
          live_state="OTHER_HOME"
          was_loaded=false
          ;;
        MATCH\|*|MISMATCH\|*)
          live_state="${live_inspect%%|*}"
          local lrest="${live_inspect#*|}"
          orig_plist="${lrest%%|*}"
          lrest="${lrest#*|}"
          orig_prog="${lrest%%|*}"
          lrest="${lrest#*|}"
          orig_ready_url="${lrest%%|*}"
          orig_pid="${lrest#*|}"
          was_loaded=true
          ;;
        *)
          rm -f "${tmp_plist}"
          warn "Refusing to manage ${ollama_label}: unexpected launchd inspection output"
          return 1
          ;;
      esac
    elif [[ "${print_rc}" -ne 113 ]] && ! grep -qi "Could not find service" <<< "${print_out}"; then
      rm -f "${tmp_plist}"
      warn "Refusing to manage ${ollama_label}: launchctl print failed with rc=${print_rc} (cannot establish ownership)"
      return 1
    fi
  fi

  local rollback_backup=""
  rollback_backup="$(mktemp)"
  cp -p "${ollama_plist}" "${rollback_backup}"

  local plist_updated=false
  if [[ "${py_res}" == UPDATED:* ]]; then
    if command -v plutil >/dev/null 2>&1; then
      if ! plutil -lint "${tmp_plist}" >/dev/null 2>&1; then
        rm -f "${tmp_plist}" "${rollback_backup}"
        warn "Refusing to install updated ${ollama_plist}: plutil -lint failed"
        return 1
      fi
    fi
    backup_if_diff "${tmp_plist}" "${ollama_plist}"
    mv "${tmp_plist}" "${ollama_plist}"
    plist_updated=true
    log "Persisted Ollama resource caps in ${ollama_plist} (OLLAMA_MAX_LOADED_MODELS=${OLLAMA_MAX_LOADED_MODELS_CAP}, OLLAMA_KEEP_ALIVE=${OLLAMA_KEEP_ALIVE_CAP}, OLLAMA_NUM_PARALLEL=${OLLAMA_NUM_PARALLEL_CAP}; unrelated keys preserved)"
  else
    rm -f "${tmp_plist}"
    log "Existing ${ollama_label} plist already persists OLLAMA_MAX_LOADED_MODELS=${OLLAMA_MAX_LOADED_MODELS_CAP}, OLLAMA_KEEP_ALIVE=${OLLAMA_KEEP_ALIVE_CAP}, OLLAMA_NUM_PARALLEL=${OLLAMA_NUM_PARALLEL_CAP}"
  fi

  if [[ "${DRY_RUN}" == true ]]; then
    rm -f "${rollback_backup}"
    return 0
  fi

  if [[ "${was_loaded}" != true ]]; then
    if [[ "${recovery_pending}" == true ]]; then
      if ! command -v launchctl >/dev/null 2>&1; then
        warn "Unresolved Ollama recovery pending (${pending_reason}), but launchctl is unavailable"
        rm -f "${rollback_backup}"
        return 1
      fi
      if [[ "${ready_url}" != "${pending_orig_url}" ]]; then
        if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
          cp -p "${rollback_backup}" "${ollama_plist}"
        fi
        warn "Unresolved Ollama recovery pending (${pending_reason}): persisted plist endpoint (${ready_url}) differs from original serving endpoint (${pending_orig_url}); refusing to bootstrap mismatched endpoint"
        rm -f "${rollback_backup}"
        return 1
      fi
      local pend_owner=""
      pend_owner="$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${pending_plist}" "${pending_prog}")"
      if [[ "${pend_owner}" != "ABSENT" ]]; then
        warn "Unresolved Ollama recovery pending (${pending_reason}): label ownership is ${pend_owner} (preserving existing registration)"
        rm -f "${rollback_backup}"
        return 1
      fi
      log "Attempting recovery of previously serving ${ollama_label} (${pending_reason})..."
      local pend_acquired_bootstrap=false
      local pend_acquired_owned=false
      local pend_acquired_pid=""
      local pend_bs_rc=0
      set +e
      launchctl bootstrap "gui/${uid_num}" "${ollama_plist}"
      pend_bs_rc=$?
      set -e
      if [[ "${pend_bs_rc}" -eq 0 ]]; then
        pend_acquired_bootstrap=true
        local pend_meta=""
        pend_meta="$(get_launchd_service_meta "${uid_num}" "${ollama_label}")"
        if [[ "${pend_meta}" == LOADED\|* ]]; then
          local pm_rest="${pend_meta#LOADED|}"
          pm_rest="${pm_rest#*|}"
          local pm_pid="${pm_rest#*|}"
          if [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${pending_plist}" "${pending_prog}" "${pm_pid}")" == "OWNED" ]]; then
            pend_acquired_owned=true
            pend_acquired_pid="${pm_pid}"
          fi
        fi
      fi
      local pend_probe_pid=""
      if [[ "${pend_acquired_pid}" != "" && "${pend_acquired_pid}" != "NO_PID" ]]; then
        pend_probe_pid="${pend_acquired_pid}"
      fi
      if [[ "${pend_acquired_bootstrap}" == true && "${pend_acquired_owned}" == true ]] && \
         probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${pending_orig_url}" "${pending_plist}" "${pending_prog}" "${pend_probe_pid}"; then
        clear_ollama_recovery_pending
        log "Restored and verified ${ollama_label} at ${pending_orig_url}; cleared pending recovery state"
        rm -f "${rollback_backup}"
        return 0
      fi
      if [[ "${pend_acquired_bootstrap}" == true && "${pend_acquired_owned}" == true ]] && \
         [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${pending_plist}" "${pending_prog}" "${pend_acquired_pid}")" == "OWNED" ]]; then
        launchctl bootout "gui/${uid_num}/${ollama_label}" 2>/dev/null || true
      fi
      write_ollama_recovery_pending "${pending_plist}" "${pending_prog}" "${pending_orig_url}" "${ready_url}" "recovery_retry_failed"
      warn "Unresolved Ollama recovery remains failed: ${ollama_label} could not be restored and verified at ${pending_orig_url}"
      rm -f "${rollback_backup}"
      return 1
    fi
    log "${ollama_label} was not loaded; preserving prior unloaded LaunchAgent state"
    rm -f "${rollback_backup}"
    return 0
  fi

  local need_reload=false
  if [[ "${plist_updated}" == true || "${live_state}" == "MISMATCH" ]]; then
    need_reload=true
  fi

  if [[ "${need_reload}" == true ]]; then
    local expected_clear_url="${orig_ready_url}"
    local expected_clear_plist="${orig_plist}"
    local expected_clear_prog="${orig_prog}"
    if [[ "${recovery_pending}" == true ]]; then
      expected_clear_url="${pending_orig_url}"
      expected_clear_plist="${pending_plist}"
      expected_clear_prog="${pending_prog}"
    fi
    if [[ "${orig_ready_url}" != "${ready_url}" || "${expected_clear_url}" != "${ready_url}" ]]; then
      if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
        cp -p "${rollback_backup}" "${ollama_plist}"
      fi
      warn "Refusing to reload ${ollama_label}: persisted plist endpoint (${ready_url}) differs from original serving endpoint (${expected_clear_url}); preserving live service at ${orig_ready_url} without bootout (original plist restored)"
      rm -f "${rollback_backup}"
      return 1
    fi

    local pre_owner=""
    pre_owner="$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${orig_plist}" "${orig_prog}" "${orig_pid}")"
    if [[ "${pre_owner}" == "OWNED" ]]; then
      log "Reloading ${ollama_label} LaunchAgent to apply persisted Ollama resource caps..."
      launchctl bootout "gui/${uid_num}/${ollama_label}" 2>/dev/null || true
      if [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${orig_plist}" "${orig_prog}" "${orig_pid}")" == "OWNED" ]]; then
        launchctl bootout "gui/${uid_num}" "${ollama_plist}" 2>/dev/null || true
      fi
    elif [[ "${pre_owner}" != "ABSENT" ]]; then
      if [[ "${pre_owner}" != "CONCURRENT_OWNER" && -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
        cp -p "${rollback_backup}" "${ollama_plist}"
      fi
      warn "Refusing to unload ${ollama_label} before reload: current label ownership is ${pre_owner} (preserving existing registration without bootout)"
      rm -f "${rollback_backup}"
      return 1
    fi

    local acquired_bootstrap=false
    local acquired_owned=false
    local acquired_pid=""
    local bs_rc=0
    set +e
    launchctl bootstrap "gui/${uid_num}" "${ollama_plist}"
    bs_rc=$?
    set -e
    if [[ "${bs_rc}" -eq 0 ]]; then
      acquired_bootstrap=true
      local acq_meta=""
      acq_meta="$(get_launchd_service_meta "${uid_num}" "${ollama_label}")"
      if [[ "${acq_meta}" == LOADED\|* ]]; then
        local am_rest="${acq_meta#LOADED|}"
        am_rest="${am_rest#*|}"
        local am_pid="${am_rest#*|}"
        if [[ "${am_pid}" == "NO_PID" ]]; then
          sleep "${OLLAMA_READY_INTERVAL:-0.2}"
          acq_meta="$(get_launchd_service_meta "${uid_num}" "${ollama_label}")"
          if [[ "${acq_meta}" == LOADED\|* ]]; then
            am_rest="${acq_meta#LOADED|}"
            am_rest="${am_rest#*|}"
            am_pid="${am_rest#*|}"
          fi
        fi
        if [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${ollama_plist}" "${ollama_exe}" "${am_pid}")" == "OWNED" ]]; then
          acquired_owned=true
          acquired_pid="${am_pid}"
        fi
      fi
    fi

    local probe_pid=""
    if [[ "${acquired_pid}" != "" && "${acquired_pid}" != "NO_PID" ]]; then
      probe_pid="${acquired_pid}"
    fi
    if [[ "${acquired_bootstrap}" == true && "${acquired_owned}" == true ]] && \
       probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${expected_clear_url}" "${expected_clear_plist}" "${expected_clear_prog}" "${probe_pid}"; then
      clear_ollama_recovery_pending
      log "Reloaded and verified ${ollama_label} at ${expected_clear_url}"
    else
      warn "Failed to reload/verify ${ollama_label} at ${expected_clear_url}; reconciling original plist and service state..."
      local rb_verify_url="${orig_ready_url}"
      local rb_verify_plist="${orig_plist}"
      local rb_verify_prog="${orig_prog}"
      if [[ "${recovery_pending}" == true ]]; then
        rb_verify_url="${pending_orig_url}"
        rb_verify_plist="${pending_plist}"
        rb_verify_prog="${pending_prog}"
      fi

      if [[ "${acquired_bootstrap}" == true && "${acquired_owned}" == true ]]; then
        local rb_owner=""
        rb_owner="$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${ollama_plist}" "${ollama_exe}" "${acquired_pid}")"
        if [[ "${rb_owner}" == "OWNED" ]]; then
          launchctl bootout "gui/${uid_num}/${ollama_label}" 2>/dev/null || true
          if [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${ollama_plist}" "${ollama_exe}" "${acquired_pid}")" == "OWNED" ]]; then
            launchctl bootout "gui/${uid_num}" "${ollama_plist}" 2>/dev/null || true
          fi
        elif [[ "${rb_owner}" == "CONCURRENT_OWNER" ]]; then
          if probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${rb_verify_url}" "${rb_verify_plist}" "${rb_verify_prog}"; then
            warn "Recovery skipped for ${ollama_label} after reload failure: preserving concurrent same-plist registration verified ready at ${rb_verify_url} without bootout"
          else
            write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_blocked_by_CONCURRENT_OWNER"
            warn "Recovery aborted for ${ollama_label} after reload failure: current label ownership is CONCURRENT_OWNER (preserving existing registration without bootout)"
          fi
          rm -f "${rollback_backup}"
          return 1
        elif [[ "${rb_owner}" != "ABSENT" ]]; then
          if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
            cp -p "${rollback_backup}" "${ollama_plist}"
          fi
          write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_blocked_by_${rb_owner}"
          warn "Recovery aborted for ${ollama_label} after reload failure: current label ownership is ${rb_owner} (preserving existing registration without bootout; original plist restored at ${ollama_plist})"
          rm -f "${rollback_backup}"
          return 1
        fi
      else
        local rb_unacq_owner=""
        rb_unacq_owner="$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${orig_plist}" "${orig_prog}")"
        if [[ "${rb_unacq_owner}" == "OWNED" ]]; then
          if probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${rb_verify_url}" "${rb_verify_plist}" "${rb_verify_prog}"; then
            warn "Recovery skipped for ${ollama_label} after unacquired reload failure: preserving concurrent same-plist registration verified ready at ${rb_verify_url} without bootout"
          else
            write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_blocked_by_CONCURRENT_OWNER"
            warn "Recovery aborted for ${ollama_label} after unacquired reload failure: current label ownership is CONCURRENT_OWNER (preserving existing registration without bootout)"
          fi
          rm -f "${rollback_backup}"
          return 1
        elif [[ "${rb_unacq_owner}" != "ABSENT" ]]; then
          if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
            cp -p "${rollback_backup}" "${ollama_plist}"
          fi
          write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_blocked_by_${rb_unacq_owner}"
          warn "Recovery aborted for ${ollama_label} after reload failure: current label ownership is ${rb_unacq_owner} (preserving existing registration without bootout; original plist restored at ${ollama_plist})"
          rm -f "${rollback_backup}"
          return 1
        fi
      fi

      local rb_pre_boot=""
      rb_pre_boot="$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${orig_plist}" "${orig_prog}")"
      if [[ "${rb_pre_boot}" == "OWNED" ]]; then
        if probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${rb_verify_url}" "${rb_verify_plist}" "${rb_verify_prog}"; then
          warn "Recovery skipped for ${ollama_label} before rollback bootstrap: preserving concurrent same-plist registration verified ready at ${rb_verify_url} without bootout"
        else
          write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_pre_bootstrap_CONCURRENT_OWNER"
          warn "Recovery aborted for ${ollama_label} before rollback bootstrap: current label ownership is CONCURRENT_OWNER (preserving existing registration without bootout)"
        fi
        rm -f "${rollback_backup}"
        return 1
      elif [[ "${rb_pre_boot}" != "ABSENT" ]]; then
        if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
          cp -p "${rollback_backup}" "${ollama_plist}"
        fi
        write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_pre_bootstrap_${rb_pre_boot}"
        warn "Recovery aborted for ${ollama_label} before rollback bootstrap: label ownership is ${rb_pre_boot} (preserving existing registration; original plist restored at ${ollama_plist})"
        rm -f "${rollback_backup}"
        return 1
      fi

      if [[ -f "${rollback_backup}" ]] && ! cmp -s "${rollback_backup}" "${ollama_plist}"; then
        cp -p "${rollback_backup}" "${ollama_plist}"
      fi
      local rb_bs_rc=0
      set +e
      launchctl bootstrap "gui/${uid_num}" "${ollama_plist}"
      rb_bs_rc=$?
      set -e
      local rb_probe_pid=""
      if [[ "${rb_bs_rc}" -eq 0 ]]; then
        local rb_meta=""
        rb_meta="$(get_launchd_service_meta "${uid_num}" "${ollama_label}")"
        if [[ "${rb_meta}" == LOADED\|* ]]; then
          local rbm_rest="${rb_meta#LOADED|}"
          rbm_rest="${rbm_rest#*|}"
          local rbm_pid="${rbm_rest#*|}"
          if [[ "${rbm_pid}" != "" && "${rbm_pid}" != "NO_PID" ]]; then
            rb_probe_pid="${rbm_pid}"
          fi
        fi
      fi
      if [[ "${rb_bs_rc}" -eq 0 ]] && \
         probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${rb_verify_url}" "${rb_verify_plist}" "${rb_verify_prog}" "${rb_probe_pid}"; then
        clear_ollama_recovery_pending
        warn "Recovered ${ollama_label} after reload failure: original plist restored and service verified registered with matching identity and HTTP 200 at ${rb_verify_url}"
      elif [[ "${rb_bs_rc}" -ne 0 ]] && \
           [[ "$(check_launchd_service_ownership "${uid_num}" "${ollama_label}" "${orig_plist}" "${orig_prog}")" == "OWNED" ]] && \
           probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${rb_verify_url}" "${rb_verify_plist}" "${rb_verify_prog}"; then
        warn "Recovery skipped for ${ollama_label} after unacquired rollback bootstrap: preserving concurrent same-plist registration verified ready at ${rb_verify_url} without bootout"
      else
        write_ollama_recovery_pending "${rb_verify_plist}" "${rb_verify_prog}" "${rb_verify_url}" "${ready_url}" "rollback_verification_failed"
        warn "Recovery failed for ${ollama_label} after reload failure: original plist restored at ${ollama_plist}, but service failed registration, identity, or readiness verification at ${rb_verify_url}"
      fi
      rm -f "${rollback_backup}"
      return 1
    fi
  elif [[ "${recovery_pending}" == true ]]; then
    if probe_loopback_http_ready "${uid_num}" "${ollama_label}" "${pending_orig_url}" "${pending_plist}" "${pending_prog}"; then
      clear_ollama_recovery_pending
      log "Verified previously failed ${ollama_label} at ${pending_orig_url}; cleared pending recovery state"
    else
      warn "Unresolved Ollama recovery remains failed: ${ollama_label} did not verify ready with matching registered listener at ${pending_orig_url}"
      rm -f "${rollback_backup}"
      return 1
    fi
  fi

  rm -f "${rollback_backup}"
  return 0
}

install_uv_tools_and_research() {
  # Note: codebase-memory-mcp is installed authoritatively via mise GitHub backend
  # (CODEBASE_MEMORY_MISE_SPEC); the 16 KB PyPI `uv tool` downloader
  # shim is documented only as a secondary alternative (ADR-0003 / UPSTREAM_MAP.toml).
  log "Installing pinned isolated uv tools (zensical, skillevaluator)..."
  run_cmd uv tool install --python 3.13 --force "zensical==0.1.5"
  run_cmd uv tool install --python 3.13 --force "skillevaluator[tier2,tier3]==1.3.1"

  if [[ "${SKIP_UV_SYNC}" == true ]]; then
    log "Skipping repo uv sync (--skip-uv-sync; existing environment preserved)"
    return 0
  fi

  local sync_research="${WITH_RESEARCH}"
  if [[ "${sync_research}" != true && -x "${ROOT_DIR}/.venv/bin/python" ]]; then
    if "${ROOT_DIR}/.venv/bin/python" -c 'import mlflow, marimo' >/dev/null 2>&1; then
      log "Detected existing research group packages in .venv; preserving --group research during uv sync..."
      sync_research=true
    fi
  fi

  if [[ "${sync_research}" == true ]]; then
    log "Syncing pure-OSI research + dev Python environment (uv sync --locked --group research --group dev)..."
    if [[ "${DRY_RUN}" == true ]]; then
      printf '[dry-run] (cd %s && uv sync --locked --group research --group dev)\n' "${ROOT_DIR}"
    else
      (cd "${ROOT_DIR}" && uv sync --locked --group research --group dev)
    fi
  else
    log "Syncing minimal dev verification Python environment (uv sync --locked --group dev)..."
    if [[ "${DRY_RUN}" == true ]]; then
      printf '[dry-run] (cd %s && uv sync --locked --group dev)\n' "${ROOT_DIR}"
    else
      (cd "${ROOT_DIR}" && uv sync --locked --group dev)
    fi
  fi
}

install_xerj_arm64() {
  local xerj_bin="${HOME}/.local/bin/xerj"
  local xerj_ver_out=""
  if [[ -x "${xerj_bin}" ]] \
    && xerj_ver_out="$("${xerj_bin}" --version 2>/dev/null </dev/null)" \
    && grep -Fxq "${XERJ_VERSION_LINE}" <<< "${xerj_ver_out}"; then
    log "xerj ${XERJ_TAG} already installed at ${xerj_bin} (exact version verified)"
    return 0
  fi

  log "Downloading and verifying xerj ${XERJ_TAG} (aarch64-apple-darwin)..."
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] curl %s && verify sha256=%s && verify --version==%s && extract -> %s\n' \
      "${XERJ_RELEASE_URL}" "${XERJ_SHA256}" "${XERJ_VERSION_LINE}" "${xerj_bin}"
    return 0
  fi

  (
    tmpdir="$(mktemp -d)"
    trap 'rm -rf "${tmpdir}"' EXIT
    curl -fsSL -o "${tmpdir}/${XERJ_TARBALL}" "${XERJ_RELEASE_URL}"
    printf '%s  %s\n' "${XERJ_SHA256}" "${tmpdir}/${XERJ_TARBALL}" | shasum -a 256 -c -
    tar -xzf "${tmpdir}/${XERJ_TARBALL}" -C "${tmpdir}"
    extracted="$(find "${tmpdir}" -maxdepth 3 -type f -name xerj | head -n 1)"
    [[ -n "${extracted}" ]] || die "xerj binary missing from release archive ${XERJ_TARBALL}"
    chmod 755 "${extracted}"
    extracted_ver_out=""
    if ! extracted_ver_out="$("${extracted}" --version 2>/dev/null </dev/null)" \
      || ! grep -Fxq "${XERJ_VERSION_LINE}" <<< "${extracted_ver_out}"; then
      die "Extracted xerj binary failed exact version check (expected '${XERJ_VERSION_LINE}')"
    fi
    install -m 755 "${extracted}" "${xerj_bin}"
  )
  log "Installed verified xerj: $("${xerj_bin}" --version)"
}

install_bifrost_transport() (
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] verify SHA-256 %s and install %s -> %s/bifrost-http\n' "${BIFROST_SHA256}" "${BIFROST_URL}" "${BIFROST_DIR}"
    return
  fi
  local dest="${BIFROST_DIR}/bifrost-http" staged
  mkdir -p "${BIFROST_DIR}" || return 1
  if [[ -x "${dest}" ]] && printf '%s  %s\n' "${BIFROST_SHA256}" "${dest}" | shasum -a 256 -c - >/dev/null 2>&1; then
    return
  fi
  staged="$(mktemp "${BIFROST_DIR}/.download.XXXXXX")" || return 1
  trap 'rm -f "${staged}"' EXIT
  curl -fsSL -o "${staged}" "${BIFROST_URL}" || return 1
  printf '%s  %s\n' "${BIFROST_SHA256}" "${staged}" | shasum -a 256 -c - || return 1
  chmod 755 "${staged}" && mv -f "${staged}" "${dest}"
)

# v2.7.0 needs a local pricing datasheet even to start offline. Cache both upstream
# data files during provisioning; the service only reads their file:// locations.
install_bifrost_catalog() (
  local name="$1" url="$2" staged py_bin
  local dest="${BIFROST_DIR}/${name}.json"
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] cache Bifrost catalog %s -> %s\n' "${url}" "${dest}"
    return
  fi
  py_bin="$(resolve_python_bin)" || return 1
  local validate='import json, sys; d = json.load(open(sys.argv[1])); sys.exit(not isinstance(d, dict) or not d)'
  if [[ -s "${dest}" ]] && "${py_bin}" -I -c "${validate}" "${dest}" >/dev/null 2>&1; then return; fi
  staged="$(mktemp "${BIFROST_DIR}/.catalog.XXXXXX")" || return 1
  trap 'rm -f "${staged}"' EXIT
  curl -fsSL -o "${staged}" "${url}" || return 1
  "${py_bin}" -I -c "${validate}" "${staged}" || return 1
  mv -f "${staged}" "${dest}"
)

configure_bifrost() (
  umask 077
  run_cmd mkdir -p "${BIFROST_DIR}" "${HOME}/.config/bifrost" || return 1
  run_cmd install -m 755 "${SCRIPT_DIR}/launch_bifrost.py" "${BIFROST_DIR}/launch_bifrost.py" || return 1
  if [[ "${DRY_RUN}" != true ]]; then
    printf '%s\n' "${BIFROST_SHA256}" > "${BIFROST_DIR}/bifrost-http.sha256" || return 1
  fi
  run_cmd "${BIFROST_DIR}/launch_bifrost.py" --configure
)

install_launchagent() {
  local tpl="$1"
  local base_name plist_dst label
  base_name="$(basename "${tpl}" .template)"
  plist_dst="${HOME}/Library/LaunchAgents/${base_name}"
  label="${base_name%.plist}"

  if ! render_template "${tpl}" "${plist_dst}" true; then
    warn "Failed to render LaunchAgent plist ${plist_dst}"
    return 1
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    warn "Python 3 interpreter unavailable to inspect LaunchAgent ${label} (${plist_dst})"
    return 1
  fi
  local is_disabled="false"
  if "${py_bin}" -I - "${tpl}" <<'PY' >/dev/null 2>&1
import plistlib, sys
with open(sys.argv[1], "rb") as fh:
    doc = plistlib.load(fh)
sys.exit(0 if isinstance(doc, dict) and doc.get("Disabled") is True else 1)
PY
  then
    is_disabled="true"
  fi
  if [[ "${DRY_RUN}" == true ]]; then
    if [[ "${is_disabled}" == true ]]; then
      printf '[dry-run] plutil -lint %s (disabled before launch; skipping launchctl bootstrap for %s)\n' "${plist_dst}" "${label}"
    else
      printf '[dry-run] plutil -lint %s && launchctl bootstrap gui/%s %s\n' "${plist_dst}" "$(id -u)" "${plist_dst}"
    fi
    return 0
  fi
  if command -v plutil >/dev/null 2>&1; then
    if ! plutil -lint "${plist_dst}" >/dev/null; then
      warn "Refusing to bootstrap ${label}: plutil -lint failed for ${plist_dst}"
      return 1
    fi
  fi
  local uid_num
  uid_num="$(id -u)"
  if [[ "${is_disabled}" == true ]]; then
    if command -v launchctl >/dev/null 2>&1; then
      launchctl bootout "gui/${uid_num}/${label}" 2>/dev/null || true
    fi
    log "Staged disabled LaunchAgent ${label} at ${plist_dst} (disabled before launch; skipping launchctl bootstrap)"
    return 0
  fi
  local prog_bin
  prog_bin="$("${py_bin}" -I - "${plist_dst}" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as fh:
    doc = plistlib.load(fh)
args = doc.get("ProgramArguments") or []
print(args[0] if args else "")
PY
)" || {
    warn "Failed to inspect ProgramArguments for ${label} (${plist_dst})"
    return 1
  }
  if [[ -z "${prog_bin}" || ! -x "${prog_bin}" ]]; then
    warn "Refusing to bootstrap ${label}: executable missing or not +x (${prog_bin:-<empty>}); run mise reshim or install runtime first"
    return 1
  fi
  launchctl bootout "gui/${uid_num}/${label}" 2>/dev/null || true
  if ! launchctl bootstrap "gui/${uid_num}" "${plist_dst}"; then
    warn "Failed to bootstrap LaunchAgent ${label} via launchctl"
    return 1
  fi
  log "Loaded LaunchAgent ${label}"
}

inspect_xerj_native_service() {
  local native_plist="${HOME}/Library/LaunchAgents/org.xerj.node.plist"
  local uid_num=""
  uid_num="$(id -u)"
  local native_loaded=false
  if command -v launchctl >/dev/null 2>&1; then
    if launchctl print "gui/${uid_num}/org.xerj.node" >/dev/null 2>&1; then
      native_loaded=true
    fi
  fi

  if [[ -e "${native_plist}" || -L "${native_plist}" ]]; then
    if [[ ! -f "${native_plist}" || ! -r "${native_plist}" ]]; then
      printf 'INVALID:org.xerj.node.plist is not a readable regular file (%s)' "${native_plist}"
      return 0
    fi
    if command -v plutil >/dev/null 2>&1; then
      if ! plutil -lint "${native_plist}" >/dev/null 2>&1; then
        printf 'INVALID:plutil -lint failed for %s' "${native_plist}"
        return 0
      fi
    fi
    local py_bin=""
    py_bin="$(resolve_python_bin || true)"
    if [[ -z "${py_bin}" ]]; then
      printf 'INVALID:python3 unavailable to validate %s' "${native_plist}"
      return 0
    fi
    local inspect_out=""
    inspect_out="$("${py_bin}" -I - "${native_plist}" "${DRY_RUN}" <<'PY' 2>/dev/null || echo "INVALID:plist_inspection_failed"
import os, plistlib, sys

dry_run = sys.argv[2] == "true"
try:
    with open(sys.argv[1], "rb") as fh:
        doc = plistlib.load(fh)
except Exception as exc:
    print(f"INVALID:plist_parse_error:{type(exc).__name__}")
    sys.exit(0)
if not isinstance(doc, dict):
    print("INVALID:plist_root_not_dict")
    sys.exit(0)
label = doc.get("Label")
if label != "org.xerj.node":
    print(f"INVALID:unexpected_label:{label!r}")
    sys.exit(0)
# Apple launchd.plist(5): Program takes precedence over ProgramArguments[0], and launchd
# executes the exact raw absolute path string without trimming leading/trailing whitespace.
if "Program" in doc:
    prog = doc["Program"]
    if (
        type(prog) is not str
        or not prog
        or prog != prog.strip()
        or "\n" in prog
        or "\r" in prog
        or "\x00" in prog
        or not prog.startswith("/")
        or not os.path.isabs(prog)
    ):
        print("INVALID:invalid_program")
        sys.exit(0)
    exe = prog
    if "ProgramArguments" in doc:
        prog_args = doc["ProgramArguments"]
        if not isinstance(prog_args, list) or not all(type(x) is str for x in prog_args):
            print("INVALID:invalid_program_arguments")
            sys.exit(0)
else:
    prog_args = doc.get("ProgramArguments")
    if (
        not isinstance(prog_args, list)
        or not prog_args
        or not all(type(x) is str for x in prog_args)
    ):
        print("INVALID:missing_program_arguments")
        sys.exit(0)
    exe = prog_args[0]
    if (
        not exe
        or exe != exe.strip()
        or "\n" in exe
        or "\r" in exe
        or "\x00" in exe
        or not exe.startswith("/")
        or not os.path.isabs(exe)
    ):
        print("INVALID:empty_relative_or_whitespace_executable")
        sys.exit(0)
if not dry_run and not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
    print(f"INVALID:native executable missing or not +x ({exe})")
    sys.exit(0)
print("OK")
PY
)"
    if [[ "${inspect_out}" != "OK" ]]; then
      printf '%s' "${inspect_out:-INVALID:plist_inspection_failed}"
      return 0
    fi
    if [[ "${native_loaded}" == true ]]; then
      printf 'LOADED'
    else
      printf 'UNLOADED_VALID_PLIST'
    fi
    return 0
  fi

  if [[ "${native_loaded}" == true ]]; then
    printf 'LOADED'
    return 0
  fi
  printf 'ABSENT'
}

resolve_native_xerj_ready_url() {
  local native_plist="${HOME}/Library/LaunchAgents/org.xerj.node.plist"
  if [[ ! -f "${native_plist}" ]]; then
    printf 'OK:http://127.0.0.1:9200/health/ready'
    return 0
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'INVALID:python3_unavailable'
    return 1
  fi
  local out=""
  out="$("${py_bin}" -I - "${native_plist}" <<'PY' 2>/dev/null || echo "INVALID:plist_parse_error"
import plistlib, sys

try:
    with open(sys.argv[1], "rb") as fh:
        doc = plistlib.load(fh)
except Exception:
    print("INVALID:plist_parse_error")
    sys.exit(0)

if not isinstance(doc, dict):
    print("INVALID:plist_root_not_dict")
    sys.exit(0)

# Strictly validate EnvironmentVariables if present: must be dict[str, str].
env_vars = {}
if "EnvironmentVariables" in doc:
    raw_env = doc["EnvironmentVariables"]
    if not isinstance(raw_env, dict):
        print("INVALID:invalid_environment_variables_type")
        sys.exit(0)
    for k, v in raw_env.items():
        if type(k) is not str or type(v) is not str:
            print("INVALID:invalid_env_entry_type")
            sys.exit(0)
    env_vars = raw_env

prog_args = []
if "ProgramArguments" in doc:
    raw_args = doc["ProgramArguments"]
    if not isinstance(raw_args, list) or not all(type(x) is str for x in raw_args):
        print("INVALID:invalid_program_arguments")
        sys.exit(0)
    prog_args = raw_args

# Pinned xerj v1.0.0-rc.105 defaults: IPv4 loopback 127.0.0.1, port 9200, HTTP.
# Real rc.105 listener options:
#   Env: XERJ_BIND_ADDRESS (bare IP literal only), XERJ_CONFIG, XERJ_AUTO_PORT (XERJ_PORT ignored)
#   CLI: -b/--bind <IP_LITERAL>, --port <PORT>, -c/--config <PATH>, --auto-port, --no-auto-port
# Installed global MCP clients connect strictly to IPv4 http://127.0.0.1:9200.
bind_addr = "127.0.0.1"
cli_port = None
auto_port = False

# 1. Environment variables honored by pinned xerj v1.0.0-rc.105.
if "XERJ_CONFIG" in env_vars and env_vars["XERJ_CONFIG"].strip():
    print("INVALID:config_override_unproven")
    sys.exit(0)
if "XERJ_AUTO_PORT" in env_vars:
    ap_val = env_vars["XERJ_AUTO_PORT"].strip().lower()
    if ap_val in ("1", "true", "yes"):
        auto_port = True
if "XERJ_BIND_ADDRESS" in env_vars:
    bind_addr = env_vars["XERJ_BIND_ADDRESS"]

# 2. CLI arguments honored by pinned xerj v1.0.0-rc.105 (override env vars).
args = prog_args[1:] if len(prog_args) > 1 else []
i = 0
while i < len(args):
    arg = args[i]
    if arg == "--":
        break
    if arg in ("-c", "--config") or arg.startswith("--config=") or arg.startswith("-c="):
        print("INVALID:config_override_unproven")
        sys.exit(0)
    if arg.startswith("-c") and len(arg) > 2 and not arg.startswith("--"):
        print("INVALID:config_override_unproven")
        sys.exit(0)
    if arg == "--auto-port":
        auto_port = True
        i += 1
        continue
    if arg == "--no-auto-port":
        auto_port = False
        i += 1
        continue
    if arg in ("-b", "--bind"):
        if i + 1 >= len(args):
            print("INVALID:dangling_bind_flag")
            sys.exit(0)
        val = args[i + 1]
        if not val.strip() or val.startswith("-"):
            print("INVALID:dangling_bind_flag")
            sys.exit(0)
        bind_addr = val
        i += 2
        continue
    if arg.startswith("--bind=") or arg.startswith("-b="):
        val = arg.split("=", 1)[1]
        if not val.strip() or val.startswith("-"):
            print("INVALID:dangling_bind_flag")
            sys.exit(0)
        bind_addr = val
        i += 1
        continue
    if arg.startswith("-b") and len(arg) > 2 and not arg.startswith("--"):
        bind_addr = arg[2:]
        i += 1
        continue
    if arg == "--port":
        if i + 1 >= len(args):
            print("INVALID:dangling_port_flag")
            sys.exit(0)
        val = args[i + 1]
        if not val or val.startswith("-") or not val.isascii() or not val.isdigit():
            print("INVALID:invalid_port")
            sys.exit(0)
        cli_port = int(val)
        i += 2
        continue
    if arg.startswith("--port="):
        val = arg.split("=", 1)[1]
        if not val or val.startswith("-") or not val.isascii() or not val.isdigit():
            print("INVALID:invalid_port")
            sys.exit(0)
        cli_port = int(val)
        i += 1
        continue
    i += 1

port = cli_port if cli_port is not None else 9200

if auto_port:
    print("INVALID:auto_port_ambiguous")
    sys.exit(0)

# Pinned xerj v1.0.0-rc.105 requires a bare IP literal for -b/XERJ_BIND_ADDRESS (rejects
# hostnames like "localhost" and host:port forms like "127.0.0.1:9200"), and global MCP
# clients connect strictly over IPv4 to http://127.0.0.1:9200 (not IPv6 ::1).
if not bind_addr or any(ch.isspace() for ch in bind_addr):
    print("INVALID:invalid_bind_addr")
    sys.exit(0)
if bind_addr in ("::1", "[::1]") or bind_addr.startswith("[::1]:"):
    print("INVALID:ipv6_loopback_incompatible_with_ipv4_mcp_client")
    sys.exit(0)
if (
    "://" in bind_addr
    or "/" in bind_addr
    or "?" in bind_addr
    or "#" in bind_addr
    or ":" in bind_addr
):
    print("INVALID:invalid_bind_addr_must_be_bare_ipv4_loopback")
    sys.exit(0)
if bind_addr != "127.0.0.1":
    print("INVALID:non_ipv4_loopback_host")
    sys.exit(0)
if port < 1 or port > 65535:
    print("INVALID:invalid_port")
    sys.exit(0)
if port != 9200:
    print("INVALID:port_mismatch_with_mcp_client")
    sys.exit(0)

print("OK:http://127.0.0.1:9200/health/ready")
PY
)"
  if [[ "${out}" == OK:* ]]; then
    printf '%s' "${out}"
    return 0
  fi
  printf '%s' "${out:-INVALID:listener_parse_failed}"
  return 1
}

validate_fallback_rollback_plist() {
  local fallback_plist="$1"
  if [[ ! -f "${fallback_plist}" || ! -r "${fallback_plist}" ]]; then
    printf 'INVALID:rollback_plist_missing_or_unreadable'
    return 1
  fi
  if command -v plutil >/dev/null 2>&1; then
    if ! plutil -lint "${fallback_plist}" >/dev/null 2>&1; then
      printf 'INVALID:rollback_plist_plutil_failed'
      return 1
    fi
  fi
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'INVALID:python3_unavailable'
    return 1
  fi
  local check_out=""
  check_out="$("${py_bin}" -I - "${fallback_plist}" <<'PY' 2>/dev/null || echo "INVALID:rollback_plist_parse_failed"
import os, plistlib, sys

try:
    with open(sys.argv[1], "rb") as fh:
        doc = plistlib.load(fh)
except Exception:
    print("INVALID:rollback_plist_parse_error")
    sys.exit(0)

if not isinstance(doc, dict):
    print("INVALID:rollback_plist_root_not_dict")
    sys.exit(0)
if doc.get("Label") != "org.xerj.local":
    print("INVALID:rollback_plist_unexpected_label")
    sys.exit(0)

# Apple launchd.plist(5) precedence: Program takes precedence over ProgramArguments[0], and
# launchd executes the exact unmodified absolute path string without trimming whitespace.
if "Program" in doc:
    prog = doc["Program"]
    if (
        type(prog) is not str
        or not prog
        or prog != prog.strip()
        or "\n" in prog
        or "\r" in prog
        or "\x00" in prog
        or not prog.startswith("/")
        or not os.path.isabs(prog)
    ):
        print("INVALID:rollback_plist_invalid_program")
        sys.exit(0)
    exe = prog
    if "ProgramArguments" in doc:
        prog_args = doc["ProgramArguments"]
        if not isinstance(prog_args, list) or not all(type(x) is str for x in prog_args):
            print("INVALID:rollback_plist_invalid_program_arguments")
            sys.exit(0)
else:
    prog_args = doc.get("ProgramArguments")
    if (
        not isinstance(prog_args, list)
        or not prog_args
        or not all(type(x) is str for x in prog_args)
    ):
        print("INVALID:rollback_plist_missing_program_arguments")
        sys.exit(0)
    exe = prog_args[0]
    if (
        not exe
        or exe != exe.strip()
        or "\n" in exe
        or "\r" in exe
        or "\x00" in exe
        or not exe.startswith("/")
        or not os.path.isabs(exe)
    ):
        print("INVALID:rollback_plist_unusable_executable")
        sys.exit(0)

if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
    print("INVALID:rollback_plist_unusable_executable")
    sys.exit(0)
print("OK")
PY
)"
  if [[ "${check_out}" == "OK" ]]; then
    printf 'OK'
    return 0
  fi
  printf '%s' "${check_out:-INVALID:rollback_plist_validation_failed}"
  return 1
}

probe_xerj_job_ready() {
  local uid_num="$1"
  local label="$2"
  local ready_url="$3"
  if ! command -v curl >/dev/null 2>&1; then
    warn "curl unavailable; cannot verify ${label} readiness"
    return 1
  fi
  local max_attempts="${XERJ_READY_RETRIES:-5}"
  local sleep_secs="${XERJ_READY_INTERVAL:-0.2}"
  local attempt=1
  while [[ "${attempt}" -le "${max_attempts}" ]]; do
    if ! launchctl print "gui/${uid_num}/${label}" >/dev/null 2>&1; then
      return 1
    fi
    local http_code="000"
    local curl_rc=0
    set +e
    http_code="$(curl -sS --noproxy '*' --max-time 2 -o /dev/null -w '%{http_code}' "${ready_url}" 2>/dev/null)"
    curl_rc=$?
    set -e
    if [[ "${curl_rc}" -eq 0 && "${http_code}" == "200" ]]; then
      return 0
    fi
    if [[ "${attempt}" -lt "${max_attempts}" ]]; then
      sleep "${sleep_secs}"
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

retire_xerj_fallback_plist_only() {
  local fallback_label="org.xerj.local"
  local fallback_plist="${HOME}/Library/LaunchAgents/${fallback_label}.plist"
  if [[ -e "${fallback_plist}" || -L "${fallback_plist}" ]]; then
    local retired_dir="${HOME}/.local/state/mac-sota/retired-launchagents"
    local ts=""
    ts="$(date +%Y%m%d%H%M%S)"
    mkdir -p "${retired_dir}"
    mv "${fallback_plist}" "${retired_dir}/${fallback_label}.plist.retired.${ts}"
    log "Retired fallback LaunchAgent plist ${fallback_plist} -> ${retired_dir}/${fallback_label}.plist.retired.${ts}"
  fi
}

transition_to_native_xerj() {
  local mode="$1" # "bootstrap" (unloaded valid native plist) or "already_loaded" (native job already loaded)
  local native_label="org.xerj.node"
  local native_plist="${HOME}/Library/LaunchAgents/${native_label}.plist"
  local fallback_label="org.xerj.local"
  local fallback_plist="${HOME}/Library/LaunchAgents/${fallback_label}.plist"
  local fallback_ready_url="http://127.0.0.1:9200/health/ready"
  local uid_num=""
  uid_num="$(id -u)"

  local fallback_loaded=false
  if command -v launchctl >/dev/null 2>&1; then
    if launchctl print "gui/${uid_num}/${fallback_label}" >/dev/null 2>&1; then
      fallback_loaded=true
    fi
  fi
  local fallback_exists=false
  if [[ -e "${fallback_plist}" || -L "${fallback_plist}" ]]; then
    fallback_exists=true
  fi

  if [[ "${mode}" == "already_loaded" && "${fallback_loaded}" != true && "${fallback_exists}" != true ]]; then
    return 0
  fi

  if [[ "${DRY_RUN}" == true ]]; then
    if [[ "${mode}" == "bootstrap" ]]; then
      printf '[dry-run] launchctl bootstrap gui/%s %s && verify %s ready\n' "${uid_num}" "${native_plist}" "${native_label}"
      if [[ "${fallback_loaded}" == true || "${fallback_exists}" == true ]]; then
        printf '[dry-run] retire %s (%s) only after %s is loaded and ready\n' "${fallback_label}" "${fallback_plist}" "${native_label}"
      fi
    else
      printf '[dry-run] verify %s ready && launchctl bootout gui/%s/%s && retire %s\n' "${native_label}" "${uid_num}" "${fallback_label}" "${fallback_plist}"
    fi
    return 0
  fi

  if ! command -v launchctl >/dev/null 2>&1; then
    warn "launchctl unavailable; cannot transition to native ${native_label}"
    return 1
  fi

  # Precheck 1 (BEFORE any bootout): parse native plist strictly for rc.105 loopback :9200 endpoint.
  local native_url_res=""
  if ! native_url_res="$(resolve_native_xerj_ready_url)"; then
    warn "Native XERJ plist (${native_plist}) listener rejected (${native_url_res#INVALID:}); refusing to stop or retire active fallback ${fallback_label}"
    return 1
  fi
  local native_ready_url="${native_url_res#OK:}"

  # Precheck 2 (BEFORE any bootout): ensure a readable, valid rollback plist exists for loaded fallback.
  if [[ "${fallback_loaded}" == true ]]; then
    local rb_status=""
    if ! rb_status="$(validate_fallback_rollback_plist "${fallback_plist}")"; then
      warn "Refusing to stop loaded fallback LaunchAgent ${fallback_label}: readable valid rollback plist unavailable (${rb_status}); leaving ${fallback_label} running"
      return 1
    fi
  fi

  # Pause active fallback while keeping fallback_plist intact on disk until native is verified ready.
  local fallback_was_paused=false
  if [[ "${fallback_loaded}" == true ]]; then
    launchctl bootout "gui/${uid_num}/${fallback_label}" 2>/dev/null || true
    if [[ -f "${fallback_plist}" ]] && launchctl print "gui/${uid_num}/${fallback_label}" >/dev/null 2>&1; then
      launchctl bootout "gui/${uid_num}" "${fallback_plist}" 2>/dev/null || true
    fi
    if launchctl print "gui/${uid_num}/${fallback_label}" >/dev/null 2>&1; then
      warn "Failed to pause active fallback LaunchAgent ${fallback_label} before verifying native ${native_label}"
      return 1
    fi
    fallback_was_paused=true
  fi

  local native_ok=false
  local native_bootstrapped_by_us=false
  if [[ "${mode}" == "bootstrap" ]]; then
    if launchctl bootstrap "gui/${uid_num}" "${native_plist}" 2>/dev/null; then
      native_bootstrapped_by_us=true
      if probe_xerj_job_ready "${uid_num}" "${native_label}" "${native_ready_url}"; then
        native_ok=true
      fi
    fi
  else
    if probe_xerj_job_ready "${uid_num}" "${native_label}" "${native_ready_url}"; then
      native_ok=true
    fi
  fi

  if [[ "${native_ok}" != true ]]; then
    warn "Native XERJ LaunchAgent ${native_label} failed readiness verification at ${native_ready_url}"
    # Unload unready native ONLY when THIS invocation successfully bootstrapped it OR when we
    # paused an active fallback that must be restored on port 9200; never kill an already-loaded
    # or concurrently-registered native job when fallback was merely dormant on disk.
    local should_bootout_native=false
    if [[ "${native_bootstrapped_by_us}" == true || "${fallback_was_paused}" == true ]]; then
      should_bootout_native=true
    fi
    if [[ "${should_bootout_native}" == true ]]; then
      if launchctl print "gui/${uid_num}/${native_label}" >/dev/null 2>&1; then
        launchctl bootout "gui/${uid_num}/${native_label}" 2>/dev/null || true
        if [[ -f "${native_plist}" ]] && launchctl print "gui/${uid_num}/${native_label}" >/dev/null 2>&1; then
          launchctl bootout "gui/${uid_num}" "${native_plist}" 2>/dev/null || true
        fi
        if launchctl print "gui/${uid_num}/${native_label}" >/dev/null 2>&1; then
          warn "Failed to unload unready native LaunchAgent ${native_label} before rollback"
        fi
      fi
    else
      warn "Leaving native LaunchAgent ${native_label} untouched (not bootstrapped by this invocation and fallback ${fallback_label} was not paused); dormant fallback plist was not retired"
    fi
    if [[ "${fallback_was_paused}" == true ]]; then
      if launchctl bootstrap "gui/${uid_num}" "${fallback_plist}" 2>/dev/null && probe_xerj_job_ready "${uid_num}" "${fallback_label}" "${fallback_ready_url}"; then
        warn "Restored working fallback LaunchAgent ${fallback_label} (${fallback_plist}) verified HTTP 200 at ${fallback_ready_url} after native ${native_label} failed"
      else
        warn "Rollback verification failed for fallback LaunchAgent ${fallback_label} (${fallback_plist}): fallback did not verify HTTP 200 at ${fallback_ready_url}"
      fi
    fi
    return 1
  fi

  retire_xerj_fallback_plist_only
  if [[ "${mode}" == "bootstrap" ]]; then
    log "Bootstrapped and verified native LaunchAgent ${native_label} at ${native_ready_url}; retired fallback ${fallback_label}"
  else
    log "Verified already-loaded native LaunchAgent ${native_label} at ${native_ready_url}; retired fallback ${fallback_label}"
  fi
}

# Complete the gateway cutover before mise rewrites its global config or reshims.
# Otherwise a failed upgrade would leave the old job with no working executable.
migrate_legacy_gateway() {
  BIFROST_MIGRATED=false
  if [[ "${DRY_RUN}" == true ]]; then return; fi
  local base="${HOME}/.local/share/mise" file present=false
  # Only detect retired LaunchAgent/3.8.54 gateway artifacts; an admitted on-demand
  # API-key-only ~/.local/share/mise/shims/omniroute shim without org.omniroute.local.plist
  # or retired npm-omniroute/3.8.54 is allowed under ADR-0004 (2026-12-14 Owner Directive).
  for file in "${HOME}/Library/LaunchAgents/org.omniroute.local.plist" \
    "${base}/installs/npm-omniroute/3.8.54"; do
    if [[ -e "${file}" || -L "${file}" ]]; then present=true; fi
  done
  if [[ "${present}" == false ]]; then
    if [[ "${WITH_LAUNCHD}" != true ]] || ! launchctl print "gui/$(id -u)/org.omniroute.local" >/dev/null 2>&1; then return 0; fi
  fi
  [[ "${WITH_LAUNCHD}" == true ]] || die "Legacy gateway detected; re-run with --with-launchd to perform the verified cutover"
  (
    local stage
    stage="$(mktemp -d)"
    trap 'rm -rf "${stage}"' EXIT
    render_template "${LAUNCHD_DIR}/org.bifrost.local.plist.template" "${stage}/replacement.plist" true
    /usr/bin/python3 -I "${SCRIPT_DIR}/migrate_omniroute.py" "${stage}/replacement.plist"
  )
  BIFROST_MIGRATED=true
}

install_launchagents() {
  if [[ "${WITH_LAUNCHD}" != true ]]; then
    log "Skipping LaunchAgent installation (pass --with-launchd to install loopback LaunchAgents: org.bifrost.local + org.xerj.local fallback when native org.xerj.node is absent)"
    return 0
  fi
  local failed=0
  # Preserve verified upstream native org.xerj.node on its configured loopback listener whenever
  # loaded (verifying readiness before retiring any fallback org.xerj.local), or bootstrap and
  # verify readiness of a valid unloaded org.xerj.node.plist before retiring any fallback
  # (prechecking rollback plist and restoring org.xerj.local if native fails); fail loudly on a
  # malformed or unusable org.xerj.node.plist; bootstrap org.xerj.local only when org.xerj.node is absent.
  log "Installing loopback-only LaunchAgents (preserving verified native org.xerj.node if present; org.bifrost.local)..."
  local native_status=""
  native_status="$(inspect_xerj_native_service)"
  case "${native_status}" in
    LOADED)
      log "Detected verified upstream native XERJ LaunchAgent (org.xerj.node); preserving it on 127.0.0.1:9200 and skipping competing org.xerj.local bootstrap"
      if ! transition_to_native_xerj "already_loaded"; then
        failed=$((failed + 1))
      fi
      ;;
    UNLOADED_VALID_PLIST)
      log "Detected verified upstream native XERJ LaunchAgent (org.xerj.node); bootstrapping and verifying readiness before retiring any org.xerj.local fallback"
      if ! transition_to_native_xerj "bootstrap"; then
        failed=$((failed + 1))
      fi
      ;;
    ABSENT)
      if ! install_launchagent "${LAUNCHD_DIR}/org.xerj.local.plist.template"; then
        failed=$((failed + 1))
      fi
      ;;
    INVALID:*)
      warn "Native XERJ LaunchAgent plist is malformed or unusable (${native_status#INVALID:}); fix or remove ${HOME}/Library/LaunchAgents/org.xerj.node.plist and re-run"
      failed=$((failed + 1))
      ;;
    *)
      warn "Unexpected native XERJ LaunchAgent inspection status: ${native_status}"
      failed=$((failed + 1))
      ;;
  esac
  if [[ "${BIFROST_MIGRATED:-false}" != true ]] && ! install_launchagent "${LAUNCHD_DIR}/org.bifrost.local.plist.template"; then
    failed=$((failed + 1))
  fi
  if [[ "${failed}" -ne 0 ]]; then
    warn "${failed} LaunchAgent(s) could not be validated or bootstrapped; inspect errors above and re-run"
    return 1
  fi
}

setup_fnox_age() {
  local age_key="${HOME}/.config/fnox/age.txt"
  local fnox_cfg="${HOME}/.config/fnox/config.toml"

  if [[ ! -f "${age_key}" ]]; then
    log "Generating local macOS age key at ${age_key} (chmod 600)..."
    if [[ "${DRY_RUN}" == true ]]; then
      printf '[dry-run] age-keygen -o %s && chmod 600 %s\n' "${age_key}" "${age_key}"
    else
      age-keygen -o "${age_key}" >/dev/null
      chmod 600 "${age_key}"
    fi
  fi

  if [[ ! -f "${fnox_cfg}" ]]; then
    if [[ "${DRY_RUN}" == true ]]; then
      printf '[dry-run] render %s -> %s with local age public recipient\n' "${CORE_DIR}/fnox.toml.template" "${fnox_cfg}"
    else
      local recipient
      recipient="$(age-keygen -y "${age_key}")"
      render_template "${CORE_DIR}/fnox.toml.template" "${fnox_cfg}" true "${recipient}"
      chmod 600 "${fnox_cfg}"
    fi
  else
    log "Preserving existing ${fnox_cfg}"
  fi
}

resolve_python_bin() {
  local cand=""
  for cand in \
    "${PYTHON_BIN:-}" \
    "$(command -v python3 2>/dev/null || true)" \
    "${ROOT_DIR}/.venv/bin/python3" \
    /opt/homebrew/bin/python3 \
    /usr/bin/python3; do
    if [[ -n "${cand}" && -x "${cand}" ]] && "${cand}" -I -c '' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  return 1
}

resolve_python_toml_bin() {
  local cand=""
  for cand in \
    "${PYTHON_BIN:-}" \
    "${HOME}/.local/share/mise/shims/python3" \
    "${ROOT_DIR}/.venv/bin/python3" \
    "${ROOT_DIR}/.venv/bin/python" \
    "$(command -v python3 2>/dev/null || true)" \
    /opt/homebrew/bin/python3 \
    /usr/bin/python3; do
    if [[ -n "${cand}" && -x "${cand}" ]] && "${cand}" -c '
import sys
sys.path = [p for p in sys.path if p != ""]
try:
    import tomllib
except ImportError:
    import tomli
' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  return 1
}

mise_tool_matches_version() {
  local tool_spec="$1"
  local bin_name="$2"
  local want_ver="$3"
  local path_bin="${4:-}"
  local py_bin=""
  local ls_json=""
  local resolved_bin=""
  local shims_dir="${HOME}/.local/share/mise/shims"
  command -v mise >/dev/null 2>&1 || return 1
  py_bin="$(resolve_python_bin)" || return 1
  # Query global mise state from $HOME so local project mise.toml overrides or alternate
  # Node-provided binaries cannot mask a missing or stale global npm: tool pin.
  ls_json="$(cd "${HOME}" && mise ls --global --json "${tool_spec}" 2>/dev/null </dev/null)" || return 1
  resolved_bin="$(cd "${HOME}" && mise which "${bin_name}" 2>/dev/null </dev/null | head -n 1)" || return 1
  [[ -n "${ls_json}" && -n "${resolved_bin}" ]] || return 1

  "${py_bin}" -I - "${ls_json}" "${resolved_bin}" "${want_ver}" "${bin_name}" "${shims_dir}" "${path_bin}" <<'PY' >/dev/null 2>&1
import json, os, pathlib, sys

raw_json, resolved_bin, want_ver, bin_name, shims_dir, path_bin = sys.argv[1:7]
entries = json.loads(raw_json)
if isinstance(entries, dict):
    flat = []
    for val in entries.values():
        if isinstance(val, list):
            flat.extend(val)
    entries = flat
if not isinstance(entries, list):
    sys.exit(1)

res_real = os.path.realpath(resolved_bin)
if not (os.path.isfile(res_real) and os.access(res_real, os.X_OK)):
    sys.exit(1)

matched_installs = []
for entry in entries:
    if not isinstance(entry, dict):
        continue
    if entry.get("installed") is not True:
        continue
    if str(entry.get("version", "")).strip() != want_ver:
        continue
    install_path = str(entry.get("install_path", "")).strip()
    if not install_path:
        continue
    inst_real = os.path.realpath(install_path)
    try:
        pathlib.Path(res_real).relative_to(inst_real)
    except ValueError:
        continue
    if pathlib.Path(res_real).name == bin_name or pathlib.Path(resolved_bin).name == bin_name:
        matched_installs.append(inst_real)

if not matched_installs:
    sys.exit(1)

if not path_bin:
    sys.exit(0)

if not (os.path.isfile(path_bin) and os.access(path_bin, os.X_OK)):
    sys.exit(1)

shims_real = os.path.realpath(shims_dir)
if (
    os.path.realpath(os.path.dirname(path_bin)) == shims_real
    and os.path.basename(path_bin) == bin_name
):
    sys.exit(0)

path_real = os.path.realpath(path_bin)
for inst_real in matched_installs:
    try:
        pathlib.Path(path_real).relative_to(inst_real)
    except ValueError:
        continue
    if pathlib.Path(path_real).name == bin_name or pathlib.Path(path_bin).name == bin_name:
        sys.exit(0)

sys.exit(1)
PY
}

verify_or_evict_shadowed_npm_tool() {
  local tool_spec="$1"
  local pkg_name="$2"
  local bin_name="$3"
  local want_ver="$4"
  local shims_dir="${HOME}/.local/share/mise/shims"
  local caller_path="${INITIAL_PATH:-${PATH}}"
  local post_path="${PATH}"
  if [[ ":${post_path}:" != *":${shims_dir}:"* ]]; then
    post_path="${shims_dir}:${post_path}"
  fi

  local py_bin=""
  py_bin="$(resolve_python_bin 2>/dev/null || true)"

  if [[ "${DRY_RUN}" == true ]]; then
    local dry_shadow=""
    dry_shadow="$(cd "${HOME}" && mise which "${bin_name}" 2>/dev/null </dev/null | head -n 1 || true)"
    if [[ -n "${dry_shadow}" && "${dry_shadow}" == *"/installs/node/"* ]]; then
      printf '[dry-run] evict conflicting global Node npm package %s shadowing %s@%s (%s) && mise reshim\n' \
        "${pkg_name}" "${tool_spec}" "${want_ver}" "${dry_shadow}"
      return 0
    fi
    local dry_path_bin=""
    dry_path_bin="$(PATH="${caller_path}" type -P "${bin_name}" 2>/dev/null || true)"
    if [[ -n "${dry_path_bin}" && "$(dirname "${dry_path_bin}")" != "${shims_dir}" ]]; then
      if ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}" "${dry_path_bin}"; then
        local dry_npm=""
        local dry_prefix=""
        if [[ -x "$(dirname "${dry_path_bin}")/npm" ]]; then
          dry_npm="$(dirname "${dry_path_bin}")/npm"
          dry_prefix="$("${dry_npm}" prefix -g 2>/dev/null </dev/null | head -n 1 || true)"
        fi
        if [[ -n "${dry_npm}" && -n "${dry_prefix}" && -n "${py_bin}" ]] && "${py_bin}" -I - "${dry_path_bin}" "${dry_prefix}" "${pkg_name}" <<'PY' >/dev/null 2>&1
import json, os, pathlib, sys
shadow_bin, npm_prefix, pkg_name = sys.argv[1:4]
if not (npm_prefix and os.path.isdir(npm_prefix)):
    sys.exit(1)
if os.path.realpath(os.path.dirname(shadow_bin)) != os.path.realpath(os.path.join(npm_prefix, "bin")):
    sys.exit(1)
pkg_root = os.path.join(npm_prefix, "lib", "node_modules", pkg_name)
pkg_json = os.path.join(pkg_root, "package.json")
if not (os.path.isdir(pkg_root) and os.path.isfile(pkg_json)):
    sys.exit(1)
with open(pkg_json, encoding="utf-8") as fh:
    data = json.load(fh)
if not isinstance(data, dict) or str(data.get("name", "")).strip() != pkg_name:
    sys.exit(1)
pathlib.Path(os.path.realpath(shadow_bin)).relative_to(os.path.realpath(pkg_root))
PY
        then
          printf '[dry-run] evict conflicting global Node npm package %s shadowing %s@%s (%s) && mise reshim\n' \
            "${pkg_name}" "${tool_spec}" "${want_ver}" "${dry_path_bin}"
        else
          warn "Dry-run detected shadowing PATH binary ${dry_path_bin} for ${tool_spec}@${want_ver}; remove it before running live install"
        fi
      fi
    fi
    return 0
  fi

  hash -r 2>/dev/null || true

  local evict_target=""
  local evict_npm=""
  local evict_prefix=""
  local evict_source=""
  for evict_source in mise caller post; do
    evict_target=""
    evict_npm=""
    if [[ "${evict_source}" == "mise" ]]; then
      if ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}"; then
        evict_target="$(cd "${HOME}" && mise which "${bin_name}" 2>/dev/null </dev/null | head -n 1 || true)"
        if [[ -n "${evict_target}" ]]; then
          if [[ -x "$(dirname "${evict_target}")/npm" ]]; then
            evict_npm="$(dirname "${evict_target}")/npm"
          elif command -v npm >/dev/null 2>&1; then
            evict_npm="$(command -v npm)"
          fi
        fi
      fi
    elif [[ "${evict_source}" == "caller" ]]; then
      evict_target="$(PATH="${caller_path}" type -P "${bin_name}" 2>/dev/null || true)"
      if [[ -n "${evict_target}" ]] && ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}" "${evict_target}"; then
        if [[ -x "$(dirname "${evict_target}")/npm" ]]; then
          evict_npm="$(dirname "${evict_target}")/npm"
        fi
      fi
    else
      evict_target="$(PATH="${post_path}" type -P "${bin_name}" 2>/dev/null || true)"
      if [[ -n "${evict_target}" ]] && ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}" "${evict_target}"; then
        if [[ -x "$(dirname "${evict_target}")/npm" ]]; then
          evict_npm="$(dirname "${evict_target}")/npm"
        fi
      fi
    fi

    if [[ -n "${evict_target}" && -n "${evict_npm}" ]]; then
      [[ -n "${py_bin}" ]] || die "Python 3 interpreter missing; refusing to run ${evict_npm} uninstall -g ${pkg_name} without verifying prefix ownership of ${evict_target}"
      evict_prefix="$("${evict_npm}" prefix -g 2>/dev/null </dev/null | head -n 1 || true)"
      if ! "${py_bin}" -I - "${evict_target}" "${evict_prefix}" "${pkg_name}" <<'PY' >/dev/null 2>&1
import json, os, pathlib, sys
shadow_bin, npm_prefix, pkg_name = sys.argv[1:4]
if not (npm_prefix and os.path.isdir(npm_prefix)):
    sys.exit(1)
if os.path.realpath(os.path.dirname(shadow_bin)) != os.path.realpath(os.path.join(npm_prefix, "bin")):
    sys.exit(1)
pkg_root = os.path.join(npm_prefix, "lib", "node_modules", pkg_name)
pkg_json = os.path.join(pkg_root, "package.json")
if not (os.path.isdir(pkg_root) and os.path.isfile(pkg_json)):
    sys.exit(1)
with open(pkg_json, encoding="utf-8") as fh:
    data = json.load(fh)
if not isinstance(data, dict) or str(data.get("name", "")).strip() != pkg_name:
    sys.exit(1)
pathlib.Path(os.path.realpath(shadow_bin)).relative_to(os.path.realpath(pkg_root))
PY
      then
        die "Refusing to run ${evict_npm} uninstall -g ${pkg_name} for shadowing binary ${evict_target}: npm global prefix (${evict_prefix:-<unresolved>}) bin dir or package ownership does not match ${evict_target}; effective ${bin_name} still does not resolve to pinned ${tool_spec}@${want_ver}; remove ${evict_target} manually or run the owning prefix's npm uninstall -g ${pkg_name} && mise use -g \"${tool_spec}@${want_ver}\" && mise reshim"
      fi
      warn "Detected shadowing binary ${evict_target} for ${tool_spec}@${want_ver} (verified npm prefix=${evict_prefix}); evicting global npm package ${pkg_name} via ${evict_npm}..."
      "${evict_npm}" uninstall -g "${pkg_name}" >/dev/null 2>&1 </dev/null || true
      mise reshim
      hash -r 2>/dev/null || true
    fi
  done

  if ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}"; then
    local after_bin=""
    after_bin="$(cd "${HOME}" && mise which "${bin_name}" 2>/dev/null </dev/null | head -n 1 || true)"
    die "Effective ${bin_name} (${after_bin:-<unresolved>}) still does not resolve to pinned ${tool_spec}@${want_ver}; remove conflicting global binary and run: npm uninstall -g ${pkg_name} && mise use -g \"${tool_spec}@${want_ver}\" && mise reshim"
  fi

  local caller_bin=""
  caller_bin="$(PATH="${caller_path}" type -P "${bin_name}" 2>/dev/null || true)"
  if [[ -n "${caller_bin}" ]] && ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}" "${caller_bin}"; then
    die "Unqualified ${bin_name} in caller PATH resolves to shadowing binary ${caller_bin} instead of pinned ${tool_spec}@${want_ver}; remove ${caller_bin} (or adjust PATH so ${shims_dir} precedes it) and re-run"
  fi

  local post_bin=""
  post_bin="$(PATH="${post_path}" type -P "${bin_name}" 2>/dev/null || true)"
  if [[ -z "${post_bin}" ]] || ! mise_tool_matches_version "${tool_spec}" "${bin_name}" "${want_ver}" "${post_bin}"; then
    die "Post-apply unqualified ${bin_name} (${post_bin:-<unresolved>}) does not resolve to pinned ${tool_spec}@${want_ver}; verify ${shims_dir}/${bin_name} via: mise use -g \"${tool_spec}@${want_ver}\" && mise reshim"
  fi

  if [[ ":${PATH}:" != *":${shims_dir}:"* && -d "${shims_dir}" ]]; then
    export PATH="${shims_dir}:${PATH}"
  fi
}

install_runtimes() {
  if [[ "${SKIP_RUNTIMES}" == true ]]; then
    log "Skipping npm/CLI runtime installs (--skip-runtimes)"
    return 0
  fi
  if ! command -v agy >/dev/null 2>&1; then
    if [[ "${WITH_AGY_CLI}" == true ]]; then
      log "Installing first-party Antigravity CLI (agy, explicit --with-agy-cli opt-in)..."
      if [[ "${DRY_RUN}" == true ]]; then
        printf '[dry-run] curl -fsSL https://antigravity.google/cli/install.sh | bash\n'
      else
        curl -fsSL https://antigravity.google/cli/install.sh | bash
      fi
    else
      log "Skipping first-party proprietary Antigravity CLI (pass --with-agy-cli to opt in per UPSTREAM_MAP.toml)."
    fi
  fi
  log "Installing pinned native Pi runtime (aqua:earendil-works/pi@1.7.0), and Promptfoo eval CLI (npm:promptfoo@0.127.0)..."
  if ! command -v pi >/dev/null 2>&1; then
    run_cmd mise use -g "aqua:earendil-works/pi@1.7.0"
  fi
  if ! mise_tool_matches_version "npm:promptfoo" "promptfoo" "0.127.0"; then
    run_cmd mise use -g "npm:promptfoo@0.127.0"
  fi
  run_cmd mise reshim
  verify_or_evict_shadowed_npm_tool "npm:promptfoo" "promptfoo" "promptfoo" "0.127.0"
}

resolve_managed_write_target() {
  local dst="$1"
  local py_bin=""
  py_bin="$(resolve_python_bin || true)"
  if [[ -z "${py_bin}" ]]; then
    printf 'ERR:python_unavailable\n'
    return 0
  fi
  "${py_bin}" -I - "${dst}" <<'PY'
import os, stat, sys

dst = sys.argv[1]
try:
    lst = os.lstat(dst)
except FileNotFoundError:
    print("ABSENT")
    sys.exit(0)
except OSError as exc:
    print(f"REFUSE:lstat_error:{type(exc).__name__}")
    sys.exit(0)

if stat.S_ISREG(lst.st_mode):
    print("REGULAR\t" + dst)
    sys.exit(0)

if stat.S_ISLNK(lst.st_mode):
    try:
        st = os.stat(dst)
    except FileNotFoundError:
        print("REFUSE:dangling_symlink")
        sys.exit(0)
    except OSError as exc:
        print(f"REFUSE:unresolvable_symlink:{type(exc).__name__}")
        sys.exit(0)
    if not stat.S_ISREG(st.st_mode):
        print("REFUSE:symlink_target_not_regular_file")
        sys.exit(0)
    real_target = os.path.realpath(dst)
    try:
        real_st = os.lstat(real_target)
    except OSError as exc:
        print(f"REFUSE:realpath_error:{type(exc).__name__}")
        sys.exit(0)
    if not stat.S_ISREG(real_st.st_mode):
        print("REFUSE:symlink_target_not_regular_file")
        sys.exit(0)
    euid = os.geteuid()
    if lst.st_uid != euid or real_st.st_uid != euid:
        print("REFUSE:symlink_target_not_user_owned")
        sys.exit(0)
    if real_st.st_nlink > 1:
        print("REFUSE:symlink_target_hardlinked")
        sys.exit(0)
    print("SYMLINK\t" + real_target)
    sys.exit(0)

print("REFUSE:not_a_regular_file")
PY
}

migrate_managed_codebase_memory_paths() {
  local old_cmd="${HOME}/.local/bin/codebase-memory-mcp"
  local new_cmd="${HOME}/.local/share/mise/shims/codebase-memory-mcp"
  local codex_dst="${HOME}/.codex/config.toml"
  local opencode_dst="${HOME}/.config/opencode/opencode.json"
  local tab=$'\t'

  if [[ -e "${codex_dst}" || -L "${codex_dst}" ]]; then
    local codex_target_spec=""
    codex_target_spec="$(resolve_managed_write_target "${codex_dst}")"
    local codex_target_kind="${codex_target_spec%%"${tab}"*}"
    local codex_write_dst="${codex_target_spec#*"${tab}"}"
    if [[ "${codex_target_kind}" != "REGULAR" && "${codex_target_kind}" != "SYMLINK" ]]; then
      die "Refusing to inspect/migrate ${codex_dst} (${codex_target_spec}); preserving existing path untouched"
    fi
    local py_toml=""
    py_toml="$(resolve_python_toml_bin || true)"
    if [[ -z "${py_toml}" ]]; then
      die "Python TOML parser unavailable; cannot inspect/migrate ${codex_dst}"
    fi
    local codex_res=""
    codex_res="$("${py_toml}" - "${codex_write_dst}" "${old_cmd}" "${new_cmd}" "${DRY_RUN}" <<'PY'
import copy, json, os, pathlib, re, stat, sys, tempfile

sys.path = [p for p in sys.path if p != ""]
try:
    import tomllib
except ImportError:
    import tomli as tomllib

src_path, old_cmd, new_cmd, dry_run = sys.argv[1:5]
src_stat = os.stat(src_path)
src_mode = stat.S_IMODE(src_stat.st_mode)
raw = pathlib.Path(src_path).read_text(encoding="utf-8")
try:
    doc = tomllib.loads(raw)
except Exception as exc:
    print(f"ERR:invalid_toml:{type(exc).__name__}")
    sys.exit(0)

mcp_servers = doc.get("mcp_servers")
if not isinstance(mcp_servers, dict):
    print("UNCHANGED")
    sys.exit(0)

targets = []
for srv in ("codebase-memory", "codebase-memory-mcp"):
    entry = mcp_servers.get(srv)
    if isinstance(entry, dict) and entry.get("command") == old_cmd:
        targets.append(srv)

if not targets:
    print("UNCHANGED")
    sys.exit(0)

expected_doc = copy.deepcopy(doc)
for srv in targets:
    expected_doc["mcp_servers"][srv]["command"] = new_cmd

new_toml_str = json.dumps(new_cmd)
section_re = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
cmd_line_re = re.compile(
    r"^(\s*command\s*=\s*)(\"(?:[^\"\\]|\\.)*\"|\x27[^\x27]*\x27)(\s*(?:#.*)?)$"
)
inline_srv_re = re.compile(
    r"^(\s*(?:codebase-memory(?:-mcp)?|\"codebase-memory(?:-mcp)?\"|\x27codebase-memory(?:-mcp)?\x27)\s*=\s*\{)(.*)(\}\s*(?:#.*)?)$"
)
inline_cmd_re = re.compile(
    r"(\bcommand\s*=\s*)(\"(?:[^\"\\]|\\.)*\"|\x27[^\x27]*\x27)"
)


def parse_section_parts(header_body):
    try:
        parsed = tomllib.loads(f"[{header_body}]\n")
    except Exception:
        return ()
    parts = []
    cur = parsed
    while isinstance(cur, dict) and len(cur) == 1:
        k, v = next(iter(cur.items()))
        parts.append(k)
        cur = v
    return tuple(parts)


out_lines = []
current_section = ()
replaced = [0]
for line in raw.splitlines(keepends=True):
    nl = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
    body = line[:-len(nl)] if nl else line
    msec = section_re.match(body)
    if msec:
        current_section = parse_section_parts(msec.group(1))
        out_lines.append(line)
        continue
    if len(current_section) == 2 and current_section[0] == "mcp_servers" and current_section[1] in targets:
        mcmd = cmd_line_re.match(body)
        if mcmd:
            try:
                parsed_val = tomllib.loads(f"command = {mcmd.group(2)}\n").get("command")
            except Exception:
                parsed_val = None
            if parsed_val == old_cmd:
                out_lines.append(f"{mcmd.group(1)}{new_toml_str}{mcmd.group(3)}{nl}")
                replaced[0] += 1
                continue
    elif current_section == ("mcp_servers",):
        minl = inline_srv_re.match(body)
        if minl:
            inner = minl.group(2)

            def _repl_inline(match):
                try:
                    pv = tomllib.loads(f"command = {match.group(2)}\n").get("command")
                except Exception:
                    pv = None
                if pv == old_cmd:
                    replaced[0] += 1
                    return f"{match.group(1)}{new_toml_str}"
                return match.group(0)

            new_inner = inline_cmd_re.sub(_repl_inline, inner)
            if new_inner != inner:
                out_lines.append(f"{minl.group(1)}{new_inner}{minl.group(3)}{nl}")
                continue
    out_lines.append(line)

new_raw = "".join(out_lines)
try:
    verified_doc = tomllib.loads(new_raw)
except Exception as exc:
    print(f"ERR:rewritten_toml_invalid:{type(exc).__name__}")
    sys.exit(0)

if replaced[0] == 0 or verified_doc != expected_doc:
    print("ERR:codex_migration_verification_failed")
    sys.exit(0)

parent_dir = os.path.dirname(src_path) or "."
if not os.access(src_path, os.W_OK) or not os.access(parent_dir, os.W_OK):
    print("ERR:target_not_writable")
    sys.exit(0)

if dry_run == "true":
    print("DRY_MIGRATE")
    sys.exit(0)

with tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    dir=parent_dir,
    prefix=".config.toml.mig.",
    delete=False,
) as tf:
    tf.write(new_raw)
    tmp_path = tf.name
os.chmod(tmp_path, src_mode)
try:
    os.chown(tmp_path, -1, src_stat.st_gid)
except OSError:
    pass
print("MIGRATED\t" + tmp_path)
PY
)" || codex_res="ERR:python_failed"
    if [[ "${codex_res}" == "DRY_MIGRATE" ]]; then
      printf '[dry-run] migrate codebase-memory command in %s: %s -> %s\n' "${codex_dst}" "${old_cmd}" "${new_cmd}"
    elif [[ "${codex_res}" == MIGRATED"${tab}"* ]]; then
      local codex_tmp="${codex_res#MIGRATED"${tab}"}"
      backup_if_diff "${codex_tmp}" "${codex_write_dst}"
      mv "${codex_tmp}" "${codex_write_dst}"
      if [[ "${codex_target_kind}" == "SYMLINK" ]]; then
        log "Migrated managed codebase-memory command in ${codex_dst} (symlink target ${codex_write_dst}) -> ${new_cmd}"
      else
        log "Migrated managed codebase-memory command in ${codex_dst} -> ${new_cmd}"
      fi
    elif [[ "${codex_res}" == "UNCHANGED" ]]; then
      :
    else
      die "Failed to inspect/migrate ${codex_dst}: ${codex_res}"
    fi
  fi

  if [[ -f "${opencode_dst}" ]]; then
    local py_bin=""
    py_bin="$(resolve_python_bin || true)"
    if [[ -z "${py_bin}" ]]; then
      die "Python 3 unavailable; cannot inspect/migrate ${opencode_dst}"
    fi
    local oc_tmp=""
    oc_tmp="$(mktemp)"
    local oc_res=""
    oc_res="$("${py_bin}" -I - "${opencode_dst}" "${oc_tmp}" "${old_cmd}" "${new_cmd}" <<'PY'
import json, os, pathlib, stat, sys

src_path, tmp_path, old_cmd, new_cmd = sys.argv[1:5]
src_mode = stat.S_IMODE(os.stat(src_path).st_mode)
try:
    doc = json.loads(pathlib.Path(src_path).read_text(encoding="utf-8"))
except Exception as exc:
    print(f"ERR:invalid_json:{type(exc).__name__}")
    sys.exit(0)

if not isinstance(doc, dict):
    print("ERR:invalid_root_type")
    sys.exit(0)

mcp = doc.get("mcp")
if mcp is None:
    print("UNCHANGED")
    sys.exit(0)
if not isinstance(mcp, dict):
    print("ERR:invalid_mcp_type")
    sys.exit(0)

changed = False
for srv in ("codebase-memory", "codebase-memory-mcp"):
    entry = mcp.get(srv)
    if not isinstance(entry, dict):
        continue
    cmd = entry.get("command")
    if isinstance(cmd, list) and cmd and cmd[0] == old_cmd:
        entry["command"] = [new_cmd, *cmd[1:]]
        changed = True
    elif cmd == old_cmd:
        entry["command"] = [new_cmd]
        changed = True

if not changed:
    print("UNCHANGED")
    sys.exit(0)

pathlib.Path(tmp_path).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
os.chmod(tmp_path, src_mode)
print("MIGRATED")
PY
)" || oc_res="ERR:python_failed"
    if [[ "${oc_res}" == "MIGRATED" ]]; then
      if [[ "${DRY_RUN}" == true ]]; then
        rm -f "${oc_tmp}"
        printf '[dry-run] migrate codebase-memory command in %s: %s -> %s\n' "${opencode_dst}" "${old_cmd}" "${new_cmd}"
      else
        backup_if_diff "${oc_tmp}" "${opencode_dst}"
        mv "${oc_tmp}" "${opencode_dst}"
        log "Migrated managed codebase-memory command in ${opencode_dst} -> ${new_cmd}"
      fi
    elif [[ "${oc_res}" == "UNCHANGED" ]]; then
      rm -f "${oc_tmp}"
    else
      rm -f "${oc_tmp}"
      die "Failed to inspect/migrate ${opencode_dst}: ${oc_res}"
    fi
  fi
}

reconcile_managed_runtime_defaults() {
  local codex_dst="${HOME}/.codex/config.toml"
  local claude_dst="${HOME}/.claude/settings.json"
  local tab=$'\t'

  if [[ -e "${codex_dst}" || -L "${codex_dst}" ]]; then
    local codex_target_spec=""
    codex_target_spec="$(resolve_managed_write_target "${codex_dst}")"
    local codex_target_kind="${codex_target_spec%%"${tab}"*}"
    local codex_write_dst="${codex_target_spec#*"${tab}"}"
    if [[ "${codex_target_kind}" != "REGULAR" && "${codex_target_kind}" != "SYMLINK" ]]; then
      die "Refusing to reconcile managed Codex defaults in ${codex_dst} (${codex_target_spec}); preserving existing path untouched"
    fi
    local py_toml=""
    py_toml="$(resolve_python_toml_bin || true)"
    if [[ -z "${py_toml}" ]]; then
      die "Python TOML parser unavailable; cannot reconcile managed Codex defaults in ${codex_dst}"
    fi
    local codex_res=""
    codex_res="$("${py_toml}" - \
      "${codex_write_dst}" \
      "${CODEX_DEFAULT_MODEL}" \
      "${CODEX_DEFAULT_REASONING_EFFORT}" \
      "${CODEX_DEFAULT_SERVICE_TIER}" \
      "${DRY_RUN}" <<'PY'
import copy, json, os, pathlib, stat, sys, tempfile

sys.path = [p for p in sys.path if p != ""]
try:
    import tomllib
except ImportError:
    import tomli as tomllib

src_path, want_model, want_effort, want_tier, dry_run = sys.argv[1:6]
src_stat = os.stat(src_path)
src_mode = stat.S_IMODE(src_stat.st_mode)
raw = pathlib.Path(src_path).read_text(encoding="utf-8")
try:
    doc = tomllib.loads(raw)
except Exception as exc:
    print(f"ERR:invalid_toml:{type(exc).__name__}")
    sys.exit(0)

if "features" in doc and not isinstance(doc["features"], dict):
    print("ERR:invalid_features_type")
    sys.exit(0)

features_cur = doc.get("features")
if (
    doc.get("model") == want_model
    and doc.get("model_reasoning_effort") == want_effort
    and doc.get("service_tier") == want_tier
    and isinstance(features_cur, dict)
    and features_cur.get("fast_mode") is False
):
    print("UNCHANGED")
    sys.exit(0)

expected_doc = copy.deepcopy(doc)
expected_doc["model"] = want_model
expected_doc["model_reasoning_effort"] = want_effort
expected_doc["service_tier"] = want_tier
exp_features = expected_doc.get("features")
if not isinstance(exp_features, dict):
    exp_features = {}
    expected_doc["features"] = exp_features
exp_features["fast_mode"] = False

default_nl = "\r\n" if "\r\n" in raw else "\n"
managed_top = {
    "model": json.dumps(want_model),
    "model_reasoning_effort": json.dumps(want_effort),
    "service_tier": json.dumps(want_tier),
}


def scan_line(body, in_ml):
    """Return (code_part, comment_part, next_in_ml) for one TOML line without line ending."""
    i = 0
    n = len(body)
    cur_ml = in_ml
    while i < n:
        if cur_ml == '"""':
            if body[i] == "\\":
                i += 2
                continue
            if body.startswith('"""', i):
                # Consume up to 2 extra quotes at end of multiline basic string (TOML 1.0 rule).
                j = i + 3
                while j < n and body[j] == '"' and (j - i) < 5:
                    j += 1
                i = j
                cur_ml = None
                continue
            i += 1
            continue
        if cur_ml == "'''":
            if body.startswith("'''", i):
                j = i + 3
                while j < n and body[j] == "'" and (j - i) < 5:
                    j += 1
                i = j
                cur_ml = None
                continue
            i += 1
            continue
        ch = body[i]
        if ch == "#":
            return body[:i], body[i:], None
        if body.startswith('"""', i):
            cur_ml = '"""'
            i += 3
            continue
        if body.startswith("'''", i):
            cur_ml = "'''"
            i += 3
            continue
        if ch == '"':
            i += 1
            while i < n:
                if body[i] == "\\":
                    i += 2
                    continue
                if body[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            i += 1
            while i < n and body[i] != "'":
                i += 1
            if i < n:
                i += 1
            continue
        i += 1
    return body, "", cur_ml


def split_top_eq(code):
    """Split code at the first '=' outside quotes. Returns (lhs, rhs) or (None, None)."""
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch == "=":
            return code[:i], code[i + 1 :]
        if ch == '"':
            i += 1
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            i += 1
            while i < n and code[i] != "'":
                i += 1
            if i < n:
                i += 1
            continue
        i += 1
    return None, None


def parse_key_path(lhs_text):
    try:
        parsed = tomllib.loads(f"{lhs_text.strip()} = 0\n")
    except Exception:
        return None
    parts = []
    cur = parsed
    while isinstance(cur, dict) and len(cur) == 1:
        k, v = next(iter(cur.items()))
        parts.append(k)
        cur = v
    return tuple(parts) if parts else None


def parse_section_header(code_stripped):
    if code_stripped.startswith("[[") and code_stripped.endswith("]]"):
        return ("__array__",)
    if code_stripped.startswith("[") and code_stripped.endswith("]"):
        try:
            parsed = tomllib.loads(f"{code_stripped}\n")
        except Exception:
            return None
        parts = []
        cur = parsed
        while isinstance(cur, dict) and len(cur) == 1:
            k, v = next(iter(cur.items()))
            parts.append(k)
            cur = v
        return tuple(parts) if parts else None
    return None


def update_inline_features_table(rhs_raw):
    stripped = rhs_raw.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    inner = stripped[1:-1]
    entries = []
    buf = []
    depth_brace = 0
    depth_brack = 0
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == '"':
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(inner[i])
                if inner[i] == "\\" and i + 1 < n:
                    i += 1
                    buf.append(inner[i])
                elif inner[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(inner[i])
                if inner[i] == "'":
                    i += 1
                    break
                i += 1
            continue
        if ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        elif ch == "," and depth_brace == 0 and depth_brack == 0:
            entries.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf or entries:
        tail = "".join(buf)
        if tail.strip():
            entries.append(tail)

    new_entries = []
    replaced_fm = False
    for ent in entries:
        elhs, _ = split_top_eq(ent)
        if elhs is not None and parse_key_path(elhs) == ("fast_mode",):
            new_entries.append(f"{elhs.strip()} = false")
            replaced_fm = True
        elif ent.strip():
            new_entries.append(ent.strip())
    if not replaced_fm:
        new_entries.append("fast_mode = false")
    return "{ " + ", ".join(new_entries) + " }"


lines = raw.splitlines(keepends=True)
out_lines = []
current_section = ()
in_ml = None
skip_until_ml_close = False
first_table_out_idx = None
features_header_out_idx = None
last_dotted_features_out_idx = None
updated_top = set()
updated_fast_mode = False

for line in lines:
    nl = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
    body = line[: -len(nl)] if nl else line
    if skip_until_ml_close:
        _, _, in_ml = scan_line(body, in_ml)
        if in_ml is None:
            skip_until_ml_close = False
        continue
    if in_ml is not None:
        _, _, in_ml = scan_line(body, in_ml)
        out_lines.append(line)
        continue

    code_part, comment_part, next_ml = scan_line(body, None)
    code_stripped = code_part.strip()

    if not code_stripped:
        in_ml = next_ml
        out_lines.append(line)
        continue

    sec = parse_section_header(code_stripped)
    if sec is not None:
        current_section = sec
        if first_table_out_idx is None:
            first_table_out_idx = len(out_lines)
        if current_section == ("features",) and features_header_out_idx is None:
            features_header_out_idx = len(out_lines)
        in_ml = next_ml
        out_lines.append(line)
        continue

    lhs, rhs = split_top_eq(code_part)
    if lhs is not None and rhs is not None:
        kpath = parse_key_path(lhs)
        lead_ws = lhs[: len(lhs) - len(lhs.lstrip())]
        lhs_clean = lhs.strip()
        trailing_comment = f" {comment_part}" if comment_part else ""

        if current_section == () and kpath is not None and len(kpath) == 1 and kpath[0] in managed_top:
            key_name = kpath[0]
            out_lines.append(f"{lead_ws}{lhs_clean} = {managed_top[key_name]}{trailing_comment}{nl}")
            updated_top.add(key_name)
            if next_ml is not None:
                in_ml = next_ml
                skip_until_ml_close = True
            continue

        if current_section == () and kpath == ("features", "fast_mode"):
            out_lines.append(f"{lead_ws}{lhs_clean} = false{trailing_comment}{nl}")
            updated_fast_mode = True
            last_dotted_features_out_idx = len(out_lines) - 1
            if next_ml is not None:
                in_ml = next_ml
                skip_until_ml_close = True
            continue

        if current_section == () and kpath is not None and len(kpath) >= 2 and kpath[0] == "features":
            last_dotted_features_out_idx = len(out_lines)

        if current_section == () and kpath == ("features",):
            new_inline = update_inline_features_table(rhs)
            if new_inline is not None:
                out_lines.append(f"{lead_ws}{lhs_clean} = {new_inline}{trailing_comment}{nl}")
                updated_fast_mode = True
                in_ml = next_ml
                continue

        if current_section == ("features",) and kpath == ("fast_mode",):
            out_lines.append(f"{lead_ws}{lhs_clean} = false{trailing_comment}{nl}")
            updated_fast_mode = True
            if next_ml is not None:
                in_ml = next_ml
                skip_until_ml_close = True
            continue

    in_ml = next_ml
    out_lines.append(line)

missing_top_lines = [
    f"{k} = {managed_top[k]}{default_nl}"
    for k in ("model", "model_reasoning_effort", "service_tier")
    if k not in updated_top
]
if missing_top_lines:
    if first_table_out_idx is not None:
        insert_pos = first_table_out_idx
        out_lines[insert_pos:insert_pos] = missing_top_lines
        delta = len(missing_top_lines)
        if features_header_out_idx is not None and features_header_out_idx >= insert_pos:
            features_header_out_idx += delta
        if last_dotted_features_out_idx is not None and last_dotted_features_out_idx >= insert_pos:
            last_dotted_features_out_idx += delta
    else:
        if out_lines and not out_lines[-1].endswith(("\n", "\r\n")):
            out_lines[-1] = out_lines[-1] + default_nl
        out_lines.extend(missing_top_lines)

if not updated_fast_mode:
    if features_header_out_idx is not None:
        if not out_lines[features_header_out_idx].endswith(("\n", "\r\n")):
            out_lines[features_header_out_idx] = out_lines[features_header_out_idx] + default_nl
        out_lines.insert(features_header_out_idx + 1, f"fast_mode = false{default_nl}")
    elif last_dotted_features_out_idx is not None:
        if not out_lines[last_dotted_features_out_idx].endswith(("\n", "\r\n")):
            out_lines[last_dotted_features_out_idx] = (
                out_lines[last_dotted_features_out_idx] + default_nl
            )
        out_lines.insert(
            last_dotted_features_out_idx + 1, f"features.fast_mode = false{default_nl}"
        )
    else:
        if out_lines and not out_lines[-1].endswith(("\n", "\r\n")):
            out_lines[-1] = out_lines[-1] + default_nl
        if out_lines and out_lines[-1].strip():
            out_lines.append(default_nl)
        out_lines.append(f"[features]{default_nl}")
        out_lines.append(f"fast_mode = false{default_nl}")

new_raw = "".join(out_lines)
try:
    verified_doc = tomllib.loads(new_raw)
except Exception as exc:
    print(f"ERR:rewritten_toml_invalid:{type(exc).__name__}")
    sys.exit(0)

if verified_doc != expected_doc:
    print("ERR:codex_defaults_verification_failed")
    sys.exit(0)

parent_dir = os.path.dirname(src_path) or "."
if not os.access(src_path, os.W_OK) or not os.access(parent_dir, os.W_OK):
    print("ERR:target_not_writable")
    sys.exit(0)

if dry_run == "true":
    print("DRY_MIGRATE")
    sys.exit(0)

with tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    dir=parent_dir,
    prefix=".config.toml.tmp.",
    delete=False,
) as tf:
    tf.write(new_raw)
    tmp_path = tf.name
os.chmod(tmp_path, src_mode)
try:
    os.chown(tmp_path, -1, src_stat.st_gid)
except OSError:
    pass
print("MIGRATED\t" + tmp_path)
PY
)" || codex_res="ERR:python_failed"
    if [[ "${codex_res}" == "DRY_MIGRATE" ]]; then
      if [[ "${codex_target_kind}" == "SYMLINK" ]]; then
        printf '[dry-run] reconcile managed Codex defaults in %s (symlink target %s; model=%s, model_reasoning_effort=%s, service_tier=%s, features.fast_mode=false)\n' \
          "${codex_dst}" "${codex_write_dst}" "${CODEX_DEFAULT_MODEL}" "${CODEX_DEFAULT_REASONING_EFFORT}" "${CODEX_DEFAULT_SERVICE_TIER}"
      else
        printf '[dry-run] reconcile managed Codex defaults in %s (model=%s, model_reasoning_effort=%s, service_tier=%s, features.fast_mode=false)\n' \
          "${codex_dst}" "${CODEX_DEFAULT_MODEL}" "${CODEX_DEFAULT_REASONING_EFFORT}" "${CODEX_DEFAULT_SERVICE_TIER}"
      fi
    elif [[ "${codex_res}" == MIGRATED"${tab}"* ]]; then
      local codex_tmp="${codex_res#MIGRATED"${tab}"}"
      backup_if_diff "${codex_tmp}" "${codex_write_dst}"
      mv "${codex_tmp}" "${codex_write_dst}"
      if [[ "${codex_target_kind}" == "SYMLINK" ]]; then
        log "Reconciled managed Codex defaults in ${codex_dst} via symlink target ${codex_write_dst} (model=${CODEX_DEFAULT_MODEL}, model_reasoning_effort=${CODEX_DEFAULT_REASONING_EFFORT}, service_tier=${CODEX_DEFAULT_SERVICE_TIER}, features.fast_mode=false)"
      else
        log "Reconciled managed Codex defaults in ${codex_dst} (model=${CODEX_DEFAULT_MODEL}, model_reasoning_effort=${CODEX_DEFAULT_REASONING_EFFORT}, service_tier=${CODEX_DEFAULT_SERVICE_TIER}, features.fast_mode=false)"
      fi
    elif [[ "${codex_res}" == "UNCHANGED" ]]; then
      :
    else
      die "Failed to inspect/reconcile managed Codex defaults in ${codex_dst}: ${codex_res}"
    fi
  fi

  if [[ -e "${claude_dst}" || -L "${claude_dst}" ]]; then
    local claude_target_spec=""
    claude_target_spec="$(resolve_managed_write_target "${claude_dst}")"
    local claude_target_kind="${claude_target_spec%%"${tab}"*}"
    local claude_write_dst="${claude_target_spec#*"${tab}"}"
    if [[ "${claude_target_kind}" != "REGULAR" && "${claude_target_kind}" != "SYMLINK" ]]; then
      die "Refusing to reconcile managed Claude defaults in ${claude_dst} (${claude_target_spec}); preserving existing path untouched"
    fi
    local py_bin=""
    py_bin="$(resolve_python_bin || true)"
    if [[ -z "${py_bin}" ]]; then
      die "Python 3 unavailable; cannot reconcile managed Claude defaults in ${claude_dst}"
    fi
    local claude_res=""
    claude_res="$("${py_bin}" -I - "${claude_write_dst}" "${DRY_RUN}" <<'PY'
import json, os, pathlib, stat, sys, tempfile

src_path, dry_run = sys.argv[1:3]
src_stat = os.stat(src_path)
src_mode = stat.S_IMODE(src_stat.st_mode)
try:
    doc = json.loads(pathlib.Path(src_path).read_text(encoding="utf-8"))
except Exception as exc:
    print(f"ERR:invalid_json:{type(exc).__name__}")
    sys.exit(0)

if not isinstance(doc, dict):
    print("ERR:invalid_root_type")
    sys.exit(0)

if "fastMode" in doc and doc["fastMode"] is False:
    print("UNCHANGED")
    sys.exit(0)

doc["fastMode"] = False
rendered = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
if json.loads(rendered).get("fastMode") is not False:
    print("ERR:claude_defaults_verification_failed")
    sys.exit(0)

parent_dir = os.path.dirname(src_path) or "."
if not os.access(src_path, os.W_OK) or not os.access(parent_dir, os.W_OK):
    print("ERR:target_not_writable")
    sys.exit(0)

if dry_run == "true":
    print("DRY_MIGRATE")
    sys.exit(0)

with tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    dir=parent_dir,
    prefix=".settings.json.tmp.",
    delete=False,
) as tf:
    tf.write(rendered)
    tmp_path = tf.name
os.chmod(tmp_path, src_mode)
try:
    os.chown(tmp_path, -1, src_stat.st_gid)
except OSError:
    pass
print("MIGRATED\t" + tmp_path)
PY
)" || claude_res="ERR:python_failed"
    if [[ "${claude_res}" == "DRY_MIGRATE" ]]; then
      if [[ "${claude_target_kind}" == "SYMLINK" ]]; then
        printf '[dry-run] reconcile managed Claude defaults in %s (symlink target %s; fastMode=false)\n' "${claude_dst}" "${claude_write_dst}"
      else
        printf '[dry-run] reconcile managed Claude defaults in %s (fastMode=false)\n' "${claude_dst}"
      fi
    elif [[ "${claude_res}" == MIGRATED"${tab}"* ]]; then
      local claude_tmp="${claude_res#MIGRATED"${tab}"}"
      backup_if_diff "${claude_tmp}" "${claude_write_dst}"
      mv "${claude_tmp}" "${claude_write_dst}"
      if [[ "${claude_target_kind}" == "SYMLINK" ]]; then
        log "Reconciled managed Claude defaults in ${claude_dst} via symlink target ${claude_write_dst} (fastMode=false)"
      else
        log "Reconciled managed Claude defaults in ${claude_dst} (fastMode=false)"
      fi
    elif [[ "${claude_res}" == "UNCHANGED" ]]; then
      :
    else
      die "Failed to inspect/reconcile managed Claude defaults in ${claude_dst}: ${claude_res}"
    fi
  fi
}

wire_charter_and_runtimes() {
  local charter_dst="${HOME}/.agents/CHARTER.md"
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] cp %s %s\n' "${CORE_DIR}/CHARTER.md" "${charter_dst}"
  else
    backup_if_diff "${CORE_DIR}/CHARTER.md" "${charter_dst}"
    cp "${CORE_DIR}/CHARTER.md" "${charter_dst}"
  fi

  # 5-runtime charter symlinks (1 SSOT file across AGY, Claude, Codex, OpenCode, Pi)
  link_safe "${charter_dst}" "${HOME}/.gemini/GEMINI.md"
  link_safe "${charter_dst}" "${HOME}/.claude/CLAUDE.md"
  link_safe "${charter_dst}" "${HOME}/.codex/AGENTS.md"
  link_safe "${charter_dst}" "${HOME}/.config/opencode/AGENTS.md"
  link_safe "${charter_dst}" "${HOME}/.pi/agent/AGENTS.md"

  # Canonical skill root symlinks (AGY 2.36.0+ & CLI 1.5.20+ natively discover ~/.agents/skills)
  local skill_dir
  for skill_dir in \
    "${HOME}/.claude/skills" \
    "${HOME}/.codex/skills" \
    "${HOME}/.config/opencode/skills" \
    "${HOME}/.pi/agent/skills"; do
    link_safe "${HOME}/.agents/skills" "${skill_dir}"
  done

  if [[ -d "${HOME}/.gemini/skills" ]] && [[ -n "$(ls -A "${HOME}/.gemini/skills" 2>/dev/null || true)" ]]; then
    warn "${HOME}/.gemini/skills is non-empty and shadows ~/.agents/skills; consolidate into ~/.agents/skills/"
  fi

  # Global AGY MCP config (NEVER touch ~/.gemini/config/config.json)
  render_template "${CORE_DIR}/mcp_config.global.json.template" "${HOME}/.gemini/config/mcp_config.json" true

  # Runtime configs (preserve user customizations unless --force-runtime-configs)
  render_template "${CORE_DIR}/runtime-configs/antigravity-cli-settings.json" "${HOME}/.gemini/antigravity-cli/settings.json" "${FORCE_RUNTIME_CONFIGS}"
  render_template "${CORE_DIR}/runtime-configs/claude-settings.json" "${HOME}/.claude/settings.json" "${FORCE_RUNTIME_CONFIGS}"
  render_template "${CORE_DIR}/runtime-configs/codex-config.toml.template" "${HOME}/.codex/config.toml" "${FORCE_RUNTIME_CONFIGS}"
  render_template "${CORE_DIR}/runtime-configs/opencode.json.template" "${HOME}/.config/opencode/opencode.json" "${FORCE_RUNTIME_CONFIGS}"
  migrate_managed_codebase_memory_paths
  reconcile_managed_runtime_defaults
}

read_plugin_version() {
  local plugin_json="$1"
  local py_bin=""
  [[ -f "${plugin_json}" ]] || return 0
  py_bin="$(resolve_python_bin)" || return 0
  "${py_bin}" -I - "${plugin_json}" <<'PY' 2>/dev/null || true
import json, sys
try:
    print(str(json.load(open(sys.argv[1], encoding="utf-8")).get("version", "")).strip())
except Exception:
    pass
PY
}

# Shared early-exit & post-install guard for both dry-run and non-dry reuse paths:
# requires matching plugin version, non-symlink commit stamp, regular non-symlink
# dispatch_route.py (Git mode 100644: owner-execute bit `st_mode & 0o100` unset,
# SHA-256 == AGY_PRACTICE_DISPATCH_ROUTE_SHA256), AND full raw unfiltered recursive
# Git tree SHA-1 equality against AGY_PRACTICE_TREE_SHA.
# Walks the live installed plugin directory directly from disk via `python3 -IB`
# (os.lstat + raw bytes, native Git `core.fileMode=true` owner-execute semantics:
# `100755` iff `st_mode & 0o100`, else `100644` — kept explicitly distinct from any
# stricter local POSIX permission rule — exact Git tree sort order, rejecting symlinks,
# non-regular entries, empty directories, and unallowlisted extra/ignored files without
# invoking Git index filters or mutating files).
# Pass `--tree-only <plugin_dir>` to verify only the raw unfiltered Git tree SHA-1.
is_agy_practice_plugin_pinned() {
  local tree_only=false
  if [[ "${1:-}" == "--tree-only" ]]; then
    tree_only=true
    shift
  fi
  local plugin_dir="${1:-}"
  local stamp_file="${2:-}"
  local installed_ver="${3:-}"
  local route_rel="${AGY_PRACTICE_DISPATCH_ROUTE_REL:-skills/cross-session-handoff/scripts/dispatch_route.py}"
  local expected_route=""
  local py_bin=""

  [[ -n "${plugin_dir}" && -d "${plugin_dir}" && ! -L "${plugin_dir}" ]] || return 1
  [[ "${AGY_PRACTICE_TREE_SHA:-}" =~ ^[0-9a-f]{40}$ ]] || return 1

  if [[ "${tree_only}" != true ]]; then
    [[ "${installed_ver}" == "${AGY_PRACTICE_VERSION}" ]] || return 1
    [[ -f "${stamp_file}" && ! -L "${stamp_file}" ]] || return 1
    cmp -s "${stamp_file}" <(printf '%s\n' "${AGY_PRACTICE_COMMIT_SHA}") || return 1
    [[ "${AGY_PRACTICE_DISPATCH_ROUTE_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] || return 1
    expected_route="${AGY_PRACTICE_DISPATCH_ROUTE_SHA256}"
  else
    route_rel=""
  fi

  py_bin="$(resolve_python_bin)" || return 1
  "${py_bin}" -IB - "${plugin_dir}" "${AGY_PRACTICE_TREE_SHA}" "${route_rel}" "${expected_route}" <<'PY' 2>/dev/null
import hashlib
import os
import stat
import sys

plugin_dir, expected_tree, route_rel, expected_route = sys.argv[1:5]
root_dir = plugin_dir.rstrip("/") or "/"
open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)


def read_regular_raw(path):
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("non-regular file")
    fd = os.open(path, open_flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError("non-regular file")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read()
        return fst.st_mode, data
    finally:
        if fd >= 0:
            os.close(fd)


def hash_git_tree(dir_path):
    st_dir = os.lstat(dir_path)
    if not stat.S_ISDIR(st_dir.st_mode):
        raise ValueError("not a directory")
    with os.scandir(dir_path) as it:
        children = list(it)
    if not children:
        raise ValueError("empty directory")
    entries = []
    for entry in children:
        st = os.lstat(entry.path)
        name_bytes = os.fsencode(entry.name)
        if stat.S_ISDIR(st.st_mode):
            sub_digest = hash_git_tree(entry.path)
            entries.append((name_bytes + b"/", b"40000 " + name_bytes + b"\0" + sub_digest))
        elif stat.S_ISREG(st.st_mode):
            mode_bits, data = read_regular_raw(entry.path)
            # Native Git tree mode (`core.fileMode=true`) inspects owner-execute (`0o100`) only,
            # kept explicitly distinct from any stricter local POSIX permission rule.
            mode = b"100755" if (mode_bits & 0o100) else b"100644"
            bh = hashlib.sha1()
            bh.update(("blob %d\0" % len(data)).encode("ascii"))
            bh.update(data)
            entries.append((name_bytes, mode + b" " + name_bytes + b"\0" + bh.digest()))
        else:
            raise ValueError("unsupported entry type")
    entries.sort(key=lambda item: item[0])
    body = b"".join(raw for _, raw in entries)
    th = hashlib.sha1()
    th.update(("tree %d\0" % len(body)).encode("ascii"))
    th.update(body)
    return th.digest()


try:
    if expected_route:
        if not route_rel or route_rel.startswith("/"):
            sys.exit(1)
        parts = route_rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            sys.exit(1)
        cur = root_dir
        for part in parts[:-1]:
            cur = os.path.join(cur, part)
            if not stat.S_ISDIR(os.lstat(cur).st_mode):
                sys.exit(1)
        route_path = os.path.join(cur, parts[-1])
        route_mode, route_data = read_regular_raw(route_path)
        if route_mode & 0o100:
            sys.exit(1)
        if hashlib.sha256(route_data).hexdigest() != expected_route:
            sys.exit(1)
    actual_tree = hash_git_tree(root_dir).hex()
except (OSError, ValueError):
    sys.exit(1)

sys.exit(0 if actual_tree == expected_tree else 1)
PY
}

install_agy_practice_plugin() {
  local agy_practice_dir="${HOME}/.gemini/config/plugins/agy-sota-practice"
  local backup_dir="${agy_practice_dir}.upgrade-bak"
  local agy_practice_stamp="${HOME}/.local/state/mac-sota/agy-sota-practice.commit-sha"
  local stamp_dir
  stamp_dir="$(dirname "${agy_practice_stamp}")"
  local lock_dir="${stamp_dir}/agy-sota-practice.lock"
  [[ ! -L "${agy_practice_stamp}" ]] || die "Refusing symlinked agy-sota-practice commit stamp"

  if ! command -v agy >/dev/null 2>&1; then
    warn "agy CLI not in PATH; install agy-sota-practice ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA} later via local git checkout of ${AGY_PRACTICE_REPO_URL}"
    return 0
  fi

  if [[ "${DRY_RUN}" == true ]]; then
    if [[ -d "${lock_dir}" ]]; then
      local dry_pid=""
      dry_pid="$(head -n 1 "${lock_dir}/pid" 2>/dev/null | tr -d '[:space:]')" || true
      if [[ -n "${dry_pid}" && "${dry_pid}" =~ ^[0-9]+$ ]] && kill -0 "${dry_pid}" 2>/dev/null; then
        die "Another agy-sota-practice install transaction is active (lock=${lock_dir}, pid=${dry_pid}); wait for it to finish and retry"
      fi
    fi
    local dry_bak=""
    if [[ -d "${backup_dir}" ]]; then
      dry_bak="${backup_dir}"
    else
      local cand=""
      for cand in "${agy_practice_dir}".upgrade-bak.*; do
        if [[ -d "${cand}" ]]; then
          dry_bak="${cand}"
          break
        fi
      done
    fi
    if [[ ! -d "${agy_practice_dir}" && -n "${dry_bak}" ]]; then
      warn "Detected interrupted agy-sota-practice upgrade (${dry_bak}); restoring previous plugin before re-evaluating..."
      printf '[dry-run] recover interrupted upgrade: mv %s %s\n' "${dry_bak}" "${agy_practice_dir}"
    fi
    local dry_ver=""
    if [[ -d "${agy_practice_dir}" ]]; then
      dry_ver="$(read_plugin_version "${agy_practice_dir}/plugin.json")"
      if is_agy_practice_plugin_pinned "${agy_practice_dir}" "${agy_practice_stamp}" "${dry_ver}"; then
        log "agy-sota-practice already at pinned ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}"
        return 0
      fi
      log "Upgrading agy-sota-practice (${dry_ver:-unknown} -> ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA})..."
    else
      log "Installing agy-sota-practice plugin (${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}) via commit-verified local checkout..."
    fi
    printf '[dry-run] git fetch --depth 1 %s %s && verify rev-parse HEAD == %s and HEAD:%s == %s && agy plugin validate --strict --json <tmp>/%s && agy plugin install <tmp>/%s\n' \
      "${AGY_PRACTICE_REPO_URL}" "${AGY_PRACTICE_COMMIT_SHA}" "${AGY_PRACTICE_COMMIT_SHA}" "${AGY_PRACTICE_SUBDIR}" "${AGY_PRACTICE_TREE_SHA}" "${AGY_PRACTICE_SUBDIR}" "${AGY_PRACTICE_SUBDIR}"
    return 0
  fi

  (
    tx_live_dir="${agy_practice_dir}"
    tx_stamp_file="${agy_practice_stamp}"
    tx_lock_dir="${lock_dir}"
    tmpdir=""
    stamp_tmp=""
    lock_owned=false
    tx_backup_dir=""
    tx_stamp_bak=""
    tx_swap_marker=""
    tx_commit_marker=""
    trap '
      if [[ "${lock_owned:-false}" == true ]]; then
        if [[ -n "${tx_commit_marker:-}" && -e "${tx_commit_marker}" ]]; then
          if [[ -n "${tx_backup_dir:-}" && -d "${tx_backup_dir}" ]]; then rm -rf "${tx_backup_dir}"; fi
          if [[ -n "${tx_stamp_bak:-}" && -f "${tx_stamp_bak}" ]]; then rm -f "${tx_stamp_bak}"; fi
          if [[ -n "${tx_swap_marker:-}" && -f "${tx_swap_marker}" ]]; then rm -f "${tx_swap_marker}"; fi
          rm -f "${tx_commit_marker}"
        elif [[ ( -n "${tx_backup_dir:-}" && -d "${tx_backup_dir}" ) || ( -n "${tx_swap_marker:-}" && -f "${tx_swap_marker}" ) ]]; then
          if [[ -n "${tx_backup_dir:-}" && -d "${tx_backup_dir}" ]]; then
            rm -rf "${tx_live_dir}"
            mv "${tx_backup_dir}" "${tx_live_dir}" || true
          elif [[ -n "${tx_swap_marker:-}" && -f "${tx_swap_marker}" ]]; then
            if [[ "$(cat "${tx_swap_marker}" 2>/dev/null || true)" == "fresh" ]]; then
              rm -rf "${tx_live_dir}"
            fi
          fi
          if [[ -n "${tx_stamp_bak:-}" && -f "${tx_stamp_bak}" ]]; then
            mv -f "${tx_stamp_bak}" "${tx_stamp_file}" || true
          elif [[ -f "${tx_stamp_file}" ]]; then
            rm -f "${tx_stamp_file}"
          fi
          if [[ -n "${tx_swap_marker:-}" && -f "${tx_swap_marker}" ]]; then rm -f "${tx_swap_marker}"; fi
        else
          if [[ -n "${tx_stamp_bak:-}" && -f "${tx_stamp_bak}" ]]; then rm -f "${tx_stamp_bak}"; fi
        fi
      fi
      if [[ -n "${tmpdir:-}" && -d "${tmpdir}" ]]; then rm -rf "${tmpdir}"; fi
      if [[ -n "${stamp_tmp:-}" && -f "${stamp_tmp}" ]]; then rm -f "${stamp_tmp}"; fi
      if [[ "${lock_owned:-false}" == true && -n "${tx_lock_dir:-}" && -d "${tx_lock_dir}" ]]; then rm -rf "${tx_lock_dir}"; fi
      lock_owned=false
    ' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    # Acquire portable atomic mkdir lockdir BEFORE inspecting backup/plugin state.
    mkdir -p "${stamp_dir}"
    if ! mkdir "${lock_dir}" 2>/dev/null; then
      holder_pid="$(head -n 1 "${lock_dir}/pid" 2>/dev/null | tr -d '[:space:]')" || true
      if [[ -z "${holder_pid}" ]]; then
        sleep 0.2
        holder_pid="$(head -n 1 "${lock_dir}/pid" 2>/dev/null | tr -d '[:space:]')" || true
      fi
      if [[ -n "${holder_pid}" && "${holder_pid}" =~ ^[0-9]+$ ]]; then
        if kill -0 "${holder_pid}" 2>/dev/null; then
          die "Another agy-sota-practice install transaction is active (lock=${lock_dir}, pid=${holder_pid}); wait for it to finish and retry"
        fi
        warn "Recovering stale agy-sota-practice lock held by dead PID ${holder_pid} (${lock_dir})..."
        reclaim_dir="${lock_dir}.stale.$$"
        if mv "${lock_dir}" "${reclaim_dir}" 2>/dev/null; then
          reclaimed_pid="$(head -n 1 "${reclaim_dir}/pid" 2>/dev/null | tr -d '[:space:]')" || true
          if [[ "${reclaimed_pid}" != "${holder_pid}" ]]; then
            mv "${reclaim_dir}" "${lock_dir}" 2>/dev/null || true
            die "Another agy-sota-practice install transaction acquired lock (${lock_dir}) concurrently"
          fi
          rm -rf "${reclaim_dir}"
        else
          die "Failed to reclaim stale agy-sota-practice lock (${lock_dir}); another transaction won the race"
        fi
        if ! mkdir "${lock_dir}" 2>/dev/null; then
          die "Failed to acquire agy-sota-practice lock (${lock_dir}) after stale lock recovery; another transaction won the race"
        fi
      else
        die "Active or unreadable agy-sota-practice lock present (${lock_dir}); verify no installer is running before removing it"
      fi
    fi
    lock_owned=true
    printf '%s\n' "$$" > "${lock_dir}/pid"

    # Under the serialized lock, reconcile any prior crashed transaction markers first
    # (e.g. uncatchable SIGKILL mid-swap), then recover any legacy interrupted backup.
    for prev_sw in "${stamp_dir}"/.agy-sota-practice.tx-swap.*; do
      [[ -f "${prev_sw}" ]] || continue
      prev_tok="${prev_sw##*.tx-swap.}"
      prev_cm="${stamp_dir}/.agy-sota-practice.tx-committed.${prev_tok}"
      prev_bak="${agy_practice_dir}.upgrade-bak.${prev_tok}"
      prev_sb="${stamp_dir}/.agy-sota-practice.commit-sha.bak.${prev_tok}"
      if [[ -e "${prev_cm}" ]]; then
        [[ -d "${prev_bak}" ]] && rm -rf "${prev_bak}"
        rm -f "${prev_sb}" "${prev_sw}" "${prev_cm}"
      else
        warn "Detected interrupted uncommitted agy-sota-practice transaction (${prev_tok}); reconciling payload and commit stamp..."
        if [[ -d "${prev_bak}" ]]; then
          rm -rf "${agy_practice_dir}"
          mv "${prev_bak}" "${agy_practice_dir}"
        elif [[ "$(cat "${prev_sw}" 2>/dev/null || true)" == "fresh" ]]; then
          rm -rf "${agy_practice_dir}"
        fi
        if [[ -f "${prev_sb}" ]]; then
          mv -f "${prev_sb}" "${agy_practice_stamp}"
        elif [[ -f "${agy_practice_stamp}" ]]; then
          rm -f "${agy_practice_stamp}"
        fi
        rm -f "${prev_sw}"
      fi
    done

    leftover_bak=""
    if [[ -d "${backup_dir}" ]]; then
      leftover_bak="${backup_dir}"
    else
      for cand in "${agy_practice_dir}".upgrade-bak.*; do
        if [[ -d "${cand}" ]]; then
          leftover_bak="${cand}"
          break
        fi
      done
    fi

    if [[ ! -d "${agy_practice_dir}" && -n "${leftover_bak}" ]]; then
      warn "Detected interrupted agy-sota-practice upgrade (${leftover_bak}); restoring previous plugin before re-evaluating..."
      mv "${leftover_bak}" "${agy_practice_dir}"
      leftover_bak=""
    fi

    installed_ver=""
    if [[ -d "${agy_practice_dir}" ]]; then
      installed_ver="$(read_plugin_version "${agy_practice_dir}/plugin.json")"
      if is_agy_practice_plugin_pinned "${agy_practice_dir}" "${agy_practice_stamp}" "${installed_ver}"; then
        for cand in "${backup_dir}" "${agy_practice_dir}".upgrade-bak.*; do
          [[ -d "${cand}" ]] && rm -rf "${cand}"
        done
        log "agy-sota-practice already at pinned ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}"
        exit 0
      fi
      log "Upgrading agy-sota-practice (${installed_ver:-unknown} -> ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA})..."
    else
      log "Installing agy-sota-practice plugin (${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}) via commit-verified local checkout..."
    fi

    tmpdir="$(mktemp -d)"
    checkout_dir="${tmpdir}/agy-sota-convergence"
    mkdir -p "${checkout_dir}"
    git -C "${checkout_dir}" init --quiet
    git -C "${checkout_dir}" fetch --quiet --depth 1 "${AGY_PRACTICE_REPO_URL}" "${AGY_PRACTICE_COMMIT_SHA}"
    git -C "${checkout_dir}" -c core.autocrlf=false -c core.filemode=true checkout --quiet FETCH_HEAD

    actual_sha="$(git -C "${checkout_dir}" rev-parse HEAD)"
    [[ "${actual_sha}" == "${AGY_PRACTICE_COMMIT_SHA}" ]] || die "agy-sota-practice checkout SHA mismatch: got ${actual_sha}, expected ${AGY_PRACTICE_COMMIT_SHA}"

    actual_tree="$(git -C "${checkout_dir}" rev-parse "HEAD:${AGY_PRACTICE_SUBDIR}")"
    [[ "${actual_tree}" == "${AGY_PRACTICE_TREE_SHA}" ]] || die "agy-sota-practice tree SHA mismatch: got ${actual_tree}, expected ${AGY_PRACTICE_TREE_SHA}"

    staged_plugin="${checkout_dir}/${AGY_PRACTICE_SUBDIR}"
    [[ -d "${staged_plugin}" ]] || die "Staged plugin directory missing: ${staged_plugin}"

    staged_ver="$(read_plugin_version "${staged_plugin}/plugin.json")"
    [[ "${staged_ver}" == "${AGY_PRACTICE_VERSION}" ]] || die "Staged agy-sota-practice version mismatch: got ${staged_ver:-<empty>}, expected ${AGY_PRACTICE_VERSION}"

    val_json="$(agy plugin validate --strict --json "${staged_plugin}")" || die "agy plugin validate --strict failed on staged ${staged_plugin}"
    py_bin="$(resolve_python_bin)" || die "Python 3 interpreter missing; cannot parse agy plugin validate JSON"
    "${py_bin}" -I -c 'import json,sys; d=json.loads(sys.argv[1]); sys.exit(0 if d.get("findings") == [] else 1)' "${val_json}" \
      || die "agy plugin validate --strict reported findings on staged ${staged_plugin}: ${val_json}"

    stamp_tmp="$(mktemp "${stamp_dir}/.agy-sota-practice.commit-sha.tmp.XXXXXX")"
    printf '%s\n' "${AGY_PRACTICE_COMMIT_SHA}" > "${stamp_tmp}"

    # Scope swap and rollback strictly to this transaction's durable filesystem markers,
    # always preserving both the exact live plugin directory and commit stamp present at entry.
    tx_token="$$.$(date +%s)"
    tx_backup_dir="${agy_practice_dir}.upgrade-bak.${tx_token}"
    tx_stamp_bak="${stamp_dir}/.agy-sota-practice.commit-sha.bak.${tx_token}"
    tx_swap_marker="${stamp_dir}/.agy-sota-practice.tx-swap.${tx_token}"
    tx_commit_marker="${stamp_dir}/.agy-sota-practice.tx-committed.${tx_token}"
    while [[ -e "${tx_backup_dir}" || -e "${tx_stamp_bak}" || -e "${tx_swap_marker}" || -e "${tx_commit_marker}" ]]; do
      tx_token="${tx_token}.1"
      tx_backup_dir="${agy_practice_dir}.upgrade-bak.${tx_token}"
      tx_stamp_bak="${stamp_dir}/.agy-sota-practice.commit-sha.bak.${tx_token}"
      tx_swap_marker="${stamp_dir}/.agy-sota-practice.tx-swap.${tx_token}"
      tx_commit_marker="${stamp_dir}/.agy-sota-practice.tx-committed.${tx_token}"
    done
    if [[ -f "${tx_stamp_file}" ]]; then
      cp -p "${tx_stamp_file}" "${tx_stamp_bak}"
    fi
    if [[ -d "${tx_live_dir}" ]]; then
      printf 'live\n' > "${tx_swap_marker}"
      mv "${tx_live_dir}" "${tx_backup_dir}"
    else
      printf 'fresh\n' > "${tx_swap_marker}"
    fi

    # Commit the stamp only after the native CLI publishes every file from the verified checkout.
    if agy plugin install "${staged_plugin}" &&
      [[ -d "${tx_live_dir}" && ! -L "${tx_live_dir}" ]] &&
      git -c core.filemode=true diff --no-index --quiet --no-ext-diff -- "${staged_plugin}" "${tx_live_dir}" &&
      is_agy_practice_plugin_pinned --tree-only "${tx_live_dir}" &&
      [[ ! -d "${tx_stamp_file}" ]] && mv -f "${stamp_tmp}" "${tx_stamp_file}"; then
      stamp_tmp=""
      : > "${tx_commit_marker}"
      if [[ -d "${tx_backup_dir}" ]]; then
        rm -rf "${tx_backup_dir}"
      fi
      for cand in "${backup_dir}" "${agy_practice_dir}".upgrade-bak.*; do
        [[ -d "${cand}" ]] && rm -rf "${cand}"
      done
      rm -f "${tx_stamp_bak}" "${tx_swap_marker}"
      rm -f "${tx_commit_marker}"
      log "Installed & verified agy-sota-practice ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}"
    else
      die "Failed to finalize agy-sota-practice ${AGY_PRACTICE_VERSION}@${AGY_PRACTICE_COMMIT_SHA}; restored previous copy"
    fi
  )
}

install_core_plugins() {
  install_agy_practice_plugin

  local dst_plugin="${HOME}/.gemini/config/plugins/general-research-rag"
  log "Installing general-research-rag plugin -> ${dst_plugin}..."
  if [[ "${DRY_RUN}" == true ]]; then
    printf '[dry-run] copy %s -> %s && chmod +x bin/*.sh\n' "${PLUGIN_SRC_DIR}" "${dst_plugin}"
  else
    rm -rf "${dst_plugin}"
    mkdir -p "${dst_plugin}"
    cp -R "${PLUGIN_SRC_DIR}/." "${dst_plugin}/"
    chmod +x "${dst_plugin}/bin/"*.sh
    if command -v agy >/dev/null 2>&1; then
      local rag_val_out="" rag_val_rc=0
      set +e
      rag_val_out="$(agy plugin validate --strict --json "${dst_plugin}" 2>/dev/null </dev/null)"
      rag_val_rc=$?
      set -e
      if [[ "${rag_val_rc}" -eq 0 ]]; then
        log "Verified general-research-rag via agy plugin validate --strict (PASS)"
      else
        local rag_py_bin=""
        rag_py_bin="$(resolve_python_bin || true)"
        if [[ -n "${rag_py_bin}" && -n "${rag_val_out}" ]] && "${rag_py_bin}" -I - "${rag_val_out}" <<'PY' >/dev/null 2>&1
import json, sys
doc = json.loads(sys.argv[1])
findings = doc.get("findings") if isinstance(doc, dict) else None
if not isinstance(findings, list) or not findings:
    sys.exit(1)
for item in findings:
    if not isinstance(item, dict):
        sys.exit(1)
    if (
        str(item.get("severity", "")).lower() != "warning"
        or str(item.get("file", "")) != "mcp_config.json"
        or "and a tool name can have at most 64" not in str(item.get("message", ""))
    ):
        sys.exit(1)
sys.exit(0)
PY
        then
          log "Verified general-research-rag via agy plugin validate --strict (WARN: 0 errors, MCP 64-char prefix-length advisories only on agy 1.5.27+)"
        else
          die "agy plugin validate --strict failed on ${dst_plugin} (exit=${rag_val_rc})"
        fi
      fi
    fi
  fi
}

install_optional_bundles() {
  if [[ "${WITH_CREATIVE}" == true ]]; then
    local creative_installer="${SCRIPT_DIR}/install-mac-creative-plugins.sh"
    [[ -x "${creative_installer}" ]] || die "--with-creative requested, but ${creative_installer} is missing or not executable"
    log "Running sibling creative plugins installer..."
    run_cmd "${creative_installer}"
  fi

  if [[ "${WITH_NOESIS_BRIDGE}" == true ]]; then
    local bridge_cli="${SCRIPT_DIR}/noesis_dispatch.sh"
    [[ -x "${bridge_cli}" ]] || die "--with-noesis-bridge requested, but ${bridge_cli} is missing or not executable"
    log "Installing sibling noesis-remote-bridge plugin..."
    run_cmd "${bridge_cli}" install-plugin
  fi
}

main() {
  if [[ "${PRACTICE_ONLY}" == true ]]; then
    case "${option_count}:${DRY_RUN}" in
      1:false|2:true) ;;
      *) die "--practice-only accepts only --dry-run" ;;
    esac
    command -v agy >/dev/null 2>&1 || die "--practice-only requires the installed agy CLI"
    install_agy_practice_plugin
    return
  fi
  log "Starting macOS Apple Silicon Layer-A Foundation install..."
  ensure_dirs
  configure_bifrost
  if [[ "${SKIP_RUNTIMES}" != true ]]; then
    install_bifrost_transport
    install_bifrost_catalog pricing https://getbifrost.ai/datasheet
    install_bifrost_catalog model-parameters https://getbifrost.ai/datasheet/model-parameters
  fi
  migrate_legacy_gateway
  install_mise_toolchain
  configure_codebase_memory_caps
  install_uv_tools_and_research
  install_xerj_arm64
  install_runtimes
  setup_fnox_age
  wire_charter_and_runtimes
  install_core_plugins
  install_launchagents
  configure_ollama_resource_caps
  install_optional_bundles

  if [[ "${SKIP_DOCTOR}" != true ]]; then
    if [[ "${WITH_LAUNCHD}" == true ]]; then
      log "Running post-install verification (doctor-mac-foundation.sh)..."
      run_cmd "${SCRIPT_DIR}/doctor-mac-foundation.sh"
    else
      log "Running post-install verification (doctor-mac-foundation.sh --without-launchd)..."
      run_cmd "${SCRIPT_DIR}/doctor-mac-foundation.sh" --without-launchd
    fi
  fi
  log "Foundation bootstrap complete."
  log "For interactive shells, add to ~/.zshrc: eval \"\$(~/.local/bin/mise activate zsh)\""
}

main
