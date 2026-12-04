import { useState } from "react";
import { BlockStack, Button, ButtonGroup, Card, InlineStack, Text, Badge } from "@shopify/polaris";
import GroupedChangeItems from "./GroupedChangeItems";

const FILTERS = [
  { key: "all", label: "View all changes" },
  { key: "changed", label: "Changed only" },
  { key: "unchanged", label: "Unchanged" },
  { key: "failed", label: "Failed changes" },
];

// groups: results of the latest apply (this session). products: loaded products, used to show "unchanged" ones.
export default function ComparisonPanel({ groups, products, onUndo, undoingId }) {
  const [filter, setFilter] = useState("all");

  if (!groups.length) return null;
  return (
    <Card>
      <BlockStack gap="300">
        <InlineStack align="space-between" blockAlign="center" gap="200">
          <BlockStack gap="050">
            <Text as="h2" variant="headingMd">Before &amp; After comparison and verification</Text>
            <Text as="span" tone="subdued" variant="bodySm">Original Shopify values are kept next to the values read back from Shopify after saving.</Text>
          </BlockStack>
          <ButtonGroup>
            {FILTERS.map((f) => (
              <Button key={f.key} pressed={filter === f.key} size="slim" onClick={() => setFilter(f.key)}>{f.label}</Button>
            ))}
          </ButtonGroup>
        </InlineStack>

        {groups.map((group) => {
          const changedIds = [...new Set(group.items.filter((i) => i.scope === "product").map((i) => i.resourceId))];
          const unchangedProducts = (products || []).filter((p) => p.collectionIds.includes(group.collectionId) && !changedIds.includes(p.id));
          const shownItems =
            filter === "failed" ? group.items.filter((i) => i.status === "failed") : filter === "unchanged" ? [] : group.items;

          return (
            <Card key={group.collectionId} background="bg-surface-secondary">
              <BlockStack gap="300">
                <InlineStack align="space-between" blockAlign="center">
                  <BlockStack gap="050">
                    <Text as="h3" variant="headingSm">Collection: {group.collectionTitle}</Text>
                    <Text as="span" tone="subdued" variant="bodySm">{group.collectionId}</Text>
                  </BlockStack>
                  {group.auditId ? (
                    <Button size="slim" loading={undoingId === group.auditId} onClick={() => onUndo(group.auditId)}>Undo</Button>
                  ) : (
                    <Badge tone="warning">Undo unavailable (audit not saved)</Badge>
                  )}
                </InlineStack>
                {group.auditError ? <Text as="span" tone="critical" variant="bodySm">{group.auditError}</Text> : null}

                {shownItems.length ? <GroupedChangeItems key={`${group.auditId || group.createdAt}-${filter}`} items={shownItems} /> : null}

                {(filter === "all" || filter === "unchanged") && unchangedProducts.length ? (
                  <BlockStack gap="100">
                    <Text as="span" tone="subdued" variant="bodySm">Unchanged products ({unchangedProducts.length})</Text>
                    {unchangedProducts.map((p) => (
                      <InlineStack key={p.id} gap="200" blockAlign="center">
                        <Text as="span">{p.title}</Text>
                        <Badge>Not modified</Badge>
                      </InlineStack>
                    ))}
                  </BlockStack>
                ) : null}
              </BlockStack>
            </Card>
          );
        })}
      </BlockStack>
    </Card>
  );
}
