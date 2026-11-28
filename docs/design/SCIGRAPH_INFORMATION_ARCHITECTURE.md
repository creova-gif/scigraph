# SciGraph — Information Architecture

Grounded in actual capabilities (`models.py`, `cli.py`, `server`, `explorer.py`). Sections marked **[future]** have no backend today — they are IA reservations, never presented as live features.

## Navigation model

Top-level = the pipeline, not generic app chrome. Five domains matching the real data flow — each is a verb-stage from the grammar strip:

```
RESEARCH ── EVIDENCE ── REASONING ── DISCOVERY ── EVALUATION
```

### RESEARCH (workspaces & corpus)
- **Workspaces** — `Workspace` isolation, accession `SG-WS-<name>`
- **Library** — papers (PPR-####), ingest status, layout profile, DOI, span count
- **Import** — PDF upload / directory ingest; stages `ingest → extract → verify`
- **Collections** — user-defined paper groups [future: thin wrapper over workspace filters]

### EVIDENCE (claims & verification)
- **Claims** — the claim explorer: accession, tuple, direction, stats, state, glyph
- **Verify queue** — candidates + rejected (retained with reasons); gate-checklist per item
- **Sources** — extracted text per paper; span addresses; **source-available vs. source-missing**
- **Rejected evidence** — first-class view, never hidden [the honesty moat]

### REASONING (graph & solver)
- **Claim graph** — nodes ■□▨▢, achromatic relation edges, edge-legend always on
- **Contradictions** — CONTRA-#### list; specimen view per pair
- **Constraints** — solver inspection: direction constraints, condition predicates, UNSAT cores
- **Regime analysis** — experimental-condition comparison; compatible/incompatible sets

### DISCOVERY (proposals)
- **Research gaps** — UNMAPPED regions: missing conditions, singleton claims
- **Experiments** — EXP-#### proposed experiments; discriminating condition; falsification criteria; `PROPOSED — expert review required`

### EVALUATION (benchmarks)
- **Benchmarks** — versioned corpora, precision/recall/F1, decoy-rejection, latency
- **Corpus explorer** — the benchmark papers themselves (verifiable, not marketing claims)
- **Provenance** — SHA-256 manifests, export receipts

### OUTPUTS (cross-cutting rail, not a domain)
- Reports (HTML/MD/JSON), GraphML/DOT/Mermaid exports, SARIF, reproducibility bundles

## IA rules

- **Accession-first addressing:** every object addressable as `/ws/<ws>/<type>/<accession>` — CLI and UI share the ID space.
- **Rejected = navigable:** the rejected queue is a top-level evidence view, not a log.
- **Graph ↔ table ↔ source parity:** any claim reachable from graph, list, or paper — three paths to one object.
- **Nothing simulated near verified:** proposals and gaps live only under DISCOVERY, dashed-lozenge treatment throughout.
- **Flat over nested:** max 2 levels under each domain; the studio screen composes panels instead of deep pages.

## URL/route sketch
```
/ws/{ws}                    research overview
/ws/{ws}/library            paper library
/ws/{ws}/import             ingest
/ws/{ws}/claims             claim explorer
/ws/{ws}/claims/{CLM-n}     claim detail
/ws/{ws}/verify             verify queue (+ rejected)
/ws/{ws}/sources/{PPR-n}    extracted source reader
/ws/{ws}/graph              claim graph
/ws/{ws}/contradictions     list → /{CONTRA-n} specimen
/ws/{ws}/reasoning          constraints & UNSAT cores
/ws/{ws}/regimes            regime analysis
/ws/{ws}/discovery          gaps + experiments → /{EXP-n}
/ws/{ws}/evaluation         benchmarks → corpus explorer
/ws/{ws}/outputs            reports + exports
```
