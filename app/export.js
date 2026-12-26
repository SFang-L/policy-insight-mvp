function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[char]);
}

function download(name, type, content) {
  const blob = new Blob([content], {type});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function list(values) {
  return `<ul>${values.map((value) => `<li>${escapeHtml(value)}</li>`).join("")}</ul>`;
}

function evidenceHtml(evidence = []) {
  return evidence.map((item) => {
    const url = safeUrl(item.url);
    return `<blockquote>${escapeHtml(item.quote)}${url ? ` · <a href="${escapeHtml(url)}">原文</a>` : ""}</blockquote>`;
  }).join("");
}

export function buildReportHtml(report) {
  const mode = report.mode === "model" ? `模型增强 · ${report.model}` : "规则研判";
  const identity = report.identity.map((item) => `
    <div class="identity"><b>${escapeHtml(item.label)}</b><span><i>${escapeHtml(item.kind || "gap")}</i> ${escapeHtml(item.value)}${evidenceHtml(item.evidence)}</span></div>`).join("");
  const sections = report.sections.map((section) => `
    <section><h2>${escapeHtml(section.title)}</h2>${section.items.map((item) => `
      <div class="insight"><b>${escapeHtml(item.kind)}</b> ${escapeHtml(item.text)}
      ${evidenceHtml(item.evidence)}</div>`).join("")}</section>`).join("");
  const actions = report.actionItems?.length
    ? `<div>${report.actionItems.map((item) => `<div class="insight"><b>${escapeHtml(item.kind)}</b> ${escapeHtml(item.text)}${evidenceHtml(item.evidence)}</div>`).join("")}</div>`
    : list(report.actions);
  const sources = report.sources.map((source) => {
    const url = safeUrl(source.url);
    const title = escapeHtml(source.title);
    return `<li>${url ? `<a href="${escapeHtml(url)}">${title}</a>` : title} · ${escapeHtml(source.publisher)}</li>`;
  });
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(report.title)}</title><style>
    body{max-width:900px;margin:40px auto;padding:0 24px;color:#172124;font:15px/1.75 Arial,"Microsoft YaHei UI",sans-serif}header{border-bottom:3px solid #172124;padding-bottom:20px}h1{font-size:30px}h2{font-size:18px;margin-top:32px;border-bottom:1px solid #d8dfe1;padding-bottom:8px}.meta{color:#647176}.summary{font-size:17px}.identity{display:grid;grid-template-columns:140px 1fr;gap:12px;border-bottom:1px solid #e4e9ea;padding:7px 0}.identity span{overflow-wrap:anywhere}.insight{border-left:2px solid #b9c4c7;padding-left:12px;margin:12px 0}blockquote{margin:6px 0;background:#f3f5f5;padding:8px;font-size:13px}.notice{background:#fff2f0;border:1px solid #ecc9c5;padding:12px}a{color:#075f68}@media print{body{margin:0;max-width:none}}
  </style></head><body><header><p class="meta">策读工作台 · ${escapeHtml(mode)} · ${escapeHtml(new Date(report.createdAt).toLocaleString("zh-CN"))}</p><h1>${escapeHtml(report.title)}</h1><p>研判目的：${escapeHtml(report.purpose)}</p></header><section><h2>执行摘要</h2><p class="summary"><b>${escapeHtml(report.summaryKind || "inference")}</b> ${escapeHtml(report.summary)}</p>${evidenceHtml(report.summaryEvidence)}</section><section><h2>文件身份与时效提示</h2>${identity}</section>${sections}<section><h2>建议行动</h2>${actions}</section><section><h2>信息缺口</h2>${list(report.gaps)}</section><section><h2>材料来源</h2><ol>${sources.join("")}</ol></section><p class="notice">${escapeHtml(report.disclaimer)}</p></body></html>`;
}

export function exportHtml(report) {
  download(`${report.id}.html`, "text/html;charset=utf-8", buildReportHtml(report));
}

export function exportJson(report) {
  download(`${report.id}.json`, "application/json;charset=utf-8", JSON.stringify(report, null, 2));
}
