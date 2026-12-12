# General research and local RAG

- Query codebase-memory for source symbols and call graphs. Use local XERJ at `127.0.0.1:9200` for curated domain-neutral documentation and ADRs with explicit `v1` consumer scopes (`v1-mac-sota-ecosystem`, `v1-agy-sota-convergence`) on CLI (`--prefix`, `--no-graph --state-dir ~/.xerj/autoindex-v1/<prefix> --disable-feedback`, throwaway `--state-dir` on `--dry-run`) and MCP (`xerj_search` explicit `prefix`/`index`); preserve legacy `ax`/`agy-convergence`/`mac-sota-ecosystem` untouched and never accept unscoped or `ax*` calls as single-project evidence. Keep domain-specific indices off the global node (ADR-0002 and ADR-0009). Ingest private vaults, project repositories and creative collections in project-scoped indices on dedicated ports.
- Resolve library IDs and query versioned API docs with rag-context7. Use rag-docling locally (`DOCLING_MCP_CONVERSION_MODE=local`, Apple Silicon MPS) for complex PDFs, tables, formulas and OCR. Use rag-markitdown for everyday office files and quick URI conversion.
- For public page Markdown use rag-fetch with SSRF protection enabled. Never pass `--allow-private-ips` or bind markitdown-mcp to `0.0.0.0`.
- Keep optional Context7, Exa, Brave and Tavily credentials in `fnox --profile research`. Keep keys out of MCP configuration and trading credentials and rules out of this plugin.
- Use owner-opted-in rag-exa only for open-web discovery. Keep library API lookup on Context7.

The local-rag-ingest skill gives ingestion examples.
