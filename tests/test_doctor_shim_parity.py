"""Parity tests for doctor-mac-foundation.sh retired shim & excluded harness checks.

Verifies alignment with agy-sota-convergence scripts/audit_ecosystem_hygiene.py
(RETIRED_SHIM_NAMES including rtk, EXCLUDED_HARNESS_BINS, SHIM_EXEC_SUFFIXES,
directory skipping, and dangling symlink detection).
Per ADR-0004 (2026-12-14 Owner Directive), API-key-only loopback omniroute-direct is
admitted on demand while retired org.omniroute.local.plist remains banned.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCTOR_SCRIPT = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
UPSTREAM_RETIRED_SHIMS = ("qmd", "omc", "omx", "muse", "dsh", "rtk")
MAC_EXTENSION_RETIRED_SHIMS: tuple[str, ...] = ()
ALL_RETIRED_SHIMS = (*UPSTREAM_RETIRED_SHIMS, *MAC_EXTENSION_RETIRED_SHIMS)


def _make_clean_home(tmp_path: Path) -> tuple[Path, Path]:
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
        cli_body = (
            'if [ "${1:-}" = --version ]; then echo 1.5.30; fi\n' if cli_name == "agy" else ""
        )
        cli_path.write_text(f"#!/usr/bin/env bash\n{cli_body}exit 0\n", encoding="utf-8")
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
    return fake_home, mock_bin


def _run_doctor_json(
    fake_home: Path,
    mock_bin: Path,
    *,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    env = {
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:/usr/bin:/bin",
    }
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    data: dict[str, Any] = json.loads(proc.stdout)
    return proc.returncode, data


def test_doctor_shim_parity_clean_home_passes(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Unexpected failure: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["warn_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize("shim_name", ALL_RETIRED_SHIMS)
@pytest.mark.parametrize(
    "rel_dir",
    [
        ".local/npm-global/bin",
        ".local/bin",
        ".local/share/mise/shims",
    ],
)
def test_doctor_flags_retired_shims_across_all_bin_dirs(
    tmp_path: Path, rel_dir: str, shim_name: str
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    target = fake_home / rel_dir / shim_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0
    assert data["verdict"] == "FAIL"
    assert f"Retired global shim present: {shim_name}" in data["failures"]


@pytest.mark.parametrize(
    ("address", "failure"),
    [("*:20128", "Non-loopback listener"), ("127.0.0.1:4002", "MAC_BROKER_PORTS=0 violated")],
)
def test_doctor_rejects_exposed_gateway_and_broker(
    tmp_path: Path, address: str, failure: str
) -> None:
    home, mock_bin = _make_clean_home(tmp_path)
    lsof_mock = mock_bin / "lsof"
    lsof_mock.write_text(
        f"#!/bin/sh\necho 'fixture TCP {address} (LISTEN)'\n",
        encoding="utf-8",
    )
    lsof_mock.chmod(0o755)
    rc, data = _run_doctor_json(home, mock_bin)
    assert rc != 0
    assert any(failure in msg for msg in data["failures"])


def test_doctor_flags_retired_omniroute_plist_and_allows_bifrost(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    (fake_home / ".local" / "share" / "mise" / "shims").mkdir(parents=True, exist_ok=True)
    (fake_home / ".local" / "share" / "mise" / "shims" / "bifrost").write_text(
        "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"
    )
    (fake_home / ".local" / "share" / "mise" / "shims" / "omniroute").write_text(
        "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"
    )
    la_dir = fake_home / "Library" / "LaunchAgents"
    la_dir.mkdir(parents=True, exist_ok=True)
    (la_dir / "org.bifrost.local.plist").write_text("<plist/>", encoding="utf-8")

    rc_ok, data_ok = _run_doctor_json(fake_home, mock_bin)
    assert rc_ok == 0, f"Approved bifrost/on-demand omniroute shim or plist failed: {data_ok}"
    assert data_ok["verdict"] == "PASS"

    # Legacy npm-omniroute/3.8.54 store must fail closed (matching install-mac-foundation.sh),
    # while keeping the on-demand API-key-only shim allowed once legacy 3.8.54 is absent.
    store = fake_home / ".local" / "share" / "mise" / "installs" / "npm-omniroute" / "3.8.54"
    store.mkdir(parents=True)
    rc_store, data_store = _run_doctor_json(fake_home, mock_bin)
    assert rc_store != 0
    assert data_store["verdict"] == "FAIL"
    assert any(
        "Retired legacy OmniRoute 3.8.54 store present" in msg for msg in data_store["failures"]
    )
    store.rmdir()
    store.symlink_to(tmp_path / "missing-omniroute-3.8.54")
    rc_store_link, data_store_link = _run_doctor_json(fake_home, mock_bin)
    assert rc_store_link != 0
    assert any(
        "Retired legacy OmniRoute 3.8.54 store present" in msg
        for msg in data_store_link["failures"]
    )
    store.unlink()

    omni_plist = la_dir / "org.omniroute.local.plist"
    omni_plist.write_text("<plist/>", encoding="utf-8")
    rc_bad, data_bad = _run_doctor_json(fake_home, mock_bin)
    assert rc_bad != 0
    assert data_bad["verdict"] == "FAIL"
    assert any("Retired OmniRoute LaunchAgent present" in msg for msg in data_bad["failures"])

    # Dangling symlink to retired org.omniroute.local.plist must also fail closed.
    omni_plist.unlink()
    omni_plist.symlink_to(tmp_path / "missing-omniroute.plist")
    rc_link, data_link = _run_doctor_json(fake_home, mock_bin)
    assert rc_link != 0
    assert data_link["verdict"] == "FAIL"
    assert any("Retired OmniRoute LaunchAgent present" in msg for msg in data_link["failures"])


def test_doctor_accepts_kept_omp_and_hermes_baselines(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    (mock_bin / "omp").write_text(
        '#!/usr/bin/env bash\nif [ "${1:-}" = --version ]; then echo "omp/19.6.0"; fi\nexit 0\n',
        encoding="utf-8",
    )
    (mock_bin / "omp").chmod(0o755)
    (mock_bin / "hermes").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = --version ]; then echo "Hermes Agent v1.0.0 (2026.9.24)"; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "hermes").chmod(0o755)

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Kept 7-runtime binaries omp/hermes failed doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["warn_count"] == 0


def test_doctor_handles_gemini_skills_symlink_parity_and_domain_bleed(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    # 1. Domain-neutral skill in ~/.agents/skills + ~/.gemini/skills symlink -> PASS with 0 warnings
    (fake_home / ".agents" / "skills" / "impeccable").mkdir(parents=True)
    gemini_skills = fake_home / ".gemini" / "skills"
    gemini_skills.symlink_to(fake_home / ".agents" / "skills")
    rc_ok, data_ok = _run_doctor_json(fake_home, mock_bin)
    assert rc_ok == 0, f"Canonical ~/.gemini/skills symlink failed: {data_ok}"
    assert data_ok["verdict"] == "PASS"
    assert data_ok["fail_count"] == 0
    assert data_ok["warn_count"] == 0

    # 2. Domain bleed skill under ~/.agents/skills fails closed
    bleed_dir = fake_home / ".agents" / "skills" / "alpaca-trader"
    bleed_dir.mkdir()
    rc_bleed, data_bleed = _run_doctor_json(fake_home, mock_bin)
    assert rc_bleed != 0
    assert data_bleed["verdict"] == "FAIL"
    assert any(
        "Global domain bleed detected in ~/.gemini/skills" in f for f in data_bleed["failures"]
    )
    bleed_dir.rmdir()

    # 3. Non-symlink non-empty ~/.gemini/skills shadowing directory still emits WARN
    gemini_skills.unlink()
    (gemini_skills / "shadow-skill").mkdir(parents=True)
    rc_warn, data_warn = _run_doctor_json(fake_home, mock_bin)
    assert rc_warn == 0
    assert data_warn["verdict"] == "PASS"
    assert any("shadows ~/.agents/skills" in w for w in data_warn["warnings"])


@pytest.mark.parametrize(
    ("rel_path", "expected_failure"),
    [
        (".local/bin/qmd.sh", "Retired global shim present: qmd"),
        (".local/npm-global/bin/omc.ps1", "Retired global shim present: omc"),
        (".local/share/mise/shims/OMX.BAT", "Retired global shim present: omx"),
        (".local/bin/rtk.sh", "Retired global shim present: rtk"),
        (".local/share/mise/shims/RTK.CMD", "Retired global shim present: rtk"),
    ],
)
def test_doctor_flags_dangling_symlinks_and_exec_suffixes(
    tmp_path: Path, rel_path: str, expected_failure: str
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    link = fake_home / rel_path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "does-not-exist-target")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0
    assert data["verdict"] == "FAIL"
    assert expected_failure in data["failures"]


def test_doctor_ignores_real_directories_and_dir_symlinks(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    # Real directory matching excluded harness / retired shim names must NOT false-positive.
    (fake_home / ".local" / "npm-global" / "bin" / "omp").mkdir(parents=True)
    (fake_home / ".local" / "npm-global" / "bin" / "qmd").mkdir(parents=True)
    (fake_home / ".local" / "bin" / "omc.sh").mkdir(parents=True)
    (fake_home / ".local" / "bin" / "rtk").mkdir(parents=True)

    # Symlink to an existing directory matches Path.is_dir() == True in audit_ecosystem_hygiene.
    real_dir = tmp_path / "real_dir_target"
    real_dir.mkdir()
    (fake_home / ".local" / "bin" / "omp").symlink_to(real_dir)

    # Non-executable suffixes must also be ignored, matching SHIM_EXEC_SUFFIXES.
    (fake_home / ".local" / "bin" / "omp.txt").write_text("notes\n", encoding="utf-8")
    (fake_home / ".local" / "npm-global" / "bin" / "qmd.sh.bak").write_text(
        "backup\n", encoding="utf-8"
    )

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Unexpected directory/non-exec false positive: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize("rel_dir", [".local/npm-global/bin", ".local/bin"])
def test_doctor_fails_closed_on_unreadable_scan_dir(tmp_path: Path, rel_dir: str) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses chmod 000 permission checks")
    fake_home, mock_bin = _make_clean_home(tmp_path)
    scan_dir = fake_home / rel_dir
    scan_dir.mkdir(parents=True, exist_ok=True)
    (scan_dir / "qmd").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    scan_dir.chmod(0o000)
    try:
        rc, data = _run_doctor_json(fake_home, mock_bin)
    finally:
        scan_dir.chmod(0o700)

    assert rc != 0, f"Unreadable scan dir unexpectedly passed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "Unreadable shim scan directory" in msg and str(scan_dir) in msg for msg in data["failures"]
    ), f"Missing unreadable-dir failure in {data['failures']}"


def test_doctor_flags_unicode_casefold_retired_shim(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    # U+017F LATIN SMALL LETTER LONG S casefolds to 's' -> 'muſe.sh' matches retired 'muse'.
    target = fake_home / ".local" / "npm-global" / "bin" / "mu\u017fe.sh"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"Unicode casefold retired shim unexpectedly passed: {data}"
    assert data["verdict"] == "FAIL"
    assert "Retired global shim present: muse" in data["failures"]


def test_doctor_preserves_trailing_newline_filenames_without_false_positive(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    for rel_dir, fname in (
        (".local/bin", "OMP\n"),
        (".local/npm-global/bin", "OMP\n"),
        (".local/npm-global/bin", "omp.sh\n"),
    ):
        target = fake_home / rel_dir / fname
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Trailing-newline filename falsely triggered doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize(
    "rel_dir",
    [
        ".local/share/mise/shims",
        ".local/bin",
        ".local/npm-global/bin",
        ".bun/bin",
    ],
)
def test_doctor_skips_scan_dir_symlink_resolving_into_upstream(
    tmp_path: Path, rel_dir: str
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    upstream_bin = tmp_path / "upstream" / "vendor-bin"
    upstream_bin.mkdir(parents=True)
    for name in ("qmd", "omp", "omc.sh"):
        f = upstream_bin / name
        f.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        f.chmod(0o755)

    scan_link = fake_home / rel_dir
    if rel_dir == ".local/share/mise/shims" and scan_link.is_dir():
        # Preserve the pinned codebase-memory-mcp shim inside upstream_bin before symlinking.
        shutil.copy2(scan_link / "codebase-memory-mcp", upstream_bin / "codebase-memory-mcp")
        shutil.rmtree(scan_link)
    scan_link.parent.mkdir(parents=True, exist_ok=True)
    scan_link.symlink_to(upstream_bin)

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Scan dir symlink resolving inside upstream/ was falsely flagged: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["failures"] == []


def test_doctor_still_flags_scan_dir_symlink_outside_forbidden_boundaries(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    custom_bin = tmp_path / "custom-user-bin"
    custom_bin.mkdir(parents=True)
    for name in ("qmd", "omp"):
        f = custom_bin / name
        f.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        f.chmod(0o755)

    scan_link = fake_home / ".local" / "bin"
    scan_link.parent.mkdir(parents=True, exist_ok=True)
    scan_link.symlink_to(custom_bin)

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0
    assert data["verdict"] == "FAIL"
    assert "Retired global shim present: qmd" in data["failures"]


def test_doctor_fails_closed_on_symlink_loop_scan_dir(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    loop_a = fake_home / ".local" / "bin"
    loop_b = fake_home / ".local" / "bin-loop-target"
    loop_a.parent.mkdir(parents=True, exist_ok=True)
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"Symlink loop scan dir unexpectedly passed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "Unreadable shim scan directory" in msg and str(loop_a) in msg for msg in data["failures"]
    ), f"Missing symlink-loop unreadable failure in {data['failures']}"


def test_doctor_rtk_retired_shim_upstream_parity_and_non_exec_handling(tmp_path: Path) -> None:
    doctor_src = DOCTOR_SCRIPT.read_text(encoding="utf-8")
    assert "agy-sota-convergence scripts/audit_ecosystem_hygiene.py" in doctor_src
    assert "rtk parity from Manifest v3.4.4" in doctor_src

    # Non-executable rtk.txt and a real rtk/ directory must NOT false-positive.
    fake_home, mock_bin = _make_clean_home(tmp_path)
    (fake_home / ".local" / "bin" / "rtk").mkdir(parents=True)
    (fake_home / ".local" / "bin" / "rtk.txt").write_text("notes\n", encoding="utf-8")
    rc_clean, data_clean = _run_doctor_json(fake_home, mock_bin)
    assert rc_clean == 0, f"Unexpected false positive on rtk dir/txt: {data_clean}"
    assert data_clean["verdict"] == "PASS"

    # Executable shim file ~/.local/npm-global/bin/rtk must be flagged.
    rtk_shim = fake_home / ".local" / "npm-global" / "bin" / "rtk"
    rtk_shim.parent.mkdir(parents=True, exist_ok=True)
    rtk_shim.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    rtk_shim.chmod(0o755)
    rc_fail, data_fail = _run_doctor_json(fake_home, mock_bin)
    assert rc_fail != 0
    assert data_fail["verdict"] == "FAIL"
    assert "Retired global shim present: rtk" in data_fail["failures"]


def test_doctor_checks_practice_version_and_commit_independently(tmp_path: Path) -> None:
    import hashlib

    fake_home, mock_bin = _make_clean_home(tmp_path)
    practice = fake_home / ".gemini/config/plugins/agy-sota-practice"
    practice.mkdir()
    manifest = practice / "plugin.json"
    stamp = fake_home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    stamp.parent.mkdir(parents=True)
    # Settled AGY governance main is c5e42eff1700218289c45608fe2b23f378f56806 (PR #99);
    # unchanged agy-sota-practice v3.4.0 plugin-stamp stays pinned at signed AGY PR #91 (afc5f844).
    version = "3.4.0"
    sha = "afae1dd418af1ddb517aa5fc8e32f2c8f33d0a77"  # unchanged plugin-stamp commit (AGY PR #91)
    manifest.write_text(json.dumps({"version": version}) + "\n", encoding="utf-8")
    stamp.write_text(sha + "\n", encoding="utf-8")

    # 1. Real doctor must reject an incomplete plugin directory containing only plugin.json.
    rc_incomplete, data_incomplete = _run_doctor_json(fake_home, mock_bin)
    assert rc_incomplete != 0
    assert any("dispatch_route.py drift" in msg for msg in data_incomplete["failures"])
    assert any("raw plugin tree drift" in msg for msg in data_incomplete["failures"])

    # 2. Populate complete synthetic fixture and mirror doctor + installer pins for hermetic CI.
    route_file = practice / "skills/cross-session-handoff/scripts/dispatch_route.py"
    route_file.parent.mkdir(parents=True)
    route_bytes = b"#!/usr/bin/env python3\nMAC_ORCA_VERSION = '1.4.308'\n"
    route_file.write_bytes(route_bytes)
    route_file.chmod(0o644)
    exec_script = practice / "scripts/pre_tool_fail_closed.py"
    exec_script.parent.mkdir(parents=True)
    exec_script.write_bytes(b"#!/usr/bin/env python3\nprint('ok')\n")
    exec_script.chmod(0o755)

    def _raw_tree_sha(root: Path) -> str:
        def _walk(cur: Path) -> bytes:
            entries: list[tuple[bytes, bytes]] = []
            for child in cur.iterdir():
                name_b = os.fsencode(child.name)
                if child.is_dir():
                    entries.append((name_b + b"/", b"40000 " + name_b + b"\0" + _walk(child)))
                else:
                    data = child.read_bytes()
                    mode = b"100755" if (child.lstat().st_mode & 0o100) else b"100644"
                    blob = hashlib.sha1(
                        f"blob {len(data)}\0".encode("ascii") + data, usedforsecurity=False
                    ).digest()
                    entries.append((name_b, mode + b" " + name_b + b"\0" + blob))
            entries.sort(key=lambda item: item[0])
            body = b"".join(raw for _, raw in entries)
            return hashlib.sha1(
                f"tree {len(body)}\0".encode("ascii") + body, usedforsecurity=False
            ).digest()

        return _walk(root).hex()

    fixture_route_sha = hashlib.sha256(route_bytes).hexdigest()
    fixture_tree_sha = _raw_tree_sha(practice)
    mirror_repo = tmp_path / "mirror_doctor_repo"
    (mirror_repo / "scripts").mkdir(parents=True)
    if (REPO_ROOT / ".venv").exists():
        (mirror_repo / ".venv").symlink_to(REPO_ROOT / ".venv")
    mirror_doctor = mirror_repo / "scripts" / "doctor-mac-foundation.sh"
    shutil.copy2(DOCTOR_SCRIPT, mirror_doctor)
    installer_patched = (REPO_ROOT / "scripts" / "install-mac-foundation.sh").read_text(
        encoding="utf-8"
    )
    installer_patched = re.sub(
        r'readonly AGY_PRACTICE_TREE_SHA="[0-9a-f]{40}"',
        f'readonly AGY_PRACTICE_TREE_SHA="{fixture_tree_sha}"',
        installer_patched,
        count=1,
    )
    installer_patched = re.sub(
        r'readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="[0-9a-f]{64}"',
        f'readonly AGY_PRACTICE_DISPATCH_ROUTE_SHA256="{fixture_route_sha}"',
        installer_patched,
        count=1,
    )
    (mirror_repo / "scripts" / "install-mac-foundation.sh").write_text(
        installer_patched, encoding="utf-8"
    )

    def _run_mirrored() -> tuple[int, dict[str, Any]]:
        proc = subprocess.run(
            [BASH_BIN, str(mirror_doctor), "--json"],
            env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    stamp.unlink()
    for old in (
        None,
        "1086d874832ae0d7b17b71b50d74ae2e2c69aad4\n",
        "0a489e8763749a6ef4d0338f1000a96bb94e4362\n",
        "473ddb579eca4b18e92103dac71952992c6ffb4a\n",
        "82ed236a0786de4eb0bf9238a1efcc890348f693\n",
        "5bd255a1fb5b191a13d17d03d6ec5b167bf155a7\n",
        "3598c20d8b8eaa769de737157c81063d2c5e3da6\n",
        "9b895a8799940a0ffe66b3fe284e823c9a7314f7\n",
        "4ab89fe2015d67833d95c985518345d9e9fda45f\n",
        "31fdce49f1c84b53644205316ece7d3830c46435\n",
        "ea915833d272dec691087c164e508c207254de82\n",
        "8ce3d075555d8f29468c480f92ec3db43f25be41\n",
        "1d8dbadeba008bec603a6ee244add8c26f18550c\n",
        "87682c731d921418d56fd26de33b0dd831f4ff3c\n",
        "59429318b4c25bfceaf207813e190bbcc921b08a\n",
        "c1a18e7c876a37e34ef5f5e8e4b68a7d6af2edec\n",
        "ae9b69a58ef6e3f80e87558934684551986d4885\n",
        "3f22f5af97b69112441ba1f5a3ddaa40bcdba561\n",
        "6a785bfd982eaf61a1908ca0a19ec1de7149415b\n",
        "842e961fea7d2dcb97b1e608e450380eed174ff3\n",
        "1b1c88fc90fb3af69f8089ca76a41b8546f3839f\n",
        "d367e1cab8f90563957e62be1bf633452fe106b0\n",  # Historical: superseded PR #80 stamp
        "53cc7414ac2a1e357ca4ef76d15e99bddde9c608\n",  # Historical: superseded PR #85 stamp
        sha + "\nextra\n",
    ):
        if old is not None:
            stamp.write_text(old, encoding="utf-8")
        rc, data = _run_mirrored()
        assert rc != 0
        assert any("practice commit stamp" in message for message in data["failures"])
    stamp.write_text(sha + "\n", encoding="utf-8")
    rc_ok, data_ok = _run_mirrored()
    assert rc_ok == 0, f"Unexpected failure on clean fixture: {data_ok}"
    manifest.write_text(json.dumps({"version": "3.3.13"}) + "\n", encoding="utf-8")
    rc, data = _run_mirrored()
    assert rc != 0
    assert any("practice version" in message for message in data["failures"])
    assert any("raw plugin tree drift" in message for message in data["failures"])
    # Missing plugin directory with existing stamp distinguishes missing dir from stamp mismatch.
    shutil.rmtree(practice)
    rc_missing_dir, data_missing_dir = _run_mirrored()
    assert rc_missing_dir != 0
    assert any("plugin directory missing or symlinked" in m for m in data_missing_dir["failures"])
    assert not any("practice commit stamp" in m for m in data_missing_dir["failures"])


def test_agy_cli_pin_parity_and_mismatch_warning(tmp_path: Path) -> None:
    version = "1.5.30"
    for name in (
        "README.md",
        "UPSTREAM.md",
        "UPSTREAM_MAP.toml",
        "scripts/doctor-mac-foundation.sh",
    ):
        assert version in (REPO_ROOT / name).read_text(encoding="utf-8")
    fake_home, mock_bin = _make_clean_home(tmp_path)
    (mock_bin / "agy").write_text("#!/bin/sh\necho 1.5.31\n", encoding="utf-8")
    (mock_bin / "agy").chmod(0o755)
    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert any("agy CLI" in message and version in message for message in data["warnings"])


def test_doctor_interactive_harness_baselines_pass_and_drift_warns_not_fails(
    tmp_path: Path,
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    matching_mocks = {
        "agy": "1.5.30",
        "codex": "codex-cli 0.177.3",
        "opencode": "opencode v2.5.1",
        "claude": "2.1.348 (Claude Code)",
        "orca": "1.4.308",
        "gemini": "0.72.0",
    }
    for bin_name, version_str in matching_mocks.items():
        cli_path = mock_bin / bin_name
        cli_path.write_text(
            "#!/usr/bin/env bash\n"
            f'if [ "${{1:-}}" = --version ]; then echo "{version_str}"; fi\n'
            "exit 0\n",
            encoding="utf-8",
        )
        cli_path.chmod(0o755)

    rc_match, data_match = _run_doctor_json(fake_home, mock_bin)
    assert rc_match == 0, f"Matching Mac harness baselines failed: {data_match}"
    assert data_match["verdict"] == "PASS"
    assert data_match["fail_count"] == 0
    assert data_match["warn_count"] == 0

    # Newer upstream-stable harness auto-updates must emit WARN, never fatal FAIL.
    (mock_bin / "orca").write_text(
        '#!/usr/bin/env bash\nif [ "${1:-}" = --version ]; then echo "1.4.309"; fi\nexit 0\n',
        encoding="utf-8",
    )
    (mock_bin / "orca").chmod(0o755)
    (mock_bin / "codex").write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = --version ]; then echo "codex-cli 0.178.0"; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (mock_bin / "codex").chmod(0o755)
    rc_drift, data_drift = _run_doctor_json(fake_home, mock_bin)
    assert rc_drift == 0, f"Harness version drift must WARN not FAIL: {data_drift}"
    assert data_drift["verdict"] == "PASS"
    assert data_drift["fail_count"] == 0
    assert data_drift["warn_count"] == 2
    assert any("orca CLI" in msg and "1.4.308" in msg for msg in data_drift["warnings"])
    assert any("codex CLI" in msg and "0.177.3" in msg for msg in data_drift["warnings"])


def test_doctor_agy_plugin_validate_prefix_warning_warns_while_errors_fail_closed(
    tmp_path: Path,
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    prefix_warn_payload = json.dumps(
        {
            "name": "sample-plugin",
            "findings": [
                {
                    "severity": "warning",
                    "file": "mcp_config.json",
                    "message": (
                        'server "rag-fetch": tools with names longer than 29 characters '
                        "won't load: their names start with "
                        '"mcp_sample-plugin_rag-fetch_" (35 characters), '
                        "and a tool name can have at most 64. Shorten the plugin or server name"
                    ),
                }
            ],
        }
    )
    agy_bin = mock_bin / "agy"
    agy_bin.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = --version ]; then echo 1.5.30; exit 0; fi\n'
        'if [ "${1:-}" = plugin ] && [ "${2:-}" = validate ]; then\n'
        "  cat <<'JSON_EOF'\n"
        f"{prefix_warn_payload}\n"
        "JSON_EOF\n"
        "  exit 1\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    agy_bin.chmod(0o755)

    rc_warn, data_warn = _run_doctor_json(fake_home, mock_bin)
    assert rc_warn == 0, f"Prefix-length-only warning must WARN not FAIL: {data_warn}"
    assert data_warn["verdict"] == "PASS"
    assert data_warn["fail_count"] == 0
    assert any(
        "MCP 64-char prefix-length warning" in msg and "sample-plugin" in msg
        for msg in data_warn["warnings"]
    )

    # Real error finding must still FAIL closed.
    err_payload = json.dumps(
        {
            "name": "sample-plugin",
            "findings": [
                {
                    "severity": "error",
                    "file": "plugin.json",
                    "message": "missing required field",
                }
            ],
        }
    )
    agy_bin.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = --version ]; then echo 1.5.30; exit 0; fi\n'
        'if [ "${1:-}" = plugin ] && [ "${2:-}" = validate ]; then\n'
        "  cat <<'JSON_EOF'\n"
        f"{err_payload}\n"
        "JSON_EOF\n"
        "  exit 1\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    agy_bin.chmod(0o755)
    rc_err, data_err = _run_doctor_json(fake_home, mock_bin)
    assert rc_err != 0
    assert data_err["verdict"] == "FAIL"
    assert any(
        "agy plugin validate --strict FAILED: sample-plugin" in m for m in data_err["failures"]
    )


_SYNTH_UNIX_HOME_PREFIX = "/" + "home" + "/peer-host/"


def test_doctor_claude_settings_exempts_protective_permissions_deny_only(tmp_path: Path) -> None:
    """Item 414: bleed-regex entries strictly inside top-level permissions.deny PASS."""
    fake_home, mock_bin = _make_clean_home(tmp_path)
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-fable-5-2",
                "permissions": {
                    "defaultMode": "auto",
                    "allow": ["Read(README.md)", "Bash(just check)"],
                    "deny": [
                        "Read(/mnt/z/**)",
                        "Edit(/mnt/z/**)",
                        f"Read({_SYNTH_UNIX_HOME_PREFIX}**)",
                        "Bash(*sota_data_root*)",
                        "Bash(*tier0_guard*)",
                    ],
                },
                "hooks": {"PreToolUse": [{"matcher": "Bash", "command": "true"}]},
                "enabledPlugins": {"domain-neutral@local": True},
                "env": {"MAC_SOTA_SAFE": "1"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc == 0, f"Protective permissions.deny entries falsely failed doctor: {data}"
    assert data["verdict"] == "PASS"
    assert data["fail_count"] == 0
    assert data["warn_count"] == 0
    assert data["failures"] == []


@pytest.mark.parametrize(
    ("case_id", "raw_json", "expected_fragment"),
    [
        (
            "permissions_allow",
            json.dumps(
                {
                    "fastMode": False,
                    "permissions": {
                        "deny": ["Read(/mnt/z/**)"],
                        "allow": ["Read(/mnt/z/data.json)"],
                    },
                }
            ),
            "permissions.allow[0]",
        ),
        (
            "hooks_section",
            json.dumps(
                {
                    "fastMode": False,
                    "hooks": {"PreToolUse": [{"command": f"cat {_SYNTH_UNIX_HOME_PREFIX}config"}]},
                }
            ),
            "hooks.PreToolUse[0].command",
        ),
        (
            "enabled_plugins_key",
            json.dumps(
                {
                    "fastMode": False,
                    "enabledPlugins": {"tier0_helper@local": True},
                }
            ),
            "key:enabledPlugins.tier0_helper@local",
        ),
        (
            "enabled_plugins_value",
            json.dumps(
                {
                    "fastMode": False,
                    "enabledPlugins": {"helper@local": "/mnt/z/plugin"},
                }
            ),
            "enabledPlugins.helper@local",
        ),
        (
            "env_value",
            json.dumps(
                {
                    "fastMode": False,
                    "env": {"REMOTE_DATA_DIR": f"{_SYNTH_UNIX_HOME_PREFIX}data"},
                }
            ),
            "env.REMOTE_DATA_DIR",
        ),
        (
            "env_key",
            json.dumps(
                {
                    "fastMode": False,
                    "env": {"SOTA_DATA_ROOT": "/opt/clean-fixture"},
                }
            ),
            "key:env.SOTA_DATA_ROOT",
        ),
        (
            "unknown_top_level_section",
            json.dumps(
                {
                    "fastMode": False,
                    "customSection": {"path": "/mnt/z/archive"},
                }
            ),
            "customSection.path",
        ),
        (
            "nested_non_root_permissions_deny",
            json.dumps(
                {
                    "fastMode": False,
                    "nested": {"permissions": {"deny": ["Read(/mnt/z/**)"]}},
                }
            ),
            "nested.permissions.deny[0]",
        ),
        (
            "non_list_permissions_deny",
            json.dumps(
                {
                    "fastMode": False,
                    "permissions": {"deny": "Read(/mnt/z/**)"},
                }
            ),
            "permissions.deny",
        ),
        (
            "non_string_item_in_permissions_deny",
            json.dumps(
                {
                    "fastMode": False,
                    "permissions": {"deny": [{"pattern": "/mnt/z/**"}]},
                }
            ),
            "permissions.deny[0].pattern",
        ),
        (
            "top_level_object_key",
            json.dumps(
                {
                    "fastMode": False,
                    "tier0_custom": {"enabled": False},
                }
            ),
            "key:tier0_custom",
        ),
        (
            "permissions_object_key",
            json.dumps(
                {
                    "fastMode": False,
                    "permissions": {"sota_data_root": ["clean"]},
                }
            ),
            "key:permissions.sota_data_root",
        ),
        (
            "json_unicode_escaped_bleed_in_env",
            '{"fastMode": false, "env": {"DIR": "\\u002fmnt\\u002fz\\u002fdata"}}',
            "env.DIR",
        ),
    ],
)
def test_doctor_claude_settings_fails_closed_on_bleed_outside_permissions_deny(
    tmp_path: Path, case_id: str, raw_json: str, expected_fragment: str
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path / case_id)
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(raw_json + "\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"Case {case_id} unexpectedly passed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "Global domain/host bleed detected in" in msg
        and str(claude_cfg) in msg
        and expected_fragment in msg
        for msg in data["failures"]
    ), f"Case {case_id} missing expected bleed failure ({expected_fragment}): {data['failures']}"

    proc_txt = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT)],
        env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_txt.returncode != 0
    assert "[PASS] Zero global trading/WSL2 bleed across Layer-A configs" not in proc_txt.stdout


@pytest.mark.parametrize(
    ("case_id", "raw_payload", "expected_err"),
    [
        ("malformed_json_no_bleed", "{not valid json", "ERR:JSONDecodeError"),
        (
            "malformed_json_with_bleed",
            '{"permissions": {"deny": ["/mnt/z/**"]',
            "ERR:JSONDecodeError",
        ),
        ("non_dict_list_clean", '["clean"]', "ERR:invalid_root_type"),
        ("non_dict_list_bleed", '["/mnt/z/foo"]', "ERR:invalid_root_type"),
        ("non_dict_string", '"clean"', "ERR:invalid_root_type"),
        (
            "duplicate_keys_smuggling",
            '{"fastMode": false, "env": {"DIR": "/mnt/z/foo"}, "env": {"DIR": "clean"}}',
            "ERR:ValueError",
        ),
    ],
)
def test_doctor_claude_settings_fails_closed_on_malformed_or_invalid_json(
    tmp_path: Path, case_id: str, raw_payload: str, expected_err: str
) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path / case_id)
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(raw_payload + "\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0, f"Malformed case {case_id} unexpectedly passed: {data}"
    assert data["verdict"] == "FAIL"
    assert any(
        "Unable to scan" in msg
        and str(claude_cfg) in msg
        and "domain/host bleed" in msg
        and expected_err in msg
        for msg in data["failures"]
    ), f"Malformed case {case_id} missing expected error ({expected_err}): {data['failures']}"

    proc_txt = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT)],
        env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_txt.returncode != 0
    assert "[PASS] Zero global trading/WSL2 bleed across Layer-A configs" not in proc_txt.stdout


@pytest.mark.parametrize(
    ("case_id", "outer_rel"),
    [
        ("neutral_synthetic_home", ("neutral-root", "work")),
        ("pattern_matching_unix_home", ("sim+", "home", "linux-ci-user")),
    ],
)
def test_doctor_portable_across_neutral_and_unix_home_matching_outer_paths(
    tmp_path: Path, case_id: str, outer_rel: tuple[str, ...]
) -> None:
    """PR #66 follow-up P2: doctor tests pass portably regardless of outer pytest temp root
    while preserving strict fail-closed /home/<name>/ bleed detection and permissions.deny."""
    root = tmp_path.joinpath(*outer_rel)
    root.mkdir(parents=True)
    fake_home, mock_bin = _make_clean_home(root)

    # 1. Clean home passes cleanly even when outer temp root matches /home/<name>/.
    rc_clean, data_clean = _run_doctor_json(fake_home, mock_bin)
    assert rc_clean == 0, f"{case_id} clean home failed: {data_clean}"
    assert data_clean["verdict"] == "PASS"
    assert data_clean["fail_count"] == 0
    assert data_clean["warn_count"] == 0

    # 2. Protective permissions.deny rule referencing /home/<name>/ passes in both roots.
    claude_cfg = fake_home / ".claude" / "settings.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-fable-5-2",
                "permissions": {"deny": [f"Read({_SYNTH_UNIX_HOME_PREFIX}**)"]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc_deny, data_deny = _run_doctor_json(fake_home, mock_bin)
    assert rc_deny == 0, f"{case_id} protective permissions.deny failed: {data_deny}"
    assert data_deny["verdict"] == "PASS"
    assert data_deny["fail_count"] == 0

    # 3. Real /home/<name>/ bleed outside permissions.deny still fails closed.
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-fable-5-2",
                "env": {"REMOTE_DATA_DIR": f"{_SYNTH_UNIX_HOME_PREFIX}data"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc_claude_bleed, data_claude_bleed = _run_doctor_json(fake_home, mock_bin)
    assert rc_claude_bleed != 0, f"{case_id} claude env bleed unexpectedly passed"
    assert any(
        "Global domain/host bleed detected in" in msg and "env.REMOTE_DATA_DIR" in msg
        for msg in data_claude_bleed["failures"]
    ), data_claude_bleed["failures"]

    # Restore clean claude settings and verify raw /home/<name>/ in mcp_config.json fails closed.
    claude_cfg.write_text(
        json.dumps({"fastMode": False, "model": "claude-fable-5-2"}) + "\n",
        encoding="utf-8",
    )
    mcp_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "codebase-memory-mcp": {
                        "command": "~/.local/share/mise/shims/codebase-memory-mcp",
                        "args": [f"{_SYNTH_UNIX_HOME_PREFIX}workspace"],
                    },
                    "xerj": {"command": "xerj"},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc_mcp_bleed, data_mcp_bleed = _run_doctor_json(fake_home, mock_bin)
    assert rc_mcp_bleed != 0, f"{case_id} mcp_config bleed unexpectedly passed"
    assert any(
        "Global domain/host bleed detected in" in msg and str(mcp_cfg) in msg
        for msg in data_mcp_bleed["failures"]
    ), data_mcp_bleed["failures"]


_PREFERRED_UTF8_LOCALES: tuple[str, ...] = (
    "C.UTF-8",
    "C.utf8",
    "en_US.UTF-8",
    "en_US.utf8",
    "UTF-8",
)
_UTF8_LOCALE_RE = re.compile(r"(?:^|\.)utf-?8(?:@.*)?$", re.IGNORECASE)


def _list_available_locales() -> list[str]:
    """Return locale names reported by `locale -a`, or [] if unavailable."""
    locale_bin = shutil.which("locale")
    if not locale_bin:
        return []
    proc = subprocess.run(
        [locale_bin, "-a"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _probe_utf8_locale(candidate: str) -> bool:
    """Return True iff both BASH_BIN and Python accept `candidate` as a clean UTF-8 locale."""
    probe_env = {
        "LC_ALL": candidate,
        "LANG": candidate,
        "PATH": "/usr/bin:/bin",
    }
    bash_proc = subprocess.run(
        [BASH_BIN, "-c", "exit 0"],
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if bash_proc.returncode != 0 or bash_proc.stderr.strip():
        return False

    py_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import locale, re, sys; "
                "locale.setlocale(locale.LC_ALL, sys.argv[1]); "
                "cs = locale.nl_langinfo(locale.CODESET) if hasattr(locale, 'nl_langinfo') "
                "else locale.getpreferredencoding(False); "
                "norm = re.sub(r'[^a-z0-9]', '', cs.lower()); "
                "sys.exit(0 if norm == 'utf8' else 1)"
            ),
            candidate,
        ],
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    return py_proc.returncode == 0 and not py_proc.stderr.strip()


def _select_utf8_locale(
    *,
    available_locales: Sequence[str] | None = None,
    probe_fn: Callable[[str], bool] | None = None,
) -> str | None:
    """Select a working UTF-8 locale on the executing host, or None if none exist."""
    avail = (
        list(_list_available_locales()) if available_locales is None else list(available_locales)
    )
    probe = _probe_utf8_locale if probe_fn is None else probe_fn

    by_lower: dict[str, str] = {}
    for entry in avail:
        stripped = entry.strip()
        if stripped and stripped.lower() not in by_lower:
            by_lower[stripped.lower()] = stripped

    candidates: list[str] = []
    seen_lower: set[str] = set()

    def _enqueue(name: str) -> None:
        key = name.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            candidates.append(name)

    for pref in _PREFERRED_UTF8_LOCALES:
        if pref.lower() in by_lower:
            _enqueue(by_lower[pref.lower()])

    for entry in avail:
        stripped = entry.strip()
        if stripped and _UTF8_LOCALE_RE.search(stripped):
            _enqueue(stripped)

    if not avail:
        for pref in _PREFERRED_UTF8_LOCALES:
            _enqueue(pref)

    for cand in candidates:
        if probe(cand):
            return cand
    return None


@functools.lru_cache(maxsize=1)
def _detect_host_utf8_locale() -> str | None:
    return _select_utf8_locale()


def test_select_utf8_locale_hermetic_matrix() -> None:
    """Locale selector handles C.UTF-8-only Linux containers, full hosts, and zero-UTF-8 hosts."""
    # Minimal Linux container with only C.UTF-8 (no en_US.UTF-8)
    assert (
        _select_utf8_locale(
            available_locales=["C", "POSIX", "C.UTF-8"],
            probe_fn=lambda loc: loc == "C.UTF-8",
        )
        == "C.UTF-8"
    )
    # Minimal Ubuntu/Debian container reporting lowercase C.utf8
    assert (
        _select_utf8_locale(
            available_locales=["C", "C.utf8", "POSIX"],
            probe_fn=lambda loc: loc == "C.utf8",
        )
        == "C.utf8"
    )
    # Host without C.UTF-8 falls back to en_US.UTF-8
    assert (
        _select_utf8_locale(
            available_locales=["C", "en_US.UTF-8", "de_DE.UTF-8"],
            probe_fn=lambda loc: loc in {"en_US.UTF-8", "de_DE.UTF-8"},
        )
        == "en_US.UTF-8"
    )
    # Host with only a non-preferred UTF-8 locale still exercises the real UTF-8 test
    assert (
        _select_utf8_locale(
            available_locales=["C", "POSIX", "de_DE.UTF-8"],
            probe_fn=lambda loc: loc == "de_DE.UTF-8",
        )
        == "de_DE.UTF-8"
    )
    # Broken preferred locale is skipped in favor of next working UTF-8 locale
    assert (
        _select_utf8_locale(
            available_locales=["C", "C.UTF-8", "en_US.UTF-8"],
            probe_fn=lambda loc: loc == "en_US.UTF-8",
        )
        == "en_US.UTF-8"
    )
    # Minimal container without `locale` binary probes preferred candidates directly
    assert (
        _select_utf8_locale(
            available_locales=[],
            probe_fn=lambda loc: loc == "C.UTF-8",
        )
        == "C.UTF-8"
    )
    # Host providing zero UTF-8 locales returns None (triggers diagnostic skip)
    assert (
        _select_utf8_locale(
            available_locales=["C", "POSIX", "en_US.ISO8859-1"],
            probe_fn=lambda _: True,
        )
        is None
    )
    assert (
        _select_utf8_locale(
            available_locales=["C", "C.UTF-8"],
            probe_fn=lambda _: False,
        )
        is None
    )


def test_doctor_listener_fixture_clean_independent_of_locale(tmp_path: Path) -> None:
    """Verify the lsof listener fixture behaves cleanly independent of locale, and document
    that stderr warnings on exit-1 (e.g. Bash setlocale on missing locale) fail closed."""
    fake_home, mock_bin = _make_clean_home(tmp_path / "clean")
    locales_to_check: list[str] = ["C"]
    host_utf8 = _detect_host_utf8_locale()
    if host_utf8 is not None:
        locales_to_check.append(host_utf8)

    for loc in locales_to_check:
        loc_env = {"LC_ALL": loc, "LANG": loc}
        lsof_proc = subprocess.run(
            [str(mock_bin / "lsof"), "-nP", "-iTCP", "-sTCP:LISTEN"],
            env={"HOME": str(fake_home), "PATH": f"{mock_bin}:/usr/bin:/bin", **loc_env},
            capture_output=True,
            text=True,
            check=False,
        )
        assert lsof_proc.returncode == 1, f"{loc}: unexpected lsof rc={lsof_proc.returncode}"
        assert lsof_proc.stdout == "", f"{loc}: unexpected lsof stdout={lsof_proc.stdout!r}"
        assert lsof_proc.stderr == "", f"{loc}: unexpected lsof stderr={lsof_proc.stderr!r}"

        rc, data = _run_doctor_json(fake_home, mock_bin, extra_env=loc_env)
        assert rc == 0, f"{loc}: clean listener fixture failed doctor: {data}"
        assert data["verdict"] == "PASS"
        assert data["fail_count"] == 0
        assert data["warn_count"] == 0
        assert not any("Listener probe failed" in m for m in data["failures"])

    # Controlled negative check: simulated GNU Bash setlocale stderr warning on exit-1 lsof
    # triggers doctor's fail-closed `probe_rc==1 && -n raw_listeners` guard.
    warn_home, warn_bin = _make_clean_home(tmp_path / "setlocale_warn")
    (warn_bin / "lsof").write_text(
        "#!/usr/bin/env bash\n"
        "printf 'bash: warning: setlocale: LC_ALL: cannot change locale (en_US.UTF-8)\\n' >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (warn_bin / "lsof").chmod(0o755)
    rc_warn, data_warn = _run_doctor_json(
        warn_home, warn_bin, extra_env={"LC_ALL": "C", "LANG": "C"}
    )
    assert rc_warn != 0
    assert data_warn["verdict"] == "FAIL"
    assert any("Listener probe failed (lsof exit=1)" in m for m in data_warn["failures"])


def test_doctor_utf8_parity_skips_only_when_host_has_zero_utf8_locales(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify UTF-8 parity test skips with a clear diagnostic ONLY when zero UTF-8 locales exist."""
    monkeypatch.setattr(sys.modules[__name__], "_detect_host_utf8_locale", lambda: None)
    with pytest.raises(pytest.skip.Exception, match="No working UTF-8 locale"):
        test_doctor_utf8_non_ascii_prefix_parity_between_bash_and_python(
            tmp_path, "non_ascii_latin_acute_prefix", "\u00e9", True
        )


@pytest.mark.parametrize(
    ("case_id", "prefix", "expect_bleed"),
    [
        ("non_ascii_latin_acute_prefix", "\u00e9", True),
        ("non_ascii_greek_alpha_prefix", "\u03b1", True),
        ("ascii_alnum_prefix", "a", False),
    ],
)
def test_doctor_utf8_non_ascii_prefix_parity_between_bash_and_python(
    tmp_path: Path, case_id: str, prefix: str, expect_bleed: bool
) -> None:
    """PR #66 follow-up: Bash LC_ALL=C grep and Python ASCII regex agree on UTF-8 prefixes."""
    utf8_locale = _detect_host_utf8_locale()
    if utf8_locale is None:
        pytest.skip(
            "No working UTF-8 locale available on executing host "
            "(probed locale -a and preferred UTF-8 candidates)"
        )
    utf8_env = {"LC_ALL": utf8_locale, "LANG": utf8_locale}
    token = f"{prefix}{_SYNTH_UNIX_HOME_PREFIX}data"

    # 1. Bash grep path via non-Claude Layer-A config (~/.codex/config.toml).
    bash_home, bash_bin = _make_clean_home(tmp_path / f"{case_id}_bash")
    codex_cfg = bash_home / ".codex" / "config.toml"
    codex_cfg.write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        f'note = "{token}"\n'
        "[features]\n"
        "fast_mode = false\n",
        encoding="utf-8",
    )
    rc_bash, data_bash = _run_doctor_json(bash_home, bash_bin, extra_env=utf8_env)
    assert not any("Listener probe failed" in m for m in data_bash["failures"]), data_bash
    bash_has_bleed = any(
        "Global domain/host bleed detected in" in msg and str(codex_cfg) in msg
        for msg in data_bash["failures"]
    )
    assert bash_has_bleed is expect_bleed, (
        f"{case_id} Bash grep bleed={bash_has_bleed}, expected={expect_bleed}: {data_bash}"
    )
    if expect_bleed:
        assert rc_bash != 0
    else:
        assert rc_bash == 0, data_bash

    # 2. Python JSON-aware path via ~/.claude/settings.json (must match Bash parity 1:1).
    py_home, py_bin = _make_clean_home(tmp_path / f"{case_id}_py")
    claude_cfg = py_home / ".claude" / "settings.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "fastMode": False,
                "model": "claude-fable-5-2",
                "env": {"UTF8_PATH": token},
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    rc_py, data_py = _run_doctor_json(py_home, py_bin, extra_env=utf8_env)
    assert not any("Listener probe failed" in m for m in data_py["failures"]), data_py
    py_has_bleed = any(
        "Global domain/host bleed detected in" in msg
        and str(claude_cfg) in msg
        and "env.UTF8_PATH" in msg
        for msg in data_py["failures"]
    )
    assert py_has_bleed is expect_bleed, (
        f"{case_id} Python bleed={py_has_bleed}, expected={expect_bleed}: {data_py}"
    )
    assert bash_has_bleed == py_has_bleed
    if expect_bleed:
        assert rc_py != 0
    else:
        assert rc_py == 0, data_py

    # 3. Same non-ASCII token inside protective permissions.deny must still PASS.
    if expect_bleed:
        claude_cfg.write_text(
            json.dumps(
                {
                    "fastMode": False,
                    "model": "claude-fable-5-2",
                    "permissions": {"deny": [f"Read({token})"]},
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        rc_deny, data_deny = _run_doctor_json(py_home, py_bin, extra_env=utf8_env)
        assert rc_deny == 0, f"{case_id} protective permissions.deny failed: {data_deny}"
        assert data_deny["verdict"] == "PASS"
