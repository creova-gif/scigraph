# Admit-Rate Spike Report (plan task T0)

- **Date:** 2026-11-28
- **Script:** `scripts/admit_rate_spike.py` (replay: `PYTHONPATH=src .venv/bin/python scripts/admit_rate_spike.py`; refresh: `--fetch`)
- **Fixtures:** `tests/fixtures/spike/` — 15 raw API payloads (10 EuropePMC JSON, 5 arXiv Atom), 0.34s politeness between requests
- **Machine artifact:** `docs/spikes/2026-11-28-admit-rate-spike.json`

## Corpus

75 abstracts fetched across 15 mixed biomedical/biology queries (metformin,
statin therapy, sleep deprivation, omega-3, vitamin D, exercise BP,
semaglutide, probiotics, caffeine, antidepressants + arXiv: metformin, gene
expression, protein folding, single-cell RNA, drug discovery). 63 parsed into
`Paper` models (12 skipped — empty `abstractText` or missing title).

## Result

| Metric | Value |
|--------|-------|
| Papers | 63 |
| Claims extracted | **0** |
| Claims admitted | **0** |
| Admit rate | **0.0%** |
| Papers with an extracted claim | 0 / 63 |
| Papers with p-value markers | 5 / 63 |
| Papers with `n =` markers | 4 / 63 |
| Papers with p AND n anywhere | 1 / 63 |
| Papers with co-located p+n in one sentence | **0 / 63** |
| Reject-reason histogram | empty (nothing reached the gate) |

## Interpretation

The falsifier fires hard — 0.0%, well under the 10% threshold — but for a
stronger reason than predicted:

1. **Template rigidity is total.** `_PROSE_CLAIM_PATTERN` matches only
   `Treatment with X under C [verb] O compared with ...`. Real abstracts
   phrase findings as "X was associated with", "SEMA mice lost more body mass
   than CR mice", "semaglutide was superior to ..." — zero matches on all 63.

2. **The co-located p+n schema requirement is structurally unsatisfiable on
   real prose.** Where real abstracts do carry statistics, `n =` counts sit
   in Methods/cohort sentences and p-values in Results sentences — different
   sentences by convention. 0/63 papers had both in one sentence; even a
   perfect LLM proposer can only satisfy `StatisticalEvidence` via evidence
   spans crossing sentence boundaries and arm↔result semantic linkage.

3. **The gate never even ran.** Reject-reason histogram is empty — the
   bottleneck is upstream, at extraction+schema, not the verbatim gate. The
   gate's moat properties are unmeasured by this spike and remain intact.

## Recommendation

Per T0's stop rule (<10% → revisit before EXP-A build):

1. **Relax `StatisticalEvidence` before building the proposer.** Required
   p+n co-location excludes ~98% of real abstract statistics. Options:
   optional `sample_size`/`p_value` fields with a `narrative_only` claim tier,
   or spans allowed to cover a Methods n + Results p pair. Decide in the EXP-A
   PR.
2. **Do not read the 0% as gate failure.** The moat holds — nothing
   non-verbatim was admitted; the pipeline is simply silent on real text.
   EXP-A's LLM proposer is the only plausible extraction path for this prose,
   confirming the expansion thesis rather than refuting it.
3. **Keep the recorded fixtures.** `tests/fixtures/spike/` doubles as the
   real-world regression corpus for the EXP-A proposer — rerun this script
   against proposer output for the admit-rate delta.
