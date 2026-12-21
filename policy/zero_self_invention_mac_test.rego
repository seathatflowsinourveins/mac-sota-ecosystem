package mac.zero_self_invention_test

import rego.v1

import data.mac.zero_self_invention as zsi

base_input := {
	"tracked_non_test_py": [
		"evals/mac_harness_eval.py",
		"evals/sota_mac_genai_eval.py",
		"scripts/check_upstream_drift.py",
		"scripts/launch_bifrost.py",
		"scripts/migrate_omniroute.py",
		"scripts/precheck_guard.py",
		"scripts/sync_mac_manifest.py",
		"scripts/xerj_scope_guard.py",
	],
	"previous_ratchet_cap": 3,
	"previous_max_loc": {
		"scripts/check_upstream_drift.py": 2328,
		"evals/sota_mac_genai_eval.py": 1801,
		"scripts/sync_mac_manifest.py": 1023,
	},
	"debt_register": {
		"ratchet_cap": 3,
		"runners": [
			{"path": "scripts/check_upstream_drift.py", "max_loc": 2328},
			{"path": "evals/sota_mac_genai_eval.py", "max_loc": 1801},
			{"path": "scripts/sync_mac_manifest.py", "max_loc": 1023},
		],
	},
	"file_loc": {
		"scripts/check_upstream_drift.py": 2328,
		"evals/sota_mac_genai_eval.py": 1801,
		"scripts/sync_mac_manifest.py": 1023,
	},
	"dependencies": ["ruff", "ty", "ast-grep", "gitleaks", "opa"],
	"bound_ports": [8080, 9200],
	"bind_hosts": ["127.0.0.1"],
}

test_valid_mac_baseline_allows if {
	zsi.allow with input as base_input
	count(zsi.deny) == 0 with input as base_input
}

test_empty_input_denied_fail_closed if {
	not zsi.allow with input as {}
	count(zsi.deny) > 0 with input as {}
}

test_empty_bind_hosts_denied if {
	not zsi.allow with input as object.remove(base_input, ["bind_hosts"])
	bad := json.patch(base_input, [{"op": "replace", "path": "/bind_hosts", "value": []}])
	not zsi.allow with input as bad
}

test_string_port_denied_fail_closed if {
	bad := json.patch(base_input, [{"op": "replace", "path": "/bound_ports", "value": ["4001"]}])
	not zsi.allow with input as bad
}

test_omitted_file_loc_denied if {
	bad := object.remove(base_input, ["file_loc"])
	not zsi.allow with input as bad
}

test_retired_lead_manifest_resurrection_denied if {
	bad := json.patch(base_input, [{"op": "add", "path": "/tracked_non_test_py/-", "value": "scripts/sota_ecosystem_lead_manifest.py"}])
	not zsi.allow with input as bad
}

test_retired_invoke_rate_resurrection_denied if {
	bad := json.patch(base_input, [{"op": "add", "path": "/tracked_non_test_py/-", "value": "scripts/sota_invoke_rate_snapshot.py"}])
	not zsi.allow with input as bad
}

test_retired_mac_account_rotation_precheck_resurrection_denied if {
	bad := json.patch(base_input, [{"op": "add", "path": "/tracked_non_test_py/-", "value": "scripts/mac_account_rotation_precheck.py"}])
	not zsi.allow with input as bad
}

test_ratchet_cap_above_3_denied if {
	bad := json.patch(base_input, [{"op": "replace", "path": "/debt_register/ratchet_cap", "value": 4}])
	not zsi.allow with input as bad
}

test_runner_max_loc_bump_denied if {
	bad := json.patch(base_input, [
		{"op": "replace", "path": "/debt_register/runners/2/max_loc", "value": 1024},
		{"op": "replace", "path": "/file_loc/scripts~1sync_mac_manifest.py", "value": 1024},
	])
	not zsi.allow with input as bad
}

test_disappearing_runner_denied if {
	bad := json.patch(base_input, [
		{"op": "remove", "path": "/debt_register/runners/2"},
		{"op": "replace", "path": "/debt_register/ratchet_cap", "value": 2},
	])
	not zsi.allow with input as bad
}

test_normalized_trading_and_wrapper_aliases_denied if {
	bad1 := json.patch(base_input, [{"op": "add", "path": "/dependencies/-", "value": "nautilus_trader"}])
	not zsi.allow with input as bad1
	bad2 := json.patch(base_input, [{"op": "add", "path": "/dependencies/-", "value": "ibapi"}])
	not zsi.allow with input as bad2
	bad3 := json.patch(base_input, [{"op": "add", "path": "/dependencies/-", "value": "OMC"}])
	not zsi.allow with input as bad3
	bad4 := json.patch(base_input, [{"op": "add", "path": "/dependencies/-", "value": "oh-my-opencode"}])
	not zsi.allow with input as bad4
}

test_broker_port_denied if {
	bad := json.patch(base_input, [{"op": "add", "path": "/bound_ports/-", "value": 4001}])
	not zsi.allow with input as bad
}

test_non_loopback_bind_denied if {
	every host in ["192.0.2.1", "localhost", "::1", "::", "[::]"] {
		bad := json.patch(base_input, [{"op": "add", "path": "/bind_hosts/-", "value": host}])
		not zsi.allow with input as bad
	}
}
