# TouchDesigner SOTA MCP (`touchdesigner-sota-mcp`)

Off-repo Antigravity plugin for macOS Apple Silicon pairing 100% OSI MIT-licensed upstream TouchDesigner MCP tooling with fail-closed loopback security (`127.0.0.1` only):

- **`bridge` (`8beeeaaat/touchdesigner-mcp`, MIT, pinned `touchdesigner-mcp-server@2.3.0`):** 14 live tools (node CRUD, parameters, `get_td_node_errors`, `get_top_image`, `execute_python_script`, class/module help) communicating over `http://127.0.0.1:9981` to `mcp_webserver_base.tox`.
- **`docs` (`r-spring/touchdesigner-mcp-server`, MIT, pinned `@bottobot/td-mcp@2.8.0`):** 21 offline read-only documentation & Python API tools (661 operators incl. 102 POPs, 214 Python API classes, 16 GLSL patterns). Works even when TouchDesigner is closed.

## 1. Prerequisites on macOS Apple Silicon

1. **Node.js LTS (`22.18+`, `24.x`, or `>=26`; avoid odd `23`/`25`)** via `mise` or Homebrew (`/opt/homebrew/bin/node`).
2. **TouchDesigner** (`2023.x` or `2025.x` Apple Silicon native; `2025.33060+` strongly recommended for explicit WebServer DAT loopback binding).

## 2. TouchDesigner `.tox` Bridge Setup (One-Time per Project)

1. Download `touchdesigner-mcp-td.zip` from [`8beeeaaat/touchdesigner-mcp` v2.3.0 Release](https://github.com/8beeeaaat/touchdesigner-mcp/releases/tag/v2.3.0).
2. Extract it without altering its internal `modules/` directory layout (relative imports are required).
3. Drag `mcp_webserver_base.tox` into `/project1` inside TouchDesigner.
4. **Loopback Security Step (TD `2025.33060+`):** Open the `webServerDAT` inside `/project1/mcp_webserver_base` and verify:
   - Port is `9981`.
   - Listening IP / Address Scope is set strictly to **`127.0.0.1` (Localhost only)**.
   - Never forward port `9981` over Tailscale, SSH, or LAN.

## 3. Install into Antigravity (macOS)

Run the companion idempotent installer from the foundation bundle:

```bash
bash scripts/install-mac-creative-plugins.sh
```

Then manage the plugin live in Antigravity via `[touchdesigner-sota-mcp](customization://touchdesigner-sota-mcp)`.

## 4. Optional Single-Active-Bridge Variants (TD `2025.33230+` Only)

Never run two live TD MCP servers on the same `.toe` simultaneously. To swap backends, re-run the installer with `--td-variant`:

- **Pure-OSI MIT Default (`8beeeaaat` + offline docs):**
  ```bash
  bash scripts/install-mac-creative-plugins.sh --td-variant=mit
  ```
- **MIT Git/TDXN Power Variant (`dylanroscover/Embody` `v6.3.8`, 70 tools on `127.0.0.1:9870`, Convoy LAN relay MUST stay OFF):**
  ```bash
  bash scripts/install-mac-creative-plugins.sh --td-variant=embody
  ```
- **Official Derivative First-Party Variant (`TouchDesigner/TDMCP` `v1.1.58` on `http://127.0.0.1:13316/mcp` — *Non-OSI Derivative Shared Use License*, explicit owner opt-in):**
  ```bash
  bash scripts/install-mac-creative-plugins.sh --td-variant=official
  ```
  In TouchDesigner, drag `TDMCP.tox` from [`TouchDesigner/TDMCP`](https://github.com/TouchDesigner/TDMCP/releases) into `/`, enable **Active**, keep **Server Address Scope = Localhost only** and **Ask for authentication = On**, and optionally pulse **Install Skills** for `TouchDesigner/TDMCPSkills` (`td-*` namespace).
