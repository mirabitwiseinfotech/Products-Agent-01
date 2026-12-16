import { useEffect, useState } from 'react'
import { Badge, BlockStack, Box, Button, Card, Divider, InlineGrid, InlineStack, Text } from '@shopify/polaris'
import { Check, X } from 'lucide-react'
import BulkProposalCenter from './BulkProposalCenter'
import {
  approveCategoryProposal,
  rejectCategoryProposal,
  bulkApproveCategoryProposals,
  bulkRejectCategoryProposals,
} from '../../services/api'

const CHUNK = 50
const FINISHED = new Set(['verified', 'rejected'])

function categoryName(category) {
  if (!category) return 'Uncategorized'
  if (typeof category === 'string') return category
  return category.fullName || 'Uncategorized'
}

function errorText(err) {
  return err?.response?.data?.detail || err?.message || 'Request failed.'
}

export function CategoryProposalCard({ result = {}, onSendMessage }) {
  const [states, setStates] = useState({})
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const onChanged = (event) => {
      const { ids, status } = event.detail || {}
      if (!Array.isArray(ids) || ids.length === 0 || !status) return
      setStates((prev) => {
        const next = { ...prev }
        ids.forEach((id) => { next[id] = { status } })
        return next
      })
    }
    window.addEventListener('pga:proposals-changed', onChanged)
    return () => window.removeEventListener('pga:proposals-changed', onChanged)
  }, [])

  const items = Array.isArray(result.products) ? result.products : []
  const rows = items.filter((item) => item && item.proposal_id)
  const waiting = items.filter((item) => item && item.suggestion_status === 'not_requested').length
  const unproposed = items.filter(
    (item) => item && !item.proposal_id && item.suggestion_status !== 'not_requested'
  ).length
  const openIds = rows
    .map((row) => row.proposal_id)
    .filter((id) => !FINISHED.has(states[id]?.status))

  const merge = (patch) => setStates((prev) => ({ ...prev, ...patch }))

  const runOne = async (row, kind) => {
    const id = row.proposal_id
    if (busy) return
    setBusy(true)
    merge({ [id]: { status: 'busy' } })
    try {
      if (kind === 'approve') {
        const res = await approveCategoryProposal(id, row.proposed_category?.id)
        const bad = res?.verified === false || ['failed', 'verification_failed'].includes(res?.status)
        merge({ [id]: bad ? { status: 'failed', message: res?.message } : { status: 'verified' } })
      } else {
        await rejectCategoryProposal(id)
        merge({ [id]: { status: 'rejected' } })
      }
    } catch (err) {
      merge({ [id]: { status: 'failed', message: errorText(err) } })
    } finally {
      setBusy(false)
    }
  }

  const runBulk = async (kind) => {
    if (busy || openIds.length === 0) return
    setBusy(true)
    const ids = openIds.slice(0, 10)
    const start = {}
    ids.forEach((id) => { start[id] = { status: 'busy' } })
    merge(start)
    const call = kind === 'approve' ? bulkApproveCategoryProposals : bulkRejectCategoryProposals
    const done = kind === 'approve' ? 'verified' : 'rejected'
    let failedCount = 0
    for (let i = 0; i < ids.length; i += CHUNK) {
      const chunk = ids.slice(i, i + CHUNK)
      const patch = {}
      try {
        const res = await call(chunk)
        for (const r of res?.results || []) {
          patch[r.proposal_id] = r.ok
            ? { status: done }
            : { status: 'failed', message: r.message }
        }
        chunk.forEach((id) => {
          if (!patch[id]) patch[id] = { status: 'failed', message: 'No result returned.' }
        })
      } catch (err) {
        chunk.forEach((id) => { patch[id] = { status: 'failed', message: errorText(err) } })
      }
      failedCount += Object.values(patch).filter((v) => v.status === 'failed').length
      merge(patch)
    }
    setBusy(false)
    if (kind === 'approve' && failedCount === 0 && waiting > 0 && openIds.length <= 10 && typeof onSendMessage === 'function') {
      setTimeout(() => onSendMessage('Which products are missing categories.'), 800)
    }
  }

  if (rows.length === 0 && waiting === 0) return null

  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="300">
          <BlockStack gap="100">
            <Text variant="headingSm" as="h4">Shopify category proposals</Text>
            <Text variant="bodyXs" as="p" tone="subdued">
              {`${result.uncategorized_count ?? rows.length} of ${result.total_inspected ?? '?'} products have no category.`}
            </Text>
          </BlockStack>

          <BulkProposalCenter
            total={rows.length}
            openCount={openIds.length}
            waiting={waiting}
            busy={busy}
            onApprove={() => runBulk('approve')}
            onReject={() => runBulk('reject')}
          />

          <Divider />

          <BlockStack gap="200">
            {rows.map((row) => {
              const id = row.proposal_id
              const state = states[id]
              const finished = state && FINISHED.has(state.status)
              const working = state?.status === 'busy'
              return (
                <Box key={id} background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <BlockStack gap="100">
                      <Text variant="bodySm" as="span" fontWeight="semibold">{row.title || 'Product'}</Text>
                      <InlineGrid columns={{ xs: 1, sm: 2 }} gap="200">
                        <Box background="bg-surface" padding="200" borderRadius="200">
                          <Text variant="bodyXs" as="p" tone="subdued">Current category</Text>
                          <Text variant="bodySm" as="p">{categoryName(row.current_category)}</Text>
                        </Box>
                        <Box background="bg-surface-success" padding="200" borderRadius="200">
                          <Text variant="bodyXs" as="p" tone="success">Proposed category</Text>
                          <Text variant="bodySm" as="p">{categoryName(row.proposed_category)}</Text>
                        </Box>
                      </InlineGrid>
                      {row.confidence ? (
                        <InlineStack>
                          <Badge tone={row.confidence === 'high' ? 'success' : 'attention'}>
                            {`${row.confidence} confidence`}
                          </Badge>
                        </InlineStack>
                      ) : null}
                      {row.reason ? (
                        <Text variant="bodyXs" as="p" tone="subdued">{row.reason}</Text>
                      ) : null}
                      {state?.status === 'failed' ? (
                        <Text variant="bodyXs" as="p" tone="critical">
                          {state.message || 'Could not apply this category.'}
                        </Text>
                      ) : null}
                    </BlockStack>

                    <InlineStack align="end">
                    {state?.status === 'verified' ? (
                      <Badge tone="success">Applied and verified</Badge>
                    ) : state?.status === 'rejected' ? (
                      <Badge>Rejected</Badge>
                    ) : (
                      <InlineStack gap="150">
                        <Button
                          size="slim"
                          tone="critical"
                          icon={<X size={12} />}
                          disabled={busy || finished}
                          onClick={() => runOne(row, 'reject')}
                        >
                          Reject
                        </Button>
                        <Button
                          size="slim"
                          variant="primary"
                          icon={<Check size={12} />}
                          loading={working}
                          disabled={busy || finished}
                          onClick={() => runOne(row, 'approve')}
                        >
                          Approve & Apply
                        </Button>
                      </InlineStack>
                    )}
                    </InlineStack>
                  </BlockStack>
                </Box>
              )
            })}
          </BlockStack>

          {unproposed > 0 ? (
            <Text variant="bodyXs" as="p" tone="subdued">
              {`${unproposed} product(s) were skipped (rejected before, or no suggestion was available) so the next batches can continue.`}
            </Text>
          ) : null}

          {waiting > 0 ? (
            <InlineStack align="space-between" blockAlign="center" wrap>
              <Text variant="bodySm" as="span" tone="subdued">{`${waiting} more products are waiting.`}</Text>
              <Button
                size="slim"
                disabled={busy || typeof onSendMessage !== 'function'}
                onClick={() => onSendMessage('Which products are missing categories.')}
              >
                {`Next ${Math.min(10, waiting)} ${Math.min(10, waiting) === 1 ? 'product' : 'products'}`}
              </Button>
            </InlineStack>
          ) : null}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default CategoryProposalCard