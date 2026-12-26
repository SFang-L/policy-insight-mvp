import io
import socket
import urllib.error
import unittest
from unittest.mock import patch

from policy_engine.web_content import UnsafeUrlError, WebFetchError, _fetch_pinned, fetch_public_document, validate_public_url


class FakeResponse(io.BytesIO):
    def __init__(self, payload: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        super().__init__(payload)
        self.headers = {"Content-Type": content_type}

    def geturl(self):
        return "https://example.gov.cn/policy"


class WebContentTests(unittest.TestCase):
    @patch("policy_engine.web_content.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.27", 443))])
    def test_proxy_mapped_gov_domain_is_allowed(self, _dns):
        self.assertEqual(validate_public_url("https://city.gov.cn/policy"), "https://city.gov.cn/policy")

    @patch("policy_engine.web_content.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.27", 443))])
    def test_proxy_mapped_non_official_domain_is_rejected(self, _dns):
        with self.assertRaises(UnsafeUrlError):
            validate_public_url("https://example.com/policy")

    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.web_content._fetch_pinned")
    def test_html_fetch_extracts_visible_policy_text(self, fetch_pinned, _validate):
        html = "<html><head><title>产业政策</title><style>hidden</style></head><body><nav>菜单</nav><main><h1>产业发展办法</h1><p>本办法用于支持产业高质量发展，明确申报条件、办理程序、责任单位和实施期限。</p><p>企业应当提交真实完整的申请材料，并对材料真实性负责。</p><p>主管部门建立项目审核、监督检查和绩效评价机制，按照公开透明原则组织实施。</p></main><script>alert(1)</script></body></html>"
        fetch_pinned.return_value = ("https://example.gov.cn/policy", "text/html; charset=utf-8", html.encode())
        result = fetch_public_document("https://example.gov.cn/policy")
        self.assertEqual(result["title"], "产业政策")
        self.assertIn("申报条件", result["content"])
        self.assertNotIn("alert", result["content"])
        self.assertNotIn("菜单", result["content"])

    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.web_content._fetch_pinned")
    def test_too_short_dynamic_page_is_rejected(self, fetch_pinned, _validate):
        fetch_pinned.return_value = ("https://example.gov.cn/policy", "text/html", b"<html><body>Loading</body></html>")
        with self.assertRaises(WebFetchError):
            fetch_public_document("https://example.gov.cn/policy")

    @patch("policy_engine.web_content.urllib.request.urlopen")
    @patch("policy_engine.web_content._fetch_pinned")
    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    def test_direct_failure_falls_back_to_reader(self, _validate, fetch_pinned, urlopen):
        fetch_pinned.side_effect = urllib.error.URLError("tls")
        reader_text = (
            "Title: 政策全文\nURL Source: https://example.gov.cn/policy\nMarkdown Content:\n"
            "本规划明确产业发展目标、重点任务和保障措施。"
            "符合条件的企业可以申请专项支持，并提交真实完整材料。"
            "主管部门建立项目评审、监督检查和绩效评价机制，按照公开透明原则组织实施。" * 2
        )
        response = FakeResponse(reader_text.encode("utf-8"), "text/plain; charset=utf-8")
        urlopen.return_value = response

        result = fetch_public_document("https://example.gov.cn/policy")

        self.assertEqual(result["fetchMethod"], "jina-reader")
        self.assertTrue(result["sourceVerified"])
        self.assertIn("重点任务", result["content"])

    @patch("policy_engine.web_content.urllib.request.urlopen")
    @patch("policy_engine.web_content._fetch_pinned")
    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    def test_reader_removes_navigation_and_site_boilerplate(self, _validate, fetch_pinned, urlopen):
        fetch_pinned.side_effect = urllib.error.URLError("tls")
        reader_text = (
            "Title: 人工智能产业规划\nURL Source: https://example.gov.cn/policy\nMarkdown Content:\n"
            "小程序 手机版 搜索\n本网站不对转载内容真实性作出承诺。\n主办单位：示例部门\n"
            "本规划明确产业发展目标、重点任务和保障措施。\n"
            "符合条件的企业可以申请专项支持，并提交真实完整材料。\n"
            "主管部门建立项目评审、监督检查和绩效评价机制，按照公开透明原则组织实施。"
        )
        urlopen.return_value = FakeResponse(reader_text.encode("utf-8"), "text/plain; charset=utf-8")
        result = fetch_public_document("https://example.gov.cn/policy")
        self.assertNotIn("小程序", result["content"])
        self.assertNotIn("本网站", result["content"])
        self.assertNotIn("主办单位", result["content"])
        self.assertIn("重点任务", result["content"])

    @patch("policy_engine.web_content.urllib.request.urlopen")
    @patch("policy_engine.web_content._fetch_pinned")
    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    def test_security_challenge_is_not_accepted_as_fulltext(self, _validate, fetch_pinned, urlopen):
        fetch_pinned.side_effect = urllib.error.URLError("tls")
        blocked = "URL Source: https://example.gov.cn/policy\nMarkdown Content:\n" + "网站安全防护服务提示：由于您使用的请求方法存在潜在安全风险，被网站安全防护拦截。" * 4
        urlopen.return_value = FakeResponse(blocked.encode("utf-8"), "text/plain; charset=utf-8")
        with self.assertRaisesRegex(WebFetchError, "安全拦截"):
            fetch_public_document("https://example.gov.cn/policy")

    @patch("policy_engine.web_content.urllib.request.urlopen")
    @patch("policy_engine.web_content._fetch_pinned", side_effect=urllib.error.URLError("tls"))
    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    def test_reader_non_official_source_is_rejected(self, _validate, _fetch_pinned_mock, urlopen):
        reader_text = (
            "Title: 伪政策页\nURL Source: https://commercial.example/policy\nMarkdown Content:\n"
            "本规划明确产业发展目标、重点任务、实施措施和企业支持安排。" * 5
        )
        urlopen.return_value = FakeResponse(reader_text.encode("utf-8"), "text/plain; charset=utf-8")
        with self.assertRaisesRegex(WebFetchError, "最终来源不是"):
            fetch_public_document("https://example.gov.cn/policy")

    @patch("policy_engine.web_content.validate_public_url", side_effect=lambda url: url)
    @patch("policy_engine.web_content._fetch_pinned")
    def test_direct_non_official_final_url_is_rejected(self, fetch_pinned, _validate):
        html = "<main><p>本规划明确产业发展目标、重点任务、实施措施和企业支持安排。</p></main>" * 4
        fetch_pinned.return_value = ("https://commercial.example/policy", "text/html", html.encode())
        with self.assertRaisesRegex(UnsafeUrlError, "最终来源"):
            fetch_public_document("https://example.gov.cn/policy")

    @patch("policy_engine.web_content._PinnedHTTPSConnection")
    @patch(
        "policy_engine.web_content.socket.getaddrinfo",
        side_effect=[
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        ],
    )
    def test_fetch_pins_the_validated_address_and_does_not_reresolve_on_connect(self, getaddrinfo, connection_type):
        response = connection_type.return_value.getresponse.return_value
        response.status = 200
        response.getheader.side_effect = lambda name: "text/plain" if name == "Content-Type" else None
        response.read.side_effect = ["政策正文".encode() * 40, b""]

        final_url, _content_type, payload = _fetch_pinned("https://example.gov.cn/policy", 5)

        self.assertEqual(final_url, "https://example.gov.cn/policy")
        self.assertIn("政策正文".encode(), payload)
        self.assertEqual(getaddrinfo.call_count, 1)
        connection_type.assert_called_once_with("example.gov.cn", "93.184.216.34", 443, 5)


if __name__ == "__main__":
    unittest.main()
