// Loader + action logic for /app/collections.
import {
  MAX_SELECTED_COLLECTIONS,
  PAGE_SIZE,
  collectionGid,
} from "./collectionsConstants";
import { fetchAllCollections, fetchCollection, fetchCollectionProducts } from "./collectionsGraphql.server";
import { getHistory, requestProposals } from "./collectionsBackend.server";
import { applyProposals, undoAudit } from "./collectionsApply.server";

export function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function summarize(collections) {
  return {
    total: collections.length,
    active: collections.filter((c) => c.productsCount > 0).length,
    automated: collections.filter((c) => c.type === "automated").length,
    manual: collections.filter((c) => c.type === "manual").length,
    missingSeo: collections.filter((c) => c.seoStatus === "missing").length,
  };
}

function filterAndSort(collections, params) {
  const q = (params.get("q") || "").trim().toLowerCase();
  const type = params.get("type") || "all";
  const products = params.get("products") || "all";
  const seo = params.get("seo") || "all";
  const sort = params.get("sort") || "title_asc";

  const list = collections.filter((c) => {
    if (q && !c.title.toLowerCase().includes(q) && !c.handle.toLowerCase().includes(q)) return false;
    if (type !== "all" && c.type !== type) return false;
    if (products === "with" && c.productsCount === 0) return false;
    if (products === "empty" && c.productsCount > 0) return false;
    if (seo !== "all" && c.seoStatus !== seo) return false;
    return true;
  });

  const sorters = {
    title_asc: (a, b) => a.title.localeCompare(b.title),
    title_desc: (a, b) => b.title.localeCompare(a.title),
    updated_desc: (a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)),
    products_desc: (a, b) => b.productsCount - a.productsCount,
  };
  return list.sort(sorters[sort] || sorters.title_asc);
}

function parseSelectedIds(params) {
  return (params.get("selected") || "")
    .split(",")
    .map((value) => value.trim())
    .filter((value) => /^\d+$/.test(value))
    .slice(0, MAX_SELECTED_COLLECTIONS)
    .map(collectionGid);
}

async function loadProductsForCollections(admin, collections) {
  const map = new Map();
  for (const collection of collections) {
    const products = await fetchCollectionProducts(admin, collection.id);
    products.forEach((product) => {
      const existing = map.get(product.id); // shared products are processed once
      if (existing) {
        existing.collectionIds.push(collection.id);
        existing.collectionTitles.push(collection.title);
      } else {
        map.set(product.id, { ...product, collectionIds: [collection.id], collectionTitles: [collection.title] });
      }
    });
  }
  return [...map.values()];
}

export async function loadCollectionsPage(admin, shop, request) {
  const params = new URL(request.url).searchParams;
  const all = await fetchAllCollections(admin);
  const filtered = filterAndSort(all, params);
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const page = Math.min(Math.max(parseInt(params.get("page") || "1", 10) || 1, 1), totalPages);

  const selectedGids = parseSelectedIds(params);
  let workspace = null;
  if (selectedGids.length) {
    const selected = selectedGids.map((gid) => all.find((c) => c.id === gid)).filter(Boolean);
    let history = [];
    let historyError = null;
    try {
      history = await getHistory(shop, selected.map((c) => c.id));
    } catch (error) {
      historyError = error.message;
    }
    workspace = { collections: selected, products: await loadProductsForCollections(admin, selected), history, historyError };
  }

  return {
    shop,
    summary: summarize(all),
    rows: filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    totalFiltered: filtered.length,
    page,
    totalPages,
    workspace,
  };
}

export async function handleCollectionsAction(admin, shop, request) {
  const form = await request.formData();
  const intent = String(form.get("intent") || "");
  let payload = {};
  try {
    payload = JSON.parse(String(form.get("payload") || "{}"));
  } catch {
    return jsonResponse({ intent, error: "Invalid request payload." }, 400);
  }

  try {
    if (intent === "propose") {
      const ids = (payload.collectionIds || []).filter((id) => /^gid:\/\/shopify\/Collection\/\d+$/.test(id)).slice(0, MAX_SELECTED_COLLECTIONS);
      if (!ids.length) throw new Error("Select at least one collection.");
      if (!(payload.collectionFields || []).length && !(payload.productFields || []).length) {
        throw new Error("Choose at least one field to optimize.");
      }
      const collections = (await Promise.all(ids.map((id) => fetchCollection(admin, id)))).filter(Boolean);
      const products = payload.includeProducts && (payload.productFields || []).length ? await loadProductsForCollections(admin, collections) : [];
      const withTitles = await Promise.all(
        collections.map(async (c) => ({
          ...c,
          productTitles: products.filter((p) => p.collectionIds.includes(c.id)).slice(0, 10).map((p) => p.title),
        })),
      );
      const result = await requestProposals({
        shop,
        collections: withTitles.map((c) => ({
          id: c.id, title: c.title, handle: c.handle, descriptionHtml: c.descriptionHtml,
          seoTitle: c.seoTitle, seoDescription: c.seoDescription, productTitles: c.productTitles,
        })),
        collectionFields: payload.collectionFields || [],
        products: products.map((p) => ({
          id: p.id, title: p.title, handle: p.handle, descriptionHtml: p.descriptionHtml, seoTitle: p.seoTitle,
          seoDescription: p.seoDescription, tags: p.tags, productType: p.productType, vendor: p.vendor,
          imageMediaId: p.imageMediaId, imageAlt: p.altText, collectionIds: p.collectionIds, collectionTitles: p.collectionTitles,
        })),
        productFields: payload.includeProducts ? payload.productFields || [] : [],
        onlyMissing: payload.onlyMissing !== false,
        fillWeak: payload.fillWeak !== false,
        instructions: String(payload.instructions || "").slice(0, 1000),
      });
      return jsonResponse({ intent, ...result });
    }

    if (intent === "apply") {
      const result = await applyProposals(admin, shop, payload.proposals);
      return jsonResponse({ intent, ...result });
    }

    if (intent === "undo") {
      const result = await undoAudit(admin, shop, String(payload.auditId || ""));
      return jsonResponse({ intent, result });
    }

    return jsonResponse({ intent, error: "Unknown action." }, 400);
  } catch (error) {
    return jsonResponse({ intent, error: error.message || "Something went wrong." }, 200);
  }
}
