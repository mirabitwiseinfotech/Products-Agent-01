
import { useEffect, useState } from 'react'
import { Badge, Banner, BlockStack, Box, Button, Card, InlineStack, Spinner, Text } from '@shopify/polaris'
import {
  approveGeneratedProductImage,
  fetchGeneratedProductImage,
  rejectGeneratedProductImage,
} from '../../services/api'

export default function GeneratedImagePreview({
  imageId,
  imageUrl,
  productId,
  productTitle = 'Product',
  status = 'generated_pending_merchant_approval',
  shopifyUploaded = false,
  shopifyImageUrl = null,
  altText = null,
  onSendMessage,
  showActions = true,
  onApproved,
}) {
  const [displayUrl, setDisplayUrl] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [retryCount, setRetryCount] = useState(0)
  const [currentStatus, setCurrentStatus] = useState(status)
  const [isUploaded, setIsUploaded] = useState(Boolean(shopifyUploaded))
  const [appliedInfo, setAppliedInfo] = useState({
    shopifyImageUrl,
    altText,
  })
  const [submitting, setSubmitting] = useState(null)
  const [actionError, setActionError] = useState(null)

  useEffect(() => {
    setCurrentStatus(status)
    setIsUploaded(Boolean(shopifyUploaded))
    setAppliedInfo({ shopifyImageUrl, altText })
  }, [status, shopifyUploaded, shopifyImageUrl, altText, imageId])

  useEffect(() => {
    let active = true
    let objectUrl = null

    setDisplayUrl(null)
    setLoadError(null)

    if (!imageUrl) return undefined

    fetchGeneratedProductImage(imageUrl)
      .then((url) => {
        objectUrl = url
        if (active) setDisplayUrl(url)
        else URL.revokeObjectURL(url)
      })
      .catch((err) => {
        if (active) setLoadError(err.message || 'Unable to load image.')
      })

    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [imageUrl, retryCount])

  const resolvedImageId = imageId || (imageUrl ? imageUrl.split('/').filter(Boolean).pop() : null)
  const normalizedStatus = String(currentStatus || '').toLowerCase()
  const isApproved = isUploaded || ['approved_applied', 'applied', 'approved', 'verified', 'applied_elsewhere'].includes(normalizedStatus)
  const isRejected = ['rejected', 'declined'].includes(normalizedStatus)
  const isPending = !isApproved && !isRejected
  const isUploading = submitting === 'approve'

  const handleApprove = async () => {
    if (!resolvedImageId || !productId || submitting) return
    setSubmitting('approve')
    setActionError(null)
    try {
      const res = await approveGeneratedProductImage(resolvedImageId, productId, {
        altText: appliedInfo.altText || altText || undefined,
      })
      setCurrentStatus(res?.status || 'approved_applied')
      setIsUploaded(Boolean(res?.shopify_uploaded ?? true))
      setAppliedInfo({
        shopifyImageUrl: res?.shopify_image_url || null,
        altText: res?.alt_text || null,
      })
      if (typeof onApproved === 'function') {
        onApproved(res)
      }
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('proposals-updated'))
      }
    } catch (err) {
      setActionError(err.message || 'Failed to upload image to Shopify.')
    } finally {
      setSubmitting(null)
    }
  }

  const handleReject = async () => {
    if (!resolvedImageId || !productId || submitting) return
    setSubmitting('reject')
    setActionError(null)
    try {
      const res = await rejectGeneratedProductImage(resolvedImageId, productId)
      setCurrentStatus(res?.status || 'rejected')
      setIsUploaded(false)
      if (typeof onApproved === 'function') {
        onApproved(res)
      }
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('proposals-updated'))
      }
    } catch (err) {
      setActionError(err.message || 'Failed to reject generated image.')
    } finally {
      setSubmitting(null)
    }
  }

  const badgeProps = isUploading
    ? { tone: 'info', label: 'Applying...' }
    : isApproved
      ? { tone: 'success', label: 'Applied to Shopify' }
      : isRejected
        ? { tone: 'critical', label: 'Rejected' }
        : { tone: 'attention', label: 'Pending merchant approval' }

  return (
    <Card padding="300">
      <BlockStack gap="250">
        <InlineStack gap="300" blockAlign="start" wrap={false}>
          <Box
            minWidth="110px"
            width="128px"
            maxWidth="150px"
            borderRadius="200"
            overflow="hidden"
            background="bg-surface-secondary"
          >
            {loadError ? (
              <Box padding="200">
                <BlockStack gap="100">
                  <Text variant="bodyXs" tone="critical">{loadError}</Text>
                  {imageUrl && (
                    <Button size="slim" onClick={() => setRetryCount((c) => c + 1)}>
                      Retry
                    </Button>
                  )}
                </BlockStack>
              </Box>
            ) : displayUrl ? (
              <img
                src={displayUrl}
                alt={appliedInfo.altText || `${productTitle} generated preview`}
                width="128"
                onError={() => setLoadError('Unable to decode generated image.')}
              />
            ) : (
              <Box padding="400">
                <BlockStack inlineAlign="center" gap="100">
                  <Spinner size="small" />
                  <Text variant="bodyXs" tone="subdued">Loading...</Text>
                </BlockStack>
              </Box>
            )}
          </Box>

          <BlockStack gap="150">
            <Text variant="headingSm" as="h4">{productTitle}</Text>
            <Text variant="bodySm" tone="subdued">Generated image</Text>
            <Box>
              <Badge tone={badgeProps.tone}>{badgeProps.label}</Badge>
            </Box>
            <Text variant="bodyXs" tone="subdued">
              {isApproved
                ? 'Uploaded and verified as Shopify featured image.'
                : 'Generated image stored securely. Not uploaded to Shopify.'}
            </Text>
            {isApproved && appliedInfo.altText && (
              <Text variant="bodyXs" tone="subdued">
                Alt text: {appliedInfo.altText}
              </Text>
            )}
            {!isApproved && !showActions && appliedInfo.altText && (
              <Text variant="bodyXs" tone="subdued">
                Proposed alt text: {appliedInfo.altText}
              </Text>
            )}
          </BlockStack>
        </InlineStack>

        {actionError && (
          <Banner tone="critical" onDismiss={() => setActionError(null)}>
            <Text variant="bodySm">{actionError}</Text>
          </Banner>
        )}

        {isApproved && (
          <Banner tone="success">
            <Text variant="bodySm">
              Featured image updated and verified in Shopify.
            </Text>
          </Banner>
        )}

        <InlineStack gap="200" wrap>
          {displayUrl && (
            <Button url={displayUrl} download={`${resolvedImageId || 'generated-image'}.jpg`}>
              Download
            </Button>
          )}
          {isPending && onSendMessage && productTitle !== 'Product' && (
            <Button
              disabled={Boolean(submitting)}
              onClick={() => onSendMessage(`Regenerate image for ${productTitle}`)}
            >
              Regenerate
            </Button>
          )}
        </InlineStack>

        {showActions && isPending && resolvedImageId && productId && (
          <InlineStack gap="200" wrap>
            <Button
              variant="primary"
              tone="success"
              loading={isUploading}
              disabled={Boolean(submitting)}
              onClick={handleApprove}
            >
              {isUploading ? 'Applying...' : 'Approve & Apply to Shopify'}
            </Button>
            <Button
              tone="critical"
              loading={submitting === 'reject'}
              disabled={Boolean(submitting)}
              onClick={handleReject}
            >
              Reject
            </Button>
          </InlineStack>
        )}
      </BlockStack>
    </Card>
  )
}
