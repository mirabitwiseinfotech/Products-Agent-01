// Calls the Python backend (proposals + audit/undo history).
// .env: PYTHON_BACKEND_URL=http://127.0.0.1:8000   COLLECTIONS_API_PREFIX=/api/v1   COLLECTION_SEO_API_KEY=(optional)

function baseUrl() {
  const root = (process.env.PYTHON_BACKEND_URL || process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
  const prefix = process.env.COLLECTIONS_API_PREFIX ?? "/api/v1";
  return `${root}${prefix}/collection-seo`;
}

async function backendRequest(path, { method = "GET", body, query } = {}) {
  const url = new URL(`${baseUrl()}${path}`);
  Object.entries(query || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, String(value));
  });
  const headers = { "Content-Type": "application/json" };
  if (process.env.COLLECTION_SEO_API_KEY) headers["X-Api-Key"] = process.env.COLLECTION_SEO_API_KEY;

  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(120000),
    });
  } catch (error) {
    throw new Error(`Python backend is not reachable at ${baseUrl()} (${error.message})`);
  }
  const text = await response.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  if (!response.ok) {
    const detail = json?.detail;
    throw new Error(typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `Backend returned ${response.status}`);
  }
  return json;
}

export function requestProposals(body) {
  return backendRequest("/propose", { method: "POST", body });
}

export function saveAudit(body) {
  return backendRequest("/audit", { method: "POST", body });
}

export async function getHistory(shop, collectionIds = []) {
  const data = await backendRequest("/history", { query: { shop, collection_ids: collectionIds.join(","), limit: 50 } });
  return data?.items || [];
}

export function getAudit(shop, auditId) {
  return backendRequest(`/audit/${encodeURIComponent(auditId)}`, { query: { shop } });
}

export function saveRestoration(auditId, body) {
  return backendRequest(`/audit/${encodeURIComponent(auditId)}/restoration`, { method: "POST", body });
}
