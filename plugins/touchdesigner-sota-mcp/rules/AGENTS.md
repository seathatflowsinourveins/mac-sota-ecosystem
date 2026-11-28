# TouchDesigner SOTA MCP Rules (`touchdesigner-sota-mcp`)

This off-repo Antigravity plugin pairs MIT `8beeeaaat/touchdesigner-mcp` (`touchdesigner-mcp-server@2.3.0`) over loopback WebServer DAT (`http://127.0.0.1:9981`) with offline MIT `r-spring/touchdesigner-mcp-server` (`@bottobot/td-mcp@2.8.0`).

## Non-Negotiable Operating Rules

1. **Loopback-Only Security Boundary:** Connect exclusively to `127.0.0.1` (`http://127.0.0.1:9981` default; `127.0.0.1:9870` for Embody variant; `127.0.0.1:13316` for official Derivative TDMCP variant). **Never** bind TouchDesigner MCP servers to `0.0.0.0` or LAN interfaces, and **never** expose or forward TouchDesigner MCP ports (`9981`, `9870`, `13316`) over Tailscale Serve, SSH remote tunnels, or public/LAN proxies. On TouchDesigner `2025.33060+`, set the WebServer DAT listening IP/scope explicitly to `127.0.0.1`.
2. **Docs-First, Zero Parameter Hallucination:** Always query `touchdesigner-sota-mcp_docs` (`get_operator`, `get_python_api`, `search_python_api`) or live `get_td_class_details` / `get_td_module_help` before authoring GLSL, Python expressions, POPs, or operator parameters. Never guess parameter names, menu tokens, or TouchDesigner 2025 POP APIs from memory.
3. **Inspect -> Create -> Verify Loop:** Every network mutation must follow:
   - Inspect current state (`get_td_info`, `get_td_nodes`, `get_td_node_parameters`).
   - Create or update nodes cleanly with readable layout spacing and explicit naming.
   - Verify health via **`get_td_node_errors`** (checking **both errors and warnings** — shader compile issues, missing files, and dangling references surface as warnings) and visual inspection via **`get_top_image`** when editing visual chains.
4. **Safe `execute_python_script` & Destructive Action Gate:** `execute_python_script` executes arbitrary Python inside TouchDesigner's main thread. Restrict it strictly to TouchDesigner operator/network operations. Require explicit owner confirmation before deleting non-trivial subtrees (`delete_td_node`), writing files outside the active TouchDesigner project directory, or invoking `subprocess` / network calls from inside TD Python.
5. **Single Active TouchDesigner Bridge Rule:** Never enable multiple live TouchDesigner MCP servers (`8beeeaaat` `:9981`, `Embody` `:9870`, Derivative `TDMCP` `:13316`) against the same `.toe` simultaneously; doing so duplicates tool schemas and causes cook/port contention.
6. **Strict Off-Repo Isolation:** Keep creative MCPs strictly inside `~/.gemini/config/plugins/`. Never register TouchDesigner MCP servers in global `~/.gemini/config/mcp_config.json` or in trading/software repositories (`noesis`). Keep custom skills under the `tdbridge-*` or domain prefix — never claim Derivative's reserved `td-*` namespace unless installing `TouchDesigner/TDMCPSkills` intentionally.
