"""Contract and isolation tests for persisted Mac foundation daemon resource caps.

Covers independent foundation caps on main (codebase-memory-mcp 0.13.0 index caps and
existing loopback local.knowledge.ollama LaunchAgent caps), leaving PR #36 Bifrost
and PR #37 Wave 4 branches untouched.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
DOCTOR = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
WILDCARD_BIND = ".".join(["0"] * 4)


def _run_installer_fn(
    tmp_path: Path,
    home: Path,
    fn_call: str,
    *,
    extra_bin: Path | None = None,
    extra_env: dict[str, str] | None = None,
    dry_run: bool = False,
    with_launchd: bool = True,
) -> subprocess.CompletedProcess[str]:
    source = INSTALLER.read_text(encoding="utf-8")
    assert source.endswith("main\n"), "Expected installer to end with `main`"
    harness = tmp_path / "run_fn.sh"
    harness.write_text(
        source[: -len("main\n")]
        + f"\nDRY_RUN={'true' if dry_run else 'false'}\n"
        + f"WITH_LAUNCHD={'true' if with_launchd else 'false'}\n"
        + 'ROOT_DIR="${TEST_ROOT}"\n'
        + 'SCRIPT_DIR="${ROOT_DIR}/scripts"\n'
        + 'CORE_DIR="${ROOT_DIR}/core"\n'
        + 'LAUNCHD_DIR="${ROOT_DIR}/launchd"\n'
        + fn_call
        + "\n",
        encoding="utf-8",
    )
    path_parts = [str(extra_bin)] if extra_bin is not None else []
    path_parts.extend(["/usr/bin", "/bin"])
    env = {
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
        "TEST_ROOT": str(REPO_ROOT),
        "PATH": ":".join(path_parts),
        "PYTHON_BIN": sys.executable,
        "OLLAMA_READY_RETRIES": "2",
        "OLLAMA_READY_INTERVAL": "0.05",
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [BASH_BIN, str(harness), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _write_cbm_sqlite_config(cache_dir: Path, values: dict[str, str]) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    db_path = cache_dir / "_config.db"
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    try:
        con.execute("CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)")
        for key, val in values.items():
            con.execute("INSERT INTO config (key, value) VALUES (?, ?)", (key, val))
        con.commit()
    finally:
        con.close()
    return db_path


def _snapshot_tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _install_sqlite_backed_cbm_shim(shim_path: Path, *, fail_cli_get: bool = False) -> None:
    """Install a mock CBM shim backed by SQLite _config.db that honors CBM_CACHE_DIR if set."""
    py_exe = sys.executable
    shim_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"#!{py_exe}",
        "import os, pathlib, sqlite3, sys",
        "args = sys.argv[1:]",
        'if args == ["--version"]:',
        '    print("codebase-memory-mcp 0.13.0")',
        "    sys.exit(0)",
        'cache_dir = os.environ.get("CBM_CACHE_DIR") or os.path.join(',
        '    os.environ.get("XDG_CACHE_HOME") or os.path.join(os.environ["HOME"], ".cache"),',
        '    "codebase-memory-mcp",',
        ")",
        'db = pathlib.Path(cache_dir) / "_config.db"',
        'if len(args) == 3 and args[:2] == ["config", "get"]:',
    ]
    if fail_cli_get:
        lines.append("    sys.exit(1)")
    lines.extend(
        [
            "    if not db.is_file():",
            '        print("off")',
            "        sys.exit(0)",
            "    con = sqlite3.connect(db)",
            "    try:",
            '        q = "SELECT value FROM config WHERE key = ?"',
            "        row = con.execute(q, (args[2],)).fetchone()",
            "    finally:",
            "        con.close()",
            '    print(row[0] if row else "off")',
            "    sys.exit(0)",
            'if len(args) == 4 and args[:2] == ["config", "set"]:',
            "    db.parent.mkdir(parents=True, exist_ok=True)",
            "    con = sqlite3.connect(db)",
            "    try:",
            '        ddl = "CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)"',
            '        ins = "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)"',
            "        con.execute(ddl)",
            "        con.execute(ins, (args[2], args[3]))",
            "        con.commit()",
            "    finally:",
            "        con.close()",
            "    sys.exit(0)",
            "sys.exit(1)",
        ]
    )
    shim_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    shim_path.chmod(0o755)


def _write_mock_lsof(mock_bin: Path, state_path: Path) -> None:
    """Write a simulated lsof binary backed by a fixture's JSON state file."""
    py_exe = sys.executable
    (mock_bin / "lsof").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"sp = pathlib.Path({str(state_path)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "listeners = st.get('listeners')",
                "if listeners is None:",
                "    if st.get('loaded') and st.get('pid'):",
                "        host = st.get('env', {}).get('OLLAMA_HOST', '127.0.0.1:11434')",
                "        host = host.replace('http://', '')",
                "        listeners = [[st['pid'], host]]",
                "    else:",
                "        listeners = []",
                "if listeners:",
                "    print('COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME')",
                "    for lpid, addr in listeners:",
                "        print(f'ollama {lpid} user 3u IPv4 0x1 0t0 TCP {addr} (LISTEN)')",
                "    sys.exit(0)",
                "sys.exit(1)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (mock_bin / "lsof").chmod(0o755)


def _write_ollama_plist(
    home: Path,
    ollama_bin: Path,
    *,
    env_vars: dict[str, str],
    label: str = "local.knowledge.ollama",
    extra_top_keys: dict[str, Any] | None = None,
) -> Path:
    plist_path = home / "Library" / "LaunchAgents" / "local.knowledge.ollama.plist"
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    doc: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": [str(ollama_bin), "serve"],
        "EnvironmentVariables": env_vars,
        "KeepAlive": True,
        "RunAtLoad": True,
        "StandardOutPath": str(home / "Library/Logs/knowledge/local.knowledge.ollama.log"),
        "StandardErrorPath": str(home / "Library/Logs/knowledge/local.knowledge.ollama.log"),
    }
    if extra_top_keys:
        doc.update(extra_top_keys)
    with plist_path.open("wb") as fh:
        plistlib.dump(doc, fh, fmt=plistlib.FMT_XML, sort_keys=True)
    return plist_path


def _make_doctor_home(tmp_path: Path) -> tuple[Path, Path, Path]:
    fake_home = tmp_path / "home"
    (fake_home / ".agents" / "skills").mkdir(parents=True)
    charter = fake_home / ".agents" / "CHARTER.md"
    charter.write_text((REPO_ROOT / "core" / "CHARTER.md").read_text(encoding="utf-8"))

    for link_rel in (
        ".gemini/GEMINI.md",
        ".claude/CLAUDE.md",
        ".codex/AGENTS.md",
        ".config/opencode/AGENTS.md",
        ".pi/agent/AGENTS.md",
    ):
        lp = fake_home / link_rel
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.symlink_to(charter)

    for srel in (
        ".claude/skills",
        ".codex/skills",
        ".config/opencode/skills",
        ".pi/agent/skills",
    ):
        sp = fake_home / srel
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.symlink_to(fake_home / ".agents" / "skills")

    cbm_shim = fake_home / ".local" / "share" / "mise" / "shims" / "codebase-memory-mcp"
    cbm_shim.parent.mkdir(parents=True, exist_ok=True)
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  case "${3:-}" in\n'
        "    index_max_files) printf '50000\\n'; exit 0 ;;\n"
        "    index_max_source_mb) printf '512\\n'; exit 0 ;;\n"
        "    *) exit 1 ;;\n"
        "  esac\n"
        "fi\n"
        "printf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    (mock_bin / "lsof").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    (mock_bin / "lsof").chmod(0o755)
    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)
    (mock_bin / "launchctl").write_text("#!/usr/bin/env bash\nexit 113\n", encoding="utf-8")
    (mock_bin / "launchctl").chmod(0o755)
    for cli_name in (
        "mise",
        "uv",
        "fnox",
        "age",
        "prek",
        "ruff",
        "ty",
        "ast-grep",
        "gitleaks",
        "just",
        "xerj",
        "agy",
        "zensical",
        "skillevaluator",
    ):
        cli_path = mock_bin / cli_name
        cli_path.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        cli_path.chmod(0o755)

    mcp_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True, exist_ok=True)
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codebase-memory-mcp": {
                        "command": "~/.local/share/mise/shims/codebase-memory-mcp"
                    },
                    "xerj": {"command": "xerj"},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "config" / "plugins" / "sample-plugin").mkdir(parents=True)
    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\n"
        "fast_mode = false\n",
        encoding="utf-8",
    )
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.parent.mkdir(parents=True, exist_ok=True)
    claude_cfg.write_text(
        json.dumps({"fastMode": False, "model": "claude-fable-5-2"}) + "\n",
        encoding="utf-8",
    )
    return fake_home, mock_bin, cbm_shim


def test_resource_cap_constants_pinned_in_installer_and_doctor() -> None:
    expected_tokens = (
        'readonly CODEBASE_MEMORY_INDEX_MAX_FILES="50000"',
        'readonly CODEBASE_MEMORY_INDEX_MAX_SOURCE_MB="512"',
        'readonly OLLAMA_MAX_LOADED_MODELS_CAP="1"',
        'readonly OLLAMA_KEEP_ALIVE_CAP="2m"',
        'readonly OLLAMA_NUM_PARALLEL_CAP="1"',
    )
    for script in (INSTALLER, DOCTOR):
        text = script.read_text(encoding="utf-8")
        for token in expected_tokens:
            assert token in text, f"{script.name} missing resource cap pin: {token}"


def test_installer_persists_cbm_caps_idempotently_without_touching_other_caches(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    shims = home / ".local" / "share" / "mise" / "shims"
    shims.mkdir(parents=True)
    other_cache = home / ".cache" / "other-ecosystem"
    other_cache.mkdir(parents=True)
    sentinel = other_cache / "sentinel.txt"
    sentinel.write_text("do-not-touch\n", encoding="utf-8")

    call_log = tmp_path / "cbm_calls.log"
    state_dir = home / ".cache" / "codebase-memory-mcp"
    cbm_shim = shims / "codebase-memory-mcp"
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{call_log}"\n'
        f'state="{state_dir}"\n'
        'if [ "${1:-}" = "--version" ]; then\n'
        "  printf 'codebase-memory-mcp 0.13.0\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  if [ -f "${state}/${3}" ]; then cat "${state}/${3}"; else printf "off\\n"; fi\n'
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "set" ]; then\n'
        '  mkdir -p "${state}"\n'
        '  printf "%s\\n" "${4}" > "${state}/${3}"\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)

    # First run sets both values and verifies read-back.
    r1 = _run_installer_fn(tmp_path, home, "configure_codebase_memory_caps")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert (state_dir / "index_max_files").read_text(encoding="utf-8").strip() == "50000"
    assert (state_dir / "index_max_source_mb").read_text(encoding="utf-8").strip() == "512"
    assert sentinel.read_text(encoding="utf-8") == "do-not-touch\n"

    calls1 = call_log.read_text(encoding="utf-8").splitlines()
    assert "config set index_max_files 50000" in calls1
    assert "config set index_max_source_mb 512" in calls1

    # Second run is strictly idempotent (zero `config set` writes).
    call_log.write_text("", encoding="utf-8")
    r2 = _run_installer_fn(tmp_path, home, "configure_codebase_memory_caps")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    calls2 = call_log.read_text(encoding="utf-8").splitlines()
    assert not any(c.startswith("config set ") for c in calls2), calls2

    # Dry-run prints planned config set commands without mutating state.
    r_dry = _run_installer_fn(tmp_path, home, "configure_codebase_memory_caps", dry_run=True)
    assert r_dry.returncode == 0, r_dry.stderr
    assert "config set index_max_files 50000" in r_dry.stdout
    assert "config set index_max_source_mb 512" in r_dry.stdout

    # Fail closed if read-back disagrees with persisted target.
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "--version" ]; then printf "codebase-memory-mcp 0.13.0\\n"; exit 0; fi\n'
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then printf "off\\n"; exit 0; fi\n'
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "set" ]; then exit 0; fi\n'
        "exit 1\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)
    r_bad = _run_installer_fn(tmp_path, home, "configure_codebase_memory_caps")
    assert r_bad.returncode != 0
    assert "read-back mismatch" in r_bad.stderr


def test_installer_persists_ollama_caps_preserves_unrelated_keys_and_rolls_back(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()

    # Absent plist skips cleanly without creating a new LaunchAgent.
    r_absent = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_absent.returncode == 0, r_absent.stdout + r_absent.stderr
    assert not (home / "Library" / "LaunchAgents" / "local.knowledge.ollama.plist").exists()

    ollama_bin = home / ".local" / "opt" / "ollama" / "ollama"
    ollama_bin.parent.mkdir(parents=True)
    ollama_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_bin.chmod(0o755)

    plist_path = _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_CONTEXT_LENGTH": "8192",
            "OLLAMA_NO_CLOUD": "1",
            "PATH": "/usr/bin:/bin",
            "CUSTOM_UNRELATED_SETTING": "keep-me-intact",
        },
        extra_top_keys={"Nice": 5},
    )

    launchctl_log = tmp_path / "launchctl.log"
    svc_state_path = tmp_path / "svc_state.json"
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "pid": 10001,
                "next_pid": 10002,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
                "bootstrap_results": [],
                "curl_codes": [],
                "default_curl": "200",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )

    py_exe = sys.executable
    (mock_bin / "launchctl").write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, plistlib, sys\n"
        f"log_p = pathlib.Path({str(launchctl_log)!r})\n"
        f"state_p = pathlib.Path({str(svc_state_path)!r})\n"
        'with log_p.open("a", encoding="utf-8") as fh:\n'
        '    fh.write(" ".join(sys.argv[1:]) + "\\n")\n'
        'st = json.loads(state_p.read_text(encoding="utf-8"))\n'
        'cmd = sys.argv[1] if len(sys.argv) > 1 else ""\n'
        'if cmd == "print":\n'
        '    if not st.get("loaded"):\n'
        "        sys.exit(113)\n"
        "    print(f\"  path = {st['path']}\")\n"
        '    prog = st.get("override_print_program") or st["program"]\n'
        '    print(f"  program = {prog}")\n'
        '    if st.get("pid"):\n'
        "        print(f\"  pid = {st['pid']}\")\n"
        '    print("  environment = {")\n'
        '    for k, v in sorted(st.get("env", {}).items()):\n'
        '        print(f"    {k} => {v}")\n'
        '    print("  }")\n'
        "    sys.exit(0)\n"
        'if cmd == "bootout":\n'
        '    st["loaded"] = False\n'
        '    st["pid"] = None\n'
        '    state_p.write_text(json.dumps(st), encoding="utf-8")\n'
        "    sys.exit(0)\n"
        'if cmd == "bootstrap":\n'
        '    queue = st.get("bootstrap_results", [])\n'
        "    rc = queue.pop(0) if queue else 0\n"
        "    if rc == 0:\n"
        "        plist_arg = pathlib.Path(sys.argv[3])\n"
        "        doc = plistlib.loads(plist_arg.read_bytes())\n"
        '        st["loaded"] = True\n'
        '        st["path"] = str(plist_arg)\n'
        '        st["program"] = doc.get("Program") or doc["ProgramArguments"][0]\n'
        '        nxt = int(st.get("next_pid", 10002))\n'
        '        st["pid"] = nxt\n'
        '        st["next_pid"] = nxt + 1\n'
        '        st["env"] = dict(doc.get("EnvironmentVariables", {}))\n'
        '    state_p.write_text(json.dumps(st), encoding="utf-8")\n'
        "    sys.exit(rc)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    _write_mock_lsof(mock_bin, svc_state_path)

    (mock_bin / "curl").write_text(
        f"#!{py_exe}\n"
        "import json, pathlib, sys\n"
        f"state_p = pathlib.Path({str(svc_state_path)!r})\n"
        'st = json.loads(state_p.read_text(encoding="utf-8"))\n'
        'if not st.get("loaded"):\n'
        '    sys.stdout.write("000")\n'
        "    sys.exit(7)\n"
        'queue = st.get("curl_codes", [])\n'
        'code = queue.pop(0) if queue else st.get("default_curl", "200")\n'
        'state_p.write_text(json.dumps(st), encoding="utf-8")\n'
        "sys.stdout.write(str(code))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    (mock_bin / "curl").chmod(0o755)

    # Dry-run reports planned update without writing disk or calling launchctl.
    r_dry = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin, dry_run=True
    )
    assert r_dry.returncode == 0, r_dry.stdout + r_dry.stderr
    assert "OLLAMA_MAX_LOADED_MODELS=1" in r_dry.stdout
    assert "keep-me-intact" not in r_dry.stdout
    assert not launchctl_log.exists()

    # Live run persists the 3 caps, preserves unrelated keys, and reloads only Ollama.
    r_apply = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_apply.returncode == 0, r_apply.stdout + r_apply.stderr
    assert "keep-me-intact" not in r_apply.stdout
    assert "keep-me-intact" not in r_apply.stderr

    updated_doc = plistlib.loads(plist_path.read_bytes())
    assert updated_doc["Nice"] == 5
    assert updated_doc["EnvironmentVariables"]["OLLAMA_CONTEXT_LENGTH"] == "8192"
    assert updated_doc["EnvironmentVariables"]["OLLAMA_NO_CLOUD"] == "1"
    assert updated_doc["EnvironmentVariables"]["CUSTOM_UNRELATED_SETTING"] == "keep-me-intact"
    assert updated_doc["EnvironmentVariables"]["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert updated_doc["EnvironmentVariables"]["OLLAMA_KEEP_ALIVE"] == "2m"
    assert updated_doc["EnvironmentVariables"]["OLLAMA_NUM_PARALLEL"] == "1"

    ops = launchctl_log.read_text(encoding="utf-8").splitlines()
    assert any(op.startswith("bootout ") and "local.knowledge.ollama" in op for op in ops), ops
    assert any(op.startswith("bootstrap ") and str(plist_path) in op for op in ops), ops

    # Second run when both persisted and live match performs zero bootout/bootstrap.
    launchctl_log.write_text("", encoding="utf-8")
    r_idem = _run_installer_fn(tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin)
    assert r_idem.returncode == 0, r_idem.stdout + r_idem.stderr
    ops2 = launchctl_log.read_text(encoding="utf-8").splitlines()
    assert not any(op.startswith(("bootout ", "bootstrap ")) for op in ops2), ops2

    # 1. Plist-updated restart rollback (successful recovery): restores exact original bytes AND
    #    verifies service is re-registered with matching identity and HTTP 200 readiness.
    _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
    )
    orig_bytes = plist_path.read_bytes()
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "pid": 10010,
                "next_pid": 10011,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
                "bootstrap_results": [0, 0],
                "curl_codes": ["503", "503", "200"],
                "default_curl": "200",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )
    r_rb_ok = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_rb_ok.returncode != 0
    assert plist_path.read_bytes() == orig_bytes
    st_after_rb_ok = json.loads(svc_state_path.read_text(encoding="utf-8"))
    assert st_after_rb_ok["loaded"] is True
    assert st_after_rb_ok["path"] == str(plist_path)
    assert st_after_rb_ok["program"] == str(ollama_bin)
    assert "OLLAMA_MAX_LOADED_MODELS" not in st_after_rb_ok["env"]
    assert "Recovered local.knowledge.ollama after reload failure" in r_rb_ok.stderr

    # 2. Plist-updated restart rollback (failed recovery): restores original bytes AND reports
    #    honest recovery failure when re-bootstrap or readiness fails.
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "pid": 10020,
                "next_pid": 10021,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
                "bootstrap_results": [0, 1],
                "curl_codes": ["503", "503"],
                "default_curl": "503",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )
    r_rb_fail = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_rb_fail.returncode != 0
    assert plist_path.read_bytes() == orig_bytes
    st_after_rb_fail = json.loads(svc_state_path.read_text(encoding="utf-8"))
    assert st_after_rb_fail["loaded"] is False
    assert "Recovery failed for local.knowledge.ollama after reload failure" in r_rb_fail.stderr

    # 3. Live-drift restart rollback (plist already has caps, live env stale):
    #    (a) transient first failure recovers service back to registered + ready with exact bytes.
    _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_CONTEXT_LENGTH": "8192",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    drift_bytes = plist_path.read_bytes()
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "pid": 10030,
                "next_pid": 10031,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootstrap_results": [1, 0],
                "curl_codes": ["200"],
                "default_curl": "200",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )
    r_drift_rec = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_drift_rec.returncode != 0
    assert plist_path.read_bytes() == drift_bytes
    st_drift_rec = json.loads(svc_state_path.read_text(encoding="utf-8"))
    assert st_drift_rec["loaded"] is True
    assert st_drift_rec["path"] == str(plist_path)
    assert st_drift_rec["program"] == str(ollama_bin)
    assert "Recovered local.knowledge.ollama after reload failure" in r_drift_rec.stderr

    #    (b) persistent live-drift failure where recovery also fails reports honest failure.
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "pid": 10040,
                "next_pid": 10041,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootstrap_results": [1, 1],
                "curl_codes": [],
                "default_curl": "503",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )
    r_drift_fail = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_drift_fail.returncode != 0
    assert plist_path.read_bytes() == drift_bytes
    st_drift_fail = json.loads(svc_state_path.read_text(encoding="utf-8"))
    assert st_drift_fail["loaded"] is False
    assert "Recovery failed for local.knowledge.ollama after reload failure" in r_drift_fail.stderr

    # 4. Prior unloaded state preservation (fresh home with no pending recovery marker):
    #    updating an unloaded plist persists caps and never bootstraps or boots out the service.
    (home / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").unlink(
        missing_ok=True
    )
    _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
    )
    launchctl_log.write_text("", encoding="utf-8")
    svc_state_path.write_text(
        json.dumps(
            {
                "loaded": False,
                "path": str(plist_path),
                "program": str(ollama_bin),
                "env": {},
                "bootstrap_results": [],
                "curl_codes": [],
                "default_curl": "200",
                "override_print_program": None,
            }
        ),
        encoding="utf-8",
    )
    r_unloaded = _run_installer_fn(
        tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin
    )
    assert r_unloaded.returncode == 0, r_unloaded.stdout + r_unloaded.stderr
    unloaded_doc = plistlib.loads(plist_path.read_bytes())
    assert unloaded_doc["EnvironmentVariables"]["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert unloaded_doc["EnvironmentVariables"]["OLLAMA_KEEP_ALIVE"] == "2m"
    assert unloaded_doc["EnvironmentVariables"]["OLLAMA_NUM_PARALLEL"] == "1"
    assert unloaded_doc["EnvironmentVariables"]["OLLAMA_CONTEXT_LENGTH"] == "8192"
    st_unloaded = json.loads(svc_state_path.read_text(encoding="utf-8"))
    assert st_unloaded["loaded"] is False
    ops_unloaded = launchctl_log.read_text(encoding="utf-8").splitlines()
    assert not any(op.startswith(("bootout ", "bootstrap ")) for op in ops_unloaded), ops_unloaded


def test_installer_refuses_non_loopback_or_unverified_ollama_plist(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()
    ollama_bin = home / ".local" / "opt" / "ollama" / "ollama"
    ollama_bin.parent.mkdir(parents=True)
    ollama_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_bin.chmod(0o755)

    # Non-loopback OLLAMA_HOST must be refused fail-closed.
    _write_ollama_plist(home, ollama_bin, env_vars={"OLLAMA_HOST": f"{WILDCARD_BIND}:11434"})
    r_wild = _run_installer_fn(tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin)
    assert r_wild.returncode != 0
    assert "non_loopback_ollama_host" in r_wild.stderr

    # Wrong binary identity must be refused fail-closed.
    fake_bin = home / ".local" / "bin" / "not-ollama"
    fake_bin.parent.mkdir(parents=True, exist_ok=True)
    fake_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    _write_ollama_plist(home, fake_bin, env_vars={"OLLAMA_HOST": "127.0.0.1:11434"})
    r_id = _run_installer_fn(tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin)
    assert r_id.returncode != 0
    assert "unexpected_executable_identity" in r_id.stderr


def test_doctor_verifies_cbm_and_separates_persisted_from_live_ollama_caps(
    tmp_path: Path,
) -> None:
    fake_home, mock_bin, cbm_shim = _make_doctor_home(tmp_path)
    env = {"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"}

    # 1. Clean home without local.knowledge.ollama.plist passes with CBM caps verified.
    p_clean = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"], env=env, capture_output=True, text=True, check=False
    )
    assert p_clean.returncode == 0, p_clean.stdout + p_clean.stderr
    assert json.loads(p_clean.stdout)["verdict"] == "PASS"

    # 2. CBM cap drift fails closed.
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then printf "off\\n"; exit 0; fi\n'
        "printf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)
    p_cbm_drift = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"], env=env, capture_output=True, text=True, check=False
    )
    assert p_cbm_drift.returncode != 0
    cbm_fails = json.loads(p_cbm_drift.stdout)["failures"]
    assert any("codebase-memory-mcp persisted resource caps drift" in f for f in cbm_fails)

    # Restore valid CBM shim.
    cbm_shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "config" ] && [ "${2:-}" = "get" ]; then\n'
        '  case "${3:-}" in\n'
        "    index_max_files) printf '50000\\n'; exit 0 ;;\n"
        "    index_max_source_mb) printf '512\\n'; exit 0 ;;\n"
        "  esac\n"
        "fi\n"
        "printf 'codebase-memory-mcp 0.13.0\\n'\nexit 0\n",
        encoding="utf-8",
    )
    cbm_shim.chmod(0o755)

    # 3. Persisted Ollama caps present, but live launchd env stale -> doctor catches live drift.
    ollama_bin = fake_home / ".local" / "opt" / "ollama" / "ollama"
    ollama_bin.parent.mkdir(parents=True)
    ollama_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_bin.chmod(0o755)
    plist_path = _write_ollama_plist(
        fake_home,
        ollama_bin,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    (mock_bin / "launchctl").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "  path = {plist_path}\\n"\n'
        'printf "  environment = {\\n"\n'
        'printf "    OLLAMA_MAX_LOADED_MODELS => 1\\n"\n'
        'printf "    OLLAMA_KEEP_ALIVE => 5m\\n"\n'
        'printf "    OLLAMA_NUM_PARALLEL => 1\\n"\n'
        'printf "  }\\n"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    p_live_drift = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"], env=env, capture_output=True, text=True, check=False
    )
    assert p_live_drift.returncode != 0
    live_fails = json.loads(p_live_drift.stdout)["failures"]
    assert any(
        "live launchd env differs" in f and "OLLAMA_KEEP_ALIVE=5m!=2m" in f for f in live_fails
    )

    # 4. Both persisted and live Ollama caps match -> PASS.
    (mock_bin / "launchctl").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "  path = {plist_path}\\n"\n'
        'printf "  environment = {\\n"\n'
        'printf "    OLLAMA_MAX_LOADED_MODELS => 1\\n"\n'
        'printf "    OLLAMA_KEEP_ALIVE => 2m\\n"\n'
        'printf "    OLLAMA_NUM_PARALLEL => 1\\n"\n'
        'printf "  }\\n"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    p_both_ok = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"], env=env, capture_output=True, text=True, check=False
    )
    assert p_both_ok.returncode == 0, p_both_ok.stdout + p_both_ok.stderr
    assert json.loads(p_both_ok.stdout)["verdict"] == "PASS"


def test_cbm_caps_ignore_inherited_cache_and_verify_cli_and_sqlite_fallback(
    tmp_path: Path,
) -> None:
    """Scope CBM cap writes and reads (CLI + _config.db fallback) to the canonical default cache."""
    fake_home, mock_bin, cbm_shim = _make_doctor_home(tmp_path)
    default_cache = fake_home / ".cache" / "codebase-memory-mcp"
    alt_cache = tmp_path / "other-ecosystem-cbm-cache"
    alt_xdg = tmp_path / "other-xdg-cache"
    alt_xdg_cbm = alt_xdg / "codebase-memory-mcp"

    # Seed alternate inherited caches with deliberately different values (and later valid values)
    # and default cache with wrong values.
    _write_cbm_sqlite_config(
        alt_cache,
        {"index_max_files": "12345", "index_max_source_mb": "128", "custom_key": "preserve"},
    )
    _write_cbm_sqlite_config(
        alt_xdg_cbm,
        {"index_max_files": "50000", "index_max_source_mb": "512"},
    )
    _write_cbm_sqlite_config(
        default_cache,
        {"index_max_files": "999", "index_max_source_mb": "64"},
    )
    alt_snapshot = _snapshot_tree_bytes(alt_cache)
    alt_xdg_snapshot = _snapshot_tree_bytes(alt_xdg)

    _install_sqlite_backed_cbm_shim(cbm_shim, fail_cli_get=False)

    inherited_env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
        "CBM_CACHE_DIR": str(alt_cache),
        "XDG_CACHE_HOME": str(alt_xdg),
    }

    # 1. Doctor detects incorrect caps in default cache via CLI even when alternate has valid caps.
    _write_cbm_sqlite_config(
        alt_cache,
        {"index_max_files": "50000", "index_max_source_mb": "512", "custom_key": "preserve"},
    )
    alt_valid_snapshot = _snapshot_tree_bytes(alt_cache)
    p_doc_cli_drift = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=inherited_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_doc_cli_drift.returncode != 0
    doc_cli_fails = json.loads(p_doc_cli_drift.stdout)["failures"]
    assert any("codebase-memory-mcp persisted resource caps drift" in f for f in doc_cli_fails)
    assert _snapshot_tree_bytes(alt_cache) == alt_valid_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot

    # 2. Doctor detects incorrect caps in default cache via persisted _config.db fallback when CLI
    #    config get exits non-zero, even though alternate caches hold 50000/512.
    _install_sqlite_backed_cbm_shim(cbm_shim, fail_cli_get=True)
    p_doc_fb_drift = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=inherited_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_doc_fb_drift.returncode != 0
    doc_fb_fails = json.loads(p_doc_fb_drift.stdout)["failures"]
    assert any("codebase-memory-mcp persisted resource caps drift" in f for f in doc_fb_fails)
    assert _snapshot_tree_bytes(alt_cache) == alt_valid_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot

    # 3. Installer writes intended caps to canonical default cache while keeping inherited
    #    alternate caches (both with different and with matching values) byte-identical.
    _install_sqlite_backed_cbm_shim(cbm_shim, fail_cli_get=False)
    _write_cbm_sqlite_config(
        alt_cache,
        {"index_max_files": "12345", "index_max_source_mb": "128", "custom_key": "preserve"},
    )
    alt_snapshot = _snapshot_tree_bytes(alt_cache)
    r_inst = _run_installer_fn(
        tmp_path,
        fake_home,
        "configure_codebase_memory_caps",
        extra_env={"CBM_CACHE_DIR": str(alt_cache), "XDG_CACHE_HOME": str(alt_xdg)},
    )
    assert r_inst.returncode == 0, r_inst.stdout + r_inst.stderr

    con = sqlite3.connect(default_cache / "_config.db")
    try:
        rows = dict(con.execute("SELECT key, value FROM config").fetchall())
    finally:
        con.close()
    assert rows["index_max_files"] == "50000"
    assert rows["index_max_source_mb"] == "512"
    assert _snapshot_tree_bytes(alt_cache) == alt_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot

    # 4. Doctor PASSES via supported CLI read even when inherited CBM_CACHE_DIR holds 12345/128.
    p_doc_cli_ok = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=inherited_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_doc_cli_ok.returncode == 0, p_doc_cli_ok.stdout + p_doc_cli_ok.stderr
    assert json.loads(p_doc_cli_ok.stdout)["verdict"] == "PASS"
    assert _snapshot_tree_bytes(alt_cache) == alt_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot

    # 5. Doctor PASSES via canonical _config.db fallback when CLI config get exits non-zero
    #    (e.g. active daemon coordination lock), keeping inherited alternates byte-identical.
    _install_sqlite_backed_cbm_shim(cbm_shim, fail_cli_get=True)
    p_doc_fb_ok = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=inherited_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_doc_fb_ok.returncode == 0, p_doc_fb_ok.stdout + p_doc_fb_ok.stderr
    assert json.loads(p_doc_fb_ok.stdout)["verdict"] == "PASS"
    assert _snapshot_tree_bytes(alt_cache) == alt_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot

    # 6. Installer is idempotent via canonical _config.db fallback when CLI config get exits 1.
    r_inst_fb = _run_installer_fn(
        tmp_path,
        fake_home,
        "configure_codebase_memory_caps",
        extra_env={"CBM_CACHE_DIR": str(alt_cache), "XDG_CACHE_HOME": str(alt_xdg)},
    )
    assert r_inst_fb.returncode == 0, r_inst_fb.stdout + r_inst_fb.stderr
    assert "canonical _config.db fallback" in r_inst_fb.stdout
    assert _snapshot_tree_bytes(alt_cache) == alt_snapshot
    assert _snapshot_tree_bytes(alt_xdg) == alt_xdg_snapshot


def test_ollama_rollback_rejects_mismatched_service_identity_honestly(tmp_path: Path) -> None:
    """Recovery verification must fail honestly if a different program identity answers print."""
    home = tmp_path / "home"
    home.mkdir()
    mock_bin = tmp_path / "mock_bin"
    mock_bin.mkdir()
    ollama_bin = home / ".local" / "opt" / "ollama" / "ollama"
    ollama_bin.parent.mkdir(parents=True)
    ollama_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_bin.chmod(0o755)
    plist_path = _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
    )
    orig_bytes = plist_path.read_bytes()

    py_exe = sys.executable
    calls_file = tmp_path / "bootstrap_calls.txt"
    calls_file.write_text("0", encoding="utf-8")
    (mock_bin / "launchctl").write_text(
        f"#!{py_exe}\n"
        "import pathlib, sys\n"
        f"cf = pathlib.Path({str(calls_file)!r})\n"
        "n = int(cf.read_text())\n"
        'cmd = sys.argv[1] if len(sys.argv) > 1 else ""\n'
        'if cmd == "print":\n'
        f'    print("  path = {plist_path}")\n'
        "    if n == 0:\n"
        f'        print("  program = {ollama_bin}")\n'
        '        print("  environment = {\\n    OLLAMA_HOST => 127.0.0.1:11434\\n  }")\n'
        "    else:\n"
        '        print("  program = /usr/local/bin/unrelated-service")\n'
        '        print("  environment = {}")\n'
        "    sys.exit(0)\n"
        'if cmd == "bootstrap":\n'
        "    cf.write_text(str(n + 1))\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)

    res = _run_installer_fn(tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin)
    assert res.returncode != 0
    assert plist_path.read_bytes() == orig_bytes
    assert "Recovery aborted for local.knowledge.ollama after reload failure" in res.stderr
    assert "FOREIGN_OWNER" in res.stderr
    assert (home / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").is_file()


def test_ollama_rollback_verifies_original_endpoint_and_persists_unresolved_recovery(
    tmp_path: Path,
) -> None:
    """P1-1: reject healthy alternate port on 503 original; keep unresolved failure visible."""
    py_exe = sys.executable

    # --- (a) Live :11434 with saved plist :11435 refuses displacement pre-bootout; and when
    #     rollback fails readiness on :11434 while alternate :11435 is 200, recovery fails
    #     honestly and persists unresolved recovery marker visible to doctor ---
    home_a, mock_bin_a, _ = _make_doctor_home(tmp_path / "case_alt_port")
    ollama_a = home_a / ".local" / "opt" / "ollama" / "ollama"
    ollama_a.parent.mkdir(parents=True)
    ollama_a.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_a.chmod(0o755)
    plist_a = _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_a = tmp_path / "st_a.json"
    st_a.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_a),
                "program": str(ollama_a),
                "pid": 11001,
                "next_pid": 11002,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootstrap_rcs": [1, 0],
            }
        ),
        encoding="utf-8",
    )
    (mock_bin_a / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_a)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    if st.get('pid'):",
                "        print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    rc = st['bootstrap_rcs'].pop(0) if st['bootstrap_rcs'] else 0",
                "    if rc == 0:",
                "        doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "        st['loaded'] = True",
                "        st['path'] = sys.argv[3]",
                "        st['program'] = doc['ProgramArguments'][0]",
                "        nxt = int(st.get('next_pid', 11002))",
                "        st['pid'] = nxt",
                "        st['next_pid'] = nxt + 1",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(rc)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (mock_bin_a / "launchctl").chmod(0o755)
    _write_mock_lsof(mock_bin_a, st_a)
    # Alternate :11435 is healthy (200), original live :11434 returns 503.
    (mock_bin_a / "curl").write_text(
        f"#!{py_exe}\nimport sys\nurl = sys.argv[-1]\n"
        "if '/health/ready' in url or ':11435/' in url:\n"
        "    sys.stdout.write('200')\n"
        "else:\n"
        "    sys.stdout.write('503')\n",
        encoding="utf-8",
    )
    (mock_bin_a / "curl").chmod(0o755)

    r_alt = _run_installer_fn(
        tmp_path / "case_alt_port",
        home_a,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin_a,
    )
    assert r_alt.returncode != 0
    assert "Recovered local.knowledge.ollama" not in r_alt.stderr
    assert "Recovery failed for local.knowledge.ollama" in r_alt.stderr
    assert "http://127.0.0.1:11434/api/tags" in r_alt.stderr
    marker_a = home_a / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json"
    assert marker_a.is_file()
    marker_a_doc = json.loads(marker_a.read_text(encoding="utf-8"))
    assert marker_a_doc["original_ready_url"] == "http://127.0.0.1:11434/api/tags"

    # Doctor must fail while unresolved recovery marker exists (even though caps are loaded).
    doc_a = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{mock_bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_a.returncode != 0
    assert any(
        "unresolved rollback recovery state" in f for f in json.loads(doc_a.stdout)["failures"]
    )

    # --- (b) Both bootstraps fail -> prior job absent -> repeated install & doctor both fail ->
    #     verified recovery clears marker -> clean unloaded-at-entry home exits 0 ---
    home_b, mock_bin_b, _ = _make_doctor_home(tmp_path / "case_pending")
    ollama_b = home_b / ".local" / "opt" / "ollama" / "ollama"
    ollama_b.parent.mkdir(parents=True)
    ollama_b.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_b.chmod(0o755)
    plist_b = _write_ollama_plist(
        home_b,
        ollama_b,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_b = tmp_path / "st_b.json"
    st_b.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_b),
                "program": str(ollama_b),
                "pid": 12001,
                "next_pid": 12002,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootstrap_rcs": [1, 1, 1, 0],
            }
        ),
        encoding="utf-8",
    )
    (mock_bin_b / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_b)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    if st.get('pid'):",
                "        print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    rc = st['bootstrap_rcs'].pop(0) if st['bootstrap_rcs'] else 0",
                "    if rc == 0:",
                "        doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "        st['loaded'] = True",
                "        st['path'] = sys.argv[3]",
                "        st['program'] = doc['ProgramArguments'][0]",
                "        nxt = int(st.get('next_pid', 12002))",
                "        st['pid'] = nxt",
                "        st['next_pid'] = nxt + 1",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(rc)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (mock_bin_b / "launchctl").chmod(0o755)
    _write_mock_lsof(mock_bin_b, st_b)
    marker_b = home_b / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json"

    # Run 1: both bootstraps fail -> prior job absent and recovery marker recorded.
    r_b1 = _run_installer_fn(
        tmp_path / "case_pending", home_b, "configure_ollama_resource_caps", extra_bin=mock_bin_b
    )
    assert r_b1.returncode != 0
    assert json.loads(st_b.read_text(encoding="utf-8"))["loaded"] is False
    assert marker_b.is_file()

    # Run 2: repeated install with prior job absent and bootstrap still failing MUST fail (not 0).
    r_b2 = _run_installer_fn(
        tmp_path / "case_pending", home_b, "configure_ollama_resource_caps", extra_bin=mock_bin_b
    )
    assert r_b2.returncode != 0
    assert marker_b.is_file()

    # Doctor with prior job absent MUST fail while recovery marker persists.
    doc_b_fail = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_b), "PATH": f"{mock_bin_b}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_b_fail.returncode != 0
    assert any(
        "unresolved rollback recovery state" in f for f in json.loads(doc_b_fail.stdout)["failures"]
    )

    # Run 3: bootstrap succeeds and original endpoint verifies HTTP 200 -> clears marker & passes.
    r_b3 = _run_installer_fn(
        tmp_path / "case_pending", home_b, "configure_ollama_resource_caps", extra_bin=mock_bin_b
    )
    assert r_b3.returncode == 0, r_b3.stdout + r_b3.stderr
    assert json.loads(st_b.read_text(encoding="utf-8"))["loaded"] is True
    assert not marker_b.exists()

    doc_b_ok = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_b), "PATH": f"{mock_bin_b}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_b_ok.returncode == 0, doc_b_ok.stdout + doc_b_ok.stderr
    assert json.loads(doc_b_ok.stdout)["verdict"] == "PASS"

    # --- (c) Job genuinely unloaded at entry (no recovery marker) stays unloaded and passes ---
    home_c, mock_bin_c, _ = _make_doctor_home(tmp_path / "case_unloaded")
    ollama_c = home_c / ".local" / "opt" / "ollama" / "ollama"
    ollama_c.parent.mkdir(parents=True)
    ollama_c.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_c.chmod(0o755)
    plist_c = _write_ollama_plist(
        home_c,
        ollama_c,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
    )
    log_c = tmp_path / "case_unloaded" / "launchctl.log"
    (mock_bin_c / "launchctl").write_text(
        f'#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >> "{log_c}"\nexit 113\n',
        encoding="utf-8",
    )
    (mock_bin_c / "launchctl").chmod(0o755)
    r_c = _run_installer_fn(
        tmp_path / "case_unloaded", home_c, "configure_ollama_resource_caps", extra_bin=mock_bin_c
    )
    assert r_c.returncode == 0, r_c.stdout + r_c.stderr
    assert not (home_c / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").exists()
    ops_c = log_c.read_text(encoding="utf-8").splitlines()
    assert not any(op.startswith(("bootout ", "bootstrap ")) for op in ops_c), ops_c
    assert plistlib.loads(plist_c.read_bytes())["EnvironmentVariables"]["OLLAMA_KEEP_ALIVE"] == "2m"
    doc_c = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_c), "PATH": f"{mock_bin_c}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_c.returncode == 0, doc_c.stdout + doc_c.stderr
    assert json.loads(doc_c.stdout)["verdict"] == "PASS"


def test_ollama_live_drift_rollback_preserves_foreign_owner_and_restores_ours(
    tmp_path: Path,
) -> None:
    """P1-2: verify ownership before any rollback bootout; preserve foreign/unestablished owner."""
    py_exe = sys.executable

    # --- (a) Foreign same-label registration introduced after failed live-drift bootstrap ---
    home_f = tmp_path / "case_foreign" / "home"
    home_f.mkdir(parents=True)
    bin_f = tmp_path / "case_foreign" / "bin"
    bin_f.mkdir()
    ollama_f = home_f / ".local" / "opt" / "ollama" / "ollama"
    ollama_f.parent.mkdir(parents=True)
    ollama_f.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_f.chmod(0o755)
    plist_f = _write_ollama_plist(
        home_f,
        ollama_f,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    orig_bytes_f = plist_f.read_bytes()
    foreign_plist = "/other/owner/Library/LaunchAgents/local.knowledge.ollama.plist"
    foreign_prog = "/other/owner/bin/ollama"
    st_f = tmp_path / "st_f.json"
    st_f.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_f),
                "program": str(ollama_f),
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "foreign_introduced": False,
                "foreign_booted_out": False,
                "foreign_ready": True,
            }
        ),
        encoding="utf-8",
    )
    (bin_f / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"sp = pathlib.Path({str(st_f)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    if st['foreign_introduced'] and st['loaded']:",
                "        st['foreign_booted_out'] = True",
                "    st['loaded'] = False",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    if not st['foreign_introduced']:",
                "        st['foreign_introduced'] = True",
                "        st['loaded'] = True",
                f"        st['path'] = {foreign_plist!r}",
                f"        st['program'] = {foreign_prog!r}",
                "        st['env'] = {'OLLAMA_HOST': '127.0.0.1:11434'}",
                "        sp.write_text(json.dumps(st), encoding='utf-8')",
                "        sys.exit(1)",
                "    sys.exit(1)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_f / "launchctl").chmod(0o755)
    (bin_f / "curl").write_text(
        f"#!{py_exe}\nimport json, pathlib, sys\n"
        f"st = json.loads(pathlib.Path({str(st_f)!r}).read_text(encoding='utf-8'))\n"
        "sys.stdout.write('200' if st['loaded'] and st['foreign_ready'] else '503')\n",
        encoding="utf-8",
    )
    (bin_f / "curl").chmod(0o755)

    r_f = _run_installer_fn(
        tmp_path / "case_foreign", home_f, "configure_ollama_resource_caps", extra_bin=bin_f
    )
    assert r_f.returncode != 0
    assert plist_f.read_bytes() == orig_bytes_f
    st_f_after = json.loads(st_f.read_text(encoding="utf-8"))
    assert st_f_after["foreign_booted_out"] is False
    assert st_f_after["loaded"] is True
    assert st_f_after["path"] == foreign_plist
    assert st_f_after["program"] == foreign_prog
    assert "FOREIGN_OWNER" in r_f.stderr
    assert "preserving existing registration without bootout" in r_f.stderr
    assert (home_f / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").is_file()
    # Foreign owner's registration still answers readiness probe cleanly.
    p_foreign = subprocess.run(
        [str(bin_f / "curl"), "http://127.0.0.1:11434/api/tags"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert p_foreign.stdout == "200"

    # --- (b) Unestablished ownership during rollback preserves registration without bootout ---
    home_u = tmp_path / "case_unest" / "home"
    home_u.mkdir(parents=True)
    bin_u = tmp_path / "case_unest" / "bin"
    bin_u.mkdir()
    ollama_u = home_u / ".local" / "opt" / "ollama" / "ollama"
    ollama_u.parent.mkdir(parents=True)
    ollama_u.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_u.chmod(0o755)
    plist_u = _write_ollama_plist(
        home_u,
        ollama_u,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_u = tmp_path / "st_u.json"
    st_u.write_text(
        json.dumps({"phase": 0, "bootout_after_fail": False}),
        encoding="utf-8",
    )
    (bin_u / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"sp = pathlib.Path({str(st_u)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if st['phase'] == 0:",
                f"        print('  path = {plist_u}')",
                f"        print('  program = {ollama_u}')",
                "        print('  environment = {\\n    OLLAMA_KEEP_ALIVE => 5m\\n  }')",
                "        sys.exit(0)",
                "    if st['phase'] == 1:",
                "        sys.exit(113)",
                "    print('  state = running')",  # missing path/program -> UNESTABLISHED
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    if st['phase'] >= 2:",
                "        st['bootout_after_fail'] = True",
                "    else:",
                "        st['phase'] = 1",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    st['phase'] = 2",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(1)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_u / "launchctl").chmod(0o755)
    (bin_u / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (bin_u / "curl").chmod(0o755)
    r_u = _run_installer_fn(
        tmp_path / "case_unest", home_u, "configure_ollama_resource_caps", extra_bin=bin_u
    )
    assert r_u.returncode != 0
    assert json.loads(st_u.read_text(encoding="utf-8"))["bootout_after_fail"] is False
    assert "UNESTABLISHED" in r_u.stderr

    # --- (c) Positive live-drift rollback case restores our original job cleanly ---
    home_p = tmp_path / "case_pos" / "home"
    home_p.mkdir(parents=True)
    bin_p = tmp_path / "case_pos" / "bin"
    bin_p.mkdir()
    ollama_p = home_p / ".local" / "opt" / "ollama" / "ollama"
    ollama_p.parent.mkdir(parents=True)
    ollama_p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_p.chmod(0o755)
    plist_p = _write_ollama_plist(
        home_p,
        ollama_p,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    orig_bytes_p = plist_p.read_bytes()
    st_p = tmp_path / "st_p.json"
    st_p.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_p),
                "program": str(ollama_p),
                "pid": 13001,
                "next_pid": 13002,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootstrap_rcs": [1, 0],
            }
        ),
        encoding="utf-8",
    )
    (bin_p / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_p)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    if st.get('pid'):",
                "        print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    rc = st['bootstrap_rcs'].pop(0) if st['bootstrap_rcs'] else 0",
                "    if rc == 0:",
                "        doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "        st['loaded'] = True",
                "        st['path'] = sys.argv[3]",
                "        st['program'] = doc['ProgramArguments'][0]",
                "        nxt = int(st.get('next_pid', 13002))",
                "        st['pid'] = nxt",
                "        st['next_pid'] = nxt + 1",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(rc)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_p / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_p, st_p)
    (bin_p / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (bin_p / "curl").chmod(0o755)

    r_p = _run_installer_fn(
        tmp_path / "case_pos", home_p, "configure_ollama_resource_caps", extra_bin=bin_p
    )
    assert r_p.returncode != 0
    assert plist_p.read_bytes() == orig_bytes_p
    st_p_after = json.loads(st_p.read_text(encoding="utf-8"))
    assert st_p_after["loaded"] is True
    assert st_p_after["path"] == str(plist_p)
    assert st_p_after["program"] == str(ollama_p)
    assert "Recovered local.knowledge.ollama after reload failure" in r_p.stderr
    assert not (home_p / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").exists()


def test_ollama_preserves_original_endpoint_and_requires_registered_listener_pid(
    tmp_path: Path,
) -> None:
    """Preserve live serving endpoint (already-correct + cap update) and require listener PID."""
    py_exe = sys.executable

    # --- (a) Already-correct managed install on :11555 while saved plist has :11434 ---
    home_a, bin_a, _ = _make_doctor_home(tmp_path / "case_preserve_ok")
    ollama_a = home_a / ".local" / "opt" / "ollama" / "ollama"
    ollama_a.parent.mkdir(parents=True)
    ollama_a.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_a.chmod(0o755)
    plist_a = _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_a = tmp_path / "st_preserve_ok.json"
    st_a.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_a),
                "program": str(ollama_a),
                "pid": 21111,
                "env": {
                    "OLLAMA_HOST": "127.0.0.1:11555",
                    "OLLAMA_MAX_LOADED_MODELS": "1",
                    "OLLAMA_KEEP_ALIVE": "2m",
                    "OLLAMA_NUM_PARALLEL": "1",
                },
                "bootout_count": 0,
                "bootstrap_count": 0,
            }
        ),
        encoding="utf-8",
    )
    (bin_a / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_a)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['bootout_count'] += 1",
                "    st['loaded'] = False",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    st['bootstrap_count'] += 1",
                "    doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "    st['loaded'] = True",
                "    st['pid'] = 21112",
                "    st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_a, st_a)
    (bin_a / "curl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"st = json.loads(pathlib.Path({str(st_a)!r}).read_text(encoding='utf-8'))",
                "url = sys.argv[-1]",
                "if '/health/ready' in url:",
                "    sys.stdout.write('200')",
                "else:",
                "    active = st['env'].get('OLLAMA_HOST', '127.0.0.1:11434')",
                "    sys.stdout.write('200' if st['loaded'] and active in url else '503')",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "curl").chmod(0o755)

    for _ in range(2):
        r_ok = _run_installer_fn(
            tmp_path / "case_preserve_ok",
            home_a,
            "configure_ollama_resource_caps",
            extra_bin=bin_a,
        )
        assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    st_a_after = json.loads(st_a.read_text(encoding="utf-8"))
    assert st_a_after["bootout_count"] == 0
    assert st_a_after["bootstrap_count"] == 0
    assert st_a_after["pid"] == 21111
    assert st_a_after["env"]["OLLAMA_HOST"] == "127.0.0.1:11555"
    p_11555 = subprocess.run(
        [str(bin_a / "curl"), "http://127.0.0.1:11555/api/tags"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert p_11555.stdout == "200"
    doc_a = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_a.returncode == 0, doc_a.stdout + doc_a.stderr

    # --- (b) Actual cap update with live :11555 and plist :11434 refuses displacement ---
    plist_b_orig = _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
    ).read_bytes()
    st_a.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_a),
                "program": str(ollama_a),
                "pid": 21111,
                "env": {"OLLAMA_HOST": "127.0.0.1:11555", "OLLAMA_KEEP_ALIVE": "5m"},
                "bootout_count": 0,
                "bootstrap_count": 0,
            }
        ),
        encoding="utf-8",
    )
    r_disp = _run_installer_fn(
        tmp_path / "case_preserve_ok",
        home_a,
        "configure_ollama_resource_caps",
        extra_bin=bin_a,
    )
    assert r_disp.returncode != 0
    assert "preserving live service at http://127.0.0.1:11555/api/tags" in r_disp.stderr
    assert plist_a.read_bytes() == plist_b_orig
    st_b_after = json.loads(st_a.read_text(encoding="utf-8"))
    assert st_b_after["bootout_count"] == 0
    assert st_b_after["bootstrap_count"] == 0
    assert st_b_after["env"]["OLLAMA_HOST"] == "127.0.0.1:11555"
    p_11555_b = subprocess.run(
        [str(bin_a / "curl"), "http://127.0.0.1:11555/api/tags"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert p_11555_b.stdout == "200"
    doc_b = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_b.returncode != 0

    # --- (c) Actual cap update with both live & plist on :11555 preserves :11555 & succeeds ---
    _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11555",
            "OLLAMA_KEEP_ALIVE": "5m",
            "CUSTOM_KEEP": "yes",
        },
    )
    r_cap = _run_installer_fn(
        tmp_path / "case_preserve_ok",
        home_a,
        "configure_ollama_resource_caps",
        extra_bin=bin_a,
    )
    assert r_cap.returncode == 0, r_cap.stdout + r_cap.stderr
    st_c_after = json.loads(st_a.read_text(encoding="utf-8"))
    assert st_c_after["env"]["OLLAMA_HOST"] == "127.0.0.1:11555"
    assert st_c_after["env"]["OLLAMA_KEEP_ALIVE"] == "2m"
    assert st_c_after["env"]["CUSTOM_KEEP"] == "yes"
    doc_c = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_c.returncode == 0, doc_c.stdout + doc_c.stderr

    # --- (d) Different responder PID 99999 answering 200 cannot clear pending recovery while
    #     registered Ollama job PID 22222 is not listening; clears once PID 22222 owns listener ---
    home_d, bin_d, _ = _make_doctor_home(tmp_path / "case_other_pid")
    ollama_d = home_d / ".local" / "opt" / "ollama" / "ollama"
    ollama_d.parent.mkdir(parents=True)
    ollama_d.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_d.chmod(0o755)
    plist_d = _write_ollama_plist(
        home_d,
        ollama_d,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    marker_d = home_d / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json"
    marker_d.parent.mkdir(parents=True, exist_ok=True)
    marker_d.write_text(
        json.dumps(
            {
                "schema_version": "mac-sota.ollama-recovery-pending.v1",
                "label": "local.knowledge.ollama",
                "plist_path": str(plist_d),
                "program": str(ollama_d),
                "original_ready_url": "http://127.0.0.1:11434/api/tags",
                "target_ready_url": "http://127.0.0.1:11434/api/tags",
                "reason": "rollback_verification_failed",
            }
        ),
        encoding="utf-8",
    )
    st_d = tmp_path / "st_other_pid.json"
    st_d.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_d),
                "program": str(ollama_d),
                "pid": 22222,
                "env": {
                    "OLLAMA_HOST": "127.0.0.1:11434",
                    "OLLAMA_MAX_LOADED_MODELS": "1",
                    "OLLAMA_KEEP_ALIVE": "2m",
                    "OLLAMA_NUM_PARALLEL": "1",
                },
                "listeners": [[99999, "127.0.0.1:11434"]],
            }
        ),
        encoding="utf-8",
    )
    (bin_d / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"st = json.loads(pathlib.Path({str(st_d)!r}).read_text(encoding='utf-8'))",
                "print('  path = ' + st['path'])",
                "print('  program = ' + st['program'])",
                "print('  pid = ' + str(st['pid']))",
                "print('  environment = {')",
                "for k, v in sorted(st['env'].items()):",
                "    print(f'    {k} => {v}')",
                "print('  }')",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_d / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_d, st_d)
    (bin_d / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (bin_d / "curl").chmod(0o755)

    for _ in range(2):
        r_wrong = _run_installer_fn(
            tmp_path / "case_other_pid",
            home_d,
            "configure_ollama_resource_caps",
            extra_bin=bin_d,
        )
        assert r_wrong.returncode != 0
        assert marker_d.is_file()
    doc_d_fail = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_d), "PATH": f"{bin_d}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_d_fail.returncode != 0
    assert any(
        "unresolved rollback recovery state" in f for f in json.loads(doc_d_fail.stdout)["failures"]
    )

    # Once registered job PID 22222 actually owns the listener on :11434, recovery clears cleanly.
    d_state = json.loads(st_d.read_text(encoding="utf-8"))
    d_state["listeners"] = [[22222, "127.0.0.1:11434"]]
    st_d.write_text(json.dumps(d_state), encoding="utf-8")
    r_right = _run_installer_fn(
        tmp_path / "case_other_pid",
        home_d,
        "configure_ollama_resource_caps",
        extra_bin=bin_d,
    )
    assert r_right.returncode == 0, r_right.stdout + r_right.stderr
    assert not marker_d.exists()
    doc_d_ok = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_d), "PATH": f"{bin_d}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_d_ok.returncode == 0, doc_d_ok.stdout + doc_d_ok.stderr

    # --- (e) Real kernel listener-PID ownership check (no mock lsof, no mock curl) ---
    if shutil.which("curl") and (
        shutil.which("lsof") or Path("/usr/sbin/lsof").is_file() or shutil.which("ss")
    ):
        home_e = tmp_path / "case_real_socket" / "home"
        home_e.mkdir(parents=True)
        bin_e = tmp_path / "case_real_socket" / "bin"
        bin_e.mkdir()
        ollama_e = home_e / ".local" / "opt" / "ollama" / "ollama"
        ollama_e.parent.mkdir(parents=True)
        ollama_e.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        ollama_e.chmod(0o755)
        port_file = tmp_path / "case_real_socket" / "port.txt"
        srv_code = (
            "import http.server, pathlib, sys\n"
            "class H(http.server.BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')\n"
            "    def log_message(self, *a): pass\n"
            "s = http.server.HTTPServer(('127.0.0.1', 0), H)\n"
            "pathlib.Path(sys.argv[1]).write_text(str(s.server_address[1]), encoding='utf-8')\n"
            "s.serve_forever()\n"
        )
        srv_proc = subprocess.Popen([py_exe, "-c", srv_code, str(port_file)])
        idle_proc = subprocess.Popen([py_exe, "-c", "import time; time.sleep(30)"])
        try:
            for _ in range(50):
                if port_file.is_file() and port_file.read_text(encoding="utf-8").strip():
                    break
                subprocess.run([py_exe, "-c", "import time; time.sleep(0.05)"], check=True)
            real_port = int(port_file.read_text(encoding="utf-8").strip())
            plist_e = _write_ollama_plist(
                home_e,
                ollama_e,
                env_vars={
                    "OLLAMA_HOST": f"127.0.0.1:{real_port}",
                    "OLLAMA_MAX_LOADED_MODELS": "1",
                    "OLLAMA_KEEP_ALIVE": "2m",
                    "OLLAMA_NUM_PARALLEL": "1",
                },
            )
            marker_e = home_e / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json"
            marker_e.parent.mkdir(parents=True, exist_ok=True)
            marker_e.write_text(
                json.dumps(
                    {
                        "schema_version": "mac-sota.ollama-recovery-pending.v1",
                        "label": "local.knowledge.ollama",
                        "plist_path": str(plist_e),
                        "program": str(ollama_e),
                        "original_ready_url": f"http://127.0.0.1:{real_port}/api/tags",
                        "target_ready_url": f"http://127.0.0.1:{real_port}/api/tags",
                        "reason": "rollback_verification_failed",
                    }
                ),
                encoding="utf-8",
            )
            pid_file = tmp_path / "case_real_socket" / "reported_pid.txt"
            pid_file.write_text(str(idle_proc.pid), encoding="utf-8")
            (bin_e / "launchctl").write_text(
                "\n".join(
                    [
                        f"#!{py_exe}",
                        "import pathlib",
                        f"pid = pathlib.Path({str(pid_file)!r}).read_text().strip()",
                        f"print('  path = {plist_e}')",
                        f"print('  program = {ollama_e}')",
                        "print('  state = running')",
                        "print('  pid = ' + pid)",
                        "print('  environment = {')",
                        f"print('    OLLAMA_HOST => 127.0.0.1:{real_port}')",
                        "print('    OLLAMA_MAX_LOADED_MODELS => 1')",
                        "print('    OLLAMA_KEEP_ALIVE => 2m')",
                        "print('    OLLAMA_NUM_PARALLEL => 1')",
                        "print('  }')",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (bin_e / "launchctl").chmod(0o755)
            # Idle PID does not own the real socket -> must reject even though HTTP 200 answers.
            r_real_bad = _run_installer_fn(
                tmp_path / "case_real_socket",
                home_e,
                "configure_ollama_resource_caps",
                extra_bin=bin_e,
            )
            assert r_real_bad.returncode != 0
            assert marker_e.is_file()

            # Point launchctl at the real HTTPServer PID -> kernel lsof/ss confirms ownership -> 0.
            pid_file.write_text(str(srv_proc.pid), encoding="utf-8")
            r_real_ok = _run_installer_fn(
                tmp_path / "case_real_socket",
                home_e,
                "configure_ollama_resource_caps",
                extra_bin=bin_e,
            )
            assert r_real_ok.returncode == 0, r_real_ok.stdout + r_real_ok.stderr
            assert not marker_e.exists()
        finally:
            srv_proc.terminate()
            idle_proc.terminate()
            srv_proc.wait(timeout=5)
            idle_proc.wait(timeout=5)


def test_ollama_rollback_preserves_same_plist_concurrent_registration(tmp_path: Path) -> None:
    """Make rollback conditional on the registration this invocation actually acquired."""
    py_exe = sys.executable

    # --- (a) Same-plist race: Invocation 2 bootstraps & serves 200 while Invocation 1 fails ---
    home_a, bin_a, _ = _make_doctor_home(tmp_path / "case_same_plist")
    ollama_a = home_a / ".local" / "opt" / "ollama" / "ollama"
    ollama_a.parent.mkdir(parents=True)
    ollama_a.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_a.chmod(0o755)
    plist_a = _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_KEEP_ALIVE": "5m",
            "CUSTOM_KEEP": "intact",
        },
    )
    st_a = tmp_path / "st_same_plist.json"
    st_a.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_a),
                "program": str(ollama_a),
                "pid": 10000,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "inv2_raced": False,
                "inv2_killed": False,
            }
        ),
        encoding="utf-8",
    )
    (bin_a / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_a)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    if st['inv2_raced'] and st['loaded']:",
                "        st['inv2_killed'] = True",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    if not st['inv2_raced']:",
                "        doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "        st['inv2_raced'] = True",
                "        st['loaded'] = True",
                "        st['pid'] = 44444",
                "        st['path'] = sys.argv[3]",
                "        st['program'] = doc['ProgramArguments'][0]",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "        sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(5)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_a, st_a)
    (bin_a / "curl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"st = json.loads(pathlib.Path({str(st_a)!r}).read_text(encoding='utf-8'))",
                "url = sys.argv[-1]",
                "if '/health/ready' in url:",
                "    sys.stdout.write('200')",
                "else:",
                "    sys.stdout.write('200' if st['loaded'] else '503')",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "curl").chmod(0o755)

    r_inv1 = _run_installer_fn(
        tmp_path / "case_same_plist",
        home_a,
        "configure_ollama_resource_caps",
        extra_bin=bin_a,
    )
    assert r_inv1.returncode != 0
    st_a_after = json.loads(st_a.read_text(encoding="utf-8"))
    assert st_a_after["inv2_killed"] is False
    assert st_a_after["loaded"] is True
    assert st_a_after["pid"] == 44444
    assert not (home_a / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").exists()
    lookup_a = subprocess.run(
        [str(bin_a / "launchctl"), "print", "gui/501/local.knowledge.ollama"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert lookup_a.returncode == 0
    assert "pid = 44444" in lookup_a.stdout
    http_a = subprocess.run(
        [str(bin_a / "curl"), "http://127.0.0.1:11434/api/tags"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert http_a.stdout == "200"
    # Doctor and repeated installer run both succeed against surviving Invocation 2.
    doc_a = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_a.returncode == 0, doc_a.stdout + doc_a.stderr
    r_repeat = _run_installer_fn(
        tmp_path / "case_same_plist",
        home_a,
        "configure_ollama_resource_caps",
        extra_bin=bin_a,
    )
    assert r_repeat.returncode == 0, r_repeat.stdout + r_repeat.stderr
    assert json.loads(st_a.read_text(encoding="utf-8"))["pid"] == 44444

    # --- (b) Post-bootstrap same-plist takeover (PID 30001 -> 44444): rollback must not bootout ---
    home_b, bin_b, _ = _make_doctor_home(tmp_path / "case_pid_takeover")
    ollama_b = home_b / ".local" / "opt" / "ollama" / "ollama"
    ollama_b.parent.mkdir(parents=True)
    ollama_b.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_b.chmod(0o755)
    plist_b = _write_ollama_plist(
        home_b,
        ollama_b,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_b = tmp_path / "st_pid_takeover.json"
    st_b.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_b),
                "program": str(ollama_b),
                "pid": 10000,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "print_after_bs": 0,
                "inv2_killed": False,
            }
        ),
        encoding="utf-8",
    )
    (bin_b / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_b)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    if st['pid'] == 30001:",
                "        st['print_after_bs'] += 1",
                "        if st['print_after_bs'] >= 3:",
                "            st['pid'] = 44444",
                "        sp.write_text(json.dumps(st), encoding='utf-8')",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    if st['pid'] == 44444:",
                "        st['inv2_killed'] = True",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "    st['loaded'] = True",
                "    st['pid'] = 30001",
                "    st['path'] = sys.argv[3]",
                "    st['program'] = doc['ProgramArguments'][0]",
                "    st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_b / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_b, st_b)
    (bin_b / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (bin_b / "curl").chmod(0o755)

    r_takeover = _run_installer_fn(
        tmp_path / "case_pid_takeover",
        home_b,
        "configure_ollama_resource_caps",
        extra_bin=bin_b,
    )
    assert r_takeover.returncode != 0
    st_b_after = json.loads(st_b.read_text(encoding="utf-8"))
    assert st_b_after["inv2_killed"] is False
    assert st_b_after["loaded"] is True
    assert st_b_after["pid"] == 44444
    assert not (home_b / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").exists()

    # --- (c) Unready same-plist competitor preserved without bootout; marker stays visible ---
    home_c, bin_c, _ = _make_doctor_home(tmp_path / "case_same_unready")
    ollama_c = home_c / ".local" / "opt" / "ollama" / "ollama"
    ollama_c.parent.mkdir(parents=True)
    ollama_c.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_c.chmod(0o755)
    plist_c = _write_ollama_plist(
        home_c,
        ollama_c,
        env_vars={
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "2m",
            "OLLAMA_NUM_PARALLEL": "1",
        },
    )
    st_c = tmp_path / "st_same_unready.json"
    st_c.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_c),
                "program": str(ollama_c),
                "pid": 10000,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "inv2_raced": False,
                "inv2_killed": False,
                "listeners": [],
            }
        ),
        encoding="utf-8",
    )
    (bin_c / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_c)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  pid = ' + str(st['pid']))",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    if st['inv2_raced'] and st['loaded']:",
                "        st['inv2_killed'] = True",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    if not st['inv2_raced']:",
                "        doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "        st['inv2_raced'] = True",
                "        st['loaded'] = True",
                "        st['pid'] = 44445",
                "        st['path'] = sys.argv[3]",
                "        st['program'] = doc['ProgramArguments'][0]",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "        sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(5)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_c / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_c, st_c)
    (bin_c / "curl").write_text("#!/usr/bin/env bash\nprintf '503'\n", encoding="utf-8")
    (bin_c / "curl").chmod(0o755)

    r_unready = _run_installer_fn(
        tmp_path / "case_same_unready",
        home_c,
        "configure_ollama_resource_caps",
        extra_bin=bin_c,
    )
    assert r_unready.returncode != 0
    st_c_after = json.loads(st_c.read_text(encoding="utf-8"))
    assert st_c_after["inv2_killed"] is False
    assert st_c_after["loaded"] is True
    assert st_c_after["pid"] == 44445
    assert (home_c / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").is_file()
    doc_c = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_c), "PATH": f"{bin_c}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_c.returncode != 0
    assert any(
        "unresolved rollback recovery state" in f for f in json.loads(doc_c.stdout)["failures"]
    )


def test_ollama_overlapping_cooperating_installers_serialize_rollback_and_handoff(
    tmp_path: Path,
) -> None:
    """Serialize cooperating installers across rollback check/bootout boundary and SIGKILL."""
    py_exe = sys.executable

    # --- (a) Overlapping cooperating invocations across lines 1421-1423 boundary ---
    home_a, bin_a, _ = _make_doctor_home(tmp_path / "case_overlap")
    ollama_a = home_a / ".local" / "opt" / "ollama" / "ollama"
    ollama_a.parent.mkdir(parents=True)
    ollama_a.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_a.chmod(0o755)
    plist_a = _write_ollama_plist(
        home_a,
        ollama_a,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
    )
    st_a = tmp_path / "st_overlap.json"
    st_a.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_a),
                "program": str(ollama_a),
                "pid": 10000,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
                "inv1_bs_done": False,
                "inv2_pid": None,
                "inv2_killed": False,
                "print_after_inv1_bs": 0,
                "events": [],
            }
        ),
        encoding="utf-8",
    )
    gate_enter = tmp_path / "gate_enter"
    gate_release = tmp_path / "gate_release"
    (bin_a / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, os, pathlib, plistlib, sys, time",
                f"sp = pathlib.Path({str(st_a)!r})",
                f"ge = pathlib.Path({str(gate_enter)!r})",
                f"gr = pathlib.Path({str(gate_release)!r})",
                "who = os.environ.get('TEST_INV', 'inv1')",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    lines = [",
                "        'gui/501/local.knowledge.ollama = {',",
                "        '  path = ' + st['path'],",
                "        '  state = running',",
                "        '  program = ' + st['program'],",
                "        '  pid = ' + str(st['pid']),",
                "        '  environment = {',",
                "    ]",
                "    for k, v in sorted(st['env'].items()):",
                "        lines.append(f'    {k} => {v}')",
                "    lines.extend([",
                "        '  }',",
                "        '  resource coalition = {',",
                "        '    state = active',",
                "        '  }',",
                "        '}',",
                "    ])",
                "    out = '\\n'.join(lines) + '\\n'",
                "    if who == 'inv1' and st['inv1_bs_done']:",
                "        st['print_after_inv1_bs'] += 1",
                "        sp.write_text(json.dumps(st), encoding='utf-8')",
                "        if st['print_after_inv1_bs'] == 4:",
                "            sys.stdout.write(out)",
                "            sys.stdout.flush()",
                "            ge.write_text('at_rollback_check', encoding='utf-8')",
                "            while not gr.exists():",
                "                time.sleep(0.02)",
                "            sys.exit(0)",
                "    sys.stdout.write(out)",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['events'].append(f\"{who}:bootout:{st['pid']}\")",
                "    if (",
                "        who == 'inv1'",
                "        and st['inv2_pid']",
                "        and st['pid'] == st['inv2_pid']",
                "        and st['loaded']",
                "    ):",
                "        st['inv2_killed'] = True",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "    st['loaded'] = True",
                "    st['path'] = sys.argv[3]",
                "    st['program'] = doc['ProgramArguments'][0]",
                "    if who == 'inv1' and not st['inv1_bs_done']:",
                "        st['pid'] = 30001",
                "        st['inv1_bs_done'] = True",
                "        st['env'] = {'OLLAMA_HOST': '127.0.0.1:11434', 'OLLAMA_KEEP_ALIVE': '5m'}",
                "    elif who == 'inv1':",
                "        st['pid'] = 30002",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    else:",
                "        st['pid'] = 44444",
                "        st['inv2_pid'] = 44444",
                "        st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    st['events'].append(f\"{who}:bootstrap:{st['pid']}\")",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_a, st_a)
    (bin_a / "curl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, sys",
                f"st = json.loads(pathlib.Path({str(st_a)!r}).read_text(encoding='utf-8'))",
                "url = sys.argv[-1]",
                "if '/health/ready' in url:",
                "    sys.stdout.write('200')",
                "elif not st['loaded'] or st['pid'] == 30001:",
                "    sys.stdout.write('503')",
                "else:",
                "    sys.stdout.write('200')",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_a / "curl").chmod(0o755)

    source = INSTALLER.read_text(encoding="utf-8")
    harness = tmp_path / "run_overlap.sh"
    harness.write_text(
        source[: -len("main\n")]
        + "\nDRY_RUN=false\nWITH_LAUNCHD=true\n"
        + 'ROOT_DIR="${TEST_ROOT}"\nSCRIPT_DIR="${ROOT_DIR}/scripts"\n'
        + 'CORE_DIR="${ROOT_DIR}/core"\nLAUNCHD_DIR="${ROOT_DIR}/launchd"\n'
        + "configure_ollama_resource_caps\n",
        encoding="utf-8",
    )
    base_env = {
        "HOME": str(home_a),
        "TMPDIR": str(tmp_path),
        "TEST_ROOT": str(REPO_ROOT),
        "PATH": f"{bin_a}:/usr/bin:/bin",
        "PYTHON_BIN": py_exe,
        "OLLAMA_READY_RETRIES": "1",
        "OLLAMA_READY_INTERVAL": "0.01",
    }
    p1 = subprocess.Popen(
        [BASH_BIN, str(harness), "--dry-run"],
        env={**base_env, "TEST_INV": "inv1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(250):
        if gate_enter.exists():
            break
        time.sleep(0.02)
    assert gate_enter.exists(), "inv1 never reached rollback ownership-check boundary"

    p2 = subprocess.Popen(
        [BASH_BIN, str(harness), "--dry-run"],
        env={**base_env, "TEST_INV": "inv2"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(0.25)
    assert p2.poll() is None, "inv2 must wait on lock until inv1 hands off rollback ownership"
    gate_release.write_text("go", encoding="utf-8")
    _, p1_err = p1.communicate(timeout=15)
    p2_out, p2_err = p2.communicate(timeout=15)
    assert p1.returncode != 0, p1_err
    assert p2.returncode == 0, p2_out + p2_err

    st_after = json.loads(st_a.read_text(encoding="utf-8"))
    assert st_after["inv2_killed"] is False
    assert st_after["loaded"] is True
    assert st_after["pid"] == 44444
    assert st_after["events"] == [
        "inv1:bootout:10000",
        "inv1:bootstrap:30001",
        "inv1:bootout:30001",
        "inv1:bootstrap:30002",
        "inv2:bootout:30002",
        "inv2:bootstrap:44444",
    ]
    final_plist = plistlib.loads(plist_a.read_bytes())["EnvironmentVariables"]
    assert final_plist["OLLAMA_KEEP_ALIVE"] == "2m"
    assert not (home_a / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json").exists()

    # Surviving endpoint, doctor, and repeat install all pass cleanly with PID 44444 intact.
    p_http = subprocess.run(
        [str(bin_a / "curl"), "http://127.0.0.1:11434/api/tags"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert p_http.stdout == "200"
    doc_after = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env={"HOME": str(home_a), "PATH": f"{bin_a}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_after.returncode == 0, doc_after.stdout + doc_after.stderr
    reinst = subprocess.run(
        [BASH_BIN, str(harness), "--dry-run"],
        env={**base_env, "TEST_INV": "inv3"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert reinst.returncode == 0, reinst.stdout + reinst.stderr
    assert json.loads(st_a.read_text(encoding="utf-8"))["pid"] == 44444

    # --- (b) SIGKILL of lock holder releases flock cleanly with zero stale-lock deadlock ---
    home_k, bin_k, _ = _make_doctor_home(tmp_path / "case_sigkill")
    ollama_k = home_k / ".local" / "opt" / "ollama" / "ollama"
    ollama_k.parent.mkdir(parents=True)
    ollama_k.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_k.chmod(0o755)
    plist_k = _write_ollama_plist(
        home_k,
        ollama_k,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
    )
    st_k = tmp_path / "st_sigkill.json"
    st_k.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist_k),
                "program": str(ollama_k),
                "pid": 50001,
                "next_pid": 50002,
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
            }
        ),
        encoding="utf-8",
    )
    kill_gate = tmp_path / "kill_gate"
    (bin_k / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, os, pathlib, plistlib, sys, time",
                f"sp = pathlib.Path({str(st_k)!r})",
                f"kg = pathlib.Path({str(kill_gate)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if os.environ.get('TEST_INV') == 'victim' and not kg.exists():",
                "        kg.write_text('holding_lock', encoding='utf-8')",
                "        time.sleep(30)",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('  path = ' + st['path'])",
                "    print('  program = ' + st['program'])",
                "    print('  pid = ' + str(st['pid']))",
                "    print('  state = running')",
                "    print('  environment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'    {k} => {v}')",
                "    print('  }')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "    st['loaded'] = True",
                "    st['pid'] = st['next_pid']",
                "    st['next_pid'] += 1",
                "    st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bin_k / "launchctl").chmod(0o755)
    _write_mock_lsof(bin_k, st_k)
    (bin_k / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (bin_k / "curl").chmod(0o755)
    env_k = {**base_env, "HOME": str(home_k), "PATH": f"{bin_k}:/usr/bin:/bin"}
    p_victim = subprocess.Popen(
        [BASH_BIN, str(harness), "--dry-run"],
        env={**env_k, "TEST_INV": "victim"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(250):
        if kill_gate.exists():
            break
        time.sleep(0.02)
    assert kill_gate.exists()
    p_victim.kill()
    p_victim.wait(timeout=5)
    r_after_kill = subprocess.run(
        [BASH_BIN, str(harness), "--dry-run"],
        env={**env_k, "TEST_INV": "survivor", "OLLAMA_LOCK_TIMEOUT": "5"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_after_kill.returncode == 0, r_after_kill.stdout + r_after_kill.stderr

    # --- (c) Symlink lock file is refused fail-closed ---
    home_s = tmp_path / "case_symlink_lock" / "home"
    home_s.mkdir(parents=True)
    ollama_s = home_s / ".local" / "opt" / "ollama" / "ollama"
    ollama_s.parent.mkdir(parents=True)
    ollama_s.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama_s.chmod(0o755)
    plist_s = _write_ollama_plist(
        home_s,
        ollama_s,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
    )
    orig_s_bytes = plist_s.read_bytes()
    state_s = home_s / ".local" / "state" / "mac-sota"
    state_s.mkdir(parents=True)
    target_s = tmp_path / "outside_lock_target"
    target_s.write_text("do-not-touch\n", encoding="utf-8")
    (state_s / "local.knowledge.ollama.lock").symlink_to(target_s)
    r_sym = _run_installer_fn(
        tmp_path / "case_symlink_lock", home_s, "configure_ollama_resource_caps"
    )
    assert r_sym.returncode != 0
    assert "symlink" in r_sym.stderr
    assert plist_s.read_bytes() == orig_s_bytes


def test_ollama_darwin_launchctl_outer_state_ignores_nested_coalitions(tmp_path: Path) -> None:
    """Read outer launchd job state/fields independently of nested coalition/sub-blocks."""
    py_exe = sys.executable
    home, mock_bin, _ = _make_doctor_home(tmp_path / "case_darwin_blocks")
    ollama = home / ".local" / "opt" / "ollama" / "ollama"
    ollama.parent.mkdir(parents=True)
    ollama.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    ollama.chmod(0o755)
    plist = _write_ollama_plist(
        home,
        ollama,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
    )
    st_p = tmp_path / "st_darwin.json"
    st_p.write_text(
        json.dumps(
            {
                "loaded": True,
                "path": str(plist),
                "program": str(ollama),
                "pid": 60001,
                "next_pid": 60002,
                "outer_state": "running",
                "nested_order": "after",
                "env": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "5m"},
            }
        ),
        encoding="utf-8",
    )
    (mock_bin / "launchctl").write_text(
        "\n".join(
            [
                f"#!{py_exe}",
                "import json, pathlib, plistlib, sys",
                f"sp = pathlib.Path({str(st_p)!r})",
                "st = json.loads(sp.read_text(encoding='utf-8'))",
                "cmd = sys.argv[1] if len(sys.argv) > 1 else ''",
                "if cmd == 'print':",
                "    if not st['loaded']:",
                "        sys.exit(113)",
                "    print('gui/501/local.knowledge.ollama = {')",
                "    nested = [",
                "        '\\tresource coalition = {',",
                "        '\\t\\tID = 100',",
                "        '\\t\\tstate = active',",
                "        '\\t\\tpath = /nested/bogus.plist',",
                "        '\\t\\tprogram = /nested/bogus',",
                "        '\\t\\tpid = 99999',",
                "        '\\t\\tenvironment = {',",
                "        '\\t\\t\\tOLLAMA_KEEP_ALIVE => 99m',",
                "        '\\t\\t}',",
                "        '\\t}',",
                "        '\\tjetsam coalition = {',",
                "        '\\t\\tID = 101',",
                "        '\\t\\tstate = running',",
                "        '\\t}',",
                "    ]",
                "    if st['nested_order'] == 'before':",
                "        for ln in nested:",
                "            print(ln)",
                "    print('\\tpath = ' + st['path'])",
                "    print('\\tstate = ' + st['outer_state'])",
                "    print('\\tprogram = ' + st['program'])",
                "    print('\\tpid = ' + str(st['pid']))",
                "    print('\\tinherited environment = {')",
                "    print('\\t\\tOLLAMA_KEEP_ALIVE => 99m')",
                "    print('\\t}')",
                "    print('\\tdefault environment = {')",
                "    print('\\t\\tPATH => /usr/bin:/bin')",
                "    print('\\t}')",
                "    print('\\tenvironment = {')",
                "    for k, v in sorted(st['env'].items()):",
                "        print(f'\\t\\t{k} => {v}')",
                "    print('\\t}')",
                "    if st['nested_order'] == 'after':",
                "        for ln in nested:",
                "            print(ln)",
                "    print('}')",
                "    sys.exit(0)",
                "if cmd == 'bootout':",
                "    st['loaded'] = False",
                "    st['pid'] = None",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "if cmd == 'bootstrap':",
                "    doc = plistlib.loads(pathlib.Path(sys.argv[3]).read_bytes())",
                "    st['loaded'] = True",
                "    st['path'] = sys.argv[3]",
                "    st['program'] = doc['ProgramArguments'][0]",
                "    st['pid'] = st['next_pid']",
                "    st['next_pid'] += 1",
                "    st['env'] = dict(doc.get('EnvironmentVariables', {}))",
                "    sp.write_text(json.dumps(st), encoding='utf-8')",
                "    sys.exit(0)",
                "sys.exit(0)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)
    _write_mock_lsof(mock_bin, st_p)
    (mock_bin / "curl").write_text("#!/usr/bin/env bash\nprintf '200'\n", encoding="utf-8")
    (mock_bin / "curl").chmod(0o755)
    doc_env = {"HOME": str(home), "PATH": f"{mock_bin}:/usr/bin:/bin"}

    # --- (a) Healthy outer state=running with nested coalition state=active: 0/0/0/0 ---
    r_i1 = _run_installer_fn(
        tmp_path / "case_darwin_blocks",
        home,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin,
    )
    d1 = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=doc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    r_i2 = _run_installer_fn(
        tmp_path / "case_darwin_blocks",
        home,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin,
    )
    d2 = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=doc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (r_i1.returncode, d1.returncode, r_i2.returncode, d2.returncode) == (0, 0, 0, 0), (
        r_i1.stderr,
        d1.stdout,
        r_i2.stderr,
        d2.stdout,
    )

    # --- (b) Reordered nested blocks placed BEFORE outer fields: still 0/0 ---
    st_data = json.loads(st_p.read_text(encoding="utf-8"))
    st_data["nested_order"] = "before"
    st_p.write_text(json.dumps(st_data), encoding="utf-8")
    r_reord = _run_installer_fn(
        tmp_path / "case_darwin_blocks",
        home,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin,
    )
    d_reord = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=doc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (r_reord.returncode, d_reord.returncode) == (0, 0), (r_reord.stderr, d_reord.stdout)

    # --- (c) Genuinely non-running outer job (state=waiting) rejected even when nested=running ---
    st_data["outer_state"] = "waiting"
    st_data["env"]["OLLAMA_KEEP_ALIVE"] = "5m"
    st_p.write_text(json.dumps(st_data), encoding="utf-8")
    r_wait = _run_installer_fn(
        tmp_path / "case_darwin_blocks",
        home,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin,
    )
    d_wait = subprocess.run(
        [BASH_BIN, str(DOCTOR), "--json"],
        env=doc_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_wait.returncode != 0
    assert d_wait.returncode != 0
    assert any("outer_state=waiting!=running" in f for f in json.loads(d_wait.stdout)["failures"])
    # Recovery marker written on failed reload stays uncleared while outer state != running.
    marker = home / ".local" / "state" / "mac-sota" / "ollama-recovery-pending.json"
    assert marker.is_file()
    r_wait_repeat = _run_installer_fn(
        tmp_path / "case_darwin_blocks",
        home,
        "configure_ollama_resource_caps",
        extra_bin=mock_bin,
    )
    assert r_wait_repeat.returncode != 0
    assert marker.is_file()
