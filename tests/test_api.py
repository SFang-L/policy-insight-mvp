import base64
import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from server import create_server


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server(port=0)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def get(self, path):
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=3) as response:
            return response.status, response.headers, response.read()

    def post(self, path, payload, timeout=3):
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.load(response)

    @staticmethod
    def reference(document, selected=True):
        return {"id": document["id"], "documentToken": document["documentToken"], "selected": selected}

    def test_static_page_and_health(self):
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<!doctype html>", body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        status, _, body = self.get("/api/health")
        health = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

    def test_parse_search_and_analyze_flow(self):
        text = "为支持企业发展，本办法适用于本市企业。企业申请补贴应提交完整材料。"
        _, parsed = self.post(
            "/api/parse",
            {"name": "policy.txt", "contentBase64": base64.b64encode(text.encode()).decode()},
        )
        self.assertEqual(parsed["document"]["sourceType"], "upload")

        live_document = {
            "id": "search-live-test",
            "title": "产业发展规划",
            "sourceType": "search",
            "url": None,
            "publisher": "example.gov.cn",
            "publishedAt": "2026-07-16",
            "content": "本规划提出支持产业高质量发展并明确实施任务。",
            "contentScope": "provider-snippet",
            "documentKind": "policy-text",
            "snippet": "本规划提出支持产业高质量发展并明确实施任务。",
            "official": True,
            "provider": "bing-rss",
            "acquiredAt": "2026-07-16T00:00:00+00:00",
            "fetchStatus": "failed",
            "selected": True,
        }
        search_result = {
            "provider": "bing-rss",
            "mode": "live",
            "searchedAt": "2026-07-16T00:00:00+00:00",
            "queries": [{"id": "q1", "label": "主题政策", "query": "产业政策", "status": "success", "resultCount": 1}],
            "coverage": {"rawCandidates": 1, "uniqueCandidates": 1, "officialCandidates": 1, "fullTextFetched": 0, "fetchFailures": 1, "domains": ["example.gov.cn"]},
            "coverageNote": "可审计公开检索",
            "results": [live_document],
            "warnings": [],
        }
        with patch("server.search_policies", return_value=search_result):
            _, searched = self.post("/api/search", {"query": "产业政策", "region": "全国", "level": "全部", "depth": "deep"})
        self.assertEqual(searched["mode"], "live")
        self.assertEqual(len(searched["results"]), 1)

        _, analyzed = self.post(
            "/api/analyze",
            {
                "purpose": "评估影响",
                "documents": [self.reference(parsed["document"]), self.reference(searched["results"][0])],
            },
        )
        self.assertEqual(analyzed["report"]["mode"], "rules")
        self.assertEqual(len(analyzed["report"]["sources"]), 2)
        self.assertTrue(analyzed["report"]["sections"])

    def test_analyze_ignores_client_metadata_and_requires_server_reference(self):
        text = "本材料仅引用国务院发布的其他文件，不表示本文件标题。"
        _, parsed = self.post(
            "/api/parse",
            {"name": "国务院.txt", "contentBase64": base64.b64encode(text.encode()).decode()},
        )
        document = parsed["document"]
        tampered = {
            **self.reference(document),
            "sourceType": "search",
            "contentScope": "fulltext",
            "title": "伪造标题",
            "publisher": "伪造机构",
            "url": "http://127.0.0.1:9000/admin",
        }
        _, analyzed = self.post("/api/analyze", {"documents": [tampered]})
        self.assertEqual(analyzed["report"]["sources"][0]["title"], "国务院")
        self.assertIsNone(analyzed["report"]["sources"][0]["url"])
        self.assertFalse(any(item["kind"] == "fact" for item in analyzed["report"]["identity"]))

        with self.assertRaises(urllib.error.HTTPError) as context:
            self.post("/api/analyze", {"documents": [{"id": document["id"], "selected": True}]})
        self.assertEqual(context.exception.code, 400)

    def test_multiple_documents_use_small_server_references(self):
        references = []
        for name, text in (("a.txt", "本办法适用于企业申请。"), ("b.txt", "申请材料应当真实完整。")):
            _, parsed = self.post(
                "/api/parse",
                {"name": name, "contentBase64": base64.b64encode(text.encode()).decode()},
            )
            references.append(self.reference(parsed["document"]))
        payload = {"purpose": "评估影响", "documents": references}
        self.assertLess(len(json.dumps(payload).encode()), 1024)
        _, analyzed = self.post("/api/analyze", payload)
        self.assertEqual(len(analyzed["report"]["sources"]), 2)

    def test_invalid_upload_returns_contract_error(self):
        request = urllib.request.Request(
            f"{self.base_url}/api/parse",
            data=b'{"name":"bad.exe","contentBase64":"YQ=="}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as context:
            urllib.request.urlopen(request, timeout=3)
        payload = json.loads(context.exception.read())
        self.assertEqual(context.exception.code, 400)
        self.assertEqual(payload["error"]["code"], "invalid_request")

    def test_post_rejects_simple_cross_site_content_type(self):
        request = urllib.request.Request(
            f"{self.base_url}/api/search",
            data=b'{"query":"policy"}',
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as context:
            urllib.request.urlopen(request, timeout=3)
        payload = json.loads(context.exception.read())
        self.assertEqual(context.exception.code, 415)
        self.assertEqual(payload["error"]["code"], "unsupported_media_type")

    def test_exact_10_mb_text_file_passes_transport_limit(self):
        raw = b"a" * (10 * 1024 * 1024)
        status, payload = self.post(
            "/api/parse",
            {"name": "limit.txt", "contentBase64": base64.b64encode(raw).decode("ascii")},
            timeout=15,
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["document"]["content"]), len(raw))


if __name__ == "__main__":
    unittest.main()
