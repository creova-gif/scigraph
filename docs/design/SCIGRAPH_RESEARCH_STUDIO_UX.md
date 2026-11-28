# Research Studio UX (S01)

The flagship screen. One composed workspace: corpus rail → claim index → graph/evidence pane → inspector. No page navigation inside the studio — panels, not pages.

## Layout

```
┌──────────────────────────────────────────────────────────────────┐
│ scigraph[I×C×O]  SG-WS-CARDIO-02 · rev 7 · manifest a41f…   [EXPORT]│  record header (mono, ink rule)
├──────────┬─────────────────┬─────────────────────────┬───────────┤
│ PIPELINE │ CLAIM INDEX     │ GRAPH / EVIDENCE        │ INSPECTOR │
│ rail     │ (table)         │ (tabs)                  │ (detail)  │
│          │                 │                         │           │
│ INGEST ✓ │ CLM-0077 ■ dec  │  graph: ■□▨▢ nodes,    │ accession │
│ EXTRACT✓ │ CLM-0103 ■ no   │  achromatic edges      │ tuple box │
│ VERIFY 60│ CLM-0117 ▢ ins  │  or evidence quote     │ stats row │
│ GRAPH ✓  │                 │                         │ gate log  │
│ SOLVE ✓  │ filters:        │ edge legend pinned      │ glyph     │
├──────────┤ dir|outcome|st  │                         │ source ↓  │
│ 150 rejected               │                         │           │
└──────────┴─────────────────┴─────────────────────────┴───────────┘
```

## Behavior rules
- **Selection = join:** selecting a claim selects it in index, graph, and inspector simultaneously — one object, three views.
- **Rejected rail:** `150 rejected` sits in the pipeline rail; opens the verify-queue drawer (S04), never a dead-end toast.
- **Empty corpus:** the graph pane renders `UNMAPPED` — a designed state, not a blank canvas.
- **Keyboard:** `/` filters index, `←→` moves selection, `v` toggles graph/evidence, `e` opens source span.
- **Stage rail is state, not marketing:** stages show real per-workspace status; a failed stage is struck through with its error code.

## Density
Mono data lives in index + inspector; Grotesk is reserved for claim direction statements (`↓ decreases`) and section labels. Phosphor appears only: (a) the ■ on verified lozenges, (b) the gate checklist pass marks.
