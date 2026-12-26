# API Contract

所有 POST 接口只接受 `application/json; charset=utf-8`。错误响应格式：

```json
{"error":{"code":"machine_code","message":"用户可读中文","detail":"可选诊断"}}
```

## GET /api/health

返回：

```json
{
  "ok": true,
  "searchProvider": "brave|360-search",
  "analysisMode": "gpt-5.6-terra|rules",
  "pdfSupport": true
}
```

## POST /api/parse

请求：

```json
{"name":"policy.docx","contentBase64":"..."}
```

返回：`{"document": SourceDocument}`。服务端同时保存材料原文，并返回进程内有效的 `documentToken`。

## POST /api/search

请求：

```json
{"query":"人工智能产业规划","region":"全国","level":"全部","depth":"deep","officialOnly":true}
```

返回：

```json
{
  "provider":"brave|360-search",
  "mode":"live",
  "coverage":{"queriesPlanned":5,"queriesSucceeded":4,"rawCandidates":21,"uniqueCandidates":20,"officialCandidates":20,"fullTextFetched":9,"analysisReady":8,"fetchFailures":3,"domains":["example.gov.cn"],"completeness":"可审计的公开网页检索，不代表全网无遗漏"},
  "queries":[{"id":"q1","label":"主题政策","query":"...","status":"success|empty|failed","resultCount":7}],
  "searchedAt":"ISO-8601",
  "results":[SourceDocument],
  "warnings":["可恢复问题"]
}
```

部分查询或正文抓取失败时接口返回已成功结果并在 `queries`、`coverage` 和 `warnings` 中披露；全部实时查询失败时返回 HTTP 503 `search_unavailable`，绝不回退到演示结果。

## POST /api/analyze

请求：

```json
{"purpose":"评估对业务的影响","documents":[DocumentReference]}
```

返回：

```json
{
  "report": {
    "id":"report-id",
    "title":"政策研判报告",
    "mode":"model|rules",
    "model":"gpt-5.6-terra|null",
    "createdAt":"ISO-8601",
    "purpose":"评估对业务的影响",
    "summary":"执行摘要",
    "identity":[{"label":"发布机构","value":"...","evidence":[Evidence]}],
    "sections":[
      {"id":"background","title":"背景、依据与目的","items":[Insight]}
    ],
    "actions":["行动项"],
    "gaps":["信息缺口"],
    "sources":[{"documentId":"doc-id","title":"...","url":"...","publisher":"..."}],
    "disclaimer":"辅助研判免责声明"
  },
  "warnings":["模型失败后已降级"]
}
```

`Insight`：

```json
{"text":"结论","kind":"fact|inference|gap","evidence":[Evidence]}
```

`Evidence`：

```json
{"documentId":"doc-id","quote":"原文摘录","url":"https://..."}
```

## SourceDocument

```json
{
  "id":"doc-id",
  "title":"文件标题",
  "sourceType":"upload|search",
  "url":"https://...|null",
  "publisher":"发布机构或来源域名",
  "publishedAt":"YYYY-MM-DD|null",
    "content":"完整可用文本或摘要",
  "contentScope":"fulltext|provider-snippet",
  "documentKind":"policy-text|interpretation|unknown",
  "snippet":"列表摘要",
  "official":true,
  "provider":"upload|brave|360-search",
  "fetchStatus":"success|failed|not-fetched-limit",
  "fetchMethod":"direct|jina-reader|null",
  "sourceVerified":true,
  "acquiredAt":"ISO-8601",
  "documentToken":"进程内不可伪造引用",
  "selected":true
}
```

`DocumentReference` 只包含 `id`、`documentToken` 和 `selected`。分析接口从服务端材料库解析引用，不接受客户端重写 `sourceType`、`contentScope`、正文、来源 URL 或身份元数据；服务重启后旧引用失效，需要重新检索或上传。

搜索材料只有在最终 URL 仍为 `gov.cn`、正文抓取成功且 `sourceVerified=true` 时，才可作为可引用全文默认进入研判；其他结果只作为检索线索。

报告还包含 `summaryKind`、`summaryEvidence` 和 `actionItems`。规则或模型生成的摘要与行动均标记为推断；模型引文只有在 `quote` 可在对应材料中逐字匹配时才会被接受，否则整次模型增强降级为规则报告。

文件名、搜索 Provider 元数据和自动识别的身份字段无法单独证明归属，因此 MVP 的身份区只输出 `inference` 或 `gap`，不会升级为 `fact`。业务条款只有来自 `fulltext` 且附逐字证据时才可标记为事实。

## 安全与限制

- 请求体默认上限 15 MB，用于容纳 Base64 编码后的单个 10 MB 文件。多材料分析只提交轻量引用，不重复发送正文。
- 进程内材料库最多保留 100 份且正文总量不超过 50 MB，超限按最早写入顺序淘汰；失效引用要求重新检索或上传。
- Search Provider 与模型响应体限制为 2 MB；单个正文响应限制为 5 MB，提取文本最多 120,000 字符。
- 规则报告单句最多保留 1000 字符、证据摘录最多 260 字符，最终模型请求体不能超过 1 MB。
- `url` 只接受公开的 `http`/`https` 标准端口地址，并拒绝本机、私网和保留地址。官方结果先直抓；失败时把公开 URL 交给 Jina Reader，正文仍以原始官方 URL 标识。
- 页面和导出必须转义所有动态文本。
- API Key 只从服务端环境变量读取，永不出现在 JSON 响应。
