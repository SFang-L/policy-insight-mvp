const KIND_LABELS = {fact: "事实", inference: "推断", gap: "缺口"};
const SCOPE_LABELS = {fulltext: "可用全文", "provider-snippet": "仅 Provider 摘要", "demo-summary": "离线演示摘要"};
const DOCUMENT_KIND_LABELS = {"policy-text": "政策原文候选", interpretation: "官方解读候选", unknown: "类型待核对"};
const FETCH_LABELS = {
  success: "正文已获取",
  failed: "正文抓取失败",
  "not-fetched-limit": "正文待补抓",
  "skipped-non-official": "非官方未抓取",
  pending: "正文待抓取",
};

export function scopeLabel(scope, restored = false) {
  if (restored) return "恢复引用，生成时验证";
  return SCOPE_LABELS[scope] || "内容范围未知";
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function safeLink(url, text) {
  try {
    const parsed = new URL(url);
    if (!["http:", "https:"].includes(parsed.protocol)) return null;
    const link = element("a", "", text);
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    return link;
  } catch {
    return null;
  }
}

function tag(text, className = "") {
  return element("span", `tag ${className}`.trim(), text);
}

export function renderSources(container, documents) {
  container.replaceChildren();
  if (!documents.length) {
    container.append(element("div", "empty-compact", "检索或上传后，材料会出现在这里。"));
    return;
  }
  documents.forEach((document) => {
    const item = element("article", "source-item");
    const checkbox = element("input", "source-select");
    checkbox.type = "checkbox";
    checkbox.checked = document.selected !== false;
    checkbox.dataset.action = "select";
    checkbox.dataset.id = document.id;
    checkbox.setAttribute("aria-label", `选择 ${document.title}`);
    const main = element("div", "source-main");
    main.append(element("h3", "source-title", document.title));
    const meta = element("div", "source-meta");
    meta.append(tag(document.sourceType === "upload" ? "上传" : document.provider));
    if (document.official) meta.append(tag("官方来源", "official"));
    meta.append(tag(DOCUMENT_KIND_LABELS[document.documentKind] || DOCUMENT_KIND_LABELS.unknown));
    if (document.sourceType === "demo") meta.append(tag("离线演示", "demo"));
    meta.append(tag(scopeLabel(document.contentScope, document.restored), document.contentScope === "fulltext" && !document.restored ? "" : "scope-limited"));
    if (document.fetchStatus) {
      meta.append(tag(FETCH_LABELS[document.fetchStatus] || document.fetchStatus, document.fetchStatus === "success" ? "official" : "scope-limited"));
    }
    if (document.matchedQueryCount) meta.append(tag(`${document.matchedQueryCount} 轮命中`));
    meta.append(tag(`${document.contentLength ?? String(document.content || "").length} 字`));
    main.append(meta, element("p", "source-snippet", document.snippet || document.content || "无摘要"));
    const controls = element("div", "source-controls");
    const preview = element("button", "text-button", "预览内容");
    preview.type = "button";
    preview.dataset.action = "preview";
    preview.dataset.id = document.id;
    controls.append(preview);
    const original = safeLink(document.url, "打开原文");
    if (original) controls.append(original);
    const remove = element("button", "text-button danger", "移除");
    remove.type = "button";
    remove.dataset.action = "remove";
    remove.dataset.id = document.id;
    controls.append(remove);
    main.append(controls);
    item.append(checkbox, main);
    container.append(item);
  });
}

export function renderSearchAudit(metricsContainer, queryContainer, domainContainer, result) {
  const coverage = result.coverage;
  const metrics = [
    ["查询成功", `${coverage.queriesSucceeded} / ${coverage.queriesPlanned}`],
    ["原始候选", coverage.rawCandidates],
    ["去重后", coverage.uniqueCandidates],
    ["官方来源", coverage.officialCandidates],
    ["正文获取", coverage.fullTextFetched],
    ["默认研判", coverage.analysisReady],
    ["抓取失败", coverage.fetchFailures],
  ];
  metricsContainer.replaceChildren(...metrics.map(([label, value]) => {
    const item = element("div", "audit-metric");
    item.append(element("strong", "", String(value)), element("span", "", label));
    return item;
  }));

  queryContainer.replaceChildren(...result.queries.map((query) => {
    const row = element("div", "query-row");
    row.dataset.status = query.status;
    const heading = element("div", "query-row-heading");
    heading.append(element("strong", "", query.label), tag(query.status === "success" ? `${query.resultCount} 条` : (query.status === "empty" ? "0 条" : "失败"), query.status === "failed" ? "scope-limited" : "official"));
    row.append(heading, element("code", "", query.query));
    if (query.error) row.append(element("small", "", query.error));
    return row;
  }));
  const domains = coverage.domains || [];
  domainContainer.textContent = domains.length ? `覆盖域名（${domains.length}）：${domains.join("、")}` : "本次未形成域名覆盖。";
}

function appendEvidence(container, evidence, sources) {
  if (!evidence?.length) return;
  const list = element("div", "evidence-list");
  evidence.forEach((item) => {
    const source = sources.get(item.documentId);
    const quote = element("blockquote", "evidence", `“${item.quote}”`);
    const link = safeLink(item.url, source ? `查看：${source.title}` : "查看原文");
    if (link) quote.append(link);
    list.append(quote);
  });
  container.append(list);
}

function reportSection(section, index, sources) {
  const wrapper = element("section", "report-section");
  const heading = element("div", "report-section-title");
  heading.append(element("span", "report-section-index", String(index).padStart(2, "0")));
  heading.append(element("h3", "", section.title));
  wrapper.append(heading);
  const list = element("ul", "insight-list");
  section.items.forEach((item) => {
    const row = element("li", "insight");
    row.dataset.kind = item.kind;
    const paragraph = element("p", "insight-text");
    paragraph.append(element("span", `kind-label ${item.kind}`, KIND_LABELS[item.kind] || item.kind));
    paragraph.append(document.createTextNode(item.text));
    row.append(paragraph);
    appendEvidence(row, item.evidence, sources);
    list.append(row);
  });
  wrapper.append(list);
  return wrapper;
}

function plainList(title, values, startIndex) {
  const section = element("section", "report-section");
  const heading = element("div", "report-section-title");
  heading.append(element("span", "report-section-index", String(startIndex).padStart(2, "0")));
  heading.append(element("h3", "", title));
  const list = element("ul", "plain-list");
  values.forEach((value) => list.append(element("li", "", value)));
  section.append(heading, list);
  return section;
}

export function renderReport(container, report) {
  container.replaceChildren();
  const sources = new Map(report.sources.map((source) => [source.documentId, source]));
  const header = element("header", "report-header");
  header.append(element("p", "report-kicker", "POLICY INSIGHT REPORT"), element("h2", "", report.title));
  const meta = element("div", "report-meta");
  meta.append(tag(report.mode === "model" ? `模型增强 · ${report.model}` : "规则研判"));
  meta.append(tag(new Date(report.createdAt).toLocaleString("zh-CN")));
  meta.append(tag(`目的：${report.purpose}`));
  header.append(meta);
  container.append(header);

  const summary = element("section", "report-summary");
  const summaryHeading = element("div", "report-section-title");
  summaryHeading.append(element("span", "report-section-index", "01"), element("h3", "", "执行摘要"));
  const summaryText = element("p");
  summaryText.append(element("span", `kind-label ${report.summaryKind || "inference"}`, KIND_LABELS[report.summaryKind] || "推断"));
  summaryText.append(document.createTextNode(report.summary));
  summary.append(summaryHeading, summaryText);
  appendEvidence(summary, report.summaryEvidence, sources);
  container.append(summary);
  const identityHeading = element("div", "report-section-title identity-heading");
  identityHeading.append(element("span", "report-section-index", "02"), element("h3", "", "文件身份与时效提示"));
  container.append(identityHeading);
  const identity = element("dl", "identity-grid");
  report.identity.forEach((item) => {
    const wrapper = element("div", "identity-item");
    const value = element("dd");
    value.append(element("span", `kind-label ${item.kind || "gap"}`, KIND_LABELS[item.kind] || "缺口"));
    value.append(document.createTextNode(item.value));
    wrapper.append(element("dt", "", item.label), value);
    appendEvidence(wrapper, item.evidence, sources);
    identity.append(wrapper);
  });
  container.append(identity);
  report.sections.forEach((section, index) => container.append(reportSection(section, index + 3, sources)));
  if (report.actionItems?.length) {
    container.append(reportSection({title: "建议行动", items: report.actionItems}, 8, sources));
  } else {
    container.append(plainList("建议行动", report.actions, 8));
  }

  const citationSection = element("section", "report-section");
  const citationHeading = element("div", "report-section-title");
  citationHeading.append(element("span", "report-section-index", "09"));
  citationHeading.append(element("h3", "", "材料来源"));
  const citations = element("ol", "source-citations");
  report.sources.forEach((source, index) => {
    const item = element("li");
    item.append(element("span", "citation-number", `[${index + 1}]`));
    const text = element("div");
    const link = safeLink(source.url, source.title);
    text.append(link || element("span", "citation-title", source.title));
    text.append(element("span", "citation-publisher", source.publisher || "未知来源"));
    item.append(text);
    citations.append(item);
  });
  citationSection.append(citationHeading, citations);
  container.append(citationSection, element("p", "disclaimer", report.disclaimer));
}
