import { useEffect, useState } from 'react'
import {
  Badge,
  Banner,
  BlockStack,
  Box,
  Button,
  Card,
  Checkbox,
  Divider,
  InlineGrid,
  InlineStack,
  ProgressBar,
  Spinner,
  Text,
  Thumbnail,
  Tooltip,
  Modal,
  Tag,
  TextField,
} from '@shopify/polaris'
import { Check, X } from 'lucide-react'
import { addCustomProposalTags, removeCustomProposalTag, fetchGeneratedProductImage, getDescriptionProposal } from '../../services/api'

function ProposalCardInner({
  proposal,
  taskId,
  onConfirm,
  confirming = false,
  regenerating = false,
  onRegenerateTrending,
  superseded = false,
  staleNotice = null,
  onAddCustomTags,
  onRemoveCustomTag,
}) {
  const generatedImage = proposal?.generated_image || null
  const generatedImageUrl = generatedImage?.image_url || null
  const [genPreviewUrl, setGenPreviewUrl] = useState(null)
  const [genPreviewError, setGenPreviewError] = useState(null)
  const [identityConfirmed, setIdentityConfirmed] = useState(false)
  const [tagModalOpen, setTagModalOpen] = useState(false)
  const [tagText, setTagText] = useState('')
  const [tagSaving, setTagSaving] = useState(false)
  const [tagError, setTagError] = useState(null)
  const submitCustomTags = async () => {
    const list = tagText.split(',').map((t) => t.trim()).filter(Boolean)
    if (!list.length || !onAddCustomTags) return
    setTagSaving(true)
    setTagError(null)
    try {
      await onAddCustomTags(list)
      setTagModalOpen(false)
      setTagText('')
    } catch (err) {
      setTagError(err?.message || 'Could not add tags.')
    } finally {
      setTagSaving(false)
    }
  }

  useEffect(() => {
    let active = true
    let objectUrl = null
    setGenPreviewUrl(null)
    setGenPreviewError(null)
    if (!generatedImageUrl) return undefined

    fetchGeneratedProductImage(generatedImageUrl)
      .then((url) => {
        objectUrl = url
        if (active) setGenPreviewUrl(url)
        else URL.revokeObjectURL(url)
      })
      .catch((err) => {
        if (active) setGenPreviewError(err?.message || 'Unable to load generated image.')
      })

    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [generatedImageUrl])

  if (!proposal) return null

  const updates = proposal.proposed_updates || {}
  const customTagKeys = new Set((Array.isArray(proposal.custom_tags) ? proposal.custom_tags : []).map((t) => String(t).toLowerCase()))
  const targetFields = Object.keys(updates)
  const lifecycle = (proposal.lifecycle_status || '').toLowerCase()
  const approval = (proposal.approval_status || '').toLowerCase()
  const genStatus = (proposal.status || '').toLowerCase()

  // Never render an approval card when there are no safe proposed field updates
  const hasCategoryProposal = Boolean(proposal.category_proposal)
  const hasAltTextProposals = Array.isArray(proposal.alt_text_proposals) && proposal.alt_text_proposals.length > 0
  if ((targetFields.length === 0 && !generatedImage && !hasCategoryProposal && !hasAltTextProposals) || approval === 'needs_information' || lifecycle === 'needs_information') {
    return null
  }

  const fieldChips = []
  if (updates.seo) fieldChips.push('SEO')
  if (updates.descriptionHtml || updates.description) fieldChips.push('description')
  if (hasCategoryProposal || updates.category) fieldChips.push('category')
  if (updates.tags) fieldChips.push('tags')
  if (updates.title) fieldChips.push('title')
  if (hasAltTextProposals || updates.alt_text) fieldChips.push('alt text')
  if (generatedImage || updates.media) fieldChips.push('image')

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

  const isAppliedElsewhere =
    lifecycle === 'applied_elsewhere' || genStatus === 'applied_elsewhere'

  const isApplied =
    !isVerified &&
    !isAppliedElsewhere &&
    (lifecycle === 'applied' || genStatus === 'applied' || lifecycle === 'mutation_completed')

  const isApprovedOnly =
    !isVerified &&
    !isApplied &&
    !isAppliedElsewhere &&
    !isFailed &&
    !isDeclined &&
    (approval === 'approved' || lifecycle === 'approved' || lifecycle === 'applying')

  const isPending = !isVerified && !isApplied && !isAppliedElsewhere && !isFailed && !isDeclined && !isApprovedOnly
  const canAct = isPending && !superseded

  let statusLabel = 'Proposal ready — awaiting approval'
  let statusTone = 'warning'
  if (isVerified) {
    statusLabel = 'Verified — updated Shopify data confirmed'
    statusTone = 'success'
  } else if (isAppliedElsewhere) {
    statusLabel = 'Already live in Shopify'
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
  const updatedProduct = proposal.updated_product || {}
  const fieldResults = proposal.field_results || {}
  const liveSeoTitle =
    (isVerified && (updatedProduct?.seo?.title || fieldResults?.seo_title?.actual)) ||
    proposedSeo.title ||
    ''
  const liveSeoDesc =
    (isVerified && (updatedProduct?.seo?.description || fieldResults?.seo_description?.actual)) ||
    proposedSeo.description ||
    ''
  const liveDescriptionHtml =
    (isVerified && (updatedProduct?.descriptionHtml || fieldResults?.descriptionHtml?.actual)) ||
    updates.descriptionHtml ||
    ''
  const seoMeta = proposal.seo_metadata || {}
  const kwResearch = proposal.keyword_research || {}
  const hasSeoResearch = Boolean(
    hasSeoUpdate &&
    (seoMeta.primary_keyword || kwResearch.primary_keyword || kwResearch.research_status)
  )
  const researchAvailable = Boolean(
    kwResearch.research_available ?? seoMeta.research_available
  )
  const researchStatus = kwResearch.research_status || seoMeta.research_status || (researchAvailable ? 'Trends Research Completed' : 'Shopify Facts Only')
  const primaryKeyword = kwResearch.primary_keyword || seoMeta.primary_keyword || ''
  const supportingKeywords = (
    Array.isArray(kwResearch.supporting_keywords) && kwResearch.supporting_keywords.length > 0
      ? kwResearch.supporting_keywords
      : Array.isArray(seoMeta.supporting_keywords)
        ? seoMeta.supporting_keywords
        : Array.isArray(seoMeta.related_keywords)
          ? seoMeta.related_keywords
          : []
  )
  const trendInterest = kwResearch.trend_interest ?? seoMeta.trend_interest ?? null
  const isRising = Boolean(kwResearch.is_rising ?? seoMeta.is_rising)
  const risingValue = kwResearch.rising_value || seoMeta.rising_value || ''
  const providersUsed = (
    Array.isArray(kwResearch.providers_used) && kwResearch.providers_used.length > 0
      ? kwResearch.providers_used
      : Array.isArray(seoMeta.providers_used) && seoMeta.providers_used.length > 0
        ? seoMeta.providers_used
        : []
  )
  const rawSource = kwResearch.source || seoMeta.research_source || ''
  const researchSource = providersUsed.length > 0
    ? providersUsed.join(', ')
    : (rawSource || 'Shopify Product Record')
  const researchCountry = kwResearch.country || seoMeta.country || ''
  const retrievedAt = kwResearch.retrieved_at || seoMeta.retrieved_at || ''
  const selectionRationale = kwResearch.selection_rationale || seoMeta.selection_rationale || ''
  const researchReason = kwResearch.research_reason || seoMeta.research_reason || ''
  const researchFreshness = kwResearch.research_freshness || seoMeta.research_freshness || ''
  const retrievedLabel = (() => {
    const d = new Date(retrievedAt)
    return retrievedAt && !Number.isNaN(d.getTime()) ? d.toLocaleDateString() : ''
  })()
  const longTailKeywords = Array.isArray(kwResearch.long_tail_keywords)
    ? kwResearch.long_tail_keywords
    : Array.isArray(seoMeta.long_tail_keywords)
      ? seoMeta.long_tail_keywords
      : []
  const commercialSupporting = Array.isArray(kwResearch.commercial_supporting_keywords)
    ? kwResearch.commercial_supporting_keywords
    : Array.isArray(seoMeta.commercial_supporting_keywords)
      ? seoMeta.commercial_supporting_keywords
      : []
  const informationalKeywords = Array.isArray(kwResearch.informational_keywords)
    ? kwResearch.informational_keywords
    : Array.isArray(seoMeta.informational_keywords)
      ? seoMeta.informational_keywords
      : []
  const commercialAvailable = Boolean(
    kwResearch.commercial_keywords_available ?? seoMeta.commercial_keywords_available ?? (commercialSupporting.length > 0)
  )
  const commercialRelevanceStatus = (
    kwResearch.commercial_relevance_status ||
    seoMeta.commercial_relevance_status ||
    (commercialAvailable ? 'Commercial Keywords Available' : 'Limited Commercial Evidence (Informational Only)')
  )
  const intentSummary = kwResearch.intent_summary || seoMeta.intent_summary || {}
  const intentDistribution = kwResearch.intent_distribution || seoMeta.intent_distribution || {}
  const intentKeys = Object.keys(intentSummary || {}).filter((k) => Array.isArray(intentSummary[k]) && intentSummary[k].length > 0)
  const productHighlights = Array.isArray(seoMeta.product_highlights) ? seoMeta.product_highlights : []
  const suggestedHandle = seoMeta.suggested_handle || ''
  const imageSeo = seoMeta.image_seo || null
  const faqs = Array.isArray(seoMeta.faqs) ? seoMeta.faqs : []
  const faqSchemaNote = seoMeta.faq_schema_note || ''
  const seasonalOpportunities = Array.isArray(seoMeta.seasonal_local_opportunities) ? seoMeta.seasonal_local_opportunities : []
  const missingAttributes = Array.isArray(seoMeta.missing_recommended_attributes) ? seoMeta.missing_recommended_attributes : []
  const hasExtendedSeo = (
    productHighlights.length > 0 ||
    Boolean(imageSeo && (imageSeo.alt_text || imageSeo.filename)) ||
    faqs.length > 0 ||
    seasonalOpportunities.length > 0 ||
    missingAttributes.length > 0
  )
  const statusBadgeTone = (
    researchStatus === 'Trends Research Completed'
      ? 'success'
      : researchStatus === 'Autocomplete Research Completed' || researchStatus === 'Partial Research'
        ? 'info'
        : 'attention'
  )

    const seoScore = seoMeta.seo_score || null
  const scoreTone = (value) => (value >= 90 ? 'success' : value >= 80 ? 'highlight' : 'critical')
  const scoreBadgeTone = (value) => (value >= 90 ? 'success' : value >= 80 ? 'attention' : 'critical')
  const trendingScore = seoMeta.seo_mode === 'trending' ? seoScore?.after?.score ?? null : null
  const blockApprove = trendingScore !== null && trendingScore < 80

// Clean HTML for preview safely
  const stripHtml = (html) => {
    if (!html) return ''
    if (typeof html !== 'string') return String(html || '')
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
            {fieldChips.length > 0 && (
              <InlineStack gap="100" wrap>
                {fieldChips.map((field) => (
                  <Badge key={field} tone="info">
                    {field}
                  </Badge>
                ))}
              </InlineStack>
            )}
          </InlineStack>

          <Divider />

          {/* Generated Product Image Preview (for combined Improve All Catalog Fields) */}
          {(generatedImage || proposal.generated_image_error) && (
            <Box background="bg-surface-secondary" padding="200" borderRadius="100">
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <Text variant="headingXs" as="h4">
                    Generated Product Image (Cloudflare FLUX)
                  </Text>
                  <Badge tone={generatedImage?.shopify_uploaded ? 'success' : 'attention'}>
                    {generatedImage?.shopify_uploaded ? 'Uploaded to Shopify' : 'Pending Approval'}
                  </Badge>
                </InlineStack>
                {proposal.generated_image_error && (
                  <Banner tone="warning">
                    <Text variant="bodySm">{proposal.generated_image_error}</Text>
                  </Banner>
                )}
                {generatedImageUrl && !genPreviewUrl && !genPreviewError && (
                  <InlineStack gap="200" blockAlign="center">
                    <Spinner size="small" />
                    <Text variant="bodyXs" tone="subdued">Loading generated image preview...</Text>
                  </InlineStack>
                )}
                {genPreviewError && (
                  <Banner tone="critical">
                    <Text variant="bodySm">{genPreviewError}</Text>
                  </Banner>
                )}
                {(genPreviewUrl || generatedImage?.shopify_image_url) && (
                  <Box maxWidth="240px">
                    <img
                      src={genPreviewUrl || generatedImage.shopify_image_url}
                      alt={generatedImage?.alt_text || proposal.product_title || 'Generated product image'}
                      width="240"
                    />
                  </Box>
                )}
                {generatedImage?.alt_text && (
                  <Text variant="bodyXs" tone="subdued">
                    <strong>Alt Text:</strong> {generatedImage.alt_text}
                  </Text>
                )}
              </BlockStack>
            </Box>
          )}

          {proposal.downgrade_message && (
            <Banner tone="info">
              <Text variant="bodySm" as="p">
                {proposal.downgrade_message}
              </Text>
            </Banner>
          )}

          {staleNotice && (
            <Banner tone="warning">
              <Text variant="bodySm" as="p">
                {staleNotice}
              </Text>
            </Banner>
          )}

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
            <InlineGrid columns={{ xs: 1, sm: 2 }} gap="300">
              <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                <BlockStack gap="200">
                  <Text variant="headingXs" as="h5" tone="subdued">
                    Current Shopify Image
                  </Text>
                  {currentMedia.url ? (
                    <BlockStack gap="150">
                      <Box
                        background="bg-surface"
                        padding="200"
                        borderRadius="200"
                        borderWidth="025"
                        borderColor="border"
                      >
                        <InlineStack align="center">
                          <Thumbnail
                            source={currentMedia.url}
                            alt={currentMedia.altText || 'Current product image'}
                            size="large"
                          />
                        </InlineStack>
                      </Box>
                      <Text variant="bodyXs" as="p" tone="subdued">
                        Alt: "{currentMedia.altText || 'None'}"
                      </Text>
                    </BlockStack>
                  ) : (
                    <Text variant="bodySm" as="p" tone="subdued">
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
                  <BlockStack gap="150">
                    <Box
                      background="bg-surface"
                      padding="200"
                      borderRadius="200"
                      borderWidth="025"
                      borderColor="border"
                    >
                      <InlineStack align="center">
                        <Thumbnail
                          source={proposedMedia.url || proposedMedia.originalSource}
                          alt={proposedMedia.altText || 'Proposed product image'}
                          size="large"
                        />
                      </InlineStack>
                    </Box>
                    <Text variant="bodyXs" as="p">
                      <strong>Proposed Alt:</strong> "{proposedMedia.altText}"
                    </Text>
                    {fieldReasons.media && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.media}
                      </Text>
                    )}
                  </BlockStack>
                </BlockStack>
              </Box>
            </InlineGrid>
          )}

          {/* 2a. Separate SEO Title Section if applicable */}
          {hasSeoUpdate && (hasSeoTitle || currentValues.seo_title) && (
            <BlockStack gap="150">
              <Text variant="headingXs" as="h5" tone="subdued">
                SEO Search Title
              </Text>
              <InlineGrid columns={{ xs: 1, sm: 2 }} gap="300">
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" as="span" tone="subdued">
                      {isVerified
                        ? `Previous (before approval) (${currentValues.seo_title?.length || 0} chars)`
                        : `Current SEO Title (${currentValues.seo_title?.length || 0} chars)`}
                    </Text>
                    <Text variant="bodySm" as="p" fontWeight="semibold">
                      {currentValues.seo_title || '(Empty — not set in Shopify)'}
                    </Text>
                  </BlockStack>
                </Box>

                <Box background={hasSeoTitle ? 'bg-surface-success' : 'bg-surface-secondary'} padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" as="span" tone={hasSeoTitle ? 'success' : 'subdued'}>
                      {isVerified
                        ? (hasSeoTitle
                            ? `Now live in Shopify (${liveSeoTitle.length} chars)`
                            : 'Now live in Shopify (Unchanged)')
                        : (hasSeoTitle
                            ? `Proposed SEO Title (${proposedSeo.title.length} chars)`
                            : 'Proposed SEO Title (Unchanged)')}
                    </Text>
                    <Text variant="bodySm" as="p" fontWeight="semibold" tone={hasSeoTitle ? 'base' : 'subdued'}>
                      {hasSeoTitle ? (isVerified ? liveSeoTitle : proposedSeo.title) : 'No change proposed (existing title retained)'}
                    </Text>
                    {fieldReasons.seo_title && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.seo_title}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </InlineGrid>
            </BlockStack>
          )}

          {/* 2b. Separate SEO Meta Description Section if applicable */}
          {hasSeoUpdate && (hasSeoDesc || currentValues.seo_description) && (
            <BlockStack gap="150">
              <Text variant="headingXs" as="h5" tone="subdued">
                SEO Meta Description
              </Text>
              <InlineGrid columns={{ xs: 1, sm: 2 }} gap="300">
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" as="span" tone="subdued">
                      {isVerified
                        ? `Previous (before approval) (${currentValues.seo_description?.length || 0} chars)`
                        : `Current Meta Description (${currentValues.seo_description?.length || 0} chars)`}
                    </Text>
                    <Text variant="bodySm" as="p">
                      {currentValues.seo_description || '(Empty — not set in Shopify)'}
                    </Text>
                  </BlockStack>
                </Box>

                <Box background={hasSeoDesc ? 'bg-surface-success' : 'bg-surface-secondary'} padding="300" borderRadius="200">
                  <BlockStack gap="100">
                    <Text variant="bodyXs" as="span" tone={hasSeoDesc ? 'success' : 'subdued'}>
                      {isVerified
                        ? (hasSeoDesc
                            ? `Now live in Shopify (${liveSeoDesc.length} chars)`
                            : 'Now live in Shopify (Unchanged)')
                        : (hasSeoDesc
                            ? `Proposed Meta Description (${proposedSeo.description.length} chars)`
                            : 'Proposed Meta Description (Unchanged)')}
                    </Text>
                    <Text variant="bodySm" as="p" tone={hasSeoDesc ? 'base' : 'subdued'}>
                      {hasSeoDesc ? (isVerified ? liveSeoDesc : proposedSeo.description) : 'No change proposed (existing description retained)'}
                    </Text>
                    {fieldReasons.seo_description && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.seo_description}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </InlineGrid>
            </BlockStack>
          )}

          {hasSeoUpdate && seoMeta.seo_mode && !seoScore?.after && (
            <Text variant="bodySm" as="p" tone="subdued">
              SEO score could not be calculated.
            </Text>
          )}
          {hasSeoUpdate && seoScore && seoScore.after && (
            <Box background="bg-surface-secondary" padding="300" borderRadius="200">
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <Text variant="headingXs" as="h5">
                    SEO Score
                  </Text>
                  <InlineStack gap="150" blockAlign="center" wrap>
                    {isVerified ? (
                      <>
                        <Badge tone={scoreBadgeTone(proposal.verified_score?.score ?? seoScore.after.score)}>
                          <InlineStack gap="100" blockAlign="center" wrap={false}>
                            <span>{`Now live: ${proposal.verified_score?.label || seoScore.after.label}`}</span>
                            <Check size={12} />
                            <span>Verified</span>
                          </InlineStack>
                        </Badge>
                        {(proposal.previous_score?.label || seoScore.before?.label) ? (
                          <Badge tone="read-only">
                            {`Before: ${proposal.previous_score?.label || seoScore.before.label}`}
                          </Badge>
                        ) : null}
                      </>
                    ) : isFailed ? (
                      <>
                        {seoScore.before && seoScore.before.label ? <Badge tone="info">{`Live in Shopify: ${seoScore.before.label}`}</Badge> : null}
                        <Badge tone={scoreBadgeTone(seoScore.after.score)}>
                          {`After this proposal: ${seoScore.after.label}`}
                        </Badge>
                        <Badge tone="critical">Verification failed</Badge>
                      </>
                    ) : (
                      <>
                        {seoScore.before && seoScore.before.label ? <Badge tone="info">{`Live in Shopify: ${seoScore.before.label}`}</Badge> : null}
                        <Badge tone={scoreBadgeTone(seoScore.after.score)}>
                          {`After this proposal: ${seoScore.after.label}`}
                        </Badge>
                      </>
                    )}
                    {seoMeta.seo_mode === 'trending' && <Badge tone="info">Research-enhanced SEO</Badge>}
                    {seoMeta.seo_mode === 'standard' && <Badge>Standard SEO</Badge>}
                  </InlineStack>
                </InlineStack>
                {(() => {
                  const barScore = isVerified && typeof proposal.verified_score?.score === 'number'
                    ? proposal.verified_score.score
                    : seoScore.after.score
                  return <ProgressBar progress={barScore} size="small" tone={scoreTone(barScore)} />
                })()}
              </BlockStack>
            </Box>
          )}

{/* 2c. Keyword Research Evidence Section if applicable */}
          {hasSeoResearch && (
            <Box background="bg-surface-secondary" padding="300" borderRadius="200">
              <BlockStack gap="200">
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <Text variant="headingXs" as="h5">
                    SEO Keyword Research
                  </Text>
                  <InlineStack gap="150" blockAlign="center" wrap>
                    {researchFreshness && (
                      <Badge tone={researchFreshness === 'Live' ? 'success' : 'attention'}>
                        {researchFreshness === 'Live'
                          ? 'Live Research'
                          : researchFreshness === 'Cached'
                            ? `Cached Research${retrievedLabel ? ` · ${retrievedLabel}` : ''}`
                            : 'Fallback Only'}
                      </Badge>
                    )}
                    <Badge tone={commercialAvailable ? 'success' : 'attention'}>
                      {commercialRelevanceStatus}
                    </Badge>
                    <Badge tone={statusBadgeTone}>
                      {researchFreshness === 'Cached' ? `${researchStatus} (cached)` : researchStatus}
                    </Badge>
                  </InlineStack>
                </InlineStack>

                {providersUsed.length > 0 && (
                  <InlineStack gap="150" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      Sources:
                    </Text>
                    {providersUsed.map((src) => (
                      <Badge key={src} tone={src === 'Google Trends' ? 'success' : 'info'}>
                        {src}
                      </Badge>
                    ))}
                  </InlineStack>
                )}

                {primaryKeyword && (
                  <InlineStack gap="200" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      Primary Keyword:
                    </Text>
                    <Badge tone="info">{primaryKeyword}</Badge>
                    {researchAvailable && typeof trendInterest === 'number' && (
                      <Badge tone="read-only">
                        {`Trend interest: ${trendInterest}/100`}
                      </Badge>
                    )}
                    {researchAvailable && isRising && (
                      <Badge tone="success">
                        {risingValue ? `Rising (${risingValue})` : 'Rising Trend'}
                      </Badge>
                    )}
                  </InlineStack>
                )}

                {supportingKeywords.length > 0 && (
                  <InlineStack gap="150" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      {commercialSupporting.length > 0 ? 'Commercial / Supporting Keywords:' : 'Supporting Keywords:'}
                    </Text>
                    {supportingKeywords.slice(0, 4).map((kw) => (
                      <Badge key={kw}>{kw}</Badge>
                    ))}
                  </InlineStack>
                )}

                {informationalKeywords.length > 0 && (
                  <InlineStack gap="150" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      Informational / FAQ Keywords:
                    </Text>
                    {informationalKeywords.slice(0, 4).map((kw) => (
                      <Badge key={kw} tone="read-only">{kw}</Badge>
                    ))}
                  </InlineStack>
                )}

                {longTailKeywords.length > 0 && (
                  <InlineStack gap="150" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      Long-Tail Keywords:
                    </Text>
                    {longTailKeywords.slice(0, 4).map((kw) => (
                      <Badge key={kw} tone="read-only">{kw}</Badge>
                    ))}
                  </InlineStack>
                )}

                {intentKeys.length > 0 && (
                  <InlineStack gap="150" blockAlign="center" wrap>
                    <Text variant="bodyXs" as="span" tone="subdued">
                      Search Intent:
                    </Text>
                    {intentKeys.map((intentName) => (
                      <Badge key={intentName} tone={intentName === 'transactional' || intentName === 'commercial' ? 'success' : 'info'}>
                        {`${intentName}${typeof intentDistribution[intentName] === 'number' ? ` (${intentDistribution[intentName]})` : ''}`}
                      </Badge>
                    ))}
                  </InlineStack>
                )}

                {selectionRationale && (
                  <Text variant="bodyXs" as="p" tone="subdued">
                    <strong>Selection Reason:</strong> {selectionRationale}
                  </Text>
                )}

                {!researchAvailable && researchReason && (
                  <Text variant="bodyXs" as="p" tone="subdued">
                    <strong>Details:</strong> {researchReason}
                  </Text>
                )}

                {(researchSource || researchCountry || retrievedAt) && (
                  <Text variant="bodyXs" as="p" tone="subdued">
                    {[
                      `Providers: ${researchSource}`,
                      researchCountry ? `Country: ${researchCountry}` : null,
                      retrievedAt ? `Researched: ${new Date(retrievedAt).toLocaleDateString()}` : null,
                    ].filter(Boolean).join(' | ')}
                  </Text>
                )}

                {trendingScore !== null && (
                  <Text variant="bodySm" as="p" fontWeight="semibold">
                    {trendingScore >= 90
                      ? 'Excellent: 90+ score reached. Ready to approve.'
                      : trendingScore >= 80
                        ? 'Good: below the 90 target, but you can approve it.'
                        : 'Below 80: approval is off. Please try again.'}
                  </Text>
                )}

                {canAct && onRegenerateTrending && (trendingScore === null || trendingScore < 90) && (
                  <InlineStack align="start" gap="200" wrap>
                    <Button
                      onClick={() => onRegenerateTrending(proposal)}
                      loading={regenerating}
                      disabled={confirming || regenerating}
                    >
                      {trendingScore === null ? 'Improve SEO using trending keywords' : 'Try again for 90+'}
                    </Button>
                  </InlineStack>
                )}

                {hasExtendedSeo && (
                  <details style={{ marginTop: '4px' }}>
                    <summary style={{ cursor: 'pointer', fontSize: '12px', fontWeight: 600 }}>
                      View Highlights, URL Slug, Image SEO, FAQs &amp; Opportunities
                    </summary>
                    <BlockStack gap="200">
                      {suggestedHandle && (
                        <Box paddingBlockStart="150">
                          <Text variant="bodyXs" as="p" tone="subdued">
                            <strong>Suggested URL Slug:</strong> {`/${suggestedHandle} (recommendation only — Shopify handle is not changed automatically)`}
                          </Text>
                        </Box>
                      )}
                      {productHighlights.length > 0 && (
                        <Box paddingBlockStart="200">
                          <BlockStack gap="100">
                            <Text variant="bodyXs" as="p" fontWeight="semibold">
                              Product Highlights
                            </Text>
                            {productHighlights.map((hl, i) => (
                              <Text key={i} variant="bodyXs" as="p" tone="subdued">
                                {`• ${hl}`}
                              </Text>
                            ))}
                          </BlockStack>
                        </Box>
                      )}

                      {imageSeo && (imageSeo.alt_text || imageSeo.filename) && (
                        <BlockStack gap="100">
                          <Text variant="bodyXs" as="p" fontWeight="semibold">
                            Image SEO Suggestions
                          </Text>
                          {imageSeo.alt_text && (
                            <Text variant="bodyXs" as="p" tone="subdued">
                              <strong>Alt Text:</strong> {imageSeo.alt_text}
                            </Text>
                          )}
                          {imageSeo.filename && (
                            <Text variant="bodyXs" as="p" tone="subdued">
                              <strong>Suggested Filename:</strong> {imageSeo.filename}
                            </Text>
                          )}
                          {Array.isArray(imageSeo.keywords) && imageSeo.keywords.length > 0 && (
                            <Text variant="bodyXs" as="p" tone="subdued">
                              <strong>Image Keywords:</strong> {imageSeo.keywords.join(', ')}
                            </Text>
                          )}
                        </BlockStack>
                      )}

                      {faqs.length > 0 && (
                        <BlockStack gap="100">
                          <Text variant="bodyXs" as="p" fontWeight="semibold">
                            Customer FAQs
                          </Text>
                          {faqs.map((faq, i) => (
                            <BlockStack key={i} gap="050">
                              <Text variant="bodyXs" as="p">
                                <strong>Q:</strong> {faq.question}
                              </Text>
                              <Text variant="bodyXs" as="p" tone="subdued">
                                <strong>A:</strong> {faq.answer}
                              </Text>
                            </BlockStack>
                          ))}
                          {faqSchemaNote && (
                            <Text variant="bodyXs" as="p" tone="subdued">
                              <em>{faqSchemaNote}</em>
                            </Text>
                          )}
                        </BlockStack>
                      )}

                      {seasonalOpportunities.length > 0 && (
                        <BlockStack gap="100">
                          <Text variant="bodyXs" as="p" fontWeight="semibold">
                            Seasonal &amp; Local Opportunities
                          </Text>
                          {seasonalOpportunities.map((opp, i) => (
                            <Text key={i} variant="bodyXs" as="p" tone="subdued">
                              {`• ${opp.opportunity}${Array.isArray(opp.keywords) && opp.keywords.length > 0 ? ` (${opp.keywords.join(', ')})` : ''}${opp.note ? ` — ${opp.note}` : ''}`}
                            </Text>
                          ))}
                        </BlockStack>
                      )}

                      {missingAttributes.length > 0 && (
                        <Text variant="bodyXs" as="p" tone="subdued">
                          <strong>Optional Missing Attributes:</strong> {`Not present in Shopify record: ${missingAttributes.join(', ')}.`}
                        </Text>
                      )}
                    </BlockStack>
                  </details>
                )}
              </BlockStack>
            </Box>
          )}

          {/* 3. Description Section if applicable */}
          {updates.descriptionHtml && (
            <BlockStack gap="150">
              <Text variant="headingXs" as="h5" tone="subdued">
                Customer-Facing Product Description
              </Text>
              <InlineGrid columns={{ xs: 1, sm: 2 }} gap="300">
                <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <Text variant="bodyXs" as="span" tone="subdued">
                      {isVerified ? 'Previous (before approval)' : 'Current Description'}
                    </Text>
                    <Text variant="bodySm" as="p" tone="subdued" breakWord>
                      {stripHtml(currentValues.descriptionHtml) || 'Empty (no description in Shopify yet).'}
                    </Text>
                  </BlockStack>
                </Box>

                <Box background="bg-surface-success" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <Text variant="bodyXs" as="span" tone="success">
                      {isVerified ? 'Now live in Shopify' : 'Proposed Description'}
                    </Text>
                    <Text variant="bodySm" as="p" breakWord>
                      {stripHtml(isVerified ? liveDescriptionHtml : updates.descriptionHtml)}
                    </Text>
                    {fieldReasons.descriptionHtml && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        <strong>Reason:</strong> {fieldReasons.descriptionHtml}
                      </Text>
                    )}
                  </BlockStack>
                </Box>
              </InlineGrid>
            </BlockStack>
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
                    {updates.tags.map((tag) =>
                      customTagKeys.has(String(tag).toLowerCase()) && canAct && onRemoveCustomTag ? (
                        <Tag key={tag} onRemove={() => onRemoveCustomTag(tag)}>
                          {tag}
                        </Tag>
                      ) : (
                        <Badge key={tag} tone="info">
                          {tag}
                        </Badge>
                      ))}
                  </InlineStack>
                )}
              </InlineStack>
            </Box>
          )}

          {updates.tags && canAct && onAddCustomTags && (
            <>
              <InlineStack>
                <Button onClick={() => setTagModalOpen(true)} disabled={confirming}>
                  Add custom tags
                </Button>
              </InlineStack>
              <Modal
                open={tagModalOpen}
                onClose={() => setTagModalOpen(false)}
                title="Add custom tags"
                primaryAction={{
                  content: 'Add tags',
                  onAction: submitCustomTags,
                  loading: tagSaving,
                  disabled: !tagText.trim(),
                }}
                secondaryActions={[{ content: 'Cancel', onAction: () => setTagModalOpen(false) }]}
              >
                <Modal.Section>
                  <TextField
                    label="Tags"
                    value={tagText}
                    onChange={setTagText}
                    autoComplete="off"
                    helpText="Separate multiple tags with commas."
                    error={tagError || undefined}
                  />
                </Modal.Section>
              </Modal>
            </>
          )}

          {/* 4b. Companion proposals (category, alt text) and keyword use */}
          {(() => {
            const comp = proposal.companion_proposals || {}
            const catPlan = comp.category || null
            const altPlan = comp.alt_text || null
            const catRes = proposal.category_result || null
            const altRes = proposal.alt_text_result || null
            const resultBadge = (r, pendingLabel) => {
              if (!r) return <Badge tone="info">{pendingLabel}</Badge>
              const st = String(r.status || '').toLowerCase()
              if (r.verified === true || st === 'verified') return <Badge tone="success">Verified in Shopify</Badge>
              if (st === 'failed' || st === 'verification_failed') return <Badge tone="critical">Failed</Badge>
              return <Badge tone="attention">Needs verification</Badge>
            }
            const rawKeywordCounts =
              (isVerified && proposal.verified_score?.keyword_counts) ||
              seoMeta.keyword_counts ||
              seoScore?.after?.evaluated?.keyword_counts ||
              null
            const matchedMap = rawKeywordCounts?.matched_keywords || {}
            const keywordFields = [
              { key: 'seo_title', label: 'SEO title' },
              { key: 'meta_description', label: 'Meta description' },
              { key: 'description', label: 'Description' },
              { key: 'tags', label: 'Tags' },
            ]
            const availableKeywordChips = rawKeywordCounts
              ? keywordFields.filter(({ key }) => typeof rawKeywordCounts[key] === 'number')
              : []
            const showKw = hasSeoUpdate || hasSeoResearch || availableKeywordChips.length > 0
            if (!catPlan && !altPlan && !showKw) return null
            return (
              <BlockStack gap="200">
                {catPlan && (
                  <Box background="bg-surface-secondary" padding="200" borderRadius="100">
                    <BlockStack gap="100">
                      <InlineStack gap="200" blockAlign="center" wrap>
                        <Text variant="bodySm" as="span">
                          <strong>Category:</strong> {`${catPlan.current || 'Uncategorized'} to ${catPlan.proposed || ''}`}
                        </Text>
                        {resultBadge(catRes, 'Applied with approval')}
                      </InlineStack>
                      {catPlan.reason && (
                        <Text variant="bodyXs" as="p" tone="subdued">
                          <strong>Reason:</strong> {catPlan.reason}
                        </Text>
                      )}
                      {catRes && catRes.verified !== true && catRes.message && (
                        <Text variant="bodyXs" as="p" tone="subdued">{catRes.message}</Text>
                      )}
                    </BlockStack>
                  </Box>
                )}
                {altPlan && (
                  <Box background="bg-surface-secondary" padding="200" borderRadius="100">
                    <BlockStack gap="100">
                      <InlineStack gap="200" blockAlign="center" wrap>
                        <Text variant="bodySm" as="span">
                          <strong>Image alt text:</strong> {`${altPlan.image_count || 0} image(s) without alt text`}
                        </Text>
                        {resultBadge(altRes, 'Applied with approval')}
                      </InlineStack>
                      {(altPlan.images || []).slice(0, 3).map((img, i) => (
                        <Text key={i} variant="bodyXs" as="p" tone="subdued">{`Proposed: ${img.proposed_alt}`}</Text>
                      ))}
                      {altRes && altRes.verified !== true && altRes.message && (
                        <Text variant="bodyXs" as="p" tone="subdued">{altRes.message}</Text>
                      )}
                    </BlockStack>
                  </Box>
                )}
                {showKw && (
                  <Box background="bg-surface-secondary" padding="200" borderRadius="100">
                    <InlineStack gap="200" blockAlign="center" wrap>
                      <Text variant="bodySm" as="span"><strong>Keyword use:</strong></Text>
                      {availableKeywordChips.length > 0 ? (
                        availableKeywordChips.map(({ key, label }) => {
                          const count = rawKeywordCounts[key]
                          const matched = Array.isArray(matchedMap[key]) ? matchedMap[key] : []
                          const tooltipContent = matched.length > 0
                            ? `Matched keywords: ${matched.join(', ')}`
                            : 'No researched keywords matched in this field'
                          return (
                            <Tooltip key={key} content={tooltipContent}>
                              <span>
                                <Badge tone={count > 0 ? 'success' : 'attention'}>
                                  {`${label}: ${count}`}
                                </Badge>
                              </span>
                            </Tooltip>
                          )
                        })
                      ) : (
                        <Badge tone="read-only">Keyword count unavailable</Badge>
                      )}
                    </InlineStack>
                  </Box>
                )}
              </BlockStack>
            )
          })()}

          {/* 6. Unified Fix All extras: Shopify category and image alt text (applied by the same approval) */}
          {(() => {
            const catProposedName =
              proposal.category_proposal?.proposed?.fullName ||
              proposal.category_proposal?.proposed?.name ||
              (typeof proposal.category_proposal?.proposed === 'string' ? proposal.category_proposal.proposed : '')
            return (catProposedName || (proposal.alt_text_proposals || []).length > 0) && (
            <Box background="bg-surface-secondary" padding="200" borderRadius="100">
              <BlockStack gap="200">
                {catProposedName && (
                  <BlockStack gap="100">
                    <InlineStack align="space-between" blockAlign="center" wrap>
                      <Text variant="headingXs" as="h4">Product Category</Text>
                      <Badge tone={proposal.extras_result?.category?.verified ? 'success' : 'attention'}>
                        {proposal.extras_result?.category?.verified ? 'Verified on Shopify' : 'Pending Approval'}
                      </Badge>
                    </InlineStack>
                    <InlineGrid columns={{ xs: 1, md: 2 }} gap="200">
                      <Text variant="bodySm" as="p" tone="subdued">
                        <strong>Current:</strong> {proposal.category_proposal.current?.fullName || 'Uncategorized'}
                      </Text>
                      <Text variant="bodySm" as="p">
                        <strong>Proposed:</strong> {catProposedName}
                      </Text>
                    </InlineGrid>
                    {proposal.category_proposal.reason && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        <strong>Reason:</strong> {proposal.category_proposal.reason}
                      </Text>
                    )}
                  </BlockStack>
                )}
                {(proposal.alt_text_proposals || []).map((altProposal, altIdx) => (
                  <BlockStack gap="100" key={altProposal.proposal_id || altIdx}>
                    <InlineStack align="space-between" blockAlign="center" wrap>
                      <Text variant="headingXs" as="h4">Image Alt Text</Text>
                      <Badge tone={(proposal.extras_result?.alt_text || []).some((r) => r.verified) ? 'success' : 'attention'}>
                        {(proposal.extras_result?.alt_text || []).some((r) => r.verified) ? 'Verified on Shopify' : 'Pending Approval'}
                      </Badge>
                    </InlineStack>
                    {(altProposal.images || []).slice(0, 3).map((img, idx) => (
                      <Text key={img.media_id || idx} variant="bodySm" as="p">
                        <strong>Image {idx + 1}:</strong> {img.proposed_alt}
                      </Text>
                    ))}
                    {(altProposal.images || []).length > 3 && (
                      <Text variant="bodyXs" as="p" tone="subdued">
                        {`+${altProposal.images.length - 3} more image(s)`}
                      </Text>
                    )}
                  </BlockStack>
                ))}
              </BlockStack>
            </Box>
            )
          })()}

          {(proposal.extras_notes || []).length > 0 && isPending && (
            <Banner tone="info">
              <Text variant="bodySm" as="p">{proposal.extras_notes.join(' ')}</Text>
            </Banner>
          )}

          {superseded && isPending && (
            <Banner tone="info">
              <Text variant="bodySm" as="p">
                Updated below — use the newest card to apply to Shopify.
              </Text>
            </Banner>
          )}
          {/* Action Gate */}
          {canAct && onConfirm && (() => {
            const requiresSeparateApproval = Boolean(
              proposal.requires_separate_approval ||
              proposal.seo_metadata?.requires_separate_approval
            )
            const validationWarnings = Array.isArray(proposal.validation_warnings)
              ? proposal.validation_warnings
              : (Array.isArray(proposal.seo_metadata?.validation_warnings)
                  ? proposal.seo_metadata.validation_warnings
                  : [])
            const identityBlocked = requiresSeparateApproval && !identityConfirmed
            return (
              <>
                <Divider />

          {staleNotice && (
            <Banner tone="warning">
              <Text variant="bodySm" as="p">
                {staleNotice}
              </Text>
            </Banner>
          )}
                {requiresSeparateApproval && (
                  <Banner tone="warning" title="Explicit confirmation required">
                    <BlockStack gap="200">
                      <Text variant="bodySm" as="p">
                        {validationWarnings.length > 0
                          ? validationWarnings.join(' ')
                          : 'This SEO proposal changes product title/identity tokens and requires separate confirmation.'}
                      </Text>
                      <Checkbox
                        label="I confirm this SEO update accurately represents the product."
                        checked={identityConfirmed}
                        onChange={setIdentityConfirmed}
                      />
                    </BlockStack>
                  </Banner>
                )}
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <Text variant="bodyXs" tone="subdued">
                    Safety Gate: Changes are only committed to Shopify if you approve.
                  </Text>
                  <InlineStack gap="200" wrap>
                    <Button
                      variant="primary"
                      tone="success"
                      onClick={() => onConfirm(taskId || proposal.task_id, true, proposal.proposal_id, null, identityConfirmed)}
                      loading={confirming}
                      disabled={confirming || blockApprove || identityBlocked}
                    >
                      {proposal.improvement_type === 'combined' || generatedImage || proposal.category_proposal || (proposal.alt_text_proposals || []).length > 0
                        ? 'Approve & Apply All to Shopify'
                        : 'Approve & Apply to Shopify'}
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
            )
          })()}

          
{isVerified && (
            <Box background="bg-surface-success" padding="200" borderRadius="100">
              <InlineStack gap="150" blockAlign="center" wrap={false}>
                <Check size={14} />
                <Text variant="bodySm" as="span" tone="success">
                  Proposal approved and verified on live Shopify catalog.
                </Text>
              </InlineStack>
            </Box>
          )}

          {isApprovedOnly && (
            <Box background="bg-surface-info" padding="200" borderRadius="100">
              <InlineStack gap="150" blockAlign="center" wrap={false}>
                <Check size={14} />
                <Text variant="bodySm" as="span" tone="base">
                  Proposal approved. Applying and verifying changes with Shopify...
                </Text>
              </InlineStack>
            </Box>
          )}

          {isFailed && (
            <Box background="bg-surface-critical" padding="200" borderRadius="100">
              <InlineStack gap="150" blockAlign="center" wrap={false}>
                <X size={14} />
                <Text variant="bodySm" as="span" tone="critical">
                  {proposal.error || 'Verification failed. Proposed changes could not be confirmed on live Shopify.'}
                </Text>
              </InlineStack>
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

export function ProposalCard(props) {
  const { proposal, onRegenerateTrending, onConfirm, confirming = false } = props
  const [saved, setSaved] = useState(null)
  const [regenerating, setRegenerating] = useState(false)
  const [checkingVersion, setCheckingVersion] = useState(false)
  const [staleNotice, setStaleNotice] = useState(null)

  const proposalId = proposal?.proposal_id || null
  const lc = (proposal?.lifecycle_status || '').toLowerCase()
  const st = (proposal?.status || '').toLowerCase()
  const ap = (proposal?.approval_status || '').toLowerCase()
  const looksVerified =
    lc === 'verified' || st === 'verified' || Boolean(proposal?.verified) || Boolean(proposal?.verified_at)
  const looksFailed = ['verification_failed', 'failed'].includes(lc) || ['verification_failed', 'failed'].includes(st)
  const looksInFlight =
    !looksVerified &&
    !looksFailed &&
    (ap === 'approved' || ['approved', 'applying', 'applied', 'mutation_completed'].includes(lc) || st === 'applied')

  let mode = ''
  if (looksVerified && !proposal?.verified_score) mode = 'score'
  else if (looksFailed) mode = 'failed'
  else if (looksInFlight) mode = 'inflight'
  const lookupId = proposalId

  useEffect(() => {
    let active = true
    let timer = null
    setSaved(null)
    setStaleNotice(null)
    if (!lookupId) return undefined
    const delays = mode === 'failed'
      ? [0]
      : mode === 'inflight'
        ? [0, 2000, 5000, 10000]
        : mode === 'score'
          ? [0, 1500, 4000, 9000]
          : [0]
    const attempt = (i) => {
      const retry = () => {
        if (active && i + 1 < delays.length) timer = setTimeout(() => attempt(i + 1), delays[i + 1])
      }
      getDescriptionProposal(lookupId)
        .then((res) => {
          if (!active) return
          const rec = res?.proposal || res || {}
          const recState = String(rec.lifecycle_status || rec.status || '').toLowerCase()
          const verified = recState === 'verified' || rec.verification_result === 'matched' || Boolean(rec.verified_at)
          let score = rec.verified_score || rec.seo_metadata?.verified_score || null
          if (score && !score.label && typeof score.score === 'number') {
            score = { ...score, label: `${score.score}/100` }
          }
          let prevScore = rec.previous_score || null
          if (prevScore && !prevScore.label && typeof prevScore.score === 'number') {
            prevScore = { ...prevScore, label: `${prevScore.score}/100` }
          }
          if (rec.proposal_id || verified || score) {
            setSaved({
              dbProposal: rec.proposal_id ? rec : null,
              verified,
              score,
              previous_score: prevScore,
              updated_product: rec.updated_product || null,
              field_results: rec.field_results || null,
              verified_at: rec.verified_at || null,
              verification_result: rec.verification_result || null,
            })
          }
          const done = !mode ? true : mode === 'score' ? Boolean(score) : verified
          if (!done) retry()
        })
        .catch((err) => {
          if (err?.status === 404) return
          retry()
        })
    }
    attempt(0)
    return () => {
      active = false
      if (timer) clearTimeout(timer)
    }
  }, [lookupId, mode, proposal?.proposal_version, proposal?.updated_at])

  let mergedProposal = proposal
  if (proposal && saved) {
    const dbRec = saved.dbProposal || {}
    const takeScore = saved.score && !proposal.verified_score && (looksVerified || saved.verified)
    const takeVerified = saved.verified && !looksVerified
    mergedProposal = {
      ...proposal,
      ...(dbRec.proposal_id
        ? {
            proposal_version: dbRec.proposal_version ?? proposal.proposal_version,
            updated_at: dbRec.updated_at ?? proposal.updated_at,
            approval_status: dbRec.approval_status ?? proposal.approval_status,
            lifecycle_status: dbRec.lifecycle_status ?? proposal.lifecycle_status,
            current_values: dbRec.current_values ?? proposal.current_values,
            proposed_updates: dbRec.proposed_updates ?? proposal.proposed_updates,
            custom_tags: dbRec.custom_tags ?? proposal.custom_tags,
            field_reasons: dbRec.field_reasons ?? proposal.field_reasons,
            seo_metadata: dbRec.seo_metadata ?? proposal.seo_metadata,
            keyword_research: dbRec.keyword_research ?? proposal.keyword_research,
            explanations: dbRec.explanations ?? proposal.explanations,
            ...(proposal.downgrade_message ? { downgrade_message: proposal.downgrade_message } : {}),
          }
        : {}),
      ...(takeScore ? { verified_score: saved.score } : {}),
      ...(saved.previous_score && !proposal.previous_score ? { previous_score: saved.previous_score } : {}),
      ...(saved.updated_product && !proposal.updated_product ? { updated_product: saved.updated_product } : {}),
      ...(saved.field_results && !proposal.field_results ? { field_results: saved.field_results } : {}),
      ...(takeVerified
        ? {
            lifecycle_status: 'verified',
            status: 'verified',
            verified: true,
            verified_at: saved.verified_at || proposal.verified_at || new Date().toISOString(),
            verification_result: saved.verification_result || 'matched',
          }
        : {}),
    }
  }

  const handleConfirm = onConfirm
    ? async (tId, approved, pId, pIds, confirmIdChange) => {
        if (approved && proposalId) {
          setCheckingVersion(true)
          setStaleNotice(null)
          try {
            const res = await getDescriptionProposal(proposalId)
            const rec = res?.proposal || res || null
            if (rec && rec.proposal_id) {
              const cardVer = Number(mergedProposal?.proposal_version || 1)
              const dbVer = Number(rec.proposal_version || 1)
              const cardUpd = mergedProposal?.updated_at ? String(mergedProposal.updated_at) : null
              const dbUpd = rec.updated_at ? String(rec.updated_at) : null
              if (dbVer !== cardVer || (cardUpd && dbUpd && cardUpd !== dbUpd)) {
                setSaved((prev) => ({
                  ...(prev || {}),
                  dbProposal: rec,
                }))
                setStaleNotice('Proposal was updated in the database. Card refreshed to the latest version — please review and approve again.')
                return
              }
            }
          } catch {
            // Backend also enforces proposal_version check
          } finally {
            setCheckingVersion(false)
          }
        }
        return onConfirm(tId, approved, pId, pIds, confirmIdChange, mergedProposal?.proposal_version ?? 1)
      }
    : undefined

  const handleAddCustomTags = async (tagList) => {
    await addCustomProposalTags(proposalId, tagList)
    const fresh = await getDescriptionProposal(proposalId)
    const rec = fresh?.proposal || fresh || null
    if (rec && rec.proposal_id) {
      setSaved((prev) => ({ ...(prev || {}), dbProposal: rec }))
    }
  }

  const handleRemoveCustomTag = async (tag) => {
    await removeCustomProposalTag(proposalId, tag)
    const fresh = await getDescriptionProposal(proposalId)
    const rec = fresh?.proposal || fresh || null
    if (rec && rec.proposal_id) {
      setSaved((prev) => ({ ...(prev || {}), dbProposal: rec }))
    }
  }

  const handleRegenerate = onRegenerateTrending
    ? async (p, regenMode) => {
        setRegenerating(true)
        try {
          await onRegenerateTrending(p, regenMode)
        } finally {
          setRegenerating(false)
        }
      }
    : undefined

  return (
    <ProposalCardInner
      {...props}
      proposal={mergedProposal}
      onConfirm={handleConfirm}
      confirming={confirming || regenerating || checkingVersion}
      regenerating={regenerating}
      staleNotice={staleNotice}
      onAddCustomTags={proposalId ? handleAddCustomTags : undefined}
      onRemoveCustomTag={proposalId ? handleRemoveCustomTag : undefined}
      onRegenerateTrending={handleRegenerate}
    />
  )
}

export default ProposalCard
