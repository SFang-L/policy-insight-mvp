from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone


SECTION_RULES = [
    ("background", "背景、依据与目的", ("背景", "依据", "为了", "目的", "根据")),
    ("scope", "适用范围与对象", ("适用", "对象", "范围", "企业", "个人", "单位")),
    ("measures", "核心举措与量化指标", ("支持", "鼓励", "补贴", "奖励", "措施", "重点", "推进", "万元", "%")),
    ("process", "条件、材料、程序、时限与责任单位", ("申报", "申请", "材料", "条件", "流程", "审核", "受理", "时限", "截止", "负责")),
    ("risks", "易误解点、权责、衔接与风险", ("应当", "不得", "权利", "义务", "责任", "处罚", "修订", "废止", "调整", "风险")),
]
MAX_SENTENCE_CHARS = 1000
BOILERPLATE_MARKERS = (
    "小程序", "手机版", "无障碍", "长者模式", "返回顶部", "上一篇", "下一篇", "网站地图",
    "联系我们", "版权所有", "ICP备案", "本网站", "责任编辑", "审核：", "主办单位", "承办单位",
    "技术支持：", "主管单位", "免责声明", "转载", "侵权", "搜索服务未返回摘要",
    "网站安全防护", "请求方法存在潜在安全风险", "访问验证", "验证码",
    "首页", "发送范围", "索引号", "公开方式", "信息来源", "成文日期", "发布机构", "主题分类", "有效性",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sentences(text: str) -> list[str]:
    values = re.split(r"(?<=[。！？；])|\n+", text or "")
    sentences = []
    for value in values:
        sentence = re.sub(r"\s+", " ", value).strip()[:MAX_SENTENCE_CHARS]
        if len(sentence) < 12 or any(marker in sentence for marker in BOILERPLATE_MARKERS):
            continue
        if len(re.findall(r"[\u4e00-\u9fff]", sentence)) < 8:
            continue
        sentences.append(sentence)
    return sentences


def _evidence(document: dict, quote: str) -> dict:
    return {"documentId": document["id"], "quote": quote[:260], "url": document.get("url")}


def _verified_fulltext(document: dict) -> bool:
    if document.get("contentScope") != "fulltext":
        return False
    if document.get("sourceType") == "upload":
        return True
    return (
        document.get("sourceType") == "search"
        and document.get("official") is True
        and document.get("fetchStatus") == "success"
        and document.get("sourceVerified") is True
    )


def _content_kind(document: dict) -> str:
    return "fact" if _verified_fulltext(document) else "inference"


def _pick(documents: list[dict], keywords: tuple[str, ...], limit: int = 3) -> list[dict]:
    candidates: list[tuple[int, int, dict, str]] = []
    for document_index, document in enumerate(documents):
        for sentence_index, sentence in enumerate(_sentences(str(document.get("content", "")))):
            matched = sum(keyword in sentence for keyword in keywords)
            if not matched:
                continue
            if document.get("contentScope") != "fulltext" and any(
                marker in sentence for marker in ("演示摘要", "离线流程测试", "实时抓取")
            ):
                continue
            policy_terms = sum(term in sentence for term in ("政策", "规划", "产业", "企业", "目标", "任务", "措施", "实施"))
            score = matched * 5 + policy_terms * 2 + (3 if _verified_fulltext(document) else 0)
            candidates.append((score, -sentence_index, document, sentence))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    items: list[dict] = []
    seen_sentences: set[str] = set()
    used_documents: set[str] = set()
    for _, _, document, sentence in candidates:
        if sentence in seen_sentences or document["id"] in used_documents:
            continue
        seen_sentences.add(sentence)
        used_documents.add(document["id"])
        items.append({"text": sentence, "kind": _content_kind(document), "evidence": [_evidence(document, sentence)]})
        if len(items) == limit:
            break
    return items


def _identity(documents: list[dict]) -> list[dict]:
    titles = [str(doc.get("title") or "未命名材料") for doc in documents]
    publishers = sorted({str(doc.get("publisher") or "未知来源") for doc in documents})
    dates = sorted({str(doc.get("publishedAt")) for doc in documents if doc.get("publishedAt")})
    return [
        {"label": "文件标题", "value": titles[0] if len(titles) == 1 else f"联合研判 {len(titles)} 份材料，完整标题见材料来源清单", "kind": "inference", "evidence": []},
        {"label": "文号", "value": "自动研判不确认文号，需核对官方原文", "kind": "gap", "evidence": []},
        {"label": "发布机构/来源", "value": "、".join(publishers), "kind": "inference", "evidence": []},
        {"label": "发布日期", "value": "、".join(dates) if dates else "材料未明确", "kind": "inference" if dates else "gap", "evidence": []},
        {"label": "效力/时效提示", "value": "自动研判不确认效力状态，需在官方来源核对", "kind": "gap", "evidence": []},
    ]


def _action_items(documents: list[dict]) -> list[dict]:
    found = _pick(documents, ("应当", "不得", "申报", "申请", "截止", "材料", "条件"), 4)
    items = [
        {"text": f"核对并落实：{item['text'][:90]}", "kind": "inference", "evidence": item["evidence"]}
        for item in found
    ]
    if not items:
        items.append({"text": "补充正式政策原文，并由业务、法务或申报负责人逐条核对适用条件。", "kind": "gap", "evidence": []})
    items.append({"text": "对所有关键结论打开来源链接复核，记录版本、发布日期和核验人。", "kind": "inference", "evidence": []})
    return items


def _gaps(documents: list[dict], sections: list[dict]) -> list[str]:
    gaps: list[str] = []
    if any(doc.get("sourceType") == "demo" for doc in documents):
        gaps.append("包含离线演示摘要，必须替换或补充实时官方原文后再用于决策。")
    if any(doc.get("contentScope") != "fulltext" for doc in documents):
        gaps.append("部分网络材料仅含 Provider 摘要，必须打开来源链接核对完整政策正文。")
    if any(doc.get("sourceType") == "search" and not _verified_fulltext(doc) for doc in documents):
        gaps.append("部分网络材料未通过官方最终来源核验，只能作为检索线索，不能作为政策事实。")
    if any(not doc.get("publishedAt") for doc in documents):
        gaps.append("部分材料缺少发布日期，无法确认时效性。")
    if any(not doc.get("url") and doc.get("sourceType") != "upload" for doc in documents):
        gaps.append("部分网络材料缺少原文链接。")
    if len(documents) > 1:
        gaps.append("多文件联合研判尚未自动确认上下位、替代或冲突关系；需核对发文机关、文号、适用范围和效力状态。")
        dated = sorted(
            (str(doc.get("publishedAt")), str(doc.get("title") or "未命名材料"))
            for doc in documents
            if doc.get("publishedAt")
        )
        if len({date for date, _ in dated}) > 1:
            order = "；".join(f"{date} {title}" for date, title in dated)
            gaps.append(f"材料发布日期先后：{order}。较新发布日期不自动代表取代旧文件，需核对修订或废止依据。")
    missing = [section["title"] for section in sections if section["items"][0]["kind"] == "gap"]
    if missing:
        gaps.append(f"材料未提供足够信息：{'、'.join(missing)}。")
    return gaps or ["未发现结构性缺口，但仍需由政策发布机关或专业人员复核原文。"]


def build_rule_report(purpose: str, documents: list[dict]) -> dict:
    selected = [doc for doc in documents if doc.get("selected", True) and str(doc.get("content", "")).strip()]
    if not selected:
        raise ValueError("请至少选择一份包含正文或摘要的材料。")
    if len(selected) > 20:
        raise ValueError("单次最多分析 20 份材料。")

    sections: list[dict] = []
    for section_id, title, keywords in SECTION_RULES:
        items = _pick(selected, keywords)
        if not items:
            items = [{"text": "所选材料未提供足够信息，需要补充或人工核对。", "kind": "gap", "evidence": []}]
        sections.append({"id": section_id, "title": title, "items": items})

    action_items = _action_items(selected)
    first_supported_item = next(
        (item for section in sections for item in section["items"] if item.get("evidence")),
        None,
    )
    report = {
        "id": f"report-{uuid.uuid4().hex[:12]}",
        "title": "政策研判报告",
        "mode": "rules",
        "model": None,
        "createdAt": _now(),
        "purpose": (purpose or "识别政策影响与行动要求").strip()[:300],
        "summary": f"本报告基于 {len(selected)} 份已选材料生成。结论按事实、推断和信息缺口区分；关键事实附原文摘录，不能替代官方解读。",
        "summaryKind": "inference",
        "summaryEvidence": first_supported_item["evidence"][:1] if first_supported_item else [],
        "identity": _identity(selected),
        "sections": sections,
        "actions": [item["text"] for item in action_items],
        "actionItems": action_items,
        "gaps": [],
        "sources": [
            {
                "documentId": doc["id"],
                "title": doc.get("title", "未命名材料"),
                "url": doc.get("url"),
                "publisher": doc.get("publisher", "未知来源"),
            }
            for doc in selected
        ],
        "disclaimer": "本报告由自动化工具生成，仅供辅助研判，不是政策制定机关的权威解读，也不替代法律、财税或申报专业意见。",
    }
    report["gaps"] = _gaps(selected, sections)
    risk_section = next(section for section in sections if section["id"] == "risks")
    risk_section["items"].extend(
        {"text": gap, "kind": "gap", "evidence": []} for gap in report["gaps"]
    )
    return report


def analyze(purpose: str, documents: list[dict]) -> tuple[dict, list[str]]:
    report = build_rule_report(purpose, documents)
    warnings: list[str] = []
    if not os.getenv("OPENAI_API_KEY"):
        return report, warnings
    try:
        from .openai_provider import enhance_report

        enhancement = enhance_report(report, documents)
        report["summary"] = enhancement["summary"]["text"]
        report["summaryKind"] = "inference"
        report["summaryEvidence"] = enhancement["summary"]["evidence"]
        report["actionItems"] = enhancement["actions"]
        report["actions"] = [item["text"] for item in enhancement["actions"]]
        report["mode"] = "model"
        report["model"] = os.getenv("OPENAI_MODEL", "gpt-5.6-terra")
    except Exception as exc:
        warnings.append(f"模型增强失败，已保留规则报告：{type(exc).__name__}。")
    return report, warnings
