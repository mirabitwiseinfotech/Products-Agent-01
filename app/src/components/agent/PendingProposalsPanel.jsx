import { Component, useState } from 'react'
import {
  Badge,
  Banner,
  BlockStack,
  Box,
  Button,
  Card,
  Divider,
  EmptyState,
  InlineStack,
  Spinner,
  Text,
  Thumbnail,
} from '@shopify/polaris'
import {
  Check,
  CheckCircle,
  Clock,
  Eye,
  FileText,
  Image as ImageIcon,
  Layers,
  RefreshCw,
  Search,
  Sparkles,
  Tag,
  X,
} from 'lucide-react'
import {
  normalizePreviewText,
  extractProposalPreview,
  formatPreviewSnippet,
  formatDetailText,
  resolveImageUrl,
} from './proposalHelpers.js'

// Re-export helpers so consumers can import directly from PendingProposalsPanel if desired
export {
  normalizePreviewText,
  extractProposalPreview,
  formatPreviewSnippet,
  formatDetailText,
  resolveImageUrl,
}

function getFieldIcon(field) {
  const f = typeof field === 'string' ? field.toLowerCase() : ''
  if (f.includes('category')) return <Layers size={14} />
  if (f.includes('alt')) return <ImageIcon size={14} />
  if (f.includes('image') || f.includes('media')) return <ImageIcon size={14} />
  if (f.includes('seo')) return <Search size={14} />
  if (f.includes('tag')) return <Tag size={14} />
  if (f.includes('title')) return <Sparkles size={14} />
  return <FileText size={14} />
}

function getFieldLabel(field) {
  const f = typeof field === 'string' ? field.toLowerCase() : ''
  if (!f || f === 'combined') return null
  if (f.includes('category')) return 'Category'
  if (f.includes('alt')) return 'Alt Text'
  if (f.includes('producttype') || f.includes('product_type')) return 'Product type'
  if (f === 'generated_image') return 'Image'
  if (f.includes('image') || f.includes('media')) return 'Media'
  if (f.includes('seo')) return 'SEO'
  if (f.includes('tag')) return 'Tags'
  if (f.includes('title')) return 'Title'
  if (f.includes('description')) return 'Description'
  return null
}

/**
 * Error boundary component to isolate single proposal failures.
 */
class ProposalItemErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false }
  }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  componentDidCatch(error, errorInfo) {
    console.error('PendingProposalsPanel: error rendering proposal item', error, errorInfo)
  }

  render() {
    if (this.state.hasError) {
      return (
        <Card padding="300">
          <BlockStack gap="100">
            <Text variant="bodySm" tone="critical">
              Unable to display this proposal.
            </Text>
          </BlockStack>
        </Card>
      )
    }
    return this.props.children
  }
}

export function PendingProposalsPanel({
  proposals = [],
  total = null,
  error = null,
  onRefresh,
  loading = false,
  onApproveProposal,
  onRejectProposal,
  onBulkApprove,
  actionLoading = false,
}) {
  const [selectedProposalForReview, setSelectedProposalForReview] = useState(null)
  const [actingProposalId, setActingProposalId] = useState(null)

  // Same rule as the backend: approval_status AND lifecycle_status are "pending"
  // (a missing lifecycle_status falls back to approval_status). Dedupe by proposal_id.
  const pendingProposals = (() => {
    if (!Array.isArray(proposals)) return []
    const seenIds = new Set()
    const out = []
    for (const p of proposals) {
      if (!p || typeof p !== 'object') continue
      const approval = String(p.approval_status || 'pending').toLowerCase()
      const lifecycle = String(p.lifecycle_status || approval).toLowerCase()
      if (approval !== 'pending' || lifecycle !== 'pending') continue
      const pid = String(p.proposal_id || p._id || p.id || '')
      if (pid && seenIds.has(pid)) continue
      if (pid) seenIds.add(pid)
      out.push(p)
    }
    return out
  })()
  // Pending count must equal unique pending proposals (use total only when paginated beyond loaded batch).
  const displayCount =
    typeof total === 'number' && Array.isArray(proposals) && proposals.length >= 50 && total > pendingProposals.length
      ? total
      : pendingProposals.length

  const handleApprove = async (proposal) => {
    if (!proposal || actionLoading) return
    const pid = proposal._id || proposal.proposal_id || proposal.id
    if (!pid) return
    setActingProposalId(pid)
    try {
      if (typeof onApproveProposal === 'function') {
        await onApproveProposal(proposal)
      }
    } finally {
      setActingProposalId(null)
    }
  }

  const handleReject = async (proposal) => {
    if (!proposal || actionLoading) return
    const pid = proposal._id || proposal.proposal_id || proposal.id
    if (!pid) return
    setActingProposalId(pid)
    try {
      if (typeof onRejectProposal === 'function') {
        await onRejectProposal(proposal)
      }
    } finally {
      setActingProposalId(null)
    }
  }

  const handleBulkApprove = async () => {
    if (actionLoading || pendingProposals.length === 0) return
    if (typeof onBulkApprove === 'function') {
      await onBulkApprove(pendingProposals)
    }
  }

  return (
    <Box>
      {/* Panel Header (Fixed at top) */}
      <Box paddingBlockEnd="200">
        <Card padding="300">
          <BlockStack gap="300">
            <InlineStack align="space-between" blockAlign="center" wrap>
              <InlineStack gap="200" blockAlign="center">
                <Clock size={16} />
                <Text variant="headingSm" as="h3">
                  Pending Proposals ({displayCount})
                </Text>
                {displayCount > pendingProposals.length && (
                  <Text variant="bodySm" as="span" tone="subdued">
                    showing {pendingProposals.length}
                  </Text>
                )}
              </InlineStack>
              {typeof onRefresh === 'function' && (
                <Button
                  size="slim"
                  icon={<RefreshCw size={14} />}
                  onClick={onRefresh}
                  loading={loading}
                  accessibilityLabel="Refresh pending proposals"
                >
                  Refresh
                </Button>
              )}
              {pendingProposals.length > 1 && (
                <Button
                  variant="primary"
                  size="slim"
                  icon={<CheckCircle size={14} />}
                  onClick={handleBulkApprove}
                  disabled={actionLoading || loading}
                >
                  Approve All & Push
                </Button>
              )}
            </InlineStack>
            <Text variant="bodyXs" tone="subdued">
              Review and push live changes directly to your connected Shopify store.
            </Text>
          </BlockStack>
        </Card>
      </Box>

      {/* Review Modal / Expanded Details */}
      {selectedProposalForReview && (
        <Box paddingBlockEnd="200">
          <Card padding="400">
            <BlockStack gap="300">
              <InlineStack align="space-between" blockAlign="center">
                <InlineStack gap="200" blockAlign="center">
                  <Eye size={14} />
                  <Text variant="headingSm" as="h4">
                    Reviewing:{' '}
                    {selectedProposalForReview.product_title ||
                      selectedProposalForReview.title ||
                      'Product Improvement'}
                  </Text>
                </InlineStack>
                <Button
                  size="micro"
                  icon={<X size={12} />}
                  onClick={() => setSelectedProposalForReview(null)}
                />
              </InlineStack>
              <Divider />

              {/* Before / After Preview */}
              <BlockStack gap="200">
                <Text variant="bodyXs" fontWeight="bold" tone="subdued">
                  BEFORE (CURRENT SHOPIFY):
                </Text>
                <Box
                  background="bg-surface-secondary"
                  padding="200"
                  borderRadius="100"
                >
                  <Text variant="bodySm" as="p">
                    {formatDetailText(
                      selectedProposalForReview.current_description ||
                      selectedProposalForReview.current_value ||
                      selectedProposalForReview.current_values,
                      'Empty description in Shopify.'
                    )}
                  </Text>
                </Box>

                <Text variant="bodyXs" fontWeight="bold" tone="subdued">
                  AFTER (PROPOSED CHANGE):
                </Text>
                <Box
                  background="bg-surface-success"
                  padding="200"
                  borderRadius="100"
                >
                  <Text variant="bodySm" as="p">
                    {formatDetailText(
                      selectedProposalForReview.proposed_description ||
                      selectedProposalForReview.proposed_value ||
                      selectedProposalForReview.proposed_updates,
                      'Proposed changes ready.'
                    )}
                  </Text>
                </Box>
              </BlockStack>

              <InlineStack gap="200" align="end">
                <Button
                  tone="critical"
                  size="slim"
                  icon={<X size={14} />}
                  onClick={() => {
                    handleReject(selectedProposalForReview)
                    setSelectedProposalForReview(null)
                  }}
                  disabled={actionLoading}
                >
                  Reject
                </Button>
                <Button
                  variant="primary"
                  size="slim"
                  icon={<Check size={14} />}
                  onClick={() => {
                    handleApprove(selectedProposalForReview)
                    setSelectedProposalForReview(null)
                  }}
                  disabled={actionLoading}
                >
                  Approve & Push to Shopify
                </Button>
              </InlineStack>
            </BlockStack>
          </Card>
        </Box>
      )}

      {/* Proposals List (Independently Scrollable) */}
      <Box>
        {/* Load error: never show an empty list as "no proposals" when the request failed */}
        {error && (
          <Banner tone="critical" title="Could not load pending proposals">
            <Text as="p" variant="bodySm">{error}</Text>
          </Banner>
        )}

        {/* Loading state */}
        {loading && pendingProposals.length === 0 && (
          <Card padding="400">
            <InlineStack align="center" blockAlign="center" gap="200">
              <Spinner size="small" />
              <Text variant="bodySm" tone="subdued">
                Loading pending proposals...
              </Text>
            </InlineStack>
          </Card>
        )}

        {/* Empty State */}
        {!loading && !error && pendingProposals.length === 0 && (
          <Card padding="400">
            <EmptyState
              heading="No Pending Proposals"
            >
              <Text variant="bodySm" as="p" tone="subdued">
                All proposals have been approved, pushed, or rejected. Ask the agent in chat to audit or improve more products.
              </Text>
            </EmptyState>
          </Card>
        )}

        <BlockStack gap="300">
          {pendingProposals.map((proposal, index) => {
            const pid =
              proposal._id ||
              proposal.proposal_id ||
              proposal.id ||
              `proposal_${index}`
            const isActing = actingProposalId === pid
            const field =
              proposal.field ||
              proposal.target_field ||
              proposal.improvement_type ||
              (proposal.proposed_updates && typeof proposal.proposed_updates === 'object'
                ? Object.keys(proposal.proposed_updates)[0]
                : '')

            const imgUrl = resolveImageUrl(proposal)
            // Show the fields the proposal really changes (proposed_updates) before
            // falling back to generic labels such as improvement_type.
            const fieldBadges = (() => {
              const u = proposal.proposed_updates
              const keys = u && typeof u === 'object' && !Array.isArray(u) ? Object.keys(u) : []
              const realKeys = [...keys]
              if (proposal.category_proposal) realKeys.push('category_proposal')
              if (proposal.generated_image) realKeys.push('generated_image')
              if (Array.isArray(proposal.alt_text_proposals) && proposal.alt_text_proposals.length > 0) {
                realKeys.push('alt_text_proposals')
              }
              const candidates = realKeys.length > 0
                ? realKeys
                : (proposal.proposed_description ? ['description'] : [field])
              const out = []
              for (const k of candidates) {
                const label = getFieldLabel(k)
                if (label && !out.some((b) => b.label === label)) out.push({ key: k, label })
              }
              return out
            })()
            const productTitle =
              (typeof proposal.product_title === 'string' && proposal.product_title.trim()) ||
              (typeof proposal.title === 'string' && proposal.title.trim()) ||
              'Shopify Product'

            const rawPreview =
              proposal.proposed_description ||
              proposal.proposed_value ||
              proposal.proposed_updates ||
              proposal
            const previewSnippet = formatPreviewSnippet(
              extractProposalPreview(proposal) || rawPreview,
              100
            )

            return (
              <ProposalItemErrorBoundary key={pid}>
                <Card padding="300">
                  <BlockStack gap="200">
                    <InlineStack gap="200" blockAlign="start" wrap={false}>
                      {imgUrl ? (
                        <Thumbnail
                          source={imgUrl}
                          alt={productTitle}
                          size="small"
                        />
                      ) : (
                        <Box
                          background="bg-surface-secondary"
                          borderRadius="100"
                          padding="200"
                        >
                          <Layers size={20} />
                        </Box>
                      )}
                      <BlockStack gap="050" inlineAlign="start">
                        <Text variant="bodySm" fontWeight="bold" truncate>
                          {productTitle}
                        </Text>
                        <InlineStack gap="100" blockAlign="center">
                          {fieldBadges.map(({ key, label }) => (
                            <Badge key={label} tone="info">
                              <InlineStack gap="100" blockAlign="center">
                                {getFieldIcon(key)}
                                <span>{label}</span>
                              </InlineStack>
                            </Badge>
                          ))}
                          <Badge tone="attention">Pending</Badge>
                          {proposal.changed_in_shopify && (
                            <Badge tone="warning">Changed in Shopify since proposal</Badge>
                          )}
                        </InlineStack>
                      </BlockStack>
                    </InlineStack>

                    {previewSnippet ? (
                      <Box
                        background="bg-surface-secondary"
                        padding="150"
                        borderRadius="100"
                      >
                        <Text variant="bodyXs" as="p" tone="subdued" truncate>
                          {previewSnippet}
                        </Text>
                      </Box>
                    ) : null}

                    <Divider />

                    <InlineStack align="space-between" blockAlign="center" wrap>
                      <Button
                        size="micro"
                        icon={<Eye size={12} />}
                        onClick={() => setSelectedProposalForReview(proposal)}
                      >
                        Review
                      </Button>
                      <InlineStack gap="150" blockAlign="center">
                        <Button
                          size="micro"
                          tone="critical"
                          icon={<X size={12} />}
                          onClick={() => handleReject(proposal)}
                          disabled={actionLoading || isActing}
                        />
                        <Button
                          variant="primary"
                          size="micro"
                          icon={<Check size={12} />}
                          onClick={() => handleApprove(proposal)}
                          disabled={actionLoading || isActing}
                          loading={isActing}
                        >
                          Approve & Push
                        </Button>
                      </InlineStack>
                    </InlineStack>
                  </BlockStack>
                </Card>
              </ProposalItemErrorBoundary>
            )
          })}
        </BlockStack>
      </Box>
    </Box>
  )
}

export default PendingProposalsPanel