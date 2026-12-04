import { useState } from "react";
import { Banner, BlockStack, Button, Card, InlineStack, Text } from "@shopify/polaris";
import { formatDateTime } from "../../services/collections/collectionsConstants";
import GroupedChangeItems from "./GroupedChangeItems";
import { RestorationBadge, VerificationBadge } from "./StatusBadges";

export default function HistoryPanel({ history, error, onUndo, undoingId, onRefresh, refreshing }) {
  const [open, setOpen] = useState(() => new Set());
  const toggle = (id) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <Card>
      <BlockStack gap="300">
        <InlineStack align="space-between" blockAlign="center">
          <Text as="h2" variant="headingMd">{`Optimization history (${history.length})`}</Text>
          {onRefresh ? <Button size="slim" loading={refreshing} onClick={onRefresh}>Refresh history</Button> : null}
        </InlineStack>
        {error ? <Banner tone="warning" title="History could not be loaded">{error}</Banner> : null}
        {!error && history.length === 0 ? <Text as="p" tone="subdued">No optimizations saved yet for the loaded collections.</Text> : null}
        {history.map((record) => {
          const isOpen = open.has(record.audit_id);
          return (
            <Card key={record.audit_id} background="bg-surface-secondary">
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center" gap="200">
                  <BlockStack gap="050">
                    <Text as="span" fontWeight="semibold">{record.collection_title || record.collection_id}</Text>
                    <Text as="span" variant="bodySm" tone="subdued">
                      {formatDateTime(record.created_at)} - {(record.items || []).filter((i) => i.scope === "collection").length} collection + {(record.items || []).filter((i) => i.scope === "product").length} product change(s)
                      {record.restored_at ? ` - restored ${formatDateTime(record.restored_at)}` : ""}
                    </Text>
                  </BlockStack>
                  <InlineStack gap="200" blockAlign="center">
                    <VerificationBadge status={record.verification_status} />
                    <RestorationBadge status={record.restoration_status} />
                    {record.restoration_status === "available" || record.restoration_status === "partial" ? (
                      <Button size="slim" loading={undoingId === record.audit_id} onClick={() => onUndo(record.audit_id)}>Undo</Button>
                    ) : null}
                    <Button size="slim" onClick={() => toggle(record.audit_id)}>{isOpen ? "Hide details" : "Details"}</Button>
                  </InlineStack>
                </InlineStack>
                {isOpen ? <GroupedChangeItems items={record.items || []} restoration={record.restoration_results || []} /> : null}
              </BlockStack>
            </Card>
          );
        })}
      </BlockStack>
    </Card>
  );
}
