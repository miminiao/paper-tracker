import unittest

from paper_tracker import news_analyzer


class NewsAnalyzerTests(unittest.TestCase):
    def test_digest_normalization_rejects_unknown_article_ids_and_duplicates(self):
        items = [{"id": 11}, {"id": 12}, {"id": 13}]
        raw = {
            "overview": "Three stories indicate an AI theme.",
            "clusters": [
                {
                    "id": "Frontier AI!",
                    "label": "Frontier models",
                    "category": "CAD 相关 AI 技术",
                    "summary": "A shared theme.",
                    "importance": 6,
                    "article_ids": [11, 12, 999],
                },
                {
                    "id": "Second",
                    "label": "Second theme",
                    "category": "not a valid category",
                    "summary": "Only one article remains.",
                    "importance": 2,
                    "article_ids": [12, 13],
                },
            ],
            "signals": [
                {"title": "A key signal", "summary": "Evidence-based.", "article_ids": [11, 999]},
            ],
            "watch_items": ["Watch adoption."],
            "cad_implications": ["Could affect CAD workflows."],
        }
        result = news_analyzer._normalize_digest(raw, items)
        self.assertEqual(result["article_ids"], [11, 12, 13])
        self.assertEqual(result["clusters"][0]["article_ids"], [11, 12])
        self.assertEqual(result["clusters"][0]["importance"], 5)
        self.assertEqual(result["clusters"][1]["article_ids"], [13])
        self.assertEqual(result["clusters"][1]["category"], "CAD 与工业软件")
        self.assertEqual(result["signals"][0]["article_ids"], [11])


if __name__ == "__main__":
    unittest.main()
