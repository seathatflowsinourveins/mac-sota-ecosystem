#!/usr/bin/env python3
"""Domain-neutral cross-plane invoke-rate telemetry snapshot (stdlib-only).

Produces a strict mode ``0o600`` atomic JSON snapshot of local Orca fleet counts,
7 kept runtime CLI versions, canonical skill budgets and symlink parity, safe MCP
eager/lazy configuration coverage, and automation counts, with optional loopback-only
OTLP HTTP/JSON gauge emission (``--emit-otel``).

Python 3.9+ standard library only (compatible with stock macOS ``/usr/bin/python3``
and repository Python 3.13). Never reads raw secrets, ``.env*``, or ``config.json``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "mac.sota-invoke-rate-telemetry.v2"
DEFAULT_OTEL_URL = "http://127.0.0.1:4318/v1/metrics"
DEFAULT_SSH_PORT = 2222
MAX_SKILL_DESC_LEN = 1024
TARGET_MAX_EAGER_MCPS = 3
SECRET_KEY_DENYLIST = frozenset(
    {
        "env",
        "headers",
        "token",
        "key",
        "secret",
        "password",
        "authorization",
        "apikey",
        "api_key",
    }
)
KEPT_RUNTIMES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("antigravity", "agy", ("--version",)),
    ("claude", "claude", ("--version",)),
    ("codex", "codex", ("--version",)),
    ("opencode", "opencode", ("--version",)),
    ("pi", "pi", ("--version",)),
    ("omp", "omp", ("--version",)),
    ("hermes", "hermes", ("--version",)),
)
_SSH_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: UP017


def _default_output_path() -> Path:
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state).expanduser() if xdg_state else (Path.home() / ".local" / "state")
    return base / "mac-sota" / "sota-invoke-rate-telemetry.json"


def _default_ssh_port() -> int:
    raw = os.environ.get("ORCA_REMOTE_SSH_PORT", "").strip()
    if not raw:
        return DEFAULT_SSH_PORT
    try:
        port = int(raw)
    except ValueError:
        return 0
    return port if 1 <= port <= 65535 else 0


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so loopback-validated OTLP posts cannot escape the host."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _ssh_target_ok(target: str, port: int) -> bool:
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        return False
    stripped = target.strip()
    if not stripped or stripped.startswith("-"):
        return False
    if "@" in stripped:
        user, _, host = stripped.partition("@")
        if not user or not host or user.startswith("-") or host.startswith("-"):
            return False
        return bool(_SSH_TOKEN_RE.fullmatch(user) and _SSH_TOKEN_RE.fullmatch(host))
    return bool(_SSH_TOKEN_RE.fullmatch(stripped))


def _validate_loopback_otel_url(url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False, "invalid_otlp_scheme"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "missing_otlp_host"
    if host == "localhost":
        return True, "ok"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False, "non_loopback_otlp_host_forbidden"
    if not ip.is_loopback:
        return False, "non_loopback_otlp_host_forbidden"
    return True, "ok"


def _run_json(cmd: list[str], timeout: float = 15.0) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        raw = proc.stdout
        idx = raw.find("{")
        if idx < 0:
            return None
        parsed = json.loads(raw[idx:])
        return parsed if isinstance(parsed, dict) else None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        return None


def _cli_version(binary: str, args: tuple[str, ...]) -> str | None:
    path = shutil.which(binary)
    if not path:
        return None
    try:
        proc = subprocess.run(
            [path, *args], capture_output=True, text=True, timeout=5.0, check=False
        )
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return out[0][:100] if out else f"rc={proc.returncode}"
    except (OSError, subprocess.SubprocessError):
        return "timeout_or_err"


def _broken_symlinks_count(base: Path) -> int:
    try:
        if not base.exists():
            return 0
        return sum(1 for p in base.iterdir() if p.is_symlink() and not p.exists())
    except OSError:
        return 0


def _scan_skills(base: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    broken = 0
    valid_count = 0
    max_desc = 0
    try:
        if not base.exists():
            return {
                "count": 0,
                "broken_symlinks": 0,
                "max_desc_len": 0,
                "desc_budget_ok": True,
                "skills": [],
            }
        entries = sorted(base.iterdir())
    except OSError:
        return {
            "count": 0,
            "broken_symlinks": 0,
            "max_desc_len": 0,
            "desc_budget_ok": True,
            "skills": [],
        }
    for entry in entries:
        if entry.name.startswith("."):
            continue
        is_sym = entry.is_symlink()
        if is_sym and not entry.exists():
            broken += 1
            items.append({"name": entry.name, "kind": "broken_symlink"})
            continue
        try:
            if not entry.is_dir():
                continue
            skill_md = entry / "SKILL.md"
            has_skill_md = skill_md.is_file()
        except OSError:
            continue
        desc_len: int | None = None
        read_error: str | None = None
        if has_skill_md:
            try:
                txt = skill_md.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                read_error = type(exc).__name__
            else:
                fm = re.match(r"^---\s*\n(.*?)\n---", txt, re.DOTALL)
                if fm:
                    dm = re.search(
                        r"^description:\s*(.+?)(?=\n[a-zA-Z0-9_-]+:|\Z)",
                        fm.group(1),
                        re.MULTILINE | re.DOTALL,
                    )
                    if dm:
                        desc_len = len(dm.group(1).strip())
                        max_desc = max(max_desc, desc_len)
        pin_sha: str | None = None
        pin_file = entry / ".pin-receipt.json"
        if pin_file.is_file():
            try:
                pin_raw = json.loads(pin_file.read_text(encoding="utf-8"))
                if isinstance(pin_raw, dict):
                    pin_sha = str(pin_raw.get("commit_sha") or "")[:12] or None
            except (OSError, json.JSONDecodeError, ValueError):
                pin_sha = None
        if has_skill_md:
            valid_count += 1
        item: dict[str, Any] = {
            "name": entry.name,
            "kind": "symlink" if is_sym else "pinned_dir",
            "pin_sha12": pin_sha,
            "desc_len": desc_len,
            "has_skill_md": has_skill_md,
        }
        if read_error is not None:
            item["read_error"] = read_error
        items.append(item)
    return {
        "count": valid_count,
        "broken_symlinks": broken,
        "max_desc_len": max_desc,
        "desc_budget_ok": max_desc <= MAX_SKILL_DESC_LEN,
        "skills": items,
    }


def _scan_mcp_safe(config_paths: tuple[Path, ...]) -> dict[str, Any]:
    """Read strictly non-secret MCP structural metadata (never reads config.json or values)."""
    servers: list[dict[str, Any]] = []
    eager_count = 0
    lazy_count = 0
    for cfg in config_paths:
        if cfg.name == "config.json":
            continue
        try:
            if not cfg.is_file():
                continue
            raw = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        mcp_map = raw.get("mcpServers")
        if not isinstance(mcp_map, dict):
            continue
        for srv_name, srv_val in sorted(mcp_map.items()):
            if not isinstance(srv_val, dict):
                continue
            disabled = bool(srv_val.get("disabled", False))
            transport = "http" if ("url" in srv_val or "serverUrl" in srv_val) else "stdio"
            eager = not disabled
            if eager:
                eager_count += 1
            else:
                lazy_count += 1
            safe_keys = sorted(
                str(k)
                for k in srv_val
                if str(k).lower() not in SECRET_KEY_DENYLIST and "url" not in str(k).lower()
            )
            servers.append(
                {
                    "name": str(srv_name),
                    "source": cfg.name,
                    "transport": transport,
                    "eager": eager,
                    "disabled": disabled,
                    "safe_flag_keys": safe_keys,
                }
            )
    return {
        "provenance": "measured",
        "config_servers": servers,
        "config_eager_count": eager_count,
        "config_lazy_count": lazy_count,
        "target_max_eager": TARGET_MAX_EAGER_MCPS,
        "eager_budget_ok": eager_count <= TARGET_MAX_EAGER_MCPS,
        "mcp_invocation_counter_source": "unreported_by_runtime",
    }


def _remote_automations_summary(remote_ssh_host: str, remote_ssh_port: int) -> dict[str, Any]:
    if not remote_ssh_host.strip():
        return {"provenance": "remote_unconfigured"}
    if not _ssh_target_ok(remote_ssh_host, remote_ssh_port):
        return {"provenance": "remote_ssh_target_invalid"}
    doc = _run_json(
        [
            "ssh",
            "-p",
            str(remote_ssh_port),
            "-o",
            "BatchMode=yes",
            "-o",
            "ControlMaster=no",
            "-o",
            "ConnectTimeout=6",
            "--",
            remote_ssh_host.strip(),
            "orca automations list --json",
        ],
        timeout=12.0,
    )
    if not doc or not doc.get("ok"):
        return {"provenance": "remote_unreachable"}
    autos = (doc.get("result") or {}).get("automations") or []
    return {
        "provenance": "measured",
        "total": len(autos),
        "enabled": sum(1 for a in autos if isinstance(a, dict) and a.get("enabled")),
        "disabled": sum(1 for a in autos if isinstance(a, dict) and not a.get("enabled")),
        "one_shot": sum(
            1 for a in autos if isinstance(a, dict) and not a.get("rrule") and not a.get("on")
        ),
    }


def _emit_otel_metrics(payload: dict[str, Any], otel_url: str) -> dict[str, Any]:
    ok_host, reason = _validate_loopback_otel_url(otel_url)
    if not ok_host:
        return {"attempted": False, "ok": False, "error": reason}
    now_ns = str(int(time.time() * 1e9))
    body = {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {
                            "key": "service.name",
                            "value": {"stringValue": "mac-sota-invoke-rate-snapshot"},
                        }
                    ]
                },
                "scopeMetrics": [
                    {
                        "scope": {"name": "mac.sota.ecosystem"},
                        "metrics": [
                            {
                                "name": "sota.ecosystem.bots_total",
                                "gauge": {
                                    "dataPoints": [
                                        {
                                            "asInt": str(payload["bots"]["total"]),
                                            "timeUnixNano": now_ns,
                                        }
                                    ]
                                },
                            },
                            {
                                "name": "sota.ecosystem.automations_enabled",
                                "gauge": {
                                    "dataPoints": [
                                        {
                                            "asInt": str(
                                                payload["automations"]["local"]["enabled"]
                                            ),
                                            "timeUnixNano": now_ns,
                                        }
                                    ]
                                },
                            },
                            {
                                "name": "sota.ecosystem.skills_global",
                                "gauge": {
                                    "dataPoints": [
                                        {
                                            "asInt": str(
                                                payload["skills"]["global_agents_skills"]["count"]
                                            ),
                                            "timeUnixNano": now_ns,
                                        }
                                    ]
                                },
                            },
                        ],
                    }
                ],
            }
        ]
    }
    req = urllib.request.Request(  # noqa: S310 - loopback host validated above
        otel_url,
        data=json.dumps(body, allow_nan=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(req, timeout=4.0) as resp:
            return {
                "attempted": True,
                "url": otel_url,
                "http_status": int(resp.status),
                "ok": 200 <= int(resp.status) < 300,
            }
    except urllib.error.HTTPError as exc:
        return {"attempted": True, "url": otel_url, "http_status": int(exc.code), "ok": False}
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return {
            "attempted": True,
            "url": otel_url,
            "http_status": None,
            "ok": False,
            "error": type(exc).__name__,
        }


def _write_private_json(out_path: Path, payload: dict[str, Any]) -> str:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, indent=2, allow_nan=False) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_path.parent),
        prefix=f".{out_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    closed = False
    try:
        view = memoryview(encoded)
        written = 0
        while written < len(encoded):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("short write while persisting private JSON snapshot")
            written += n
        os.fsync(fd)
        os.close(fd)
        closed = True
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, out_path)
    except BaseException:
        if not closed:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(FileNotFoundError, OSError):
            tmp_path.unlink()
        raise
    return hashlib.sha256(encoded).hexdigest()


def build_snapshot(
    *,
    home_dir: Path | None = None,
    global_skills_dir: Path | None = None,
    local_skills_dir: Path | None = None,
    remote_ssh_host: str = "",
    remote_ssh_port: int = DEFAULT_SSH_PORT,
    skip_orca: bool = False,
    emit_otel: bool = False,
    otel_url: str = DEFAULT_OTEL_URL,
) -> dict[str, Any]:
    """Collect a sanitized, domain-neutral cross-plane invoke-rate telemetry snapshot."""
    home = home_dir if home_dir is not None else Path.home()
    skills_root = (
        global_skills_dir if global_skills_dir is not None else (home / ".agents" / "skills")
    )
    now_ms = int(time.time() * 1000)

    orca_available = (not skip_orca) and bool(shutil.which("orca"))
    bots_doc = _run_json(["orca", "bot", "list", "--json"]) if orca_available else None
    bots_list = ((bots_doc or {}).get("result") or {}).get("bots") or []
    bots_by_plane: dict[str, int] = {"local": 0, "remote": 0}
    bots_by_agent: dict[str, int] = {}
    paused_count = 0
    for bot in bots_list:
        if not isinstance(bot, dict):
            continue
        srv = bot.get("server") if isinstance(bot.get("server"), dict) else {}
        plane = "remote" if srv.get("name") else "local"
        bots_by_plane[plane] = bots_by_plane.get(plane, 0) + 1
        ag = str(bot.get("agent") or "unknown")
        bots_by_agent[ag] = bots_by_agent.get(ag, 0) + 1
        if bot.get("paused"):
            paused_count += 1

    autos_doc = _run_json(["orca", "automations", "list", "--json"]) if orca_available else None
    autos_list = ((autos_doc or {}).get("result") or {}).get("automations") or []
    usage_list = ((autos_doc or {}).get("result") or {}).get("usage") or []
    status_counts: dict[str, int] = {}
    for u in usage_list:
        if isinstance(u, dict):
            st = str(((u.get("usageSummary") or {}).get("lastRunStatus")) or "none")
            status_counts[st] = status_counts.get(st, 0) + 1

    chats_doc = _run_json(["orca", "bot", "chats", "--json"]) if orca_available else None
    chats_list = ((chats_doc or {}).get("result") or {}).get("chats") or []
    c1h = c24 = c7d = 0
    for ch in chats_list:
        if not isinstance(ch, dict):
            continue
        upd = ch.get("updatedAt") or ch.get("lastActivityAt") or 0
        if isinstance(upd, (int, float)) and upd > 0:
            age_h = (now_ms - upd) / 3600000.0
            if age_h <= 1.0:
                c1h += 1
            if age_h <= 24.0:
                c24 += 1
            if age_h <= 168.0:
                c7d += 1

    runtime_inventory = [
        {
            "runtime": rt,
            "bots_assigned": bots_by_agent.get(rt, 0),
            "cli_version": _cli_version(bin_nm, vargs),
        }
        for rt, bin_nm, vargs in KEPT_RUNTIMES
    ]

    mcp_paths = (
        home / ".gemini" / "antigravity" / "mcp_config.json",
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".gemini" / "settings.json",
    )
    local_skills_summary = (
        _scan_skills(local_skills_dir)
        if local_skills_dir is not None
        else {
            "count": 0,
            "broken_symlinks": 0,
            "max_desc_len": 0,
            "desc_budget_ok": True,
            "skills": [],
        }
    )

    orca_prov = "measured" if bots_doc is not None else "orca_unavailable"
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_utc": _utc_now_iso(),
        "bots": {
            "provenance": orca_prov,
            "total": len(bots_list),
            "paused_count": paused_count,
            "by_plane": bots_by_plane,
            "by_default_agent": bots_by_agent,
            "codex_bots_count": bots_by_agent.get("codex", 0),
        },
        "active_chats": {
            "provenance": "measured" if chats_doc is not None else "orca_unavailable",
            "scope": "non_isolated_bot_home_chats_only",
            "total_listed": len(chats_list),
            "active_1h": c1h,
            "active_24h": c24,
            "active_7d": c7d,
        },
        "runtimes_7_kept": {
            "provenance": "measured",
            "runtimes": runtime_inventory,
        },
        "skills": {
            "provenance": "measured",
            "invocation_counter_source": "unreported_by_runtime",
            "global_agents_skills": _scan_skills(skills_root),
            "local_skills": local_skills_summary,
            "symlink_parity": {
                "claude_skills_broken": _broken_symlinks_count(home / ".claude" / "skills"),
                "gemini_skills_broken": _broken_symlinks_count(home / ".gemini" / "skills"),
                "codex_skills_broken": _broken_symlinks_count(home / ".codex" / "skills"),
                "opencode_skills_broken": _broken_symlinks_count(
                    home / ".config" / "opencode" / "skills"
                ),
                "pi_skills_broken": _broken_symlinks_count(home / ".pi" / "agent" / "skills"),
            },
        },
        "mcp_coverage": _scan_mcp_safe(mcp_paths),
        "automations": {
            "local": {
                "provenance": "measured" if autos_doc is not None else "orca_unavailable",
                "total": len(autos_list),
                "enabled": sum(1 for a in autos_list if isinstance(a, dict) and a.get("enabled")),
                "disabled": sum(
                    1 for a in autos_list if isinstance(a, dict) and not a.get("enabled")
                ),
                "one_shot": sum(
                    1
                    for a in autos_list
                    if isinstance(a, dict) and not a.get("rrule") and not a.get("on")
                ),
                "last_run_status_counts": status_counts,
            },
            "remote": _remote_automations_summary(remote_ssh_host, remote_ssh_port),
        },
        "otel_emit": {"attempted": False},
    }

    if emit_otel:
        payload["otel_emit"] = _emit_otel_metrics(payload, otel_url)

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Domain-neutral cross-plane invoke-rate telemetry snapshot (0o600 JSON)"
    )
    parser.add_argument(
        "--out",
        default=str(_default_output_path()),
        help="Output JSON path (written atomically with mode 0o600)",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Optional home directory override (defaults to current user home)",
    )
    parser.add_argument(
        "--global-skills-dir",
        type=Path,
        default=None,
        help="Optional canonical skills directory override",
    )
    parser.add_argument(
        "--local-skills-dir",
        type=Path,
        default=None,
        help="Optional workspace/bot-local skills directory to scan",
    )
    parser.add_argument(
        "--remote-ssh-host",
        default=os.environ.get("ORCA_REMOTE_SSH_TARGET", ""),
        help=(
            "Optional remote SSH target for read-only automation counts "
            "(default: env ORCA_REMOTE_SSH_TARGET)"
        ),
    )
    parser.add_argument(
        "--remote-ssh-port",
        type=int,
        default=_default_ssh_port(),
        help="Remote SSH port (1..65535)",
    )
    parser.add_argument(
        "--skip-orca",
        action="store_true",
        help="Skip invoking the local Orca CLI (useful for offline or fixture snapshots)",
    )
    parser.add_argument(
        "--emit-otel",
        action="store_true",
        help="Optionally emit OTLP HTTP/JSON gauges to a loopback collector",
    )
    parser.add_argument(
        "--otel-url",
        default=DEFAULT_OTEL_URL,
        help="Loopback-only OTLP metrics URL (default: http://127.0.0.1:4318/v1/metrics)",
    )
    args = parser.parse_args(argv)

    payload = build_snapshot(
        home_dir=args.home,
        global_skills_dir=args.global_skills_dir,
        local_skills_dir=args.local_skills_dir,
        remote_ssh_host=args.remote_ssh_host,
        remote_ssh_port=args.remote_ssh_port,
        skip_orca=args.skip_orca,
        emit_otel=args.emit_otel,
        otel_url=args.otel_url,
    )

    out_path = Path(args.out).expanduser()
    sha = _write_private_json(out_path, payload)
    print(
        json.dumps(
            {
                "ok": True,
                "schema_version": payload["schema_version"],
                "output_path": str(out_path),
                "sha256": sha,
                "bots_total": payload["bots"]["total"],
                "paused": payload["bots"]["paused_count"],
                "local_autos": payload["automations"]["local"]["total"],
                "remote_autos": payload["automations"]["remote"].get("total"),
                "global_skills": payload["skills"]["global_agents_skills"]["count"],
                "local_skills": payload["skills"]["local_skills"]["count"],
                "mcp_config_eager": payload["mcp_coverage"]["config_eager_count"],
                "otel_ok": payload["otel_emit"].get("ok"),
            },
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
