"""Cut over an installer-owned OmniRoute job while its rollback inputs are intact."""

import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape

HOME = Path.home()
DOMAIN = f"gui/{os.getuid()}"
AGENTS = HOME / "Library/LaunchAgents"
OLD = AGENTS / "org.omniroute.local.plist"
NEW = AGENTS / "org.bifrost.local.plist"
# Exact prior templates; render_template only XML-escapes and substitutes HOME.
LEGACY_SHA = "e3ee14a3cbae4e4716c09361b44a94fe731d9f0618d57d1aa60d8135cc0d1517"
PREVIOUS_BIFROST_SHA = "5be82144a330cc00cf34a4a5bed9f82180f3cf3cc26e2fd4495b7dac7a39a79d"


def ctl(*args, check=True):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)  # noqa: S607


def loaded(plist):
    result = ctl("print", f"{DOMAIN}/{plist.stem}", check=False)
    if result.returncode:
        if result.returncode != 113 and "Could not find service" not in result.stderr:
            raise ValueError(f"cannot determine launchd state for {plist.stem}")
        return ""
    fields = {line.strip() for line in result.stdout.splitlines()}
    if f"path = {plist}" not in fields:
        raise ValueError(f"unmanaged loaded job {plist.stem}")
    if plist == OLD and f"program = {HOME}/.local/share/mise/shims/omniroute" not in fields:
        raise ValueError("preserving loaded OmniRoute job with an unmanaged program")
    return result.stdout


def check_plist(plist, hashes):
    if not os.path.lexists(plist):
        return
    if plist.is_file() and not plist.is_symlink():
        normal = plist.read_bytes().replace(escape(str(HOME)).encode(), b"__HOME__")
        if hashlib.sha256(normal).hexdigest() in hashes:
            return
    raise ValueError(f"preserving unmanaged plist {plist}")


def wait_ready():
    for _ in range(120):
        status = loaded(NEW)
        pid = re.search(r"^\s*pid = (\d+)\s*$", status, re.MULTILINE)
        if pid:
            sockets = subprocess.run(
                ["lsof", "-nP", "-a", "-p", pid[1], "-iTCP", "-sTCP:LISTEN", "-Fn"],  # noqa: S607
                capture_output=True,
                text=True,
                check=False,
            )
            if sockets.returncode == 0 and "n127.0.0.1:8080" in sockets.stdout.splitlines():
                ping = subprocess.run(
                    [  # noqa: S607
                        "curl",
                        "--noproxy",
                        "*",
                        "-sS",
                        "--max-time",
                        "2",
                        "-o",
                        "/dev/null",
                        "-w",
                        "%{http_code}",
                        "http://127.0.0.1:8080/health",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if ping.returncode == 0 and ping.stdout.strip() == "200":
                    return
        time.sleep(0.25)
    raise ValueError("replacement did not own the healthy loopback listener")


def managed_files():
    base = HOME / ".local/share/mise"
    shim = base / "shims/omniroute"
    store = base / "installs/npm-omniroute/3.8.54"
    paths = []
    for entry in (shim, store, OLD, NEW, HOME / ".config/mise/config.toml"):
        if entry.parent.resolve() != HOME.resolve() / entry.parent.relative_to(HOME):
            raise ValueError(f"preserving redirected directory {entry.parent}")
    if os.path.lexists(store):
        # mise's npm backend uses lib/node_modules with npm and node_modules
        # with its other supported installers. Symlinks within this install are OK.
        package = store / "lib/node_modules/omniroute/package.json"
        if not package.is_file():
            package = store / "node_modules/omniroute/package.json"
        if (
            store.is_symlink()
            or not package.is_file()
            or not package.resolve().is_relative_to(store.resolve())
        ):
            raise ValueError(f"preserving unrecognized install {store}")
        meta = json.loads(package.read_bytes())
        if (meta.get("name"), meta.get("version")) != ("omniroute", "3.8.54"):
            raise ValueError(f"preserving unrecognized package {store}")
        paths.append(store)
    if os.path.lexists(shim):
        mise = shutil.which("mise") or str(HOME / ".local/bin/mise")
        if not Path(mise).is_file() or not shim.exists() or not shim.samefile(mise):
            raise ValueError(f"preserving unmanaged shim {shim}")
        if any(p.is_dir() and not p.is_symlink() and p != store for p in store.parent.glob("*")):
            raise ValueError("shim is shared with another OmniRoute installation")
        paths.append(shim)
    if OLD.exists():
        paths.append(OLD)
    return paths


def global_config_update():
    path = HOME / ".config/mise/config.toml"
    if not os.path.lexists(path):
        return path, None
    if path.is_symlink() or not path.is_file():
        raise ValueError("preserving unmanaged global mise config")
    lines = path.read_bytes().splitlines(keepends=True)
    tools = False
    output = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(b"["):
            tools = stripped == b"[tools]"
        if tools and not stripped.startswith(b"#") and b"omniroute" in stripped:
            if not re.fullmatch(rb"""["']npm:omniroute["']\s*=\s*["']3\.8\.54["']""", stripped):
                raise ValueError("preserving an unrecognized OmniRoute pin")
        else:
            output.append(line)
    return path, b"".join(output) if output != lines else None


def check_replacement_admitted(rendered):
    doc = plistlib.loads(rendered.read_bytes())
    if not isinstance(doc, dict):
        raise ValueError("replacement plist must be a dictionary")
    if doc.get("Disabled") is True or doc.get("RunAtLoad") is not True:
        raise ValueError(
            "replacement gateway org.bifrost.local is disabled before launch "
            "(pinned maximhq/bifrost transports/v2.7.0 lacks a release-supported control "
            "to disable the Codex WebSocket relay); refusing migration and preserving state"
        )
    args = doc.get("ProgramArguments") or []
    launcher = Path(args[0]) if args and isinstance(args[0], str) else None
    if launcher is None or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ValueError(
            "replacement gateway launcher missing or not executable; "
            "refusing migration and preserving existing state"
        )
    probe = subprocess.run(
        [str(launcher), "--check-admission"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout).strip() or "replacement gateway failed admission"
        raise ValueError(f"{detail}; refusing migration and preserving existing state")


def migrate(rendered, archive):
    check_replacement_admitted(rendered)
    check_plist(OLD, {LEGACY_SHA})
    new_bytes = rendered.read_bytes()
    new_hash = hashlib.sha256(
        new_bytes.replace(escape(str(HOME)).encode(), b"__HOME__")
    ).hexdigest()
    check_plist(NEW, {new_hash, PREVIOUS_BIFROST_SHA})
    old_loaded = loaded(OLD)
    new_loaded = loaded(NEW)
    if (old_loaded and not OLD.exists()) or (new_loaded and not NEW.exists()):
        raise ValueError("loaded job has no managed rollback plist")
    paths = managed_files()
    config, new_config = global_config_update()
    if (
        OLD.exists()
        and old_loaded
        and not os.access(HOME / ".local/share/mise/shims/omniroute", os.X_OK)
    ):
        raise ValueError("loaded OmniRoute job has no executable rollback shim")

    saved = []
    old_stopped = False
    new_stopped = False
    new_installed = False
    new_started = False
    config_changed = False
    if NEW.exists():
        shutil.copy2(NEW, archive / NEW.name)
    if new_config is not None:
        shutil.copy2(config, archive / "config.toml")
    try:
        if new_loaded:
            ctl("bootout", f"{DOMAIN}/{NEW.stem}")
            new_stopped = True
        shutil.copy2(rendered, archive / "replacement.plist")
        (archive / "replacement.plist").replace(NEW)
        new_installed = True
        ctl("bootstrap", DOMAIN, str(NEW))
        new_started = True
        wait_ready()
        if old_loaded:
            ctl("bootout", f"{DOMAIN}/{OLD.stem}")
            old_stopped = True
            if loaded(OLD):
                raise ValueError("OmniRoute is still registered")
        for path in paths:
            backup = archive / path.name
            path.rename(backup)
            saved.append((path, backup))
        if new_config is not None:
            staged = archive / "mise.config.new"
            shutil.copy2(config, staged)
            staged.write_bytes(new_config)
            staged.replace(config)
            config_changed = True
        if not loaded(NEW):
            raise ValueError("replacement exited during retirement")
    except BaseException:
        if config_changed:
            (archive / "config.toml").replace(config)
        for path, backup in reversed(saved):
            backup.rename(path)
        if old_stopped and not loaded(OLD):
            ctl("bootstrap", DOMAIN, str(OLD))
        if new_started and loaded(NEW):
            ctl("bootout", f"{DOMAIN}/{NEW.stem}")
        if new_installed:
            if (archive / NEW.name).exists():
                (archive / NEW.name).replace(NEW)
            else:
                NEW.unlink()
        if new_stopped:
            ctl("bootstrap", DOMAIN, str(NEW))
        raise


def main():
    rendered = Path(sys.argv[1])
    check_replacement_admitted(rendered)
    state = HOME / ".local/state/mac-sota/retired-launchagents"
    state.mkdir(parents=True, exist_ok=True)
    with (state / ".gateway.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        archive = Path(tempfile.mkdtemp(prefix="omniroute-", dir=state))
        try:
            migrate(rendered, archive)
        except BaseException:
            print(f"Migration recovery directory: {archive}", file=sys.stderr)
            raise
        print(f"Retired managed OmniRoute files to {archive}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
