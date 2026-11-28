---
name: tdbridge-workflow
description: End-to-end TouchDesigner 2023/2025 network authoring, debugging, visual verification, and cook-time profiling workflow using touchdesigner-sota-mcp (bridge + offline docs). Use whenever building, inspecting, wiring, optimizing, or troubleshooting TOP, CHOP, POP, SOP, MAT, DAT, or COMP networks in TouchDesigner.
---

# TouchDesigner Bridge Workflow (`tdbridge-workflow`)

Systematic workflow for authoring and verifying live TouchDesigner 2023.x and 2025.x (incl. Point Operators / POPs) networks through `touchdesigner-sota-mcp_bridge` (`8beeeaaat/touchdesigner-mcp` `v2.3.0`) and `touchdesigner-sota-mcp_docs` (`@bottobot/td-mcp` `v2.8.0`).

## Phase 1 — Preflight & Version Lock

1. Call `get_td_info` first to verify:
   - Loopback bridge reachability (`127.0.0.1:9981`).
   - Exact TouchDesigner build (e.g., `2025.33230+` Apple Silicon with POPs vs `2023.x` legacy SOP/CHOP pipeline) and bundled Python version (`3.11.x`).
2. Scout existing hierarchy with `get_td_nodes` on `/project1` (or target COMP) before creating anything. Never blindly overwrite or drop overlapping nodes at `(0, 0)`.

## Phase 2 — Docs-First Design

Before touching the live project:
- Query `touchdesigner-sota-mcp_docs` (`get_operator`, `get_python_api`) or live `get_td_class_details` / `get_td_module_help` for exact parameter names (`par.<name>`) and menu tokens.
- Prefer GPU-native operator chains on Apple Silicon (Metal backend):
  - **Visuals / Compositing:** `TOP` (`noiseTOP`, `feedbackTOP`, `levelTOP`, `compositeTOP`, `glslTOP`, `nullTOP`).
  - **Particles / Geometry (TD 2025+):** `POP` family (`noisePOP`, `attributePOP`, `mathMixPOP`, `glslPOP`, `render` via `geometryCOMP`) instead of CPU-bound `SOP` loops whenever TD `2025.30000+` is active.
  - **Control / Audio / Sync:** `CHOP` (`audioDeviceInCHOP`, `audioSpectrumCHOP`, `analyzeCHOP`, `lagCHOP`, `mathCHOP`, `oscinCHOP`, `midiinCHOP`, `nullCHOP`). Always terminate control chains in a `nullCHOP` before exporting or referencing in parameters.
  - **Logic / Callbacks / Shaders:** `DAT` (`textDAT` for GLSL/Python, `chopexecDAT`, `parexecDAT`, `tableDAT`). Avoid per-frame Python execution inside `executeDAT` when a `CHOP` or `GLSL` operator can run natively.

## Phase 3 — Structured Network Construction

1. Create operators with clear semantic names (`aud_spec_chop`, `fb_displace_top`, `out_preview_null`) and clean left-to-right grid spacing (`+200` X per stage, `-150` Y per parallel branch).
2. Wire operators explicitly and set parameters in minimal batched calls (`update_td_node_parameters` or a clean idempotent `execute_python_script` helper when creating multi-node wired subgraphs).
3. Terminate every render/visual branch in a `nullTOP` (`out_null`) so downstream consumers and visual captures stay decoupled from upstream edits.
4. For feedback loops (`feedbackTOP`), always wire a reset pulse (`par.resetpulse`) and keep `feedbackTOP.par.top` pointing to the feedback target `nullTOP` to prevent runaway NaN/white-out saturation.

## Phase 4 — Mandatory Verification Loop

Never claim a network works until ALL three checks pass:

1. **Errors AND Warnings:** Run `get_td_node_errors` recursively on the target parent COMP. Shader compilation failures, missing asset paths, invalid CHOP expressions, and broken references frequently appear as **warnings** rather than hard errors — resolve every warning.
2. **Visual Verification:** Call `get_top_image` on the terminal `nullTOP` (or intermediate stage TOPs if output is unexpectedly black/blank) to visually confirm framing, alpha, dynamic range, and motion.
3. **Cook-Time Profiling:** For heavy real-time chains (60 FPS budget = `16.67 ms` total frame time), run a lightweight read-only cook audit via `execute_python_script`:
   ```python
   target = op('/project1')
   stats = sorted(
       [(c.path, round(c.cookTime, 3), round(c.gpuCookTime, 3)) for c in target.findChildren(depth=3)],
       key=lambda x: x[1] + x[2],
       reverse=True,
   )[:15]
   stats
   ```
   Move any CPU-heavy `scriptCHOP` / `SOP` bottleneck to `CHOP` math, `GLSL TOP`, or `POP` compute.

## Safety & Hygiene Guardrails

- Never run destructive `delete_td_node` on existing user COMPs without confirmation.
- Never save over a user's `.toe` silently unless asked; remind the owner to save (`Cmd+S`) or snapshot a versioned `.toe`/`.tox`.
- Never write files outside the active project folder from `execute_python_script`.
