# general-research-rag (Off-Repo Antigravity Plugin)

Domain-neutral Apple Silicon (`arm64`) local RAG and external research MCP bundle. All components are OSI-licensed (`MIT`) and run strictly on loopback/stdio or HTTPS Streamable HTTP with zero global context pollution when disabled.

## Bundled MCP Servers (`rag-*` namespace)

| Server Key | Upstream Repo | License | Pinned Version | Role |
|---|---|---|---|---|
| `rag-context7` | `upstash/context7` | `MIT` | `https://mcp.context7.com/mcp` (`4.9.1`) | Live version-specific library/API docs (keyless free tier) |
| `rag-docling` | `docling-project/docling-mcp` | `MIT` | `docling-mcp[local]==3.5.1` | Layout-aware PDF, OCR, formula & table parsing (Apple Silicon MPS) |
| `rag-markitdown` | `microsoft/markitdown` | `MIT` | `markitdown-mcp==0.0.1a8` | Lightweight DOCX/XLSX/PPTX/CSV/EPUB/URI -> Markdown |
| `rag-fetch` | `modelcontextprotocol/servers` | `MIT` | `mcp-server-fetch==2026.11.27` | Keyless SSRF-hardened HTML -> Markdown fetch |

## Local Markdown Vault & Knowledge Search (`XERJ`)

Use native `xerj` (`v1.0.0-rc.105`) on `127.0.0.1:9200` for curated, domain-neutral reference material, pinning explicit repo-scoped `v1` consumer prefixes (`v1-mac-sota-ecosystem` for `mac-sota-ecosystem` and `v1-agy-sota-convergence` for `agy-sota-convergence`) on CLI (`--prefix ... --no-graph --state-dir ~/.xerj/autoindex-v1/<prefix> --disable-feedback`; throwaway `--state-dir` on `xerj autoindex --dry-run`) and MCP (`xerj_search` explicit `prefix` / `index`). Preserve legacy `ax`, `agy-convergence`, `mac-sota-ecosystem`, journals, and prior graphs untouched, and never accept unscoped/`ax*` calls as single-project evidence. Index private Markdown vaults, creative assets, and project-specific documentation on a dedicated project-local port. The [local ingestion runbook](skills/local-rag-ingest/SKILL.md#examples) gives commands for both scopes.

## Optional Neural Web Search (`rag-exa`)

To opt in to hosted semantic web search (`exa-labs/exa-mcp-server`, `MIT`, `v3.5.1`), add the following entry to your installed `mcp_config.json` (zero local runtime overhead; optional `EXA_API_KEY` managed via `fnox --profile research`):

```json
"rag-exa": { "serverUrl": "https://mcp.exa.ai/mcp" }
```
