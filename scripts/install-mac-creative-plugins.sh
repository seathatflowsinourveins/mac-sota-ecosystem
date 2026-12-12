#!/usr/bin/env bash
# Idempotent macOS Apple Silicon installer for off-repo creative Antigravity plugins:
#   - touchdesigner-sota-mcp (MIT Core default, disabled by default; optional --td-variant=embody|official)
#   - creative-av-sota-mcp   (disabled by default; optional --with-blender-ableton)
#
# Safe to re-run; resolves & preflights `agy` BEFORE touching live AGY discovery
# (~/.gemini/config/plugins/), serializes concurrent installers via a kernel-held `fcntl.flock`
# advisory lock on a stable append-only lock file (FD 9, never unlinked; zero stale-lock TOCTOU),
# stages & validates both plugin trees (including `agy plugin validate --strict --json`) BEFORE
# backing up or swapping any live directory, defers signals across rename+ownership updates with
# private-stage fail-safe backup/publish detection, masks INT/TERM/HUP during teardown, terminates
# child process groups (SIGTERM -> bounded wait -> SIGKILL) so descendants cannot outlive
# cancellation, enforces disabled state via native `agy plugin disable` + post-disable
# `agy plugin list --json`, and releases FD 9 only after rollback/cleanup finishes.
# Bash 3.2 compatible (macOS default /bin/bash).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FOUNDATION_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SRC_PLUGINS_DIR="${FOUNDATION_DIR}/plugins"
TARGET_PLUGINS_DIR="${TARGET_PLUGINS_DIR:-${HOME}/.gemini/config/plugins}"
LOCK_TIMEOUT_SECS="${CREATIVE_INSTALL_LOCK_TIMEOUT_SECS:-30}"

TD_VARIANT="mit"
WITH_BLENDER_ABLETON=0
SKIP_VALIDATE=0

usage() {
  cat <<'EOF'
Usage: install-mac-creative-plugins.sh [options]

Options:
  --target-dir=<path>      Override destination plugins directory (default: ~/.gemini/config/plugins)
  --td-variant=<variant>   TouchDesigner MCP config: mit (default) | embody | official
  --with-blender-ableton   Enable Blender (2.3.4) + Ableton (1.5.0) zero-telemetry servers in creative-av-sota-mcp
  --skip-validate          Skip `agy plugin validate --strict --json` (useful on hosts without agy)
  -h, --help               Show this help
EOF
}

for arg in "$@"; do
  case "${arg}" in
    --target-dir=*)
      TARGET_PLUGINS_DIR="${arg#--target-dir=}"
      ;;
    --td-variant=mit|--td-variant=embody|--td-variant=official)
      TD_VARIANT="${arg#--td-variant=}"
      ;;
    --with-blender-ableton)
      WITH_BLENDER_ABLETON=1
      ;;
    --skip-validate)
      SKIP_VALIDATE=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'ERROR: unrecognized option: %s\n' "${arg}" >&2
      usage >&2
      exit 2
      ;;
  esac
done

resolve_bin() {
  local name="$1"
  local candidate
  for candidate in \
    "${HOME}/.local/share/mise/shims/${name}" \
    "${HOME}/.local/bin/${name}" \
    "/opt/homebrew/bin/${name}" \
    "/usr/local/bin/${name}"; do
    if [[ -x "${candidate}" ]]; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  if command -v "${name}" >/dev/null 2>&1; then
    command -v "${name}"
    return 0
  fi
  return 1
}

render_plugin_dir_token() {
  local template_file="$1"
  local output_file="$2"
  local plugin_dir="$3"
  local python_bin="$4"
  validate_json_file "${template_file}" "${python_bin}"
  "${python_bin}" -I - "${template_file}" "${output_file}" "${plugin_dir}" 9>&- <<'PY'
import json, pathlib, sys


def subst_token(obj, token, replacement):
    if isinstance(obj, str):
        return obj.replace(token, replacement)
    if isinstance(obj, list):
        return [subst_token(item, token, replacement) for item in obj]
    if isinstance(obj, dict):
        return {k: subst_token(v, token, replacement) for k, v in obj.items()}
    return obj


src, dst, plugin_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
parsed = json.loads(src.read_text(encoding="utf-8"))
rendered = subst_token(parsed, "__PLUGIN_DIR__", plugin_dir)
dst.write_text(json.dumps(rendered, indent=2) + "\n", encoding="utf-8")
PY
}

validate_json_file() {
  local json_file="$1"
  local python_bin="$2"
  "${python_bin}" -I - "${json_file}" 9>&- <<'PY'
import json, pathlib, re, sys

HOME_LEAK_RE = re.compile(
    r"""(?:^|[^\w.-])(?:/home|/Users)/"""
    r"""[^\s\x00-\x1f\x7f/"'`\\<>()\[\]{},;:$=?*|&#%!~.-]"""
    r"""[^\s\x00-\x1f\x7f/"'`\\<>()\[\]{},;:$=?*|&#%!~]*""",
    re.IGNORECASE,
)


def has_home_leak(obj):
    if isinstance(obj, str):
        return bool(HOME_LEAK_RE.search(obj))
    if isinstance(obj, list):
        return any(has_home_leak(item) for item in obj)
    if isinstance(obj, dict):
        return any(
            (isinstance(k, str) and bool(HOME_LEAK_RE.search(k))) or has_home_leak(v)
            for k, v in obj.items()
        )
    return False


parsed = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if has_home_leak(parsed):
    sys.stderr.write("ERROR: hardcoded user home path detected in staged creative plugins\n")
    sys.exit(1)
PY
}

paths_match_realpath() {
  local path_a="$1"
  local path_b="$2"
  local python_bin="$3"
  "${python_bin}" -I - "${path_a}" "${path_b}" <<'PY'
import os, sys
sys.exit(0 if os.path.realpath(sys.argv[1]) == os.path.realpath(sys.argv[2]) else 1)
PY
}

sleep_short() {
  sleep 0.1 9>&- 2>/dev/null || sleep 1 9>&-
}

ACTIVE_CHILD_PID=""

terminate_active_child() {
  local pid="${ACTIVE_CHILD_PID}"
  [[ -n "${pid}" ]] || return 0
  ACTIVE_CHILD_PID=""
  # Signal the child's dedicated process group (-pgid) as well as pid so descendants
  # (and children inheriting SIG_IGN for SIGINT) cannot outlive cancellation.
  kill -TERM "-${pid}" 2>/dev/null || true
  kill -TERM "${pid}" 2>/dev/null || true
  local attempts=0
  while (( attempts < 25 )) && { kill -0 "-${pid}" 2>/dev/null || kill -0 "${pid}" 2>/dev/null; }; do
    sleep_short
    attempts=$((attempts + 1))
  done
  if kill -0 "-${pid}" 2>/dev/null || kill -0 "${pid}" 2>/dev/null; then
    kill -KILL "-${pid}" 2>/dev/null || true
    kill -KILL "${pid}" 2>/dev/null || true
  fi
  wait "${pid}" 2>/dev/null || true
}

run_interruptible() {
  # Launch in its own session/process group (PGID == $!) and close lock FD 9 so
  # neither the child nor any helper descendant can inherit the advisory flock.
  "${PYTHON_BIN}" -I -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' "$@" 9>&- &
  ACTIVE_CHILD_PID="$!"
  local rc=0
  wait "${ACTIVE_CHILD_PID}" || rc=$?
  ACTIVE_CHILD_PID=""
  return "${rc}"
}

verify_plugins_disabled_in_agy() {
  local agy_bin="$1"
  local python_bin="$2"
  local list_file="${STAGE_ROOT}/agy-plugin-list.json"
  if ! run_interruptible "${agy_bin}" plugin list --json >"${list_file}" 2>/dev/null; then
    return 1
  fi
  "${python_bin}" -I - "${list_file}" 9>&- <<'PY'
import json, pathlib, sys

try:
    entries = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)
if not isinstance(entries, list):
    sys.exit(1)
by_name = {
    entry.get("name"): entry
    for entry in entries
    if isinstance(entry, dict) and isinstance(entry.get("name"), str)
}
for required in ("touchdesigner-sota-mcp", "creative-av-sota-mcp"):
    rec = by_name.get(required)
    if rec is None or rec.get("enabled") is not False:
        sys.exit(1)
sys.exit(0)
PY
}

stage_plugin_tree() {
  local plugin_name="$1"
  local stage_root="$2"
  local src_dir="${SRC_PLUGINS_DIR}/${plugin_name}"
  local staged_dir="${stage_root}/${plugin_name}"

  if [[ ! -d "${src_dir}" ]]; then
    printf 'ERROR: source plugin directory missing: %s\n' "${src_dir}" >&2
    exit 1
  fi

  cp -R "${src_dir}" "${staged_dir}" 9>&-
  validate_json_file "${staged_dir}/plugin.json" "${PYTHON_BIN}"

  if [[ -d "${staged_dir}/bin" ]]; then
    chmod +x "${staged_dir}/bin/"*.sh 9>&-
  fi
}

resolve_python() {
  local cand=""
  local cmd_py=""
  cmd_py="$(command -v python3 2>/dev/null || true)"
  for cand in \
    "${PYTHON_BIN:-}" \
    "${FOUNDATION_DIR}/.venv/bin/python3" \
    "${HOME}/.local/share/mise/shims/python3" \
    "${HOME}/.local/bin/python3" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "${cmd_py}" \
    "/usr/bin/python3"; do
    if [[ -n "${cand}" && -f "${cand}" && -x "${cand}" ]] && "${cand}" -I -c '' >/dev/null 2>&1 </dev/null; then
      printf '%s\n' "${cand}"
      return 0
    fi
  done
  return 1
}

PYTHON_BIN="$(resolve_python)" || {
  printf 'ERROR: python3 required for JSON rendering and validation\n' >&2
  exit 1
}

LIVE_AGY_PLUGINS_DIR="${HOME}/.gemini/config/plugins"
IS_LIVE_TARGET=0
if paths_match_realpath "${TARGET_PLUGINS_DIR}" "${LIVE_AGY_PLUGINS_DIR}" "${PYTHON_BIN}"; then
  IS_LIVE_TARGET=1
fi

AGY_BIN=""
if AGY_BIN="$(resolve_bin agy)"; then
  :
else
  AGY_BIN=""
fi

# 0. Fail closed BEFORE touching live AGY discovery if disabled-by-default state cannot be enforced
# (agy 1.5.20+ tracks plugin enablement in ~/.gemini/config/config.json rather than plugin.json alone)
if (( IS_LIVE_TARGET == 1 )); then
  if [[ -z "${AGY_BIN}" ]]; then
    printf 'ERROR: agy CLI not found; refusing to publish creative plugins into live AGY discovery directory (%s) because disabled-by-default state cannot be enforced without "agy plugin disable". Install agy first (or pass --target-dir=<non-live-path> for offline staging).\n' "${TARGET_PLUGINS_DIR}" >&2
    exit 1
  fi
  if ! "${AGY_BIN}" --version >/dev/null 2>&1; then
    printf 'ERROR: agy CLI at %s is not runnable; refusing to publish creative plugins into live AGY discovery directory (%s) without verifying disabled-by-default enforcement.\n' "${AGY_BIN}" "${TARGET_PLUGINS_DIR}" >&2
    exit 1
  fi
fi

mkdir -p "${TARGET_PLUGINS_DIR}"

LOCK_FILE="${TARGET_PLUGINS_DIR}/.install-mac-creative-plugins.lock"
LOCK_FD_OPEN=0
STAGE_ROOT=""
BACKUP_DIR=""

TD_DST="${TARGET_PLUGINS_DIR}/touchdesigner-sota-mcp"
AV_DST="${TARGET_PLUGINS_DIR}/creative-av-sota-mcp"
TD_STAGED=""
AV_STAGED=""
TD_BACKUP=""
AV_BACKUP=""
STAGED_TD_READY=0
STAGED_AV_READY=0
BACKED_UP_TD=0
BACKED_UP_AV=0
PUBLISHED_TD=0
PUBLISHED_AV=0
INSTALL_COMMITTED=0
DEFER_SIGNAL=0
PENDING_SIGNAL_CODE=0

detach_live_plugin_to_stage() {
  local dst_dir="$1"
  local plugin_name="$2"
  local discard_dir="${STAGE_ROOT}/discard.${plugin_name}.$$.${RANDOM}"
  if [[ -e "${discard_dir}" || -L "${discard_dir}" ]]; then
    rm -rf "${discard_dir}" 9>&- || return 1
  fi
  # Keep FD 9 inherited across live-path mv so kernel flock cannot be released to a
  # successor installer if this shell is SIGKILLed while the rename is in flight.
  mv "${dst_dir}" "${discard_dir}"
}

rollback_plugin() {
  local plugin_name="$1"
  local dst_dir="$2"
  local backup_dir="$3"
  local staged_dir="$4"
  local staged_ready="$5"
  local backed_up="$6"
  local published="$7"

  # Private-stage fail-safe: if a backup exists inside THIS invocation's private BACKUP_DIR,
  # or if THIS invocation's completed staged tree was moved out to dst_dir, account for it
  # even if a signal struck between mv and the ownership flag update.
  local has_backup=0
  if [[ -n "${backup_dir}" ]] && [[ -e "${backup_dir}" || -L "${backup_dir}" ]]; then
    has_backup=1
  fi
  local was_published="${published}"
  if (( was_published == 0 && staged_ready == 1 )) && [[ -n "${staged_dir}" ]] && [[ ! -e "${staged_dir}" && ! -L "${staged_dir}" ]]; then
    was_published=1
  fi

  if (( has_backup == 1 )); then
    if (( was_published == 1 )) && [[ -e "${dst_dir}" || -L "${dst_dir}" ]]; then
      if ! detach_live_plugin_to_stage "${dst_dir}" "${plugin_name}"; then
        printf 'ERROR: rollback failed detaching uncommitted plugin %s (backup preserved at %s)\n' "${dst_dir}" "${backup_dir}" >&2
        return 1
      fi
    fi
    if [[ -e "${dst_dir}" || -L "${dst_dir}" ]]; then
      printf 'ERROR: rollback refused to overwrite unexpected path %s (backup preserved at %s)\n' "${dst_dir}" "${backup_dir}" >&2
      return 1
    fi
    # Keep FD 9 inherited across live-path restore mv so no successor can race restore.
    if ! mv "${backup_dir}" "${dst_dir}"; then
      printf 'ERROR: rollback failed restoring backup %s -> %s (backup preserved)\n' "${backup_dir}" "${dst_dir}" >&2
      return 1
    fi
  elif (( backed_up == 1 )); then
    printf 'ERROR: backup expected at %s is missing during rollback\n' "${backup_dir}" >&2
    return 1
  elif (( was_published == 1 )); then
    if [[ -e "${dst_dir}" || -L "${dst_dir}" ]]; then
      if ! detach_live_plugin_to_stage "${dst_dir}" "${plugin_name}"; then
        printf 'ERROR: rollback failed detaching uncommitted fresh plugin %s\n' "${dst_dir}" >&2
        return 1
      fi
    fi
  fi
  return 0
}

cleanup_and_rollback() {
  local exit_rc=$?
  # Mask INT/TERM/HUP (never reset to default!) so a follow-up signal cannot abort teardown.
  trap '' INT TERM HUP
  trap - EXIT
  terminate_active_child
  local rollback_ok=1
  if (( INSTALL_COMMITTED == 0 )); then
    if ! rollback_plugin "creative-av-sota-mcp" "${AV_DST}" "${AV_BACKUP}" "${AV_STAGED}" "${STAGED_AV_READY}" "${BACKED_UP_AV}" "${PUBLISHED_AV}"; then
      rollback_ok=0
    fi
    if ! rollback_plugin "touchdesigner-sota-mcp" "${TD_DST}" "${TD_BACKUP}" "${TD_STAGED}" "${STAGED_TD_READY}" "${BACKED_UP_TD}" "${PUBLISHED_TD}"; then
      rollback_ok=0
    fi
  fi
  if (( rollback_ok == 1 )); then
    # Recursive rm -rf runs strictly on THIS run's private STAGE_ROOT (never live paths).
    if [[ -n "${STAGE_ROOT}" && -d "${STAGE_ROOT}" ]]; then
      rm -rf "${STAGE_ROOT}" 9>&-
    fi
  else
    printf 'ERROR: rollback incomplete; preserving non-empty backup directory at %s\n' "${BACKUP_DIR}" >&2
  fi
  # Release kernel-held flock ONLY after child reaping, rollback, and stage cleanup finish.
  if (( LOCK_FD_OPEN == 1 )); then
    exec 9>&-
    LOCK_FD_OPEN=0
  fi
  return "${exit_rc}"
}

on_signal() {
  local code="$1"
  if (( DEFER_SIGNAL == 1 )); then
    if (( PENDING_SIGNAL_CODE == 0 )); then
      PENDING_SIGNAL_CODE="${code}"
    fi
    return 0
  fi
  # Ignore further INT/TERM/HUP immediately so follow-up signals cannot kill teardown mid-flight.
  trap '' INT TERM HUP
  terminate_active_child
  exit "${code}"
}

flush_pending_signal() {
  DEFER_SIGNAL=0
  if (( PENDING_SIGNAL_CODE != 0 )); then
    local code="${PENDING_SIGNAL_CODE}"
    PENDING_SIGNAL_CODE=0
    trap '' INT TERM HUP
    terminate_active_child
    exit "${code}"
  fi
}

acquire_lock() {
  # Append mode opens/creates the stable lock inode without ever truncating or replacing it.
  exec 9>>"${LOCK_FILE}"
  LOCK_FD_OPEN=1

  "${PYTHON_BIN}" -I - "${LOCK_TIMEOUT_SECS}" <<'PY' &
import errno, fcntl, os, sys, time

os.setsid()
try:
    timeout = float(sys.argv[1])
except ValueError:
    timeout = 30.0
deadline = time.monotonic() + max(timeout, 0.0)
while True:
    try:
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except OSError as exc:
        if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
            raise
        if time.monotonic() >= deadline:
            sys.exit(2)
        time.sleep(0.05)
PY
  ACTIVE_CHILD_PID="$!"
  local rc=0
  wait "${ACTIVE_CHILD_PID}" || rc=$?
  ACTIVE_CHILD_PID=""
  if (( rc == 0 )); then
    return 0
  fi
  if (( rc == 2 )); then
    printf 'ERROR: timed out waiting for creative plugins installer lock (%s)\n' "${LOCK_FILE}" >&2
  else
    printf 'ERROR: failed to acquire creative plugins installer lock (%s, rc=%s)\n' "${LOCK_FILE}" "${rc}" >&2
  fi
  exit 1
}

trap cleanup_and_rollback EXIT
trap 'on_signal 130' INT
trap 'on_signal 143' TERM

# Acquire kernel-held advisory flock BEFORE staging, validation, backup, or publication.
acquire_lock

STAGE_ROOT="$(mktemp -d "${TARGET_PLUGINS_DIR}/.creative-plugins-stage.XXXXXX" 9>&-)"
BACKUP_DIR="${STAGE_ROOT}/backups"
mkdir -p "${BACKUP_DIR}" 9>&-
TD_STAGED="${STAGE_ROOT}/touchdesigner-sota-mcp"
AV_STAGED="${STAGE_ROOT}/creative-av-sota-mcp"
TD_BACKUP="${BACKUP_DIR}/touchdesigner-sota-mcp"
AV_BACKUP="${BACKUP_DIR}/creative-av-sota-mcp"

# 1. Stage both plugin trees before rendering target-specific __PLUGIN_DIR__ paths
stage_plugin_tree "touchdesigner-sota-mcp" "${STAGE_ROOT}"
stage_plugin_tree "creative-av-sota-mcp" "${STAGE_ROOT}"

# 2. Verify zero hardcoded user-home leaks (/home/<name> or /Users/<name>, bare or nested,
# ASCII or non-ASCII) in staged plugins BEFORE substituting __PLUGIN_DIR__ with the caller's
# target destination path so legitimate /home/<user> or /Users/<user> destinations never false-fail.
home_user_first='[^][:space:][:cntrl:]/"'\''`\<>()[{},;:$=?*|&#%!~.-]'
home_user_rest='[^][:space:][:cntrl:]/"'\''`\<>()[{},;:$=?*|&#%!~]'
home_leak_regex="(^|[^A-Za-z0-9_.-])(/home|/Users)/${home_user_first}${home_user_rest}*"
scan_rc=0
LC_ALL=C grep -rn -i -E "${home_leak_regex}" "${TD_STAGED}" "${AV_STAGED}" 9>&- >/dev/null 2>&1 || scan_rc=$?
if [[ "${scan_rc}" -eq 0 ]]; then
  printf 'ERROR: hardcoded user home path detected in staged creative plugins\n' >&2
  exit 1
elif [[ "${scan_rc}" -ne 1 ]]; then
  printf 'ERROR: staged creative plugin home-path scan failed\n' >&2
  exit 1
fi

# 3. Render touchdesigner-sota-mcp and creative-av-sota-mcp mcp_config.json in private stage
case "${TD_VARIANT}" in
  mit)
    render_plugin_dir_token "${TD_STAGED}/mcp_config.json.template" "${TD_STAGED}/mcp_config.json" "${TD_DST}" "${PYTHON_BIN}"
    ;;
  embody)
    printf 'NOTE: Installing MIT dylanroscover/Embody Envoy variant (127.0.0.1:9870). Keep Convoy LAN relay OFF.\n'
    validate_json_file "${TD_STAGED}/variants/mcp_config.embody.json" "${PYTHON_BIN}"
    cp "${TD_STAGED}/variants/mcp_config.embody.json" "${TD_STAGED}/mcp_config.json" 9>&-
    ;;
  official)
    printf 'NOTE: Explicit opt-in to Derivative official TouchDesigner/TDMCP (http://127.0.0.1:13316/mcp, Non-OSI Shared Use License).\n'
    validate_json_file "${TD_STAGED}/variants/mcp_config.official_tdmcp.json" "${PYTHON_BIN}"
    cp "${TD_STAGED}/variants/mcp_config.official_tdmcp.json" "${TD_STAGED}/mcp_config.json" 9>&-
    ;;
esac
STAGED_TD_READY=1

if (( WITH_BLENDER_ABLETON == 1 )); then
  render_plugin_dir_token "${AV_STAGED}/variants/mcp_config.with_blender_ableton.json" "${AV_STAGED}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
else
  render_plugin_dir_token "${AV_STAGED}/mcp_config.json.template" "${AV_STAGED}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
fi
STAGED_AV_READY=1

validate_staged_plugin_strict() {
  local agy_bin="$1"
  local staged_dir="$2"
  local label="$3"
  local out_file="${STAGE_ROOT}/agy-validate-${label}.json"
  local err_file="${STAGE_ROOT}/agy-validate-${label}.err"
  local rc=0
  run_interruptible "${agy_bin}" plugin validate --strict --json "${staged_dir}" >"${out_file}" 2>"${err_file}" || rc=$?
  if [[ "${rc}" -eq 0 ]]; then
    cat "${out_file}"
    return 0
  fi
  if [[ -s "${out_file}" ]] && "${PYTHON_BIN}" -I - "${out_file}" 9>&- <<'PY' >/dev/null 2>&1
import json, pathlib, sys
doc = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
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
    cat "${out_file}"
    printf 'WARN: %s has only agy 1.5.27+ MCP 64-char prefix-length warning(s) (0 errors)\n' "${label}" >&2
    return 0
  fi
  cat "${out_file}"
  cat "${err_file}" >&2
  return "${rc}"
}

# 4. Run strict Antigravity plugin validation on BOTH staged directories BEFORE touching live dirs
if (( SKIP_VALIDATE == 0 )); then
  if [[ -n "${AGY_BIN}" ]]; then
    printf 'Validating touchdesigner-sota-mcp (variant=%s)...\n' "${TD_VARIANT}"
    validate_staged_plugin_strict "${AGY_BIN}" "${TD_STAGED}" "touchdesigner-sota-mcp"
    printf 'Validating creative-av-sota-mcp (with_blender_ableton=%s)...\n' "${WITH_BLENDER_ABLETON}"
    validate_staged_plugin_strict "${AGY_BIN}" "${AV_STAGED}" "creative-av-sota-mcp"
  else
    printf 'WARN: agy CLI not found; skipped agy plugin validate --strict --json. Run manually after installing agy.\n' >&2
  fi
fi

# 5. Back up BOTH existing live plugin directories BEFORE publishing either staged directory
# Keep FD 9 inherited on all live-path mv calls so kernel flock stays held if parent is SIGKILLed.
if [[ -e "${TD_DST}" || -L "${TD_DST}" ]]; then
  if [[ -e "${TD_BACKUP}" || -L "${TD_BACKUP}" ]]; then
    printf 'ERROR: refusing to back up %s into existing path %s\n' "${TD_DST}" "${TD_BACKUP}" >&2
    exit 1
  fi
  DEFER_SIGNAL=1
  mv "${TD_DST}" "${TD_BACKUP}"
  BACKED_UP_TD=1
  flush_pending_signal
fi
if [[ -e "${AV_DST}" || -L "${AV_DST}" ]]; then
  if [[ -e "${AV_BACKUP}" || -L "${AV_BACKUP}" ]]; then
    printf 'ERROR: refusing to back up %s into existing path %s\n' "${AV_DST}" "${AV_BACKUP}" >&2
    exit 1
  fi
  DEFER_SIGNAL=1
  mv "${AV_DST}" "${AV_BACKUP}"
  BACKED_UP_AV=1
  flush_pending_signal
fi

# 6. Publish BOTH staged plugins into destination (FD 9 inherited; guarded against dir nesting)
if [[ -e "${TD_DST}" || -L "${TD_DST}" ]]; then
  printf 'ERROR: refusing to publish %s into existing destination %s\n' "${TD_STAGED}" "${TD_DST}" >&2
  exit 1
fi
DEFER_SIGNAL=1
mv "${TD_STAGED}" "${TD_DST}"
PUBLISHED_TD=1
flush_pending_signal

if [[ -e "${AV_DST}" || -L "${AV_DST}" ]]; then
  printf 'ERROR: refusing to publish %s into existing destination %s\n' "${AV_STAGED}" "${AV_DST}" >&2
  exit 1
fi
DEFER_SIGNAL=1
mv "${AV_STAGED}" "${AV_DST}"
PUBLISHED_AV=1
flush_pending_signal

# 7. Enforce & verify default-disabled lifecycle via native `agy plugin disable` on install & reinstall
if (( IS_LIVE_TARGET == 1 )); then
  if ! run_interruptible "${AGY_BIN}" plugin disable touchdesigner-sota-mcp \
    || ! run_interruptible "${AGY_BIN}" plugin disable creative-av-sota-mcp \
    || ! verify_plugins_disabled_in_agy "${AGY_BIN}" "${PYTHON_BIN}"; then
    printf 'ERROR: failed to enforce disabled-by-default state via %s; rolling back live plugin publication in %s\n' "${AGY_BIN}" "${TARGET_PLUGINS_DIR}" >&2
    exit 1
  fi
fi

# 8. Commit ONLY after publication, disable enforcement, and post-disable verification ALL succeed
INSTALL_COMMITTED=1
rm -rf "${BACKUP_DIR}" 9>&-

printf 'Installed creative plugins into %s:\n' "${TARGET_PLUGINS_DIR}"
if (( IS_LIVE_TARGET == 1 )); then
  printf '  - touchdesigner-sota-mcp (disabled=true enforced via agy, variant=%s) -> customization://touchdesigner-sota-mcp\n' "${TD_VARIANT}"
  printf '  - creative-av-sota-mcp (disabled=true enforced via agy, with_blender_ableton=%s) -> customization://creative-av-sota-mcp\n' "${WITH_BLENDER_ABLETON}"
else
  printf '  - touchdesigner-sota-mcp (manifest disabled=true; non-live target dir, variant=%s)\n' "${TD_VARIANT}"
  printf '  - creative-av-sota-mcp (manifest disabled=true; non-live target dir, with_blender_ableton=%s)\n' "${WITH_BLENDER_ABLETON}"
fi
