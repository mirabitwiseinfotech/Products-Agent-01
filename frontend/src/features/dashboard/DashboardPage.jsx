import {
  Card,
  Layout,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  ProgressBar,
  Banner,
} from '@shopify/polaris'

export function DashboardPage({
  auditData = null,
  onRunAudit,
  loading = false,
  onNavigateTab,
}) {
  const summary = auditData?.audit_summary || auditData || {}
  const totalProducts = summary.total_count ?? summary.total_products ?? 0
  const readyProducts = summary.ready_count ?? summary.ready_products ?? 0
  const needsWork = summary.needs_work_count ?? summary.needs_work ?? summary.products_with_issues ?? Math.max(0, totalProducts - readyProducts)
  const missingDescriptions = summary.missing_descriptions ?? summary.products_with_description_issues ?? summary.missing_description_count ?? 0
  const missingImages = summary.missing_images ?? summary.products_with_image_issues ?? summary.missing_images_count ?? 0
  const missingSeo = summary.missing_seo ?? summary.missing_seo_titles ?? summary.missing_seo_count ?? 0
  const avgScore = Math.round(summary.average_score ?? summary.readiness_score ?? (totalProducts > 0 ? (readyProducts / totalProducts) * 100 : 0))

  const scoreTone = avgScore >= 80 ? 'success' : avgScore >= 50 ? 'attention' : 'critical'

  return (
    <BlockStack gap="500">
      <Card>
        <InlineStack align="space-between" blockAlign="center">
          <BlockStack gap="100">
            <Text variant="headingMd" as="h2">
              Catalog Health & Readiness Overview
            </Text>
            <Text variant="bodySm" tone="subdued">
              Live audit data retrieved directly from your Shopify store.
            </Text>
          </BlockStack>
          <Button
            variant="primary"
            onClick={onRunAudit}
            loading={loading}
            disabled={loading}
          >
            Run Full Catalog Audit
          </Button>
        </InlineStack>
      </Card>

      {!auditData && !loading && (
        <Banner tone="info">
          <p>
            No audit has been run in this session yet. Click <strong>Run Full Catalog Audit</strong> or ask the AI Agent to inspect your live Shopify catalog.
          </p>
        </Banner>
      )}

      <Layout>
        {/* Readiness Score Card */}
        <Layout.Section variant="oneThird">
          <Card>
            <BlockStack gap="400">
              <Text variant="headingSm" as="h3">
                Overall Catalog Readiness
              </Text>
              <InlineStack align="space-between" blockAlign="center">
                <Text variant="heading2xl" as="p">
                  {avgScore}%
                </Text>
                <Badge tone={scoreTone}>{scoreTone === 'success' ? 'Good' : scoreTone === 'attention' ? 'Needs Attention' : 'Critical'}</Badge>
              </InlineStack>
              <ProgressBar progress={avgScore} tone={scoreTone} size="small" />
              <Text variant="bodyXs" tone="subdued">
                Based on Shopify completeness criteria (descriptions, media, SEO, tags).
              </Text>
            </BlockStack>
          </Card>
        </Layout.Section>

        {/* Product Readiness Counts */}
        <Layout.Section variant="oneThird">
          <Card>
            <BlockStack gap="300">
              <Text variant="headingSm" as="h3">
                Product Breakdown
              </Text>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Total Products:</Text>
                <Text variant="headingSm">{totalProducts}</Text>
              </InlineStack>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Ready for Commerce:</Text>
                <Badge tone="success">{readyProducts}</Badge>
              </InlineStack>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Needs Improvement:</Text>
                <Badge tone={needsWork > 0 ? 'attention' : 'subdued'}>{needsWork}</Badge>
              </InlineStack>
            </BlockStack>
          </Card>
        </Layout.Section>

        {/* Missing Elements Summary */}
        <Layout.Section variant="oneThird">
          <Card>
            <BlockStack gap="300">
              <Text variant="headingSm" as="h3">
                Identified Missing Fields
              </Text>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Missing Descriptions:</Text>
                <Badge tone={missingDescriptions > 0 ? 'warning' : 'subdued'}>{missingDescriptions}</Badge>
              </InlineStack>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Missing Images:</Text>
                <Badge tone={missingImages > 0 ? 'warning' : 'subdued'}>{missingImages}</Badge>
              </InlineStack>
              <InlineStack align="space-between">
                <Text variant="bodyMd">Missing SEO Details:</Text>
                <Badge tone={missingSeo > 0 ? 'warning' : 'subdued'}>{missingSeo}</Badge>
              </InlineStack>
            </BlockStack>
          </Card>
        </Layout.Section>
      </Layout>

      {/* Quick Action Navigation */}
      <Card>
        <BlockStack gap="300">
          <Text variant="headingSm" as="h3">
            Quick Actions
          </Text>
          <InlineStack gap="300" wrap>
            <Button onClick={() => onNavigateTab && onNavigateTab('chat')}>
              Ask AI Agent in Chat
            </Button>
            <Button onClick={() => onNavigateTab && onNavigateTab('catalog')}>
              Inspect Product Catalog
            </Button>
            <Button onClick={() => onNavigateTab && onNavigateTab('proposals')}>
              Review Pending Proposals
            </Button>
            <Button onClick={() => onNavigateTab && onNavigateTab('guidelines')}>
              Manage Business Rules
            </Button>
            <Button onClick={() => onNavigateTab && onNavigateTab('memory')}>
              Store Preferences & Memory
            </Button>
          </InlineStack>
        </BlockStack>
      </Card>
    </BlockStack>
  )
}

export default DashboardPage
