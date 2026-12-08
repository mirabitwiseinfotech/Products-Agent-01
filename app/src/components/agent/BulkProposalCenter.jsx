import { Badge, BlockStack, Banner, Button, Card, InlineStack, Text } from '@shopify/polaris'
import { Check, X } from 'lucide-react'

export default function BulkProposalCenter({ total, openCount, waiting, busy, onApprove, onReject }) {
  if (!total) return null
  if (openCount === 0) {
    return (
      <Banner tone="success">
        <InlineStack gap="200" blockAlign="center" wrap>
          <Text as="span" fontWeight="semibold">{`${total} of ${total} eligible products processed`}</Text>
          <Badge tone="success">
            {waiting > 0 ? 'More products are waiting.' : 'All eligible products have been processed.'}
          </Badge>
        </InlineStack>
      </Banner>
    )
  }
  const batch = Math.min(openCount, 10)
  return (
    <Card>
      <InlineStack align="space-between" blockAlign="center" gap="300" wrap>
        <BlockStack gap="100">
          <Text variant="headingSm" as="h4">Bulk Proposal Review Center</Text>
          <Text variant="bodyXs" as="p" tone="subdued">
            {`${openCount} ${openCount === 1 ? 'proposal' : 'proposals'} eligible for Shopify update. No changes are applied until you explicitly approve.`}
          </Text>
        </BlockStack>
        <InlineStack gap="200">
          <Button variant="primary" tone="success" icon={<Check size={14} />} loading={busy} disabled={busy} onClick={onApprove}>
            {`Approve All Eligible (${batch})`}
          </Button>
          <Button tone="critical" icon={<X size={14} />} disabled={busy} onClick={onReject}>
            Reject All
          </Button>
        </InlineStack>
      </InlineStack>
    </Card>
  )
}
