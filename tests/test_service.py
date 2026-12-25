import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from paper_tracker import analyzer, db, service


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = Path(self.temp.name) / "test.sqlite3"
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.temp.cleanup()

    def paper(self):
        return {
            "arxiv_id": "2401.00002",
            "title": "Generative CAD Agent",
            "abstract": "A CAD agent that generates parametric models.",
            "authors": ["B. Author"],
            "published": "2024-01-02T12:00:00Z",
            "updated": "2024-01-02T12:00:00Z",
            "categories": ["cs.AI"],
            "matched_queries": ["CAD automation"],
            "url": "https://arxiv.org/abs/2401.00002",
            "pdf_url": "https://arxiv.org/pdf/2401.00002",
        }

    def analyzed(self, batch):
        return ([{
            "arxiv_id": p["arxiv_id"],
            "relevance_score": 9,
            "topic_tags": ["CAD Agent"],
            "one_line_summary": "智能体生成 CAD 模型。",
            "technical_contribution": "自动生成建模代码。",
            "cad_product_implication": "可用于设计自动化。",
            "engineering_readiness": "摘要未说明",
            "follow_up": "复现论文。",
            "reason": "研究直接针对 CAD。",
        } for p in batch], "test-deepseek-model")

    def delivery(self, papers=None):
        papers = papers or [{
            "arxiv_id": "2401.00002",
            "title": "Generative CAD Agent",
            "published": "2024-01-02T12:00:00Z",
            "score": 9,
            "priority": "P0",
            "summary": "智能体生成 CAD 模型。",
            "reason": "研究直接针对 CAD。",
            "url": "https://arxiv.org/abs/2401.00002",
            "pdf_url": "https://arxiv.org/pdf/2401.00002",
        }]
        return {
            "period_key": "daily:2024-01-02",
            "payload": {
                "title": "CAD + AI 每日研究情报 | 2024-01-02",
                "count": len(papers),
                "papers": papers,
            },
        }

    def mock_response(self, body):
        response = Mock()
        response.json.return_value = body
        response.status_code = 200
        return response

    def test_backfill_never_creates_delivery(self):
        job = {
            "id": db.create_job("backfill", {"start_date": "2024-01-01", "end_date": "2024-01-03"}),
            "kind": "backfill",
            "payload": {"start_date": "2024-01-01", "end_date": "2024-01-03"},
        }
        with (
            patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]),
            patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed),
        ):
            message = service.run_analysis_job(job)
        self.assertIn("不创建推送", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 0)
        self.assertIsNotNone(db.get_paper("2401.00002"))
        self.assertEqual(db.get_paper("2401.00002")["analysis_source"], "backfill")

    def test_daily_analysis_creates_persistent_delivery(self):
        job = {
            "id": db.create_job("daily_analysis", {}),
            "kind": "daily_analysis",
            "payload": {},
        }
        article = {
            "title_hash": "daily-news-hash",
            "title": "New AI CAD agent release",
            "summary": "A new agent for CAD workflows.",
            "url": "https://news.example.com/cad-agent",
            "published_at": datetime.now(timezone.utc).isoformat(),
            "category": "CAD × AI",
            "relevance_score": 90,
            "source_name": "Engineering News",
            "source_feed_url": "https://news.example.com/feed",
        }
        def store_news(_job):
            db.store_news_items([article])
            return "资讯采集完成"
        def make_digest(date_key):
            news_id = db.list_news()["items"][0]["id"]
            db.save_news_digest(date_key, {
                "overview": "AI Agent 与 CAD 自动化持续融合。",
                "article_ids": [news_id],
                "clusters": [{
                    "id": "cad-agent", "label": "CAD Agent",
                    "category": "CAD 与工业软件",
                    "summary": "Agent 开始覆盖 CAD 操作流程。",
                    "importance": 4, "article_ids": [news_id],
                }],
                "signals": [], "watch_items": ["观察工具调用可靠性。"],
                "cad_implications": ["自然语言驱动 CAD 操作。"],
            }, "test-model", 1)
            return "资讯趋势摘要完成"
        with (
            patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]),
            patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed),
            patch.object(service.news, "fetch_and_store", side_effect=store_news),
            patch.object(service.news_analyzer, "generate_daily_digest", side_effect=make_digest),
        ):
            message = service.run_analysis_job(job)
        self.assertIn("达到推送阈值 1 篇", message)
        self.assertIn("资讯摘要覆盖 1 条", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 1)
        self.assertTrue(db.get_setting("analysis_cursor"))
        delivery = db.list_deliveries(1)[0]["payload"]
        self.assertEqual(delivery["paper_count"], 1)
        self.assertEqual(delivery["news_count"], 1)
        self.assertEqual(delivery["news_digest"]["clusters"][0]["label"], "CAD Agent")
        self.assertIn("CAD Agent", delivery["text"])
        self.assertIn("https://news.example.com/cad-agent", delivery["text"])

    def test_resource_extraction_rejects_urls_not_present_in_arxiv_metadata(self):
        paper = {
            "title": "A CAD benchmark",
            "abstract": "We release code at https://github.com/lab/cad-code.",
            "comment": "Dataset details are described in the paper.",
        }
        item = {
            "code_status": "found",
            "code_resources": [{"name": "Official code", "url": "https://github.com/other/fake", "evidence": "We release code"}],
            "dataset_status": "mentioned_no_link",
            "dataset_resources": [{"name": "CAD benchmark", "url": "", "evidence": "A CAD benchmark"}],
        }
        validated = analyzer.validate_resource_fields(item, paper)
        self.assertEqual(validated["code_status"], "mentioned_no_link")
        self.assertEqual(validated["code_resources"][0]["url"], "")
        self.assertEqual(validated["dataset_status"], "mentioned_no_link")
        self.assertEqual(validated["dataset_resources"][0]["name"], "CAD benchmark")

    def test_resource_extraction_accepts_only_literal_source_urls(self):
        paper = {"title": "CAD tool", "abstract": "Code: https://github.com/lab/cad-tool", "comment": ""}
        item = {
            "code_status": "found",
            "code_resources": [{"name": "CAD tool code", "url": "https://github.com/lab/cad-tool", "evidence": "Code: https://github.com/lab/cad-tool"}],
        }
        validated = analyzer.validate_resource_fields(item, paper)
        self.assertEqual(validated["code_status"], "found")
        self.assertEqual(validated["code_resources"][0]["url"], "https://github.com/lab/cad-tool")

    def test_news_only_daily_brief_can_be_queued_without_papers(self):
        webhook = db.save_webhook("新闻目标", "https://example.test/news", "generic", True)
        payload = service._make_delivery_payload([], "2026-12-25", {
            "article_count": 1,
            "overview": "本期重要 AI 资讯摘要",
            "clusters": [],
            "signals": [],
        })
        delivery_id = db.create_delivery("daily:news-only-test", payload, [])
        self.assertIsNotNone(delivery_id)
        self.assertEqual(db.list_webhook_deliveries()[0]["webhook_id"], webhook["id"])
        self.assertIn("本期重要 AI 资讯摘要", payload["text"])

    def test_generic_detects_wecom_business_error_even_on_http_200(self):
        response = self.mock_response({
            "errcode": 40058,
            "errmsg": "markdown.content exceed max length 4096",
        })
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "40058"):
                service.send_webhook(self.delivery(), {"id": 1, "url": "https://example.test/hook", "format": "generic"})

    def test_generic_preserves_error_body_for_non_2xx_response(self):
        response = self.mock_response({"errcode": 40058, "errmsg": "payload too long"})
        response.status_code = 400
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "40058"):
                service.send_webhook(self.delivery(), {"id": 1, "url": "https://example.test/hook", "format": "generic"})

    def test_wecom_message_is_short_and_links_to_public_details(self):
        long_papers = []
        for index in range(40):
            long_papers.append({
                "arxiv_id": f"2401.{index:05d}",
                "title": "高质量 CAD + AI 研究论文 " + str(index),
                "published": "2024-01-02",
                "score": 9,
                "priority": "P0",
                "summary": "详细摘要内容。" * 100,
                "reason": "论文分析认为该研究具有较高价值。" * 50,
            })
        response = self.mock_response({"errcode": 0, "errmsg": "ok"})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response) as post:
            service.send_webhook(self.delivery(long_papers), {"id": 2, "url": "https://example.test/wecom", "format": "wecom"})
        body = post.call_args.kwargs["json"]
        content = body["markdown"]["content"]
        self.assertLessEqual(len(content.encode("utf-8")), service.WECOM_MARKDOWN_MAX_BYTES)
        self.assertIn("https://papers.example.com/library", content)
        self.assertIn("https://papers.example.com/library/papers/", content)
        self.assertNotIn("详细摘要内容。" * 20, content)

    def test_wecom_requires_errcode_zero(self):
        response = self.mock_response({"errcode": 40058, "errmsg": "bad request"})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "40058"):
                service.send_webhook(self.delivery(), {"id": 2, "url": "https://example.test/wecom", "format": "wecom"})

    def test_feishu_uses_text_payload_and_checks_code(self):
        response = self.mock_response({"code": 0, "msg": "success"})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response) as post:
            service.send_webhook(self.delivery(), {"id": 3, "url": "https://example.test/feishu", "format": "feishu"})
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["msg_type"], "text")
        self.assertIn("/library/papers/2401.00002", body["content"]["text"])

    def test_welink_uses_text_payload_and_checks_code(self):
        response = self.mock_response({"code": "0", "message": "success"})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch("requests.post", return_value=response) as post:
            service.send_webhook(self.delivery(), {"id": 4, "url": "https://example.test/welink", "format": "welink"})
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["messageType"], "text")
        self.assertIn("/library/papers/2401.00002", body["content"]["text"])
        self.assertEqual(len(body["uuid"]), 32)

    def test_deliver_one_uses_configured_target_and_records_success(self):
        db.upsert_papers([self.paper()])
        webhook = db.save_webhook(
            "测试飞书群", "https://example.test/feishu", "feishu", True
        )
        db.create_delivery(
            "daily:target-send-test", self.delivery()["payload"], ["2401.00002"]
        )
        response = self.mock_response({"code": 0, "msg": "success"})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch(
            "requests.post", return_value=response
        ) as post:
            self.assertEqual(service.deliver_one(force=True), "sent")
        self.assertEqual(post.call_args.args[0], webhook["url"])
        self.assertIn(str(webhook["id"]), post.call_args.kwargs["headers"]["Idempotency-Key"])
        logs = db.list_webhook_deliveries()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["status"], "sent")

    def test_generic_payload_includes_code_and_dataset_resources(self):
        payload = self.delivery()["payload"]
        payload["papers"][0].update({
            "code_status": "found",
            "code_resources": [{"name": "Official code", "url": "https://github.com/lab/cad-agent"}],
            "dataset_status": "mentioned_no_link",
            "dataset_resources": [{"name": "CAD benchmark", "url": ""}],
        })
        response = self.mock_response({"success": True})
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}), patch(
            "requests.post", return_value=response
        ) as post:
            service.send_webhook(
                {"period_key": "daily:resources", "payload": payload},
                {"id": 9, "url": "https://example.test/generic", "format": "generic"},
            )
        paper = post.call_args.kwargs["json"]["papers"][0]
        self.assertEqual(paper["code_status"], "found")
        self.assertEqual(paper["code_resources"][0]["url"], "https://github.com/lab/cad-agent")
        self.assertEqual(paper["dataset_status"], "mentioned_no_link")
        self.assertEqual(paper["dataset_resources"][0]["name"], "CAD benchmark")

    def test_supported_formats_reject_unknown_format(self):
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}):
            with self.assertRaisesRegex(ValueError, "generic, feishu, wecom, or welink"):
                service.send_webhook(
                    self.delivery(), {"id": 5, "url": "https://example.test/hook", "format": "slack"}
                )


if __name__ == "__main__":
    unittest.main()
