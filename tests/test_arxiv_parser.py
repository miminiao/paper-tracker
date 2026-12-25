import unittest

from paper_tracker.arxiv_client import parse_feed

class ArxivParserTests(unittest.TestCase):
    def test_atom_entry_preserves_arxiv_author_comment(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom"
              xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry>
            <id>https://arxiv.org/abs/2401.00002</id>
            <title>CAD Agent</title>
            <summary>An AI assistant for CAD.</summary>
            <arxiv:comment>Code: https://github.com/lab/cad-agent</arxiv:comment>
          </entry>
        </feed>'''
        papers = parse_feed(xml)
        self.assertEqual(papers[0]["comment"], "Code: https://github.com/lab/cad-agent")

    def test_atom_entry_is_normalized(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>http://arxiv.org/abs/2401.00001v2</id>
            <title> CAD Agent for Modeling </title>
            <summary>A model for CAD automation.</summary>
            <published>2024-01-01T12:00:00Z</published>
            <updated>2024-01-02T12:00:00Z</updated>
            <author><name>A. Author</name></author>
            <category term="cs.CV"/>
          </entry>
        </feed>'''
        papers = parse_feed(xml, "CAD design")
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["arxiv_id"], "2401.00001")
        self.assertEqual(papers[0]["title"], "CAD Agent for Modeling")
        self.assertEqual(papers[0]["authors"], ["A. Author"])
        self.assertEqual(papers[0]["matched_queries"], ["CAD design"])
        self.assertEqual(papers[0]["pdf_url"], "https://arxiv.org/pdf/2401.00001")

if __name__ == "__main__":
    unittest.main()
