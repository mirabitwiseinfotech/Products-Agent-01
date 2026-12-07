import { Badge, Box, Button, Card, InlineStack, Select, Text, BlockStack } from "@shopify/polaris";
import { AppIcon, Icons } from "./AppIcon";
import { fmtDateTime } from "../lib/format";

const RANGES = [
  { label: "Today", value: "1" },
  { label: "Last 7 Days", value: "7" },
  { label: "Last 30 Days", value: "30" },
];

const STATUS = {
  live: { tone: "success", text: "Live", icon: Icons.Wifi },
  connecting: { tone: "info", text: "Connecting", icon: Icons.Wifi },
  reconnecting: { tone: "attention", text: "Reconnecting", icon: Icons.WifiOff },
};

export function HeaderBar({ shopName, status, generatedAt, range, onRange, onExport, exporting }) {
  const s = STATUS[status];
  return (
    <Card>
      <InlineStack align="space-between" blockAlign="center" gap="400" wrap>
        <InlineStack gap="300" blockAlign="center">
          <Box background="bg-surface-magic" padding="200" borderRadius="200">
            <AppIcon icon={Icons.ChartLine} tone="magic" size={26} />
          </Box>
          <BlockStack gap="050">
            <Text as="h1" variant="headingLg">Product Growth Agent</Text>
            <InlineStack gap="200" blockAlign="center">
              <Text as="span" tone="subdued">Analytics Dashboard</Text>
              <Badge tone={s.tone}>{s.text}</Badge>
              {generatedAt && <Text as="span" tone="subdued" variant="bodySm">Updated {fmtDateTime(generatedAt)}</Text>}
            </InlineStack>
          </BlockStack>
        </InlineStack>

        <InlineStack gap="200" blockAlign="center" wrap>
          <Select label="Date range" labelHidden options={RANGES} value={String(range)} onChange={(v) => onRange(Number(v))} />
          <Select label="Store" labelHidden options={[{ label: shopName ?? "Store", value: "current" }]} value="current" disabled />
          <Button variant="primary" icon={<AppIcon icon={Icons.Download} tone="text-inverse" size={16} />} onClick={onExport} loading={exporting}>
            Export Report
          </Button>
        </InlineStack>
      </InlineStack>
    </Card>
  );
}
