// Apply approved proposals to Shopify, verify by read-back, write audit records, and undo safely.
import { ALLOWED_FIELDS, valuesEqual } from "./collectionsConstants";
import {
  fetchCollection,
  fetchProduct,
  updateCollection,
  deleteProductMedia,
  updateImageAlt,
  updateProduct,
} from "./collectionsGraphql.server";
import { getAudit, saveAudit, saveRestoration } from "./collectionsBackend.server";

const GID_RE = /^gid:\/\/shopify\/(Collection|Product)\/\d+$/;
const MEDIA_RE = /^gid:\/\/shopify\/MediaImage\/\d+$/;
const TAXONOMY_CATEGORY_RE = /^gid:\/\/shopify\/TaxonomyCategory\/[^/]+$/;
const GRIDFS_ID_RE = /^[a-fA-F0-9]{24}$/;

function readField(current, field) {
  return current ? current[field] : undefined;
}

function readMediaAlt(current, mediaId) {
  const image = (current?.media || []).find((item) => item.mediaId === mediaId);
  return image ? image.alt : undefined;
}

async function fetchCurrent(admin, scope, id) {
  return scope === "collection" ? fetchCollection(admin, id) : fetchProduct(admin, id);
}

async function writeValues(admin, scope, id, values, before = null) {
  const errors = {};
  if (Object.keys(values).length) {
    try {
      if (scope === "collection") await updateCollection(admin, id, values, before);
      else await updateProduct(admin, id, values, before);
    } catch (error) {
      Object.keys(values).forEach((field) => (errors[field] = error.message));
    }
  }
  return errors;
}

// ----------------------------------------------------------------- validate
export function validateApprovedProposals(proposals) {
  if (!Array.isArray(proposals) || proposals.length === 0) throw new Error("No approved proposals were sent.");
  if (proposals.length > 500) throw new Error("Too many proposals in one request (max 500).");
  const seen = new Set();
  return proposals.map((p) => {
    if (p.approved !== true) throw new Error("Every proposal must be explicitly approved before it is applied.");
    if (!["collection", "product"].includes(p.scope)) throw new Error("Invalid proposal scope.");
    if (!ALLOWED_FIELDS[p.scope].includes(p.field)) throw new Error(`Field "${p.field}" cannot be changed for ${p.scope}.`);
    if (!GID_RE.test(p.resourceId || "") || !GID_RE.test(p.collectionId || "")) throw new Error("Invalid Shopify ID in proposal.");
    if (p.mediaId && !MEDIA_RE.test(p.mediaId)) throw new Error("Invalid image ID in proposal.");
    if (p.field === "altText" && (p.scope !== "product" || !MEDIA_RE.test(p.mediaId || ""))) {
      throw new Error("Image alt-text proposals must identify a Shopify product image.");
    }
    if (p.field === "category") {
      if (p.scope !== "product" || !p.proposed || !TAXONOMY_CATEGORY_RE.test(p.proposed.id || "") ||
        typeof (p.proposed.fullName || p.proposed.name) !== "string") {
        throw new Error("Category proposals must contain a live Shopify taxonomy category ID and name.");
      }
    } else if (p.field === "tags" ? !Array.isArray(p.proposed) : typeof p.proposed !== "string") {
      throw new Error(`Invalid proposed value for ${p.field}.`);
    }
    const key = `${p.scope}|${p.resourceId}|${p.field}|${p.field === "altText" ? p.mediaId : ""}`;
    if (seen.has(key)) throw new Error("Duplicate proposals for the same Shopify field or image were sent.");
    seen.add(key);
    return p;
  });
}

// -------------------------------------------------------------------- apply
function validateApprovedImageResults(imageResults) {
  if (!Array.isArray(imageResults)) throw new Error("Invalid generated-image results.");
  const seen = new Set();
  return imageResults.map((entry) => {
    const p = entry;
    if (p.approved !== true || p.scope !== "product" || p.field !== "generatedImage" ||
      !GID_RE.test(p.resourceId || "") || !GID_RE.test(p.collectionId || "") ||
      !GRIDFS_ID_RE.test(p.proposed?.imageId || "") || p.proposed?.productId !== p.resourceId ||
      p.proposed?.productTitle !== p.resourceTitle ||
      p.proposed?.imageUrl !== `/api/v1/merchant-images/${p.proposed?.imageId}` ||
      !String(p.proposed?.altText || "").trim()) {
      throw new Error("Generated-image approval does not match a valid Shopify product proposal.");
    }
    const key = `${p.collectionId}|${p.resourceId}|${p.proposed.imageId}`;
    if (seen.has(key)) throw new Error("Duplicate generated-image proposals were sent.");
    seen.add(key);
    if (entry.result && (
      entry.result.image_id !== p.proposed.imageId ||
      entry.result.shopify_product_id !== p.resourceId ||
      !MEDIA_RE.test(entry.result.media_id || "")
    )) {
      throw new Error("Generated-image approval returned mismatched Shopify IDs.");
    }
    return entry;
  });
}

function mediaMatchesSavedImage(media, saved) {
  if (!media || !saved || media.mediaId !== saved.mediaId) return false;
  const expectedAlt = saved.altText ?? saved.alt ?? "";
  return (!saved.url || media.url === saved.url) && String(media.alt || "") === String(expectedAlt);
}

export async function applyProposals(admin, shop, proposals, imageResults = []) {
  const approved = Array.isArray(proposals) && proposals.length ? validateApprovedProposals(proposals) : [];
  const approvedImages = validateApprovedImageResults(imageResults);
  if (!approved.length && !approvedImages.length) throw new Error("No approved proposals were sent.");
  if (approved.length + approvedImages.length > 500) throw new Error("Too many proposals in one request (max 500).");
  const batchId = `batch_${Date.now()}`;

  const byCollection = new Map();
  const workForCollection = (collectionId) => {
    if (!byCollection.has(collectionId)) byCollection.set(collectionId, { proposals: [], imageResults: [] });
    return byCollection.get(collectionId);
  };
  approved.forEach((p) => {
    workForCollection(p.collectionId).proposals.push(p);
  });
  approvedImages.forEach((p) => workForCollection(p.collectionId).imageResults.push(p));

  const groups = [];
  for (const [collectionId, work] of byCollection) {
    const list = work.proposals;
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
        original: before
          ? (p.field === "altText" ? readMediaAlt(before, p.mediaId) : readField(before, p.field))
          : p.original,
        applied: p.proposed,
        saved: null,
      });

      if (!before) {
        resourceProposals.forEach((p) => items.push({ ...base(p), status: "failed", error: "Could not read the resource from Shopify" }));
        continue;
      }

      const regularProposals = resourceProposals.filter((p) => p.field !== "altText");
      const altProposals = resourceProposals.filter((p) => p.field === "altText");
      const values = {};
      const eligibleRegularProposals = [];
      regularProposals.forEach((p) => {
        if (p.field === "category" && !valuesEqual("category", readField(before, "category"), p.original)) {
          items.push({
            ...base(p),
            status: "failed",
            error: "The product category changed after proposal generation; refresh and review it again.",
          });
          return;
        }
        eligibleRegularProposals.push(p);
        values[p.field] = p.proposed;
      });
      const writeErrors = await writeValues(admin, scope, resourceId, values, before);
      const altWriteErrors = new Map();
      const missingAltImages = new Set();
      for (const p of altProposals) {
        if (readMediaAlt(before, p.mediaId) === undefined) {
          missingAltImages.add(p.id);
          continue;
        }
        try {
          await updateImageAlt(admin, p.mediaId, p.proposed);
        } catch (error) {
          altWriteErrors.set(p.id, error.message);
        }
      }

      let after = null;
      try {
        after = await fetchCurrent(admin, scope, resourceId); // read-back
      } catch (error) {
        after = null;
      }

      eligibleRegularProposals.concat(altProposals).forEach((p) => {
        if (missingAltImages.has(p.id)) {
          items.push({ ...base(p), status: "failed", error: "Could not find the specified image on the Shopify product" });
          return;
        }
        const writeError = p.field === "altText" ? altWriteErrors.get(p.id) : writeErrors[p.field];
        if (writeError) {
          items.push({ ...base(p), status: "failed", error: writeError });
          return;
        }
        if (!after) {
          items.push({ ...base(p), status: "verification_required", error: "Read-back from Shopify failed" });
          return;
        }
        const saved = p.field === "altText" ? readMediaAlt(after, p.mediaId) : readField(after, p.field);
        if (saved === undefined) {
          items.push({ ...base(p), status: "verification_required", error: "The saved image could not be found during Shopify read-back" });
          return;
        }
        const otherSeoField = p.field === "seoTitle" ? "seoDescription" : (p.field === "seoDescription" ? "seoTitle" : null);
        const otherPreserved =
          !otherSeoField ||
          values[otherSeoField] !== undefined ||
          valuesEqual(otherSeoField, readField(after, otherSeoField), readField(before, otherSeoField));
        const verified = valuesEqual(p.field, saved, p.proposed) && otherPreserved;
        items.push({
          ...base(p),
          saved,
          status: verified ? "verified" : "verification_required",
          ...(!otherPreserved ? { error: `Shopify read-back showed ${otherSeoField} was not preserved.` } : {}),
        });
      });
    }

    for (const p of work.imageResults) {
      const result = p.result || null;
      const item = {
        proposalId: p.id,
        scope: "product",
        resourceId: p.resourceId,
        resourceTitle: p.resourceTitle,
        field: "generatedImage",
        mediaId: result?.media_id || null,
        original: [],
        applied: p.proposed,
        saved: null,
      };
      if (p.error || !result) {
        items.push({ ...item, status: "failed", error: p.error || "Generated image approval failed." });
        continue;
      }
      if (result.verified !== true || result.shopify_uploaded !== true || !MEDIA_RE.test(result.media_id || "")) {
        items.push({ ...item, status: "verification_required", error: "The image service did not confirm Shopify upload and verification." });
        continue;
      }

      let after = null;
      try {
        after = await fetchProduct(admin, p.resourceId);
      } catch (error) {
        after = null;
      }
      if (!after) {
        items.push({ ...item, status: "verification_required", error: "Could not read the product back from Shopify after image upload." });
        continue;
      }
      const savedMedia = (after.media || []).find((media) => media.mediaId === result.media_id);
      const expectedAlt = result.alt_text || p.proposed.altText || "";
      if (!savedMedia || String(savedMedia.alt || "") !== String(expectedAlt)) {
        items.push({ ...item, status: "verification_required", error: "The generated image was not found with the approved alt text during Shopify read-back." });
        continue;
      }
      items.push({
        ...item,
        saved: { mediaId: savedMedia.mediaId, url: savedMedia.url, altText: savedMedia.alt || "" },
        status: "verified",
      });
    }

    const first = list[0] || work.imageResults[0];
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
    const regularItems = items.filter((item) => item.field !== "altText" && item.field !== "generatedImage");
    const altItems = items.filter((item) => item.field === "altText");
    const generatedImageItems = items.filter((item) => item.field === "generatedImage");

    if (regularItems.length) {
      let current = null;
      try {
        current = await fetchCurrent(admin, scope, resourceId);
      } catch (error) {
        current = null;
      }
      if (!current) {
        regularItems.forEach((i) => results.push({ resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, status: "failed", error: "Could not read current Shopify values" }));
      } else {
        // Only restore fields that still hold exactly what we wrote (otherwise someone edited them since).
        const values = {};
        const toRestore = [];
        regularItems.forEach((i) => {
          const wrote = i.saved ?? i.applied;
          if (!valuesEqual(i.field, readField(current, i.field), wrote)) {
            results.push({
              resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, status: "conflict",
              error: "Edited in Shopify after the optimization - left untouched",
            });
            return;
          }
          values[i.field] = i.original !== undefined
            ? i.original
            : i.field === "tags" ? [] : i.field === "category" ? null : "";
          toRestore.push(i);
        });
        if (toRestore.length) {
          const writeErrors = await writeValues(admin, scope, resourceId, values, current);
          let after = null;
          try {
            after = await fetchCurrent(admin, scope, resourceId);
          } catch (error) {
            after = null;
          }
          toRestore.forEach((i) => {
            const row = { resourceId, resourceTitle: i.resourceTitle, scope, field: i.field, restoredTo: values[i.field] };
            const otherSeoField = i.field === "seoTitle" ? "seoDescription" : (i.field === "seoDescription" ? "seoTitle" : null);
            const otherPreserved =
              !otherSeoField ||
              values[otherSeoField] !== undefined ||
              (after && valuesEqual(otherSeoField, readField(after, otherSeoField), readField(current, otherSeoField)));
            if (writeErrors[i.field]) results.push({ ...row, status: "failed", error: writeErrors[i.field] });
            else if (after && valuesEqual(i.field, readField(after, i.field), values[i.field]) && otherPreserved) results.push({ ...row, status: "restored" });
            else results.push({ ...row, status: "verification_required", error: otherPreserved ? "Restored value could not be confirmed" : `Restored value could not be confirmed (${otherSeoField} changed unexpectedly)` });
          });
        }
      }
    }

    for (const item of altItems) {
      const row = {
        resourceId, resourceTitle: item.resourceTitle, scope, field: item.field,
        mediaId: item.mediaId || null, restoredTo: item.original ?? "",
      };
      if (!MEDIA_RE.test(item.mediaId || "")) {
        results.push({ ...row, status: "failed", error: "Audit item does not identify a Shopify image" });
        continue;
      }

      let current = null;
      try {
        current = await fetchProduct(admin, resourceId);
      } catch (error) {
        current = null;
      }
      const currentAlt = readMediaAlt(current, item.mediaId);
      if (currentAlt === undefined) {
        results.push({ ...row, status: "failed", error: "Could not read the specified image alt text from Shopify" });
        continue;
      }
      const wrote = item.saved ?? item.applied;
      if (!valuesEqual("altText", currentAlt, wrote)) {
        results.push({
          ...row, status: "conflict",
          error: "Image alt text was edited in Shopify after the optimization - left untouched",
        });
        continue;
      }

      try {
        await updateImageAlt(admin, item.mediaId, item.original ?? "");
      } catch (error) {
        results.push({ ...row, status: "failed", error: error.message });
        continue;
      }

      let after = null;
      try {
        after = await fetchProduct(admin, resourceId);
      } catch (error) {
        after = null;
      }
      const restoredAlt = readMediaAlt(after, item.mediaId);
      if (restoredAlt !== undefined && valuesEqual("altText", restoredAlt, item.original ?? "")) {
        results.push({ ...row, status: "restored" });
      } else {
        results.push({ ...row, status: "verification_required", error: "Restored image alt text could not be confirmed" });
      }
    }

    for (const item of generatedImageItems) {
      const expected = item.saved ?? item.applied;
      const row = {
        resourceId,
        resourceTitle: item.resourceTitle,
        scope,
        field: item.field,
        mediaId: item.mediaId || null,
        restoredTo: [],
      };
      if (!MEDIA_RE.test(item.mediaId || "") || !expected) {
        results.push({ ...row, status: "failed", error: "Audit item does not identify a Shopify generated image." });
        continue;
      }

      let current = null;
      try {
        current = await fetchProduct(admin, resourceId);
      } catch (error) {
        current = null;
      }
      if (!current) {
        results.push({ ...row, status: "failed", error: "Could not read current product media from Shopify." });
        continue;
      }
      const generatedMedia = (current.media || []).find((media) => media.mediaId === item.mediaId);
      if (!generatedMedia) {
        results.push({
          ...row,
          status: "conflict",
          error: "The generated image is no longer attached to the product; no media was changed.",
        });
        continue;
      }
      if (!mediaMatchesSavedImage(generatedMedia, expected)) {
        results.push({
          ...row,
          status: "conflict",
          error: "The generated image changed in Shopify after approval; it was left untouched.",
        });
        continue;
      }
      if ((current.media || []).length !== 1) {
        results.push({
          ...row,
          status: "conflict",
          error: "Product media changed after approval; the generated image and merchant media were left untouched.",
        });
        continue;
      }

      try {
        await deleteProductMedia(admin, resourceId, item.mediaId);
      } catch (error) {
        results.push({ ...row, status: "failed", error: error.message });
        continue;
      }

      let after = null;
      try {
        after = await fetchProduct(admin, resourceId);
      } catch (error) {
        after = null;
      }
      if (!after) {
        results.push({ ...row, status: "verification_required", error: "Shopify read-back failed after removing the generated image." });
      } else if (!(after.media || []).some((media) => media.mediaId === item.mediaId) && !(after.media || []).length) {
        results.push({ ...row, status: "restored" });
      } else if (!(after.media || []).some((media) => media.mediaId === item.mediaId)) {
        results.push({
          ...row,
          status: "conflict",
          error: "The generated image was removed, but newer product media was left untouched.",
        });
      } else {
        results.push({ ...row, status: "verification_required", error: "Shopify still reports the generated image after the undo request." });
      }
    }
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
