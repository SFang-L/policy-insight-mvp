import base64
import io
import unittest
import zipfile
from unittest.mock import Mock, patch

from policy_engine.documents import DocumentParseError, MAX_DOCX_XML_BYTES, MAX_EXTRACTED_CHARS, _parse_docx, _parse_pdf, parse_upload


def encoded(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


class DocumentTests(unittest.TestCase):
    def test_txt_upload_returns_source_document(self):
        document = parse_upload("policy.txt", encoded("第一条 支持企业申请补贴。\n第二条 申报截止日期为年底。".encode()))
        self.assertEqual(document["sourceType"], "upload")
        self.assertEqual(document["provider"], "upload")
        self.assertEqual(document["contentScope"], "fulltext")
        self.assertIn("支持企业", document["content"])
        self.assertTrue(document["selected"])

    def test_html_strips_scripts_and_keeps_text(self):
        raw = b"<html><style>bad</style><body><h1>Policy</h1><script>secret()</script><p>Useful content here.</p></body></html>"
        document = parse_upload("policy.html", encoded(raw))
        self.assertIn("Policy", document["content"])
        self.assertIn("Useful content", document["content"])
        self.assertNotIn("secret", document["content"])

    def test_docx_extracts_paragraphs(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
        <w:p><w:r><w:t>Policy title</w:t></w:r></w:p><w:p><w:r><w:t>Application conditions</w:t></w:r></w:p>
        </w:body></w:document>'''
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("word/document.xml", xml)
        document = parse_upload("policy.docx", encoded(stream.getvalue()))
        self.assertEqual(document["content"], "Policy title\nApplication conditions")

    def test_rejects_invalid_base64_and_extension(self):
        with self.assertRaises(DocumentParseError):
            parse_upload("policy.txt", "not base64")
        with self.assertRaises(DocumentParseError):
            parse_upload("policy.exe", encoded(b"not allowed"))

    def test_docx_rejects_oversized_extracted_xml(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("word/document.xml", b"<document/>")
        oversized = Mock(file_size=MAX_DOCX_XML_BYTES + 1)
        with patch("zipfile.ZipFile.getinfo", return_value=oversized):
            with self.assertRaisesRegex(DocumentParseError, "正文结构过大"):
                _parse_docx(stream.getvalue())

    def test_pdf_rejects_excessive_page_count_before_extraction(self):
        reader = Mock(pages=[Mock()] * 501)
        with patch("pypdf.PdfReader", return_value=reader):
            with self.assertRaisesRegex(DocumentParseError, "500"):
                _parse_pdf(b"fake pdf")

    def test_docx_rejects_extracted_text_over_global_limit(self):
        text = b"a" * (MAX_EXTRACTED_CHARS + 1)
        xml = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text + b"</w:t></w:r></w:p></w:body></w:document>"
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", xml)
        with self.assertRaisesRegex(DocumentParseError, "提取文本过大"):
            parse_upload("large.docx", encoded(stream.getvalue()))

    def test_pdf_rejects_extracted_text_over_global_limit(self):
        page = Mock(extract_text=Mock(return_value="a" * (MAX_EXTRACTED_CHARS + 1)))
        with patch("pypdf.PdfReader", return_value=Mock(pages=[page])):
            with self.assertRaisesRegex(DocumentParseError, "文本过大"):
                _parse_pdf(b"fake pdf")


if __name__ == "__main__":
    unittest.main()
