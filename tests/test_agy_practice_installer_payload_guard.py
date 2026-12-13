"""Isolated temp-HOME payload & Git executable-bit guard tests for agy-sota-practice installer.

Exercises the actual `resolve_python_bin`, `read_plugin_version`, `is_agy_practice_plugin_pinned`,
`install_agy_practice_plugin` (both `DRY_RUN=true` and `DRY_RUN=false`), and the post-install
`git -c core.filemode=true diff --no-index --quiet --no-ext-diff` check from
`scripts/install-mac-foundation.sh` with writable per-test `cwd` and `HOME`, zero real HOME writes,
zero network, and zero live `chmod`/install/restamp mutations.

Note: Mode checks enforce Git's executable-bit identity (`100644` vs `100755`, i.e., owner-execute
bit `0o100`), matching `git -c core.filemode=true diff --no-index`, and do not claim full POSIX
permission equality.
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

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "scripts" / "install-mac-foundation.sh"
BASH_BIN = "/bin/bash"
GIT_BIN = shutil.which("git") or "/usr/bin/git"
ROUTE_REL = Path("skills/cross-session-handoff/scripts/dispatch_route.py")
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


def test_signed_agy_pr85_25file_plugin_tree_executable_identity_control(tmp_path: Path) -> None:
    """When local AGY checkout holds signed PR #85, verify exact 25-file tree & Git mode parity."""
    agy_gov = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))[
        "agy_governance"
    ]
    commit_sha = agy_gov["practice_plugin_commit_sha"]
    tree_sha = agy_gov["practice_plugin_tree_sha"]
    route_sha256 = agy_gov["practice_plugin_dispatch_route_sha256"]

    candidates = [
        Path(os.environ["AGY_SOTA_CONVERGENCE_REPO"]).expanduser()
        if os.environ.get("AGY_SOTA_CONVERGENCE_REPO")
        else None,
        REPO_ROOT.parent / "agy-sota-convergence",
        REPO_ROOT.parent.parent / "agy-sota-convergence",
        Path.home() / "Documents" / "agy-sota-convergence",
    ]
    agy_repo: Path | None = None
    for cand in candidates:
        if cand is None or not cand.is_dir():
            continue
        probe = subprocess.run(
            [GIT_BIN, "-C", str(cand), "cat-file", "-t", commit_sha],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip() == "commit":
            agy_repo = cand
            break
    if agy_repo is None:
        pytest.skip(f"local AGY Git object {commit_sha} absent; signed 25-file control unverified")

    staged = tmp_path / "staged"
    copy_home = tmp_path / "home_pr85"
    live = copy_home / ".gemini/config/plugins/agy-sota-practice"
    stamp = copy_home / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    stamp.parent.mkdir(parents=True)
    stamp.write_text(commit_sha + "\n")

    raw_tree = subprocess.check_output(
        [GIT_BIN, "-C", str(agy_repo), "ls-tree", "-rz", f"{commit_sha}:plugins/agy-sota-practice"],
        env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin"},
    )
    paths: list[str] = []
    for entry in raw_tree.split(b"\0"):
        if not entry:
            continue
        meta, rel = entry.decode("utf-8").split("\t", 1)
        mode, kind, oid = meta.split()
        assert mode in ("100644", "100755") and kind == "blob"
        blob = subprocess.check_output(
            [GIT_BIN, "-C", str(agy_repo), "cat-file", "blob", oid],
            env={**_CLEAN_GIT_ENV, "PATH": "/usr/bin:/bin"},
        )
        for root in (staged, live):
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)
            dst.chmod(int(mode[-3:], 8))
        paths.append(rel)
    assert len(paths) == 25
    target = live / ROUTE_REL
    original = target.read_bytes()
    assert hashlib.sha256(original).hexdigest() == route_sha256
    assert (target.stat().st_mode & 0o777) == 0o644

    mock_bin = tmp_path / "mock_bin"
    _write_mock_agy(mock_bin)

    def _assert_state(expect_current: bool, expect_diff_rc: int, content_matches: int) -> None:
        filecmp.clear_cache()
        assert (
            sum(filecmp.cmp(staged / p, live / p, shallow=False) for p in paths) == content_matches
        )
        assert _git_filemode_diff_rc(staged, live, tmp_path) == expect_diff_rc
        res_dry = _run_installer_plugin_fn(
            fake_home=copy_home,
            workdir=tmp_path,
            mock_bin=mock_bin,
            upstream_repo=agy_repo,
            version="3.4.0",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            route_sha256=route_sha256,
            dry_run=True,
        )
        assert res_dry.returncode == 0
        assert (f"already at pinned 3.4.0@{commit_sha}" in res_dry.stdout) is expect_current

    _assert_state(True, 0, 25)
    target.chmod(0o755)
    _assert_state(False, 1, 25)
    target.chmod(0o600)
    _assert_state(True, 0, 25)
    target.chmod(0o644)
    _assert_state(True, 0, 25)
    target.write_bytes(original + b"\n")
    _assert_state(False, 1, 24)
    target.write_bytes(original)
    _assert_state(True, 0, 25)
