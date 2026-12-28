"""Resolve the configured LLM claim extractor from ``scigraph.toml``.

The deterministic regex extractor remains the default. Setting ``llm_model``
opts the workspace ingest / watch paths into provider-based extraction; the
provider is built from ``llm_base_url`` (any OpenAI-compatible endpoint —
Ollama, LM Studio, or a hosted API), ``llm_api_key_env`` (name of the env var
holding the key — the key itself is never stored in config), and
``llm_timeout_seconds``.

External endpoints stay fail-closed: ``WorkspaceManager.ingest_papers``
refuses them unless the workspace recorded an egress opt-in
(``workspace egress-opt-in``). Loopback ``base_url`` endpoints are ``local``
and need neither a key nor an opt-in.
"""

import os

from ingest.providers import (
    ClaimExtractor,
    OpenAICompatExtractor,
    egress_class_for_base_url,
)
from scigraph.config import SciGraphConfig

_DEFAULT_API_KEY_ENV = "OPENAI_API_KEY"


def build_claim_extractor(config: SciGraphConfig) -> ClaimExtractor | None:
    """Build the configured claim extractor, or ``None`` for the regex path.

    Raises ``ValueError`` on inconsistent or incomplete LLM configuration so
    the operator sees the problem before any papers are processed.
    """
    if config.llm_model is None:
        if config.llm_base_url is not None:
            raise ValueError(
                "llm_base_url is set but llm_model is not; set llm_model or "
                "remove llm_base_url."
            )
        return None

    env_name = config.llm_api_key_env or _DEFAULT_API_KEY_ENV
    api_key = os.environ.get(env_name, "")
    if not api_key:
        if egress_class_for_base_url(config.llm_base_url) == "local":
            # Loopback providers (Ollama, LM Studio) ignore credentials.
            api_key = "scigraph-local"
        else:
            raise ValueError(
                f"llm_model is configured but environment variable "
                f"'{env_name}' is not set or is empty. Export the provider "
                "API key under that name, or point llm_base_url at a "
                "loopback provider which needs no key."
            )

    return OpenAICompatExtractor(
        api_key=api_key,
        model=config.llm_model,
        base_url=config.llm_base_url,
        timeout_seconds=config.llm_timeout_seconds,
    )
