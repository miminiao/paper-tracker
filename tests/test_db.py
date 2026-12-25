import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from paper_tracker import db

class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = Path(self.temp.name) / "test.sqlite3"
        db.init_db()
        db.upsert_papers([{
            "arxiv_id": "2401.00001",
            "title": "CAD Agent for Parametric Modeling",
            "abstract": "An AI method for parametric CAD modeling.",
            "authors": ["A. Author"],
            "published": "2024-01-01T12:00:00Z",
            "updated": "2024-01-02T12:00:00Z",
            "categories": ["cs.CV"],
            "matched_queries": ["CAD design"],
            "url": "https://arxiv.org/abs/2401.00001",
            "pdf_url": "https://arxiv.org/pdf/2401.00001",
        }])

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.temp.cleanup()

    def sample_analysis(self):
        return {
            "relevance_score": 9,
            "topic_tags": ["CAD Agent", "参数化建模"],
            "one_line_summary": "使用智能体辅助参数化 CAD 建模。",
            "technical_contribution": "通过工具调用生成建模步骤。",
            "cad_product_implication": "可用于 CAD 自然语言建模入口。",
            "engineering_readiness": "摘要未说明",
            "follow_up": "核验代码和建模成功率。",
            "reason": "直接针对 CAD 自动化。",
        }

    def test_settings_are_independent(self):
        settings = db.get_settings()
        self.assertTrue(settings["daily_analysis_enabled"])
        self.assertTrue(settings["daily_push_enabled"])
        updated = db.update_settings({"daily_analysis_enabled": False})
        self.assertFalse(updated["daily_analysis_enabled"])
        self.assertTrue(updated["daily_push_enabled"])

    def test_analysis_and_history_query(self):
        db.save_analysis("2401.00001", self.sample_analysis(), "test-model", "backfill")
        items = db.get_qualified_analyses(["2401.00001"], min_score=5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["score"], 9)
        self.assertEqual(items[0]["priority"], "P0")
        self.assertEqual(db.get_qualified_analyses(["2401.00001"], 5, analysis_source="daily"), [])
        future = "2999-01-01T00:00:00+00:00"
        self.assertEqual(db.get_qualified_analyses(["2401.00001"], 5, future), [])

    def test_knowledge_graph_connects_papers_to_topics_and_resources(self):
        item = self.sample_analysis()
        item.update({
            "code_status": "found",
            "code_resources": [{"name": "Official code", "url": "https://github.com/example/project", "evidence": "code URL"}],
            "dataset_status": "found",
            "dataset_resources": [{"name": "CAD benchmark", "url": "https://example.org/dataset", "evidence": "dataset URL"}],
            "resource_check_scope": "arxiv_metadata",
        })
        db.save_analysis("2401.00001", item, "test-model", "daily")
        graph = db.get_knowledge_graph()
        types = {node["type"] for node in graph["nodes"]}
        relations = {edge["relation"] for edge in graph["edges"]}
        self.assertIn("paper", types)
        self.assertIn("topic", types)
        self.assertIn("code", types)
        self.assertIn("dataset", types)
        self.assertIn("about_topic", relations)
        self.assertIn("has_code", relations)
        self.assertIn("uses_dataset", relations)

    def test_news_items_dedupe_across_sources(self):
        item_a = {
            "title_hash": "same-title-hash",
            "title": "A new generative CAD tool",
            "summary": "First source summary.",
            "url": "https://source-a.example/story",
            "published_at": datetime.now(timezone.utc).isoformat(),
            "category": "CAD 产业动态",
            "relevance_score": 86,
            "source_name": "Source A",
            "source_feed_url": "https://source-a.example/feed",
        }
        item_b = {**item_a,
            "summary": "A longer summary from the second source with more detail.",
            "url": "https://source-b.example/story",
            "source_name": "Source B",
            "source_feed_url": "https://source-b.example/feed",
            "category": "CAD × AI",
            "relevance_score": 90,
        }
        first = db.store_news_items([item_a])
        second = db.store_news_items([item_b])
        listing = db.list_news()
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["updated"], 1)
        self.assertEqual(listing["total"], 1)
        article = listing["items"][0]
        self.assertEqual(article["mention_count"], 2)
        self.assertEqual(article["category"], "CAD × AI")
        self.assertEqual(set(article["source_names"]), {"Source A", "Source B"})
        self.assertIn("longer summary", article["summary"])
        self.assertGreaterEqual(article["hot_score"], article["relevance_score"])
        db.save_news_digest("2026-12-25", {
            "overview": "A major AI trend.",
            "article_ids": [article["id"]],
            "clusters": [{
                "id": "frontier-ai", "label": "Frontier AI",
                "summary": "Model releases and reasoning improvements.",
                "article_ids": [article["id"]],
            }],
            "signals": [{"title": "Model update", "summary": "Evidence-backed signal.", "article_ids": [article["id"]]}],
            "watch_items": ["Watch model adoption."],
            "cad_implications": [],
        }, "test-model", 1)
        digest = db.get_latest_news_digest()
        self.assertEqual(digest["date_key"], "2026-12-25")
        self.assertEqual(digest["clusters"][0]["articles"][0]["id"], article["id"])
        with db.connect() as conn:
            tagged = conn.execute("SELECT ai_cluster_id FROM news_items WHERE id=?", (article["id"],)).fetchone()
        self.assertEqual(tagged["ai_cluster_id"], "frontier-ai")

        # Regenerating the same day's digest clears associations from the previous
        # run before applying the new clusters.
        another = {
            **item_a,
            "title_hash": "another-title-hash",
            "url": "https://source-c.example/story",
            "title": "Another AI engineering story",
            "source_name": "Source C",
        }
        db.store_news_items([another])
        another_article = next(
            row for row in db.list_news()["items"] if row["url"] == "https://source-c.example/story"
        )
        db.save_news_digest("2026-12-25", {
            "overview": "Updated digest.",
            "article_ids": [another_article["id"]],
            "clusters": [{
                "id": "second-topic", "label": "Second topic",
                "summary": "New cluster.", "article_ids": [another_article["id"]],
            }],
        }, "test-model", 1)
        with db.connect() as conn:
            previous = conn.execute("SELECT ai_cluster_id FROM news_items WHERE id=?", (article["id"],)).fetchone()
        self.assertEqual(previous["ai_cluster_id"], "")
        regenerated = db.get_news_digest("2026-12-25")
        self.assertEqual(regenerated["article_ids"], [another_article["id"]])
        self.assertEqual(
            [item["id"] for item in regenerated["articles"]],
            [another_article["id"]],
        )

    def test_news_lists_and_ai_digest_exclude_legacy_generic_categories(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        db.store_news_items([
            {
                "title_hash": "cad-relevant",
                "title": "AI agent for parametric CAD",
                "summary": "CAD automation.",
                "url": "https://example.org/cad",
                "published_at": now,
                "category": "CAD × AI",
                "relevance_score": 90,
                "source_name": "Engineering",
                "source_feed_url": "https://example.org/feed",
            },
            {
                "title_hash": "generic-ai",
                "title": "A new general AI model",
                "summary": "Unrelated model launch.",
                "url": "https://example.org/ai",
                "published_at": now,
                "category": "AI 前沿动态",
                "relevance_score": 99,
                "source_name": "Tech News",
                "source_feed_url": "https://example.org/ai-feed",
            },
        ])
        listing = db.list_news()
        digest_items = db.get_recent_news_for_ai(limit=20, lookback_hours=36)
        self.assertEqual(listing["total"], 1)
        self.assertEqual([item["title"] for item in listing["items"]], ["AI agent for parametric CAD"])
        self.assertEqual([item["title"] for item in digest_items], ["AI agent for parametric CAD"])

    def test_news_storage_and_retention_use_candidate_window(self):
        now = datetime.now(timezone.utc)
        def article(key, published_at):
            return {
                "title_hash": key, "title": key, "summary": "CAD engineering news",
                "url": "https://example.org/" + key, "published_at": published_at,
                "category": "CAD × AI", "relevance_score": 80,
                "source_name": "Example", "source_feed_url": "https://example.org/feed",
            }
        recent = article("recent", (now - timedelta(hours=2)).isoformat())
        old = article("old", (now - timedelta(hours=40)).isoformat())
        undated = article("undated", "")
        stored = db.store_news_items([recent, old, undated])
        self.assertEqual(stored["inserted"], 1)
        self.assertEqual(db.list_news()["total"], 1)
        result = db.prune_news_data(lookback_hours=1)
        self.assertEqual(result["news_items_deleted"], 1)
        self.assertEqual(db.list_news()["total"], 0)

    def test_analysis_resource_fields_round_trip(self):
        item = self.sample_analysis()
        item.update({
            "code_status": "found",
            "code_resources": [{"name": "Official code", "url": "https://github.com/example/project", "evidence": "code: https://github.com/example/project"}],
            "dataset_status": "mentioned_no_link",
            "dataset_resources": [{"name": "CAD benchmark", "url": "", "evidence": "we introduce the CAD benchmark"}],
            "resource_check_scope": "arxiv_metadata",
        })
        db.save_analysis("2401.00001", item, "test-model", "daily")
        paper = db.get_paper("2401.00001")
        self.assertEqual(paper["code_status"], "found")
        self.assertEqual(paper["code_resources"][0]["url"], "https://github.com/example/project")
        self.assertEqual(paper["dataset_status"], "mentioned_no_link")
        self.assertEqual(paper["dataset_resources"][0]["name"], "CAD benchmark")
        self.assertEqual(paper["resource_check_scope"], "arxiv_metadata")

    def test_outbox_persists_and_is_idempotent(self):
        payload = {"title": "daily", "text": "paper", "papers": []}
        first = db.create_delivery("daily:2024-01-01", payload, ["2401.00001"])
        second = db.create_delivery("daily:2024-01-01", payload, ["2401.00001"])
        self.assertEqual(first, second)
        delivery = db.claim_delivery()
        self.assertIsNotNone(delivery)
        self.assertEqual(delivery["attempts"], 1)
        db.mark_delivery_failed(delivery["id"], delivery["attempts"], "temporary outage")
        with db.connect() as conn:
            conn.execute("UPDATE deliveries SET next_attempt_at='2000-01-01T00:00:00+00:00' WHERE id=?", (delivery["id"],))
        retried = db.claim_delivery()
        self.assertIsNotNone(retried)
        self.assertEqual(retried["id"], delivery["id"])
        db.mark_delivery_sent(retried["id"])
        latest = db.list_deliveries(1)[0]
        self.assertEqual(latest["status"], "sent")

    def test_public_overview_contains_only_paper_statistics(self):
        db.save_analysis("2401.00001", self.sample_analysis(), "test-model", "backfill")
        overview = db.public_overview()
        self.assertEqual(overview["counts"]["papers"], 1)
        self.assertEqual(overview["counts"]["analyzed"], 1)
        self.assertEqual(overview["counts"]["high_priority"], 1)
        self.assertEqual(overview["priority_counts"]["P0"], 1)
        self.assertNotIn("recent_deliveries", overview)
        self.assertNotIn("settings", overview)

    def test_pending_analysis_filter(self):
        result = db.list_papers(priority="待分析")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["arxiv_id"], "2401.00001")
        db.save_analysis("2401.00001", self.sample_analysis(), "test-model", "backfill")
        self.assertEqual(db.list_papers(priority="待分析")["total"], 0)

    def test_manual_job_guard_prevents_duplicate_pending_or_running_jobs(self):
        first = db.create_job_if_not_active("manual_fetch", {})
        self.assertIsNotNone(first)
        self.assertIsNone(db.create_job_if_not_active("manual_fetch", {}))
        job = db.claim_job()
        self.assertEqual(job["id"], first)
        self.assertIsNone(db.create_job_if_not_active("manual_fetch", {}))
        db.finish_job(first, "done")
        second = db.create_job_if_not_active("manual_fetch", {})
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)

    def test_jobs_deduplicate_by_key(self):
        one = db.create_job("daily_analysis", {}, "daily:2024-01-01")
        two = db.create_job("daily_analysis", {}, "daily:2024-01-01")
        self.assertEqual(one, two)
        job = db.claim_job()
        self.assertEqual(job["id"], one)
        self.assertEqual(job["status"], "pending")
        db.finish_job(one, "ok")
        self.assertEqual(db.get_job(one)["status"], "completed")

    def test_multiple_webhooks_have_independent_delivery_states_and_retries(self):
        feishu = db.save_webhook("研发飞书群", "https://example.test/feishu", "feishu", True)
        wecom = db.save_webhook("企业微信群", "https://example.test/wecom", "wecom", True)
        delivery_id = db.create_delivery(
            "daily:2026-12-25",
            {"title": "daily", "text": "paper", "papers": []},
            ["2401.00001"],
        )
        self.assertIsNotNone(delivery_id)
        initial = db.list_webhook_deliveries()
        self.assertEqual(len(initial), 2)
        self.assertEqual({item["webhook_format"] for item in initial}, {"feishu", "wecom"})

        first = db.claim_delivery_target(feishu["id"])
        self.assertEqual(first["name"], "研发飞书群")
        db.mark_delivery_target_sent(first["target_id"])
        after_first = {item["webhook_id"]: item for item in db.list_webhook_deliveries()}
        self.assertEqual(after_first[feishu["id"]]["status"], "sent")
        self.assertEqual(after_first[wecom["id"]]["status"], "pending")

        second = db.claim_delivery_target(wecom["id"])
        db.mark_delivery_target_failed(second["target_id"], second["attempts"], "mock remote error")
        failed = next(item for item in db.list_webhook_deliveries() if item["webhook_id"] == wecom["id"])
        self.assertEqual(failed["status"], "pending")
        self.assertEqual(failed["last_error"], "mock remote error")
        self.assertIsNone(db.claim_delivery_target(wecom["id"]))

        self.assertTrue(db.retry_webhook_delivery(failed["target_id"]))
        retried = db.claim_delivery_target(wecom["id"])
        self.assertEqual(retried["webhook_format"], "wecom")
        db.mark_delivery_target_sent(retried["target_id"])
        completed = {item["webhook_id"]: item for item in db.list_webhook_deliveries()}
        self.assertEqual(completed[feishu["id"]]["status"], "sent")
        self.assertEqual(completed[wecom["id"]]["status"], "sent")
        with db.connect() as conn:
            status = conn.execute("SELECT status FROM deliveries WHERE id=?", (delivery_id,)).fetchone()["status"]
        self.assertEqual(status, "sent")

    def test_manual_expedite_only_changes_selected_webhook_retry_time(self):
        primary = db.save_webhook("主群", "https://example.test/primary", "generic", True)
        secondary = db.save_webhook("备用群", "https://example.test/secondary", "generic", True)
        db.create_delivery(
            "daily:expedite-test", {"title": "daily", "papers": []}, ["2401.00001"]
        )
        first = db.claim_delivery_target(primary["id"])
        db.mark_delivery_target_failed(first["target_id"], first["attempts"], "temporary")
        with db.connect() as conn:
            conn.execute(
                "UPDATE webhook_deliveries SET next_attempt_at='2999-01-01T00:00:00+00:00' WHERE webhook_id=?",
                (secondary["id"],),
            )
        before = next(
            item for item in db.list_webhook_deliveries() if item["webhook_id"] == secondary["id"]
        )["next_attempt_at"]
        self.assertEqual(db.expedite_pending_webhook_deliveries(primary["id"]), 1)
        logs = {item["webhook_id"]: item for item in db.list_webhook_deliveries()}
        self.assertLessEqual(logs[primary["id"]]["next_attempt_at"], db.now_iso())
        self.assertEqual(logs[secondary["id"]]["next_attempt_at"], before)

    def test_disabled_webhook_does_not_receive_new_delivery_until_enabled(self):
        webhook = db.save_webhook("备用群", "https://example.test/backup", "generic", False)
        delivery_id = db.create_delivery(
            "daily:disabled-test", {"title": "daily", "papers": []}, ["2401.00001"]
        )
        self.assertEqual(db.list_webhook_deliveries(), [])
        enabled = db.save_webhook(
            webhook["name"], webhook["url"], webhook["format"], True, webhook["id"]
        )
        self.assertTrue(enabled["enabled"])
        self.assertEqual(db.ensure_pending_delivery_targets(webhook["id"]), 1)
        logs = db.list_webhook_deliveries()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["delivery_id"], delivery_id)
        self.assertEqual(logs[0]["status"], "pending")

if __name__ == "__main__":
    unittest.main()
