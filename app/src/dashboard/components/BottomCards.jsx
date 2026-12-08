import { Badge, BlockStack, Box, Card, DataTable, InlineStack, ProgressBar, Text, Thumbnail } from "@shopify/polaris";
import { AppIcon, AREA_ICONS, Icons } from "./AppIcon";
import { fmtDateTime, fmtDelta } from "../lib/format";
import { FolderTree, ImageOff } from "lucide-react";

const EXTRA_ICONS = { missing_alt_text: ImageOff, missing_category: FolderTree };

function Title({ icon, children }) {
  return (
    <InlineStack gap="200" blockAlign="center">
      <AppIcon icon={icon} tone="caution" size={18} />
      <Text as="h3" variant="headingMd">{children}</Text>
    </InlineStack>
  );
}

const PROGRESS_TONE = { missing_description: "primary", missing_images: "success", weak_seo: "highlight", missing_tags: "critical", poor_title: "primary", missing_alt_text: "highlight", missing_category: "critical" };

export function ImprovementAreasCard({ areas }) {
  return (
    <Card>
      <BlockStack gap="400">
        <Title icon={Icons.Lightbulb}>Top Improvement Areas</Title>
        {areas.map((a) => (
          <BlockStack key={a.key} gap="100">
            <InlineStack align="space-between" blockAlign="center">
              <InlineStack gap="200" blockAlign="center">
                <AppIcon icon={EXTRA_ICONS[a.key] || AREA_ICONS[a.key]} tone="magic" size={16} />
                <Text as="span">{a.label}</Text>
              </InlineStack>
              <Text as="span" fontWeight="semibold">{a.pct}%</Text>
            </InlineStack>
            <ProgressBar progress={a.pct} size="small" tone={PROGRESS_TONE[a.key]} />
          </BlockStack>
        ))}
      </BlockStack>
    </Card>
  );
}

const KIND_TONE = { Auto: "success", Agent: "info", SEO: "magic", Bulk: "warning", Shopify: undefined };

export function RecentActivityCard({ activity, source }) {
  return (
    <Card>
      <BlockStack gap="400">
        <Title icon={Icons.Zap}>Recent Activity</Title>
        {activity.length === 0 && <Text as="p" tone="subdued">No activity yet.</Text>}
        {activity.map((a, i) => (
          <InlineStack key={`${a.ts}-${i}`} align="space-between" blockAlign="start" gap="200" wrap={false}>
            <BlockStack gap="050">
              <Text as="span" variant="bodySm" tone="subdued">{fmtDateTime(a.ts)}</Text>
              <Text as="span">{a.label}</Text>
            </BlockStack>
            <Badge tone={KIND_TONE[a.kind]}>{a.kind}</Badge>
          </InlineStack>
        ))}
        {source === "shopify" && activity.length > 0 && (
          <Text as="p" variant="bodySm" tone="subdued">Showing recent Shopify product updates until agent activity is recorded.</Text>
        )}
      </BlockStack>
    </Card>
  );
}

export function TopProductsCard({ products }) {
  const rows = products.map((p) => [
    <InlineStack key={p.id} gap="200" blockAlign="center" wrap={false}>
      {p.image ? <Thumbnail source={p.image} alt={p.title} size="small" /> : <AppIcon icon={Icons.Package} tone="subdued" size={32} />}
      <Text as="span">{p.title}</Text>
    </InlineStack>,
    `${p.score}%`,
    p.delta == null ? "—" : (
      <InlineStack key={`${p.id}-d`} gap="050" blockAlign="center" align="end">
        <AppIcon icon={p.delta >= 0 ? Icons.ArrowUp : Icons.ArrowDown} tone={p.delta >= 0 ? "success" : "critical"} size={14} />
        <Text as="span" tone={p.delta >= 0 ? "success" : "critical"}>{fmtDelta(Math.abs(p.delta)).replace("+", "")}</Text>
      </InlineStack>
    ),
  ]);
  return (
    <Card padding="0">
      <Box padding="400"><Title icon={Icons.Trophy}>Top Products by Score</Title></Box>
      <DataTable columnContentTypes={["text", "numeric", "numeric"]} headings={["Product", "Score", "Improvement"]} rows={rows} />
    </Card>
  );
}
