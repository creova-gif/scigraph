# SciGraph — Commercial Strategy (design-facing)

## Positioning
SciGraph sells **auditability**, not intelligence. The market is flooded with "AI reads papers" tools; none show their work. The brand bet: the buyer who has been burned by an unverifiable AI summary is the buyer — systematic reviewers, R&D diligence teams, regulatory writers, lab PIs who must defend a literature claim in a room.

## Moat (visual + technical, same thing)
- **The receipt**: every claim carries accession + span address + DOI + manifest hash. Competitors can copy features; they can't copy receipts they don't generate.
- **The reject drawer**: retention of failures is a designed asset. Nobody else shows 150 rejections on purpose.
- **The specimen**: contradiction-as-first-class-object. Naming UNSAT cores is a capability, not a bug fix.

## Tier logic (design implications)
| Tier | Surface | Design note |
|------|---------|-------------|
| Open / CLI | full engine, local | The CLI IS the demo — banner, honesty line, receipts |
| Team | workspaces + shared verify queue + report export | collaborative stamps: `REVIEWED [initials]` |
| Org / audit | manifests, reproducibility bundles, SARIF | the receipt is the product they pay for |

## Funnel (honest by construction)
1. CLI open-source → receipts visible in terminal
2. `scigraph report` → artifact that sells itself in a review meeting
3. Studio → the specimen sells the upgrade

## Anti-patterns (banned commercially, not just visually)
- No "accuracy %" without corpus qualifier — ever, in any deck.
- No cherry-picked demos: marketing uses the same benchmark corpus users can re-run.
- No hiding pricing behind sales calls for the open tier — trust is the product.

## Naming risk
`SciGraph` collides with Springer Nature's retired platform + `pyscigraph` on PyPI (documented in `SCIGRAPH_NAMING_RESEARCH.md`; user chose to keep the name at Gate B). Commercially: the collision is manageable as long as we (a) never claim affiliation, (b) keep `scigraph[accession]` styling distinct, (c) monitor the PyPI name. AXIOM was designed rename-survivable: the system (accessions, glyphs, seams, honesty line) carries the brand, not the string.
