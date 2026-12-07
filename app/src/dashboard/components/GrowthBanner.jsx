import { BlockStack, Box, Card, InlineStack, Text } from "@shopify/polaris";
import { AppIcon, Icons } from "./AppIcon";
import { fmtDelta } from "../lib/format";

const BG = { success: "bg-surface-magic", info: "bg-surface-info", attention: "bg-surface-caution" };

export function GrowthBanner({ banner, range }) {
  const change = fmtDelta(banner.change_pct);
  return (
    <Card background={BG[banner.tone]}>
      <InlineStack align="space-between" blockAlign="center" gap="400" wrap>
        <InlineStack gap="400" blockAlign="center" wrap={false}>
          <AppIcon icon={Icons.Rocket} tone="magic" size={44} />
          <BlockStack gap="100">
            <Text as="h2" variant="headingXl">{banner.title}</Text>
            <Text as="p" tone="subdued">{banner.message}</Text>
          </BlockStack>
        </InlineStack>
        {change && (
          <Box background="bg-surface-success" padding="400" borderRadius="300">
            <InlineStack gap="200" blockAlign="center">
              <AppIcon icon={banner.change_pct >= 0 ? Icons.CircleCheck : Icons.ArrowDown} tone={banner.change_pct >= 0 ? "success" : "critical"} size={26} />
              <BlockStack gap="050">
                <Text as="span" variant="headingMd" tone={banner.change_pct >= 0 ? "success" : "critical"}>{change} Products Optimized</Text>
                <Text as="span" variant="bodySm" tone="subdued">vs previous {range} days</Text>
              </BlockStack>
            </InlineStack>
          </Box>
        )}
      </InlineStack>
    </Card>
  );
}
