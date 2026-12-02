#!/usr/bin/env bash
# Idempotent macOS Apple Silicon installer for off-repo creative Antigravity plugins:
#   - touchdesigner-sota-mcp (MIT Core default, disabled by default; optional --td-variant=embody|official)
#   - creative-av-sota-mcp   (disabled by default; optional --with-blender-ableton)
#
# Safe to re-run; renders exact $HOME launcher paths, enforces zero hardcoded Linux user-home leaks,
# sets chmod +x on bin/*.sh, and runs agy plugin validate --strict --json.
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
  "${python_bin}" - "${template_file}" "${output_file}" "${plugin_dir}" <<'PY'
import json, pathlib, sys
src, dst, plugin_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
raw = src.read_text(encoding="utf-8")
rendered = raw.replace("__PLUGIN_DIR__", plugin_dir)
parsed = json.loads(rendered)
dst.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
PY
}

install_plugin_tree() {
  local plugin_name="$1"
  local src_dir="${SRC_PLUGINS_DIR}/${plugin_name}"
  local dst_dir="${TARGET_PLUGINS_DIR}/${plugin_name}"

  if [[ ! -d "${src_dir}" ]]; then
    printf 'ERROR: source plugin directory missing: %s\n' "${src_dir}" >&2
    exit 1
  fi

  mkdir -p "${TARGET_PLUGINS_DIR}"
  rm -rf "${dst_dir}"
  cp -R "${src_dir}" "${dst_dir}"

  if [[ -d "${dst_dir}/bin" ]]; then
    chmod +x "${dst_dir}/bin/"*.sh
  fi
}

PYTHON_BIN="$(resolve_bin python3)" || {
  printf 'ERROR: python3 required for JSON rendering and validation\n' >&2
  exit 1
}

# 1. Install touchdesigner-sota-mcp
install_plugin_tree "touchdesigner-sota-mcp"
TD_DST="${TARGET_PLUGINS_DIR}/touchdesigner-sota-mcp"

case "${TD_VARIANT}" in
  mit)
    render_plugin_dir_token "${TD_DST}/mcp_config.json.template" "${TD_DST}/mcp_config.json" "${TD_DST}" "${PYTHON_BIN}"
    ;;
  embody)
    printf 'NOTE: Installing MIT dylanroscover/Embody Envoy variant (127.0.0.1:9870). Keep Convoy LAN relay OFF.\n'
    cp "${TD_DST}/variants/mcp_config.embody.json" "${TD_DST}/mcp_config.json"
    ;;
  official)
    printf 'NOTE: Explicit opt-in to Derivative official TouchDesigner/TDMCP (http://127.0.0.1:13316/mcp, Non-OSI Shared Use License).\n'
    cp "${TD_DST}/variants/mcp_config.official_tdmcp.json" "${TD_DST}/mcp_config.json"
    ;;
esac

# 2. Install creative-av-sota-mcp
install_plugin_tree "creative-av-sota-mcp"
AV_DST="${TARGET_PLUGINS_DIR}/creative-av-sota-mcp"

if (( WITH_BLENDER_ABLETON == 1 )); then
  render_plugin_dir_token "${AV_DST}/variants/mcp_config.with_blender_ableton.json" "${AV_DST}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
else
  render_plugin_dir_token "${AV_DST}/mcp_config.json.template" "${AV_DST}/mcp_config.json" "${AV_DST}" "${PYTHON_BIN}"
fi

# 3. Verify zero hardcoded Linux user-home leaks in installed plugins
linux_home_leak="/home/""sota"
if grep -rn "${linux_home_leak}" "${TD_DST}" "${AV_DST}" >/dev/null 2>&1; then
  printf 'ERROR: hardcoded Linux home path detected in installed creative plugins\n' >&2
  exit 1
fi

# 4. Run strict Antigravity plugin validation
if (( SKIP_VALIDATE == 0 )); then
  if AGY_BIN="$(resolve_bin agy)"; then
    printf 'Validating touchdesigner-sota-mcp (variant=%s)...\n' "${TD_VARIANT}"
    "${AGY_BIN}" plugin validate --strict --json "${TD_DST}"
    printf 'Validating creative-av-sota-mcp (with_blender_ableton=%s)...\n' "${WITH_BLENDER_ABLETON}"
    "${AGY_BIN}" plugin validate --strict --json "${AV_DST}"
  else
    printf 'WARN: agy CLI not found; skipped agy plugin validate --strict --json. Run manually after installing agy.\n' >&2
  fi
fi

printf 'Installed creative plugins into %s:\n' "${TARGET_PLUGINS_DIR}"
printf '  - touchdesigner-sota-mcp (disabled=true default, variant=%s) -> customization://touchdesigner-sota-mcp\n' "${TD_VARIANT}"
printf '  - creative-av-sota-mcp (disabled=true default, with_blender_ableton=%s) -> customization://creative-av-sota-mcp\n' "${WITH_BLENDER_ABLETON}"
