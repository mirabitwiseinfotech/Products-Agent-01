// Client-side helpers for the Collections page (no server imports).
import { PRODUCT_FIELD_GROUPS } from "./collectionsConstants";

export function submitIntent(fetcher, intent, payload = {}) {
  fetcher.submit({ intent, payload: JSON.stringify(payload) }, { method: "post" });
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
