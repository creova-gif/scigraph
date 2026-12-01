"""EXP-B standing surveillance: persisted watch registry, hysteresis,
digest cap, webhook dispatch, REST/MCP surfaces, explorer deep links."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from scigraph import mcp_server
from scigraph.explorer import render_claim_graph_html
from scigraph.models import EffectDirection, Paper
from scigraph.security import AuthGate, TokenPolicy, hash_bearer_token
from scigraph.server import SciGraphApp
from scigraph.watch import (
    ConsensusFlip,
    TopicWatch,
    evaluate_watches,
    load_watch_registry,
    topic_anchor_id,
)
from scigraph.workspace import WorkspaceManager
from solver.symbolic import detect_contradictions, propose_falsifiable_experiments


def _make_paper(
    *,
    paper_id: str,
    doi: str,
    sentence: str,
) -> Paper:
    full_text = f"DOI: {doi}\nResults\n{sentence}"
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=full_text,
    )


def _direction_paper(
    paper_id: str, doi: str, direction: str
) -> Paper:
    return _make_paper(
        paper_id=paper_id,
        doi=doi,
        sentence=(
            f"Treatment with DrugX under fatigue {direction} reaction time "
            "compared with placebo (n = 100, p = 0.01)."
        ),
    )


def _flip(
    *,
    before: EffectDirection | None = EffectDirection.DECREASES,
    after: EffectDirection | None = EffectDirection.DECREASES,
    before_contested: bool = False,
    after_contested: bool = True,
    before_score: float = 1.0,
    after_score: float = 0.9,
) -> ConsensusFlip:
    return ConsensusFlip(
        intervention_key="drugx",
        outcome_key="reaction time",
        before_direction=before,
        after_direction=after,
        before_contested=before_contested,
        after_contested=after_contested,
        before_score=before_score,
        after_score=after_score,
    )


def _watch(
    *,
    watch_id: str = "w-1",
    min_consecutive_flips: int = 1,
    min_score_delta: float = 0.0,
    daily_digest_cap: int = 10,
) -> TopicWatch:
    return TopicWatch.new(
        watch_id=watch_id,
        intervention_key="drugx",
        outcome_key="reaction time",
        webhook_url="https://hooks.example.com/x",
        min_consecutive_flips=min_consecutive_flips,
        min_score_delta=min_score_delta,
        daily_digest_cap=daily_digest_cap,
        created_at_utc="2026-01-01T00:00:00+00:00",
    )


TOPIC = ("drugx", "reaction time")
TODAY = date(2026, 1, 1)
FIRED_AT = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


# --- evaluate_watches unit semantics ---------------------------------------


def test_evaluate_fires_on_first_flip_with_defaults() -> None:
    result = evaluate_watches(
        [_watch()], [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert len(result.fired) == 1
    assert result.suppressed == ()
    assert result.changed
    fired_watch = result.fired[0].watch
    assert fired_watch.consecutive_flips == 0
    assert fired_watch.fired_on == "2026-01-01"
    assert fired_watch.fired_on_count == 1


def test_evaluate_hysteresis_requires_consecutive_flips() -> None:
    watch = _watch(min_consecutive_flips=2)
    first = evaluate_watches(
        [watch], [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert first.fired == ()
    assert first.watches[0].consecutive_flips == 1

    second = evaluate_watches(
        list(first.watches), [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert len(second.fired) == 1


def test_evaluate_non_flip_diff_resets_streak() -> None:
    watch = _watch(min_consecutive_flips=2)
    first = evaluate_watches(
        [watch], [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert first.watches[0].consecutive_flips == 1

    # A diff touching the topic with NO flip breaks the consecutive streak.
    reset = evaluate_watches(
        list(first.watches), [], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert reset.watches[0].consecutive_flips == 0
    assert reset.fired == ()


def test_evaluate_score_delta_fires_before_streak() -> None:
    watch = _watch(min_consecutive_flips=5, min_score_delta=0.5)
    result = evaluate_watches(
        [watch],
        [_flip(before_score=1.0, after_score=0.4)],
        {TOPIC},
        today=TODAY,
        fired_at=FIRED_AT,
    )
    assert len(result.fired) == 1


def test_evaluate_digest_cap_suppresses_and_resets() -> None:
    watch = _watch(daily_digest_cap=1)
    first = evaluate_watches(
        [watch], [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert len(first.fired) == 1

    second = evaluate_watches(
        list(first.watches), [_flip()], {TOPIC}, today=TODAY, fired_at=FIRED_AT
    )
    assert second.fired == ()
    assert len(second.suppressed) == 1
    assert second.watches[0].consecutive_flips == 0

    # Next UTC day the digest window resets and the watch fires again.
    tomorrow = evaluate_watches(
        list(second.watches),
        [_flip()],
        {TOPIC},
        today=date(2026, 1, 2),
        fired_at=datetime(2026, 1, 2, 1, 0, 0, tzinfo=UTC),
    )
    assert len(tomorrow.fired) == 1
    assert tomorrow.watches[0].fired_on_count == 1


def test_evaluate_untouched_topic_is_untouched() -> None:
    watch = _watch(min_consecutive_flips=2)
    result = evaluate_watches(
        [watch], [_flip()], {("other", "topic")}, today=TODAY, fired_at=FIRED_AT
    )
    assert result.fired == ()
    assert result.watches[0].consecutive_flips == 0
    assert result.changed is False


# --- registry persistence ---------------------------------------------------


def _init(tmp_path: Path, org: str = "org", ws: str = "ws") -> WorkspaceManager:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace(org, ws, "Watch WS")
    return manager


def test_register_list_unregister_and_audit(tmp_path: Path) -> None:
    manager = _init(tmp_path)
    watch = manager.register_watch(
        "org",
        "ws",
        intervention="DrugX",
        outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
        watch_id="w-alpha",
        actor="tester",
    )
    # Topic strings canonicalize to the same keys the graph uses.
    assert watch.intervention_key == "drugx"
    assert watch.outcome_key == "reaction time"
    assert (tmp_path / "org" / "ws" / "watches.json").is_file()

    assert [w.watch_id for w in manager.list_watches("org", "ws")] == ["w-alpha"]

    removed = manager.unregister_watch("org", "ws", "w-alpha", actor="tester")
    assert removed.watch_id == "w-alpha"
    assert manager.list_watches("org", "ws") == ()
    with pytest.raises(KeyError):
        manager.unregister_watch("org", "ws", "w-alpha")

    actions = [e.action for e in manager.read_audit_log("org", "ws")]
    assert "watch_register" in actions
    assert "watch_unregister" in actions
    reg = next(e for e in manager.read_audit_log("org", "ws") if e.action == "watch_register")
    assert reg.actor == "tester"


def test_watch_registry_survives_restart(tmp_path: Path) -> None:
    manager = _init(tmp_path)
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
        watch_id="w-persist",
    )
    reloaded = WorkspaceManager(tmp_path)
    watches = reloaded.list_watches("org", "ws")
    assert [w.watch_id for w in watches] == ["w-persist"]
    assert load_watch_registry(tmp_path / "org" / "ws")[0].webhook_url == (
        "https://hooks.example.com/x"
    )


def test_register_rejects_duplicate_watch_id(tmp_path: Path) -> None:
    manager = _init(tmp_path)
    def _register(watch_id: str = "w-dup") -> TopicWatch:
        return manager.register_watch(
            "org",
            "ws",
            intervention="DrugX",
            outcome="reaction time",
            webhook_url="https://hooks.example.com/x",
            watch_id=watch_id,
        )

    _register()
    with pytest.raises(ValueError, match="already registered"):
        _register()


def test_register_validates_webhook_url_ssrf(tmp_path: Path) -> None:
    # S3: watch-registration must enforce the same net_guard policy as dispatch.
    manager = _init(tmp_path)
    for bad_url in (
        "http://hooks.example.com/x",       # not https
        "https://localhost/hook",           # localhost
        "https://127.0.0.1/hook",           # loopback literal
        "https://169.254.169.254/latest",   # link-local metadata
    ):
        with pytest.raises(ValueError):
            manager.register_watch(
                "org", "ws",
                intervention="DrugX", outcome="reaction time",
                webhook_url=bad_url,
            )
    assert manager.list_watches("org", "ws") == ()


# --- end-to-end dispatch -----------------------------------------------------


class _Sender:
    def __init__(self, status: int = 200, raises: Exception | None = None) -> None:
        self.status = status
        self.raises = raises
        self.calls: list[tuple[str, bytes]] = []

    def __call__(self, url: str, body: bytes) -> int:
        self.calls.append((url, body))
        if self.raises is not None:
            raise self.raises
        return self.status


def _seed_conserved_topic(manager: WorkspaceManager) -> None:
    manager.ingest_papers(
        "org", "ws",
        [
            _direction_paper("p-dec-1", "10.1234/dec.001", "decreased"),
            _direction_paper("p-dec-2", "10.1234/dec.002", "decreased"),
        ],
    )


def test_ingest_flip_dispatches_consensus_flip_webhook(tmp_path: Path) -> None:
    sender = _Sender()
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
        watch_id="w-fire",
    )

    summary = manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    assert len(summary.consensus_flips) == 1
    assert len(sender.calls) == 1
    url, body = sender.calls[0]
    assert url == "https://hooks.example.com/x"
    payload = json.loads(body)["scigraph"]
    assert payload["event_type"] == "consensus_flip"
    assert payload["watch_id"] == "w-fire"
    assert payload["topic_intervention"] == "drugx"
    assert payload["topic_outcome"] == "reaction time"
    assert payload["explorer_path"].startswith("/classic?intervention=drugx")
    assert f"#{topic_anchor_id('drugx', 'reaction time')}" in payload["explorer_path"]

    fires = manager.read_audit_log("org", "ws", action="watch_fire")
    assert len(fires) == 1
    assert fires[0].status == "ok"


def test_watch_fires_on_remove_paper(tmp_path: Path) -> None:
    sender = _Sender()
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
    )
    sender.calls.clear()

    # Remove one of two supporting papers: consensus may hold; remove the
    # challenger path instead — seed an increase paper then remove it.
    manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    assert len(sender.calls) == 1  # contested flip fired
    sender.calls.clear()

    manager.remove_paper("org", "ws", "p-inc-1")
    # Removing the dissenting paper flips contested → uncontested.
    assert len(sender.calls) == 1
    payload = json.loads(sender.calls[0][1])["scigraph"]
    assert payload["event_type"] == "consensus_flip"


def test_unwatched_topic_does_not_fire(tmp_path: Path) -> None:
    sender = _Sender()
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    manager.register_watch(
        "org", "ws",
        intervention="Unrelated", outcome="endpoint",
        webhook_url="https://hooks.example.com/x",
    )
    manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    assert sender.calls == []
    assert manager.read_audit_log("org", "ws", action="watch_fire") == []


def test_webhook_failure_is_audited_not_raised(tmp_path: Path) -> None:
    # S2: transport rescue — a raising sender must never propagate past the
    # commit boundary; the failure lands as a dispatch_failed audit event.
    sender = _Sender(raises=RuntimeError("connection refused"))
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
    )
    summary = manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    assert len(summary.consensus_flips) == 1  # commit unaffected
    failed = manager.read_audit_log("org", "ws", action="dispatch_failed")
    assert len(failed) == 1
    assert failed[0].status == "error"
    assert "connection refused" in failed[0].detail


def test_webhook_non_2xx_is_audited(tmp_path: Path) -> None:
    sender = _Sender(status=500)
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
    )
    manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    failed = manager.read_audit_log("org", "ws", action="dispatch_failed")
    assert len(failed) == 1
    assert "HTTP 500" in failed[0].detail


def test_hysteresis_suppresses_first_flip_end_to_end(tmp_path: Path) -> None:
    sender = _Sender()
    manager = WorkspaceManager(tmp_path, webhook_sender=sender)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)  # 2 × decreased → consensus decreases
    manager.register_watch(
        "org", "ws",
        intervention="DrugX", outcome="reaction time",
        webhook_url="https://hooks.example.com/x",
        min_consecutive_flips=2,
    )

    # First flip (uncontested → contested): streak 1 < 2 → suppressed.
    manager.ingest_papers(
        "org", "ws", [_direction_paper("p-inc-1", "10.1234/inc.001", "increased")]
    )
    assert sender.calls == []
    watch = manager.list_watches("org", "ws")[0]
    assert watch.consecutive_flips == 1

    # Second consecutive flip (direction decreases → increases as the
    # challenger majority lands in one batch): streak 2 → fires once.
    manager.ingest_papers(
        "org",
        "ws",
        [
            _direction_paper(f"p-inc-{i}", f"10.1234/inc.{i:03d}", "increased")
            for i in range(2, 5)
        ],
    )
    assert len(sender.calls) == 1
    watch = manager.list_watches("org", "ws")[0]
    assert watch.consecutive_flips == 0
    assert watch.fired_on_count == 1


# --- REST surface ------------------------------------------------------------


def _workspace_app(tmp_path: Path, *, gate: AuthGate | None = None) -> SciGraphApp:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    return SciGraphApp(
        workspace_manager=manager, org_id="org", workspace_id="ws", auth_gate=gate
    )


def test_rest_watch_routes(tmp_path: Path) -> None:
    app = _workspace_app(tmp_path)

    status, _, body = app.handle_request("GET", "/api/v1/watches")
    assert status == 200
    assert json.loads(body)["watches"] == []

    create_body = json.dumps(
        {
            "intervention": "DrugX",
            "outcome": "reaction time",
            "webhook_url": "https://hooks.example.com/x",
            "watch_id": "w-rest",
        }
    ).encode()
    status, _, body = app.handle_request("POST", "/api/v1/watches", create_body)
    assert status == 200
    watch = json.loads(body)["watch"]
    assert watch["watch_id"] == "w-rest"
    assert watch["intervention_key"] == "drugx"

    status, _, body = app.handle_request("GET", "/api/v1/watches")
    assert len(json.loads(body)["watches"]) == 1

    status, _, body = app.handle_request("DELETE", "/api/v1/watches/w-rest")
    assert status == 200
    status, _, body = app.handle_request("DELETE", "/api/v1/watches/w-rest")
    assert status == 404

    # Invalid webhook URL → 400 (SSRF policy enforced at registration).
    bad_body = json.dumps(
        {"intervention": "X", "outcome": "Y", "webhook_url": "http://insecure"}
    ).encode()
    status, _, _ = app.handle_request("POST", "/api/v1/watches", bad_body)
    assert status == 400


def test_rest_watch_requires_admin_role(tmp_path: Path) -> None:
    admin_token = "admin-secret"
    reader_token = "reader-secret"
    gate = AuthGate(
        [
            TokenPolicy(
                token_sha256=hash_bearer_token(admin_token),
                org_id="org",
                role="admin",
                label="admin-cli",
            ),
            TokenPolicy(
                token_sha256=hash_bearer_token(reader_token),
                org_id="org",
                role="reader",
                label="reader-cli",
            ),
        ]
    )
    app = _workspace_app(tmp_path, gate=gate)
    create_body = json.dumps(
        {
            "intervention": "DrugX",
            "outcome": "reaction time",
            "webhook_url": "https://hooks.example.com/x",
        }
    ).encode()

    # Reader can list but cannot register.
    status, _, _ = app.handle_request(
        "GET", "/api/v1/watches", incoming_header=f"Bearer {reader_token}"
    )
    assert status == 200
    status, _, _ = app.handle_request(
        "POST", "/api/v1/watches", create_body,
        incoming_header=f"Bearer {reader_token}",
    )
    assert status == 403
    # Admin can register and remove.
    status, _, body = app.handle_request(
        "POST", "/api/v1/watches", create_body,
        incoming_header=f"Bearer {admin_token}",
    )
    assert status == 200
    watch_id = json.loads(body)["watch"]["watch_id"]
    # Reader cannot delete (admin guard fires before routing).
    status, _, _ = app.handle_request(
        "DELETE", f"/api/v1/watches/{watch_id}",
        incoming_header=f"Bearer {reader_token}",
    )
    assert status == 403
    status, _, _ = app.handle_request(
        "DELETE", f"/api/v1/watches/{watch_id}",
        incoming_header=f"Bearer {admin_token}",
    )
    assert status == 200


# --- MCP surface -------------------------------------------------------------


def test_mcp_watch_tools_dispatch_through_app(tmp_path: Path) -> None:
    app = _workspace_app(tmp_path)

    listed = mcp_server.dispatch_tool_call(app, "scigraph_watches", {})
    assert listed.status == 200
    assert listed.data["watches"] == []

    added = mcp_server.dispatch_tool_call(
        app,
        "scigraph_watch_add",
        {
            "intervention": "DrugX",
            "outcome": "reaction time",
            "webhook_url": "https://hooks.example.com/x",
            "watch_id": "w-mcp",
        },
    )
    assert added.status == 200
    assert added.data["watch"]["watch_id"] == "w-mcp"

    removed = mcp_server.dispatch_tool_call(
        app, "scigraph_watch_remove", {"watch_id": "w-mcp"}
    )
    assert removed.status == 200

    # Tool specs are registered with the documented roles.
    roles = {spec.name: spec.required_role for spec in mcp_server.list_tool_specs()}
    assert roles["scigraph_watches"] == "reader"
    assert roles["scigraph_watch_add"] == "admin"
    assert roles["scigraph_watch_remove"] == "admin"


def test_mcp_watch_add_validates_arguments(tmp_path: Path) -> None:
    app = _workspace_app(tmp_path)
    with pytest.raises(mcp_server.McpToolError):
        mcp_server.dispatch_tool_call(
            app, "scigraph_watch_add", {"intervention": "DrugX"}
        )


# --- explorer deep link ------------------------------------------------------


def test_explorer_renders_topic_consensus_and_focus(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org", "ws", "W")
    _seed_conserved_topic(manager)
    graph = manager.load_graph("org", "ws")

    anchor = topic_anchor_id("drugx", "reaction time")
    html = render_claim_graph_html(
        graph,
        detect_contradictions(graph),
        propose_falsifiable_experiments(detect_contradictions(graph)),
        focus_topic=("drugx", "reaction time"),
    )
    assert 'aria-label="Topic Consensus"' in html
    assert f'id="{anchor}"' in html
    assert "topic-focused" in html
    assert "Focused topic" in html
    # Badges carry text labels, never color-only.
    assert "uncontested" in html or "contested" in html

    unfocused = render_claim_graph_html(graph, (), (), focus_topic=None)
    assert 'data-focused="true"' not in unfocused
    assert "Focused topic" not in unfocused


def test_explorer_deep_link_via_query_params(tmp_path: Path) -> None:
    app = _workspace_app(tmp_path)
    status, ctype, body = app.handle_request(
        "GET", "/classic?intervention=DrugX&outcome=reaction%20time"
    )
    assert status == 200
    assert "text/html" in ctype
    assert 'data-focused="true"' in body
    assert "Focused topic" in body
