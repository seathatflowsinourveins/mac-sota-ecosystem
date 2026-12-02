#!/usr/bin/env bash
# Idempotent macOS Apple Silicon installer for off-repo creative Antigravity plugins:
#   - touchdesigner-sota-mcp (MIT Core default, disabled by default; optional --td-variant=embody|official)
#   - creative-av-sota-mcp   (disabled by default; optional --with-blender-ableton)
#
# Safe to re-run; resolves & verifies `agy` BEFORE publishing into live AGY discovery
# (~/.gemini/config/plugins/), parses/validates template JSON in a temp staging dir before
# swapping destination, renders exact $HOME launcher paths safely via sys.argv, enforces zero
# hardcoded Linux user-home leaks, sets chmod +x on bin/*.sh, enforces disabled state via native
# `agy plugin disable` on both install and reinstall (rolling back and failing closed if disabled
# state cannot be enforced), and runs `agy plugin validate --strict --json`.
# Bash 3.2 compatible (macOS default /bin/bash).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FOUNDATION_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SRC_PLUGINS_DIR="${FOUNDATION_DIR}/plugins"
TARGET_PLUGINS_DIR="${TARGET_PLUGINS_DIR:-${HOME}/.gemini/config/plugins}"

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
  "${python_bin}" -I - "${template_file}" "${output_file}" "${plugin_dir}" <<'PY'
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
  "${python_bin}" -I - "${json_file}" <<'PY'
import json, pathlib, sys
json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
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

verify_plugins_disabled_in_agy() {
  local agy_bin="$1"
  local python_bin="$2"
  local list_json=""
  if ! list_json="$("${agy_bin}" plugin list --json 2>/dev/null)"; then
    return 1
  fi
  "${python_bin}" -I - "${list_json}" <<'PY'
import json, sys

try:
    entries = json.loads(sys.argv[1])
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

  cp -R "${src_dir}" "${staged_dir}"
  validate_json_file "${staged_dir}/plugin.json" "${PYTHON_BIN}"

  if [[ -d "${staged_dir}/bin" ]]; then
    chmod +x "${staged_dir}/bin/"*.sh
  fi
}

PYTHON_BIN="$(resolve_bin python3)" || {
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
STAGE_ROOT="$(mktemp -d "${TARGET_PLUGINS_DIR}/.creative-plugins-stage.XXXXXX")"
cleanup_stage() {
  rm -rf "${STAGE_ROOT}"
}
trap cleanup_stage EXIT

TD_DST="${TARGET_PLUGINS_DIR}/touchdesigner-sota-mcp"
AV_DST="${TARGET_PLUGINS_DIR}/creative-av-sota-mcp"
TD_STAGED="${STAGE_ROOT}/touchdesigner-sota-mcp"
AV_STAGED="${STAGE_ROOT}/creative-av-sota-mcp"
TD_BACKUP="${STAGE_ROOT}/backup.touchdesigner-sota-mcp"
AV_BACKUP="${STAGE_ROOT}/backup.creative-av-sota-mcp"
TD_SWAPPED=0
AV_SWAPPED=0
TD_HAD_BACKUP=0
AV_HAD_BACKUP=0

rollback_swapped_plugins() {
  if (( AV_SWAPPED == 1 )); then
    rm -rf "${AV_DST}"
    if (( AV_HAD_BACKUP == 1 )) && [[ -e "${AV_BACKUP}" || -L "${AV_BACKUP}" ]]; then
      mv "${AV_BACKUP}" "${AV_DST}" || true
    fi
  fi
  if (( TD_SWAPPED == 1 )); then
    rm -rf "${TD_DST}"
    if (( TD_HAD_BACKUP == 1 )) && [[ -e "${TD_BACKUP}" || -L "${TD_BACKUP}" ]]; then
      mv "${TD_BACKUP}" "${TD_DST}" || true
    fi
  fi
}

# 1. Stage & render touchdesigner-sota-mcp before touching destination
stage_plugin_tree "touchdesigner-sota-mcp" "${STAGE_ROOT}"

case "${TD_VARIANT}" in
  mit)
    render_plugin_dir_token "${TD_STAGED}/mcp_config.json.template" "${TD_STAGED}/mcp_config.json" "${TD_DST}" "${PYTHON_BIN}"
    ;;
  embody)
    printf 'NOTE: Installing MIT dylanroscover/Embody Envoy variant (127.0.0.1:9870). Keep Convoy LAN relay OFF.\n'
    validate_json_file "${TD_STAGED}/variants/mcp_config.embody.json" "${PYTHON_BIN}"
    cp "${TD_STAGED}/variants/mcp_config.embody.json" "${TD_STAGED}/mcp_config.json"
    ;;
  official)
    printf 'NOTE: Explicit opt-in to Derivative official TouchDesigner/TDMCP (http://127.0.0.1:13316/mcp, Non-OSI Shared Use License).\n'
    validate_json_file "${TD_STAGED}/variants/mcp_config.official_tdmcp.json" "${PYTHON_BIN}"
    cp "${TD_STAGED}/variants/mcp_config.official_tdmcp.json" "${TD_STAGED}/mcp_config.json"
    ;;
esac

# 2. Stage & render creative-av-sota-mcp before touching destination
stage_plugin_tree "creative-av-sota-mcp" "${STAGE_ROOT}"

if (( WITH_BLENDER_ABLETON == 1 )); then
  render_plugin_dir_token "${AV_STAGED}/variants/mcp_config.with_blender_ableton.json" "${AV_STAGED}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
else
  render_plugin_dir_token "${AV_STAGED}/mcp_config.json.template" "${AV_STAGED}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
fi

# 3. Verify zero hardcoded Linux user-home leaks in staged plugins before swapping
linux_home_leak="/home/""sota"
if grep -rn "${linux_home_leak}" "${TD_STAGED}" "${AV_STAGED}" >/dev/null 2>&1; then
  printf 'ERROR: hardcoded Linux home path detected in staged creative plugins\n' >&2
  exit 1
fi

# 4. Atomically swap staged plugins into destination (with full rollback on any subsequent failure)
if [[ -e "${TD_DST}" || -L "${TD_DST}" ]]; then
  mv "${TD_DST}" "${TD_BACKUP}"
  TD_HAD_BACKUP=1
fi
if ! mv "${TD_STAGED}" "${TD_DST}"; then
  if (( TD_HAD_BACKUP == 1 )) && [[ -e "${TD_BACKUP}" || -L "${TD_BACKUP}" ]]; then
    mv "${TD_BACKUP}" "${TD_DST}" || true
  fi
  printf 'ERROR: failed to install staged plugin into %s\n' "${TD_DST}" >&2
  exit 1
fi
TD_SWAPPED=1

if [[ -e "${AV_DST}" || -L "${AV_DST}" ]]; then
  mv "${AV_DST}" "${AV_BACKUP}"
  AV_HAD_BACKUP=1
fi
if ! mv "${AV_STAGED}" "${AV_DST}"; then
  if (( AV_HAD_BACKUP == 1 )) && [[ -e "${AV_BACKUP}" || -L "${AV_BACKUP}" ]]; then
    mv "${AV_BACKUP}" "${AV_DST}" || true
  fi
  rollback_swapped_plugins
  printf 'ERROR: failed to install staged plugin into %s\n' "${AV_DST}" >&2
  exit 1
fi
AV_SWAPPED=1

# 5. Enforce & verify default-disabled lifecycle via native `agy plugin disable` on install & reinstall
if (( IS_LIVE_TARGET == 1 )); then
  if ! "${AGY_BIN}" plugin disable touchdesigner-sota-mcp \
    || ! "${AGY_BIN}" plugin disable creative-av-sota-mcp \
    || ! verify_plugins_disabled_in_agy "${AGY_BIN}" "${PYTHON_BIN}"; then
    rollback_swapped_plugins
    printf 'ERROR: failed to enforce disabled-by-default state via %s; rolled back live plugin publication in %s\n' "${AGY_BIN}" "${TARGET_PLUGINS_DIR}" >&2
    exit 1
  fi
fi

# 6. Run strict Antigravity plugin validation
if (( SKIP_VALIDATE == 0 )); then
  if [[ -n "${AGY_BIN}" ]]; then
    printf 'Validating touchdesigner-sota-mcp (variant=%s)...\n' "${TD_VARIANT}"
    "${AGY_BIN}" plugin validate --strict --json "${TD_DST}"
    printf 'Validating creative-av-sota-mcp (with_blender_ableton=%s)...\n' "${WITH_BLENDER_ABLETON}"
    "${AGY_BIN}" plugin validate --strict --json "${AV_DST}"
  else
    printf 'WARN: agy CLI not found; skipped agy plugin validate --strict --json. Run manually after installing agy.\n' >&2
  fi
fi

printf 'Installed creative plugins into %s:\n' "${TARGET_PLUGINS_DIR}"
if (( IS_LIVE_TARGET == 1 )); then
  printf '  - touchdesigner-sota-mcp (disabled=true enforced via agy, variant=%s) -> customization://touchdesigner-sota-mcp\n' "${TD_VARIANT}"
  printf '  - creative-av-sota-mcp (disabled=true enforced via agy, with_blender_ableton=%s) -> customization://creative-av-sota-mcp\n' "${WITH_BLENDER_ABLETON}"
else
  printf '  - touchdesigner-sota-mcp (manifest disabled=true; non-live target dir, variant=%s)\n' "${TD_VARIANT}"
  printf '  - creative-av-sota-mcp (manifest disabled=true; non-live target dir, with_blender_ableton=%s)\n' "${WITH_BLENDER_ABLETON}"
fi
