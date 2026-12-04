import { BlockStack, Box, InlineStack, Text } from "@shopify/polaris";
import AnimatedCard from "./AnimatedCard";

// tone: "info" | "success" | "warning" | "critical"
export default function StatTile({ icon: Icon, label, value, tone = "info", delay = 0 }) {
  return (
    <AnimatedCard padding="400" delay={delay}>
      <InlineStack gap="300" blockAlign="center" wrap={false}>
        <Box background={`bg-fill-${tone}-secondary`} padding="300" borderRadius="300">
          <Icon size={20} aria-hidden="true" />
        </Box>
        <BlockStack gap="050">
          <Text as="span" variant="bodySm" tone="subdued">{label}</Text>
          <Text as="p" variant="headingLg">{value}</Text>
        </BlockStack>
      </InlineStack>
    </AnimatedCard>
  );
}