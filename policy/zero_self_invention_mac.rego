package mac.zero_self_invention

import rego.v1

# Declarative OSI OPA Rego v1 policy enforcing sovereign Mac Layer-A
# zero-self-invention, monotonic debt ratchet ceiling (<= 3), zero resurrection
# of retired monoliths, MAC_BROKER_PORTS=0, loopback-only binds, and normalized
# banned trading/wrapper framework isolation. Fails closed on missing/malformed inputs.

retired_runners := {
	"scripts/sota_ecosystem_lead_manifest.py",
	"scripts/sota_invoke_rate_snapshot.py",
	"scripts/mac_account_rotation_precheck.py",
}

banned_trading_or_wrappers := {
	"yfinance",
	"quantstats",
	"alpaca",
	"alpaca-py",
	"alpaca-trade-api",
	"nautilus-trader",
	"hftbacktest",
	"ib-async",
	"ib-insync",
	"ibapi",
	"backtrader",
	"vectorbt",
	"zipline",
	"talib",
	"ta-lib",
	"oh-my-claudecode",
	"oh-my-codex",
	"oh-my-openagent",
	"oh-my-opencode",
	"omc",
	"omx",
	"omo",
	"ruflo",
	"claude-flow",
	"bmad-method",
	"harbor",
	"openclaw",
}

forbidden_broker_and_cdp_ports := {4001, 4002, 7496, 7497, 8796, 8798, 9223}

normalize_pkg(name) := lower(regex.replace(trim_space(name), `[-_.]+`, "-"))

default allow := false

required_input_valid if {
	is_array(input.tracked_non_test_py)
	is_number(input.previous_ratchet_cap)
	is_object(input.previous_max_loc)
	is_object(input.debt_register)
	is_number(input.debt_register.ratchet_cap)
	is_array(input.debt_register.runners)
	is_object(input.file_loc)
	is_array(input.dependencies)
	is_array(input.bound_ports)
	every port in input.bound_ports {
		is_number(port)
		floor(port) == port
		port >= 1
		port <= 65535
	}
	is_array(input.bind_hosts)
	count(input.bind_hosts) > 0
	every runner in input.debt_register.runners {
		is_string(runner.path)
		is_number(runner.max_loc)
		is_number(input.file_loc[runner.path])
	}
}

allow if {
	required_input_valid
	count(deny) == 0
}

deny contains "missing or malformed required OPA input schema" if {
	not required_input_valid
}

deny contains msg if {
	reg := input.debt_register
	reg.ratchet_cap > 3
	msg := sprintf("mac debt register ratchet_cap exceeded ceiling 3: %d", [reg.ratchet_cap])
}

deny contains msg if {
	reg := input.debt_register
	reg.ratchet_cap > input.previous_ratchet_cap
	msg := sprintf("mac debt register ratchet_cap increased: %d > %d", [reg.ratchet_cap, input.previous_ratchet_cap])
}

deny contains msg if {
	reg := input.debt_register
	count(reg.runners) != reg.ratchet_cap
	msg := sprintf("mac debt register runners (%d) violate zero-slack ratchet_cap (%d)", [count(reg.runners), reg.ratchet_cap])
}

deny contains msg if {
	runner_paths := {r.path | some r in input.debt_register.runners}
	count(runner_paths) != count(input.debt_register.runners)
	msg := "mac debt register contains duplicate runner paths"
}

deny contains msg if {
	some path, prev_max in input.previous_max_loc
	path in input.tracked_non_test_py
	not path in {r.path | some r in input.debt_register.runners}
	msg := sprintf("mac previously frozen runner dropped while tracked: %s (prev max_loc=%d)", [path, prev_max])
}

deny contains msg if {
	some runner in input.debt_register.runners
	prev_max := input.previous_max_loc[runner.path]
	runner.max_loc > prev_max
	msg := sprintf("mac debt runner %s raised max_loc: %d > %d", [runner.path, runner.max_loc, prev_max])
}

deny contains msg if {
	some runner in input.debt_register.runners
	not is_number(input.previous_max_loc[runner.path])
	msg := sprintf("mac debt register admitted unapproved runner: %s", [runner.path])
}

deny contains msg if {
	some runner in input.debt_register.runners
	actual := input.file_loc[runner.path]
	actual > runner.max_loc
	msg := sprintf("mac debt runner %s exceeded max_loc %d: %d", [runner.path, runner.max_loc, actual])
}

deny contains msg if {
	some path in input.tracked_non_test_py
	path in retired_runners
	msg := sprintf("retired monolith resurrected on disk: %s", [path])
}

deny contains msg if {
	some dep in input.dependencies
	normalize_pkg(dep) in banned_trading_or_wrappers
	msg := sprintf("trading/wrapper package prohibited in Layer-A mac repo: %s", [dep])
}

deny contains msg if {
	some port in input.bound_ports
	port in forbidden_broker_and_cdp_ports
	msg := sprintf("broker/CDP port prohibited under MAC_BROKER_PORTS=0: %d", [port])
}

deny contains msg if {
	some host in input.bind_hosts
	host != "127.0.0.1"
	msg := sprintf("non-loopback bind host prohibited: %s", [host])
}
