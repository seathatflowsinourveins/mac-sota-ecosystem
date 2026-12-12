---
name: local-rag-ingest
description: Use when ingesting curated domain-neutral reference docs, PDFs, Office docs, or live library docs via XERJ, Docling, MarkItDown, Context7, and Fetch on macOS. Route domain collections to project-scoped indices/ports. Do not use for code AST queries or secret files.
metadata:
  author: Dual-Machine SOTA Foundation <foundation@local>
  tags: "rag, xerj, docling, markitdown, context7, research, macos"
---

# Local RAG & Research Ingestion Runbook

## Purpose

Provide a deterministic, domain-neutral workflow on Apple Silicon macOS for indexing a curated domain-neutral reference corpus via global native `xerj` (`127.0.0.1:9200`, `0` domain-specific indices globally per `ADR-0002` + `ADR-0009`), routing domain collections (creative/AV, private vaults, project repos) to project-scoped indices/ports, converting complex PDFs and Office files into clean Markdown, and retrieving up-to-date external API documentation without polluting global agent context.

## Prerequisites

- `general-research-rag` plugin enabled in Antigravity (`customization://general-research-rag`).
- Pinned upstream runtimes installed via `mise` (`uv==0.13.12`, `node==24`, `python==3.13`) and native `xerj` (`v1.0.0-rc.105` via upstream native `org.xerj.node` / `xerj service install` on `127.0.0.1:9200`).
- Local directories to index must exclude `.env*`, `~/.ssh`, `~/.config/fnox`, and `~/.local/share/xerj/data`.

## Instructions

1. **Choose the non-overlapping tool and index scope for the source type:**
   - **Curated domain-neutral reference docs / ADRs (global `127.0.0.1:9200`)** -> native local `xerj` (`xerj autoindex` + `xerj search`) strictly on a curated domain-neutral corpus (`0` domain-specific indices in global `:9200`).
   - **Domain collections (creative/AV, private personal vaults, specialized project repos)** -> route strictly to dedicated project-scoped `xerj` indices/ports (`--url http://127.0.0.1:<project-port>` or isolated project-local data dirs), never global `127.0.0.1:9200`.
   - **Academic PDFs / multi-column tables / OCR** -> `rag-docling` (`DOCLING_MCP_CONVERSION_MODE=local`, Apple Silicon MPS).
   - **DOCX / XLSX / PPTX / CSV / EPUB** -> `rag-markitdown` (`convert_to_markdown(uri)`).
   - **Versioned software library / SDK docs** -> `rag-context7` (`resolve-library-id` -> `query-docs`).
   - **Public web reference articles** -> `rag-fetch` (`fetch(url)` with default SSRF guard).

2. **Index and verify a curated domain-neutral repo corpus in global `xerj` (`127.0.0.1:9200`) with explicit `v1` consumer scopes (`v1-mac-sota-ecosystem` / `v1-agy-sota-convergence`):**
   ```bash
   xerj autoindex ~/mac-sota-ecosystem --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem --no-graph --state-dir ~/.xerj/autoindex-v1/v1-mac-sota-ecosystem --disable-feedback
   xerj status --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem --json
   xerj status --url http://127.0.0.1:9200 --prefix v1-agy-sota-convergence --json
   ```
   - For any read-only `xerj autoindex --dry-run` probe, **always** pass a throwaway `--state-dir` (because `xerj v1.0.0-rc.105` opens the default state directory on dry-run):
     ```bash
     xerj autoindex ~/mac-sota-ecosystem --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem --no-graph --state-dir /tmp/xerj-dryrun-state --disable-feedback --dry-run
     ```
   - For MCP queries (`xerj_search`), always pass an explicit `prefix` (`v1-mac-sota-ecosystem` or `v1-agy-sota-convergence`) or matching `index`; never accept omitted scope or bare `ax` / `ax-*` as single-project evidence. Preserve legacy `ax`, `agy-convergence`, `mac-sota-ecosystem`, journals, and prior graphs untouched.

3. **Convert raw documents into an appropriately scoped Markdown staging folder:**
   - Call `rag-docling` for layout-heavy PDFs or `rag-markitdown` for Office files.
   - Save domain-neutral reference artifacts into your curated corpus folder (for example `~/corpus/domain-neutral-docs/ingested/`) and refresh with `xerj autoindex`; save creative/AV, private vault, or project-specific artifacts inside their own project directory and index them only against a project-scoped index/port.

4. **Verify live external documentation before writing code:**
   - Call `rag-context7` `resolve-library-id` with the package name and task query, then call `query-docs` with the exact returned library ID and target language.
   - Cite the retrieved library version and doc section in notes or PR summaries.

## Examples

- **Index and search curated domain-neutral repo docs (global `:9200`):** `xerj autoindex ~/mac-sota-ecosystem --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem --no-graph --state-dir ~/.xerj/autoindex-v1/v1-mac-sota-ecosystem --disable-feedback && xerj search --url http://127.0.0.1:9200 --prefix v1-mac-sota-ecosystem "mcp stateless protocol architecture"`
- **Read-only dry-run probe with throwaway state dir:** `xerj autoindex ~/agy-sota-convergence --url http://127.0.0.1:9200 --prefix v1-agy-sota-convergence --no-graph --state-dir /tmp/xerj-dryrun-state --disable-feedback --dry-run`
- **Route a domain collection to a project-scoped index/port (never global `:9200`):** `xerj autoindex ./docs --url http://127.0.0.1:<project-port> --prefix v1-<project-slug> --no-graph --state-dir ~/.xerj/autoindex-v1/v1-<project-slug> --disable-feedback`
- **Convert dense PDF paper:** Call `rag-docling` on a local PDF URI (for example `file://./papers/paper.pdf`) and save output to `./ingested/paper.md` (project-scoped) or `~/corpus/domain-neutral-docs/ingested/paper.md` (if strictly domain-neutral).
- **Fetch versioned library docs:** Call `rag-context7` `resolve-library-id("polars", "lazy groupby rolling")` then `query-docs` with the returned library ID.

## Limitations

- `rag-docling` downloads local layout/OCR weights on first run and uses more RAM on scanned 100+ page PDFs.
- `rag-markitdown` (`0.0.1a8`) is pre-1.0 and uses heuristic text extraction; route multi-column or formula-heavy PDFs to `rag-docling`.
- `rag-fetch` blocks private/RFC1918/loopback/metadata IPs and `br`/`zstd` responses over 5 MiB by design.

## Troubleshooting

- **Error:** `rag-fetch REFUSED: --allow-private-ips is forbidden` -> **Cause:** Caller tried to bypass SSRF protection -> **Solution:** Remove `--allow-private-ips` and fetch only public HTTPS URLs.
- **Error:** Local `xerj` endpoint unreachable on `127.0.0.1:9200` -> **Cause:** Native user service (`org.xerj.node`) not running -> **Solution:** Start or install native `xerj` via `xerj service install`.

## Guardrails

- Never index secret directories, private keys, or raw database storage (`~/.local/share/xerj/data`, `~/.config/fnox`, `.env*`).
- Never index broad personal vaults, creative/AV collections, or domain-specific project repositories into global `127.0.0.1:9200`; isolate them into dedicated project-scoped indices/ports (`ADR-0002` + `ADR-0009`).
- Never bind `markitdown-mcp` to `0.0.0.0` or pass `--allow-private-ips` to `rag-fetch`.
- Never accept unscoped `xerj` CLI/MCP calls (omitted `--prefix`/`prefix`/`index`, or bare default `ax` / `ax-*`) as single-project evidence, and preserve legacy `ax`, `agy-convergence`, `mac-sota-ecosystem`, journals, and prior graphs untouched.
- Keep source-code symbol tracing in `codebase-memory` and curated domain-neutral reference search in global `xerj` (`127.0.0.1:9200`).
