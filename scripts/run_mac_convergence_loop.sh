#!/usr/bin/env bash
# Standalone Mac-native multi-runtime convergence loop & role-aware launcher (M2/M3).
# Separates read-only audit readback (--role audit, default: parallel normal-speed codex/claude
# in an isolated /tmp detached git worktree) from routine authoring/coordination (--role author|coordinate:
# native Antigravity Gemini 4 Neon xhigh by default, with explicit role overrides, reserve/admission
# precheck hook, offline Ollama fallback, and lock-free parallel execution across independent worktrees).
# Strictly Bash 3.2+ compatible (macOS & Linux) and zero hardcoded user home paths.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

TARGET_REPO="${REPO_ROOT}"
STATE_ROOT="${MAC_SOTA_STATE_DIR:-${HOME}/.local/state/mac-sota}"
CONV_DIR="${STATE_ROOT}/convergence"
STATUS_FILE="${CONV_DIR}/loop_status.json"
ONCE="0"
DRY_RUN="0"
FAIL_ON_ADVISORY_GAPS="0"
TIMEOUT_SECS="180"
DISPATCH_HEAVY_CMD=""
ROLE="${MAC_CONVERGENCE_ROLE:-audit}"
AGENT_SELECT="${MAC_CONVERGENCE_AGENT:-auto}"
ORDERING="${MAC_CONVERGENCE_ORDERING:-parallel}"
TASK_PROMPT=""
ADMISSION_CMD="${MAC_CONVERGENCE_ADMISSION_CMD:-}"

usage() {
  cat <<'EOF'
Usage: scripts/run_mac_convergence_loop.sh [options]

Options:
  --target-repo <path>              Git repository / worktree target (default: this repo)
  --role <audit|author|coordinate>  Execution role: read-only audit readback (default) or routine authoring/coordination
  --agent <auto|antigravity|codex|claude>
                                    Runtime selector (default: auto -> audit=codex+claude, author/coordinate=antigravity Gemini 4 Neon xhigh)
  --ordering <parallel|decisive-cautious>
                                    Cross-family audit ordering: parallel (default) or decisive-cautious (Seat 1 codex -> Seat 2 Sentinel claude)
  --prompt <text>                   Task prompt for audit, author, or coordinate (JSON response contract preserved)
  --admission-cmd <cmd>             Optional reserve/admission precheck command run fail-closed before cloud agent launch
  --once                            Execute a single convergence round or role launch and exit
  --dry-run                         Validate target repo, runtimes, launch routing, and status plan without invoking models
  --fail-on-advisory-gaps           Exit 1 if LLM workers report advisory open_gaps (default: ADVISORY_GAPS exit 0)
  --timeout-secs <N>                Per-worker timeout in seconds (default: 180)
  --dispatch-heavy-on-noesis <cmd>  Optional heavy GPU/sim command to dispatch on Noesis (or queue if offline)
  -h, --help                        Show this help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target-repo)
      [ $# -ge 2 ] || { echo "error: --target-repo requires a path" >&2; exit 2; }
      TARGET_REPO="$2"
      shift 2
      ;;
    --role)
      [ $# -ge 2 ] || { echo "error: --role requires audit|author|coordinate" >&2; exit 2; }
      ROLE="$2"
      shift 2
      ;;
    --agent)
      [ $# -ge 2 ] || { echo "error: --agent requires auto|antigravity|codex|claude" >&2; exit 2; }
      AGENT_SELECT="$2"
      shift 2
      ;;
    --ordering)
      [ $# -ge 2 ] || { echo "error: --ordering requires parallel|decisive-cautious" >&2; exit 2; }
      ORDERING="$2"
      shift 2
      ;;
    --prompt)
      [ $# -ge 2 ] || { echo "error: --prompt requires text" >&2; exit 2; }
      TASK_PROMPT="$2"
      shift 2
      ;;
    --admission-cmd)
      [ $# -ge 2 ] || { echo "error: --admission-cmd requires a command" >&2; exit 2; }
      ADMISSION_CMD="$2"
      shift 2
      ;;
    --once)
      ONCE="1"
      shift
      ;;
    --dry-run)
      DRY_RUN="1"
      ONCE="1"
      shift
      ;;
    --fail-on-advisory-gaps)
      FAIL_ON_ADVISORY_GAPS="1"
      shift
      ;;
    --timeout-secs)
      [ $# -ge 2 ] || { echo "error: --timeout-secs requires an integer" >&2; exit 2; }
      TIMEOUT_SECS="$2"
      shift 2
      ;;
    --dispatch-heavy-on-noesis)
      [ $# -ge 2 ] || { echo "error: --dispatch-heavy-on-noesis requires a command" >&2; exit 2; }
      DISPATCH_HEAVY_CMD="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown option '$1'" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "${ROLE}" in
  audit|author|coordinate) ;;
  *)
    echo "error: --role must be audit, author, or coordinate (got '${ROLE}')" >&2
    exit 2
    ;;
esac

case "${AGENT_SELECT}" in
  auto|antigravity|codex|claude) ;;
  *)
    echo "error: --agent must be auto, antigravity, codex, or claude (got '${AGENT_SELECT}')" >&2
    exit 2
    ;;
esac

parse_bounded_decimal() {
  local field_name="$1"
  local raw="$2"
  local min_val="$3"
  local max_val="$4"
  local fail_rc="$5"
  local out_var="$6"
  local max_digits="${7:-3}"
  if [ -z "${raw}" ]; then
    printf 'FAIL-CLOSED: empty_numeric_field (%s=""; expected decimal %s..%s)\n' \
      "${field_name}" "${min_val}" "${max_val}" >&2
    exit "${fail_rc}"
  fi
  local digit_re="^[0-9]{1,${max_digits}}\$"
  if ! [[ "${raw}" =~ ${digit_re} ]]; then
    printf 'FAIL-CLOSED: invalid_or_oversized_numeric (%s=%s; expected bounded 1..%s-digit decimal %s..%s)\n' \
      "${field_name}" "${raw}" "${max_digits}" "${min_val}" "${max_val}" >&2
    exit "${fail_rc}"
  fi
  local parsed=$((10#${raw}))
  if [ "${parsed}" -lt "${min_val}" ] || [ "${parsed}" -gt "${max_val}" ]; then
    printf 'FAIL-CLOSED: numeric_out_of_bounds (%s=%s; allowed %s..%s)\n' \
      "${field_name}" "${raw}" "${min_val}" "${max_val}" >&2
    exit "${fail_rc}"
  fi
  printf -v "${out_var}" '%s' "${parsed}"
}

case "${ORDERING}" in
  parallel|decisive-cautious) ;;
  *)
    echo "error: --ordering must be parallel or decisive-cautious (got '${ORDERING}')" >&2
    exit 2
    ;;
esac

parse_bounded_decimal "--timeout-secs" "${TIMEOUT_SECS}" 1 86400 2 TIMEOUT_SECS 5

AGY_MODEL="${MAC_CONVERGENCE_AGY_MODEL:-gemini-4-neon}"
AGY_EFFORT="${MAC_CONVERGENCE_AGY_EFFORT:-xhigh}"
AGY_MODE="${MAC_CONVERGENCE_AGY_MODE:-}"
if [ -z "${AGY_MODE}" ]; then
  if [ "${ROLE}" = "author" ]; then
    AGY_MODE="auto"
  else
    AGY_MODE="plan"
  fi
fi

CODEX_NATIVE_MODEL="${MAC_CONVERGENCE_CODEX_MODEL:-gpt-6.3-astra}"
CODEX_NATIVE_EFFORT="${MAC_CONVERGENCE_CODEX_EFFORT:-high}"
CODEX_OLLAMA_MODEL="${MAC_CONVERGENCE_CODEX_OLLAMA_MODEL:-gemma4:26b-a4b}"
CODEX_OLLAMA_EFFORT="${MAC_CONVERGENCE_CODEX_OLLAMA_EFFORT:-medium}"
CODEX_SERVICE_TIER="${MAC_CONVERGENCE_CODEX_SERVICE_TIER:-default}"
FAST_MODE_REQ="${MAC_CONVERGENCE_FAST_MODE:-false}"

if [ -n "${MAC_CONVERGENCE_CLAUDE_MODEL:-}" ]; then
  CLAUDE_MODEL="${MAC_CONVERGENCE_CLAUDE_MODEL}"
elif [ "${ROLE}" = "audit" ]; then
  CLAUDE_MODEL="sonnet"
else
  # Default routine Claude authoring to Opus 5.6; <= 50% weekly budget cap governs Fable 5.2 alone.
  CLAUDE_MODEL="claude-opus-5-6"
fi

if [ -n "${MAC_CONVERGENCE_CLAUDE_MAX_TURNS:-}" ]; then
  CLAUDE_MAX_TURNS="${MAC_CONVERGENCE_CLAUDE_MAX_TURNS}"
elif [ "${ROLE}" = "audit" ]; then
  CLAUDE_MAX_TURNS="14"
else
  CLAUDE_MAX_TURNS="24"
fi
CLAUDE_MAX_BUDGET_USD="${MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD:-5.00}"
CLAUDE_STOP_HOOK_BLOCK_CAP="${CLAUDE_CODE_STOP_HOOK_BLOCK_CAP:-8}"

case "${CLAUDE_MAX_TURNS}" in
  ""|*[^0-9]*)
    printf 'FAIL-CLOSED: invalid MAC_CONVERGENCE_CLAUDE_MAX_TURNS (%s); expected positive integer\n' "${CLAUDE_MAX_TURNS}" >&2
    exit 78
    ;;
  *[1-9]*) ;;
  *)
    printf 'FAIL-CLOSED: invalid MAC_CONVERGENCE_CLAUDE_MAX_TURNS (%s); expected positive integer\n' "${CLAUDE_MAX_TURNS}" >&2
    exit 78
    ;;
esac
case "${CLAUDE_STOP_HOOK_BLOCK_CAP}" in
  ""|*[^0-9]*)
    printf 'FAIL-CLOSED: invalid CLAUDE_CODE_STOP_HOOK_BLOCK_CAP (%s); expected positive integer\n' "${CLAUDE_STOP_HOOK_BLOCK_CAP}" >&2
    exit 78
    ;;
  *[1-9]*) ;;
  *)
    printf 'FAIL-CLOSED: invalid CLAUDE_CODE_STOP_HOOK_BLOCK_CAP (%s); expected positive integer\n' "${CLAUDE_STOP_HOOK_BLOCK_CAP}" >&2
    exit 78
    ;;
esac
case "${CLAUDE_MAX_BUDGET_USD}" in
  ""|*[^0-9.]*|*.*.*|.|*.)
    printf 'FAIL-CLOSED: invalid MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD (%s); expected positive USD amount\n' "${CLAUDE_MAX_BUDGET_USD}" >&2
    exit 78
    ;;
  *[1-9]*) ;;
  *)
    printf 'FAIL-CLOSED: invalid MAC_CONVERGENCE_CLAUDE_MAX_BUDGET_USD (%s); expected positive USD amount\n' "${CLAUDE_MAX_BUDGET_USD}" >&2
    exit 78
    ;;
esac

# Fail-closed speed-tier, effort, and 2026-11-30 sunset model guards (ADR-0004).
if [ "${CODEX_SERVICE_TIER}" != "default" ]; then
  printf 'FAIL-CLOSED: non-default Codex service_tier refused (%s); normal speed service_tier="default" is required\n' "${CODEX_SERVICE_TIER}" >&2
  exit 78
fi
case "${FAST_MODE_REQ}" in
  false|0|"") ;;
  *)
    printf 'FAIL-CLOSED: fast mode refused (MAC_CONVERGENCE_FAST_MODE=%s); normal speed is required\n' "${FAST_MODE_REQ}" >&2
    exit 78
    ;;
esac
case "${AGY_EFFORT}" in
  low|medium|high|xhigh|max) ;;
  *)
    printf 'FAIL-CLOSED: invalid AGY effort (%s); expected low|medium|high|xhigh|max\n' "${AGY_EFFORT}" >&2
    exit 78
    ;;
esac
case "${AGY_MODE}" in
  accept-edits|auto|plan) ;;
  *)
    printf 'FAIL-CLOSED: invalid AGY mode (%s); expected accept-edits|auto|plan\n' "${AGY_MODE}" >&2
    exit 78
    ;;
esac
case "${CODEX_NATIVE_EFFORT}" in
  low|medium|high|xhigh) ;;
  *)
    printf 'FAIL-CLOSED: invalid Codex effort (%s); expected low|medium|high|xhigh\n' "${CODEX_NATIVE_EFFORT}" >&2
    exit 78
    ;;
esac
case "${CODEX_OLLAMA_EFFORT}" in
  low|medium|high|xhigh) ;;
  *)
    printf 'FAIL-CLOSED: invalid Codex Ollama effort (%s); expected low|medium|high|xhigh\n' "${CODEX_OLLAMA_EFFORT}" >&2
    exit 78
    ;;
esac

case "${CODEX_NATIVE_MODEL}" in
  gpt-6.3-astra-fast|*-fast)
    printf 'FAIL-CLOSED: fast-tier Codex model slug refused (%s); normal-speed gpt-6.3-astra with service_tier="default" is required\n' "${CODEX_NATIVE_MODEL}" >&2
    exit 78
    ;;
esac

SUNSET_MODEL_REGEX='(^|[^[:alnum:]_])(gemini[-_ ]?4[-_ ]?argon([-_ ]?(low|medium|high|xhigh))?|argon[-_ ]?(low|medium|high|xhigh)|(gemini[-_ ]?pro[-_ ]?orchestrator[-_ ]|orchestrator *[(])argon|gemini[-_ ]?3[._-]8([-_ ]?flash)?|gemini[-_ ]?2[._-]5([._-][[:alnum:]]+)*|gpt[-_ ]?oss[-_ ]?120b|gpt[-_ ]?6[._-]2([._-][[:alnum:]]+)*|(claude[-_ ]?)?(sonnet|opus|haiku)[-_ ]?4([._-][[:alnum:]]+)*|claude[-_ ]?4([._-][[:alnum:]]+)*|(claude[-_ ]?)?fable[-_ ]?5[._-]1([._-][[:alnum:]]+)*)([^[:alnum:]]|$)'
for _model_cand in "${AGY_MODEL}" "${CODEX_NATIVE_MODEL}" "${CODEX_OLLAMA_MODEL}" "${CLAUDE_MODEL}"; do
  if grep -qiE "${SUNSET_MODEL_REGEX}" <<< "${_model_cand}"; then
    printf 'FAIL-CLOSED: retiring 2026-11-30 sunset model slug refused (%s)\n' "${_model_cand}" >&2
    exit 78
  fi
done

# Fail-closed offline eligibility guard before any worktree, router, login probe, or worker launch.
if [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
  case "${AGENT_SELECT}" in
    claude|antigravity)
      printf 'FAIL-CLOSED: explicit cloud agent %s is ineligible when MAC_CONVERGENCE_OFFLINE=1\n' "${AGENT_SELECT}" >&2
      exit 78
      ;;
  esac
fi

TARGET_REPO="$(cd "${TARGET_REPO}" && pwd)"
IS_GIT_REPO="0"
if git -C "${TARGET_REPO}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  IS_GIT_REPO="1"
fi

AUDIT_DIR=""
CREATED_AUDIT_DIR="0"
WORKDIR=""
cleanup() {
  if [ "${CREATED_AUDIT_DIR}" = "1" ] && [ -n "${AUDIT_DIR}" ] && [ -d "${AUDIT_DIR}" ]; then
    if [ "${IS_GIT_REPO}" = "1" ]; then
      git -C "${TARGET_REPO}" worktree remove --force "${AUDIT_DIR}" >/dev/null 2>&1 || rm -rf "${AUDIT_DIR}"
    else
      rm -rf "${AUDIT_DIR}"
    fi
  fi
  if [ -n "${WORKDIR}" ] && [ -d "${WORKDIR}" ]; then
    rm -rf "${WORKDIR}"
  fi
}
trap cleanup EXIT INT TERM

has_bin() {
  command -v "$1" >/dev/null 2>&1
}

resolve_python() {
  local cand
  # Prefer Python 3.11+ with stdlib tomllib (needed by sync_mac_manifest.py on stock macOS where /usr/bin/python3 is 3.9).
  for cand in \
    "${PYTHON_BIN:-}" \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${REPO_ROOT}/.venv/bin/python" \
    /opt/homebrew/bin/python3 \
    "$(command -v python3 2>/dev/null || true)" \
    /usr/bin/python3; do
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import json, tomllib' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  for cand in "${PYTHON_BIN:-}" /opt/homebrew/bin/python3 "$(command -v python3 2>/dev/null || true)" /usr/bin/python3; do
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import json' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  echo "error: no usable python3 interpreter found" >&2
  exit 127
}

PYTHON_BIN="$(resolve_python)"

GOVERNED_CLAUDE_DEFAULT_MODEL="claude-opus-5-6"
GOVERNED_CLAUDE_FABLE_MODEL="claude-fable-5-2"
GOVERNED_FABLE_CAP_SCOPE="fable_only"
GOVERNED_FABLE_WEEKLY_CAP_PCT="50"
GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT="2"
GOVERNED_CLAUDE_ORCA_POOL_MAX="8"
if [ -f "${REPO_ROOT}/UPSTREAM_MAP.toml" ]; then
  GOVERNED_RULES_PARSED="$("${PYTHON_BIN}" - "${REPO_ROOT}/UPSTREAM_MAP.toml" <<'PY'
import re, sys, tomllib

retiring_re = re.compile(
    r"\b(?:gemini[-_ ]?4[-_ ]?argon(?:[-_ ]?(?:low|medium|high|xhigh))?|"
    r"argon[-_ ]?(?:low|medium|high|xhigh)|"
    r"(?:gemini[-_ ]?pro[-_ ]?orchestrator[-_ ]|orchestrator *[(])argon|"
    r"gemini[-_ ]?3[._-]8(?:[-_ ]?flash)?|"
    r"gemini[-_ ]?2[._-]5(?:[._-][a-z0-9]+)*|"
    r"gpt[-_ ]?oss[-_ ]?120b|"
    r"gpt[-_ ]?6[._-]2(?:[._-][a-z0-9]+)*|"
    r"(?:claude[-_ ]?)?(?:sonnet|opus|haiku)[-_ ]?4(?:[._-][a-z0-9]+)*|"
    r"claude[-_ ]?4(?:[._-][a-z0-9]+)*|"
    r"(?:claude[-_ ]?)?fable[-_ ]?5[._-]1(?:[._-][a-z0-9]+)*)(?:\b|_)",
    re.IGNORECASE,
)

try:
    with open(sys.argv[1], "rb") as fh:
        rules = tomllib.load(fh).get("rules", {})
    if not isinstance(rules, dict):
        raise ValueError("rules_not_dict")
    default_m = rules.get("claude_default_model")
    fable_m = rules.get("claude_fable_model")
    cap_scope = rules.get("claude_fable_weekly_cap_scope")
    cap_pct = rules.get("claude_fable_weekly_cap_pct")
    op_accts = rules.get("claude_active_accounts_operational_default")
    pools = rules.get("orca_managed_account_pools")
    orca_claude_max = pools.get("claude") if isinstance(pools, dict) else None
except Exception as exc:
    print(f"FAIL-CLOSED: upstream_map_parse_error ({type(exc).__name__})", file=sys.stderr)
    sys.exit(2)

if (
    not isinstance(default_m, str)
    or not default_m.strip()
    or default_m != default_m.strip()
    or default_m == "claude-fable-5-2"
    or "fable" in default_m.lower()
    or retiring_re.search(default_m)
    or not isinstance(fable_m, str)
    or not fable_m.strip()
    or fable_m != fable_m.strip()
    or default_m == fable_m
    or retiring_re.search(fable_m)
    or cap_scope != "fable_only"
    or type(cap_pct) is not int
    or not (1 <= cap_pct <= 50)
    or type(orca_claude_max) is not int
    or not (1 <= orca_claude_max <= 8)
    or type(op_accts) is not int
    or not (1 <= op_accts <= orca_claude_max)
):
    print(
        f"FAIL-CLOSED: upstream_map_policy_violation ("
        f"default={default_m!r}, fable={fable_m!r}, scope={cap_scope!r}, "
        f"cap_pct={cap_pct!r}, op_accts={op_accts!r}, orca_claude_max={orca_claude_max!r})",
        file=sys.stderr,
    )
    sys.exit(78)

print(default_m)
print(fable_m)
print(cap_scope)
print(cap_pct)
print(op_accts)
print(orca_claude_max)
PY
)" || exit $?
  {
    IFS= read -r GOVERNED_CLAUDE_DEFAULT_MODEL || true
    IFS= read -r GOVERNED_CLAUDE_FABLE_MODEL || true
    IFS= read -r GOVERNED_FABLE_CAP_SCOPE || true
    IFS= read -r GOVERNED_FABLE_WEEKLY_CAP_PCT || true
    IFS= read -r GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT || true
    IFS= read -r GOVERNED_CLAUDE_ORCA_POOL_MAX || true
  } <<EOF
${GOVERNED_RULES_PARSED}
EOF
fi
if [ -z "${MAC_CONVERGENCE_CLAUDE_MODEL:-}" ] && [ "${ROLE}" != "audit" ]; then
  CLAUDE_MODEL="${GOVERNED_CLAUDE_DEFAULT_MODEL}"
fi

revalidate_governed_upstream_rules() {
  if [ -z "${GOVERNED_CLAUDE_DEFAULT_MODEL}" ] || [ "${GOVERNED_CLAUDE_DEFAULT_MODEL}" = "${GOVERNED_CLAUDE_FABLE_MODEL}" ] || [[ "${GOVERNED_CLAUDE_DEFAULT_MODEL}" == *[Ff][Aa][Bb][Ll][Ee]* ]]; then
    printf 'FAIL-CLOSED: invalid_governed_claude_default_model (%s)\n' "${GOVERNED_CLAUDE_DEFAULT_MODEL}" >&2
    exit 78
  fi
  if [ -z "${GOVERNED_CLAUDE_FABLE_MODEL}" ] || [ "${GOVERNED_FABLE_CAP_SCOPE}" != "fable_only" ]; then
    printf 'FAIL-CLOSED: invalid_governed_fable_policy (model=%s scope=%s)\n' "${GOVERNED_CLAUDE_FABLE_MODEL}" "${GOVERNED_FABLE_CAP_SCOPE}" >&2
    exit 78
  fi
  for _gov_model in "${GOVERNED_CLAUDE_DEFAULT_MODEL}" "${GOVERNED_CLAUDE_FABLE_MODEL}" "${CLAUDE_MODEL}"; do
    if grep -qiE "${SUNSET_MODEL_REGEX}" <<< "${_gov_model}"; then
      printf 'FAIL-CLOSED: retiring_governed_model_slug (%s)\n' "${_gov_model}" >&2
      exit 78
    fi
  done
  parse_bounded_decimal "UPSTREAM_MAP.rules.claude_fable_weekly_cap_pct" "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" 1 50 78 GOVERNED_FABLE_WEEKLY_CAP_PCT 3
  parse_bounded_decimal "UPSTREAM_MAP.rules.orca_managed_account_pools.claude" "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" 1 8 78 GOVERNED_CLAUDE_ORCA_POOL_MAX 3
  parse_bounded_decimal "UPSTREAM_MAP.rules.claude_active_accounts_operational_default" "${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}" 1 "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" 78 GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT 3
}

revalidate_governed_upstream_rules

GUARDRAIL_ENFORCED="0"
GUARDRAIL_IS_FABLE="0"
GUARDRAIL_FABLE_WEEKLY_PCT=""
GUARDRAIL_ACTIVE_ACCOUNTS="${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}"
GUARDRAIL_EXPANSION_ENABLED="0"
GUARDRAIL_EXPANSION_ACTIVE="0"
ADMISSION_EXECUTED="0"
ADMISSION_EXIT_CODE=""
ADMISSION_STATUS="not_requested"
if [ -n "${ADMISSION_CMD}" ]; then
  ADMISSION_STATUS="configured_not_run"
fi

run_with_timeout() {
  local secs="$1"
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout "${secs}" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then
    gtimeout "${secs}" "$@"
  else
    # Portable stdlib Python timeout fallback (stock macOS has neither GNU timeout nor gtimeout).
    # Uses `-c` rather than heredoc stdin so piped prompts (e.g., `claude -p`) pass through intact.
    "${PYTHON_BIN}" -c 'import subprocess, sys
timeout_s = float(sys.argv[1])
try:
    sys.exit(subprocess.run(sys.argv[2:], timeout=timeout_s, check=False).returncode)
except subprocess.TimeoutExpired:
    sys.exit(124)' "${secs}" "$@"
  fi
}

CODEX_AVAIL="false"; has_bin codex && CODEX_AVAIL="true"
CLAUDE_AVAIL="false"; has_bin claude && CLAUDE_AVAIL="true"
AGY_AVAIL="false"; has_bin agy && AGY_AVAIL="true"

ROUTER_PROBE_SCRIPT="${SCRIPT_DIR}/model_router_probe.sh"

resolve_router_selection() {
  local probe_mode_flag="${1:-}"
  local out_file="${2:-}"
  local raw_probe="" probe_rc=0
  if [ -x "${ROUTER_PROBE_SCRIPT}" ]; then
    set +e
    if [ -n "${probe_mode_flag}" ]; then
      raw_probe="$(PYTHON_BIN="${PYTHON_BIN}" bash "${ROUTER_PROBE_SCRIPT}" "${probe_mode_flag}")"
    else
      raw_probe="$(PYTHON_BIN="${PYTHON_BIN}" bash "${ROUTER_PROBE_SCRIPT}")"
    fi
    probe_rc=$?
    set -e
    if [ "${probe_rc}" -ne 0 ]; then
      printf 'error: model_router_probe.sh failed closed (rc=%s)\n' "${probe_rc}" >&2
      exit "${probe_rc}"
    fi
  else
    # Fallback only if model_router_probe.sh is absent
    local fb_ollama="${LOCAL_OLLAMA_URL:-http://127.0.0.1:11434}"
    local fb_health="${fb_ollama%/}/api/tags"
    local fb_route="native_oauth" fb_ep=""
    if curl -fsS --noproxy '*' --max-time 1.5 -o /dev/null "${fb_health}" 2>/dev/null; then
      fb_route="local_ollama"
      fb_ep="${fb_ollama%/}"
    fi
    raw_probe="$("${PYTHON_BIN}" -c 'import json,sys; print(json.dumps({"schema_version":"mac-sota.model-router-probe.v1","active_route":sys.argv[1],"active_endpoint":sys.argv[2] or None}))' "${fb_route}" "${fb_ep}")"
  fi
  if [ -n "${out_file}" ]; then
    printf '%s\n' "${raw_probe}" > "${out_file}"
  fi
  printf '%s' "${raw_probe}"
}

enforce_claude_budget_guardrail() {
  revalidate_governed_upstream_rules

  local claude_selected=0
  if [ "${AGENT_SELECT}" = "claude" ]; then
    claude_selected=1
  elif [ "${ROLE}" = "audit" ] && [ "${AGENT_SELECT}" = "auto" ]; then
    claude_selected=1
  fi

  local weekly_pct_provided=0
  local weekly_pct_val=""
  local claude_weekly_pct_val=""
  local active_accts_val="${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}"
  local fable_accts_val=""
  local expand_flag="${MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS:-0}"

  if [ "${MAC_CONVERGENCE_CLAUDE_WEEKLY_PCT+set}" = "set" ]; then
    parse_bounded_decimal "MAC_CONVERGENCE_CLAUDE_WEEKLY_PCT" "${MAC_CONVERGENCE_CLAUDE_WEEKLY_PCT}" 0 100 78 claude_weekly_pct_val 3
    : "${claude_weekly_pct_val}"
  fi
  if [ "${MAC_CONVERGENCE_FABLE_WEEKLY_PCT+set}" = "set" ]; then
    parse_bounded_decimal "MAC_CONVERGENCE_FABLE_WEEKLY_PCT" "${MAC_CONVERGENCE_FABLE_WEEKLY_PCT}" 0 100 78 weekly_pct_val 3
    weekly_pct_provided=1
    GUARDRAIL_FABLE_WEEKLY_PCT="${weekly_pct_val}"
  else
    GUARDRAIL_FABLE_WEEKLY_PCT=""
  fi
  if [ "${MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS+set}" = "set" ]; then
    parse_bounded_decimal "MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS" "${MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS}" 1 "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" 78 active_accts_val 3
  fi
  if [ "${MAC_CONVERGENCE_FABLE_ACTIVE_ACCOUNTS+set}" = "set" ]; then
    parse_bounded_decimal "MAC_CONVERGENCE_FABLE_ACTIVE_ACCOUNTS" "${MAC_CONVERGENCE_FABLE_ACTIVE_ACCOUNTS}" 1 "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" 78 fable_accts_val 3
    if [ "${MAC_CONVERGENCE_CLAUDE_ACTIVE_ACCOUNTS+set}" != "set" ]; then
      active_accts_val="${fable_accts_val}"
    fi
  fi

  if [ "${expand_flag}" = "1" ]; then
    GUARDRAIL_EXPANSION_ENABLED="1"
  else
    GUARDRAIL_EXPANSION_ENABLED="0"
  fi
  GUARDRAIL_ACTIVE_ACCOUNTS="${active_accts_val}"

  if [ "${claude_selected}" -ne 1 ] || [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
    GUARDRAIL_ENFORCED="0"
    GUARDRAIL_IS_FABLE="0"
    GUARDRAIL_EXPANSION_ACTIVE="0"
    return 0
  fi

  GUARDRAIL_ENFORCED="1"
  local is_fable=0
  if [[ "${CLAUDE_MODEL}" == *[Ff][Aa][Bb][Ll][Ee]* ]] || [ "${CLAUDE_MODEL}" = "${GOVERNED_CLAUDE_FABLE_MODEL}" ]; then
    is_fable=1
  fi
  GUARDRAIL_IS_FABLE="${is_fable}"

  if [ "${active_accts_val}" -gt "${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}" ]; then
    if [ "${expand_flag}" != "1" ]; then
      printf 'FAIL-CLOSED: claude_accounts_expansion_required (current operational default is %s active Claude accounts until more are needed; got %s; set MAC_CONVERGENCE_EXPAND_CLAUDE_ACCOUNTS=1 within 1..%s Orca pool to expand)\n' \
        "${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}" "${active_accts_val}" "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" >&2
      exit 78
    fi
    GUARDRAIL_EXPANSION_ACTIVE="1"
  else
    GUARDRAIL_EXPANSION_ACTIVE="0"
  fi

  if [ "${is_fable}" -eq 1 ] && [ "${ROLE}" = "audit" ]; then
    printf 'FAIL-CLOSED: sentinel_fable_prohibited (%s is prohibited for audit/Sentinel reviews even within the <= %s%% weekly cap; use %s or sonnet)\n' \
      "${CLAUDE_MODEL}" "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" "${GOVERNED_CLAUDE_DEFAULT_MODEL}" >&2
    exit 78
  fi
  # <= 50% weekly budget cap applies strictly to Fable (claude-fable-5-2 alone), NOT claude-opus-5-6/claude-sonnet-5-6.
  # Explicit bounded MAC_CONVERGENCE_FABLE_WEEKLY_PCT check ALWAYS applies even when MAC_CONVERGENCE_ADMISSION_CMD is nonempty.
  if [ "${is_fable}" -eq 1 ]; then
    if [ "${weekly_pct_provided}" -ne 1 ]; then
      printf 'FAIL-CLOSED: missing_fable_weekly_pct (%s requires explicit bounded MAC_CONVERGENCE_FABLE_WEEKLY_PCT <= %s%% even when MAC_CONVERGENCE_ADMISSION_CMD/--admission-cmd is set; scope=%s)\n' \
        "${CLAUDE_MODEL}" "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" "${GOVERNED_FABLE_CAP_SCOPE}" >&2
      exit 78
    fi
    if [ "${weekly_pct_val}" -gt "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" ]; then
      printf 'FAIL-CLOSED: fable_weekly_cap_exceeded (%s weekly budget cap exceeded: %s%% > %s%% limit; scope=%s per UPSTREAM_MAP.toml / ADR-0004)\n' \
        "${CLAUDE_MODEL}" "${weekly_pct_val}" "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" "${GOVERNED_FABLE_CAP_SCOPE}" >&2
      exit 78
    fi
  fi
}

if [ "${DRY_RUN}" = "1" ]; then
  enforce_claude_budget_guardrail
  if [ -n "${ADMISSION_CMD}" ]; then
    ADMISSION_STATUS="not_run_dry_run"
  fi
  DRY_ROUTER_JSON="$(resolve_router_selection "--dry-run")"
  "${PYTHON_BIN}" - \
    "${TARGET_REPO}" "${IS_GIT_REPO}" "${STATUS_FILE}" \
    "${CODEX_AVAIL}" "${CLAUDE_AVAIL}" "${AGY_AVAIL}" \
    "${TIMEOUT_SECS}" "${DISPATCH_HEAVY_CMD}" "${DRY_ROUTER_JSON}" \
    "${ROLE}" "${AGENT_SELECT}" "${ORDERING}" \
    "${AGY_MODEL}" "${AGY_EFFORT}" "${AGY_MODE}" \
    "${CODEX_NATIVE_MODEL}" "${CODEX_NATIVE_EFFORT}" \
    "${CODEX_OLLAMA_MODEL}" "${CODEX_OLLAMA_EFFORT}" \
    "${CLAUDE_MODEL}" \
    "${GUARDRAIL_ENFORCED}" "${GUARDRAIL_IS_FABLE}" \
    "${GOVERNED_CLAUDE_FABLE_MODEL}" "${GOVERNED_FABLE_CAP_SCOPE}" \
    "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" "${GUARDRAIL_FABLE_WEEKLY_PCT}" \
    "${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}" "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" \
    "${GUARDRAIL_ACTIVE_ACCOUNTS}" "${GUARDRAIL_EXPANSION_ENABLED}" "${GUARDRAIL_EXPANSION_ACTIVE}" \
    "${ADMISSION_CMD:+1}" "${ADMISSION_EXECUTED}" "${ADMISSION_EXIT_CODE}" "${ADMISSION_STATUS}" \
    "${CLAUDE_MAX_TURNS}" "${CLAUDE_MAX_BUDGET_USD}" "${CLAUDE_STOP_HOOK_BLOCK_CAP}" <<'PY'
import json, pathlib, re, shutil, subprocess, sys
from datetime import datetime, timezone

(
    target,
    is_git,
    status_file,
    codex_ok,
    claude_ok,
    agy_ok,
    timeout_s,
    heavy_cmd,
    router_raw,
    role,
    agent_select,
    ordering,
    agy_model,
    agy_effort,
    agy_mode,
    codex_model,
    codex_effort,
    codex_ollama_model,
    codex_ollama_effort,
    claude_model,
    guard_enforced,
    guard_is_fable,
    gov_fable_model,
    gov_fable_scope,
    gov_fable_cap_pct,
    guard_fable_pct,
    gov_op_accts,
    gov_pool_max,
    guard_active_accts,
    guard_expand_enabled,
    guard_expand_active,
    adm_configured,
    adm_executed,
    adm_exit_code,
    adm_status,
    claude_max_turns,
    claude_max_budget_usd,
    claude_stop_cap,
) = sys.argv[1:39]
router_doc = json.loads(router_raw)
forbidden_ports = {4001, 4002, 7496, 7497, 8796, 8798, 9223}
probe_mode = "measured"
open_hits = []
if sys.platform != "darwin" and pathlib.Path("/mnt/z/noesis").is_dir():
    probe_mode = "skipped_on_noesis_broker_host"
else:
    lsof_bin = shutil.which("lsof") or ("/usr/sbin/lsof" if pathlib.Path("/usr/sbin/lsof").is_file() else None)
    ss_bin = shutil.which("ss") or ("/usr/sbin/ss" if pathlib.Path("/usr/sbin/ss").is_file() else None)
    if lsof_bin:
        r = subprocess.run([lsof_bin, "-nP", "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True, check=False)
        if r.returncode > 1 or (r.returncode == 1 and (r.stdout.strip() or r.stderr.strip())):
            probe_mode = f"probe_failed:lsof_rc_{r.returncode}"
        else:
            for line in r.stdout.splitlines():
                m = re.search(r"TCP\s+\S+:(\d+)\s+\(LISTEN\)", line)
                if m and int(m.group(1)) in forbidden_ports:
                    open_hits.append(int(m.group(1)))
    elif ss_bin:
        r = subprocess.run([ss_bin, "-lntH"], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            probe_mode = f"probe_failed:ss_rc_{r.returncode}"
        else:
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    _, _, port_s = parts[3].rpartition(":")
                    if port_s.isdigit() and int(port_s) in forbidden_ports:
                        open_hits.append(int(port_s))
    else:
        probe_mode = "unavailable_no_lsof_or_ss"
open_hits = sorted(set(open_hits))
probe_failed = probe_mode.startswith(("probe_failed", "unavailable"))
codex_sandbox = "workspace-write" if role == "author" else "read-only"
claude_perm = "auto" if role == "author" else "plan"
op_accts_i = int(gov_op_accts)
active_accts_i = int(guard_active_accts)
expand_active_b = guard_expand_active == "1"
doc = {
    "schema_version": "mac.convergence-loop-status.v1",
    "mode": "dry_run",
    "role": role,
    "agent_requested": agent_select,
    "ordering": ordering,
    "sentinel_rubric_active": role == "audit",
    "claude_outer_budgets": {
        "max_turns": int(claude_max_turns),
        "max_budget_usd": claude_max_budget_usd,
        "stop_hook_block_cap": int(claude_stop_cap),
    },
    "parallel_independent_worktrees": True,
    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "target_repo": target,
    "is_git_repo": is_git == "1",
    "status_file": status_file,
    "mac_broker_ports": len(open_hits) if probe_mode == "measured" else None,
    "mac_broker_port_hits": open_hits,
    "mac_broker_ports_probe": probe_mode,
    "timeout_secs": int(timeout_s),
    "active_model_route": router_doc.get("active_route"),
    "active_model_endpoint": router_doc.get("active_endpoint"),
    "router_probe": router_doc,
    "runtimes_detected": {
        "antigravity": agy_ok == "true",
        "codex": codex_ok == "true",
        "claude": claude_ok == "true",
    },
    "claude_budget_guardrail": {
        "enforced": guard_enforced == "1",
        "claude_model": claude_model,
        "is_fable_launch": guard_is_fable == "1",
        "fable_model": gov_fable_model,
        "fable_cap_scope": gov_fable_scope,
        "fable_weekly_cap_pct": int(gov_fable_cap_pct),
        "fable_weekly_pct": int(guard_fable_pct) if guard_fable_pct != "" else None,
        "operational_default_accounts": op_accts_i,
        "orca_pool_max_accounts": int(gov_pool_max),
        "active_accounts": active_accts_i,
        "expansion_enabled": guard_expand_enabled == "1",
        "expansion_active": expand_active_b,
        "account_pool_state": f"expanded_{op_accts_i}_to_{active_accts_i}" if expand_active_b else "operational_default",
    },
    "admission_gate": {
        "configured": adm_configured == "1",
        "executed": adm_executed == "1",
        "exit_code": int(adm_exit_code) if adm_exit_code != "" else None,
        "status": adm_status,
        "fable_weekly_pct_still_required": True,
    },
    "launch_routing": {
        "routine_native": [
            "agy",
            "--model",
            agy_model,
            "--effort",
            agy_effort,
            "--mode",
            agy_mode,
            "--print",
        ],
        "orca_worker_selector": [
            "--agent",
            "antigravity",
            "--model",
            f"{agy_model}-{agy_effort}",
        ],
        "codex_native": [
            "codex",
            "exec",
            "--sandbox",
            codex_sandbox,
            "--ephemeral",
            "-C",
            target,
            "-m",
            codex_model,
            "-c",
            'service_tier="default"',
            "-c",
            "features.fast_mode=false",
            "-c",
            f'model_reasoning_effort="{codex_effort}"',
        ],
        "codex_local_ollama": [
            "codex",
            "exec",
            "--sandbox",
            codex_sandbox,
            "--ephemeral",
            "-C",
            target,
            "-m",
            codex_ollama_model,
            "-c",
            'service_tier="default"',
            "-c",
            "features.fast_mode=false",
            "-c",
            f'model_reasoning_effort="{codex_ollama_effort}"',
            "-c",
            'model_provider="ollama"',
        ],
        "claude_normal_speed": [
            "claude",
            "-p",
            "--permission-mode",
            claude_perm,
            "--max-turns",
            claude_max_turns,
            "--max-budget-usd",
            claude_max_budget_usd,
            "--settings",
            '{"fastMode":false}',
            "--no-session-persistence",
            "--model",
            claude_model,
        ],
    },
    "heavy_noesis_dispatch_requested": bool(heavy_cmd),
    "verdict": "DRY_RUN_OK" if (not open_hits and not probe_failed) else "FAIL",
}
print(json.dumps(doc, indent=2, allow_nan=False))
if open_hits or probe_failed:
    sys.exit(78)
PY
  exit $?
fi

mkdir -p "${CONV_DIR}"
UTC_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORKDIR="$(mktemp -d "/tmp/mac_conv_work_${UTC_STAMP}_XXXXXX")"

if [ "${ROLE}" = "audit" ] && [ "${IS_GIT_REPO}" = "1" ]; then
  AUDIT_DIR="$(mktemp -d "/tmp/mac_conv_wt_${UTC_STAMP}_XXXXXX")"
  CREATED_AUDIT_DIR="1"
  rm -rf "${AUDIT_DIR}"
  git -C "${TARGET_REPO}" worktree add --detach --quiet "${AUDIT_DIR}" HEAD
else
  AUDIT_DIR="${TARGET_REPO}"
  CREATED_AUDIT_DIR="0"
fi

RESPONSE_CONTRACT="Return ONLY a compact JSON object with keys: open_gaps (list of concise strings, max 6), verdict (PASS or WARN), summary (1-2 sentences)."
SENTINEL_AUDIT_RUBRIC="Operate under a low-openness, low-agreeableness Sentinel critique rubric: treat every claim, doc statement, and green check as unverified until corroborated by exact file:line or command evidence; reject sycophantic softening or unsupported agreement; flag concrete regressions, security/hygiene gaps (loopback-only binds, zero hardcoded home paths, zero secrets), and upstream drift."
DEFAULT_AUDIT_PROMPT="Strictly READ-ONLY engineering & architecture Sentinel audit of the current directory (NEVER edit files). ${SENTINEL_AUDIT_RUBRIC} ${RESPONSE_CONTRACT}"
DEFAULT_COORDINATE_PROMPT="Coordinate worktree plan and verification read-only in the current workspace. ${RESPONSE_CONTRACT}"
DEFAULT_AUTHOR_PROMPT="Execute the requested routine authoring task in the current workspace. ${RESPONSE_CONTRACT}"
if [ -n "${TASK_PROMPT}" ]; then
  if [ "${ROLE}" = "audit" ]; then
    PROMPT="${TASK_PROMPT}

Strictly READ-ONLY (NEVER edit files). ${SENTINEL_AUDIT_RUBRIC} ${RESPONSE_CONTRACT}"
  elif [ "${ROLE}" = "coordinate" ]; then
    PROMPT="${TASK_PROMPT}

Coordinate read-only in the current workspace. ${RESPONSE_CONTRACT}"
  else
    PROMPT="${TASK_PROMPT}

${RESPONSE_CONTRACT}"
  fi
elif [ "${ROLE}" = "audit" ]; then
  PROMPT="${DEFAULT_AUDIT_PROMPT}"
elif [ "${ROLE}" = "coordinate" ]; then
  PROMPT="${DEFAULT_COORDINATE_PROMPT}"
else
  PROMPT="${DEFAULT_AUTHOR_PROMPT}"
fi
CLAUDE_PROMPT="${PROMPT}"

ROUTER_PROBE_FILE="${WORKDIR}/router_probe.json"
resolve_router_selection "" "${ROUTER_PROBE_FILE}" >/dev/null
ROUTER_SELECTION="$("${PYTHON_BIN}" - "${ROUTER_PROBE_FILE}" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
print(doc.get("active_route") or "native_oauth")
print(doc.get("active_endpoint") or "")
PY
)"
{
  IFS= read -r ROUTER_ROUTE || true
  IFS= read -r ROUTER_ENDPOINT || true
} <<EOF
${ROUTER_SELECTION}
EOF

run_admission_gate() {
  enforce_claude_budget_guardrail
  if [ -z "${ADMISSION_CMD}" ]; then
    ADMISSION_EXECUTED="0"
    ADMISSION_EXIT_CODE=""
    ADMISSION_STATUS="not_requested"
    return 0
  fi
  local adm_rc=0
  set +e
  bash -c "${ADMISSION_CMD}" >/dev/null 2>&1
  adm_rc=$?
  set -e
  ADMISSION_EXECUTED="1"
  ADMISSION_EXIT_CODE="${adm_rc}"
  if [ "${adm_rc}" -ne 0 ]; then
    ADMISSION_STATUS="held"
    printf 'HOLD: admission precheck refused launch (exit=%s)\n' "${adm_rc}" >&2
    exit "${adm_rc}"
  fi
  ADMISSION_STATUS="passed"
}

run_agy_worker() {
  if [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
    printf '0 skipped_offline\n' > "${WORKDIR}/antigravity.meta"
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"antigravity ineligible when MAC_CONVERGENCE_OFFLINE=1"}\n' > "${WORKDIR}/antigravity.out"
    return 0
  fi
  if [ "${AGY_AVAIL}" != "true" ]; then
    printf '0 skipped_not_installed\n' > "${WORKDIR}/antigravity.meta"
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"agy not installed"}\n' > "${WORKDIR}/antigravity.out"
    return 0
  fi
  local rc=0 mode="antigravity_native_${ROLE}"
  set +e
  (
    cd "${AUDIT_DIR}" && \
    run_with_timeout "${TIMEOUT_SECS}" agy \
      --model "${AGY_MODEL}" \
      --effort "${AGY_EFFORT}" \
      --mode "${AGY_MODE}" \
      --print "${PROMPT}"
  ) >"${WORKDIR}/antigravity.out" 2>"${WORKDIR}/antigravity.err"
  rc=$?
  set -e
  printf '%s %s\n' "${rc}" "${mode}" > "${WORKDIR}/antigravity.meta"
}

run_codex_bg() {
  local sandbox_mode="read-only"
  local mode_suffix="readonly"
  if [ "${ROLE}" = "author" ]; then
    sandbox_mode="workspace-write"
    mode_suffix="author"
  elif [ "${ROLE}" = "coordinate" ]; then
    sandbox_mode="read-only"
    mode_suffix="coordinate"
  fi
  if [ "${CODEX_AVAIL}" != "true" ]; then
    printf '0 skipped_not_installed\n' > "${WORKDIR}/codex.meta"
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"codex not installed"}\n' > "${WORKDIR}/codex.out"
    return 0
  fi
  local rc=0 mode="codex_${mode_suffix}"
  set +e
  if [ "${MAC_CONVERGENCE_OFFLINE:-0}" != "1" ] && [ "${MAC_CONVERGENCE_PREFER_ROUTER:-0}" != "1" ] && codex login status >/dev/null 2>&1; then
    mode="codex_native_oauth_${mode_suffix}"
    run_with_timeout "${TIMEOUT_SECS}" codex exec \
      --sandbox "${sandbox_mode}" --ephemeral -C "${AUDIT_DIR}" \
      -m "${CODEX_NATIVE_MODEL}" \
      -c 'service_tier="default"' -c 'features.fast_mode=false' \
      -c "model_reasoning_effort=\"${CODEX_NATIVE_EFFORT}\"" \
      -o "${WORKDIR}/codex.out" "${PROMPT}" >"${WORKDIR}/codex.log" 2>&1
    rc=$?
  elif [ "${ROUTER_ROUTE}" = "local_ollama" ] && [ -n "${ROUTER_ENDPOINT}" ]; then
    mode="codex_local_ollama_${mode_suffix}"
    local ollama_v1="${ROUTER_ENDPOINT%/}/v1"
    OLLAMA_API_KEY="${OLLAMA_API_KEY:-ollama}" \
      MAC_CONVERGENCE_ACTIVE_ROUTE="${ROUTER_ROUTE}" \
      MAC_CONVERGENCE_ACTIVE_ENDPOINT="${ROUTER_ENDPOINT}" \
      run_with_timeout "${TIMEOUT_SECS}" codex exec \
      --sandbox "${sandbox_mode}" --ephemeral -C "${AUDIT_DIR}" \
      -m "${CODEX_OLLAMA_MODEL}" \
      -c 'service_tier="default"' -c 'features.fast_mode=false' \
      -c "model_reasoning_effort=\"${CODEX_OLLAMA_EFFORT}\"" \
      -c 'model_provider="ollama"' \
      -c 'model_providers.ollama.name="Ollama"' \
      -c "model_providers.ollama.base_url=\"${ollama_v1}\"" \
      -c 'model_providers.ollama.wire_api="responses"' \
      -c 'model_providers.ollama.env_key="OLLAMA_API_KEY"' \
      -o "${WORKDIR}/codex.out" "${PROMPT}" >"${WORKDIR}/codex.log" 2>&1
    rc=$?
  elif [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
    mode="skipped_offline"
    rc=0
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"offline and local Ollama unavailable"}\n' > "${WORKDIR}/codex.out"
  else
    mode="skipped_no_auth"
    rc=0
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"codex not logged in and local Ollama offline"}\n' > "${WORKDIR}/codex.out"
  fi
  set -e
  printf '%s %s\n' "${rc}" "${mode}" > "${WORKDIR}/codex.meta"
}

run_claude_bg() {
  if [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
    printf '0 skipped_offline\n' > "${WORKDIR}/claude.meta"
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"claude ineligible when MAC_CONVERGENCE_OFFLINE=1"}\n' > "${WORKDIR}/claude.out"
    return 0
  fi
  local perm_mode="plan"
  local mode_name="claude_plan_readonly"
  if [ "${ROLE}" = "author" ]; then
    perm_mode="auto"
    mode_name="claude_auto_author"
  elif [ "${ROLE}" = "coordinate" ]; then
    perm_mode="plan"
    mode_name="claude_plan_coordinate"
  fi
  if [ "${CLAUDE_AVAIL}" != "true" ]; then
    printf '0 skipped_not_installed\n' > "${WORKDIR}/claude.meta"
    printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"claude not installed"}\n' > "${WORKDIR}/claude.out"
    return 0
  fi
  local rc=0
  set +e
  if [ "${ROLE}" = "audit" ]; then
    if [[ "${CLAUDE_MODEL}" == *[Ff][Aa][Bb][Ll][Ee]* ]] || [ "${CLAUDE_MODEL}" = "${GOVERNED_CLAUDE_FABLE_MODEL}" ]; then
      printf 'FAIL-CLOSED: sentinel_fable_prohibited (%s is prohibited for audit/Sentinel reviews)\n' "${CLAUDE_MODEL}" >&2
      printf '78 %s\n' "${mode_name}" > "${WORKDIR}/claude.meta"
      return 78
    fi
    (
      cd "${AUDIT_DIR}" && \
      printf '%s\n' "${CLAUDE_PROMPT}" | CLAUDE_CODE_STOP_HOOK_BLOCK_CAP="${CLAUDE_STOP_HOOK_BLOCK_CAP}" run_with_timeout "${TIMEOUT_SECS}" claude -p \
        --permission-mode "${perm_mode}" \
        --max-turns "${CLAUDE_MAX_TURNS}" \
        --max-budget-usd "${CLAUDE_MAX_BUDGET_USD}" \
        --tools "Read,Grep,Glob" \
        --strict-mcp-config \
        --mcp-config '{"mcpServers":{}}' \
        --settings '{"fastMode":false}' \
        --no-session-persistence \
        --model "${CLAUDE_MODEL}"
    ) >"${WORKDIR}/claude.out" 2>"${WORKDIR}/claude.err"
    rc=$?
  else
    (
      cd "${AUDIT_DIR}" && \
      printf '%s\n' "${CLAUDE_PROMPT}" | CLAUDE_CODE_STOP_HOOK_BLOCK_CAP="${CLAUDE_STOP_HOOK_BLOCK_CAP}" run_with_timeout "${TIMEOUT_SECS}" claude -p \
        --permission-mode "${perm_mode}" \
        --max-turns "${CLAUDE_MAX_TURNS}" \
        --max-budget-usd "${CLAUDE_MAX_BUDGET_USD}" \
        --settings '{"fastMode":false}' \
        --no-session-persistence \
        --model "${CLAUDE_MODEL}"
    ) >"${WORKDIR}/claude.out" 2>"${WORKDIR}/claude.err"
    rc=$?
  fi
  set -e
  printf '%s %s\n' "${rc}" "${mode_name}" > "${WORKDIR}/claude.meta"
}

SELECTED_RUNTIMES="codex,claude"
if [ "${ROLE}" = "audit" ]; then
  case "${AGENT_SELECT}" in
    auto)
      if [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ]; then
        if [ -n "${ADMISSION_CMD}" ]; then
          ADMISSION_STATUS="skipped_offline"
        fi
        run_codex_bg
        printf '0 skipped_offline\n' > "${WORKDIR}/claude.meta"
        printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"claude ineligible when MAC_CONVERGENCE_OFFLINE=1"}\n' > "${WORKDIR}/claude.out"
      else
        run_admission_gate
        if [ "${ORDERING}" = "decisive-cautious" ]; then
          # Decisive-first (Seat 1 codex) -> Cautious Sentinel-second (Seat 2 claude falsification).
          run_codex_bg
          SEAT1_EXCERPT="$("${PYTHON_BIN}" - "${WORKDIR}/codex.out" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
text = p.read_text(encoding="utf-8", errors="replace").strip() if p.is_file() else ""
print(text[:4000])
PY
)"
          CLAUDE_PROMPT="${PROMPT}

Seat 1 (decisive reviewer) output to verify or falsify against disk files (do NOT defer to Seat 1 without independent file:line evidence):
${SEAT1_EXCERPT}"
          run_claude_bg
        else
          run_codex_bg &
          PID_CODEX=$!
          run_claude_bg &
          PID_CLAUDE=$!
          wait "${PID_CODEX}" "${PID_CLAUDE}"
        fi
      fi
      SELECTED_RUNTIMES="codex,claude"
      ;;
    codex)
      if [ "${MAC_CONVERGENCE_OFFLINE:-0}" != "1" ]; then
        run_admission_gate
      elif [ -n "${ADMISSION_CMD}" ]; then
        ADMISSION_STATUS="skipped_offline"
      fi
      run_codex_bg
      SELECTED_RUNTIMES="codex"
      ;;
    claude)
      run_admission_gate
      run_claude_bg
      SELECTED_RUNTIMES="claude"
      ;;
    antigravity)
      run_admission_gate
      run_agy_worker
      SELECTED_RUNTIMES="antigravity"
      ;;
  esac
else
  # Routine authoring or coordination: native Antigravity Gemini 4 Neon xhigh by default,
  # with offline local Ollama fallback and explicit role overrides for normal-speed Codex/Claude.
  case "${AGENT_SELECT}" in
    auto)
      if [ "${MAC_CONVERGENCE_OFFLINE:-0}" = "1" ] || { [ "${AGY_AVAIL}" != "true" ] && [ "${ROUTER_ROUTE}" = "local_ollama" ]; }; then
        if [ -n "${ADMISSION_CMD}" ]; then
          ADMISSION_STATUS="skipped_offline"
        fi
        if [ "${ROUTER_ROUTE}" = "local_ollama" ] && [ -n "${ROUTER_ENDPOINT}" ] && [ "${CODEX_AVAIL}" = "true" ]; then
          MAC_CONVERGENCE_OFFLINE=1 run_codex_bg
          SELECTED_RUNTIMES="codex"
        else
          printf '0 skipped_offline\n' > "${WORKDIR}/antigravity.meta"
          printf '{"open_gaps":[],"verdict":"SKIPPED","summary":"offline and local Ollama unavailable"}\n' > "${WORKDIR}/antigravity.out"
          SELECTED_RUNTIMES="antigravity"
        fi
      else
        run_admission_gate
        run_agy_worker
        SELECTED_RUNTIMES="antigravity"
      fi
      ;;
    antigravity)
      run_admission_gate
      run_agy_worker
      SELECTED_RUNTIMES="antigravity"
      ;;
    codex)
      if [ "${MAC_CONVERGENCE_OFFLINE:-0}" != "1" ] && [ "${MAC_CONVERGENCE_PREFER_ROUTER:-0}" != "1" ]; then
        run_admission_gate
      elif [ -n "${ADMISSION_CMD}" ]; then
        ADMISSION_STATUS="skipped_offline"
      fi
      run_codex_bg
      SELECTED_RUNTIMES="codex"
      ;;
    claude)
      run_admission_gate
      run_claude_bg
      SELECTED_RUNTIMES="claude"
      ;;
  esac
fi

HEAVY_STATUS="not_requested"
if [ -n "${DISPATCH_HEAVY_CMD}" ]; then
  DISPATCH_CLI="${SCRIPT_DIR}/noesis_dispatch.sh"
  JOB_ID="mac-heavy-${UTC_STAMP}"
  if [ -x "${DISPATCH_CLI}" ]; then
    if "${DISPATCH_CLI}" probe >/dev/null 2>&1; then
      if "${DISPATCH_CLI}" run-job --id "${JOB_ID}" --cmd "${DISPATCH_HEAVY_CMD}" >/dev/null 2>&1; then
        HEAVY_STATUS="dispatched_online:${JOB_ID}"
      else
        "${DISPATCH_CLI}" queue-add --id "${JOB_ID}" --kind systemd --cmd "${DISPATCH_HEAVY_CMD}" >/dev/null
        HEAVY_STATUS="queued_after_dispatch_error:${JOB_ID}"
      fi
    else
      "${DISPATCH_CLI}" queue-add --id "${JOB_ID}" --kind systemd --cmd "${DISPATCH_HEAVY_CMD}" >/dev/null
      HEAVY_STATUS="queued_offline_explicit_flush_required:${JOB_ID}"
    fi
  else
    HEAVY_STATUS="dispatch_cli_missing"
  fi
fi

"${PYTHON_BIN}" - \
  "${AUDIT_DIR}" "${TARGET_REPO}" "${REPO_ROOT}" "${WORKDIR}" "${STATUS_FILE}" \
  "${ONCE}" "${HEAVY_STATUS}" "${FAIL_ON_ADVISORY_GAPS}" "${ROLE}" "${AGENT_SELECT}" "${SELECTED_RUNTIMES}" \
  "${CLAUDE_MODEL}" "${GUARDRAIL_ENFORCED}" "${GUARDRAIL_IS_FABLE}" \
  "${GOVERNED_CLAUDE_FABLE_MODEL}" "${GOVERNED_FABLE_CAP_SCOPE}" \
  "${GOVERNED_FABLE_WEEKLY_CAP_PCT}" "${GUARDRAIL_FABLE_WEEKLY_PCT}" \
  "${GOVERNED_CLAUDE_ACCOUNTS_OP_DEFAULT}" "${GOVERNED_CLAUDE_ORCA_POOL_MAX}" \
  "${GUARDRAIL_ACTIVE_ACCOUNTS}" "${GUARDRAIL_EXPANSION_ENABLED}" "${GUARDRAIL_EXPANSION_ACTIVE}" \
  "${ADMISSION_CMD:+1}" "${ADMISSION_EXECUTED}" "${ADMISSION_EXIT_CODE}" "${ADMISSION_STATUS}" \
  "${ORDERING}" "${CLAUDE_MAX_TURNS}" "${CLAUDE_MAX_BUDGET_USD}" "${CLAUDE_STOP_HOOK_BLOCK_CAP}" <<'PY'
import json, os, pathlib, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timezone

audit_dir = pathlib.Path(sys.argv[1])
target_repo = pathlib.Path(sys.argv[2])
trusted_self_repo = pathlib.Path(sys.argv[3])
workdir = pathlib.Path(sys.argv[4])
status_file = pathlib.Path(sys.argv[5])
once_flag = sys.argv[6] == "1"
heavy_status = sys.argv[7]
fail_on_advisory = sys.argv[8] == "1"
role = sys.argv[9]
agent_requested = sys.argv[10]
selected_runtimes = [r for r in sys.argv[11].split(",") if r]
(
    claude_model,
    guard_enforced,
    guard_is_fable,
    gov_fable_model,
    gov_fable_scope,
    gov_fable_cap_pct,
    guard_fable_pct,
    gov_op_accts,
    gov_pool_max,
    guard_active_accts,
    guard_expand_enabled,
    guard_expand_active,
    adm_configured,
    adm_executed,
    adm_exit_code,
    adm_status,
) = sys.argv[12:28]
ordering = sys.argv[28]
claude_max_turns = int(sys.argv[29])
claude_max_budget_usd = sys.argv[30]
claude_stop_cap = int(sys.argv[31])

gaps = []
worker_failures = []
agent_reported_gaps = []

# Mechanical gate 0: empirically measure MAC_BROKER_PORTS=0 on host listeners
forbidden_ports = {4001, 4002, 7496, 7497, 8796, 8798, 9223}
broker_probe_mode = "measured"
open_broker_ports = []
if sys.platform != "darwin" and pathlib.Path("/mnt/z/noesis").is_dir():
    broker_probe_mode = "skipped_on_noesis_broker_host"
else:
    lsof_bin = shutil.which("lsof") or ("/usr/sbin/lsof" if pathlib.Path("/usr/sbin/lsof").is_file() else None)
    ss_bin = shutil.which("ss") or ("/usr/sbin/ss" if pathlib.Path("/usr/sbin/ss").is_file() else None)
    if lsof_bin:
        r = subprocess.run([lsof_bin, "-nP", "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True, check=False)
        if r.returncode > 1 or (r.returncode == 1 and (r.stdout.strip() or r.stderr.strip())):
            broker_probe_mode = f"probe_failed:lsof_rc_{r.returncode}"
            gaps.append(broker_probe_mode)
        else:
            for line in r.stdout.splitlines():
                m = re.search(r"TCP\s+\S+:(\d+)\s+\(LISTEN\)", line)
                if m and int(m.group(1)) in forbidden_ports:
                    open_broker_ports.append(int(m.group(1)))
    elif ss_bin:
        r = subprocess.run([ss_bin, "-lntH"], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            broker_probe_mode = f"probe_failed:ss_rc_{r.returncode}"
            gaps.append(broker_probe_mode)
        else:
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    _, _, port_s = parts[3].rpartition(":")
                    if port_s.isdigit() and int(port_s) in forbidden_ports:
                        open_broker_ports.append(int(port_s))
    else:
        broker_probe_mode = "unavailable_no_lsof_or_ss"
        gaps.append("broker_port_probe_unavailable")
open_broker_ports = sorted(set(open_broker_ports))
if open_broker_ports:
    gaps.append(f"mac_broker_ports_open:{open_broker_ports}")

# Mechanical gate 1: check shell scripts syntax if any exist
sh_files = sorted(audit_dir.glob("scripts/*.sh"))
for sh in sh_files:
    r = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        gaps.append(f"bash_syntax_fail:{sh.name}")

# Mechanical gates 2 & 3: run trusted self-repo checks ONLY when auditing mac-sota-ecosystem itself
# (never execute untrusted Python code from an external target repository).
manifest_ok = None
harness_eval_ok = None
if target_repo.resolve() == trusted_self_repo.resolve():
    sync_script = trusted_self_repo / "scripts" / "sync_mac_manifest.py"
    if sync_script.is_file():
        r = subprocess.run(
            [sys.executable, str(sync_script), "--check", "--repo-root", str(audit_dir)],
            cwd=str(trusted_self_repo),
            capture_output=True,
            text=True,
            check=False,
        )
        manifest_ok = r.returncode == 0
        if not manifest_ok:
            gaps.append("sync_mac_manifest_check_failed")

    eval_script = trusted_self_repo / "evals" / "mac_harness_eval.py"
    if eval_script.is_file():
        r_eval = subprocess.run(
            [
                sys.executable,
                "-c",
                "import pathlib, sys; sys.path.insert(0, sys.argv[1]); "
                "from evals.mac_harness_eval import run_all_invariant_checks; "
                "res = run_all_invariant_checks(pathlib.Path(sys.argv[2])); "
                "bad = [k for k, v in res.items() if not v['ok']]; "
                "sys.exit(0 if not bad else 1)",
                str(trusted_self_repo),
                str(audit_dir),
            ],
            cwd=str(trusted_self_repo),
            capture_output=True,
            text=True,
            check=False,
        )
        harness_eval_ok = r_eval.returncode == 0
        if not harness_eval_ok:
            gaps.append("mac_harness_eval_invariants_failed")

def read_worker(name: str) -> dict:
    meta_p = workdir / f"{name}.meta"
    out_p = workdir / f"{name}.out"
    rc, mode = -1, "missing"
    if meta_p.is_file():
        parts = meta_p.read_text(encoding="utf-8").strip().split()
        if parts:
            rc = int(parts[0])
        if len(parts) > 1:
            mode = parts[1]
    raw = out_p.read_text(encoding="utf-8", errors="replace").strip() if out_p.is_file() else ""
    cleaned = raw
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    parsed = {}
    valid_json = False
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            parsed = obj
            valid_json = True
    except Exception:
        parsed = {"raw_excerpt": raw[:400]}
    return {"exit_code": rc, "mode": mode, "valid_json": valid_json, "parsed": parsed}

per_runtime = {k: read_worker(k) for k in selected_runtimes}
executed_workers = 0
for name, info in per_runtime.items():
    mode = info["mode"]
    rc = info["exit_code"]
    parsed = info["parsed"]
    if mode.startswith("skipped_"):
        continue
    executed_workers += 1
    if rc != 0:
        worker_failures.append(f"worker_exit_nonzero:{name}:{rc}")
        continue
    raw_gaps = parsed.get("open_gaps")
    raw_verdict = parsed.get("verdict")
    raw_summary = parsed.get("summary")
    if (
        not info["valid_json"]
        or not isinstance(raw_gaps, list)
        or not all(isinstance(g, str) for g in raw_gaps)
        or not isinstance(raw_verdict, str)
        or not raw_verdict.strip()
        or not isinstance(raw_summary, str)
        or not raw_summary.strip()
    ):
        worker_failures.append(f"worker_invalid_json:{name}")
        continue
    w_verdict = raw_verdict.strip().upper()
    if w_verdict not in ("PASS", "WARN", "SKIPPED"):
        worker_failures.append(f"worker_verdict_{w_verdict.lower()}:{name}")
    for gap_item in raw_gaps:
        gap_str = gap_item.strip()
        if gap_str:
            agent_reported_gaps.append(f"{name}:{gap_str}")

if gaps or worker_failures:
    verdict = "FAIL"
elif agent_reported_gaps:
    verdict = "FAIL" if fail_on_advisory else "ADVISORY_GAPS"
elif executed_workers == 0:
    verdict = "WARN_NO_MODEL_WORKERS"
else:
    verdict = "PASS"

router_probe_file = workdir / "router_probe.json"
router_probe_doc = {}
if router_probe_file.is_file():
    try:
        router_probe_doc = json.loads(router_probe_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        router_probe_doc = {}

op_accts_i = int(gov_op_accts)
active_accts_i = int(guard_active_accts)
expand_active_b = guard_expand_active == "1"
doc = {
    "schema_version": "mac.convergence-loop-status.v1",
    "mode": "once" if once_flag else "loop",
    "role": role,
    "agent_requested": agent_requested,
    "ordering": ordering,
    "sentinel_rubric_active": role == "audit",
    "claude_outer_budgets": {
        "max_turns": claude_max_turns,
        "max_budget_usd": claude_max_budget_usd,
        "stop_hook_block_cap": claude_stop_cap,
    },
    "parallel_independent_worktrees": True,
    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "target_repo": str(target_repo),
    "mac_broker_ports": len(open_broker_ports) if broker_probe_mode == "measured" else None,
    "mac_broker_port_hits": open_broker_ports,
    "mac_broker_ports_probe": broker_probe_mode,
    "active_model_route": router_probe_doc.get("active_route"),
    "active_model_endpoint": router_probe_doc.get("active_endpoint"),
    "router_probe": router_probe_doc,
    "claude_budget_guardrail": {
        "enforced": guard_enforced == "1",
        "claude_model": claude_model,
        "is_fable_launch": guard_is_fable == "1",
        "fable_model": gov_fable_model,
        "fable_cap_scope": gov_fable_scope,
        "fable_weekly_cap_pct": int(gov_fable_cap_pct),
        "fable_weekly_pct": int(guard_fable_pct) if guard_fable_pct != "" else None,
        "operational_default_accounts": op_accts_i,
        "orca_pool_max_accounts": int(gov_pool_max),
        "active_accounts": active_accts_i,
        "expansion_enabled": guard_expand_enabled == "1",
        "expansion_active": expand_active_b,
        "account_pool_state": f"expanded_{op_accts_i}_to_{active_accts_i}" if expand_active_b else "operational_default",
    },
    "admission_gate": {
        "configured": adm_configured == "1",
        "executed": adm_executed == "1",
        "exit_code": int(adm_exit_code) if adm_exit_code != "" else None,
        "status": adm_status,
        "fable_weekly_pct_still_required": True,
    },
    "manifest_check_ok": manifest_ok,
    "harness_eval_ok": harness_eval_ok,
    "mechanical_gaps": gaps,
    "worker_failures": worker_failures,
    "agent_reported_gaps": agent_reported_gaps,
    "executed_workers": executed_workers,
    "per_runtime": per_runtime,
    "heavy_noesis_dispatch": heavy_status,
    "verdict": verdict,
}
raw_json = json.dumps(doc, indent=2, allow_nan=False) + "\n"
with tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    dir=status_file.parent,
    prefix=f".{status_file.name}.{os.getpid()}.",
    suffix=".tmp",
    delete=False,
) as tmp_fh:
    tmp_fh.write(raw_json)
    tmp_path = pathlib.Path(tmp_fh.name)
os.replace(tmp_path, status_file)
print(raw_json, end="")
if verdict == "FAIL":
    sys.exit(1)
PY
