# SciGraph — Color Exploration (Gate B candidate palettes)

**Principle inherited from monochrome-first mandate:** the identity must survive with zero color. Color is therefore reduced to **one accent with one job** — marking the verification/gate state and key brand moments. Scientific relation semantics stay achromatic (line-style grammar), satisfying "do not rely on color alone" by construction.

## Base (shared across all candidates)

| Token | Hex | Role |
|---|---|---|
| `ink` | `#0E0E0D` | Primary text, marks, borders |
| `ink-70/45/25/10` | rgba(14,14,13, .7/.45/.25/.10) | Hierarchy ramps |
| `paper` | `#FAFAF7` | Primary surface (slightly warm-white, not lab-white) |
| `well` | `#F2F2EE` | Recessed surfaces, code/evidence wells |
| `inkfield` | `#111110` | Dark surface (product dark mode, posters) |

## Candidate accents

### A — PHOSPHOR (recommended)
| Token | Hex | AA check |
|---|---|---|
| `signal` | `#00E053` | Decorative/poster only — NOT for text |
| `signal-text` | `#0A7A3B` | 5.1:1 on paper — verified labels, links, PASS chips |
| `signal-dark` | `#3DFF8A` | Dark-surface text accent (5.9:1 on inkfield) |

**Rationale:** terminal phosphor — the color of a gate that passed. It is the ONE conventional mapping worth keeping (pass=green) *precisely because it's functional, not decorative*: in SciGraph green only ever means "the checks ran and passed." Kept out of relation edges, so it can never be confused with SUPPORTS. Distinct from OpsGraph's muted tolerance-green (olive family, instrument context) — phosphor is fluorescent/terminal and semantically forbidden on instruments there.

**Risk:** green-family adjacent to OGDS — mitigated by fluorescence + usage rule (gate-state only, never decoration).

### B — CHARGE (fluorescent chartreuse)
| Token | Hex | AA check |
|---|---|---|
| `signal` | `#D9FF2E` | Poster/large-type only |
| `signal-text` | `#4F6B00` | 4.9:1 on paper |

**Rationale:** lab safety-tape / hazard-chart — maximally distinctive, zero "lab green" convention. **Risk:** reads hazard/fashion; functional variant drifts olive; weakest semantic link to verification.

### C — IODINE (staining violet)
| Token | Hex | AA check |
|---|---|---|
| `signal` | `#4B3FD9` | 6.8:1 on paper — usable for text directly |
| `signal-dark` | `#9D93FF` | 5.2:1 on inkfield |

**Rationale:** iodine tincture — the stain that makes the invisible visible (verification made literal). Most distinctive hue; single-token accessibility. **Risk:** hue family adjacent to "AI purple" — defensible only because it's flat, dark, and chemical in reference; still the highest brand-safety risk of the three.

## Applied evaluation (all candidates tested on the same surfaces)

| Surface | A Phosphor | B Charge | C Iodine |
|---|---|---|---|
| Logo/wordmark | stays mono; accent never on logo | same | same |
| Marketing hero | phosphor terminal bar + PASS chip | loud tape stripes | violet stamp blocks |
| Research Studio | accent = PASS chips, verified lozenge, gate-check marks | same positions, noisier | same positions, calmer |
| Claim graph | accent OFF (edges achromatic) | off | off |
| Reports/exports | signal-text for VERIFIED headers only | same | same |
| Dark mode | signal-dark pops on inkfield | excellent | good |
| Social/C-register | terminal poster look | poster look, fashion risk | poster look, tech-generic risk |

**Recommendation — A PHOSPHOR.** It earns its place semantically (verified gate state), it's the least likely to read decorative, and its functional variant hits AA for text. B is the most distinctive but least credible; C is credible but drifts toward the AI-purple visual neighborhood the brief rejects.

*For Gate B approval — see applied swatches in `directions/05-gate-b-identity.html`.*
