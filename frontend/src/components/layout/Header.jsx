import { InlineStack, Badge, Text, Box } from '@shopify/polaris'

export function Header({ isHealthy = true, activeShop = null }) {
  return (
    <Box paddingBlockEnd="400">
      <InlineStack align="space-between" blockAlign="center">
        <InlineStack gap="300" blockAlign="center">
          <Text variant="headingLg" as="h1">
            Shopify Commerce Readiness Agent
          </Text>
          <Badge tone={isHealthy ? 'success' : 'attention'}>
            {isHealthy ? 'Agent Online' : 'Connecting...'}
          </Badge>
        </InlineStack>
        {activeShop && (
          <InlineStack gap="200" blockAlign="center">
            <Text variant="bodySm" tone="subdued">
              Store:
            </Text>
            <Badge tone="info">{activeShop}</Badge>
          </InlineStack>
        )}
      </InlineStack>
    </Box>
  )
}

export default Header
