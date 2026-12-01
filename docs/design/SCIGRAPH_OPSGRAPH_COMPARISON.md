# SciGraph ↔ OpsGraph — Design Comparison Study

**Phase:** 1 — Discovery
**Purpose:** Define what "family resemblance" means concretely — shared discipline, distinct identities. Per the brief: related products, not visual duplicates.

---

## 1. What OpsGraph's CALIBRATION actually is

OGDS v1.0 (`~/opsgraph/DESIGN.md`, `docs/design/tokens.json`) is a complete, governed system:

- **Metaphor:** measuring instrument — OpsGraph measures an organization against a required-state spec. Gauges, tolerances, specimens, certificates.
- **Ground:** warm paper `#F7F5F0`, ink `#1B1A17`; surfaces `#FFFFFF`, sunk `#ECE8DF`.
- **Semantic hue contract (all hue in the system):** spec blue `#1F3FA0` = required/canonical · drift orange `#E8490F` = out-of-tolerance · pass green `#1B7F4E` = in-spec · reject `#C73E1D` = hard failure only.
- **Type:** Cabinet Grotesk (display) / Instrument Sans (body) / JetBrains Mono (data).
- **Signature component:** drawn bracketed mono tags — `[IN TOLERANCE]`, `[DRIFT +12]`, `[SIMULATION]` (dashed, never animates — stillness = not real).
- **Geometry:** 0–2px radius, hairlines only, no card-in-card, asymmetric field-sheet layout, certificate document headers.
- **Motion:** mechanical detents (90ms steps / 200ms settle / 320ms sweep); simulated output never animates.
- **Governance:** three-layer `tokens.json`, `DESIGN_MANIFEST.json` (Paper artboard → implementation), `COMPONENT_REGISTRY.md`, `DESIGN_CHANGE_POLICY.md` (protected files), `ACCESSIBILITY_STANDARD.md` (WCAG 2.2 AA).
- **First-impression target:** *relief* — chaos recognized and measured.
- **Banned list:** purple, gradients, glow, dark mode, pills, serif, italics, donut charts, kickers, decorative blobs, centered heroes.

## 2. What SciGraph actually is (metaphor space available)

SciGraph doesn't *measure* — it **verifies and connects**. Its native objects are claims, evidence spans, character offsets, DOIs, contradictions, constraints, regimes, experiments. Its moat is a **deterministic verbatim gate** — every graph member carries an auditable receipt.

Metaphor candidates native to SciGraph (never OpsGraph's instrument/certificate):

- **Bibliographic apparatus** — folios, shelfmarks, citation chains, cross-references, indices. Every claim has an *address*.
- **Evidence forensics** — receipts, typed failure taxonomies, chain of custody.
- **Cartography** — the claim graph as surveyed territory; contradictions as contested boundaries.
- **The tuple** — `I × C × O` as generative structural mark.
- **The apparatus criticus** — marginalia, apparatus, variant readings (a scholarly layer OpsGraph can't claim — it bans serifs and italics on purpose).

**Do not borrow:** calibration/instrument metaphors, gauge/dial, certificate layout, `[TAG]` bracket system as the primary label device (a bracketed tag is fine as a generic tag; the *drawn-bracket tag as signature* belongs to OGDS), the warm-paper + spec-blue/drift-orange/pass-green hue contract, "relief" as the emotional target.

## 3. Shared design foundations (the family resemblance layer)

What both products should share — the *discipline*, not the palette:

| Foundation | OpsGraph today | SciGraph adoption |
|---|---|---|
| Token architecture | 3-layer JSON (primitive → semantic → component) | Same architecture, separate token set |
| Honesty semantics | `[SIMULATION]` never animates; dashed = not real | Same law: **unverified/proposed ≠ verified/real**; proposals and simulations are visually and temporally still |
| Semantic-color restraint | 3–4 hues, strict contract, non-color cue always paired | Same restraint; different encodings + dual redundancy (line style + label + shape, color only as reinforcement) |
| Geometry | 0–2px radius, hairlines, no card-in-card | Same hardness — scientific software shouldn't be soft. Adopt |
| Density philosophy | Dense data rows, generous sections | Same: dense evidence, generous composition |
| Document headers | `CERT OG-001 · REV B` mono strip | Parallel device: a **record header** per artifact (`SG · WORKSPACE · CLAIM GRAPH · REV`) — same family grammar, different noun |
| Typography roles | display / body / data-mono, three jobs | Same 3-role discipline; **different families** (never Cabinet Grotesk as primary — that's OpsGraph's face) |
| Motion law | Mechanical, diegetic, brief; stillness = not real | Same law; different move vocabulary (verify = a cut/stamp of proof; resolve = constraint satisfaction settling) |
| Governance | tokens.json + manifest + registry + change policy + a11y standard | Mirror the entire `docs/design/` governance layer — same file set, SciGraph contents |
| A11y | WCAG 2.2 AA outranks pixel fidelity | Identical rule |
| Voice | "Measure, don't warn. State, don't sell. Honest marks." | Shared honesty law; SciGraph's register is *evidence* not *readiness* — "Cite, don't claim. Verify, don't vouch." |

## 4. Differentiation matrix

| Dimension | OpsGraph | SciGraph (proposed space) |
|---|---|---|
| Verb | measures | verifies, connects, falsifies |
| Emotional target | relief | **conviction** — you can check the source |
| Metaphor | calibration instrument | evidence apparatus / atlas / tuple system (decided at Gate A) |
| Ground | warm paper, light only | open per direction (incl. sanctioned dark for product) |
| Signature mark | needle settling into tolerance band | TBD — tuple mark, evidence receipt, or boundary symbol |
| Semantic hues | spec blue / drift orange / pass green / reject red | TBD per direction — must not reuse the contract's hues as its own identity |
| Hero object | observed→required specimen transformation | **verbatim verification** — claim → source span, or contradiction pair |
| Icon for "wrong" | ◆ flag diamond | TBD — distinct device |
| Primary audience feel | ops/eng leadership | researchers, R&D scientists, evidence-synthesis professionals |
| Landscape | compliance/ops SaaS (Vanta, Drata) | scientific intelligence (Elicit, Consensus, Scite, scite…) |

## 5. Coexistence study (side-by-side rules)

- A customer seeing both should read them as **siblings from the same engineering culture**: same tag grammar, hairlines, record headers, honesty semantics, density discipline, governance rigor.
- They should never be confused: no shared primary hue as identity, no shared metaphor, no shared display face, different ground temperature, different hero object.
- Where they meet (exports, shared docs, portfolio pages): OpsGraph *certifies operational readiness*; SciGraph *verifies scientific claims*. One measures organizations, the other audits evidence.

*Status: foundation contract established. Direction exploration may propose within the SciGraph column; the OpsGraph column is read-only.*
