from __future__ import annotations

import argparse
import json
import mimetypes
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from policy_engine.analysis import analyze
from policy_engine.document_store import DocumentReferenceError, DocumentStore
from policy_engine.documents import DocumentParseError, parse_upload, pdf_supported
from policy_engine.search import SearchUnavailableError, configured_provider, search_policies


ROOT = Path(__file__).resolve().parent
APP_ROOT = ROOT / "app"
# A 10 MB file expands to roughly 13.34 MB when Base64 encoded inside JSON.
MAX_REQUEST_BYTES = 15 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail


class PolicyHandler(BaseHTTPRequestHandler):
    server_version = "PolicyInsightMVP"

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, error: ApiError) -> None:
        body = {"code": error.code, "message": error.message}
        if error.detail:
            body["detail"] = error.detail
        self._json({"error": body}, error.status)

    def _check_host(self) -> None:
        try:
            hostname = urlparse(f"//{self.headers.get('Host', '')}").hostname
        except ValueError as exc:
            raise ApiError(400, "invalid_host", "Host 请求头无效。") from exc
        if hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ApiError(403, "forbidden_host", "本地服务只接受回环地址访问。")

    def _read_json(self) -> dict:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "unsupported_media_type", "接口只接受 application/json。")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ApiError(400, "invalid_length", "请求长度无效。") from exc
        if length <= 0:
            raise ApiError(400, "empty_body", "请求体不能为空。")
        if length > MAX_REQUEST_BYTES:
            raise ApiError(413, "request_too_large", "请求体不能超过 15 MB。")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "invalid_json", "请求体不是有效的 UTF-8 JSON。") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "invalid_json", "请求体必须是 JSON 对象。")
        return payload

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._check_host()
            path = urlparse(self.path).path
            if path == "/api/health":
                self._json(
                    {
                        "ok": True,
                        "searchProvider": configured_provider(),
                        "analysisMode": os.getenv("OPENAI_MODEL", "gpt-5.6-terra") if os.getenv("OPENAI_API_KEY") else "rules",
                        "pdfSupport": pdf_supported(),
                    }
                )
                return
            self._serve_static(path)
        except ApiError as exc:
            self._error(exc)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._check_host()
            payload = self._read_json()
            path = urlparse(self.path).path
            if path == "/api/parse":
                document = parse_upload(str(payload.get("name", "")), payload.get("contentBase64", ""))
                self._json({"document": self.server.document_store.register(document)})
            elif path == "/api/search":
                result = search_policies(
                    str(payload.get("query", "")),
                    str(payload.get("region", "全国")),
                    str(payload.get("level", "全部")),
                    str(payload.get("depth", "deep")),
                    payload.get("officialOnly", True) is not False,
                )
                result["results"] = [self.server.document_store.register(item) for item in result["results"]]
                self._json(result)
            elif path == "/api/analyze":
                references = payload.get("documents", [])
                if not isinstance(references, list):
                    raise ApiError(400, "invalid_documents", "documents 必须是数组。")
                documents = self.server.document_store.resolve(references)
                report, warnings = analyze(str(payload.get("purpose", "")), documents)
                self._json({"report": report, "warnings": warnings})
            else:
                raise ApiError(404, "not_found", "接口不存在。")
        except ApiError as exc:
            self._error(exc)
        except SearchUnavailableError as exc:
            self._error(ApiError(503, "search_unavailable", str(exc)))
        except (DocumentParseError, DocumentReferenceError, ValueError) as exc:
            self._error(ApiError(400, "invalid_request", str(exc)))
        except Exception as exc:
            self._error(ApiError(500, "internal_error", "处理失败，请检查输入或稍后重试。", type(exc).__name__))

    def _serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in {"", "/"} else unquote(request_path).lstrip("/")
        candidate = (APP_ROOT / relative).resolve()
        if APP_ROOT not in candidate.parents and candidate != APP_ROOT:
            raise ApiError(403, "forbidden", "禁止访问该路径。")
        if not candidate.is_file():
            raise ApiError(404, "not_found", "页面不存在。")
        content = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {"application/javascript", "application/json"}:
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(content)


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), PolicyHandler)
    server.daemon_threads = True
    server.document_store = DocumentStore()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="策读工作台本地服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = create_server(args.host, args.port)
    print(f"策读工作台：http://{args.host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
