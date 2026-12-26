from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 500
MAX_EXTRACTED_CHARS = 10 * 1024 * 1024
SUPPORTED_SUFFIXES = {".txt", ".md", ".html", ".htm", ".docx", ".pdf"}


class DocumentParseError(ValueError):
    pass


class _TextHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self.ignored_depth += 1
        elif tag in {"p", "br", "li", "h1", "h2", "h3", "tr", "div"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self.ignored_depth:
            self.ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.ignored_depth:
            self.parts.append(data)

    def text(self) -> str:
        return _clean_text("".join(self.parts))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\t\f\v ]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _decode_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return _clean_text(raw.decode(encoding))
        except UnicodeDecodeError:
            continue
    raise DocumentParseError("无法识别文本编码，请转换为 UTF-8 后重试。")


def _parse_html(raw: bytes) -> str:
    parser = _TextHTMLParser()
    parser.feed(_decode_text(raw))
    return parser.text()


def _parse_docx(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if archive.getinfo("word/document.xml").file_size > MAX_DOCX_XML_BYTES:
                raise DocumentParseError("DOCX 解压后的正文结构过大，已停止解析。")
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise DocumentParseError("DOCX 文件损坏或结构不受支持。") from exc

    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise DocumentParseError("DOCX 正文 XML 无法解析。") from exc

    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for paragraph in root.iter(f"{namespace}p"):
        value = "".join(node.text or "" for node in paragraph.iter(f"{namespace}t"))
        if value.strip():
            paragraphs.append(value.strip())
    return _clean_text("\n".join(paragraphs))


def _parse_pdf(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentParseError("当前 Python 未安装 pypdf，暂时无法解析 PDF。") from exc

    try:
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentParseError(f"PDF 页数不能超过 {MAX_PDF_PAGES} 页。")
        parts: list[str] = []
        total = 0
        for page in reader.pages:
            value = page.extract_text() or ""
            total += len(value)
            if total > MAX_EXTRACTED_CHARS:
                raise DocumentParseError("PDF 提取文本过大，已停止解析。")
            parts.append(value)
        text = "\n".join(parts)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError("PDF 文件损坏、加密或结构不受支持。") from exc
    text = _clean_text(text)
    if not text:
        raise DocumentParseError("PDF 没有可提取文本，扫描件需要 OCR，当前 MVP 不支持。")
    return text


def _extract(raw: bytes, suffix: str) -> str:
    if suffix in {".txt", ".md"}:
        return _decode_text(raw)
    if suffix in {".html", ".htm"}:
        return _parse_html(raw)
    if suffix == ".docx":
        return _parse_docx(raw)
    if suffix == ".pdf":
        return _parse_pdf(raw)
    raise DocumentParseError("仅支持 TXT、MD、HTML、DOCX 和带文本层的 PDF。")


def parse_upload(name: str, content_base64: str) -> dict:
    safe_name = Path(name or "").name
    suffix = Path(safe_name).suffix.lower()
    if not safe_name or suffix not in SUPPORTED_SUFFIXES:
        raise DocumentParseError("文件名缺失或文件类型不受支持。")
    if not isinstance(content_base64, str):
        raise DocumentParseError("文件内容格式错误。")

    payload = content_base64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DocumentParseError("文件内容不是有效的 Base64。") from exc
    if not raw:
        raise DocumentParseError("文件为空。")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise DocumentParseError("单个文件不能超过 10 MB。")

    text = _extract(raw, suffix)
    if len(text) > MAX_EXTRACTED_CHARS:
        raise DocumentParseError("提取文本过大，已停止解析。")
    if len(text) < 8:
        raise DocumentParseError("提取到的正文过短，无法用于研判。")
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return {
        "id": f"upload-{digest}",
        "title": Path(safe_name).stem,
        "sourceType": "upload",
        "url": None,
        "publisher": "用户上传",
        "publishedAt": None,
        "content": text,
        "contentScope": "fulltext",
        "documentKind": "unknown",
        "snippet": text[:180],
        "official": False,
        "provider": "upload",
        "acquiredAt": _now(),
        "selected": True,
    }


def pdf_supported() -> bool:
    try:
        import pypdf  # noqa: F401

        return True
    except ImportError:
        return False
