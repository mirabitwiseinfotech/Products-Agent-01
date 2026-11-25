import { Card, Box, Spinner, Text, BlockStack } from '@shopify/polaris'

export function LoadingState({ message = 'Loading catalog information...' }) {
  return (
    <Card>
      <Box padding="800">
        <BlockStack align="center" inlineAlign="center" gap="400">
          <Spinner accessibilityLabel="Loading" size="large" />
          <Text variant="bodyMd" as="p" tone="subdued">
            {message}
          </Text>
        </BlockStack>
      </Box>
    </Card>
  )
}

export default LoadingState
