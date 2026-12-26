from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from xml.etree import ElementTree

from .search_providers import (
    MAX_PROVIDER_RESPONSE_BYTES,
    ProviderResponseError,
    _bing_rss,
    _brave,
    _document,
    _so_search,
    configured_provider,
)
from .web_content import UnsafeUrlError, WebFetchError, fetch_public_document


class SearchUnavailableError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def plan_queries(query: str, region: str = "全国", level: str = "全部", depth: str = "deep") -> list[dict]:
    topic = re.sub(r"\s+", " ", query).strip()
    rows = [
        ("主题政策", f"{topic} 政策"),
        ("官方精确", f'"{topic}" site:gov.cn'),
        ("政策文种", f"{topic} 规划 通知 意见 办法 site:gov.cn"),
    ]
    if depth == "deep":
        rows.extend(
            [
                ("官方附件", f"{topic} filetype:pdf site:gov.cn"),
                ("官方解读", f"{topic} 解读 答记者问 site:gov.cn"),
            ]
        )
    if region and region != "全国":
        rows.append(("地区扩展", f"{topic} {region} 政策 site:gov.cn"))
    if level == "国家级":
        rows.append(("国家层级", f"{topic} 国务院 部门 政策 site:gov.cn"))
    elif level in {"省级", "市县级"}:
        rows.append(("地方层级", f"{topic} {level} 政策 site:gov.cn"))

    seen: set[str] = set()
    result = []
    for label, value in rows:
        if value not in seen:
            seen.add(value)
            result.append({"id": f"q{len(result) + 1}", "label": label, "query": value})
    return result


def _canonical_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    filtered = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in {"from", "spm", "source", "share"}
    ]
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, urllib.parse.urlencode(filtered), ""))


def _query_once(item: dict, provider: str) -> tuple[dict, list[dict]]:
    started = _now()
    try:
        if provider == "brave":
            documents = _brave(item["query"], planned=True)
        elif provider == "360-search":
            documents = _so_search(item["query"], planned=True)
        else:
            documents = _bing_rss(item["query"], planned=True)
        for document in documents:
            document["matchedQueries"] = [item["label"]]
        status = "success" if documents else "empty"
        return ({**item, "status": status, "resultCount": len(documents), "startedAt": started}, documents)
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        ProviderResponseError,
        ElementTree.ParseError,
        json.JSONDecodeError,
    ) as exc:
        return ({**item, "status": "failed", "resultCount": 0, "startedAt": started, "error": type(exc).__name__}, [])


def _merge_documents(groups: list[list[dict]]) -> tuple[list[dict], int]:
    merged: dict[str, dict] = {}
    raw_count = 0
    for group in groups:
        for document in group:
            raw_count += 1
            key = _canonical_url(document["url"])
            current = merged.get(key)
            if not current:
                document["canonicalUrl"] = key
                merged[key] = document
                continue
            current["matchedQueries"] = sorted(set(current["matchedQueries"] + document["matchedQueries"]))
            if len(document.get("snippet", "")) > len(current.get("snippet", "")):
                current["snippet"] = document["snippet"]
                if current["contentScope"] == "provider-snippet":
                    current["content"] = document["content"]
    documents = list(merged.values())
    for document in documents:
        document["matchedQueryCount"] = len(document["matchedQueries"])
    kind_rank = {"policy-text": 0, "interpretation": 1, "unknown": 2}
    documents.sort(
        key=lambda item: (
            not item["official"],
            -item["matchedQueryCount"],
            kind_rank.get(item["documentKind"], 3),
            item["title"],
        )
    )
    return documents, raw_count


def _fetch_one(document: dict) -> tuple[str, dict | Exception]:
    try:
        return document["id"], fetch_public_document(document["url"])
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, UnsafeUrlError, WebFetchError) as exc:
        return document["id"], exc


def _enrich_fulltext(documents: list[dict], limit: int) -> None:
    candidates = [item for item in documents if item["official"]][:limit]
    if not candidates:
        return
    with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as executor:
        futures = [executor.submit(_fetch_one, item) for item in candidates]
        by_id = {item["id"]: item for item in documents}
        for future in as_completed(futures):
            document_id, outcome = future.result()
            document = by_id[document_id]
            if isinstance(outcome, Exception):
                document["fetchStatus"] = "failed"
                document["fetchError"] = f"{type(outcome).__name__}: {str(outcome)[:160]}"
                continue
            document.update(
                {
                    "url": outcome["url"],
                    "content": outcome["content"],
                    "contentLength": outcome["contentLength"],
                    "contentScope": "fulltext",
                    "contentType": outcome["contentType"],
                    "fetchMethod": outcome["fetchMethod"],
                    "fetchStatus": "success",
                    "sourceVerified": outcome.get("sourceVerified") is True,
                }
            )
    fetched_ids = {item["id"] for item in candidates}
    for document in documents:
        if document["official"] and document["id"] not in fetched_ids:
            document["fetchStatus"] = "not-fetched-limit"


def search_policies(
    query: str,
    region: str = "全国",
    level: str = "全部",
    depth: str = "deep",
    official_only: bool = True,
) -> dict:
    query = (query or "").strip()
    if len(query) < 2:
        raise ValueError("政策主题或关键词至少需要 2 个字符。")
    if len(query) > 120:
        raise ValueError("检索词不能超过 120 个字符。")
    if depth not in {"standard", "deep"}:
        raise ValueError("检索深度必须是 standard 或 deep。")

    provider = configured_provider()
    planned = plan_queries(query, region, level, depth)
    query_runs: list[dict] = []
    groups: list[list[dict]] = []
    with ThreadPoolExecutor(max_workers=min(4, len(planned))) as executor:
        futures = [executor.submit(_query_once, item, provider) for item in planned]
        for future in as_completed(futures):
            run, documents = future.result()
            query_runs.append(run)
            groups.append(documents)
    query_runs.sort(key=lambda item: item["id"])
    succeeded = [item for item in query_runs if item["status"] != "failed"]
    if not succeeded:
        failures = ", ".join(f"{item['label']}:{item.get('error', 'unknown')}" for item in query_runs)
        raise SearchUnavailableError(f"全部实时查询失败（{failures}）。请检查网络后重试。")

    unique, raw_count = _merge_documents(groups)
    official_count = sum(1 for item in unique if item["official"])
    returned = [item for item in unique if item["official"]] if official_only else unique
    returned = returned[:24]
    _enrich_fulltext(returned, 12 if depth == "deep" else 8)
    seen_content: set[str] = set()
    for document in returned:
        if document.get("contentScope") != "fulltext" or document.get("sourceVerified") is not True:
            document["selected"] = False
            continue
        fingerprint = hashlib.sha256(re.sub(r"\s+", "", document.get("content", "")).encode("utf-8")).hexdigest()
        document["selected"] = fingerprint not in seen_content
        seen_content.add(fingerprint)
    fulltext_count = sum(
        item.get("fetchStatus") == "success" and item.get("sourceVerified") is True
        for item in returned
    )
    fetch_failures = sum(item.get("fetchStatus") == "failed" for item in returned)
    domains = sorted({item["publisher"] for item in unique})
    multi_query = sum(item.get("matchedQueryCount", 0) > 1 for item in unique)
    warnings = []
    failed_queries = len(planned) - len(succeeded)
    if failed_queries:
        warnings.append(f"{failed_queries} 轮查询失败，已保留其余成功结果；详情见查询审计。")
    if fetch_failures:
        warnings.append(f"{fetch_failures} 个官方页面未抓取到正文，报告中仍只使用可见摘要并标记内容范围。")
    if official_only and not returned:
        warnings.append("本次没有检索到可确认的官方域名结果，请调整主题、地区或层级。")

    coverage = {
        "queriesPlanned": len(planned),
        "queriesSucceeded": len(succeeded),
        "queriesFailed": failed_queries,
        "rawCandidates": raw_count,
        "uniqueCandidates": len(unique),
        "officialCandidates": official_count,
        "returnedCandidates": len(returned),
        "fullTextFetched": fulltext_count,
        "analysisReady": sum(item.get("selected") is True for item in returned),
        "fetchFailures": fetch_failures,
        "multiQueryMatches": multi_query,
        "domains": domains,
        "completeness": "可审计的公开网页检索，不代表全网无遗漏",
    }
    return {
        "provider": provider,
        "mode": "live",
        "searchedAt": _now(),
        "query": query,
        "region": region,
        "level": level,
        "depth": depth,
        "queries": query_runs,
        "coverage": coverage,
        "coverageNote": coverage["completeness"],
        "results": returned,
        "warnings": warnings,
    }
