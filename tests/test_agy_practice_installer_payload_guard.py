"""Isolated temp-HOME raw unfiltered 25-file plugin-tree & mode guard tests.

Exercises the actual `resolve_python_bin`, `read_plugin_version`, `is_agy_practice_plugin_pinned`,
`install_agy_practice_plugin` (both `DRY_RUN=true` and `DRY_RUN=false`), post-install
`git -c core.filemode=true diff --no-index` + raw tree finalize check in
`scripts/install-mac-foundation.sh`, AND `check_agy_practice_pin` in
`scripts/doctor-mac-foundation.sh` with writable per-test `cwd` and `HOME`, zero real HOME
writes, zero network, and zero live `chmod`/install/restamp mutations.

Verifies raw unfiltered bytes and exact native Git owner-execute mode identity (`100755` if
`st_mode & 0o100` else `100644`, kept explicitly distinct from stricter local permission rules)
directly from disk via `python3 -IB` without relying on Git index staging (`core.autocrlf`,
`.gitattributes`, `core.fileMode=false`, or `.gitignore`).
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
DOCTOR = REPO_ROOT / "scripts" / "doctor-mac-foundation.sh"
BASH_BIN = "/bin/bash"
GIT_BIN = shutil.which("git") or "/usr/bin/git"
ROUTE_REL = Path("skills/cross-session-handoff/scripts/dispatch_route.py")
HOOKS_REL = Path("scripts/cross_session_hooks.py")
EXEC_REL = Path("scripts/pre_tool_fail_closed.py")
SIGNED_AFC5F844_BLOB_PREFIXES: dict[Path, tuple[str, str]] = {
    HOOKS_REL: ("100755", "561f9c06"),
    EXEC_REL: ("100755", "28871b00"),
    ROUTE_REL: ("100644", "95f780c5"),
}
NON_OWNER_EXEC_MODES: tuple[int, ...] = (0o645, 0o654, 0o655)
OWNER_EXEC_MODES: tuple[int, ...] = (0o744, 0o745, 0o754, 0o755)
NON_EXEC_AND_NON_OWNER_MODES: tuple[int, ...] = (0o644, 0o645, 0o654, 0o655)
OLDER_STAMP = "1111111111111111111111111111111111111111"

_CLEAN_GIT_ENV = {
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
}


def _extract_bash_fn(script_text: str, fn_name: str) -> str:
    pattern = re.compile(rf"(?ms)^{re.escape(fn_name)}\(\)\s*\{{.*?^\}}")
    match = pattern.search(script_text)
    assert match is not None, f"Failed to locate {fn_name}() in {INSTALLER}"
    return match.group(0)


def _create_fixture_upstream_repo(
    tmp_path: Path,
    *,
    version: str = "3.4.0",
    route_bytes: bytes = b"#!/usr/bin/env python3\nMAC_ORCA_VERSION = '1.4.308'\n",
) -> tuple[Path, str, str, str, bytes]:
    upstream = tmp_path / "upstream_agy"
    plugin_src = upstream / "plugins" / "agy-sota-practice"
    (plugin_src / ROUTE_REL.parent).mkdir(parents=True)
    (plugin_src / "plugin.json").write_text(
        json.dumps({"name": "agy-sota-practice", "version": version}) + "\n",
        encoding="utf-8",
    )
    route_path = plugin_src / ROUTE_REL
    route_path.write_bytes(route_bytes)
    route_path.chmod(0o644)
    exec_script = plugin_src / "scripts" / "pre_tool_fail_closed.py"
    exec_script.parent.mkdir(parents=True)
    exec_script.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    exec_script.chmod(0o755)

    git_env = {
        **_CLEAN_GIT_ENV,
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    subprocess.run([GIT_BIN, "-C", str(upstream), "init", "-q"], env=git_env, check=True)
    subprocess.run([GIT_BIN, "-C", str(upstream), "add", "."], env=git_env, check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(upstream), "commit", "-q", "-m", "fixture plugin"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD"], env=git_env, text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        env=git_env,
        text=True,
    ).strip()
    route_sha256 = hashlib.sha256(route_bytes).hexdigest()
    return upstream, commit_sha, tree_sha, route_sha256, route_bytes


def _write_mock_agy(
    mock_bin: Path,
    *,
    mode_override: str | None = None,
    fail_install: bool = False,
) -> Path:
    mock_bin.mkdir(parents=True, exist_ok=True)
    agy_path = mock_bin / "agy"
    install_body = (
        "  exit 1\n"
        if fail_install
        else (
            '  src="${3:?}"\n'
            '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
            '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -Rp "${src}/." "${dst}/"\n'
            + (
                f'  chmod {mode_override} "${{dst}}/{ROUTE_REL.as_posix()}"\n'
                if mode_override
                else ""
            )
            + "  exit 0\n"
        )
    )
    agy_path.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n' + install_body + "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    agy_path.chmod(0o755)
    return agy_path


def _run_installer_plugin_fn(
    *,
    fake_home: Path,
    workdir: Path,
    mock_bin: Path,
    upstream_repo: Path,
    version: str,
    commit_sha: str,
    tree_sha: str,
    route_sha256: str,
    dry_run: bool,
) -> subprocess.CompletedProcess[str]:
    script_text = INSTALLER.read_text(encoding="utf-8")
    fns = "\n\n".join(
        _extract_bash_fn(script_text, name)
        for name in (
            "resolve_python_bin",
            "read_plugin_version",
            "is_agy_practice_plugin_pinned",
            "install_agy_practice_plugin",
        )
    )
    harness = (
        "set -euo pipefail\n"
        f'ROOT_DIR="{REPO_ROOT}"\n'
        f"DRY_RUN={'true' if dry_run else 'false'}\n"
        f'AGY_PRACTICE_VERSION="{version}"\n'
        f'AGY_PRACTICE_COMMIT_SHA="{commit_sha}"\n'
        f'AGY_PRACTICE_TREE_SHA="{tree_sha}"\n'
        f'AGY_PRACTICE_DISPATCH_ROUTE_REL="{ROUTE_REL.as_posix()}"\n'
        f'AGY_PRACTICE_DISPATCH_ROUTE_SHA256="{route_sha256}"\n'
        f'AGY_PRACTICE_REPO_URL="file://{upstream_repo}"\n'
        'AGY_PRACTICE_SUBDIR="plugins/agy-sota-practice"\n'
        'log() { printf "[log] %s\\n" "$*"; }\n'
        'warn() { printf "[warn] %s\\n" "$*" >&2; }\n'
        'die() { printf "[die] %s\\n" "$*" >&2; exit 1; }\n'
        + fns
        + "\ninstall_agy_practice_plugin\n"
    )
    py_dir = str(Path(sys.executable).parent)
    git_dir = str(Path(GIT_BIN).parent)
    env = {
        **_CLEAN_GIT_ENV,
        "HOME": str(fake_home),
        "TMPDIR": str(workdir),
        "PATH": f"{mock_bin}:{py_dir}:{git_dir}:/usr/bin:/bin",
    }
    return subprocess.run(
        [BASH_BIN, "--noprofile", "--norc", "-c", harness],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _git_filemode_diff_rc(staged: Path, live: Path, workdir: Path) -> int:
    proc = subprocess.run(
        [
            GIT_BIN,
            "-c",
            "core.filemode=true",
            "diff",
            "--no-index",
            "--quiet",
            "--no-ext-diff",
            "--",
            str(staged),
            str(live),
        ],
        cwd=workdir,
        env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin", "HOME": str(workdir)},
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode


@pytest.mark.parametrize(
    ("case", "expect_current", "expect_diff_rc"),
    [
        ("matching_0644", True, 0),
        ("missing_route", False, 1),
        ("changed_bytes", False, 1),
        ("owner_exec_0755", False, 1),
        ("malformed_plugin_json", False, 1),
        ("older_stamp", False, 0),
        ("empty_home", False, None),
        ("non_exec_0600", True, 0),
    ],
)
def test_dry_run_and_nondry_early_exit_guards_enforce_route_bytes_and_git_exec_identity(
    tmp_path: Path,
    case: str,
    expect_current: bool,
    expect_diff_rc: int | None,
) -> None:
    """Verify cases (a)-(h) identically on dry-run, ordinary non-dry reuse, and L4122 Git diff."""
    upstream, commit_sha, tree_sha, route_sha256, route_bytes = _create_fixture_upstream_repo(
        tmp_path
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)

    def _seed_home(home: Path) -> tuple[Path, Path]:
        home.mkdir(parents=True, exist_ok=True)
        plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
        stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
        if case == "empty_home":
            return plugin_dir, stamp
        shutil.copytree(staged_plugin, plugin_dir)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text((OLDER_STAMP if case == "older_stamp" else commit_sha) + "\n")
        route_file = plugin_dir / ROUTE_REL
        if case == "missing_route":
            route_file.unlink()
        elif case == "changed_bytes":
            route_file.write_bytes(route_bytes + b"# mutated\n")
            route_file.chmod(0o644)
        elif case == "owner_exec_0755":
            route_file.chmod(0o755)
        elif case == "malformed_plugin_json":
            (plugin_dir / "plugin.json").write_text("{", encoding="utf-8")
        elif case == "non_exec_0600":
            route_file.chmod(0o600)
        return plugin_dir, stamp

    # 1. Dry-run path: must never mutate installed files or silently chmod.
    dry_home = tmp_path / f"dry_{case}"
    dry_plugin, _dry_stamp = _seed_home(dry_home)
    before_mode = (
        (dry_plugin / ROUTE_REL).stat().st_mode & 0o777
        if (dry_plugin / ROUTE_REL).exists()
        else None
    )
    if expect_diff_rc is not None:
        assert _git_filemode_diff_rc(staged_plugin, dry_plugin, tmp_path) == expect_diff_rc

    res_dry = _run_installer_plugin_fn(
        fake_home=dry_home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_dry.returncode == 0, f"stderr={res_dry.stderr}\nstdout={res_dry.stdout}"
    dry_pinned = f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout
    dry_fetch = "[dry-run] git fetch --depth 1" in res_dry.stdout
    assert dry_pinned is expect_current
    assert dry_fetch is (not expect_current)
    if before_mode is not None:
        assert ((dry_plugin / ROUTE_REL).stat().st_mode & 0o777) == before_mode

    # Mode restoration control for owner_exec_0755: restoring 0644 returns to current & git diff 0.
    if case == "owner_exec_0755":
        (dry_plugin / ROUTE_REL).chmod(0o644)
        assert _git_filemode_diff_rc(staged_plugin, dry_plugin, tmp_path) == 0
        res_restored = _run_installer_plugin_fn(
            fake_home=dry_home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_restored.returncode == 0
        assert f"already at pinned 3.4.0@{commit_sha}" in res_restored.stdout
        assert "[dry-run] git fetch --depth 1" not in res_restored.stdout

    # 2. Ordinary non-dry path: must short-circuit ONLY when expect_current is True, and otherwise
    #    run the commit/tree-verified install transaction to converge cleanly.
    live_home = tmp_path / f"live_{case}"
    live_plugin, live_stamp = _seed_home(live_home)
    res_live = _run_installer_plugin_fn(
        fake_home=live_home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res_live.returncode == 0, f"stderr={res_live.stderr}\nstdout={res_live.stdout}"
    live_pinned = f"already at pinned 3.4.0@{commit_sha}" in res_live.stdout
    live_installed = f"Installed & verified agy-sota-practice 3.4.0@{commit_sha}" in res_live.stdout
    assert live_pinned is expect_current
    assert live_installed is (not expect_current)
    assert live_stamp.read_text(encoding="utf-8").strip() == commit_sha
    assert (live_plugin / ROUTE_REL).read_bytes() == route_bytes
    assert ((live_plugin / ROUTE_REL).stat().st_mode & stat.S_IXUSR) == 0
    assert _git_filemode_diff_rc(staged_plugin, live_plugin, tmp_path) == 0


def test_refused_transaction_preserves_previous_tree_executable_identity_and_stamp(
    tmp_path: Path,
) -> None:
    """Case (i): if post-install L4122 Git diff rejects a mode mutation (100644 -> 100755),
    rollback restores the exact previous tree, executable-bit identity, and commit stamp."""
    upstream, commit_sha, tree_sha, route_sha256, _route_bytes = _create_fixture_upstream_repo(
        tmp_path
    )
    home = tmp_path / "home_refused"
    live_dir = home / ".gemini/config/plugins/agy-sota-practice"
    (live_dir / ROUTE_REL.parent).mkdir(parents=True)
    (live_dir / "plugin.json").write_text('{"name":"agy-sota-practice","version":"3.4.0"}\n')
    prev_bytes = b"# previous-verified-payload\n"
    prev_route = live_dir / ROUTE_REL
    prev_route.write_bytes(prev_bytes)
    prev_route.chmod(0o644)
    prev_exec = live_dir / "scripts" / "pre_tool_fail_closed.py"
    prev_exec.parent.mkdir(parents=True)
    prev_exec.write_text("#!/usr/bin/env python3\n# prev\n")
    prev_exec.chmod(0o755)
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    stamp.parent.mkdir(parents=True)
    stamp.write_text(OLDER_STAMP + "\n")

    # Mock `agy plugin install` mutating dispatch_route.py to 0755 so L4122 git diff fails closed.
    bad_mode_bin = tmp_path / "bad_mode_bin"
    _write_mock_agy(bad_mode_bin, mode_override="0755")

    res = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=bad_mode_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res.returncode != 0
    assert "restored previous copy" in res.stderr
    assert prev_route.read_bytes() == prev_bytes
    assert (prev_route.stat().st_mode & stat.S_IXUSR) == 0
    assert (prev_exec.stat().st_mode & stat.S_IXUSR) != 0
    assert stamp.read_text(encoding="utf-8").strip() == OLDER_STAMP
    assert not list((home / ".gemini/config/plugins").glob("*.upgrade-bak*"))
    assert not (home / ".local/state/mac-sota/agy-sota-practice.lock").exists()


def _raw_git_tree_sha_owner_exec(root: Path) -> str:
    """Reference Python raw Git tree SHA-1 matching native Git `core.fileMode=true` (`0o100`)."""

    def _walk(cur: Path) -> bytes:
        entries: list[tuple[bytes, bytes]] = []
        for child in cur.iterdir():
            name_b = os.fsencode(child.name)
            st = child.lstat()
            if stat.S_ISDIR(st.st_mode):
                entries.append((name_b + b"/", b"40000 " + name_b + b"\0" + _walk(child)))
            elif stat.S_ISREG(st.st_mode):
                data = child.read_bytes()
                mode = b"100755" if (st.st_mode & 0o100) else b"100644"
                blob = hashlib.sha1(
                    f"blob {len(data)}\0".encode("ascii") + data, usedforsecurity=False
                ).digest()
                entries.append((name_b, mode + b" " + name_b + b"\0" + blob))
            else:
                raise ValueError(f"unsupported entry type: {child}")
        entries.sort(key=lambda item: item[0])
        body = b"".join(raw for _, raw in entries)
        return hashlib.sha1(
            f"tree {len(body)}\0".encode("ascii") + body, usedforsecurity=False
        ).digest()

    return _walk(root).hex()


def _native_git_filemode_tree_sha(target_dir: Path, workdir: Path) -> str:
    """Independent native `git` (`core.fileMode=true`, `core.autocrlf=false`) tree SHA-1."""
    git_base = workdir / "native_git_ref.git"
    idx = workdir / "native_git_ref.index"
    idx.unlink(missing_ok=True)
    init_env = {
        **_CLEAN_GIT_ENV,
        "HOME": str(workdir),
        "TMPDIR": str(workdir),
        "PATH": "/usr/bin:/bin",
    }
    if not (git_base / "HEAD").is_file():
        subprocess.run(
            [GIT_BIN, "init", "--quiet", "--bare", "--object-format=sha1", str(git_base)],
            env=init_env,
            check=True,
        )
    env = {
        **init_env,
        "GIT_DIR": str(git_base),
        "GIT_WORK_TREE": str(target_dir),
        "GIT_INDEX_FILE": str(idx),
    }
    subprocess.run(
        [
            GIT_BIN,
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.filemode=true",
            "add",
            "-A",
            "--force",
            "--",
            ".",
        ],
        cwd=target_dir,
        env=env,
        check=True,
    )
    return subprocess.check_output([GIT_BIN, "write-tree"], env=env, text=True).strip()


def _run_is_agy_practice_plugin_pinned_tree_only(
    *,
    plugin_dir: Path,
    tree_sha: str,
    workdir: Path,
) -> int:
    script_text = INSTALLER.read_text(encoding="utf-8")
    fns = "\n\n".join(
        _extract_bash_fn(script_text, name)
        for name in ("resolve_python_bin", "is_agy_practice_plugin_pinned")
    )
    harness = (
        "set -euo pipefail\n"
        f'ROOT_DIR="{REPO_ROOT}"\n'
        f'AGY_PRACTICE_TREE_SHA="{tree_sha}"\n'
        + fns
        + f'\nis_agy_practice_plugin_pinned --tree-only "{plugin_dir}"\n'
    )
    py_dir = str(Path(sys.executable).parent)
    proc = subprocess.run(
        [BASH_BIN, "--noprofile", "--norc", "-c", harness],
        cwd=workdir,
        env={
            **_CLEAN_GIT_ENV,
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            "PATH": f"{py_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    return proc.returncode


def _git_repo_has_plugin_commit(repo: Path, commit_sha: str) -> bool:
    try:
        if not repo.is_dir():
            return False
    except OSError:
        return False
    probe_commit = subprocess.run(
        [GIT_BIN, "-C", str(repo), "cat-file", "-t", commit_sha],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe_commit.returncode != 0 or probe_commit.stdout.strip() != "commit":
        return False
    probe_tree = subprocess.run(
        [GIT_BIN, "-C", str(repo), "cat-file", "-t", f"{commit_sha}:plugins/agy-sota-practice"],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe_tree.returncode == 0 and probe_tree.stdout.strip() == "tree"


def _find_local_agy_repo_for_plugin_commit(commit_sha: str) -> Path | None:
    if "AGY_SOTA_CONVERGENCE_REPO" in os.environ:
        raw = os.environ["AGY_SOTA_CONVERGENCE_REPO"].strip()
        candidates: list[Path] = [Path(raw).expanduser()] if raw else []
    else:
        candidates = [
            REPO_ROOT.parent / "agy-sota-convergence",
            REPO_ROOT.parent.parent / "agy-sota-convergence",
            Path.home() / "Documents" / "agy-sota-convergence",
            Path.home() / "agy-sota-convergence",
        ]
    for cand in candidates:
        if _git_repo_has_plugin_commit(cand, commit_sha):
            return cand
    return None


def _assert_25file_plugin_tree_executable_identity_matrix(
    tmp_path: Path,
    *,
    upstream_repo: Path,
    commit_sha: str,
    tree_sha: str,
    route_sha256: str,
    doctor_script: Path,
    expected_blob_prefixes: dict[Path, tuple[str, str]] | None,
    source_label: str,
    version: str = "3.4.0",
    expected_file_count: int = 25,
) -> None:
    """Assert full 25-file installer, dry-run, doctor, helper, and native-git mode parity.

    Pure assertion matrix against an explicitly supplied repository, pins, and doctor script
    (contains ZERO repo discovery or synthetic fallback logic).
    """
    staged = tmp_path / "staged"
    copy_home, doctor_mock_bin = _seed_clean_doctor_home(tmp_path / "home_7ad0d870")
    live = copy_home / ".gemini/config/plugins/agy-sota-practice"
    stamp = copy_home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")

    raw_tree = subprocess.check_output(
        [
            GIT_BIN,
            "-C",
            str(upstream_repo),
            "ls-tree",
            "-rz",
            f"{commit_sha}:plugins/agy-sota-practice",
        ],
        env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin"},
    )
    paths: list[str] = []
    blob_meta: dict[Path, tuple[str, str]] = {}
    for entry in raw_tree.split(b"\0"):
        if not entry:
            continue
        meta, rel = entry.decode("utf-8").split("\t", 1)
        mode, kind, oid = meta.split()
        assert mode in ("100644", "100755") and kind == "blob"
        blob = subprocess.check_output(
            [GIT_BIN, "-C", str(upstream_repo), "cat-file", "blob", oid],
            env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin"},
        )
        for root in (staged, live):
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)
            dst.chmod(int(mode[-3:], 8))
        paths.append(rel)
        blob_meta[Path(rel)] = (mode, oid)

    assert len(paths) == expected_file_count
    exec_entries = {p for p, (m, _oid) in blob_meta.items() if m == "100755"}
    assert exec_entries == {HOOKS_REL, EXEC_REL}
    assert blob_meta[ROUTE_REL][0] == "100644"
    if expected_blob_prefixes is not None:
        for rel_path, (expected_mode, oid_prefix) in expected_blob_prefixes.items():
            actual_mode, actual_oid = blob_meta[rel_path]
            assert actual_mode == expected_mode
            assert actual_oid.startswith(oid_prefix), (
                f"{rel_path}: expected blob {oid_prefix}*, got {actual_oid}"
            )

    target = live / ROUTE_REL
    original = target.read_bytes()
    assert hashlib.sha256(original).hexdigest() == route_sha256
    assert (target.stat().st_mode & 0o777) == 0o644
    hooks_exec = live / HOOKS_REL
    assert (hooks_exec.stat().st_mode & 0o777) == 0o755
    non_route_exec = live / EXEC_REL
    non_route_exec_bytes = non_route_exec.read_bytes()
    assert (non_route_exec.stat().st_mode & 0o777) == 0o755
    readme_file = live / "README.md"
    readme_bytes = readme_file.read_bytes()
    assert (readme_file.stat().st_mode & 0o777) == 0o644

    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    git_ref_work = tmp_path / "git_ref_work"
    git_ref_work.mkdir()

    def _assert_state(
        expect_current: bool,
        expect_diff_rc: int,
        content_matches: int,
        *,
        expect_doctor_failure_text: str | None = None,
        check_tree_helpers: bool = True,
    ) -> None:
        filecmp.clear_cache()
        assert (
            sum(
                (live / p).exists() and filecmp.cmp(staged / p, live / p, shallow=False)
                for p in paths
            )
            == content_matches
        )
        assert _git_filemode_diff_rc(staged, live, tmp_path) == expect_diff_rc
        if check_tree_helpers:
            native_tree = _native_git_filemode_tree_sha(live, git_ref_work)
            helper_tree = _raw_git_tree_sha_owner_exec(live)
            assert helper_tree == native_tree
            tree_only_rc = _run_is_agy_practice_plugin_pinned_tree_only(
                plugin_dir=live, tree_sha=tree_sha, workdir=tmp_path
            )
            assert (native_tree == tree_sha) is (expect_diff_rc == 0)
            assert (tree_only_rc == 0) is (expect_diff_rc == 0)
        res_dry = _run_installer_plugin_fn(
            fake_home=copy_home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream_repo,
            version=version,
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_dry.returncode == 0
        assert (f"already at pinned {version}@{commit_sha}" in res_dry.stdout) is expect_current
        rc_doc, doc_data = _run_doctor_script_json(doctor_script, copy_home, doctor_mock_bin)
        if expect_current:
            assert rc_doc == 0, f"Doctor failed on clean 25-file tree ({source_label}): {doc_data}"
            assert doc_data["verdict"] == "PASS"
        else:
            assert rc_doc != 0, (
                f"Doctor falsely passed drifted 25-file tree ({source_label}): {doc_data}"
            )
            assert doc_data["verdict"] == "FAIL"
            if expect_doctor_failure_text:
                assert any(expect_doctor_failure_text in msg for msg in doc_data["failures"]), (
                    f"Expected {expect_doctor_failure_text!r} in {doc_data['failures']}"
                )

    # 1. Clean tree -> PASS on native git, helpers, installer dry-run, and doctor.
    _assert_state(True, 0, expected_file_count)

    # 2. Opposite-direction 100644 control on dispatch_route.py (96dbfb7f):
    #    - 0644/0645/0654/0655 (plus 0600) -> Git 100644 ACCEPTED
    #    - 0744/0745/0754/0755 -> Git 100755 REJECTED (incl. 0755 host mode drift)
    for ok_mode in (0o600, *NON_EXEC_AND_NON_OWNER_MODES):
        target.chmod(ok_mode)
        _assert_state(True, 0, expected_file_count)
    for bad_mode in OWNER_EXEC_MODES:
        target.chmod(bad_mode)
        _assert_state(
            False, 1, expected_file_count, expect_doctor_failure_text="dispatch_route.py drift"
        )
    target.chmod(0o644)
    _assert_state(True, 0, expected_file_count)
    target.write_bytes(original + b"\n")
    _assert_state(
        False, 1, expected_file_count - 1, expect_doctor_failure_text="dispatch_route.py drift"
    )
    target.write_bytes(original)
    _assert_state(True, 0, expected_file_count)

    # 3. BOTH actual 100755 executables (cross_session_hooks.py f1f86217 & pre_tool_fail_closed.py
    #    0604445d):
    #    - 0644 and all 3 non-owner execute modes (0645, 0654, 0655) -> Git 100644 REJECTED
    #    - all 4 owner-execute modes (0744, 0745, 0754, 0755) -> Git 100755 ACCEPTED
    #    - restore to 0755 -> ACCEPTED
    for exec_target in (hooks_exec, non_route_exec):
        for bad_mode in (0o644, *NON_OWNER_EXEC_MODES):
            exec_target.chmod(bad_mode)
            _assert_state(
                False, 1, expected_file_count, expect_doctor_failure_text="raw plugin tree drift"
            )
        for ok_mode in OWNER_EXEC_MODES:
            exec_target.chmod(ok_mode)
            _assert_state(True, 0, expected_file_count)
        exec_target.chmod(0o755)
        _assert_state(True, 0, expected_file_count)

    # 4. Byte tampering, CRLF, missing file, and restore on pre_tool_fail_closed.py.
    non_route_exec.write_bytes(non_route_exec_bytes + b"# tampered\n")
    _assert_state(
        False, 1, expected_file_count - 1, expect_doctor_failure_text="raw plugin tree drift"
    )
    non_route_exec.write_bytes(non_route_exec_bytes.replace(b"\n", b"\r\n"))
    _assert_state(
        False, 1, expected_file_count - 1, expect_doctor_failure_text="raw plugin tree drift"
    )
    non_route_exec.unlink()
    _assert_state(
        False, 1, expected_file_count - 1, expect_doctor_failure_text="raw plugin tree drift"
    )
    non_route_exec.write_bytes(non_route_exec_bytes)
    non_route_exec.chmod(0o755)
    _assert_state(True, 0, expected_file_count)

    # 5. Non-route 100644 README.md mode flips, CRLF, and unallowlisted extra .DS_Store.
    readme_file.chmod(0o755)
    _assert_state(False, 1, expected_file_count, expect_doctor_failure_text="raw plugin tree drift")
    readme_file.chmod(0o645)
    _assert_state(True, 0, expected_file_count)
    readme_file.chmod(0o644)
    readme_file.write_bytes(readme_bytes.replace(b"\n", b"\r\n"))
    _assert_state(
        False, 1, expected_file_count - 1, expect_doctor_failure_text="raw plugin tree drift"
    )
    readme_file.write_bytes(readme_bytes)
    extra_ds = live / ".DS_Store"
    extra_ds.write_bytes(b"extra-ignored\n")
    _assert_state(False, 1, expected_file_count, expect_doctor_failure_text="raw plugin tree drift")
    extra_ds.unlink()

    # 6. Older commit stamp with matching payload -> FAIL commit stamp only.
    stamp.write_text(OLDER_STAMP + "\n")
    _assert_state(False, 0, expected_file_count, expect_doctor_failure_text="commit stamp")
    stamp.write_text(commit_sha + "\n")

    # 7. Restored clean tree -> PASS again.
    _assert_state(True, 0, expected_file_count)


def test_signed_agy_pr91_25file_plugin_tree_executable_identity_control(tmp_path: Path) -> None:
    """Real upstream 27-file PR #114 (bca8f489) payload control (NO synthetic fallback).

    Verifies the actual pinned AGY PR #114 plugin payload (`practice_plugin_commit_sha` /
    `bca8f489` from `UPSTREAM_MAP.toml`) against the real `scripts/doctor-mac-foundation.sh` and
    `scripts/install-mac-foundation.sh`. When the pinned AGY Git objects are absent (e.g. hosted
    CI checking out only `mac-sota-ecosystem`), NEVER substitutes a synthetic tree or mirrored
    doctor — explicitly skips as `unverified`.
    """
    agy_gov = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))[
        "agy_governance"
    ]
    pinned_commit_sha = agy_gov["practice_plugin_commit_sha"]
    pinned_tree_sha = agy_gov["practice_plugin_tree_sha"]
    pinned_route_sha256 = agy_gov["practice_plugin_dispatch_route_sha256"]

    agy_repo = _find_local_agy_repo_for_plugin_commit(pinned_commit_sha)
    if agy_repo is None:
        pytest.skip(
            "unverified: pinned agy-sota-convergence git objects unavailable in this checkout "
            f"(plugin_commit={pinned_commit_sha}, plugin_tree={pinned_tree_sha})"
        )
    actual_tree_sha = subprocess.check_output(
        [
            GIT_BIN,
            "-C",
            str(agy_repo),
            "rev-parse",
            f"{pinned_commit_sha}:plugins/agy-sota-practice",
        ],
        env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin"},
        text=True,
    ).strip()
    assert actual_tree_sha == pinned_tree_sha, (
        f"Pinned plugin tree mismatch: expected {pinned_tree_sha}, got {actual_tree_sha}"
    )
    _assert_25file_plugin_tree_executable_identity_matrix(
        tmp_path,
        upstream_repo=agy_repo,
        commit_sha=pinned_commit_sha,
        tree_sha=pinned_tree_sha,
        route_sha256=pinned_route_sha256,
        doctor_script=DOCTOR,
        expected_blob_prefixes=SIGNED_AFC5F844_BLOB_PREFIXES,
        source_label="real_signed_agy_pr114_checkout",
        version=agy_gov["practice_plugin_version"],
        expected_file_count=27,
    )


def test_absent_agy_objects_real_25file_payload_control_reports_unverified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Absent-object control: real 25-file payload check skips as `unverified`, never fake-green."""
    agy_gov = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))[
        "agy_governance"
    ]
    pinned_commit = agy_gov["practice_plugin_commit_sha"]
    pinned_tree = agy_gov["practice_plugin_tree_sha"]
    empty_repo = tmp_path / "empty_git_repo"
    empty_repo.mkdir()
    subprocess.run(
        [GIT_BIN, "init", "-q", str(empty_repo)],
        env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        check=True,
    )

    for idx, absent_override in enumerate(
        ("", str(tmp_path / "nonexistent_agy_path"), str(empty_repo))
    ):
        monkeypatch.setenv("AGY_SOTA_CONVERGENCE_REPO", absent_override)
        assert _find_local_agy_repo_for_plugin_commit(pinned_commit) is None
        probe_dir = tmp_path / f"absent_probe_{idx}"
        probe_dir.mkdir()
        with pytest.raises(pytest.skip.Exception) as exc_info:
            test_signed_agy_pr91_25file_plugin_tree_executable_identity_control(probe_dir)
        reason = str(exc_info.value)
        assert "unverified" in reason.lower(), f"Expected explicit unverified skip, got {reason!r}"
        assert pinned_commit in reason, (
            f"Expected pinned commit {pinned_commit} in skip, got {reason!r}"
        )
        assert pinned_tree in reason, f"Expected pinned tree {pinned_tree} in skip, got {reason!r}"
        assert not (probe_dir / "fixture_25file").exists()
        assert not (probe_dir / "fixture_doctor").exists()


def test_synthetic_unit_fixture_25file_plugin_tree_executable_identity_matrix(
    tmp_path: Path,
) -> None:
    """Deterministic synthetic 25-file unit fixture verifying helper/installer/doctor mode logic.

    Always runs in both local and hosted CI without claiming to verify live/signed AGY objects.
    """
    upstream_repo, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path / "fixture_25file"
    )
    doctor_script = _create_mirrored_doctor(
        tmp_path / "fixture_doctor",
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    _assert_25file_plugin_tree_executable_identity_matrix(
        tmp_path,
        upstream_repo=upstream_repo,
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        doctor_script=doctor_script,
        expected_blob_prefixes=None,
        source_label="synthetic_25file_unit_fixture",
    )


def test_wrong_pin_25file_payload_commit_tree_route_and_mode_pins_fail_closed(
    tmp_path: Path,
) -> None:
    """Wrong-pin control: wrong commit/tree/route/mode pins fail closed across installer & doctor.

    Always runs in both local and hosted CI. Explicitly verifies wrong `tree_sha`, wrong
    `route_sha256`, wrong `commit_sha`, non-owner execute modes (`0645`/`0654`/`0655`) on BOTH
    `100755` hooks (`scripts/cross_session_hooks.py` & `scripts/pre_tool_fail_closed.py`), and
    owner-execute drift (`0755`/`0744`) on `100644` `dispatch_route.py` against native Git
    `core.fileMode=true`.
    """
    upstream, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path / "wrong_pin_upstream"
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    home, doc_bin = _seed_clean_doctor_home(tmp_path / "home_wrong_pin")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(staged_plugin, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")
    git_ref = tmp_path / "git_ref"
    git_ref.mkdir()

    # 1. Wrong tree_sha pin fails closed across --tree-only, installer (dry/non-dry), and doctor.
    wrong_tree = "0" * 40
    assert (
        _run_is_agy_practice_plugin_pinned_tree_only(
            plugin_dir=plugin_dir, tree_sha=wrong_tree, workdir=tmp_path
        )
        != 0
    )
    res_wrong_tree_dry = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=wrong_tree,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_wrong_tree_dry.returncode == 0
    assert f"already at pinned 3.4.0@{commit_sha}" not in res_wrong_tree_dry.stdout
    res_wrong_tree_live = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=wrong_tree,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res_wrong_tree_live.returncode != 0
    assert "tree SHA mismatch" in res_wrong_tree_live.stderr
    doc_wrong_tree = _create_mirrored_doctor(
        tmp_path / "doc_wrong_tree",
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=wrong_tree,
        route_sha256=route_sha256,
    )
    rc_wt, data_wt = _run_doctor_script_json(doc_wrong_tree, home, doc_bin)
    assert rc_wt != 0
    assert any("raw plugin tree drift" in msg for msg in data_wt["failures"])

    # 2. Wrong dispatch_route.py SHA-256 pin fails closed across installer dry-run and doctor.
    wrong_route = "f" * 64
    res_wrong_route_dry = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=wrong_route,
        dry_run=True,
    )
    assert res_wrong_route_dry.returncode == 0
    assert f"already at pinned 3.4.0@{commit_sha}" not in res_wrong_route_dry.stdout
    doc_wrong_route = _create_mirrored_doctor(
        tmp_path / "doc_wrong_route",
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=wrong_route,
    )
    rc_wr, data_wr = _run_doctor_script_json(doc_wrong_route, home, doc_bin)
    assert rc_wr != 0
    assert any("dispatch_route.py drift" in msg for msg in data_wr["failures"])

    # 3. Wrong commit_sha pin fails closed across installer (dry/non-dry) and doctor.
    wrong_commit = "a" * 40
    res_wrong_commit_dry = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=wrong_commit,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_wrong_commit_dry.returncode == 0
    assert f"already at pinned 3.4.0@{wrong_commit}" not in res_wrong_commit_dry.stdout
    res_wrong_commit_live = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=wrong_commit,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res_wrong_commit_live.returncode != 0
    doc_wrong_commit = _create_mirrored_doctor(
        tmp_path / "doc_wrong_commit",
        version="3.4.0",
        commit_sha=wrong_commit,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    rc_wc, data_wc = _run_doctor_script_json(doc_wrong_commit, home, doc_bin)
    assert rc_wc != 0
    assert any("commit stamp" in msg for msg in data_wc["failures"])

    # 4. Wrong mode pins against native Git `core.fileMode=true` fail closed:
    #    - 0645/0654/0655 on BOTH 100755 hooks (cross_session_hooks.py & pre_tool_fail_closed.py)
    #    - 0755/0744 on 100644 dispatch_route.py
    matching_doctor = _create_mirrored_doctor(
        tmp_path / "doc_matching",
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    assert _run_doctor_script_json(matching_doctor, home, doc_bin)[0] == 0

    for hook_rel in (HOOKS_REL, EXEC_REL):
        hook_file = plugin_dir / hook_rel
        for bad_mode in NON_OWNER_EXEC_MODES:
            hook_file.chmod(bad_mode)
            native_sha = _native_git_filemode_tree_sha(plugin_dir, git_ref)
            assert native_sha != tree_sha
            assert _raw_git_tree_sha_owner_exec(plugin_dir) == native_sha
            assert _git_filemode_diff_rc(staged_plugin, plugin_dir, tmp_path) == 1
            assert (
                _run_is_agy_practice_plugin_pinned_tree_only(
                    plugin_dir=plugin_dir, tree_sha=tree_sha, workdir=tmp_path
                )
                != 0
            )
            res_dry = _run_installer_plugin_fn(
                fake_home=home,
                workdir=tmp_path,
                mock_bin=mock_bin,
                upstream_repo=upstream,
                version="3.4.0",
                commit_sha=commit_sha,
                tree_sha=tree_sha,
                route_sha256=route_sha256,
                dry_run=True,
            )
            assert res_dry.returncode == 0
            assert f"already at pinned 3.4.0@{commit_sha}" not in res_dry.stdout
            rc_doc, doc_data = _run_doctor_script_json(matching_doctor, home, doc_bin)
            assert rc_doc != 0
            assert any("raw plugin tree drift" in msg for msg in doc_data["failures"])
        hook_file.chmod(0o755)
        assert _run_doctor_script_json(matching_doctor, home, doc_bin)[0] == 0

    route_file = plugin_dir / ROUTE_REL
    for bad_route_mode in (0o755, 0o744):
        route_file.chmod(bad_route_mode)
        native_sha = _native_git_filemode_tree_sha(plugin_dir, git_ref)
        assert native_sha != tree_sha
        assert _raw_git_tree_sha_owner_exec(plugin_dir) == native_sha
        assert _git_filemode_diff_rc(staged_plugin, plugin_dir, tmp_path) == 1
        assert (
            _run_is_agy_practice_plugin_pinned_tree_only(
                plugin_dir=plugin_dir, tree_sha=tree_sha, workdir=tmp_path
            )
            != 0
        )
        res_dry = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_dry.returncode == 0
        assert f"already at pinned 3.4.0@{commit_sha}" not in res_dry.stdout
        rc_doc, doc_data = _run_doctor_script_json(matching_doctor, home, doc_bin)
        assert rc_doc != 0
        assert any("dispatch_route.py drift" in msg for msg in doc_data["failures"])
        assert any("raw plugin tree drift" in msg for msg in doc_data["failures"])
    route_file.chmod(0o644)
    assert _run_doctor_script_json(matching_doctor, home, doc_bin)[0] == 0


@pytest.mark.parametrize("exec_rel", [HOOKS_REL, EXEC_REL])
def test_owner_execute_100755_matrix_matches_native_git_across_installer_reuse_dry_run_and_doctor(
    tmp_path: Path,
    exec_rel: Path,
) -> None:
    """Verify BOTH 100755 scripts across all 8 owner/group/other exec bits against native git."""
    upstream, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    home, doc_bin = _seed_clean_doctor_home(tmp_path / "home")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(staged_plugin, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")
    git_ref = tmp_path / "git_ref"
    git_ref.mkdir()

    mode_cases: tuple[tuple[int, bool], ...] = (
        (0o644, False),
        (0o645, False),
        (0o654, False),
        (0o655, False),
        (0o744, True),
        (0o745, True),
        (0o754, True),
        (0o755, True),
    )
    for mode_bits, expect_current in mode_cases:
        target = plugin_dir / exec_rel
        target.chmod(mode_bits)

        # Independent native git reference (`core.fileMode=true`) + helper + --tree-only.
        native_tree = _native_git_filemode_tree_sha(plugin_dir, git_ref)
        assert _raw_git_tree_sha_owner_exec(plugin_dir) == native_tree
        assert (native_tree == tree_sha) is expect_current
        assert (_git_filemode_diff_rc(staged_plugin, plugin_dir, tmp_path) == 0) is expect_current
        tree_only_rc = _run_is_agy_practice_plugin_pinned_tree_only(
            plugin_dir=plugin_dir, tree_sha=tree_sha, workdir=tmp_path
        )
        assert (tree_only_rc == 0) is expect_current

        # Installer dry-run reuse guard (must never mutate mode_bits).
        res_dry = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_dry.returncode == 0
        assert (f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout) is expect_current
        assert (target.stat().st_mode & 0o777) == mode_bits

        # Doctor guard.
        rc_doc, doc_data = _run_doctor_script_json(mirror_doctor, home, doc_bin)
        assert (rc_doc == 0) is expect_current
        if not expect_current:
            assert any("raw plugin tree drift" in msg for msg in doc_data["failures"])
            assert not any("dispatch_route.py drift" in msg for msg in doc_data["failures"])

        # Installer non-dry reuse guard (short-circuits iff expect_current; else repairs to 0755).
        res_live = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=False,
        )
        assert res_live.returncode == 0
        assert (f"already at pinned 3.4.0@{commit_sha}" in res_live.stdout) is expect_current
        assert (
            f"Installed & verified agy-sota-practice 3.4.0@{commit_sha}" in res_live.stdout
        ) is (not expect_current)
        assert (target.stat().st_mode & stat.S_IXUSR) != 0
        assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0

    # Explicit restore-to-0755 acceptance control after non-owner execute rejection.
    target = plugin_dir / exec_rel
    target.chmod(0o655)
    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] != 0
    target.chmod(0o755)
    assert _native_git_filemode_tree_sha(plugin_dir, git_ref) == tree_sha
    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0


def test_owner_execute_100644_dispatch_route_matrix_matches_native_git(tmp_path: Path) -> None:
    """Separate 100644 opposite-direction control on dispatch_route.py (reproducing 0755 drift)."""
    upstream, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    home, doc_bin = _seed_clean_doctor_home(tmp_path / "home")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(staged_plugin, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")
    git_ref = tmp_path / "git_ref"
    git_ref.mkdir()

    mode_cases: tuple[tuple[int, bool], ...] = (
        (0o644, True),
        (0o645, True),
        (0o654, True),
        (0o655, True),
        (0o744, False),
        (0o745, False),
        (0o754, False),
        (0o755, False),
    )
    for mode_bits, expect_current in mode_cases:
        route_file = plugin_dir / ROUTE_REL
        route_file.chmod(mode_bits)

        native_tree = _native_git_filemode_tree_sha(plugin_dir, git_ref)
        assert _raw_git_tree_sha_owner_exec(plugin_dir) == native_tree
        assert (native_tree == tree_sha) is expect_current
        assert (_git_filemode_diff_rc(staged_plugin, plugin_dir, tmp_path) == 0) is expect_current
        tree_only_rc = _run_is_agy_practice_plugin_pinned_tree_only(
            plugin_dir=plugin_dir, tree_sha=tree_sha, workdir=tmp_path
        )
        assert (tree_only_rc == 0) is expect_current

        res_dry = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_dry.returncode == 0
        assert (f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout) is expect_current
        assert (route_file.stat().st_mode & 0o777) == mode_bits

        rc_doc, doc_data = _run_doctor_script_json(mirror_doctor, home, doc_bin)
        assert (rc_doc == 0) is expect_current
        if not expect_current:
            assert any("dispatch_route.py drift" in msg for msg in doc_data["failures"])
            assert any("raw plugin tree drift" in msg for msg in doc_data["failures"])

        res_live = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=False,
        )
        assert res_live.returncode == 0
        assert (f"already at pinned 3.4.0@{commit_sha}" in res_live.stdout) is expect_current
        assert (
            f"Installed & verified agy-sota-practice 3.4.0@{commit_sha}" in res_live.stdout
        ) is (not expect_current)
        assert (route_file.stat().st_mode & stat.S_IXUSR) == 0
        assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0

    # Explicit restore-to-0644 acceptance control after 0755 host mode drift.
    route_file = plugin_dir / ROUTE_REL
    route_file.chmod(0o755)
    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] != 0
    route_file.chmod(0o644)
    assert _native_git_filemode_tree_sha(plugin_dir, git_ref) == tree_sha
    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0


def _seed_clean_doctor_home(root: Path) -> tuple[Path, Path]:
    """Build an isolated temp HOME & mock PATH where doctor-mac-foundation.sh passes cleanly."""
    fake_home = root / "home"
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

    mock_bin = root / "bin"
    mock_bin.mkdir(parents=True)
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
        cli_body = 'if [ "${1:-}" = --version ]; then echo 1.6.0; fi\n' if cli_name == "agy" else ""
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


def _create_mirrored_doctor(
    tmp_path: Path,
    *,
    version: str,
    commit_sha: str,
    tree_sha: str,
    route_sha256: str,
) -> Path:
    mirror_repo = tmp_path / "mirrored_doctor_repo"
    (mirror_repo / "scripts").mkdir(parents=True, exist_ok=True)
    venv_link = mirror_repo / ".venv"
    if (REPO_ROOT / ".venv").exists() and not venv_link.exists():
        venv_link.symlink_to(REPO_ROOT / ".venv")
    mirror_doctor = mirror_repo / "scripts" / "doctor-mac-foundation.sh"
    shutil.copy2(DOCTOR, mirror_doctor)
    installer_src = INSTALLER.read_text(encoding="utf-8")
    for var, pattern, val in (
        ("AGY_PRACTICE_VERSION", r"[0-9]+\.[0-9]+\.[0-9]+", version),
        ("AGY_PRACTICE_COMMIT_SHA", r"[0-9a-f]{40}", commit_sha),
        ("AGY_PRACTICE_TREE_SHA", r"[0-9a-f]{40}", tree_sha),
        ("AGY_PRACTICE_DISPATCH_ROUTE_SHA256", r"[0-9a-f]{64}", route_sha256),
    ):
        installer_src = re.sub(
            rf'readonly {var}="{pattern}"',
            f'readonly {var}="{val}"',
            installer_src,
            count=1,
        )
    (mirror_repo / "scripts" / "install-mac-foundation.sh").write_text(
        installer_src, encoding="utf-8"
    )
    return mirror_doctor


def _run_doctor_script_json(
    doctor_script: Path,
    fake_home: Path,
    mock_bin: Path,
    *,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    py_dir = str(Path(sys.executable).parent)
    env = {
        **_CLEAN_GIT_ENV,
        "HOME": str(fake_home),
        "PATH": f"{mock_bin}:{py_dir}:/usr/bin:/bin",
    }
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [BASH_BIN, "--noprofile", "--norc", str(doctor_script), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.stdout.strip(), f"Empty doctor stdout (rc={proc.returncode}, stderr={proc.stderr})"
    return proc.returncode, json.loads(proc.stdout)


def _create_synthetic_25file_upstream_repo(
    tmp_path: Path,
    *,
    version: str = "3.4.0",
    pre_tool_mode: int = 0o755,
) -> tuple[Path, str, str, str, bytes]:
    """Create a 25-file nested synthetic plugin repo mirroring agy-sota-practice's exact layout."""
    upstream = tmp_path / "synthetic_25file_upstream"
    plugin_src = upstream / "plugins" / "agy-sota-practice"
    route_bytes = b"#!/usr/bin/env python3\nMAC_ORCA_VERSION = '1.4.308'\n"
    spec: list[tuple[str, bytes, int]] = [
        ("README.md", b"# agy-sota-practice synthetic 25-file fixture\n", 0o644),
        ("agents/adr-steward.md", b"# adr-steward\n", 0o644),
        ("agents/sota-auditor.md", b"# sota-auditor\n", 0o644),
        ("assets/logo.svg", b"<svg/>\n", 0o644),
        ("hooks.json", b"{}\n", 0o644),
        (
            "plugin.json",
            (json.dumps({"name": "agy-sota-practice", "version": version}) + "\n").encode("utf-8"),
            0o644,
        ),
        ("rules/governance-files-guard.md", b"# guard\nline 2\n", 0o644),
        ("rules/sota-harness-guardrails.md", b"# guardrails\nline 2\n", 0o644),
        ("scripts/cross_session_hooks.py", b"#!/usr/bin/env python3\nprint('hooks')\n", 0o755),
        (
            "scripts/pre_tool_fail_closed.py",
            b"#!/usr/bin/env python3\nprint('fail-closed')\n",
            pre_tool_mode,
        ),
        ("skills/adr-madr4-review/SKILL.md", b"# adr-madr4-review\n", 0o644),
        ("skills/adr-madr4-review/evals/evals.json", b"[]\n", 0o644),
        ("skills/cross-session-handoff/SKILL.md", b"# cross-session-handoff\n", 0o644),
        ("skills/cross-session-handoff/evals/evals.json", b"[]\n", 0o644),
        ("skills/cross-session-handoff/references/dispatch.md", b"# dispatch\n", 0o644),
        (ROUTE_REL.as_posix(), route_bytes, 0o644),
        ("skills/cross-session-handoff/scripts/seal_checkpoint.py", b"print('seal')\n", 0o644),
        ("skills/sota-practice-audit/SKILL.md", b"# audit\n", 0o644),
        ("skills/sota-practice-audit/evals/evals.json", b"[]\n", 0o644),
        ("templates/handoff_packet.schema.json", b"{}\n", 0o644),
        ("templates/permissions.baseline.json", b"{}\n", 0o644),
        ("templates/sidecar.relay.json", b"{}\n", 0o644),
        ("templates/sidecar.scheduled.json", b"{}\n", 0o644),
        ("workflows/sota_convergence_audit.py", b"print('workflow')\n", 0o644),
        ("workflows/workflow.json", b"{}\n", 0o644),
    ]
    assert len(spec) == 25
    for rel, data, mode in spec:
        dst = plugin_src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(mode)

    git_env = {
        **_CLEAN_GIT_ENV,
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    subprocess.run([GIT_BIN, "-C", str(upstream), "init", "-q"], env=git_env, check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(upstream), "config", "core.autocrlf", "false"], env=git_env, check=True
    )
    subprocess.run(
        [GIT_BIN, "-C", str(upstream), "config", "core.filemode", "true"], env=git_env, check=True
    )
    subprocess.run([GIT_BIN, "-C", str(upstream), "add", "."], env=git_env, check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(upstream), "commit", "-q", "-m", "synthetic 25-file plugin"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD"], env=git_env, text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        env=git_env,
        text=True,
    ).strip()
    route_sha256 = hashlib.sha256(route_bytes).hexdigest()
    return upstream, commit_sha, tree_sha, route_sha256, route_bytes


@pytest.mark.parametrize(
    ("case", "expect_current", "expect_doctor_failure"),
    [
        ("clean_25file", True, None),
        ("crlf_non_route_text", False, "raw plugin tree drift"),
        ("mode_0755_to_0644_pre_tool", False, "raw plugin tree drift"),
        ("mode_0755_to_0645_pre_tool_non_owner_exec", False, "raw plugin tree drift"),
        ("mode_0755_to_0654_hooks_non_owner_exec", False, "raw plugin tree drift"),
        ("mode_0755_to_0655_hooks_non_owner_exec", False, "raw plugin tree drift"),
        ("mode_0644_to_0755_non_route", False, "raw plugin tree drift"),
        ("mode_0644_to_0645_non_route_git_100644_ok", True, None),
        ("mode_0644_to_0755_route", False, "dispatch_route.py drift"),
        ("mode_0644_to_0744_route_owner_exec", False, "dispatch_route.py drift"),
        ("tampered_non_route_bytes", False, "raw plugin tree drift"),
        ("missing_non_route_file", False, "raw plugin tree drift"),
        ("extra_ds_store", False, "raw plugin tree drift"),
        ("extra_ignored_pyc", False, "raw plugin tree drift"),
        ("extra_pycache_dir", False, "raw plugin tree drift"),
        ("extra_empty_subdir", False, "raw plugin tree drift"),
        ("extra_symlink", False, "unexpected symlink"),
        ("older_stamp", False, "commit stamp"),
    ],
)
def test_raw_25file_tree_controls_installer_dry_nondry_and_doctor(
    tmp_path: Path,
    case: str,
    expect_current: bool,
    expect_doctor_failure: str | None,
) -> None:
    """Comprehensive positive & negative controls across installer (dry/non-dry) AND doctor."""
    upstream, commit_sha, tree_sha, route_sha256, route_bytes = (
        _create_synthetic_25file_upstream_repo(tmp_path)
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )

    def _seed_plugin_home(slot: str) -> tuple[Path, Path, Path, Path]:
        home, doc_bin = _seed_clean_doctor_home(tmp_path / slot)
        plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
        stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
        shutil.copytree(staged_plugin, plugin_dir)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text((OLDER_STAMP if case == "older_stamp" else commit_sha) + "\n")
        if case == "crlf_non_route_text":
            target = plugin_dir / "rules" / "sota-harness-guardrails.md"
            target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
        elif case == "mode_0755_to_0644_pre_tool":
            (plugin_dir / EXEC_REL).chmod(0o644)
        elif case == "mode_0755_to_0645_pre_tool_non_owner_exec":
            (plugin_dir / EXEC_REL).chmod(0o645)
        elif case == "mode_0755_to_0654_hooks_non_owner_exec":
            (plugin_dir / HOOKS_REL).chmod(0o654)
        elif case == "mode_0755_to_0655_hooks_non_owner_exec":
            (plugin_dir / HOOKS_REL).chmod(0o655)
        elif case == "mode_0644_to_0755_non_route":
            (plugin_dir / "README.md").chmod(0o755)
        elif case == "mode_0644_to_0645_non_route_git_100644_ok":
            (plugin_dir / "README.md").chmod(0o645)
        elif case == "mode_0644_to_0755_route":
            (plugin_dir / ROUTE_REL).chmod(0o755)
        elif case == "mode_0644_to_0744_route_owner_exec":
            (plugin_dir / ROUTE_REL).chmod(0o744)
        elif case == "tampered_non_route_bytes":
            target = plugin_dir / EXEC_REL
            target.write_bytes(target.read_bytes() + b"# tampered\n")
            target.chmod(0o755)
        elif case == "missing_non_route_file":
            (plugin_dir / EXEC_REL).unlink()
        elif case == "extra_ds_store":
            (plugin_dir / ".DS_Store").write_bytes(b"finder-junk\n")
        elif case == "extra_ignored_pyc":
            (plugin_dir / "ignored.pyc").write_bytes(b"bytecode\n")
        elif case == "extra_pycache_dir":
            pycache = plugin_dir / "scripts" / "__pycache__"
            pycache.mkdir(parents=True)
            (pycache / "pre_tool_fail_closed.cpython-313.pyc").write_bytes(b"pyc\n")
        elif case == "extra_empty_subdir":
            (plugin_dir / "empty_dir").mkdir()
        elif case == "extra_symlink":
            (plugin_dir / "sneaky_link").symlink_to(plugin_dir / "README.md")
        return home, doc_bin, plugin_dir, stamp

    # 1. Dry-run installer + Doctor check (both must detect drift without mutating files).
    dry_home, dry_doc_bin, dry_plugin, dry_stamp = _seed_plugin_home(f"dry_{case}")
    res_dry = _run_installer_plugin_fn(
        fake_home=dry_home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_dry.returncode == 0, f"stderr={res_dry.stderr}\nstdout={res_dry.stdout}"
    assert (f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout) is expect_current
    assert ("[dry-run] git fetch --depth 1" in res_dry.stdout) is (not expect_current)

    rc_doc, doc_data = _run_doctor_script_json(mirror_doctor, dry_home, dry_doc_bin)
    if expect_current:
        assert rc_doc == 0, f"Doctor failed on clean 25-file fixture: {doc_data}"
        assert doc_data["verdict"] == "PASS"
        assert doc_data["fail_count"] == 0
    else:
        assert rc_doc != 0, f"Doctor falsely passed case {case}: {doc_data}"
        assert doc_data["verdict"] == "FAIL"
        assert expect_doctor_failure is not None
        assert any(expect_doctor_failure in msg for msg in doc_data["failures"]), (
            f"case={case}: expected {expect_doctor_failure!r} in {doc_data['failures']}"
        )
        # Non-route drift cases must NOT blame dispatch_route.py!
        if case not in ("mode_0644_to_0755_route", "mode_0644_to_0744_route_owner_exec"):
            assert not any("dispatch_route.py drift" in msg for msg in doc_data["failures"]), (
                f"case={case}: unexpected route failure: {doc_data['failures']}"
            )

    # 2. Non-dry installer: short-circuits ONLY when clean; otherwise repairs & passes doctor!
    live_home, live_doc_bin, live_plugin, live_stamp = _seed_plugin_home(f"live_{case}")
    res_live = _run_installer_plugin_fn(
        fake_home=live_home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res_live.returncode == 0, f"stderr={res_live.stderr}\nstdout={res_live.stdout}"
    assert (f"already at pinned 3.4.0@{commit_sha}" in res_live.stdout) is expect_current
    assert (f"Installed & verified agy-sota-practice 3.4.0@{commit_sha}" in res_live.stdout) is (
        not expect_current
    )
    assert live_stamp.read_text(encoding="utf-8").strip() == commit_sha
    assert (live_plugin / ROUTE_REL).read_bytes() == route_bytes
    assert ((live_plugin / EXEC_REL).stat().st_mode & stat.S_IXUSR) != 0
    assert ((live_plugin / HOOKS_REL).stat().st_mode & stat.S_IXUSR) != 0

    # 3. Restored / converged clean fixture MUST PASS BOTH dry-run installer AND doctor again!
    res_post_dry = _run_installer_plugin_fn(
        fake_home=live_home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_post_dry.returncode == 0
    assert f"already at pinned 3.4.0@{commit_sha}" in res_post_dry.stdout
    rc_post_doc, post_doc_data = _run_doctor_script_json(mirror_doctor, live_home, live_doc_bin)
    assert rc_post_doc == 0, f"Doctor failed after restore for {case}: {post_doc_data}"
    assert post_doc_data["verdict"] == "PASS"


def test_raw_tree_guard_defeats_git_autocrlf_attributes_filemode_and_excludes_traps(
    tmp_path: Path,
) -> None:
    """Prove raw python3 -IB verifier defeats all 3 Apple Git write-tree false-green traps."""
    upstream, commit_sha, tree_sha, route_sha256, _route_bytes = (
        _create_synthetic_25file_upstream_repo(tmp_path)
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )

    home, doc_bin = _seed_clean_doctor_home(tmp_path / "hostile_git_env_home")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(staged_plugin, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")

    # Configure hostile user Git config (core.autocrlf=input, core.filemode=false, excludesFile)
    # AND explicit text .gitattributes in an outer Git repository.
    excludes_file = home / ".gitignore_global"
    excludes_file.write_text(".DS_Store\n*.pyc\n__pycache__/\n", encoding="utf-8")
    (home / ".gitconfig").write_text(
        f"[core]\n\tautocrlf = input\n\tfilemode = false\n\texcludesfile = {excludes_file}\n",
        encoding="utf-8",
    )

    def _naive_git_write_tree(
        target_dir: Path,
        *,
        autocrlf: str = "false",
        filemode: bool = True,
        force: bool = False,
        seeded: bool = False,
        with_text_attr: bool = False,
    ) -> str:
        git_base = tmp_path / f"probe_{autocrlf}_{filemode}_{force}_{seeded}_{with_text_attr}.git"
        if git_base.exists():
            shutil.rmtree(git_base)
        idx = tmp_path / "probe.index"
        idx.unlink(missing_ok=True)
        init_env = {
            **_CLEAN_GIT_ENV,
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
        }
        subprocess.run(
            [GIT_BIN, "init", "--quiet", "--bare", "--object-format=sha1", str(git_base)],
            env=init_env,
            check=True,
        )
        env = {
            **init_env,
            "GIT_DIR": str(git_base),
            "GIT_WORK_TREE": str(target_dir),
            "GIT_INDEX_FILE": str(idx),
        }
        if with_text_attr:
            (git_base / "info").mkdir(exist_ok=True)
            (git_base / "info" / "attributes").write_text("*.md text eol=lf\n", encoding="utf-8")
        if seeded:
            # Copy clean objects from upstream repo so read-tree can seed from tree_sha.
            subprocess.run(
                [GIT_BIN, "fetch", "--quiet", str(upstream), commit_sha], env=env, check=True
            )
            subprocess.run([GIT_BIN, "read-tree", tree_sha], env=env, check=True)
        add_cmd = [
            GIT_BIN,
            "-c",
            f"core.autocrlf={autocrlf}",
            "-c",
            f"core.filemode={'true' if filemode else 'false'}",
            "-c",
            f"core.excludesFile={excludes_file}",
            "add",
            "-A",
        ]
        if force:
            add_cmd.append("--force")
        subprocess.run([*add_cmd, "--", "."], cwd=target_dir, env=env, check=True)
        return subprocess.check_output([GIT_BIN, "write-tree"], env=env, text=True).strip()

    # Trap 1: CRLF in rules/sota-harness-guardrails.md -> naive git with autocrlf=input OR text
    # .gitattributes falsely yields clean tree_sha, whereas our installer & doctor FAIL CLOSED.
    md_file = plugin_dir / "rules" / "sota-harness-guardrails.md"
    orig_md = md_file.read_bytes()
    md_file.write_bytes(orig_md.replace(b"\n", b"\r\n"))
    assert _naive_git_write_tree(plugin_dir, autocrlf="input", force=True) == tree_sha
    assert _naive_git_write_tree(plugin_dir, force=True, with_text_attr=True) == tree_sha
    res_crlf = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert f"already at pinned 3.4.0@{commit_sha}" not in res_crlf.stdout
    rc_crlf_doc, doc_crlf = _run_doctor_script_json(mirror_doctor, home, doc_bin)
    assert rc_crlf_doc != 0
    assert any("raw plugin tree drift" in m for m in doc_crlf["failures"])
    md_file.write_bytes(orig_md)

    # Trap 2: Mode flips in BOTH directions under core.fileMode=false -> seeded git write-tree
    # falsely yields clean tree_sha, whereas our installer & doctor FAIL CLOSED.
    for mut_path, orig_mode, bad_mode in (
        (plugin_dir / EXEC_REL, 0o755, 0o644),
        (plugin_dir / "README.md", 0o644, 0o755),
    ):
        mut_path.chmod(bad_mode)
        assert (
            _naive_git_write_tree(plugin_dir, filemode=False, force=True, seeded=True) == tree_sha
        )
        res_mode = _run_installer_plugin_fn(
            fake_home=home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=upstream,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert f"already at pinned 3.4.0@{commit_sha}" not in res_mode.stdout
        rc_mode_doc, doc_mode = _run_doctor_script_json(mirror_doctor, home, doc_bin)
        assert rc_mode_doc != 0
        assert any("raw plugin tree drift" in m for m in doc_mode["failures"])
        mut_path.chmod(orig_mode)

    # Trap 3: Extra .gitignore-matched file (ignored.pyc) -> unforced git add -A omits it and
    # falsely yields clean tree_sha, whereas our installer & doctor FAIL CLOSED.
    extra_pyc = plugin_dir / "ignored.pyc"
    extra_pyc.write_bytes(b"ignored-bytecode\n")
    assert _naive_git_write_tree(plugin_dir, force=False) == tree_sha
    res_extra = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert f"already at pinned 3.4.0@{commit_sha}" not in res_extra.stdout
    rc_extra_doc, doc_extra = _run_doctor_script_json(mirror_doctor, home, doc_bin)
    assert rc_extra_doc != 0
    assert any("raw plugin tree drift" in m for m in doc_extra["failures"])
    extra_pyc.unlink()

    # Restored clean fixture passes both installer dry-run and doctor!
    rc_clean_doc, _ = _run_doctor_script_json(mirror_doctor, home, doc_bin)
    assert rc_clean_doc == 0


def test_synthetic_100644_pre_tool_mode_gain_0644_to_0755_fails_closed(tmp_path: Path) -> None:
    """Synthetic control: when Git tree expects pre_tool_fail_closed.py=100644, 0755 fails."""
    upstream, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path, pre_tool_mode=0o644
    )
    staged_plugin = upstream / "plugins" / "agy-sota-practice"
    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    home, doc_bin = _seed_clean_doctor_home(tmp_path / "home_100644")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(staged_plugin, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")

    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0
    (plugin_dir / EXEC_REL).chmod(0o755)
    res_dry = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert f"already at pinned 3.4.0@{commit_sha}" not in res_dry.stdout
    rc_doc, doc_data = _run_doctor_script_json(mirror_doctor, home, doc_bin)
    assert rc_doc != 0
    assert any("raw plugin tree drift" in m for m in doc_data["failures"])
    (plugin_dir / EXEC_REL).chmod(0o644)
    assert _run_doctor_script_json(mirror_doctor, home, doc_bin)[0] == 0


def test_git_tree_directory_sort_order_parity_hyphen_dot_slash(tmp_path: Path) -> None:
    """Verify exact Git tree ordering: `foo-bar` < `foo.txt` < `foo/` (subdirectory sorted as /)."""
    upstream = tmp_path / "sort_order_upstream"
    plugin_src = upstream / "plugins" / "agy-sota-practice"
    route_bytes = b"#!/usr/bin/env python3\n"
    for rel, data in (
        ("plugin.json", b'{"name":"agy-sota-practice","version":"3.4.0"}\n'),
        (ROUTE_REL.as_posix(), route_bytes),
        ("foo-bar", b"hyphen-file\n"),
        ("foo.txt", b"dot-file\n"),
        ("foo/nested.txt", b"subdir-file\n"),
    ):
        dst = plugin_src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(0o644)

    git_env = {
        **_CLEAN_GIT_ENV,
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.local",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.local",
    }
    subprocess.run([GIT_BIN, "-C", str(upstream), "init", "-q"], env=git_env, check=True)
    subprocess.run([GIT_BIN, "-C", str(upstream), "add", "."], env=git_env, check=True)
    subprocess.run(
        [GIT_BIN, "-C", str(upstream), "commit", "-q", "-m", "sort order fixture"],
        env=git_env,
        check=True,
    )
    commit_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD"], env=git_env, text=True
    ).strip()
    tree_sha = subprocess.check_output(
        [GIT_BIN, "-C", str(upstream), "rev-parse", "HEAD:plugins/agy-sota-practice"],
        env=git_env,
        text=True,
    ).strip()
    route_sha256 = hashlib.sha256(route_bytes).hexdigest()

    home, doc_bin = _seed_clean_doctor_home(tmp_path / "home_sort")
    plugin_dir = home / ".gemini/config/plugins/agy-sota-practice"
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    shutil.copytree(plugin_src, plugin_dir)
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")

    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)
    res_dry = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=mock_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=True,
    )
    assert res_dry.returncode == 0
    assert f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout

    mirror_doctor = _create_mirrored_doctor(
        tmp_path,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
    )
    rc_doc, doc_data = _run_doctor_script_json(mirror_doctor, home, doc_bin)
    assert rc_doc == 0, f"Doctor failed Git sort-order parity fixture: {doc_data}"
    assert doc_data["verdict"] == "PASS"


@pytest.mark.parametrize(
    ("mut_kind", "install_extra_cmd"),
    [
        ("drop_exec_on_pre_tool", 'chmod 0644 "${dst}/scripts/pre_tool_fail_closed.py"'),
        ("leave_ds_store", 'printf "junk\\n" > "${dst}/.DS_Store"'),
    ],
)
def test_refused_post_install_raw_tree_drift_rolls_back_cleanly(
    tmp_path: Path,
    mut_kind: str,
    install_extra_cmd: str,
) -> None:
    """Post-install finalize rejects mode drop (0755->0644) & extra files and rolls back."""
    upstream, commit_sha, tree_sha, route_sha256, _ = _create_synthetic_25file_upstream_repo(
        tmp_path
    )
    home = tmp_path / f"home_{mut_kind}"
    live_dir = home / ".gemini/config/plugins/agy-sota-practice"
    (live_dir / ROUTE_REL.parent).mkdir(parents=True)
    (live_dir / "plugin.json").write_text('{"name":"agy-sota-practice","version":"3.4.0"}\n')
    prev_bytes = b"# previous-payload\n"
    (live_dir / ROUTE_REL).write_bytes(prev_bytes)
    (live_dir / ROUTE_REL).chmod(0o644)
    stamp = home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    stamp.parent.mkdir(parents=True)
    stamp.write_text(OLDER_STAMP + "\n")

    bad_bin = tmp_path / f"bad_bin_{mut_kind}"
    bad_bin.mkdir()
    agy = bad_bin / "agy"
    agy.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "validate" ]; then\n'
        "  printf '{\"findings\":[]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "plugin" ] && [ "${2:-}" = "install" ]; then\n'
        '  src="${3:?}"\n'
        '  dst="${HOME}/.gemini/config/plugins/agy-sota-practice"\n'
        '  rm -rf "${dst}" && mkdir -p "${dst}" && cp -Rp "${src}/." "${dst}/"\n'
        f"  {install_extra_cmd}\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    agy.chmod(0o755)

    res = _run_installer_plugin_fn(
        fake_home=home,
        workdir=tmp_path,
        mock_bin=bad_bin,
        upstream_repo=upstream,
        version="3.4.0",
        commit_sha=commit_sha,
        tree_sha=tree_sha,
        route_sha256=route_sha256,
        dry_run=False,
    )
    assert res.returncode != 0
    assert "restored previous copy" in res.stderr
    assert (live_dir / ROUTE_REL).read_bytes() == prev_bytes
    assert stamp.read_text(encoding="utf-8").strip() == OLDER_STAMP
    assert not (home / ".local/state/mac-sota/agy-sota-practice.lock").exists()
