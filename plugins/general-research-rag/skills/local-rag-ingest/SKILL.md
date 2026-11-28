---
name: local-rag-ingest
description: Use when ingesting local Markdown vaults, PDFs, Office docs, or live library docs via QMD, Docling, MarkItDown, Context7, and Fetch on macOS. Do not use for code AST queries or secret files.
metadata:
  author: Dual-Machine SOTA Foundation <foundation@local>
  tags: [rag, qmd, docling, markitdown, context7, research, macos]
---

# Local RAG & Research Ingestion Runbook

## Purpose

Provide a deterministic, domain-neutral workflow on Apple Silicon macOS for indexing personal Markdown knowledge bases, converting complex PDFs and Office files into clean Markdown, and retrieving up-to-date external API documentation without polluting global agent context.

## Prerequisites

- `general-research-rag` plugin enabled in Antigravity (`customization://general-research-rag`).
- Pinned upstream runtimes installed via `mise` (`uv==0.13.10`, `node==24`, `python==3.13`) and `@tobilu/qmd@2.9.0`.
- Local directories to index must exclude `.env*`, `~/.ssh`, `~/.config/fnox`, and `~/.local/share/xerj/data`.

## Instructions

1. **Choose the non-overlapping tool for the source type:**
   - **Markdown vaults / notes / transcripts** -> `rag-qmd` (`qmd collection add` + `qmd embed`, then MCP `query` / `get`).
   - **Academic PDFs / multi-column tables / OCR** -> `rag-docling` (`DOCLING_MCP_CONVERSION_MODE=local`, Apple Silicon MPS).
   - **DOCX / XLSX / PPTX / CSV / EPUB** -> `rag-markitdown` (`convert_to_markdown(uri)`).
   - **Versioned software library / SDK docs** -> `rag-context7` (`resolve-library-id` -> `query-docs`).
   - **Public web reference articles** -> `rag-fetch` (`fetch(url)` with default SSRF guard).

2. **Index and verify a local Markdown vault in QMD (CLI once, MCP thereafter):**
   ```bash
   qmd collection add ~/Notes --name notes
   qmd context add qmd://notes "Personal research notes and project memos"
   qmd embed
   qmd status
   ```
   For multi-runtime sharing without reloading Metal GGUF weights per client, optionally run QMD in loopback HTTP daemon mode:
   ```bash
   qmd mcp --http --daemon   # binds strictly to 127.0.0.1:8181 with Origin/Host DNS-rebinding checks
   qmd status
   ```

3. **Convert raw documents into a QMD-indexed Markdown staging folder:**
   - Call `rag-docling` for layout-heavy PDFs or `rag-markitdown` for Office files.
   - Save cleaned Markdown artifacts into a dedicated collection directory (for example `~/Notes/ingested/`) and refresh embeddings with `qmd embed`.

4. **Verify live external documentation before writing code:**
   - Call `rag-context7` `resolve-library-id` with the package name and task query, then call `query-docs` with the exact returned library ID and target language.
   - Cite the retrieved library version and doc section in notes or PR summaries.

## Examples

- **Index and search notes:** `qmd collection add ~/Notes --name notes && qmd embed && qmd query "audio shader architecture" --json -n 5`
- **Convert dense PDF paper:** Call `rag-docling` on a local PDF URI (for example `file://./papers/paper.pdf`) and save output to `~/Notes/ingested/paper.md`.
- **Fetch versioned library docs:** Call `rag-context7` `resolve-library-id("polars", "lazy groupby rolling")` then `query-docs` with the returned library ID.

## Limitations

- `rag-docling` downloads local layout/OCR weights on first run and uses more RAM on scanned 100+ page PDFs.
- `rag-markitdown` (`0.0.1a8`) is pre-1.0 and uses heuristic text extraction; route multi-column or formula-heavy PDFs to `rag-docling`.
- `rag-fetch` blocks private/RFC1918/loopback/metadata IPs and `br`/`zstd` responses over 5 MiB by design.

## Troubleshooting

- **Error:** `rag-qmd REFUSED: qmd binary not found` -> **Cause:** `@tobilu/qmd` not installed in `mise`/Homebrew PATH -> **Solution:** Run `npm install -g --save-exact @tobilu/qmd@2.9.0`.
- **Error:** `rag-fetch REFUSED: --allow-private-ips is forbidden` -> **Cause:** Caller tried to bypass SSRF protection -> **Solution:** Remove `--allow-private-ips` and fetch only public HTTPS URLs.
- **Error:** Slow repeated QMD queries across multiple editors -> **Cause:** Cold GGUF reload per stdio subprocess -> **Solution:** Start `qmd mcp --http --daemon` on `127.0.0.1:8181` and switch `rag-qmd` to `"url": "http://127.0.0.1:8181/mcp"`.

## Guardrails

- Never index secret directories, private keys, or raw database storage (`~/.local/share/xerj/data`, `~/.config/fnox`, `.env*`).
- Never bind `qmd mcp --http` to `0.0.0.0` or pass `--allow-private-ips` to `rag-fetch`.
- Keep source-code symbol tracing in `codebase-memory` and multi-repo code/memory search in local `xerj` (`127.0.0.1:9200`).
