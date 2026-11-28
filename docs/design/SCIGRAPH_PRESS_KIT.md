# SciGraph — Press & Media Kit

## Boilerplate (100 words — verbatim, do not paraphrase)
SciGraph is a deterministic evidence engine for research literature. It ingests papers, extracts claims bound to verbatim source spans, verifies each against its evidence, and emits named specimens for the contradictions it cannot resolve — retaining rejected claims with their reasons. SciGraph runs locally: corpora never leave the user's infrastructure, and every output is hash-stamped and reproducible. The product operates on one printed principle: a verified source is not scientific truth — verification means the claim matches its paper, and the receipt is always attached. SciGraph is built by Cognition.

## Boilerplate (25 words)
SciGraph is a deterministic evidence engine: it verifies claims against verbatim source spans, names contradictions, and keeps its receipts — locally, reproducibly.

## Approved descriptors
- "deterministic evidence engine" ✓
- "verification infrastructure for literature review" ✓
- never: "AI-powered", "intelligent summarizer", "research assistant", "ground truth"

## Facts (citable)
- Deterministic extraction — no probabilistic model produces claims; re-runs yield identical receipts.
- Local-first CLI; zero corpus egress by default; air-gap compatible.
- Objects carry accession IDs (CLM-####, CONTRA-####, BENCH-####) and sha256 manifests.
- Rejected extractions retained with reasons — audit trail includes negatives.
- Benchmark reproducible: `scigraph benchmark --corpus bench-####`.

## Visual assets
- Logos/marks: `docs/design/brand/` (wordmark, extended lockup, Tuple Cell, ×-Node)
- Social card: `brand/og-card.svg` (1200×630), `brand/social-preview.svg`
- Icons: `brand/favicon.svg`, `brand/app-icon.svg`, `brand/icon-sprite.svg`
- Rules: monochrome base; phosphor #00E053 only on verified marks and brand moments; Archivo Black reserved for marketing register. Full rules in `SCIGRAPH_BRAND_GUIDELINES.md`.

## The honesty line — quote it whole
> "Verified source ≠ scientific truth."

Never shorten to "verified" alone in coverage; the distinction is the product's thesis.
