import { Card, Box, Text, InlineStack, BlockStack, Badge, Banner, Button } from '@shopify/polaris'
import TaskStatus from './TaskStatus'
import ProposalCard from './ProposalCard'
import ImageProposalCard from './ImageProposalCard'
import AuditSummaryCard from './AuditSummaryCard'
import MissingProductsCard from './MissingProductsCard'

export function ChatMessage({
  message,
  onConfirmTask,
  confirming = false,
  loading = false,
  onSendMessage,
}) {
  const isMerchant = message.role === 'merchant' || message.role === 'user'

  if (isMerchant) {
    return (
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '16px' }}>
        <div style={{ maxWidth: '80%', display: 'flex', gap: '10px', alignItems: 'flex-start' }}>
          <div
            style={{
              backgroundColor: '#008060',
              color: '#ffffff',
              padding: '12px 16px',
              borderRadius: '16px 16px 2px 16px',
              fontSize: '14px',
              lineHeight: '1.5',
              wordBreak: 'break-word',
              boxShadow: '0 1px 3px rgba(0,0,0,0.1)',
            }}
          >
            {message.content}
          </div>
          <div
            style={{
              width: '32px',
              height: '32px',
              borderRadius: '50%',
              backgroundColor: '#202124',
              color: '#fff',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontWeight: '600',
              fontSize: '13px',
              flexShrink: 0,
            }}
          >
            M
          </div>
        </div>
      </div>
    )
  }

  // Agent Message
  const result = message.result || {}
  const proposals = result.proposals || (result.current_proposal_id ? [result] : [])
  const hasInlineProposal =
    (result.requires_merchant_approval && message.taskId) ||
    proposals.length > 0

  // Research permission: task is awaiting the merchant to allow or deny external research
  const isAwaitingResearchPermission =
    message.status === 'awaiting_research_permission' &&
    message.taskId &&
    !hasInlineProposal

  const auditSummary = result.audit_summary
  const missingCandidates =
    result.candidates ||
    result.description_candidates ||
    result.audit_results ||
    result.results ||
    []
  const hasMissingCandidates = Array.isArray(missingCandidates) && missingCandidates.length > 0 && !hasInlineProposal

  return (
    <div style={{ display: 'flex', justifyContent: 'flex-start', marginBottom: '20px' }}>
      <div style={{ maxWidth: '92%', width: '100%', display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
        {/* Agent Avatar */}
        <div
          style={{
            width: '36px',
            height: '36px',
            borderRadius: '50%',
            backgroundColor: '#008060',
            color: '#ffffff',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontWeight: 'bold',
            fontSize: '14px',
            flexShrink: 0,
            boxShadow: '0 2px 4px rgba(0,128,96,0.25)',
          }}
        >
          🤖
        </div>

        {/* Message Bubble & Content */}
        <div
          style={{
            flex: 1,
            backgroundColor: '#ffffff',
            border: '1px solid #e1e3e5',
            borderRadius: '4px 16px 16px 16px',
            padding: '16px 20px',
            boxShadow: '0 1px 3px rgba(0,0,0,0.05)',
          }}
        >
          <BlockStack gap="300">
            <InlineStack align="space-between" blockAlign="center">
              <InlineStack gap="200" blockAlign="center">
                <Text variant="headingSm" as="span">
                  Shopify Agent
                </Text>
                <Badge tone="success">Verified AI</Badge>
              </InlineStack>
              {message.status && (
                <TaskStatus status={message.status} taskType={result.task_type} />
              )}
            </InlineStack>

            <Text variant="bodyMd" as="div">
              <div
                style={{
                  whiteSpace: 'pre-line',
                  lineHeight: '1.6',
                  color: '#202223',
                  fontSize: '14px',
                }}
              >
                {message.content}
              </div>
            </Text>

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
            {auditSummary && (
              <AuditSummaryCard
                summary={auditSummary}
                onActionClick={onSendMessage}
              />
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
                onImproveProduct={(prod, actionType = 'improve_all_issues') => {
                  if (onSendMessage) {
                    const title = prod.title || prod.product_title || prod.product_id
                    if (actionType === 'inspect_issues' || actionType === 'inspect') {
                      onSendMessage(`Inspect all issues for ${title}`)
                    } else if (actionType === 'improve_all_issues' || actionType === 'all') {
                      onSendMessage(`Improve all issues for ${title}`)
                    } else if (actionType === 'seo') {
                      onSendMessage(`Improve SEO for ${title}`)
                    } else if (actionType === 'image') {
                      onSendMessage(`Improve image for ${title}`)
                    } else if (actionType === 'title') {
                      onSendMessage(`Improve title for ${title}`)
                    } else if (actionType === 'tags') {
                      onSendMessage(`Improve tags for ${title}`)
                    } else if (actionType === 'description') {
                      onSendMessage(`Improve description for ${title}`)
                    } else {
                      onSendMessage(`Improve all issues for ${title}`)
                    }
                  }
                }}
              />
            )}

            {/* Bulk Proposals Review Bar */}
            {hasInlineProposal && proposals.length > 1 && (() => {
              const isEligible = (p) =>
                p &&
                p.approval_status === 'pending' &&
                !p.is_read_only &&
                p.improvement_type !== 'image' &&
                Object.keys(p.proposed_updates || {}).length > 0

              const eligibleProposals = proposals.filter(isEligible)
              const eligibleIds = eligibleProposals.map((p) => p.proposal_id || p._id).filter(Boolean)
              const pendingProposals = proposals.filter((p) => p.approval_status === 'pending')
              const isPromptOnlyBatch = proposals.every(
                (p) => p.is_read_only || p.improvement_type === 'image' || !p.proposed_updates || Object.keys(p.proposed_updates).length === 0
              )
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
                            {isPromptOnlyBatch
                              ? failedPrompts.length > 0 && successfulPrompts.length > 0
                                ? `${successfulPrompts.length} of ${proposals.length} tailored photography prompt briefs generated (${failedPrompts.length} failed). Copy prompts below to use in your studio or AI image tools.`
                                : successfulPrompts.length === 0
                                ? `Failed to generate photography prompt briefs for all ${proposals.length} products.`
                                : `${successfulPrompts.length} tailored photography prompt briefs generated. Copy prompts below to use in your studio or AI image tools.`
                              : `${eligibleProposals.length} proposals eligible for Shopify update. No changes are applied until you explicitly approve.`}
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

            {/* Multi-Product / Job Batch Progress Indicator */}
            {result.description_candidates && result.description_candidates.length > 1 && (
              <Box paddingBlock="100">
                <Banner tone="info">
                  <InlineStack align="space-between" blockAlign="center">
                    <Text variant="bodySm" fontWeight="semibold">
                      Job Progress: {result.products_inspected ?? Math.min(result.description_candidates.length, (result.current_candidate_index ?? 0) + 1)} of {result.total_selected ?? result.description_candidates.length} selected products processed ({result.proposals_prepared ?? proposals.length} proposals prepared)
                    </Text>
                    <InlineStack gap="200" blockAlign="center">
                      <Badge tone="info">
                        {result.remaining_products ?? Math.max(0, (result.total_selected ?? result.description_candidates.length) - (result.products_inspected ?? 0))} remaining in job
                      </Badge>
                      {(result.remaining_products > 0) && onSendMessage && (
                        <Button
                          size="micro"
                          variant="plain"
                          disabled={confirming}
                          onClick={() => onSendMessage('Process next batch')}
                        >
                          Process next batch →
                        </Button>
                      )}
                    </InlineStack>
                  </InlineStack>
                </Banner>
              </Box>
            )}

            {/* Inline Proposal Review Cards */}
            {hasInlineProposal && proposals.map((prop, idx) => {
              const isImage = prop.improvement_type === 'image' || (prop.target_fields && prop.target_fields.length === 1 && prop.target_fields[0] === 'media') || Boolean(prop.proposed_updates?.media)
              if (isImage) {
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
                  proposal={prop}
                  taskId={message.taskId}
                  onConfirm={onConfirmTask}
                  confirming={confirming}
                />
              )
            })}

            {message.timestamp && (
              <Box paddingBlockStart="100">
                <Text variant="bodyXs" tone="subdued">
                  {new Date(message.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                </Text>
              </Box>
            )}
          </BlockStack>
        </div>
      </div>
    </div>
  )
}

export default ChatMessage
