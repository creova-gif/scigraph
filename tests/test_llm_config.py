"""Tests for the ``llm_*`` config surface and ``--extractor`` CLI wiring."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

import scigraph.cli_handlers as cli_handlers
from evals.benchmark import BENCHMARK_30_PAPERS
from ingest import extract_paper_from_layout
from ingest.providers import EgressClass, OpenAICompatExtractor
from scigraph.cli import main
from scigraph.config import SciGraphConfig
from scigraph.llm_config import build_claim_extractor
from scigraph.models import ClaimProposal, Paper
from scigraph.workspace import WorkspaceManager


def test_no_llm_model_returns_none() -> None:
    assert build_claim_extractor(SciGraphConfig()) is None


def test_base_url_without_model_rejected() -> None:
    with pytest.raises(ValueError, match="llm_base_url"):
        build_claim_extractor(
            SciGraphConfig(llm_base_url="http://localhost:11434/v1")
        )


def test_external_provider_requires_api_key_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_claim_extractor(SciGraphConfig(llm_model="gpt-4o-mini"))


def test_external_provider_uses_named_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MY_LLM_KEY", "sk-test")
    extractor = build_claim_extractor(
        SciGraphConfig(llm_model="gpt-4o-mini", llm_api_key_env="MY_LLM_KEY")
    )
    assert isinstance(extractor, OpenAICompatExtractor)
    assert extractor.egress_class == "external"


def test_loopback_provider_needs_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    extractor = build_claim_extractor(
        SciGraphConfig(
            llm_model="llama3.1",
            llm_base_url="http://localhost:11434/v1",
        )
    )
    assert isinstance(extractor, OpenAICompatExtractor)
    assert extractor.egress_class == "local"


def _write_json_corpus(tmp_path: Path) -> Path:
    papers = [
        extract_paper_from_layout(spec.paper_id, spec.blocks).model_dump(mode="json")
        for spec in BENCHMARK_30_PAPERS[:2]
    ]
    corpus_path = tmp_path / "corpus.json"
    corpus_path.write_text(json.dumps({"papers": papers}), encoding="utf-8")
    return corpus_path


def _init_workspace(root: Path) -> None:
    assert (
        main(
            [
                "workspace",
                "init",
                "--root",
                str(root),
                "--org",
                "acme",
                "--workspace",
                "ws1",
                "--name",
                "WS1",
            ]
        )
        == 0
    )


def test_workspace_egress_opt_in_roundtrip(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "workspaces"
    _init_workspace(root)
    capsys.readouterr()

    base = [
        "workspace",
        "egress-opt-in",
        "--root",
        str(root),
        "--org",
        "acme",
        "--workspace",
        "ws1",
    ]
    assert main([*base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["llm_egress_opt_in"] is True
    assert WorkspaceManager(root).llm_egress_opted_in("acme", "ws1")

    assert main([*base, "--disable"]) == 0
    assert "disabled" in capsys.readouterr().out
    assert not WorkspaceManager(root).llm_egress_opted_in("acme", "ws1")


class _ExternalStubExtractor:
    egress_class: EgressClass = "external"

    def propose(self, paper: Paper) -> Sequence[ClaimProposal]:
        return []


def test_ingest_llm_requires_model_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli_handlers, "load_scigraph_config", lambda: SciGraphConfig())
    root = tmp_path / "workspaces"
    _init_workspace(root)
    capsys.readouterr()
    corpus = _write_json_corpus(tmp_path)

    rc = main(
        [
            "workspace",
            "ingest",
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "ws1",
            "--input",
            str(corpus),
            "--extractor",
            "llm",
        ]
    )
    assert rc == 2
    assert "llm_model" in capsys.readouterr().err


def test_ingest_llm_external_fails_closed_then_opt_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_handlers, "build_claim_extractor", lambda _cfg: _ExternalStubExtractor()
    )
    root = tmp_path / "workspaces"
    _init_workspace(root)
    capsys.readouterr()
    corpus = _write_json_corpus(tmp_path)
    ingest_argv = [
        "workspace",
        "ingest",
        "--root",
        str(root),
        "--org",
        "acme",
        "--workspace",
        "ws1",
        "--input",
        str(corpus),
        "--extractor",
        "llm",
    ]

    rc = main(ingest_argv)
    err = capsys.readouterr().err
    assert rc == 2
    assert "egress-opt-in" in err

    assert (
        main(
            [
                "workspace",
                "egress-opt-in",
                "--root",
                str(root),
                "--org",
                "acme",
                "--workspace",
                "ws1",
            ]
        )
        == 0
    )
    capsys.readouterr()

    rc = main(ingest_argv)
    assert rc == 0
    assert "ingested" in capsys.readouterr().out
