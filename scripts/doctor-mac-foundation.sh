#!/usr/bin/env bash
# Read-only verification doctor for the macOS Apple Silicon General-Purpose AGY 2.0 Foundation.
# Zero mutations, zero raw secret reads/echoes. Supports --json output for scheduled automation.
set -euo pipefail

JSON_MODE=false
REQUIRE_XERJ_LIVE=true
while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON_MODE=true ;;
    --without-launchd) REQUIRE_XERJ_LIVE=false ;;
    -h|--help)
      printf 'Usage: doctor-mac-foundation.sh [--json] [--without-launchd]\n'
      exit 0
      ;;
    *)
      printf 'ERROR: unknown option: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

readonly CODEBASE_MEMORY_VERSION="0.12.1"
readonly CODEBASE_MEMORY_VERSION_LINE="codebase-memory-mcp ${CODEBASE_MEMORY_VERSION}"
readonly CODEBASE_MEMORY_INDEX_MAX_FILES="50000"
readonly CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB="512"
readonly OLLAMA_MAX_LOADED_MODELS_CAP="1"
readonly OLLAMA_KEEP_ALIVE_CAP="2m"
readonly OLLAMA_NUM_PARALLEL_CAP="1"
readonly CODEX_DEFAULT_MODEL="gpt-6.3-astra"
readonly CODEX_DEFAULT_REASONING_EFFORT="high"
readonly CODEX_DEFAULT_SERVICE_TIER="default"
# Recorded Mac upstream-stable interactive harness baselines (2026-12-19; 7-kept-runtime parity, ADR-0004).
# Harnesses follow upstream stable per machine (NOT 7-day lockfile promotions); drift emits WARN (never fatal FAIL).
readonly RECORDED_MAC_AGY_VERSION="1.6.0"
readonly RECORDED_MAC_CODEX_VERSION="0.177.3"
readonly RECORDED_MAC_OPENCODE_VERSION="2.5.1"
readonly RECORDED_MAC_CLAUDE_VERSION="2.1.352"
readonly RECORDED_MAC_ORCA_VERSION="1.4.314"
readonly RECORDED_MAC_OMP_VERSION="19.6.0"
readonly RECORDED_MAC_HERMES_VERSION="1.0.0"
readonly RECORDED_MAC_GEMINI_CLI_VERSION="0.72.0"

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

has_executable_bin() {
  local name="$1"
  local resolved=""
  resolved="$(type -P "${name}" 2>/dev/null || true)"
  [[ -n "${resolved}" && -f "${resolved}" && -x "${resolved}" ]]
}

resolve_xerj_bin() {
  local canonical="${HOME}/.local/bin/xerj"
  if [[ -e "${canonical}" || -L "${canonical}" ]]; then
    if [[ -f "${canonical}" && -x "${canonical}" ]]; then
      printf '%s' "${canonical}"
      return 0
    fi
    return 1
  fi
  local resolved=""
  resolved="$(type -P xerj 2>/dev/null || true)"
  if [[ -n "${resolved}" && -f "${resolved}" && -x "${resolved}" ]]; then
    printf '%s' "${resolved}"
    return 0
  fi
  return 1
}

resolve_python() {
  local cand=""
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    local explicit_py="${PYTHON_BIN}"
    if [[ "${explicit_py}" != */* ]]; then
      explicit_py="$(type -P "${explicit_py}" 2>/dev/null || true)"
    fi
    if [[ -n "${explicit_py}" && -f "${explicit_py}" && -x "${explicit_py}" ]] && "${explicit_py}" -I -c '' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${explicit_py}"
      return 0
    fi
    return 1
  fi

  local cmd_py=""
  cmd_py="$(type -P python3 2>/dev/null || true)"
  # Pass 1: prefer a pinned/system Python interpreter with stdlib tomllib (3.11+) or tomli.
  for cand in \
    "${HOME}/.local/share/mise/shims/python3" \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${REPO_ROOT}/.venv/bin/python" \
    "${cmd_py}" \
    "/opt/homebrew/bin/python3" \
    "/usr/bin/python3"; do
    if [[ -n "${cand}" && -f "${cand}" && -x "${cand}" ]] && "${cand}" -c '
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

  # Pass 2: accept any runnable Python so non-TOML checks still run and TOML emits a clean dependency failure.
  for cand in \
    "${HOME}/.local/share/mise/shims/python3" \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${REPO_ROOT}/.venv/bin/python" \
    "${cmd_py}" \
    "/opt/homebrew/bin/python3" \
    "/usr/bin/python3"; do
    if [[ -n "${cand}" && -f "${cand}" && -x "${cand}" ]] && "${cand}" -I -c '' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  return 1
}

PYTHON_BIN="$(resolve_python || true)"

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

  if [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify MAC_BROKER_PORTS=0 or loopback binds"
    return 0
  fi

  local check_out=""
  local py_rc=0
  set +e
  check_out="$("${PYTHON_BIN}" -I - "${probe_tool}" "${raw_listeners}" <<'PY'
import json, re, sys

tool, raw = sys.argv[1], sys.argv[2]
forbidden_ports = {4001, 4002, 7496, 7497, 8796, 8798, 9223}
loopback_only_ports = {
    9200, 8181, 8080, 20128, 11434,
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
  py_rc=$?
  set -e
  if [[ "${py_rc}" -ne 0 || -z "${check_out}" ]]; then
    fail "Listener output parser failed (python exit=${py_rc}); refusing to assume MAC_BROKER_PORTS=0"
    return 0
  fi

  local broker_count non_loopback_count
  broker_count="$("${PYTHON_BIN}" -I -c 'import json,sys; print(len(json.loads(sys.argv[1])["broker_hits"]))' "${check_out}" 2>/dev/null || echo "")"
  non_loopback_count="$("${PYTHON_BIN}" -I -c 'import json,sys; print(len(json.loads(sys.argv[1])["non_loopback_hits"]))' "${check_out}" 2>/dev/null || echo "")"
  if [[ -z "${broker_count}" || -z "${non_loopback_count}" ]]; then
    fail "Listener summary parser failed; refusing to assume MAC_BROKER_PORTS=0"
    return 0
  fi

  if [[ "${broker_count}" -gt 0 ]]; then
    fail "MAC_BROKER_PORTS=0 violated: forbidden port listening (${check_out})"
  else
    pass "MAC_BROKER_PORTS=0 (ports 4001/4002/7496/7497/8796/8798/9223 closed via ${probe_tool})"
  fi

  if [[ "${non_loopback_count}" -gt 0 ]]; then
    fail "Non-loopback listener detected on local foundation/research/creative port: ${check_out}"
  else
    pass "Local foundation, research, and TD ports (9200/8181/8080/11434/8210/5250/8280/7775/2918/9981) strictly loopback-only"
  fi
}

# 2. Local Mac XERJ keyless loopback readiness probe (/health/ready) — never reads admin keys or secrets
check_xerj_health() {
  if [[ "${REQUIRE_XERJ_LIVE}" != true ]]; then
    local xerj_bin=""
    xerj_bin="$(resolve_xerj_bin || true)"
    if [[ -z "${xerj_bin}" ]]; then
      fail "Local Mac XERJ binary missing or not executable (${HOME}/.local/bin/xerj)"
      return 0
    fi
    local xerj_rc=0
    set +e
    "${xerj_bin}" --version >/dev/null 2>&1 </dev/null
    xerj_rc=$?
    set -e
    if [[ "${xerj_rc}" -eq 0 ]]; then
      pass "Local Mac XERJ binary installed and runnable (${xerj_bin}; live loopback daemon probe skipped via --without-launchd)"
    else
      fail "Local Mac XERJ binary unusable (${xerj_bin} --version exited ${xerj_rc})"
    fi
    return 0
  fi

  local xerj_ready_url="http://127.0.0.1:9200/health/ready"
  local global_mcp="${HOME}/.gemini/config/mcp_config.json"
  if [[ -n "${PYTHON_BIN}" ]]; then
    local resolved_url=""
    local url_py_rc=0
    set +e
    resolved_url="$("${PYTHON_BIN}" -I - "${XERJ_URL:-}" "${global_mcp}" <<'PY'
import json, pathlib, sys
from urllib.parse import urlsplit

env_url = sys.argv[1].strip()
mcp_path = pathlib.Path(sys.argv[2])
raw_url = env_url
if not raw_url and mcp_path.is_file():
    try:
        doc = json.loads(mcp_path.read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            servers = doc.get("mcpServers")
            if isinstance(servers, dict):
                xerj_cfg = servers.get("xerj")
                if isinstance(xerj_cfg, dict):
                    xerj_env = xerj_cfg.get("env")
                    if isinstance(xerj_env, dict):
                        cand = xerj_env.get("XERJ_URL")
                        if isinstance(cand, str) and cand.strip():
                            raw_url = cand.strip()
    except Exception:
        pass

if not raw_url:
    raw_url = "http://127.0.0.1:9200"

try:
    parsed = urlsplit(raw_url)
    _ = parsed.port
except ValueError:
    print("INVALID:invalid_url_format")
    sys.exit(0)

host = (parsed.hostname or "").lower()
reasons = []
if parsed.scheme not in ("http", "https"):
    reasons.append("invalid_scheme")
if parsed.username is not None or parsed.password is not None:
    reasons.append("userinfo_disallowed")
if host not in ("127.0.0.1", "localhost", "::1"):
    reasons.append("non_loopback_host")
if parsed.query or parsed.fragment:
    reasons.append("query_or_fragment_disallowed")
if reasons:
    print("INVALID:" + ",".join(reasons))
    sys.exit(0)

base_path = parsed.path.rstrip("/")
if base_path.endswith("/health/ready"):
    ready_path = base_path
else:
    ready_path = f"{base_path}/health/ready"
print(f"OK:{parsed.scheme}://{parsed.netloc}{ready_path}")
PY
)"
    url_py_rc=$?
    set -e
    if [[ "${url_py_rc}" -ne 0 || -z "${resolved_url}" ]]; then
      fail "Failed to resolve configured XERJ transport URL (python exit=${url_py_rc})"
      return 0
    elif [[ "${resolved_url}" == INVALID:* ]]; then
      fail "Configured XERJ transport rejected (invalid or non-loopback URL; reason=${resolved_url#INVALID:})"
      return 0
    elif [[ "${resolved_url}" == OK:* ]]; then
      xerj_ready_url="${resolved_url#OK:}"
    else
      fail "Unexpected XERJ transport resolver output"
      return 0
    fi
  elif [[ -n "${XERJ_URL:-}" ]]; then
    fail "Python 3 interpreter missing; cannot validate custom XERJ_URL transport"
    return 0
  fi

  local http_code="000"
  local curl_rc=0
  set +e
  http_code="$(curl -sS --noproxy '*' --max-time 2 -o /dev/null -w '%{http_code}' "${xerj_ready_url}" 2>/dev/null)"
  curl_rc=$?
  set -e
  if [[ -z "${http_code}" ]]; then
    http_code="000"
  fi

  if [[ "${curl_rc}" -eq 0 && "${http_code}" == "200" ]]; then
    pass "Local Mac XERJ ready at ${xerj_ready_url} (HTTP 200; keyless loopback probe)"
  elif [[ "${curl_rc}" -ne 0 ]]; then
    fail "Local Mac XERJ unreachable / curl transfer failed at ${xerj_ready_url} (HTTP ${http_code}, curl_rc=${curl_rc})"
  elif [[ "${http_code}" == "401" ]]; then
    fail "Local Mac XERJ returned HTTP 401 at ${xerj_ready_url} (keyless loopback probe; doctor never reads admin keys)"
  else
    fail "Local Mac XERJ unreachable or not ready at ${xerj_ready_url} (HTTP ${http_code}, curl_rc=${curl_rc})"
  fi
}

# 3. Domain-neutral global charter budget, symlink parity, zero trading bleed & zero Nov-30 sunset models
_doctor_scan_structured_config() {
  local mode="$1"
  local cfg_path="$2"
  if [[ "${mode}" == "toml" ]]; then
    "${PYTHON_BIN}" - "${mode}" "${cfg_path}"
  else
    "${PYTHON_BIN}" -I - "${mode}" "${cfg_path}"
  fi <<'PY'
import json, re, sys

mode, path = sys.argv[1], sys.argv[2]
if mode == "toml":
    sys.path = [p for p in sys.path if p != ""]
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            print("MISSING_TOML_PARSER")
            sys.exit(0)

sunset_re = re.compile(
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

retired_cmds = frozenset({
    "omx",
    "omc",
    "omo",
    "openclaw",
    "oh-my-claudecode",
    "oh-my-codex",
    "oh-my-opencode",
    "bmad-method",
})
script_suffix_re = re.compile(r"\.(?:sh|bash|zsh|py|js|cjs|mjs|ts|exe|bat|cmd|ps1)$", re.IGNORECASE)
env_assign_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
ansi_quote_re = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.S)
sub_token_re = re.compile(
    ansi_quote_re.pattern + r"""|\\.|'[^']*'|"(?:\\.|[^"\\])*"|[()]""", re.S
)
shell_exes = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"})
cmd_prefixes = frozenset({"env", "command", "builtin", "exec", "nohup", "nice", "time", "sudo", "xargs", "timeout"})
prefix_operands = {
    "env": {"-u", "--unset", "-C", "--chdir", "-a", "--argv0"},
    "nice": {"-n", "--adjustment"},
    "exec": {"-a"},
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir"},
    "time": {"-f", "--format", "-o", "--output"},
    "xargs": {"-n", "-P", "-I", "-L", "-s", "-d", "-a"},
}
redirect_re = re.compile(r"&>>?|<<<|<<-?|<>|<&|>>|>[&|]|[<>]")
shell_keywords = frozenset({"!", "if", "then", "elif", "else", "fi", "do", "done", "while", "until", "{", "}"})
runner_exes = frozenset({"npx", "bunx", "pnpx", "uvx", "uv", "npm", "pnpm", "yarn", "bun", "node", "deno", "python", "python3"})
runner_subcmds = frozenset({"run", "exec", "x", "dlx", "tool", "install", "add", "i"})


def is_retired_token(token):
    s = token.strip()
    if not s or s.startswith("-"):
        return False
    low_full = s.lower()
    if low_full.startswith("@bmad/") or "/@bmad/" in low_full:
        return True
    base = s.replace("\\", "/").rsplit("/", 1)[-1]
    if "@" in base and not base.startswith("@"):
        base = base.split("@", 1)[0]
    return script_suffix_re.sub("", base).lower() in retired_cmds


def extract_cmdsub(cmd, start):
    """Skip quoted text while balancing command substitution parentheses."""
    depth = 1
    for token in sub_token_re.finditer(cmd, start):
        if token[0] == "(":
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if not depth:
                return cmd[start : token.start()], token.end()
    return cmd[start:], len(cmd)


def extract_backtick(cmd, start):
    n, i, buf = len(cmd), start, []
    while i < n:
        ch = cmd[i]
        if ch == "\\" and i + 1 < n:
            buf.append(cmd[i + 1])
            i += 2
        elif ch == "`":
            return "".join(buf), i + 1
        else:
            buf.append(ch)
            i += 1
    return "".join(buf), n


def split_shell_cmds(cmd):
    commands, embedded, current, buf = [], [], [], []
    quote = ""
    quoted = redirect = case_pattern = False
    n, i = len(cmd), 0

    def flush_token(descriptor: bool = False) -> None:
        nonlocal quoted, redirect
        if buf or quoted:
            word = "".join(buf)
            # Only an unquoted descriptor immediately before < or > belongs to the operator.
            if not redirect and not (
                descriptor and not quoted and re.fullmatch(r"[0-9]+|\{[a-zA-Z_]\w*\}", word)
            ):
                current.append(word)
            buf.clear()
            quoted = redirect = False

    def flush_cmd() -> None:
        nonlocal current, redirect, case_pattern
        flush_token()
        redirect = False
        if current:
            case_pattern = current[0] == "case" or (case_pattern and current[0] != "esac")
            if not case_pattern:
                commands.append(current)
            current = []

    while i < n:
        ch = cmd[i]
        if quote and ch == quote:
            quote = ""
        elif quote == "'":
            buf.append(ch)
        elif ch == "\\" and i + 1 < n:
            i += 1
            if cmd[i] != "\n":
                quoted = True
                if quote and cmd[i] not in '$`"\\':
                    buf.append("\\")
                buf.append(cmd[i])
        elif not quote and (literal := ansi_quote_re.match(cmd, i)):
            buf.append(literal[0])
            i = literal.end()
            continue
        elif not quote and cmd.startswith('$"', i):
            buf.append('$"')
        elif not quote and ch in "'\"":
            quoted = True
            quote = ch
        elif cmd.startswith("$(", i):
            inner, i = extract_cmdsub(cmd, i + 2)
            embedded.append(inner)
            buf.append(f"$({inner})")
            continue
        elif ch == "`":
            inner, i = extract_backtick(cmd, i + 1)
            embedded.append(inner)
            buf.append(f"`{inner}`")
            continue
        elif quote:
            buf.append(ch)
        elif ch == "#" and not (buf or quoted):
            while i < n and cmd[i] != "\n":
                i += 1
            flush_cmd()
        elif op := redirect_re.match(cmd, i):
            flush_token(descriptor=ch != "&")
            redirect = True
            i = op.end()
            continue
        elif ch in ";\n\r()&|":
            # In a case pattern, pipes separate alternatives until the closing parenthesis.
            flush_cmd()
            case_pattern = cmd[i - 1 : i + 1] == ";;" or (case_pattern and ch != ")")
        elif ch in " \t":
            flush_token()
        else:
            buf.append(ch)
        i += 1

    flush_cmd()
    return commands, embedded


def has_retired_hook_command(cmd, depth=0, command_string=True):
    if depth > 8 or not cmd or not cmd.strip():
        return False
    simple_cmds, embedded = split_shell_cmds(cmd)
    for argv in simple_cmds:
        idx, argc = 0, len(argv)
        supplies_files = False
        while idx < argc:
            tok = argv[idx]
            idx += 1
            if tok in shell_keywords or env_assign_re.match(tok):
                continue
            if is_retired_token(tok) or (command_string and ("$'" in tok or '$"' in tok)):
                return True
            head = script_suffix_re.sub("", tok.replace("\\", "/").rsplit("/", 1)[-1]).lower()
            if head in cmd_prefixes:
                supplies_files = supplies_files or head == "xargs"
                operands = prefix_operands.get(head, ())
                while idx < argc and argv[idx].startswith("-"):
                    option = argv[idx]
                    idx += 1
                    if option == "--":
                        break
                    if command_string and head == "command" and "v" in option.lower():
                        idx = argc
                        break
                    if option in operands:
                        idx += 1
                if head == "timeout":
                    idx += 1  # duration
                continue
            if head == "eval":
                args = argv[idx:]
                embedded.append(" ".join(args[1:] if args[:1] == ["--"] else args))
            elif head in shell_exes:
                j = idx
                flags: set[str] = set()
                startup = ""
                while j < argc and argv[j].startswith(("-", "+")):
                    arg = argv[j]
                    j += 1
                    if arg in {"-", "--"}:
                        break
                    if arg in {"--rcfile", "--init-file"} and j < argc:
                        startup = argv[j]
                        j += 1
                    elif re.fullmatch(r"[-+][A-Za-z]+", arg):
                        flags.update(arg[1:])
                        # Each o/O in a short option cluster takes a separate name.
                        j += arg.count("o") + arg.count("O")
                if command_string and {"--version", "--help"}.intersection(argv[idx:j]):
                    break
                interactive = "i" in flags and "--norc" not in argv[idx:j]
                if interactive and is_retired_token(startup):
                    return True
                if "c" in flags:
                    embedded.extend(argv[j : j + 1])
                elif "s" in flags or j >= argc:
                    stdin = "s" in flags or not supplies_files
                    if command_string and stdin and head in {"bash", "sh", "dash", "zsh", "ksh"}:
                        return True
                elif is_retired_token(argv[j]):
                    return True
            elif head in runner_exes:
                for arg in argv[idx:]:
                    if head in {"python", "python3"} and arg == "-c":
                        break
                    if arg.startswith("-") or arg.lower() in runner_subcmds:
                        continue
                    if is_retired_token(arg):
                        return True
            break
    return any(has_retired_hook_command(sub, depth + 1, command_string) for sub in embedded)


try:
    if mode == "toml":
        with open(path, "rb") as fh:
            doc = tomllib.load(fh)
    else:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        if mode == "json" and sunset_re.search(raw):
            print("SUNSET")
            sys.exit(0)
        doc = json.loads(raw)
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
    sys.exit(0)


def walk(obj, kp=(), *, skip_tui_nux=False):
    if isinstance(obj, dict):
        if skip_tui_nux and kp == ("tui", "model_availability_nux"):
            return
        for k, v in obj.items():
            ks = str(k)
            np = (*kp, ks)
            if skip_tui_nux and np == ("tui", "model_availability_nux"):
                continue
            yield np, ks
            yield from walk(v, np, skip_tui_nux=skip_tui_nux)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk(item, kp, skip_tui_nux=skip_tui_nux)
    elif isinstance(obj, str):
        yield kp, obj


for kp, val in walk(doc, skip_tui_nux=(mode == "toml")):
    if mode != "hooks_json" and sunset_re.search(val):
        print("SUNSET")
        sys.exit(0)
    if mode == "hooks_json" or any(k in {"hooks", "mcpServers", "mcp_servers", "mcp"} for k in kp):
        hook = kp[-1:] == ("command",) and (mode == "hooks_json" or "hooks" in kp)
        if has_retired_hook_command(val, command_string=hook):
            print("HOOK_WRAPPER")
            sys.exit(0)

print("OK")
PY
}

check_charter_and_hygiene() {
  local charter="${HOME}/.agents/CHARTER.md"
  if [[ ! -f "${charter}" ]]; then
    fail "Canonical charter missing: ${charter}"
    return 0
  fi
  if [[ ! -r "${charter}" ]]; then
    fail "Canonical charter unreadable (permission denied): ${charter}"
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

  if [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify runtime charter symlinks"
  else
    local target_real p
    target_real="$("${PYTHON_BIN}" -I -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${charter}" 2>/dev/null || true)"
    local missing_links=0
    for p in \
      "${HOME}/.gemini/GEMINI.md" \
      "${HOME}/.claude/CLAUDE.md" \
      "${HOME}/.codex/AGENTS.md" \
      "${HOME}/.config/opencode/AGENTS.md" \
      "${HOME}/.pi/agent/AGENTS.md"; do
      if [[ -e "${p}" ]]; then
        local p_real
        p_real="$("${PYTHON_BIN}" -I -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${p}" 2>/dev/null || true)"
        if [[ -z "${target_real}" || "${p_real}" != "${target_real}" ]]; then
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
  fi

  local bleed_regex='nautilus-engine|edgartools|alpaca|ibkr|tradingview|quant-research|tier0_|sota_data_root|/mnt/z/|(^|[^A-Za-z0-9_.-])/home/[A-Za-z0-9._-]+/'
  local sunset_regex='(^|[^[:alnum:]_])(gemini[-_ ]?4[-_ ]?argon([-_ ]?(low|medium|high|xhigh))?|argon[-_ ]?(low|medium|high|xhigh)|(gemini[-_ ]?pro[-_ ]?orchestrator[-_ ]|orchestrator *[(])argon|gemini[-_ ]?3[._-]8([-_ ]?flash)?|gemini[-_ ]?2[._-]5([._-][[:alnum:]]+)*|gpt[-_ ]?oss[-_ ]?120b|gpt[-_ ]?6[._-]2([._-][[:alnum:]]+)*|(claude[-_ ]?)?(sonnet|opus|haiku)[-_ ]?4([._-][[:alnum:]]+)*|claude[-_ ]?4([._-][[:alnum:]]+)*|(claude[-_ ]?)?fable[-_ ]?5[._-]1([._-][[:alnum:]]+)*)([^[:alnum:]]|$)'

  local global_mcp="${HOME}/.gemini/config/mcp_config.json"
  if [[ ! -f "${global_mcp}" ]]; then
    fail "Required Layer-A global MCP config missing: ${global_mcp}"
  elif [[ ! -r "${global_mcp}" ]]; then
    fail "Required Layer-A global MCP config unreadable (permission denied): ${global_mcp}"
  elif [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot validate global MCP config (${global_mcp})"
  else
    local mcp_check=""
    mcp_check="$("${PYTHON_BIN}" -I - "${global_mcp}" <<'PY' || echo "ERR:python_failed"
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
    servers = doc.get("mcpServers", {}) if isinstance(doc, dict) else None
    if not isinstance(servers, dict):
        print("ERR:invalid_mcpServers_type")
    else:
        keys = sorted(str(k) for k in servers.keys())
        if keys in (["codebase-memory", "xerj"], ["codebase-memory-mcp", "xerj"]):
            print("OK")
        else:
            print(f"DRIFT:{keys}")
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
PY
)"
    if [[ "${mcp_check}" == "OK" ]]; then
      pass "Global MCP config declares strictly 2 domain-neutral servers (codebase-memory[-mcp], xerj)"
    else
      fail "Global MCP config mismatch (${global_mcp}): ${mcp_check}"
    fi
  fi

  local claude_user_cfg="${HOME}/.claude.json"
  if [[ -e "${claude_user_cfg}" || -L "${claude_user_cfg}" ]]; then
    if [[ ! -f "${claude_user_cfg}" ]]; then
      fail "Claude Code user-scope MCP registry is not a regular file: ${claude_user_cfg}"
    elif [[ ! -r "${claude_user_cfg}" ]]; then
      fail "Claude Code user-scope MCP registry unreadable (permission denied): ${claude_user_cfg}"
    elif [[ -z "${PYTHON_BIN}" ]]; then
      fail "Python 3 interpreter missing; cannot validate Claude Code user-scope MCP registry (${claude_user_cfg})"
    else
      local claude_mcp_check=""
      claude_mcp_check="$("${PYTHON_BIN}" -I - "${claude_user_cfg}" <<'PY' || echo "ERR:python_failed"
import json, re, sys

bleed_re = re.compile(
    r"nautilus-engine|edgartools|alpaca|ibkr|tradingview|quant-research|tier0|sota_data_root",
    re.I,
)
# Inspect strictly server names, descriptor keys, non-secret structural values, and env/header
# field NAMES only — never read or log env/header/secret values.
safe_str_fields = ("command", "url", "type", "cwd", "transport", "description")
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        print("ERR:invalid_root_type")
        sys.exit(0)
    if "mcpServers" not in doc:
        print("OK")
        sys.exit(0)
    servers = doc["mcpServers"]
    if not isinstance(servers, dict):
        print("ERR:invalid_mcpServers_type")
        sys.exit(0)
    bad = []
    for k, v in servers.items():
        sname = str(k)
        if not isinstance(v, dict):
            print(f"ERR:invalid_descriptor_type:{sname}")
            sys.exit(0)
        tokens = [sname]
        for field_name in v.keys():
            tokens.append(str(field_name))
        for field in safe_str_fields:
            if field in v:
                val = v[field]
                if not isinstance(val, str):
                    print(f"ERR:invalid_field_type:{sname}.{field}")
                    sys.exit(0)
                tokens.append(val)
        if "args" in v:
            args_val = v["args"]
            if not isinstance(args_val, list) or not all(isinstance(a, str) for a in args_val):
                print(f"ERR:invalid_args_type:{sname}")
                sys.exit(0)
            tokens.extend(args_val)
        if "env" in v:
            env_val = v["env"]
            if not isinstance(env_val, dict):
                print(f"ERR:invalid_env_type:{sname}")
                sys.exit(0)
            # Only inspect env variable NAMES, never values.
            tokens.extend(str(ek) for ek in env_val.keys())
        if "headers" in v:
            hdr_val = v["headers"]
            if not isinstance(hdr_val, dict):
                print(f"ERR:invalid_headers_type:{sname}")
                sys.exit(0)
            # Only inspect header NAMES, never values.
            tokens.extend(str(hk) for hk in hdr_val.keys())
        if any(bleed_re.search(tok) for tok in tokens):
            bad.append(sname)
    if bad:
        print("BLEED:" + ",".join(sorted(bad)))
        sys.exit(0)
    print("OK")
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
PY
)"
      if [[ "${claude_mcp_check}" == "OK" ]]; then
        pass "Claude Code user-scope MCP registry (~/.claude.json) has zero trading bleed"
      else
        fail "Claude Code user-scope MCP registry bleed (${claude_user_cfg}): ${claude_mcp_check}"
      fi
    fi
  fi

  local bleed_hits=0
  local bleed_errors=0
  local sunset_hits=0
  local sunset_errors=0
  local cfg
  for cfg in \
    "${HOME}/.agents/CHARTER.md" \
    "${HOME}/.gemini/config/mcp_config.json" \
    "${HOME}/.gemini/antigravity-cli/settings.json" \
    "${HOME}/.claude/settings.json" \
    "${HOME}/.codex/config.toml" \
    "${HOME}/.config/opencode/opencode.json"; do
    [[ -e "${cfg}" || -L "${cfg}" ]] || continue
    if [[ ! -f "${cfg}" ]]; then
      fail "Layer-A config path is not a readable regular file: ${cfg}"
      bleed_errors=$((bleed_errors + 1))
      sunset_errors=$((sunset_errors + 1))
      continue
    fi
    local bleed_rc=0
    set +e
    LC_ALL=C grep -qiE "${bleed_regex}" "${cfg}" 2>/dev/null
    bleed_rc=$?
    set -e
    if [[ "${bleed_rc}" -ge 2 ]]; then
      fail "Unable to scan ${cfg} for domain/host bleed (grep exit=${bleed_rc}; unreadable or error)"
      bleed_errors=$((bleed_errors + 1))
    elif [[ "${cfg}" == "${HOME}/.claude/settings.json" || "${cfg}" == "${HOME}/.gemini/antigravity-cli/settings.json" ]]; then
      if [[ ! -r "${cfg}" ]]; then
        fail "Unable to scan ${cfg} for domain/host bleed (permission denied)"
        bleed_errors=$((bleed_errors + 1))
      elif [[ -z "${PYTHON_BIN}" ]]; then
        fail "Unable to scan ${cfg} for domain/host bleed (Python 3 interpreter unavailable)"
        bleed_errors=$((bleed_errors + 1))
      else
        local claude_bleed_check=""
        local claude_bleed_py_rc=0
        set +e
        claude_bleed_check="$("${PYTHON_BIN}" -I - "${cfg}" <<'PY'
import json, re, sys

bleed_re = re.compile(
    r"nautilus-engine|edgartools|alpaca|ibkr|tradingview|quant-research|tier0_|sota_data_root|/mnt/z/|(?:^|[^A-Za-z0-9_.-])/home/[A-Za-z0-9._-]+/",
    re.I | re.ASCII,
)

def _no_dup_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate_key")
        out[k] = v
    return out

def _scan(node, path, hits, *, is_root=False):
    if isinstance(node, dict):
        for raw_k, val in node.items():
            key = str(raw_k)
            kpath = f"{path}.{key}" if path else key
            if bleed_re.search(key):
                hits.append(f"key:{kpath}")
            if is_root and key == "permissions" and isinstance(val, dict):
                for raw_pk, pval in val.items():
                    pkey = str(raw_pk)
                    ppath = f"{kpath}.{pkey}"
                    if bleed_re.search(pkey):
                        hits.append(f"key:{ppath}")
                    if pkey == "deny" and isinstance(pval, list):
                        for idx, item in enumerate(pval):
                            if isinstance(item, str):
                                continue
                            _scan(item, f"{ppath}[{idx}]", hits)
                    else:
                        _scan(pval, ppath, hits)
            elif is_root and key == "sandbox" and isinstance(val, dict):
                for raw_sk, sval in val.items():
                    skey = str(raw_sk)
                    spath = f"{kpath}.{skey}"
                    if bleed_re.search(skey):
                        hits.append(f"key:{spath}")
                    if skey == "credentials" and isinstance(sval, dict):
                        for raw_ck, cval in sval.items():
                            ckey = str(raw_ck)
                            cpath = f"{spath}.{ckey}"
                            if bleed_re.search(ckey):
                                hits.append(f"key:{cpath}")
                            if ckey == "envVars" and isinstance(cval, list):
                                for idx, item in enumerate(cval):
                                    ipath = f"{cpath}[{idx}]"
                                    if isinstance(item, dict) and item.get("mode") == "deny":
                                        for raw_ek, eval_v in item.items():
                                            ekey = str(raw_ek)
                                            epath = f"{ipath}.{ekey}"
                                            if bleed_re.search(ekey):
                                                hits.append(f"key:{epath}")
                                            if ekey == "name" and isinstance(eval_v, str):
                                                continue
                                            _scan(eval_v, epath, hits)
                                        continue
                                    _scan(item, ipath, hits)
                            else:
                                _scan(cval, cpath, hits)
                    else:
                        _scan(sval, spath, hits)
            else:
                _scan(val, kpath, hits)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _scan(item, f"{path}[{idx}]", hits)
    elif isinstance(node, str):
        if bleed_re.search(node):
            hits.append(path or "<root>")

try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh, object_pairs_hook=_no_dup_pairs)
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
    sys.exit(0)

if not isinstance(doc, dict):
    print("ERR:invalid_root_type")
    sys.exit(0)

hits = []
_scan(doc, "", hits, is_root=True)
if hits:
    print("BLEED:" + ",".join(sorted(set(hits))[:8]))
else:
    print("OK")
PY
)"
        claude_bleed_py_rc=$?
        set -e
        if [[ "${claude_bleed_py_rc}" -ne 0 || -z "${claude_bleed_check}" ]]; then
          fail "Unable to scan ${cfg} for domain/host bleed (python exit=${claude_bleed_py_rc})"
          bleed_errors=$((bleed_errors + 1))
        elif [[ "${claude_bleed_check}" == "OK" ]]; then
          :
        elif [[ "${claude_bleed_check}" == BLEED:* ]]; then
          fail "Global domain/host bleed detected in ${cfg} (${claude_bleed_check#BLEED:})"
          bleed_hits=$((bleed_hits + 1))
        else
          fail "Unable to scan ${cfg} for domain/host bleed (${claude_bleed_check})"
          bleed_errors=$((bleed_errors + 1))
        fi
      fi
    elif [[ "${bleed_rc}" -eq 0 ]]; then
      fail "Global domain/host bleed detected in ${cfg}"
      bleed_hits=$((bleed_hits + 1))
    fi

    local sunset_rc=0
    local hook_wrapper_hit=0
    if [[ "${cfg}" == *.json ]]; then
      set +e
      LC_ALL=C grep -qiE "${sunset_regex}" "${cfg}" 2>/dev/null
      sunset_rc=$?
      set -e
      if [[ "${sunset_rc}" -eq 1 && -n "${PYTHON_BIN}" ]]; then
        local json_scan=""
        local json_scan_rc=0
        set +e
        json_scan="$(_doctor_scan_structured_config json "${cfg}")"
        json_scan_rc=$?
        set -e
        if [[ "${json_scan_rc}" -ne 0 || -z "${json_scan}" || "${json_scan}" == ERR:* ]]; then
          sunset_rc=2
        elif [[ "${json_scan}" == "SUNSET" ]]; then
          sunset_rc=0
        elif [[ "${json_scan}" == "HOOK_WRAPPER" ]]; then
          sunset_rc=1
          hook_wrapper_hit=1
        else
          sunset_rc=1
        fi
      fi
    elif [[ "${cfg}" == *.toml ]]; then
      if [[ -z "${PYTHON_BIN}" ]]; then
        sunset_rc=2
      else
        local toml_scan=""
        local toml_scan_rc=0
        set +e
        toml_scan="$(_doctor_scan_structured_config toml "${cfg}")"
        toml_scan_rc=$?
        set -e
        if [[ "${toml_scan_rc}" -eq 0 && "${toml_scan}" == "MISSING_TOML_PARSER" ]]; then
          set +e
          grep -qiE "${sunset_regex}" < <(
            awk '
              /^[[:space:]]*\[tui\.model_availability_nux\][[:space:]]*$/ { skip=1; next }
              /^[[:space:]]*\[/ { skip=0 }
              !skip { print }
            ' "${cfg}" 2>/dev/null
          )
          sunset_rc=$?
          set -e
        elif [[ "${toml_scan_rc}" -ne 0 || -z "${toml_scan}" || "${toml_scan}" == ERR:* ]]; then
          sunset_rc=2
        elif [[ "${toml_scan}" == "SUNSET" ]]; then
          sunset_rc=0
        elif [[ "${toml_scan}" == "HOOK_WRAPPER" ]]; then
          sunset_rc=1
          hook_wrapper_hit=1
        else
          sunset_rc=1
        fi
      fi
    else
      set +e
      LC_ALL=C grep -qiE "${sunset_regex}" "${cfg}" 2>/dev/null
      sunset_rc=$?
      set -e
    fi
    if [[ "${hook_wrapper_hit}" -eq 1 ]]; then
      fail "Retired wrapper hook/MCP executable or unsupported shell input in ${cfg}. Use bash -c '...' or a script file instead of stdin or a dollar-quoted command name."
      sunset_hits=$((sunset_hits + 1))
    elif [[ "${sunset_rc}" -eq 0 ]]; then
      fail "Sunset 2026-11-30 model slug detected in ${cfg} (banned from active slots)"
      sunset_hits=$((sunset_hits + 1))
    elif [[ "${sunset_rc}" -ge 2 ]]; then
      fail "Unable to scan ${cfg} for 2026-11-30 sunset model slugs (scan exit=${sunset_rc}; invalid or unreadable)"
      sunset_errors=$((sunset_errors + 1))
    fi
  done
  local hooks_cfg="${HOME}/.gemini/config/hooks.json"
  if [[ -e "${hooks_cfg}" || -L "${hooks_cfg}" ]]; then
    if [[ ! -f "${hooks_cfg}" ]]; then
      fail "Global hooks config path is not a readable regular file: ${hooks_cfg}"
      sunset_errors=$((sunset_errors + 1))
    elif [[ -n "${PYTHON_BIN}" ]]; then
      local hooks_scan=""
      hooks_scan="$(_doctor_scan_structured_config hooks_json "${hooks_cfg}" || echo "ERR:python_failed")"
      if [[ "${hooks_scan}" == "HOOK_WRAPPER" ]]; then
        fail "Retired wrapper hook executable or unsupported shell input in ${hooks_cfg}. Use bash -c '...' or a script file instead of stdin or a dollar-quoted command name."
        sunset_hits=$((sunset_hits + 1))
      elif [[ "${hooks_scan}" != "OK" ]]; then
        fail "Unable to scan ${hooks_cfg} for retired wrapper hooks (${hooks_scan})"
        sunset_errors=$((sunset_errors + 1))
      fi
    fi
  fi
  if [[ "${bleed_hits}" -eq 0 && "${bleed_errors}" -eq 0 ]]; then
    pass "Zero global trading/WSL2 bleed across Layer-A configs"
  fi
  if [[ "${sunset_hits}" -eq 0 && "${sunset_errors}" -eq 0 ]]; then
    pass "Zero 2026-11-30 sunset model slugs across global runtime configs"
  fi

  local codex_cfg="${HOME}/.codex/config.toml"
  if [[ ! -e "${codex_cfg}" && ! -L "${codex_cfg}" ]]; then
    fail "Missing managed Codex config (${codex_cfg}): required by ADR-0004 for normal-speed defaults (model=${CODEX_DEFAULT_MODEL}, model_reasoning_effort=${CODEX_DEFAULT_REASONING_EFFORT}, service_tier=${CODEX_DEFAULT_SERVICE_TIER}, features.fast_mode=false); run scripts/install-mac-foundation.sh"
  elif [[ ! -f "${codex_cfg}" ]]; then
    fail "Managed Codex config (${codex_cfg}) is not a readable regular file: required by ADR-0004 for normal-speed defaults; run scripts/install-mac-foundation.sh"
  else
    if [[ ! -r "${codex_cfg}" ]]; then
      fail "Codex config (${codex_cfg}) unreadable (permission denied)"
    elif [[ -z "${PYTHON_BIN}" ]]; then
      fail "Codex config (${codex_cfg}) cannot be validated: Python 3 interpreter unavailable"
    else
      local codex_check_out=""
      local codex_py_rc=0
      set +e
      codex_check_out="$("${PYTHON_BIN}" - \
        "${codex_cfg}" \
        "${CODEX_DEFAULT_MODEL}" \
        "${CODEX_DEFAULT_REASONING_EFFORT}" \
        "${CODEX_DEFAULT_SERVICE_TIER}" <<'PY'
import sys

sys.path = [p for p in sys.path if p != ""]

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        print("FATAL:MISSING_TOML_PARSER")
        sys.exit(0)

path, want_model, want_effort, want_tier = sys.argv[1:5]
try:
    with open(path, "rb") as fh:
        doc = tomllib.load(fh)
except Exception as exc:
    print(f"FATAL:ERR:{type(exc).__name__}")
    sys.exit(0)


def fmt_val(val):
    if val is None:
        return "<unset>"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, str):
        safe = val.replace("\n", " ").replace("\r", " ")
        return safe[:48] if len(safe) > 48 else safe
    return f"<{type(val).__name__}>"


# 1. Hooks check (Codex 0.172.0 precedence: canonical `hooks` overrides legacy `codex_hooks`).
if "features" not in doc:
    print("HOOKS:OK")
else:
    features = doc["features"]
    if not isinstance(features, dict):
        print(f"HOOKS:INVALID_TYPE:features expected table/dict, got {type(features).__name__}")
    else:
        invalid_hook = None
        for key in ("hooks", "codex_hooks"):
            if key in features and not isinstance(features[key], bool):
                invalid_hook = f"features.{key} expected bool, got {type(features[key]).__name__}"
                break
        if invalid_hook is not None:
            print(f"HOOKS:INVALID_TYPE:{invalid_hook}")
        elif "hooks" in features:
            print("HOOKS:DISABLED:features.hooks" if features["hooks"] is False else "HOOKS:OK")
        elif "codex_hooks" in features:
            print(
                "HOOKS:DISABLED:features.codex_hooks"
                if features["codex_hooks"] is False
                else "HOOKS:OK"
            )
        else:
            print("HOOKS:OK")

# 2. Four effective normal-speed Codex defaults + ultrafast_mode guard.
drift = []
got_model = doc.get("model")
if not isinstance(got_model, str) or got_model != want_model:
    drift.append(f"model={fmt_val(got_model)}!={want_model}")

got_effort = doc.get("model_reasoning_effort")
if not isinstance(got_effort, str) or got_effort != want_effort:
    drift.append(f"model_reasoning_effort={fmt_val(got_effort)}!={want_effort}")

got_tier = doc.get("service_tier")
if not isinstance(got_tier, str) or got_tier != want_tier:
    drift.append(f"service_tier={fmt_val(got_tier)}!={want_tier}")

features_tbl = doc.get("features")
if not isinstance(features_tbl, dict):
    drift.append(f"features.fast_mode={fmt_val(None)}!=false")
else:
    if "fast_mode" not in features_tbl or features_tbl["fast_mode"] is not False:
        drift.append(f"features.fast_mode={fmt_val(features_tbl.get('fast_mode'))}!=false")
    if "ultrafast_mode" in features_tbl and features_tbl["ultrafast_mode"] is not False:
        drift.append(f"features.ultrafast_mode={fmt_val(features_tbl.get('ultrafast_mode'))}!=false")

if drift:
    print("DEFAULTS:DRIFT:" + ",".join(drift))
else:
    print("DEFAULTS:OK")

# 3. Optional outer-loop budgets ([goals].max_goal_token_budget & [agents].max_concurrent_threads_per_session).
budget_drift = []
goals_tbl = doc.get("goals")
got_goal_budget = None
if goals_tbl is not None:
    if not isinstance(goals_tbl, dict):
        budget_drift.append(f"goals={fmt_val(goals_tbl)}!=table")
    elif "max_goal_token_budget" in goals_tbl:
        raw_gb = goals_tbl["max_goal_token_budget"]
        if isinstance(raw_gb, bool) or not isinstance(raw_gb, int) or raw_gb < 1:
            budget_drift.append(f"goals.max_goal_token_budget={fmt_val(raw_gb)}!=int>=1")
        else:
            got_goal_budget = raw_gb

agents_tbl = doc.get("agents")
got_max_threads = None
if agents_tbl is not None:
    if not isinstance(agents_tbl, dict):
        budget_drift.append(f"agents={fmt_val(agents_tbl)}!=table")
    elif "max_concurrent_threads_per_session" in agents_tbl:
        raw_mt = agents_tbl["max_concurrent_threads_per_session"]
        if isinstance(raw_mt, bool) or not isinstance(raw_mt, int) or raw_mt < 1:
            budget_drift.append(f"agents.max_concurrent_threads_per_session={fmt_val(raw_mt)}!=int>=1")
        else:
            got_max_threads = raw_mt

if budget_drift:
    print("BUDGETS:DRIFT:" + ",".join(budget_drift))
elif got_goal_budget is not None or got_max_threads is not None:
    parts = []
    if got_goal_budget is not None:
        parts.append(f"goals.max_goal_token_budget={got_goal_budget}")
    if got_max_threads is not None:
        parts.append(f"agents.max_concurrent_threads_per_session={got_max_threads}")
    print("BUDGETS:OK:" + ",".join(parts))
PY
)"
      codex_py_rc=$?
      set -e
      if [[ "${codex_py_rc}" -ne 0 || -z "${codex_check_out}" ]]; then
        fail "Codex config (${codex_cfg}) check failed (python exit=${codex_py_rc})"
      else
        local codex_line=""
        while IFS= read -r codex_line; do
          [[ -n "${codex_line}" ]] || continue
          case "${codex_line}" in
            FATAL:MISSING_TOML_PARSER)
              fail "Codex config (${codex_cfg}) cannot be validated: Python TOML parser missing (require Python 3.11+ tomllib or tomli)"
              ;;
            FATAL:*)
              fail "Codex config (${codex_cfg}) parse error while checking features.hooks: ${codex_line#FATAL:}"
              ;;
            HOOKS:OK)
              pass "Codex config (~/.codex/config.toml) preserves Orca-managed hooks (features.hooks not disabled)"
              ;;
            HOOKS:DISABLED:features.hooks)
              fail "Codex config (${codex_cfg}) sets features.hooks = false, disabling Orca-managed Codex hooks"
              ;;
            HOOKS:DISABLED:features.codex_hooks)
              fail "Codex config (${codex_cfg}) sets legacy features.codex_hooks = false, disabling Orca-managed Codex hooks"
              ;;
            HOOKS:INVALID_TYPE:*)
              fail "Codex config (${codex_cfg}) has schema-invalid hooks setting (${codex_line#HOOKS:INVALID_TYPE:})"
              ;;
            DEFAULTS:OK)
              pass "Codex config (~/.codex/config.toml) effective defaults verified (model=${CODEX_DEFAULT_MODEL}, model_reasoning_effort=${CODEX_DEFAULT_REASONING_EFFORT}, service_tier=${CODEX_DEFAULT_SERVICE_TIER}, features.fast_mode=false)"
              ;;
            DEFAULTS:DRIFT:*)
              fail "Codex config (${codex_cfg}) managed defaults drift (${codex_line#DEFAULTS:DRIFT:})"
              ;;
            BUDGETS:OK:*)
              pass "Codex config (~/.codex/config.toml) outer-loop budgets verified (${codex_line#BUDGETS:OK:})"
              ;;
            BUDGETS:DRIFT:*)
              fail "Codex config (${codex_cfg}) invalid outer-loop budget setting (${codex_line#BUDGETS:DRIFT:})"
              ;;
            *)
              fail "Codex config (${codex_cfg}) unexpected validator output: ${codex_line}"
              ;;
          esac
        done <<< "${codex_check_out}"
      fi
    fi
  fi

  local claude_cfg="${HOME}/.claude/settings.json"
  if [[ ! -e "${claude_cfg}" && ! -L "${claude_cfg}" ]]; then
    fail "Missing managed Claude config (${claude_cfg}): required by ADR-0004 for normal-speed defaults (fastMode=false); run scripts/install-mac-foundation.sh"
  elif [[ ! -f "${claude_cfg}" ]]; then
    fail "Managed Claude config (${claude_cfg}) is not a readable regular file: required by ADR-0004 for normal-speed defaults; run scripts/install-mac-foundation.sh"
  else
    if [[ ! -r "${claude_cfg}" ]]; then
      fail "Claude config (${claude_cfg}) unreadable (permission denied)"
    elif [[ -z "${PYTHON_BIN}" ]]; then
      fail "Claude config (${claude_cfg}) cannot be validated: Python 3 interpreter unavailable"
    else
      local claude_check=""
      local claude_py_rc=0
      set +e
      claude_check="$("${PYTHON_BIN}" -I - "${claude_cfg}" <<'PY'
import json, sys

try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
    sys.exit(0)

if not isinstance(doc, dict):
    print("INVALID_TYPE:root expected object")
    sys.exit(0)

if "fastMode" not in doc:
    print("DRIFT:fastMode=<unset>!=false")
elif not isinstance(doc["fastMode"], bool):
    print(f"INVALID_TYPE:fastMode expected bool, got {type(doc['fastMode']).__name__}")
elif doc["fastMode"] is not False:
    print("DRIFT:fastMode=true!=false")
else:
    print("OK")
PY
)"
      claude_py_rc=$?
      set -e
      if [[ "${claude_py_rc}" -ne 0 || -z "${claude_check}" ]]; then
        fail "Claude config (${claude_cfg}) check failed (python exit=${claude_py_rc})"
      elif [[ "${claude_check}" == "OK" ]]; then
        pass "Claude config (~/.claude/settings.json) effective defaults verified (fastMode=false)"
      elif [[ "${claude_check}" == DRIFT:* ]]; then
        fail "Claude config (${claude_cfg}) managed defaults drift (${claude_check#DRIFT:})"
      elif [[ "${claude_check}" == INVALID_TYPE:* ]]; then
        fail "Claude config (${claude_cfg}) has schema-invalid defaults setting (${claude_check#INVALID_TYPE:})"
      else
        fail "Claude config (${claude_cfg}) invalid JSON or parse error: ${claude_check}"
      fi
    fi
  fi

  local opencode_cfg="${HOME}/.config/opencode/opencode.json"
  if [[ -f "${opencode_cfg}" ]]; then
    if [[ ! -r "${opencode_cfg}" ]]; then
      fail "OpenCode config (${opencode_cfg}) unreadable (permission denied)"
    elif [[ -z "${PYTHON_BIN}" ]]; then
      fail "OpenCode config (${opencode_cfg}) cannot be validated: Python 3 interpreter unavailable"
    else
      local oc_check=""
      local oc_py_rc=0
      set +e
      oc_check="$("${PYTHON_BIN}" -I - "${opencode_cfg}" <<'PY'
import json, sys

try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        print("INVALID_TYPE:root expected object")
        sys.exit(0)
    if "mcp" in doc and not isinstance(doc["mcp"], dict):
        print("INVALID_TYPE:mcp expected object")
        sys.exit(0)
    print("OK")
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
PY
)"
      oc_py_rc=$?
      set -e
      if [[ "${oc_py_rc}" -ne 0 ]]; then
        fail "OpenCode config (${opencode_cfg}) check failed (python exit=${oc_py_rc})"
      elif [[ "${oc_check}" == "OK" ]]; then
        pass "OpenCode config (~/.config/opencode/opencode.json) is valid JSON"
      else
        fail "OpenCode config (${opencode_cfg}) invalid JSON or schema: ${oc_check}"
      fi
    fi
  fi

  if [[ -n "${PYTHON_BIN}" ]]; then
    local rt_ok=false
    local rt_rec=""
    while IFS= read -r -d '' rt_rec; do
      if [[ "${rt_rec}" == "OK" ]]; then
        rt_ok=true
      elif [[ "${rt_rec}" == PASS:* ]]; then
        pass "${rt_rec#PASS:}"
      elif [[ "${rt_rec}" == FAIL:* ]]; then
        fail "${rt_rec#FAIL:}"
      fi
    done < <("${PYTHON_BIN}" - "${HOME}" "${PATH}" "${CODEBASE_MEMORY_VERSION_LINE}" "${global_mcp}" "${codex_cfg}" "${opencode_cfg}" 2>/dev/null <<'PY' || true
import json, os, pathlib, shutil, subprocess, sys

sys.path = [p for p in sys.path if p != ""]

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

home_dir, path_env, expected_cbm_line, global_mcp_p, codex_p, opencode_p = sys.argv[1:7]


def emit(kind, msg):
    sys.stdout.write(f"{kind}:{msg}\0")


def resolve_cmd(cmd):
    c = cmd.strip()
    if not c:
        return None
    if c.startswith("~/"):
        c = os.path.join(home_dir, c[2:])
    if "/" in c:
        return c if (os.path.isfile(c) and os.access(c, os.X_OK)) else None
    found = shutil.which(c, path=path_env)
    return found if (found and os.path.isfile(found) and os.access(found, os.X_OK)) else None


def verify_exec(label, srv_name, cmd):
    if not isinstance(cmd, str) or not cmd.strip():
        emit("FAIL", f"Runtime MCP command unusable ({label} / {srv_name}): missing or non-string command")
        return False
    exe = resolve_cmd(cmd)
    if not exe:
        emit("FAIL", f"Runtime MCP command unusable ({label} / {srv_name}): executable missing or not +x ({cmd})")
        return False
    try:
        proc = subprocess.run(
            [exe, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:
        emit("FAIL", f"Runtime MCP command unusable ({label} / {srv_name}): failed to invoke {exe} ({type(exc).__name__})")
        return False
    if srv_name in ("codebase-memory", "codebase-memory-mcp"):
        lines = proc.stdout.splitlines()
        if proc.returncode != 0 or expected_cbm_line not in lines:
            emit(
                "FAIL",
                f"Runtime MCP command unusable ({label} / {srv_name}): {exe} failed exact version check "
                f"(expected '{expected_cbm_line}', got rc={proc.returncode})",
            )
            return False
    elif srv_name == "xerj":
        if proc.returncode != 0:
            emit(
                "FAIL",
                f"Runtime MCP command unusable ({label} / {srv_name}): {exe} --version exited {proc.returncode}",
            )
            return False
    return True


# 1. ~/.gemini/config/mcp_config.json (verify configured commands when JSON is valid)
mcp_path = pathlib.Path(global_mcp_p)
if mcp_path.is_file() and os.access(mcp_path, os.R_OK):
    try:
        doc = json.loads(mcp_path.read_text(encoding="utf-8"))
        servers = doc.get("mcpServers") if isinstance(doc, dict) else None
        if isinstance(servers, dict):
            checked = 0
            all_ok = True
            for srv in ("codebase-memory", "codebase-memory-mcp", "xerj"):
                if srv in servers:
                    entry = servers[srv]
                    checked += 1
                    if not isinstance(entry, dict):
                        emit("FAIL", f"Runtime MCP command unusable ({global_mcp_p} / {srv}): server entry is not an object")
                        all_ok = False
                    elif not verify_exec(global_mcp_p, srv, entry.get("command")):
                        all_ok = False
            if checked > 0 and all_ok:
                emit("PASS", "Global MCP config (~/.gemini/config/mcp_config.json) configured executables verified")
    except Exception:
        pass

# 2. ~/.codex/config.toml (verify configured mcp_servers commands if present)
codex_path = pathlib.Path(codex_p)
if codex_path.is_file() and os.access(codex_path, os.R_OK) and tomllib is not None:
    try:
        with open(codex_path, "rb") as fh:
            cdoc = tomllib.load(fh)
        if "mcp_servers" in cdoc:
            cservers = cdoc["mcp_servers"]
            if not isinstance(cservers, dict):
                emit("FAIL", f"Codex config ({codex_p}) has invalid mcp_servers type (expected table)")
            else:
                checked = 0
                all_ok = True
                for srv in ("codebase-memory", "codebase-memory-mcp", "xerj"):
                    if srv in cservers:
                        entry = cservers[srv]
                        checked += 1
                        if not isinstance(entry, dict):
                            emit("FAIL", f"Runtime MCP command unusable ({codex_p} / {srv}): server entry is not a table")
                            all_ok = False
                        elif not verify_exec(codex_p, srv, entry.get("command")):
                            all_ok = False
                if checked > 0 and all_ok:
                    emit("PASS", "Codex config (~/.codex/config.toml) configured MCP executables verified")
    except Exception:
        pass

# 3. ~/.config/opencode/opencode.json (verify configured mcp commands if present)
oc_path = pathlib.Path(opencode_p)
if oc_path.is_file() and os.access(oc_path, os.R_OK):
    try:
        odoc = json.loads(oc_path.read_text(encoding="utf-8"))
        if isinstance(odoc, dict) and isinstance(odoc.get("mcp"), dict):
            oservers = odoc["mcp"]
            checked = 0
            all_ok = True
            for srv in ("codebase-memory", "codebase-memory-mcp", "xerj"):
                if srv in oservers:
                    entry = oservers[srv]
                    checked += 1
                    if not isinstance(entry, dict):
                        emit("FAIL", f"Runtime MCP command unusable ({opencode_p} / {srv}): server entry is not an object")
                        all_ok = False
                    elif entry.get("enabled") is False:
                        continue
                    else:
                        raw_cmd = entry.get("command")
                        if not isinstance(raw_cmd, list) or not raw_cmd or not all(isinstance(x, str) for x in raw_cmd):
                            emit("FAIL", f"Runtime MCP command unusable ({opencode_p} / {srv}): command must be a non-empty string list")
                            all_ok = False
                        elif not verify_exec(opencode_p, srv, raw_cmd[0]):
                            all_ok = False
            if checked > 0 and all_ok:
                emit("PASS", "OpenCode config (~/.config/opencode/opencode.json) configured MCP executables verified")
    except Exception:
        pass

sys.stdout.write("OK\0")
PY
    )
    if [[ "${rt_ok}" != true ]]; then
      fail "Runtime MCP executable verifier failed; refusing to assume configured commands are runnable"
    fi
  fi

  local canonical_skills="${HOME}/.agents/skills"
  if [[ -L "${HOME}/.gemini/skills" && -d "${canonical_skills}" && -n "${PYTHON_BIN}" ]]; then
    local gemini_skill_check=""
    gemini_skill_check="$("${PYTHON_BIN}" -I - "${HOME}/.gemini/skills" "${canonical_skills}" <<'PY' || echo "ERR:python_failed"
import os, re, sys

gemini_dir, canonical = sys.argv[1], sys.argv[2]
bleed_re = re.compile(
    r"nautilus|edgartools|alpaca|ibkr|tradingview|tv-official-mcp|quant-research|quantstats|mlfinlab|tier0|sota_data_root",
    re.I,
)
if os.path.realpath(gemini_dir) != os.path.realpath(canonical):
    print("SHADOW")
    sys.exit(0)
bad = []
try:
    for entry in sorted(os.listdir(canonical)):
        if entry.startswith("."):
            continue
        if bleed_re.search(entry):
            bad.append(entry)
except OSError:
    print("ERR:unreadable")
    sys.exit(0)
if bad:
    print("BLEED:" + ",".join(bad))
else:
    print("OK")
PY
    )"
    case "${gemini_skill_check}" in
      OK)
        pass "${HOME}/.gemini/skills symlinked directly to canonical ~/.agents/skills (domain-neutral Layer-A skills)"
        ;;
      BLEED:*)
        fail "Global domain bleed detected in ~/.gemini/skills -> ~/.agents/skills: ${gemini_skill_check#BLEED:}"
        ;;
      SHADOW)
        warn "${HOME}/.gemini/skills symlink is dangling or points outside canonical ~/.agents/skills (shadowing risk)"
        ;;
      *)
        fail "Failed to verify ~/.gemini/skills symlink parity (${gemini_skill_check})"
        ;;
    esac
  elif [[ -d "${HOME}/.gemini/skills" ]] && [[ -n "$(ls -A "${HOME}/.gemini/skills" 2>/dev/null || true)" ]]; then
    warn "${HOME}/.gemini/skills is non-empty and shadows ~/.agents/skills"
  else
    pass "Zero ~/.gemini/skills shadowing of canonical ~/.agents/skills"
  fi

  if [[ ! -d "${canonical_skills}" ]]; then
    fail "Canonical skill root missing: ${canonical_skills}"
  elif [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify runtime skill symlinks"
  else
    local skills_real missing_skill_links=0 sdir s_real
    skills_real="$("${PYTHON_BIN}" -I -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${canonical_skills}" 2>/dev/null || true)"
    for sdir in \
      "${HOME}/.claude/skills" \
      "${HOME}/.codex/skills" \
      "${HOME}/.config/opencode/skills" \
      "${HOME}/.pi/agent/skills"; do
      if [[ -e "${sdir}" ]]; then
        s_real="$("${PYTHON_BIN}" -I -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${sdir}" 2>/dev/null || true)"
        if [[ -z "${skills_real}" || "${s_real}" != "${skills_real}" ]]; then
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

# 4. Verify the installed practice against the same pins the foundation installer uses.
check_agy_practice_pin() {
  local plugin="${HOME}/.gemini/config/plugins/agy-sota-practice"
  local stamp="${HOME}/.local/state/mac-sota/agy-sota-practice.commit-sha"
  [[ -e "${plugin}" || -L "${plugin}" || -e "${stamp}" || -L "${stamp}" ]] || return 0
  local installer="${SCRIPT_DIR}/install-mac-foundation.sh"
  local version="" sha="" tree_sha="" route_rel="" route_sha256=""
  version="$(sed -nE 's/^readonly AGY_PRACTICE_VERSION="([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' "${installer}")"
  sha="$(sed -nE 's/^readonly AGY_PRACTICE_COMMIT_SHA="([0-9a-f]{40})"$/\1/p' "${installer}")"
  tree_sha="$(sed -nE 's/^readonly AGY_PRACTICE_TREE_SHA="([0-9a-f]{40})"$/\1/p' "${installer}")"
  route_rel="$(sed -nE 's/^readonly AGY_PRACTICE_DISPATCH_ROUTE_REL="([^"]+)"$/\1/p' "${installer}")"
  route_sha256="$(sed -nE 's/^readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="([0-9a-f]{64})"$/\1/p' "${installer}")"
  if [[ -z "${version}" || -z "${sha}" || -z "${tree_sha}" || -z "${route_rel}" || -z "${route_sha256}" ]]; then
    fail "Cannot resolve agy-sota-practice installer pins"
    return 0
  fi

  local dir_ok=true
  if [[ ! -d "${plugin}" || -L "${plugin}" ]]; then
    fail "agy-sota-practice plugin directory missing or symlinked: ${plugin}"
    dir_ok=false
  elif [[ -n "${PYTHON_BIN}" && -f "${plugin}/plugin.json" && ! -L "${plugin}/plugin.json" ]] &&
    "${PYTHON_BIN}" -IB -c 'import json, sys
with open(sys.argv[1], encoding="utf-8") as manifest:
    sys.exit(json.load(manifest).get("version") != sys.argv[2])' "${plugin}/plugin.json" "${version}" 2>/dev/null; then
    pass "agy-sota-practice version matches ${version}"
  else
    fail "agy-sota-practice version missing or different from ${version}"
  fi

  if [[ -f "${stamp}" && ! -L "${stamp}" ]] && cmp -s "${stamp}" <(printf '%s\n' "${sha}"); then
    pass "agy-sota-practice commit stamp matches ${sha}"
  else
    fail "agy-sota-practice commit stamp missing or different from ${sha}"
  fi

  [[ "${dir_ok}" == true ]] || return 0

  if [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify agy-sota-practice dispatch_route.py digest or raw plugin tree"
    return 0
  fi

  local check_out="" line="" route_line="" tree_line=""
  check_out="$("${PYTHON_BIN}" -IB - "${plugin}" "${route_rel}" "${route_sha256}" "${tree_sha}" <<'PY' 2>/dev/null || true
import hashlib
import os
import stat
import sys

plugin_dir, route_rel, expected_route, expected_tree = sys.argv[1:5]
root_dir = plugin_dir.rstrip("/") or "/"
open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)


def clean(msg):
    return str(msg).replace("\r", " ").replace("\n", " ")


def read_regular_raw(path):
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("symlink or non-regular entry")
    fd = os.open(path, open_flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError("symlink or non-regular entry")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read()
        return fst.st_mode, data
    finally:
        if fd >= 0:
            os.close(fd)


def check_route():
    if not route_rel or route_rel.startswith("/"):
        return "ROUTE_FAIL|invalid route path (%s)" % clean(route_rel)
    parts = route_rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "ROUTE_FAIL|invalid route path (%s)" % clean(route_rel)
    cur = root_dir
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return "ROUTE_FAIL|missing (%s)" % clean(route_rel)
        except OSError as exc:
            return "ROUTE_FAIL|unreadable parent (%s: %s)" % (clean(route_rel), clean(exc))
        if not stat.S_ISDIR(st.st_mode):
            return "ROUTE_FAIL|symlink or non-directory parent (%s)" % clean(route_rel)
    route_path = os.path.join(cur, parts[-1])
    try:
        route_mode, route_data = read_regular_raw(route_path)
    except FileNotFoundError:
        return "ROUTE_FAIL|missing (%s)" % clean(route_rel)
    except (OSError, ValueError) as exc:
        return "ROUTE_FAIL|%s (%s)" % (clean(exc), clean(route_rel))
    # Native Git mode (`core.fileMode=true`) uses owner-execute (`0o100`) only,
    # kept explicitly distinct from any stricter local POSIX permission rule.
    if route_mode & 0o100:
        return "ROUTE_FAIL|owner-execute bit set (mode 0o%03o -> Git mode 100755, expected Git mode 100644)" % (
            stat.S_IMODE(route_mode),
        )
    actual_sha256 = hashlib.sha256(route_data).hexdigest()
    if actual_sha256 != expected_route:
        return "ROUTE_FAIL|SHA-256 mismatch (got %s, expected %s)" % (
            actual_sha256,
            expected_route,
        )
    return "ROUTE_PASS|%s" % actual_sha256


def hash_git_tree(dir_path, rel_prefix):
    st_dir = os.lstat(dir_path)
    if not stat.S_ISDIR(st_dir.st_mode):
        raise ValueError("not a directory (%s)" % (rel_prefix or "."))
    with os.scandir(dir_path) as it:
        children = list(it)
    if not children:
        raise ValueError("unexpected empty directory (%s)" % (rel_prefix or "."))
    entries = []
    file_count = 0
    for entry in children:
        rel_name = entry.name if not rel_prefix else (rel_prefix + "/" + entry.name)
        st = os.lstat(entry.path)
        name_bytes = os.fsencode(entry.name)
        if stat.S_ISDIR(st.st_mode):
            sub_digest, sub_count = hash_git_tree(entry.path, rel_name)
            file_count += sub_count
            entries.append((name_bytes + b"/", b"40000 " + name_bytes + b"\0" + sub_digest))
        elif stat.S_ISREG(st.st_mode):
            mode_bits, data = read_regular_raw(entry.path)
            # Native Git tree mode (`core.fileMode=true`) inspects owner-execute (`0o100`) only,
            # kept explicitly distinct from any stricter local POSIX permission rule.
            mode = b"100755" if (mode_bits & 0o100) else b"100644"
            bh = hashlib.sha1()
            bh.update(("blob %d\0" % len(data)).encode("ascii"))
            bh.update(data)
            file_count += 1
            entries.append((name_bytes, mode + b" " + name_bytes + b"\0" + bh.digest()))
        else:
            raise ValueError("unexpected symlink or non-regular entry (%s)" % rel_name)
    entries.sort(key=lambda item: item[0])
    body = b"".join(raw for _, raw in entries)
    th = hashlib.sha1()
    th.update(("tree %d\0" % len(body)).encode("ascii"))
    th.update(body)
    return th.digest(), file_count


print(check_route())
try:
    actual_tree_bytes, total_files = hash_git_tree(root_dir, "")
    actual_tree_hex = actual_tree_bytes.hex()
except (OSError, ValueError) as exc:
    print("TREE_FAIL|%s" % clean(exc))
else:
    if actual_tree_hex == expected_tree:
        print("TREE_PASS|%s|%d" % (actual_tree_hex, total_files))
    else:
        print(
            "TREE_FAIL|raw Git tree SHA mismatch (got %s, expected %s, files=%d; "
            "check missing, byte/CRLF-modified, mode-flipped, or extra files)"
            % (actual_tree_hex, expected_tree, total_files)
        )
PY
)"
  while IFS= read -r line; do
    case "${line}" in
      ROUTE_*) route_line="${line}" ;;
      TREE_*) tree_line="${line}" ;;
    esac
  done <<< "${check_out}"

  case "${route_line}" in
    ROUTE_PASS\|*)
      pass "agy-sota-practice dispatch_route.py SHA-256 matches ${route_sha256} (Git mode 100644)"
      ;;
    ROUTE_FAIL\|*)
      fail "agy-sota-practice dispatch_route.py drift: ${route_line#ROUTE_FAIL|}"
      ;;
    *)
      fail "agy-sota-practice dispatch_route.py verification failed unexpectedly"
      ;;
  esac

  case "${tree_line}" in
    TREE_PASS\|*)
      local tree_meta="${tree_line#TREE_PASS|}"
      local tree_count="${tree_meta#*|}"
      pass "agy-sota-practice raw plugin tree matches ${tree_sha} (${tree_count} files)"
      ;;
    TREE_FAIL\|*)
      fail "agy-sota-practice raw plugin tree drift: ${tree_line#TREE_FAIL|}"
      ;;
    *)
      fail "agy-sota-practice raw plugin tree verification failed unexpectedly"
      ;;
  esac
}

# Strict validation across all installed off-repo plugins
check_agy_plugins() {
  check_agy_practice_pin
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
    local val_out=""
    local val_rc=0
    set +e
    val_out="$(agy plugin validate --strict --json "${plugin_dir}" 2>/dev/null </dev/null)"
    val_rc=$?
    set -e
    if [[ "${val_rc}" -eq 0 ]]; then
      pass "agy plugin validate --strict PASS: ${pname}"
    elif [[ -n "${PYTHON_BIN}" && -n "${val_out}" ]]; then
      local val_class=""
      val_class="$("${PYTHON_BIN}" -I - "${val_out}" <<'PY' 2>/dev/null || echo "FAIL"
import json, re, sys

try:
    doc = json.loads(sys.argv[1])
except Exception:
    print("FAIL")
    sys.exit(0)
if not isinstance(doc, dict):
    print("FAIL")
    sys.exit(0)
findings = doc.get("findings")
if not isinstance(findings, list) or not findings:
    print("FAIL")
    sys.exit(0)
prefix_warnings = 0
skill_body_warnings = 0
for item in findings:
    if not isinstance(item, dict):
        print("FAIL")
        sys.exit(0)
    sev = str(item.get("severity", "")).lower()
    fname = str(item.get("file", ""))
    msg = str(item.get("message", ""))
    skill_match = re.fullmatch(r"skills/([^/]+)/SKILL\.md", fname)
    if (
        sev == "warning"
        and fname == "mcp_config.json"
        and "and a tool name can have at most 64" in msg
    ):
        prefix_warnings += 1
    elif (
        sev == "warning"
        and skill_match is not None
        and skill_match.group(1) not in (".", "..")
        and "only the first 24000 are loaded" in msg
    ):
        skill_body_warnings += 1
    else:
        print("FAIL")
        sys.exit(0)
if skill_body_warnings == 0:
    print(f"PREFIX_WARN:{prefix_warnings}")
elif prefix_warnings == 0:
    print(f"SKILL_BODY_WARN:{skill_body_warnings}")
else:
    print(f"COMBINED_WARN:{prefix_warnings}:{skill_body_warnings}")
PY
)"
      if [[ "${val_class}" == PREFIX_WARN:* ]]; then
        warn "agy plugin validate --strict WARN (0 errors; ${val_class#PREFIX_WARN:} MCP 64-char prefix-length warning(s) on agy 1.5.27+): ${pname}"
      elif [[ "${val_class}" == SKILL_BODY_WARN:* ]]; then
        warn "agy plugin validate --strict WARN (0 errors; ${val_class#SKILL_BODY_WARN:} SKILL.md 24KB body truncation warning(s)): ${pname}"
      elif [[ "${val_class}" == COMBINED_WARN:* ]]; then
        local warn_counts="${val_class#COMBINED_WARN:}"
        warn "agy plugin validate --strict WARN (0 errors; ${warn_counts%%:*} MCP 64-char prefix-length warning(s) on agy 1.5.27+, ${warn_counts#*:} SKILL.md 24KB body truncation warning(s)): ${pname}"
      else
        fail "agy plugin validate --strict FAILED: ${pname}"
      fi
    else
      fail "agy plugin validate --strict FAILED: ${pname}"
    fi
  done
  if [[ "${count}" -eq 0 ]]; then
    warn "Zero off-repo plugins installed in ${plugins_dir}"
  fi
}

# 5. Core CLI pins
check_retired_shims_and_excluded_harnesses() {
  if [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify retired shims"
    return 0
  fi

  local scan_ok=false
  local rec=""
  while IFS= read -r -d '' rec; do
    if [[ "${rec}" == "OK" ]]; then
      scan_ok=true
    elif [[ "${rec}" == FAIL:* ]]; then
      fail "${rec#FAIL:}"
    fi
  done < <("${PYTHON_BIN}" -I - "${HOME}" 2>/dev/null <<'PY' || true
import os, pathlib, stat, sys

home = pathlib.Path(sys.argv[1])

# Retired global shims matching upstream agy-sota-convergence scripts/audit_ecosystem_hygiene.py
# (RETIRED_SHIM_NAMES, including rtk parity from Manifest v3.4.4).
# Per ADR-0004 (2026-12-14 Owner Directive), API-key-only loopback omniroute-direct is admitted
# on demand for Lane-2 banked_api workloads while consumer-OAuth proxying and retired
# org.omniroute.local.plist remain hard-banned, and omp 19.6.0 stays among the 7 kept runtimes.
retired_order = ("qmd", "omc", "omx", "muse", "dsh", "rtk")
retired_names = frozenset(retired_order)
exec_suffixes = frozenset(("", ".cmd", ".ps1", ".exe", ".bat", ".sh"))
forbidden_filenames = frozenset((
    "config.json",
    "mcp_config.json",
    "settings.json",
    "mcp_oauth_tokens.json",
    "auth.json",
    ".git-credentials",
    ".netrc",
    "_netrc",
))
forbidden_path_parts = frozenset(("upstream", ".ssh", ".aws", ".docker", ".kube", ".gnupg"))

# Matches agy-sota-convergence scripts/audit_ecosystem_hygiene.py scan roots.
scan_specs = (
    (".local/share/mise/shims", True),
    (".local/bin", True),
    (".local/npm-global/bin", True),
    (".bun/bin", False),
)

retired_found = set()
unreadable = []


def matches_forbidden(cand):
    ncf = cand.name.casefold()
    return (
        ncf.startswith(".env")
        or ncf in forbidden_filenames
        or any(part.casefold() in forbidden_path_parts for part in cand.parts)
    )


def is_eligible_dir(path):
    if matches_forbidden(path):
        return False
    try:
        return not matches_forbidden(path.resolve(strict=False))
    except (OSError, RuntimeError) as exc:
        err = getattr(exc, "strerror", None) or type(exc).__name__
        unreadable.append((str(path), str(err)))
        return False


for rel_dir, check_retired in scan_specs:
    sdir = home / rel_dir
    if not is_eligible_dir(sdir):
        continue
    try:
        st = os.stat(sdir)
    except FileNotFoundError:
        continue
    except OSError as exc:
        err = exc.strerror or type(exc).__name__
        unreadable.append((str(sdir), err))
        continue
    if not stat.S_ISDIR(st.st_mode):
        continue
    try:
        with os.scandir(sdir) as it:
            entries = sorted(it, key=lambda e: e.name)
    except OSError as exc:
        err = exc.strerror or type(exc).__name__
        unreadable.append((str(sdir), err))
        continue
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=True):
                continue
        except OSError:
            pass
        p = pathlib.PurePosixPath(entry.name)
        cand = p.stem.casefold() if p.suffix.casefold() in exec_suffixes else ""
        if check_retired and cand in retired_names:
            retired_found.add(cand)

for bad_dir, err in unreadable:
    sys.stdout.write(
        f"FAIL:Unreadable shim scan directory (incomplete hygiene coverage): {bad_dir} ({err})\0"
    )
for shim in retired_order:
    if shim in retired_found:
        sys.stdout.write(f"FAIL:Retired global shim present: {shim}\0")
sys.stdout.write("OK\0")
PY
  )
  if [[ "${scan_ok}" != true ]]; then
    fail "Shim/harness hygiene scanner failed; refusing to assume clean global bin directories"
  fi
}

check_harness_version() {
  local bin_name="$1"
  local display_label="$2"
  local expected_ver="$3"
  local warn_if_missing="$4"

  if ! has_executable_bin "${bin_name}"; then
    if [[ "${warn_if_missing}" == "true" ]]; then
      warn "Harness CLI not found in PATH: ${bin_name}"
    fi
    return 0
  fi

  local raw_ver=""
  local parsed_ver=""
  local ver_rc=0
  set +e
  raw_ver="$("${bin_name}" --version 2>/dev/null </dev/null)"
  ver_rc=$?
  set -e
  if [[ "${ver_rc}" -eq 0 ]]; then
    parsed_ver="$(printf '%s\n' "${raw_ver}" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true)"
  fi
  if [[ "${ver_rc}" -eq 0 && "${parsed_ver}" == "${expected_ver}" ]]; then
    pass "${display_label} version matches recorded Mac baseline ${expected_ver}"
  else
    warn "${display_label} version differs from recorded Mac baseline ${expected_ver} (installed=${parsed_ver:-unverifiable}; harnesses follow upstream stable per ADR-0004)"
  fi
}

check_core_bins() {
  local bin
  for bin in mise uv fnox age prek ruff ty ast-grep gitleaks just; do
    if has_executable_bin "${bin}"; then
      pass "CLI present: ${bin}"
    else
      fail "Required Layer-A CLI missing: ${bin}"
    fi
  done

  local xerj_bin=""
  xerj_bin="$(resolve_xerj_bin || true)"
  if [[ -n "${xerj_bin}" ]]; then
    local xerj_rc=0
    set +e
    "${xerj_bin}" --version >/dev/null 2>&1 </dev/null
    xerj_rc=$?
    set -e
    if [[ "${xerj_rc}" -eq 0 ]]; then
      pass "CLI present & runnable: xerj (${xerj_bin})"
    else
      fail "Required Layer-A CLI unusable: xerj (${xerj_bin} --version exited ${xerj_rc})"
    fi
  else
    fail "Required Layer-A CLI missing: xerj"
  fi

  local cbm_shim="${HOME}/.local/share/mise/shims/codebase-memory-mcp"
  if [[ -f "${cbm_shim}" && -x "${cbm_shim}" ]]; then
    local cbm_ver=""
    local cbm_rc=0
    set +e
    cbm_ver="$("${cbm_shim}" --version 2>/dev/null </dev/null)"
    cbm_rc=$?
    set -e
    if [[ "${cbm_rc}" -eq 0 ]] && grep -Fxq "${CODEBASE_MEMORY_VERSION_LINE}" <<< "${cbm_ver}"; then
      pass "CLI present & version pinned: ${CODEBASE_MEMORY_VERSION_LINE} (${cbm_shim})"
    else
      fail "Layer-A CLI version mismatch for codebase-memory-mcp (${cbm_shim}: expected exact '${CODEBASE_MEMORY_VERSION_LINE}', got rc=${cbm_rc})"
    fi
  else
    fail "Required Layer-A mise shim missing or not executable: ${cbm_shim}"
  fi
  check_harness_version "agy" "agy CLI" "${RECORDED_MAC_AGY_VERSION}" "true"
  check_harness_version "codex" "codex CLI" "${RECORDED_MAC_CODEX_VERSION}" "false"
  check_harness_version "opencode" "opencode CLI" "${RECORDED_MAC_OPENCODE_VERSION}" "false"
  check_harness_version "claude" "claude CLI" "${RECORDED_MAC_CLAUDE_VERSION}" "false"
  check_harness_version "orca" "orca CLI" "${RECORDED_MAC_ORCA_VERSION}" "false"
  check_harness_version "omp" "omp CLI" "${RECORDED_MAC_OMP_VERSION}" "false"
  check_harness_version "hermes" "hermes CLI" "${RECORDED_MAC_HERMES_VERSION}" "false"
  check_harness_version "gemini" "gemini-cli" "${RECORDED_MAC_GEMINI_CLI_VERSION}" "false"
  for bin in zensical skillevaluator; do
    if has_executable_bin "${bin}"; then
      pass "Optional/harness CLI present: ${bin}"
    else
      warn "Harness CLI not found in PATH: ${bin}"
    fi
  done
  check_retired_shims_and_excluded_harnesses
  local rogue_plist
  for rogue_plist in "${HOME}"/Library/LaunchAgents/com.mac-sota.*.plist; do
    if [[ -e "${rogue_plist}" || -L "${rogue_plist}" ]]; then
      fail "Retired custom LaunchAgent present: ${rogue_plist}"
    fi
  done
  local retired_store="${HOME}/.local/share/mise/installs/npm-omniroute/3.8.54"
  if [[ -e "${retired_store}" || -L "${retired_store}" ]]; then
    fail "Retired legacy OmniRoute 3.8.54 store present (remove legacy 3.8.54 install; on-demand API-key-only shim remains admitted per ADR-0004): ${retired_store}"
  fi
  if [[ -e "${HOME}/Library/LaunchAgents/org.omniroute.local.plist" || -L "${HOME}/Library/LaunchAgents/org.omniroute.local.plist" ]]; then
    fail "Retired OmniRoute LaunchAgent present (converge to org.bifrost.local.plist per ADR-0004 / agy-sota-convergence ADR-0006 & ADR-0007): ${HOME}/Library/LaunchAgents/org.omniroute.local.plist"
  fi
}

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\b'/\\b}"
  s="${s//$'\f'/\\f}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\t'/\\t}"
  local code oct ch hex
  for code in 1 2 3 4 5 6 7 11 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31; do
    oct="$(printf '%02o' "${code}")"
    ch="$(printf '%b' "\\0${oct}")"
    hex="$(printf '\\u%04x' "${code}")"
    s="${s//"${ch}"/"${hex}"}"
  done
  printf '%s' "${s}"
}

emit_json() {
  if [[ -n "${PYTHON_BIN}" ]]; then
    local py_args=("${PASS_COUNT}" "${WARN_COUNT}" "${FAIL_COUNT}")
    if [[ "${FAIL_COUNT}" -gt 0 ]]; then
      py_args+=("${FAILURES[@]}")
    fi
    if [[ "${WARN_COUNT}" -gt 0 ]]; then
      py_args+=("${WARNINGS[@]}")
    fi
    local json_out=""
    local py_rc=0
    set +e
    json_out="$("${PYTHON_BIN}" -I - "${py_args[@]}" <<'PY'
import datetime, json, sys
p, w, f = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
fails = sys.argv[4 : 4 + f]
warns = sys.argv[4 + f : 4 + f + w]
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
)"
    py_rc=$?
    set -e
    if [[ "${py_rc}" -eq 0 && -n "${json_out}" ]]; then
      printf '%s\n' "${json_out}"
      return 0
    fi
    fail "Doctor JSON serializer failed (python exit=${py_rc}); falling back to shell JSON writer"
  fi

  local checked_at verdict passed_json first item
  checked_at="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
  if [[ "${FAIL_COUNT}" -eq 0 ]]; then
    verdict="PASS"
    passed_json="true"
  else
    verdict="FAIL"
    passed_json="false"
  fi
  printf '{\n'
  printf '  "schema_version": "mac-sota.doctor.v1",\n'
  printf '  "checked_at": "%s",\n' "${checked_at}"
  printf '  "verdict": "%s",\n' "${verdict}"
  printf '  "passed": %s,\n' "${passed_json}"
  printf '  "pass_count": %d,\n' "${PASS_COUNT}"
  printf '  "warn_count": %d,\n' "${WARN_COUNT}"
  printf '  "fail_count": %d,\n' "${FAIL_COUNT}"
  printf '  "warnings": ['
  first=true
  if [[ "${WARN_COUNT}" -gt 0 ]]; then
    for item in "${WARNINGS[@]}"; do
      if [[ "${first}" == true ]]; then first=false; else printf ', '; fi
      printf '"%s"' "$(json_escape "${item}")"
    done
  fi
  printf '],\n'
  printf '  "failures": ['
  first=true
  if [[ "${FAIL_COUNT}" -gt 0 ]]; then
    for item in "${FAILURES[@]}"; do
      if [[ "${first}" == true ]]; then first=false; else printf ', '; fi
      printf '"%s"' "$(json_escape "${item}")"
    done
  fi
  printf ']\n}\n'
}

# 6. Approved Mac foundation daemon resource caps (persisted vs live effective; zero secret reads)
check_daemon_resource_caps() {
  local cbm_shim="${HOME}/.local/share/mise/shims/codebase-memory-mcp"
  if [[ -f "${cbm_shim}" && -x "${cbm_shim}" ]]; then
    local cbm_ver=""
    local cbm_ver_rc=0
    set +e
    cbm_ver="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" --version 2>/dev/null </dev/null)"
    cbm_ver_rc=$?
    set -e
    if [[ "${cbm_ver_rc}" -eq 0 ]] && grep -Fxq "${CODEBASE_MEMORY_VERSION_LINE}" <<< "${cbm_ver}"; then
      local cbm_files_raw="" cbm_mb_raw="" cbm_files="" cbm_mb="" cbm_files_rc=0 cbm_mb_rc=0
      set +e
      cbm_files_raw="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" config get index_max_files 2>/dev/null </dev/null)"
      cbm_files_rc=$?
      cbm_mb_raw="$(env -u CBM_CACHE_DIR -u XDG_CACHE_HOME "${cbm_shim}" config get index_max_source_mb 2>/dev/null </dev/null)"
      cbm_mb_rc=$?
      set -e
      cbm_files="$(printf '%s\n' "${cbm_files_raw}" | awk 'NF { line = $0 } END { gsub(/^[[:space:]]+|[[:space:]]+$/, "", line); print line }')"
      cbm_mb="$(printf '%s\n' "${cbm_mb_raw}" | awk 'NF { line = $0 } END { gsub(/^[[:space:]]+|[[:space:]]+$/, "", line); print line }')"
      if [[ "${cbm_files_rc}" -eq 0 && "${cbm_mb_rc}" -eq 0 ]]; then
        if [[ "${cbm_files}" == "${CODEBASE_MEMORY_INDEX_MAX_FILES}" && "${cbm_mb}" == "${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB}" ]]; then
          pass "codebase-memory-mcp persisted resource caps verified (index_max_files=${cbm_files}, index_max_source_mb=${cbm_mb})"
        else
          fail "codebase-memory-mcp persisted resource caps drift (got index_max_files=${cbm_files:-<unset>}, index_max_source_mb=${cbm_mb:-<unset>}; expected ${CODEBASE_MEMORY_INDEX_MAX_FILES} and ${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB})"
        fi
      else
        local cbm_db="${HOME}/.cache/codebase-memory-mcp/_config.db"
        local cbm_fb="UNAVAILABLE"
        if [[ ! -L "${cbm_db}" && -f "${cbm_db}" && -r "${cbm_db}" && -n "${PYTHON_BIN}" ]]; then
          set +e
          cbm_fb="$("${PYTHON_BIN}" -I - \
            "${cbm_db}" \
            "${CODEBASE_MEMORY_INDEX_MAX_FILES}" \
            "${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB}" <<'PY' 2>/dev/null
import sqlite3, sys
from urllib.parse import quote

db_path, want_files, want_mb = sys.argv[1:4]
uri = "file:" + quote(db_path, safe="/:") + "?mode=ro"
try:
    con = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        rows = dict(
            con.execute(
                "SELECT key, value FROM config WHERE key IN ('index_max_files', 'index_max_source_mb')"
            ).fetchall()
        )
    finally:
        con.close()
except Exception as exc:
    print(f"ERR:{type(exc).__name__}")
    sys.exit(0)
got_files = str(rows.get("index_max_files", "")).strip() if rows.get("index_max_files") is not None else ""
got_mb = str(rows.get("index_max_source_mb", "")).strip() if rows.get("index_max_source_mb") is not None else ""
if got_files == want_files and got_mb == want_mb:
    print("OK")
else:
    f_disp = got_files or "<unset>"
    m_disp = got_mb or "<unset>"
    print(f"DRIFT:index_max_files={f_disp},index_max_source_mb={m_disp}")
PY
)"
          set -e
          cbm_fb="${cbm_fb:-ERR:python_failed}"
        fi
        if [[ "${cbm_fb}" == "OK" ]]; then
          pass "codebase-memory-mcp persisted resource caps verified via canonical _config.db fallback (index_max_files=${CODEBASE_MEMORY_INDEX_MAX_FILES}, index_max_source_mb=${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB}; CLI config get rc=${cbm_files_rc}/${cbm_mb_rc})"
        else
          fail "codebase-memory-mcp persisted resource caps drift (CLI config get rc=${cbm_files_rc}/${cbm_mb_rc}; canonical _config.db fallback=${cbm_fb}; expected ${CODEBASE_MEMORY_INDEX_MAX_FILES} and ${CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB})"
        fi
      fi
    fi
  fi

  local ollama_label="local.knowledge.ollama"
  local recovery_marker="${HOME}/.local/state/mac-sota/ollama-recovery-pending.json"
  if [[ -e "${recovery_marker}" || -L "${recovery_marker}" ]]; then
    local marker_desc="unreadable_or_symlink"
    if [[ ! -L "${recovery_marker}" && -f "${recovery_marker}" && -r "${recovery_marker}" && -n "${PYTHON_BIN}" ]]; then
      marker_desc="$("${PYTHON_BIN}" -I - "${recovery_marker}" <<'PY' 2>/dev/null || echo "corrupt_recovery_marker"
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        doc = json.load(fh)
    reason = str(doc.get("reason", "")).strip() or "unknown"
    orig_url = str(doc.get("original_ready_url", "")).strip() or "unknown"
    print(f"reason={reason},original_ready_url={orig_url}")
except Exception as exc:
    print(f"corrupt_recovery_marker:{type(exc).__name__}")
PY
)"
    fi
    fail "local.knowledge.ollama has unresolved rollback recovery state (${recovery_marker}; ${marker_desc}); restore and verify the service before clearing recovery state"
  fi

  local ollama_plist="${HOME}/Library/LaunchAgents/${ollama_label}.plist"
  if [[ ! -e "${ollama_plist}" && ! -L "${ollama_plist}" ]]; then
    return 0
  fi
  if [[ -L "${ollama_plist}" || ! -f "${ollama_plist}" || ! -r "${ollama_plist}" ]]; then
    fail "Existing Ollama LaunchAgent plist is not a readable regular file: ${ollama_plist}"
    return 0
  fi
  if [[ -z "${PYTHON_BIN}" ]]; then
    fail "Python 3 interpreter missing; cannot verify Ollama LaunchAgent resource caps (${ollama_plist})"
    return 0
  fi

  local ollama_persisted=""
  set +e
  ollama_persisted="$("${PYTHON_BIN}" -I - \
    "${ollama_plist}" \
    "${OLLAMA_MAX_LOADED_MODELS_CAP}" \
    "${OLLAMA_KEEP_ALIVE_CAP}" \
    "${OLLAMA_NUM_PARALLEL_CAP}" <<'PY' 2>/dev/null
import plistlib, sys
from urllib.parse import urlsplit

plist_path, cap_max_models, cap_keep_alive, cap_num_parallel = sys.argv[1:5]
try:
    with open(plist_path, "rb") as fh:
        doc = plistlib.load(fh)
except Exception as exc:
    print(f"FAIL:plist_parse_error:{type(exc).__name__}")
    sys.exit(0)
if not isinstance(doc, dict) or doc.get("Label") != "local.knowledge.ollama":
    print("FAIL:unexpected_label")
    sys.exit(0)
env_vars = doc.get("EnvironmentVariables")
if not isinstance(env_vars, dict):
    print("FAIL:missing_environment_variables")
    sys.exit(0)
raw_host = str(env_vars.get("OLLAMA_HOST", "127.0.0.1:11434")).strip() or "127.0.0.1:11434"
host_url = raw_host if "://" in raw_host else f"http://{raw_host}"
try:
    parsed = urlsplit(host_url)
    _ = parsed.port
except ValueError:
    print("FAIL:invalid_ollama_host")
    sys.exit(0)
if parsed.scheme != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
    print("FAIL:non_loopback_ollama_host")
    sys.exit(0)
desired = (
    ("OLLAMA_MAX_LOADED_MODELS", cap_max_models),
    ("OLLAMA_KEEP_ALIVE", cap_keep_alive),
    ("OLLAMA_NUM_PARALLEL", cap_num_parallel),
)
mismatches = []
for key, want in desired:
    got = env_vars.get(key)
    if got != want:
        mismatches.append(f"{key}={got if got is not None else '<unset>'}!={want}")
if mismatches:
    print("FAIL:" + ",".join(mismatches))
else:
    print("OK")
PY
)"
  set -e
  if [[ "${ollama_persisted}" == "OK" ]]; then
    pass "local.knowledge.ollama persisted plist resource caps verified (OLLAMA_MAX_LOADED_MODELS=${OLLAMA_MAX_LOADED_MODELS_CAP}, OLLAMA_KEEP_ALIVE=${OLLAMA_KEEP_ALIVE_CAP}, OLLAMA_NUM_PARALLEL=${OLLAMA_NUM_PARALLEL_CAP})"
  else
    fail "local.knowledge.ollama persisted plist resource caps drift (${ollama_persisted#FAIL:})"
  fi

  if [[ "${REQUIRE_XERJ_LIVE}" == true ]] && command -v launchctl >/dev/null 2>&1; then
    local uid_num=""
    uid_num="$(id -u)"
    local print_out=""
    if print_out="$(launchctl print "gui/${uid_num}/${ollama_label}" 2>/dev/null)"; then
      local live_res=""
      live_res="$(printf '%s\n' "${print_out}" | "${PYTHON_BIN}" -I -c '
import os, sys

want_plist, cap_max_models, cap_keep_alive, cap_num_parallel = sys.argv[1:5]
lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
outer_depth = 1 if (lines and lines[0].endswith("= {")) else 0
depth = outer_depth
env_depth = None
loaded_path = None
loaded_state = None
found = {}
desired = (
    ("OLLAMA_MAX_LOADED_MODELS", cap_max_models),
    ("OLLAMA_KEEP_ALIVE", cap_keep_alive),
    ("OLLAMA_NUM_PARALLEL", cap_num_parallel),
)
wanted_keys = {k for k, _ in desired}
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
            if k in wanted_keys:
                found[k] = v.strip()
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
    elif s.startswith("state = "):
        loaded_state = s[len("state = "):].strip().lower()
if loaded_path and os.path.realpath(loaded_path) != os.path.realpath(want_plist):
    print("OTHER_HOME")
    sys.exit(0)
if loaded_state is not None and loaded_state != "running":
    print(f"FAIL:outer_state={loaded_state}!=running")
    sys.exit(0)
mismatches = []
for key, want in desired:
    got = found.get(key)
    if got != want:
        val = got if got is not None else "<unset>"
        mismatches.append(f"{key}={val}!={want}")
if mismatches:
    print("FAIL:" + ",".join(mismatches))
else:
    print("OK")
' "${ollama_plist}" "${OLLAMA_MAX_LOADED_MODELS_CAP}" "${OLLAMA_KEEP_ALIVE_CAP}" "${OLLAMA_NUM_PARALLEL_CAP}" 2>/dev/null || echo "FAIL:launchctl_parse_error")"
      if [[ "${live_res}" == "OK" ]]; then
        pass "local.knowledge.ollama live launchd env matches persisted resource caps (OLLAMA_MAX_LOADED_MODELS=${OLLAMA_MAX_LOADED_MODELS_CAP}, OLLAMA_KEEP_ALIVE=${OLLAMA_KEEP_ALIVE_CAP}, OLLAMA_NUM_PARALLEL=${OLLAMA_NUM_PARALLEL_CAP})"
      elif [[ "${live_res}" != "OTHER_HOME" ]]; then
        fail "local.knowledge.ollama live launchd env differs from persisted resource caps (${live_res#FAIL:})"
      fi
    fi
  fi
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
  check_daemon_resource_caps
  if [[ "${JSON_MODE}" == true ]]; then
    emit_json
  else
    printf '=== Summary: PASS=%d WARN=%d FAIL=%d ===\n' "${PASS_COUNT}" "${WARN_COUNT}" "${FAIL_COUNT}"
  fi
  [[ "${FAIL_COUNT}" -eq 0 ]]
}

main
