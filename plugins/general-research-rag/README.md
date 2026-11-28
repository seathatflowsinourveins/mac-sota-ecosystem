# general-research-rag (Off-Repo Antigravity Plugin)

Domain-neutral Apple Silicon (`arm64`) local RAG and external research MCP bundle. All components are OSI-licensed (`MIT`) and run strictly on loopback/stdio or HTTPS Streamable HTTP with zero global context pollution when disabled.

## Bundled MCP Servers (`rag-*` namespace)

| Server Key | Upstream Repo | License | Pinned Version | Role |
|---|---|---|---|---|
| `rag-qmd` | `tobi/qmd` | `MIT` | `@tobilu/qmd@2.9.0` | On-device BM25 + `sqlite-vec` + Metal GGUF reranking for Markdown vaults |
| `rag-context7` | `upstash/context7` | `MIT` | `https://mcp.context7.com/mcp` (`4.9.1`) | Live version-specific library/API docs (keyless free tier) |
| `rag-docling` | `docling-project/docling-mcp` | `MIT` | `docling-mcp[local]==3.5.1` | Layout-aware PDF, OCR, formula & table parsing (Apple Silicon MPS) |
| `rag-markitdown` | `microsoft/markitdown` | `MIT` | `markitdown-mcp==0.0.1a8` | Lightweight DOCX/XLSX/PPTX/CSV/EPUB/URI -> Markdown |
| `rag-fetch` | `modelcontextprotocol/servers` | `MIT` | `mcp-server-fetch==2026.11.27` | Keyless SSRF-hardened HTML -> Markdown fetch |

## Shared Metal Daemon Mode (Optional for QMD)

To share loaded Apple Silicon Metal GGUF weights across Antigravity, Claude Code, Codex, OpenCode, and OMP without reloading per subprocess:

```bash
qmd mcp --http --daemon   # loopback 127.0.0.1:8181 with Origin/Host DNS-rebind checks
```

Then switch `rag-qmd` in your installed `~/.gemini/config/plugins/general-research-rag/mcp_config.json` to:

```json
"rag-qmd": { "serverUrl": "http://127.0.0.1:8181/mcp" }
```

## Optional Neural Web Search (`rag-exa`)

To opt in to hosted semantic web search (`exa-labs/exa-mcp-server`, `MIT`, `v3.5.1`), add the following entry to your installed `mcp_config.json` (zero local runtime overhead; optional `EXA_API_KEY` managed via `fnox --profile research`):

```json
"rag-exa": { "serverUrl": "https://mcp.exa.ai/mcp" }
```
