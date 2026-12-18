// Loader + action logic for /app/collections.
import {
  MAX_SELECTED_COLLECTIONS,
  PAGE_SIZE,
  collectionGid,
} from "./collectionsConstants";
import {
  fetchAllCollections,
  fetchCollection,
  fetchCollectionProducts,
  searchProductCategoryCandidates,
} from "./collectionsGraphql.server";
import {
  getHistory,
  getProposalJobResult,
  getProposalJobStatus,
  requestCategorySearchPhrases,
  requestCategorySearchPhrasesBatch,
  requestProposals,
  startProposalJob,
} from "./collectionsBackend.server";
import { applyProposals, undoAudit } from "./collectionsApply.server";
import { getAgentPlanHeaders } from "../planHeaders.server";
import { getAgentGeminiHeaders } from "../geminiKey.server";

async function collectionBackendHeaders(admin, shop) {
  const planHeaders = await getAgentPlanHeaders(admin, shop);
  return {
    ...planHeaders,
    ...(shop ? { "X-Shop-Domain": shop } : {}),
  };
}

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

function toSearchProduct(product) {
  return {
    id: product.id,
    title: product.title,
    productType: product.productType,
    vendor: product.vendor,
    tags: product.tags,
    descriptionHtml: product.descriptionHtml,
  };
}

function deterministicPhrases(product) {
  const stop = new Set(["the", "and", "for", "with", "from", "pack", "set", "pcs", "small", "medium", "large", "new", "best", "buy", "online", "gift", "offer", "sale", "india"]);
  const out = [];
  const seen = new Set();
  const add = (val) => {
    const clean = String(val || "").replace(/\s+/g, " ").trim();
    const key = clean.toLowerCase();
    if (clean.length >= 3 && !seen.has(key) && out.length < 5) {
      seen.add(key);
      out.push(clean);
    }
  };
  if (product.productType && product.productType.toLowerCase() !== "uncategorized") add(product.productType);
  for (const tag of (product.tags || []).slice(0, 5)) {
    if (tag && tag.length <= 32 && !/\d/.test(tag)) add(tag);
  }
  const words = String(product.title || "").match(/[a-zA-Z]{3,}/g)?.filter((w) => !stop.has(w.toLowerCase())) || [];
  if (words.length >= 2) add(words.slice(-2).join(" "));
  if (words.length >= 1) add(words[words.length - 1]);
  return out;
}

async function resolvePhrasesMap(products, broad = false, headers = {}) {
  if (!products.length) return {};
  try {
    const batchPromise = requestCategorySearchPhrasesBatch(products.map(toSearchProduct), broad, headers);
    const timeoutPromise = new Promise((_, reject) => setTimeout(() => reject(new Error("phrase_timeout")), 10000));
    return await Promise.race([batchPromise, timeoutPromise]);
  } catch {
    const entries = products.map((p) => [p.id, deterministicPhrases(p)]);
    return Object.fromEntries(entries);
  }
}

async function runWithPool(items, workerCount, fn) {
  let cursor = 0;
  const workers = Array.from({ length: Math.min(workerCount, items.length) }, async () => {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      await fn(items[index]);
    }
  });
  await Promise.all(workers);
}

async function attachCategoryCandidates(admin, products, headers = {}) {
  if (!products.length) return;
  const narrowMap = await resolvePhrasesMap(products, false, headers);
  const missing = [];

  await runWithPool(products, 4, async (product) => {
    try {
      const phrases = Array.isArray(narrowMap[product.id]) ? narrowMap[product.id] : [];
      const candidates = await searchProductCategoryCandidates(admin, product, phrases);
      product.categoryCandidates = candidates;
      product.categoryCandidatesError = "";
      if (!candidates.length) missing.push(product);
    } catch (error) {
      product.categoryCandidates = [];
      product.categoryCandidatesError = error.message || "Shopify taxonomy search failed.";
    }
  });

  if (!missing.length) return;
  const broadMap = await resolvePhrasesMap(missing, true, headers);
  await runWithPool(missing, 4, async (product) => {
    try {
      const phrases = Array.isArray(broadMap[product.id]) ? broadMap[product.id] : [];
      product.categoryCandidates = await searchProductCategoryCandidates(admin, product, phrases);
      product.categoryCandidatesError = "";
    } catch (error) {
      product.categoryCandidates = [];
      product.categoryCandidatesError = error.message || "Shopify taxonomy search failed.";
    }
  });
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
      const backendHeaders = await collectionBackendHeaders(admin, shop);
      history = await getHistory(shop, selected.map((c) => c.id), backendHeaders);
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

function formatBackendProposalPayload(shop, collections, products, payload, candidatesById = null) {
  const withTitles = collections.map((c) => ({
    ...c,
    productTitles: products.filter((p) => (p.collectionIds || []).includes(c.id)).slice(0, 10).map((p) => p.title),
  }));
  return {
    shop,
    clientRequestId: payload.clientRequestId || null,
    collections: withTitles.map((c) => ({
      id: c.id, title: c.title, handle: c.handle, descriptionHtml: c.descriptionHtml,
      seoTitle: c.seoTitle, seoDescription: c.seoDescription, productTitles: c.productTitles,
    })),
    collectionFields: payload.collectionFields || [],
    products: products.map((p) => {
      const prepared = candidatesById?.[p.id];
      return {
        id: p.id, title: p.title, handle: p.handle, descriptionHtml: p.descriptionHtml, seoTitle: p.seoTitle,
        seoDescription: p.seoDescription, tags: p.tags, productType: p.productType, vendor: p.vendor,
        imageMediaId: p.imageMediaId, imageAlt: p.altText, media: p.media || [],
        hasImages: p.hasImages,
        category: p.category,
        categoryCandidates: prepared?.categoryCandidates ?? p.categoryCandidates ?? [],
        categoryCandidatesError: prepared?.categoryCandidatesError ?? p.categoryCandidatesError ?? "",
        collectionIds: p.collectionIds || [], collectionTitles: p.collectionTitles || [],
      };
    }),
    productFields: payload.includeProducts ? payload.productFields || [] : [],
    ...(payload.retryFieldsByProduct ? { retryFieldsByProduct: payload.retryFieldsByProduct } : {}),
    onlyMissing: payload.onlyMissing !== false,
    fillWeak: payload.fillWeak !== false,
    instructions: String(payload.instructions || "").slice(0, 1000),
  };
}

async function buildProposalRequestBody(admin, shop, payload, { runCategoryPrepare = true, headers = {} } = {}) {
  const ids = (payload.collectionIds || []).filter((id) => /^gid:\/\/shopify\/Collection\/\d+$/.test(id)).slice(0, MAX_SELECTED_COLLECTIONS);
  if (!ids.length) throw new Error("Select at least one collection.");
  if (!(payload.collectionFields || []).length && !(payload.productFields || []).length) {
    throw new Error("Choose at least one field to optimize.");
  }
  const collections = (await Promise.all(ids.map((id) => fetchCollection(admin, id)))).filter(Boolean);
  const products = payload.includeProducts && (payload.productFields || []).length ? await loadProductsForCollections(admin, collections) : [];
  if (runCategoryPrepare && (payload.productFields || []).includes("category")) {
    await attachCategoryCandidates(admin, products, headers);
  }
  return formatBackendProposalPayload(shop, collections, products, payload, payload.candidatesById || null);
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
    const backendHeaders = await collectionBackendHeaders(admin, shop);

    if (intent === "category_prepare") {
      const chunk = (Array.isArray(payload.products) ? payload.products : []).slice(0, 8);
      const warnings = [];
      let timedOut = false;
      if (chunk.length) {
        chunk.forEach((p) => {
          p.categoryCandidates = [];
          p.categoryCandidatesError = "";
        });
        await Promise.race([
          attachCategoryCandidates(admin, chunk, { ...backendHeaders, ...(await getAgentGeminiHeaders(admin)) }),
          new Promise((resolve) => setTimeout(() => { timedOut = true; resolve(); }, 20000)),
        ]);
      }
      if (timedOut) {
        warnings.push("Category lookup hit the 20s limit; remaining products in this batch were skipped.");
      }
      const candidatesById = Object.fromEntries(
        chunk.map((p) => [
          p.id,
          {
            categoryCandidates: Array.isArray(p.categoryCandidates) ? p.categoryCandidates : [],
            categoryCandidatesError: p.categoryCandidatesError || (timedOut && !(p.categoryCandidates || []).length ? "Category lookup timed out after 20s." : ""),
          },
        ]),
      );
      return jsonResponse({ intent, candidatesById, warnings });
    }

    if (intent === "propose") {
      const body = await buildProposalRequestBody(admin, shop, payload, { runCategoryPrepare: true, headers: { ...backendHeaders, ...(await getAgentGeminiHeaders(admin)) } });
      const result = await requestProposals(body, { ...backendHeaders, ...(await getAgentGeminiHeaders(admin)) });
      return jsonResponse({ intent, ...result });
    }

    if (intent === "propose_start") {
      if (!(payload.collectionFields || []).length && !(payload.productFields || []).length) {
        throw new Error("Choose at least one field to optimize.");
      }
      const body = Array.isArray(payload.collections) && payload.collections.length && Array.isArray(payload.products)
        ? formatBackendProposalPayload(shop, payload.collections, payload.products, payload, payload.candidatesById || null)
        : await buildProposalRequestBody(admin, shop, payload, { runCategoryPrepare: false, headers: backendHeaders });
      try {
        const started = await startProposalJob(body, { ...backendHeaders, ...(await getAgentGeminiHeaders(admin)) });
        return jsonResponse({ intent, ...started });
      } catch (error) {
        if (error.status === 404) {
          return jsonResponse({ intent, fallbackSync: true });
        }
        throw error;
      }
    }

    if (intent === "propose_status") {
      const jobId = String(payload.jobId || "").trim();
      if (!jobId) throw new Error("Job ID is required.");
      const status = await getProposalJobStatus(jobId, shop, backendHeaders);
      return jsonResponse({ intent, ...status });
    }

    if (intent === "propose_result") {
      const jobId = String(payload.jobId || "").trim();
      if (!jobId) throw new Error("Job ID is required.");
      const offset = Number.isFinite(Number(payload.offset)) ? Math.max(0, Number(payload.offset)) : 0;
      const limit = Number.isFinite(Number(payload.limit)) ? Math.max(1, Math.min(2000, Number(payload.limit))) : 200;
      const result = await getProposalJobResult(jobId, shop, { offset, limit }, backendHeaders);
      return jsonResponse({ intent, ...result });
    }

    if (intent === "apply") {
      const result = await applyProposals(admin, shop, payload.proposals, payload.imageResults || []);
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
