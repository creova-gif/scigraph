# SciGraph — Enterprise Procurement FAQ (design-honest edition)

Answers a security/procurement reviewer actually gets — written to the same honesty bar as the product: every claim qualified, nothing asserted that isn't verifiable.

## Deployment & data
**Where does our corpus live?**
Local-first. Ingest happens on your machine or your infrastructure; papers never leave the workspace boundary. There is no SciGraph cloud holding your documents — the CLI runs where you point it.

**What leaves the machine?**
Nothing by default. DOI resolution is the only outbound call (metadata lookup, logged in the manifest). Air-gapped operation works with DOI resolution disabled — claims then verify against span evidence alone and are marked `doi_unresolved`, not silently degraded.

**SSO / multi-user?**
Workspaces are the isolation unit today. Team surfaces (shared verify queue, review stamps) record `REVIEWED [initials · date]` per object — the audit unit is the record, not the session.

## Auditability
**What exactly can we audit?**
Everything. Every object carries an accession (`CLM-####`, `PPR-####`, `CONTRA-####`, `BENCH-####`), a span address, and a manifest sha256. `scigraph report` and `--format sarif` export audit-ready artifacts. The reject drawer is retained by design — auditors see what was refused and why.

**Reproducibility?**
`scigraph benchmark --corpus bench-####` re-runs the published benchmark against the included corpus + manifest. Repro-bundles export corpus + manifest + outputs as one hashed artifact.

## Security posture
**Dependencies/supply chain?**
Python 3.12+, Pydantic v2, no heavyweight ML stack — extraction is deterministic parsing + constraint solving, not a black-box model. Fewer moving parts to vet.

**Is there an LLM in the loop?**
No probabilistic model produces claims. The extraction engine is deterministic; the "AI" surface is pattern extraction + a solver. That means claims are reproducible — run it twice, get the same receipts.

## Honest limitations (we publish these)
- Scanned PDFs without OCR layers are `SOURCE-MISSING` — catalog entries, never evidence.
- Figure-caption-bound results are out of span scope today (documented failure case, BENCH-19/27).
- `VERIFIED` means verbatim source-confirmation — not study quality, not truth. That distinction is a feature, printed on the product.

## Contracts we can sign
- Local processing, no corpus egress (architecture, not policy).
- Deterministic outputs, hash-stamped.
- Retained rejections — audit trail includes negatives.
