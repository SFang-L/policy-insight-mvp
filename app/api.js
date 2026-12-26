async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {"Content-Type": "application/json", ...(options.headers || {})},
  });
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`服务返回了不可解析的响应（HTTP ${response.status}）。`);
  }
  if (!response.ok) {
    throw new Error(payload?.error?.message || `请求失败（HTTP ${response.status}）。`);
  }
  return payload;
}

export const api = {
  health: () => request("/api/health", {method: "GET", headers: {}}),
  search: (payload) => request("/api/search", {method: "POST", body: JSON.stringify(payload)}),
  parse: (payload) => request("/api/parse", {method: "POST", body: JSON.stringify(payload)}),
  analyze: (payload) => request("/api/analyze", {method: "POST", body: JSON.stringify(payload)}),
};

