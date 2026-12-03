"""Exercise the gateway via the rendered launchd arguments with an isolated home."""

import hashlib
import json
import os
import plistlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/install-mac-foundation.sh"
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
        env={"HOME": str(home), "TEST_ROOT": str(ROOT), "PATH": f"{prefix}:{os.defpath}"},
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


def test_verified_transport_is_atomic_and_starts_offline(tmp_path):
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
    result = launch(tmp_path, {"CLAUDE_CODE_OAUTH_TOKEN": "dummy-consumer-token"})
    assert result.returncode == 0, result.stderr
    assert "dummy-consumer-token" not in (tmp_path / "transport-env").read_text()
    assert (tmp_path / "transport-args").read_text().splitlines() == [
        "-host",
        "127.0.0.1",
        "-port",
        "8080",
        "-app-dir",
        str(tmp_path / ".local/state/mac-sota/bifrost-session"),
    ]
    binary.write_bytes(b"previous broken executable")
    (tmp_path / "transport-args").unlink()
    corrupt = launch(tmp_path)
    assert corrupt.returncode != 0 and "SHA-256 mismatch" in corrupt.stderr
    assert not (tmp_path / "transport-args").exists()
    bad = run_installer(
        tmp_path, "install_bifrost_transport", fixture_digest=digest, fetch=b"wrong bytes"
    )
    assert bad.returncode != 0
    assert binary.read_bytes() == b"previous broken executable"


def test_launch_refuses_invalid_routes_and_only_passes_configured_key(tmp_path):
    setup = run_installer(
        tmp_path, "ensure_dirs; configure_bifrost", fixture_digest=hashlib.sha256(FAKE).hexdigest()
    )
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
    approved = {"name": "openai", "weight": 1, "value": "env.BIFROST_OPENAI_API_KEY"}
    doc["providers"]["openai"] = {"keys": [approved]}
    config.write_text(json.dumps(doc))
    assert launch(tmp_path).returncode != 0
    env = {
        "BIFROST_OPENAI_API_KEY": "sk-fixture-only",
        "OPENAI_API_KEY": "ambient-key",
        "CLAUDE_CODE_OAUTH_TOKEN": "dummy-consumer-token",
    }
    result = launch(tmp_path, env)
    assert result.returncode == 0, result.stderr
    seen = (tmp_path / "transport-env").read_text()
    assert (
        "sk-fixture-only" in seen
        and "ambient-key" not in seen
        and "dummy-consumer-token" not in seen
    )
    assert "sk-fixture-only" not in config.read_text()
    for invalid in [
        {**doc, "providers": {}},
        {**doc, "client": {"allow_direct_keys": True}},
        {**doc, "providers": {"github-copilot": {"keys": [approved]}}},
        {
            **doc,
            "providers": {
                "openai": {"keys": [{**approved, "value": "env.CLAUDE_CODE_OAUTH_TOKEN"}]}
            },
        },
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
    ]:
        config.write_text(json.dumps(invalid))
        (tmp_path / "transport-args").unlink(missing_ok=True)
        assert launch(tmp_path, env).returncode != 0
        assert not (tmp_path / "transport-args").exists()


def test_migrate_managed_job_only_after_replacement_is_ready(tmp_path):
    old = "org.omniroute.local"
    new = "org.bifrost.local"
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
    bin_dir.mkdir()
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
label=${2##*/}
case "$1" in
 print) test -f "$HOME/$label" || exit 113
   echo " path = $HOME/Library/LaunchAgents/$label.plist"
   echo " program = $HOME/.local/share/mise/shims/omniroute"
   echo ' pid = 123';;
 bootstrap) name=${3##*/}; touch "$HOME/${name%.plist}";;
 bootout) rm "$HOME/$label"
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

    def migrate():
        return run_installer(tmp_path, "WITH_LAUNCHD=true; migrate_legacy_gateway")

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
