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
            "NEWS_FEEDS": "CAD Source|https://example.org/cad.xml;AI Source|https://example.org/ai.xml"
        }):
            self.assertEqual(news.configured_feeds(), [
                ("CAD Source", "https://example.org/cad.xml"),
                ("AI Source", "https://example.org/ai.xml"),
            ])


if __name__ == "__main__":
    unittest.main()
