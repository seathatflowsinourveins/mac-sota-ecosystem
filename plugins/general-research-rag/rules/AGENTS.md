# General Research & Local RAG Routing Rules

1. **Tool Selection Without Overlap:**
   - **Source code AST, symbols & ADRs:** Use global `codebase-memory` and local `xerj` (`127.0.0.1:9200`).
   - **Curated domain-neutral reference corpus (global `127.0.0.1:9200`):** Use native local `xerj` (`xerj autoindex` + `xerj search`) strictly for curated domain-neutral documentation/ADRs (`0` domain-specific indices globally per `ADR-0002` + `ADR-0009`); route domain collections (creative/AV, private personal vaults, and project repos) to dedicated project-scoped indices/ports.
   - **Live version-specific framework/library API docs:** Use `rag-context7` (`resolve-library-id` -> `query-docs`) instead of guessing APIs from memory.
   - **Complex PDFs, academic papers, dense tables, formulas & OCR:** Use `rag-docling` (`DOCLING_MCP_CONVERSION_MODE=local`, Apple Silicon MPS).
   - **Lightweight everyday files (DOCX, XLSX, PPTX, CSV, EPUB) & quick URIs:** Use `rag-markitdown` (`convert_to_markdown`).
   - **Public web page Markdown extraction:** Use `rag-fetch` (`fetch`), keeping SSRF protection strictly enabled.
2. **Security & Isolation Invariants:**
   - Never pass `--allow-private-ips` to `rag-fetch` or bind `markitdown-mcp` to `0.0.0.0`.
   - Never store API keys in `mcp_config.json`; manage optional research keys (`CONTEXT7_API_KEY`, `EXA_API_KEY`, `BRAVE_API_KEY`, `TAVILY_API_KEY`) strictly inside `fnox --profile research`.
   - Keep this plugin strictly domain-neutral: never mix trading brokerage credentials or domain rules into `general-research-rag`.
3. **Optional Neural Web Search:** When the owner opts in to `rag-exa` (`https://mcp.exa.ai/mcp`), prefer `rag-context7` for library docs and `rag-exa` only for open-web conceptual discovery.
