"""Exercise the signed public foundation on one disposable GitHub-hosted Mac."""

import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

REVISION = "91a499ff3082d1979205d51b5f2e06163d2753b6"
TREE = "1a045537c6833da5f897186c7820c0bead3ecbac"
PORTS = (9200, 8080, 20128, 4001, 4002, 7496, 7497, 8796, 8798, 9223)
LABELS = (
    "org.xerj.local",
    "org.xerj.node",
    "org.bifrost.local",
    "org.omniroute.local",
    "local.knowledge.ollama",
)
PLUGINS = (
    "creative-av-sota-mcp",
    "general-research-rag",
    "noesis-remote-bridge",
    "touchdesigner-sota-mcp",
)
TEMP = Path(os.environ["RUNNER_TEMP"]).resolve()
PROFILE = TEMP / "foundation-profile"
BACKUP = TEMP / "foundation-baseline"
EVIDENCE = TEMP / "apple-silicon-evidence" / "receipt.json"
DOMAIN = f"gui/{os.getuid()}"
SOURCE = Path.cwd()
record = json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {}


def save():
    EVIDENCE.parent.mkdir(mode=0o700, exist_ok=True)
    EVIDENCE.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def command(args, env=None):
    # Callers supply argument vectors using the signed checkout and guest-owned files.
    return subprocess.run(  # noqa: S603
        args,
        check=False,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )


def required(args, env=None):
    result = command(args, env)
    if result.returncode:
        raise RuntimeError(f"exit {result.returncode} from {Path(args[0]).name}")
    return result.stdout.strip()


def check(condition, text):
    if not condition:
        raise RuntimeError(text)


def restricted(path):
    return path.name.startswith(".env") or path.name.lower() in {
        "age.txt",
        "config.json",
        "auth.json",
        "token",
        "tokens",
        "tokens.json",
    }


def digest(path):
    if restricted(path):
        raise RuntimeError("unexpected protected file in synthetic baseline")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def job(label):
    result = command(["launchctl", "print", f"{DOMAIN}/{label}"])
    pid = re.search(r"^\s*pid = (\d+)$", result.stdout, re.MULTILINE)
    return {"loaded": result.returncode == 0, "pid": int(pid[1]) if pid else None}


def listeners():
    result = {str(p): [] for p in PORTS}
    for line in required(["netstat", "-an", "-p", "tcp"]).splitlines():
        fields = line.split()
        if len(fields) < 6 or fields[5] != "LISTEN":
            continue
        local, _, port = fields[3].rpartition(".")
        if port in result:
            result[port].append(local)
    return {port: sorted(ips) for port, ips in result.items()}


def service_state():
    disabled = required(["launchctl", "print-disabled", DOMAIN])
    return {
        "loaded": {name: job(name)["loaded"] for name in LABELS},
        "overrides": sorted(
            line.strip()
            for line in disabled.splitlines()
            if any(f'"{name}"' in line for name in LABELS)
        ),
        "listeners": listeners(),
    }


def platform():
    record.update(
        {
            "revision": REVISION,
            "tree": TREE,
            "arch": os.uname().machine,
            "uid": os.getuid(),
            "image": os.environ.get("ImageVersion"),  # noqa: SIM112 - GitHub runner variable
            "macos": required(["sw_vers", "-productVersion"]),
            "available_bytes": shutil.disk_usage(TEMP).free,
        }
    )
    save()
    check(
        os.environ.get("RUNNER_KIND") == "github-hosted"
        and record["arch"] == "arm64"
        and os.getuid() > 0,
        "runner identity mismatch",
    )
    check(
        required(["git", "rev-parse", "HEAD"]) == REVISION
        and required(["git", "rev-parse", "HEAD^{tree}"]) == TREE,
        "signed source mismatch",
    )
    rc = command(["launchctl", "print", DOMAIN]).returncode
    record["gui_domain_exit"] = rc
    save()
    check(rc == 0, "GUI domain unavailable")
    label = "org.foundation-qualification.gui-probe"
    check(not job(label)["loaded"], "probe label occupied")
    path = TEMP / "gui-probe.plist"
    path.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": ["/usr/bin/true"]}))
    try:
        required(["launchctl", "bootstrap", DOMAIN, str(path)])
        check(job(label)["loaded"], "GUI probe did not register")
    finally:
        if job(label)["loaded"]:
            required(["launchctl", "bootout", f"{DOMAIN}/{label}"])
    check(not job(label)["loaded"], "GUI probe still registered")
    record["gui_register_and_remove"] = True
    record["initial_services"] = service_state()
    save()
    check(
        not any(record["initial_services"]["loaded"].values()),
        "managed service present at entry",
    )
    check(
        not any(record["initial_services"]["listeners"].values()),
        "target port in use at entry",
    )


def baseline_inventory(root):
    # Called only on the synthetic pre-install home and its restored copy.
    entries = {}
    for parent, directories, names in os.walk(root, followlinks=False):
        for name in sorted(directories + names):
            path = Path(parent) / name
            mode = path.lstat().st_mode
            item = {"mode": stat.S_IMODE(mode)}
            if stat.S_ISLNK(mode):
                item.update(type="link", target=os.readlink(path))
            elif stat.S_ISREG(mode):
                item.update(type="file", sha256=digest(path))
            else:
                item.update(type="directory")
            entries[str(path.relative_to(root))] = item
    return entries


def case_environment():
    return {
        "HOME": str(PROFILE),
        "CFFIXED_USER_HOME": str(PROFILE),
        "USER": os.environ["USER"],
        "LOGNAME": os.environ["USER"],
        "PATH": f"{PROFILE}/.local/share/mise/shims:{PROFILE}/.local/bin:" + os.environ["PATH"],
        "TMPDIR": str(TEMP) + "/",
        "LANG": "en_US.UTF-8",
        "SHELL": "/bin/bash",
        "CI": "true",
        "GIT_TERMINAL_PROMPT": "0",
        "MISE_AGY_VERSION": "1.5.22",
        "MISE_TRUSTED_CONFIG_PATHS": str(SOURCE),
        "MAC_BROKER_PORTS": "0",
        "NOESIS_TAILSCALE_HOST": "noesis.example.ts.net",
        "XERJ_DISABLE_FEEDBACK": "true",
        "PROMPTFOO_DISABLE_TELEMETRY": "1",
        "PROMPTFOO_DISABLE_REMOTE_GENERATION": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def doctor_counts(text):
    match = re.search(r"PASS=(\d+)\s+WARN=(\d+)\s+FAIL=(\d+)", text)
    return [int(x) for x in match.groups()] if match else None


def run_case(name, args, env):
    started = time.monotonic()
    result = command(args, env)
    # The installer can create an ephemeral age identity. Publish only fixed
    # stage names, numeric counts and whitelisted diagnostic classes.
    stages = (
        "Starting macOS",
        "Installing pinned",
        "codebase-memory-mcp",
        "Downloading and verifying xerj",
        "Installing general-research-rag",
        "Installing loopback-only",
        "Staged disabled LaunchAgent",
        "Running post-install verification",
        "Foundation bootstrap complete",
        "failed readiness verification",
        "Restored fallback",
    )
    errors = (
        "HTTP 403",
        "HTTP 404",
        "HTTP 429",
        "Permission denied",
        "No space left",
        "rate limit",
        "checksum",
        "could not resolve",
        "timed out",
        "not found",
        "command not found",
        "certificate",
        "No such file",
        "untrusted",
        "not trusted",
        "not available",
        "failed to install",
        "no matching",
    )
    report = {
        "exit": result.returncode,
        "seconds": round(time.monotonic() - started, 2),
        "doctor_pass_warn_fail": doctor_counts(result.stdout),
        "stages": [s for s in stages if s.lower() in result.stdout.lower()],
        "diagnostic_classes": [s for s in errors if s.lower() in result.stdout.lower()],
        "http_statuses": sorted(
            set(
                re.findall(
                    r"(?:HTTP(?:/[.\d]+)?\s+|error:\s*)([45]\d\d)\b",
                    result.stdout,
                    re.IGNORECASE,
                )
            )
        ),
    }
    # Map failures back to public source messages without logging dynamic values.
    source_errors = []
    for path in (
        "scripts/install-mac-foundation.sh",
        "scripts/doctor-mac-foundation.sh",
    ):
        for line_no, line in enumerate((SOURCE / path).read_text().splitlines(), 1):
            for match in re.finditer(r'\b(?:die|warn|fail)\s+"([^"$\\]{12,})', line):
                if match[1].strip() in result.stdout:
                    source_errors.append(f"{path}:{line_no}")
    report["matching_source_diagnostics"] = sorted(set(source_errors))
    report["launchctl_errors"] = sorted(
        set(re.findall(r"(?i)(?:bootstrap|boot-out|bootout) failed: (\d{1,3})", result.stdout))
    )
    report["restored_working_fallback"] = "Restored working fallback LaunchAgent" in result.stdout
    report["rollback_readiness_failed"] = (
        "Rollback verification failed for fallback LaunchAgent" in result.stdout
    )
    record[name] = report
    save()
    return result


def provider_state(env):
    available = [name for name in LABELS[:2] if job(name)["loaded"]]
    health = command(
        [
            "curl",
            "--noproxy",
            "*",
            "--max-time",
            "5",
            "-s",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            "http://127.0.0.1:9200/health/ready",
        ],
        env,
    )
    socket = command(["lsof", "-nP", "-iTCP:9200", "-sTCP:LISTEN", "-Fpcn"], env)
    pids = sorted(int(x[1:]) for x in socket.stdout.splitlines() if re.fullmatch(r"p\d+", x))
    pid = job(available[0])["pid"] if len(available) == 1 else None
    hosts = listeners()["9200"]
    return {
        "labels": available,
        "listener_pids": pids,
        "launchd_pid": pid,
        "loopback": hosts,
        "http": health.stdout.strip(),
        "ready": len(available) == 1
        and pid in pids
        and hosts == ["127.0.0.1"]
        and health.returncode == 0
        and health.stdout.strip() == "200",
    }


def check_installed(env):
    result = {}
    roots = PROFILE / ".gemini/config/plugins"
    for name in PLUGINS:
        p = command(["agy", "plugin", "validate", "--strict", "--json", str(roots / name)], env)
        try:
            findings = len(json.loads(p.stdout)["findings"])
        except (KeyError, ValueError, TypeError):
            findings = None
        result[name] = {"exit": p.returncode, "findings": findings}
    practice = roots / "agy-sota-practice"
    files = [p for p in practice.rglob("*") if p.is_file()] if practice.is_dir() else []
    practice_hash = hashlib.sha256()
    for path in sorted(files):
        practice_hash.update(str(path.relative_to(practice)).encode() + b"\0")
        practice_hash.update(str(stat.S_IMODE(path.stat().st_mode)).encode() + b"\0")
        check(not restricted(path), "unexpected protected name in public practice package")
        practice_hash.update(path.read_bytes())
    stamp = PROFILE / ".local/state/mac-sota/agy-sota-practice.commit-sha"
    practice_pin_ok = (
        stamp.is_file() and stamp.read_text().strip() == "c1a18e7c876a37e34ef5f5e8e4b68a7d6af2edec"
    )
    declaration = practice / "plugin.json"
    practice_version_ok = (
        declaration.is_file() and json.loads(declaration.read_text()).get("version") == "3.4.0"
    )
    bifrost = PROFILE / "Library/LaunchAgents/org.bifrost.local.plist"
    values = {}
    if bifrost.exists():
        plist = plistlib.loads(bifrost.read_bytes())
        values = {k: plist.get(k) for k in ("Disabled", "RunAtLoad", "KeepAlive")}
    admission = command(["python3", "-I", "scripts/launch_bifrost.py", "--check-admission"], env)
    parity = command(["python3", "scripts/check_upstream_drift.py", "--check-parity"], env)
    manifest = command(["python3", "scripts/sync_mac_manifest.py", "--check"], env)
    return {
        "plugins": result,
        "practice_files": len(files),
        "practice_digest": practice_hash.hexdigest(),
        "practice_pin_ok": practice_pin_ok,
        "practice_version_ok": practice_version_ok,
        "bifrost_plist": values,
        "bifrost_admission_exit": admission.returncode,
        "parity_exit": parity.returncode,
        "parity_53": "pins=53" in parity.stdout,
        "manifest_exit": manifest.returncode,
        "expected_corpus": "594d1e0e6a74c976d298ece1297ef5c95f0484108a61eddba259d40d388d3913"
        in manifest.stdout,
        "services": service_state(),
        "xerj": provider_state(env),
    }


def exercise_recovery(env):
    before = provider_state(env)
    if not before["ready"] or before["labels"] != ["org.xerj.local"]:
        record["transition"] = {"result": "unmeasured", "before": before}
        save()
        return
    agents = PROFILE / "Library/LaunchAgents"
    fallback = agents / "org.xerj.local.plist"
    candidate = agents / "org.xerj.node.plist"
    check(not candidate.exists(), "unexpected native plist")
    original_sha, original_mode = (
        digest(fallback),
        stat.S_IMODE(fallback.stat().st_mode),
    )
    params = plistlib.loads(fallback.read_bytes())
    params["Label"] = "org.xerj.node"
    # A regular file cannot serve as this candidate's database directory.
    unavailable = TEMP / "unavailable-data-directory"
    unavailable.write_text("disposable storage control\n")
    argv = list(params["ProgramArguments"])
    argv[argv.index("--data-dir") + 1] = str(unavailable)
    params["ProgramArguments"] = argv
    params["KeepAlive"] = False
    candidate.write_bytes(plistlib.dumps(params))
    try:
        rc = run_case(
            "unavailable_candidate",
            [
                "/bin/bash",
                "scripts/install-mac-foundation.sh",
                "--with-launchd",
                "--skip-runtimes",
                "--skip-uv-sync",
                "--skip-doctor",
            ],
            env,
        )
        after = provider_state(env)
        ok = (
            rc.returncode != 0
            and "failed readiness verification" in rc.stdout
            and after["ready"]
            and after["labels"] == before["labels"]
            and digest(fallback) == original_sha
            and stat.S_IMODE(fallback.stat().st_mode) == original_mode
        )
        record["transition"] = {
            "result": "pass" if ok else "fail",
            "before": before,
            "after": after,
            "fallback_sha256": original_sha,
            "fallback_mode": oct(original_mode),
        }
        save()
    finally:
        candidate.unlink(missing_ok=True)


def qualify():
    check(record.get("gui_register_and_remove") is True, "platform check missing")
    check(not PROFILE.exists() and not BACKUP.exists(), "qualification directory occupied")
    PROFILE.mkdir(mode=0o700)
    charter = PROFILE / ".agents/CHARTER.md"
    charter.parent.mkdir()
    charter.write_text("Prior user charter for the restore check.\n")
    (PROFILE / "prior-charter").symlink_to(".agents/CHARTER.md")
    # Reuse the published AGY prerequisite installed on this disposable VM.
    agy_install = Path(required(["mise", "where", "agy@1.5.22"]))
    tool = PROFILE / ".local/share/mise/installs/agy/1.5.22"
    tool.parent.mkdir(parents=True)
    tool.symlink_to(agy_install, target_is_directory=True)
    env = case_environment()
    resolver = required(["mise", "which", "agy"], env)
    check(
        required(["agy", "--version"], env) == "1.5.22"
        and required([resolver, "--version"], env) == "1.5.22",
        "AGY version mismatch",
    )
    record["prerequisites"] = {
        "just": required(["just", "--version"], env),
        "agy": "1.5.22",
        "mise": required(["mise", "--version"], env),
        "agy_mise": "1.5.22",
    }
    check(record["prerequisites"]["just"] == "just 1.59.0", "just pin mismatch")
    before_doctor = run_case(
        "baseline_doctor", ["/bin/bash", "scripts/doctor-mac-foundation.sh"], env
    )
    # Record the true baseline after any read-only diagnostic tool initialization.
    baseline = baseline_inventory(PROFILE)
    required(["ditto", str(PROFILE), str(BACKUP)])
    check(baseline_inventory(BACKUP) == baseline, "backup differs from baseline")
    check(not (SOURCE / ".venv").exists(), "checkout had an existing environment")
    try:
        first = run_case("full_bootstrap", ["just", "bootstrap-full"], env)
        record["installed"] = check_installed(env)
        save()
        if first.returncode == 0:
            exercise_recovery(env)
            record["repeat_entry"] = provider_state(env)
            save()
            repeat = run_case("repeat_bootstrap", ["just", "bootstrap-full"], env)
            second = check_installed(env)
            record["repeat_xerj"] = second["xerj"]
            if repeat.returncode != 0 and not second["xerj"]["labels"]:
                prior_plist = PROFILE / "Library/LaunchAgents/org.xerj.local.plist"
                native_retry = command(["launchctl", "bootstrap", DOMAIN, str(prior_plist)], env)
                deadline = time.monotonic() + 15
                while native_retry.returncode == 0 and time.monotonic() < deadline:
                    if provider_state(env)["ready"]:
                        break
                    time.sleep(0.5)
                record["manual_re_registration"] = {
                    "native_exit": native_retry.returncode,
                    "observed": provider_state(env),
                }
                save()
            record["repeat_stable"] = (
                repeat.returncode == 0
                and second["practice_files"] == 25
                and second["practice_digest"] == record["installed"]["practice_digest"]
                and second["plugins"] == record["installed"]["plugins"]
                and second["xerj"]["ready"]
            )
            save()
    finally:
        for name in LABELS:
            if job(name)["loaded"]:
                required(["launchctl", "bootout", f"{DOMAIN}/{name}"])
        retired = TEMP / "retired-foundation-test-profile"
        PROFILE.rename(retired)
        required(["ditto", str(BACKUP), str(PROFILE)])
        if (SOURCE / ".venv").exists():
            (SOURCE / ".venv").rename(TEMP / "retired-foundation-project-venv")
        paths_match = baseline_inventory(PROFILE) == baseline
        after_doctor = run_case(
            "restored_doctor", ["/bin/bash", "scripts/doctor-mac-foundation.sh"], env
        )
        state = service_state()
        doctor_match = before_doctor.returncode == after_doctor.returncode and doctor_counts(
            before_doctor.stdout
        ) == doctor_counts(after_doctor.stdout)
        git_status = command(["git", "status", "--porcelain=v1"], env)
        source_clean = git_status.returncode == 0 and git_status.stdout.strip() == ""
        record["rollback"] = {
            "files_modes_symlinks_match": paths_match,
            "baseline_entries": len(baseline),
            "service_state_matches": state == record["initial_services"],
            "restored_services": state,
            "doctor_matches": doctor_match,
            "source_clean": source_clean,
        }
        save()
    ins = record["installed"]
    check(record["full_bootstrap"]["exit"] == 0, "full bootstrap failed")
    check(record.get("repeat_stable"), "repeat bootstrap differed")
    check(
        all(v == {"exit": 0, "findings": 0} for v in ins["plugins"].values())
        and ins["practice_files"] == 25
        and ins["practice_pin_ok"]
        and ins["practice_version_ok"]
        and ins["parity_exit"] == 0
        and ins["parity_53"]
        and ins["manifest_exit"] == 0
        and ins["expected_corpus"],
        "installed verification failed",
    )
    check(
        ins["xerj"]["ready"]
        and ins["bifrost_plist"] == {"Disabled": True, "RunAtLoad": False, "KeepAlive": False}
        and ins["bifrost_admission_exit"] != 0
        and all(not v for p, v in ins["services"]["listeners"].items() if p != "9200")
        and not ins["services"]["loaded"]["org.bifrost.local"],
        "service constraints failed",
    )
    check(record["transition"]["result"] == "pass", "fallback recovery unverified")
    check(
        paths_match and state == record["initial_services"] and doctor_match and source_clean,
        "in-place rollback differs",
    )


if __name__ == "__main__":
    try:
        if sys.argv[1] == "platform":
            platform()
        elif sys.argv[1] == "qualify":
            qualify()
        else:
            raise ValueError("unknown phase")
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ) as error:
        record["problem"] = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        save()
        print("Qualification held.", record["problem"])
        raise SystemExit(1) from error
    save()
