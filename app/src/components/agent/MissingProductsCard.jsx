import { useEffect, useMemo, useState } from 'react'
import { Box, Card, InlineStack, BlockStack, Text, Badge, Button, Divider } from '@shopify/polaris'
import { FolderTree, ImageOff } from 'lucide-react'

export function MissingProductsCard({
  products: rawProducts = [],
  title = 'Products Requiring Attention',
  messageText = '',
  filterField = null,
  disabled = false,
  onImproveProduct,
  onSendMessage,
  onBulkReport,
}) {
  const [generatingKey, setGeneratingKey] = useState(null)

  const products = useMemo(() => {
    const realFields = new Set(['title', 'description', 'category', 'tags', 'images', 'seo', 'seo_title', 'seo_description'])
    return (rawProducts || []).reduce((acc, prod) => {
      if (!Array.isArray(prod && prod.issues)) {
        acc.push(prod)
        return acc
      }
      const issues = prod.issues.filter((i) => realFields.has(i.field))
      if (issues.length > 0) acc.push({ ...prod, issues })
      return acc
    }, [])
  }, [rawProducts])

  useEffect(() => {
    if (!disabled) {
      setGeneratingKey(null)
    }
  }, [disabled])

  if (!products || products.length === 0) return null

  // Show up to 6 products inline with quick actions
  const displayItems = products.slice(0, 6)
  const remainingCount = products.length - displayItems.length

  const lowerFilter = (filterField || '').toLowerCase()
  const lowerTitle = `${title || ''} ${messageText || ''}`.toLowerCase()
  const isAltTextList =
    lowerFilter === 'image_alt_text' ||
    lowerFilter === 'alt_text' ||
    lowerTitle.includes('alt text') ||
    lowerTitle.includes('alt-text')
  const activeFilter = isAltTextList
    ? 'alt_text'
    : lowerFilter === 'missing_description' || lowerTitle.includes('missing description') || lowerTitle.includes('empty description') || lowerTitle.includes('without description') || lowerTitle.includes('no description')
      ? 'missing_description'
      : lowerFilter === 'weak_description' || lowerTitle.includes('weak description') || lowerTitle.includes('poor description') || lowerTitle.includes('low-quality description')
        ? 'weak_description'
        : lowerFilter === 'image' || lowerFilter === 'images' || lowerTitle.includes('image') || lowerTitle.includes('photo')
          ? 'image'
          : lowerFilter === 'seo' || lowerTitle.includes('seo')
            ? 'seo'
            : lowerFilter === 'title' || lowerTitle.includes('title')
              ? 'title'
              : lowerFilter === 'tags' || lowerTitle.includes('tag')
                ? 'tags'
                : lowerFilter === 'description' || lowerTitle.includes('description')
                  ? 'description'
                  : 'all'

  // Dynamic bulk button label and prompt based on issue type and filtered product count
  let bulkActionLabel = `Improve all issues for ${products.length} products`
  let bulkActionPrompt = 'Improve all issues for all incomplete products'

  if (activeFilter === 'alt_text') {
    bulkActionLabel = `Add alt text for ${products.length} products`
    bulkActionPrompt = 'Improve missing alt text in my store.'
  } else if (activeFilter === 'missing_description') {
    bulkActionLabel = `Improve descriptions for ${products.length} products`
    bulkActionPrompt = `Improve descriptions for all ${products.length} products with missing descriptions.`
  } else if (activeFilter === 'weak_description') {
    bulkActionLabel = `Improve descriptions for ${products.length} products`
    bulkActionPrompt = `Improve descriptions for all ${products.length} products with weak descriptions.`
  } else if (activeFilter === 'description') {
    bulkActionLabel = `Improve descriptions for ${products.length} products`
    bulkActionPrompt = `Improve descriptions for all ${products.length} products with description issues.`
  } else if (activeFilter === 'seo') {
    bulkActionLabel = `Improve SEO for ${products.length} products`
    bulkActionPrompt = `Improve SEO for all ${products.length} products with SEO issues.`
  } else if (activeFilter === 'image') {
    bulkActionLabel = `Improve images for ${products.length} products`
    bulkActionPrompt = `Improve images for all ${products.length} products with missing images.`
  } else if (activeFilter === 'tags') {
    bulkActionLabel = `Improve tags for ${products.length} products`
    bulkActionPrompt = `Improve tags for all ${products.length} products with missing tags.`
  } else if (activeFilter === 'title') {
    bulkActionLabel = `Improve titles for ${products.length} products`
    bulkActionPrompt = `Improve titles for all ${products.length} products with title issues.`
  }

  const handleBulkClick = () => {
    if (onSendMessage && !disabled) {
      const productIds = products
        .map((p) => {
          const raw = p.numeric_product_id || p.numeric_id || p.product_id || p.id || ''
          return String(raw).split('/').pop().trim()
        })
        .filter(Boolean)
      const targetFieldsMap = {
        alt_text: ['alt_text'],
        missing_description: ['descriptionHtml'],
        weak_description: ['descriptionHtml'],
        description: ['descriptionHtml'],
        seo: ['seo'],
        image: ['media'],
        tags: ['tags'],
        title: ['title'],
      }
      const targetFields = targetFieldsMap[activeFilter]
      const options = {}
      if (productIds.length === 1) {
        options.scope = 'specific_product'
        options.product_ids = productIds
      } else if (productIds.length > 1) {
        options.scope = 'selected_products'
        options.product_ids = productIds
      }
      if (targetFields) {
        options.target_fields = targetFields
      }
      onSendMessage(bulkActionPrompt, Object.keys(options).length > 0 ? options : undefined)
    }
  }

  const handleBulkAllIssuesClick = () => {
    if (disabled) return
    const productIds = products
      .map((p) => p.product_id || p.id)
      .filter(Boolean)
    const cleanIds = Array.from(
      new Set(
        products
          .map((p) => {
            const raw = p.numeric_product_id || p.numeric_id || p.product_id || p.id || ''
            return String(raw).split('/').pop().trim()
          })
          .filter(Boolean)
      )
    )
    if (onBulkReport && productIds.length > 0) {
      onBulkReport(productIds)
    } else if (onSendMessage) {
      const options =
        cleanIds.length > 0
          ? { scope: 'selected_products', product_ids: cleanIds }
          : undefined
      onSendMessage('Improve all issues for all incomplete products', options)
    }
  }

  return (
    <Box paddingBlockStart="300" paddingBlockEnd="200">
      <Card>
        <BlockStack gap="400">
          {/* Header with Title, Count Badge, and Bulk Action Buttons */}
          <InlineStack align="space-between" blockAlign="center" wrap>
            <InlineStack gap="200" blockAlign="center">
              <Text variant="headingSm" as="h4">
                {title}
              </Text>
              <Badge tone="attention">{`${products.length} Products`}</Badge>
            </InlineStack>

            <InlineStack gap="200" wrap>
              {activeFilter !== 'all' ? (
                <>
                  <Button
                    variant="primary"
                    size="slim"
                    disabled={disabled}
                    onClick={handleBulkClick}
                  >
                    {bulkActionLabel}
                  </Button>
                  <Button
                    size="slim"
                    disabled={disabled}
                    onClick={handleBulkAllIssuesClick}
                  >
                    Improve all issues for all incomplete products
                  </Button>
                </>
              ) : (
                <Button
                  variant="primary"
                  size="slim"
                  disabled={disabled}
                  onClick={handleBulkAllIssuesClick}
                >
                  Improve all issues for all incomplete products
                </Button>
              )}
            </InlineStack>
          </InlineStack>

          <Divider />

          {/* List of Affected Products */}
          <BlockStack gap="300">
            {displayItems.map((prod, idx) => {
              const productTitle = prod.title || prod.product_title || `Product #${prod.product_id || idx + 1}`
              const score = prod.readiness_score !== undefined ? Math.round(prod.readiness_score) : null
              const rawId = prod.numeric_product_id || (prod.product_id ? String(prod.product_id).split('/').pop() : '')
              const issueFields = prod.issue_fields || []
              const issuesList = prod.issues || []

              const isMissingTitle = prod.has_title === false || prod.title_missing === true || prod.title_status === 'missing' || issuesList.some(i => i.field === 'title' && String(i.issue || '').toLowerCase().includes('missing'))
              const isWeakTitle = prod.title_status === 'weak' || issuesList.some(i => i.field === 'title' && (String(i.issue || '').toLowerCase().includes('weak') || String(i.issue || '').toLowerCase().includes('unclear') || String(i.issue || '').toLowerCase().includes('generic')))
              const isMissingDesc = prod.has_description === false || prod.description_missing === true || prod.description_status === 'missing' || issuesList.some(i => i.field === 'description' && String(i.issue || '').toLowerCase().includes('missing'))
              const isWeakDesc = prod.description_status === 'weak' || issuesList.some(i => i.field === 'description' && (String(i.issue || '').toLowerCase().includes('weak') || String(i.issue || '').toLowerCase().includes('brief') || String(i.issue || '').toLowerCase().includes('meaningless') || String(i.issue || '').toLowerCase().includes('gibberish')))
              const missingImg = prod.has_images === false || prod.images_missing === true || prod.images_count === 0 || issuesList.some(i => i.field === 'images' && String(i.issue || '').toLowerCase().includes('no images'))
              const isMissingTags = (prod.tags && prod.tags.length === 0) || issuesList.some(i => i.field === 'tags')
              const hasSeoIssue = issuesList.some(i => ['seo', 'seo_title', 'seo_description'].includes(i.field)) || issueFields.some(f => ['seo', 'seo_title', 'seo_description'].includes(f))

              const issueExpl = issuesList.map(i => i.issue).filter(Boolean).join(' · ') || prod.recommended_action || ''

              return (
                <Box
                  key={prod.product_id || idx}
                  padding="300"
                  background="bg-surface-secondary"
                  borderRadius="200"
                  borderWidth="025"
                  borderColor="border"
                >
                  <BlockStack gap="200">
                    <InlineStack align="space-between" blockAlign="center">
                      <InlineStack gap="200" blockAlign="center">
                        <Text variant="bodySm" fontWeight="semibold" truncate>
                          {productTitle}
                        </Text>
                        {rawId && (
                          <Text variant="bodyXs" tone="subdued">
                            #{rawId}
                          </Text>
                        )}
                      </InlineStack>
                      {score !== null && (
                        <Text variant="bodyXs" tone="subdued">
                          Score: {score}%
                        </Text>
                      )}
                    </InlineStack>

                    <InlineStack gap="150" wrap>
                      {hasSeoIssue && <Badge tone="attention">SEO issue</Badge>}
                      {isMissingTitle && <Badge tone="critical">Missing title</Badge>}
                      {isWeakTitle && <Badge tone="warning">Unclear title</Badge>}
                      {isMissingDesc && <Badge tone="critical">No description</Badge>}
                      {isWeakDesc && <Badge tone="warning">Weak description</Badge>}
                      {missingImg && <Badge tone="warning">Missing images</Badge>}
                      {isMissingTags && <Badge tone="info">No tags</Badge>}
                    </InlineStack>

                    {issueExpl && (
                      <Text variant="bodyXs" tone="subdued">
                        {issueExpl}
                      </Text>
                    )}

                    {onImproveProduct && activeFilter !== 'alt_text' && (
                      <InlineStack gap="150" wrap blockAlign="center">
                        <Button
                          size="micro"
                          variant="primary"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'improve_all_issues')}
                        >
                          Improve All Issues
                        </Button>
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'inspect_issues')}
                        >
                          All Issues
                        </Button>
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'description')}
                        >
                          Description
                        </Button>
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'seo')}
                        >
                          SEO
                        </Button>
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'image')}
                        >
                          {missingImg ? 'Image Prompt' : 'Image'}
                        </Button>
                        {(
                          <Button
                            size="micro"
                            variant="primary"
                            loading={generatingKey === String(prod.product_id || rawId || idx)}
                            disabled={disabled || generatingKey === String(prod.product_id || rawId || idx)}
                            onClick={() => {
                              const itemKey = String(prod.product_id || rawId || idx)
                              if (disabled || generatingKey === itemKey) return
                              setGeneratingKey(itemKey)
                              onImproveProduct(prod, 'generate_image')
                            }}
                          >
                            {generatingKey === String(prod.product_id || rawId || idx)
                              ? 'Generating...'
                              : 'Generate Image'}
                          </Button>
                        )}
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'title')}
                        >
                          Title
                        </Button>
                        <Button
                          size="micro"
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'tags')}
                        >
                          Tags
                        </Button>
                        <Button
                          size="micro"
                          icon={<FolderTree size={12} />}
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'missing_category')}
                        >
                          Category
                        </Button>
                        <Button
                          size="micro"
                          icon={<ImageOff size={12} />}
                          disabled={disabled}
                          onClick={() => onImproveProduct(prod, 'missing_alt_text')}
                        >
                          Alt Text
                        </Button>
                      </InlineStack>
                    )}
                  </BlockStack>
                </Box>
              )
            })}
          </BlockStack>

          {remainingCount > 0 && (
            <Text variant="bodyXs" tone="subdued">
              +{remainingCount} more products in catalog audit.
            </Text>
          )}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default MissingProductsCard
