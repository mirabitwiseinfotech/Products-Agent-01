import { useState } from 'react'
import {
  Card,
  Box,
  Text,
  InlineStack,
  BlockStack,
  Button,
  Badge,
  Banner,
  Divider,
  Thumbnail,
  Spinner,
  SkeletonBodyText,
  List,
} from '@shopify/polaris'

export function ImageProposalCard({
  proposal,
  taskId,
  onSendMessage,
}) {
  const [copied, setCopied] = useState(false)

  if (!proposal) return null

  const productTitle = proposal.product_title || 'Product'
  const productId = proposal.product_id || ''
  const cleanPid = productId ? productId.split('/').pop() : ''
  const currentMedia = proposal.current_values?.media || {}
  const beforeAndAfter = proposal.before_and_after?.media || {}

  // Resolve genuine Shopify image only (never static / sample images)
  const beforeUrl =
    beforeAndAfter.before?.url ||
    currentMedia.featured_image ||
    (currentMedia.urls && currentMedia.urls[0]) ||
    (proposal.current_image_urls && proposal.current_image_urls[0]) ||
    ''
  const hasRealImage = Boolean(beforeUrl && beforeUrl.trim())

  const isMissing = currentMedia.is_missing || !hasRealImage
  const imageStatus = isMissing
    ? 'Missing Image'
    : (proposal.image_status === 'weak' || proposal.image_analysis?.is_weak ? 'Image Needs Improvement' : 'Image Present')

  const imagePrompt =
    proposal.generation_prompt ||
    proposal.prompt ||
    beforeAndAfter.after?.prompt ||
    beforeAndAfter.prompt ||
    ''

  const isFallback = Boolean(proposal.is_fallback)
  const promptStatus = proposal.prompt_status || (isFallback ? 'Fallback Prompt Generated' : 'Prompt Generated')
  const analysis = proposal.image_analysis || {}

  // Determine admin URL
  const adminUrl =
    proposal.shopify_admin_url ||
    (proposal.store && cleanPid ? `https://${proposal.store}/admin/products/${cleanPid}` : null)

  const handleCopyPrompt = async () => {
    if (!imagePrompt) return
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(imagePrompt)
      } else {
        const textArea = document.createElement('textarea')
        textArea.value = imagePrompt
        document.body.appendChild(textArea)
        textArea.select()
        document.execCommand('copy')
        document.body.removeChild(textArea)
      }
      setCopied(true)
      setTimeout(() => setCopied(false), 2500)
    } catch (err) {
      console.error('Failed to copy image prompt:', err)
    }
  }

  const handleGenerateAnother = () => {
    if (onSendMessage) {
      onSendMessage(`Generate another prompt for ${productTitle}`)
    }
  }

  const handleRetry = () => {
    if (onSendMessage) {
      onSendMessage(`Improve image for ${productTitle}`)
    }
  }

  // State 1: Loading
  const isLoading = Boolean(proposal.status === 'loading' || proposal.loading || proposal._isLoading)
  if (isLoading) {
    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="400">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">AI Image Prompt</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
              </InlineStack>
              <Badge tone="attention">Generating Prompt</Badge>
            </InlineStack>

            <Box background="bg-surface-secondary" padding="400" borderRadius="200" borderWidth="025" borderColor="border">
              <BlockStack gap="300" inlineAlign="center">
                <InlineStack gap="200" blockAlign="center" align="center">
                  <Spinner size="small" />
                  <Text variant="bodyMd" tone="subdued">Generating commercial image prompt...</Text>
                </InlineStack>
                <SkeletonBodyText lines={3} />
              </BlockStack>
            </Box>
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // State 2: Failure
  const isFailed = Boolean(
    proposal.status === 'failed' ||
    proposal.approval_status === 'failed' ||
    proposal.status === 'error' ||
    proposal.error ||
    proposal.error_message
  )
  if (isFailed) {
    const errorMsg =
      proposal.error ||
      proposal.error_message ||
      'An error occurred while generating the image prompt for this product.'

    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="400">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">AI Image Prompt</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
              </InlineStack>
              <Badge tone="critical">Generation Failed</Badge>
            </InlineStack>

            <Banner tone="critical" title="Prompt generation failed">
              <BlockStack gap="200">
                <Text as="p" variant="bodySm">
                  {errorMsg}
                </Text>
                {onSendMessage && (
                  <InlineStack>
                    <Button onClick={handleRetry}>
                      Retry Prompt Generation
                    </Button>
                  </InlineStack>
                )}
              </BlockStack>
            </Banner>

            {adminUrl && (
              <InlineStack>
                <Button url={adminUrl} target="_blank">
                  View Product in Shopify ↗
                </Button>
              </InlineStack>
            )}
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // State 3: Missing Prompt (completed but prompt string is empty)
  if (!imagePrompt || !imagePrompt.trim()) {
    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="400">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">AI Image Prompt</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
              </InlineStack>
              <Badge tone="attention">Missing Prompt</Badge>
            </InlineStack>

            <Banner tone="warning" title="No Image Prompt Returned">
              <BlockStack gap="200">
                <Text as="p" variant="bodySm">
                  No commercial image prompt was returned for this product. You can request prompt generation again.
                </Text>
                {onSendMessage && (
                  <InlineStack>
                    <Button onClick={handleRetry}>
                      Generate Prompt
                    </Button>
                  </InlineStack>
                )}
              </BlockStack>
            </Banner>

            {adminUrl && (
              <InlineStack>
                <Button url={adminUrl} target="_blank">
                  View Product in Shopify ↗
                </Button>
              </InlineStack>
            )}
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // State 4: Success
  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="400">
          {/* Card Header */}
          <InlineStack align="space-between" blockAlign="center" wrap>
            <BlockStack gap="100">
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">AI Image Prompt</Badge>
                {cleanPid && (
                  <Badge tone="subdued">#{cleanPid}</Badge>
                )}
                <Badge tone={isMissing ? 'critical' : 'attention'}>
                  {imageStatus}
                </Badge>
              </InlineStack>
              <Text variant="bodyXs" tone="subdued">
                AI-crafted commercial e-commerce product photography prompt
              </Text>
            </BlockStack>

            <Badge tone={isFallback ? 'attention' : 'success'}>
              ✓ {promptStatus}
            </Badge>
          </InlineStack>

          {/* Media Issues Banner if present */}
          {analysis.issues && analysis.issues.length > 0 && (
            <Banner tone={isMissing ? 'warning' : 'info'}>
              <BlockStack gap="100">
                <Text variant="bodySm" fontWeight="semibold">
                  {isMissing ? '⚠️ Missing Product Photography' : '🔍 Catalog Media Review:'}
                </Text>
                <List type="bullet">
                  {analysis.issues.map((iss, i) => (
                    <List.Item key={i}>{iss}</List.Item>
                  ))}
                </List>
              </BlockStack>
            </Banner>
          )}

          {/* BEFORE Section: Actual Shopify Image or Missing Product Image */}
          {hasRealImage ? (
            <Box background="bg-surface-secondary" padding="300" borderRadius="200" borderWidth="025" borderColor="border">
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center">
                  <Text variant="headingSm" as="h4">
                    CURRENT SHOPIFY MEDIA
                  </Text>
                  <Badge tone="subdued">Live Catalog Image</Badge>
                </InlineStack>
                <InlineStack align="center">
                  <Thumbnail
                    source={beforeUrl}
                    alt={productTitle}
                    size="large"
                  />
                </InlineStack>
              </BlockStack>
            </Box>
          ) : (
            <Banner tone="warning">
              <BlockStack gap="100">
                <Text variant="bodyMd" fontWeight="semibold">
                  📷 Missing Product Image
                </Text>
                <Text variant="bodySm" tone="subdued">
                  This product currently has zero images in your Shopify catalog.
                  Use the tailored prompt below to create commercial product photography.
                </Text>
              </BlockStack>
            </Banner>
          )}

          {/* AI IMAGE PROMPT Section */}
          <Box background="bg-surface-secondary" padding="300" borderRadius="200" borderWidth="025" borderColor="border">
            <BlockStack gap="200">
              <InlineStack align="space-between" blockAlign="center" wrap>
                <Text variant="headingSm" as="h4">
                  AI-GENERATED E-COMMERCE IMAGE PROMPT
                </Text>
                <Badge tone={isFallback ? 'attention' : 'success'}>{promptStatus}</Badge>
              </InlineStack>

              <Box background="bg-surface" padding="300" borderRadius="200" borderWidth="025" borderColor="border">
                <Text as="p" variant="bodySm" breakWord>
                  {imagePrompt}
                </Text>
              </Box>

              {proposal.negative_prompt && (
                <Box background="bg-surface" padding="200" borderRadius="200" borderWidth="025" borderColor="border">
                  <BlockStack gap="050">
                    <Text variant="bodyXs" fontWeight="semibold" tone="subdued">
                      Negative Prompt:
                    </Text>
                    <Text variant="bodyXs" tone="subdued" breakWord>
                      {proposal.negative_prompt}
                    </Text>
                  </BlockStack>
                </Box>
              )}

              {proposal.alt_text && (
                <Box background="bg-surface" padding="200" borderRadius="200" borderWidth="025" borderColor="border">
                  <BlockStack gap="050">
                    <Text variant="bodyXs" fontWeight="semibold" tone="subdued">
                      Recommended Alt Text:
                    </Text>
                    <Text variant="bodyXs" tone="subdued" breakWord>
                      {proposal.alt_text}
                    </Text>
                  </BlockStack>
                </Box>
              )}
            </BlockStack>
          </Box>

          {/* Actions */}
          <Divider />
          <BlockStack gap="200">
            <InlineStack align="space-between" blockAlign="center" wrap gap="200">
              <InlineStack gap="200" wrap>
                <Button
                  variant="primary"
                  tone={copied ? 'success' : undefined}
                  onClick={handleCopyPrompt}
                  disabled={!imagePrompt}
                >
                  {copied ? '✓ Prompt Copied to Clipboard!' : 'Copy Image Prompt'}
                </Button>

                <Button onClick={handleGenerateAnother}>
                  Generate Another Prompt
                </Button>

                {adminUrl && (
                  <Button
                    url={adminUrl}
                    target="_blank"
                  >
                    View Product in Shopify ↗
                  </Button>
                )}
              </InlineStack>
            </InlineStack>

            <Text variant="bodyXs" tone="subdued">
              💡 <Text as="span" fontWeight="bold">Next steps:</Text> Copy this prompt and paste it into Midjourney, DALL-E, Imagen, or Flux.
              Once generated, upload your photography directly to your Shopify product listing. No automatic changes are made to your Shopify store.
            </Text>
          </BlockStack>
        </BlockStack>
      </Card>
    </Box>
  )
}

export default ImageProposalCard
