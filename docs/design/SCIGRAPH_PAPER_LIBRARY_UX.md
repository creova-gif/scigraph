# Paper Library UX (S02) + Import (S03)

The corpus is the substrate — the library treats papers like archive accessions, not file uploads.

## Library table
Columns: `ACCESSION · TITLE · DOI · LAYOUT · SPANS · CLAIMS · STATE`. 

- `LAYOUT` = detected profile (single-col, two-col, tables-heavy) — the extraction surface, honest about what was parsed.
- `SPANS` = extracted-text span count; `CLAIMS` = admitted vs candidate (`7 / 2`).
- `STATE`: `VERIFIED-SOURCE` (text + DOI resolvable) vs `SOURCE-MISSING` (metadata only — hatched row, never shown as extracted).
- Row footer (expanded): `manifest sha256 a41f…e7` + ingest timestamp — the receipt.

## Import flow
1. Drop zone is a bordered well — no illustration. Label: `DROP PDFS — VERIFIED INGEST`.
2. Each paper gets its own stage strip: `INGEST ✓ · EXTRACT ✓ · VERIFY ✓` — a failed stage shows `✗ <code>` and the paper lands in a failures row, never silently.
3. Post-ingest summary: `14 admitted · 3 source-missing · 1 parse-failure[layout]` — all three categories actionable.
4. Duplicate detection: DOI match → `DUPLICATE[10.1016/…] — linked, not re-ingested`.

## Rules
- **Source-missing papers stay visible** — a paper with metadata but no extracted text is a catalog entry, explicitly not evidence.
- **No thumbnails/fake page previews** — the source reader shows extracted text with span addresses; the product never renders a facsimile it can't verify.
- **Bulk operations** are mono-text actions: `[RE-EXTRACT] [EXPORT MANIFEST] [RE-LINK DOI]`.
