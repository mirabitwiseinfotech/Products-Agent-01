// /app/collections - thin route. All logic lives in:
//   app/src/services/collections/   (server + client .js files)
//   app/src/components/collections/ (Polaris .jsx components)
import { useCallback, useState } from "react";
import { AppProvider, Banner, BlockStack, Page, Spinner } from "@shopify/polaris";
import polarisStyles from "@shopify/polaris/build/esm/styles.css?url";
import enTranslations from "@shopify/polaris/locales/en.json";
import { authenticate } from "../shopify.server";
import { handleCollectionsAction, jsonResponse, loadCollectionsPage } from "../src/services/collections/collectionsLoader.server";
import { useLoaderData, useNavigation, useRevalidator, useSearchParams } from "../src/services/collections/router";
import { withParams } from "../src/services/collections/collectionsClient";
import { gidToId } from "../src/services/collections/collectionsConstants";
import CollectionsSummaryCards from "../src/components/collections/CollectionsSummaryCards";
import CollectionsFilters from "../src/components/collections/CollectionsFilters";
import CollectionsTable from "../src/components/collections/CollectionsTable";
import CollectionWorkspace from "../src/components/collections/CollectionWorkspace";

export const links = () => [{ rel: "stylesheet", href: polarisStyles }];

const SKIP_REVALIDATE_INTENTS = new Set([
  "category_prepare",
  "propose_start",
  "propose_status",
  "propose_result",
  "propose",
]);

export function shouldRevalidate({ formData, defaultShouldRevalidate }) {
  const intent = String(formData?.get("intent") || "");
  if (SKIP_REVALIDATE_INTENTS.has(intent)) return false;
  return defaultShouldRevalidate;
}

export const loader = async ({ request }) => {
  const { admin, session } = await authenticate.admin(request);
  try {
    return jsonResponse(await loadCollectionsPage(admin, session.shop, request));
  } catch (error) {
    return jsonResponse({ error: error.message || "Could not load collections from Shopify." });
  }
};

export const action = async ({ request }) => {
  const { admin, session } = await authenticate.admin(request);
  return handleCollectionsAction(admin, session.shop, request);
};

export default function CollectionsRoute() {
  const data = useLoaderData();
  const navigation = useNavigation();
  const revalidator = useRevalidator();
  const [searchParams, setSearchParams] = useSearchParams();
  const [checked, setChecked] = useState(() => new Set());

  const updateParams = useCallback(
    (updates, resetPage = true) => setSearchParams(withParams(searchParams, updates, resetPage)),
    [searchParams, setSearchParams],
  );

  const openCollections = (ids) => updateParams({ selected: ids.join(",") }, false);
  const loading = navigation.state === "loading" || revalidator.state === "loading";

  if (data.error) {
    return (
      <AppProvider i18n={enTranslations}>
        <Page fullWidth title="Collections">
          <Banner tone="critical" title="Could not load collections">{data.error}</Banner>
        </Page>
      </AppProvider>
    );
  }

  const activeIds = new Set((data.workspace?.collections || []).map((c) => gidToId(c.id)));
  const toggle = (id) =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = () =>
    setChecked((prev) => {
      const ids = data.rows.map((r) => gidToId(r.id));
      return ids.every((id) => prev.has(id)) ? new Set([...prev].filter((id) => !ids.includes(id))) : new Set([...prev, ...ids]);
    });

  return (
    <AppProvider i18n={enTranslations}>
      <Page
        fullWidth
        title="Collections"
        subtitle={`Manage Shopify collections, SEO readiness, and AI-assisted product improvements (${data.summary.total} total)`}
        secondaryActions={[{ content: "Refresh", onAction: () => revalidator.revalidate(), loading }]}
      >
        <BlockStack gap="400">
          <CollectionsSummaryCards summary={data.summary} />
          <CollectionsFilters params={searchParams} onChange={updateParams} />
          <CollectionsTable
            rows={data.rows}
            checked={checked}
            onToggle={toggle}
            onToggleAll={toggleAll}
            onOpen={(id) => openCollections([id])}
            onOpenChecked={() => openCollections([...checked])}
            activeIds={activeIds}
            page={data.page}
            totalPages={data.totalPages}
            totalFiltered={data.totalFiltered}
            onPage={(page) => updateParams({ page }, false)}
            loading={loading}
          />
          {loading && !data.workspace ? <Spinner size="small" accessibilityLabel="Loading" /> : null}
          {data.workspace ? (
            <CollectionWorkspace
              key={[...activeIds].join("-")}
              workspace={data.workspace}
              shop={data.shop}
              onClose={() => openCollections([])}
            />
          ) : null}
        </BlockStack>
      </Page>
    </AppProvider>
  );
}
