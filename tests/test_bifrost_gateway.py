"""Exercise Bifrost provisioning, pre-launch refusal, migration gating, and local controls."""

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/install-mac-foundation.sh"
MIGRATE_SCRIPT = ROOT / "scripts/migrate_omniroute.py"
ROUTER_PROBE = ROOT / "scripts/model_router_probe.sh"
FAKE = (
    b'#!/bin/sh\n/usr/bin/env > "$HOME/transport-env"\n'
    b'printf "%s\\n" "$@" > "$HOME/transport-args"\n'
)


def run_installer(home, function, *, fixture_digest=None, fetch=None):
    prefix = home / "bin"
    prefix.mkdir(exist_ok=True)
    if fetch is not None:
        (home / "download").write_bytes(fetch)
        curl = prefix / "curl"
        curl.write_text('#!/bin/sh\ncp "$HOME/download" "$3"\n')
        curl.chmod(0o755)
    # Keep the production pin immutable. Only the scratch installer copy trusts fixture bytes.
    source = INSTALLER.read_text().removesuffix("main\n")
    if fixture_digest:
        source = source.replace(
            "68e74bd068542af482c6f8a7c38cf74d587c13da94ceed74893a1df5b09b16bd", fixture_digest
        )
    runner = home / "installer.sh"
    runner.write_text(
        source + '\nDRY_RUN=false; ROOT_DIR="$TEST_ROOT"; '
        'SCRIPT_DIR="$ROOT_DIR/scripts"; CORE_DIR="$ROOT_DIR/core"; '
        'LAUNCHD_DIR="$ROOT_DIR/launchd"; ' + function
    )
    return subprocess.run(
        ["/bin/bash", str(runner), "--dry-run"],
        env={
            "HOME": str(home),
            "TMPDIR": str(home),
            "TEST_ROOT": str(ROOT),
            "PATH": f"{prefix}:{os.defpath}",
        },
        text=True,
        capture_output=True,
    )


def launch(home, env=None):
    plist = (ROOT / "launchd/org.bifrost.local.plist.template").read_text()
    args = plistlib.loads(
        plist.replace("__HOME__", str(home)).replace("__REPO_DIR__", str(ROOT)).encode()
    )["ProgramArguments"]
    return subprocess.run(
        args,
        env={"HOME": str(home), "PATH": os.defpath, **(env or {})},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("release", "health", "ollama", "expected_route"),
    [
        ("transports/v2.7.0", "200", "200", "local_ollama"),
        ("transports/v2.8.0", "200", "503", "native_oauth"),
        ("admitted-fixture", "200", "200", "local_bifrost"),
        ("admitted-fixture", "503", "200", "local_ollama"),
    ],
)
def test_probe_requires_health_and_launcher_admission(
    tmp_path, release, health, ollama, expected_route
):
    probe = tmp_path / ROUTER_PROBE.name
    shutil.copy(ROUTER_PROBE, probe)
    launcher = tmp_path / "launch_bifrost.py"
    if release == "admitted-fixture":
        launcher.write_text('#!/bin/sh\ntest "$#" = 1 && test "$1" = --check-admission\n')
    else:
        policy = ROOT / "scripts/launch_bifrost.py"
        denial = subprocess.run(
            [str(policy), "--check-admission", release], capture_output=True, text=True
        )
        assert denial.returncode == 1
        assert release in denial.stderr and "requested model" in denial.stderr
        launcher.write_text(f'#!/bin/sh\nexec "{policy}" "$@" "{release}"\n')
    launcher.chmod(0o755)
    curl = tmp_path / "curl"
    admitted = release == "admitted-fixture"
    bifrost_case = (
        f"http://127.0.0.1:8080/health) printf %s {health};;"
        if admitted
        else 'http://127.0.0.1:8080/health) echo "unexpected bifrost dial" >&2; exit 97;;'
    )
    curl.write_text(
        "#!/bin/sh\n"
        'test "$1" = --disable || exit 98\n'
        "for url do :; done\n"
        'case "$url" in\n'
        f"{bifrost_case}\n"
        f"http://127.0.0.1:20128/api/health) printf %s 000;;\n"
        f"*/api/tags) printf %s {ollama};;\n"
        "*) exit 1;; esac\n"
    )
    curl.chmod(0o755)
    out = subprocess.check_output(
        ["/bin/bash", str(probe)],
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.defpath}"},
        text=True,
    )
    doc = json.loads(out)
    expected_status = ("up" if health == "200" else "down") if admitted else "unchecked"
    assert doc["probes"]["local_bifrost"]["status"] == expected_status
    assert doc["active_route"] == expected_route
    assert doc["probes"]["local_bifrost"]["admission"] == ("admitted" if admitted else "refused")
    assert doc["probes"]["native_oauth"]["status"] == "unchecked"


def _setup_legacy_omniroute_home(tmp_path):
    old = "org.omniroute.local"
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    plist = agents / f"{old}.plist"
    original = (
        (ROOT / "tests/fixtures/retired-omniroute.plist")
        .read_text()
        .replace("__HOME__", str(tmp_path))
    )
    plist.write_text(original)
    shim = tmp_path / ".local/share/mise/shims/omniroute"
    shim.parent.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    mise = bin_dir / "mise"
    mise.write_text("#!/bin/sh\nexit 0\n")
    mise.chmod(0o755)
    shim.symlink_to(mise)
    config = tmp_path / ".config/mise/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[tools]\n"npm:omniroute" = "3.8.54"\nother = "1"\n')
    store = tmp_path / ".local/share/mise/installs/npm-omniroute/3.8.54"
    pkg = store / "node_modules/omniroute/package.json"
    pkg.parent.mkdir(parents=True)
    pkg.write_text('{"name":"omniroute","version":"3.8.54"}')
    (tmp_path / old).touch()
    ctl = bin_dir / "launchctl"
    ctl.write_text("""#!/bin/sh
printf '%s\\n' "$*" >> "$HOME/launchctl.log"
label=${2##*/}
case "$1" in
 print) test -f "$HOME/$label" || exit 113
   echo " path = $HOME/Library/LaunchAgents/$label.plist"
   echo " program = $HOME/.local/share/mise/shims/omniroute"
   echo ' pid = 123';;
 bootstrap) name=${3##*/}; touch "$HOME/${name%.plist}";;
 bootout) rm -f "$HOME/$label"
   if test "$label" = org.omniroute.local && test -f "$HOME/lose-new"; then
     rm -f "$HOME/org.bifrost.local"
   fi;;
esac
""")
    ctl.chmod(0o755)
    (bin_dir / "lsof").write_text("#!/bin/sh\necho p123\necho n127.0.0.1:8080\n")
    (bin_dir / "lsof").chmod(0o755)
    (bin_dir / "curl").write_text('#!/bin/sh\ntest -f "$HOME/healthy" && echo 200\n')
    (bin_dir / "curl").chmod(0o755)
    return {
        "old": old,
        "agents": agents,
        "plist": plist,
        "original": original,
        "shim": shim,
        "bin_dir": bin_dir,
        "mise": mise,
        "config": config,
        "store": store,
        "pkg": pkg,
        "ctl": ctl,
    }


def test_verified_transport_is_atomic_and_refuses_launch_before_exec(tmp_path):
    digest = hashlib.sha256(FAKE).hexdigest()
    setup = run_installer(
        tmp_path,
        "ensure_dirs; install_bifrost_transport; configure_bifrost",
        fixture_digest=digest,
        fetch=FAKE,
    )
    assert setup.returncode == 0, setup.stderr
    binary = tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/bifrost-http"
    assert binary.read_bytes() == FAKE
    (tmp_path / "bin/curl").unlink()

    config = tmp_path / ".config/bifrost/config.json"
    before_config = config.read_bytes()
    result = launch(tmp_path)
    assert result.returncode != 0
    assert "transports/v2.7.0" in result.stderr
    assert "/chatgpt_passthrough/backend-api/codex/responses" in result.stderr
    assert "WSCodexPassthroughHandler" in result.stderr
    assert config.read_bytes() == before_config
    assert not (tmp_path / "transport-args").exists()
    assert not (tmp_path / "transport-env").exists()
    assert not (tmp_path / ".local/state/mac-sota/bifrost-session/config.json").exists()

    # Corrupt binary is still rejected before exec with SHA-256 mismatch.
    binary.write_bytes(b"previous broken executable")
    corrupt = launch(tmp_path)
    assert corrupt.returncode != 0 and "SHA-256 mismatch" in corrupt.stderr
    assert not (tmp_path / "transport-args").exists()

    # Wrong-byte download fails atomically without replacing existing bytes.
    bad = run_installer(
        tmp_path, "install_bifrost_transport", fixture_digest=digest, fetch=b"wrong bytes"
    )
    assert bad.returncode != 0
    assert binary.read_bytes() == b"previous broken executable"


def test_local_config_validation_and_invalid_route_refusal(tmp_path):
    digest = hashlib.sha256(FAKE).hexdigest()
    setup = run_installer(tmp_path, "ensure_dirs; configure_bifrost", fixture_digest=digest)
    assert setup.returncode == 0, setup.stderr
    transport = tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/bifrost-http"
    transport.parent.mkdir(parents=True, exist_ok=True)
    transport.write_bytes(FAKE)
    transport.chmod(0o755)
    config = tmp_path / ".config/bifrost/config.json"
    doc = json.loads(config.read_text())
    assert (
        doc["providers"]["ollama"]["keys"][0]["ollama_key_config"]["url"]
        == "http://127.0.0.1:11434"
    )
    vllm = {
        "name": "vllm",
        "weight": 1,
        "vllm_key_config": {
            "url": "http://127.0.0.1:8000",
            "model_name": "Qwen/Qwen3-Coder-30B-A3B-Instruct",
        },
    }
    doc["providers"]["vllm"] = {"keys": [vllm]}
    config.write_text(json.dumps(doc))
    before_valid = config.read_bytes()

    # Positive local configuration control: --configure accepts Ollama + vLLM offline.
    reconfigure = run_installer(tmp_path, "configure_bifrost", fixture_digest=digest)
    assert reconfigure.returncode == 0, reconfigure.stderr
    assert config.read_bytes() == before_valid

    # Launch refuses before exec even for valid local Ollama + vLLM config on pinned v2.7.0.
    result = launch(tmp_path)
    assert result.returncode != 0
    assert "disabled before launch" in result.stderr
    assert config.read_bytes() == before_valid
    assert not (tmp_path / "transport-args").exists()
    assert not (tmp_path / ".local/state/mac-sota/bifrost-session/config.json").exists()

    for invalid in [
        {**doc, "providers": {}},
        {**doc, "client": {"allow_direct_keys": True}},
        {**doc, "providers": {"github-copilot": {"keys": [vllm]}}},
        {
            **doc,
            "providers": {
                "ollama": {
                    "keys": [
                        {
                            "name": "ollama",
                            "weight": 1,
                            "ollama_key_config": {"url": "http://gateway.invalid"},
                        }
                    ]
                }
            },
        },
        {
            **doc,
            "providers": {
                "vllm": {
                    "keys": [
                        {
                            "name": "vllm",
                            "weight": 1,
                            "vllm_key_config": {
                                "url": "http://gateway.invalid:8000",
                                "model_name": "Qwen/Qwen3-Coder-30B-A3B-Instruct",
                            },
                        }
                    ]
                }
            },
        },
    ]:
        config.write_text(json.dumps(invalid))
        before_invalid = config.read_bytes()
        cfg_bad = run_installer(tmp_path, "configure_bifrost", fixture_digest=digest)
        assert cfg_bad.returncode != 0
        assert config.read_bytes() == before_invalid
        launch_bad = launch(tmp_path)
        assert launch_bad.returncode != 0
        assert config.read_bytes() == before_invalid
        assert not (tmp_path / "transport-args").exists()


def test_disabled_direct_cloud_opt_ins_fail_closed_offline(tmp_path):
    digest = hashlib.sha256(FAKE).hexdigest()
    setup = run_installer(tmp_path, "ensure_dirs; configure_bifrost", fixture_digest=digest)
    assert setup.returncode == 0, setup.stderr
    transport = tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/bifrost-http"
    transport.write_bytes(FAKE)
    transport.chmod(0o755)
    network_log = tmp_path / "network-calls"
    curl = tmp_path / "bin/curl"
    curl.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/network-calls"\nexit 99\n')
    curl.chmod(0o755)

    config = tmp_path / ".config/bifrost/config.json"
    base_doc = json.loads(config.read_text())
    assert set(base_doc["providers"]) == {"ollama"}
    session_config = tmp_path / ".local/state/mac-sota/bifrost-session/config.json"

    former_opt_ins = {
        "openai": {
            "keys": [{"name": "openai", "weight": 1, "value": "env.BIFROST_OPENAI_API_KEY"}]
        },
        "anthropic": {
            "keys": [{"name": "anthropic", "weight": 1, "value": "env.BIFROST_ANTHROPIC_API_KEY"}]
        },
    }
    cases = [
        (["openai"], {**base_doc["providers"], "openai": former_opt_ins["openai"]}),
        (["anthropic"], {**base_doc["providers"], "anthropic": former_opt_ins["anthropic"]}),
        (["openai"], {"openai": former_opt_ins["openai"]}),
        (["anthropic"], {"anthropic": former_opt_ins["anthropic"]}),
        (["anthropic", "openai"], {**base_doc["providers"], **former_opt_ins}),
    ]
    for expected_names, providers in cases:
        payload = json.dumps({**base_doc, "providers": providers}, indent=2) + "\n"
        config.write_text(payload)
        before_bytes = config.read_bytes()
        (tmp_path / "transport-args").unlink(missing_ok=True)
        (tmp_path / "transport-env").unlink(missing_ok=True)
        session_config.unlink(missing_ok=True)

        cfg_res = run_installer(tmp_path, "configure_bifrost", fixture_digest=digest)
        assert cfg_res.returncode != 0
        assert config.read_bytes() == before_bytes
        for name in expected_names:
            assert f"'{name}'" in cfg_res.stderr
        assert "disabled" in cfg_res.stderr
        assert "remove" in cfg_res.stderr and "rerun" in cfg_res.stderr
        assert "BIFROST_OPENAI_API_KEY" not in cfg_res.stderr
        assert "BIFROST_ANTHROPIC_API_KEY" not in cfg_res.stderr
        assert not (tmp_path / "transport-args").exists()
        assert not session_config.exists()
        assert not network_log.exists()

        launch_res = launch(tmp_path, {"PATH": f"{tmp_path / 'bin'}:{os.defpath}"})
        assert launch_res.returncode != 0
        assert config.read_bytes() == before_bytes
        for name in expected_names:
            assert f"'{name}'" in launch_res.stderr
        assert "disabled" in launch_res.stderr
        assert "remove" in launch_res.stderr and "rerun" in launch_res.stderr
        assert "BIFROST_OPENAI_API_KEY" not in launch_res.stderr
        assert "BIFROST_ANTHROPIC_API_KEY" not in launch_res.stderr
        assert not (tmp_path / "transport-args").exists()
        assert not session_config.exists()
        assert not network_log.exists()

    # Local-only positive configuration control after removing disabled cloud entries.
    local_only = {
        **base_doc,
        "providers": {
            **base_doc["providers"],
            "vllm": {
                "keys": [
                    {
                        "name": "vllm",
                        "weight": 1,
                        "vllm_key_config": {
                            "url": "http://127.0.0.1:8000",
                            "model_name": "Qwen/Qwen3-Coder-30B-A3B-Instruct",
                        },
                    }
                ]
            },
        },
    }
    config.write_text(json.dumps(local_only, indent=2) + "\n")
    before_local = config.read_bytes()
    ok_cfg = run_installer(tmp_path, "configure_bifrost", fixture_digest=digest)
    assert ok_cfg.returncode == 0, ok_cfg.stderr
    assert config.read_bytes() == before_local
    # Launch still refuses before exec on pinned v2.7.0 due to the unadmitted Codex relay.
    denied_launch = launch(tmp_path, {"PATH": f"{tmp_path / 'bin'}:{os.defpath}"})
    assert denied_launch.returncode != 0
    assert "/chatgpt_passthrough/backend-api/codex/responses" in denied_launch.stderr
    assert config.read_bytes() == before_local
    assert not (tmp_path / "transport-args").exists()
    assert not session_config.exists()
    assert not network_log.exists()


def test_denied_codex_relay_install_restart_and_direct_local_backend_offline(tmp_path):
    digest = hashlib.sha256(FAKE).hexdigest()
    setup = run_installer(tmp_path, "ensure_dirs; configure_bifrost", fixture_digest=digest)
    assert setup.returncode == 0, setup.stderr

    # 1. Admission check fails closed and LaunchAgent template prevents launchd retry loops.
    launcher = tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/launch_bifrost.py"
    admit = subprocess.run(
        [str(launcher), "--check-admission"],
        env={"HOME": str(tmp_path), "PATH": os.defpath},
        capture_output=True,
        text=True,
    )
    assert admit.returncode != 0
    assert "/chatgpt_passthrough/backend-api/codex/responses" in admit.stderr

    # 2. Normal install/upgrade stages disabled plist, boots out prior job, never bootstraps.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    lctl_log = tmp_path / "lctl.log"
    (bin_dir / "launchctl").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{lctl_log}"\nexit 0\n')
    (bin_dir / "launchctl").chmod(0o755)
    stage_res = run_installer(
        tmp_path,
        'install_launchagent "$LAUNCHD_DIR/org.bifrost.local.plist.template"',
        fixture_digest=digest,
    )
    assert stage_res.returncode == 0, stage_res.stderr
    rendered_plist = tmp_path / "Library/LaunchAgents/org.bifrost.local.plist"
    parsed = plistlib.loads(rendered_plist.read_bytes())
    assert parsed["Disabled"] is True
    assert parsed["RunAtLoad"] is False
    assert parsed["KeepAlive"] is False
    lctl_calls = lctl_log.read_text().splitlines()
    assert any(call.startswith("bootout ") and "org.bifrost.local" in call for call in lctl_calls)
    assert not any(call.startswith("bootstrap ") for call in lctl_calls)

    # 3. Direct-backend positive control: with Bifrost :8080 disabled, router probe selects direct
    #    local Ollama (:11434) when available and native_oauth offline, with zero outbound calls.
    probe_bin = tmp_path / "probe-bin"
    probe_bin.mkdir()
    probe_urls = tmp_path / "probe-urls.log"
    ollama_up = tmp_path / "ollama-up"
    (probe_bin / "curl").write_text(
        "#!/bin/sh\n"
        'test "$1" = --disable || exit 98\n'
        "for last; do :; done\n"
        f'printf "%s\\n" "$last" >> "{probe_urls}"\n'
        'case "$last" in\n'
        "  http://127.0.0.1:11434/api/tags)\n"
        f'    if [ -f "{ollama_up}" ]; then printf "200"; else printf "000"; fi;;\n'
        '  http://127.0.0.1:8080/health) echo "unexpected bifrost dial" >&2; exit 97;;\n'
        '  http://127.0.0.1:20128/api/health) printf "000";;\n'
        '  *) echo "unexpected outbound URL: $last" >&2; exit 99;;\n'
        "esac\n"
    )
    (probe_bin / "curl").chmod(0o755)
    probe_env = {"HOME": str(tmp_path), "PATH": f"{probe_bin}:{os.defpath}"}

    ollama_up.touch()
    res_ollama = subprocess.run(
        ["/bin/bash", str(ROUTER_PROBE)],
        env=probe_env,
        capture_output=True,
        text=True,
        check=True,
    )
    doc_ollama = json.loads(res_ollama.stdout)
    assert doc_ollama["active_route"] == "local_ollama"
    assert doc_ollama["active_endpoint"] == "http://127.0.0.1:11434"
    assert doc_ollama["interactive_native_oauth_preserved"] is True
    assert doc_ollama["consumer_oauth_proxy_banned"] is True

    ollama_up.unlink()
    res_native = subprocess.run(
        ["/bin/bash", str(ROUTER_PROBE)],
        env=probe_env,
        capture_output=True,
        text=True,
        check=True,
    )
    doc_native = json.loads(res_native.stdout)
    assert doc_native["active_route"] == "native_oauth"
    assert doc_native["active_endpoint"] is None
    assert doc_native["interactive_native_oauth_preserved"] is True

    for doc in (doc_ollama, doc_native):
        assert doc["probes"]["local_bifrost"]["status"] == "unchecked"
        assert doc["probes"]["local_bifrost"]["admission"] == "refused"
        assert doc["probes"]["native_oauth"]["status"] == "unchecked"
        assert doc["banked_api_transport_switch"] == ["direct", "omniroute-direct"]
        assert doc["probes"]["omniroute_direct"]["api_key_only"] is True
        assert doc["probes"]["omniroute_direct"]["interactive_oauth_admitted"] is False

    seen_urls = set(probe_urls.read_text().splitlines())
    assert "http://127.0.0.1:8080/health" not in seen_urls
    assert seen_urls == {
        "http://127.0.0.1:11434/api/tags",
        "http://127.0.0.1:20128/api/health",
    }


def test_migrate_refuses_unadmitted_replacement_even_with_healthy_endpoint(tmp_path):
    fx = _setup_legacy_omniroute_home(tmp_path)
    digest = hashlib.sha256(FAKE).hexdigest()
    assert (
        run_installer(tmp_path, "ensure_dirs; configure_bifrost", fixture_digest=digest).returncode
        == 0
    )
    bifrost_cfg = tmp_path / ".config/bifrost/config.json"
    before_bifrost_cfg = bifrost_cfg.read_bytes()
    before_mise_cfg = fx["config"].read_bytes()
    before_legacy_plist = fx["plist"].read_bytes()
    (tmp_path / "healthy").touch()

    # 1. Real installer migration path refuses because org.bifrost.local.plist is disabled.
    res = run_installer(tmp_path, "WITH_LAUNCHD=true; migrate_legacy_gateway")
    assert res.returncode != 0
    assert "disabled before launch" in res.stderr
    assert not (fx["agents"] / "org.bifrost.local.plist").exists()
    assert not (tmp_path / "launchctl.log").exists()
    assert fx["plist"].read_bytes() == before_legacy_plist
    assert fx["config"].read_bytes() == before_mise_cfg
    assert bifrost_cfg.read_bytes() == before_bifrost_cfg
    assert fx["shim"].is_symlink() and fx["pkg"].exists() and (tmp_path / fx["old"]).exists()

    # 2. Even a synthetic enabled plist pointing at the real v2.7.0 launch_bifrost.py is refused
    #    by --check-admission, regardless of a healthy /health endpoint.
    enabled_plist = tmp_path / "enabled-v270.plist"
    enabled_plist.write_bytes(
        plistlib.dumps(
            {
                "Label": "org.bifrost.local",
                "ProgramArguments": [
                    str(tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/launch_bifrost.py"),
                    "-host",
                    "127.0.0.1",
                    "-port",
                    "8080",
                    "-app-dir",
                    str(tmp_path / ".config/bifrost"),
                ],
                "RunAtLoad": True,
                "KeepAlive": True,
            }
        )
    )
    direct = subprocess.run(
        ["/usr/bin/python3", "-I", str(MIGRATE_SCRIPT), str(enabled_plist)],
        env={"HOME": str(tmp_path), "PATH": f"{fx['bin_dir']}:{os.defpath}"},
        capture_output=True,
        text=True,
    )
    assert direct.returncode != 0
    assert "/chatgpt_passthrough/backend-api/codex/responses" in direct.stderr
    assert not (fx["agents"] / "org.bifrost.local.plist").exists()
    assert not (tmp_path / "launchctl.log").exists()
    assert fx["plist"].read_bytes() == before_legacy_plist
    assert fx["config"].read_bytes() == before_mise_cfg
    assert bifrost_cfg.read_bytes() == before_bifrost_cfg
    assert fx["shim"].is_symlink() and fx["pkg"].exists() and (tmp_path / fx["old"]).exists()


def test_migrate_managed_job_only_after_replacement_is_ready(tmp_path):
    """Preserve previously approved transactional cutover and rollback for admitted replacements."""
    fx = _setup_legacy_omniroute_home(tmp_path)
    old = fx["old"]
    new = "org.bifrost.local"
    agents = fx["agents"]
    plist = fx["plist"]
    original = fx["original"]
    shim = fx["shim"]
    mise = fx["mise"]
    config = fx["config"]
    store = fx["store"]
    pkg = fx["pkg"]
    ctl = fx["ctl"]

    # Synthetic admitted replacement fixture (passes --check-admission) exercises transactional
    # verification, rollback, and idempotency without admitting v2.7.0.
    admitted_launcher = tmp_path / "admitted_launcher.sh"
    admitted_launcher.write_text("#!/bin/sh\nexit 0\n")
    admitted_launcher.chmod(0o755)
    replacement = tmp_path / "admitted-replacement.plist"
    replacement.write_bytes(
        plistlib.dumps(
            {
                "Label": new,
                "ProgramArguments": [str(admitted_launcher)],
                "RunAtLoad": True,
                "KeepAlive": True,
            }
        )
    )

    def migrate():
        return subprocess.run(
            ["/usr/bin/python3", "-I", str(MIGRATE_SCRIPT), str(replacement)],
            env={"HOME": str(tmp_path), "PATH": f"{fx['bin_dir']}:{os.defpath}"},
            capture_output=True,
            text=True,
        )

    assert run_installer(tmp_path, "migrate_legacy_gateway").returncode != 0
    # An edited plist and a mismatched shim are each preserved.
    plist.write_text(original + "<!-- operator edit -->\n")
    assert migrate().returncode != 0
    assert "operator edit" in plist.read_text() and (tmp_path / old).exists()
    plist.write_text(original)
    shim.unlink()
    shim.write_text("unmanaged")
    assert migrate().returncode != 0
    assert shim.read_text() == "unmanaged" and (tmp_path / old).exists()
    shim.unlink()
    shim.symlink_to(mise)
    # Simulate launchd rejecting the new job, then dying after the old job stops.
    ctl.write_text(
        ctl.read_text().replace(
            " bootstrap) name=", ' bootstrap) test ! -f "$HOME/reject" || exit 5; name='
        )
    )
    (tmp_path / "reject").touch()
    assert migrate().returncode != 0
    (tmp_path / "reject").unlink()
    (tmp_path / "healthy").touch()
    (tmp_path / "lose-new").touch()
    assert migrate().returncode != 0
    (tmp_path / "lose-new").unlink()
    assert not (agents / f"{new}.plist").exists()
    assert plist.read_text() == original and shim.is_symlink() and pkg.exists()
    assert (tmp_path / old).exists() and not (tmp_path / new).exists()
    (tmp_path / "healthy").touch()
    result = migrate()
    assert result.returncode == 0, result.stderr
    assert not plist.exists() and not shim.is_symlink() and not store.exists()
    assert not (tmp_path / old).exists() and (tmp_path / new).exists()
    assert config.read_text() == '[tools]\nother = "1"\n'
    assert migrate().returncode == 0


def test_migrate_allows_admitted_on_demand_omniroute_shim_without_legacy_gateway(tmp_path):
    """ADR-0004 (2026-12-14): on-demand omniroute shim alone must not block foundation updates."""
    shim = tmp_path / ".local/share/mise/shims/omniroute"
    shim.parent.mkdir(parents=True)
    shim.write_text("#!/bin/sh\nexit 0\n")
    shim.chmod(0o755)
    ctl = tmp_path / "bin/launchctl"
    ctl.parent.mkdir(parents=True)
    ctl.write_text("#!/bin/sh\nexit 113\n")
    ctl.chmod(0o755)

    res_default = run_installer(tmp_path, "migrate_legacy_gateway")
    assert res_default.returncode == 0, res_default.stderr
    assert shim.exists()

    res_launchd = run_installer(tmp_path, "WITH_LAUNCHD=true; migrate_legacy_gateway")
    assert res_launchd.returncode == 0, res_launchd.stderr
    assert shim.exists()

    # Retired org.omniroute.local.plist must still fail closed without --with-launchd.
    legacy_plist = tmp_path / "Library/LaunchAgents/org.omniroute.local.plist"
    legacy_plist.parent.mkdir(parents=True)
    legacy_plist.write_text("<plist/>\n")
    res_plist = run_installer(tmp_path, "migrate_legacy_gateway")
    assert res_plist.returncode != 0
    assert "Legacy gateway detected" in res_plist.stderr
    legacy_plist.unlink()

    # Retired npm-omniroute/3.8.54 install must still fail closed without --with-launchd.
    legacy_store = tmp_path / ".local/share/mise/installs/npm-omniroute/3.8.54"
    legacy_store.mkdir(parents=True)
    res_store = run_installer(tmp_path, "migrate_legacy_gateway")
    assert res_store.returncode != 0
    assert "Legacy gateway detected" in res_store.stderr


def test_catalog_provision_repairs_incomplete_data_then_reuses_cache(tmp_path):
    catalog = tmp_path / ".local/share/mac-sota/bifrost/v2.7.0/pricing.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(b'{"partial"')
    step = "install_bifrost_catalog pricing https://getbifrost.ai/datasheet"
    actual = b'{"fixture-model":{"input_cost_per_token":0}}'
    assert run_installer(tmp_path, step, fetch=actual).returncode == 0
    assert catalog.read_bytes() == actual
    assert run_installer(tmp_path, step, fetch=b"wrong data").returncode == 0
    assert catalog.read_bytes() == actual
