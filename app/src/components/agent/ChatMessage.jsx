import { useEffect, useState } from 'react'
import { Avatar, Badge, Banner, BlockStack, Box, Button, Card, IndexTable, InlineStack, Text, Thumbnail } from '@shopify/polaris'
import { ArrowRight, Bot, Trash2 } from 'lucide-react'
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
  confirming = false,
  nextBatchLoading = false,
  loading = false,
  onSendMessage,
  onViewReport,
  onBulkReport,
  onDeleteMessage,
  supersededIds,
}) {
  const [approvedPage, setApprovedPage] = useState(1)

  useEffect(() => {
    setApprovedPage(1)
  }, [message?.id])

  const isMerchant = message.role === 'merchant' || message.role === 'user'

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
  const result = message.result || {}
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
  const isApprovedChangesStatus = result.task_type === 'approved_changes_status'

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
  const totalApprovedCount =
    approvalSummary.total_approved ?? result.approved_count ?? approvedRowsMeta.length
  const verifiedAppliedCount =
    approvalSummary.verified_applied ??
    result.verified_count ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'verified').length
  const failedOrVerReqCount =
    approvalSummary.failed_or_verification_required ??
    result.failed_or_verification_required_count ??
    approvedRowsMeta.filter(
      (item) =>
        item.statusInfo.category === 'failed' ||
        item.statusInfo.category === 'verification_required'
    ).length
  const approvedNotVerifiedCount =
    approvalSummary.approved_not_verified ??
    result.unverified_count ??
    approvedRowsMeta.filter((item) => item.statusInfo.category === 'approved_not_verified').length
  const pendingApprovalCount =
    approvalSummary.pending_approval ?? result.pending_count ?? 0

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
                      {approvedRowsMeta.length > 0
                        ? `${totalApprovedCount} product proposal${totalApprovedCount === 1 ? ' has' : 's have'} been approved:`
                        : (message.content || 'No product changes have been approved or applied in Shopify yet.')}
                    </Text>

                    <Box
                      background="bg-surface-secondary"
                      padding="300"
                      borderRadius="200"
                    >
                      <BlockStack gap="200">
                        <Text variant="headingXs" as="h4">
                          Approved Changes Summary
                        </Text>
                        <InlineStack gap="200" wrap blockAlign="center">
                          <Badge tone="info">
                            {`Total approved: ${totalApprovedCount}`}
                          </Badge>
                          <Badge tone="success">
                            {`Verified & applied: ${verifiedAppliedCount}`}
                          </Badge>
                          {approvedNotVerifiedCount > 0 && (
                            <Badge tone="attention">
                              {`Approved (not verified): ${approvedNotVerifiedCount}`}
                            </Badge>
                          )}
                          <Badge tone={failedOrVerReqCount > 0 ? 'critical' : 'read-only'}>
                            {`Failed / verification required: ${failedOrVerReqCount}`}
                          </Badge>
                          <Badge tone={pendingApprovalCount > 0 ? 'warning' : 'read-only'}>
                            {`Pending approval: ${pendingApprovalCount}`}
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
                      status={result.generated_image.status}
                      shopifyUploaded={result.generated_image.shopify_uploaded}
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
                          (Object.keys(p.proposed_updates || {}).length > 0 || Boolean(p.category_proposal?.proposal_id))) ||
                        isImagePending(p)
                      )
                    )

                  const eligibleProposals = proposals.filter(isEligible)
                  const eligibleIds = eligibleProposals.map((p) => p.proposal_id || p._id).filter(Boolean)
                  const pendingProposals = proposals.filter((p) => p.approval_status === 'pending')
                  const imagePendingProposals = proposals.filter(isImagePending)
                  const totalPendingProposals = proposals.filter((p) => {
                    if (!p) return false
                    if (p.generated_image && Object.keys(p.proposed_updates || {}).length === 0) {
                      return isImagePending(p)
                    }
                    return p.approval_status === 'pending' || isImagePending(p)
                  })
                  const isPromptOnlyBatch = proposals.every(
                    (p) =>
                      p.is_read_only ||
                      p.improvement_type === 'image' ||
                      ((!p.proposed_updates || Object.keys(p.proposed_updates).length === 0) && !p.category_proposal?.proposal_id)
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
                                  onClick={() => onConfirmTask(message.taskId, false, 'all', pendingProposals.map((p) => p.proposal_id || p._id).filter(Boolean))}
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

                {/* Multi-Product / Job Batch Progress Indicator & Next 10 Products Control */}
                {(result.job_id || (Array.isArray(result.batches) && result.batches.length > 0) || (result.description_candidates && result.description_candidates.length > 1)) && (() => {
                  const totalEligible = result.total_selected ?? result.description_candidates?.length ?? 0
                  const processedCount = result.products_inspected ?? proposals.length
                  const remainingCount = result.remaining_products ?? Math.max(0, totalEligible - processedCount)
                  const batchesList = Array.isArray(result.batches) ? result.batches : []
                  const approvedCount = proposals.filter((p) => p && (p.approval_status === 'approved' || p.status === 'verified')).length
                  const rejectedCount = proposals.filter((p) => p && (p.approval_status === 'declined' || p.approval_status === 'rejected')).length
                  const failedCount = result.products_failed ?? proposals.filter((p) => p && (p.approval_status === 'failed' || p.prompt_status === 'Failed')).length
                  const skippedCount = result.products_already_good ?? proposals.filter((p) => p && (p.approval_status === 'already_good' || p.approval_status === 'skipped')).length
                  const needingInfoCount = result.products_needing_information ?? proposals.filter((p) => p && (p.approval_status === 'needs_information' || p.approval_status === 'conflicting_information')).length

                  return (
                    <Box paddingBlock="100">
                      <Banner tone={remainingCount === 0 ? 'success' : 'info'}>
                        <BlockStack gap="200">
                          <InlineStack align="space-between" blockAlign="center" wrap>
                            <BlockStack gap="100">
                              <Text variant="bodySm" fontWeight="semibold">
                                {processedCount} of {totalEligible} eligible products processed
                              </Text>
                              <InlineStack gap="200" wrap>
                                {approvedCount > 0 && (
                                  <Text variant="bodyXs" tone="success">
                                    Approved: {approvedCount}
                                  </Text>
                                )}
                                {rejectedCount > 0 && (
                                  <Text variant="bodyXs" tone="subdued">
                                    Rejected: {rejectedCount}
                                  </Text>
                                )}
                                {skippedCount > 0 && (
                                  <Text variant="bodyXs" tone="subdued">
                                    Skipped: {skippedCount}
                                  </Text>
                                )}
                                {needingInfoCount > 0 && (
                                  <Text variant="bodyXs" tone="caution">
                                    Needs info: {needingInfoCount}
                                  </Text>
                                )}
                                {failedCount > 0 && (
                                  <Text variant="bodyXs" tone="critical">
                                    Failed: {failedCount}
                                  </Text>
                                )}
                              </InlineStack>
                              {batchesList.length > 0 && (
                                <InlineStack gap="200" wrap>
                                  {batchesList.map((b) => (
                                    <Text key={b.batch_number} variant="bodyXs" tone="subdued">
                                      Batch {b.batch_number}: {b.generated_count ?? (b.product_ids?.length || 0)} products generated
                                    </Text>
                                  ))}
                                </InlineStack>
                              )}
                            </BlockStack>
                            <InlineStack gap="200" blockAlign="center">
                              {remainingCount > 0 ? (
                                <>
                                  <Badge tone="info">
                                    {remainingCount} products remaining
                                  </Badge>
                                  <Button
                                    variant="primary"
                                    icon={<ArrowRight size={14} />}
                                    loading={nextBatchLoading}
                                    disabled={nextBatchLoading || loading || confirming}
                                    onClick={() => {
                                      if (nextBatchLoading || loading || confirming) return
                                      if (onNextBatch) {
                                        onNextBatch(message.taskId, result.job_id)
                                      } else if (onSendMessage) {
                                        onSendMessage('Next 10 Products')
                                      }
                                    }}
                                  >
                                    Next 10 Products
                                  </Button>
                                </>
                              ) : (
                                <Badge tone="success">
                                  All eligible products have been processed.
                                </Badge>
                              )}
                            </InlineStack>
                          </InlineStack>
                        </BlockStack>
                      </Banner>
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
