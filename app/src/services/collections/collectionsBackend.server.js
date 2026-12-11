// Calls the Python backend (proposals + audit/undo history).
// .env: PYTHON_BACKEND_URL=http://127.0.0.1:8000   COLLECTIONS_API_PREFIX=/api/v1   COLLECTION_SEO_API_KEY=(optional)

function baseUrl() {
  const root = (process.env.PYTHON_BACKEND_URL || process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
  const prefix = process.env.COLLECTIONS_API_PREFIX ?? "/api/v1";
  return `${root}${prefix}/collection-seo`;
}

async function backendRequest(path, { method = "GET", body, query, timeoutMs = 120000 } = {}) {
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
      signal: AbortSignal.timeout(timeoutMs),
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
    const err = new Error(typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `Backend returned ${response.status}`);
    err.status = response.status;
    throw err;
  }
  return json;
}

export function requestProposals(body) {
  return backendRequest("/propose-v2", { method: "POST", body });
}

export function startProposalJob(body) {
  return backendRequest("/propose-v2/start", { method: "POST", body, timeoutMs: 30000 });
}

export function getProposalJobStatus(jobId, shop) {
  return backendRequest(`/propose-v2/jobs/${encodeURIComponent(jobId)}`, {
    query: { shop },
    timeoutMs: 15000,
  });
}

export function getProposalJobResult(jobId, shop, { offset, limit } = {}) {
  return backendRequest(`/propose-v2/jobs/${encodeURIComponent(jobId)}/result`, {
    query: { shop, offset, limit },
    timeoutMs: 20000,
  });
}

export async function requestCategorySearchPhrases(product, broad = false) {
  const data = await backendRequest("/category-search-phrases", {
    method: "POST",
    body: { product, broad },
  });
  return Array.isArray(data?.phrases) ? data.phrases : [];
}

export async function requestCategorySearchPhrasesBatch(products, broad = false) {
  const data = await backendRequest("/category-search-phrases/batch", {
    method: "POST",
    body: { products, broad },
  });
  return data?.results && typeof data.results === "object" ? data.results : {};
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
