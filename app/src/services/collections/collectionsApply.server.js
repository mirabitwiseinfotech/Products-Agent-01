// Apply approved proposals to Shopify, verify by read-back, write audit records, and undo safely.
import { ALLOWED_FIELDS, valuesEqual } from "./collectionsConstants";
import {
  fetchCollection,
  fetchProduct,
  updateCollection,
  updateImageAlt,
  updateProduct,
} from "./collectionsGraphql.server";
import { getAudit, saveAudit, saveRestoration } from "./collectionsBackend.server";

const GID_RE = /^gid:\/\/shopify\/(Collection|Product)\/\d+$/;
const MEDIA_RE = /^gid:\/\/shopify\/MediaImage\/\d+$/;

function readField(current, field) {
  return current ? current[field] : undefined;
}

async function fetchCurrent(admin, scope, id) {
  return scope === "collection" ? fetchCollection(admin, id) : fetchProduct(admin, id);
}

async function writeValues(admin, scope, id, values, mediaId) {
  const { altText, ...rest } = values;
  const errors = {};
  if (Object.keys(rest).length) {
    try {
      if (scope === "collection") await updateCollection(admin, id, rest);
      else await updateProduct(admin, id, rest);
    } catch (error) {
      Object.keys(rest).forEach((field) => (errors[field] = error.message));
    }
  }
  if (altText !== undefined) {
    try {
      if (!mediaId) throw new Error("Product has no featured image");
      await updateImageAlt(admin, mediaId, altText);
    } catch (error) {
      errors.altText = error.message;
    }
  }
  return errors;
}

// ----------------------------------------------------------------- validate
export function validateApprovedProposals(proposals) {
  if (!Array.isArray(proposals) || proposals.length === 0) throw new Error("No approved proposals were sent.");
  if (proposals.length > 500) throw new Error("Too many proposals in one request (max 500).");
  return proposals.map((p) => {
    if (p.approved !== true) throw new Error("Every proposal must be explicitly approved before it is applied.");
    if (!["collection", "product"].includes(p.scope)) throw new Error("Invalid proposal scope.");
    if (!ALLOWED_FIELDS[p.scope].includes(p.field)) throw new Error(`Field "${p.field}" cannot be changed for ${p.scope}.`);
    if (!GID_RE.test(p.resourceId || "") || !GID_RE.test(p.collectionId || "")) throw new Error("Invalid Shopify ID in proposal.");
    if (p.mediaId && !MEDIA_RE.test(p.mediaId)) throw new Error("Invalid image ID in proposal.");
    if (p.field === "tags" ? !Array.isArray(p.proposed) : typeof p.proposed !== "string") {
      throw new Error(`Invalid proposed value for ${p.field}.`);
    }
    return p;
  });
}

// -------------------------------------------------------------------- apply
export async function applyProposals(admin, shop, proposals) {
  const approved = validateApprovedProposals(proposals);
  const batchId = `batch_${Date.now()}`;

  const byCollection = new Map();
  approved.forEach((p) => {
    if (!byCollection.has(p.collectionId)) byCollection.set(p.collectionId, []);
    byCollection.get(p.collectionId).push(p);
  });

  const groups = [];
  for (const [collectionId, list] of byCollection) {
    const items = [];
    const byResource = new Map();
    list.forEach((p) => {
      if (!byResource.has(p.resourceId)) byResource.set(p.resourceId, []);
      byResource.get(p.resourceId).push(p);
    });

    for (const [resourceId, resourceProposals] of byResource) {
      const scope = resourceProposals[0].scope;
      const resourceTitle = resourceProposals[0].resourceTitle;
      let before;
      try {
        before = await fetchCurrent(admin, scope, resourceId); // originals captured BEFORE the write
      } catch (error) {
        before = null;
      }

      const base = (p) => ({
        proposalId: p.id, scope, resourceId, resourceTitle, field: p.field, mediaId: p.mediaId || null,
        original: before ? readField(before, p.field) : p.original, applied: p.proposed, saved: null,
      });

      if (!before) {
        resourceProposals.forEach((p) => items.push({ ...base(p), status: "failed", error: "Could not read the resource from Shopify" }));
        continue;
      }

      const values = {};
      resourceProposals.forEach((p) => (values[p.field] = p.proposed));
      const mediaId = before.imageMediaId || null;
      const writeErrors = await writeValues(admin, scope, resourceId, values, mediaId);

      let after = null;
      try {
        after = await fetchCurrent(admin, scope, resourceId); // read-back
      } catch (error) {
        after = null;
      }

      resourceProposals.forEach((p) => {
        if (writeErrors[p.field]) {
          items.push({ ...base(p), status: "failed", error: writeErrors[p.field] });
          return;
        }
        if (!after) {
          items.push({ ...base(p), status: "verification_required", error: "Read-back from Shopify failed" });
          return;
        }
        const saved = readField(after, p.field);
        items.push({
          ...base(p),
          saved,
          status: valuesEqual(p.field, saved, p.proposed) ? "verified" : "verification_required",
        });
      });
    }

    const first = list[0];
    let auditId = null;
    let auditError = null;
    try {
      const audit = await saveAudit({
        shop,
        collection_id: collectionId,
        collection_title: first.collectionTitle || "",
        collection_handle: "",
        batch_id: batchId,
        items,
      });
      auditId = audit.audit_id;
    } catch (error) {
      auditError = error.message;
    }
    groups.push({
      collectionId,
      collectionTitle: first.collectionTitle || "",
      auditId,
      auditError,
      items,
      createdAt: new Date().toISOString(),
    });
  }

  const all = groups.flatMap((g) => g.items);
  return {
    groups,
    summary: {
      verified: all.filter((i) => i.status === "verified").length,
      verification_required: all.filter((i) => i.status === "verification_required").length,
      failed: all.filter((i) => i.status === "failed").length,
    },
  };
}

// --------------------------------------------------------------------- undo
export async function undoAudit(admin, shop, auditId) {
  const audit = await getAudit(shop, auditId);
  if (audit.restoration_status === "restored") throw new Error("This change was already undone.");
  if (audit.restoration_status === "unavailable") throw new Error("Undo is unavailable for this record.");

  const restorable = (audit.items || []).filter((i) => i.status !== "failed");
  if (!restorable.length) throw new Error("Nothing to restore - every change in this record had failed.");

  const byResource = new Map();
  restorable.forEach((item) => {
    if (!byResource.has(item.resourceId)) byResource.set(item.resourceId, []);
    byResource.get(item.resourceId).push(item);
  });

  const results = [];
  for (const [resourceId, items] of byResource) {
    const scope = items[0].scope;
    let current = null;
    try {
      current = await fetchCurrent(admin, scope, resourceId);
    } catch (error) {
      current = null;
    }
    if (!current) {
      items.forEach((i) => results.push({ resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, status: "failed", error: "Could not read current Shopify values" }));
      continue;
    }

    // Only restore fields that still hold exactly what we wrote (otherwise someone edited them since).
    const values = {};
    const toRestore = [];
    items.forEach((i) => {
      const wrote = i.saved ?? i.applied;
      if (!valuesEqual(i.field, readField(current, i.field), wrote)) {
        results.push({
          resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, status: "conflict",
          error: "Edited in Shopify after the optimization - left untouched",
        });
        return;
      }
      values[i.field] = i.original ?? (i.field === "tags" ? [] : "");
      toRestore.push(i);
    });
    if (!toRestore.length) continue;

    const writeErrors = await writeValues(admin, scope, resourceId, values, current.imageMediaId || null);
    let after = null;
    try {
      after = await fetchCurrent(admin, scope, resourceId);
    } catch (error) {
      after = null;
    }
    toRestore.forEach((i) => {
      const row = { resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, restoredTo: values[i.field] };
      if (writeErrors[i.field]) results.push({ ...row, status: "failed", error: writeErrors[i.field] });
      else if (after && valuesEqual(i.field, readField(after, i.field), values[i.field])) results.push({ ...row, status: "restored" });
      else results.push({ ...row, status: "verification_required", error: "Restored value could not be confirmed" });
    });
  }

  const restoredCount = results.filter((r) => r.status === "restored").length;
  const status = restoredCount === results.length && results.length ? "restored" : restoredCount ? "partial" : "failed";
  let saveError = null;
  try {
    await saveRestoration(auditId, { shop, status: status === "failed" ? "available" : status, results });
  } catch (error) {
    saveError = error.message;
  }
  return { auditId, status, results, saveError };
}
