const cache = new Map();
const inFlight = new Map();
const FRESH_MS = 60_000;

async function authHeaders() {
  const headers = { Accept: "application/json" };
  try {
    if (typeof window !== "undefined" && window.shopify && typeof window.shopify.idToken === "function") {
      const token = await window.shopify.idToken();
      if (token) headers.Authorization = `Bearer ${token}`;
    }
  } catch {
    // Fall back to App Bridge / session cookie auth
  }
  return headers;
}

export function invalidateUsageCache(prefix = null) {
  if (!prefix) {
    cache.clear();
    return;
  }
  for (const key of cache.keys()) {
    if (key === prefix || key.startsWith(prefix + "?")) cache.delete(key);
  }
}

export function getLastUsageEventTime() {
  try {
    return Number(window.localStorage?.getItem("ai_usage_last_updated") || 0) || 0;
  } catch {
    return 0;
  }
}

export async function fetchUsageJson(url, { force = false } = {}) {
  if (!force) {
    const cached = cache.get(url);
    if (cached && Date.now() - cached.fetchedAt < FRESH_MS) {
      return cached.data;
    }
    const existing = inFlight.get(url);
    if (existing) {
      return existing;
    }
  }

  const req = (async () => {
    const headers = await authHeaders();
    const res = await fetch(url, { headers });
    if (!res.ok) {
      throw new Error(`Request failed with status ${res.status}`);
    }
    const data = await res.json();
    if (data && !data.error) {
      cache.set(url, { data, fetchedAt: Date.now() });
    }
    return data;
  })().finally(() => {
    if (inFlight.get(url) === req) {
      inFlight.delete(url);
    }
  });

  inFlight.set(url, req);
  return req;
}
