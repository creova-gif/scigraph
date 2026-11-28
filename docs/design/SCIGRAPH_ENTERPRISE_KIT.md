# SciGraph — Enterprise Kit (v1.0)

Master index of every deliverable a team needs to adopt, deploy, sell, and maintain the AXIOM system. Files live in `docs/design/` unless noted.

## 1 · Brand foundation
| Artifact | File | Use |
|---|---|---|
| Brand guidelines | `SCIGRAPH_BRAND_GUIDELINES.md` | Canonical identity rules |
| Brand strategy | `SCIGRAPH_BRAND_STRATEGY.md` | Positioning, audiences |
| Brand architecture | `SCIGRAPH_BRAND_ARCHITECTURE.md` | Naming system, sub-brands |
| Voice & tone | `SCIGRAPH_VOICE_TONE.md` | Copy register, lexicon, honesty-line forms |
| Creative directions | `SCIGRAPH_CREATIVE_DIRECTIONS.md` | Recorded exploration (why AXIOM won) |
| Graphic language | `SCIGRAPH_GRAPHIC_LANGUAGE.md` | Edge grammar, lozenges, glyphs |
| Naming research | `SCIGRAPH_NAMING_RESEARCH.md` | SciGraph collision analysis |
| Logo assets | `brand/*.svg` | Wordmark, Tuple Cell, ×-Node |
| Icon set | `brand/icon-sprite.svg` | 13 semantic icons (state = shape) |

## 2 · Design system
| Artifact | File | Use |
|---|---|---|
| Tokens v1.0 | `SCIGRAPH_DESIGN_TOKENS.json` | Palette, type, spacing — machine-readable |
| System spec | `SCIGRAPH_DESIGN_SYSTEM.md` | How tokens compose |
| Component registry | `SCIGRAPH_COMPONENT_REGISTRY.md` | Named components + states |
| Specimen page | `axiom-specimen.html` | Living reference — open in browser |
| Editable file | Paper `01M8HV4DQXQQ1TGMG8V6N6WW4A` | 4 pages / 21 artboards — **p1 Brand & Collateral**: Identity, Marks&Lockups, Studio, Library, Specimen, Marketing, Flyer, Print&ID, Backdrops · **p2 Design System**: Tokens&Type, Components&Icons, Motion&Semantics · **p3 Product UI**: Inspector, Verify Queue, Graph, Advanced, Benchmarks&Reports, Dev/CLI · **p4 Marketing**: Pricing, Methodology, Social Kit |

## 3 · Product UX (all screens mocked)
| Artifact | File |
|---|---|
| IA + journeys + inventory | `SCIGRAPH_IA.md`, `SCIGRAPH_USER_JOURNEYS.md`, `SCIGRAPH_SCREEN_INVENTORY.md` |
| UX specs | `SCIGRAPH_RESEARCH_STUDIO_UX.md`, `SCIGRAPH_PAPER_LIBRARY_UX.md`, `SCIGRAPH_EVIDENCE_INSPECTOR_UX.md`, `SCIGRAPH_CLAIM_GRAPH_UX.md`, `SCIGRAPH_ADVANCED_UX.md`, `SCIGRAPH_MARKETING_UX.md` |
| Screen mocks | `screens/s01`–`s14` (every inventory item) |

## 4 · Sales & marketing collateral
| Artifact | File | Use |
|---|---|---|
| Marketing home | `screens/s13-marketing-home.html` | C-register hero + honesty block |
| Sales one-pager | `screens/s15-sales-onepager.html` | Print-ready leave-behind |
| Pitch deck template | `screens/s17-deck-template.html` | 5-slide C-register deck (title / problem / qualified numbers / difference / close) |
| Email signature | `screens/s16-email-signature.html` | HTML + plaintext, honesty line footer |
| Press kit | `SCIGRAPH_PRESS_KIT.md` | Boilerplate (100w + 25w), approved descriptors, citable facts |
| Social/app assets | `brand/og-card.svg`, `favicon.svg`, `app-icon.svg` | OG card 1200×630, favicon ×-Node, app icon Tuple Cell |
| Commercial strategy | `SCIGRAPH_COMMERCIAL_STRATEGY.md` | Tiers, eval-license motion |
| Competitive research | `SCIGRAPH_COMPETITIVE_RESEARCH.md` | Landscape + moat |
| Product strategy | `SCIGRAPH_PRODUCT_STRATEGY.md` | Roadmap framing |

## 5 · Procurement & compliance
| Artifact | File | Use |
|---|---|---|
| Procurement FAQ | `SCIGRAPH_PROCUREMENT_FAQ.md` | Security-review answers, local-first, auditability, honest limitations |
| Accessibility standard | `SCIGRAPH_ACCESSIBILITY.md` | WCAG 2.2 AA, measured contrast pairs |
| Epistemic transparency | `SCIGRAPH_EPISTEMIC_TRANSPARENCY.md` | The honesty constitution |

## 6 · Governance & handoff
| Artifact | File | Use |
|---|---|---|
| Design governance | `DESIGN_GOVERNANCE.md` | Protected files, PROPOSED-state policy, 6-gate QA |
| Engineering handoff | `SCIGRAPH_ENGINEERING_HANDOFF.md` | Drop-in CSS tokens, component names, hard rules |
| Manifest | `DESIGN_MANIFEST.json` | Every surface → mock + artboard mapping |
| ADRs | `../adr/008`+ | Recorded design decisions |

## 7 · Site surfaces (competitor-benchmarked)
| Artifact | File | Use |
|---|---|---|
| Site surface audit | `SCIGRAPH_SITE_SURFACE_AUDIT.md` | Gap analysis vs 9 competitor marketing stacks — what's covered, what's deliberately not adopted |
| Research log | `screens/s18-blog-index.html` | Blog index — posts stamped ■ VERIFIED, RSS |
| Changelog | `screens/s19-changelog.html` | Release register — SHIPPED vs PROPOSED |
| Status page | `screens/s20-status.html` | Hosted surfaces only, probe-measured uptime |
| Security page | `screens/s21-security.html` | Posture with do/don't-claim split |
| Careers | `screens/s22-careers.html` | Roles + paid work-trial hiring |
| Contact / eval request | `screens/s23-contact-demo.html` | Eval-license form, human reply |
| Legal + cookie banner | `screens/s24-legal.html` | Terms / Privacy / DPA tabs |
| 404 | `screens/s25-404.html` | Broken-edge error surface |
| Auth | `screens/s26-auth.html` | Hosted workspace sign-in, ORCID/SSO |
| Case study | `screens/s27-case-study.html` | Qualified customer numbers |
| Onboarding email | `screens/s28-onboarding-email.html` | Eval-license welcome template |

## Kit health checklist (run at each release)
- [ ] New surfaces registered in `DESIGN_MANIFEST.json`
- [ ] New states labeled PROPOSED until governed (per `DESIGN_GOVERNANCE.md`)
- [ ] Voice check: lexicon table respected in all new copy
- [ ] Honesty line present in verbatim form on any claim-bearing surface
- [ ] Contrast pairs measured if new color pairings introduced
