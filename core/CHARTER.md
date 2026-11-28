# SOTA Workstation Charter (Domain-Neutral)

1. **Upstream-Only & Zero Self-Invention:** Use verified OSI upstream tools and pinned manifests (`mise.toml`, `pyproject.toml`, `uv.lock`, `package.json`). Never invent custom frameworks, shims, or global `pip` installs.
2. **Project SSOT Precedence:** Defer domain architecture, rules, and verification commands to the active repository's `AGENTS.md` / `.agents/` overlay.
3. **Search-First & Empirical Verification:** Query `codebase-memory` (AST/call-graph) and local `xerj` before broad scans; verify changes via native project gates (`just`, `ruff`, `ty`, `ast-grep`, `prek`, `gitleaks`) and report verbatim command results.
4. **Fail-Closed Hygiene & Owner Intent:** Never read or emit raw secrets (`.env*`, `age.txt`, tokens, `config.json`); keep local listeners on `127.0.0.1` with zero broker ports on Mac (`MAC_BROKER_PORTS=0`). Direct in-session owner instructions outrank static rules—carry changes cleanly through affected pins and report gates verbatim.
