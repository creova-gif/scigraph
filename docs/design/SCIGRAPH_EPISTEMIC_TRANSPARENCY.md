# SciGraph — Epistemic Transparency Standard

The design system's constitutional layer. If AXIOM is the skin, this is the conscience: the visual rules that prevent the product from ever overstating its own evidence.

## The epistemic ladder (every datum lives on exactly one rung)

| Rung | State | Visual | Copy rule |
|------|-------|--------|-----------|
| 5 | VERIFIED — source confirmed verbatim | ■ + signal | may assert "verified source" |
| 4 | CANDIDATE — extracted, not yet gated | □ hollow | may describe, never assert |
| 3 | CONTESTED — in an unresolved UNSAT | ▨ hatched | must name the conflict |
| 2 | INSUFFICIENT — data missing | ▢ dashed | must show `— not reported` |
| 1 | REJECTED — gate failed | hatched + reason | must show the reason, retained |
| P | PROPOSED — human/design | dashed + `PROPOSED` | must carry review-required banner |

## Binding rules

1. **No rung-skipping.** A candidate may never render with verified chrome. A proposal may never render as a result. The visual system *is* the epistemics — a mismatched treatment is a bug, not a style.
2. **Missing is a state, not an error.** `— not reported`, `SOURCE-MISSING`, `UNMAPPED` are designed cells with real borders — absence gets the same craft as presence.
3. **The qualifier rides the metric.** Any number that depends on a corpus, sample, or method carries its qualifier inline (`on benchmark corpus`, `n=48`, `proposed — not power calc`). A metric without its qualifier is a violation.
4. **Receipts are mandatory furniture.** Every persistent object: accession + revision + manifest hash where applicable. Export inherits the receipt — an exported artifact that can't be traced back is a defect.
5. **Solver output verbatim.** UNSAT cores, gate checks, constraint lists render the solver's words in mono — no editorializing layer between engine and user.
6. **No fake determinism.** Nothing renders "thinking…" for operations that are instant; nothing renders progress bars for work that is discrete. Stage names only.
7. **Rejection is retention.** Rejected/failed objects keep full chrome — border, accession, reason — downgraded only by hatch, never by visibility.
8. **The honesty line ships.** `Verified source ≠ scientific truth` rides: claim detail, report footer, marketing honesty block, benchmark footer. If a surface can produce a citation, it carries the line.

## What this forbids (explicit)
- Confidence percentages on verification (it's binary: passed the gate or not — with a reason).
- "AI confidence" anywhere (there is no probabilistic layer to express).
- Smoothing contradictions into "consensus" (the specimen exists precisely to refuse this).
- Rendering extracted text as a facsimile of the paper (the address is the span, not a fake page).
