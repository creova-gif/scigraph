from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from graph.canonicalizer import AliasRule, EntityCanonicalizer
from graph.claim_graph import (
    ClaimGraph,
    TopicKeyer,
    paper_text_fingerprint,
)
from scigraph.io_utils import atomic_write_text
from scigraph.models import (
    ClaimTuple,
    EffectDirection,
    EvidenceEdge,
    Paper,
    ScientificClaim,
)


class _ClaimTopicKeyer(Protocol):
    """Anything that maps a claim tuple to its canonical topic key —
    ``TopicKeyer`` for batch writes, ``ClaimGraph`` for full saves."""

    def claim_topic_key(self, claim_tuple: ClaimTuple) -> tuple[str, str]: ...

# SQLite schema version stamped via `PRAGMA user_version`. Migration rule:
# schema changes must be ADDITIVE (new columns/tables with defaults, new
# indexes) — never drop or rewrite existing data. Bump SCHEMA_VERSION and
# apply migrations when stored version < SCHEMA_VERSION; binaries refuse DBs
# stamped newer than they support.
#
# v2 (EXP-C corpus-scale ingest): derived index columns on papers
# (doi_key/text_key/publication_year/pub_types_json/cited_by_count), claims
# and edges (topic_i_key/topic_o_key — the canonical topic key applied in
# the write path), plus the ingest_state table holding per-source pull
# cursors committed atomically with each ingest batch.
SCHEMA_VERSION = 2

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS papers (
    paper_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    doi_key TEXT,
    text_key TEXT,
    publication_year INTEGER,
    pub_types_json TEXT,
    cited_by_count INTEGER
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    intervention TEXT NOT NULL,
    outcome TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    topic_i_key TEXT,
    topic_o_key TEXT
);

CREATE INDEX IF NOT EXISTS idx_claims_claim_id ON claims (claim_id);
CREATE INDEX IF NOT EXISTS idx_claims_paper_id ON claims (paper_id);
CREATE INDEX IF NOT EXISTS idx_claims_intervention ON claims (intervention);
CREATE INDEX IF NOT EXISTS idx_claims_outcome ON claims (outcome);

CREATE TABLE IF NOT EXISTS edges (
    edge_id TEXT PRIMARY KEY,
    source_claim_id TEXT NOT NULL,
    target_claim_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    topic_i_key TEXT,
    topic_o_key TEXT
);

CREATE TABLE IF NOT EXISTS ingest_state (
    source TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    seen_keys_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS graph_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_META_CANONICALIZER_RULES = "canonicalizer_rules"

# Derived columns added by schema v2, as (table, column, ddl-type) tuples.
# Applied via ALTER TABLE on pre-v2 databases; CREATE TABLE above already
# includes them for fresh databases.
_V2_PAPER_COLUMNS: tuple[tuple[str, str], ...] = (
    ("doi_key", "TEXT"),
    ("text_key", "TEXT"),
    ("publication_year", "INTEGER"),
    ("pub_types_json", "TEXT"),
    ("cited_by_count", "INTEGER"),
)
_V2_TOPIC_COLUMNS: tuple[tuple[str, str], ...] = (
    ("topic_i_key", "TEXT"),
    ("topic_o_key", "TEXT"),
)

# Indexes on v2 derived columns MUST be created after _migrate() runs the
# additive ALTER TABLEs — on a pre-v2 database the columns do not exist when
# _SCHEMA_SQL executes, so these live outside the executescript block.
_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_papers_doi_key ON papers (doi_key)",
    "CREATE INDEX IF NOT EXISTS idx_papers_text_key ON papers (text_key)",
    "CREATE INDEX IF NOT EXISTS idx_claims_topic ON claims (topic_i_key, topic_o_key)",
    "CREATE INDEX IF NOT EXISTS idx_edges_topic ON edges (topic_i_key, topic_o_key)",
)


def _paper_doi_key_column(paper: Paper) -> str | None:
    """Stored ``papers.doi_key``: casefolded canonical DOI, NULL for the
    fabricated ``10.0000/*`` namespace (which dedups on ``paper_id`` only)."""
    if paper.doi.startswith("10.0000/"):
        return None
    return paper.doi.casefold()


def _paper_column_values(paper: Paper) -> tuple[object, ...]:
    return (
        paper.paper_id,
        paper.model_dump_json(),
        _paper_doi_key_column(paper),
        paper_text_fingerprint(paper.full_text),
        paper.publication_year,
        json.dumps(list(paper.pub_types)),
        paper.cited_by_count,
    )


def _claim_column_values(
    claim: ScientificClaim, keyer: _ClaimTopicKeyer
) -> tuple[object, ...]:
    topic_key = keyer.claim_topic_key(claim.claim_tuple)
    return (
        claim.claim_id,
        claim.paper_id,
        claim.claim_tuple.intervention,
        claim.claim_tuple.outcome,
        claim.model_dump_json(),
        topic_key[0],
        topic_key[1],
    )


def _canonicalizer_rules_json(graph: ClaimGraph) -> str:
    return json.dumps(
        [rule.model_dump(mode="json") for rule in graph.canonicalizer_rules]
    )


def _stored_canonicalizer_rules(conn: sqlite3.Connection) -> list[object] | None:
    """Serialized alias rules persisted by ``save_graph``; ``None`` for
    stores written before ``graph_meta`` existed (default rules apply)."""
    row = conn.execute(
        "SELECT value FROM graph_meta WHERE key = ?", (_META_CANONICALIZER_RULES,)
    ).fetchone()
    if row is None:
        return None
    rules = json.loads(row[0])
    return rules if isinstance(rules, list) else None


def _keyer_from_rules_json(rules: list[object] | None) -> TopicKeyer:
    if rules is None:
        return TopicKeyer()
    return TopicKeyer(
        EntityCanonicalizer(
            rules=tuple(
                AliasRule.model_validate(rule, strict=False) for rule in rules
            )
        )
    )


def _edge_column_values(edge: EvidenceEdge) -> tuple[object, ...]:
    return (
        edge.edge_id,
        edge.source_claim_id,
        edge.target_claim_id,
        edge.model_dump_json(),
        edge.shared_intervention,
        edge.shared_outcome,
    )


def save_graph_json(graph: ClaimGraph, path: Path) -> None:
    """Atomically write a ClaimGraph as deterministic, sorted JSON."""
    payload = json.dumps(graph.to_dict(), indent=2, sort_keys=True)
    atomic_write_text(path, payload, prefix=f".{path.name}.", create_parents=True)


def load_graph_json(path: Path) -> ClaimGraph:
    """Load and validate a ClaimGraph from a JSON bundle file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return ClaimGraph.from_dict(raw)


def _escape_like_pattern(value: str) -> str:
    """Escape SQLite LIKE wildcards ('%', '_', '\\') for substring matching."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped.lower()}%"


class GraphSQLiteStore:
    """Zero-dependency SQLite persistence store for ClaimGraph."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(_SCHEMA_SQL)
            self._migrate(conn)
            for statement in _INDEX_SQL:
                conn.execute(statement)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Apply additive v1→v2 column migrations and backfill derived keys."""
        def _columns(table: str) -> set[str]:
            return {
                row[1]
                for row in conn.execute(f"PRAGMA table_info({table})")
            }

        paper_cols = _columns("papers")
        claim_cols = _columns("claims")
        edge_cols = _columns("edges")

        for table, columns, existing in (
            ("papers", _V2_PAPER_COLUMNS, paper_cols),
            ("claims", _V2_TOPIC_COLUMNS, claim_cols),
            ("edges", _V2_TOPIC_COLUMNS, edge_cols),
        ):
            for name, ddl_type in columns:
                if name not in existing:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}"
                    )

        # Backfill derived columns for rows written before v2. Sentinels:
        # papers.publication_year and claims.topic_i_key are always populated
        # by v2 writes, so NULL marks an unmigrated row (v2 claim writes store
        # '' for genuinely empty canonical keys, never NULL).
        keyer = _keyer_from_rules_json(_stored_canonicalizer_rules(conn))
        for rowid, payload in conn.execute(
            "SELECT rowid, payload_json FROM papers WHERE publication_year IS NULL"
        ).fetchall():
            paper = Paper.model_validate_json(payload)
            conn.execute(
                """
                UPDATE papers SET doi_key=?, text_key=?, publication_year=?,
                    pub_types_json=?, cited_by_count=? WHERE rowid=?
                """,
                (
                    _paper_doi_key_column(paper),
                    paper_text_fingerprint(paper.full_text),
                    paper.publication_year,
                    json.dumps(list(paper.pub_types)),
                    paper.cited_by_count,
                    rowid,
                ),
            )
        for rowid, payload in conn.execute(
            "SELECT rowid, payload_json FROM claims WHERE topic_i_key IS NULL"
        ).fetchall():
            claim = ScientificClaim.model_validate_json(payload)
            topic_key = keyer.claim_topic_key(claim.claim_tuple)
            conn.execute(
                "UPDATE claims SET topic_i_key=?, topic_o_key=? WHERE rowid=?",
                (*topic_key, rowid),
            )
        for rowid, payload in conn.execute(
            "SELECT rowid, payload_json FROM edges WHERE topic_i_key IS NULL"
        ).fetchall():
            edge = json.loads(payload)
            conn.execute(
                "UPDATE edges SET topic_i_key=?, topic_o_key=? WHERE rowid=?",
                (
                    edge.get("shared_intervention", ""),
                    edge.get("shared_outcome", ""),
                    rowid,
                ),
            )
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            (stored_version,) = conn.execute("PRAGMA user_version").fetchone()
            if stored_version > SCHEMA_VERSION:
                raise ValueError(
                    f"{self._db_path} has schema version {stored_version}, newer "
                    f"than this binary supports ({SCHEMA_VERSION}); upgrade scigraph"
                )
            with conn:
                yield conn
        finally:
            conn.close()

    def save_graph(self, graph: ClaimGraph) -> None:
        """Persist the full ClaimGraph, replacing any previously stored state."""
        # Derived topic columns must use the graph's own canonicalizer —
        # ClaimGraph.claim_topic_key matches what build_edges grouped on.
        keyer = graph
        with self._connection() as conn:
            conn.execute("DELETE FROM edges")
            conn.execute("DELETE FROM claims")
            conn.execute("DELETE FROM papers")
            conn.execute(
                "INSERT OR REPLACE INTO graph_meta (key, value) VALUES (?, ?)",
                (_META_CANONICALIZER_RULES, _canonicalizer_rules_json(graph)),
            )

            conn.executemany(
                """
                INSERT INTO papers
                    (paper_id, payload_json, doi_key, text_key, publication_year,
                     pub_types_json, cited_by_count)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [_paper_column_values(paper) for paper in graph.papers],
            )
            conn.executemany(
                """
                INSERT INTO claims
                    (claim_id, paper_id, intervention, outcome, payload_json,
                     topic_i_key, topic_o_key)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    _claim_column_values(claim, keyer)
                    for claim in graph.claims
                ],
            )
            conn.executemany(
                """
                INSERT INTO edges
                    (edge_id, source_claim_id, target_claim_id, payload_json,
                     topic_i_key, topic_o_key)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [_edge_column_values(edge) for edge in graph.edges],
            )

    def load_graph(self) -> ClaimGraph:
        """Load and validate the persisted ClaimGraph from SQLite."""
        with self._connection() as conn:
            # Explicit read transaction: the three SELECTs must observe one
            # snapshot — Python's sqlite3 context manager does not BEGIN for
            # SELECTs, so a concurrent save_graph commit could otherwise tear
            # the read (old papers + new claims).
            conn.execute("BEGIN")
            papers = [
                json.loads(row[0])
                for row in conn.execute("SELECT payload_json FROM papers ORDER BY rowid")
            ]
            claims = [
                json.loads(row[0])
                for row in conn.execute("SELECT payload_json FROM claims ORDER BY rowid")
            ]
            edges = [
                json.loads(row[0])
                for row in conn.execute("SELECT payload_json FROM edges ORDER BY rowid")
            ]
            rules = _stored_canonicalizer_rules(conn)

        payload: dict[str, object] = {
            "papers": papers,
            "claims": claims,
            "edges": edges,
        }
        if rules is not None:
            payload["canonicalizer_rules"] = rules
        return ClaimGraph.from_dict(payload)

    def load_claims_and_edges(
        self,
    ) -> tuple[tuple[ScientificClaim, ...], tuple[EvidenceEdge, ...]]:
        """Projection load: claims and edges without hydrating ``papers``.

        Skips ``papers.payload_json`` entirely (the ``full_text`` column that
        dominates ``load_graph`` memory on the ingest path) for claim-level
        consumers — consensus snapshots, watch diffs, claim queries. Unlike
        ``load_graph``/``ClaimGraph.from_dict`` there is no paper-ref check:
        claims keep their ``paper_id`` unvalidated and callers that need paper
        metadata join through ``load_graph``. Edges are returned as stored —
        this is a trusted-data projection for internal consumers; anything
        that must not trust the graph.db payload goes through ``load_graph``,
        which recomputes edges from re-verified claims.
        """
        with self._connection() as conn:
            # Same snapshot guarantee as load_graph: claims and edges must be
            # read inside one transaction or a concurrent save can tear them.
            conn.execute("BEGIN")
            claims = tuple(
                ScientificClaim.model_validate_json(row[0])
                for row in conn.execute(
                    "SELECT payload_json FROM claims ORDER BY rowid"
                )
            )
            edges = tuple(
                EvidenceEdge.model_validate_json(row[0])
                for row in conn.execute(
                    "SELECT payload_json FROM edges ORDER BY rowid"
                )
            )
        return claims, edges

    def query_claims(
        self,
        *,
        intervention: str | None = None,
        condition: str | None = None,
        outcome: str | None = None,
        effect_direction: EffectDirection | None = None,
        paper_id: str | None = None,
    ) -> tuple[ScientificClaim, ...]:
        """Query persisted claims using SQL WHERE pushdown and in-memory filtering."""
        clauses: list[str] = []
        params: list[str] = []

        if paper_id is not None:
            clauses.append("paper_id = ?")
            params.append(paper_id)
        if intervention is not None:
            clauses.append("LOWER(intervention) LIKE ? ESCAPE '\\'")
            params.append(_escape_like_pattern(intervention))
        if outcome is not None:
            clauses.append("LOWER(outcome) LIKE ? ESCAPE '\\'")
            params.append(_escape_like_pattern(outcome))

        sql = "SELECT payload_json FROM claims"
        if clauses:
            sql = f"{sql} WHERE {' AND '.join(clauses)}"
        sql = f"{sql} ORDER BY rowid ASC"

        with self._connection() as conn:
            rows = conn.execute(sql, params).fetchall()

        needle_c = condition.casefold() if condition is not None else None
        matched: list[ScientificClaim] = []
        for (payload_json,) in rows:
            claim = ScientificClaim.model_validate_json(payload_json)
            ct = claim.claim_tuple
            if needle_c is not None and needle_c not in ct.condition.casefold():
                continue
            if effect_direction is not None and ct.direction != effect_direction:
                continue
            matched.append(claim)

        return tuple(matched)

    # ------------------------------------------------------------------
    # EXP-C corpus-scale ingest: projection reads + single-transaction
    # batch commits. None of these hydrate ``papers.payload_json``
    # (``full_text``) for the whole corpus — topic-scoped claim/edge
    # loads and small derived columns only.
    # ------------------------------------------------------------------

    @staticmethod
    def _topic_placeholders(topics: Sequence[tuple[str, str]]) -> str:
        return " OR ".join(
            "(topic_i_key = ? AND topic_o_key = ?)" for _ in topics
        )

    @staticmethod
    def _topic_params(
        topics: Sequence[tuple[str, str]],
    ) -> list[object]:
        params: list[object] = []
        for topic_i, topic_o in topics:
            params.extend((topic_i, topic_o))
        return params

    def paper_ids_by_doi_keys(
        self, doi_keys: Sequence[str]
    ) -> dict[str, str]:
        """Map stored ``doi_key`` → ``paper_id`` for the given casefolded DOIs."""
        if not doi_keys:
            return {}
        placeholders = ", ".join("?" for _ in doi_keys)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT doi_key, paper_id FROM papers WHERE doi_key IN ({placeholders})",
                list(doi_keys),
            ).fetchall()
        return {str(doi_key): str(paper_id) for doi_key, paper_id in rows}

    def paper_ids_by_text_keys(
        self, text_keys: Sequence[str]
    ) -> dict[str, str]:
        """Map stored ``text_key`` fingerprint → ``paper_id`` (replay guard)."""
        if not text_keys:
            return {}
        placeholders = ", ".join("?" for _ in text_keys)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT text_key, paper_id FROM papers WHERE text_key IN ({placeholders})",
                list(text_keys),
            ).fetchall()
        return {str(text_key): str(paper_id) for text_key, paper_id in rows}

    def existing_paper_ids(self, paper_ids: Sequence[str]) -> set[str]:
        if not paper_ids:
            return set()
        placeholders = ", ".join("?" for _ in paper_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT paper_id FROM papers WHERE paper_id IN ({placeholders})",
                list(paper_ids),
            ).fetchall()
        return {str(row[0]) for row in rows}

    def claims_for_papers(self, paper_ids: Sequence[str]) -> tuple[ScientificClaim, ...]:
        """Claims owned by the given papers (payload hydration, bounded)."""
        if not paper_ids:
            return ()
        placeholders = ", ".join("?" for _ in paper_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM claims WHERE paper_id IN ({placeholders}) "
                "ORDER BY rowid",
                list(paper_ids),
            ).fetchall()
        return tuple(
            ScientificClaim.model_validate_json(row[0]) for row in rows
        )

    def topic_keys_for_papers(
        self, paper_ids: Sequence[str]
    ) -> set[tuple[str, str]]:
        """Distinct non-empty canonical topic keys of a paper set's claims."""
        if not paper_ids:
            return set()
        placeholders = ", ".join("?" for _ in paper_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT DISTINCT topic_i_key, topic_o_key FROM claims
                WHERE paper_id IN ({placeholders})
                  AND topic_i_key IS NOT NULL AND topic_i_key != ''
                  AND topic_o_key IS NOT NULL AND topic_o_key != ''
                """,
                list(paper_ids),
            ).fetchall()
        return {(str(i), str(o)) for i, o in rows}

    def claims_for_topics(
        self, topics: Sequence[tuple[str, str]]
    ) -> tuple[ScientificClaim, ...]:
        """All claims whose stored canonical topic key is in ``topics``.

        Chunked to stay under SQLite's bound-parameter limit; topics are
        (canonical intervention key, canonical outcome key) pairs.
        """
        claims: list[ScientificClaim] = []
        chunk_size = 200
        with self._connection() as conn:
            for start in range(0, len(topics), chunk_size):
                chunk = topics[start : start + chunk_size]
                rows = conn.execute(
                    f"SELECT payload_json FROM claims WHERE "
                    f"{self._topic_placeholders(chunk)} ORDER BY rowid",
                    self._topic_params(chunk),
                ).fetchall()
                claims.extend(
                    ScientificClaim.model_validate_json(row[0]) for row in rows
                )
        return tuple(claims)

    def edges_for_topics(
        self, topics: Sequence[tuple[str, str]]
    ) -> tuple[EvidenceEdge, ...]:
        edges: list[EvidenceEdge] = []
        chunk_size = 200
        with self._connection() as conn:
            for start in range(0, len(topics), chunk_size):
                chunk = topics[start : start + chunk_size]
                rows = conn.execute(
                    f"SELECT payload_json FROM edges WHERE "
                    f"{self._topic_placeholders(chunk)} ORDER BY rowid",
                    self._topic_params(chunk),
                ).fetchall()
                edges.extend(
                    EvidenceEdge.model_validate_json(row[0]) for row in rows
                )
        return tuple(edges)

    def papers_for_ids(self, paper_ids: Sequence[str]) -> tuple[Paper, ...]:
        """Full Paper rows for the given ids (bounded — topic-scoped callers)."""
        if not paper_ids:
            return ()
        placeholders = ", ".join("?" for _ in paper_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM papers WHERE paper_id IN ({placeholders}) "
                "ORDER BY rowid",
                list(paper_ids),
            ).fetchall()
        return tuple(Paper.model_validate_json(row[0]) for row in rows)

    def existing_claims_by_ids(
        self, claim_ids: Sequence[str]
    ) -> dict[str, ScientificClaim]:
        """Stored claims keyed by ``claim_id`` for collision checks."""
        if not claim_ids:
            return {}
        placeholders = ", ".join("?" for _ in claim_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM claims WHERE claim_id IN ({placeholders})",
                list(claim_ids),
            ).fetchall()
        return {
            claim.claim_id: claim
            for claim in (ScientificClaim.model_validate_json(r[0]) for r in rows)
        }

    def max_publication_year(self) -> int | None:
        """Corpus-wide recency reference for scoped consensus (``as_of_year``)."""
        with self._connection() as conn:
            row = conn.execute("SELECT MAX(publication_year) FROM papers").fetchone()
        value = row[0] if row else None
        return int(value) if value is not None else None

    def schema_version(self) -> int:
        """Stored ``PRAGMA user_version`` (read-only; no migration side effects
        beyond what construction already applied)."""
        with self._connection() as conn:
            row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else 0

    def counts(self) -> tuple[int, int, int]:
        """(papers, claims, edges) row counts for ``IngestSummary`` totals."""
        with self._connection() as conn:
            papers = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
            claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            edges = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return int(papers), int(claims), int(edges)

    def get_ingest_cursor(self, source: str) -> str | None:
        """Resume cursor for a connector source; ``None`` = no pull in flight."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT cursor FROM ingest_state WHERE source = ?", (source,)
            ).fetchone()
        return str(row[0]) if row else None

    @contextmanager
    def batch_transaction(self) -> Iterator[GraphBatch]:
        """Single SQLite transaction for one ingest batch.

        Paper upserts, claim replacement, the touched-topic edge diff, and
        ingest-cursor updates all commit or roll back together — a mid-batch
        crash leaves the resume cursor untouched so the pull restarts cleanly.
        """
        with self._connection() as conn:
            conn.execute("BEGIN")
            yield GraphBatch(conn, _keyer_from_rules_json(
                _stored_canonicalizer_rules(conn)
            ))


class GraphBatch:
    """Write surface inside ``GraphSQLiteStore.batch_transaction``.

    Every method executes immediately on the shared connection; nothing is
    visible outside the transaction until the context manager commits.
    """

    def __init__(
        self, conn: sqlite3.Connection, keyer: TopicKeyer | None = None
    ) -> None:
        self._conn = conn
        self._keyer = keyer or TopicKeyer()

    def upsert_papers(self, papers: Sequence[Paper]) -> None:
        self._conn.executemany(
            """
            INSERT OR REPLACE INTO papers
                (paper_id, payload_json, doi_key, text_key, publication_year,
                 pub_types_json, cited_by_count)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [_paper_column_values(paper) for paper in papers],
        )

    def delete_papers(self, paper_ids: Sequence[str]) -> None:
        """Remove stored papers and their claims (edges go via the topic diff)."""
        if not paper_ids:
            return
        placeholders = ", ".join("?" for _ in paper_ids)
        self._conn.execute(
            f"DELETE FROM claims WHERE paper_id IN ({placeholders})",
            list(paper_ids),
        )
        self._conn.execute(
            f"DELETE FROM papers WHERE paper_id IN ({placeholders})",
            list(paper_ids),
        )

    def replace_claims(
        self,
        paper_claims: Mapping[str, Sequence[ScientificClaim]],
    ) -> None:
        """Atomically replace the claim set of each listed paper."""
        paper_ids = list(paper_claims)
        if paper_ids:
            placeholders = ", ".join("?" for _ in paper_ids)
            self._conn.execute(
                f"DELETE FROM claims WHERE paper_id IN ({placeholders})",
                paper_ids,
            )
        rows: list[tuple[object, ...]] = []
        for claims in paper_claims.values():
            for claim in claims:
                rows.append(_claim_column_values(claim, self._keyer))
        if rows:
            self._conn.executemany(
                """
                INSERT INTO claims
                    (claim_id, paper_id, intervention, outcome, payload_json,
                     topic_i_key, topic_o_key)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    def replace_topic_edges(
        self,
        edges_by_topic: Mapping[tuple[str, str], Sequence[EvidenceEdge]],
    ) -> None:
        """Diff edges for the touched topics only — untouched topics keep
        their stored edges, which ``topic_edges_for_claims`` guarantees are
        byte-identical to a full ``build_edges`` rebuild."""
        for (topic_i, topic_o), edges in sorted(edges_by_topic.items()):
            self._conn.execute(
                "DELETE FROM edges WHERE topic_i_key = ? AND topic_o_key = ?",
                (topic_i, topic_o),
            )
            rows = [_edge_column_values(edge) for edge in edges]
            if rows:
                self._conn.executemany(
                    """
                    INSERT INTO edges
                        (edge_id, source_claim_id, target_claim_id, payload_json,
                         topic_i_key, topic_o_key)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def set_ingest_state(
        self,
        source: str,
        cursor: str,
        *,
        seen_keys: Sequence[str] = (),
        updated_at: str,
    ) -> None:
        """Upsert a source's resume cursor; empty ``cursor`` clears the row."""
        if not cursor:
            self._conn.execute(
                "DELETE FROM ingest_state WHERE source = ?", (source,)
            )
            return
        self._conn.execute(
            """
            INSERT OR REPLACE INTO ingest_state
                (source, cursor, seen_keys_json, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                source,
                cursor,
                json.dumps(list(seen_keys[-256:])),
                updated_at,
            ),
        )
