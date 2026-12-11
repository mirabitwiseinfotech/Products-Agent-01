// Client-side helpers for the Collections page (no server imports).
import { PRODUCT_FIELD_GROUPS } from "./collectionsConstants";

export function submitIntent(fetcher, intent, payload = {}) {
  fetcher.submit({ intent, payload: JSON.stringify(payload) }, { method: "post" });
}

export async function postIntent(intent, payload = {}, { signal } = {}) {
  const body = new FormData();
  body.set("intent", intent);
  body.set("payload", JSON.stringify(payload));
  let response;
  try {
    response = await fetch(`${window.location.pathname}${window.location.search}`, {
      method: "POST",
      headers: { Accept: "application/json" },
      body,
      signal,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    return { intent, gatewayTimeout: true, status: 0, error: error?.message || "Network error" };
  }
  if (response.status === 502 || response.status === 504 || response.status === 524) {
    return { intent, gatewayTimeout: true, status: response.status };
  }
  const contentType = response.headers.get("content-type") || "";
  const text = await response.text();
  if (!contentType.includes("application/json")) {
    return { intent, error: `Unexpected response format (status ${response.status})`, status: response.status };
  }
  try {
    return JSON.parse(text);
  } catch {
    return { intent, error: `Unexpected response format (status ${response.status})`, status: response.status };
  }
}

export function expandProductFields(groupKeys) {
  return PRODUCT_FIELD_GROUPS.filter((g) => groupKeys.has(g.key)).flatMap((g) => g.fields);
}

export function toApprovedPayload(proposals) {
  return proposals.map((p) => ({
    id: p.id,
    scope: p.scope,
    resourceId: p.resourceId,
    resourceTitle: p.resourceTitle,
    collectionId: p.collectionId,
    collectionTitle: p.collectionTitle,
    field: p.field,
    original: p.original,
    proposed: p.proposed,
    mediaId: p.mediaId || null,
    approved: true, // set only after the merchant confirms in the approval dialog
  }));
}

export function withParams(current, updates, resetPage = true) {
  const next = new URLSearchParams(current);
  Object.entries(updates).forEach(([key, value]) => {
    if (value === "" || value === null || value === undefined || value === "all") next.delete(key);
    else next.set(key, String(value));
  });
  if (resetPage && !("page" in updates)) next.delete("page");
  return next;
}
