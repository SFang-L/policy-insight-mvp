import {api} from "./api.js";
import {exportHtml, exportJson} from "./export.js";
import {loadPreferences, loadWorkspace, mergeDocuments, removeDocument, savePreferences, saveWorkspace, selectedDocuments, state} from "./state.js";
import {renderReport, renderSearchAudit, renderSources, scopeLabel} from "./render.js";

const refs = Object.fromEntries([
  "search-form", "query", "region", "level", "official-only", "search-submit", "coverage", "search-audit",
  "audit-time", "coverage-metrics", "query-log", "domain-list",
  "file-input", "upload-zone", "upload-progress", "source-list", "material-count", "purpose",
  "analyze-button", "warning-area", "report-state", "report-view", "export-html", "export-json",
  "print-report", "clear-report", "search-status", "analysis-status", "pdf-status", "source-dialog", "dialog-title",
  "dialog-meta", "dialog-content", "dialog-close", "toast", "model-disclosure",
].map((id) => [id, document.getElementById(id)]));

let toastTimer;

function toast(message) {
  clearTimeout(toastTimer);
  refs.toast.textContent = message;
  refs.toast.hidden = false;
  toastTimer = setTimeout(() => { refs.toast.hidden = true; }, 3600);
}

function warnings(values = []) {
  refs["warning-area"].replaceChildren();
  refs["warning-area"].hidden = !values.length;
  values.forEach((value) => {
    const paragraph = document.createElement("p");
    paragraph.textContent = value;
    refs["warning-area"].append(paragraph);
  });
}

function busy(scope, enabled) {
  state.busy[scope] = enabled;
  refs["search-submit"].disabled = state.busy.search;
  refs["file-input"].disabled = state.busy.upload;
  refs["analyze-button"].disabled = state.busy.analyze || !selectedDocuments().length;
  refs["search-submit"].textContent = scope === "search" && enabled ? "检索中..." : "开始检索";
  refs["analyze-button"].textContent = scope === "analyze" && enabled ? "生成中..." : "生成研判报告";
}

function refreshSources() {
  renderSources(refs["source-list"], state.documents);
  const selected = selectedDocuments().length;
  refs["material-count"].textContent = `${selected} / ${state.documents.length} 份已选`;
  refs["analyze-button"].disabled = state.busy.analyze || !selected;
  if (state.analysisMode !== "rules") {
    refs["model-disclosure"].textContent = `模型增强已配置：生成时会把当前选中的 ${selected} 份材料正文发送给模型服务商。`;
  }
  saveWorkspace();
}

function selectedDepth() {
  return document.querySelector('input[name="depth"]:checked')?.value || "deep";
}

function saveForm() {
  savePreferences({
    query: refs.query.value,
    region: refs.region.value,
    level: refs.level.value,
    purpose: refs.purpose.value,
    depth: selectedDepth(),
    officialOnly: refs["official-only"].checked,
  });
}

async function executeSearch() {
  const query = refs.query.value.trim();
  if (!query) {
    refs.query.focus();
    toast("请输入政策主题或关键词。");
    return;
  }
  busy("search", true);
  warnings([]);
  try {
    const result = await api.search({
      query,
      region: refs.region.value,
      level: refs.level.value,
      depth: selectedDepth(),
      officialOnly: refs["official-only"].checked,
    });
    const duplicates = mergeDocuments(result.results);
    const searchedAt = new Date(result.searchedAt).toLocaleString("zh-CN");
    refs.coverage.textContent = result.coverageNote;
    renderSearchAudit(
      refs["coverage-metrics"], refs["query-log"], refs["domain-list"], result,
    );
    refs["audit-time"].textContent = searchedAt;
    refs["search-audit"].hidden = false;
    refs["search-status"].textContent = `搜索：${result.provider} · 实时`;
    refs["search-status"].dataset.tone = "good";
    warnings(result.warnings || []);
    refreshSources();
    saveForm();
    toast(`实时检索完成：加入 ${result.results.length - duplicates} 份材料${duplicates ? `，跳过 ${duplicates} 份重复` : ""}。`);
  } catch (error) {
    refs.coverage.textContent = "实时检索失败，未返回任何演示或伪造结果。";
    warnings([error.message]);
  } finally {
    busy("search", false);
  }
}

function dataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
    reader.onerror = () => reject(new Error(`无法读取 ${file.name}。`));
    reader.readAsDataURL(file);
  });
}

async function upload(files) {
  if (!files.length) return;
  busy("upload", true);
  refs["upload-progress"].hidden = false;
  const errors = [];
  let added = 0;
  let duplicates = 0;
  for (const [index, file] of [...files].entries()) {
    refs["upload-progress"].textContent = `正在解析 ${index + 1} / ${files.length}：${file.name}`;
    try {
      const result = await api.parse({name: file.name, contentBase64: await dataUrl(file)});
      const duplicateCount = mergeDocuments([result.document]);
      duplicates += duplicateCount;
      added += duplicateCount ? 0 : 1;
    } catch (error) {
      errors.push(`${file.name}：${error.message}`);
    }
  }
  refs["file-input"].value = "";
  refs["upload-progress"].hidden = true;
  warnings(errors);
  refreshSources();
  busy("upload", false);
  toast(`已导入 ${added} 份材料${duplicates ? `，跳过 ${duplicates} 份重复内容` : ""}。`);
}

async function analyzeReport() {
  const documents = selectedDocuments();
  if (!documents.length) return;
  busy("analyze", true);
  warnings([]);
  refs["report-state"].textContent = "正在生成报告";
  try {
    const references = documents.map(({id, documentToken, selected}) => ({id, documentToken, selected}));
    const result = await api.analyze({purpose: refs.purpose.value.trim(), documents: references});
    state.report = result.report;
    saveWorkspace();
    renderReport(refs["report-view"], state.report);
    warnings(result.warnings || []);
    refs["report-state"].textContent = state.report.mode === "model" ? `模型增强 · ${state.report.model}` : "规则研判 · 已生成";
    [refs["export-html"], refs["export-json"], refs["print-report"], refs["clear-report"]].forEach((button) => { button.disabled = false; });
    saveForm();
    toast("研判报告已生成。");
  } catch (error) {
    warnings([error.message]);
    refs["report-state"].textContent = "生成失败";
  } finally {
    busy("analyze", false);
  }
}

function preview(id) {
  const source = state.documents.find((document) => document.id === id);
  if (!source) return;
  refs["dialog-title"].textContent = source.title;
  const kind = {"policy-text": "政策原文候选", interpretation: "官方解读候选", unknown: "类型待核对"}[source.documentKind] || "类型待核对";
  refs["dialog-meta"].textContent = `${source.publisher || "未知来源"} · ${source.provider} · ${kind} · ${scopeLabel(source.contentScope, source.restored)} · ${source.publishedAt || "日期未识别"}`;
  refs["dialog-content"].textContent = source.content || source.snippet || "无可预览内容";
  refs["source-dialog"].showModal();
}

function clearReport() {
  state.report = null;
  saveWorkspace();
  const empty = document.createElement("div");
  empty.className = "empty-report";
  const index = document.createElement("span");
  index.className = "empty-index";
  index.textContent = "04";
  const title = document.createElement("h2");
  title.textContent = "等待生成研判";
  const detail = document.createElement("p");
  detail.textContent = "至少选择一份材料。报告会区分事实、推断和信息缺口，并保留原文证据。";
  empty.append(index, title, detail);
  refs["report-view"].replaceChildren(empty);
  refs["report-state"].textContent = "尚未生成报告";
  [refs["export-html"], refs["export-json"], refs["print-report"], refs["clear-report"]].forEach((button) => { button.disabled = true; });
  toast("当前报告已清除。");
}

refs["search-form"].addEventListener("submit", (event) => { event.preventDefault(); executeSearch(); });
refs["file-input"].addEventListener("change", () => upload(refs["file-input"].files));
refs["analyze-button"].addEventListener("click", analyzeReport);
refs["export-html"].addEventListener("click", () => state.report && exportHtml(state.report));
refs["export-json"].addEventListener("click", () => state.report && exportJson(state.report));
refs["print-report"].addEventListener("click", () => window.print());
refs["clear-report"].addEventListener("click", clearReport);
refs["dialog-close"].addEventListener("click", () => refs["source-dialog"].close());
refs["source-dialog"].addEventListener("click", (event) => {
  if (event.target === refs["source-dialog"]) refs["source-dialog"].close();
});

refs["source-list"].addEventListener("click", (event) => {
  const control = event.target.closest("[data-action]");
  if (!control) return;
  const source = state.documents.find((document) => document.id === control.dataset.id);
  if (control.dataset.action === "select" && source) source.selected = control.checked;
  if (control.dataset.action === "remove") removeDocument(control.dataset.id);
  if (control.dataset.action === "preview") preview(control.dataset.id);
  refreshSources();
});

for (const eventName of ["dragenter", "dragover"]) {
  refs["upload-zone"].addEventListener(eventName, (event) => { event.preventDefault(); refs["upload-zone"].classList.add("is-dragging"); });
}
for (const eventName of ["dragleave", "drop"]) {
  refs["upload-zone"].addEventListener(eventName, (event) => { event.preventDefault(); refs["upload-zone"].classList.remove("is-dragging"); });
}
refs["upload-zone"].addEventListener("drop", (event) => upload(event.dataTransfer.files));

async function initialize() {
  loadWorkspace();
  const preferences = loadPreferences();
  ["query", "region", "level", "purpose"].forEach((key) => { if (preferences[key]) refs[key].value = preferences[key]; });
  if (["standard", "deep"].includes(preferences.depth)) {
    const depthControl = document.querySelector(`input[name="depth"][value="${preferences.depth}"]`);
    if (depthControl) depthControl.checked = true;
  }
  if (typeof preferences.officialOnly === "boolean") refs["official-only"].checked = preferences.officialOnly;
  try {
    const health = await api.health();
    refs["search-status"].textContent = health.searchProvider === "360-search" ? "搜索：360 实时公开源" : "搜索：Brave 实时";
    refs["search-status"].dataset.tone = "good";
    refs["analysis-status"].textContent = health.analysisMode === "rules" ? "解读：规则（OPENAI_API_KEY 未配置）" : `解读：${health.analysisMode}`;
    refs["analysis-status"].dataset.tone = health.analysisMode === "rules" ? "warn" : "model";
    state.analysisMode = health.analysisMode;
    refs["model-disclosure"].hidden = false;
    if (health.analysisMode === "rules") {
      refs["model-disclosure"].textContent = "未配置 OPENAI_API_KEY：当前使用本地规则研判，材料正文不会发送给模型服务商。";
    }
    refreshSources();
    if (state.report) {
      renderReport(refs["report-view"], state.report);
      refs["report-state"].textContent = "已恢复本机最近报告";
      [refs["export-html"], refs["export-json"], refs["print-report"], refs["clear-report"]].forEach((button) => { button.disabled = false; });
    }
    refs["pdf-status"].textContent = `PDF：${health.pdfSupport ? "可解析" : "不可用"}`;
    refs["pdf-status"].dataset.tone = health.pdfSupport ? "good" : "warn";
  } catch (error) {
    warnings([`本地服务连接失败：${error.message}`]);
  }
}

initialize();
