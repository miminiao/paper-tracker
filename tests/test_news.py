import unittest
from unittest.mock import patch

from paper_tracker import news


class NewsFeedTests(unittest.TestCase):
    def test_parses_rss_and_classifies_cad_ai_story(self):
        xml = b"""<?xml version='1.0' encoding='UTF-8'?>
        <rss version='2.0'><channel><item>
          <title>AI assistant brings generative design to AutoCAD engineering workflows</title>
          <link>https://example.org/autocad-ai</link>
          <description><![CDATA[New generative AI tools for engineering design.]]></description>
          <pubDate>Fri, 25 Dec 2026 08:00:00 GMT</pubDate>
        </item></channel></rss>"""
        items = news.parse_feed(xml, "AutoCAD Blog", "https://example.org/feed.xml")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://example.org/autocad-ai")
        self.assertEqual(items[0]["category"], "CAD × AI")
        self.assertGreaterEqual(items[0]["relevance_score"], 80)
        self.assertIn("generative AI", items[0]["summary"])

    def test_feed_collector_keeps_only_recent_dated_articles(self):
        now = news.datetime.now(news.timezone.utc)
        recent_date = (now - news.timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        old_date = (now - news.timedelta(hours=40)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        xml = (
            "<rss><channel>"
            f"<item><title>AI agent for parametric CAD</title><link>https://example.org/recent</link><description>CAD automation</description><pubDate>{recent_date}</pubDate></item>"
            f"<item><title>Old CAD automation research</title><link>https://example.org/old</link><description>CAD automation</description><pubDate>{old_date}</pubDate></item>"
            "<item><title>Undated CAD automation story</title><link>https://example.org/undated</link><description>CAD automation</description></item>"
            "</channel></rss>"
        ).encode()
        response = type("Response", (), {"content":xml,"raise_for_status":lambda self:None})()
        with patch.object(news.requests, "get", return_value=response):
            items, error = news._fetch_feed("CAD feed", "https://example.org/feed", now-news.timedelta(hours=36), 20)
        self.assertIsNone(error)
        self.assertEqual([item["url"] for item in items], ["https://example.org/recent"])

    def test_parses_atom_link_and_date(self):
        xml = b"""<?xml version='1.0' encoding='UTF-8'?>
        <feed xmlns='http://www.w3.org/2005/Atom'><entry>
          <title>Deep learning for geometry reconstruction in CAD</title>
          <link href='https://example.org/geometry-cad'/>
          <summary>Machine learning methods for 3D engineering workflows.</summary>
          <updated>2026-12-24T12:30:00Z</updated>
        </entry></feed>"""
        items = news.parse_feed(xml, "Research Blog", "https://example.org/atom.xml")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://example.org/geometry-cad")
        self.assertEqual(items[0]["category"], "CAD × AI")
        self.assertTrue(items[0]["published_at"].startswith("2026-12-24"))

    def test_ignores_unrelated_items(self):
        xml = b"""<rss><channel><item><title>Quarterly financial results</title>
        <link>https://example.org/finance</link><description>Revenue and earnings.</description>
        </item></channel></rss>"""
        self.assertEqual(news.parse_feed(xml, "General Blog", "https://example.org/feed"), [])

    def test_custom_feed_configuration(self):
        with patch.dict("os.environ", {
            "NEWS_FEEDS": "CAD Source|https://example.org/cad.xml;AI Source|https://example.org/ai.xml",
            "NEWS_EXTRA_FEEDS": "Extra Source|https://extra.example/feed.xml",
        }):
            self.assertEqual(news.configured_feeds(), [
                ("CAD Source", "https://example.org/cad.xml"),
                ("AI Source", "https://example.org/ai.xml"),
                ("Extra Source", "https://extra.example/feed.xml"),
            ])

    def test_chinese_hotlist_ai_and_cad_terms_are_recognized(self):
        category, score = news.score_news(
            "大模型智能体用于机械设计与三维建模",
            "人工智能系统自动生成参数化 CAD 方案。",
            "百度热搜",
        )
        self.assertEqual(category, "CAD × AI")
        self.assertGreater(score, 0)

    def test_chinese_general_ai_news_without_cad_context_is_ignored(self):
        category, score = news.score_news(
            "国产大模型发布新一代推理模型",
            "多模态能力和智能体工具调用取得新进展。",
            "知乎热榜",
        )
        self.assertEqual(category, "")
        self.assertEqual(score, 0)

    def test_general_frontier_ai_news_is_ignored_without_cad_context(self):
        category, score = news.score_news(
            "Anthropic introduces a new Claude model",
            "A model update with improved reasoning.",
            "Anthropic News",
        )
        self.assertEqual(category, "")
        self.assertEqual(score, 0)

    def test_anthropic_official_listing_page_extracts_article_links_and_dates(self):
        html = b"""<!doctype html><html><body>
        <time>Sep 24, 2026</time>
        <a href="/news/claude-new-model">Introducing Claude: an AI agent for CAD geometry modeling</a>
        <a href="/news/claude-new-model">The new model adds AI-assisted parametric CAD and geometry modeling tools.</a>
        <a href="https://evil.example/news/fake">Anthropic announces a fake link</a>
        </body></html>"""
        items = news.parse_anthropic_page(
            html, "Anthropic News", "https://www.anthropic.com/news"
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://www.anthropic.com/news/claude-new-model")
        self.assertEqual(items[0]["source_name"], "Anthropic News")
        self.assertIn("parametric CAD", items[0]["summary"])
        self.assertTrue(items[0]["published_at"].startswith("2026-09-24"))

    def test_deepseek_web_search_results_are_normalized_and_date_filtered(self):
        now = news.datetime.now(news.timezone.utc)
        response = type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "results": [
                    {
                        "title": "An AI agent automates parametric CAD modeling",
                        "url": "https://example.org/reasoning-model",
                        "summary": "Generative AI for 3D mechanical design workflows.",
                        "date": (now-news.timedelta(hours=2)).isoformat(),
                        "rerank_score": 2.7,
                        "site_name": "Example Research",
                    },
                    {
                        "title": "An old AI model announcement",
                        "url": "https://example.org/old-model",
                        "summary": "AI model from several years ago.",
                        "date": "2020-01-01T00:00:00Z",
                    },
                    {
                        "title": "Unsafe link should be ignored",
                        "url": "http://example.org/insecure",
                        "summary": "AI model update.",
                    },
                ]
            },
        })()
        cutoff = news.datetime.now(news.timezone.utc) - news.timedelta(days=2)
        with patch.object(news.requests, "post", return_value=response) as post:
            items, error = news._fetch_deepseek_web_search(
                "CAD AI agent parametric modeling",
                cutoff,
                "https://api.deepseek.com",
                "test-key",
                8,
            )
        self.assertIsNone(error)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["category"], "CAD × AI")
        self.assertEqual(items[0]["source_name"], "Example Research")
        self.assertIn("after:", post.call_args.kwargs["json"]["query"])
        self.assertLessEqual(len(post.call_args.kwargs["json"]["query"]), 128)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")

    def test_newsnow_cache_status_is_accepted(self):
        response = type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"status": "cache", "items": []},
        })()
        with patch.dict("os.environ", {"NEWSNOW_LATEST": "1"}), patch.object(news.requests, "get", return_value=response) as get:
            items, error = news._fetch_newsnow_source(
                "baidu", "https://newsnow.example/api/s",
                news.datetime.now(news.timezone.utc), 35,
            )
        self.assertEqual(items, [])
        self.assertIsNone(error)
        self.assertTrue(get.call_args.args[0].endswith("?id=baidu&latest"))

    def test_newsnow_api_application_errors_are_reported(self):
        response = type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"status": "error", "message": "rate limited"},
        })()
        with patch.object(news.requests, "get", return_value=response):
            items, error = news._fetch_newsnow_source(
                "baidu", "https://newsnow.example/api/s",
                news.datetime.now(news.timezone.utc), 35,
            )
        self.assertEqual(items, [])
        self.assertIn("status=error", error)

    def test_default_newsnow_sources_match_trendradar_platform_set(self):
        source_ids = {source[0] for source in news.DEFAULT_NEWSNOW_SOURCES}
        self.assertEqual(len(source_ids), 11)
        self.assertIn("zhihu", source_ids)
        self.assertIn("bilibili-hot-search", source_ids)

    def test_newsnow_trendradar_hotlist_filters_expected_domains(self):
        payload = {
            "items": [
                {
                    "title": "Claude AI agent for parametric CAD design",
                    "url": "https://www.baidu.com/hot/claude",
                    "pubDate": 1790000000000,
                    "extra": {"info": "New AI agent for CAD modeling."},
                },
                {
                    "title": "Claude fake-domain link",
                    "url": "https://evil.example/claude",
                    "extra": {"info": "AI model"},
                },
            ]
        }
        items = news._parse_newsnow_items(payload, "baidu", "https://newsnow.example/api/s")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_name"], "百度热搜")
        self.assertEqual(items[0]["category"], "CAD × AI")
        self.assertEqual(items[0]["url"], "https://www.baidu.com/hot/claude")


if __name__ == "__main__":
    unittest.main()
