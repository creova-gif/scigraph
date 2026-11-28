# Advanced Workflows UX — Contradiction · Reasoning · Experiments · Benchmarks

## S06 — Contradiction Specimen
The signature screen. Two verified claims that cannot both hold, presented as a laboratory specimen.

- **Structure:** two claim cards split at a **phosphor seam** — the accent earns its use: both sides are verified, which is exactly why the conflict matters.
- **Condition matrix:** rows = experimental conditions; cells that differ get an ink frame (`dose 850 ≠ 500`), missing values read `— not reported`. The matrix's job is to surface the discriminating variable.
- **UNSAT chip:** `UNSAT{dir(A)=−1, dir(B)=0} | conditions equal except dose` — solver output verbatim, `instant`, no AI theatre.
- **Type:** `DIRECT_DIRECTION_CONFLICT` / `CONDITION_MISMATCH` / `STAT_INCOMPATIBLE` — named kinds, not red flags.
- **Outcome:** the specimen always ends with a next step — `→ discriminating condition: dose` links to DISCOVERY (a proposed experiment), never to a fabricated resolution. The product names the conflict; it does not pick a winner.

## S07 — Reasoning Inspector
The solver made legible. Three views:

- **Constraints:** every claim rendered as its predicate — `dir(metformin, 850mg → hgo) = −1`. The graph IS a constraint set.
- **UNSAT cores:** minimal inconsistent subsets listed as records — `CORE-003: {CLM-0077, CLM-0103} — resolve: dose`.
- **Regime bands:** compatible condition-sets drawn as dashed boundary bands; claims sit inside their regime. `COMPATIBLE` ≠ `AGREE` — regimes are about experimental conditions, not verdicts.
- Tone: solver is presented as an instrument (`instant`, deterministic, explainable). Never "thinking…", never confidence spinners.

## S08 — Experiment Detail (Discovery)
- **Card:** hypothesis, discriminating condition, proposed n, falsification criteria, assumptions, limitations.
- **Banner:** `PROPOSED — EXPERT REVIEW REQUIRED`, dashed lozenge ▢ throughout. Can never be exported as a result — export embeds the proposal stamp.
- **Lineage:** originating CONTRA + supporting claims attached — the proposal always carries its reason for existing.
- **Honesty guardrails:** proposed n is labeled `proposed — not power calc`; assumptions list is mandatory; falsification criterion is a concrete observation, not a vibe.
- **Review:** `REVIEWED [initials, date]` / `REJECTED-PROPOSAL` — human judgment is the gate, recorded on the record.

## S09 — Benchmark Dashboard
- **Header metrics:** precision / recall / F1, decoy rejection, latency — every figure suffixed `on benchmark corpus (30 papers, 5 layouts)`.
- **Corpus explorer:** the benchmark papers are browsable and re-runnable (`scigraph benchmark`) — the numbers invite reproduction, not trust.
- **Failure cases:** a first-class table — extractions that failed and why. A benchmark that hides its failures is marketing, not measurement.
- **No global claims:** copy never says "accurate" without the corpus qualifier; the honesty line rides the footer.
- **Provenance:** benchmark run gets its own accession `BENCH-####` + manifest sha256 — evaluation is a record like everything else.
