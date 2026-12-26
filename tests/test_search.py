import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from policy_engine.search import (
    MAX_PROVIDER_RESPONSE_BYTES,
    ProviderResponseError,
    SearchUnavailableError,
    _bing_rss,
    _brave,
    _document,
    _so_search,
    plan_queries,
    search_policies,
)
from policy_engine.web_content import UnsafeUrlError, validate_public_url


def result(url: str, title: str = "产业发展规划") -> dict:
    return {
        "id": f"id-{url[-4:]}",
        "title": title,
        "sourceType": "search",
        "url": url,
        "publisher": url.split("/")[2],
        "publishedAt": None,
        "content": "搜索摘要",
        "contentScope": "provider-snippet",
        "documentKind": "policy-text",
        "snippet": "搜索摘要",
        "official": url.split("/")[2].endswith(".gov.cn"),
        "provider": "bing-rss",
        "acquiredAt": "2026-07-16T00:00:00+00:00",
        "fetchStatus": "pending",
        "selected": True,
    }


class SearchTests(unittest.TestCase):
    def test_query_plan_covers_exact_official_document_types_and_pdf(self):
        plan = plan_queries("人工智能产业规划", "广东省", "省级", "deep")
        queries = "\n".join(item["query"] for item in plan)
        self.assertGreaterEqual(len(plan), 6)
        self.assertIn('"人工智能产业规划" site:gov.cn', queries)
        self.assertIn("通知 意见 办法", queries)
        self.assertIn("filetype:pdf", queries)
        self.assertIn("广东省", queries)

    @patch.dict("os.environ", {}, clear=True)
    @patch("policy_engine.search._so_search", side_effect=urllib.error.URLError("offline"))
    def test_all_provider_failures_are_explicit_and_never_return_demo(self, _mock):
        with self.assertRaises(SearchUnavailableError) as context:
            search_policies("产业政策")
        self.assertIn("全部实时查询失败", str(context.exception))

    @patch.dict("os.environ", {}, clear=True)
    @patch("policy_engine.search._enrich_fulltext")
    @patch("policy_engine.search._so_search")
    def test_multi_query_results_are_deduplicated_and_audited(self, so_search, _enrich):
        shared = "https://example.gov.cn/policy?id=1&utm_source=test"

        def response(query, **_kwargs):
            if "filetype:pdf" in query:
                raise urllib.error.URLError("partial failure")
            return [result(shared), result("https://other.gov.cn/policy/2")]

        so_search.side_effect = response
        payload = search_policies("人工智能产业规划")
        coverage = payload["coverage"]
        self.assertEqual(payload["mode"], "live")
        self.assertEqual(coverage["queriesFailed"], 1)
        self.assertGreater(coverage["rawCandidates"], coverage["uniqueCandidates"])
        self.assertEqual(coverage["officialCandidates"], 2)
        self.assertTrue(any(item["matchedQueryCount"] > 1 for item in payload["results"]))
        self.assertFalse(any(item["sourceType"] == "demo" for item in payload["results"]))

    @patch.dict("os.environ", {}, clear=True)
    @patch("policy_engine.search._enrich_fulltext")
    @patch("policy_engine.search._so_search", return_value=[])
    def test_zero_results_are_a_successful_empty_live_search(self, _so, _enrich):
        payload = search_policies("不存在的政策组合")
        self.assertEqual(payload["provider"], "360-search")
        self.assertEqual(payload["mode"], "live")
        self.assertEqual(payload["results"], [])
        self.assertEqual(payload["coverage"]["rawCandidates"], 0)

    def test_empty_oversized_and_invalid_depth_are_rejected(self):
        with self.assertRaises(ValueError):
            search_policies("")
        with self.assertRaises(ValueError):
            search_policies("政" * 121)
        with self.assertRaises(ValueError):
            search_policies("产业政策", depth="unbounded")

    @patch("policy_engine.search_providers.validate_public_url", side_effect=lambda url: url)
    def test_gov_domain_is_marked_official(self, _mock):
        document = _document("政策", "https://example.gov.cn/policy", "摘要内容足够长", "brave")
        self.assertTrue(document["official"])

    @patch.dict("os.environ", {"BRAVE_API_KEY": "test"}, clear=True)
    @patch("policy_engine.search_providers.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.search_providers.urllib.request.urlopen")
    def test_brave_success_response_and_pagination_are_parsed(self, urlopen, _validate):
        first = {"query": {"more_results_available": True}, "web": {"results": [{"title": "产业政策", "url": "https://example.gov.cn/policy", "description": "支持企业发展。"}]}}
        second = {"query": {"more_results_available": False}, "web": {"results": [{"title": "产业办法", "url": "https://other.gov.cn/policy", "description": "实施办法。"}]}}
        urlopen.side_effect = [io.BytesIO(json.dumps(first).encode()), io.BytesIO(json.dumps(second).encode())]
        results = _brave("产业", "全国", "全部")
        self.assertEqual(len(results), 2)
        self.assertTrue(all(item["provider"] == "brave" for item in results))

    @patch.dict("os.environ", {"BRAVE_API_KEY": "test"}, clear=True)
    @patch("policy_engine.search_providers.urllib.request.urlopen")
    def test_brave_schema_drift_is_rejected(self, urlopen):
        urlopen.return_value = io.BytesIO(b'{"web":[]}')
        with self.assertRaises(ProviderResponseError):
            _brave("产业")

    @patch.dict("os.environ", {"BRAVE_API_KEY": "test"}, clear=True)
    @patch("policy_engine.search_providers.urllib.request.urlopen")
    def test_brave_invalid_items_are_not_reported_as_empty(self, urlopen):
        urlopen.return_value = io.BytesIO(b'{"web":{"results":[{}]}}')
        with self.assertRaises(ProviderResponseError):
            _brave("产业")

    @patch.dict("os.environ", {"BRAVE_API_KEY": "test"}, clear=True)
    @patch("policy_engine.search_providers.urllib.request.urlopen")
    def test_brave_oversized_response_is_rejected(self, urlopen):
        urlopen.return_value = io.BytesIO(b"x" * (MAX_PROVIDER_RESPONSE_BYTES + 1))
        with self.assertRaises(ProviderResponseError):
            _brave("产业")

    @patch("policy_engine.search_providers.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.search_providers.urllib.request.urlopen")
    def test_bing_rss_success_response_is_parsed(self, urlopen, _validate):
        rss = b"<rss><channel><item><title>Policy</title><link>https://example.gov.cn/p</link><description>Useful summary text.</description><pubDate>Wed, 15 Jul 2026 00:00:00 GMT</pubDate></item></channel></rss>"
        urlopen.return_value = io.BytesIO(rss)
        results = _bing_rss("policy", "全国", "全部")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["publishedAt"], "2026-07-15")

    @patch("policy_engine.search_providers.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.search_providers.urllib.request.build_opener")
    def test_360_html_extracts_direct_url_summary_and_date(self, build_opener, _validate):
        html = '''<ul class="result"><li class="res-list"><h3 class="res-title"><a href="https://www.so.com/link?id=1" data-mdurl="https://city.gov.cn/policy/1"><em>人工智能</em>产业政策</a></h3><span class="g-c-gray">2026年3月24日 - </span><span class="res-list-summary">支持产业高质量发展</span></li></ul>'''.encode("utf-8")
        build_opener.return_value.open.return_value = io.BytesIO(html)
        results = _so_search("人工智能", planned=True)
        self.assertEqual(results[0]["url"], "https://city.gov.cn/policy/1")
        self.assertEqual(results[0]["publishedAt"], "2026-03-24")
        self.assertEqual(results[0]["provider"], "360-search")

    def test_private_url_is_rejected(self):
        with self.assertRaises(UnsafeUrlError):
            validate_public_url("http://127.0.0.1/internal")


if __name__ == "__main__":
    unittest.main()
