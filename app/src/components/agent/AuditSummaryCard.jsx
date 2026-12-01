import {
  Badge,
  BlockStack,
  Box,
  Button,
  Card,
  InlineGrid,
  InlineStack,
  ProgressBar,
  Text,
} from '@shopify/polaris'
import { ArrowRight } from 'lucide-react'

export function AuditSummaryCard({ summary, onActionClick }) {
  if (!summary) return null

  const total = summary.total_scanned ?? summary.total_products ?? 0
  const score = Math.round(summary.average_readiness_score ?? summary.readiness_score ?? 0)
  const ready = summary.ready_products_count ?? summary.ready_products ?? summary.complete_products ?? 0
  const attention = summary.needing_attention_count ?? summary.products_with_issues ?? (total - ready)

  const descIssues = summary.description_issues_count ?? summary.products_with_description_issues ?? 0
  const missingDesc = summary.missing_description_count ?? 0
  const imgIssues = summary.image_issues_count ?? summary.products_with_image_issues ?? 0
  const missingImg = summary.missing_images_count ?? 0
  const missingTags = summary.missing_tags_count ?? 0
  const missingSeo = summary.missing_seo_count ?? 0

  return (
    <Box paddingBlockStart="300" paddingBlockEnd="200">
      <Card>
        <BlockStack gap="400">
          <InlineStack align="space-between" blockAlign="center">
            <InlineStack gap="200" blockAlign="center">
              <Text variant="headingMd" as="h3">
                Catalog Readiness Audit
              </Text>
              <Badge tone={score >= 70 ? 'success' : score >= 40 ? 'attention' : 'critical'}>
                {score}% Ready
              </Badge>
            </InlineStack>
            <Text variant="bodySm" tone="subdued">
              {total} products audited
            </Text>
          </InlineStack>

          <ProgressBar progress={score} size="small" tone={score >= 70 ? 'success' : 'highlight'} />

          {/* Quick Metrics */}
          <Box background="bg-surface-secondary" padding="300" borderRadius="200">
            <InlineGrid columns={{ xs: 2, sm: 4 }} gap="300">
              <BlockStack gap="050">
                <Text variant="bodyXs" as="span" tone="subdued">Ready Products</Text>
                <Text variant="headingSm" as="span" tone="success">{ready}</Text>
              </BlockStack>
              <BlockStack gap="050">
                <Text variant="bodyXs" as="span" tone="subdued">Needs Attention</Text>
                <Text variant="headingSm" as="span" tone={attention > 0 ? 'critical' : 'subdued'}>{attention}</Text>
              </BlockStack>
              <BlockStack gap="050">
                <Text variant="bodyXs" as="span" tone="subdued">Description Issues</Text>
                <Text variant="headingSm" as="span" tone={descIssues > 0 ? 'critical' : 'subdued'}>
                  {descIssues}
                </Text>
                {missingDesc > 0 && (
                  <Text variant="bodyXs" as="span" tone="critical">({missingDesc} empty)</Text>
                )}
              </BlockStack>
              <BlockStack gap="050">
                <Text variant="bodyXs" as="span" tone="subdued">Image Issues</Text>
                <Text variant="headingSm" as="span" tone={imgIssues > 0 ? 'caution' : 'subdued'}>
                  {imgIssues}
                </Text>
                {missingImg > 0 && (
                  <Text variant="bodyXs" as="span" tone="critical">({missingImg} no images)</Text>
                )}
              </BlockStack>
            </InlineGrid>
          </Box>

          {/* Issue breakdown chips */}
          <InlineStack gap="200" wrap>
            {descIssues > 0 && (
              <Badge tone="critical">
                {descIssues} Description {descIssues === 1 ? 'Issue' : 'Issues'}
                {missingDesc > 0 ? ` (${missingDesc} empty)` : ''}
              </Badge>
            )}
            {imgIssues > 0 && (
              <Badge tone="attention">
                {imgIssues} Image {imgIssues === 1 ? 'Issue' : 'Issues'}
                {missingImg > 0 ? ` (${missingImg} no image)` : ''}
              </Badge>
            )}
            {missingTags > 0 && (
              <Badge tone="info">{missingTags} Missing Tags</Badge>
            )}
            {missingSeo > 0 && (
              <Badge tone="info">{missingSeo} Missing SEO</Badge>
            )}
          </InlineStack>

          {/* Interactive Agent shortcuts */}
          {onActionClick && (
            <InlineStack gap="200" wrap>
              {missingDesc > 0 && (
                <Button
                  size="micro"
                  onClick={() => onActionClick('Find products with missing descriptions.')}
                >
                  Show Missing Descriptions ({missingDesc})
                </Button>
              )}
              {descIssues > 0 && (
                <Button
                  size="micro"
                  onClick={() => onActionClick('Find products with description issues.')}
                >
                  Show Description Issues ({descIssues})
                </Button>
              )}
              {missingImg > 0 && (
                <Button
                  size="micro"
                  onClick={() => onActionClick('Find products with missing images.')}
                >
                  Show Missing Images ({missingImg})
                </Button>
              )}
              <Button
                size="micro"
                variant="plain"
                icon={<ArrowRight size={14} />}
                onClick={() => onActionClick('Improve all issues for all incomplete products')}
              >
                Improve Incomplete Products
              </Button>
            </InlineStack>
          )}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default AuditSummaryCard
