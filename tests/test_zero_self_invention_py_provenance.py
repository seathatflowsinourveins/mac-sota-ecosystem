"""Permanent Zero-Self-Invention Python Provenance & Debt-Ratchet Gate.

Strictly offline, zero-network, deterministic, and fail-closed under both normal
Python execution and `python -O` (never relies on stripped `assert` statements
for gate enforcement).

Mirrors noesis W63 provenance discipline for `mac-sota-ecosystem`:
  - Discovers EVERY tracked non-test `.py` file via NUL-delimited `git ls-files -z`.
  - Fails closed if ANY tracked non-test `.py` file is missing from `UPSTREAM_MAP.toml`
    `[files]`, declares `how = "own-logic"` (strictly forbidden on mac-sota-ecosystem),
    uses an invalid `how`, unverified `upstream`, missing/unaccepted `docs/adr/ADR-*.md`,
    empty `why`, or invalid `disposition`.
  - Enforces `[self_invention_debt_register]` zero-slack `ratchet_cap`
    (`len(runners) == ratchet_cap`), exact per-runner `max_loc` ceilings (`wc -l`),
    bidirectional `[files]` disposition parity, verified OSI `replacement_targets`,
    and concrete `retirement_plan`.
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression

REPO_ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_MAP_PATH = REPO_ROOT / "UPSTREAM_MAP.toml"

ALLOWED_HOW: frozenset[str] = frozenset({"install", "integrate", "build-on"})
FORBIDDEN_HOW: frozenset[str] = frozenset({"own-logic"})
ALLOWED_DISPOSITIONS: frozenset[str] = frozenset(
    {"thin_upstream_adapter", "frozen_self_invention_debt"}
)
ADR_ID_RE = re.compile(r"^ADR-\d{4}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Reviewed pin licenses only. SPDX syntax alone also admits non-OSI licenses.
PIN_LICENSES = frozenset({"Apache-2.0", "BSD-3-Clause", "MIT", "MPL-2.0"})
CLI_LICENSES = {
    ("just", "casey/just"): "CC0-1.0",
    ("shellcheck", "koalaman/shellcheck"): "GPL-3.0-or-later",
}

DEBT_POLICY = "ratchet_only_delete_to_add"
DEBT_RUNNER_STATUS = "frozen_delete_to_add"
RETIRED_RUNNER_STATUS = "retired_deleted"
WEAK_REPLACEMENT_TARGETS: frozenset[str] = frozenset({"pydantic"})

# Zero-slack ratchet-only hard ceilings: may only ratchet DOWN as monoliths retire.
DEBT_REGISTER_HARD_CEILING = 4
FROZEN_DEBT_MAX_LOC: dict[str, int] = {
    "scripts/mac_account_rotation_precheck.py": 3749,
    "scripts/check_upstream_drift.py": 2328,
    "evals/sota_mac_genai_eval.py": 1801,
    "scripts/sync_mac_manifest.py": 1023,
}
FROZEN_DEBT_ALLOWLIST: frozenset[str] = frozenset(FROZEN_DEBT_MAX_LOC.keys())

EXPECTED_RETIRED_DEBT_RUNNERS: dict[str, int] = {
    "scripts/sota_ecosystem_lead_manifest.py": 1339,
    "scripts/sota_invoke_rate_snapshot.py": 715,
}

EXPECTED_TRACKED_NON_TEST_PY: frozenset[str] = frozenset(
    {
        "evals/mac_harness_eval.py",
        "evals/sota_mac_genai_eval.py",
        "scripts/check_upstream_drift.py",
        "scripts/launch_bifrost.py",
        "scripts/mac_account_rotation_precheck.py",
        "scripts/migrate_omniroute.py",
        "scripts/precheck_guard.py",
        "scripts/sync_mac_manifest.py",
        "scripts/xerj_scope_guard.py",
    }
)


def _require(condition: bool, message: str) -> None:
    """Fail-closed check that cannot be stripped by `python -O`."""
    if not condition:
        raise AssertionError(message)


def _clean_git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _is_non_test_py_path(rel: str) -> bool:
    """Return True iff `rel` is a tracked `.py` file outside pytest test modules under `tests/`."""
    if not rel.endswith(".py"):
        return False
    parts = Path(rel).parts
    is_test_module = parts[:1] == ("tests",) and (
        parts[-1].startswith("test_") or parts[-1] in {"conftest.py", "__init__.py"}
    )
    return not is_test_module


def discover_tracked_non_test_py_files(repo_root: Path = REPO_ROOT) -> set[str]:
    """Discover EVERY tracked non-test `.py` file via NUL-delimited `git ls-files -z`."""
    git_bin = shutil.which("git")
    if git_bin is None:
        raise AssertionError("git executable not found on PATH")
    env = _clean_git_env()
    top_proc = subprocess.run(
        [git_bin, "-C", str(repo_root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        check=False,
        env=env,
    )
    _require(
        top_proc.returncode == 0,
        f"git rev-parse --show-toplevel failed (rc={top_proc.returncode}): "
        f"{top_proc.stderr.decode('utf-8', errors='replace')}",
    )
    toplevel = Path(top_proc.stdout.decode("utf-8", errors="strict").strip()).resolve(strict=True)
    expected_root = repo_root.resolve(strict=True)
    _require(
        toplevel == expected_root,
        f"git toplevel mismatch: {toplevel} != {expected_root}",
    )
    proc = subprocess.run(
        [git_bin, "-C", str(repo_root), "ls-files", "-z"],
        capture_output=True,
        check=False,
        env=env,
    )
    _require(
        proc.returncode == 0,
        f"git ls-files -z failed (rc={proc.returncode}): "
        f"{proc.stderr.decode('utf-8', errors='replace')}",
    )
    tracked: set[str] = set()
    for raw_entry in proc.stdout.split(b"\x00"):
        if not raw_entry:
            continue
        rel = raw_entry.decode("utf-8", errors="strict")
        if _is_non_test_py_path(rel):
            tracked.add(rel)
    return tracked


def load_accepted_adr_ids(repo_root: Path = REPO_ROOT) -> set[str]:
    """Return strictly accepted ADR IDs under `docs/adr/` (rejects proposed/superseded/etc.)."""
    adr_dir = repo_root / "docs" / "adr"
    if not adr_dir.is_dir():
        return set()
    accepted: set[str] = set()
    for path in sorted(adr_dir.glob("ADR-*.md")):
        if path.is_symlink() or not path.is_file():
            continue
        if not ADR_ID_RE.fullmatch(path.stem):
            continue
        raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if not raw.startswith("---\n"):
            continue
        end_idx = raw.find("\n---\n", 4)
        if end_idx < 0:
            continue
        try:
            meta = yaml.safe_load(raw[4:end_idx])
        except yaml.YAMLError:
            continue
        if (
            isinstance(meta, dict)
            and meta.get("id") == path.stem
            and meta.get("status") == "accepted"
        ):
            accepted.add(path.stem)
    return accepted


def load_verified_osi_upstreams(upstream_doc: dict[str, Any]) -> set[str]:
    """Extract verified OSI pin identifiers from `UPSTREAM_MAP.toml` `[pins]` and `[layers]`."""
    pins = upstream_doc.get("pins")
    layers = upstream_doc.get("layers")
    rules = upstream_doc.get("rules")
    if not isinstance(pins, dict) or not isinstance(layers, dict):
        return set()

    firewall = rules.get("spdx_license_firewall") if isinstance(rules, dict) else None
    if not isinstance(firewall, list) or not firewall:
        return set()
    blocked: set[str] = set()
    for rule in firewall:
        if not isinstance(rule, dict) or not isinstance(rule.get("license"), str):
            return set()
        blocked.add(rule["license"].strip().lower())

    banned: set[str] = set()
    if isinstance(rules, dict) and isinstance(rules.get("banned_packages"), list):
        banned = {str(pkg).strip().lower() for pkg in rules["banned_packages"] if str(pkg).strip()}

    layer_winners: set[str] = set()
    for layer_tbl in layers.values():
        if isinstance(layer_tbl, dict) and isinstance(layer_tbl.get("winners"), list):
            for winner in layer_tbl["winners"]:
                if isinstance(winner, str) and winner.strip():
                    layer_winners.add(winner.strip())

    verified: set[str] = set()
    for pin_id, entry in pins.items():
        if not isinstance(pin_id, str) or not pin_id.strip():
            continue
        if not isinstance(entry, dict):
            continue
        if pin_id not in layer_winners:
            continue
        if pin_id.lower() in banned:
            continue
        lic = str(entry.get("license", "")).strip()
        repo = str(entry.get("repo", "")).strip()
        ver = str(entry.get("version", "")).strip()
        layer = str(entry.get("layer", "")).strip()
        if not (lic and repo and ver and layer):
            continue
        try:
            expression = canonicalize_license_expression(lic)
        except InvalidLicenseExpression:
            continue
        terms = set(expression.replace("(", " ").replace(")", " ").split()) - {"AND", "OR"}
        if any(term.lower() in blocked for term in terms):
            continue
        if not terms <= PIN_LICENSES and expression != CLI_LICENSES.get((pin_id, repo)):
            continue
        verified.add(pin_id)
    return verified


def count_lines_fail_closed(path: Path) -> int:
    """Count lines matching POSIX `wc -l`, failing closed if a final line lacks trailing newline."""
    raw = path.read_bytes()
    if not raw:
        return 0
    return max(raw.count(b"\n"), len(raw.splitlines()))


def _is_safe_repo_rel_path(rel: str, repo_root: Path) -> bool:
    if not rel or rel != rel.strip() or rel.startswith("/") or "\\" in rel:
        return False
    parts = Path(rel).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return False
    candidate = repo_root / rel
    if candidate.is_symlink():
        return False
    try:
        resolved_root = repo_root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)
    except OSError:
        return False
    return resolved_candidate.is_relative_to(resolved_root) and resolved_candidate.is_file()


def validate_py_files_provenance(
    upstream_doc: dict[str, Any],
    tracked_non_test_py: set[str],
    valid_adr_ids: set[str],
    verified_osi_upstreams: set[str],
    repo_root: Path = REPO_ROOT,
) -> list[str]:
    """Validate 1:1 provenance coverage of all tracked non-test `.py` files in `[files]`."""
    errors: list[str] = []
    files_sec = upstream_doc.get("files")
    if not isinstance(files_sec, dict) or not files_sec:
        return ["missing_files_table"]

    mapped_keys = set(files_sec.keys())
    for rel in sorted(tracked_non_test_py - mapped_keys):
        errors.append(f"unmapped_non_test_py:{rel}")
    for rel in sorted(mapped_keys - tracked_non_test_py):
        errors.append(f"stale_or_untracked_files_entry:{rel}")

    for rel in sorted(mapped_keys):
        entry = files_sec[rel]
        if not isinstance(entry, dict):
            errors.append(f"invalid_files_entry_type:{rel}")
            continue
        if rel in tracked_non_test_py and not _is_safe_repo_rel_path(rel, repo_root):
            errors.append(f"unsafe_or_missing_py_path:{rel}")

        how = entry.get("how")
        if how in FORBIDDEN_HOW:
            errors.append(f"own_logic_forbidden:{rel}")
        elif not isinstance(how, str) or how not in ALLOWED_HOW:
            errors.append(f"invalid_how:{rel}:{how!r}")

        upstream = entry.get("upstream")
        if not isinstance(upstream, str) or upstream not in verified_osi_upstreams:
            errors.append(f"invalid_upstream:{rel}:{upstream!r}")

        if "secondary_upstreams" in entry:
            sec = entry["secondary_upstreams"]
            if (
                not isinstance(sec, list)
                or not sec
                or not all(isinstance(item, str) and item in verified_osi_upstreams for item in sec)
            ):
                errors.append(f"invalid_secondary_upstreams:{rel}:{sec!r}")

        adr = entry.get("adr")
        if (
            not isinstance(adr, str)
            or not ADR_ID_RE.fullmatch(adr)
            or adr not in valid_adr_ids
            or not (repo_root / "docs" / "adr" / f"{adr}.md").is_file()
        ):
            errors.append(f"invalid_or_unaccepted_adr:{rel}:{adr!r}")

        why = entry.get("why")
        if not isinstance(why, str) or len(why.strip()) < 10:
            errors.append(f"missing_or_empty_why:{rel}")

        disposition = entry.get("disposition")
        if not isinstance(disposition, str) or disposition not in ALLOWED_DISPOSITIONS:
            errors.append(f"invalid_disposition:{rel}:{disposition!r}")

    return errors


def validate_self_invention_debt_register(
    upstream_doc: dict[str, Any],
    repo_root: Path,
    valid_adr_ids: set[str],
    verified_osi_upstreams: set[str],
) -> list[str]:
    """Enforce zero-slack `ratchet_cap`, exact `max_loc` ceilings, and Delete-to-Add discipline."""
    errors: list[str] = []
    reg = upstream_doc.get("self_invention_debt_register")
    if not isinstance(reg, dict):
        return ["missing_self_invention_debt_register"]

    if reg.get("policy") != DEBT_POLICY:
        errors.append(f"invalid_debt_policy:{reg.get('policy')!r}")

    ratchet_cap = reg.get("ratchet_cap")
    if isinstance(ratchet_cap, bool) or not isinstance(ratchet_cap, int):
        errors.append(f"invalid_ratchet_cap_type:{ratchet_cap!r}")
        return errors
    if ratchet_cap < 0 or ratchet_cap > DEBT_REGISTER_HARD_CEILING:
        errors.append(f"ratchet_cap_exceeds_ceiling:{ratchet_cap}>{DEBT_REGISTER_HARD_CEILING}")

    runners = reg.get("runners")
    if not isinstance(runners, list):
        errors.append("missing_debt_runners_list")
        return errors

    if len(runners) > ratchet_cap:
        errors.append(f"debt_register_exceeds_ratchet_cap:{len(runners)}>{ratchet_cap}")
    elif len(runners) < ratchet_cap:
        errors.append(f"debt_register_slack_ratchet_cap:{len(runners)}!={ratchet_cap}")
    if len(runners) > DEBT_REGISTER_HARD_CEILING:
        errors.append(
            f"debt_register_exceeds_hard_ceiling:{len(runners)}>{DEBT_REGISTER_HARD_CEILING}"
        )

    files_sec = upstream_doc.get("files")
    mapped_files = set(files_sec.keys()) if isinstance(files_sec, dict) else set()
    seen_paths: set[str] = set()

    for idx, entry in enumerate(runners):
        if not isinstance(entry, dict):
            errors.append(f"invalid_debt_runner_entry:{idx}")
            continue
        rel = entry.get("path")
        if not isinstance(rel, str) or not rel.strip():
            errors.append(f"missing_debt_runner_path:{idx}")
            continue
        if rel in seen_paths:
            errors.append(f"duplicate_debt_runner:{rel}")
            continue
        seen_paths.add(rel)

        if rel not in mapped_files:
            errors.append(f"debt_runner_unmapped_in_files:{rel}")
            file_meta: dict[str, Any] | None = None
        else:
            raw_meta = files_sec[rel] if isinstance(files_sec, dict) else None
            file_meta = raw_meta if isinstance(raw_meta, dict) else None
            if file_meta is None or file_meta.get("disposition") != "frozen_self_invention_debt":
                errors.append(f"debt_runner_missing_files_disposition:{rel}")

        if rel not in FROZEN_DEBT_ALLOWLIST:
            errors.append(f"debt_register_admitted_new_runner:{rel}")

        disk_ok = _is_safe_repo_rel_path(rel, repo_root)
        if not disk_ok:
            errors.append(f"debt_runner_missing_on_disk:{rel}")

        adr_val = entry.get("adr")
        if (
            not isinstance(adr_val, str)
            or not ADR_ID_RE.fullmatch(adr_val)
            or adr_val not in valid_adr_ids
        ):
            errors.append(f"debt_runner_invalid_adr:{rel}:{adr_val!r}")
        elif file_meta is not None and file_meta.get("adr") != adr_val:
            errors.append(f"debt_runner_adr_mismatch:{rel}:{adr_val!r}!={file_meta.get('adr')!r}")

        if entry.get("status") != DEBT_RUNNER_STATUS:
            errors.append(f"debt_runner_invalid_status:{rel}:{entry.get('status')!r}")

        max_loc = entry.get("max_loc")
        if isinstance(max_loc, bool) or not isinstance(max_loc, int) or max_loc <= 0:
            errors.append(f"debt_runner_invalid_max_loc:{rel}:{max_loc!r}")
        else:
            hard_cap = FROZEN_DEBT_MAX_LOC.get(rel)
            if hard_cap is not None and max_loc > hard_cap:
                errors.append(
                    f"debt_runner_max_loc_exceeds_hard_ceiling:{rel}:{max_loc}>{hard_cap}"
                )
            if disk_ok:
                actual_loc = count_lines_fail_closed(repo_root / rel)
                if actual_loc > max_loc:
                    errors.append(f"debt_runner_exceeded_max_loc:{rel}:{actual_loc}>{max_loc}")

        targets = entry.get("replacement_targets")
        if (
            not isinstance(targets, list)
            or not targets
            or not all(
                isinstance(t, str)
                and t in verified_osi_upstreams
                and t not in WEAK_REPLACEMENT_TARGETS
                for t in targets
            )
        ):
            errors.append(f"debt_runner_invalid_replacement_targets:{rel}:{targets!r}")

        plan = entry.get("retirement_plan")
        if not isinstance(plan, str) or len(plan.strip()) < 20:
            errors.append(f"debt_runner_missing_retirement_plan:{rel}")

    missing_from_reg = sorted(FROZEN_DEBT_ALLOWLIST - seen_paths)
    if missing_from_reg:
        errors.append(f"debt_allowlist_not_ratcheted_for_retired:{missing_from_reg}")

    if isinstance(files_sec, dict):
        files_debt_paths = {
            rel
            for rel, meta in files_sec.items()
            if isinstance(meta, dict) and meta.get("disposition") == "frozen_self_invention_debt"
        }
        unregistered_debt = sorted(files_debt_paths - seen_paths)
        if unregistered_debt:
            errors.append(f"unregistered_frozen_debt_in_files:{unregistered_debt}")

    retired_runners = reg.get("retired_runners")
    seen_retired: dict[str, int] = {}
    if not isinstance(retired_runners, list):
        errors.append("invalid_retired_runners_list")
    else:
        for r_idx, r_entry in enumerate(retired_runners):
            if not isinstance(r_entry, dict):
                errors.append(f"invalid_retired_runner_entry:{r_idx}")
                continue
            r_rel = r_entry.get("path")
            if not isinstance(r_rel, str) or not r_rel.strip():
                errors.append(f"missing_retired_runner_path:{r_idx}")
                continue
            if r_rel in seen_retired:
                errors.append(f"duplicate_retired_runner:{r_rel}")
                continue
            r_adr = r_entry.get("adr")
            if not isinstance(r_adr, str) or r_adr not in valid_adr_ids:
                errors.append(f"retired_runner_invalid_adr:{r_rel}:{r_adr!r}")
            if r_entry.get("status") != RETIRED_RUNNER_STATUS:
                errors.append(f"retired_runner_invalid_status:{r_rel}:{r_entry.get('status')!r}")
            r_date = r_entry.get("retired_date")
            try:
                if not isinstance(r_date, str) or not ISO_DATE_RE.fullmatch(r_date):
                    raise ValueError
                date.fromisoformat(r_date)
            except ValueError:
                errors.append(f"retired_runner_invalid_date:{r_rel}:{r_date!r}")
            r_loc = r_entry.get("retired_loc")
            if isinstance(r_loc, bool) or not isinstance(r_loc, int) or r_loc <= 0:
                errors.append(f"retired_runner_invalid_loc:{r_rel}:{r_loc!r}")
                seen_retired[r_rel] = -1
            else:
                seen_retired[r_rel] = r_loc
            r_targets = r_entry.get("replacement_targets")
            if (
                not isinstance(r_targets, list)
                or not r_targets
                or not all(
                    isinstance(t, str)
                    and t in verified_osi_upstreams
                    and t not in WEAK_REPLACEMENT_TARGETS
                    for t in r_targets
                )
            ):
                errors.append(f"retired_runner_invalid_replacement_targets:{r_rel}:{r_targets!r}")
            r_note = r_entry.get("retirement_note")
            if not isinstance(r_note, str) or len(r_note.strip()) < 20:
                errors.append(f"retired_runner_missing_retirement_note:{r_rel}")
            if r_rel in seen_paths:
                errors.append(f"retired_runner_still_in_active_runners:{r_rel}")
            if r_rel in mapped_files:
                errors.append(f"retired_runner_still_mapped_in_files:{r_rel}")
            retired_path = repo_root / r_rel
            if retired_path.exists() or retired_path.is_symlink():
                errors.append(f"retired_runner_resurrected_on_disk:{r_rel}")

    missing_retired = sorted(set(EXPECTED_RETIRED_DEBT_RUNNERS) - set(seen_retired))
    if missing_retired:
        errors.append(f"missing_expected_retired_runners:{missing_retired}")
    for exp_rel, exp_loc in sorted(EXPECTED_RETIRED_DEBT_RUNNERS.items()):
        if exp_rel in seen_retired and seen_retired[exp_rel] != exp_loc:
            errors.append(
                f"retired_runner_loc_mismatch:{exp_rel}:{seen_retired[exp_rel]}!={exp_loc}"
            )

    return errors


def _load_live_upstream_doc() -> dict[str, Any]:
    return tomllib.loads(UPSTREAM_MAP_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Live Repository Gate Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("license_expression", "allowed"),
    [
        ("MIT", True),
        ("Apache-2.0", True),
        ("MIT OR Apache-2.0", True),
        ("Apache-2.0 AND MIT", True),
        ("MIT AND (Apache-2.0 OR BSD-3-Clause)", True),
        ("AGPL-3.0", False),
        ("ELv2", False),
        ("MIT OR AGPL-3.0-only", False),
        ("Apache-2.0 AND (MIT OR ELv2)", False),
        ("MIT AND LicenseRef-Unknown", False),
        ("MIT OR", False),
        ("GPL-3.0-or-later", False),
    ],
)
def test_pin_license_firewall(license_expression: str, allowed: bool) -> None:
    doc = _load_live_upstream_doc()
    doc["pins"]["mise"]["license"] = license_expression
    _require(("mise" in load_verified_osi_upstreams(doc)) == allowed, license_expression)


def test_firewall_overrides_accepted_pin_license() -> None:
    doc = _load_live_upstream_doc()
    doc["rules"]["spdx_license_firewall"].append({"license": "MIT"})
    _require("mise" not in load_verified_osi_upstreams(doc), "firewalled MIT accepted")


@pytest.mark.parametrize(
    ("value", "valid"),
    [("2026-02-30", False), ("2026-13-45", False), ("20261220", False), ("2026-12-20", True)],
)
def test_retired_calendar_date(value: str, valid: bool) -> None:
    doc = _load_live_upstream_doc()
    doc["self_invention_debt_register"]["retired_runners"][0]["retired_date"] = value
    errors = validate_self_invention_debt_register(
        doc, REPO_ROOT, load_accepted_adr_ids(REPO_ROOT), load_verified_osi_upstreams(doc)
    )
    invalid = any(error.startswith("retired_runner_invalid_date:") for error in errors)
    _require(invalid != valid, f"{value}: {errors}")


def test_live_repo_tracked_non_test_py_provenance_gate() -> None:
    """Every tracked non-test `.py` file must pass fail-closed OSI provenance & ADR checks."""
    upstream_doc = _load_live_upstream_doc()
    tracked_py = discover_tracked_non_test_py_files(REPO_ROOT)
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(upstream_doc)

    _require(
        len(tracked_py) == 9 and tracked_py == EXPECTED_TRACKED_NON_TEST_PY,
        f"Tracked non-test .py inventory changed (expected 9/9): actual={sorted(tracked_py)} "
        f"expected={sorted(EXPECTED_TRACKED_NON_TEST_PY)}",
    )
    _require(
        len(accepted_adrs) == 8,
        f"Expected 8 accepted ADRs (ADR-0001..ADR-0008), found {sorted(accepted_adrs)}",
    )
    _require(
        len(verified_upstreams) == len(upstream_doc.get("pins", {})),
        "Every [pins.*] entry in UPSTREAM_MAP.toml must resolve as a verified OSI upstream",
    )

    errors = validate_py_files_provenance(
        upstream_doc,
        tracked_py,
        accepted_adrs,
        verified_upstreams,
        REPO_ROOT,
    )
    _require(not errors, f"Zero-self-invention [files] provenance errors: {errors}")


def test_live_repo_self_invention_debt_register_zero_slack_and_exact_loc() -> None:
    """Debt register must enforce zero-slack ratchet_cap and exact current wc -l ceilings."""
    upstream_doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(upstream_doc)

    errors = validate_self_invention_debt_register(
        upstream_doc,
        REPO_ROOT,
        accepted_adrs,
        verified_upstreams,
    )
    _require(not errors, f"Self-invention debt register errors: {errors}")

    reg = upstream_doc["self_invention_debt_register"]
    _require(
        reg["ratchet_cap"] == DEBT_REGISTER_HARD_CEILING,
        f"Unexpected ratchet_cap={reg['ratchet_cap']} != {DEBT_REGISTER_HARD_CEILING}",
    )
    _require(
        len(reg["runners"]) == reg["ratchet_cap"],
        f"Zero-slack ratchet_cap violated: {len(reg['runners'])} != {reg['ratchet_cap']}",
    )
    for runner in reg["runners"]:
        rel = runner["path"]
        actual_loc = count_lines_fail_closed(REPO_ROOT / rel)
        _require(
            actual_loc <= runner["max_loc"],
            f"{rel}: actual LOC {actual_loc} exceeds max_loc {runner['max_loc']}",
        )
        _require(
            runner["max_loc"] == FROZEN_DEBT_MAX_LOC[rel],
            f"{rel}: max_loc {runner['max_loc']} != frozen baseline {FROZEN_DEBT_MAX_LOC[rel]}",
        )

    retired_by_path = {entry["path"]: entry for entry in reg.get("retired_runners", [])}
    retired_script = "scripts/sota_ecosystem_lead_manifest.py"
    _require(
        retired_script in retired_by_path,
        f"Missing retired_runners anti-resurrection record for {retired_script}",
    )
    retired_rec = retired_by_path[retired_script]
    _require(
        retired_rec["adr"] == "ADR-0005"
        and retired_rec["status"] == RETIRED_RUNNER_STATUS
        and retired_rec["retired_date"] == "2026-12-20"
        and retired_rec["retired_loc"] == 1339
        and retired_rec["replacement_targets"] == ["orca", "mlflow", "inspect-ai"],
        f"Unexpected retired_runners entry for {retired_script}: {retired_rec}",
    )
    _require(
        not (REPO_ROOT / retired_script).exists() and not (REPO_ROOT / retired_script).is_symlink(),
        f"Retired monolith resurrected on disk: {retired_script}",
    )
    _require(
        not (REPO_ROOT / "tests" / "test_sota_ecosystem_lead_manifest.py").exists(),
        "Self-only test for retired sota_ecosystem_lead_manifest.py must stay deleted",
    )
    _require(
        retired_script not in upstream_doc["files"]
        and retired_script not in {r["path"] for r in reg["runners"]}
        and retired_script not in discover_tracked_non_test_py_files(REPO_ROOT),
        f"Retired monolith still referenced in active inventory: {retired_script}",
    )


def test_live_repo_permanent_prevention_rules_in_agents_and_review_md() -> None:
    """AGENTS.md and REVIEW.md must permanently wire provenance & ratchet_cap<=5 checks."""
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    review_md = (REPO_ROOT / "REVIEW.md").read_text(encoding="utf-8")
    for doc_name, text in (("AGENTS.md", agents_md), ("REVIEW.md", review_md)):
        for token in (
            "UPSTREAM_MAP.toml",
            "[files]",
            "[self_invention_debt_register]",
            "ratchet_cap <= 4",
            "max_loc",
            "tests/test_zero_self_invention_py_provenance.py",
        ):
            _require(token in text, f"{doc_name} missing permanent prevention token {token!r}")


# ---------------------------------------------------------------------------
# Negative / Counterexample Unit Tests (Fail-Closed Proof)
# ---------------------------------------------------------------------------


def test_negative_git_ls_files_discovers_unmapped_file_and_spaces(tmp_path: Path) -> None:
    """NUL-delimited `git ls-files -z` catches unmapped `.py` files (incl. spaces & bypasses)."""
    git_bin = shutil.which("git")
    if git_bin is None:
        raise AssertionError("git executable required")

    subprocess.run(
        [git_bin, "init", "-q", str(tmp_path)],
        check=True,
        env=_clean_git_env(),
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts" / "mapped_ok.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "scripts" / "test_sneaky_engine.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "scripts" / "space name.py").write_text("z = 3\n", encoding="utf-8")
    (tmp_path / "tests" / "sneaky_non_test.py").write_text("w = 4\n", encoding="utf-8")
    (tmp_path / "tests" / "test_real.py").write_text("x = True\n", encoding="utf-8")
    subprocess.run(
        [git_bin, "-C", str(tmp_path), "add", "."],
        check=True,
        env=_clean_git_env(),
    )

    discovered = discover_tracked_non_test_py_files(tmp_path)
    _require(
        discovered
        == {
            "scripts/mapped_ok.py",
            "scripts/test_sneaky_engine.py",
            "scripts/space name.py",
            "tests/sneaky_non_test.py",
        },
        f"Unexpected git ls-files -z discovery: {discovered}",
    )

    # Passing a subdirectory rather than the git toplevel must fail closed.
    try:
        discover_tracked_non_test_py_files(tmp_path / "scripts")
    except AssertionError as exc:
        _require("git toplevel mismatch:" in str(exc), f"Unexpected error: {exc}")
    else:
        raise AssertionError("Expected discover_tracked_non_test_py_files to reject subdir")

    doc = _load_live_upstream_doc()
    verified_upstreams = load_verified_osi_upstreams(doc)
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)

    # Synthetic missing file in [files] fails closed.
    doc_missing = copy.deepcopy(doc)
    doc_missing["files"].pop("scripts/launch_bifrost.py")
    errs_missing = validate_py_files_provenance(
        doc_missing,
        set(EXPECTED_TRACKED_NON_TEST_PY),
        accepted_adrs,
        verified_upstreams,
        REPO_ROOT,
    )
    _require(
        "unmapped_non_test_py:scripts/launch_bifrost.py" in errs_missing,
        f"Expected unmapped_non_test_py failure, got {errs_missing}",
    )

    # Synthetic unmapped tracked file added to tracked set fails closed.
    errs_extra_tracked = validate_py_files_provenance(
        doc,
        set(EXPECTED_TRACKED_NON_TEST_PY) | {"scripts/unmapped_custom_engine.py"},
        accepted_adrs,
        verified_upstreams,
        REPO_ROOT,
    )
    _require(
        "unmapped_non_test_py:scripts/unmapped_custom_engine.py" in errs_extra_tracked,
        f"Expected unmapped_non_test_py failure, got {errs_extra_tracked}",
    )

    # Stale phantom entry in [files] fails closed.
    doc_phantom = copy.deepcopy(doc)
    doc_phantom["files"]["scripts/deleted_ghost.py"] = copy.deepcopy(
        doc["files"]["scripts/launch_bifrost.py"]
    )
    errs_phantom = validate_py_files_provenance(
        doc_phantom,
        set(EXPECTED_TRACKED_NON_TEST_PY),
        accepted_adrs,
        verified_upstreams,
        REPO_ROOT,
    )
    _require(
        "stale_or_untracked_files_entry:scripts/deleted_ghost.py" in errs_phantom,
        f"Expected stale_or_untracked_files_entry failure, got {errs_phantom}",
    )


def test_negative_own_logic_invalid_how_upstream_and_disposition() -> None:
    """`own-logic`, invalid `how`, unverified/non-OSI `upstream`, and bad `disposition` fail."""
    doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(doc)
    tracked = set(EXPECTED_TRACKED_NON_TEST_PY)

    # 1. `own-logic` strictly forbidden on mac-sota-ecosystem.
    doc_own = copy.deepcopy(doc)
    doc_own["files"]["scripts/launch_bifrost.py"]["how"] = "own-logic"
    errs_own = validate_py_files_provenance(
        doc_own, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
    )
    _require(
        "own_logic_forbidden:scripts/launch_bifrost.py" in errs_own,
        f"Expected own_logic_forbidden, got {errs_own}",
    )

    # 2. Invalid `how` fails closed.
    doc_bad_how = copy.deepcopy(doc)
    doc_bad_how["files"]["scripts/launch_bifrost.py"]["how"] = "custom-fork"
    errs_how = validate_py_files_provenance(
        doc_bad_how, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
    )
    _require(
        any(e.startswith("invalid_how:scripts/launch_bifrost.py:") for e in errs_how),
        f"Expected invalid_how, got {errs_how}",
    )

    # 3. Unverified / non-OSI / banned `upstream` fails closed.
    for bad_upstream in ("Antigravity", "invented-framework", "yfinance", ""):
        doc_up = copy.deepcopy(doc)
        doc_up["files"]["scripts/launch_bifrost.py"]["upstream"] = bad_upstream
        errs_up = validate_py_files_provenance(
            doc_up, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
        )
        _require(
            any(e.startswith("invalid_upstream:scripts/launch_bifrost.py:") for e in errs_up),
            f"Expected invalid_upstream for {bad_upstream!r}, got {errs_up}",
        )

    # 4. Invalid or missing `disposition` fails closed.
    for bad_disp in (None, "", "approved_monolith"):
        doc_disp = copy.deepcopy(doc)
        if bad_disp is None:
            doc_disp["files"]["scripts/launch_bifrost.py"].pop("disposition")
        else:
            doc_disp["files"]["scripts/launch_bifrost.py"]["disposition"] = bad_disp
        errs_disp = validate_py_files_provenance(
            doc_disp, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
        )
        _require(
            any(e.startswith("invalid_disposition:scripts/launch_bifrost.py:") for e in errs_disp),
            f"Expected invalid_disposition for {bad_disp!r}, got {errs_disp}",
        )

    # 5. Unverified `secondary_upstreams` entry fails closed.
    doc_sec = copy.deepcopy(doc)
    doc_sec["files"]["scripts/sync_mac_manifest.py"]["secondary_upstreams"] = ["invented-tool"]
    errs_sec = validate_py_files_provenance(
        doc_sec, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
    )
    _require(
        any(
            e.startswith("invalid_secondary_upstreams:scripts/sync_mac_manifest.py:")
            for e in errs_sec
        ),
        f"Expected invalid_secondary_upstreams, got {errs_sec}",
    )


def test_negative_invalid_missing_and_unaccepted_adr(tmp_path: Path) -> None:
    """Missing, malformed, proposed, or superseded ADRs fail closed."""
    doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(doc)
    tracked = set(EXPECTED_TRACKED_NON_TEST_PY)

    # 1. Non-existent or malformed ADR fails closed.
    for bad_adr in ("ADR-9999", "ADR-5", ""):
        doc_adr = copy.deepcopy(doc)
        doc_adr["files"]["scripts/launch_bifrost.py"]["adr"] = bad_adr
        errs = validate_py_files_provenance(
            doc_adr, tracked, accepted_adrs, verified_upstreams, REPO_ROOT
        )
        _require(
            any(e.startswith("invalid_or_unaccepted_adr:scripts/launch_bifrost.py:") for e in errs),
            f"Expected invalid_or_unaccepted_adr for {bad_adr!r}, got {errs}",
        )

    # 2. Synthetic ADR directory with proposed & superseded ADRs must not be accepted.
    adr_dir = tmp_path / "docs" / "adr"
    adr_dir.mkdir(parents=True)
    (adr_dir / "ADR-0001.md").write_text(
        "---\nid: ADR-0001\nstatus: accepted\n---\n# Accepted\n", encoding="utf-8"
    )
    (adr_dir / "ADR-0002.md").write_text(
        "---\nid: ADR-0002\nstatus: proposed\n---\n# Proposed\n", encoding="utf-8"
    )
    (adr_dir / "ADR-0003.md").write_text(
        "---\nid: ADR-0003\nstatus: superseded\n---\n# Superseded\n", encoding="utf-8"
    )
    (adr_dir / "ADR-0004.md").write_text(
        "---\nid: ADR-9999\nstatus: accepted\n---\n# Mismatched ID\n", encoding="utf-8"
    )
    loaded = load_accepted_adr_ids(tmp_path)
    _require(loaded == {"ADR-0001"}, f"Only ADR-0001 should be accepted, got {loaded}")


def test_negative_exceeded_max_loc_and_unterminated_line(tmp_path: Path) -> None:
    """Exceeding `max_loc` by even 1 line (or omitting trailing newline) or inflating cap fails."""
    doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(doc)

    # Build a synthetic repo root mirroring the 5 frozen runners at exact LOC.
    for rel, loc in FROZEN_DEBT_MAX_LOC.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# line\n" * loc, encoding="utf-8")

    baseline_errs = validate_self_invention_debt_register(
        doc, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(not baseline_errs, f"Synthetic exact-LOC baseline failed: {baseline_errs}")

    # 1. Growing a frozen monolith by +1 line fails closed.
    grown_rel = "scripts/sync_mac_manifest.py"
    cap = FROZEN_DEBT_MAX_LOC[grown_rel]
    grown_path = tmp_path / grown_rel
    grown_path.write_text("# line\n" * (cap + 1), encoding="utf-8")
    errs_grown = validate_self_invention_debt_register(
        doc, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"debt_runner_exceeded_max_loc:{grown_rel}:{cap + 1}>{cap}" in errs_grown,
        f"Expected debt_runner_exceeded_max_loc, got {errs_grown}",
    )

    # 2. Sneaking an extra line without a trailing newline still fails closed.
    grown_path.write_text("# line\n" * cap + "# sneaky", encoding="utf-8")
    errs_no_nl = validate_self_invention_debt_register(
        doc, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"debt_runner_exceeded_max_loc:{grown_rel}:{cap + 1}>{cap}" in errs_no_nl,
        f"Expected unterminated-line bypass to fail closed, got {errs_no_nl}",
    )

    # Restore exact LOC on disk, then test inflating max_loc in TOML above hard ceiling.
    grown_path.write_text("# line\n" * cap, encoding="utf-8")
    doc_inflated = copy.deepcopy(doc)
    for runner in doc_inflated["self_invention_debt_register"]["runners"]:
        if runner["path"] == grown_rel:
            runner["max_loc"] = cap + 1
    errs_inflated = validate_self_invention_debt_register(
        doc_inflated, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"debt_runner_max_loc_exceeds_hard_ceiling:{grown_rel}:{cap + 1}>{cap}" in errs_inflated,
        f"Expected hard-ceiling max_loc failure, got {errs_inflated}",
    )

    # 3. Boolean `max_loc = True` must be rejected (in Python `isinstance(True, int)` is True).
    doc_bool_loc = copy.deepcopy(doc)
    doc_bool_loc["self_invention_debt_register"]["runners"][0]["max_loc"] = True
    errs_bool_loc = validate_self_invention_debt_register(
        doc_bool_loc, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("debt_runner_invalid_max_loc:") for e in errs_bool_loc),
        f"Expected boolean max_loc rejection, got {errs_bool_loc}",
    )


def test_negative_slack_ratchet_cap_policy_and_bidirectional_parity() -> None:
    """Slack ratchet_cap, exceeded cap, wrong policy, unregistered debt, and resurrection fail."""
    doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(doc)

    # 1. Slack ratchet_cap (cap > len(runners)) must fail closed.
    doc_slack = copy.deepcopy(doc)
    doc_slack["self_invention_debt_register"]["runners"].pop()
    errs_slack = validate_self_invention_debt_register(
        doc_slack, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("debt_register_slack_ratchet_cap:") for e in errs_slack),
        f"Expected debt_register_slack_ratchet_cap, got {errs_slack}",
    )

    # 2. Exceeded ratchet_cap (len(runners) > cap) must fail closed.
    doc_over = copy.deepcopy(doc)
    doc_over["self_invention_debt_register"]["ratchet_cap"] = DEBT_REGISTER_HARD_CEILING - 1
    errs_over = validate_self_invention_debt_register(
        doc_over, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("debt_register_exceeds_ratchet_cap:") for e in errs_over),
        f"Expected debt_register_exceeds_ratchet_cap, got {errs_over}",
    )

    # 3. Inflated ratchet_cap > DEBT_REGISTER_HARD_CEILING must fail closed.
    doc_cap_hi = copy.deepcopy(doc)
    doc_cap_hi["self_invention_debt_register"]["ratchet_cap"] = DEBT_REGISTER_HARD_CEILING + 1
    errs_cap_hi = validate_self_invention_debt_register(
        doc_cap_hi, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("ratchet_cap_exceeds_ceiling:") for e in errs_cap_hi),
        f"Expected ratchet_cap_exceeds_ceiling, got {errs_cap_hi}",
    )

    # 4. Boolean ratchet_cap must fail closed.
    doc_bool_cap = copy.deepcopy(doc)
    doc_bool_cap["self_invention_debt_register"]["ratchet_cap"] = True
    errs_bool_cap = validate_self_invention_debt_register(
        doc_bool_cap, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("invalid_ratchet_cap_type:") for e in errs_bool_cap),
        f"Expected invalid_ratchet_cap_type, got {errs_bool_cap}",
    )

    # 5. Wrong policy must fail closed.
    doc_policy = copy.deepcopy(doc)
    doc_policy["self_invention_debt_register"]["policy"] = "advisory_only"
    errs_policy = validate_self_invention_debt_register(
        doc_policy, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("invalid_debt_policy:") for e in errs_policy),
        f"Expected invalid_debt_policy, got {errs_policy}",
    )

    # 6. Marking a thin adapter as frozen_self_invention_debt without registering it fails closed.
    doc_unreg = copy.deepcopy(doc)
    doc_unreg["files"]["scripts/launch_bifrost.py"]["disposition"] = "frozen_self_invention_debt"
    errs_unreg = validate_self_invention_debt_register(
        doc_unreg, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("unregistered_frozen_debt_in_files:") for e in errs_unreg),
        f"Expected unregistered_frozen_debt_in_files, got {errs_unreg}",
    )

    # 7. Flipping a registered debt runner's [files] disposition to thin_upstream_adapter fails.
    doc_flip = copy.deepcopy(doc)
    doc_flip["files"]["scripts/sync_mac_manifest.py"]["disposition"] = "thin_upstream_adapter"
    errs_flip = validate_self_invention_debt_register(
        doc_flip, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        "debt_runner_missing_files_disposition:scripts/sync_mac_manifest.py" in errs_flip,
        f"Expected debt_runner_missing_files_disposition, got {errs_flip}",
    )

    # 8. Unverified or weak (`pydantic`) replacement_target fails closed.
    for bad_target in ("nonexistent-custom-lib", "pydantic"):
        doc_bad_target = copy.deepcopy(doc)
        doc_bad_target["self_invention_debt_register"]["runners"][0]["replacement_targets"] = [
            bad_target
        ]
        errs_target = validate_self_invention_debt_register(
            doc_bad_target, REPO_ROOT, accepted_adrs, verified_upstreams
        )
        _require(
            any(e.startswith("debt_runner_invalid_replacement_targets:") for e in errs_target),
            f"Expected invalid replacement_targets for {bad_target!r}, got {errs_target}",
        )

    # 9. Resurrecting a retired runner still present on disk fails closed.
    doc_retired = copy.deepcopy(doc)
    doc_retired["self_invention_debt_register"]["retired_runners"].append(
        {
            "path": "scripts/launch_bifrost.py",
            "adr": "ADR-0004",
            "status": "retired_deleted",
            "retired_date": "2026-12-20",
            "retired_loc": 142,
            "replacement_targets": ["bifrost"],
            "retirement_note": "Synthetic retired entry still present on disk must fail closed.",
        }
    )
    errs_retired = validate_self_invention_debt_register(
        doc_retired, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        "retired_runner_resurrected_on_disk:scripts/launch_bifrost.py" in errs_retired,
        f"Expected retired_runner_resurrected_on_disk, got {errs_retired}",
    )

    # 10. Runner ADR mismatch against [files] fails closed.
    doc_adr_mismatch = copy.deepcopy(doc)
    doc_adr_mismatch["self_invention_debt_register"]["runners"][0]["adr"] = "ADR-0001"
    errs_adr_mismatch = validate_self_invention_debt_register(
        doc_adr_mismatch, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("debt_runner_adr_mismatch:") for e in errs_adr_mismatch),
        f"Expected debt_runner_adr_mismatch, got {errs_adr_mismatch}",
    )

    # 11. Admitting an unallowlisted new runner fails closed.
    doc_new_runner = copy.deepcopy(doc)
    doc_new_runner["self_invention_debt_register"]["runners"].append(
        {
            "path": "scripts/launch_bifrost.py",
            "adr": "ADR-0004",
            "status": "frozen_delete_to_add",
            "max_loc": 142,
            "replacement_targets": ["bifrost"],
            "retirement_plan": "Synthetic unallowlisted runner must be rejected fail-closed.",
        }
    )
    errs_new_runner = validate_self_invention_debt_register(
        doc_new_runner, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        "debt_register_admitted_new_runner:scripts/launch_bifrost.py" in errs_new_runner,
        f"Expected debt_register_admitted_new_runner, got {errs_new_runner}",
    )

    # 12. Blank retirement_plan fails closed.
    doc_blank_plan = copy.deepcopy(doc)
    doc_blank_plan["self_invention_debt_register"]["runners"][0]["retirement_plan"] = "   "
    errs_blank_plan = validate_self_invention_debt_register(
        doc_blank_plan, REPO_ROOT, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("debt_runner_missing_retirement_plan:") for e in errs_blank_plan),
        f"Expected debt_runner_missing_retirement_plan, got {errs_blank_plan}",
    )


def test_negative_retired_lead_manifest_anti_resurrection(tmp_path: Path) -> None:
    """Resurrecting retired `sota_ecosystem_lead_manifest.py` or dropping its record fails."""
    doc = _load_live_upstream_doc()
    accepted_adrs = load_accepted_adr_ids(REPO_ROOT)
    verified_upstreams = load_verified_osi_upstreams(doc)
    retired_rel = "scripts/sota_ecosystem_lead_manifest.py"

    for rel, loc in FROZEN_DEBT_MAX_LOC.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# line\n" * loc, encoding="utf-8")

    _require(
        not validate_self_invention_debt_register(doc, tmp_path, accepted_adrs, verified_upstreams),
        "Synthetic baseline with 5 active runners and 1 retired runner should pass",
    )

    # 1. Recreating the retired script on disk must fail closed.
    resurrected = tmp_path / retired_rel
    resurrected.write_text("# resurrected\n", encoding="utf-8")
    errs_disk = validate_self_invention_debt_register(
        doc, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"retired_runner_resurrected_on_disk:{retired_rel}" in errs_disk,
        f"Expected retired_runner_resurrected_on_disk for {retired_rel}, got {errs_disk}",
    )
    resurrected.unlink()

    # 2. Re-adding the retired script to [files] must fail closed.
    doc_files = copy.deepcopy(doc)
    doc_files["files"][retired_rel] = {
        "upstream": "orca",
        "how": "integrate",
        "adr": "ADR-0005",
        "disposition": "thin_upstream_adapter",
        "why": "Attempted resurrection in [files] must be blocked fail-closed.",
    }
    errs_files = validate_self_invention_debt_register(
        doc_files, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"retired_runner_still_mapped_in_files:{retired_rel}" in errs_files,
        f"Expected retired_runner_still_mapped_in_files, got {errs_files}",
    )

    # 3. Re-admitting the retired script into active runners must fail closed.
    doc_active = copy.deepcopy(doc)
    doc_active["self_invention_debt_register"]["runners"].append(
        {
            "path": retired_rel,
            "adr": "ADR-0005",
            "status": DEBT_RUNNER_STATUS,
            "max_loc": 1339,
            "replacement_targets": ["orca", "mlflow", "inspect-ai"],
            "retirement_plan": "Attempted re-admission into active runners must fail closed.",
        }
    )
    errs_active = validate_self_invention_debt_register(
        doc_active, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        f"retired_runner_still_in_active_runners:{retired_rel}" in errs_active
        and f"debt_register_admitted_new_runner:{retired_rel}" in errs_active,
        f"Expected active-runner resurrection rejection, got {errs_active}",
    )

    # 4. Dropping the retired_runners record itself must fail closed.
    doc_dropped = copy.deepcopy(doc)
    doc_dropped["self_invention_debt_register"]["retired_runners"] = []
    errs_dropped = validate_self_invention_debt_register(
        doc_dropped, tmp_path, accepted_adrs, verified_upstreams
    )
    _require(
        any(e.startswith("missing_expected_retired_runners:") for e in errs_dropped),
        f"Expected missing_expected_retired_runners, got {errs_dropped}",
    )


def test_w122_opa_policy_sealed_and_retired_monoliths_absent() -> None:
    """OPA Rego v1 policy is sealed in manifest, CI runs live eval, and retired files stay gone."""
    import json

    for rel in (
        "policy/zero_self_invention_mac.rego",
        "policy/zero_self_invention_mac_test.rego",
    ):
        p = REPO_ROOT / rel
        _require(p.is_file() and not p.is_symlink(), f"missing {rel}")
    manifest = json.loads((REPO_ROOT / "MAC_SOTA_CONVERGENCE_MANIFEST.json").read_text("utf-8"))
    tracked = {item["path"] for item in manifest.get("tracked_inputs", [])}
    _require("policy/zero_self_invention_mac.rego" in tracked, "OPA policy missing from manifest")
    _require(
        "policy/zero_self_invention_mac_test.rego" in tracked,
        "OPA test missing from manifest",
    )
    for retired in (
        "scripts/sota_ecosystem_lead_manifest.py",
        "scripts/sota_invoke_rate_snapshot.py",
        "tests/test_sota_ecosystem_lead_manifest.py",
        "tests/test_sota_invoke_rate_snapshot.py",
    ):
        _require(not (REPO_ROOT / retired).exists(), f"retired file resurrected: {retired}")
    ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    _require(
        "eb9f15fa31dcef64b0becae753dbd3e27ec6fe7641748614d4ea7903af50bd1c" in ci_txt,
        "ci.yml missing pinned OPA v1.23.3 SHA-256",
    )
    _require("opa test --fail-on-empty policy -v" in ci_txt, "ci.yml missing --fail-on-empty")
    _require("data.mac.zero_self_invention.allow" in ci_txt, "ci.yml missing live opa eval")
