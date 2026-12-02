"""Parity tests for doctor-mac-foundation.sh retired shim & excluded harness checks.

Verifies exact alignment with agy-sota-convergence scripts/audit_ecosystem_hygiene.py
(RETIRED_SHIM_NAMES, EXCLUDED_HARNESS_BINS, SHIM_EXEC_SUFFIXES, directory skipping,
and dangling symlink detection).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCTOR_SCRIPT = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
EXPECTED_OMP_FAILURE = "Excluded standalone peer harness present (see ADR-0004): omp"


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

    mcp_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True, exist_ok=True)
    mcp_cfg.write_text(
        json.dumps(
            {"mcpServers": {"codebase-memory-mcp": {"command": "c"}, "xerj": {"command": "x"}}}
        )
        + "\n",
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "config" / "plugins" / "sample-plugin").mkdir(parents=True)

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
        "codebase-memory-mcp",
        "xerj",
        "agy",
        "zensical",
        "skillevaluator",
    ):
        cli_path = mock_bin / cli_name
        cli_path.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        cli_path.chmod(0o755)
    return fake_home, mock_bin


def _run_doctor_json(fake_home: Path, mock_bin: Path) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT), "--json"],
        env={
            "HOME": str(fake_home),
            "PATH": f"{mock_bin}:/usr/bin:/bin",
        },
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


@pytest.mark.parametrize("shim_name", ["qmd", "omc", "omx", "muse", "dsh", "rtk"])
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


def test_doctor_flags_regular_file_npm_global_omp(tmp_path: Path) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    target = fake_home / ".local" / "npm-global" / "bin" / "omp"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    rc, data = _run_doctor_json(fake_home, mock_bin)
    assert rc != 0
    assert data["verdict"] == "FAIL"
    assert EXPECTED_OMP_FAILURE in data["failures"]


@pytest.mark.parametrize(
    ("rel_path", "expected_failure"),
    [
        (".local/bin/omp.sh", EXPECTED_OMP_FAILURE),
        (".local/npm-global/bin/omp", EXPECTED_OMP_FAILURE),
        (".local/npm-global/bin/omp.CMD", EXPECTED_OMP_FAILURE),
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
    assert EXPECTED_OMP_FAILURE in data["failures"]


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


@pytest.mark.parametrize("path_prefix", [":", ""])
def test_doctor_empty_path_component_resolves_cwd_for_omp(tmp_path: Path, path_prefix: str) -> None:
    fake_home, mock_bin = _make_clean_home(tmp_path)
    cwd_dir = tmp_path / "cwd_with_omp"
    cwd_dir.mkdir()
    omp_bin = cwd_dir / "omp"
    omp_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    omp_bin.chmod(0o755)
    path_val = f":{mock_bin}:/usr/bin:/bin" if path_prefix == ":" else f"{mock_bin}::/usr/bin:/bin"
    proc = subprocess.run(
        [BASH_BIN, str(DOCTOR_SCRIPT), "--json"],
        cwd=cwd_dir,
        env={"HOME": str(fake_home), "PATH": path_val},
        capture_output=True,
        text=True,
        check=False,
    )
    data: dict[str, Any] = json.loads(proc.stdout)
    assert proc.returncode != 0
    assert data["verdict"] == "FAIL"
    assert EXPECTED_OMP_FAILURE in data["failures"]


def test_doctor_rtk_retired_shim_upstream_parity_and_non_exec_handling(tmp_path: Path) -> None:
    doctor_src = DOCTOR_SCRIPT.read_text(encoding="utf-8")
    assert 'retired_order = ("qmd", "omc", "omx", "muse", "dsh", "rtk")' in doctor_src
    assert "agy-sota-convergence scripts/audit_ecosystem_hygiene.py" in doctor_src
    assert "rtk" in doctor_src
    assert "mac-specific" not in doctor_src.lower()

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
    rc_fail, data_fail = _run_doctor_json(fake_home, mock_bin)
    assert rc_fail != 0
    assert data_fail["verdict"] == "FAIL"
    assert "Retired global shim present: rtk" in data_fail["failures"]
