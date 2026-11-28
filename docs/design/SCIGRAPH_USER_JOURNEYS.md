# SciGraph — User Journeys

## J1 — Ingest a corpus and verify what survived
1. Workspace `SG-WS-CARDIO-02` → **Import** → drop PDFs / point at directory.
2. Stage bar commits per paper: `ingest → extract → verify` — failures strike through, never silently skip.
3. Verify queue: admitted claims (■) vs. rejected candidates (hatched, `REJECTED[reason]`) — user opens a rejection, sees the failed check row and the source span it failed on.
4. Receipt: manifest sha256 stamps into the record header.

*Done when:* user can name every claim's verification state and every rejection's reason.

## J2 — Follow a claim to its source (the core loop)
1. Claim explorer → filter `direction:decreases · outcome:hepatic` → `CLM-0077`.
2. Claim detail: tuple-box, stat row, glyph, accession — evidence-quote shows verbatim span with matched tokens highlighted + `[RESULTS 2847:3012]` + DOI.
3. One step deeper: source reader opens `PPR-014` at the Results block — extracted text, never a fabricated page render.
4. Graph view: the same claim in context — `CONTRADICTS ╳` edge to `CLM-0103`.

*Done when:* user inspected the source behind a claim without trusting the summary.

## J3 — Investigate a contradiction
1. Reasoning → Contradictions: `CONTRA-0027 · DIRECT_DIRECTION_CONFLICT`.
2. Specimen view: two claim-cards split at the phosphor seam; stat rows compared; condition matrix frames the differing cells — dose `850 ≠ 500`.
3. UNSAT chip expands: `dir(A)=−1 ≠ dir(B)=0`, `conditions equal except dose` — solver output, `instant`, no "AI thinking" theatre.
4. Solver suggests discriminating condition → links to `EXP-0008` under DISCOVERY.

*Done when:* user can state why the two findings disagree and what would settle it.

## J4 — Evaluate a proposed experiment
1. DISCOVERY → `EXP-0008`: hypothesis, discriminating condition (dose-ranging), proposed n, falsification criteria, assumptions, limitations.
2. Banner: `PROPOSED — expert review required` — user cannot export it as a result.
3. Related claims + the originating contradiction attached; regime band shows compatible/incompatible condition sets.
4. Reviewer stamps `REVIEWED [initials, date]` or `REJECTED-PROPOSAL` — recorded, retained.

*Done when:* proposal enters human review with its provenance intact.

## J5 — Trust check: the benchmark
1. EVALUATION → Benchmarks: corpus definition (30 papers, 5 layouts), precision/recall/F1, decoy rejection 150/150, latency — every row suffixed `on benchmark corpus`.
2. Corpus explorer opens the benchmark papers themselves — user can re-run `scigraph benchmark` and compare.
3. Failure cases listed alongside metrics — not just the wins.

*Done when:* user believes the numbers because they can reproduce them.

## J6 — Export an auditable artifact
1. Any surface → `[EXPORT]` → report (HTML/MD/JSON), graph export (GraphML/DOT/Mermaid), SARIF, or reproducibility bundle.
2. Report header carries `SG-####`, workspace, revision, sha256, honesty line.
3. The exported artifact looks like the product — same AXIOM, same accession stamps.

*Done when:* the artifact survives review outside the app — every claim still carries its receipt.
