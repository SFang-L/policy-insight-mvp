import assert from "node:assert/strict";
import {buildReportHtml} from "../app/export.js";

const report = {
  id: "report-test",
  title: "<script>alert(1)</script>",
  mode: "rules",
  model: null,
  createdAt: "2026-07-15T00:00:00Z",
  purpose: "验证导出",
  summary: "执行摘要",
  summaryKind: "inference",
  summaryEvidence: [{documentId: "source", quote: "摘要证据", url: "https://example.gov.cn/policy"}],
  identity: [{label: "文件标题", value: "<img src=x onerror=alert(1)>", kind: "fact", evidence: [{quote: "标题证据"}]}],
  sections: [{
    title: "背景、依据与目的",
    items: [{kind: "fact", text: "政策事实", evidence: [{quote: "原文摘录"}]}],
  }],
  actions: ["下一步行动"],
  actionItems: [{text: "下一步行动", kind: "inference", evidence: [{quote: "行动证据"}]}],
  gaps: ["信息缺口"],
  sources: [{title: "官方来源", publisher: "示例机构", url: "https://example.gov.cn/policy"}],
  disclaimer: "辅助研判免责声明",
};

const html = buildReportHtml(report);
assert.match(html, /文件身份与时效提示/);
assert.match(html, /文件标题/);
assert.match(html, /规则研判/);
assert.match(html, /背景、依据与目的/);
assert.match(html, /材料来源/);
assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
assert.doesNotMatch(html, /<script>alert\(1\)<\/script>/);
assert.doesNotMatch(html, /<img src=x onerror=alert\(1\)>/);

console.log("EXPORT_HTML_OK");
