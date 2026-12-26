const STORAGE_KEY = "policy-insight-saas:preferences:v4";
const WORKSPACE_KEY = "policy-insight-saas:workspace:v4";

export const state = {
  documents: [],
  report: null,
  warnings: [],
  busy: {search: false, upload: false, analyze: false},
  analysisMode: "rules",
};

export function mergeDocuments(incoming) {
  const byId = new Map(state.documents.map((document) => [document.id, document]));
  let duplicates = 0;
  incoming.forEach((document) => {
    if (byId.has(document.id)) duplicates += 1;
    byId.set(document.id, {...document, selected: document.selected !== false});
  });
  state.documents = [...byId.values()];
  return duplicates;
}

export function selectedDocuments() {
  return state.documents.filter((document) => document.selected);
}

export function removeDocument(id) {
  state.documents = state.documents.filter((document) => document.id !== id);
}

export function loadPreferences() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

export function savePreferences(value) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch {
    // The workflow still works when browser storage is unavailable.
  }
}

export function loadWorkspace() {
  try {
    const value = JSON.parse(localStorage.getItem(WORKSPACE_KEY) || "{}");
    state.documents = Array.isArray(value.documents)
      ? value.documents.filter((item) => item?.id && item?.documentToken).map((item) => ({...item, restored: true}))
      : [];
    state.report = value.report && typeof value.report === "object" ? value.report : null;
  } catch {
    state.documents = [];
    state.report = null;
  }
}

export function saveWorkspace() {
  try {
    const documents = state.documents.slice(0, 20).map(({content, ...metadata}) => ({
      ...metadata,
      contentLength: typeof content === "string" ? content.length : (metadata.contentLength || 0),
    }));
    localStorage.setItem(WORKSPACE_KEY, JSON.stringify({documents, report: state.report}));
  } catch {
    // Storage quotas and privacy modes must not block the active session.
  }
}
