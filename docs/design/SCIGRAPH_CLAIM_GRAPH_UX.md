# Claim Graph UX (S05)

The graph is an instrument, not an illustration — achromatic, legend-pinned, every element addressable.

## Visual grammar (locked, from the graphic-language doc)
- **Nodes:** ■ verified · □ candidate · ▨ contested · ▢ insufficient — shape+fill carries state; phosphor only inside verified squares (and never as node tint).
- **Edges (all ink):** `—` SUPPORTS · `∥` REPLICATES · `╳` CONTRADICTS · `┄` QUALIFIES — stroked/dashed/chained, never colored. An edge is a relation claim with its own accession.
- **Legend:** pinned bottom-left, always visible. Never trust color-only reading — there is no color to trust.
- **Claim glyphs:** each node carries its sha256-minted 3×3 glyph as a corner stamp — the same claim renders identically in graph, table, and export.

## Layout & interaction
- **Group by outcome** (default): bands = outcome clusters; within a band, claims group by intervention. Gaps between clusters render as `UNMAPPED` territory with dashed bounds.
- **Select → specimen:** clicking a `╳` edge opens the contradiction specimen (S06); clicking a node opens the inspector — the graph is an index, never a silo.
- **Regime overlay:** toggle `REGIME` → compatible condition sets draw dashed boundaries; claims on the boundary get cross-strokes.
- **Filter rail:** `direction · outcome · intervention · state` — mono tokens; active filters ink-solid, inactive hairline.
- **Minimap:** dense graphs get a 128px corner minimap in the same achromatic grammar.

## Degenerate states
- `< 3 claims` → renders as an accession list with the note `GRAPH INSUFFICIENT — n<3`, not a sparse sad canvas.
- `0 contradictions` → shows `0 UNSAT cores — corpus consistent (or small)` — the "or small" qualifier is mandatory honesty.

## Export
`[EXPORT]` offers GraphML / DOT / Mermaid / PNG — PNG embeds the legend and manifest sha in the frame, so an exported graph still carries its receipt.
