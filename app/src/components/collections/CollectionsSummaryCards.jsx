import { BlockStack, Box, Card, InlineGrid, Text } from "@shopify/polaris";

export default function CollectionsSummaryCards({ summary }) {
  const cards = [
    { label: "Total collections", value: summary.total },
    { label: "Active (with products)", value: summary.active },
    { label: "Automated collections", value: summary.automated },
    { label: "Manual collections", value: summary.manual },
    { label: "Missing SEO info", value: summary.missingSeo, critical: summary.missingSeo > 0 },
  ];
  return (
    <InlineGrid columns={{ xs: 2, sm: 3, md: 5 }} gap="300">
      {cards.map((card) => (
        <Card key={card.label}>
          <BlockStack gap="100">
            <Text as="span" variant="bodySm" tone="subdued">{card.label}</Text>
            <Box>
              <Text as="span" variant="headingXl" tone={card.critical ? "critical" : undefined}>{card.value}</Text>
            </Box>
          </BlockStack>
        </Card>
      ))}
    </InlineGrid>
  );
}
