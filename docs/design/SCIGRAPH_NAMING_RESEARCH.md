# SciGraph — Naming & Trademark Research

**Phase:** 1 — Discovery
**Purpose:** Determine whether "SciGraph" is a viable commercial identity. **No trademark clearance is claimed anywhere in this document** — findings are public-record observations requiring legal review before launch.

---

## 1. Confirmed same-name collisions (same or adjacent domain)

| Entity | What it is/was | Status | Collision severity |
|---|---|---|---|
| **Springer Nature SciGraph** | Linked Open Data platform for the scholarly domain — publications, grants, patents, clinical trials as RDF triples. Launched 2017, **retired 2023**; repo `springernature/scigraph` archived | Retired product, active brand memory; SN is one of the largest scientific publishers | **High** — identical name, same domain (scientific knowledge graphs), and the owner is a potential SciGraph customer/partner |
| **Monarch Initiative `SciGraph`** (`github.com/SciGraph/SciGraph`) | Neo4j-backed OWL ontology store, 242★, Apache-2.0, still referenced by live Monarch infrastructure (`datagraph.monarchinitiative.org`) | Active in bioinformatics | **High** — identical name, adjacent domain (biomedical ontology graphs), open-source namespace collision |
| `pyscigraph` (PyPI) | Python API client for SN SciGraph, v0.6 (2021) | Published package | **Medium** — makes bare `pip install scigraph` confusing even if the name were free |
| `py-SciGraph` | Monarch's Python client for their SciGraph | Published | Medium |
| `scigraph` (PyPI name itself) | Needs availability check before publish — the CEO plan (2026-11-28) already flags this | Unverified here | Decision-blocking for packaging |

**The pattern that matters:** *both* collisions are in scientific-knowledge-graph software — not coincidental same-name products in unrelated fields. Anyone searching "SciGraph knowledge graph" today finds Springer Nature and Monarch, not us. The name's genericity ("sci" + "graph") is why three orgs chose it.

## 2. Brand architecture context

Portfolio relationship under review: **CREOVA** (org) → **Keelway** (sovereign AI platform, `kora` repo) → **OpsGraph** (operational readiness) → **SciGraph** (evidence verification). The `-Graph` suffix is a shared naming stem with OpsGraph — an asset (family coherence) and a liability (generic suffix + the above collisions).

## 3. Options (for Gate A decision, not decided here)

| Option | Trade-offs |
|---|---|
| **A. Retain "SciGraph"** with explicit qualifier ("SciGraph by CREOVA") | Zero migration cost; inherits confusion, weak distinctiveness, PyPI collision, possible SN goodwill entanglement (retired ≠ abandoned mark) |
| **B. Retain repo name, qualify product name** — e.g., a distinctive product name while `scigraph` stays the OSS engine | Common pattern (engine ≠ product); needs a new name decision anyway |
| **C. Rename to an ownable mark** before external release (the only unchecked TASKS.md item) | Highest cost now, lowest cost later — a rename gets harder after launch, packages, and citations accumulate |

Candidate-territory examples to explore *only if* rename is chosen (availability unverified): tuple/verification-rooted names (`Verigraph`, `Verity`, `Claimworks`, `Provenance`), apparatus-rooted (`Apparatus`, `Folio`, `Marginalia`), atlas-rooted. **None are cleared; no trademark claim is made.**

## 4. Recommendation for the brand workstream

Proceed with identity work on the assumption the product name may change. Design the identity so the **mark and system survive a rename** (wordmark-first identities are most robust to this). Flag to the user as a Gate A question.

*Legal caveat: trademark search must cover Nice classes 9/35/42 in US/EU/UK before any public launch; this document is research, not clearance.*
