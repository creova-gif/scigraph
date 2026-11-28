# SciGraph — Site Surface Audit (Competitor-Benchmarked)

AXIOM v1.0 · 2026-11-28 · supplements SCIGRAPH_ENTERPRISE_KIT.md

Benchmarked against the Wappalyzer stack audits of 9 comparable
dev-tool / AI-tool marketing sites: capy.ai, paper.design,
factory.com, linear.app, conductor.build, cognition.com,
higgsfield.ai, langchain.com, devin.ai.

## What the comparison surfaced

| Signal (who has it) | Surface it implies | SciGraph response |
|---|---|---|
| Sanity CMS / Webflow + RSS (Linear, Cognition, Higgsfield, LangChain, Conductor, Devin) | Blog / content layer | `s18-blog-index.html` — research log, posts stamped ■ VERIFIED, RSS offered |
| Versioned public repos + docs culture | Changelog / release register | `s19-changelog.html` — SHIPPED vs PROPOSED states, BREAKING flagged |
| Sentry/RUM everywhere (Linear, LangChain, Conductor, Higgsfield) | Status page | `s20-status.html` — hosted surfaces only, probe-measured uptime, published postmortems |
| Securiti, DataDome, FingerprintJS (Higgsfield) | Security posture page | `s21-security.html` — do/don't-claim split, SOC 2 marked IN PROGRESS NOT CLAIMED |
| Careers (all competitors operate hiring funnels) | Careers page | `s22-careers.html` — C-register hero, paid work-trial hiring |
| Qualified/HubSpot chat (LangChain, Factory) | Contact / demo-request | `s23-contact-demo.html` — eval-license form, no nurture sequence |
| CookieYes (LangChain) | Legal pages + cookie consent | `s24-legal.html` — terms/privacy/DPA tabs + "one cookie" banner |
| Auth surface (Clerk on Higgsfield) | Sign-in/up | `s26-auth.html` — hosted workspace sign-in, ORCID + institution SSO |
| Universal | 404 / error surface | `s25-404.html` — broken-edge treatment |
| Testimonials/case studies (all) | Customer proof page | `s27-case-study.html` — figures qualified as "one customer run" |
| Drip onboarding (HubSpot et al.) | Transactional email | `s28-onboarding-email.html` — eval-license welcome, single human email |

## Deliberate non-adoption

- **No analytics/tracking stack** — competitors run PostHog, GA, GTM, ad pixels.
  SciGraph's positioning (verification honesty) makes tracking the visitor a
  brand contradiction. Decision: one session cookie, server-side request logs,
  nothing else. Recorded so it is a choice, not an omission.
- **No live-chat widget** — "one human reply in 2 days" replaces Qualified/Intercom
  chat. Consistent with eval-license-through-sales model.
- **No A/B testing / personalization** — the marketing site states one qualified
  set of numbers; personalization would require variant claims.
