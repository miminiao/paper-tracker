import unittest

from paper_tracker import main


class PublicLibraryAccessTests(unittest.TestCase):
    def route(self, path):
        for route in main.app.routes:
            if getattr(route, "path", None) == path:
                return route
        self.fail("Route not found: " + path)

    def dependency_calls(self, path):
        route = self.route(path)
        return {dependency.call for dependency in route.dependant.dependencies}

    def test_public_pages_and_apis_do_not_require_basic_auth(self):
        for path in ("/library", "/library/papers/{arxiv_id}", "/api/public/overview", "/api/public/papers", "/knowledge-graph", "/api/public/knowledge-graph", "/news", "/api/public/news", "/api/public/news/digest"):
            with self.subTest(path=path):
                self.assertNotIn(main.require_auth, self.dependency_calls(path))

    def test_admin_pages_and_apis_require_basic_auth(self):
        for path in ("/admin", "/admin/", "/admin/papers/{arxiv_id}", "/admin/api/settings", "/admin/api/jobs", "/admin/api/deliveries", "/admin/api/actions/collect-analyze", "/admin/api/actions/push", "/admin/api/webhooks", "/admin/api/webhook-deliveries"):
            with self.subTest(path=path):
                self.assertIn(main.require_auth, self.dependency_calls(path))

    def test_root_route_redirects_to_admin(self):
        route = self.route("/")
        self.assertEqual(route.endpoint.__name__, "root_redirect")

    def test_public_projection_excludes_operational_fields(self):
        paper = {
            "arxiv_id": "2401.00001",
            "title": "CAD Agent",
            "reason": "CAD impact",
            "code_status": "found",
            "code_resources": [{"name": "Official code", "url": "https://github.com/lab/cad-agent"}],
            "dataset_status": "not_mentioned",
            "dataset_resources": [],
            "analysis_source": "daily",
            "model": "private-model-name",
            "deliveries": [{"id": 7}],
            "job_id": 9,
        }
        public = main._public_paper(paper)
        self.assertEqual(public["title"], "CAD Agent")
        self.assertEqual(public["reason"], "CAD impact")
        self.assertEqual(public["code_status"], "found")
        self.assertEqual(public["code_resources"][0]["url"], "https://github.com/lab/cad-agent")
        self.assertEqual(public["dataset_status"], "not_mentioned")
        self.assertNotIn("analysis_source", public)
        self.assertNotIn("model", public)
        self.assertNotIn("deliveries", public)
        self.assertNotIn("job_id", public)


if __name__ == "__main__":
    unittest.main()
