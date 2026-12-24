import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from paper_tracker import db, service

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

    def test_backfill_never_creates_delivery(self):
        job = {
            "id": db.create_job("backfill", {"start_date":"2024-01-01","end_date":"2024-01-03"}),
            "kind": "backfill",
            "payload": {"start_date":"2024-01-01","end_date":"2024-01-03"},
        }
        with patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]), \
             patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed):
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
        with patch.object(service.arxiv_client, "fetch_range", return_value=[self.paper()]), \
             patch.object(service.analyzer, "analyze_batch", side_effect=self.analyzed):
            message = service.run_analysis_job(job)
        self.assertIn("达到推送阈值 1 篇", message)
        self.assertEqual(db.overview()["counts"]["pending_deliveries"], 1)
        self.assertTrue(db.get_setting("analysis_cursor"))

if __name__ == "__main__":
    unittest.main()
