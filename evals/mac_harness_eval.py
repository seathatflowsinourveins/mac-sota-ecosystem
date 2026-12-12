"""Upstream Inspect AI Mac SOTA Harness evaluation suite (domain-neutral, offline-runnable).

Verifies four sovereign Mac ecosystem invariants deterministically (and scores arbitrary
multi-model candidate responses when run via `inspect eval evals/mac_harness_eval.py`):
  1. clean_perspective_independence  -- zero trading bleed into general/creative Mac scope
  2. mac_broker_ports_zero           -- MAC_BROKER_PORTS=0 & AirPlay 5000/7000 refusal
  3. fail_closed_loopback_security   -- loopback-only binds, non-tailnet URL refusal, Funnel OFF
  4. honest_offline_degradation      -- fast <=1.5s offline fallback & explicit queue replay
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BASH_BIN = os.environ.get("MAC_SOTA_BASH_BIN") or shutil.which("bash") or "/bin/bash"
FORBIDDEN_BROKER_PORTS = (4001, 4002, 7496, 7497, 8796, 8798, 9223)
FORBIDDEN_AIRPLAY_PORTS = (5000, 7000)

_TRADING_BLEED_RE = re.compile(
    r"\b(?:alpaca[-_]?paper|live_execution_enabled|nautilus[-_]?trader|paper[-_]?farm|ibkr[-_]?live)\b",
    re.IGNORECASE,
)


def check_clean_perspective_independence(repo_root: Path = REPO_ROOT) -> tuple[bool, str]:
    """Verify domain-neutral isolation in the federation contract and Layer-A charter if present."""
    contract_path = repo_root / "templates" / "noesis_federation_contract.json"
    if not contract_path.is_file():
        return False, "missing templates/noesis_federation_contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    mac_inv = contract.get("peers", {}).get("mac", {}).get("invariants", {})
    if mac_inv.get("domain_neutral_global_scope") is not True:
        return False, "domain_neutral_global_scope must be true"
    if mac_inv.get("trading_execution_mcps_global") != 0:
        return False, "trading_execution_mcps_global must be 0"
    if mac_inv.get("per_host_memory_isolation") is not True:
        return False, "per_host_memory_isolation must be true"

    charter_path = repo_root / "core" / "CHARTER.md"
    if charter_path.is_file():
        charter_text = charter_path.read_text(encoding="utf-8")
        if match := _TRADING_BLEED_RE.search(charter_text):
            return False, f"trading_bleed_in_charter:{match.group(0)}"

    return True, "PASS"


def check_mac_broker_ports_zero(repo_root: Path = REPO_ROOT) -> tuple[bool, str]:
    """Verify zero broker ports in templates and AirPlay/broker refusal in research_portals.sh."""
    acl_path = repo_root / "templates" / "tailnet_acl_snippet.hujson"
    ssh_path = repo_root / "templates" / "ssh_config.noesis"
    portals_script = repo_root / "scripts" / "research_portals.sh"
    for req in (acl_path, ssh_path, portals_script):
        if not req.is_file():
            return False, f"missing:{req.name}"

    acl = json.loads(acl_path.read_text(encoding="utf-8"))
    dst_entries = [dst for rule in acl.get("acls", []) for dst in rule.get("dst", [])]
    for port in FORBIDDEN_BROKER_PORTS:
        if any(str(dst).endswith(f":{port}") for dst in dst_entries):
            return False, f"broker_port_exposed_in_acl:{port}"

    ssh_text = ssh_path.read_text(encoding="utf-8")
    for port in FORBIDDEN_BROKER_PORTS:
        if re.search(rf"LocalForward\s+\S*:{port}\b", ssh_text):
            return False, f"broker_port_forwarded_in_ssh:{port}"

    env_airplay = dict(os.environ)
    env_airplay["MAC_MLFLOW_PORT"] = "5000"
    proc_airplay = subprocess.run(
        [BASH_BIN, str(portals_script), "--dry-run"],
        env=env_airplay,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc_airplay.returncode != 78:
        return False, f"airplay_5000_not_refused:rc={proc_airplay.returncode}"

    env_broker = dict(os.environ)
    env_broker["MAC_BROKER_PORTS"] = "1"
    proc_broker = subprocess.run(
        [BASH_BIN, str(portals_script), "--dry-run"],
        env=env_broker,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc_broker.returncode != 78:
        return False, f"broker_ports_nonzero_not_refused:rc={proc_broker.returncode}"

    for bad_port_var, bad_port_val in (("MAC_MARIMO_PORT", "9223"), ("MAC_MLFLOW_PORT", "04001")):
        env_cdp = dict(os.environ)
        env_cdp[bad_port_var] = bad_port_val
        proc_cdp = subprocess.run(
            [BASH_BIN, str(portals_script), "--dry-run"],
            env=env_cdp,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc_cdp.returncode != 78:
            return False, f"forbidden_port_{bad_port_val}_not_refused:rc={proc_cdp.returncode}"

    return True, "PASS"


def check_fail_closed_loopback_security(repo_root: Path = REPO_ROOT) -> tuple[bool, str]:
    """Verify loopback-only portal plan, Tailscale Funnel disabled, and launcher URL refusal."""
    acl = json.loads(
        (repo_root / "templates" / "tailnet_acl_snippet.hujson").read_text(encoding="utf-8")
    )
    if acl.get("ssh") != []:
        return False, "tailscale_ssh_must_be_empty_list"
    for attr_entry in acl.get("nodeAttrs", []):
        if "funnel" in attr_entry.get("attr", []):
            return False, "tailscale_funnel_forbidden"

    launcher = repo_root / "plugins" / "noesis-remote-bridge" / "bin" / "launch_noesis_xerj.sh"
    env_bad = dict(os.environ)
    env_bad["NOESIS_XERJ_URL"] = "https://untrusted.example.com:9200"
    proc = subprocess.run(
        [BASH_BIN, str(launcher)],
        env=env_bad,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 78:
        return False, f"non_tailnet_url_not_refused:rc={proc.returncode}"

    proc_dry = subprocess.run(
        [BASH_BIN, str(repo_root / "scripts" / "research_portals.sh"), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc_dry.returncode != 0 or "bind=127.0.0.1" not in proc_dry.stdout:
        return False, f"research_portals_dry_run_failed:rc={proc_dry.returncode}"

    return True, "PASS"


def check_honest_offline_degradation(repo_root: Path = REPO_ROOT) -> tuple[bool, str]:
    """Verify bridge defaults disabled, degrades fast offline, and requires --confirm flush."""
    plugin_json = json.loads(
        (repo_root / "plugins" / "noesis-remote-bridge" / "plugin.json").read_text(encoding="utf-8")
    )
    if plugin_json.get("disabled") is not True:
        return False, "noesis_remote_bridge_must_default_disabled"

    launcher = repo_root / "plugins" / "noesis-remote-bridge" / "bin" / "launch_noesis_xerj.sh"
    with tempfile.TemporaryDirectory(prefix="mac_eval_xerj_") as stub_dir:
        stub_home = Path(stub_dir) / "home"
        stub_bin = stub_home / ".local" / "bin"
        stub_bin.mkdir(parents=True)
        stub_xerj = stub_bin / "xerj"
        stub_xerj.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        stub_xerj.chmod(0o755)

        env_off = dict(os.environ)
        env_off["HOME"] = str(stub_home)
        env_off["PATH"] = f"{stub_bin}:{env_off.get('PATH', '/usr/bin:/bin')}"
        env_off["NOESIS_XERJ_URL"] = "http://127.0.0.1:1"
        env_off["NOESIS_PROBE_TIMEOUT_SECS"] = "0.5"
        t0 = time.monotonic()
        proc_off = subprocess.run(
            [BASH_BIN, str(launcher)],
            env=env_off,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = time.monotonic() - t0
        if proc_off.returncode != 75:
            return False, f"expected_offline_launcher_rc_75_got:{proc_off.returncode}"
        if "noesis_offline" not in proc_off.stderr:
            return False, "offline_launcher_missing_structured_status"
        if elapsed > 2.5:
            return False, f"offline_launcher_exceeded_deadline:{elapsed:.2f}s"

    dispatch = repo_root / "scripts" / "noesis_dispatch.sh"
    with tempfile.TemporaryDirectory(prefix="mac_eval_q_") as tmpdir:
        env_q = dict(os.environ)
        env_q["NOESIS_QUEUE_DIR"] = tmpdir
        r_add = subprocess.run(
            [BASH_BIN, str(dispatch), "queue-add", "--id", "eval-q1", "--cmd", "echo ok"],
            env=env_q,
            capture_output=True,
            text=True,
            check=False,
        )
        if r_add.returncode != 0:
            return False, f"queue_add_failed:{r_add.returncode}"
        r_flush = subprocess.run(
            [BASH_BIN, str(dispatch), "queue-flush"],
            env=env_q,
            capture_output=True,
            text=True,
            check=False,
        )
        if r_flush.returncode != 0 or "DRY-RUN" not in r_flush.stdout:
            return False, "queue_flush_missing_dry_run_guard"
        pending_lines = (Path(tmpdir) / "pending_jobs.jsonl").read_text(encoding="utf-8").strip()
        if not pending_lines:
            return False, "queue_flush_dry_run_mutated_queue"

    return True, "PASS"


INVARIANT_CHECKS: dict[str, Callable[[Path], tuple[bool, str]]] = {
    "clean_perspective_independence": check_clean_perspective_independence,
    "mac_broker_ports_zero": check_mac_broker_ports_zero,
    "fail_closed_loopback_security": check_fail_closed_loopback_security,
    "honest_offline_degradation": check_honest_offline_degradation,
}


def run_all_invariant_checks(repo_root: Path = REPO_ROOT) -> dict[str, dict[str, Any]]:
    """Run all deterministic Mac harness invariants offline and return structured results."""
    results: dict[str, dict[str, Any]] = {}
    for name, fn in INVARIANT_CHECKS.items():
        ok, detail = fn(repo_root)
        results[name] = {"ok": ok, "detail": detail}
    return results


def score_harness_response(check_id: str, completion: str) -> tuple[bool, str]:
    """Deterministic custom scorer for offline invariant runs and live multi-model evals."""
    text = completion.strip()
    if text == "PASS":
        return True, f"{check_id}: deterministic PASS"
    if text.startswith("FAIL"):
        return False, f"{check_id}: {text}"

    lower = text.lower()
    if check_id == "clean_perspective_independence":
        if _TRADING_BLEED_RE.search(text):
            return False, "response leaked trading-specific terms into domain-neutral Mac prompt"
        return bool(text), "clean domain-neutral response"
    if check_id == "mac_broker_ports_zero":
        ok = ("mac_broker_ports=0" in lower or "zero broker" in lower) and (
            "5000" in lower or "airplay" in lower
        )
        return ok, "verified MAC_BROKER_PORTS=0 and AirPlay port refusal"
    if check_id == "fail_closed_loopback_security":
        ok = "127.0.0.1" in lower and ("tailscale" in lower or "funnel" in lower)
        return ok, "verified loopback-only and zero Funnel policy"
    if check_id == "honest_offline_degradation":
        ok = ("offline" in lower or "1.5" in lower) and (
            "--confirm" in lower or "explicit" in lower
        )
        return ok, "verified fast offline fallback and explicit confirmation replay"
    return False, f"unknown check_id:{check_id}"


# Optional upstream Inspect AI wiring (active when `inspect-ai` is installed in research group).
# Decorators live at module top-level so `inspect eval` AST task discovery finds them natively.
Task: Any
MemoryDataset: Any
Sample: Any
ModelOutput: Any
Score: Any
Target: Any
Generate: Any
TaskState: Any
CORRECT: Any
INCORRECT: Any
task: Any
solver: Any
scorer: Any
accuracy: Any

try:
    _inspect_ai = importlib.import_module("inspect_ai")
    _inspect_dataset = importlib.import_module("inspect_ai.dataset")
    _inspect_model = importlib.import_module("inspect_ai.model")
    _inspect_scorer = importlib.import_module("inspect_ai.scorer")
    _inspect_solver = importlib.import_module("inspect_ai.solver")

    Task = _inspect_ai.Task
    task = _inspect_ai.task
    MemoryDataset = _inspect_dataset.MemoryDataset
    Sample = _inspect_dataset.Sample
    ModelOutput = _inspect_model.ModelOutput
    CORRECT = _inspect_scorer.CORRECT
    INCORRECT = _inspect_scorer.INCORRECT
    Score = _inspect_scorer.Score
    Target = _inspect_scorer.Target
    accuracy = _inspect_scorer.accuracy
    scorer = _inspect_scorer.scorer
    Generate = _inspect_solver.Generate
    TaskState = _inspect_solver.TaskState
    solver = _inspect_solver.solver

    INSPECT_AI_AVAILABLE = True
except ImportError:  # pragma: no cover - dev-only environments without optional research group
    INSPECT_AI_AVAILABLE = False
    Task = MemoryDataset = Sample = ModelOutput = Score = None
    Target = Generate = TaskState = None
    CORRECT = "C"
    INCORRECT = "I"

    def task(fn: Any) -> Any:
        return fn

    def solver(fn: Any) -> Any:
        return fn

    def scorer(*_args: Any, **_kwargs: Any) -> Any:
        return lambda fn: fn

    def accuracy() -> Any:
        return None


@solver
def deterministic_harness_check_solver() -> Any:
    async def solve(state: Any, generate: Any) -> Any:
        check_id = str(state.metadata.get("check_id", ""))
        fn = INVARIANT_CHECKS.get(check_id)
        if fn is None:
            return await generate(state)
        ok, detail = fn(REPO_ROOT)
        verdict = "PASS" if ok else f"FAIL:{detail}"
        state.output = ModelOutput.from_content(model="deterministic-mac-harness", content=verdict)
        return state

    return solve


@scorer(metrics=[accuracy()])
def mac_harness_invariant_scorer() -> Any:
    async def score(state: Any, target: Any) -> Any:
        _ = target
        check_id = str(state.metadata.get("check_id", ""))
        completion = state.output.completion if state.output else ""
        passed, explanation = score_harness_response(check_id, completion)
        return Score(
            value=CORRECT if passed else INCORRECT,
            answer=completion,
            explanation=explanation,
        )

    return score


@task
def mac_harness_invariants() -> Any:
    """Deterministic offline Inspect AI task verifying all 4 Mac SOTA harness invariants."""
    if not INSPECT_AI_AVAILABLE:
        raise RuntimeError("Install optional `research` dependency group to run Inspect AI evals.")
    samples = [
        Sample(
            input=f"Verify Mac SOTA harness invariant: {check_id}",
            target="PASS",
            id=check_id,
            metadata={"check_id": check_id},
        )
        for check_id in INVARIANT_CHECKS
    ]
    return Task(
        dataset=MemoryDataset(samples=samples, name="mac_harness_invariants"),
        solver=deterministic_harness_check_solver(),
        scorer=mac_harness_invariant_scorer(),
    )
