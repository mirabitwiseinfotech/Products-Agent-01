import { useEffect, useState } from 'react'
import { Avatar, Badge, Banner, BlockStack, Box, Button, Card, IndexTable, InlineStack, Text, Thumbnail } from '@shopify/polaris'
import { ArrowRight, Bot, Trash2 } from 'lucide-react'
import { getApprovedChangesSummary } from '../../services/api'
import TaskStatus from './TaskStatus'
import ProposalCard from './ProposalCard'
import ImageProposalCard from './ImageProposalCard'
import AuditSummaryCard from './AuditSummaryCard'
import MissingProductsCard from './MissingProductsCard'
import CategoryProposalCard from './CategoryProposalCard'
import AltTextProposalCard from './AltTextProposalCard'
import ProductReportCard from './ProductReportCard'
import BulkReportCard from './BulkReportCard'
import MarkdownRenderer from './MarkdownRenderer'
import GeneratedImagePreview from './GeneratedImagePreview'

const APPROVED_TABLE_PAGE_SIZE = 10

const FIELD_DISPLAY_LABELS = {
  seo: 'SEO',
  seo_title: 'SEO',
  seo_description: 'SEO',
  'seo.title': 'SEO',
  'seo.description': 'SEO',
  descriptionhtml: 'Description',
  description: 'Description',
  title: 'Title',
  tags: 'Tags',
  producttype: 'Product Type',
  media: 'Media',
  image: 'Media',
  images: 'Media',
}

function formatApprovedFieldsLabel(row) {
  const rawFields = Array.isArray(row?.updated_fields) && row.updated_fields.length > 0
    ? row.updated_fields
    : Object.keys(row?.proposed_updates || {}).length > 0
      ? Object.keys(row.proposed_updates)
      : Array.isArray(row?.target_fields) && row.target_fields.length > 0
        ? row.target_fields
        : row?.improvement_type
          ? [row.improvement_type]
          : []

  const labels = []
  const seen = new Set()
  for (const field of rawFields) {
    if (!field) continue
    const key = String(field).trim().toLowerCase()
    const mapped =
      FIELD_DISPLAY_LABELS[key] ||
      (key.startsWith('seo.') ? 'SEO' : String(field).replaceAll('_', ' ').replace(/\b\w/g, (c) => c.toUpperCase()))
    if (!seen.has(mapped)) {
      seen.add(mapped)
      labels.push(mapped)
    }
  }
  return labels.length > 0 ? labels.join(', ') : 'Catalog'
}

function getApprovedStatusDisplay(row) {
  const approval = String(row?.approval_status || '').trim().toLowerCase()
  const lifecycle = String(row?.lifecycle_status || '').trim().toLowerCase()
  const verResult = String(row?.verification_result || '').trim().toLowerCase()
  const verStatus = String(row?.verification_status || '').trim().toLowerCase()
  const status = String(row?.status || '').trim().toLowerCase()
  const errorText = row?.verification_error || row?.mutation_error || row?.error || ''

  const isFailed =
    approval === 'verification_failed' ||
    approval === 'failed' ||
    lifecycle === 'verification_failed' ||
    lifecycle === 'failed' ||
    verResult === 'mismatch' ||
    verStatus === 'failed' ||
    verStatus === 'verification_failed' ||
    ((status === 'failed' || status === 'verification_failed') && approval !== 'approved')

  if (isFailed) {
    return {
      category: 'failed',
      tone: 'critical',
      label: row?.status_label || 'Failed',
      shopifyResult: row?.shopify_result || errorText || 'Verification failed',
    }
  }

  const isVerificationRequired =
    approval === 'verification_required' ||
    lifecycle === 'verification_required' ||
    verResult === 'unverified' ||
    verStatus === 'verification_required'

  if (isVerificationRequired) {
    return {
      category: 'verification_required',
      tone: 'warning',
      label: row?.status_label || 'Verification required',
      shopifyResult: row?.shopify_result || errorText || 'Verification required',
    }
  }

  const isVerified =
    lifecycle === 'verified' ||
    verResult === 'matched' ||
    verStatus === 'verified' ||
    row?.verified === true ||
    (approval === 'approved' && Boolean(row?.verified_at))

  if (isVerified) {
    return {
      category: 'verified',
      tone: 'success',
      label: row?.status_label || 'Verified',
      shopifyResult: row?.shopify_result || 'Successfully applied',
    }
  }

  return {
    category: 'approved_not_verified',
    tone: 'attention',
    label: row?.status_label || 'Approved (not verified)',
    shopifyResult:
      row?.shopify_result ||
      (approval === 'applied' || lifecycle === 'applied' || lifecycle === 'mutation_completed'
        ? 'Applied in Shopify (not verified)'
        : 'Approved — not yet verified in Shopify'),
  }
}

export function ChatMessage({
  message,
  onConfirmTask,
  onNextBatch,
  onRetryBatch,
  confirming = false,
  nextBatchLoading = false,
  loading = false,
  onSendMessage,
  onViewReport,
  onBulkReport,
  onDeleteMessage,
  supersededIds,
  verifiedProductIds = null,
}) {
  const [approvedPage, setApprovedPage] = useState(1)
  const isMerchant = message.role === 'merchant' || message.role === 'user'
  const baseResult = message.result || {}
  const isApprovedChangesStatus = !isMerchant && baseResult.task_type === 'approved_changes_status'
  const [liveSummaryResult, setLiveSummaryResult] = useState(null)

  useEffect(() => {
    setApprovedPage(1)
  }, [message?.id])

  useEffect(() => {
    if (!isApprovedChangesStatus) return undefined
    let cancelled = false
    getApprovedChangesSummary()
      .then((fresh) => {
        if (!cancelled && fresh && fresh.task_type === 'approved_changes_status') {
          setLiveSummaryResult(fresh)
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [isApprovedChangesStatus])

  if (isMerchant) {
    return (
      <InlineStack align="end">
        <Box maxWidth="80%">
          <InlineStack gap="200" blockAlign="center" wrap={false}>
            {typeof onDeleteMessage === 'function' && (
              <Button
                variant="plain"
                icon={<Trash2 size={14} />}
                onClick={() => onDeleteMessage(message)}
                accessibilityLabel="Delete message"
                tone="critical"
              />
            )}
            <Box
              background="bg-fill-success"
              color="text-success-on-bg-fill"
              padding="300"
              borderRadius="300"
              shadow="100"
            >
              <Text variant="bodyMd" as="p" breakWord>
                {message.content}
              </Text>
            </Box>
            <Avatar initials="M" name="Merchant" size="sm" />
          </InlineStack>
        </Box>
      </InlineStack>
    )
  }

  // Agent Message
  const result = (isApprovedChangesStatus && liveSummaryResult) ? liveSummaryResult : baseResult
  const proposals = result.task_type === 'missing_category'
    ? []
    : (result.proposals || (result.current_proposal_id ? [result] : []))
  const hasInlineProposal =
    (result.requires_merchant_approval && message.taskId) ||
    proposals.length > 0

  // Approved Changes Table (Polaris)
  const approvedProposals = Array.isArray(result.approved_proposals)
    ? result.approved_proposals
    : []

  // Dedicated Report Message (Individual or Bulk)
  const isBulkInspectionReport =
    result.type === 'bulk_inspection_report' ||
    result.report_type === 'bulk_inspection_report' ||
    Boolean(result.categories && result.audit_scope)
  const isReportMessage =
    isBulkInspectionReport ||
    result.report_type === 'bulk_report' ||
    result.report_type === 'individual_report' ||
    Boolean(result.audit) ||
    Boolean(result.report_markdown && (result.products_audited !== undefined || result.confirmed_issues_count !== undefined))

  // Research permission: task is awaiting the merchant to allow or deny external research
  const isAwaitingResearchPermission =
    message.status === 'awaiting_research_permission' &&
    message.taskId &&
    !hasInlineProposal

  const auditSummary = result.audit_summary
  const isCatalogAuditTask =
    !result.task_type ||
    result.task_type === 'catalog_audit' ||
    result.task_type === 'audit_catalog'
  const showAuditSummary =
    Boolean(auditSummary) &&
    !hasInlineProposal &&
    !isApprovedChangesStatus &&
    isCatalogAuditTask &&
    result.task_type !== 'catalog_issue_filter' &&
    result.task_type !== 'improve_catalog'
  const isProductSelectionChoice =
    (result.task_type === 'product_selection' || message.status === 'awaiting_product_selection') &&
    Array.isArray(result.description_candidates) &&
    result.description_candidates.length > 0 &&
    !hasInlineProposal
  const missingCandidates = isReportMessage
    ? []
    : (result.candidates ||
      result.description_candidates ||
      result.audit_results ||
      result.results ||
      [])
  const hasMissingCandidates =
    Array.isArray(missingCandidates) &&
    missingCandidates.length > 0 &&
    !hasInlineProposal &&
    !isApprovedChangesStatus &&
    !isReportMessage &&
    !isProductSelectionChoice

  const approvedRowsMeta = isApprovedChangesStatus
    ? approvedProposals.map((row) => ({
      row,
      statusInfo: getApprovedStatusDisplay(row),
    }))
    : []

  const approvalSummary = result.approval_summary || {}
  const productApprovedCount =
    approvalSummary.product_approved ?? approvalSummary.total_approved ?? result.approved_count ?? approvedRowsMeta.length
  const productVerifiedAppliedCount =
    approvalSummary.product_verified_applied ??
    approvalSummary.verified_applied ??
    result.verified_count ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'verified').length
  const uniqueProductsUpdatedCount =
    approvalSummary.unique_products_updated ?? productVerifiedAppliedCount
  const productPendingCount =
    approvalSummary.product_pending ?? approvalSummary.pending_approval ?? result.pending_count ?? 0
  const productRejectedCount =
    approvalSummary.product_rejected ?? result.rejected_count ?? 0
  const productFailedCount =
    approvalSummary.product_failed ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'failed').length
  const collectionApprovedCount = approvalSummary.collection_approved ?? 0
  const collectionVerifiedAppliedCount = approvalSummary.collection_verified_applied ?? 0
  const uniqueCollectionsUpdatedCount = approvalSummary.unique_collections_updated ?? 0
  const collectionFailedCount = approvalSummary.collection_failed ?? 0
  const collectionVerificationRequiredCount = approvalSummary.collection_verification_required ?? 0
  const totalVerifiedFieldUpdatesCount =
    approvalSummary.total_verified_field_updates ??
    (productVerifiedAppliedCount + collectionVerifiedAppliedCount)
  const verificationRequiredCount =
    approvalSummary.verification_required_count ??
    result.verification_required_count ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'verification_required').length
  const approvedNotVerifiedCount =
    approvalSummary.approved_not_verified ??
    result.unverified_count ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'approved_not_verified').length

  const totalApprovedPages = Math.max(
    1,
    Math.ceil(approvedRowsMeta.length / APPROVED_TABLE_PAGE_SIZE)
  )
  const safeApprovedPage = Math.min(approvedPage, totalApprovedPages)
  const approvedStartIdx = (safeApprovedPage - 1) * APPROVED_TABLE_PAGE_SIZE
  const approvedEndIdx = Math.min(
    approvedStartIdx + APPROVED_TABLE_PAGE_SIZE,
    approvedRowsMeta.length
  )
  const paginatedApprovedRows = approvedRowsMeta.slice(approvedStartIdx, approvedEndIdx)

  const singleSeoProposal =
    hasInlineProposal &&
    proposals.length === 1 &&
    proposals[0] &&
    proposals[0].approval_status !== 'failed' &&
    Boolean(proposals[0].proposed_updates?.seo) &&
    (proposals[0].improvement_type === 'seo' ||
      (Array.isArray(proposals[0].target_fields) &&
        proposals[0].target_fields.length === 1 &&
        proposals[0].target_fields[0] === 'seo'))

  const displayContent = singleSeoProposal
    ? `I've prepared the SEO improvement proposal for ${proposals[0].product_title || 'this product'}. Please review the proposed changes below.`
    : String(message.content || '')

  const messageLines = displayContent.split('\n')

  return (
    <InlineStack align="start">
      <Box width="100%">
        <InlineStack gap="300" blockAlign="start" wrap={false}>
          {/* Agent Avatar */}
          <Box
            background="bg-fill-success"
            color="text-success-on-bg-fill"
            padding="200"
            borderRadius="full"
            shadow="100"
          >
            <Bot size={18} />
          </Box>

          {/* Message Bubble & Content */}
          <Box width="100%">
            <Card padding="400">
              <BlockStack gap="300">
                <InlineStack align="space-between" blockAlign="center" wrap>
                  <InlineStack gap="200" blockAlign="center">
                    <Text variant="headingSm" as="span">
                      Shopify Agent
                    </Text>
                    <Badge tone="success">Verified AI</Badge>
                  </InlineStack>
                  <InlineStack gap="200" blockAlign="center">
                    {message.status && (
                      <TaskStatus status={message.status} taskType={result.task_type} />
                    )}

                  </InlineStack>
                </InlineStack>

                {isApprovedChangesStatus ? (
                  <BlockStack gap="300">
                    <Text variant="bodyMd" as="p" breakWord>
                      {approvedRowsMeta.length > 0 || collectionVerifiedAppliedCount > 0
                        ? `${productApprovedCount} product proposal${productApprovedCount === 1 ? '' : 's'} approved (${uniqueProductsUpdatedCount} unique product${uniqueProductsUpdatedCount === 1 ? '' : 's'} verified) and ${collectionVerifiedAppliedCount} collection field update${collectionVerifiedAppliedCount === 1 ? '' : 's'} verified across ${uniqueCollectionsUpdatedCount} collection${uniqueCollectionsUpdatedCount === 1 ? '' : 's'}.`
                        : (message.content || 'No product or collection changes have been approved or applied in Shopify yet.')}
                    </Text>

                    <Box
                      background="bg-surface-secondary"
                      padding="300"
                      borderRadius="200"
                    >
                      <BlockStack gap="200">
                        <InlineStack align="space-between" blockAlign="center" wrap>
                          <Text variant="headingXs" as="h4">
                            Approved Changes Summary
                          </Text>
                          <Badge tone="success">
                            {`Verified field updates: ${totalVerifiedFieldUpdatesCount}`}
                          </Badge>
                        </InlineStack>

                        <Text variant="bodySm" as="p" tone="subdued">
                          Product SEO changes
                        </Text>
                        <InlineStack gap="200" wrap blockAlign="center">
                          <Badge tone="info">
                            {`Approved: ${productApprovedCount}`}
                          </Badge>
                          <Badge tone="success">
                            {`Verified and applied: ${productVerifiedAppliedCount}`}
                          </Badge>
                          <Badge tone="success">
                            {`Unique products updated: ${uniqueProductsUpdatedCount}`}
                          </Badge>
                          {approvedNotVerifiedCount > 0 && (
                            <Badge tone="attention">
                              {`Approved (not verified): ${approvedNotVerifiedCount}`}
                            </Badge>
                          )}
                          <Badge tone={productPendingCount > 0 ? 'warning' : 'read-only'}>
                            {`Pending approval: ${productPendingCount}`}
                          </Badge>
                          <Badge tone={productRejectedCount > 0 ? 'attention' : 'read-only'}>
                            {`Rejected: ${productRejectedCount}`}
                          </Badge>
                          <Badge tone={productFailedCount > 0 ? 'critical' : 'read-only'}>
                            {`Failed: ${productFailedCount}`}
                          </Badge>
                        </InlineStack>

                        <Text variant="bodySm" as="p" tone="subdued">
                          Collection SEO changes
                        </Text>
                        <InlineStack gap="200" wrap blockAlign="center">
                          <Badge tone="info">
                            {`Approved audits: ${collectionApprovedCount}`}
                          </Badge>
                          <Badge tone="success">
                            {`Verified and applied: ${collectionVerifiedAppliedCount}`}
                          </Badge>
                          <Badge tone="success">
                            {`Unique collections updated: ${uniqueCollectionsUpdatedCount}`}
                          </Badge>
                          <Badge tone={collectionFailedCount > 0 ? 'critical' : 'read-only'}>
                            {`Failed: ${collectionFailedCount}`}
                          </Badge>
                          <Badge tone={verificationRequiredCount > 0 || collectionVerificationRequiredCount > 0 ? 'warning' : 'read-only'}>
                            {`Verification required: ${verificationRequiredCount}`}
                          </Badge>
                        </InlineStack>
                      </BlockStack>
                    </Box>

                    {approvedRowsMeta.length > 0 && (
                      <Card padding="0">
                        <IndexTable
                          resourceName={{
                            singular: 'approved proposal',
                            plural: 'approved proposals',
                          }}
                          itemCount={paginatedApprovedRows.length}
                          selectable={false}
                          headings={[
                            { title: 'Product' },
                            { title: 'Updated field' },
                            { title: 'Status' },
                            { title: 'Shopify result' },
                          ]}
                          pagination={
                            totalApprovedPages > 1
                              ? {
                                hasPrevious: safeApprovedPage > 1,
                                onPrevious: () =>
                                  setApprovedPage((prev) => Math.max(1, prev - 1)),
                                hasNext: safeApprovedPage < totalApprovedPages,
                                onNext: () =>
                                  setApprovedPage((prev) =>
                                    Math.min(totalApprovedPages, prev + 1)
                                  ),
                                label: `Showing ${approvedStartIdx + 1}–${approvedEndIdx} of ${approvedRowsMeta.length}`,
                              }
                              : undefined
                          }
                        >
                          {paginatedApprovedRows.map(({ row, statusInfo }, rowIdx) => {
                            const rowKey = String(
                              row.proposal_id || row.product_id || `${approvedStartIdx + rowIdx}`
                            )
                            const productTitle =
                              row.product_title || row.title || row.product_id || 'Product'
                            const fieldLabel = formatApprovedFieldsLabel(row)

                            return (
                              <IndexTable.Row
                                id={rowKey}
                                key={rowKey}
                                position={rowIdx}
                              >
                                <IndexTable.Cell>
                                  <Text variant="bodyMd" fontWeight="semibold" as="span">
                                    {productTitle}
                                  </Text>
                                </IndexTable.Cell>
                                <IndexTable.Cell>
                                  <Text variant="bodyMd" as="span">
                                    {fieldLabel}
                                  </Text>
                                </IndexTable.Cell>
                                <IndexTable.Cell>
                                  <Badge tone={statusInfo.tone}>
                                    {statusInfo.label}
                                  </Badge>
                                </IndexTable.Cell>
                                <IndexTable.Cell>
                                  <Text
                                    variant="bodySm"
                                    as="span"
                                    tone={statusInfo.tone === 'critical' ? 'critical' : undefined}
                                    breakWord
                                  >
                                    {statusInfo.shopifyResult}
                                  </Text>
                                </IndexTable.Cell>
                              </IndexTable.Row>
                            )
                          })}
                        </IndexTable>
                      </Card>
                    )}
                  </BlockStack>
                ) : isBulkInspectionReport ? (
                  <BulkReportCard
                    reportData={result}
                    onSendMessage={onSendMessage}
                    onViewReport={onViewReport}
                  />
                ) : isReportMessage ? (
                  <ProductReportCard
                    reportData={result}
                    onSendMessage={onSendMessage}
                  />
                ) : (
                  <MarkdownRenderer content={message.content} />
                )}

                {result.generated_image?.image_url && (
                  <Box paddingBlockStart="300">
                    <GeneratedImagePreview
                      imageId={result.generated_image.image_id}
                      imageUrl={result.generated_image.image_url}
                      productId={result.generated_image.product_id}
                      productTitle={result.generated_image.product_title}
                      status={result.generated_image.status || result.approval_status || result.status}
                      shopifyUploaded={Boolean(result.generated_image.shopify_uploaded || result.verified || ['applied', 'approved', 'verified', 'approved_applied'].includes(String(result.approval_status || result.lifecycle_status || '').toLowerCase()))}
                      shopifyImageUrl={result.generated_image.shopify_image_url}
                      altText={result.generated_image.alt_text}
                      onSendMessage={onSendMessage}
                    />
                  </Box>
                )}

                {/* Research Permission Gate: approve or deny external web research */}
                {isAwaitingResearchPermission && (
                  <Box paddingBlockStart="200">
                    <Banner tone="warning" title="Research Permission Required">
                      <BlockStack gap="300">
                        <Text variant="bodySm">
                          To prepare accurate improvement suggestions, the Agent would like to research this product using Google Search.
                          No Shopify changes will be made at this stage — this only authorises the research step.
                        </Text>
                        <InlineStack gap="200">
                          <Button
                            variant="primary"
                            tone="success"
                            onClick={() => onConfirmTask(message.taskId, true)}
                            loading={confirming}
                            disabled={confirming}
                          >
                            Yes, Research This Product
                          </Button>
                          <Button
                            tone="critical"
                            onClick={() => onConfirmTask(message.taskId, false)}
                            disabled={confirming}
                          >
                            No, Skip Research
                          </Button>
                        </InlineStack>
                      </BlockStack>
                    </Banner>
                  </Box>
                )}

                {/* Structured Catalog Audit Summary Card */}
                {showAuditSummary && (
                  <AuditSummaryCard
                    summary={auditSummary}
                    onActionClick={onSendMessage}
                  />
                )}

                {/* Clickable Duplicate-Name Product Selection Choices */}
                {isProductSelectionChoice && (
                  <Box paddingBlockStart="200">
                    <Card>
                      <BlockStack gap="200">
                        <Text variant="headingSm" as="h4">
                          Select the product to continue
                        </Text>
                        <BlockStack gap="200">
                          {result.description_candidates.map((cand, idx) => {
                            const pid = String(
                              cand.numeric_product_id ||
                              (cand.product_id ? String(cand.product_id).split('/').pop() : '') ||
                              ''
                            ).trim()
                            const pTitle = cand.product_title || cand.title || `Product #${pid || idx + 1}`
                            const thumbUrl =
                              cand.image_url ||
                              cand.featured_image ||
                              cand.product?.featuredImage?.url ||
                              cand.product?.images?.nodes?.[0]?.url ||
                              null
                            const origMsg =
                              result.original_message ||
                              message.plan?.original_message ||
                              `Improve ${pTitle}`
                            const origTargetFields =
                              result.target_fields ||
                              message.plan?.target_fields ||
                              undefined
                            const origSeoMode =
                              result.seo_mode ||
                              message.plan?.seo_mode ||
                              undefined
                            return (
                              <Box
                                key={pid || idx}
                                padding="200"
                                borderWidth="025"
                                borderColor="border"
                                borderRadius="200"
                              >
                                <InlineStack align="space-between" blockAlign="center" gap="300" wrap>
                                  <InlineStack gap="300" blockAlign="center">
                                    {thumbUrl && (
                                      <Thumbnail source={thumbUrl} alt={pTitle} size="small" />
                                    )}
                                    <BlockStack gap="050">
                                      <Text variant="bodyMd" fontWeight="semibold" as="span">
                                        {pTitle}
                                      </Text>
                                      {pid && (
                                        <Text variant="bodyXs" tone="subdued" as="span">
                                          #{pid}
                                        </Text>
                                      )}
                                    </BlockStack>
                                  </InlineStack>
                                  <Button
                                    size="slim"
                                    variant="primary"
                                    disabled={confirming || loading || !onSendMessage || !pid}
                                    onClick={() => {
                                      const opts = {
                                        scope: 'specific_product',
                                        product_ids: [pid],
                                      }
                                      if (Array.isArray(origTargetFields) && origTargetFields.length > 0) {
                                        opts.target_fields = origTargetFields
                                      }
                                      if (origSeoMode) {
                                        opts.seo_mode = origSeoMode
                                      }
                                      onSendMessage(origMsg, opts)
                                    }}
                                  >
                                    Select #{pid}
                                  </Button>
                                </InlineStack>
                              </Box>
                            )
                          })}
                        </BlockStack>
                      </BlockStack>
                    </Card>
                  </Box>
                )}

                {/* Structured Missing Products Card */}
                {hasMissingCandidates && (
                  <MissingProductsCard
                    products={missingCandidates}
                    verifiedProductIds={
                      ['catalog_issue_filter', 'catalog_issue_list', 'audit_catalog'].includes(result.task_type)
                        ? null
                        : verifiedProductIds
                    }
                    remainingCount={null}
                    title={result.title || (message.content?.includes('description') ? 'Products with Description Issues' : 'Products Requiring Attention')}
                    messageText={message.content}
                    filterField={
                      result.filterField ||
                      result.issue_filter ||
                      (result.field_filters?.description ? 'description' :
                        result.field_filters?.seo ? 'seo' :
                          result.field_filters?.tags ? 'tags' :
                            result.field_filters?.image ? 'image' :
                              result.field_filters?.title ? 'title' : null)
                    }
                    disabled={confirming || loading}
                    onSendMessage={onSendMessage}
                    onBulkReport={onBulkReport}
                    onImproveProduct={(prod, actionType = 'improve_all_issues') => {
                      if (onSendMessage) {
                        const title = prod.title || prod.product_title || prod.product_id
                        const pid = String(
                          prod.numeric_product_id ||
                          prod.numeric_id ||
                          (prod.product_id ? String(prod.product_id).split('/').pop() : '') ||
                          (prod.id ? String(prod.id).split('/').pop() : '')
                        ).trim()
                        const idOpt = pid ? { scope: 'specific_product', product_ids: [pid] } : {}
                        if (actionType === 'inspect_issues' || actionType === 'inspect') {
                          onSendMessage(`Inspect all issues for ${title}`, pid ? idOpt : undefined)
                        } else if (actionType === 'improve_all_issues' || actionType === 'all') {
                          onSendMessage(`Improve all issues for ${title}`, pid ? idOpt : undefined)
                        } else if (actionType === 'seo') {
                          onSendMessage(`Improve SEO for ${title}`, { ...idOpt, seo_mode: 'standard', target_fields: ['seo'] })
                        } else if (actionType === 'image') {
                          onSendMessage(`Improve image for ${title}`, { ...idOpt, target_fields: ['media'] })
                        } else if (actionType === 'generate_image') {
                          onSendMessage(
                            `Generate actual product image for ${title}`,
                            pid ? { ...idOpt, target_fields: ['media'] } : { target_fields: ['media'] }
                          )
                        } else if (actionType === 'missing_category' || actionType === 'missing_alt_text') {
                          onSendMessage(
                            actionType === 'missing_category'
                              ? `Fix missing category for ${title}`
                              : `Improve missing alt text for ${title}`,
                            pid
                              ? { ...idOpt, target_fields: [actionType === 'missing_category' ? 'category' : 'alt_text'] }
                              : { target_fields: [actionType === 'missing_category' ? 'category' : 'alt_text'] }
                          )
                        } else if (actionType === 'title') {
                          onSendMessage(`Improve title for ${title}`, { ...idOpt, target_fields: ['title'] })
                        } else if (actionType === 'tags') {
                          onSendMessage(`Improve tags for ${title}`, { ...idOpt, target_fields: ['tags'] })
                        } else if (actionType === 'description') {
                          onSendMessage(`Improve description for ${title}`, { ...idOpt, target_fields: ['descriptionHtml'] })
                        } else {
                          onSendMessage(`Improve all issues for ${title}`, pid ? idOpt : undefined)
                        }
                      }
                    }}
                  />
                )}

                {/* Bulk Proposals Review Bar */}
                {hasInlineProposal && proposals.length > 1 && (() => {
                  const isImagePending = (p) => {
                    if (!p?.generated_image || p.generated_image.shopify_uploaded !== false) return false
                    const appSt = String(p.approval_status || '').toLowerCase()
                    const st = String(p.status || '').toLowerCase()
                    const genSt = String(p.generated_image.status || '').toLowerCase()
                    if (
                      ['rejected', 'declined', 'failed', 'approved', 'verified'].includes(appSt) ||
                      ['rejected', 'declined', 'failed', 'approved', 'verified'].includes(st) ||
                      ['approved_applied', 'failed'].includes(genSt)
                    ) {
                      return false
                    }
                    return (
                      (!appSt && !st) ||
                      appSt === 'pending' ||
                      st === 'pending' ||
                      genSt === 'generated_pending_merchant_approval'
                    )
                  }
                  const isEligible = (p) =>
                    Boolean(
                      p &&
                      (
                        (p.approval_status === 'pending' &&
                          !p.is_read_only &&
                          p.improvement_type !== 'image' &&
                          (
                            Object.keys(p.proposed_updates || {}).length > 0 ||
                            Boolean(p.category_proposal?.proposal_id) ||
                            (Array.isArray(p.alt_text_proposals) && p.alt_text_proposals.some((a) => a?.proposal_id))
                          )) ||
                        isImagePending(p)
                      )
                    )

                  const eligibleProposals = proposals.filter(isEligible)
                  const eligibleIds = eligibleProposals
                    .map((p) => p.proposal_id || p._id)
                    .filter((id) => Boolean(id) && !String(id).startsWith('failed_'))
                  const pendingProposals = proposals.filter((p) => p.approval_status === 'pending')
                  const imagePendingProposals = proposals.filter(isImagePending)
                  const totalPendingProposals = proposals.filter((p) => {
                    if (!p) return false
                    if (p.generated_image && Object.keys(p.proposed_updates || {}).length === 0) {
                      return isImagePending(p)
                    }
                    return p.approval_status === 'pending' || isImagePending(p)
                  })
                  const targetFieldsList = Array.isArray(result.target_fields) ? result.target_fields.map((f) => String(f).toLowerCase()) : []
                  const hasImageTarget =
                    String(result.improvement_type || '').toLowerCase() === 'image' ||
                    targetFieldsList.includes('media') ||
                    targetFieldsList.includes('image') ||
                    proposals.some((p) => String(p?.improvement_type || '').toLowerCase() === 'image' || p?.generated_image || p?.generation_prompt || p?.prompt)
                  const isPromptOnlyBatch = hasImageTarget && proposals.every(
                    (p) =>
                      p.is_read_only ||
                      p.improvement_type === 'image' ||
                      (
                        (!p.proposed_updates || Object.keys(p.proposed_updates).length === 0) &&
                        !p.category_proposal?.proposal_id &&
                        !(Array.isArray(p.alt_text_proposals) && p.alt_text_proposals.some((a) => a?.proposal_id))
                      )
                  )
                  const generatedImagesCount = proposals.filter((p) => {
                    const isFailed = p.status === 'failed' || p.prompt_status === 'Failed' || p.approval_status === 'failed'
                    if (isFailed) return false
                    return Boolean(
                      p.preview_url ||
                      p.generated_image?.image_url ||
                      p.generated_image?.static_url ||
                      p.proposed_updates?.media?.url
                    )
                  }).length
                  const successfulPrompts = proposals.filter((p) => {
                    const promptVal = p.generation_prompt || p.prompt
                    const isFailed = p.status === 'failed' || p.prompt_status === 'Failed' || p.approval_status === 'failed'
                    return !isFailed && promptVal && String(promptVal).trim().length > 0
                  })
                  const failedPrompts = proposals.filter((p) => {
                    return p.status === 'failed' || p.prompt_status === 'Failed' || p.approval_status === 'failed'
                  })

                  return (
                    <Box paddingBlock="200">
                      <Card>
                        <BlockStack gap="300">
                          <InlineStack align="space-between" blockAlign="center" wrap>
                            <BlockStack gap="100">
                              <Text variant="headingSm" as="h4">
                                Bulk Proposal Review Center
                              </Text>
                              <Text variant="bodyXs" tone="subdued">
                                {isPromptOnlyBatch && imagePendingProposals.length === 0
                                  ? generatedImagesCount > 0
                                    ? `${generatedImagesCount} ${generatedImagesCount === 1 ? 'image' : 'images'} generated for review`
                                    : failedPrompts.length > 0 && successfulPrompts.length > 0
                                      ? `${successfulPrompts.length} of ${proposals.length} tailored photography prompt briefs generated (${failedPrompts.length} failed). Copy prompts below to use in your studio or AI image tools.`
                                      : successfulPrompts.length === 0
                                        ? failedPrompts.length === 0
                                          ? 'No photography prompt briefs were needed. These products already meet readiness standards.'
                                          : `Failed to generate photography prompt briefs for all ${proposals.length} products.`
                                        : `${successfulPrompts.length} tailored photography prompt briefs generated. Copy prompts below to use in your studio or AI image tools.`
                                  : imagePendingProposals.length > 0
                                    ? `Bulk approval eligible: ${eligibleProposals.length} (includes ${imagePendingProposals.length} image ${imagePendingProposals.length === 1 ? 'approval' : 'approvals'}) · Total pending: ${totalPendingProposals.length}`
                                    : `Bulk approval eligible: ${eligibleProposals.length} · Total pending: ${totalPendingProposals.length}`}
                              </Text>
                            </BlockStack>
                            <InlineStack gap="200">
                              {eligibleProposals.length > 0 && (
                                <Button
                                  variant="primary"
                                  tone="success"
                                  loading={confirming}
                                  disabled={confirming}
                                  onClick={() => onConfirmTask(message.taskId, true, 'all', eligibleIds)}
                                >
                                  Approve All Eligible ({eligibleProposals.length})
                                </Button>
                              )}
                              {pendingProposals.length > 0 && !isPromptOnlyBatch && (
                                <Button
                                  tone="critical"
                                  disabled={confirming}
                                  onClick={() => onConfirmTask(message.taskId, false, 'all', pendingProposals.map((p) => p.proposal_id || p._id).filter((id) => Boolean(id) && !String(id).startsWith('failed_')))}
                                >
                                  Reject All
                                </Button>
                              )}
                            </InlineStack>
                          </InlineStack>
                        </BlockStack>
                      </Card>
                    </Box>
                  )
                })()}

                {result.task_type === 'missing_alt_text' && (
                  <AltTextProposalCard result={result} onSendMessage={onSendMessage} />
                )}

                {result.task_type === 'missing_category' && (
                  <CategoryProposalCard result={result} onSendMessage={onSendMessage} />
                )}

                {/* Multi-Product / Job Batch Progress Indicator & Gated Next 10 Products Control */}
                {result.task_type !== 'product_selection' &&
                  message.status !== 'awaiting_product_selection' &&
                  (result.job_id || (Array.isArray(result.batches) && result.batches.length > 0)) && (() => {
                  const gate = result.batch_gate || {}
                  const batchSize = gate.batch_size ?? result.batch_size ?? 10
                  const totalEligible = gate.total_products ?? result.total_selected ?? result.description_candidates?.length ?? 0
                  const totalBatches = gate.total_batches ?? (totalEligible > 0 ? Math.ceil(totalEligible / batchSize) : 0)
                  const batchesList = Array.isArray(result.batches) ? result.batches : []
                  const batchNumber = gate.batch_number ?? result.batch_number ?? (batchesList.length || 1)
                  const pc = result.progress_counts || {}
                  const processedCount = result.products_inspected ?? proposals.length
                  const rangeStart = gate.range_start ?? (batchNumber > 0 ? ((batchNumber - 1) * batchSize) + 1 : 0)
                  const rangeEnd = gate.range_end ?? Math.min(totalEligible, processedCount || (batchNumber * batchSize))

                  const jobImpType = String(result.improvement_type || '').toLowerCase()
                  const jobTargetFields = Array.isArray(result.target_fields) ? result.target_fields.map((f) => String(f).toLowerCase()) : []
                  const isSeoJob = jobImpType === 'seo' || (jobTargetFields.length === 1 && jobTargetFields[0] === 'seo')
                  const proposalMatchesJob = (p) => {
                    if (!p) return false
                    const st = String(p?.approval_status || p?.status || '').toLowerCase()
                    const pImp = String(p?.improvement_type || '').toLowerCase()
                    if (!isSeoJob) {
                      return !jobImpType || !pImp || pImp === jobImpType || pImp === 'combined'
                    }
                    if (pImp && pImp !== 'seo' && pImp !== 'combined') return false
                    if (['already_good', 'skipped', 'needs_information', 'conflicting_information', 'needs_info'].includes(st)) return true
                    const hasSeoUpdates = Boolean(p?.proposed_updates?.seo && Object.keys(p.proposed_updates.seo).length > 0)
                    const hasAnyUpdates = Boolean(p?.proposed_updates && Object.keys(p.proposed_updates).length > 0)
                    if (
                      ['failed', 'partial_failed', 'verification_failed', 'verification_required', 'validation_failed'].includes(st) ||
                      Boolean(p?.validation_failed) ||
                      !hasAnyUpdates
                    ) {
                      return !pImp || pImp === 'seo' || pImp === 'combined' || p?.field === 'seo'
                    }
                    return hasSeoUpdates
                  }
                  const isProposalVerified = (p) => {
                    if (!proposalMatchesJob(p)) return false
                    const st = String(p?.approval_status || p?.status || '').toLowerCase()
                    const life = String(p?.lifecycle_status || '').toLowerCase()
                    const hasUnappliedImg = p?.generated_image?.image_id && p.generated_image.shopify_uploaded === false
                    if (['failed', 'partial_failed', 'verification_failed', 'verification_required', 'declined', 'rejected', 'pending', 'prompt_generated', 'prompt_ready'].includes(st)) return false
                    if (['failed', 'partial_failed', 'verification_failed', 'verification_required', 'declined', 'rejected', 'pending'].includes(life)) return false
                    if (hasUnappliedImg || (p?.failed_fields?.length > 0) || p?.prompt_status === 'Failed' || Boolean(p?.generated_image_error)) return false
                    return p?.verified === true || life === 'verified'
                  }

                  const curBatchObj = batchesList.find((b) => Number(b?.batch_number) === Number(batchNumber)) || batchesList[batchesList.length - 1]
                  const curBatchPids = new Set((curBatchObj?.product_ids || []).map((id) => String(id).split('/').pop()))
                  const curBatchProposals = proposals.filter((p) => {
                    if (!p) return false
                    if (p.batch_number != null) return Number(p.batch_number) === Number(batchNumber)
                    if (curBatchPids.size > 0 && p.product_id) return curBatchPids.has(String(p.product_id).split('/').pop())
                    return batchNumber === 1
                  })

                  const hasActionableProposal = (p) => Boolean(
                    Object.keys(p?.proposed_updates || {}).length > 0 ||
                    p?.category_proposal ||
                    (Array.isArray(p?.alt_text_proposals) && p.alt_text_proposals.length > 0) ||
                    p?.generated_image ||
                    p?.generation_prompt ||
                    p?.prompt
                  )
                  const pendingInBatch = curBatchProposals.filter((p) => {
                    if (!proposalMatchesJob(p) || !hasActionableProposal(p)) return false
                    const st = String(p?.approval_status || p?.status || '').toLowerCase()
                    const life = String(p?.lifecycle_status || '').toLowerCase()
                    if (['needs_information', 'conflicting_information', 'needs_info', 'validation_failed', 'failed', 'already_good', 'skipped'].includes(st)) return false
                    const hasUnappliedImg = p?.generated_image?.image_id && p.generated_image.shopify_uploaded === false
                    return st === 'pending' || st === 'prompt_generated' || st === 'prompt_ready' || life === 'pending' || st === 'approved' || hasUnappliedImg
                  }).length
                  const verifiedInBatch = curBatchProposals.filter((p) => isProposalVerified(p)).length
                  const isSeoResolved = (p) => isSeoJob && (p?.weak_seo === false || p?.verified_score?.is_weak === false)
                  const failedInBatch = curBatchProposals.filter((p) => {
                    if (isSeoResolved(p)) return false
                    if (!proposalMatchesJob(p)) return true
                    const st = String(p?.approval_status || p?.status || '').toLowerCase()
                    const life = String(p?.lifecycle_status || '').toLowerCase()
                    if (['needs_information', 'conflicting_information', 'needs_info', 'already_good', 'skipped', 'declined', 'rejected'].includes(st)) return false
                    if ((st === 'pending' || life === 'pending') && hasActionableProposal(p)) return false
                    return ['failed', 'partial_failed', 'verification_failed', 'verification_required', 'validation_failed'].includes(st) || (p?.failed_fields?.length > 0) || p?.prompt_status === 'Failed' || Boolean(p?.generated_image_error) || !hasActionableProposal(p)
                  }).length
                  const rejectedInBatch = curBatchProposals.filter((p) => ['declined', 'rejected'].includes(String(p?.approval_status || '').toLowerCase())).length
                  const needsInfoInBatch = curBatchProposals.filter((p) => ['needs_information', 'conflicting_information', 'needs_info'].includes(String(p?.approval_status || '').toLowerCase())).length
                  const skippedInBatch = curBatchProposals.filter((p) => ['already_good', 'skipped'].includes(String(p?.approval_status || '').toLowerCase())).length

                  const approvedTotal = pc.applied ?? proposals.filter((p) => isProposalVerified(p)).length
                  const awaitingTotal = pc.awaiting_approval ?? proposals.filter((p) => {
                    if (!p || !proposalMatchesJob(p) || isProposalVerified(p) || !hasActionableProposal(p)) return false
                    const st = String(p.approval_status || p.status || '').toLowerCase()
                    const life = String(p.lifecycle_status || '').toLowerCase()
                    if (['needs_information', 'conflicting_information', 'needs_info', 'validation_failed', 'failed', 'already_good', 'skipped'].includes(st)) return false
                    return st === 'pending' || life === 'pending' || st === 'approved'
                  }).length
                  const failedTotal = pc.failed ?? proposals.filter((p) => p && !isSeoResolved(p) && (!proposalMatchesJob(p) || (!isProposalVerified(p) && !['needs_information', 'conflicting_information', 'needs_info', 'already_good', 'skipped', 'declined', 'rejected'].includes(String(p.approval_status || '').toLowerCase()) && (((p.approval_status !== 'pending' && p.lifecycle_status !== 'pending') && (['failed', 'partial_failed', 'verification_failed', 'verification_required', 'validation_failed'].includes(String(p.approval_status || '').toLowerCase()) || p.prompt_status === 'Failed')) || !hasActionableProposal(p))))).length
                  const skippedTotal = pc.skipped ?? result.products_already_good ?? proposals.filter((p) => p && (p.approval_status === 'already_good' || p.approval_status === 'skipped')).length
                  const remainingCount = pc.still_to_generate ?? Math.max(0, totalEligible - approvedTotal - awaitingTotal - failedTotal - skippedTotal)

                  const curBatchProductCount = curBatchObj?.product_ids?.length || curBatchProposals.length
                  const isGenerating = gate.batch_state === 'generating'
                  const allRequestedLive = (
                    remainingCount === 0 &&
                    awaitingTotal === 0 &&
                    failedInBatch === 0 &&
                    failedTotal === 0 &&
                    pendingInBatch === 0 &&
                    rejectedInBatch === 0 &&
                    needsInfoInBatch === 0 &&
                    (approvedTotal > 0 || skippedTotal > 0) &&
                    (curBatchProductCount === 0 || (verifiedInBatch + skippedInBatch) >= curBatchProductCount) &&
                    (!gate.batch_state || gate.batch_state === 'completed')
                  )
                  const hasNextBatch = remainingCount > 0 && (totalBatches > batchNumber || totalEligible > rangeEnd)
                  const canAdvance = hasNextBatch && !isGenerating && (
                    typeof gate.can_advance_to_next_batch === 'boolean'
                      ? gate.can_advance_to_next_batch
                      : true
                  )

                  let stateLabel = `Batch ${batchNumber} — ${curBatchProductCount} product${curBatchProductCount === 1 ? '' : 's'}`
                  let bannerTone = 'info'
                  if (confirming) {
                    stateLabel = `Applying batch ${batchNumber}...`
                  } else if (nextBatchLoading || isGenerating) {
                    stateLabel = `Generating batch ${Math.min(totalBatches || batchNumber + 1, batchNumber + 1)} of ${totalBatches || batchNumber + 1}...`
                  } else if (allRequestedLive) {
                    stateLabel = `All eligible products completed (${totalEligible || processedCount} processed)`
                    bannerTone = 'success'
                  } else if (failedInBatch > 0 || needsInfoInBatch > 0 || rejectedInBatch > 0 || (curBatchProductCount === 0 && remainingCount === 0 && approvedTotal === 0 && awaitingTotal === 0)) {
                    stateLabel = curBatchProductCount === 0
                      ? `Batch ${batchNumber} — 0 proposals generated`
                      : `Batch ${batchNumber} — ${curBatchProductCount} product${curBatchProductCount === 1 ? '' : 's'} (partially completed)`
                    bannerTone = 'warning'
                  } else if (pendingInBatch > 0 || awaitingTotal > 0) {
                    stateLabel = `Batch ${batchNumber} — ${curBatchProductCount} product${curBatchProductCount === 1 ? '' : 's'} (proposals ready)`
                    bannerTone = 'info'
                  } else if (verifiedInBatch > 0) {
                    stateLabel = `Batch ${batchNumber} — ${curBatchProductCount} product${curBatchProductCount === 1 ? '' : 's'} (verified)`
                    bannerTone = 'success'
                  }

                  return (
                    <Box paddingBlock="100">
                      <Banner tone={bannerTone}>
                        <BlockStack gap="200">
                          <InlineStack align="space-between" blockAlign="center" wrap>
                            <BlockStack gap="100">
                              <InlineStack gap="200" blockAlign="center" wrap>
                                <Text variant="bodySm" fontWeight="semibold">
                                  {stateLabel}
                                </Text>
                                {totalEligible > 0 && rangeStart > 0 && (
                                  <Badge tone="info">
                                    {`Products ${rangeStart}–${rangeEnd} of ${totalEligible}`}
                                  </Badge>
                                )}
                              </InlineStack>
                              <InlineStack gap="200" wrap>
                                <Text variant="bodyXs" tone="success">
                                  Applied: {approvedTotal}
                                </Text>
                                <Text variant="bodyXs" tone="caution">
                                  Awaiting approval: {awaitingTotal}
                                </Text>
                                <Text variant="bodyXs" tone="subdued">
                                  Still to generate: {remainingCount}
                                </Text>
                                <Text variant="bodyXs" tone={failedTotal > 0 ? 'critical' : 'subdued'}>
                                  Failed: {failedTotal}
                                </Text>
                                {skippedTotal > 0 && (
                                  <Text variant="bodyXs" tone="subdued">
                                    Already complete: {skippedTotal}
                                  </Text>
                                )}
                              </InlineStack>
                            </BlockStack>
                            <InlineStack gap="200" blockAlign="center" wrap>
                              {(failedInBatch > 0 || failedTotal > 0) && onRetryBatch && (
                                <Button
                                  tone="critical"
                                  loading={nextBatchLoading}
                                  disabled={nextBatchLoading || loading || confirming}
                                  onClick={() => {
                                    if (nextBatchLoading || loading || confirming) return
                                    onRetryBatch(message.taskId, result.job_id)
                                  }}
                                >
                                  Retry Failed
                                </Button>
                              )}
                              {hasNextBatch ? (() => {
                                const nextCount = Math.min(batchSize, remainingCount) || batchSize
                                const nextLabel = `Next ${nextCount} ${nextCount === 1 ? 'Product' : 'Products'}`
                                return (
                                <>
                                  <Button
                                    variant="primary"
                                    icon={<ArrowRight size={14} />}
                                    loading={nextBatchLoading}
                                    disabled={!canAdvance || nextBatchLoading || loading || confirming}
                                    onClick={() => {
                                      if (!canAdvance || nextBatchLoading || loading || confirming) return
                                      if (onNextBatch) {
                                        onNextBatch(message.taskId, result.job_id)
                                      } else if (onSendMessage) {
                                        onSendMessage(nextLabel)
                                      }
                                    }}
                                  >
                                    {nextLabel}
                                  </Button>
                                  {onNextBatch && (
                                    <Button
                                      loading={nextBatchLoading}
                                      disabled={!canAdvance || nextBatchLoading || loading || confirming}
                                      onClick={() => {
                                        if (!canAdvance || nextBatchLoading || loading || confirming) return
                                        onNextBatch(message.taskId, result.job_id, { seo_mode: 'trending' })
                                      }}
                                    >
                                      {`Next ${nextCount} (Trending SEO)`}
                                    </Button>
                                  )}
                                </>
                                )
                              })() : allRequestedLive ? (
                                <Badge tone="success">
                                  All eligible products completed
                                </Badge>
                              ) : null}
                            </InlineStack>
                          </InlineStack>
                        </BlockStack>
                      </Banner>
                      {curBatchProposals.length > 0 && (() => {
                        const rows = curBatchProposals.filter((p) => !(isSeoResolved(p) && !isProposalVerified(p))).map((p, i) => {
                          const upd = p?.proposed_updates || {}
                          const chips = []
                          if (upd.seo) chips.push('SEO')
                          if (upd.descriptionHtml || upd.description) chips.push('description')
                          if (p?.category_proposal || upd.category) chips.push('category')
                          if (upd.tags) chips.push('tags')
                          if (upd.title) chips.push('title')
                          if ((Array.isArray(p?.alt_text_proposals) && p.alt_text_proposals.length > 0) || upd.alt_text) chips.push('alt text')
                          if (p?.generated_image || upd.media) chips.push('image')
                          const st = String(p?.approval_status || p?.status || '').toLowerCase()
                          const life = String(p?.lifecycle_status || '').toLowerCase()
                          const matchesScope = proposalMatchesJob(p)
                          const isVerified = isProposalVerified(p)
                          const isRejected = ['declined', 'rejected'].includes(st) || ['declined', 'rejected'].includes(life)
                          const isNeedsInfo = !isVerified && !isRejected && (
                            ['needs_information', 'conflicting_information', 'needs_info'].includes(st) ||
                            life === 'needs_information'
                          )
                          const isAlreadyGood = !isVerified && !isRejected && !isNeedsInfo && (
                            ['already_good', 'skipped'].includes(st) || Boolean(p?.is_already_good)
                          )
                          const isFailed = !isVerified && !isRejected && !isNeedsInfo && !isAlreadyGood && (
                            !matchesScope ||
                            ['failed', 'partial_failed', 'verification_failed', 'verification_required', 'validation_failed'].includes(st) ||
                            p?.prompt_status === 'Failed' ||
                            (Array.isArray(p?.failed_fields) && p.failed_fields.length > 0) ||
                            !hasActionableProposal(p)
                          )
                          const rowStatus = isVerified
                            ? 'verified'
                            : isFailed
                              ? 'failed'
                              : isNeedsInfo
                                ? 'needs_info'
                                : isAlreadyGood
                                  ? 'skipped'
                                  : isRejected
                                    ? 'rejected'
                                    : 'pending'
                          const missingInfoReason = Array.isArray(p?.missing_information)
                            ? p.missing_information.filter(Boolean).join('; ')
                            : ''
                          const reason = isVerified
                            ? (p?.extras_warning || p?.generated_image_error ? `Verified in Shopify (note: ${p.extras_warning || p.generated_image_error})` : 'Verified in Shopify')
                            : (!matchesScope && hasActionableProposal(p))
                              ? `Wrong proposal type (${p?.improvement_type || chips.join(', ') || 'other'}) — requested ${jobImpType || 'target'} fields not updated on Shopify`
                              : isNeedsInfo
                                ? (p?.reason || missingInfoReason || p?.error || 'Missing required product details')
                                : isFailed
                                  ? (p?.reason || p?.error || p?.generated_image_error || missingInfoReason || 'No actionable proposal generated')
                                  : isAlreadyGood
                                    ? ((Array.isArray(p?.explanations) && p.explanations[0]) || 'Already meets readiness standards')
                                    : isRejected
                                      ? 'Rejected by merchant'
                                      : st === 'approved'
                                        ? 'Approved — not yet verified live on Shopify'
                                        : 'Awaiting approval'
                          return { idx: i + 1, title: p?.product_title || p?.product_id || `Product ${i + 1}`, fields: chips.join(', ') || '—', status: rowStatus, reason }
                        })
                        const vCount = rows.filter((r) => r.status === 'verified').length
                        const fCount = rows.filter((r) => r.status === 'failed').length
                        const niCount = rows.filter((r) => r.status === 'needs_info').length
                        const pCount = rows.filter((r) => r.status === 'pending').length
                        const remainingRows = rows.filter((r) => r.status !== 'verified')
                        return (
                          <Box paddingBlockStart="200">
                            <Card padding="200">
                              <BlockStack gap="150">
                                <Text variant="headingXs" as="h4">Batch {batchNumber} Report</Text>
                                <div style={{ overflowX: 'auto' }}>
                                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12px' }}>
                                    <thead>
                                      <tr style={{ borderBottom: '1px solid var(--p-color-border)', textAlign: 'left' }}>
                                        <th style={{ padding: '4px 6px' }}>#</th>
                                        <th style={{ padding: '4px 6px' }}>Product</th>
                                        <th style={{ padding: '4px 6px' }}>Fields changed</th>
                                        <th style={{ padding: '4px 6px' }}>Status</th>
                                        <th style={{ padding: '4px 6px' }}>Reason</th>
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {rows.map((r) => (
                                        <tr key={r.idx} style={{ borderBottom: '1px solid var(--p-color-border-subdued)' }}>
                                          <td style={{ padding: '4px 6px' }}>{r.idx}</td>
                                          <td style={{ padding: '4px 6px' }}>{r.title}</td>
                                          <td style={{ padding: '4px 6px' }}>{r.fields}</td>
                                          <td style={{ padding: '4px 6px' }}>
                                            <Badge tone={r.status === 'verified' || r.status === 'skipped' ? 'success' : r.status === 'failed' ? 'critical' : r.status === 'needs_info' ? 'info' : 'attention'}>
                                              {r.status}
                                            </Badge>
                                          </td>
                                          <td style={{ padding: '4px 6px' }}>{r.reason}</td>
                                        </tr>
                                      ))}
                                    </tbody>
                                    <tfoot>
                                      <tr style={{ fontWeight: 600, borderTop: '2px solid var(--p-color-border)' }}>
                                        <td style={{ padding: '4px 6px' }} colSpan={2}>Totals ({rows.length} products)</td>
                                        <td style={{ padding: '4px 6px' }}>—</td>
                                        <td style={{ padding: '4px 6px' }}>{vCount} verified, {fCount} failed{niCount > 0 ? `, ${niCount} needs_info` : ''}</td>
                                        <td style={{ padding: '4px 6px' }}>
                                          {allRequestedLive
                                            ? 'Completed'
                                            : remainingRows.length > 0
                                              ? `${remainingRows.length} remaining: ${remainingRows.map((r) => `${r.title} (${r.reason})`).join('; ')}`
                                              : pCount > 0
                                                ? `${pCount} awaiting approval`
                                                : `${remainingCount} still to generate`}
                                        </td>
                                      </tr>
                                    </tfoot>
                                  </table>
                                </div>
                              </BlockStack>
                            </Card>
                          </Box>
                        )
                      })()}
                    </Box>
                  )
                })()}

                {/* Inline Proposal Review Cards */}
                {hasInlineProposal && proposals.map((prop, idx) => {
                  const hasTextUpdates = Boolean(
                    prop.proposed_updates &&
                    Object.keys(prop.proposed_updates).some((k) => k !== 'media')
                  )
                  const hasImagePromptOrMedia = Boolean(
                    prop.generation_prompt ||
                    prop.prompt ||
                    prop.proposed_updates?.media
                  )
                  const isImageOnly =
                    !prop.category_proposal &&
                    !(Array.isArray(prop.alt_text_proposals) && prop.alt_text_proposals.length > 0) &&
                    (
                      prop.improvement_type === 'image' ||
                      (prop.target_fields && prop.target_fields.length === 1 && prop.target_fields[0] === 'media') ||
                      (Boolean(prop.proposed_updates?.media) && !hasTextUpdates)
                    )

                  if (isImageOnly) {
                    return (
                      <ImageProposalCard
                        key={prop.proposal_id || idx}
                        proposal={prop}
                        taskId={message.taskId}
                        onConfirm={onConfirmTask}
                        confirming={confirming}
                        onSendMessage={onSendMessage}
                      />
                    )
                  }
                  return (
                    <ProposalCard
                      key={prop.proposal_id || idx}
                      superseded={Boolean(supersededIds && (supersededIds.has(`${String(message.id || '')}:${String(prop.proposal_id || prop.id || '')}`) || supersededIds.has(String(prop.proposal_id || prop.id || ''))))}
                      onRegenerateTrending={onSendMessage ? (p) => {
                        const pid = p.product_id ? String(p.product_id).split('/').pop() : ''
                        return onSendMessage(`${(p.improvement_type === 'combined' || p.category_proposal || (p.alt_text_proposals || []).length > 0) ? 'Improve all issues' : 'Regenerate SEO'} for ${p.product_title} using trending keywords`,
                          pid
                            ? { scope: 'specific_product', product_ids: [pid], silent: true, replaceProposalId: String(p.proposal_id || ''), seo_mode: 'trending' }
                            : { silent: true, replaceProposalId: String(p.proposal_id || ''), seo_mode: 'trending' }
                        )
                      } : undefined}
                      proposal={prop}
                      taskId={message.taskId}
                      onConfirm={onConfirmTask}
                      confirming={confirming}
                    />
                  )
                })}

                {message.timestamp && (
                  <Box paddingBlockStart="100">
                    <Text variant="bodyXs" as="span" tone="subdued">
                      {new Date(message.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </Text>
                  </Box>
                )}
              </BlockStack>
            </Card>
          </Box>
        </InlineStack>
      </Box>
    </InlineStack>
  )
}

export default ChatMessage
