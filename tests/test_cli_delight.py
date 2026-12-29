"""Tests for the delight-scan commands: demo, watch, status, report --open."""

import json
from pathlib import Path
from typing import NoReturn

import pytest

from scigraph.cli import main
from scigraph.demo import demo_papers
from scigraph.dirwatch import DirWatcher


def _write_demo_corpus(tmp_path: Path) -> Path:
    papers = [paper.model_dump(mode="json") for paper in demo_papers()]
    corpus_path = tmp_path / "demo-corpus.json"
    corpus_path.write_text(json.dumps({"papers": papers}), encoding="utf-8")
    return corpus_path


def _init_workspace(root: Path, org: str = "acme", workspace: str = "lab") -> None:
    rc = main(
        [
            "workspace",
            "init",
            "--root",
            str(root),
            "--org",
            org,
            "--workspace",
            workspace,
            "--name",
            "Test Lab",
        ]
    )
    assert rc == 0


# --- scigraph demo ---------------------------------------------------------


def test_demo_json_summary_and_workspace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "demo-root"
    rc = main(["demo", "--workspace", str(root), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["papers"] == 6
    assert payload["contradictions"] >= 1
    assert payload["org_id"] == "demo"
    assert payload["workspace_id"] == "showcase"
    assert Path(payload["corpus"]).is_file()
    # Workspace artifacts exist on disk.
    ws_dir = root / "demo" / "showcase"
    assert (ws_dir / "workspace.json").is_file()
    assert (ws_dir / "graph.db").is_file()
    assert (ws_dir / "audit.jsonl").is_file()


def test_demo_idempotent_rerun(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "demo-root"
    assert main(["demo", "--workspace", str(root)]) == 0
    capsys.readouterr()
    rc = main(["demo", "--workspace", str(root)])
    assert rc == 0
    assert "contradictions=" in capsys.readouterr().out


def test_demo_papers_include_contradiction() -> None:
    from graph.claim_graph import ClaimGraph
    from ingest.extractor import extract_claims_from_paper
    from ingest.verifier import verify_paper_claims
    from solver.symbolic import detect_contradictions

    graph = ClaimGraph()
    for paper in demo_papers():
        report = verify_paper_claims(paper, extract_claims_from_paper(paper))
        assert report.admitted
        graph.add_paper(paper)
        for claim in report.verified_claims:
            graph.add_verified_claim(paper, claim)
    graph.build_edges()
    assert len(detect_contradictions(graph)) >= 1


# --- scigraph report --open -------------------------------------------------


def test_report_open_writes_tempfile_and_opens(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _write_demo_corpus(tmp_path)
    opened: list[str] = []

    def fake_open(path: str) -> bool:
        opened.append(path)
        return True

    monkeypatch.setattr("scigraph.cli.open_report_in_browser", fake_open)
    rc = main(["report", "--input", str(corpus), "--format", "html", "--open"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Opened report in browser:" in out
    assert len(opened) == 1
    report_path = Path(opened[0])
    assert report_path.suffix == ".html"
    assert report_path.is_file()
    assert "<html" in report_path.read_text(encoding="utf-8").lower()


def test_report_open_with_output_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _write_demo_corpus(tmp_path)
    output = tmp_path / "report.html"
    opened: list[str] = []

    def fake_open(path: str) -> bool:
        opened.append(path)
        return True

    monkeypatch.setattr("scigraph.cli.open_report_in_browser", fake_open)
    rc = main(
        [
            "report",
            "--input",
            str(corpus),
            "--format",
            "html",
            "--output",
            str(output),
            "--open",
        ]
    )
    assert rc == 0
    assert opened == [str(output)]
    assert output.is_file()


def test_report_open_requires_html(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = _write_demo_corpus(tmp_path)
    rc = main(["report", "--input", str(corpus), "--format", "json", "--open"])
    assert rc == 2
    assert "--open requires --format html" in capsys.readouterr().err


def test_report_open_browser_unavailable_is_graceful(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _write_demo_corpus(tmp_path)
    monkeypatch.setattr(
        "scigraph.cli.open_report_in_browser", lambda path: False
    )
    rc = main(["report", "--input", str(corpus), "--format", "html", "--open"])
    assert rc == 0
    assert "Could not open a browser" in capsys.readouterr().err


# --- DirWatcher --------------------------------------------------------------


def test_watcher_waits_for_stable_signature(tmp_path: Path) -> None:
    (tmp_path / "paper.json").write_text("{}", encoding="utf-8")
    watcher = DirWatcher(tmp_path, stable_scans=2)
    assert watcher.poll() == []
    assert watcher.poll() == ["paper.json"]
    # Already-ingested stamp is not re-emitted.
    assert watcher.poll() == []


def test_watcher_mid_write_resets_stability(tmp_path: Path) -> None:
    target = tmp_path / "paper.json"
    target.write_text("{}", encoding="utf-8")
    watcher = DirWatcher(tmp_path, stable_scans=2)
    assert watcher.poll() == []
    target.write_text('{"papers": []}', encoding="utf-8")  # still being written
    assert watcher.poll() == []
    assert watcher.poll() == ["paper.json"]


def test_watcher_reemits_on_change(tmp_path: Path) -> None:
    target = tmp_path / "paper.json"
    target.write_text("{}", encoding="utf-8")
    watcher = DirWatcher(tmp_path, stable_scans=1)
    assert watcher.poll() == ["paper.json"]
    target.write_text('{"papers": [1]}', encoding="utf-8")
    assert watcher.poll() == ["paper.json"]


def test_watcher_ignores_unsupported_and_hidden(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    (tmp_path / ".hidden.json").write_text("{}", encoding="utf-8")
    (tmp_path / "subdir.json").mkdir()
    watcher = DirWatcher(tmp_path, stable_scans=1)
    assert watcher.poll() == []


def test_watcher_deleted_file_is_forgotten(tmp_path: Path) -> None:
    target = tmp_path / "paper.json"
    target.write_text("{}", encoding="utf-8")
    watcher = DirWatcher(tmp_path, stable_scans=1)
    assert watcher.poll() == ["paper.json"]
    target.unlink()
    assert watcher.poll() == []
    target.write_text("{}", encoding="utf-8")
    assert watcher.poll() == ["paper.json"]


# --- scigraph watch ----------------------------------------------------------


def test_watch_once_ingests_dropped_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "ws-root"
    drop = tmp_path / "drop"
    drop.mkdir()
    _init_workspace(root)
    corpus = _write_demo_corpus(tmp_path)
    # Drop a single-paper JSON file into the watched directory.
    payload = json.loads(corpus.read_text(encoding="utf-8"))
    (drop / "single.json").write_text(
        json.dumps({"papers": payload["papers"][:1]}), encoding="utf-8"
    )

    rc = main(
        [
            "watch",
            str(drop),
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "lab",
            "--once",
            "--interval",
            "0",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "ingested 1 paper(s)" in out


def test_watch_once_json_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "ws-root"
    drop = tmp_path / "drop"
    drop.mkdir()
    _init_workspace(root)
    corpus = _write_demo_corpus(tmp_path)
    payload = json.loads(corpus.read_text(encoding="utf-8"))
    (drop / "single.json").write_text(
        json.dumps({"papers": payload["papers"][:1]}), encoding="utf-8"
    )
    capsys.readouterr()  # drain workspace-init output
    rc = main(
        [
            "watch",
            str(drop),
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "lab",
            "--once",
            "--interval",
            "0",
            "--json",
        ]
    )
    assert rc == 0
    lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip()
    ]
    assert lines and lines[0]["files"] == ["single.json"]
    assert lines[0]["papers"] == 1


def test_watch_missing_directory_and_bad_interval(tmp_path: Path) -> None:
    root = tmp_path / "ws-root"
    _init_workspace(root)
    rc = main(
        [
            "watch",
            str(tmp_path / "nope"),
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "lab",
        ]
    )
    assert rc == 2
    drop = tmp_path / "drop"
    drop.mkdir()
    rc = main(
        [
            "watch",
            str(drop),
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "lab",
            "--interval",
            "-1",
        ]
    )
    assert rc == 2


# --- scigraph status ---------------------------------------------------------


def test_status_workspace_root_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "ws-root"
    _init_workspace(root)
    corpus = _write_demo_corpus(tmp_path)
    rc = main(
        [
            "workspace",
            "ingest",
            "--root",
            str(root),
            "--org",
            "acme",
            "--workspace",
            "lab",
            "--input",
            str(corpus),
        ]
    )
    assert rc == 0
    capsys.readouterr()

    rc = main(["status", "--root", str(root), "--json"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["total_papers"] == 6
    ws = report["workspaces"][0]
    assert ws["org_id"] == "acme"
    assert ws["workspace_id"] == "lab"
    assert ws["schema_version"] == 2
    assert ws["torn_audit_lines"] == 0
    assert ws["last_ingest_at_utc"] is not None


def test_status_human_output_and_store_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "ws-root"
    _init_workspace(root)
    corpus = _write_demo_corpus(tmp_path)
    store = tmp_path / "graph.db"
    rc = main(["ingest", str(corpus), "--store", str(store)])
    assert rc == 0
    capsys.readouterr()

    rc = main(["status", "--store", str(store)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "papers=6" in out
    assert "schema=v2" in out

    rc = main(["status", "--root", str(root)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "acme/lab" in out
    assert "totals:" in out


def test_status_reports_torn_audit_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "ws-root"
    _init_workspace(root)
    audit_path = root / "acme" / "lab" / "audit.jsonl"
    audit_path.write_text(
        audit_path.read_text(encoding="utf-8") + '{"torn": true,\n',
        encoding="utf-8",
    )
    capsys.readouterr()  # drain workspace-init output
    rc = main(["status", "--root", str(root), "--json"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["workspaces"][0]["torn_audit_lines"] == 1


def test_status_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["status", "--root", str(tmp_path / "missing")])
    assert rc == 2
    rc = main(["status", "--store", str(tmp_path / "graph.txt")])
    assert rc == 2


def test_benchmark_command_returns_2_on_audit_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # protects=CLI contract: a benchmark-audit exception must surface as a
    # clean exit-2 + stderr line, not an uncaught traceback; fails_when the
    # try/except around evaluate_benchmark is removed; why_new=the audit
    # call sat outside every error boundary in _cmd_benchmark;
    # seam=monkeypatch on the cli_handlers module global; no_claim=does not
    # cover the --json output branch on success (covered elsewhere).
    def _boom() -> NoReturn:
        raise ValueError("admit guard tripped")

    monkeypatch.setattr("scigraph.cli_handlers.evaluate_benchmark", _boom)
    assert main(["benchmark"]) == 2
    assert "Benchmark evaluation failed" in capsys.readouterr().err


def test_report_command_returns_2_on_audit_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # protects=CLI contract: the benchmark-backed report path (no --input)
    # must degrade to exit-2 like the --input corpus path does; fails_when
    # the try/except around run_benchmark_audit is removed; why_new=that
    # call sat outside the ingest try/except; seam=monkeypatch on the
    # cli_handlers module global; no_claim=does not cover --open interplay.
    def _boom() -> NoReturn:
        raise RuntimeError("audit exploded")

    monkeypatch.setattr("scigraph.cli_handlers.run_benchmark_audit", _boom)
    assert main(["report", "--format", "json"]) == 2
    assert "Benchmark audit failed" in capsys.readouterr().err
