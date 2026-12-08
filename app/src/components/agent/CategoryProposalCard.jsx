import { useEffect, useState } from 'react'
import { Badge, BlockStack, Box, Button, Card, Divider, InlineStack, Text } from '@shopify/polaris'
import { ArrowRight, Check, X } from 'lucide-react'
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
    const ids = [...openIds]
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
    if (kind === 'approve' && failedCount === 0 && waiting > 0 && typeof onSendMessage === 'function') {
      setTimeout(() => onSendMessage('Which products are missing categories.'), 800)
    }
  }

  if (rows.length === 0 && waiting === 0) return null

  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="300">
          <InlineStack align="space-between" blockAlign="center" wrap>
            <BlockStack gap="100">
              <Text variant="headingSm" as="h4">Shopify category proposals</Text>
              <Text variant="bodyXs" as="p" tone="subdued">
                {`${result.uncategorized_count ?? rows.length} of ${result.total_inspected ?? '?'} products have no category. ${rows.length} proposals ready. Nothing changes in Shopify until you approve.`}
              </Text>
            </BlockStack>
            <InlineStack gap="200">
              <Button
                variant="primary"
                tone="success"
                icon={<Check size={14} />}
                disabled={busy || openIds.length === 0}
                loading={busy}
                onClick={() => runBulk('approve')}
              >
                {`Approve All (${openIds.length})`}
              </Button>
              <Button
                tone="critical"
                icon={<X size={14} />}
                disabled={busy || openIds.length === 0}
                onClick={() => runBulk('reject')}
              >
                Reject All
              </Button>
            </InlineStack>
          </InlineStack>

          <Divider />

          <BlockStack gap="200">
            {rows.map((row) => {
              const id = row.proposal_id
              const state = states[id]
              const finished = state && FINISHED.has(state.status)
              const working = state?.status === 'busy'
              return (
                <Box key={id} background="bg-surface-secondary" padding="300" borderRadius="200">
                  <InlineStack align="space-between" blockAlign="start" gap="300" wrap>
                    <BlockStack gap="100">
                      <Text variant="bodySm" as="span" fontWeight="semibold">{row.title || 'Product'}</Text>
                      <InlineStack gap="150" blockAlign="center" wrap>
                        <Text variant="bodyXs" as="span" tone="subdued">{categoryName(row.current_category)}</Text>
                        <ArrowRight size={12} />
                        <Text variant="bodyXs" as="span">{categoryName(row.proposed_category)}</Text>
                        {row.confidence ? (
                          <Badge tone={row.confidence === 'high' ? 'success' : 'attention'}>
                            {`${row.confidence} confidence`}
                          </Badge>
                        ) : null}
                      </InlineStack>
                      {row.reason ? (
                        <Text variant="bodyXs" as="p" tone="subdued">{row.reason}</Text>
                      ) : null}
                      {state?.status === 'failed' ? (
                        <Text variant="bodyXs" as="p" tone="critical">
                          {state.message || 'Could not apply this category.'}
                        </Text>
                      ) : null}
                    </BlockStack>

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
                Next 10 products
              </Button>
            </InlineStack>
          ) : null}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default CategoryProposalCard