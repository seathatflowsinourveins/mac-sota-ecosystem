# TouchDesigner studio rules

- Enable one live bridge per .toe. Bind the WebServer DAT to `127.0.0.1` explicitly on TD 2025.33060+. Use loopback only for the default bridge (9981), Embody (9870) or Derivative TDMCP (13316). Never forward these ports via Tailscale, SSH, public or LAN proxies.
- Before writing GLSL, Python, POPs or operator parameters, query `touchdesigner-sota-mcp_docs` (operator/Python API) or live `get_td_class_details` / `get_td_module_help`. Verify parameter names, menu tokens and APIs.
- Inspect the current network, nodes and parameters before each mutation. Name and space edits clearly. Run `get_td_node_errors` and inspect both errors and warnings. Check visual chains with `get_top_image`.
- Restrict `execute_python_script` on TD's main thread to operator/network work. Obtain explicit owner confirmation before deleting nontrivial subtrees, writing outside the project, or using subprocesses or network calls.
- Keep creative MCPs under `~/.gemini/config/plugins/`, outside global MCP configuration and trading/software repositories including Noesis. Use `tdbridge-*` or a domain prefix for custom skills. Reserve `td-*` for intentional installation of Derivative's TDMCPSkills.

The plugin README and tdbridge-workflow skill document bridge variants and inspection tools.
