# SciGraph — Scientific Semantic System

Six independent semantic layers. **No layer may borrow another layer's encoding** — the signal accent (phosphor) lives exclusively in layer 3 (verification state); relation edges stay achromatic. Every meaning has a non-color channel.

## Layer 1 — Brand expression
Phosphor signal (`#00E053` decorative / `#0A7A3B` text). Marketing headers, terminal strips, the minted accent in C-register. Never in product chrome beyond layer-3 duties.

## Layer 2 — Operational state (app UI)
| State | Encoding |
|---|---|
| Focus/selected | 2px ink outline + `>` mono marker |
| Hover | `well` background, 1px border strengthen |
| Loading/working | static `[WORKING]` tag + stage text (no spinners) |
| Error (system) | `!` mono tag + ink-solid banner, never red-by-default |
| Disabled | ink-45 text, no pointer |
| Stale results | `STALE · re-run required` tag + dashed container |

## Layer 3 — Source verification (the accent's job)
| State | Encoding |
|---|---|
| Verified / source matched | `■` filled lozenge + `VERIFIED` tag + **signal accent permitted** (chip fill or text) |
| Verification failed | `□` + `REJECTED[reason]` tag + hatch-strike on the span chip |
| Source unavailable | `□` dashed + `SOURCE-MISSING` tag |
| Insufficient evidence | `▢` dashed lozenge + `INSUFFICIENT` tag |

Accent = *the checks ran and passed* — nothing else earns it.

## Layer 4 — Scientific relationships (achromatic)
| Relation | Edge/line | Node treatment | Text tag |
|---|---|---|---|
| SUPPORTS | solid 1.5px | none | `SUPPORTS` |
| REPLICATES | parallel double | none | `REPLICATES` |
| CONTRADICTS | solid + cross-cut | both nodes hatch-filled | `CONTRADICTS` |
| QUALIFIES | dashed | none | `QUALIFIES` |
| Unclassified | dotted light | outline | `UNCLASSIFIED` |

Labels always printed on hover/selection — never rely on the visual alone.

## Layer 5 — Uncertainty & epistemic status
| Status | Encoding |
|---|---|
| Candidate claim | outline node + `CANDIDATE` tag, sits in verify queue not the graph |
| Rejected evidence | retained row, hatched, `REJECTED[typed_reason]` — never deleted from view |
| Inferred relationship | `∴` prefix tag + dashed adjacency, distinct from extracted edges |
| Symbolic contradiction | `UNSAT{…}` chip + `!` — solver output, `instant` appearance |
| Interpretation (human-authored) | editorial voice + `INTERPRETATION` tag — visually warmer section |
| Missing data | `—` em-dash + `not reported`, never `null`/blank |

## Layer 6 — Experiment review status
| Status | Encoding |
|---|---|
| Proposed | `EXP-####` + dashed lozenge + banner `PROPOSED — expert review required` |
| Human-reviewed | solid lozenge + `REVIEWED [initials, date]` |
| Rejected proposal | hatch-strike + `REJECTED-PROPOSAL` — retained like rejected evidence |
| Executed (imported result) | `◆` + `RESULT-IMPORTED` tag — data, not endorsement |

## Contradiction kinds (mapped from `ContradictionKind`)
| Kind | Tag | Layout |
|---|---|---|
| `direct_direction_conflict` | `DIR-CONFLICT` | specimen pair, direction arrows ↑↓ |
| `null_vs_significant_conflict` | `NULL-CONFLICT` | specimen pair, stat rows emphasized |
| `condition_dependent_divergence` | `COND-DIVERGENCE` | condition-difference matrix |

## The honesty clause (required text on every verification surface)
> **Verified source ≠ scientific truth.** Verification confirms the quotation, DOI, and statistics exist verbatim in the source. It does not assess study quality, replication, or correctness.

Renders as a `mono-tag` caption under every verification panel, claim detail, and exported report header — no exceptions.
