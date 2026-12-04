import { useEffect, useState } from "react";
import { Card, InlineGrid, Select, TextField } from "@shopify/polaris";
import { PRODUCTS_OPTIONS, SEO_OPTIONS, SORT_OPTIONS, TYPE_OPTIONS } from "../../services/collections/collectionsConstants";

export default function CollectionsFilters({ params, onChange }) {
  const urlQuery = params.get("q") || "";
  const [query, setQuery] = useState(urlQuery);

  useEffect(() => setQuery(urlQuery), [urlQuery]);

  // debounce the search box
  useEffect(() => {
    if (query === urlQuery) return undefined;
    const timer = setTimeout(() => onChange({ q: query.trim() }), 400);
    return () => clearTimeout(timer);
  }, [query, urlQuery, onChange]);

  return (
    <Card>
      <InlineGrid columns={{ xs: 1, md: ["twoThirds", "oneThird"] }} gap="300">
        <TextField
          label="Search collections"
          placeholder="Search by collection name or handle..."
          value={query}
          onChange={setQuery}
          autoComplete="off"
          clearButton
          onClearButtonClick={() => setQuery("")}
        />
        <InlineGrid columns={{ xs: 2, md: 4 }} gap="200">
          <Select label="Collection type" options={TYPE_OPTIONS} value={params.get("type") || "all"} onChange={(v) => onChange({ type: v })} />
          <Select label="Products" options={PRODUCTS_OPTIONS} value={params.get("products") || "all"} onChange={(v) => onChange({ products: v })} />
          <Select label="SEO status" options={SEO_OPTIONS} value={params.get("seo") || "all"} onChange={(v) => onChange({ seo: v })} />
          <Select label="Sort by" options={SORT_OPTIONS} value={params.get("sort") || "title_asc"} onChange={(v) => onChange({ sort: v })} />
        </InlineGrid>
      </InlineGrid>
    </Card>
  );
}
