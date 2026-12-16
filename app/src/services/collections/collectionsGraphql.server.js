// Shopify Admin GraphQL access for collections + products.
// Uses the `admin` object from authenticate.admin(request) - no second token store.

async function gql(admin, query, variables = {}) {
  const response = await admin.graphql(query, { variables });
  const json = await response.json();
  if (json.errors && json.errors.length) {
    throw new Error(json.errors.map((e) => e.message).join("; "));
  }
  return json.data;
}

function assertNoUserErrors(errors) {
  if (errors && errors.length) throw new Error(errors.map((e) => e.message).join("; "));
}

// ---------------------------------------------------------------- queries
const COLLECTION_FIELDS = `
  id
  title
  handle
  updatedAt
  descriptionHtml
  ruleSet { appliedDisjunctively }
  image { url altText }
  productsCount { count }
  seo { title description }
`;

const PRODUCT_FIELDS = `
  id
  title
  handle
  descriptionHtml
  tags
  productType
  vendor
  seo { title description }
  category { id name fullName }
  featuredMedia {
    ... on MediaImage {
      id
      alt
      image { url }
    }
  }
  media(first: 100) {
    nodes {
      id
      mediaContentType
      alt
      ... on MediaImage {
        image { url }
      }
    }
  }
  images(first: 1) {
    nodes { id }
  }
`;

export function normalizeCollection(node) {
  if (!node) return null;
  const seoTitle = node.seo?.title || "";
  const seoDescription = node.seo?.description || "";
  return {
    id: node.id,
    title: node.title || "",
    handle: node.handle || "",
    updatedAt: node.updatedAt || null,
    descriptionHtml: node.descriptionHtml || "",
    type: node.ruleSet ? "automated" : "manual",
    imageUrl: node.image?.url || null,
    productsCount: node.productsCount?.count ?? 0,
    seoTitle,
    seoDescription,
    seoStatus: seoTitle.trim() && seoDescription.trim() ? "optimized" : "missing",
  };
}

export function normalizeProduct(node) {
  if (!node) return null;
  const featured = node.featuredMedia && node.featuredMedia.id ? node.featuredMedia : null;
  const media = [];
  const seenIds = new Set();
  const addImage = (image, position) => {
    if (!image || !image.id) return;
    const url = image.image?.url || image.url || "";
    if (seenIds.has(image.id)) return;
    seenIds.add(image.id);
    media.push({
      mediaId: image.id,
      url,
      alt: image.alt || image.altText || image.image?.altText || "",
      position,
    });
  };
  const mediaNodes = node.media?.nodes || [];
  let position = 0;
  mediaNodes.forEach((item) => {
    if (item?.mediaContentType !== "IMAGE") return;
    position += 1;
    addImage(item, position);
  });
  if (featured) addImage(featured, position + 1);
  return {
    id: node.id,
    title: node.title || "",
    handle: node.handle || "",
    descriptionHtml: node.descriptionHtml || "",
    tags: node.tags || [],
    productType: node.productType || "",
    vendor: node.vendor || "",
    seoTitle: node.seo?.title || "",
    seoDescription: node.seo?.description || "",
    category: node.category
      ? { id: node.category.id, name: node.category.name || "", fullName: node.category.fullName || "" }
      : null,
    hasImages: Boolean((node.images?.nodes || []).length),
    imageMediaId: featured ? featured.id : null,
    imageUrl: featured?.image?.url || null,
    altText: featured?.alt || featured?.image?.altText || "",
    media,
  };
}

export async function fetchAllCollections(admin, maxPages = 20) {
  const collections = [];
  let after = null;
  for (let page = 0; page < maxPages; page += 1) {
    const data = await gql(
      admin,
      `#graphql
      query Collections($after: String) {
        collections(first: 100, after: $after, sortKey: TITLE) {
          nodes { ${COLLECTION_FIELDS} }
          pageInfo { hasNextPage endCursor }
        }
      }`,
      { after },
    );
    collections.push(...data.collections.nodes.map(normalizeCollection));
    if (!data.collections.pageInfo.hasNextPage) break;
    after = data.collections.pageInfo.endCursor;
  }
  return collections;
}

export async function fetchCollection(admin, id) {
  const data = await gql(
    admin,
    `#graphql
    query Collection($id: ID!) {
      collection(id: $id) { ${COLLECTION_FIELDS} }
    }`,
    { id },
  );
  return normalizeCollection(data.collection);
}

export async function fetchCollectionProducts(admin, collectionId, maxPages = 10) {
  const products = [];
  let after = null;
  for (let page = 0; page < maxPages; page += 1) {
    const data = await gql(
      admin,
      `#graphql
      query CollectionProducts($id: ID!, $after: String) {
        collection(id: $id) {
          products(first: 50, after: $after) {
            nodes { ${PRODUCT_FIELDS} }
            pageInfo { hasNextPage endCursor }
          }
        }
      }`,
      { id: collectionId, after },
    );
    const connection = data.collection?.products;
    if (!connection) break;
    products.push(...connection.nodes.map(normalizeProduct));
    if (!connection.pageInfo.hasNextPage) break;
    after = connection.pageInfo.endCursor;
  }
  return products;
}

export async function fetchProduct(admin, id) {
  const data = await gql(
    admin,
    `#graphql
    query Product($id: ID!) {
      product(id: $id) { ${PRODUCT_FIELDS} }
    }`,
    { id },
  );
  return normalizeProduct(data.product);
}

export async function searchProductCategoryCandidates(admin, product, searchTerms = []) {
  const requestedTerms = Array.isArray(searchTerms) && searchTerms.length
    ? searchTerms
    : [product?.title, product?.productType];
  const terms = [...new Set(requestedTerms
    .map((value) => String(value || "").trim())
    .filter(Boolean))].slice(0, 3);
  const found = new Map();
  for (const term of terms) {
    const data = await gql(
      admin,
      `#graphql
      query ProductTaxonomyCategories($search: String!) {
        taxonomy {
          categories(first: 20, search: $search) {
            nodes { id name fullName }
          }
        }
      }`,
      { search: term.slice(0, 120) },
    );
    const nodes = data.taxonomy?.categories?.nodes || [];
    nodes.forEach((node) => {
      if (node?.id && node?.fullName) {
        found.set(node.id, { id: node.id, name: node.name || node.fullName, fullName: node.fullName });
      }
    });
    if (found.size > 0) break;
  }
  return [...found.values()];
}

// -------------------------------------------------------------- mutations
// `values` only contains the fields that must change.
export async function updateCollection(admin, id, values, current = null) {
  const input = { id };
  if (values.title !== undefined) input.title = values.title;
  if (values.descriptionHtml !== undefined) input.descriptionHtml = values.descriptionHtml;
  if (values.handle !== undefined) {
    input.handle = values.handle;
    input.redirectNewHandle = true; // keep the old URL working
  }
  if (values.seoTitle !== undefined || values.seoDescription !== undefined) {
    const before =
      current && (current.seoTitle !== undefined || current.seoDescription !== undefined)
        ? current
        : await fetchCollection(admin, id);
    input.seo = {
      title: values.seoTitle !== undefined ? values.seoTitle : (before?.seoTitle ?? ""),
      description: values.seoDescription !== undefined ? values.seoDescription : (before?.seoDescription ?? ""),
    };
  }
  const data = await gql(
    admin,
    `#graphql
    mutation CollectionUpdate($input: CollectionInput!) {
      collectionUpdate(input: $input) {
        collection { id }
        userErrors { field message }
      }
    }`,
    { input },
  );
  assertNoUserErrors(data.collectionUpdate.userErrors);
}

export async function updateProduct(admin, id, values, current = null) {
  const product = { id };
  if (values.descriptionHtml !== undefined) product.descriptionHtml = values.descriptionHtml;
  if (values.tags !== undefined) product.tags = values.tags;
  if (values.seoTitle !== undefined || values.seoDescription !== undefined) {
    const before =
      current && (current.seoTitle !== undefined || current.seoDescription !== undefined)
        ? current
        : await fetchProduct(admin, id);
    product.seo = {
      title: values.seoTitle !== undefined ? values.seoTitle : (before?.seoTitle ?? ""),
      description: values.seoDescription !== undefined ? values.seoDescription : (before?.seoDescription ?? ""),
    };
  }
  if (values.category !== undefined) {
    product.category = values.category && typeof values.category === "object" ? values.category.id : values.category;
  }
  const data = await gql(
    admin,
    `#graphql
    mutation ProductUpdate($product: ProductUpdateInput!) {
      productUpdate(product: $product) {
        product { id }
        userErrors { field message }
      }
    }`,
    { product },
  );
  assertNoUserErrors(data.productUpdate.userErrors);
}

// Needs the `write_files` access scope.
export async function updateImageAlt(admin, mediaId, alt) {
  const data = await gql(
    admin,
    `#graphql
    mutation FileUpdate($files: [FileUpdateInput!]!) {
      fileUpdate(files: $files) {
        files { id }
        userErrors { field message }
      }
    }`,
    { files: [{ id: mediaId, alt }] },
  );
  assertNoUserErrors(data.fileUpdate.userErrors);
}

export async function deleteProductMedia(admin, productId, mediaId) {
  const data = await gql(
    admin,
    `#graphql
    mutation DeleteGeneratedProductMedia($productId: ID!, $mediaIds: [ID!]!) {
      productDeleteMedia(productId: $productId, mediaIds: $mediaIds) {
        deletedMediaIds
        mediaUserErrors { field message }
        userErrors { field message }
      }
    }`,
    { productId, mediaIds: [mediaId] },
  );
  assertNoUserErrors([...(data.productDeleteMedia.mediaUserErrors || []), ...(data.productDeleteMedia.userErrors || [])]);
  if (!(data.productDeleteMedia.deletedMediaIds || []).includes(mediaId)) {
    throw new Error("Shopify did not confirm deletion of the generated image.");
  }
}
