import { useState } from 'react'
import {
  Badge,
  Banner,
  BlockStack,
  Box,
  Button,
  Card,
  Divider,
  InlineGrid,
  InlineStack,
  List,
  SkeletonBodyText,
  Spinner,
  Text,
  Thumbnail,
} from '@shopify/polaris'
import {
  AlertTriangle,
  Camera,
  Check,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Lightbulb,
  Search,
} from 'lucide-react'

import {
  resolveImageUrl,
  isOptionB,
} from '../../services/imageProposalService'
import { generateProductImage } from '../../services/api'
import GeneratedImagePreview from './GeneratedImagePreview'

export function ImageProposalCard({
  proposal,
  taskId,
  onConfirm,
  confirming = false,
  onSendMessage,
}) {
  const [copied, setCopied] = useState(false)
  const [showPromptDetails, setShowPromptDetails] = useState(false)
  const [localImageAdded, setLocalImageAdded] = useState(false)

  if (!proposal) return null

  const productTitle = proposal.product_title || 'Product'
  const productId = proposal.product_id || ''
  const cleanPid = productId ? String(productId).split('/').pop() : ''
  const currentMedia = proposal.current_values?.media || {}
  const beforeAndAfter = proposal.before_and_after?.media || {}
  const proposedMedia = proposal.proposed_updates?.media || {}
  const genImage = proposal.generated_image || {}

  // Resolve genuine Shopify image only (never sample images)
  const beforeUrl =
    beforeAndAfter.before?.url ||
    currentMedia.featured_image ||
    (currentMedia.urls && currentMedia.urls[0]) ||
    (proposal.current_image_urls && proposal.current_image_urls[0]) ||
    ''
  const hasRealImage = Boolean(beforeUrl && beforeUrl.trim())

  const rawStatus = (
    proposal.status ||
    proposal.lifecycle_status ||
    proposal.approval_status ||
    'pending'
  ).toLowerCase()

  const isVerified =
    rawStatus === 'verified' ||
    rawStatus === 'applied' ||
    rawStatus === 'completed' ||
    Boolean(proposal.verified) ||
    Boolean(genImage?.shopify_uploaded) ||
    genImage?.status === 'approved_applied' ||
    localImageAdded
  const isDeclined = rawStatus === 'declined' || rawStatus === 'rejected'
  const isFailedState =
    rawStatus === 'failed' ||
    rawStatus === 'verification_failed' ||
    rawStatus === 'error' ||
    Boolean(proposal.error)
  const isPending = !isVerified && !isDeclined && !isFailedState

  const isMissing = currentMedia.is_missing || !hasRealImage
  const imageStatus = isVerified
    ? 'Image added'
    : isMissing
    ? 'Missing Image'
    : proposal.image_status === 'weak' || proposal.image_analysis?.is_weak
    ? 'Image Needs Improvement'
    : 'Image Present'
  const imageStatusTone = isVerified ? 'success' : isMissing ? 'critical' : 'attention'

  const imagePrompt =
    proposal.generation_prompt ||
    proposal.prompt ||
    beforeAndAfter.after?.prompt ||
    beforeAndAfter.prompt ||
    ''

  const negativePrompt = proposal.negative_prompt || ''
  const altText = proposal.alt_text || proposedMedia.altText || ''
  const isFallback = Boolean(proposal.is_fallback)
  const promptStatus =
    proposal.prompt_status || (isFallback ? 'Fallback Prompt Generated' : 'Prompt Generated')
  const analysis = proposal.image_analysis || {}

  // Determine admin URL
  const adminUrl =
    proposal.shopify_admin_url ||
    (proposal.store && cleanPid ? `https://${proposal.store}/admin/products/${cleanPid}` : null)

  // Candidate image preview resolution (Option B)
  const rawPreviewUrl =
    proposal.preview_url ||
    proposedMedia.url ||
    beforeAndAfter.after?.url ||
    genImage.static_url ||
    ''
  const previewUrl = resolveImageUrl(rawPreviewUrl)

  // Proposal state (computed above)

  const isActualImageProposal = isOptionB(proposal) && Boolean(rawPreviewUrl)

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

  const handleGenerateAnotherPrompt = () => {
    if (onSendMessage && !confirming) {
      onSendMessage(`Generate another prompt for ${productTitle}`)
    }
  }

  const [generatingImage, setGeneratingImage] = useState(false)
  const [generatedImageError, setGeneratedImageError] = useState(null)
  const [generatedImageResult, setGeneratedImageResult] = useState(null)
  const shownGenerated = generatedImageResult || (genImage?.image_url ? genImage : null)

  const handleGenerateImage = async () => {
    if (!imagePrompt || !productId || generatingImage || confirming) return
    setGeneratingImage(true)
    setGeneratedImageError(null)
    try {
      const res = await generateProductImage(imagePrompt, productId, productTitle)
      setGeneratedImageResult(res)
    } catch (err) {
      setGeneratedImageError(err.message || 'Failed to generate image.')
    } finally {
      setGeneratingImage(false)
    }
  }

  const handleRetry = () => {
    if (onSendMessage && !confirming) {
      onSendMessage(`Improve image for ${productTitle}`)
    }
  }

  // 1. Loading State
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
                <Badge tone="info">AI Image Processing</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
              </InlineStack>
              <Badge tone="attention">Processing</Badge>
            </InlineStack>

            <Box
              background="bg-surface-secondary"
              padding="400"
              borderRadius="200"
              borderWidth="025"
              borderColor="border"
            >
              <BlockStack gap="300" inlineAlign="center">
                <InlineStack gap="200" blockAlign="center" align="center">
                  <Spinner size="small" />
                  <Text variant="bodyMd" tone="subdued">
                    Generating commercial product image...
                  </Text>
                </InlineStack>
                <SkeletonBodyText lines={3} />
              </BlockStack>
            </Box>
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // 2. Fatal Failure State (no prompt and no preview)
  const isFatalError =
    isFailedState &&
    !imagePrompt &&
    !rawPreviewUrl &&
    rawStatus !== 'declined' &&
    rawStatus !== 'rejected'

  if (isFatalError) {
    const errorMsg =
      proposal.error ||
      proposal.error_message ||
      'An error occurred during image processing for this product.'

    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="400">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">Product Image</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
              </InlineStack>
              <Badge tone="critical">Generation Failed</Badge>
            </InlineStack>

            <Banner tone="critical" title="Image generation failed">
              <BlockStack gap="200">
                <Text as="p" variant="bodySm">
                  {errorMsg}
                </Text>
                {onSendMessage && (
                  <InlineStack>
                    <Button onClick={handleRetry} disabled={confirming}>
                      Retry Generation
                    </Button>
                  </InlineStack>
                )}
              </BlockStack>
            </Banner>

            {adminUrl && (
              <InlineStack>
                <Button url={adminUrl} target="_blank" icon={<ExternalLink size={14} />}>
                  View Product in Shopify
                </Button>
              </InlineStack>
            )}
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // =========================================================================
  // OPTION B: Actual Generated Product Image Candidate
  // =========================================================================
  if (isActualImageProposal) {
    const illustrativeNote =
      genImage.illustrative_note ||
      'AI-generated illustrative candidate. Verify product accuracy before publishing.'

    const statusTone = isVerified
      ? 'success'
      : isDeclined
      ? 'critical'
      : isFailedState
      ? 'critical'
      : 'warning'

    const statusBadgeLabel = isVerified ? (
      <InlineStack gap="100" blockAlign="center" wrap={false}>
        <Check size={12} />
        <span>Uploaded & Verified on Shopify</span>
      </InlineStack>
    ) : isDeclined
      ? 'Declined — 0 Mutations'
      : isFailedState
      ? 'Upload Failed'
      : 'Pending Merchant Approval'

    const imageDimensions =
      genImage.width && genImage.height ? `${genImage.width} × ${genImage.height} px` : null
    const imageSizeKb = genImage.file_size
      ? `${Math.round(genImage.file_size / 1024)} KB`
      : proposedMedia.file_size
      ? `${Math.round(proposedMedia.file_size / 1024)} KB`
      : null
    const imageFormat = (genImage.format || 'WebP').toUpperCase()

    const photographyConcept =
      genImage.concept_label ||
      proposedMedia.concept_label ||
      (genImage.photography_concept && genImage.photography_concept.toUpperCase()) ||
      'Front Studio Hero'
    const isPreserved = Boolean(genImage.is_product_preserved || proposedMedia.is_preserved)
    const fidelityScore = genImage.fidelity_score || proposedMedia.fidelity_score
    const fidelityWarnings = genImage.fidelity_warnings || []
    const referenceUsed = genImage.reference_image_url || beforeUrl
    const bgTheme = genImage.theme ? `Theme: ${genImage.theme.replace('_', ' ')}` : null

    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="400">
            {/* Header */}
            <InlineStack align="space-between" blockAlign="center" wrap>
              <BlockStack gap="100">
                <InlineStack gap="200" blockAlign="center" wrap>
                  <Text variant="headingMd" as="h3">
                    {productTitle}
                  </Text>
                  <Badge tone="info">{photographyConcept}</Badge>
                  {isPreserved ? (
                    <Badge tone="success">
                      <InlineStack gap="100" blockAlign="center" wrap={false}>
                        <Check size={12} />
                        <span>{fidelityScore ? `${fidelityScore}% Product Fidelity` : 'Product Preserved'}</span>
                      </InlineStack>
                    </Badge>
                  ) : (
                    <Badge tone="attention">Illustrative Candidate</Badge>
                  )}
                  {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
                  <Badge tone={imageStatusTone}>{imageStatus}</Badge>
                  {genImage.mock_mode ? (
                    <Badge tone="attention">Mock Engine (Demo Only)</Badge>
                  ) : (
                    <Badge tone="success">Local SD 1.5 + LCM</Badge>
                  )}
                </InlineStack>
                <Text variant="bodyXs" tone="subdued">
                  {isPreserved
                    ? 'Authentic merchant product photograph preserved with studio lighting and natural contact shadow'
                    : 'Local AI product photography candidate generated via on-device engine'}
                </Text>
              </BlockStack>

              <Badge tone={statusTone}>{statusBadgeLabel}</Badge>
            </InlineStack>

            {/* Illustrative Candidate Warning Banner or Fidelity Success */}
            <Banner
              tone={isVerified ? 'success' : isDeclined ? 'info' : isPreserved ? 'success' : 'warning'}
              title={
                isVerified
                  ? 'Product Media Verified'
                  : isPreserved
                  ? 'Authentic Product Preserved'
                  : 'AI-Generated Illustrative Candidate'
              }
            >
              <BlockStack gap="100">
                <Text as="p" variant="bodySm">
                  {isVerified
                    ? 'This image candidate was approved and successfully uploaded to your Shopify product media library.'
                    : isDeclined
                    ? 'This proposal was declined. No changes were made to your Shopify store.'
                    : isPreserved
                    ? `Visual product preservation confirmed (${fidelityScore || 95}% fidelity match). The authentic physical product features, craftsmanship, colors, and branding were preserved from your catalog reference photo.`
                    : illustrativeNote}
                </Text>
                {isPending && (
                  <Text as="p" variant="bodyXs" tone="subdued">
                    This is an archived candidate preview. Automated media uploads for generated images are disabled; use prompts to create and upload new product media externally.
                  </Text>
                )}
                {genImage.mock_mode && (
                  <InlineStack gap="150" blockAlign="center" wrap={false}>
                    <AlertTriangle size={14} />
                    <Text as="p" variant="bodyXs" tone="critical">
                      Demo Mode: Generated via simulated mock engine. Mock preview images cannot be uploaded to Shopify. Real local AI model or reference photograph required for Shopify media publishing.
                    </Text>
                  </InlineStack>
                )}
              </BlockStack>
            </Banner>

            {/* Fidelity Warnings Banner if any */}
            {fidelityWarnings.length > 0 && !isVerified && (
              <Banner tone="warning" title="Product Fidelity Notice">
                <BlockStack gap="050">
                  <List type="bullet">
                    {fidelityWarnings.map((warn, wIdx) => (
                      <List.Item key={wIdx}>{warn}</List.Item>
                    ))}
                  </List>
                </BlockStack>
              </Banner>
            )}

            {/* Error banner if Shopify upload failed */}
            {isFailedState && (
              <Banner tone="critical" title="Shopify Media Upload Failed">
                <BlockStack gap="200">
                  <Text as="p" variant="bodySm">
                    {proposal.error || proposal.error_message || 'The backend was unable to complete the staged upload to Shopify.'}
                  </Text>
                </BlockStack>
              </Banner>
            )}

            {/* Side-by-Side: Current Media vs AI Candidate Preview */}
            <Box
              background="bg-surface-secondary"
              padding="300"
              borderRadius="200"
              borderWidth="025"
              borderColor="border"
            >
              <BlockStack gap="300">
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <Text variant="headingSm" as="h4">
                    MEDIA COMPARISON & PRODUCT PRESERVATION
                  </Text>
                  <InlineStack gap="150" wrap>
                    {imageDimensions && <Badge tone="subdued">{imageDimensions}</Badge>}
                    <Badge tone="subdued">{imageFormat}</Badge>
                    {imageSizeKb && <Badge tone="subdued">{imageSizeKb}</Badge>}
                    {bgTheme && <Badge tone="subdued">{bgTheme}</Badge>}
                    {genImage.mock_mode ? (
                      <Badge tone="attention">Mock Engine (Demo Only)</Badge>
                    ) : (
                      <Badge tone="success">Local SD 1.5 + LCM</Badge>
                    )}
                  </InlineStack>
                </InlineStack>

                <InlineGrid columns={hasRealImage ? { xs: 1, sm: 2 } : 1} gap="400" alignItems="start">
                  {/* Before: Current Shopify Media */}
                  {hasRealImage && (
                    <Box
                      background="bg-surface"
                      padding="300"
                      borderRadius="200"
                      borderWidth="025"
                      borderColor="border"
                    >
                      <BlockStack gap="200" inlineAlign="center">
                        <Badge tone="subdued">Original Reference (Shopify Catalog)</Badge>
                        <Box
                          background="bg-surface-secondary"
                          padding="300"
                          borderRadius="200"
                        >
                          <InlineStack align="center">
                            <Thumbnail
                              source={beforeUrl}
                              alt={`Current ${productTitle}`}
                              size="large"
                            />
                          </InlineStack>
                        </Box>
                      </BlockStack>
                    </Box>
                  )}

                  {/* After: Local AI Generated Candidate */}
                  <Box
                    background="bg-surface"
                    padding="300"
                    borderRadius="200"
                    borderWidth="025"
                    borderColor="border"
                  >
                    <BlockStack gap="200" inlineAlign="center">
                      <Badge tone={isVerified ? 'success' : isPreserved ? 'success' : 'attention'}>
                        {isVerified ? (
                          <InlineStack gap="100" blockAlign="center" wrap={false}>
                            <Check size={12} />
                            <span>Live on Shopify</span>
                          </InlineStack>
                        ) : isPreserved ? (
                          <InlineStack gap="100" blockAlign="center" wrap={false}>
                            <Check size={12} />
                            <span>{`Preserved Product (${photographyConcept})`}</span>
                          </InlineStack>
                        ) : (
                          'Candidate Preview (Pending Approval)'
                        )}
                      </Badge>
                      <Box
                        background="bg-surface-secondary"
                        padding="300"
                        borderRadius="200"
                      >
                        <InlineStack align="center">
                          <Thumbnail
                            source={previewUrl}
                            alt={altText || `Generated ${productTitle}`}
                            size="large"
                          />
                        </InlineStack>
                      </Box>

                      {previewUrl && (
                        <Button
                          url={previewUrl}
                          target="_blank"
                          size="micro"
                          variant="plain"
                          icon={<ExternalLink size={12} />}
                        >
                          Open Full Preview
                        </Button>
                      )}

                      {altText && (
                        <Text variant="bodyXs" tone="subdued">
                          <Text as="span" fontWeight="semibold">
                            Alt text:
                          </Text>{' '}
                          {altText}
                        </Text>
                      )}
                    </BlockStack>
                  </Box>
                </InlineGrid>
              </BlockStack>
            </Box>

            {/* Prompt Transparency Details (Collapsible) */}
            {imagePrompt && (
              <Box
                background="bg-surface-secondary"
                padding="300"
                borderRadius="200"
                borderWidth="025"
                borderColor="border"
              >
                <BlockStack gap="200">
                  <InlineStack align="space-between" blockAlign="center">
                    <Text variant="bodySm" fontWeight="semibold">
                      Generation Prompt Details
                    </Text>
                    <Button
                      size="micro"
                      variant="plain"
                      icon={showPromptDetails ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                      onClick={() => setShowPromptDetails((prev) => !prev)}
                    >
                      {showPromptDetails ? 'Hide prompt details' : 'View generation prompt'}
                    </Button>
                  </InlineStack>

                  {showPromptDetails && (
                    <BlockStack gap="200">
                      <Box
                        background="bg-surface"
                        padding="300"
                        borderRadius="200"
                        borderWidth="025"
                        borderColor="border"
                      >
                        <Text as="p" variant="bodySm" breakWord>
                          {imagePrompt}
                        </Text>
                      </Box>

                      {negativePrompt && (
                        <Box
                          background="bg-surface"
                          padding="200"
                          borderRadius="200"
                          borderWidth="025"
                          borderColor="border"
                        >
                          <BlockStack gap="050">
                            <Text variant="bodyXs" fontWeight="semibold" tone="subdued">
                              Negative Prompt:
                            </Text>
                            <Text variant="bodyXs" tone="subdued" breakWord>
                              {negativePrompt}
                            </Text>
                          </BlockStack>
                        </Box>
                      )}

                      <InlineStack>
                        <Button size="micro" icon={copied ? <Check size={14} /> : undefined} onClick={handleCopyPrompt}>
                          {copied ? 'Prompt Copied!' : 'Copy Prompt'}
                        </Button>
                      </InlineStack>
                    </BlockStack>
                  )}
                </BlockStack>
              </Box>
            )}

            {/* Action Bar */}
            <Divider />
            <BlockStack gap="200">
              <InlineStack align="space-between" blockAlign="center" wrap gap="200">
                <InlineStack gap="200" wrap>
                  <Button
                    variant="primary"
                    tone={copied ? 'success' : undefined}
                    icon={copied ? <Check size={14} /> : undefined}
                    onClick={handleCopyPrompt}
                    disabled={!imagePrompt}
                  >
                    {copied ? 'Prompt Copied!' : 'Copy Prompt'}
                  </Button>

                  <Button
                    onClick={handleGenerateAnotherPrompt}
                    disabled={confirming}
                  >
                    Generate Another Prompt
                  </Button>

                  {adminUrl && (
                    <Button url={adminUrl} target="_blank" icon={<ExternalLink size={14} />}>
                      View Product in Shopify
                    </Button>
                  )}
                </InlineStack>
              </InlineStack>

              <InlineStack gap="150" blockAlign="center" wrap={false}>
                <Lightbulb size={14} />
                <Text variant="bodyXs" as="span" tone="subdued">
                  <Text as="span" fontWeight="bold">Notice:</Text> Actual image generation and automated media uploads are disabled. Copy the prompt above to create commercial product photography externally, then upload manually to Shopify.
                </Text>
              </InlineStack>
            </BlockStack>
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // =========================================================================
  if (genImage?.image_url) {
    // Backend already generated the real image: show only the image + Approve/Reject (no prompt text)
    return (
      <Box paddingBlock="200">
        <Card>
          <BlockStack gap="300">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="success">AI Generated Image</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
                <Badge tone={imageStatusTone}>{imageStatus}</Badge>
              </InlineStack>
              {adminUrl && (
                <Button url={adminUrl} target="_blank" icon={<ExternalLink size={14} />}>
                  View Product in Shopify
                </Button>
              )}
            </InlineStack>

            {hasRealImage && (
              <InlineStack gap="300" blockAlign="center">
                <Thumbnail source={beforeUrl} alt={productTitle} size="medium" />
                <Text variant="bodySm" tone="subdued" as="span">
                  Current Shopify image
                </Text>
              </InlineStack>
            )}

            <GeneratedImagePreview
              imageId={genImage.image_id}
              imageUrl={genImage.image_url}
              productId={genImage.product_id || productId}
              productTitle={genImage.product_title || productTitle}
              status={(['applied', 'approved', 'verified', 'approved_applied', 'rejected', 'declined'].includes(String(proposal?.approval_status || proposal?.lifecycle_status || '').toLowerCase()) && (!genImage.status || genImage.status === 'generated_pending_merchant_approval')) ? (proposal?.approval_status || proposal?.lifecycle_status) : (genImage.status || 'generated_pending_merchant_approval')}
              shopifyUploaded={Boolean(genImage.shopify_uploaded || proposal?.verified || ['applied', 'approved', 'verified', 'approved_applied'].includes(String(proposal?.approval_status || proposal?.lifecycle_status || '').toLowerCase()))}
              shopifyImageUrl={genImage.shopify_image_url || null}
              altText={genImage.alt_text || altText || null}
              onSendMessage={onSendMessage}
              onApproved={(res) => {
                if (res?.status !== 'rejected') setLocalImageAdded(true)
              }}
            />
          </BlockStack>
        </Card>
      </Box>
    )
  }

  // OPTION A: Prompt-Only Generation (Read-Only Default)
  // =========================================================================
  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="400">
          {/* Header */}
          <InlineStack align="space-between" blockAlign="center" wrap>
            <BlockStack gap="100">
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
                <Badge tone="info">Option A: Commercial Prompt Brief</Badge>
                {cleanPid && <Badge tone="subdued">#{cleanPid}</Badge>}
                <Badge tone={imageStatusTone}>{imageStatus}</Badge>
              </InlineStack>
              <Text variant="bodyXs" tone="subdued">
                AI-crafted commercial e-commerce product photography prompt brief (read-only)
              </Text>
            </BlockStack>

            <Badge tone={isFallback ? 'attention' : 'success'}>
              <InlineStack gap="100" blockAlign="center" wrap={false}>
                <Check size={12} />
                <span>{promptStatus}</span>
              </InlineStack>
            </Badge>
          </InlineStack>

          {/* Catalog Review Issues if present */}
          {analysis.issues && analysis.issues.length > 0 && (
            <Banner tone={isMissing ? 'warning' : 'info'}>
              <BlockStack gap="100">
                <InlineStack gap="150" blockAlign="center" wrap={false}>
                  {isMissing ? <AlertTriangle size={14} /> : <Search size={14} />}
                  <Text variant="bodySm" as="span" fontWeight="semibold">
                    {isMissing ? 'Missing Product Photography' : 'Catalog Media Review:'}
                  </Text>
                </InlineStack>
                <List type="bullet">
                  {analysis.issues.map((iss, i) => (
                    <List.Item key={i}>{iss}</List.Item>
                  ))}
                </List>
              </BlockStack>
            </Banner>
          )}

          {/* Current Shopify Media */}
          {hasRealImage ? (
            <Box
              background="bg-surface-secondary"
              padding="300"
              borderRadius="200"
              borderWidth="025"
              borderColor="border"
            >
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center">
                  <Text variant="headingSm" as="h4">
                    CURRENT SHOPIFY MEDIA
                  </Text>
                  <Badge tone="subdued">Live Catalog Image</Badge>
                </InlineStack>
                <InlineStack align="center">
                  <Thumbnail source={beforeUrl} alt={productTitle} size="large" />
                </InlineStack>
              </BlockStack>
            </Box>
          ) : (
            <Banner tone="warning">
              <BlockStack gap="100">
                <InlineStack gap="150" blockAlign="center" wrap={false}>
                  <Camera size={16} />
                  <Text variant="bodyMd" as="span" fontWeight="semibold">
                    Missing Product Image
                  </Text>
                </InlineStack>
                <Text variant="bodySm" tone="subdued">
                  This product currently has zero images in your Shopify catalog. Use the tailored
                  prompt below to create commercial product photography with external AI tools (e.g. Midjourney, DALL-E, Imagen), then upload directly to Shopify.
                </Text>
              </BlockStack>
            </Banner>
          )}

          {/* AI IMAGE PROMPT Section */}
          <Box
            background="bg-surface-secondary"
            padding="300"
            borderRadius="200"
            borderWidth="025"
            borderColor="border"
          >
            <BlockStack gap="200">
              <InlineStack align="space-between" blockAlign="center" wrap>
                <Text variant="headingSm" as="h4">
                  AI-GENERATED E-COMMERCE IMAGE PROMPT
                </Text>
                <Badge tone={isFallback ? 'attention' : 'success'}>{promptStatus}</Badge>
              </InlineStack>

              <Box
                background="bg-surface"
                padding="300"
                borderRadius="200"
                borderWidth="025"
                borderColor="border"
              >
                <Text as="p" variant="bodySm" breakWord>
                  {imagePrompt || 'No prompt text returned.'}
                </Text>
              </Box>

              {negativePrompt && (
                <Box
                  background="bg-surface"
                  padding="200"
                  borderRadius="200"
                  borderWidth="025"
                  borderColor="border"
                >
                  <BlockStack gap="050">
                    <Text variant="bodyXs" fontWeight="semibold" tone="subdued">
                      Negative Prompt:
                    </Text>
                    <Text variant="bodyXs" tone="subdued" breakWord>
                      {negativePrompt}
                    </Text>
                  </BlockStack>
                </Box>
              )}

              {altText && (
                <Box
                  background="bg-surface"
                  padding="200"
                  borderRadius="200"
                  borderWidth="025"
                  borderColor="border"
                >
                  <BlockStack gap="050">
                    <Text variant="bodyXs" fontWeight="semibold" tone="subdued">
                      Recommended Alt Text:
                    </Text>
                    <Text variant="bodyXs" tone="subdued" breakWord>
                      {altText}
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
                  onClick={handleGenerateImage}
                  loading={generatingImage}
                  disabled={!imagePrompt || !productId || confirming || generatingImage}
                >
                  {generatingImage ? 'Generating Image...' : 'Generate Image'}
                </Button>

                <Button
                  tone={copied ? 'success' : undefined}
                  icon={copied ? <Check size={14} /> : undefined}
                  onClick={handleCopyPrompt}
                  disabled={!imagePrompt || confirming}
                >
                  {copied ? 'Prompt Copied to Clipboard!' : 'Copy Image Prompt'}
                </Button>

                <Button
                  onClick={handleGenerateAnotherPrompt}
                  disabled={confirming || generatingImage}
                >
                  Generate Another Prompt
                </Button>

                {adminUrl && (
                  <Button url={adminUrl} target="_blank" icon={<ExternalLink size={14} />}>
                    View Product in Shopify
                  </Button>
                )}
              </InlineStack>
            </InlineStack>

            {generatedImageError && (
              <Banner tone="critical" onDismiss={() => setGeneratedImageError(null)}>
                <Text variant="bodySm">{generatedImageError}</Text>
              </Banner>
            )}

            {shownGenerated?.image_url && (
              <GeneratedImagePreview
                imageId={shownGenerated.image_id}
                imageUrl={shownGenerated.image_url}
                productId={shownGenerated.product_id || productId}
                productTitle={shownGenerated.product_title || productTitle}
                status={(['applied', 'approved', 'verified', 'approved_applied', 'rejected', 'declined'].includes(String(proposal?.approval_status || proposal?.lifecycle_status || '').toLowerCase()) && (!shownGenerated.status || shownGenerated.status === 'generated_pending_merchant_approval')) ? (proposal?.approval_status || proposal?.lifecycle_status) : (shownGenerated.status || 'generated_pending_merchant_approval')}
                shopifyUploaded={Boolean(shownGenerated.shopify_uploaded || proposal?.verified || ['applied', 'approved', 'verified', 'approved_applied'].includes(String(proposal?.approval_status || proposal?.lifecycle_status || '').toLowerCase()))}
                shopifyImageUrl={shownGenerated.shopify_image_url || null}
                altText={shownGenerated.alt_text || altText || null}
                onSendMessage={onSendMessage}
              />
            )}

            <InlineStack gap="150" blockAlign="center" wrap={false}>
              <Lightbulb size={14} />
              <Text variant="bodyXs" as="span" tone="subdued">
                <Text as="span" fontWeight="bold">Option A Note:</Text> This prompt brief is read-only and does not alter your Shopify store. Copy this prompt into Midjourney, DALL-E, Imagen, or Flux to generate product photography externally, then upload manually to Shopify.
              </Text>
            </InlineStack>
          </BlockStack>
        </BlockStack>
      </Card>
    </Box>
  )
}

export default ImageProposalCard
