# TODOS

Deferred items from plan reviews. Each entry carries enough context to pick up cold.

## TODO-1: Decide PyPI package name before first external release

- **What:** Decide the PyPI/import name for the package before the first external release (TASKS.md:17).
- **Why:** `scigraph` collides with Springer Nature's established SciGraph brand (scholarly linked-data platform). Publishing under a colliding name invites confusion and rename churn after adoption.
- **Pros:** Naming decided deliberately rather than by collision fallback; keeps `pyscigraph` and alternatives on the table while release timing is unknown.
- **Cons:** Deferred branding decisions tend to stay deferred until renames get expensive.
- **Context:** `pyproject.toml` currently names the project `scigraph`. `pyscigraph` exists on PyPI as a distinct package. Surfaced by outside-voice review of `docs/plans/2026-11-28-scigraph-ceo-plan.md`.
- **Effort estimate:** human S / CC S.
- **Priority:** P1 — blocks publish, not development.
- **Depends on / blocked by:** nothing; must resolve before TASKS.md:17 external release.
