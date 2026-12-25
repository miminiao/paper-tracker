import os
import tempfile
import unittest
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
        self.assertIn("不会创建或触发推送", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 0)
        self.assertIsNotNone(db.get_paper("2401.00002"))
        self.assertEqual(db.get_paper("2401.00002")["analysis_source"], "backfill")

    def test_daily_analysis_creates_persistent_delivery(self):
        job = {
            "id": db.create_job("daily_analysis", {}),
            "kind": "daily_analysis",
            "payload": {},
        }
        with (
            patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]),
            patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed),
        ):
            message = service.run_analysis_job(job)
        self.assertIn("达到推送阈值 1 篇", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 1)
        self.assertTrue(db.get_setting("analysis_cursor"))

    def test_manual_fetch_only_stores_metadata_without_analysis_or_cursor(self):
        job = {"id": 101, "kind": "manual_fetch", "payload": {}}
        with (
            patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]),
            patch.object(service.analyzer, "analyze_batch") as analyze,
        ):
            message = service.run_fetch_job(job)
        self.assertIn("未调用 AI 分析", message)
        self.assertIsNotNone(db.get_paper("2401.00002"))
        self.assertIsNone(db.get_paper("2401.00002")["analyzed_at"])
        self.assertEqual(db.get_setting("analysis_cursor", ""), "")
        analyze.assert_not_called()

    def test_manual_analysis_processes_stored_pending_papers_and_queues_qualified(self):
        db.upsert_papers([self.paper()])
        job = {"id": 102, "kind": "manual_analysis", "payload": {}}
        with (
            patch.object(service.arxiv_client, "fetch_range") as fetch,
            patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed),
        ):
            message = service.run_pending_analysis_job(job)
        self.assertIn("分析 1 篇", message)
        paper = db.get_paper("2401.00002")
        self.assertEqual(paper["analysis_source"], "manual")
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 1)
        self.assertEqual(db.get_setting("analysis_cursor", ""), "")
        fetch.assert_not_called()

    def test_manual_analysis_with_no_pending_papers_is_noop(self):
        message = service.run_pending_analysis_job({"id": 103, "kind": "manual_analysis", "payload": {}})
        self.assertIn("没有待分析论文", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 0)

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

    def test_historical_resource_backfill_only_updates_resource_fields(self):
        db.upsert_papers([self.paper()])
        analyzed, model = self.analyzed([self.paper()])
        db.save_analysis("2401.00002", analyzed[0], model, "daily")
        before = db.get_paper("2401.00002")
        metadata = {**self.paper(), "comment": "Code: https://github.com/lab/cad-agent"}
        resource_result = {
            "arxiv_id": "2401.00002",
            "code_status": "found",
            "code_resources": [{
                "name": "CAD agent code",
                "url": "https://github.com/lab/cad-agent",
                "evidence": "Code: https://github.com/lab/cad-agent",
            }],
            "dataset_status": "not_mentioned",
            "dataset_resources": [],
            "resource_check_scope": "arxiv_metadata",
        }
        job = {"id": db.create_job("resource_check", {}), "kind": "resource_check", "payload": {}}
        with (
            patch.object(service.arxiv_client, "fetch_by_ids", return_value=[metadata]),
            patch.object(service.analyzer, "analyze_resource_check_batch", return_value=([resource_result], model)),
        ):
            message = service.run_resource_check_job(job)
        after = db.get_paper("2401.00002")
        self.assertIn("未修改论文评分", message)
        self.assertEqual(after["score"], before["score"])
        self.assertEqual(after["one_line_summary"], before["one_line_summary"])
        self.assertEqual(after["analysis_source"], "daily")
        self.assertEqual(after["comment"], metadata["comment"])
        self.assertEqual(after["code_status"], "found")
        self.assertEqual(after["code_resources"][0]["url"], "https://github.com/lab/cad-agent")
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 0)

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

    def test_supported_formats_reject_unknown_format(self):
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://papers.example.com"}):
            with self.assertRaisesRegex(ValueError, "generic, feishu, wecom, or welink"):
                service.send_webhook(
                    self.delivery(), {"id": 5, "url": "https://example.test/hook", "format": "slack"}
                )


if __name__ == "__main__":
    unittest.main()
