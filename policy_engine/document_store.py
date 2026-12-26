from __future__ import annotations

import secrets
import threading
from collections import OrderedDict

from .web_content import UnsafeUrlError, validate_public_url


TRUSTED_DEMO_URLS = {
    "https://sousuo.www.gov.cn/zcwjk/policyDocumentLibrary",
    "https://flk.npc.gov.cn/",
    "https://www.sc.gov.cn/10462/zfwjts/2024/1/29/04f7a7413c15477a91a9fdc288de0d9c.shtml",
}
MAX_STORE_BYTES = 50 * 1024 * 1024


class DocumentReferenceError(ValueError):
    pass


class DocumentStore:
    """Process-local source of truth for parsed and searched materials."""

    def __init__(self, capacity: int = 100, max_content_bytes: int = MAX_STORE_BYTES) -> None:
        self.capacity = capacity
        self.max_content_bytes = max_content_bytes
        self._documents: OrderedDict[str, tuple[str, dict, int]] = OrderedDict()
        self._total_bytes = 0
        self._lock = threading.Lock()

    def register(self, document: dict) -> dict:
        normalized = dict(document)
        document_id = str(normalized.get("id", "")).strip()
        if not document_id:
            raise DocumentReferenceError("材料缺少有效标识。")
        source_type = normalized.get("sourceType")
        allowed_scopes = {
            "upload": {"fulltext"},
            "search": {"provider-snippet", "fulltext"},
            "demo": {"demo-summary"},
        }.get(source_type, set())
        if normalized.get("contentScope") not in allowed_scopes:
            raise DocumentReferenceError("材料来源与内容范围不一致。")
        if source_type == "search" and normalized.get("contentScope") == "fulltext":
            if normalized.get("official") is not True or normalized.get("sourceVerified") is not True:
                raise DocumentReferenceError("网络正文未通过官方最终来源核验。")
        url = normalized.get("url")
        if url:
            url = str(url)
            if source_type == "demo" and url in TRUSTED_DEMO_URLS:
                normalized["url"] = url
            else:
                try:
                    normalized["url"] = validate_public_url(url)
                except UnsafeUrlError as exc:
                    raise DocumentReferenceError(str(exc)) from exc
        token = secrets.token_urlsafe(32)
        normalized.setdefault("selected", True)
        content_bytes = len(str(normalized.get("content", "")).encode("utf-8"))
        if content_bytes > self.max_content_bytes:
            raise DocumentReferenceError("单份材料正文超过服务端材料库容量。")
        with self._lock:
            previous = self._documents.pop(document_id, None)
            if previous:
                self._total_bytes -= previous[2]
            self._documents[document_id] = (token, normalized, content_bytes)
            self._total_bytes += content_bytes
            self._documents.move_to_end(document_id)
            while len(self._documents) > self.capacity or self._total_bytes > self.max_content_bytes:
                _, (_, _, evicted_bytes) = self._documents.popitem(last=False)
                self._total_bytes -= evicted_bytes
        return {**normalized, "documentToken": token}

    def resolve(self, references: list[dict]) -> list[dict]:
        if not references:
            raise DocumentReferenceError("请至少选择一份材料。")
        if len(references) > 20:
            raise DocumentReferenceError("单次最多分析 20 份材料。")
        resolved: list[dict] = []
        with self._lock:
            for reference in references:
                if not isinstance(reference, dict):
                    raise DocumentReferenceError("材料引用格式错误。")
                document_id = str(reference.get("id", ""))
                stored = self._documents.get(document_id)
                token = str(reference.get("documentToken", ""))
                if not stored or not secrets.compare_digest(token, stored[0]):
                    raise DocumentReferenceError("材料引用已失效，请重新检索或上传。")
                document = dict(stored[1])
                document["selected"] = reference.get("selected", True) is not False
                resolved.append(document)
        return resolved
