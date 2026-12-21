#!/usr/bin/env python3
"""Deterministic convergence manifest generator & drift checker for mac-sota-ecosystem.

Pure Python 3.13 stdlib (zero third-party runtime dependencies).
Default mode (or --write) regenerates MAC_SOTA_CONVERGENCE_MANIFEST.json;
--check fails closed on any invariant violation or on-disk drift.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import plistlib
import re
import stat
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_FILENAME = "MAC_SOTA_CONVERGENCE_MANIFEST.json"

EXPECTED_LAYERS: tuple[str, ...] = ("M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7")
EXPECTED_ADRS: tuple[str, ...] = tuple(f"ADR-{i:04d}" for i in range(1, 9))
EXPECTED_PLUGINS: tuple[str, ...] = (
    "creative-av-sota-mcp",
    "general-research-rag",
    "noesis-remote-bridge",
    "touchdesigner-sota-mcp",
)
EXPECTED_LAUNCHD_COUNT = 2

_PRUNED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        ".cache",
        "site",
        "test-results",
    }
)

# Constructed without embedding workstation-specific literal paths in source.
_WORKSTATION_USER = "so" + "ta"
_WINDOWS_USER = "apo" + "th"
_HOME_LEAK_RE = re.compile(
    rf"(?:/home/{_WORKSTATION_USER}\b|/mnt/c/Users/{_WINDOWS_USER}\b|C:\\\\Users\\\\{_WINDOWS_USER}\b)"
)

_BROKER_PORT_RE = re.compile(
    r"(?:(?:127\.0\.0\.1|localhost|:\s*|--port[=\s]+|://[^/\s\"']+:)(?:4001|4002|7496|7497|8796|8798|9223)\b|"
    r"\b(?:paper-)?api\.alpaca\.markets\b)",
    re.IGNORECASE,
)
_WILDCARD_BIND_RE = re.compile(r"(?:^|[\s=\"'(>])0\.0\.0\.0(?:[\s\"'/<,:)]|$)")
_RETIRING_MODEL_RE = re.compile(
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

RETIRED_HOOK_COMMANDS: frozenset[str] = frozenset(
    {
        "omx",
        "omc",
        "omo",
        "openclaw",
        "oh-my-claudecode",
        "oh-my-codex",
        "oh-my-opencode",
        "bmad-method",
    }
)
_RETIRED_SCRIPT_SUFFIX_RE = re.compile(
    r"\.(?:sh|bash|zsh|py|js|cjs|mjs|ts|exe|bat|cmd|ps1)$",
    re.IGNORECASE,
)
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_ANSI_QUOTE_RE = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.S)
_SUB_TOKEN_RE = re.compile(
    _ANSI_QUOTE_RE.pattern + r"""|\\.|'[^']*'|"(?:\\.|[^"\\])*"|[()]""", re.S
)
_SHELL_EXECUTABLES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"})
_COMMAND_PREFIXES = frozenset(
    {"env", "command", "builtin", "exec", "nohup", "nice", "time", "sudo", "xargs", "timeout"}
)
_PREFIX_OPERANDS = {
    "env": {"-u", "--unset", "-C", "--chdir", "-a", "--argv0"},
    "nice": {"-n", "--adjustment"},
    "exec": {"-a"},
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir"},
    "time": {"-f", "--format", "-o", "--output"},
    "xargs": {"-n", "-P", "-I", "-L", "-s", "-d", "-a"},
}
_REDIRECT_RE = re.compile(r"&>>?|<<<|<<-?|<>|<&|>>|>[&|]|[<>]")
_SHELL_KEYWORDS = frozenset(
    {"!", "if", "then", "elif", "else", "fi", "do", "done", "while", "until", "{", "}"}
)
_RUNNER_EXECUTABLES = frozenset(
    {
        "npx",
        "bunx",
        "pnpx",
        "uvx",
        "uv",
        "npm",
        "pnpm",
        "yarn",
        "bun",
        "node",
        "deno",
        "python",
        "python3",
    }
)
_RUNNER_SUBCOMMANDS = frozenset({"run", "exec", "x", "dlx", "tool", "install", "add", "i"})


def _is_retired_command_token(token: str) -> bool:
    s = token.strip()
    if not s or s.startswith("-"):
        return False
    low_full = s.lower()
    if low_full.startswith("@bmad/") or "/@bmad/" in low_full:
        return True
    base = s.replace("\\", "/").rsplit("/", 1)[-1]
    if "@" in base and not base.startswith("@"):
        base = base.split("@", 1)[0]
    stem = _RETIRED_SCRIPT_SUFFIX_RE.sub("", base).lower()
    return stem in RETIRED_HOOK_COMMANDS


def _extract_cmdsub(cmd: str, start: int) -> tuple[str, int]:
    """Skip quoted text while balancing command substitution parentheses."""
    depth = 1
    for token in _SUB_TOKEN_RE.finditer(cmd, start):
        if token[0] == "(":
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if not depth:
                return cmd[start : token.start()], token.end()
    return cmd[start:], len(cmd)


def _extract_backtick(cmd: str, start: int) -> tuple[str, int]:
    """Extract inner content of `...` starting after opening backtick."""
    n = len(cmd)
    i = start
    buf: list[str] = []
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


def _split_shell_commands(cmd: str) -> tuple[list[list[str]], list[str]]:
    """Split a shell command string into simple-command argvs and embedded subcommands."""
    commands: list[list[str]] = []
    embedded: list[str] = []
    current: list[str] = []
    buf: list[str] = []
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
        elif not quote and (literal := _ANSI_QUOTE_RE.match(cmd, i)):
            buf.append(literal[0])
            i = literal.end()
            continue
        elif not quote and cmd.startswith('$"', i):
            buf.append('$"')
        elif not quote and ch in "'\"":
            quoted = True
            quote = ch
        elif cmd.startswith("$(", i):
            inner, i = _extract_cmdsub(cmd, i + 2)
            embedded.append(inner)
            buf.append(f"$({inner})")
            continue
        elif ch == "`":
            inner, i = _extract_backtick(cmd, i + 1)
            embedded.append(inner)
            buf.append(f"`{inner}`")
            continue
        elif quote:
            buf.append(ch)
        elif ch == "#" and not (buf or quoted):
            while i < n and cmd[i] != "\n":
                i += 1
            flush_cmd()
        elif op := _REDIRECT_RE.match(cmd, i):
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


def contains_retired_hook_command(cmd: str, _depth: int = 0, command_string: bool = True) -> bool:
    """Check command names and require an explicit shell program in hook strings."""
    if _depth > 8 or not cmd or not cmd.strip():
        return False
    simple_cmds, embedded = _split_shell_commands(cmd)
    for argv in simple_cmds:
        idx, argc = 0, len(argv)
        supplies_files = False
        while idx < argc:
            tok = argv[idx]
            idx += 1
            if tok in _SHELL_KEYWORDS or _ENV_ASSIGN_RE.match(tok):
                continue
            if _is_retired_command_token(tok) or (command_string and ("$'" in tok or '$"' in tok)):
                return True
            head = _RETIRED_SCRIPT_SUFFIX_RE.sub(
                "", tok.replace("\\", "/").rsplit("/", 1)[-1]
            ).lower()
            if head in _COMMAND_PREFIXES:
                supplies_files = supplies_files or head == "xargs"
                operands = _PREFIX_OPERANDS.get(head, ())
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
            elif head in _SHELL_EXECUTABLES:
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
                if interactive and _is_retired_command_token(startup):
                    return True
                if "c" in flags:
                    embedded.extend(argv[j : j + 1])
                elif "s" in flags or j >= argc:
                    stdin = "s" in flags or not supplies_files
                    if command_string and stdin and head in {"bash", "sh", "dash", "zsh", "ksh"}:
                        return True
                elif _is_retired_command_token(argv[j]):
                    return True
            elif head in _RUNNER_EXECUTABLES:
                for arg in argv[idx:]:
                    if head in {"python", "python3"} and arg == "-c":
                        break
                    if arg.startswith("-") or arg.lower() in _RUNNER_SUBCOMMANDS:
                        continue
                    if _is_retired_command_token(arg):
                        return True
            break
    return any(contains_retired_hook_command(sub, _depth + 1, command_string) for sub in embedded)


def _iter_structured_strings(
    obj: Any,
    path: tuple[str, ...] = (),
    *,
    skip_tui_nux: bool = False,
) -> list[tuple[tuple[str, ...], str]]:
    """Collect (key_path, text) tuples from decoded JSON/TOML structures."""
    out: list[tuple[tuple[str, ...], str]] = []
    if isinstance(obj, dict):
        if skip_tui_nux and path == ("tui", "model_availability_nux"):
            return out
        for k, v in obj.items():
            ks = str(k)
            child_path = (*path, ks)
            if not (skip_tui_nux and child_path == ("tui", "model_availability_nux")):
                out.append((child_path, ks))
                out.extend(_iter_structured_strings(v, child_path, skip_tui_nux=skip_tui_nux))
    elif isinstance(obj, list):
        for item in obj:
            out.extend(_iter_structured_strings(item, path, skip_tui_nux=skip_tui_nux))
    elif isinstance(obj, str):
        out.append((path, obj))
    return out


def _normalize_text(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def _sha256_file(path: Path) -> tuple[int, str]:
    normalized = _normalize_text(path.read_bytes())
    return len(normalized), hashlib.sha256(normalized).hexdigest()


def _normalize_winner_token(token: str) -> str:
    return token.strip().lower().replace("_", "-")


def _parse_adr_frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError(f"{path.name}: missing leading YAML frontmatter (`---`)")
    end_idx = text.find("\n---\n", 4)
    if end_idx == -1:
        if text.endswith("\n---"):
            end_idx = len(text) - 4
        else:
            raise ValueError(f"{path.name}: unterminated YAML frontmatter block")
    block = text[4:end_idx]
    meta: dict[str, str] = {}
    for line in block.splitlines():
        if not line or line.startswith((" ", "\t", "#", "-")):
            continue
        if ":" not in line:
            continue
        key, _, raw_val = line.partition(":")
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        meta[key.strip()] = val
    return meta


def _collect_layer_winners(
    upstream_cfg: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    raw_layers = upstream_cfg.get("layers", {})
    if not isinstance(raw_layers, dict):
        raise ValueError("UPSTREAM_MAP.toml: missing [layers] table")

    layers_out: dict[str, dict[str, Any]] = {}
    intra_dups: list[str] = []
    cross_dups: list[str] = []
    seen_global: dict[str, str] = {}

    for layer_id in sorted(raw_layers.keys()):
        entry = raw_layers[layer_id]
        if not isinstance(entry, dict):
            raise ValueError(f"UPSTREAM_MAP.toml: [layers.{layer_id}] must be a table")
        winners = [str(w) for w in entry.get("winners", [])]
        seen_local: set[str] = set()
        for winner in winners:
            norm = _normalize_winner_token(winner)
            if norm in seen_local:
                intra_dups.append(f"{layer_id}:{winner}")
            else:
                seen_local.add(norm)
            if norm in seen_global and seen_global[norm] != layer_id:
                cross_dups.append(f"{winner} ({seen_global[norm]} & {layer_id})")
            else:
                seen_global[norm] = layer_id
        layers_out[layer_id] = {
            "name": str(entry.get("name", "")),
            "winners": winners,
        }

    return layers_out, sorted(set(intra_dups)), sorted(set(cross_dups))


def _scan_adrs(repo_root: Path) -> list[dict[str, Any]]:
    adr_dir = repo_root / "docs" / "adr"
    if not adr_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for adr_path in sorted(adr_dir.glob("ADR-*.md")):
        meta = _parse_adr_frontmatter(adr_path)
        size, digest = _sha256_file(adr_path)
        records.append(
            {
                "id": meta.get("id", ""),
                "stem": adr_path.stem,
                "schema": meta.get("schema", meta.get("schema_version", "")),
                "title": meta.get("title", ""),
                "status": meta.get("status", "").lower(),
                "layer": meta.get("layer", ""),
                "path": adr_path.relative_to(repo_root).as_posix(),
                "bytes": size,
                "sha256": digest,
            }
        )
    return records


def _scan_plugins(repo_root: Path) -> list[dict[str, Any]]:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for manifest_path in sorted(plugins_dir.glob("*/plugin.json")):
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        size, digest = _sha256_file(manifest_path)
        records.append(
            {
                "dir": manifest_path.parent.name,
                "name": str(data.get("name", "")),
                "version": str(data.get("version", "")),
                "disabled": bool(data.get("disabled", False)),
                "path": manifest_path.relative_to(repo_root).as_posix(),
                "bytes": size,
                "sha256": digest,
            }
        )
    return records


def _scan_launchd(repo_root: Path) -> list[dict[str, Any]]:
    launchd_dir = repo_root / "launchd"
    if not launchd_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for tpl_path in sorted(launchd_dir.glob("*.plist.template")):
        raw = tpl_path.read_text(encoding="utf-8")
        rendered = raw.replace("__HOME__", "/opt/mac-sota-home").replace(
            "__REPO_DIR__", "/opt/mac-sota-repo"
        )
        parsed = plistlib.loads(rendered.encode("utf-8"))
        if not isinstance(parsed, dict) or not parsed.get("Label"):
            raise ValueError(f"{tpl_path.name}: rendered plist missing Label key")
        has_wildcard = bool(_WILDCARD_BIND_RE.search(rendered))
        size, digest = _sha256_file(tpl_path)
        records.append(
            {
                "label": str(parsed["Label"]),
                "path": tpl_path.relative_to(repo_root).as_posix(),
                "wildcard_bind": has_wildcard,
                "bytes": size,
                "sha256": digest,
            }
        )
    return records


def _iter_repo_text_files(repo_root: Path, roots: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    for rel in roots:
        target = repo_root / rel
        if target.is_file():
            found.append(target)
        elif target.is_dir():
            for path in sorted(target.rglob("*")):
                if not path.is_file():
                    continue
                if any(part in _PRUNED_DIRS for part in path.relative_to(repo_root).parts):
                    continue
                found.append(path)
    return sorted(set(found))


def _json_has_broker_endpoint(obj: Any, *, in_permissions_deny: bool = False) -> bool:
    if in_permissions_deny:
        return False
    if isinstance(obj, str):
        return bool(_BROKER_PORT_RE.search(obj))
    if isinstance(obj, list):
        return any(_json_has_broker_endpoint(item) for item in obj)
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key == "permissions" and isinstance(val, dict):
                for pkey, pval in val.items():
                    if pkey == "deny":
                        continue
                    if _json_has_broker_endpoint(pval):
                        return True
            elif _json_has_broker_endpoint(val):
                return True
    return False


def read_review_guide(repo_root: Path) -> bytes:
    """Validate the descriptor before consuming any guide content."""
    try:
        fd = os.open(repo_root / "REVIEW.md", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read()
            if not data.decode("utf-8").strip():
                raise ValueError
            return data
        finally:
            os.close(fd)
    except (OSError, ValueError) as exc:
        raise ValueError("REVIEW.md must be a regular, non-link, nonblank UTF-8 file") from exc


def _scan_hygiene(repo_root: Path, guide: bytes = b"") -> dict[str, Any]:
    broker_hits: list[str] = []
    broker_files = _iter_repo_text_files(
        repo_root, ("core", "launchd", "plugins", "mise.toml", "pyproject.toml")
    )
    for path in broker_files:
        rel = path.relative_to(repo_root).as_posix()
        # Inspect runtime configs/manifests/templates only (skip docs and launcher guards)
        if path.suffix in {".md", ".svg"}:
            continue
        if rel.startswith("plugins/") and "/bin/" in rel:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix == ".json":
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                if _BROKER_PORT_RE.search(text):
                    broker_hits.append(rel)
            else:
                if _json_has_broker_endpoint(parsed):
                    broker_hits.append(rel)
        elif _BROKER_PORT_RE.search(text):
            broker_hits.append(rel)

    home_leak_files: list[str] = []
    all_scan_files = _iter_repo_text_files(
        repo_root,
        (
            "core",
            "docs",
            "evals",
            "launchd",
            "plugins",
            "rules",
            "scripts",
            "templates",
            ".github",
            "core/CHARTER.md",
            "core/fnox.toml.template",
            "core/mcp_config.global.json.template",
            "core/mise.config.toml",
            "UPSTREAM_MAP.toml",
            "mise.toml",
            "pyproject.toml",
            "justfile",
            "zensical.toml",
            "README.md",
            "SECURITY.md",
        ),
    )
    if _HOME_LEAK_RE.search(guide.decode()):
        home_leak_files.append("REVIEW.md")
    for path in all_scan_files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if _HOME_LEAK_RE.search(text):
            home_leak_files.append(path.relative_to(repo_root).as_posix())

    retiring_files: list[str] = []
    model_cfg_files = _iter_repo_text_files(
        repo_root,
        (
            "core",
            "launchd",
            "plugins",
            "templates",
            "evals",
            "core/CHARTER.md",
            "core/fnox.toml.template",
            "core/mcp_config.global.json.template",
            "core/mise.config.toml",
            "UPSTREAM_MAP.toml",
            "mise.toml",
            "pyproject.toml",
        ),
    )
    for path in model_cfg_files:
        if path.suffix in {".md", ".svg"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(repo_root).as_posix()
        matched_retiring = False
        matched_hook_wrapper = False
        parsed_obj: Any = None
        is_json = path.name.endswith((".json", ".json.template"))
        is_toml = path.name.endswith((".toml", ".toml.template"))
        if is_json:
            try:
                parsed_obj = json.loads(text)
            except json.JSONDecodeError:
                parsed_obj = None
        elif is_toml:
            try:
                parsed_obj = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                parsed_obj = None
        if parsed_obj is not None:
            is_hooks_file = path.name in {"hooks.json", "hooks.json.template"}
            for key_path, s_val in _iter_structured_strings(parsed_obj, skip_tui_nux=is_toml):
                if _RETIRING_MODEL_RE.search(s_val):
                    matched_retiring = True
                if (
                    rel != "UPSTREAM_MAP.toml"
                    and (
                        is_hooks_file
                        or any(
                            kp in {"hooks", "mcpServers", "mcp_servers", "mcp"} for kp in key_path
                        )
                    )
                    and contains_retired_hook_command(
                        s_val,
                        command_string=key_path[-1:] == ("command",)
                        and (is_hooks_file or "hooks" in key_path),
                    )
                ):
                    matched_hook_wrapper = True
        else:
            matched_retiring = bool(_RETIRING_MODEL_RE.search(text))
        if matched_retiring or matched_hook_wrapper:
            retiring_files.append(rel)

    return {
        "mac_broker_ports": len(broker_hits),
        "mac_broker_port_hits": sorted(broker_hits),
        "home_sota_leaks": len(home_leak_files),
        "home_sota_leak_files": sorted(home_leak_files),
        "retiring_model_hits": len(retiring_files),
        "retiring_model_files": sorted(retiring_files),
    }


def _collect_tracked_inputs(repo_root: Path, guide: bytes) -> tuple[list[dict[str, Any]], str]:
    candidates: list[Path] = []
    for fixed in (
        "core/CHARTER.md",
        "core/fnox.toml.template",
        "core/mcp_config.global.json.template",
        "core/mise.config.toml",
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        "SECURITY.md",
        "mise.toml",
        "pyproject.toml",
        "uv.lock",
        "justfile",
        "zensical.toml",
        "sgconfig.yml",
        ".gitleaks.toml",
        ".github/dependabot.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/weekly-upstream-drift.yml",
        ".github/osv-scanner.toml",
        ".github/trivy-license-fs.yaml",
        "rules/zero_self_invention.yml",
        "scripts/check_upstream_drift.py",
        "scripts/launch_bifrost.py",
        "scripts/mac_account_rotation_precheck.py",
        "scripts/migrate_omniroute.py",
        "scripts/precheck_guard.py",
        "scripts/sync_mac_manifest.py",
        "scripts/xerj_scope_guard.py",
        "evals/mac_harness_eval.py",
        "evals/promptfoo_mac_eval.yaml",
        "evals/sota_mac_genai_eval.py",
    ):
        p = repo_root / fixed
        if p.is_file():
            candidates.append(p)
    for pattern in (
        "core/runtime-configs/*",
        "docs/adr/ADR-*.md",
        "plugins/*/plugin.json",
        "plugins/*/mcp_config.json",
        "plugins/*/rules/AGENTS.md",
        "plugins/*/skills/*/SKILL.md",
        "plugins/*/variants/*.json",
        "plugins/*/bin/*.sh",
        "templates/*.json",
        "templates/*.hujson",
        "templates/ssh_config.noesis",
        "launchd/*.plist.template",
        "policy/*.rego",
        "scripts/*.sh",
    ):
        candidates.extend(sorted(repo_root.glob(pattern)))

    unique_paths = sorted(
        [*{p.resolve(): p for p in candidates if p.is_file()}.values(), repo_root / "REVIEW.md"],
        key=lambda p: p.relative_to(repo_root).as_posix(),
    )
    items: list[dict[str, Any]] = []
    hasher = hashlib.sha256()
    for path in unique_paths:
        rel = path.relative_to(repo_root).as_posix()
        if rel == "REVIEW.md":
            normalized = _normalize_text(guide)
            size, digest = len(normalized), hashlib.sha256(normalized).hexdigest()
        else:
            size, digest = _sha256_file(path)
        items.append({"path": rel, "bytes": size, "sha256": digest})
        hasher.update(f"{rel}\0{digest}\n".encode())
    return items, hasher.hexdigest()


def build_manifest(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Build deterministic MAC_SOTA_CONVERGENCE_MANIFEST.json payload from repo inputs."""
    guide = read_review_guide(repo_root)
    upstream_path = repo_root / "UPSTREAM_MAP.toml"
    mise_path = repo_root / "mise.toml"
    pyproject_path = repo_root / "pyproject.toml"

    upstream_cfg = tomllib.loads(upstream_path.read_text(encoding="utf-8"))
    mise_cfg = tomllib.loads(mise_path.read_text(encoding="utf-8"))
    pyproject_cfg = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    layers, intra_dups, cross_dups = _collect_layer_winners(upstream_cfg)
    adrs = _scan_adrs(repo_root)
    plugin_records = _scan_plugins(repo_root)
    launchd_templates = _scan_launchd(repo_root)
    scripts_sh = [
        {"path": p.relative_to(repo_root).as_posix(), "sha256": _sha256_file(p)[1]}
        for p in sorted(
            [*(repo_root / "scripts").glob("*.sh"), *repo_root.glob("plugins/*/bin/*.sh")],
            key=lambda x: x.relative_to(repo_root).as_posix(),
        )
        if p.is_file()
    ]
    hygiene = _scan_hygiene(repo_root, guide)
    tracked_inputs, corpus_sha256 = _collect_tracked_inputs(repo_root, guide)

    mise_tools = {str(k): str(v) for k, v in sorted(mise_cfg.get("tools", {}).items())}
    dep_groups_raw = pyproject_cfg.get("dependency-groups", {})
    pyproject_groups = {
        str(group): sorted(str(dep) for dep in deps)
        for group, deps in sorted(dep_groups_raw.items())
        if isinstance(deps, list)
    }

    return {
        "schema": "mac.convergence-manifest.v1",
        "repository": str(
            upstream_cfg.get("repository", "seathatflowsinourveins/mac-sota-ecosystem")
        ),
        "upstream_map_schema": str(upstream_cfg.get("schema", "")),
        "layers": layers,
        "intra_layer_duplicate_winners": intra_dups,
        "cross_layer_duplicate_winners": cross_dups,
        "adr_count": len(adrs),
        "accepted_adr_count": sum(1 for a in adrs if a["status"] == "accepted"),
        "adrs": adrs,
        "plugins": sorted(p["name"] for p in plugin_records),
        "plugin_records": plugin_records,
        "launchd_count": len(launchd_templates),
        "launchd_templates": launchd_templates,
        "shell_scripts": scripts_sh,
        "mise_tools": mise_tools,
        "pyproject_groups": pyproject_groups,
        "mac_broker_ports": hygiene["mac_broker_ports"],
        "mac_broker_port_hits": hygiene["mac_broker_port_hits"],
        "home_sota_leaks": hygiene["home_sota_leaks"],
        "home_sota_leak_files": hygiene["home_sota_leak_files"],
        "retiring_model_hits": hygiene["retiring_model_hits"],
        "retiring_model_files": hygiene["retiring_model_files"],
        "tracked_input_count": len(tracked_inputs),
        "tracked_inputs": tracked_inputs,
        "corpus_sha256": corpus_sha256,
    }


def validate_manifest_invariants(manifest: dict[str, Any]) -> list[str]:
    """Return list of human-readable invariant failures (empty list means PASS)."""
    errors: list[str] = []

    if tuple(sorted(manifest["layers"].keys())) != EXPECTED_LAYERS:
        got_layers = sorted(manifest["layers"].keys())
        errors.append(f"layers mismatch: got {got_layers}, expected {list(EXPECTED_LAYERS)}")
    if manifest["intra_layer_duplicate_winners"]:
        errors.append(
            f"intra_layer_duplicate_winners non-empty: {manifest['intra_layer_duplicate_winners']}"
        )
    if manifest["cross_layer_duplicate_winners"]:
        errors.append(
            f"cross_layer_duplicate_winners non-empty: {manifest['cross_layer_duplicate_winners']}"
        )

    adr_ids = tuple(a["id"] for a in manifest["adrs"])
    if manifest["adr_count"] != len(EXPECTED_ADRS) or adr_ids != EXPECTED_ADRS:
        errors.append(
            f"ADR set mismatch: got {list(adr_ids)} (count={manifest['adr_count']}), "
            f"expected {list(EXPECTED_ADRS)}"
        )
    for adr in manifest["adrs"]:
        if adr["id"] != adr["stem"]:
            errors.append(f"{adr['path']}: frontmatter id {adr['id']!r} != stem {adr['stem']!r}")
        if adr["status"] != "accepted":
            errors.append(f"{adr['path']}: status={adr['status']!r}, expected 'accepted'")

    if tuple(manifest["plugins"]) != EXPECTED_PLUGINS:
        errors.append(
            f"plugins mismatch: got {manifest['plugins']}, expected {list(EXPECTED_PLUGINS)}"
        )
    for rec in manifest["plugin_records"]:
        if rec["name"] != rec["dir"]:
            errors.append(
                f"{rec['path']}: plugin.json name {rec['name']!r} != directory {rec['dir']!r}"
            )

    if manifest["launchd_count"] != EXPECTED_LAUNCHD_COUNT:
        errors.append(
            f"launchd_count={manifest['launchd_count']}, expected {EXPECTED_LAUNCHD_COUNT}"
        )
    for tpl in manifest["launchd_templates"]:
        if tpl["wildcard_bind"]:
            errors.append(f"{tpl['path']}: wildcard non-loopback bind detected")
        if str(tpl.get("label", "")).startswith("com.mac-sota."):
            errors.append(f"{tpl['path']}: retired custom com.mac-sota.* LaunchAgent is forbidden")
        if str(tpl.get("label", "")) == "org.omniroute.local":
            errors.append(
                f"{tpl['path']}: retired org.omniroute.local LaunchAgent is forbidden "
                "(converge to org.bifrost.local per ADR-0004)"
            )

    if manifest["mac_broker_ports"] != 0:
        errors.append(
            f"mac_broker_ports={manifest['mac_broker_ports']} != 0 "
            f"(hits={manifest['mac_broker_port_hits']})"
        )
    if manifest["home_sota_leaks"] != 0:
        errors.append(
            f"home_sota_leaks={manifest['home_sota_leaks']} != 0 "
            f"(files={manifest['home_sota_leak_files']})"
        )
    if manifest["retiring_model_hits"] != 0:
        errors.append(
            f"retiring_model_hits={manifest['retiring_model_hits']} != 0 "
            f"(files={manifest['retiring_model_files']}). "
            "For shell hooks, use bash -c '...' or a script file "
            "instead of stdin or a dollar-quoted command name."
        )
    if not manifest["corpus_sha256"] or len(manifest["corpus_sha256"]) != 64:
        errors.append("corpus_sha256 invalid")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate or verify MAC_SOTA_CONVERGENCE_MANIFEST.json."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify invariants and assert on-disk manifest matches deterministic generation.",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Generate and write MAC_SOTA_CONVERGENCE_MANIFEST.json (default).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()

    try:
        manifest = build_manifest(repo_root)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    errors = validate_manifest_invariants(manifest)
    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        return 1

    rendered = json.dumps(manifest, indent=2) + "\n"
    manifest_path = repo_root / MANIFEST_FILENAME

    if args.check:
        if not manifest_path.is_file():
            print(
                f"[FAIL] {MANIFEST_FILENAME} missing; run `python3 scripts/sync_mac_manifest.py`",
                file=sys.stderr,
            )
            return 1
        existing = manifest_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing != rendered:
            diff = difflib.unified_diff(
                existing.splitlines(keepends=True),
                rendered.splitlines(keepends=True),
                fromfile=f"a/{MANIFEST_FILENAME}",
                tofile=f"b/{MANIFEST_FILENAME}",
            )
            sys.stderr.writelines(diff)
            print(
                f"[FAIL] {MANIFEST_FILENAME} drift detected; run "
                "`python3 scripts/sync_mac_manifest.py`",
                file=sys.stderr,
            )
            return 1
        print(f"SYNC_MAC_MANIFEST_CHECK_OK=1 corpus_sha256={manifest['corpus_sha256']}")
        return 0

    manifest_path.write_text(rendered, encoding="utf-8")
    print(
        f"SYNC_MAC_MANIFEST_WRITE_OK=1 path={MANIFEST_FILENAME} "
        f"corpus_sha256={manifest['corpus_sha256']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
