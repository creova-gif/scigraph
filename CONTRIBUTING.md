# Contributing to SciGraph

Thanks for your interest in improving SciGraph.

## Development setup

Requires Python 3.12+.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Quality gates

Every change must pass the same checks as CI:

```bash
.venv/bin/ruff check src tests
.venv/bin/mypy --strict src tests
.venv/bin/pytest
```

## Pull requests

- Keep each PR focused on one change and include deterministic unit tests.
- Record non-trivial design decisions in `docs/adr/` using `docs/adr/000-template.md`.
- Never commit `.env` files, API keys or real personal data.

## Code of Conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md).
