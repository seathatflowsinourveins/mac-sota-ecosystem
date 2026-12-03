"""Contract and isolation tests for persisted Mac foundation daemon resource caps.

Covers independent foundation caps on main (codebase-memory-mcp 0.12.1 index caps and
existing loopback local.knowledge.ollama LaunchAgent caps), leaving PR #36 Bifrost
and PR #37 Wave 4 branches untouched.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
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
        "TEST_ROOT": str(REPO_ROOT),
        "PATH": ":".join(path_parts),
        "PYTHON_BIN": sys.executable,
        "OLLAMA_READY_RETRIES": "2",
        "OLLAMA_READY_INTERVAL": "0.05",
    }
    return subprocess.run(
        [BASH_BIN, str(harness), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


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
        "printf 'codebase-memory-mcp 0.12.1\\n'\nexit 0\n",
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
                    "codebase-memory-mcp": {"command": str(cbm_shim)},
                    "xerj": {"command": str(mock_bin / "xerj")},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "config" / "plugins" / "sample-plugin").mkdir(parents=True)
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
        "  printf 'codebase-memory-mcp 0.12.1\\n'\n"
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
        'if [ "${1:-}" = "--version" ]; then printf "codebase-memory-mcp 0.12.1\\n"; exit 0; fi\n'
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
    live_mode = tmp_path / "live_mode.txt"
    live_mode.write_text("stale", encoding="utf-8")
    curl_code_file = tmp_path / "curl_code.txt"
    curl_code_file.write_text("200", encoding="utf-8")

    (mock_bin / "launchctl").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{launchctl_log}"\n'
        'if [ "${1:-}" = "print" ]; then\n'
        f'  mode="$(cat "{live_mode}")"\n'
        f'  printf "  path = {plist_path}\\n"\n'
        '  printf "  environment = {\\n"\n'
        '  if [ "${mode}" = "updated" ]; then\n'
        '    printf "    OLLAMA_MAX_LOADED_MODELS => 1\\n"\n'
        '    printf "    OLLAMA_KEEP_ALIVE => 2m\\n"\n'
        '    printf "    OLLAMA_NUM_PARALLEL => 1\\n"\n'
        "  fi\n"
        '  printf "  }\\n"\n'
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "bootstrap" ]; then\n'
        f'  printf "updated" > "{live_mode}"\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "launchctl").chmod(0o755)

    (mock_bin / "curl").write_text(
        f'#!/usr/bin/env bash\ncat "{curl_code_file}"\n',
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

    # Reload readiness failure restores the previous plist and re-bootstraps.
    _write_ollama_plist(
        home,
        ollama_bin,
        env_vars={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192"},
    )
    live_mode.write_text("stale", encoding="utf-8")
    curl_code_file.write_text("503", encoding="utf-8")
    r_rb = _run_installer_fn(tmp_path, home, "configure_ollama_resource_caps", extra_bin=mock_bin)
    assert r_rb.returncode != 0
    restored = plistlib.loads(plist_path.read_bytes())
    assert "OLLAMA_MAX_LOADED_MODELS" not in restored["EnvironmentVariables"]
    assert restored["EnvironmentVariables"]["OLLAMA_CONTEXT_LENGTH"] == "8192"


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
        "printf 'codebase-memory-mcp 0.12.1\\n'\nexit 0\n",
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
        "printf 'codebase-memory-mcp 0.12.1\\n'\nexit 0\n",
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
