# SciGraph — Competitive & Visual Landscape Research

**Phase:** 1 — Discovery
**Purpose:** Position the product against what researchers actually use, and map the visual conventions SciGraph must avoid converging on.

---

## 1. Direct scientific-evidence competitors

| Product | What it does | Positioning | Visual identity | Gap SciGraph occupies |
|---|---|---|---|---|
| **Elicit** | LLM research assistant: extract columns from papers, summarize | "Automate systematic reviews" | Soft light UI, friendly teal/green accents, SaaS-clean | No verbatim verification gate; extractions are probabilistic — SciGraph's receipts are the differentiator |
| **Consensus** | AI answers from papers w/ citation support | "Evidence-weighted answers" | Consumer-friendly, blue/purple SaaS | Answers over apparatus — no claim graph, no contradiction taxonomy |
| **scite** | Smart Citations: supporting/contrasting/mentioning contexts | Citation-statement classification | Academic blue, citation-centric | Closest neighbor conceptually — classifies *citation contexts*, SciGraph verifies *claim tuples verbatim* and solves contradictions |
| **SciSpace** | AI copilot for reading papers | "Chat with PDFs" | Generic AI-product purple/gradients | Reader, not a reasoning engine |

**Shared weakness across all four:** extraction shown without a deterministic audit trail; contradictions at best *listed*, never formally solved into UNSAT cores + discriminating conditions + falsifiable experiments.

## 2. Literature discovery / organization

- **Connected Papers / ResearchRabbit / Litmaps** — similarity-graph exploration; node-cloud visualizations, decorative networks. *Their graph is a browsing aid; SciGraph's graph is a claim-level argument structure.* Visual lesson: node-clouds are commoditized — SciGraph's graph must show **typed relations with rationales**, not proximity fuzz.
- **Semantic Scholar / OpenAlex / PubMed / EuropePMC** — infrastructure/indexes, not reasoning products. Integration sources, not competitors.
- **Zotero / Mendeley** — reference management. Adjacent (collections UX), not competitive.
- **Covidence / Rayyan** — systematic-review screening workflows (PRISMA-style include/exclude). Workflow formality worth studying; visual identity is institutional-blue generic.

## 3. Knowledge-graph & visualization references

- **Open Research Knowledge Graph (ORKG)** — closest *conceptual* sibling (structured scholarly contributions); utilitarian academic styling.
- **Neo4j Bloom** — property-graph exploration polish; the standard for "pro" graph UX (panels, scene actions) but generic nodes-and-edges styling.
- **Observable** — the benchmark for serious data-workspace craft; expressive but restrained.
- **BioRender** — scientific figure authoring; proves domain users accept premium tooling.

## 4. Visual-convention saturation map (what to avoid)

| Convention | Who owns it | Verdict |
|---|---|---|
| Blue + teal "scientific trust" palettes | Consensus, Covidence, most academic SaaS | Saturated |
| Purple gradients + glow ("AI") | SciSpace, generic AI products | Banned explicitly |
| Node-cloud hero visual (glowing connected dots) | Connected Papers, every "knowledge graph" ad | Commoditized — SciGraph's graph must be *typed + inspectable*, not ambient |
| Chat-first interface | Elicit, Consensus, SciSpace | Wrong product shape — SciGraph is an instrument, not a copilot |
| Stock lab/scientist imagery, beakers, atoms | Academic marketing | Explicitly banned in brief |
| Friendly rounded SaaS cards + icon tiles | Everyone | OpsGraph already rejected this language |

## 5. Unclaimed territory (the creative opening)

1. **Verbatim receipts as a visual identity** — no competitor renders character offsets/span verification as interface furniture.
2. **Contradiction as a first-class object** — typed (direct/null-vs-significant/condition-dependent) with UNSAT cores and discriminating factors, displayed as specimens.
3. **Rejection surfaces** — 8 typed verification-failure reasons. Competitors hide extraction failures; SciGraph's moat is *showing them*.
4. **Constraint/regime language** — symbolic solver output rendered as inspectable scientific notation.
5. **Honesty semantics** — OpsGraph proved the `[SIMULATION]`-style honesty tagging pattern lands; no scientific tool does it.

*Sources: public product pages and documentation for each named product; GitHub repos for ORKG and Neo4j Bloom. No proprietary design systems inferred.*
