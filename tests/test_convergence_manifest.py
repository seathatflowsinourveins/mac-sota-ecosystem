"""Contract tests for UPSTREAM_MAP.toml, sync_mac_manifest.py, ast-grep rules, and GitHub CI."""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts import sync_mac_manifest

REPO_ROOT = Path(__file__).resolve().parent.parent
SHA_PIN_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")

REQUIRED_WINNERS: frozenset[str] = frozenset(
    {
        "mise",
        "uv",
        "fnox",
        "age",
        "prek",
        "ruff",
        "ty",
        "ast-grep",
        "gitleaks",
        "trivy",
        "zizmor",
        "osv-scanner",
        "syft",
        "shellcheck",
        "actionlint",
        "codebase-memory-mcp",
        "xerj",
        "context7",
        "docling-mcp",
        "markitdown-mcp",
        "mcp-server-fetch",
        "ollama",
        "mlx-lm",
        "codex",
        "opencode",
        "pi",
        "gemini-cli",
        "bifrost",
        "orca",
        "inspect-ai",
        "dspy",
        "gepa",
        "mlflow",
        "optuna",
        "optuna-dashboard",
        "marimo",
        "zensical",
        "skillevaluator",
        "promptfoo",
        "8beeeaaat/touchdesigner-mcp",
        "@bottobot/td-mcp",
        "gokayfem/shader-skills",
        "supercollider-mcp",
        "threejs-devtools-mcp",
        "ffmpeg-mcp-lite",
        "mcp-for-blender",
        "ableton-mcp",
    }
)


def _create_valid_synthetic_repo(root: Path) -> None:
    """Populate a minimal valid sovereign Mac repo tree in tmp_path for manifest tests."""
    (root / "REVIEW.md").write_bytes(b"Review guidance\n")
    (root / "UPSTREAM_MAP.toml").write_text(
        (REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (root / "mise.toml").write_text('[tools]\npython = "3.13"\nuv = "0.13.10"\n', encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "mac-sota-ecosystem"\nversion = "1.0.0"\n'
        '[dependency-groups]\ndev = ["pytest>=9.2.0"]\n',
        encoding="utf-8",
    )
    (root / "rules").mkdir(parents=True, exist_ok=True)
    (root / "rules" / "zero_self_invention.yml").write_text(
        (REPO_ROOT / "rules" / "zero_self_invention.yml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "sync_mac_manifest.py").write_text(
        (REPO_ROOT / "scripts" / "sync_mac_manifest.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (root / "scripts" / "install-mac-foundation.sh").write_text(
        "#!/usr/bin/env bash\necho ok\n", encoding="utf-8"
    )

    adr_dir = root / "docs" / "adr"
    adr_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(1, 9):
        aid = f"ADR-{idx:04d}"
        (adr_dir / f"{aid}.md").write_text(
            f"---\nschema: mac.adr.v1\nid: {aid}\ntitle: Test {aid}\n"
            f"status: accepted\ndate: 2026-11-28\nlayer: M{idx - 1}\n---\n\n# {aid}: Test\n",
            encoding="utf-8",
        )

    for pname in sync_mac_manifest.EXPECTED_PLUGINS:
        pdir = root / "plugins" / pname
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "plugin.json").write_text(
            json.dumps({"name": pname, "version": "1.0.0", "disabled": False}) + "\n",
            encoding="utf-8",
        )

    launchd_dir = root / "launchd"
    launchd_dir.mkdir(parents=True, exist_ok=True)
    labels = ("org.xerj.local", "org.bifrost.local")
    for label in labels:
        plist_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            f"<key>Label</key><string>{label}</string>\n"
            "<key>ProgramArguments</key><array>"
            "<string>__REPO_DIR__/scripts/install-mac-foundation.sh</string>"
            "<string>--host</string><string>127.0.0.1</string>"
            "</array>\n"
            "</dict></plist>\n"
        )
        (launchd_dir / f"{label}.plist.template").write_text(plist_xml, encoding="utf-8")


def test_upstream_map_disjoint_and_complete() -> None:
    cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    assert cfg["schema"] == "mac.upstream-map.v1"
    assert cfg["rules"]["mac_broker_ports"] == 0
    assert cfg["rules"]["zero_self_invention"] is True

    layers, intra_dups, cross_dups = sync_mac_manifest._collect_layer_winners(cfg)
    assert tuple(sorted(layers.keys())) == sync_mac_manifest.EXPECTED_LAYERS
    assert intra_dups == []
    assert cross_dups == []

    all_winners = {w for layer in layers.values() for w in layer["winners"]}
    missing = REQUIRED_WINNERS - all_winners
    assert not missing, f"Missing required OSI winners in UPSTREAM_MAP.toml: {sorted(missing)}"

    banned = {b.lower() for b in cfg["rules"]["banned_packages"]}
    assert not ({w.lower() for w in all_winners} & banned)

    boundaries = cfg.get("non_osi_opt_in_boundaries", {}).get("entries", [])
    boundary_names = {entry["name"] for entry in boundaries}
    assert {"Antigravity", "Claude Code", "TouchDesigner/TDMCP"} <= boundary_names

    # Every winner across M0-M7 must have a 1:1 [pins.<winner>] key synced to mise.toml / uv.lock.
    pins = cfg.get("pins", {})
    assert set(pins.keys()) == all_winners, (
        f"UPSTREAM_MAP.toml [pins.*] keys must match M0-M7 winners 1:1: "
        f"extra={sorted(set(pins.keys()) - all_winners)}, "
        f"missing={sorted(all_winners - set(pins.keys()))}"
    )
    mise_tools = tomllib.loads((REPO_ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"]
    uv_lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked_py = {
        str(pkg.get("name", "")).lower().replace("_", "-"): str(pkg.get("version", ""))
        for pkg in uv_lock.get("package", [])
    }
    for layer_id, layer_data in layers.items():
        for winner in layer_data["winners"]:
            assert winner in pins, f"Missing [pins.{winner}] in UPSTREAM_MAP.toml"
            pin_entry = pins[winner]
            assert pin_entry.get("layer") == layer_id
            assert pin_entry.get("repo") and pin_entry.get("version") and pin_entry.get("license")
            if winner in mise_tools:
                assert pin_entry["version"] == mise_tools[winner], (
                    f"UPSTREAM_MAP [pins.{winner}] != mise.toml"
                )
            mise_alias = pin_entry.get("mise_tool")
            if mise_alias:
                assert mise_alias in mise_tools, (
                    f"UPSTREAM_MAP [pins.{winner}].mise_tool={mise_alias!r} missing from mise.toml"
                )
                assert str(mise_tools[mise_alias]).lstrip("v") == str(pin_entry["version"]).lstrip(
                    "v"
                ), f"UPSTREAM_MAP [pins.{winner}] != mise.toml[{mise_alias!r}]"
            elif layer_id == "M6" and winner in locked_py:
                assert pin_entry["version"] == locked_py[winner], (
                    f"UPSTREAM_MAP [pins.{winner}] != uv.lock"
                )

    pinned_skills = cfg.get("pinned_skills", {})
    assert {"impeccable", "archify", "astral-agent-plugins"} <= set(pinned_skills.keys())
    for sname in ("impeccable", "archify", "astral-agent-plugins"):
        sentry = pinned_skills[sname]
        assert sentry.get("license") == "Apache-2.0"
        assert re.fullmatch(r"[0-9a-f]{40}", str(sentry.get("commit_sha", "")))
        assert sentry.get("gitleaks_exit") == 0


def test_sync_mac_manifest_deterministic_and_fail_closed(tmp_path: Path) -> None:
    _create_valid_synthetic_repo(tmp_path)

    rc1 = sync_mac_manifest.main(["--write", "--repo-root", str(tmp_path)])
    assert rc1 == 0
    manifest_file = tmp_path / sync_mac_manifest.MANIFEST_FILENAME
    first_bytes = manifest_file.read_bytes()
    first_data = json.loads(first_bytes.decode("utf-8"))

    guide = tmp_path / "REVIEW.md"
    records = [i for i in first_data["tracked_inputs"] if i["path"] == "REVIEW.md"]
    assert len(records) == 1 and records[0]["bytes"] == guide.stat().st_size > 0
    original = guide.read_bytes()
    guide.write_bytes(original + b"!")
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) == 1
    guide.write_bytes(original)
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) == 0
    assert first_data["adr_count"] == 8
    assert first_data["launchd_count"] == 2
    assert first_data["plugins"] == list(sync_mac_manifest.EXPECTED_PLUGINS)
    assert first_data["intra_layer_duplicate_winners"] == []
    assert first_data["cross_layer_duplicate_winners"] == []
    assert first_data["mac_broker_ports"] == 0
    assert first_data["home_sota_leaks"] == 0
    assert first_data["retiring_model_hits"] == 0
    assert len(first_data["corpus_sha256"]) == 64

    # Re-running write produces byte-for-byte identical output (zero wall-clock timestamps).
    assert sync_mac_manifest.main(["--write", "--repo-root", str(tmp_path)]) == 0
    assert manifest_file.read_bytes() == first_bytes
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) == 0

    # Drift detection fails closed.
    manifest_file.write_text(first_bytes.decode("utf-8") + "\n", encoding="utf-8")
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0
    assert sync_mac_manifest.main(["--write", "--repo-root", str(tmp_path)]) == 0

    # Hardcoded workstation path leak fails closed.
    core_dir = tmp_path / "core"
    core_dir.mkdir(exist_ok=True)
    leaked_user = "so" + "ta"
    leak_file = core_dir / "bad.toml"
    leak_file.write_text(f'path = "/home/{leaked_user}/work"\n', encoding="utf-8")
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0
    leak_file.unlink()

    # Broker port in permissions.deny is allowed (guardrail), while endpoint/allow fails closed.
    deny_file = core_dir / "claude-settings.json"
    deny_file.write_text('{"permissions": {"deny": ["Bash(*:4001*)"]}}\n', encoding="utf-8")
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) == 0
    deny_file.unlink()

    broker_file = core_dir / "broker.json"
    broker_file.write_text('{"endpoint": "http://127.0.0.1:4001"}\n', encoding="utf-8")
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0
    broker_file.unlink()

    # Effective 2026-11-30 sunset model slugs & Orchestrator Argon aliases fail closed.
    sunset_file = core_dir / "models.yml"
    for banned_alias in (
        "gemini-pro-orchestrator-argon",
        "Orchestrator (Argon)",
        "gemini_3_8_flash",
        "gemini_3_8_flash_high",
        "gemini-3.8-flash",
    ):
        sunset_file.write_text(f"model: {banned_alias}\n", encoding="utf-8")
        assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0, (
            f"sync_mac_manifest --check must reject banned alias {banned_alias!r}"
        )
    # Non-retiring frontier controls pass cleanly without false positives.
    sunset_file.write_text(
        "models:\n"
        "  - gemini-pro-orchestrator-neon\n"
        "  - Orchestrator (Neon)\n"
        "  - gemini-4-neon\n"
        "  - gemini-4-hydrogen\n"
        "  - argon2id\n",
        encoding="utf-8",
    )
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) == 0
    sunset_file.unlink()

    # Retired custom com.mac-sota.* LaunchAgent fails closed.
    rogue_plist = tmp_path / "launchd" / "com.mac-sota.sync-and-doctor.plist.template"
    rogue_plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<plist version="1.0"><dict><key>Label</key>'
        "<string>com.mac-sota.sync-and-doctor</string></dict></plist>\n",
        encoding="utf-8",
    )
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0
    rogue_plist.unlink()

    # Retired org.omniroute.local LaunchAgent fails closed even when LaunchAgent count stays 2.
    bifrost_plist = tmp_path / "launchd" / "org.bifrost.local.plist.template"
    saved_bifrost = bifrost_plist.read_text(encoding="utf-8")
    bifrost_plist.unlink()
    omni_plist = tmp_path / "launchd" / "org.omniroute.local.plist.template"
    omni_plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<plist version="1.0"><dict><key>Label</key>'
        "<string>org.omniroute.local</string></dict></plist>\n",
        encoding="utf-8",
    )
    assert sync_mac_manifest.main(["--check", "--repo-root", str(tmp_path)]) != 0
    omni_plist.unlink()
    bifrost_plist.write_text(saved_bifrost, encoding="utf-8")


@pytest.mark.parametrize(
    "case",
    [
        "absent",
        "empty",
        "blank",
        "external",
        "internal",
        "dangling",
        "directory",
        "fifo",
    ],
)
def test_review_guide_rejection(tmp_path: Path, case: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _create_valid_synthetic_repo(root)
    guide = root / "REVIEW.md"
    args = ["--repo-root", str(root)]
    assert sync_mac_manifest.main(["--write", *args]) == 0
    manifest = root / sync_mac_manifest.MANIFEST_FILENAME
    before = manifest.read_bytes()
    original = guide.read_bytes()
    guide.unlink()
    if case in {"empty", "blank"}:
        guide.write_bytes(b"" if case == "empty" else b" \t\n")
    elif case == "directory":
        guide.mkdir()
    elif case == "fifo":
        os.mkfifo(guide)
    elif case != "absent":
        target = (root if case == "internal" else tmp_path) / "target"
        if case != "dangling":
            target.write_bytes(original)
        guide.symlink_to(target)
    for mode in ("--check", "--write"):
        res = subprocess.run(
            [sys.executable, sync_mac_manifest.__file__, mode, *args],
            text=True,
            capture_output=True,
            timeout=8,
        )
        assert res.returncode == 1 and "REVIEW.md" in res.stderr
        assert "Traceback" not in res.stderr and "home_sota_leaks" not in res.stderr
        assert manifest.read_bytes() == before


def test_review_guide_single_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _create_valid_synthetic_repo(tmp_path)
    guide = tmp_path / "REVIEW.md"
    original = sync_mac_manifest.build_manifest(tmp_path)
    read = sync_mac_manifest.read_review_guide

    def replace_after_open(root: Path) -> bytes:
        data = read(root)
        guide.unlink()
        guide.symlink_to(root / "missing")
        return data

    monkeypatch.setattr(sync_mac_manifest, "read_review_guide", replace_after_open)
    assert sync_mac_manifest.build_manifest(tmp_path) == original


def test_sync_mac_manifest_repo_check() -> None:
    manifest_path = REPO_ROOT / sync_mac_manifest.MANIFEST_FILENAME
    assert manifest_path.is_file(), (
        f"{sync_mac_manifest.MANIFEST_FILENAME} missing; run `python3 scripts/sync_mac_manifest.py`"
    )
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "sync_mac_manifest.py"), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"sync_mac_manifest --check failed:\n{proc.stderr}\n{proc.stdout}"
    assert "SYNC_MAC_MANIFEST_CHECK_OK=1" in proc.stdout
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tracked_paths = {item["path"] for item in manifest["tracked_inputs"]}
    assert "plugins/noesis-remote-bridge/bin/launch_noesis_xerj.sh" in tracked_paths
    assert "plugins/noesis-remote-bridge/mcp_config.json" in tracked_paths
    assert "plugins/noesis-remote-bridge/rules/AGENTS.md" in tracked_paths
    assert "plugins/noesis-remote-bridge/skills/noesis-orca-dispatch/SKILL.md" in tracked_paths
    assert "plugins/touchdesigner-sota-mcp/variants/mcp_config.embody.json" in tracked_paths
    assert ".github/workflows/ci.yml" in tracked_paths
    assert ".github/workflows/weekly-upstream-drift.yml" in tracked_paths
    assert ".github/dependabot.yml" in tracked_paths
    assert "zensical.toml" in tracked_paths
    assert "templates/ssh_config.noesis" in tracked_paths
    assert "justfile" in tracked_paths
    assert "uv.lock" in tracked_paths
    assert "UPSTREAM.md" in tracked_paths
    assert "REVIEW.md" in tracked_paths
    assert "SECURITY.md" in tracked_paths
    assert "scripts/check_upstream_drift.py" in tracked_paths

    security_md = (REPO_ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "GitHub Private Vulnerability Reporting" in security_md
    assert "MAC_BROKER_PORTS=0" in security_md
    assert "CodeQL" in security_md

    review_md = sync_mac_manifest.read_review_guide(REPO_ROOT).decode()
    assert review_md.count("50%") == 1
    assert (
        "The `<= 50%` cap applies to `claude-fable-5-2` alone against the shared weekly Claude "
        "allowance. Opus remains separately eligible within its own windows and the shared "
        "overall allowance."
    ) in review_md
    assert "gitleaks detect" not in review_md
    for mode in ("dir", "git"):
        assert f"gitleaks {mode} --redact --config .gitleaks.toml" in review_md
    assert "trusted base revision" in review_md
    assert "skipped checks and partial runs block approval" in review_md
    assert "ruff format --check tests scripts evals" in review_md
    assert "ruff check tests scripts evals" in review_md
    assert "find scripts plugins -type f -name '*.sh' -exec shellcheck {} +" in review_md
    assert "dependency sections, `overrides` and `scripts`" in review_md
    for tok in (
        "MAC_BROKER_PORTS=0",
        "127.0.0.1:20128",
        "banked_api",
        "combo_routing_permitted: false",
        "BMAD-METHOD",
        "verify_clean_install_layers.sh",
        "8/8",
        "ADR-0009",
        "Gemini 4 Neon",
        "GPT-6.3-Astra",
        "<= 50%",
        "gitleaks",
        "zizmor --strict-collection --offline --persona=pedantic",
    ):
        assert tok in review_md, f"REVIEW.md missing required invariant {tok!r}"


def test_ast_grep_ruleset_valid_and_enforces_bans(tmp_path: Path) -> None:
    rules_path = REPO_ROOT / "rules" / "zero_self_invention.yml"
    docs = [doc for doc in yaml.safe_load_all(rules_path.read_text(encoding="utf-8")) if doc]
    rule_ids = {str(doc["id"]) for doc in docs}
    expected_ids = {
        "no-trading-or-banned-library-import",
        "no-subprocess-shell-true",
        "no-wildcard-bind-address",
        "no-dynamic-eval-exec",
        "no-mac-broker-endpoints",
    }
    assert expected_ids <= rule_ids
    for doc in docs:
        assert doc["language"] == "python"
        assert doc["severity"] == "error"
        assert "rule" in doc

    ast_grep_bin = shutil.which("ast-grep")
    if ast_grep_bin is None:
        pytest.skip("ast-grep binary not in PATH")

    # Repo scan must be 100% clean.
    clean_proc = subprocess.run(
        [ast_grep_bin, "scan", "--config", str(REPO_ROOT / "sgconfig.yml")],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert clean_proc.returncode == 0, f"ast-grep failed on repo:\n{clean_proc.stdout}"

    # Negative fixture must trigger all 4 domain-neutral security/zero-self-invention bans.
    (tmp_path / "sgconfig.yml").write_text("ruleDirs:\n  - rules\n", encoding="utf-8")
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "zero_self_invention.yml").write_text(
        rules_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "scripts").mkdir()
    bad_host = "0.0." + "0.0"
    (tmp_path / "scripts" / "bad_fixture.py").write_text(
        "import subprocess\n"
        "import yfinance\n"
        'subprocess.run("echo hi", shell=True)\n'
        f'BIND_HOST = "{bad_host}"\n'
        'eval("1 + 1")\n',
        encoding="utf-8",
    )
    bad_proc = subprocess.run(
        [ast_grep_bin, "scan", "--config", str(tmp_path / "sgconfig.yml")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    combined = bad_proc.stdout + bad_proc.stderr
    assert bad_proc.returncode != 0
    for expected in (
        "no-trading-or-banned-library-import",
        "no-subprocess-shell-true",
        "no-wildcard-bind-address",
        "no-dynamic-eval-exec",
    ):
        assert expected in combined, f"Expected rule {expected} to trigger; got:\n{combined}"


def test_github_workflows_and_dependabot_security_invariants(tmp_path: Path) -> None:
    workflows_dir = REPO_ROOT / ".github" / "workflows"
    ci_path = workflows_dir / "ci.yml"
    drift_path = workflows_dir / "weekly-upstream-drift.yml"
    dependabot_path = REPO_ROOT / ".github" / "dependabot.yml"

    from scripts import check_upstream_drift

    upstream_md_text = (REPO_ROOT / "UPSTREAM.md").read_text(encoding="utf-8")
    pinned_actions, table_errors = check_upstream_drift.parse_pinned_actions_table(upstream_md_text)
    assert table_errors == [], table_errors
    assert len(pinned_actions) == 7

    upstream_pins = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))[
        "pins"
    ]
    observed_workflows_by_action: dict[str, set[str]] = {}

    for wf_path in (ci_path, drift_path):
        wf_text = wf_path.read_text(encoding="utf-8")
        wf: dict[str, Any] = yaml.safe_load(wf_text)
        assert "permissions" in wf, f"{wf_path.name}: missing top-level permissions"
        assert wf["permissions"] in ({}, {"contents": "read"})
        assert "concurrency" in wf, f"{wf_path.name}: missing concurrency block"

        _, uses_entries = check_upstream_drift.parse_workflow_steps(wf_text)
        assert uses_entries, f"{wf_path.name}: expected SHA-pinned uses entries"
        for lineno, job_label, target, comment in uses_entries:
            assert SHA_PIN_RE.match(target), (
                f"{wf_path.name}:{lineno} ({job_label}): `{target}` must be pinned to 40-char SHA"
            )
            action_repo, action_sha = target.split("@", 1)
            assert action_repo in pinned_actions, (
                f"{wf_path.name}:{lineno} ({job_label}): unregistered action `{action_repo}`"
            )
            reg_tag, reg_sha, reg_workflows = pinned_actions[action_repo]
            assert wf_path.name in reg_workflows, (
                f"{wf_path.name}:{lineno} ({job_label}): `{action_repo}` not registered for "
                f"{wf_path.name} in UPSTREAM.md"
            )
            assert action_sha == reg_sha, (
                f"{wf_path.name}:{lineno} ({job_label}): `{action_repo}` SHA {action_sha} "
                f"!= UPSTREAM.md {reg_sha} ({reg_tag})"
            )
            assert (comment.split()[0] if comment else "") == reg_tag, (
                f"{wf_path.name}:{lineno} ({job_label}): `{action_repo}` tag comment {comment!r} "
                f"!= UPSTREAM.md {reg_tag!r}"
            )
            observed_workflows_by_action.setdefault(action_repo, set()).add(wf_path.name)

        jobs: dict[str, Any] = wf["jobs"]
        assert jobs, f"{wf_path.name}: empty jobs"
        for job_name, job in jobs.items():
            assert job.get("permissions") == {"contents": "read"}, (
                f"{wf_path.name}:{job_name}: expected least-privilege contents: read"
            )
            assert isinstance(job.get("timeout-minutes"), int), (
                f"{wf_path.name}:{job_name}: missing timeout-minutes"
            )
            for step in job.get("steps", []):
                uses = step.get("uses")
                if not uses:
                    continue
                assert SHA_PIN_RE.match(uses), (
                    f"{wf_path.name}:{job_name}: action `{uses}` must be pinned to 40-char SHA"
                )
                action_repo, action_sha = uses.split("@", 1)
                assert action_repo in pinned_actions
                assert action_sha == pinned_actions[action_repo][1]
                if uses.startswith("actions/checkout@"):
                    assert step.get("with", {}).get("persist-credentials") is False, (
                        f"{wf_path.name}:{job_name}: checkout must set persist-credentials: false"
                    )
                if wf_path.name == "ci.yml":
                    if action_repo == "astral-sh/setup-uv":
                        step_with = step.get("with", {})
                        assert step_with.get("version") == upstream_pins["uv"]["version"]
                        expected_checksums = {
                            "linux-gates": (
                                "7102a7a85acbd33cd847451ead0b1e955ce28029e17ddb6bcc2bbc35f8fa2595"
                            ),
                            "macos-arm64-native": (
                                "698daab0890891db80485b6f400c1952b322c651f0a2a0213ce933da91e6a368"
                            ),
                        }
                        assert step_with.get("checksum") == expected_checksums[job_name]
                    elif action_repo == "jdx/mise-action":
                        assert (
                            step.get("with", {}).get("version") == upstream_pins["mise"]["version"]
                        )
                    elif action_repo == "aquasecurity/trivy-action":
                        assert (
                            step.get("with", {}).get("version")
                            == f"v{upstream_pins['trivy']['version']}"
                        )

    for action_repo, (_reg_tag, _reg_sha, reg_workflows) in pinned_actions.items():
        assert observed_workflows_by_action.get(action_repo) == reg_workflows, (
            f"UPSTREAM.md Pinned GitHub Actions mismatch for {action_repo!r}: "
            f"registered={sorted(reg_workflows)}, "
            f"observed={sorted(observed_workflows_by_action.get(action_repo, set()))}"
        )

    ci_data: dict[str, Any] = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert ci_data["jobs"]["linux-gates"]["runs-on"] == "ubuntu-latest"
    assert ci_data["jobs"]["macos-arm64-native"]["runs-on"] == "macos-15"
    ci_text = ci_path.read_text(encoding="utf-8")
    assert "uvx" not in ci_text, "ci.yml must use mise-pinned ast-grep instead of unhashed uvx"
    assert "ast-grep-cli" not in ci_text
    for job in ("linux-gates", "macos-arm64-native"):
        installers = [
            s
            for s in ci_data["jobs"][job]["steps"]
            if s.get("uses", "").startswith("jdx/mise-action@")
        ]
        assert len(installers) == 1 and "just" in installers[0]["with"]["install_args"].split()
    linux_steps = ci_data["jobs"]["linux-gates"]["steps"]
    checkout = next(s for s in linux_steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0
    mise = next(s for s in linux_steps if s.get("uses", "").startswith("jdx/mise-action@"))
    assert set(mise["with"]["install_args"].split()) >= {
        "ast-grep",
        "shellcheck",
        "actionlint",
        "osv-scanner",
        "syft",
        "gitleaks",
    }
    scan = next(s for s in linux_steps if "gitleaks git " in s.get("run", ""))
    assert linux_steps.index(mise) < linux_steps.index(scan)
    assert scan["shell"] == "bash"
    assert {"if", "continue-on-error", "defaults"}.isdisjoint(ci_data["jobs"]["linux-gates"])
    assert len([s for s in linux_steps if s.get("uses", "").startswith("actions/checkout@")]) == 1
    for step in (checkout, mise, scan):
        assert {"if", "continue-on-error", "working-directory", "env"}.isdisjoint(step)
    block = scan["run"]
    assert f'test "$(gitleaks version)" = "{upstream_pins["gitleaks"]["version"]}"' in block
    assert block.index("git rev-parse --is-shallow-repository") < block.index("gitleaks git")
    assert block.index("git log -p -U0 --all") < block.index("gitleaks git")
    for mode in ("git", "dir"):
        assert f"gitleaks {mode} --redact --config .gitleaks.toml --no-banner" in block
    assert block.count("--no-color -v") == 2
    assert "[1-9][0-9]* commits scanned" in block
    assert block.count("INF no leaks found$") == 2
    assert block.rstrip().endswith('exit "$failed"')
    for required_cmd in (
        "ast-grep scan --config sgconfig.yml",
        "actionlint",
        "sync_mac_manifest.py --check",
        "check_upstream_drift.py --check-parity",
        "verify_clean_install_layers.sh",
        "zensical build --clean --strict",
        "osv-scanner scan source --config .github/osv-scanner.toml --lockfile uv.lock",
        "syft dir:. --exclude './.venv/**'",
        "plutil -lint",
        "install-mac-foundation.sh --dry-run --skip-doctor",
        "research_portals.sh --dry-run",
        "run_mac_convergence_loop.sh --dry-run",
    ):
        assert required_cmd in ci_text, f"ci.yml missing required gate `{required_cmd}`"

    drift_data: dict[str, Any] = yaml.safe_load(drift_path.read_text(encoding="utf-8"))
    on_cfg = drift_data.get("on", drift_data.get(True, {}))
    assert on_cfg["schedule"] == [{"cron": "0 14 * * 1"}]
    assert "workflow_dispatch" in on_cfg
    assert "check_upstream_drift.py" in drift_path.read_text(encoding="utf-8")
    assert "sorted(pins.keys())" in (REPO_ROOT / "scripts" / "check_upstream_drift.py").read_text(
        encoding="utf-8"
    )

    dep_data: dict[str, Any] = yaml.safe_load(dependabot_path.read_text(encoding="utf-8"))
    assert dep_data["version"] == 2
    ecosystems = {u["package-ecosystem"] for u in dep_data["updates"]}
    assert {"github-actions", "uv"} <= ecosystems
    for update in dep_data["updates"]:
        assert update["schedule"]["interval"] == "weekly"

    # Hardened zizmor (--strict-collection + ZIZMOR_OFFLINE=true) & gitleaks dir parity
    assert "zizmor --offline --strict-collection --persona=pedantic" in ci_text
    assert "ZIZMOR_OFFLINE=true" in ci_text
    zizmor_steps = [
        step
        for step in ci_data["jobs"]["linux-gates"]["steps"]
        if str(step.get("uses", "")).startswith("zizmorcore/zizmor-action@")
    ]
    assert len(zizmor_steps) == 1
    assert zizmor_steps[0].get("env", {}).get("ZIZMOR_OFFLINE") == "true"
    assert zizmor_steps[0].get("with", {}).get("online-audits") == "false"
    assert zizmor_steps[0].get("with", {}).get("strict-collection") == "true"
    assert zizmor_steps[0].get("with", {}).get("persona") == "pedantic"

    precommit_data: dict[str, Any] = yaml.safe_load(
        (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    )
    zizmor_hooks = [
        hook
        for repo in precommit_data.get("repos", [])
        for hook in repo.get("hooks", [])
        if hook.get("id") == "zizmor"
    ]
    assert len(zizmor_hooks) == 1
    zizmor_args = zizmor_hooks[0].get("args", [])
    assert "--offline" in zizmor_args
    assert "--strict-collection" in zizmor_args
    assert "--persona=pedantic" in zizmor_args

    justfile_text = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    assert "gitleaks detect --no-git" not in justfile_text
    assert justfile_text.count("gitleaks dir --redact --config .gitleaks.toml --no-banner .") == 2
    assert "zizmor --offline --strict-collection --persona=pedantic ." in justfile_text

    adr8_text = (REPO_ROOT / "docs" / "adr" / "ADR-0008.md").read_text(encoding="utf-8")
    assert "--strict-collection" in adr8_text
    assert "ZIZMOR_OFFLINE=true" in adr8_text

    # CI inline Python validation snippets must never rely on bare `assert` (stripped under -O)
    sbom_steps = [
        step
        for step in ci_data["jobs"]["linux-gates"]["steps"]
        if "syft dir:." in str(step.get("run", ""))
    ]
    assert len(sbom_steps) == 1
    syft_line = next(line for line in sbom_steps[0]["run"].splitlines() if "syft dir:." in line)
    assert shlex.split(syft_line)[2:-2] == ["--exclude", "./.venv/**"]
    sbom_match = re.search(r"python3?\s+-c\s+'([^']+)'", sbom_steps[0]["run"], re.DOTALL)
    assert sbom_match is not None, "Could not extract inline Python SBOM check from ci.yml"
    sbom_snippet = sbom_match.group(1)

    probe_steps = [
        step
        for step in ci_data["jobs"]["macos-arm64-native"]["steps"]
        if "noesis_dispatch.sh probe" in str(step.get("run", ""))
    ]
    assert len(probe_steps) == 1
    probe_match = re.search(r"python3?\s+-c\s+'([^']+)'", probe_steps[0]["run"], re.DOTALL)
    assert probe_match is not None, "Could not extract inline Python probe check from ci.yml"
    probe_snippet = probe_match.group(1)

    for label, snippet in (("sbom", sbom_snippet), ("probe", probe_snippet)):
        tree = ast.parse(snippet)
        assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree)), (
            f"CI {label} inline Python guard must not use bare assert"
        )
        assert not re.search(r"\bassert\b", snippet), (
            f"CI {label} inline Python guard must not contain assert keyword"
        )

    valid_sbom = tmp_path / "valid.cdx.json"
    valid_sbom.write_text(
        json.dumps({"bomFormat": "CycloneDX", "components": [{"name": "ruff"}]}),
        encoding="utf-8",
    )
    invalid_sbom = tmp_path / "invalid.cdx.json"
    invalid_sbom.write_text(
        json.dumps({"bomFormat": "SPDX", "components": []}),
        encoding="utf-8",
    )

    sbom_ok = subprocess.run(
        [sys.executable, "-O", "-c", sbom_snippet, str(valid_sbom)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert sbom_ok.returncode == 0, sbom_ok.stdout + sbom_ok.stderr
    assert "SYFT_SBOM_COMPONENTS= 1" in sbom_ok.stdout

    sbom_bad = subprocess.run(
        [sys.executable, "-O", "-c", sbom_snippet, str(invalid_sbom)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert sbom_bad.returncode != 0
    assert "[ERROR]" in (sbom_bad.stdout + sbom_bad.stderr)

    valid_probe = json.dumps({"online": False, "reason": "unconfigured_placeholder_host"})
    probe_ok = subprocess.run(
        [sys.executable, "-O", "-c", probe_snippet, valid_probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe_ok.returncode == 0, probe_ok.stdout + probe_ok.stderr

    for bad_payload in (
        json.dumps({"online": True, "reason": "unconfigured_placeholder_host"}),
        json.dumps({"online": False, "reason": "unexpected_reason"}),
    ):
        probe_bad = subprocess.run(
            [sys.executable, "-O", "-c", probe_snippet, bad_payload],
            capture_output=True,
            text=True,
            check=False,
        )
        assert probe_bad.returncode != 0
        assert "[ERROR]" in (probe_bad.stdout + probe_bad.stderr)


def test_zero_personal_tailnet_ids_in_repo() -> None:
    tailnet_re = re.compile(r"\btail[0-9a-f]{4,}\.ts\.net\b", re.IGNORECASE)
    guide = sync_mac_manifest.read_review_guide(REPO_ROOT).decode()
    assert not tailnet_re.search(guide)
    offenders: list[str] = []
    for path in sorted(REPO_ROOT.rglob("*")):
        if path == REPO_ROOT / "REVIEW.md":
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT)
        if any(part in sync_mac_manifest._PRUNED_DIRS for part in rel.parts):
            continue
        if rel.as_posix() == ".gitleaks.toml":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if tailnet_re.search(text):
            offenders.append(rel.as_posix())
    assert offenders == [], f"Personal tailnet ID(s) found in repo: {offenders}"


def test_check_upstream_drift_parity_and_negative_cases(tmp_path: Path) -> None:
    from scripts import check_upstream_drift

    # 1. Live repo parity passes cleanly
    proc_ok = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_upstream_drift.py"), "--check-parity"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr + proc_ok.stdout
    assert "CHECK_UPSTREAM_PARITY_OK=1 pins=53" in proc_ok.stdout

    # Copy minimal full parity tree into tmp_path for negative mutation tests
    def _clone_parity_tree(dst: Path) -> None:
        for rel in (
            "UPSTREAM_MAP.toml",
            "UPSTREAM.md",
            "mise.toml",
            "core/mise.config.toml",
            "pyproject.toml",
            "uv.lock",
            "scripts/install-mac-foundation.sh",
            ".github/workflows/ci.yml",
            ".github/workflows/weekly-upstream-drift.yml",
        ):
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
            rel_sh = sh_file.relative_to(REPO_ROOT)
            target = dst / rel_sh
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")

    # 2. Version drift in UPSTREAM.md fails closed
    t_ver = tmp_path / "ver_drift"
    _clone_parity_tree(t_ver)
    up_md = t_ver / "UPSTREAM.md"
    up_md.write_text(
        up_md.read_text(encoding="utf-8").replace("`2026.12.4`", "`2026.11.00`", 1),
        encoding="utf-8",
    )
    errs, _ = check_upstream_drift.check_parity(t_ver)
    assert any("UPSTREAM.md drift for 'mise'" in e for e in errs), errs

    # 3. Missing winner in UPSTREAM.md fails closed
    t_miss = tmp_path / "missing_winner"
    _clone_parity_tree(t_miss)
    up_md_miss = t_miss / "UPSTREAM.md"
    lines = [
        ln
        for ln in up_md_miss.read_text(encoding="utf-8").splitlines()
        if "| `zensical` |" not in ln
    ]
    up_md_miss.write_text("\n".join(lines) + "\n", encoding="utf-8")
    errs_miss, _ = check_upstream_drift.check_parity(t_miss)
    assert any("UPSTREAM.md missing [pins.*] entries: ['zensical']" in e for e in errs_miss), (
        errs_miss
    )

    # 4. mise.toml mismatch fails closed
    t_mise = tmp_path / "mise_mismatch"
    _clone_parity_tree(t_mise)
    for mfile in (t_mise / "mise.toml", t_mise / "core" / "mise.config.toml"):
        mfile.write_text(
            mfile.read_text(encoding="utf-8").replace('ruff = "0.17.7"', 'ruff = "0.17.0"'),
            encoding="utf-8",
        )
    errs_mise, _ = check_upstream_drift.check_parity(t_mise)
    assert any("mise.toml ruff=" in e for e in errs_mise), errs_mise

    # 5. uv.lock mismatch fails closed
    t_lock = tmp_path / "lock_mismatch"
    _clone_parity_tree(t_lock)
    lock_p = t_lock / "uv.lock"
    lock_p.write_text(
        lock_p.read_text(encoding="utf-8").replace(
            'name = "zensical"\nversion = "0.1.5"', 'name = "zensical"\nversion = "0.1.4"'
        ),
        encoding="utf-8",
    )
    errs_lock, _ = check_upstream_drift.check_parity(t_lock)
    assert any("uv.lock zensical==0.1.4 != UPSTREAM_MAP [pins.zensical]" in e for e in errs_lock), (
        errs_lock
    )

    # 6. Missing pyproject.toml-pinned pypi_package from uv.lock fails closed
    t_missing_lock = tmp_path / "missing_from_lock"
    _clone_parity_tree(t_missing_lock)
    missing_lock_p = t_missing_lock / "uv.lock"
    missing_lock_p.write_text(
        missing_lock_p.read_text(encoding="utf-8").replace(
            'name = "ruff"', 'name = "ruff-removed"'
        ),
        encoding="utf-8",
    )
    errs_missing_lock, _ = check_upstream_drift.check_parity(t_missing_lock)
    assert any(
        "uv.lock missing pyproject.toml-pinned pypi_package 'ruff'" in e for e in errs_missing_lock
    ), errs_missing_lock


def test_check_upstream_drift_online_mocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts import check_upstream_drift

    def _fake_get_json(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        assert url.startswith("https://")
        if url.startswith("https://api.github.com/repos/"):
            if "jdx/mise" in url:
                return {"tag_name": "v2026.11.14", "published_at": "2026-11-24T00:00:00Z"}
            return {"tag_name": "v9.9.9", "published_at": "2026-11-30T00:00:00Z"}
        if url.startswith("https://pypi.org/pypi/"):
            return {"info": {"version": "0.17.99"}}
        if url.startswith("https://registry.npmjs.org/"):
            return {"version": "0.5.1"}
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_get_json)

    sample_pins = {
        "mise": {"layer": "M0", "repo": "jdx/mise", "version": "2026.11.14"},
        "ruff": {
            "layer": "M6",
            "repo": "astral-sh/ruff",
            "pypi_package": "ruff",
            "version": "0.17.6",
        },
        "threejs-devtools-mcp": {
            "layer": "M4",
            "repo": "DmitriyGolub/threejs-devtools-mcp",
            "npm_package": "threejs-devtools-mcp",
            "version": "0.5.0",
        },
    }
    report = check_upstream_drift.run_online_checks(sample_pins)
    assert report["checked_count"] == 3
    assert report["current_count"] == 1
    assert report["drift_count"] == 2
    by_name = {item["name"]: item for item in report["items"]}
    assert by_name["mise"]["status"] == "current"
    assert by_name["ruff"]["latest_pypi"] == "0.17.99"
    assert by_name["ruff"]["status"] == "drift-available"
    assert by_name["threejs-devtools-mcp"]["latest_npm"] == "0.5.1"
    assert by_name["threejs-devtools-mcp"]["status"] == "drift-available"
    md = check_upstream_drift.render_markdown(report)
    assert "0.17.99" in md and "0.5.1" in md
    assert tmp_path.is_dir()


def test_check_upstream_drift_github_tag_prefix_filters_monorepo_releases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from scripts import check_upstream_drift

    def _fake_releases(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        _ = (headers, timeout)
        assert url == "https://api.github.com/repos/maximhq/bifrost/releases?per_page=50"
        return [
            {
                "tag_name": "helm-chart-v2.1.52",
                "published_at": "2026-12-02T09:49:57Z",
                "draft": False,
                "prerelease": False,
            },
            {
                "tag_name": "transports/v2.8.0-rc.1",
                "published_at": "2026-12-01T12:00:00Z",
                "draft": False,
                "prerelease": True,
            },
            {
                "tag_name": "ent-v2.7.0-base",
                "published_at": "2026-11-27T10:27:39Z",
                "draft": False,
                "prerelease": False,
            },
            {
                "tag_name": "transports/v2.7.0",
                "published_at": "2026-11-27T10:18:45Z",
                "draft": False,
                "prerelease": False,
            },
        ]

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_releases)

    now = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    pins_current = {
        "bifrost": {
            "layer": "M2",
            "repo": "maximhq/bifrost",
            "version": "transports/v2.7.0",
            "github_tag_prefix": "transports/v",
            "license": "Apache-2.0",
        }
    }
    rep_cur = check_upstream_drift.run_online_checks(pins_current, now=now)
    assert rep_cur["current_count"] == 1
    assert rep_cur["items"][0]["latest_github"] == "transports/v2.7.0"
    assert rep_cur["items"][0]["status"] == "current"

    pins_older = {
        "bifrost": {
            **pins_current["bifrost"],
            "version": "transports/v2.6.0",
        }
    }
    rep_drift = check_upstream_drift.run_online_checks(pins_older, cooldown_days=7, now=now)
    assert rep_drift["drift_count"] == 1
    assert rep_drift["items"][0]["status"] == "drift-available"
    assert rep_drift["items"][0]["cooldown_cleared"] is False


def test_check_upstream_drift_online_network_and_gh_failures_degrade_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import http.client
    from urllib.parse import urlparse

    from scripts import check_upstream_drift

    sample_pins = {
        "mise": {"layer": "M0", "repo": "jdx/mise", "version": "2026.11.14"},
        "ruff": {
            "layer": "M6",
            "repo": "astral-sh/ruff",
            "pypi_package": "ruff",
            "version": "0.17.6",
        },
        "threejs-devtools-mcp": {
            "layer": "M4",
            "repo": "DmitriyGolub/threejs-devtools-mcp",
            "npm_package": "threejs-devtools-mcp",
            "version": "0.5.0",
        },
    }

    # 1. RemoteDisconnected / OSError across endpoints degrades to lookup-failed without crash
    def _drop_conn(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> Any:
        if urlparse(url).hostname == "pypi.org":
            raise OSError("network unreachable")
        raise http.client.RemoteDisconnected("Remote end closed connection without response")

    with pytest.raises(OSError, match="network unreachable"):
        _drop_conn("https://pypi.org/pypi/ruff/json")
    with pytest.raises(http.client.RemoteDisconnected):
        _drop_conn("https://evil.com/pypi.org")
    with pytest.raises(http.client.RemoteDisconnected):
        _drop_conn("https://pypi.org.evil.com/pypi/ruff/json")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _drop_conn)
    rep_drop = check_upstream_drift.run_online_checks(sample_pins)
    assert rep_drop["checked_count"] == 3
    assert rep_drop["lookup_failed_count"] == 3
    assert all(item["status"] == "lookup-failed" for item in rep_drop["items"])

    # 2. gh CLI non-zero exit & subprocess.TimeoutExpired are handled cleanly without crashing
    def _fake_gh_fail(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert _kwargs.get("timeout") == 15
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="gh auth error")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr(check_upstream_drift.subprocess, "run", _fake_gh_fail)
    rep_gh_err = check_upstream_drift.run_online_checks({"mise": sample_pins["mise"]})
    assert rep_gh_err["lookup_failed_count"] == 1
    assert rep_gh_err["items"][0]["status"] == "lookup-failed"

    def _fake_gh_timeout(cmd: list[str], **_kwargs: Any) -> Any:
        assert _kwargs.get("timeout") == 15
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=15)

    monkeypatch.setattr(check_upstream_drift.subprocess, "run", _fake_gh_timeout)
    rep_gh_to = check_upstream_drift.run_online_checks({"mise": sample_pins["mise"]})
    assert rep_gh_to["lookup_failed_count"] == 1
    assert rep_gh_to["items"][0]["status"] == "lookup-failed"


def test_check_upstream_drift_pep508_exact_pin_and_ahead_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts import check_upstream_drift

    # 1. PEP508_MIN_RE parses ==, ~=, and >= pins
    assert check_upstream_drift.PEP508_MIN_RE.match("ruff==0.17.7") is not None
    assert check_upstream_drift.PEP508_MIN_RE.match("ty~=0.0.113") is not None
    assert check_upstream_drift.PEP508_MIN_RE.match("pytest>=9.2.0") is not None

    # Exact == pin mismatch in pyproject.toml fails check_parity
    t_exact = tmp_path / "exact_mismatch"
    for rel in (
        "UPSTREAM_MAP.toml",
        "UPSTREAM.md",
        "mise.toml",
        "core/mise.config.toml",
        "pyproject.toml",
        "uv.lock",
        "scripts/install-mac-foundation.sh",
        ".github/workflows/ci.yml",
        ".github/workflows/weekly-upstream-drift.yml",
    ):
        target = t_exact / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
        rel_sh = sh_file.relative_to(REPO_ROOT)
        target = t_exact / rel_sh
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")
    pyproj = t_exact / "pyproject.toml"
    base_pyproj = pyproj.read_text(encoding="utf-8")

    # Verify BOTH upstream `packaging` path and pure-stdlib fallback path on all PEP 440/508 cases
    assert check_upstream_drift._HAS_PACKAGING is True
    for use_packaging in (True, False):
        monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", use_packaging)
        mode = "packaging" if use_packaging else "stdlib"

        pyproj.write_text(
            base_pyproj.replace('"ruff>=0.17.7"', '"ruff==0.17.5"'),
            encoding="utf-8",
        )
        errs_exact, _ = check_upstream_drift.check_parity(t_exact)
        assert any("pyproject.toml exact pin ==0.17.5" in e for e in errs_exact), (mode, errs_exact)

        # Wildcard == pins fail closed regardless of extras, parens, compound clauses, or markers
        for wildcard_spec, expected_pin in (
            ("ruff==0.17.7.*", "ruff==0.17.7.*"),
            ("ruff==0.17.*", "ruff==0.17.*"),
            ("ruff [sample] == 0.17.*", "ruff==0.17.*"),
            ("ruff (==0.17.7.*)", "ruff==0.17.7.*"),
            ("ruff>=0.17.7, ==0.17.*", "ruff==0.17.*"),
            ("ruff==0.17.*; python_version < '3.0'", "ruff==0.17.*"),
            ("ruff [sample] (>=0.17.7, ==0.17.*); python_version >= '3.13'", "ruff==0.17.*"),
        ):
            pyproj.write_text(
                base_pyproj.replace('"ruff>=0.17.7"', f'"{wildcard_spec}"'),
                encoding="utf-8",
            )
            errs_wild, _ = check_upstream_drift.check_parity(t_exact)
            assert any("wildcard exact pin" in e and expected_pin in e for e in errs_wild), (
                f"[{mode}] Expected wildcard exact pin rejection for {wildcard_spec!r}; "
                f"got {errs_wild}"
            )

        # PEP 440 unequal-length exclusions, compound mismatch, and interior empty clause fail
        for failing_spec in (
            "ruff>=0.17.0, ==0.17.5",
            "ruff>=0.17.0,<0.17.7.0",
            "ruff>=0.17.0,!=0.17.7.0",
            "ruff>=0.17.0,,<1.0",
        ):
            pyproj.write_text(
                base_pyproj.replace('"ruff>=0.17.7"', f'"{failing_spec}"'),
                encoding="utf-8",
            )
            errs_fail, _ = check_upstream_drift.check_parity(t_exact)
            assert errs_fail, f"[{mode}] Expected {failing_spec!r} to fail parity"

        # Valid exact ==, >=, ~=, PEP 440 equal-value/dev, trailing comma, extras, parens, markers
        for valid_spec, target_spec in (
            ("ruff==0.17.7", '"ruff>=0.17.7"'),
            ("ruff>=0.17.7", '"ruff>=0.17.7"'),
            ("ty~=1.4.0", '"ty>=1.4.0"'),
            ("ruff [sample] == 0.17.7", '"ruff>=0.17.7"'),
            ("ruff (==0.17.7)", '"ruff>=0.17.7"'),
            ("ruff>=0.17.0, ==0.17.7", '"ruff>=0.17.7"'),
            ("ruff>=0.17.0, <1.0", '"ruff>=0.17.7"'),
            ("ruff>=0.17.0,>=0.17.7.0", '"ruff>=0.17.7"'),
            ("ruff>=0.17.7.dev1,<1.0", '"ruff>=0.17.7"'),
            ("ruff>=0.17.0,<1.0,", '"ruff>=0.17.7"'),
            ("ruff (>=0.17.0,<1.0,)", '"ruff>=0.17.7"'),
            ("ruff [sample] (>=0.17.0, <1.0); python_version >= '3.13'", '"ruff>=0.17.7"'),
        ):
            pyproj.write_text(
                base_pyproj.replace(target_spec, f'"{valid_spec}"'),
                encoding="utf-8",
            )
            errs_valid, _ = check_upstream_drift.check_parity(t_exact)
            assert errs_valid == [], (
                f"[{mode}] Expected {valid_spec!r} to pass parity; got {errs_valid}"
            )

        # Inactive environment marker in project.dependencies alongside active dev dep must pass
        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                "dependencies = [\"ruff<0.1; python_version < '3.0'\"]",
            ),
            encoding="utf-8",
        )
        errs_inactive, _ = check_upstream_drift.check_parity(t_exact)
        assert errs_inactive == [], (
            f"[{mode}] Expected inactive-marker dep to be skipped; got {errs_inactive}"
        )

        # Wildcard == policy remains enforced even with inactive marker in project.dependencies
        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                "dependencies = [\"ruff==0.17.*; python_version < '3.0'\"]",
            ),
            encoding="utf-8",
        )
        errs_inactive_wild, _ = check_upstream_drift.check_parity(t_exact)
        assert any("wildcard exact pin" in e and "ruff==0.17.*" in e for e in errs_inactive_wild), (
            f"[{mode}] Expected wildcard == to fail even under inactive marker; "
            f"got {errs_inactive_wild}"
        )

    monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", True)

    # 2. Ahead-of-upstream pins report 'ahead' (never 'drift-available'); GA > rc is drift
    def _fake_get_json(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        if "opencode" in url:
            return {"tag_name": "v2.4.2", "published_at": "2026-11-29T00:00:00Z"}
        if "xerj" in url:
            return {"tag_name": "v1.0.0", "published_at": "2026-11-30T00:00:00Z"}
        return {"tag_name": "v2026.11.14", "published_at": "2026-11-24T00:00:00Z"}

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_get_json)
    rep = check_upstream_drift.run_online_checks(
        {
            "opencode": {"layer": "M1", "repo": "sst/opencode", "version": "2.4.3"},
            "xerj": {"layer": "M3", "repo": "xerj-org/xerj", "version": "v1.0.0-rc.105"},
        }
    )
    by_name = {item["name"]: item for item in rep["items"]}
    assert by_name["opencode"]["status"] == "ahead"
    assert by_name["xerj"]["status"] == "drift-available"
    assert rep["ahead_count"] == 1
    assert rep["drift_count"] == 1


def test_check_upstream_drift_extra_markers_and_pep440_fallback_parity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from packaging.markers import Marker
    from packaging.specifiers import Specifier
    from packaging.version import Version
    from scripts import check_upstream_drift

    def _clone_parity_tree(dst: Path) -> None:
        for rel in (
            "UPSTREAM_MAP.toml",
            "UPSTREAM.md",
            "mise.toml",
            "core/mise.config.toml",
            "pyproject.toml",
            "uv.lock",
            "scripts/install-mac-foundation.sh",
            ".github/workflows/ci.yml",
            ".github/workflows/weekly-upstream-drift.yml",
        ):
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
            rel_sh = sh_file.relative_to(REPO_ROOT)
            target = dst / rel_sh
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")

    t_tree = tmp_path / "parity_tree"
    _clone_parity_tree(t_tree)
    pyproj = t_tree / "pyproject.toml"
    base_pyproj = pyproj.read_text(encoding="utf-8")

    # Separate synthetic tree where locked ruff has a PEP 440 local version label
    t_local = tmp_path / "local_ver_tree"
    _clone_parity_tree(t_local)
    for rel, old, new in (
        ("UPSTREAM_MAP.toml", 'version = "0.17.7"', 'version = "0.17.7+vendor.1"'),
        ("UPSTREAM.md", "`0.17.7`", "`0.17.7+vendor.1`"),
        ("mise.toml", 'ruff = "0.17.7"', 'ruff = "0.17.7+vendor.1"'),
        ("core/mise.config.toml", 'ruff = "0.17.7"', 'ruff = "0.17.7+vendor.1"'),
        (
            "uv.lock",
            'name = "ruff"\nversion = "0.17.7"',
            'name = "ruff"\nversion = "0.17.7+vendor.1"',
        ),
    ):
        p = t_local / rel
        p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
    local_pyproj = t_local / "pyproject.toml"
    local_base_pyproj = local_pyproj.read_text(encoding="utf-8")

    cur_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    other_minor = f"{sys.version_info.major}.{sys.version_info.minor + 1}"

    assert check_upstream_drift._HAS_PACKAGING is True
    for use_packaging in (True, False):
        monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", use_packaging)
        mode = "packaging" if use_packaging else "stdlib"

        # 1. Optional-dependencies extra marker context (extra == '<name>' vs base '' & dep-groups)
        pyproj.write_text(
            base_pyproj
            + "\n[project.optional-dependencies]\nlint = [\"ruff<0.1; extra == 'lint'\"]\n",
            encoding="utf-8",
        )
        errs_opt_active, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_opt_active), (mode, errs_opt_active)

        pyproj.write_text(
            base_pyproj
            + "\n[project.optional-dependencies]\nlint = [\"ruff<0.1; extra == 'other'\"]\n",
            encoding="utf-8",
        )
        errs_opt_inactive, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_opt_inactive == [], (mode, errs_opt_inactive)

        # PEP 685 extra name normalization (my_lint <-> My-Lint)
        pyproj.write_text(
            base_pyproj
            + "\n[project.optional-dependencies]\nmy_lint = [\"ruff<0.1; extra == 'My-Lint'\"]\n",
            encoding="utf-8",
        )
        errs_opt_norm, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_opt_norm), (mode, errs_opt_norm)

        pyproj.write_text(
            base_pyproj
            + "\n[project.optional-dependencies]\nlint = [\"ruff>=0.17.7; extra == 'lint'\"]\n",
            encoding="utf-8",
        )
        errs_opt_ok, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_opt_ok == [], (mode, errs_opt_ok)

        # Base [project.dependencies] evaluates with extra == ''
        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                "dependencies = [\"ruff<0.1; extra == 'lint'\"]",
            ),
            encoding="utf-8",
        )
        errs_base_inactive, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_base_inactive == [], (mode, errs_base_inactive)

        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                "dependencies = [\"ruff<0.1; extra == ''\"]",
            ),
            encoding="utf-8",
        )
        errs_base_active, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_base_active), (mode, errs_base_active)

        # PEP 735 [dependency-groups] evaluates with extra == '' (not an optional extra)
        pyproj.write_text(
            base_pyproj.replace(
                '"ruff>=0.17.7",',
                '"ruff>=0.17.7",\n    "ruff<0.1; extra == \'dev\'",',
            ),
            encoding="utf-8",
        )
        errs_depgrp_inactive, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_depgrp_inactive == [], (mode, errs_depgrp_inactive)

        # 2. Version-prefix markers (python_full_version == '3.13.*' and != '3.13.*')
        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                f"dependencies = [\"ruff<0.1; python_full_version == '{cur_minor}.*'\"]",
            ),
            encoding="utf-8",
        )
        errs_pfx_eq_active, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_pfx_eq_active), (mode, errs_pfx_eq_active)

        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                f"dependencies = [\"ruff<0.1; python_full_version != '{cur_minor}.*'\"]",
            ),
            encoding="utf-8",
        )
        errs_pfx_ne_inactive, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_pfx_ne_inactive == [], (mode, errs_pfx_ne_inactive)

        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                f"dependencies = [\"ruff<0.1; python_full_version == '{other_minor}.*'\"]",
            ),
            encoding="utf-8",
        )
        errs_pfx_other_inactive, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_pfx_other_inactive == [], (mode, errs_pfx_other_inactive)

        pyproj.write_text(
            base_pyproj.replace(
                "dependencies = []",
                f"dependencies = [\"ruff<0.1; python_full_version != '{other_minor}.*'\"]",
            ),
            encoding="utf-8",
        )
        errs_pfx_other_active, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_pfx_other_active), (
            mode,
            errs_pfx_other_active,
        )

        # Combined optional-extra + version-prefix marker
        combo_marker = f"extra == 'lint' and python_full_version == '{cur_minor}.*'"
        pyproj.write_text(
            base_pyproj
            + "\n[project.optional-dependencies]\n"
            + f'lint = ["ruff<0.1; {combo_marker}"]\n',
            encoding="utf-8",
        )
        errs_combo, _ = check_upstream_drift.check_parity(t_tree)
        assert any("upper bound <0.1" in e for e in errs_combo), (mode, errs_combo)

        # 3. Local version labels (e.g., ==0.17.7+vendor.1)
        pyproj.write_text(
            base_pyproj.replace('"ruff>=0.17.7"', '"ruff==0.17.7+vendor.1"'),
            encoding="utf-8",
        )
        errs_local_miss, _ = check_upstream_drift.check_parity(t_tree)
        assert any("exact pin ==0.17.7+vendor.1" in e for e in errs_local_miss), (
            mode,
            errs_local_miss,
        )

        pyproj.write_text(
            base_pyproj.replace('"ruff>=0.17.7"', '"ruff>=0.17.0,!=0.17.7+vendor.1"'),
            encoding="utf-8",
        )
        errs_local_ne_ok, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_local_ne_ok == [], (mode, errs_local_ne_ok)

        pyproj.write_text(
            base_pyproj.replace('"ruff>=0.17.7"', '"ruff>=0.17.7+vendor.1"'),
            encoding="utf-8",
        )
        errs_local_ordered_bad, _ = check_upstream_drift.check_parity(t_tree)
        assert errs_local_ordered_bad, (
            f"[{mode}] Expected ordered local specifier >=0.17.7+vendor.1 to fail"
        )

        for local_pass_spec in (
            "ruff==0.17.7+vendor.1",
            "ruff==0.17.7+VENDOR_1",
            "ruff==0.17.7",
            "ruff>=0.17.0,!=0.17.7+vendor.2",
        ):
            local_pyproj.write_text(
                local_base_pyproj.replace('"ruff>=0.17.7"', f'"{local_pass_spec}"'),
                encoding="utf-8",
            )
            errs_lp, _ = check_upstream_drift.check_parity(t_local)
            assert errs_lp == [], f"[{mode}] Expected {local_pass_spec!r} to pass; got {errs_lp}"

        for local_fail_spec in (
            "ruff==0.17.7+vendor.2",
            "ruff>=0.17.0,!=0.17.7+vendor.1",
            "ruff>=0.17.0,!=0.17.7+VENDOR-1",
            "ruff>=0.17.0,!=0.17.7",
        ):
            local_pyproj.write_text(
                local_base_pyproj.replace('"ruff>=0.17.7"', f'"{local_fail_spec}"'),
                encoding="utf-8",
            )
            errs_lf, _ = check_upstream_drift.check_parity(t_local)
            assert errs_lf, f"[{mode}] Expected {local_fail_spec!r} to fail"

        # 4. Compatible-release dev/pre/post prefixes (e.g., ~=0.17.0.dev1)
        for compat_pass_spec in (
            "ruff~=0.17.0.dev1",
            "ruff~=0.17.7.dev1",
            "ruff~=0.17.7.0.dev1",
            "ruff~=0.17.0a1",
            "ruff~=0.17.0.post1",
            "ruff~=0.17.dev1",
        ):
            pyproj.write_text(
                base_pyproj.replace('"ruff>=0.17.7"', f'"{compat_pass_spec}"'),
                encoding="utf-8",
            )
            errs_cp, _ = check_upstream_drift.check_parity(t_tree)
            assert errs_cp == [], f"[{mode}] Expected {compat_pass_spec!r} to pass; got {errs_cp}"

        for compat_fail_spec in (
            "ruff~=0.16.0.dev1",
            "ruff~=0.17.8.dev1",
            "ruff~=0.17.5.0.dev1",
            "ruff~=1.dev1",
        ):
            pyproj.write_text(
                base_pyproj.replace('"ruff>=0.17.7"', f'"{compat_fail_spec}"'),
                encoding="utf-8",
            )
            errs_cf, _ = check_upstream_drift.check_parity(t_tree)
            assert errs_cf, f"[{mode}] Expected {compat_fail_spec!r} to fail"

    monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", True)

    # 5. Direct differential parity: stdlib fallback == upstream packaging across PEP 440/508 matrix
    marker_cases = (
        "python_full_version == '3.13.*'",
        "python_full_version != '3.13.*'",
        "python_full_version == '3.12.*'",
        "python_full_version != '3.12.*'",
        "python_full_version == '3.13.0.*'",
        "python_full_version == '3.13.18.*'",
        "python_version == '3.*'",
        "python_version != '3.*'",
        "'3.13.*' == python_full_version",
        "'3.13.*' != python_full_version",
        "'3.13' <= python_version",
        "extra == 'lint'",
        "extra != 'lint'",
        "extra == 'My_Extra'",
        "extra == ''",
        "extra == 'lint' and python_full_version == '3.13.*'",
    )
    for fv in ("3.13.18", "3.13.0", "3.13.0rc1", "3.13.0.dev1", "3.13.0+local", "3.12.9"):
        pv = ".".join(fv.split(".")[:2])
        for extra_val in ("", "lint", "my-extra", "My_Extra"):
            env = {"python_full_version": fv, "python_version": pv}
            for expr in marker_cases:
                expected = Marker(expr).evaluate({**env, "extra": extra_val})
                actual = check_upstream_drift._eval_stdlib_marker(expr, extra=extra_val, env=env)
                assert actual is expected, (
                    f"Marker mismatch for {expr!r} (fv={fv!r}, extra={extra_val!r}): "
                    f"stdlib={actual} != packaging={expected}"
                )

    spec_cases = (
        ("==", "0.17.7+vendor.1"),
        ("==", "0.17.7+VENDOR_1"),
        ("==", "0.17.7"),
        ("!=", "0.17.7+vendor.1"),
        ("!=", "0.17.7"),
        ("!=", "0.17.*"),
        ("!=", "0.17.0.*"),
        ("~=", "0.17.0.dev1"),
        ("~=", "0.17.dev1"),
        ("~=", "0.17.0a1"),
        ("~=", "0.17.0.post1"),
        ("~=", "0.17.0.post1.dev1"),
        ("~=", "0.17.0.0.dev1"),
        ("~=", "1!0.17.0.dev1"),
    )
    cand_versions = (
        "0.16.9",
        "0.17.0.dev0",
        "0.17.0.dev1",
        "0.17.0.dev2",
        "0.17.0a1",
        "0.17.0",
        "0.17.0.post1",
        "0.17.7",
        "0.17.7+vendor.1",
        "0.17.7+VENDOR-1",
        "0.17.7+vendor.2",
        "0.17.7",
        "0.18.0.dev1",
        "0.18.0",
        "1!0.17.7",
        "1!0.18.0",
    )
    for op, req_ver in spec_cases:
        sp = Specifier(f"{op}{req_ver}")
        for cand in cand_versions:
            expected = sp.contains(Version(cand), prereleases=True)
            actual = check_upstream_drift._stdlib_clause_satisfied(cand, op, req_ver)
            assert actual is expected, (
                f"Specifier mismatch for {op}{req_ver} vs {cand}: "
                f"stdlib={actual} != packaging={expected}"
            )


def test_check_upstream_drift_sentinel_r1_all_7_edge_cases_and_cli_parity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from packaging.markers import Marker
    from packaging.specifiers import InvalidSpecifier, Specifier
    from scripts import check_upstream_drift

    script_path = str(REPO_ROOT / "scripts" / "check_upstream_drift.py")

    def _clone_parity_tree(dst: Path, *, ruff_version: str | None = None) -> None:
        for rel in (
            "UPSTREAM_MAP.toml",
            "UPSTREAM.md",
            "mise.toml",
            "core/mise.config.toml",
            "pyproject.toml",
            "uv.lock",
            "scripts/install-mac-foundation.sh",
            ".github/workflows/ci.yml",
            ".github/workflows/weekly-upstream-drift.yml",
        ):
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
            rel_sh = sh_file.relative_to(REPO_ROOT)
            target = dst / rel_sh
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")
        if ruff_version is not None:
            for rel, old, new in (
                ("UPSTREAM_MAP.toml", 'version = "0.17.7"', f'version = "{ruff_version}"'),
                ("UPSTREAM.md", "`0.17.7`", f"`{ruff_version}`"),
                ("mise.toml", 'ruff = "0.17.7"', f'ruff = "{ruff_version}"'),
                ("core/mise.config.toml", 'ruff = "0.17.7"', f'ruff = "{ruff_version}"'),
                (
                    "uv.lock",
                    'name = "ruff"\nversion = "0.17.7"',
                    f'name = "ruff"\nversion = "{ruff_version}"',
                ),
            ):
                p = dst / rel
                p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")

    def _assert_cli_parity(repo_dir: Path, *, expect_rc: int, label: str) -> None:
        # Run BOTH canonical uv packaging backend AND real bare `python3 -S` (no site-packages)
        pkg_proc = subprocess.run(
            [sys.executable, script_path, "--check-parity", "--repo-root", str(repo_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        bare_proc = subprocess.run(
            [sys.executable, "-S", script_path, "--check-parity", "--repo-root", str(repo_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert pkg_proc.returncode == expect_rc, (
            f"[packaging] {label}: expected rc={expect_rc}, got {pkg_proc.returncode}\n"
            f"stdout={pkg_proc.stdout}\nstderr={pkg_proc.stderr}"
        )
        assert bare_proc.returncode == expect_rc, (
            f"[python3 -S] {label}: expected rc={expect_rc}, got {bare_proc.returncode}\n"
            f"stdout={bare_proc.stdout}\nstderr={bare_proc.stderr}"
        )

    # [P1-1] Malformed candidate/locked versions fail closed (zero digit-extraction fallback)
    for case_name, bad_lock, spec in (
        ("bad_local_dots", "1.2.5+bad..1", "ruff~=1.2.0rc1"),
        ("broken_prefix", "broken1.2", "ruff~=1.2"),
        ("broken_ne", "broken1.2", "ruff!=1.2"),
    ):
        d = tmp_path / f"p1_1_{case_name}"
        _clone_parity_tree(d, ruff_version=bad_lock)
        pp = d / "pyproject.toml"
        pp.write_text(
            pp.read_text(encoding="utf-8").replace('"ruff>=0.17.7"', f'"{spec}"'),
            encoding="utf-8",
        )
        _assert_cli_parity(d, expect_rc=1, label=f"P1-1 {case_name}")

    # [P1-5] Arbitrary equality ('===') compares ORIGINAL raw lock string (case-insensitive)
    d_arb = tmp_path / "p1_5_arbitrary"
    _clone_parity_tree(d_arb, ruff_version="1.2+abc-1")
    pp_arb = d_arb / "pyproject.toml"
    base_arb = pp_arb.read_text(encoding="utf-8")
    pp_arb.write_text(
        base_arb.replace('"ruff>=0.17.7"', '"ruff===1.2+abc.1"'),
        encoding="utf-8",
    )
    _assert_cli_parity(d_arb, expect_rc=1, label="P1-5 raw 1.2+abc-1 fails ===1.2+abc.1")
    pp_arb.write_text(
        base_arb.replace('"ruff>=0.17.7"', '"ruff===1.2+ABC-1"'),
        encoding="utf-8",
    )
    _assert_cli_parity(d_arb, expect_rc=0, label="P1-5 raw 1.2+abc-1 passes ===1.2+ABC-1")

    # [P1-3] Strict PEP 440 exclusive ordered bounds (< and >) + same-release local exclusions
    for case_name, lock_ver, spec in (
        ("lt_excludes_same_release_pre", "1.2rc1", "ruff>=1.0,<1.2"),
        ("gt_excludes_same_release_post", "1.2.post1", "ruff>1.2"),
        ("gt_excludes_same_release_local", "1.2+local", "ruff>1.2"),
        ("lt_excludes_same_release_local", "1.2+local", "ruff<1.2"),
    ):
        d = tmp_path / f"p1_3_{case_name}"
        _clone_parity_tree(d, ruff_version=lock_ver)
        pp = d / "pyproject.toml"
        pp.write_text(
            pp.read_text(encoding="utf-8").replace('"ruff>=0.17.7"', f'"{spec}"'),
            encoding="utf-8",
        )
        _assert_cli_parity(d, expect_rc=1, label=f"P1-3 {case_name}")

    # [P1-2], [P1-4], [P2-6], [P2-7] CLI parity under BOTH packaging AND bare `python3 -S`
    d_mk = tmp_path / "markers_and_ascii"
    _clone_parity_tree(d_mk)
    pp_mk = d_mk / "pyproject.toml"
    base_mk = pp_mk.read_text(encoding="utf-8")

    # [P1-2] Unknown identifier, invalid '<>', bad tokens, dangling ';', undefined comparison
    for label, dep_line in (
        ("unknown_ident", "ruff<0.1; extra_typo == 'dev'"),
        ("invalid_ltgt", "ruff<0.1; python_version <> '3.12'"),
        ("bad_tokens", "ruff<0.1; python_version == '3.13' @@@"),
        ("unclosed_paren", "ruff<0.1; (python_version == '3.13'"),
        ("dangling_semicolon_spec", "ruff>=0.17.7;"),
        ("dangling_semicolon_bare", "ruff;"),
        ("no_env_var", "ruff<0.1; 'a' == 'b'"),
        ("undefined_op_nonver", "ruff<0.1; os_name ~= 'posix'"),
        ("undefined_op_badver", "ruff<0.1; python_version ~= '3.13oops'"),
        ("nonver_ne_oops", "ruff<0.1; python_version != '3.13oops'"),
        ("unicode_digits_ge", "ruff>=\uff10.\uff11\uff17.\uff16"),
        ("unicode_digits_prefix", "ruff==\uff10.\uff11\uff17.*"),
    ):
        pp_mk.write_text(
            base_mk.replace("dependencies = []", f'dependencies = ["{dep_line}"]'),
            encoding="utf-8",
        )
        _assert_cli_parity(d_mk, expect_rc=1, label=f"fail-closed {label}")

    # [P1-2] os.name alias on POSIX inside active dev extra & [P2-6] extra whitespace preservation
    for label, extra_line, expect_rc in (
        ("os_dot_name_active_fail", "ruff<0.1; os.name == 'posix' and extra == 'dev'", 1),
        ("os_dot_name_active_pass", "ruff>=0.17.7; os.name == 'posix' and extra == 'dev'", 0),
        ("extra_ws_ne_active_fail", "ruff<0.1; extra != ' dev '", 1),
        ("extra_ws_eq_inactive_pass", "ruff<0.1; extra == ' dev '", 0),
    ):
        pp_mk.write_text(
            base_mk + f'\n[project.optional-dependencies]\ndev = ["{extra_line}"]\n',
            encoding="utf-8",
        )
        _assert_cli_parity(d_mk, expect_rc=expect_rc, label=label)

    # [P1-4] Non-PEP-440 RHS equality & non-version '<' match packaging (inactive -> exit 0)
    for label, dep_line in (
        ("pyver_eq_oops_false", "ruff<0.1; python_version == '3.13oops'"),
        ("os_name_lt_false", "ruff<0.1; os_name < 'z'"),
    ):
        pp_mk.write_text(
            base_mk.replace("dependencies = []", f'dependencies = ["{dep_line}"]'),
            encoding="utf-8",
        )
        _assert_cli_parity(d_mk, expect_rc=0, label=label)

    # [P1-4] platform_release numeric version comparison (25.1.0 >= '9.0' is True, not str False!)
    monkeypatch.setattr(check_upstream_drift.platform, "release", lambda: "25.1.0")
    pp_mk.write_text(
        base_mk.replace(
            "dependencies = []",
            "dependencies = [\"ruff<0.1; platform_release >= '9.0'\"]",
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", False)
    errs_plat_rel, _ = check_upstream_drift.check_parity(d_mk)
    assert any("upper bound <0.1" in e for e in errs_plat_rel), errs_plat_rel
    monkeypatch.setattr(check_upstream_drift, "_HAS_PACKAGING", True)

    # Full differential matrix against packaging 26.4 (specifiers + markers)
    ops = ("==", "!=", "~=", ">=", ">", "<=", "<", "===")
    req_vers = (
        "1.2",
        "1.2.0",
        "1.2a1",
        "1.2rc1",
        "1.2.dev1",
        "1.2.post1",
        "1.2a1.post1",
        "1.2.post1.dev1",
        "1.2.0rc1",
        "1.2.*",
        "1.2.0.*",
        "1.2+abc.1",
        "1.2+ABC-1",
        "1",
        "1.2.5+bad..1",
        "broken1.2",
        "\uff10.\uff11\uff17.\uff16",
        "",
        "foo bar",
    )
    cands = (
        "1.1.9",
        "1.2.dev0",
        "1.2.dev1",
        "1.2a1",
        "1.2a1+loc",
        "1.2a1.post1",
        "1.2rc1",
        "1.2",
        "1.2+loc",
        "1.2+abc-1",
        "1.2+abc.1",
        "1.2.post0",
        "1.2.post1.dev0",
        "1.2.post1",
        "1.2.post1+loc",
        "1.2.post2.dev0",
        "1.2.1.dev0",
        "1.2.1",
        "1.3.dev0",
        "1.2.5+bad..1",
        "broken1.2",
        "\uff10.\uff11\uff17.\uff16",
        " 1.2 ",
    )
    for op in ops:
        for rv in req_vers:
            try:
                sp = Specifier(f"{op}{rv}")
                pkg_valid = True
            except InvalidSpecifier:
                sp = None
                pkg_valid = False
            assert check_upstream_drift._is_valid_pep440_specifier(op, rv) is pkg_valid, (op, rv)
            if sp is not None:
                for cand in cands:
                    expected = sp.contains(cand, prereleases=True)
                    actual = check_upstream_drift._stdlib_clause_satisfied(cand, op, rv)
                    assert actual is expected, (op, rv, cand, actual, expected)

    diff_markers = (
        "platform_release >= '9.0'",
        "platform_release < '9.0'",
        "platform_release == '25.*'",
        "platform_release >= '6.0'",
        "platform_release != '6.0'",
        "platform_release == '6.8.0-45-generic'",
        "'generic' in platform_release",
        "python_version != '3.13oops'",
        "python_version == '3.13oops'",
        "python_version < '3.13oops'",
        "python_version <= '3.13oops'",
        "python_version ~= '3.13oops'",
        "python_version === '3.13oops'",
        "python_version === ''",
        "'3.13oops' != python_version",
        "os.name == 'posix'",
        "os_name < 'z'",
        "os_name <= 'posix'",
        "os_name ~= 'posix'",
        "os_name === 'posix'",
        "extra != ' dev '",
        "extra == ' dev '",
        "extra_typo == 'dev'",
        "python_version <> '3.12'",
        "python_version == '3.13' @@@",
        "'a' == 'b'",
        "os_name == 'posix' or os_name ~= 'posix'",
    )
    diff_envs = (
        {
            "python_version": "3.13",
            "python_full_version": "3.13.18",
            "platform_release": "25.1.0",
            "os_name": "posix",
        },
        {
            "python_version": "3.13",
            "python_full_version": "3.13.0rc1",
            "platform_release": "6.8.0-45-generic",
            "os_name": "posix",
        },
    )
    for env in diff_envs:
        for extra_val in ("", "dev", " dev "):
            for expr in diff_markers:
                try:
                    pkg_res: tuple[str, bool | None] = (
                        "OK",
                        Marker(expr).evaluate({**env, "extra": extra_val}),
                    )
                except Exception:
                    pkg_res = ("ERR", None)
                try:
                    std_res: tuple[str, bool | None] = (
                        "OK",
                        check_upstream_drift._eval_stdlib_marker(expr, extra=extra_val, env=env),
                    )
                except ValueError:
                    std_res = ("ERR", None)
                assert std_res == pkg_res, (expr, extra_val, env, std_res, pkg_res)


def test_check_upstream_drift_sentinel_r2_lexer_escape_whitespace_cli_parity(
    tmp_path: Path,
) -> None:
    script_path = str(REPO_ROOT / "scripts" / "check_upstream_drift.py")

    def _clone_parity_tree(dst: Path, *, ruff_version: str | None = None) -> None:
        for rel in (
            "UPSTREAM_MAP.toml",
            "UPSTREAM.md",
            "mise.toml",
            "core/mise.config.toml",
            "pyproject.toml",
            "uv.lock",
            "scripts/install-mac-foundation.sh",
            ".github/workflows/ci.yml",
            ".github/workflows/weekly-upstream-drift.yml",
        ):
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
            rel_sh = sh_file.relative_to(REPO_ROOT)
            target = dst / rel_sh
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")
        if ruff_version is not None:
            for rel, old, new in (
                (
                    "UPSTREAM_MAP.toml",
                    'version = "0.17.7"',
                    f"version = {json.dumps(ruff_version)}",
                ),
                ("UPSTREAM.md", "`0.17.7`", f"`{ruff_version}`"),
                ("mise.toml", 'ruff = "0.17.7"', f"ruff = {json.dumps(ruff_version)}"),
                ("core/mise.config.toml", 'ruff = "0.17.7"', f"ruff = {json.dumps(ruff_version)}"),
                (
                    "uv.lock",
                    'name = "ruff"\nversion = "0.17.7"',
                    f'name = "ruff"\nversion = {json.dumps(ruff_version)}',
                ),
            ):
                p = dst / rel
                p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")

    def _run_both_backends(
        repo_dir: Path, *, expect_rc: int, label: str, expect_stderr: str | None = None
    ) -> None:
        for tag, cmd in (
            (
                "packaging",
                [sys.executable, script_path, "--check-parity", "--repo-root", str(repo_dir)],
            ),
            (
                "python3 -S",
                [sys.executable, "-S", script_path, "--check-parity", "--repo-root", str(repo_dir)],
            ),
        ):
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            assert proc.returncode == expect_rc, (
                f"[{tag}] {label}: expected rc={expect_rc}, got {proc.returncode}\n"
                f"stdout={proc.stdout}\nstderr={proc.stderr}"
            )
            if expect_stderr is not None:
                assert expect_stderr in proc.stderr, (
                    f"[{tag}] {label}: expected {expect_stderr!r} in stderr; got:\n{proc.stderr}"
                )

    d_mk = tmp_path / "r2_markers"
    _clone_parity_tree(d_mk)
    pp_mk = d_mk / "pyproject.toml"
    base_mk = pp_mk.read_text(encoding="utf-8")

    # [P1-1] Marker lexical whitespace: strictly ASCII [ \t] (reject NBSP & LF/CR; allow tabs)
    for label, dep_line, expect_rc in (
        (
            "nbsp_between_clauses",
            "ruff>=0.17.7; os_name == 'posix'\u00a0and python_version >= '3.13'",
            1,
        ),
        ("nbsp_leading_edge", "ruff>=0.17.7;\u00a0os_name == 'posix'", 1),
        ("nbsp_in_not_in", "ruff>=0.17.7; 'z' not\u00a0in os_name", 1),
        (
            "newline_between_clauses",
            "ruff>=0.17.7; os_name == 'posix'\nand python_version >= '3.13'",
            1,
        ),
        ("cr_between_clauses", "ruff>=0.17.7; os_name == 'posix'\rand python_version >= '3.13'", 1),
        ("newline_leading_edge", "ruff>=0.17.7;\nos_name == 'posix'", 1),
        ("newline_trailing_edge", "ruff>=0.17.7; os_name == 'posix'\n", 1),
        ("newline_in_not_in", "ruff>=0.17.7; 'z' not\nin os_name", 1),
        ("valid_tabs_pass", "ruff>=0.17.7;\tos_name\t==\t'posix'\tand\t'z'\tnot\tin\tos_name", 0),
        (
            "valid_tabs_active_fail",
            "ruff<0.1;\tos_name\t==\t'posix'\tand\t'z'\tnot\tin\tos_name",
            1,
        ),
    ):
        pp_mk.write_text(
            base_mk.replace("dependencies = []", f"dependencies = [{json.dumps(dep_line)}]"),
            encoding="utf-8",
        )
        _run_both_backends(d_mk, expect_rc=expect_rc, label=f"P1-1 {label}")

    # [P1-2] Quoted marker string literals: decode valid escapes via ast.literal_eval, reject bad
    for label, dep_line, expect_rc in (
        ("valid_hex_escape_rhs_pass", r"ruff>=0.17.7; os_name == '\x70osix'", 0),
        ("valid_hex_escape_rhs_active_fail", r"ruff<0.1; os_name == '\x70osix'", 1),
        ("valid_hex_escape_lhs_pass", r"ruff>=0.17.7; '\x70osix' == os_name", 0),
        ("valid_hex_escape_lhs_active_fail", r"ruff<0.1; '\x70osix' == os_name", 1),
        ("malformed_escape_rhs", r"ruff>=0.17.7; os_name == '\xZ1'", 1),
        ("malformed_escape_lhs", r"ruff>=0.17.7; '\xZ1' == os_name", 1),
        ("embedded_lf_rhs", "ruff>=0.17.7; os_name == 'line\nbreak'", 1),
        ("embedded_lf_lhs", "ruff>=0.17.7; 'line\nbreak' == os_name", 1),
        ("embedded_cr_rhs", "ruff>=0.17.7; os_name == 'line\rbreak'", 1),
        ("dangling_backslash_quote", r"ruff>=0.17.7; os_name == 'posix\'", 1),
    ):
        pp_mk.write_text(
            base_mk.replace("dependencies = []", f"dependencies = [{json.dumps(dep_line)}]"),
            encoding="utf-8",
        )
        _run_both_backends(d_mk, expect_rc=expect_rc, label=f"P1-2 {label}")

    # [P1-3] Marker '===' operand validation (reject whitespace, ';', ')'; allow ',', '(')
    for label, dep_line, expect_rc in (
        ("marker_arb_semicolon", "ruff>=0.17.7; python_version === '3;13'", 1),
        ("marker_arb_rparen", "ruff>=0.17.7; python_version === '3)13'", 1),
        ("marker_arb_space", "ruff>=0.17.7; python_version === '3 13'", 1),
        ("marker_arb_comma_valid_inactive", "ruff<0.1; python_version === '3,13'", 0),
        ("marker_arb_lparen_valid_inactive", "ruff<0.1; python_version === '3(13'", 0),
    ):
        pp_mk.write_text(
            base_mk.replace("dependencies = []", f"dependencies = [{json.dumps(dep_line)}]"),
            encoding="utf-8",
        )
        _run_both_backends(d_mk, expect_rc=expect_rc, label=f"P1-3 {label}")

    # [P1-4] Preserve raw uv.lock version whitespace for pin comparison & === arbitrary equality
    for label, padded_ver in (("trailing_space", "0.17.7 "), ("leading_space", " 0.17.7")):
        # (a) uv.lock-only whitespace drift fails BOTH UPSTREAM_MAP pin AND ruff===0.17.7
        d_ws = tmp_path / f"p1_4_{label}"
        _clone_parity_tree(d_ws)
        lock_p = d_ws / "uv.lock"
        lock_p.write_text(
            lock_p.read_text(encoding="utf-8").replace(
                'name = "ruff"\nversion = "0.17.7"',
                f'name = "ruff"\nversion = {json.dumps(padded_ver)}',
                1,
            ),
            encoding="utf-8",
        )
        pp_ws = d_ws / "pyproject.toml"
        pp_ws.write_text(
            pp_ws.read_text(encoding="utf-8").replace('"ruff>=0.17.7"', '"ruff===0.17.7"'),
            encoding="utf-8",
        )
        _run_both_backends(
            d_ws,
            expect_rc=1,
            label=f"P1-4 {label} arbitrary ===0.17.7",
            expect_stderr="arbitrary pin ===0.17.7",
        )

    # [P2-5] Allow '(' in arbitrary '===' requirement token boundary (reject ')')
    d_lparen = tmp_path / "p2_5_lparen"
    _clone_parity_tree(d_lparen, ruff_version="build(1")
    pp_lp = d_lparen / "pyproject.toml"
    base_lp = pp_lp.read_text(encoding="utf-8")
    for label, req_spec, expect_rc in (
        ("arb_lparen_bare", "ruff===build(1", 0),
        ("arb_lparen_wrapped", "ruff(===build(1)", 0),
        ("arb_rparen_invalid", "ruff===build(1)", 1),
    ):
        pp_lp.write_text(
            base_lp.replace('"ruff>=0.17.7"', json.dumps(req_spec)),
            encoding="utf-8",
        )
        _run_both_backends(d_lparen, expect_rc=expect_rc, label=f"P2-5 {label}")


def test_check_upstream_drift_cooldown_reporting_and_registry_publish_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from scripts import check_upstream_drift

    def _fake_get_json(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        # (a) npm pin: old GitHub release (>7d), fresh npm time[<ver>] (<7d) -> NOT ready
        if "api.github.com/repos/promptfoo/promptfoo" in url:
            return {"tag_name": "0.127.0", "published_at": "2026-11-01T00:00:00Z"}
        if url == "https://registry.npmjs.org/promptfoo":
            return {
                "dist-tags": {"latest": "0.127.0"},
                "time": {
                    "0.126.0": "2026-11-18T19:05:22.152Z",
                    "0.127.0": "2026-11-30T12:00:00.000Z",
                },
            }
        # (b) Exact 7.0d boundary (>=7d ready) vs 7d - 1s (NOT ready, floored < 7.0)
        if "api.github.com/repos/jdx/mise" in url:
            return {"tag_name": "v2026.12.0", "published_at": "2026-11-25T00:00:00Z"}
        if "api.github.com/repos/astral-sh/uv" in url:
            return {"tag_name": "0.13.12", "published_at": "2026-11-25T00:00:01Z"}
        # (c) Unknown publish date on GitHub-only pin -> NOT ready, counted in drift_unknown_count
        if "api.github.com/repos/FiloSottile/age" in url:
            return {"tag_name": "v1.4.0", "published_at": ""}
        # (d1) PyPI pin with no file times must NOT fall back to old GitHub date
        if "api.github.com/repos/astral-sh/ty" in url:
            return {"tag_name": "1.0.0", "published_at": "2026-11-01T00:00:00Z"}
        if "pypi.org/pypi/ty/json" in url:
            return {"info": {"version": "1.0.0"}, "releases": {"1.0.0": []}}
        # (d2) PyPI pin with mixed timezone offsets picks chronological UTC min (not string min)
        if "api.github.com/repos/ahujasid/mcp-for-blender" in url:
            raise OSError("no github releases")
        if "pypi.org/pypi/mcp-for-blender/json" in url:
            return {
                "info": {"version": "2.4.1"},
                "releases": {
                    "2.4.1": [
                        # 09:00+05:00 == 04:00Z (earlier than 07:00Z despite "09" > "07")
                        {"upload_time_iso_8601": "2026-12-01T09:00:00+05:00"},
                        {"upload_time_iso_8601": "2026-12-01T07:00:00Z"},
                    ]
                },
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_get_json)

    # Also verify naive `now` is normalized to UTC rather than local system timezone.
    naive_now = datetime(2026, 12, 2, 0, 0)
    aware_now = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    pins = {
        "promptfoo": {
            "layer": "M3",
            "repo": "promptfoo/promptfoo",
            "npm_package": "promptfoo",
            "version": "0.126.0",
        },
        "mise": {"layer": "M0", "repo": "jdx/mise", "version": "2026.11.14"},
        "uv": {"layer": "M0", "repo": "astral-sh/uv", "version": "0.13.10"},
        "age": {"layer": "M0", "repo": "FiloSottile/age", "version": "1.3.2"},
        "ty": {
            "layer": "M6",
            "repo": "astral-sh/ty",
            "pypi_package": "ty",
            "version": "0.0.113",
        },
        "mcp-for-blender": {
            "layer": "M4",
            "repo": "ahujasid/mcp-for-blender",
            "pypi_package": "mcp-for-blender",
            "version": "2.3.4",
        },
    }
    rep = check_upstream_drift.run_online_checks(pins, cooldown_days=7, now=aware_now)
    rep_naive = check_upstream_drift.run_online_checks(pins, cooldown_days=7, now=naive_now)
    assert rep == rep_naive

    assert rep["cooldown_days"] == 7
    assert rep["drift_count"] == 6
    assert rep["drift_ready_count"] == 1
    assert rep["drift_cooldown_count"] == 3
    assert rep["drift_unknown_count"] == 2
    assert (
        rep["drift_ready_count"] + rep["drift_cooldown_count"] + rep["drift_unknown_count"]
        == rep["drift_count"]
    )

    by_name = {item["name"]: item for item in rep["items"]}

    # (a) npm pin uses npm time[ver] (NOT old GitHub date)
    assert by_name["promptfoo"]["published_at"] == "2026-11-30T12:00:00Z"
    assert by_name["promptfoo"]["cooldown_cleared"] is False
    assert by_name["promptfoo"]["cooldown_clears_at"] == "2026-12-07T12:00:00Z"

    # (b) Exact 7.0d boundary vs 7d - 1s
    assert by_name["mise"]["cooldown_cleared"] is True
    assert by_name["mise"]["release_age_days"] == 7.0
    assert by_name["uv"]["cooldown_cleared"] is False
    assert by_name["uv"]["release_age_days"] == 6.99

    # (c) Unknown publish date on GitHub pin -> None / NOT ready
    assert by_name["age"]["published_at"] is None
    assert by_name["age"]["cooldown_cleared"] is None
    assert by_name["age"]["cooldown_clears_at"] is None

    # (d1) PyPI pin with no file times -> None / NOT ready (zero fallback to old GitHub date)
    assert by_name["ty"]["published_at"] is None
    assert by_name["ty"]["cooldown_cleared"] is None

    # (d2) PyPI mixed-offset chronological UTC minimum
    assert by_name["mcp-for-blender"]["published_at"] == "2026-12-01T04:00:00Z"
    assert by_name["mcp-for-blender"]["cooldown_cleared"] is False
    assert by_name["mcp-for-blender"]["cooldown_clears_at"] == "2026-12-08T04:00:00Z"

    md = check_upstream_drift.render_markdown(rep)
    assert "Ready >=`7d`: `1`, In Cooldown: `3`, Unknown: `2`" in md
    assert "| `ready` |" in md
    assert "| `wait (2026-12-07)` |" in md
    assert "| `wait (2026-12-08)` |" in md
    assert "| `unknown` |" in md

    assert check_upstream_drift.main(["--cooldown-days", "-1"]) == 2


def test_check_upstream_drift_filters_yanked_pypi_files_and_releases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from scripts import check_upstream_drift

    def _fake_get_json(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        if url.startswith("https://api.github.com/repos/"):
            raise OSError("skip github")
        # 1. Wholly yanked via info.yanked=True even with an old file -> must stay unknown/not ready
        if url == "https://pypi.org/pypi/pkg-info-yanked/json":
            return {
                "info": {"version": "2.0.0", "yanked": True},
                "releases": {
                    "2.0.0": [{"upload_time_iso_8601": "2026-11-01T00:00:00Z", "yanked": False}]
                },
            }
        # 2. All files in releases[ver] yanked=True -> must stay unknown/not ready
        if url == "https://pypi.org/pypi/pkg-all-files-yanked/json":
            return {
                "info": {"version": "2.0.0", "yanked": False},
                "releases": {
                    "2.0.0": [
                        {"upload_time_iso_8601": "2026-11-01T00:00:00Z", "yanked": True},
                        {"upload_time_iso_8601": "2026-11-10T00:00:00Z", "yanked": True},
                    ]
                },
            }
        # 3. Old yanked file + fresh usable file -> fresh date governs (NOT matured by yanked file)
        if url == "https://pypi.org/pypi/pkg-mixed-yanked/json":
            return {
                "info": {"version": "2.0.0", "yanked": False},
                "releases": {
                    "2.0.0": [
                        {"upload_time_iso_8601": "2026-11-01T00:00:00Z", "yanked": True},
                        {"upload_time_iso_8601": "2026-12-01T06:00:00Z", "yanked": False},
                    ]
                },
            }
        # 4. urls fallback when releases absent -> filters yanked files and picks UTC min
        if url == "https://pypi.org/pypi/pkg-urls-only/json":
            return {
                "info": {"version": "2.0.0", "yanked": False},
                "urls": [
                    {"upload_time_iso_8601": "2026-11-01T00:00:00Z", "yanked": True},
                    {"upload_time_iso_8601": "2026-11-20T00:00:00Z", "yanked": False},
                ],
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_get_json)

    fixed_now = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    rep = check_upstream_drift.run_online_checks(
        {
            "pkg-info-yanked": {
                "layer": "M3",
                "repo": "example/a",
                "pypi_package": "pkg-info-yanked",
                "version": "1.0.0",
            },
            "pkg-all-files-yanked": {
                "layer": "M3",
                "repo": "example/b",
                "pypi_package": "pkg-all-files-yanked",
                "version": "1.0.0",
            },
            "pkg-mixed-yanked": {
                "layer": "M3",
                "repo": "example/c",
                "pypi_package": "pkg-mixed-yanked",
                "version": "1.0.0",
            },
            "pkg-urls-only": {
                "layer": "M3",
                "repo": "example/d",
                "pypi_package": "pkg-urls-only",
                "version": "1.0.0",
            },
        },
        cooldown_days=7,
        now=fixed_now,
    )
    assert rep["drift_count"] == 4
    assert rep["drift_ready_count"] == 1
    assert rep["drift_cooldown_count"] == 1
    assert rep["drift_unknown_count"] == 2

    by_name = {item["name"]: item for item in rep["items"]}
    assert by_name["pkg-info-yanked"]["published_at"] is None
    assert by_name["pkg-info-yanked"]["cooldown_cleared"] is None
    assert by_name["pkg-all-files-yanked"]["published_at"] is None
    assert by_name["pkg-all-files-yanked"]["cooldown_cleared"] is None
    assert by_name["pkg-mixed-yanked"]["published_at"] == "2026-12-01T06:00:00Z"
    assert by_name["pkg-mixed-yanked"]["cooldown_cleared"] is False
    assert by_name["pkg-urls-only"]["published_at"] == "2026-11-20T00:00:00Z"
    assert by_name["pkg-urls-only"]["cooldown_cleared"] is True


def test_check_upstream_drift_registry_failures_fractional_seconds_and_none_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from scripts import check_upstream_drift

    # [NB-2] None / non-str tolerance in timestamp & cooldown helpers
    fixed_now = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    assert check_upstream_drift._parse_utc_iso(None) is None
    assert check_upstream_drift._parse_utc_iso(123) is None
    assert check_upstream_drift._parse_utc_iso("2026-11-25") is None
    assert check_upstream_drift._evaluate_cooldown(None, cooldown_days=7, now=fixed_now) == (
        None,
        None,
        "",
    )

    # [P2-3] Fractional seconds preserved (2026-11-25T00:00:00.999Z < 7d at Dec 2 00:00:00Z)
    # and date-only strings rejected as unknown/untrusted.
    age_frac, cleared_frac, clears_frac = check_upstream_drift._evaluate_cooldown(
        "2026-11-25T00:00:00.999Z", cooldown_days=7, now=fixed_now
    )
    assert cleared_frac is False
    assert age_frac == 6.99
    assert clears_frac == "2026-12-02T00:00:00.999Z"

    age_date_only, cleared_date_only, clears_date_only = check_upstream_drift._evaluate_cooldown(
        "2026-11-25", cooldown_days=7, now=fixed_now
    )
    assert (age_date_only, cleared_date_only, clears_date_only) == (None, None, "")

    # [P1-2] All 4 registry failure cases (npm empty, npm error, PyPI empty, PyPI error)
    # with an old (>7d) GitHub release present must NEVER fall back to GitHub tag or date,
    # PLUS fractional-second npm/PyPI timestamp preservation end-to-end.
    def _fake_get_json(
        url: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> Any:
        if url.startswith("https://api.github.com/repos/"):
            return {"tag_name": "v9.9.9", "published_at": "2026-11-01T00:00:00Z"}
        if url == "https://registry.npmjs.org/npm-empty":
            return {}
        if url == "https://registry.npmjs.org/npm-error":
            raise OSError("npm unreachable")
        if url == "https://pypi.org/pypi/pypi-empty/json":
            return {}
        if url == "https://pypi.org/pypi/pypi-error/json":
            raise OSError("pypi unreachable")
        if url == "https://registry.npmjs.org/npm-frac":
            return {
                "dist-tags": {"latest": "2.0.0"},
                "time": {"2.0.0": "2026-11-25T00:00:00.999Z"},
            }
        if url == "https://pypi.org/pypi/pypi-date-only/json":
            return {
                "info": {"version": "2.0.0"},
                "releases": {"2.0.0": [{"upload_time_iso_8601": "2026-11-20"}]},
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _fake_get_json)

    rep = check_upstream_drift.run_online_checks(
        {
            "npm-empty": {
                "layer": "M3",
                "repo": "example/npm-empty",
                "npm_package": "npm-empty",
                "version": "1.0.0",
            },
            "npm-error": {
                "layer": "M3",
                "repo": "example/npm-error",
                "npm_package": "npm-error",
                "version": "1.0.0",
            },
            "pypi-empty": {
                "layer": "M3",
                "repo": "example/pypi-empty",
                "pypi_package": "pypi-empty",
                "version": "1.0.0",
            },
            "pypi-error": {
                "layer": "M3",
                "repo": "example/pypi-error",
                "pypi_package": "pypi-error",
                "version": "1.0.0",
            },
            "npm-frac": {
                "layer": "M3",
                "repo": "example/npm-frac",
                "npm_package": "npm-frac",
                "version": "1.0.0",
            },
            "pypi-date-only": {
                "layer": "M3",
                "repo": "example/pypi-date-only",
                "pypi_package": "pypi-date-only",
                "version": "1.0.0",
            },
        },
        cooldown_days=7,
        now=fixed_now,
    )
    assert rep["lookup_failed_count"] == 4
    assert rep["drift_count"] == 2
    assert rep["drift_ready_count"] == 0
    assert rep["drift_cooldown_count"] == 1
    assert rep["drift_unknown_count"] == 1

    by_name = {item["name"]: item for item in rep["items"]}
    for fail_key in ("npm-empty", "npm-error", "pypi-empty", "pypi-error"):
        assert by_name[fail_key]["status"] == "lookup-failed"
        assert by_name[fail_key]["latest_github"] == "v9.9.9"
        assert by_name[fail_key]["published_at"] is None
        assert by_name[fail_key]["cooldown_cleared"] is None

    assert by_name["npm-frac"]["published_at"] == "2026-11-25T00:00:00.999Z"
    assert by_name["npm-frac"]["cooldown_cleared"] is False
    assert by_name["npm-frac"]["release_age_days"] == 6.99

    assert by_name["pypi-date-only"]["status"] == "drift-available"
    assert by_name["pypi-date-only"]["published_at"] is None
    assert by_name["pypi-date-only"]["cooldown_cleared"] is None


def _lifecycle_fake(responses: dict[str, Any]) -> Any:
    import email.message
    import urllib.error

    def _fake(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> Any:
        _ = (headers, timeout)
        if url in responses:
            value = responses[url]
        elif "/git/ref/tags/" in url:
            value = 404
        elif "/releases?per_page=" in url:
            value = []
        else:
            raise AssertionError(f"Unexpected URL: {url}")
        if value == 404:
            raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), None)
        if isinstance(value, Exception):
            raise value
        return value

    return _fake


def test_upstream_lifecycle_classifies_controls_and_never_clears_on_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import check_upstream_drift

    gh = "https://api.github.com/repos/"
    ruff_files = [{"yanked": False, "upload_time_iso_8601": "2026-11-19T15:55:52Z"}]
    responses: dict[str, Any] = {
        # Maintained official positive: the PyPI release links back to the pinned repository.
        gh + "astral-sh/ruff": {"full_name": "astral-sh/ruff", "archived": False},
        "https://pypi.org/pypi/ruff/0.17.6/json": {
            "info": {"project_urls": {"Source": "https://github.com/astral-sh/ruff"}},
            "urls": ruff_files,
        },
        # Archived control: release metadata alone would call this current.
        gh + "atom/atom": {"full_name": "atom/atom", "archived": True},
        gh + "atom/atom/git/ref/tags/v1.60.0": {"ref": "refs/tags/v1.60.0"},
        # Withdrawn controls: every PyPI file yanked, and a deprecated npm version.
        gh + "example/yanked": {"full_name": "example/yanked", "archived": False},
        "https://pypi.org/pypi/yanked-pkg/1.0.0/json": {
            "info": {"project_urls": {"Source": "https://github.com/example/yanked"}},
            "urls": [{"yanked": True}],
        },
        gh + "example/deprecated": {"full_name": "example/deprecated", "archived": False},
        "https://registry.npmjs.org/deprecated-pkg/2.0.0": {
            "deprecated": "use another package",
            "repository": {"url": "git+https://github.com/example/deprecated.git"},
        },
        # Unpinned control: no upstream tag carries the pinned identifier.
        gh + "example/dated": {"full_name": "example/dated", "archived": False},
        gh + "example/dated/releases?per_page=30": [{"tag_name": "v3.0.0"}],
        # Tag schemes are learned from recent releases when the common forms are absent.
        gh + "openai/codex": {"full_name": "openai/codex", "archived": False},
        gh + "openai/codex/releases?per_page=30": [{"tag_name": "rust-v0.174.0"}],
        gh + "openai/codex/git/ref/tags/rust-v0.172.0": {"ref": "refs/tags/rust-v0.172.0"},
        gh + "upstash/context7": {"full_name": "upstash/context7", "archived": False},
        gh + "upstash/context7/releases?per_page=30": [{"tag_name": "@upstash/context7-mcp@4.9.2"}],
        gh + "upstash/context7/git/ref/tags/@upstash/context7-mcp@4.9.1": {"ref": "refs/tags/x"},
        # Unofficial control: the registry artifact comes from a different owner's repository.
        gh + "astral-sh/ty": {"full_name": "astral-sh/ty", "archived": False},
        "https://pypi.org/pypi/ty/0.0.113/json": {
            "info": {"project_urls": {"Source": "https://github.com/someone-else/ty-fork"}},
            "urls": ruff_files,
        },
        gh + "someone-else/ty-fork": {"full_name": "someone-else/ty-fork", "archived": False},
        # A renamed repository still matches once GitHub resolves the redirect.
        gh + "r-spring/td": {"full_name": "r-spring/td", "archived": False},
        "https://registry.npmjs.org/@bottobot%2Ftd/2.8.0": {
            "repository": {"url": "git+https://github.com/bottobot/td.git"}
        },
        gh + "bottobot/td": {"full_name": "r-spring/td", "archived": False},
        # Inconclusive control: the authority is unavailable, which is not drift and not clear.
        gh + "example/offline": OSError("network unreachable"),
        gh + "example/offline/git/ref/tags/v1.0.0": OSError("network unreachable"),
    }
    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", _lifecycle_fake(responses))

    def pin(repo: str, version: str, **extra: str) -> dict[str, str]:
        return {"layer": "M0", "repo": repo, "version": version, **extra}

    pins = {
        "ruff": pin("astral-sh/ruff", "0.17.6", pypi_package="ruff"),
        "atom": pin("atom/atom", "1.60.0"),
        "yanked": pin("example/yanked", "1.0.0", pypi_package="yanked-pkg"),
        "deprecated": pin("example/deprecated", "2.0.0", npm_package="deprecated-pkg"),
        "dated": pin("example/dated", "2026-11-28"),
        "ty": pin("astral-sh/ty", "0.0.113", pypi_package="ty"),
        "td": pin("r-spring/td", "2.8.0", npm_package="@bottobot/td"),
        "offline": pin("example/offline", "1.0.0"),
        "codex": pin("openai/codex", "0.172.0"),
        "context7": pin("upstash/context7", "4.9.1"),
    }
    rows = check_upstream_drift.run_lifecycle_checks(pins)
    assert {name: row["lifecycle"] for name, row in rows.items()} == {
        "ruff": "maintained",
        "atom": "archived",
        "yanked": "withdrawn",
        "deprecated": "withdrawn",
        "dated": "unpinned",
        "ty": "identity-mismatch",
        "td": "maintained",
        "offline": "unknown",
        "codex": "maintained",
        "context7": "maintained",
    }
    assert rows["ty"]["registry_repos"] == ["someone-else/ty-fork"]
    assert rows["td"]["registry_identity"] == "match"
    assert rows["atom"]["pinned_artifact"] == "present"

    def report_for(names: list[str], *, lookup_failed: int = 0) -> dict[str, Any]:
        report = {
            "schema": "mac.upstream-drift.v2",
            "checked_count": len(names),
            "current_count": len(names) - lookup_failed,
            "drift_count": 0,
            "lookup_failed_count": lookup_failed,
            "items": [
                {
                    "name": n,
                    "layer": "M0",
                    "pinned": pins[n]["version"],
                    "latest_github": pins[n]["version"],
                    "latest_pypi": None,
                    "latest_npm": None,
                    "status": "current",
                }
                for n in names
            ],
        }
        return check_upstream_drift.attach_lifecycle(report, {n: rows[n] for n in names})

    clear = report_for(["ruff", "td"])
    assert clear["verdict"] == "clear"
    assert report_for(["ruff", "offline"])["verdict"] == "inconclusive"
    assert report_for(["ruff"], lookup_failed=1)["verdict"] == "inconclusive"
    attention = report_for(list(pins))
    assert attention["verdict"] == "attention"
    assert attention["lifecycle_negative_count"] == 5
    assert attention["lifecycle_unknown_count"] == 1
    md = check_upstream_drift.render_markdown(attention)
    assert "Verdict: `attention`" in md
    assert "| `atom` | `M0` | `1.60.0` |" in md and "| `current` | `archived` |" in md


_WEEKLY_REPLAY_SHIM = """
import copy, json, os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import check_upstream_drift as drift

fixture = json.load(open(os.environ["DRIFT_REPLAY"], encoding="utf-8"))
drift.run_online_checks = lambda pins, **_kw: copy.deepcopy(fixture["release"])
drift.run_lifecycle_checks = lambda pins, previous=None: copy.deepcopy(fixture["lifecycle"])
sys.exit(drift.main(sys.argv[2:]))
"""


def _weekly_replay_fixture(scenario: str) -> dict[str, Any]:
    live = json.loads(
        (REPO_ROOT / "tests/fixtures/upstream_lifecycle_live_20261205.json").read_text("utf-8")
    )
    if scenario == "full-snapshot":
        return live
    healthy = {
        name: {
            "lifecycle": "maintained",
            "repo_state": "maintained",
            "pinned_artifact": "present",
            "registry_identity": "match" if row["registry_identity"] else None,
        }
        for name, row in live["lifecycle"].items()
    }
    if scenario == "negative":
        healthy["ruff"].update(lifecycle="identity-mismatch", registry_identity="identity-mismatch")
    if scenario == "unknown-only":
        healthy["ruff"].update(lifecycle="unknown", repo_state="unknown")
    return {"release": live["release"], "lifecycle": healthy}


@pytest.mark.parametrize(
    ("scenario", "expected_rc", "verdict", "annotation"),
    [
        ("maintained", 0, "clear", None),
        ("negative", 3, "attention", "::error title=Upstream lifecycle attention::ruff"),
        (
            "unknown-only",
            0,
            "inconclusive",
            "::warning title=Upstream lifecycle inconclusive::ruff",
        ),
        ("full-snapshot", 3, "attention", "duckdb, gokayfem/shader-skills"),
    ],
)
def test_weekly_workflow_step_enforces_lifecycle_and_keeps_reports(
    tmp_path: Path, scenario: str, expected_rc: int, verdict: str, annotation: str | None
) -> None:
    """Run the weekly step's own shell text with only the network results replayed."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/weekly-upstream-drift.yml").read_text("utf-8")
    )
    steps = workflow["jobs"]["upstream-release-drift"]["steps"]
    check = next(s for s in steps if "check_upstream_drift.py" in s.get("run", ""))
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert "--lifecycle-gate negative" in check["run"]
    assert upload["if"] == "${{ !cancelled() }}", "reports must upload after a failed gate"

    fixture = tmp_path / "replay.json"
    fixture.write_text(json.dumps(_weekly_replay_fixture(scenario)), encoding="utf-8")
    shim = tmp_path / "shim.py"
    shim.write_text(_WEEKLY_REPLAY_SHIM, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{shim}" "$@"\n')
    (bin_dir / "python3").chmod(0o755)
    report = tmp_path / "upstream-drift-report.json"
    summary = tmp_path / "step-summary.md"
    step = subprocess.run(
        [shutil.which("bash") or "/bin/bash", "-c", check["run"]],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "DRIFT_REPLAY": str(fixture),
            "REPORT_PATH": str(report),
            "GITHUB_STEP_SUMMARY": str(summary),
            "GH_TOKEN": "unused",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    # The step's exit is the job's outcome; both reports exist whatever it is.
    assert step.returncode == expected_rc, step.stderr
    assert "CHECK_UPSTREAM_PARITY_OK=1 pins=53" in step.stdout
    rendered = json.loads(report.read_text(encoding="utf-8"))
    assert rendered["verdict"] == verdict
    assert rendered["cooldown_days"] == 7
    assert f"Verdict: `{verdict}`" in summary.read_text(encoding="utf-8")
    if verdict == "inconclusive":
        assert "**INCONCLUSIVE:**" in summary.read_text(encoding="utf-8")
    if annotation:
        assert annotation in step.stderr
    else:
        assert "::" not in step.stderr


def test_upstream_identity_and_tag_evidence_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import check_upstream_drift

    gh = "https://api.github.com/repos/"
    files = [{"yanked": False}]

    def pypi(urls: dict[str, str]) -> dict[str, Any]:
        return {"info": {"project_urls": urls}, "urls": files}

    responses: dict[str, Any] = {
        # Conflicting pair: the source field names a fork, documentation names the upstream.
        gh + "astral-sh/ruff": {"full_name": "astral-sh/ruff", "archived": False},
        "https://pypi.org/pypi/ruff/0.17.6/json": pypi(
            {
                "Source": "https://github.com/someone/ruff-fork",
                "Documentation": "https://github.com/astral-sh/ruff",
            }
        ),
        gh + "someone/ruff-fork": {"full_name": "someone/ruff-fork", "archived": False},
        # Matching source field, with a sponsor link ignored as a non-repository URL.
        gh + "pydantic/pydantic": {"full_name": "pydantic/pydantic", "archived": False},
        "https://pypi.org/pypi/pydantic/2.14.4/json": pypi(
            {
                "Source": "https://github.com/pydantic/pydantic",
                "Funding": "https://github.com/sponsors/samuelcolvin",
            }
        ),
        # Canonical redirect from the registry's source field.
        gh + "ahujasid/mcp-for-blender": {"full_name": "ahujasid/mcp-for-blender"},
        "https://pypi.org/pypi/mcp-for-blender/2.3.4/json": pypi(
            {"Repository": "https://github.com/ahujasid/blender-mcp"}
        ),
        gh + "ahujasid/blender-mcp": {"full_name": "ahujasid/mcp-for-blender"},
        # Homepage-only evidence counts as supporting identity.
        gh + "stanfordnlp/dspy": {"full_name": "stanfordnlp/dspy"},
        "https://pypi.org/pypi/dspy/3.5.0/json": pypi(
            {"homepage": "https://github.com/stanfordnlp/dspy"}
        ),
        # Ambiguous: two source fields disagree.
        gh + "pola-rs/polars": {"full_name": "pola-rs/polars"},
        "https://pypi.org/pypi/polars/2.2.0/json": pypi(
            {
                "Repository": "https://github.com/pola-rs/polars",
                "Source": "https://github.com/other/polars-mirror",
            }
        ),
        gh + "other/polars-mirror": {"full_name": "other/polars-mirror"},
        # Authoritative stable pin with a recorded object.
        gh + "casey/just": {"full_name": "casey/just", "archived": False},
        gh + "casey/just/git/ref/tags/1.59.0": {"object": {"sha": "a" * 40, "type": "commit"}},
        # The same tag now resolves to another object than the previous report recorded.
        gh + "jdx/fnox": {"full_name": "jdx/fnox", "archived": False},
        gh + "jdx/fnox/git/ref/tags/v1.50.0": {"object": {"sha": "c" * 40, "type": "commit"}},
        # Readable but private, and a lookup refused with 403.
        gh + "example/private": {"full_name": "example/private", "private": True},
        gh + "example/private/git/ref/tags/v1.0.0": {"object": {"sha": "d" * 40, "type": "tag"}},
        gh + "example/forbidden": 403,
        gh + "example/forbidden/git/ref/tags/v1.0.0": 403,
    }

    import email.message
    import urllib.error

    def fake(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> Any:
        _ = (headers, timeout)
        value = responses.get(url, 404 if "/git/ref/tags/" in url else None)
        if value is None:
            if "/releases?per_page=" in url:
                return []
            raise AssertionError(f"Unexpected URL: {url}")
        if value in (403, 404):
            raise urllib.error.HTTPError(url, value, "x", email.message.Message(), None)
        return value

    monkeypatch.setattr(check_upstream_drift.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_upstream_drift, "_https_get_json", fake)

    def pin(repo: str, version: str, **extra: str) -> dict[str, str]:
        return {"layer": "M0", "repo": repo, "version": version, **extra}

    pins = {
        "ruff": pin("astral-sh/ruff", "0.17.6", pypi_package="ruff"),
        "pydantic": pin("pydantic/pydantic", "2.14.4", pypi_package="pydantic"),
        "mcp-for-blender": pin("ahujasid/mcp-for-blender", "2.3.4", pypi_package="mcp-for-blender"),
        "dspy": pin("stanfordnlp/dspy", "3.5.0", pypi_package="dspy"),
        "polars": pin("pola-rs/polars", "2.2.0", pypi_package="polars"),
        "just": pin("casey/just", "1.59.0"),
        "fnox": pin("jdx/fnox", "1.50.0"),
        "private": pin("example/private", "1.0.0"),
        "forbidden": pin("example/forbidden", "1.0.0"),
    }
    previous = {"fnox": {"pinned": "1.50.0", "tag": "v1.50.0", "sha": "b" * 40}}
    rows = check_upstream_drift.run_lifecycle_checks(pins, previous)
    got = {
        n: (r["lifecycle"], r["registry_identity"], r["registry_identity_basis"])
        for n, r in rows.items()
    }
    assert got == {
        "ruff": ("identity-mismatch", "identity-mismatch", "source"),
        "pydantic": ("maintained", "match", "source"),
        "mcp-for-blender": ("maintained", "match", "source"),
        "dspy": ("maintained", "match", "supporting"),
        "polars": ("identity-ambiguous", "identity-ambiguous", "source"),
        "just": ("maintained", None, None),
        "fnox": ("tag-moved", None, None),
        "private": ("restricted", None, None),
        "forbidden": ("restricted", None, None),
    }
    assert rows["just"]["pinned_object"] == {"tag": "1.59.0", "sha": "a" * 40, "type": "commit"}
    assert rows["fnox"]["pinned_artifact"] == "tag-moved"
    assert rows["private"]["repo_state"] == "restricted"
    assert rows["private"]["pinned_artifact"] == "present"
    assert rows["forbidden"]["pinned_artifact"] == "unknown"
    report = check_upstream_drift.attach_lifecycle(
        {"checked_count": 9, "lookup_failed_count": 0, "items": [{"name": n} for n in pins]}, rows
    )
    assert (report["lifecycle_negative_count"], report["lifecycle_unknown_count"]) == (2, 3)


def test_layer_a_framework_pin_parity() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dep_groups = pyproject.get("dependency-groups", {})
    assert {"dev", "genai-eval", "sdk", "cloud", "eval", "research"} <= set(dep_groups.keys())
    assert "pydantic-ai-slim==2.81.0" in dep_groups["genai-eval"]
    assert "pydantic-ai==2.81.0" in dep_groups["cloud"]

    uv_cfg = pyproject.get("tool", {}).get("uv", {})
    assert uv_cfg.get("exclude-newer") == "7 days"

    eval_deps = {
        spec.split("=", 1)[0].split(">", 1)[0].split("<", 1)[0].strip().lower().replace("_", "-")
        for spec in dep_groups["eval"]
    }
    assert "harbor" not in eval_deps
    assert "inspect-harbor" not in eval_deps

    uv_lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {
        str(pkg.get("name", "")).lower().replace("_", "-"): str(pkg.get("version", ""))
        for pkg in uv_lock.get("package", [])
    }

    expected_pins = {
        "ty": "1.4.0",
        "hypothesis": "6.170.32",
        "anthropic": "2.16.0",
        "pydantic-ai": "2.81.0",
        "pydantic-ai-slim": "2.81.0",
        "dbos": "3.7.0",
        "inspect-ai": "0.3.297",
        "dspy": "3.5.0",
        "mlflow": "3.18.1",
        "opentelemetry-sdk": "1.45.2",
        "opentelemetry-exporter-otlp": "1.45.2",
        "opentelemetry-semantic-conventions": "0.66b2",
    }
    for pkg, version in expected_pins.items():
        assert locked.get(pkg) == version, (
            f"uv.lock parity mismatch for {pkg}: got {locked.get(pkg)!r}, expected {version!r}"
        )
    assert "harbor" not in locked
    assert "inspect-harbor" not in locked

    upstream_cfg = tomllib.loads((REPO_ROOT / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))
    banned = {b.lower().replace("_", "-") for b in upstream_cfg["rules"]["banned_packages"]}
    assert not (banned & set(locked.keys()))


def test_workflow_action_and_job_tool_parity_item_227(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 227: fail closed on one-job action SHA/tag or tool-version drift; pass on matching."""
    from scripts import check_upstream_drift

    def _clone_tree(dst: Path) -> None:
        for rel in (
            "UPSTREAM_MAP.toml",
            "UPSTREAM.md",
            "mise.toml",
            "core/mise.config.toml",
            "pyproject.toml",
            "uv.lock",
            "scripts/install-mac-foundation.sh",
            ".github/workflows/ci.yml",
            ".github/workflows/weekly-upstream-drift.yml",
        ):
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        for sh_file in (REPO_ROOT / "plugins").glob("*/bin/*.sh"):
            rel_sh = sh_file.relative_to(REPO_ROOT)
            target = dst / rel_sh
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sh_file.read_text(encoding="utf-8"), encoding="utf-8")

    def _replace_last(text: str, old: str, new: str) -> str:
        idx = text.rfind(old)
        assert idx != -1, f"Expected substring {old!r} not found"
        return text[:idx] + new + text[idx + len(old) :]

    # 1. Genuine matching-jobs passing control
    t_ok = tmp_path / "matching_jobs_ok"
    _clone_tree(t_ok)
    errs_ok, _ = check_upstream_drift.check_parity(t_ok)
    assert errs_ok == [], errs_ok
    proc_ok = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "check_upstream_drift.py"),
            "--check-parity",
            "--repo-root",
            str(t_ok),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr + proc_ok.stdout
    assert "CHECK_UPSTREAM_PARITY_OK=1 pins=53" in proc_ok.stdout

    # 2. Stale-one-job failing fixture: previous official mise-action v5.4.0 SHA on macos job
    #    while linux-gates and UPSTREAM.md register v5.5.0 (7e2b3c3d...)
    t_stale_job = tmp_path / "stale_one_job_mise_action"
    _clone_tree(t_stale_job)
    ci_stale = t_stale_job / ".github" / "workflows" / "ci.yml"
    ci_base = ci_stale.read_text(encoding="utf-8")
    current_mise_line = "uses: jdx/mise-action@7e2b3c3d1450331892809a84e22e30e3f52c1e92 # v5.5.0"
    stale_mise_line = "uses: jdx/mise-action@3277a0f272901982804abc53abd93520db809be4 # v5.4.0"
    assert ci_base.count(current_mise_line) == 2
    ci_stale.write_text(
        _replace_last(ci_base, current_mise_line, stale_mise_line), encoding="utf-8"
    )
    errs_stale, _ = check_upstream_drift.check_parity(t_stale_job)
    assert any(
        "macos-arm64-native" in e and "jdx/mise-action" in e and "SHA" in e for e in errs_stale
    ), errs_stale
    assert any(
        "macos-arm64-native" in e and "jdx/mise-action" in e and "release tag comment" in e
        for e in errs_stale
    ), errs_stale
    proc_stale = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "check_upstream_drift.py"),
            "--check-parity",
            "--repo-root",
            str(t_stale_job),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_stale.returncode != 0
    assert "macos-arm64-native" in proc_stale.stderr
    assert "jdx/mise-action" in proc_stale.stderr

    # 3. Matching SHA but stale release-tag comment on one job fails closed
    t_stale_tag = tmp_path / "stale_one_job_tag_comment"
    _clone_tree(t_stale_tag)
    ci_tag = t_stale_tag / ".github" / "workflows" / "ci.yml"
    ci_tag.write_text(
        _replace_last(
            ci_base,
            current_mise_line,
            "uses: jdx/mise-action@7e2b3c3d1450331892809a84e22e30e3f52c1e92 # v5.4.0",
        ),
        encoding="utf-8",
    )
    errs_tag, _ = check_upstream_drift.check_parity(t_stale_tag)
    assert any(
        "macos-arm64-native" in e and "jdx/mise-action" in e and "release tag comment" in e
        for e in errs_tag
    ), errs_tag

    # 4. Stale second-job / second-step tool versions fail closed (no substring false green)
    for case_name, old_ver, stale_ver, expected_job, expected_action in (
        (
            "stale_uv_job2",
            'version: "0.13.14"',
            'version: "0.13.11"',
            "macos-arm64-native",
            "astral-sh/setup-uv",
        ),
        (
            "stale_mise_job2",
            'version: "2026.12.4"',
            'version: "2026.12.0"',
            "macos-arm64-native",
            "jdx/mise-action",
        ),
        (
            "stale_trivy_step2",
            'version: "v0.77.0"',
            'version: "v0.76.2"',
            "linux-gates",
            "aquasecurity/trivy-action",
        ),
    ):
        t_case = tmp_path / case_name
        _clone_tree(t_case)
        ci_case = t_case / ".github" / "workflows" / "ci.yml"
        assert ci_base.count(old_ver) >= 2
        ci_case.write_text(_replace_last(ci_base, old_ver, stale_ver), encoding="utf-8")
        errs_case, _ = check_upstream_drift.check_parity(t_case)
        assert any(expected_job in e and expected_action in e for e in errs_case), (
            f"{case_name}: expected error naming {expected_job} and "
            f"{expected_action}; got {errs_case}"
        )

    # 5. Per-OS setup-uv SHA-256 checksum negative controls (missing / mismatched linux & darwin)
    linux_sha = "7102a7a85acbd33cd847451ead0b1e955ce28029e17ddb6bcc2bbc35f8fa2595"
    darwin_sha = "698daab0890891db80485b6f400c1952b322c651f0a2a0213ce933da91e6a368"
    for case_name, target_line, replacement, expected_job in (
        (
            "missing_linux_uv_checksum",
            f'          checksum: "{linux_sha}"\n',
            "",
            "linux-gates",
        ),
        (
            "mismatched_linux_uv_checksum",
            f'          checksum: "{linux_sha}"',
            f'          checksum: "{darwin_sha}"',
            "linux-gates",
        ),
        (
            "missing_darwin_uv_checksum",
            f'          checksum: "{darwin_sha}"\n',
            "",
            "macos-arm64-native",
        ),
        (
            "mismatched_darwin_uv_checksum",
            f'          checksum: "{darwin_sha}"',
            f'          checksum: "{linux_sha}"',
            "macos-arm64-native",
        ),
    ):
        t_sha = tmp_path / case_name
        _clone_tree(t_sha)
        ci_sha = t_sha / ".github" / "workflows" / "ci.yml"
        assert ci_base.count(target_line) == 1
        ci_sha.write_text(ci_base.replace(target_line, replacement, 1), encoding="utf-8")
        errs_sha, _ = check_upstream_drift.check_parity(t_sha)
        assert any(expected_job in e and "with.checksum" in e for e in errs_sha), (
            f"{case_name}: expected checksum error for {expected_job}; got {errs_sha}"
        )

    # 6. Removing setup-uv from ONE job must fail closed (per-job presence check)
    for case_name, target_sha, expected_job in (
        ("missing_linux_setup_uv_step", linux_sha, "linux-gates"),
        ("missing_macos_setup_uv_step", darwin_sha, "macos-arm64-native"),
    ):
        t_no_uv = tmp_path / case_name
        _clone_tree(t_no_uv)
        ci_no_uv = t_no_uv / ".github" / "workflows" / "ci.yml"
        uv_block = (
            "      - name: Set up uv\n"
            "        uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2\n"
            "        with:\n"
            '          version: "0.13.14"\n'
            f'          checksum: "{target_sha}"\n'
            "          enable-cache: true\n"
            '          cache-dependency-glob: "uv.lock"\n'
        )
        assert ci_base.count(uv_block) == 1
        ci_no_uv.write_text(ci_base.replace(uv_block, "", 1), encoding="utf-8")
        errs_no_uv, _ = check_upstream_drift.check_parity(t_no_uv)
        assert any(
            expected_job in e and "missing required astral-sh/setup-uv step" in e
            for e in errs_no_uv
        ), f"{case_name}: {errs_no_uv}"

    # Changing either scan, the installer, or the pin must fail Linux parity.
    t_scan = tmp_path / "gitleaks"
    _clone_tree(t_scan)
    ci_scan = t_scan / ".github/workflows/ci.yml"
    scan_name = "      - name: Scan history and working tree with Gitleaks"
    checkout = next(line for line in ci_base.splitlines() if "uses: actions/checkout@" in line)
    # A second checkout after mise must not discard history before the scan.
    shallow_checkout = (
        f"      - name: Shallow checkout\n{checkout}\n        with:\n          fetch-depth: 1\n"
    )
    for old, new in (
        ('syft gitleaks"', 'syft "'),
        ("linux-gates:\n", "linux-gates:\n    if: github.event_name != 'pull_request'\n"),
        ("linux-gates:\n", "linux-gates:\n    continue-on-error: true\n"),
        ("linux-gates:\n", 'linux-gates:\n    "if": false\n'),
        (scan_name, scan_name + '\n        "continue-on-error": true'),
        (scan_name, scan_name + "\n        'if': false"),
        (scan_name, scan_name + "\n        shell: bash"),
        (scan_name, scan_name + "\n        working-directory: scripts"),
        (scan_name, scan_name + "\n        <<: {if: false}"),
        (
            scan_name,
            shallow_checkout.replace("        uses:", "        if: success()\n        uses:")
            + scan_name,
        ),
        (
            scan_name,
            shallow_checkout.replace(
                "        uses:", "        continue-on-error: true\n        uses:"
            )
            + scan_name,
        ),
        ("fetch-depth: 0", "fetch-depth: 0\n          ref: main"),
        ("git log -p -U0 --all", "true"),
        ("[1-9][0-9]* commits", "[0-9]* commits"),
        ("fetch-depth: 0", "fetch-depth: 1"),
        (scan_name, shallow_checkout + scan_name),
        ('test "$(gitleaks version)" = "8.30.1"', 'test "$(gitleaks version)" = "8.30.0"'),
        ("gitleaks git --redact", "# gitleaks git --redact"),
        ("gitleaks dir --redact", "gitleaks dir"),
        ('--log-opts="--all"', '--log-opts="HEAD"'),
        ("gitleaks dir --redact", "true || gitleaks dir --redact"),
        (scan_name, scan_name + "\n        if: false"),
        (scan_name, scan_name + "\n        continue-on-error: true"),
    ):
        assert ci_base.count(old) == 1
        ci_scan.write_text(ci_base.replace(old, new), encoding="utf-8")
        errors, _ = check_upstream_drift.check_parity(t_scan)
        assert any("linux-gates" in e and "gitleaks" in e for e in errors), (old, errors)

    marker = scan_name + "\n        shell: bash\n        run: |"
    before, tail = ci_base.split(marker)
    scan_body, after = tail.split("\n\n", 1)
    scan_first = before + "      - run: |" + scan_body + "\n        shell: bash"
    root_env = '  PYTHONDONTWRITEBYTECODE: "1"'
    quoted = json.dumps("\n".join(line[10:] for line in scan_body.splitlines()[1:]) + "\n")
    quoted_run = ci_base.replace(marker + scan_body, marker[:-1] + quoted)
    assert yaml.safe_load(quoted_run) == yaml.safe_load(ci_base)
    for bad in (
        scan_first + "\n        run: true\n\n" + after,
        scan_first + "\n        run: |\n          true\n\n" + after,
        quoted_run,
        ci_base.replace(root_env, root_env + '\n  GITLEAKS_CONFIG: "/dev/null"'),
        ci_base.replace(root_env, '  PYTHONDONTWRITEBYTECODE: "0"'),
        ci_base.replace(root_env, root_env + "\n" + root_env),
        ci_base + "\npermissions: {}\n",
        ci_base.replace("permissions: {}", "permissions: {contents: read, contents: read}"),
        ci_base.replace("  push:", "  push:\n  push:"),
        ci_base.replace(
            "    timeout-minutes: 20", "    timeout-minutes: 20\n    timeout-minutes: 20"
        ),
        ci_base.replace("fetch-depth: 0", "fetch-depth: 0\n          fetch-depth: 0"),
        ci_base.replace(
            "      - name: Checkout repository\n" + checkout,
            "      - " + checkout.strip() + "\n" + checkout,
            1,
        ),
    ):
        assert bad != ci_base
        ci_scan.write_text(bad)
        assert check_upstream_drift.check_parity(t_scan)[0], bad
        with monkeypatch.context() as bare:
            bare.setenv("PATH", str(tmp_path / "no-tools"))
            assert check_upstream_drift.check_parity(t_scan)[0], bad
    ci_scan.write_text(scan_first + "\n\n" + after)
    assert check_upstream_drift.check_parity(t_scan)[0] == []
    with monkeypatch.context() as bare:
        bare.setenv("PATH", str(tmp_path / "no-tools"))
        assert check_upstream_drift.check_parity(t_scan)[0] == []
    commented = ci_base.replace(marker, marker + " # scan both")
    assert commented != ci_base and yaml.safe_load(commented) == yaml.safe_load(ci_base)
    ci_scan.write_text(commented)
    assert check_upstream_drift.check_parity(t_scan)[0] == []

    # Even a matching SHA and registry row cannot reinstate the retired Action.
    pins = tomllib.loads((t_scan / "UPSTREAM_MAP.toml").read_text(encoding="utf-8"))["pins"]
    retired = f"{pins['gitleaks']['repo']}-action"
    sha = "1" * 40
    registry = t_scan / "UPSTREAM.md"
    with registry.open("a", encoding="utf-8") as out:
        out.write(f"| `{retired}` | `v3.0.0` | `{sha}` | `ci.yml` |\n")
    ci_scan.write_text(ci_base, encoding="utf-8")
    errors, _ = check_upstream_drift.check_parity(t_scan)
    assert any(retired in e and "does not use" in e for e in errors), errors
    ci_scan.write_text(
        ci_base.replace("    steps:", f"    steps:\n      - uses: {retired}@{sha} # v3.0.0", 1),
        encoding="utf-8",
    )
    errors, _ = check_upstream_drift.check_parity(t_scan)
    assert any(retired in e and "CLI" in e for e in errors), errors
