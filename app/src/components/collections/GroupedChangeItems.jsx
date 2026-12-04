import { useState } from "react";
import { Badge, BlockStack, Button, InlineStack, Text } from "@shopify/polaris";
import ChangeItemsTable from "./ChangeItemsTable";

// Splits one optimization run into "Collection changes" and "Product changes" (one block per product),
// so collection edits and product edits are never mixed in a single flat table.
// items: audit items. restoration: optional restoration_results (marks undone rows).
export default function GroupedChangeItems({ items = [], restoration = [] }) {
  const collectionItems = items.filter((i) => i.scope === "collection");
  const productItems = items.filter((i) => i.scope === "product");
  const productIds = [...new Set(productItems.map((i) => i.resourceId))];
  const [open, setOpen] = useState(() => new Set(productIds.length <= 3 ? productIds : []));

  const toggle = (id) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <BlockStack gap="300">
      <InlineStack gap="200">
        <Badge tone="info">{`Collection: ${collectionItems.length} change(s)`}</Badge>
        <Badge>{`Products: ${productIds.length} product(s), ${productItems.length} change(s)`}</Badge>
      </InlineStack>

      <BlockStack gap="100">
        <Text as="h4" variant="headingSm">Collection changes</Text>
        {collectionItems.length ? (
          <ChangeItemsTable items={collectionItems} restoration={restoration} />
        ) : (
          <Text as="p" tone="subdued" variant="bodySm">No collection field was changed in this run.</Text>
        )}
      </BlockStack>

      <BlockStack gap="100">
        <Text as="h4" variant="headingSm">Product changes</Text>
        {productIds.length === 0 ? (
          <Text as="p" tone="subdued" variant="bodySm">No product field was changed in this run.</Text>
        ) : (
          productIds.map((id) => {
            const rows = productItems.filter((i) => i.resourceId === id);
            return (
              <BlockStack key={id} gap="100">
                <InlineStack align="space-between" blockAlign="center">
                  <Text as="span" fontWeight="semibold">{`${rows[0].resourceTitle || id} (${rows.length} change${rows.length === 1 ? "" : "s"})`}</Text>
                  <Button size="slim" onClick={() => toggle(id)}>{open.has(id) ? "Collapse" : "Inspect Before & After"}</Button>
                </InlineStack>
                {open.has(id) ? <ChangeItemsTable items={rows} restoration={restoration} /> : null}
              </BlockStack>
            );
          })
        )}
      </BlockStack>
    </BlockStack>
  );
}
