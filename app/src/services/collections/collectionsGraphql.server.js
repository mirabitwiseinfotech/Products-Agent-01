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
  featuredMedia {
    ... on MediaImage {
      id
      alt
      image { url }
    }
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
  const media = node.featuredMedia && node.featuredMedia.id ? node.featuredMedia : null;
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
    imageMediaId: media ? media.id : null,
    imageUrl: media?.image?.url || null,
    altText: media?.alt || "",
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

// -------------------------------------------------------------- mutations
// `values` only contains the fields that must change.
export async function updateCollection(admin, id, values) {
  const input = { id };
  if (values.title !== undefined) input.title = values.title;
  if (values.descriptionHtml !== undefined) input.descriptionHtml = values.descriptionHtml;
  if (values.handle !== undefined) {
    input.handle = values.handle;
    input.redirectNewHandle = true; // keep the old URL working
  }
  if (values.seoTitle !== undefined || values.seoDescription !== undefined) {
    input.seo = {};
    if (values.seoTitle !== undefined) input.seo.title = values.seoTitle;
    if (values.seoDescription !== undefined) input.seo.description = values.seoDescription;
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

export async function updateProduct(admin, id, values) {
  const product = { id };
  if (values.descriptionHtml !== undefined) product.descriptionHtml = values.descriptionHtml;
  if (values.tags !== undefined) product.tags = values.tags;
  if (values.seoTitle !== undefined || values.seoDescription !== undefined) {
    product.seo = {};
    if (values.seoTitle !== undefined) product.seo.title = values.seoTitle;
    if (values.seoDescription !== undefined) product.seo.description = values.seoDescription;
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
