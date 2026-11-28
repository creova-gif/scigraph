# SciGraph — Screen Inventory

Priority: P0 = core product, P1 = advanced, P2 = supporting. Every screen shows the record header strip (SG-# · workspace · revision) — provenance is chrome, not content.

## P0 — core

| # | Screen | Purpose | Key components |
|---|--------|---------|----------------|
| S01 | **Research Studio** | Flagship workspace: corpus → claims → graph in one composed view | accession chips, stage bar, claim card, glyph, edge legend, unmapped |
| S02 | **Paper Library** | Ingested corpus, layout profiles, DOI status | table, stage badge, manifest sha256 |
| S03 | **Evidence Inspector** | Claim detail + verbatim source span side-by-side | claim card, source reader, address chip, marker highlights |
| S04 | **Verify Queue** | Candidates, admissions, rejected-with-reason | gate checklist, verdict, reject drawer |
| S05 | **Claim Graph** | Interactive achromatic graph, ■□▨▢ states | node cards, edge legend, claim glyph minimap |

## P1 — advanced

| # | Screen | Purpose | Key components |
|---|--------|---------|----------------|
| S06 | **Contradiction Specimen** | Paired claim cards + condition matrix + UNSAT | specimen, phosphor seam, matrix, UNSAT chip |
| S07 | **Reasoning Inspector** | Solver constraints, UNSAT cores, regime bands | constraint list, UNSAT chip, regime view |
| S08 | **Experiment Detail** | Proposed experiment + falsification criteria | experiment card, proposal banner, regime band |
| S09 | **Benchmark Dashboard** | Metrics + corpus explorer + failure cases | metric header, table, honesty footer |
| S10 | **Research Gaps** | UNMAPPED regions, missing conditions | unmapped cell, condition matrix gaps |

## P2 — supporting

| # | Screen | Purpose | Key components |
|---|--------|---------|----------------|
| S11 | **Outputs / Reports** | Export center; rendered report template | export drawer, report template |
| S12 | **Workspace settings** | Isolation, import manifest, sha256 stamps | manifest block, hash chip |
| S13 | **Marketing home** | Brand surface — C-register allowed | Archivo headline, phosphor, glyph motion |
| S14 | **Developer/CLI docs** | Command surface, same AXIOM at terminal scale | mono blocks, accession stamps |

## Screen→journey map
- J1 → S02 (+ S04) · J2 → S03, S05 · J3 → S06, S07 · J4 → S08 · J5 → S09 · J6 → S11
