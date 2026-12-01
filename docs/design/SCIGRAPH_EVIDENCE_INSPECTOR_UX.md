# Evidence Inspector UX (S03) + Verify Queue (S04)

The trust engine of the product. Two claims about the world: a verified claim and its verbatim source, locked to each other.

## Inspector — split view

```
┌─ CLAIM (extracted) ─────────────┬─ SOURCE (verbatim) ─────────────┐
│ CLM-0077 · PPR-014  ■ VERIFIED  │ PPR-014 · RESULTS 2847:3012      │
│ ┌ tuple box ────────────────┐   │ "…Metformin treatment was        │
│ │ intervention: metformin   │   │  associated with a ▓22% reduction│
│ │ condition:    850 mg/day  │   │  (n=▓48, p<▓0.01)…"             │
│ │ outcome: hepatic gluc out │   │                                 │
│ │ direction:   decreases    │   │ DOI 10.1016/j.metabol.2019…      │
│ └───────────────────────────┘   │ layout: two-col · span 165 chars │
│ p<0.01 · n=48 · −22%            │                                 │
│ [gate checklist · 4 PASS]       │ ⇄ matched tokens highlighted     │
└─────────────────────────────────┴─────────────────────────────────┘
```

- **Marker highlights:** each extracted value has a matching highlight in the source span. Hover a stat → its marker flashes in the quote. The link is the product.
- **Address chips:** `[RESULTS 2847:3012]` is copyable — the citation IS the address.
- **Layout disclosure:** `two-col, span 165 chars` — honest about extraction medium.

## Verify queue (S04)
- Three states, three columns: `CANDIDATE □` → gate-check → `ADMITTED ■` or `REJECTED[reason]` (hatched, retained).
- Each row expandable to its gate checklist: `[PASS] doi … [FAIL] n "4,800" ∉ source`.
- **Rejections are records**, not deletions: `REJECTED[stat_mismatch] — retained 2025-…` with the failing evidence attached.
- Bulk admit is forbidden — each admission is one explicit gate pass (mirrors the engine).

## States & honesty
- `INSUFFICIENT` claims show what's missing (`— not reported`), never interpolated.
- Source-missing → the entire right pane shows `SOURCE-MISSING` unmapped treatment; the claim can never be verified green.
- The honesty line rides the footer: **"Verified source ≠ scientific truth."**
