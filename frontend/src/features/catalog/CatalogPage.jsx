import { useState } from 'react'
import {
  Card,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  Box,
  Tag,
  TextField,
  EmptyState,
} from '@shopify/polaris'

export function CatalogPage({
  auditResults = [],
  onImproveProduct,
  onRunAudit,
  loading = false,
}) {
  const [filter, setFilter] = useState('all') // 'all' | 'needs_work' | 'ready'
  const [search, setSearch] = useState('')

  const isProductReady = (product) => {
    if (product.is_ready !== undefined) return Boolean(product.is_ready)
    if (product.issues && Array.isArray(product.issues)) return product.issues.length === 0
    if (product.issue_count !== undefined) return product.issue_count === 0
    if (product.readiness_score !== undefined) return product.readiness_score === 100
    return false
  }

  const readyCount = (auditResults || []).filter(isProductReady).length
  const needsWorkCount = (auditResults || []).length - readyCount

  const filteredProducts = (auditResults || []).filter((product) => {
    const title = (product.title || '').toLowerCase()
    const matchesSearch = !search || title.includes(search.toLowerCase())

    const ready = isProductReady(product)
    if (filter === 'ready') return matchesSearch && ready
    if (filter === 'needs_work') return matchesSearch && !ready
    return matchesSearch
  })

  return (
    <BlockStack gap="400">
      <Card>
        <InlineStack align="space-between" blockAlign="center">
          <BlockStack gap="100">
            <Text variant="headingMd" as="h2">
              Shopify Product Catalog Readiness
            </Text>
            <Text variant="bodySm" tone="subdued">
              Audit readiness status, missing information, and AI suggestions for each product.
            </Text>
          </BlockStack>
          <Button variant="primary" onClick={onRunAudit} loading={loading}>
            Refresh Catalog Audit
          </Button>
        </InlineStack>
      </Card>

      {/* Filter and Search Toolbar */}
      <Card>
        <InlineStack align="space-between" blockAlign="center" gap="400" wrap>
          <InlineStack gap="200">
            <Button
              variant={filter === 'all' ? 'primary' : 'secondary'}
              onClick={() => setFilter('all')}
              size="slim"
            >
              All ({auditResults.length})
            </Button>
            <Button
              variant={filter === 'needs_work' ? 'primary' : 'secondary'}
              onClick={() => setFilter('needs_work')}
              size="slim"
            >
              Needs Work ({needsWorkCount})
            </Button>
            <Button
              variant={filter === 'ready' ? 'primary' : 'secondary'}
              onClick={() => setFilter('ready')}
              size="slim"
            >
              Commerce Ready ({readyCount})
            </Button>
          </InlineStack>
          <div style={{ minWidth: '240px' }}>
            <TextField
              label="Search products"
              labelHidden
              placeholder="Search by title..."
              value={search}
              onChange={setSearch}
              autoComplete="off"
              clearButton
              onClearButtonClick={() => setSearch('')}
            />
          </div>
        </InlineStack>
      </Card>

      {/* Products List */}
      {filteredProducts.length === 0 ? (
        <Card>
          <EmptyState
            heading={auditResults.length === 0 ? 'No Catalog Data Loaded' : 'No Matching Products'}
            action={
              auditResults.length === 0
                ? { content: 'Run Catalog Audit', onAction: onRunAudit }
                : undefined
            }
            image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
          >
            <p>
              {auditResults.length === 0
                ? 'Click "Run Catalog Audit" to scan your live Shopify store products.'
                : 'No products match the selected filter or search query.'}
            </p>
          </EmptyState>
        </Card>
      ) : (
        <BlockStack gap="300">
          {filteredProducts.map((product) => {
            const score = product.readiness_score ?? (product.issues?.length === 0 ? 100 : 50)
            const scoreTone = score >= 80 ? 'success' : score >= 50 ? 'attention' : 'critical'
            const issues = product.issues || []

            return (
              <Card key={product.id || product.product_id || product.title}>
                <BlockStack gap="300">
                  <InlineStack align="space-between" blockAlign="center">
                    <BlockStack gap="100">
                      <Text variant="headingSm" as="h3">
                        {product.title}
                      </Text>
                      {product.productType && (
                        <Text variant="bodyXs" tone="subdued">
                          Type: {product.productType}
                        </Text>
                      )}
                    </BlockStack>
                    <InlineStack gap="200" blockAlign="center" wrap>
                      <Badge tone={scoreTone}>{score}% Ready</Badge>
                      <Button
                        size="micro"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'all')}
                      >
                        Improve All
                      </Button>
                      <Button
                        size="micro"
                        variant="plain"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'description')}
                      >
                        Description
                      </Button>
                      <Button
                        size="micro"
                        variant="plain"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'seo')}
                      >
                        SEO
                      </Button>
                      <Button
                        size="micro"
                        variant="plain"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'image')}
                      >
                        Image
                      </Button>
                      <Button
                        size="micro"
                        variant="plain"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'title')}
                      >
                        Title
                      </Button>
                      <Button
                        size="micro"
                        variant="plain"
                        onClick={() => onImproveProduct && onImproveProduct(product, 'tags')}
                      >
                        Tags
                      </Button>
                    </InlineStack>
                  </InlineStack>

                  {issues.length > 0 ? (
                    <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                      <BlockStack gap="200">
                        <Text variant="bodyXs" tone="subdued">
                          Missing or incomplete information:
                        </Text>
                        <InlineStack gap="200" wrap>
                          {issues.map((issue, idx) => (
                            <Tag key={idx}>
                              {typeof issue === 'string'
                                ? issue
                                : `${issue.field || 'Issue'}: ${issue.issue || issue.description || ''}`}
                            </Tag>
                          ))}
                        </InlineStack>
                      </BlockStack>
                    </Box>
                  ) : (
                    <Text variant="bodySm" tone="success">
                      ✓ All core fields (description, images, SEO, tags) are complete.
                    </Text>
                  )}
                </BlockStack>
              </Card>
            )
          })}
        </BlockStack>
      )}
    </BlockStack>
  )
}

export default CatalogPage
