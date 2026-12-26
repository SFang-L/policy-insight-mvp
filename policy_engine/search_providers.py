from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from xml.etree import ElementTree

from .web_content import UnsafeUrlError, validate_public_url


MAX_PROVIDER_RESPONSE_BYTES = 2 * 1024 * 1024


class ProviderResponseError(RuntimeError):
    pass


def _read_limited(response, limit: int = MAX_PROVIDER_RESPONSE_BYTES) -> bytes:
    payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ProviderResponseError("Provider 响应体超过安全上限。")
    return payload


def configured_provider() -> str:
    return "brave" if os.getenv("BRAVE_API_KEY") else "360-search"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _official(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host == "gov.cn" or host.endswith(".gov.cn")


def _document_kind(title: str, snippet: str) -> str:
    value = f"{title} {snippet}"
    if re.search(r"解读|答记者问|政策问答|图解", value):
        return "interpretation"
    if re.search(r"办法|通知|意见|条例|规划|方案|规定|决定|批复|公告|指南", title):
        return "policy-text"
    return "unknown"


def _clean_html(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value or "")).strip()


def _document(title: str, url: str, snippet: str, provider: str, published: str | None = None) -> dict:
    validate_public_url(url)
    clean_snippet = (_clean_html(snippet) or "搜索服务未返回摘要，请打开原文核对。")[:4000]
    clean_title = _clean_html(title) or "未命名政策材料"
    return {
        "id": f"search-{hashlib.sha256(url.encode('utf-8')).hexdigest()[:16]}",
        "title": clean_title,
        "sourceType": "search",
        "url": url,
        "publisher": urllib.parse.urlparse(url).hostname or "未知来源",
        "publishedAt": published,
        "content": clean_snippet,
        "contentScope": "provider-snippet",
        "documentKind": _document_kind(clean_title, clean_snippet),
        "snippet": clean_snippet[:220],
        "official": _official(url),
        "provider": provider,
        "acquiredAt": _now(),
        "fetchStatus": "pending" if _official(url) else "skipped-non-official",
        "sourceVerified": False,
        "selected": True,
    }


def _legacy_query(query: str, region: str, level: str) -> str:
    parts = [query.strip(), "政策"]
    if region and region != "全国":
        parts.append(region.strip())
    if level and level != "全部":
        parts.append(level.strip())
    return " ".join(dict.fromkeys(part for part in parts if part))


def _date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def _bing_rss(query: str, region: str = "全国", level: str = "全部", *, planned: bool = False) -> list[dict]:
    search_text = query if planned else _legacy_query(query, region, level)
    params = urllib.parse.urlencode({"q": search_text, "format": "rss", "setlang": "zh-cn", "cc": "cn"})
    request = urllib.request.Request(
        f"https://www.bing.com/search?{params}",
        headers={"Accept": "application/rss+xml,application/xml", "User-Agent": "Mozilla/5.0 PolicyInsight/2.0"},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        root = ElementTree.fromstring(_read_limited(response, 1024 * 1024))
    documents: list[dict] = []
    for item in root.findall(".//item")[:10]:
        try:
            documents.append(
                _document(
                    item.findtext("title", ""),
                    item.findtext("link", ""),
                    item.findtext("description", ""),
                    "bing-rss",
                    _date(item.findtext("pubDate")),
                )
            )
        except UnsafeUrlError:
            continue
    return documents


class _SoResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self.current: dict | None = None
        self.in_heading = False
        self.in_title = False
        self.in_summary = False
        self.in_date = False

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        values = dict(attrs)
        classes = set(values.get("class", "").split())
        if tag == "li" and "res-list" in classes:
            self.current = {"url": "", "title": [], "summary": [], "date": []}
        elif self.current and tag == "h3" and "res-title" in classes:
            self.in_heading = True
        elif self.current and tag == "a" and self.in_heading:
            self.current["url"] = values.get("data-mdurl", "")
            self.in_title = True
        elif self.current and tag == "span" and "res-list-summary" in classes:
            self.in_summary = True
        elif self.current and tag == "span" and "g-c-gray" in classes:
            self.in_date = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.in_title = False
        elif tag == "h3":
            self.in_heading = False
        elif tag == "span":
            self.in_summary = False
            self.in_date = False
        elif tag == "li" and self.current:
            if self.current["url"] and self.current["title"]:
                self.results.append(self.current)
            self.current = None

    def handle_data(self, data: str) -> None:
        if not self.current:
            return
        if self.in_title:
            self.current["title"].append(data)
        elif self.in_summary:
            self.current["summary"].append(data)
        elif self.in_date:
            self.current["date"].append(data)


def _so_date(value: str) -> str | None:
    matched = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", value)
    if not matched:
        return None
    year, month, day = (int(part) for part in matched.groups())
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return None


def _so_search(query: str, region: str = "全国", level: str = "全部", *, planned: bool = False) -> list[dict]:
    search_text = query if planned else _legacy_query(query, region, level)
    params = urllib.parse.urlencode({"q": search_text, "src": "srp"})
    request = urllib.request.Request(
        f"https://www.so.com/s?{params}",
        headers={
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
        },
    )
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    with opener.open(request, timeout=15) as response:
        payload = _read_limited(response).decode("utf-8", errors="replace")
    parser = _SoResultParser()
    parser.feed(payload)
    if not parser.results and re.search(r"安全验证|验证码|访问异常", payload):
        raise ProviderResponseError("360 搜索触发访问验证。")
    documents = []
    for item in parser.results[:20]:
        try:
            documents.append(
                _document(
                    "".join(item["title"]),
                    item["url"],
                    "".join(item["summary"]),
                    "360-search",
                    _so_date("".join(item["date"])),
                )
            )
        except UnsafeUrlError:
            continue
    if parser.results and not documents:
        raise ProviderResponseError("360 搜索返回了结果，但官方 URL 均未通过安全校验。")
    return documents


def _brave(
    query: str,
    region: str = "全国",
    level: str = "全部",
    *,
    planned: bool = False,
    max_pages: int = 2,
) -> list[dict]:
    search_text = query if planned else _legacy_query(query, region, level)
    documents: list[dict] = []
    for offset in range(max_pages):
        params = urllib.parse.urlencode(
            {"q": search_text, "count": 20, "offset": offset, "country": "CN", "search_lang": "zh-hans", "extra_snippets": "true"}
        )
        request = urllib.request.Request(
            f"https://api.search.brave.com/res/v1/web/search?{params}",
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": os.environ["BRAVE_API_KEY"],
                "User-Agent": "PolicyInsight/2.0",
            },
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.loads(_read_limited(response))
        web = payload.get("web")
        results = web.get("results") if isinstance(web, dict) else None
        if not isinstance(results, list):
            raise ProviderResponseError("Brave 响应结构不符合约定。")
        accepted_before = len(documents)
        for item in results:
            if not isinstance(item, dict):
                continue
            title, url, description = item.get("title", ""), item.get("url", ""), item.get("description", "")
            extras = item.get("extra_snippets", [])
            if isinstance(extras, list):
                description = " ".join([description, *[value for value in extras if isinstance(value, str)]])
            if not all(isinstance(value, str) for value in (title, url, description)) or not url.strip():
                continue
            try:
                documents.append(_document(title, url, description, "brave"))
            except UnsafeUrlError:
                continue
        if results and len(documents) == accepted_before:
            raise ProviderResponseError("Brave 返回了非空结果，但没有可接受的结构化条目。")
        query_meta = payload.get("query")
        if not isinstance(query_meta, dict) or not query_meta.get("more_results_available"):
            break
    return documents
