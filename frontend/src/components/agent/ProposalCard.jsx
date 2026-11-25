import {
  Card,
  Box,
  Text,
  InlineStack,
  BlockStack,
  Button,
  Badge,
  Divider,
  Banner,
} from '@shopify/polaris'

export function ProposalCard({
  proposal,
  taskId,
  onConfirm,
  confirming = false,
}) {
  if (!proposal) return null

  const updates = proposal.proposed_updates || {}
  const targetFields = Object.keys(updates)
  const lifecycle = (proposal.lifecycle_status || '').toLowerCase()
  const approval = (proposal.approval_status || '').toLowerCase()
  const genStatus = (proposal.status || '').toLowerCase()

  // Never render an approval card when there are no safe proposed field updates
  if (targetFields.length === 0 || approval === 'needs_information' || lifecycle === 'needs_information') {
    return null
  }

  const isVerified =
    lifecycle === 'verified' ||
    genStatus === 'verified' ||
    Boolean(proposal.verified) ||
    Boolean(proposal.verified_at)

  const isFailed =
    lifecycle === 'verification_failed' ||
    lifecycle === 'failed' ||
    genStatus === 'verification_failed' ||
    genStatus === 'failed'

  const isDeclined =
    ['declined', 'rejected'].includes(approval) ||
    ['declined', 'rejected'].includes(lifecycle) ||
    ['declined', 'rejected'].includes(genStatus)

  const isApplied =
    !isVerified &&
    (lifecycle === 'applied' || genStatus === 'applied' || lifecycle === 'mutation_completed')

  const isApprovedOnly =
    !isVerified &&
    !isApplied &&
    !isFailed &&
    !isDeclined &&
    (approval === 'approved' || lifecycle === 'approved' || lifecycle === 'applying')

  const isPending = !isVerified && !isApplied && !isFailed && !isDeclined && !isApprovedOnly

  let statusLabel = 'Proposal ready — awaiting approval'
  let statusTone = 'warning'
  if (isVerified) {
    statusLabel = 'Verified — updated Shopify data confirmed'
    statusTone = 'success'
  } else if (isApplied) {
    statusLabel = 'Applied — Shopify update successful'
    statusTone = 'info'
  } else if (isApprovedOnly) {
    statusLabel = 'Approved — awaiting application'
    statusTone = 'info'
  } else if (isDeclined) {
    statusLabel = 'Rejected — no changes applied'
    statusTone = 'critical'
  } else if (isFailed) {
    statusLabel = 'Failed — verification error'
    statusTone = 'critical'
  }

  // Evidence Status formatting
  const evidenceStatus = (
    proposal.evidence_status ||
    (proposal.evidence && proposal.evidence.validation_status) ||
    ''
  ).toLowerCase()

  let evidenceBadgeLabel = 'Shopify Data Only'
  let evidenceBadgeTone = 'info'
  if (evidenceStatus === 'review_required' || evidenceStatus === 'verified' || proposal.research_status === 'completed') {
    evidenceBadgeLabel = 'Research Verified'
    evidenceBadgeTone = 'success'
  } else if (evidenceStatus === 'insufficient_evidence' || evidenceStatus === 'unavailable') {
    evidenceBadgeLabel = 'Shopify Data (Unverified Research)'
    evidenceBadgeTone = 'warning'
  }

  const currentValues = proposal.current_values || {}
  const missingInfo = proposal.missing_information || []
  const fieldReasons = proposal.field_reasons || {}

  // Determine media content
  const hasMediaUpdate = Boolean(updates.media)
  const proposedMedia = updates.media || {}
  const currentMedia = currentValues.media || {}

  // Determine SEO content
  const hasSeoUpdate = Boolean(updates.seo)
  const proposedSeo = updates.seo || {}
  const hasSeoTitle = Boolean(proposedSeo.title)
  const hasSeoDesc = Boolean(proposedSeo.description)

  // Clean HTML for preview
  const stripHtml = (html) => {
    if (!html) return ''
    return html.replace(/<[^>]*>?/gm, ' ').replace(/\s+/g, ' ').trim()
  }

  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="300">
          <InlineStack align="space-between" blockAlign="center">
            <BlockStack gap="100">
              <InlineStack gap="200" blockAlign="center" wrap>
                <Text variant="headingSm" as="h4">
                  {proposal.product_title || `Product ID: ${proposal.product_id}`}
                </Text>
                <Badge tone={statusTone}>
                  {statusLabel}
                </Badge>
                <Badge tone={evidenceBadgeTone}>
                  {evidenceBadgeLabel}
                </Badge>
              </InlineStack>
              <Text variant="bodyXs" tone="subdued">
                Proposal ID: {proposal.proposal_id || taskId || 'Active Task'}
              </Text>
            </BlockStack>
            {targetFields.length > 0 && (
              <InlineStack gap="100">
                {targetFields.map((field) => (
                  <Badge key={field} tone="info">
                    {field}
                  </Badge>
                ))}
              </InlineStack>
            )}
          </InlineStack>

          <Divider />

          {/* Missing info notice if any */}
          {missingInfo.length > 0 && (
            <Banner tone="info">
              <Text variant="bodySm">
                <strong>Missing Information:</strong> {missingInfo.join(' ')}
              </Text>
            </Banner>
          )}

          {/* 1. Image Media Section if applicable */}
          {hasMediaUpdate && Boolean(proposedMedia.url || proposedMedia.originalSource) && (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                gap: '12px',
              }}
            >
              <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                <BlockStack gap="200">
                  <Text variant="headingXs" as="h5" tone="subdued">
                    Current Shopify Image
                  </Text>
                  {currentMedia.url ? (
                    <BlockStack gap="100">
                      <img
                        src={currentMedia.url}
                        alt={currentMedia.altText || 'Current product image'}
                        style={{
                          width: '100%',
                          maxHeight: '180px',
                          objectFit: 'contain',
                          borderRadius: '6px',
                          background: '#fff',
                        }}
                      />
                      <Text variant="bodyXs" tone="subdued">
                        Alt: "{currentMedia.altText || 'None'}"
                      </Text>
                    </BlockStack>
                  ) : (
                    <Text variant="bodySm" tone="subdued">
                      No product image in Shopify yet.
                    </Text>
                  )}
                </BlockStack>
              </Box>

              <Box background="bg-surface-success" padding="300" borderRadius="200">
                <BlockStack gap="200">
                  <Text variant="headingXs" as="h5" tone="success">
                    Proposed Image & Alt Text
                  </Text>
                  <BlockStack gap="100">
                    <img
                      src={proposedMedia.url || proposedMedia.originalSource}
                      alt={proposedMedia.altText || 'Proposed product image'}
                      style={{
                        width: '100%',
                        maxHeight: '180px',
                        objectFit: 'contain',
                        borderRadius: '6px',
                        background: '#fff',
                      }}
                    />
                    <Text variant="bodyXs">
                      <strong>Proposed Alt:</strong> "{proposedMedia.altText}"
                    </Text>
                    {fieldReasons.media && (
                      <Text variant="bodyXs" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.media}
                      </Text>
                    )}
                  </BlockStack>
                </BlockStack>
              </Box>
            </div>
          )}

          {/* 2a. Separate SEO Title Section if applicable */}
          {hasSeoUpdate && (hasSeoTitle || currentValues.seo_title) && (
            <Box paddingBlock="100">
              <Text variant="headingXs" as="h5" tone="subdued">
                SEO Search Title
              </Text>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                  gap: '12px',
                  marginTop: '6px',
                }}
              >
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" tone="subdued">
                      Current SEO Title ({currentValues.seo_title?.length || 0} chars)
                    </Text>
                    <Text variant="bodySm" fontWeight="semibold">
                      {currentValues.seo_title || '(Empty — not set in Shopify)'}
                    </Text>
                  </BlockStack>
                </Box>

                <Box background="bg-surface-success" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" tone="success">
                      Proposed SEO Title ({proposedSeo.title?.length || 0} chars)
                    </Text>
                    <Text variant="bodySm" fontWeight="semibold">
                      {proposedSeo.title || currentValues.seo_title || '(Unchanged)'}
                    </Text>
                    {fieldReasons.seo_title && (
                      <Text variant="bodyXs" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.seo_title}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </div>
            </Box>
          )}

          {/* 2b. Separate SEO Meta Description Section if applicable */}
          {hasSeoUpdate && (hasSeoDesc || currentValues.seo_description) && (
            <Box paddingBlock="100">
              <Text variant="headingXs" as="h5" tone="subdued">
                SEO Meta Description
              </Text>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                  gap: '12px',
                  marginTop: '6px',
                }}
              >
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" tone="subdued">
                      Current Meta Description ({currentValues.seo_description?.length || 0} chars)
                    </Text>
                    <Text variant="bodySm">
                      {currentValues.seo_description || '(Empty — not set in Shopify)'}
                    </Text>
                  </BlockStack>
                </Box>

                <Box background="bg-surface-success" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" tone="success">
                      Proposed Meta Description ({proposedSeo.description?.length || 0} chars)
                    </Text>
                    <Text variant="bodySm">
                      {proposedSeo.description || currentValues.seo_description || '(Unchanged)'}
                    </Text>
                    {fieldReasons.seo_description && (
                      <Text variant="bodyXs" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.seo_description}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </div>
            </Box>
          )}

          {/* 3. Description Section if applicable */}
          {updates.descriptionHtml && (
            <Box paddingBlock="100">
              <Text variant="headingXs" as="h5" tone="subdued">
                Customer-Facing Product Description
              </Text>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                  gap: '12px',
                  marginTop: '6px',
                }}
              >
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <Text variant="bodyXs" tone="subdued">
                      Current Description
                    </Text>
                    <div
                      style={{
                        whiteSpace: 'pre-line',
                        fontSize: '13px',
                        lineHeight: '1.45',
                        color: '#5c5f62',
                        maxHeight: '160px',
                        overflowY: 'auto',
                      }}
                    >
                      {stripHtml(currentValues.descriptionHtml) || 'Empty (no description in Shopify yet).'}
                    </div>
                  </BlockStack>
                </Box>

                <Box background="bg-surface-success" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <Text variant="bodyXs" tone="success">
                      Proposed Description
                    </Text>
                    <div
                      style={{
                        whiteSpace: 'pre-line',
                        fontSize: '13px',
                        lineHeight: '1.45',
                        color: '#1a1a1a',
                        maxHeight: '160px',
                        overflowY: 'auto',
                      }}
                    >
                      {stripHtml(updates.descriptionHtml)}
                    </div>
                    {fieldReasons.descriptionHtml && (
                      <Text variant="bodyXs" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.descriptionHtml}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </div>
            </Box>
          )}

          {/* 4. Tags / Product Type Section if applicable */}
          {(updates.tags || updates.productType) && (
            <Box background="bg-surface-secondary" padding="200" borderRadius="100">
              <InlineStack gap="300" align="space-between">
                {updates.productType && (
                  <Text variant="bodySm">
                    <strong>Product Type:</strong> {updates.productType}
                  </Text>
                )}
                {updates.tags && (
                  <InlineStack gap="100" blockAlign="center">
                    <Text variant="bodySm">
                      <strong>Tags:</strong>
                    </Text>
                    {updates.tags.map((tag) => (
                      <Badge key={tag} tone="info">
                        {tag}
                      </Badge>
                    ))}
                  </InlineStack>
                )}
              </InlineStack>
            </Box>
          )}

          {/* Action Gate */}
          {isPending && onConfirm && (
            <>
              <Divider />
              <InlineStack align="space-between" blockAlign="center" wrap>
                <Text variant="bodyXs" tone="subdued">
                  Safety Gate: Changes are only committed to Shopify if you approve.
                </Text>
                <InlineStack gap="200">
                  <Button
                    variant="primary"
                    tone="success"
                    onClick={() => onConfirm(taskId || proposal.task_id, true, proposal.proposal_id)}
                    loading={confirming}
                    disabled={confirming}
                  >
                    Approve & Apply to Shopify
                  </Button>
                  <Button
                    tone="critical"
                    onClick={() => onConfirm(taskId || proposal.task_id, false, proposal.proposal_id)}
                    disabled={confirming}
                  >
                    Reject Proposal
                  </Button>
                </InlineStack>
              </InlineStack>
            </>
          )}

          {isVerified && (
            <Box background="bg-surface-success" padding="200" borderRadius="100">
              <Text variant="bodySm" tone="success">
                ✓ Proposal approved and verified on live Shopify catalog.
              </Text>
            </Box>
          )}

          {isApprovedOnly && (
            <Box background="bg-surface-info" padding="200" borderRadius="100">
              <Text variant="bodySm" tone="info">
                ✓ Proposal approved. Applying and verifying changes with Shopify...
              </Text>
            </Box>
          )}

          {isFailed && (
            <Box background="bg-surface-critical" padding="200" borderRadius="100">
              <Text variant="bodySm" tone="critical">
                ✕ Verification failed. Proposed changes could not be confirmed on live Shopify.
              </Text>
            </Box>
          )}

          {isDeclined && (
            <Box background="bg-surface-secondary" padding="200" borderRadius="100">
              <Text variant="bodySm" tone="subdued">
                Proposal declined by merchant. Zero changes applied to Shopify.
              </Text>
            </Box>
          )}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default ProposalCard
