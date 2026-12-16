// Shared (client + server) constants and pure helpers for the Collections page.

export const PAGE_SIZE = 10;
export const MAX_SELECTED_COLLECTIONS = 10;
export const COLLECTION_PRODUCT_BATCH_SIZE = 50;

export const COLLECTION_FIELDS = [
  { key: "title", label: "Collection title" },
  { key: "descriptionHtml", label: "Collection description" },
  { key: "seoTitle", label: "SEO title" },
  { key: "seoDescription", label: "Meta description" },
  { key: "handle", label: "Handle" },
];

// UI groups; "seo" expands to seoTitle + seoDescription
export const PRODUCT_FIELD_GROUPS = [
  { key: "descriptionHtml", label: "Description", fields: ["descriptionHtml"] },
  { key: "seo", label: "SEO (title + meta)", fields: ["seoTitle", "seoDescription"] },
  { key: "altText", label: "Image alt text", fields: ["altText"] },
  { key: "tags", label: "Tags", fields: ["tags"] },
  { key: "category", label: "Category", fields: ["category"] },
  { key: "generateImage", label: "Generate missing product images", fields: ["generateImage"] },
];

export const FIELD_LABELS = {
  title: "Collection title",
  descriptionHtml: "Description",
  seoTitle: "SEO title",
  seoDescription: "Meta description",
  handle: "Handle",
  altText: "Image alt text",
  tags: "Tags",
  category: "Product category",
  generatedImage: "Generated product image",
};

export const ALLOWED_FIELDS = {
  collection: ["title", "descriptionHtml", "seoTitle", "seoDescription", "handle"],
  product: ["descriptionHtml", "seoTitle", "seoDescription", "altText", "tags", "category"],
};

export const TYPE_OPTIONS = [
  { label: "All types", value: "all" },
  { label: "Manual", value: "manual" },
  { label: "Automated", value: "automated" },
];
export const PRODUCTS_OPTIONS = [
  { label: "All collections", value: "all" },
  { label: "With products", value: "with" },
  { label: "Empty", value: "empty" },
];
export const SEO_OPTIONS = [
  { label: "All SEO", value: "all" },
  { label: "Missing SEO", value: "missing" },
  { label: "Optimized", value: "optimized" },
];
export const SORT_OPTIONS = [
  { label: "Title (A-Z)", value: "title_asc" },
  { label: "Title (Z-A)", value: "title_desc" },
  { label: "Recently updated", value: "updated_desc" },
  { label: "Most products", value: "products_desc" },
];

export function gidToId(gid) {
  return String(gid || "").split("/").pop();
}

export function collectionGid(id) {
  return `gid://shopify/Collection/${id}`;
}

export function htmlToText(html) {
  return String(html || "")
    .replace(/<[^>]*>/g, " ")
    .replace(/&nbsp;/gi, " ")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&#x27;|&apos;/gi, "'")
    .replace(/&amp;/gi, "&")
    .replace(/\s+/g, " ")
    .trim();
}

export function isEmptyValue(value) {
  return Array.isArray(value) ? value.length === 0 : htmlToText(value) === "";
}

export function valuesEqual(field, a, b) {
  if (field === "tags") {
    const norm = (list) => {
      const set = new Set();
      for (const raw of Array.isArray(list) ? list : []) {
        for (const part of String(raw ?? "").split(",")) {
          const tag = part.trim().toLowerCase();
          if (tag) set.add(tag);
        }
      }
      return JSON.stringify(Array.from(set).sort());
    };
    return norm(a) === norm(b);
  }
  if (field === "category") {
    const categoryId = (value) => typeof value === "object" && value ? value.id : value;
    return String(categoryId(a) || "").trim() === String(categoryId(b) || "").trim();
  }
  if (field === "generatedImage") {
    const mediaId = (value) => typeof value === "object" && value ? value.mediaId : value;
    return String(mediaId(a) || "").trim() === String(mediaId(b) || "").trim();
  }
  if (field === "descriptionHtml") return htmlToText(a).toLowerCase() === htmlToText(b).toLowerCase();
  if (field === "handle") return String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();
  return String(a || "").trim() === String(b || "").trim();
}

export function displayValue(field, value) {
  if (field === "tags") return Array.isArray(value) && value.length ? value.join(", ") : "Missing";
  if (field === "category" && value && typeof value === "object") {
    const name = value.fullName || value.name || "Category";
    return `${name}${value.id ? ` (${value.id})` : ""}`;
  }
  if (field === "generatedImage" && value && typeof value === "object") {
    const label = value.altText || value.shopifyImageUrl || value.imageUrl || "Generated image";
    return `${label}${value.mediaId ? ` (${value.mediaId})` : ""}`;
  }
  const text = field === "descriptionHtml" ? htmlToText(value) : String(value || "").trim();
  return text || "Missing";
}

export function formatDate(iso) {
  if (!iso) return "-";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "-" : date.toISOString().slice(0, 10);
}

export function formatDateTime(iso) {
  if (!iso) return "-";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "-" : date.toISOString().replace("T", " ").slice(0, 16) + " UTC";
}
