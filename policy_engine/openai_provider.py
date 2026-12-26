from __future__ import annotations

import json
import os
import urllib.request

MAX_MODEL_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_MODEL_REQUEST_BYTES = 1024 * 1024


EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {"documentId": {"type": "string"}, "quote": {"type": "string", "minLength": 8, "maxLength": 260}},
    "required": ["documentId", "quote"],
    "additionalProperties": False,
}

INSIGHT_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "minLength": 8, "maxLength": 1000},
        "evidence": {"type": "array", "items": EVIDENCE_SCHEMA, "minItems": 1, "maxItems": 6},
    },
    "required": ["text", "evidence"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": INSIGHT_SCHEMA,
        "actions": {"type": "array", "items": INSIGHT_SCHEMA, "minItems": 1, "maxItems": 8},
    },
    "required": ["summary", "actions"],
    "additionalProperties": False,
}


def _output_text(payload: dict) -> str:
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"]
    parts: list[str] = []
    for item in payload.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                parts.append(content["text"])
    return "".join(parts)


def _read_response(response) -> dict:
    payload = response.read(MAX_MODEL_RESPONSE_BYTES + 1)
    if len(payload) > MAX_MODEL_RESPONSE_BYTES:
        raise ValueError("模型响应体超过 2 MB。")
    return json.loads(payload)


def validate_enhancement(enhancement: dict, documents: list[dict]) -> dict:
    document_map = {str(doc.get("id")): doc for doc in documents if doc.get("selected", True)}

    def insight(value: dict) -> dict:
        if not isinstance(value, dict) or not isinstance(value.get("text"), str) or not value["text"].strip():
            raise ValueError("模型结论缺少有效文本。")
        normalized: list[dict] = []
        for evidence in value.get("evidence", []):
            document = document_map.get(str(evidence.get("documentId"))) if isinstance(evidence, dict) else None
            quote = str(evidence.get("quote", "")).strip() if isinstance(evidence, dict) else ""
            if not document or len(quote) < 8 or quote not in str(document.get("content", "")):
                raise ValueError("模型证据无法在所选材料中逐字核验。")
            normalized.append({"documentId": document["id"], "quote": quote[:260], "url": document.get("url")})
        if not normalized:
            raise ValueError("模型结论没有可核验证据。")
        return {"text": value["text"].strip(), "kind": "inference", "evidence": normalized}

    if not isinstance(enhancement, dict) or not isinstance(enhancement.get("actions"), list):
        raise ValueError("模型返回结构不符合约定。")
    return {"summary": insight(enhancement.get("summary")), "actions": [insight(item) for item in enhancement["actions"]]}


def enhance_report(report: dict, documents: list[dict]) -> dict:
    materials = [
        {
            "id": doc.get("id"),
            "title": doc.get("title"),
            "content": str(doc.get("content", ""))[:12000],
        }
        for doc in documents
        if doc.get("selected", True)
    ]
    instruction = (
        "你是政策研究助理。仅基于给定材料和规则报告，生成执行摘要与行动项。"
        "每一项都属于推断，必须引用材料中的逐字原句并给出 documentId；"
        "不得把搜索摘要当完整原文，不得补充事实，不得宣称这是官方解读。"
    )
    request_body = {
        "model": os.getenv("OPENAI_MODEL", "gpt-5.6-terra"),
        "input": f"{instruction}\n\n规则报告：{json.dumps(report, ensure_ascii=False)}\n\n材料：{json.dumps(materials, ensure_ascii=False)}",
        "text": {"format": {"type": "json_schema", "name": "policy_report_enhancement", "strict": True, "schema": SCHEMA}},
    }
    request_data = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
    if len(request_data) > MAX_MODEL_REQUEST_BYTES:
        raise ValueError("模型请求体超过 1 MB，请减少材料数量或长度。")
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=request_data,
        headers={
            "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = _read_response(response)
    return validate_enhancement(json.loads(_output_text(payload)), documents)
