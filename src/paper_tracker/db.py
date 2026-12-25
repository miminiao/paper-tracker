import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(os.getenv("DATABASE_PATH", "/data/paper_tracker.db"))

DEFAULT_SETTINGS = {
    "daily_analysis_enabled": "1",
    "daily_push_enabled": "1",
    "analysis_cursor": "",
}

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db() -> None:
    schema = """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS papers (
        arxiv_id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        abstract TEXT NOT NULL,
        authors_json TEXT NOT NULL,
        published_at TEXT NOT NULL,
        updated_at TEXT,
        categories_json TEXT NOT NULL,
        matched_queries_json TEXT NOT NULL,
        url TEXT NOT NULL,
        pdf_url TEXT NOT NULL,
        comment TEXT NOT NULL DEFAULT '',
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS analyses (
        arxiv_id TEXT PRIMARY KEY REFERENCES papers(arxiv_id) ON DELETE CASCADE,
        score INTEGER NOT NULL,
        priority TEXT NOT NULL,
        topic_tags_json TEXT NOT NULL,
        one_line_summary TEXT NOT NULL,
        technical_contribution TEXT NOT NULL,
        cad_product_implication TEXT NOT NULL,
        engineering_readiness TEXT NOT NULL,
        follow_up TEXT NOT NULL,
        reason TEXT NOT NULL,
        code_status TEXT NOT NULL DEFAULT 'not_checked',
        code_resources_json TEXT NOT NULL DEFAULT '[]',
        dataset_status TEXT NOT NULL DEFAULT 'not_checked',
        dataset_resources_json TEXT NOT NULL DEFAULT '[]',
        resource_check_scope TEXT NOT NULL DEFAULT 'not_checked',
        model TEXT NOT NULL,
        analysis_source TEXT NOT NULL,
        analyzed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        payload_json TEXT NOT NULL DEFAULT '{}',
        dedupe_key TEXT UNIQUE,
        attempts INTEGER NOT NULL DEFAULT 0,
        progress_current INTEGER NOT NULL DEFAULT 0,
        progress_total INTEGER NOT NULL DEFAULT 0,
        message TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        next_attempt_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs(status, next_attempt_at, id);
    CREATE TABLE IF NOT EXISTS deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        period_key TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL DEFAULT 'pending',
        payload_json TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at TEXT NOT NULL,
        last_error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        sent_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_deliveries_ready ON deliveries(status, next_attempt_at, id);
    CREATE TABLE IF NOT EXISTS webhooks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        format TEXT NOT NULL DEFAULT 'generic',
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS webhook_deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        delivery_id INTEGER NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
        webhook_id INTEGER NOT NULL,
        webhook_name TEXT NOT NULL,
        webhook_url TEXT NOT NULL,
        webhook_format TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at TEXT NOT NULL,
        last_error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        sent_at TEXT,
        UNIQUE(delivery_id, webhook_id)
    );
    CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_ready
        ON webhook_deliveries(status,next_attempt_at,id);
    CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_webhook
        ON webhook_deliveries(webhook_id,status,id);
    CREATE TABLE IF NOT EXISTS delivery_items (
        delivery_id INTEGER NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
        arxiv_id TEXT NOT NULL REFERENCES papers(arxiv_id) ON DELETE CASCADE,
        PRIMARY KEY(delivery_id, arxiv_id)
    );
    CREATE TABLE IF NOT EXISTS kg_nodes (
        node_id TEXT PRIMARY KEY,
        node_type TEXT NOT NULL,
        name TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        metadata_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS kg_edges (
        edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id TEXT NOT NULL REFERENCES kg_nodes(node_id) ON DELETE CASCADE,
        target_id TEXT NOT NULL REFERENCES kg_nodes(node_id) ON DELETE CASCADE,
        relation TEXT NOT NULL,
        source_arxiv_id TEXT NOT NULL REFERENCES papers(arxiv_id) ON DELETE CASCADE,
        evidence TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        UNIQUE(source_id,target_id,relation,source_arxiv_id)
    );
    CREATE INDEX IF NOT EXISTS idx_kg_edges_source ON kg_edges(source_arxiv_id);
    CREATE TABLE IF NOT EXISTS news_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT NOT NULL UNIQUE,
        title_hash TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        source_names_json TEXT NOT NULL DEFAULT '[]',
        source_feed_urls_json TEXT NOT NULL DEFAULT '[]',
        published_at TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT '',
        relevance_score INTEGER NOT NULL DEFAULT 0,
        mention_count INTEGER NOT NULL DEFAULT 1,
        ai_cluster_id TEXT NOT NULL DEFAULT '',
        ai_cluster_label TEXT NOT NULL DEFAULT '',
        ai_cluster_summary TEXT NOT NULL DEFAULT '',
        ai_analysis_at TEXT NOT NULL DEFAULT '',
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_news_rank ON news_items(relevance_score DESC,published_at DESC);
    CREATE TABLE IF NOT EXISTS news_digests (
        date_key TEXT PRIMARY KEY,
        overview TEXT NOT NULL DEFAULT '',
        clusters_json TEXT NOT NULL DEFAULT '[]',
        signals_json TEXT NOT NULL DEFAULT '[]',
        watch_items_json TEXT NOT NULL DEFAULT '[]',
        cad_implications_json TEXT NOT NULL DEFAULT '[]',
        model TEXT NOT NULL DEFAULT '',
        article_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    """
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(schema)
        paper_columns = {row["name"] for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
        if "comment" not in paper_columns:
            conn.execute("ALTER TABLE papers ADD COLUMN comment TEXT NOT NULL DEFAULT ''")
        analysis_columns = {row["name"] for row in conn.execute("PRAGMA table_info(analyses)").fetchall()}
        analysis_migrations = {
            "code_status": "TEXT NOT NULL DEFAULT 'not_checked'",
            "code_resources_json": "TEXT NOT NULL DEFAULT '[]'",
            "dataset_status": "TEXT NOT NULL DEFAULT 'not_checked'",
            "dataset_resources_json": "TEXT NOT NULL DEFAULT '[]'",
            "resource_check_scope": "TEXT NOT NULL DEFAULT 'not_checked'",
        }
        for column, declaration in analysis_migrations.items():
            if column not in analysis_columns:
                conn.execute(f"ALTER TABLE analyses ADD COLUMN {column} {declaration}")
        stamp = now_iso()
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key,value,updated_at) VALUES(?,?,?)",
                (key, value, stamp),
            )
        # Import legacy environment settings exactly once, so existing installations
        # keep their current destination after moving webhook management into the UI.
        migrated = conn.execute(
            "SELECT value FROM settings WHERE key='webhook_legacy_imported'"
        ).fetchone()
        if migrated is None:
            legacy_url = os.getenv("WEBHOOK_URL", "").strip()
            legacy_format = os.getenv("WEBHOOK_FORMAT", "generic").strip().lower() or "generic"
            if legacy_url and legacy_format in {"generic", "feishu", "wecom", "welink"}:
                conn.execute(
                    """INSERT INTO webhooks(name,url,format,enabled,created_at,updated_at)
                       VALUES(?,?,?,?,?,?)""",
                    ("从旧环境配置导入", legacy_url, legacy_format, 1, stamp, stamp),
                )
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES('webhook_legacy_imported','1',?)",
                (stamp,),
            )
        targets_migrated = conn.execute(
            "SELECT value FROM settings WHERE key='webhook_targets_migrated'"
        ).fetchone()
        if targets_migrated is None:
            active_webhooks = conn.execute(
                "SELECT * FROM webhooks WHERE enabled=1 ORDER BY id"
            ).fetchall()
            legacy_deliveries = conn.execute(
                """SELECT id,status,attempts,next_attempt_at,last_error,created_at,sent_at
                   FROM deliveries WHERE status IN ('pending','sending','sent') ORDER BY id"""
            ).fetchall()
            for delivery in legacy_deliveries:
                for webhook in active_webhooks:
                    migrated_status = "sent" if delivery["status"] == "sent" else "pending"
                    conn.execute(
                        """INSERT OR IGNORE INTO webhook_deliveries(
                             delivery_id,webhook_id,webhook_name,webhook_url,webhook_format,
                             status,attempts,next_attempt_at,last_error,created_at,sent_at
                           ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            delivery["id"], webhook["id"], webhook["name"], webhook["url"],
                            webhook["format"], migrated_status, delivery["attempts"],
                            delivery["next_attempt_at"], delivery["last_error"],
                            delivery["created_at"], delivery["sent_at"] if migrated_status == "sent" else None,
                        ),
                    )
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES('webhook_targets_migrated','1',?)",
                (stamp,),
            )
        news_columns = {row["name"] for row in conn.execute("PRAGMA table_info(news_items)").fetchall()}
        news_migrations = {
            "ai_cluster_id": "TEXT NOT NULL DEFAULT ''",
            "ai_cluster_label": "TEXT NOT NULL DEFAULT ''",
            "ai_cluster_summary": "TEXT NOT NULL DEFAULT ''",
            "ai_analysis_at": "TEXT NOT NULL DEFAULT ''",
        }
        for column, declaration in news_migrations.items():
            if column not in news_columns:
                conn.execute(f"ALTER TABLE news_items ADD COLUMN {column} {declaration}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_news_cluster ON news_items(ai_cluster_id,published_at DESC)")
    rebuild_knowledge_graph()



def store_news_items(items: list[dict[str, Any]]) -> dict[str, int]:
    inserted = 0
    updated = 0
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for item in items:
            title_hash = str(item.get("title_hash") or "").strip()
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not title_hash or not url or not title:
                continue
            row = conn.execute(
                "SELECT * FROM news_items WHERE title_hash=? OR url=? LIMIT 1",
                (title_hash, url),
            ).fetchone()
            if row:
                names = set(json.loads(row["source_names_json"] or "[]"))
                feeds = set(json.loads(row["source_feed_urls_json"] or "[]"))
                names.add(str(item.get("source_name") or "未知来源"))
                feeds.add(str(item.get("source_feed_url") or ""))
                names.discard("")
                feeds.discard("")
                summary = str(item.get("summary") or "")
                old_summary = str(row["summary"] or "")
                if len(summary) > len(old_summary):
                    old_summary = summary[:5000]
                published = str(item.get("published_at") or row["published_at"] or "")
                if row["published_at"] and published and published < row["published_at"]:
                    published = row["published_at"]
                conn.execute(
                    """UPDATE news_items SET summary=?,source_names_json=?,source_feed_urls_json=?,
                       published_at=?,category=CASE WHEN ?>relevance_score THEN ? ELSE category END,
                       relevance_score=MAX(relevance_score,?),mention_count=?,last_seen_at=? WHERE id=?""",
                    (
                        old_summary, json.dumps(sorted(names), ensure_ascii=False),
                        json.dumps(sorted(feeds), ensure_ascii=False), published,
                        int(item.get("relevance_score") or 0), str(item.get("category") or ""),
                        int(item.get("relevance_score") or 0), max(1, len(names)), stamp, row["id"],
                    ),
                )
                updated += 1
            else:
                conn.execute(
                    """INSERT OR IGNORE INTO news_items(
                       url,title_hash,title,summary,source_names_json,source_feed_urls_json,
                       published_at,category,relevance_score,mention_count,first_seen_at,last_seen_at
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        url, title_hash, title[:1000], str(item.get("summary") or "")[:5000],
                        json.dumps([str(item.get("source_name") or "未知来源")], ensure_ascii=False),
                        json.dumps([str(item.get("source_feed_url") or "")] if item.get("source_feed_url") else [], ensure_ascii=False),
                        str(item.get("published_at") or ""), str(item.get("category") or ""),
                        int(item.get("relevance_score") or 0), 1, stamp, stamp,
                    ),
                )
                if conn.execute("SELECT changes()").fetchone()[0]:
                    inserted += 1
        conn.commit()
    return {"inserted": inserted, "updated": updated}


def list_news(
    page: int = 1, page_size: int = 30, query: str = "", category: str = "",
) -> dict[str, Any]:
    clauses = []
    params: list[Any] = []
    if query:
        clauses.append("(title LIKE ? OR summary LIKE ? OR source_names_json LIKE ?)")
        term = "%" + query + "%"
        params.extend([term, term, term])
    if category:
        clauses.append("category=?")
        params.append(category)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    offset = (page - 1) * page_size
    with connect() as conn:
        total = conn.execute("SELECT COUNT(*) AS n FROM news_items" + where, params).fetchone()["n"]
        rows = conn.execute(
            """SELECT *,
                 MIN(100,relevance_score
                   + CASE WHEN mention_count>1 THEN MIN(15,(mention_count-1)*5) ELSE 0 END
                   + CASE WHEN julianday('now')-julianday(published_at)<1 THEN 12
                          WHEN julianday('now')-julianday(published_at)<7 THEN 7
                          WHEN julianday('now')-julianday(published_at)<30 THEN 2 ELSE 0 END
                 ) AS hot_score
               FROM news_items""" + where + " ORDER BY hot_score DESC,published_at DESC,id DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
        categories = conn.execute(
            "SELECT category,COUNT(*) AS total FROM news_items GROUP BY category ORDER BY total DESC,category"
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["source_names"] = json.loads(item.pop("source_names_json") or "[]")
        item["source_feed_urls"] = json.loads(item.pop("source_feed_urls_json") or "[]")
        result.append(item)
    return {
        "items": result, "total": total, "page": page, "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "categories": [{"category": row["category"], "total": row["total"]} for row in categories],
    }




def get_papers_needing_resource_check(limit: int = 500) -> list[dict[str, Any]]:
    """Return analysed papers whose open-resource fields still need a first pass."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT p.*,a.score,a.priority,a.topic_tags_json,a.code_status,a.code_resources_json,
                      a.dataset_status,a.dataset_resources_json,a.resource_check_scope,
                      a.model,a.analysis_source,a.analyzed_at
               FROM papers p JOIN analyses a ON a.arxiv_id=p.arxiv_id
               WHERE a.code_status='not_checked' OR a.dataset_status='not_checked'
               ORDER BY p.published_at DESC LIMIT ?""",
            (max(1, min(10000, limit)),),
        ).fetchall()
    return [_paper_from_row(row) for row in rows]


def update_paper_comments(comments: dict[str, str]) -> int:
    """Refresh author comments without overwriting stored matching-query metadata."""
    if not comments:
        return 0
    with connect() as conn:
        conn.executemany(
            "UPDATE papers SET comment=?,last_seen_at=? WHERE arxiv_id=?",
            [(str(comment or "")[:3000], now_iso(), arxiv_id) for arxiv_id, comment in comments.items()],
        )
        return conn.total_changes


def save_resource_check(arxiv_id: str, item: dict[str, Any]) -> None:
    """Update only resource-check fields; preserve the original paper scoring and analysis."""
    with connect() as conn:
        conn.execute(
            """UPDATE analyses SET code_status=?,code_resources_json=?,dataset_status=?,
               dataset_resources_json=?,resource_check_scope=? WHERE arxiv_id=?""",
            (
                str(item.get("code_status", "uncertain")),
                json.dumps(item.get("code_resources", []), ensure_ascii=False),
                str(item.get("dataset_status", "uncertain")),
                json.dumps(item.get("dataset_resources", []), ensure_ascii=False),
                str(item.get("resource_check_scope", "arxiv_metadata")),
                arxiv_id,
            ),
        )
        row = conn.execute(
            """SELECT p.title,p.url,a.topic_tags_json,a.code_resources_json,a.dataset_resources_json
               FROM papers p JOIN analyses a ON a.arxiv_id=p.arxiv_id WHERE p.arxiv_id=?""",
            (arxiv_id,),
        ).fetchone()
        if row:
            _sync_knowledge_graph_conn(
                conn, arxiv_id, row["title"], row["url"],
                {
                    "topic_tags": json.loads(row["topic_tags_json"] or "[]"),
                    "code_resources": json.loads(row["code_resources_json"] or "[]"),
                    "dataset_resources": json.loads(row["dataset_resources_json"] or "[]"),
                },
            )


def get_recent_news_for_ai(limit: int = 80, lookback_hours: int = 36) -> list[dict[str, Any]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=max(1, min(168, lookback_hours)))).isoformat()
    with connect() as conn:
        rows = conn.execute(
            """SELECT id,url,title,summary,source_names_json,published_at,category,
                      relevance_score,mention_count
               FROM news_items
               WHERE (published_at>=? OR (published_at='' AND last_seen_at>=?))
               ORDER BY relevance_score DESC,published_at DESC,last_seen_at DESC LIMIT ?""",
            (cutoff, cutoff, max(1, min(300, limit))),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["source_names"] = json.loads(item.pop("source_names_json") or "[]")
        result.append(item)
    return result


def save_news_digest(
    date_key: str,
    digest: dict[str, Any],
    model: str,
    article_count: int,
) -> None:
    stamp = now_iso()
    clusters = digest.get("clusters") if isinstance(digest.get("clusters"), list) else []
    article_ids = []
    for value in digest.get("article_ids") or []:
        try:
            article_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT clusters_json,signals_json FROM news_digests WHERE date_key=?",
            (date_key,),
        ).fetchone()
        if previous:
            for field in ("clusters_json", "signals_json"):
                try:
                    previous_items = json.loads(previous[field] or "[]")
                except (TypeError, json.JSONDecodeError):
                    previous_items = []
                for value in previous_items:
                    if not isinstance(value, dict):
                        continue
                    for raw_id in value.get("article_ids") or []:
                        try:
                            article_ids.append(int(raw_id))
                        except (TypeError, ValueError):
                            continue
        article_ids = sorted(set(article_ids))
        if article_ids:
            placeholders = ",".join("?" for _ in article_ids)
            conn.execute(
                f"UPDATE news_items SET ai_cluster_id='',ai_cluster_label='',ai_cluster_summary='',ai_analysis_at='' WHERE id IN ({placeholders})",
                article_ids,
            )
        conn.execute(
            """INSERT INTO news_digests(
                 date_key,overview,clusters_json,signals_json,watch_items_json,
                 cad_implications_json,model,article_count,created_at
               ) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(date_key) DO UPDATE SET
                 overview=excluded.overview,clusters_json=excluded.clusters_json,
                 signals_json=excluded.signals_json,watch_items_json=excluded.watch_items_json,
                 cad_implications_json=excluded.cad_implications_json,model=excluded.model,
                 article_count=excluded.article_count,created_at=excluded.created_at""",
            (
                date_key, str(digest.get("overview") or ""),
                json.dumps(clusters, ensure_ascii=False),
                json.dumps(digest.get("signals") or [], ensure_ascii=False),
                json.dumps(digest.get("watch_items") or [], ensure_ascii=False),
                json.dumps(digest.get("cad_implications") or [], ensure_ascii=False),
                model, max(0, int(article_count)), stamp,
            ),
        )
        for cluster in clusters:
            if not isinstance(cluster, dict):
                continue
            cluster_id = str(cluster.get("id") or "")[:80]
            label = str(cluster.get("label") or "")[:120]
            summary = str(cluster.get("summary") or "")[:1200]
            for article_id in cluster.get("article_ids") or []:
                try:
                    article_id = int(article_id)
                except (TypeError, ValueError):
                    continue
                conn.execute(
                    """UPDATE news_items SET ai_cluster_id=?,ai_cluster_label=?,
                       ai_cluster_summary=?,ai_analysis_at=? WHERE id=?""",
                    (cluster_id, label, summary, stamp, article_id),
                )
        conn.commit()


def _digest_from_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    for source, target in (
        ("clusters_json", "clusters"),
        ("signals_json", "signals"),
        ("watch_items_json", "watch_items"),
        ("cad_implications_json", "cad_implications"),
    ):
        item[target] = json.loads(item.pop(source) or "[]")
    return item


def _attach_digest_articles(conn: sqlite3.Connection, digest: dict[str, Any]) -> dict[str, Any]:
    ids = set()
    for collection in ("clusters", "signals"):
        for item in digest.get(collection) or []:
            if isinstance(item, dict):
                for value in item.get("article_ids") or []:
                    try:
                        ids.add(int(value))
                    except (TypeError, ValueError):
                        continue
    if not ids:
        return digest
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id,title,url,source_names_json,published_at FROM news_items WHERE id IN ({placeholders})",
        sorted(ids),
    ).fetchall()
    articles = {}
    for row in rows:
        source = dict(row)
        source["source_names"] = json.loads(source.pop("source_names_json") or "[]")
        articles[source["id"]] = source
    for collection in ("clusters", "signals"):
        for item in digest.get(collection) or []:
            if isinstance(item, dict):
                item["articles"] = [
                    articles[article_id]
                    for article_id in item.get("article_ids") or []
                    if article_id in articles
                ]
    return digest


def get_news_digest(date_key: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM news_digests WHERE date_key=?", (date_key,)).fetchone()
        return _attach_digest_articles(conn, _digest_from_row(row)) if row else None


def get_latest_news_digest() -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM news_digests ORDER BY date_key DESC LIMIT 1").fetchone()
        return _attach_digest_articles(conn, _digest_from_row(row)) if row else None


def get_setting(key: str, default: str = "") -> str:
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else default

def get_settings() -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute("SELECT key,value FROM settings").fetchall()
    values = {row["key"]: row["value"] for row in rows}
    return {
        "daily_analysis_enabled": values.get("daily_analysis_enabled", "1") == "1",
        "daily_push_enabled": values.get("daily_push_enabled", "1") == "1",
        "analysis_cursor": values.get("analysis_cursor") or None,
    }

def update_settings(values: dict[str, bool]) -> dict[str, Any]:
    allowed = {"daily_analysis_enabled", "daily_push_enabled"}
    unknown = set(values) - allowed
    if unknown:
        raise ValueError("Unsupported settings: " + ", ".join(sorted(unknown)))
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for key, value in values.items():
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                (key, "1" if value else "0", stamp),
            )
        conn.commit()
    return get_settings()

def set_analysis_cursor(value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings(key,value,updated_at) VALUES('analysis_cursor',?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (value, now_iso()),
        )


def _graph_node_id(node_type: str, identity: str) -> str:
    digest = hashlib.sha256(identity.strip().lower().encode("utf-8")).hexdigest()[:24]
    return f"{node_type}:{digest}"


def _upsert_graph_node(
    conn: sqlite3.Connection,
    node_id: str,
    node_type: str,
    name: str,
    url: str = "",
    metadata: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """INSERT INTO kg_nodes(node_id,node_type,name,url,metadata_json,updated_at)
           VALUES(?,?,?,?,?,?)
           ON CONFLICT(node_id) DO UPDATE SET
             name=excluded.name,url=excluded.url,metadata_json=excluded.metadata_json,
             updated_at=excluded.updated_at""",
        (node_id, node_type, name[:500], url[:2000], json.dumps(metadata or {}, ensure_ascii=False), now_iso()),
    )


def _sync_knowledge_graph_conn(
    conn: sqlite3.Connection,
    arxiv_id: str,
    title: str,
    paper_url: str,
    analysis: dict[str, Any],
) -> None:
    paper_node = "paper:" + arxiv_id
    _upsert_graph_node(conn, paper_node, "paper", title, paper_url, {"arxiv_id": arxiv_id})
    conn.execute("DELETE FROM kg_edges WHERE source_arxiv_id=?", (arxiv_id,))

    def add_edge(node_id: str, node_type: str, name: str, relation: str, url: str = "", evidence: str = "") -> None:
        conn.execute(
            """INSERT INTO kg_edges(source_id,target_id,relation,source_arxiv_id,evidence,updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(source_id,target_id,relation,source_arxiv_id)
               DO UPDATE SET evidence=excluded.evidence,updated_at=excluded.updated_at""",
            (paper_node, node_id, relation, arxiv_id, evidence[:1000], now_iso()),
        )

    tags = analysis.get("topic_tags") or []
    if isinstance(tags, list):
        for tag in tags[:12]:
            name = str(tag).strip()
            if not name:
                continue
            node_id = _graph_node_id("topic", name)
            _upsert_graph_node(conn, node_id, "topic", name)
            add_edge(node_id, "topic", name, "about_topic", evidence="AI 分析主题标签")

    for kind, relation in (("code", "has_code"), ("dataset", "uses_dataset")):
        resources = analysis.get(f"{kind}_resources") or []
        if not isinstance(resources, list):
            continue
        for resource in resources[:10]:
            if not isinstance(resource, dict):
                continue
            name = str(resource.get("name") or resource.get("url") or "").strip()
            url = str(resource.get("url") or "").strip()
            if not name and not url:
                continue
            identity = url or name
            node_id = _graph_node_id(kind, identity)
            metadata = {"evidence": str(resource.get("evidence") or "")[:1000]}
            _upsert_graph_node(conn, node_id, kind, name or url, url, metadata)
            add_edge(node_id, kind, name or url, relation, url, metadata["evidence"])


def rebuild_knowledge_graph() -> None:
    """Rebuild graph links at startup so legacy analyses are represented too."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT p.arxiv_id,p.title,p.url,a.topic_tags_json,a.code_resources_json,
                      a.dataset_resources_json
               FROM papers p JOIN analyses a ON a.arxiv_id=p.arxiv_id"""
        ).fetchall()
        for row in rows:
            analysis = {
                "topic_tags": json.loads(row["topic_tags_json"] or "[]"),
                "code_resources": json.loads(row["code_resources_json"] or "[]"),
                "dataset_resources": json.loads(row["dataset_resources_json"] or "[]"),
            }
            _sync_knowledge_graph_conn(conn, row["arxiv_id"], row["title"], row["url"], analysis)


def get_knowledge_graph(limit: int = 160) -> dict[str, Any]:
    edge_limit = max(1, min(1000, limit * 5))
    with connect() as conn:
        edges = conn.execute(
            """SELECT source_id,target_id,relation,source_arxiv_id,evidence
               FROM kg_edges ORDER BY updated_at DESC,edge_id DESC LIMIT ?""",
            (edge_limit,),
        ).fetchall()
        node_ids = sorted({row["source_id"] for row in edges} | {row["target_id"] for row in edges})
        if not node_ids:
            return {"nodes": [], "edges": [], "counts": {"nodes": 0, "edges": 0}}
        placeholders = ",".join("?" for _ in node_ids)
        rows = conn.execute(
            f"SELECT node_id,node_type,name,url,metadata_json FROM kg_nodes WHERE node_id IN ({placeholders})",
            node_ids,
        ).fetchall()
    nodes = []
    for row in rows:
        nodes.append({
            "id": row["node_id"], "type": row["node_type"], "name": row["name"],
            "url": row["url"], "metadata": json.loads(row["metadata_json"] or "{}"),
        })
    edge_items = [dict(row) for row in edges]
    return {
        "nodes": nodes,
        "edges": edge_items,
        "counts": {"nodes": len(nodes), "edges": len(edge_items)},
        "truncated": len(edge_items) >= edge_limit,
    }


def upsert_papers(papers: list[dict[str, Any]]) -> None:
    if not papers:
        return
    stamp = now_iso()
    rows = []
    for paper in papers:
        rows.append((
            paper["arxiv_id"], paper["title"], paper["abstract"],
            json.dumps(paper.get("authors", []), ensure_ascii=False),
            paper.get("published", ""), paper.get("updated"),
            json.dumps(paper.get("categories", []), ensure_ascii=False),
            json.dumps(paper.get("matched_queries", []), ensure_ascii=False),
            paper["url"], paper["pdf_url"], paper.get("comment", ""), stamp, stamp,
        ))
    with connect() as conn:
        conn.executemany(
            """INSERT INTO papers(
                arxiv_id,title,abstract,authors_json,published_at,updated_at,
                categories_json,matched_queries_json,url,pdf_url,comment,first_seen_at,last_seen_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(arxiv_id) DO UPDATE SET
                title=excluded.title, abstract=excluded.abstract, authors_json=excluded.authors_json,
                published_at=excluded.published_at, updated_at=excluded.updated_at,
                categories_json=excluded.categories_json, matched_queries_json=excluded.matched_queries_json,
                url=excluded.url, pdf_url=excluded.pdf_url, comment=excluded.comment,
                last_seen_at=excluded.last_seen_at""",
            rows,
        )

def get_unanalyzed_papers(arxiv_ids: list[str]) -> list[dict[str, Any]]:
    if not arxiv_ids:
        return []
    placeholders = ",".join("?" for _ in arxiv_ids)
    with connect() as conn:
        rows = conn.execute(
            f"""SELECT p.* FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id
                WHERE p.arxiv_id IN ({placeholders}) AND a.arxiv_id IS NULL
                ORDER BY p.published_at ASC""",
            arxiv_ids,
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["authors"] = json.loads(item.pop("authors_json"))
        item["categories"] = json.loads(item.pop("categories_json"))
        item["matched_queries"] = json.loads(item.pop("matched_queries_json"))
        item["published"] = item.pop("published_at")
        result.append(item)
    return result

def get_all_unanalyzed_papers() -> list[dict[str, Any]]:
    """Return every stored paper that does not yet have an analysis."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT p.* FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id
               WHERE a.arxiv_id IS NULL ORDER BY p.published_at ASC"""
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["authors"] = json.loads(item.pop("authors_json"))
        item["categories"] = json.loads(item.pop("categories_json"))
        item["matched_queries"] = json.loads(item.pop("matched_queries_json"))
        item["published"] = item.pop("published_at")
        result.append(item)
    return result


def save_analysis(arxiv_id: str, item: dict[str, Any], model: str, source: str) -> None:
    score = max(0, min(10, int(item.get("relevance_score", 0))))
    priority = "P0" if score >= 9 else "P1" if score >= 7 else "P2" if score >= 5 else "不推送"
    with connect() as conn:
        conn.execute(
            """INSERT INTO analyses(
                arxiv_id,score,priority,topic_tags_json,one_line_summary,technical_contribution,
                cad_product_implication,engineering_readiness,follow_up,reason,
                code_status,code_resources_json,dataset_status,dataset_resources_json,resource_check_scope,
                model,analysis_source,analyzed_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(arxiv_id) DO UPDATE SET
                score=excluded.score,priority=excluded.priority,topic_tags_json=excluded.topic_tags_json,
                one_line_summary=excluded.one_line_summary,technical_contribution=excluded.technical_contribution,
                cad_product_implication=excluded.cad_product_implication,
                engineering_readiness=excluded.engineering_readiness,follow_up=excluded.follow_up,
                reason=excluded.reason,code_status=excluded.code_status,
                code_resources_json=excluded.code_resources_json,dataset_status=excluded.dataset_status,
                dataset_resources_json=excluded.dataset_resources_json,resource_check_scope=excluded.resource_check_scope,
                model=excluded.model,analysis_source=excluded.analysis_source,analyzed_at=excluded.analyzed_at""",
            (
                arxiv_id, score, priority,
                json.dumps(item.get("topic_tags", []), ensure_ascii=False),
                str(item.get("one_line_summary", "")),
                str(item.get("technical_contribution", "")),
                str(item.get("cad_product_implication", "")),
                str(item.get("engineering_readiness", "摘要未说明")),
                str(item.get("follow_up", "")),
                str(item.get("reason", "")),
                str(item.get("code_status", "not_checked")),
                json.dumps(item.get("code_resources", []), ensure_ascii=False),
                str(item.get("dataset_status", "not_checked")),
                json.dumps(item.get("dataset_resources", []), ensure_ascii=False),
                str(item.get("resource_check_scope", "not_checked")),
                model, source, now_iso(),
            ),
        )
        paper_row = conn.execute("SELECT title,url FROM papers WHERE arxiv_id=?", (arxiv_id,)).fetchone()
        if paper_row:
            _sync_knowledge_graph_conn(conn, arxiv_id, paper_row["title"], paper_row["url"], item)

def _paper_from_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["authors"] = json.loads(item.pop("authors_json"))
    item["categories"] = json.loads(item.pop("categories_json"))
    item["matched_queries"] = json.loads(item.pop("matched_queries_json"))
    item["topic_tags"] = json.loads(item.pop("topic_tags_json")) if item.get("topic_tags_json") else []
    code_json = item.pop("code_resources_json", "[]")
    dataset_json = item.pop("dataset_resources_json", "[]")
    item["code_resources"] = json.loads(code_json) if code_json else []
    item["dataset_resources"] = json.loads(dataset_json) if dataset_json else []
    item["code_status"] = item.get("code_status") or "not_checked"
    item["dataset_status"] = item.get("dataset_status") or "not_checked"
    item["resource_check_scope"] = item.get("resource_check_scope") or "not_checked"
    item["published"] = item.pop("published_at")
    item["score"] = item.pop("score", None)
    return item

def get_qualified_analyses(
    arxiv_ids: list[str],
    min_score: int = 5,
    analyzed_since: str | None = None,
    analysis_source: str | None = None,
) -> list[dict[str, Any]]:
    if not arxiv_ids:
        return []
    placeholders = ",".join("?" for _ in arxiv_ids)
    with connect() as conn:
        rows = conn.execute(
            f"""SELECT p.*, a.score,a.priority,a.topic_tags_json,a.one_line_summary,
                       a.technical_contribution,a.cad_product_implication,a.engineering_readiness,
                       a.follow_up,a.reason,a.code_status,a.code_resources_json,a.dataset_status,
                       a.dataset_resources_json,a.resource_check_scope,a.model,a.analysis_source,a.analyzed_at
                FROM papers p JOIN analyses a ON a.arxiv_id=p.arxiv_id
                WHERE p.arxiv_id IN ({placeholders}) AND a.score>=?
                  AND (? IS NULL OR a.analyzed_at>=?)
                  AND (? IS NULL OR a.analysis_source=?)
                ORDER BY a.score DESC,p.published_at DESC""",
            [*arxiv_ids, min_score, analyzed_since, analyzed_since, analysis_source, analysis_source],
        ).fetchall()
    return [_paper_from_row(row) for row in rows]

def _webhook_from_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["enabled"] = bool(item.get("enabled", 0))
    return item


def list_webhooks() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM webhooks ORDER BY id").fetchall()
    return [_webhook_from_row(row) for row in rows]


def get_webhook(webhook_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM webhooks WHERE id=?", (webhook_id,)).fetchone()
    return _webhook_from_row(row) if row else None


def save_webhook(
    name: str, url: str, fmt: str, enabled: bool, webhook_id: int | None = None,
) -> dict[str, Any]:
    allowed = {"generic", "feishu", "wecom", "welink"}
    name = str(name or "").strip()[:120]
    url = str(url or "").strip()[:2000]
    fmt = str(fmt or "generic").strip().lower()
    if not name:
        raise ValueError("Webhook 名称不能为空")
    if not url.startswith(("https://", "http://")):
        raise ValueError("Webhook URL 必须以 http:// 或 https:// 开头")
    if fmt not in allowed:
        raise ValueError("Webhook 格式必须是 generic、feishu、wecom 或 welink")
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if webhook_id is None:
            cursor = conn.execute(
                """INSERT INTO webhooks(name,url,format,enabled,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                (name, url, fmt, 1 if enabled else 0, stamp, stamp),
            )
            webhook_id = int(cursor.lastrowid)
        else:
            cursor = conn.execute(
                """UPDATE webhooks SET name=?,url=?,format=?,enabled=?,updated_at=?
                   WHERE id=?""",
                (name, url, fmt, 1 if enabled else 0, stamp, webhook_id),
            )
            if cursor.rowcount == 0:
                raise KeyError("Webhook 不存在")
            # Pending attempts use the latest settings; sent history remains a snapshot.
            conn.execute(
                """UPDATE webhook_deliveries
                   SET webhook_name=?,webhook_url=?,webhook_format=?
                   WHERE webhook_id=? AND status='pending'""",
                (name, url, fmt, webhook_id),
            )
        row = conn.execute("SELECT * FROM webhooks WHERE id=?", (webhook_id,)).fetchone()
        return _webhook_from_row(row)


def _refresh_delivery_status_conn(
    conn: sqlite3.Connection, delivery_id: int, stamp: str | None = None,
) -> None:
    stamp = stamp or now_iso()
    counts = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status NOT IN ('sent','skipped') THEN 1 ELSE 0 END) AS unfinished,
                  SUM(CASE WHEN status='sending' THEN 1 ELSE 0 END) AS sending
           FROM webhook_deliveries WHERE delivery_id=?""",
        (delivery_id,),
    ).fetchone()
    total = int(counts["total"] or 0)
    unfinished = int(counts["unfinished"] or 0)
    sending = int(counts["sending"] or 0)
    if total == 0 or unfinished > 0:
        status = "sending" if sending else "pending"
        conn.execute(
            "UPDATE deliveries SET status=?,sent_at=NULL WHERE id=?",
            (status, delivery_id),
        )
    else:
        conn.execute(
            "UPDATE deliveries SET status='sent',sent_at=?,last_error='' WHERE id=?",
            (stamp, delivery_id),
        )


def delete_webhook(webhook_id: int) -> bool:
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT id FROM webhooks WHERE id=?", (webhook_id,)).fetchone()
        if not row:
            return False
        affected = conn.execute(
            "SELECT DISTINCT delivery_id FROM webhook_deliveries WHERE webhook_id=?",
            (webhook_id,),
        ).fetchall()
        conn.execute(
            """UPDATE webhook_deliveries
               SET status='skipped',last_error='Webhook 已删除，不再发送'
               WHERE webhook_id=? AND status NOT IN ('sent','skipped')""",
            (webhook_id,),
        )
        # Keep delivery snapshots for audit logs; they intentionally have no FK to webhooks.
        conn.execute("DELETE FROM webhooks WHERE id=?", (webhook_id,))
        for item in affected:
            _refresh_delivery_status_conn(conn, int(item["delivery_id"]), stamp)
    return True


def ensure_pending_delivery_targets(webhook_id: int | None = None) -> int:
    """Attach enabled destinations to pending outbox items without touching sent items."""
    stamp = now_iso()
    inserted = 0
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if webhook_id is None:
            webhooks = conn.execute(
                "SELECT * FROM webhooks WHERE enabled=1 ORDER BY id"
            ).fetchall()
        else:
            webhooks = conn.execute(
                "SELECT * FROM webhooks WHERE id=? AND enabled=1", (webhook_id,)
            ).fetchall()
        deliveries = conn.execute(
            "SELECT id FROM deliveries WHERE status IN ('pending','sending') ORDER BY id"
        ).fetchall()
        for delivery in deliveries:
            for webhook in webhooks:
                cursor = conn.execute(
                    """INSERT OR IGNORE INTO webhook_deliveries(
                         delivery_id,webhook_id,webhook_name,webhook_url,webhook_format,
                         status,attempts,next_attempt_at,created_at
                       ) VALUES(?,?,?,?,?,'pending',0,?,?)""",
                    (
                        delivery["id"], webhook["id"], webhook["name"], webhook["url"],
                        webhook["format"], stamp, stamp,
                    ),
                )
                inserted += max(0, cursor.rowcount)
                if cursor.rowcount:
                    _refresh_delivery_status_conn(conn, int(delivery["id"]), stamp)
    return inserted


def expedite_pending_webhook_deliveries(webhook_id: int | None = None) -> int:
    """Make pending sends due now for a manual push, without changing other targets."""
    stamp = now_iso()
    with connect() as conn:
        if webhook_id is None:
            cursor = conn.execute(
                """UPDATE webhook_deliveries SET next_attempt_at=?
                   WHERE status='pending'
                     AND webhook_id IN (SELECT id FROM webhooks WHERE enabled=1)""",
                (stamp,),
            )
        else:
            cursor = conn.execute(
                """UPDATE webhook_deliveries SET next_attempt_at=?
                   WHERE status='pending' AND webhook_id=?
                     AND webhook_id IN (SELECT id FROM webhooks WHERE enabled=1)""",
                (stamp, webhook_id),
            )
        return cursor.rowcount


def create_delivery(period_key: str, payload: dict[str, Any], arxiv_ids: list[str]) -> int | None:
    if not arxiv_ids:
        return None
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO deliveries(period_key,status,payload_json,next_attempt_at,created_at) VALUES(?,?,?,?,?)",
            (period_key, "pending", json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
        row = conn.execute("SELECT id FROM deliveries WHERE period_key=?", (period_key,)).fetchone()
        delivery_id = int(row["id"])
        conn.executemany(
            "INSERT OR IGNORE INTO delivery_items(delivery_id,arxiv_id) VALUES(?,?)",
            [(delivery_id, arxiv_id) for arxiv_id in arxiv_ids],
        )
        webhooks = conn.execute("SELECT * FROM webhooks WHERE enabled=1 ORDER BY id").fetchall()
        for webhook in webhooks:
            conn.execute(
                """INSERT OR IGNORE INTO webhook_deliveries(
                     delivery_id,webhook_id,webhook_name,webhook_url,webhook_format,
                     status,attempts,next_attempt_at,created_at
                   ) VALUES(?,?,?,?,?,'pending',0,?,?)""",
                (
                    delivery_id, webhook["id"], webhook["name"], webhook["url"],
                    webhook["format"], stamp, stamp,
                ),
            )
        _refresh_delivery_status_conn(conn, delivery_id, stamp)
        conn.commit()
    return delivery_id


def claim_delivery_target(webhook_id: int | None = None) -> dict[str, Any] | None:
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        query = """SELECT wd.*,d.period_key,d.payload_json,d.status AS delivery_status
                   FROM webhook_deliveries wd
                   JOIN deliveries d ON d.id=wd.delivery_id
                   JOIN webhooks w ON w.id=wd.webhook_id AND w.enabled=1
                   WHERE wd.status='pending' AND wd.next_attempt_at<=?
                     AND d.status<>'sent'"""
        params: list[Any] = [stamp]
        if webhook_id is not None:
            query += " AND wd.webhook_id=?"
            params.append(webhook_id)
        query += " ORDER BY wd.created_at,wd.id LIMIT 1"
        row = conn.execute(query, params).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            "UPDATE webhook_deliveries SET status='sending',attempts=attempts+1 WHERE id=?",
            (row["id"],),
        )
        payload = dict(row)
        payload["target_id"] = int(row["id"])
        payload["attempts"] = int(row["attempts"]) + 1
        payload["payload"] = json.loads(row["payload_json"])
        payload["format"] = row["webhook_format"]
        payload["url"] = row["webhook_url"]
        payload["name"] = row["webhook_name"]
        _refresh_delivery_status_conn(conn, int(row["delivery_id"]), stamp)
        conn.commit()
        return payload


def mark_delivery_target_sent(target_id: int) -> None:
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT delivery_id FROM webhook_deliveries WHERE id=?", (target_id,)
        ).fetchone()
        if not row:
            return
        conn.execute(
            "UPDATE webhook_deliveries SET status='sent',sent_at=?,last_error='' WHERE id=?",
            (stamp, target_id),
        )
        _refresh_delivery_status_conn(conn, int(row["delivery_id"]), stamp)


def mark_delivery_target_failed(target_id: int, attempts: int, error: str) -> None:
    delay_minutes = min(360, 2 ** min(max(attempts, 1), 8))
    stamp = now_iso()
    next_time = (datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)).isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT delivery_id FROM webhook_deliveries WHERE id=?", (target_id,)
        ).fetchone()
        if not row:
            return
        conn.execute(
            """UPDATE webhook_deliveries
               SET status='pending',next_attempt_at=?,last_error=? WHERE id=?""",
            (next_time, error[:2000], target_id),
        )
        _refresh_delivery_status_conn(conn, int(row["delivery_id"]), stamp)


def retry_webhook_delivery(target_id: int) -> bool:
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT delivery_id,status FROM webhook_deliveries WHERE id=?", (target_id,)
        ).fetchone()
        if not row or row["status"] not in {"pending"}:
            return False
        conn.execute(
            """UPDATE webhook_deliveries
               SET next_attempt_at=?,last_error='' WHERE id=?""",
            (stamp, target_id),
        )
        _refresh_delivery_status_conn(conn, int(row["delivery_id"]), stamp)
        return True


def list_webhook_deliveries(limit: int = 50, webhook_id: int | None = None) -> list[dict[str, Any]]:
    query = """SELECT wd.id AS target_id,wd.delivery_id,wd.webhook_id,
                      wd.webhook_name,wd.webhook_format,wd.status,wd.attempts,
                      wd.next_attempt_at,wd.last_error,wd.created_at,wd.sent_at,
                      d.period_key
               FROM webhook_deliveries wd
               JOIN deliveries d ON d.id=wd.delivery_id"""
    params: list[Any] = []
    if webhook_id is not None:
        query += " WHERE wd.webhook_id=?"
        params.append(webhook_id)
    query += " ORDER BY wd.id DESC LIMIT ?"
    params.append(max(1, min(200, limit)))
    with connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def claim_delivery() -> dict[str, Any] | None:
    """Legacy aggregate-delivery claim retained for compatibility with older callers."""
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM deliveries
               WHERE status='pending' AND next_attempt_at<=?
               ORDER BY created_at,id LIMIT 1""",
            (stamp,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            "UPDATE deliveries SET status='sending',attempts=attempts+1 WHERE id=?",
            (row["id"],),
        )
        payload = dict(row)
        payload["attempts"] = int(row["attempts"]) + 1
        payload["payload"] = json.loads(row["payload_json"])
        conn.commit()
        return payload


def mark_delivery_sent(delivery_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE deliveries SET status='sent',sent_at=?,last_error='' WHERE id=?",
            (now_iso(), delivery_id),
        )


def mark_delivery_failed(delivery_id: int, attempts: int, error: str) -> None:
    delay_minutes = min(360, 2 ** min(max(attempts, 1), 8))
    next_time = (datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)).isoformat()
    with connect() as conn:
        conn.execute(
            "UPDATE deliveries SET status='pending',next_attempt_at=?,last_error=? WHERE id=?",
            (next_time, error[:2000], delivery_id),
        )


def retry_delivery(delivery_id: int) -> bool:
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE deliveries SET status='pending',next_attempt_at=?,last_error='' WHERE id=? AND status='pending'",
            (now_iso(), delivery_id),
        )
        return cursor.rowcount > 0


def create_job(kind: str, payload: dict[str, Any], dedupe_key: str | None = None) -> int:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO jobs(kind,status,payload_json,dedupe_key,next_attempt_at,created_at)
               VALUES(?, 'pending', ?, ?, ?, ?)""",
            (kind, json.dumps(payload, ensure_ascii=False), dedupe_key, stamp, stamp),
        )
        if dedupe_key:
            row = conn.execute("SELECT id FROM jobs WHERE dedupe_key=?", (dedupe_key,)).fetchone()
        else:
            row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
        return int(row["id"])

def create_job_if_not_active(kind: str, payload: dict[str, Any]) -> int | None:
    """Atomically queue one manual job unless the same kind is already pending/running."""
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT id FROM jobs WHERE kind=? AND status IN ('pending','running') ORDER BY id DESC LIMIT 1",
            (kind,),
        ).fetchone()
        if active:
            return None
        cursor = conn.execute(
            """INSERT INTO jobs(kind,status,payload_json,next_attempt_at,created_at)
               VALUES(?, 'pending', ?, ?, ?)""",
            (kind, json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
        return int(cursor.lastrowid)


def claim_job() -> dict[str, Any] | None:
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM jobs
               WHERE status IN ('pending','failed') AND next_attempt_at<=? AND attempts<8
               ORDER BY created_at,id LIMIT 1""",
            (stamp,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            "UPDATE jobs SET status='running',attempts=attempts+1,started_at=?,error='' WHERE id=?",
            (stamp, row["id"]),
        )
        payload = dict(row)
        payload["attempts"] = int(row["attempts"]) + 1
        payload["payload"] = json.loads(row["payload_json"])
        conn.commit()
        return payload

def update_job_progress(job_id: int, current: int, total: int, message: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET progress_current=?,progress_total=?,message=? WHERE id=?",
            (current, total, message[:500], job_id),
        )

def finish_job(job_id: int, message: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='completed',message=?,finished_at=?,error='',progress_current=progress_total WHERE id=?",
            (message[:1000], now_iso(), job_id),
        )

def fail_job(job_id: int, attempts: int, error: str) -> None:
    delay_minutes = min(240, 2 ** min(max(attempts, 1), 7))
    next_time = (datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)).isoformat()
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='failed',error=?,message='运行失败，等待自动重试',next_attempt_at=? WHERE id=?",
            (error[:4000], next_time, job_id),
        )

def retry_job(job_id: int) -> bool:
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET status='pending',attempts=0,next_attempt_at=?,error='',message='已手动重新排队' WHERE id=? AND status IN ('failed','completed')",
            (now_iso(), job_id),
        )
        return cursor.rowcount > 0

def recover_interrupted_work() -> None:
    with connect() as conn:
        conn.execute("UPDATE jobs SET status='pending',attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END,next_attempt_at=?,message='服务重启后恢复任务' WHERE status='running'", (now_iso(),))
        # Outbox retries are at-least-once. The Idempotency-Key header reduces duplicate delivery
        # when the receiving webhook supports idempotency.
        conn.execute("UPDATE deliveries SET status='pending',last_error='服务重启后恢复发送' WHERE status='sending'")
        conn.execute(
            """UPDATE webhook_deliveries
               SET status='pending',last_error='服务重启后恢复发送'
               WHERE status='sending'"""
        )

def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json"))
        result.append(item)
    return result

def get_job(job_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["payload"] = json.loads(item.pop("payload_json"))
    return item

def list_papers(page: int = 1, page_size: int = 25, query: str = "", priority: str = "", start_date: str = "", end_date: str = "") -> dict[str, Any]:
    clauses = []
    params: list[Any] = []
    if query:
        clauses.append("(p.title LIKE ? OR p.abstract LIKE ? OR p.arxiv_id LIKE ?)")
        term = "%" + query + "%"
        params.extend([term, term, term])
    if priority == "待分析":
        clauses.append("a.arxiv_id IS NULL")
    elif priority:
        clauses.append("a.priority=?")
        params.append(priority)
    if start_date:
        clauses.append("substr(p.published_at,1,10)>=?")
        params.append(start_date)
    if end_date:
        clauses.append("substr(p.published_at,1,10)<=?")
        params.append(end_date)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    offset = (page - 1) * page_size
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id" + where,
            params,
        ).fetchone()["n"]
        rows = conn.execute(
            """SELECT p.*,a.score,a.priority,a.topic_tags_json,a.one_line_summary,a.reason,
                      a.code_status,a.code_resources_json,a.dataset_status,a.dataset_resources_json,
                      a.resource_check_scope,a.analysis_source,a.analyzed_at
               FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id"""
            + where + " ORDER BY p.published_at DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
    items = []
    for row in rows:
        item = _paper_from_row(row)
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": (total + page_size - 1) // page_size}

def get_paper(arxiv_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            """SELECT p.*,a.score,a.priority,a.topic_tags_json,a.one_line_summary,
                      a.technical_contribution,a.cad_product_implication,a.engineering_readiness,
                      a.follow_up,a.reason,a.code_status,a.code_resources_json,a.dataset_status,
                      a.dataset_resources_json,a.resource_check_scope,a.model,a.analysis_source,a.analyzed_at
               FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id
               WHERE p.arxiv_id=?""",
            (arxiv_id,),
        ).fetchone()
        if not row:
            return None
        item = _paper_from_row(row)
        delivery_rows = conn.execute(
            """SELECT d.id,d.status,d.attempts,d.last_error,d.created_at,d.sent_at
               FROM delivery_items di JOIN deliveries d ON d.id=di.delivery_id
               WHERE di.arxiv_id=? ORDER BY d.id DESC""",
            (arxiv_id,),
        ).fetchall()
    item["deliveries"] = [dict(row) for row in delivery_rows]
    return item

def overview() -> dict[str, Any]:
    with connect() as conn:
        counts = conn.execute(
            """SELECT
                (SELECT COUNT(*) FROM papers) AS papers,
                (SELECT COUNT(*) FROM analyses) AS analyzed,
                (SELECT COUNT(*) FROM analyses WHERE score>=5) AS qualified,
                (SELECT COUNT(*) FROM deliveries WHERE status IN ('pending','sending')) AS pending_deliveries,
                (SELECT COUNT(*) FROM deliveries WHERE status='sent') AS sent_deliveries,
                (SELECT COUNT(*) FROM jobs WHERE status IN ('pending','running','failed')) AS active_jobs"""
        ).fetchone()
        recent = conn.execute(
            """SELECT id,status,attempts,last_error,created_at,sent_at
               FROM deliveries ORDER BY id DESC LIMIT 8"""
        ).fetchall()
    return {"counts": dict(counts), "recent_deliveries": [dict(row) for row in recent], "settings": get_settings()}

def list_deliveries(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM deliveries ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json"))
        result.append(item)
    return result

def public_overview() -> dict[str, Any]:
    """Return paper-library statistics only; never expose scheduler or delivery state."""
    with connect() as conn:
        counts = conn.execute(
            """SELECT
                COUNT(*) AS papers,
                SUM(CASE WHEN a.arxiv_id IS NOT NULL THEN 1 ELSE 0 END) AS analyzed,
                SUM(CASE WHEN a.score>=7 THEN 1 ELSE 0 END) AS high_priority,
                AVG(a.score) AS average_score
               FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id"""
        ).fetchone()
        priority_rows = conn.execute(
            """SELECT CASE WHEN a.arxiv_id IS NULL THEN '待分析' ELSE a.priority END AS priority,
                      COUNT(*) AS total
               FROM papers p LEFT JOIN analyses a ON a.arxiv_id=p.arxiv_id
               GROUP BY CASE WHEN a.arxiv_id IS NULL THEN '待分析' ELSE a.priority END"""
        ).fetchall()
        month_rows = conn.execute(
            """SELECT substr(published_at,1,7) AS month,COUNT(*) AS total
               FROM papers
               GROUP BY substr(published_at,1,7)
               ORDER BY month DESC LIMIT 12"""
        ).fetchall()

    priority_order = ("P0", "P1", "P2", "不推送", "待分析")
    raw_priorities = {row["priority"]: int(row["total"]) for row in priority_rows}
    priority_counts = {key: raw_priorities.get(key, 0) for key in priority_order}
    monthly_counts = [
        {"month": row["month"], "total": int(row["total"])}
        for row in reversed(month_rows)
    ]
    average_score = counts["average_score"]
    return {
        "counts": {
            "papers": int(counts["papers"] or 0),
            "analyzed": int(counts["analyzed"] or 0),
            "high_priority": int(counts["high_priority"] or 0),
            "average_score": round(float(average_score), 1) if average_score is not None else None,
        },
        "priority_counts": priority_counts,
        "monthly_counts": monthly_counts,
    }
