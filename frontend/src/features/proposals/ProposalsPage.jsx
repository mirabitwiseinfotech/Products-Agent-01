import { useState } from 'react'
import {
  Card,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  Box,
  Divider,
  Layout,
  EmptyState,
  Banner,
  ButtonGroup,
} from '@shopify/polaris'

export function ProposalsPage({
  proposals = [],
  onApproveProposal,
  onRejectProposal,
  actionLoading = false,
}) {
  const [filterType, setFilterType] = useState('all')
  const [copiedId, setCopiedId] = useState(null)

  const handleCopyPrompt = (id, text) => {
    if (!text) return
    navigator.clipboard?.writeText(text).then(() => {
      setCopiedId(id)
      setTimeout(() => setCopiedId(null), 2500)
    })
  }

  const filteredProposals = proposals.filter((p) => {
    const isImage = p.improvement_type === 'image' || p.is_read_only || (!p.proposed_updates && (p.prompt || p.generation_prompt))
    const status = p.status || p.lifecycle_status || p.approval_status || 'pending'
    if (filterType === 'pending') return status === 'pending' && !isImage
    if (filterType === 'approved') return ['approved', 'verified', 'completed'].includes(status)
    if (filterType === 'declined') return ['declined', 'rejected'].includes(status)
    if (filterType === 'image') return isImage
    return true
  })

  return (
    <BlockStack gap="400">
      <Card>
        <BlockStack gap="300">
          <InlineStack align="space-between" blockAlign="center" wrap>
            <BlockStack gap="100">
              <Text variant="headingMd" as="h2">
                Proposals & Merchant Approval Center
              </Text>
              <Text variant="bodySm" tone="subdued">
                Review and approve AI content improvements before they touch live Shopify data.
              </Text>
            </BlockStack>
            <ButtonGroup segmented>
              <Button pressed={filterType === 'all'} onClick={() => setFilterType('all')}>
                All ({proposals.length})
              </Button>
              <Button pressed={filterType === 'pending'} onClick={() => setFilterType('pending')}>
                Pending
              </Button>
              <Button pressed={filterType === 'approved'} onClick={() => setFilterType('approved')}>
                Verified
              </Button>
              <Button pressed={filterType === 'image'} onClick={() => setFilterType('image')}>
                Image Prompts
              </Button>
            </ButtonGroup>
          </InlineStack>
        </BlockStack>
      </Card>

      {filteredProposals.length === 0 ? (
        <Card>
          <EmptyState
            heading={filterType === 'all' ? 'No Proposals Pending Review' : 'No Proposals Found for this Filter'}
            action={{
              content: 'Ask AI Agent in Chat',
              onAction: () => {},
            }}
            image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
          >
            <p>
              When the AI Agent prepares improvements for your products, proposals will appear here for side-by-side comparison and approval.
            </p>
          </EmptyState>
        </Card>
      ) : (
        <BlockStack gap="400">
          {filteredProposals.map((proposal) => {
            const rawStatus = proposal.status || proposal.lifecycle_status || proposal.approval_status || 'pending'
            const isFailed = rawStatus === 'failed' || Boolean(proposal.error)
            const isApproved = ['approved', 'verified', 'completed'].includes(rawStatus) && !isFailed
            const isDeclined = ['declined', 'rejected'].includes(rawStatus)
            const isImage = proposal.improvement_type === 'image' || Boolean(proposal.is_read_only) || (!proposal.proposed_updates && (proposal.prompt || proposal.generation_prompt))
            const isPending = rawStatus === 'pending' && !isApproved && !isDeclined && !isFailed && !isImage

            const statusTone = isApproved
              ? 'success'
              : isFailed
              ? 'critical'
              : isDeclined
              ? 'critical'
              : isImage
              ? 'attention'
              : 'warning'

            const statusLabel = isFailed
              ? 'FAILED'
              : isApproved
              ? 'VERIFIED ON SHOPIFY'
              : isDeclined
              ? 'DECLINED'
              : isImage
              ? 'PROMPT GENERATED'
              : 'PENDING APPROVAL'

            const updates = proposal.proposed_updates || {}
            const currentValues = proposal.current_values || {}
            const cleanProdId = String(proposal.product_id || '').replace(/^gid:\/\/shopify\/Product\//, '')
            const propId = proposal.proposal_id || String(proposal._id || '')

            const impType = proposal.improvement_type || (updates.seo ? 'seo' : updates.descriptionHtml ? 'description' : 'general')
            const typeLabel = isImage
              ? 'Commercial Image Prompt'
              : impType === 'seo'
              ? 'SEO Metadata'
              : impType === 'description'
              ? 'Product Description'
              : 'Catalog Improvement'

            const promptText = proposal.generation_prompt || proposal.prompt || updates.prompt || updates.generation_prompt

            return (
              <Card key={propId || cleanProdId}>
                <BlockStack gap="400">
                  <InlineStack align="space-between" blockAlign="center" wrap>
                    <BlockStack gap="100">
                      <InlineStack gap="200" blockAlign="center">
                        <Text variant="headingSm" as="h3">
                          {proposal.product_title || `Product ID: ${cleanProdId}`}
                        </Text>
                        <Badge tone="info">{typeLabel}</Badge>
                      </InlineStack>
                      <Text variant="bodyXs" tone="subdued">
                        Product ID: {cleanProdId} {propId ? `| Proposal ID: ${propId}` : ''}
                      </Text>
                    </BlockStack>
                    <Badge tone={statusTone}>{statusLabel}</Badge>
                  </InlineStack>

                  <Divider />

                  {/* Image Prompt Brief Card */}
                  {isImage ? (
                    <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                      <BlockStack gap="200">
                        <InlineStack align="space-between" blockAlign="center">
                          <Text variant="headingXs" as="h4">
                            Tailored E-Commerce Photography Prompt
                          </Text>
                          {promptText && (
                            <Button
                              size="micro"
                              variant="plain"
                              onClick={() => handleCopyPrompt(propId, promptText)}
                            >
                              {copiedId === propId ? 'Copied!' : 'Copy Prompt'}
                            </Button>
                          )}
                        </InlineStack>
                        <Text variant="bodySm" as="p">
                          {promptText || 'Commercial photography prompt generated.'}
                        </Text>
                        <Banner tone="info">
                          <p>
                            Image prompt proposals are commercial studio briefs. They do not alter Shopify product fields directly.
                          </p>
                        </Banner>
                      </BlockStack>
                    </Box>
                  ) : (
                    /* Side-by-side comparison for Description / SEO / Content */
                    <Layout>
                      <Layout.Section variant="oneHalf">
                        <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                          <BlockStack gap="200">
                            <Text variant="headingXs" as="h4" tone="subdued">
                              Current Shopify Content
                            </Text>
                            <div style={{ whiteSpace: 'pre-line', fontSize: '13px', lineHeight: '1.4' }}>
                              {currentValues.descriptionHtml ||
                                currentValues.description ||
                                currentValues.seo_title ||
                                currentValues.title ||
                                'No existing content (empty field).'}
                            </div>
                          </BlockStack>
                        </Box>
                      </Layout.Section>

                      <Layout.Section variant="oneHalf">
                        <Box background="bg-surface-success" padding="300" borderRadius="200">
                          <BlockStack gap="200">
                            <Text variant="headingXs" as="h4" tone="success">
                              Proposed Improvement (AI Generated)
                            </Text>
                            <div style={{ whiteSpace: 'pre-line', fontSize: '13px', lineHeight: '1.4' }}>
                              {updates.descriptionHtml ||
                                updates.description ||
                                updates.seo_title ||
                                updates.title ||
                                JSON.stringify(updates, null, 2)}
                            </div>
                          </BlockStack>
                        </Box>
                      </Layout.Section>
                    </Layout>
                  )}

                  {/* Status Banners */}
                  {isApproved && (
                    <Banner tone="success">
                      <p>
                        Proposal approved and applied. Verified against live Shopify catalog.
                      </p>
                    </Banner>
                  )}

                  {isFailed && (
                    <Banner tone="critical">
                      <p>Shopify update failed: {proposal.error || 'Failed to update Shopify product.'}</p>
                    </Banner>
                  )}

                  {isDeclined && (
                    <Banner tone="info">
                      <p>This proposal was declined. No changes were made to your Shopify store.</p>
                    </Banner>
                  )}

                  {/* Action Bar for Pending Proposals */}
                  {isPending && (
                    <>
                      <Divider />
                      <InlineStack align="space-between" blockAlign="center" wrap>
                        <Text variant="bodySm" tone="subdued">
                          Whitelisted fields: title, descriptionHtml, tags, seo, productType.
                        </Text>
                        <InlineStack gap="200">
                          <Button
                            variant="primary"
                            tone="success"
                            onClick={() => onApproveProposal && onApproveProposal(proposal)}
                            loading={actionLoading}
                            disabled={actionLoading}
                          >
                            Approve & Update Shopify
                          </Button>
                          <Button
                            tone="critical"
                            onClick={() => onRejectProposal && onRejectProposal(proposal)}
                            disabled={actionLoading}
                          >
                            Reject
                          </Button>
                        </InlineStack>
                      </InlineStack>
                    </>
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

export default ProposalsPage