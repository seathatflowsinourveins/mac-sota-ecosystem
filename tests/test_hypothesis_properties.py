"""Property-based invariant tests using pinned Hypothesis (`hypothesis==6.170.32`).

Exercises real production parsers and security guards (zero mocks) across generated
inputs to prove idempotence, symmetry, and fail-closed rejection invariants.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import sync_mac_manifest, xerj_scope_guard  # noqa: E402

_PROP_SETTINGS = settings(max_examples=75, deadline=None, derandomize=True)

_FORBIDDEN_BROKER_PORTS = (4001, 4002, 7496, 7497, 8796, 8798, 9223)
_SAFE_SEGMENT = st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True)


@_PROP_SETTINGS
@given(raw=st.text(min_size=0, max_size=64))
def test_xerj_prefix_normalization_idempotent_and_canonical(raw: str) -> None:
    norm = xerj_scope_guard.normalize_prefix(raw)
    assert xerj_scope_guard.normalize_prefix(norm) == norm
    assert norm == norm.lower()
    assert not norm.startswith("-") and not norm.endswith("-")
    comp = xerj_scope_guard.compact_prefix(raw)
    assert xerj_scope_guard.compact_prefix(comp) == comp
    assert comp == xerj_scope_guard.compact_prefix(norm)
    assert comp.isalnum() or comp == ""


@_PROP_SETTINGS
@given(a=st.text(min_size=0, max_size=40), b=st.text(min_size=0, max_size=40))
def test_xerj_bidirectional_overlap_symmetric_and_reflexive(a: str, b: str) -> None:
    assert xerj_scope_guard.has_bidirectional_prefix_overlap(a, a) is True
    assert xerj_scope_guard.has_bidirectional_prefix_overlap(
        a, b
    ) == xerj_scope_guard.has_bidirectional_prefix_overlap(b, a)


@_PROP_SETTINGS
@given(
    suffix=st.text(
        alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-_ "),
        min_size=0,
        max_size=24,
    ),
    sep=st.sampled_from(["", "-", "_", " ", "."]),
)
def test_xerj_scope_guard_always_rejects_ax_or_legacy_prefixes(suffix: str, sep: str) -> None:
    candidate = f"ax{sep}{suffix}"
    ok, reason = xerj_scope_guard.validate_xerj_scope(candidate)
    assert ok is False
    assert reason != "OK"


@_PROP_SETTINGS
@given(
    subcmd=st.sampled_from(["status", "search", "autoindex"]),
    extra_flag=st.sampled_from(["--no-graph", "--disable-feedback", "--dry-run"]),
)
def test_xerj_cli_validation_fails_closed_without_explicit_v1_prefix(
    subcmd: str, extra_flag: str
) -> None:
    ok_missing, reason_missing = xerj_scope_guard.validate_cli_invocation(
        ["xerj", subcmd, extra_flag]
    )
    assert ok_missing is False
    assert reason_missing == "unscoped_cli_missing_prefix"

    ok_ax, _ = xerj_scope_guard.validate_cli_invocation(
        ["xerj", subcmd, "--prefix", "ax", extra_flag]
    )
    assert ok_ax is False


@_PROP_SETTINGS
@given(
    prefix=st.sampled_from(sorted(xerj_scope_guard.VALID_V1_PREFIXES)),
    home_state=st.sampled_from(
        ["~/.xerj", "~/.xerj/state", "$HOME/.xerj", "${HOME}/.xerj/db", "/opt/user/.xerj/live"]
    ),
)
def test_xerj_autoindex_dry_run_rejects_default_xerj_state_dirs(
    prefix: str, home_state: str
) -> None:
    ok, reason = xerj_scope_guard.validate_cli_invocation(
        [
            "xerj",
            "autoindex",
            "--prefix",
            prefix,
            "--dry-run",
            "--state-dir",
            home_state,
            "--disable-feedback",
        ]
    )
    assert ok is False
    assert reason != "OK"


@_PROP_SETTINGS
@given(payload=st.binary(min_size=0, max_size=256))
def test_sync_manifest_normalize_text_idempotent_without_crlf(payload: bytes) -> None:
    once = sync_mac_manifest._normalize_text(payload)
    assert b"\r\n" not in once
    assert sync_mac_manifest._normalize_text(once) == once


@_PROP_SETTINGS
@given(token=st.text(min_size=0, max_size=48))
def test_sync_manifest_normalize_winner_token_idempotent(token: str) -> None:
    norm = sync_mac_manifest._normalize_winner_token(token)
    assert sync_mac_manifest._normalize_winner_token(norm) == norm
    assert "_" not in norm
    assert norm == norm.lower()


@_PROP_SETTINGS
@given(
    port=st.sampled_from(_FORBIDDEN_BROKER_PORTS),
    host=st.sampled_from(["127.0.0.1", "localhost"]),
    key_name=_SAFE_SEGMENT,
)
def test_sync_manifest_broker_port_detector_catches_active_and_exempts_permissions_deny(
    port: int, host: str, key_name: str
) -> None:
    endpoint = f"http://{host}:{port}/api"
    active_doc = {key_name: {"url": endpoint}}
    assert sync_mac_manifest._json_has_broker_endpoint(active_doc) is True

    deny_only_doc = {
        "permissions": {
            "deny": [f"WebFetch({endpoint})", "Bash(curl paper-api.alpaca.markets)"],
            "allow": ["Read(README.md)"],
        }
    }
    assert sync_mac_manifest._json_has_broker_endpoint(deny_only_doc) is False


@_PROP_SETTINGS
@given(
    goal_budget=st.integers(min_value=1, max_value=10**9),
    max_threads=st.integers(min_value=1, max_value=64),
)
def test_codex_outer_budget_toml_roundtrip_and_bounds(goal_budget: int, max_threads: int) -> None:
    rendered = (
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "high"\n'
        'service_tier = "default"\n'
        "[features]\nfast_mode = false\n"
        f"[goals]\nmax_goal_token_budget = {goal_budget}\n"
        "[agents]\n"
        'default_subagent_model = "gpt-6.3-astra"\n'
        f"max_concurrent_threads_per_session = {max_threads}\n"
    )
    parsed = tomllib.loads(rendered)
    assert parsed["goals"]["max_goal_token_budget"] == goal_budget
    assert parsed["agents"]["max_concurrent_threads_per_session"] == max_threads
    assert not isinstance(parsed["goals"]["max_goal_token_budget"], bool)
    assert not isinstance(parsed["agents"]["max_concurrent_threads_per_session"], bool)
