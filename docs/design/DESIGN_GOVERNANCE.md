# AXIOM — Design Governance

Mirrors the OpsGraph model: tokens, registry, manifest, change policy, accessibility standard — with SciGraph's own epistemic layer on top.

## Canonical files

| File | Role | Protection |
|------|------|-----------|
| `SCIGRAPH_DESIGN_TOKENS.json` | token source of truth (v1.0, Gate-B locked) | PROTECTED |
| `SCIGRAPH_COMPONENT_REGISTRY.md` | component vocabulary + states | PROTECTED |
| `SCIGRAPH_EPISTEMIC_TRANSPARENCY.md` | the honesty constitution | PROTECTED — highest authority |
| `SCIGRAPH_ACCESSIBILITY.md` | WCAG 2.2 AA standard | PROTECTED |
| `SCIGRAPH_BRAND_GUIDELINES.md` | identity rules | PROTECTED |
| `SCIGRAPH_DESIGN_SYSTEM.md` | system architecture | protected sections |
| `docs/design/DESIGN_MANIFEST.json` | artboard ↔ implementation map | PROTECTED |
| `brand/*.svg` | brand assets | PROTECTED |

## Change policy

- **PROTECTED files**: material changes require explicit user approval + an ADR in `docs/adr/` + registry/manifest bump. Cosmetic fixes (typos) are free.
- **New components/states**: ship labeled `PROPOSED` in the registry; promote to `STABLE` after one shipped surface uses it and it survives a design QA pass.
- **Token changes**: never rename a token that has shipped; deprecate-and-alias. New values must justify against the epistemic ladder — a new color needs an epistemic reason, not a taste reason.
- **The phosphor rule is non-negotiable**: signal = verification-pass + brand moments. Any new use is a material protected change by definition.

## Design QA gate (per surface)
1. Token check — no literal values where a token exists.
2. Rung check — every datum on the correct epistemic rung, qualifier attached.
3. Receipt check — accession + provenance present.
4. A11y check — contrast table, non-color encoding, focus, reduced-motion.
5. Honesty-line check — surface can produce a citation → line ships.
6. Registry check — components match registry names; unregistered = `PROPOSED`.

## Versioning
AXIOM tracks semver against `SCIGRAPH_DESIGN_TOKENS.json["meta"].version`. Breaking = token removal, rung redefinition, mark geometry change. Currently **v1.0** (post-Gate-B).
