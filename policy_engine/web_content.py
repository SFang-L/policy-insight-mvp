from __future__ import annotations

import io
import http.client
import ipaddress
import re
import socket
import ssl
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


MAX_WEB_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_WEB_TEXT_CHARS = 120_000
BENCHMARK_PROXY_NETWORK = ipaddress.ip_network("198.18.0.0/15")
BOILERPLATE_LINE = re.compile(
    r"(?:小程序|手机版|无障碍|长者模式|返回顶部|上一篇|下一篇|网站地图|联系我们|"
    r"版权所有|ICP备案|本网站|责任编辑|审核[：:]|主办单位[：:]|承办单位[：:]|"
    r"技术支持[：:]|主管单位(?:[：:\s]|$)|主办单位(?:[：:\s]|$)|承办单位(?:[：:\s]|$)|"
    r"(?:首页|发送范围|索引号|公开方式|信息来源|成文日期|发布日期|发布机构|主题分类|有效性)(?:[：:\s]|$)|Image\s*\d+)",
    re.I,
)
BLOCK_PAGE_MARKERS = ("网站安全防护", "请求方法存在潜在安全风险", "访问验证", "验证码")
POLICY_TEXT_MARKERS = (
    "政策", "规划", "办法", "意见", "通知", "方案", "条例", "规定",
    "实施", "目标", "任务", "措施", "支持", "申报", "部门", "企业",
)


class UnsafeUrlError(ValueError):
    pass


class WebFetchError(RuntimeError):
    pass


def _resolve_public_target(url: str) -> tuple[object, tuple[str, ...]]:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise UnsafeUrlError("只允许公开的 HTTP 或 HTTPS 地址。")
    if parsed.username or parsed.password:
        raise UnsafeUrlError("地址不能包含登录凭据。")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("地址端口无效。") from exc
    if port not in {None, 80, 443}:
        raise UnsafeUrlError("只允许标准 Web 端口。")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
        raise UnsafeUrlError("拒绝访问本机或局域网地址。")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(hostname, port or 443)}
    except socket.gaierror as exc:
        raise UnsafeUrlError("地址无法解析。") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address)
        proxy_mapped_official = ip in BENCHMARK_PROXY_NETWORK and hostname.endswith(".gov.cn")
        if not ip.is_global and not proxy_mapped_official:
            raise UnsafeUrlError("拒绝访问本机、私网或保留地址。")
    return parsed, tuple(sorted(addresses))


def validate_public_url(url: str) -> str:
    _resolve_public_target(url)
    return url


def _require_official_hostname(url: str) -> str:
    hostname = (urlparse(url).hostname or "").rstrip(".").lower()
    if hostname != "gov.cn" and not hostname.endswith(".gov.cn"):
        raise UnsafeUrlError("政策正文抓取只允许最终来源为 gov.cn 的官方地址。")
    return url


def _require_official_url(url: str) -> str:
    validate_public_url(url)
    return _require_official_hostname(url)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, hostname: str, address: str, port: int, timeout: int) -> None:
        self._pinned_address = address
        super().__init__(hostname, port=port, timeout=timeout)

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._pinned_address, self.port),
            self.timeout,
            self.source_address,
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname: str, address: str, port: int, timeout: int) -> None:
        self._pinned_address = address
        context = ssl.create_default_context()
        context.set_alpn_protocols(["http/1.1"])
        super().__init__(hostname, port=port, timeout=timeout, context=context)

    def connect(self) -> None:
        sock = socket.create_connection(
            (self._pinned_address, self.port),
            self.timeout,
            self.source_address,
        )
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _fetch_pinned(url: str, timeout: int, max_redirects: int = 5) -> tuple[str, str, bytes]:
    current_url = url
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.1",
        "Accept-Encoding": "identity",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PolicyInsight/2.0",
    }
    for redirect_count in range(max_redirects + 1):
        _require_official_hostname(current_url)
        parsed, addresses = _resolve_public_target(current_url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        target = parsed.path or "/"
        if parsed.query:
            target += f"?{parsed.query}"

        last_error: Exception | None = None
        for address in addresses:
            connection_type = _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection
            connection = connection_type(parsed.hostname, address, port, timeout)
            try:
                connection.request("GET", target, headers=headers)
                response = connection.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader("Location")
                    response.read(1024)
                    if not location:
                        raise WebFetchError("网页重定向缺少目标地址。")
                    if redirect_count >= max_redirects:
                        raise WebFetchError("网页重定向次数超过安全上限。")
                    current_url = urljoin(current_url, location)
                    _require_official_hostname(current_url)
                    break
                if response.status >= 400:
                    raise urllib.error.HTTPError(
                        current_url,
                        response.status,
                        response.reason,
                        response.headers,
                        None,
                    )
                content_type = (response.getheader("Content-Type") or "").lower()
                return current_url, content_type, _read_limited(response)
            except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                last_error = exc
            finally:
                connection.close()
        else:
            if last_error:
                raise last_error
            raise WebFetchError("网页地址没有可连接的公开 IP。")
        continue
    raise WebFetchError("网页重定向次数超过安全上限。")


class _TextExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer"}
    BLOCK_TAGS = {"article", "br", "div", "h1", "h2", "h3", "h4", "li", "main", "p", "section", "table", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
        if tag == "title":
            self.in_title = True
        if not self.skip_depth and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        if not self.skip_depth and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if not self.skip_depth and not self.in_title:
            self.parts.append(data)

    def text(self) -> str:
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(self.parts).split("\n")]
        return "\n".join(line for line in lines if line)[:MAX_WEB_TEXT_CHARS]

    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()[:300]


def _read_limited(response, limit: int = MAX_WEB_RESPONSE_BYTES) -> bytes:
    payload = response.read(limit + 1)
    if len(payload) > limit:
        raise WebFetchError("网页响应超过 5 MB 安全上限。")
    return payload


def _decode(payload: bytes, content_type: str) -> str:
    declared = re.search(r"charset=([\w-]+)", content_type, re.I)
    encodings = [declared.group(1)] if declared else []
    encodings.extend(["utf-8", "gb18030"])
    for encoding in dict.fromkeys(encodings):
        try:
            return payload.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _clean_extracted_text(value: str) -> str:
    if "Markdown Content:" in value:
        value = value.split("Markdown Content:", 1)[1]
    value = re.sub(r"!\[[^\]]*]\([^)]*\)", " ", value)
    value = re.sub(r"\[([^\]]+)]\([^)]*\)", r"\1", value)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_line in value.splitlines():
        line = re.sub(r"^[#>*+\-\s]+", "", raw_line).strip()
        line = re.sub(r"\s+", " ", line)
        if not line or BOILERPLATE_LINE.search(line) or re.fullmatch(r"[\W_\d]+", line):
            continue
        if line not in seen:
            seen.add(line)
            cleaned.append(line)
    return "\n".join(cleaned)[:MAX_WEB_TEXT_CHARS]


def _ensure_policy_text(text: str) -> None:
    if any(marker in text for marker in BLOCK_PAGE_MARKERS):
        raise WebFetchError("页面返回的是访问验证或安全拦截提示，不是政策正文。")
    if len(text) < 80:
        raise WebFetchError("页面未提取到足够政策正文。")
    chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    marker_hits = sum(marker in text for marker in POLICY_TEXT_MARKERS)
    if chinese_chars < 60 or marker_hits < 2:
        raise WebFetchError("页面内容未通过政策正文特征校验。")


def _pdf_text(payload: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise WebFetchError("服务端未安装 PDF 文本解析依赖。") from exc
    try:
        reader = PdfReader(io.BytesIO(payload))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise WebFetchError("PDF 正文解析失败。") from exc
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_WEB_TEXT_CHARS]


def _fetch_via_reader(url: str, timeout: int, direct_error: Exception) -> dict:
    request = urllib.request.Request(
        f"https://r.jina.ai/{url}",
        headers={
            "User-Agent": "PolicyInsight/2.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=max(timeout, 30)) as response:
            payload = _read_limited(response)
            content_type = (response.headers.get("Content-Type") or "text/plain").lower()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as reader_error:
        raise WebFetchError(
            f"官方站点直抓失败（{type(direct_error).__name__}），Reader 回退也失败（{type(reader_error).__name__}）。"
        ) from reader_error

    decoded = _decode(payload, content_type).strip()
    title_match = re.search(r"^Title:\s*(.+)$", decoded, re.MULTILINE)
    source_match = re.search(r"^URL Source:\s*(\S+)\s*$", decoded, re.MULTILINE)
    if not source_match:
        raise WebFetchError("Reader 未返回可核验的 URL Source。")
    source_url = urljoin(url, source_match.group(1).strip())
    try:
        _require_official_url(source_url)
    except UnsafeUrlError as exc:
        raise WebFetchError("Reader 返回的最终来源不是可核验的官方地址。") from exc
    text = _clean_extracted_text(decoded)
    _ensure_policy_text(text)
    return {
        "url": source_url,
        "title": title_match.group(1).strip()[:300] if title_match else "",
        "content": text,
        "contentLength": len(text),
        "contentType": "text/plain",
        "fetchMethod": "jina-reader",
        "sourceVerified": True,
    }


def fetch_public_document(url: str, timeout: int = 10) -> dict:
    validate_public_url(url)
    try:
        final_url, content_type, payload = _fetch_pinned(url, timeout)
        _require_official_hostname(final_url)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as direct_error:
        return _fetch_via_reader(url, timeout, direct_error)

    is_pdf = "application/pdf" in content_type or urlparse(final_url).path.lower().endswith(".pdf")
    if is_pdf:
        text = _pdf_text(payload)
        title = ""
        kind = "application/pdf"
    elif not content_type or any(value in content_type for value in ("text/html", "application/xhtml+xml", "text/plain")):
        decoded = _decode(payload, content_type)
        if "html" in content_type or re.search(r"<html\b", decoded[:1000], re.I):
            parser = _TextExtractor()
            parser.feed(decoded)
            text, title = _clean_extracted_text(parser.text()), parser.title()
            kind = "text/html"
        else:
            text, title, kind = _clean_extracted_text(decoded), "", "text/plain"
    else:
        raise WebFetchError(f"不支持抓取该内容类型：{content_type or 'unknown'}。")

    _ensure_policy_text(text)
    return {
        "url": final_url,
        "title": title,
        "content": text,
        "contentLength": len(text),
        "contentType": kind,
        "fetchMethod": "direct",
        "sourceVerified": True,
    }
