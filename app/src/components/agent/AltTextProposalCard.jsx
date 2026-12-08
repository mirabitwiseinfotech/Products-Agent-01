import { useState } from 'react'
import { Badge, BlockStack, Box, Button, Card, Divider, InlineStack, Text } from '@shopify/polaris'
import { Check, X } from 'lucide-react'
import {
  approveAltTextProposal,
  rejectAltTextProposal,
  bulkApproveAltTextProposals,
  bulkRejectAltTextProposals,
} from '../../services/api'

const CHUNK = 50
const FINISHED = new Set(['verified', 'rejected'])
const NEXT_BATCH_MESSAGE = 'Improve missing alt text in my store.'

function errorText(err) {
  return err?.response?.data?.detail || err?.message || 'Request failed.'
}

export function AltTextProposalCard({ result = {}, onSendMessage }) {
  const [states, setStates] = useState({})
  const [busy, setBusy] = useState(false)

  const rows = (Array.isArray(result.alt_proposals) ? result.alt_proposals : []).filter(
    (row) => row && row.proposal_id
  )
  const waiting = Number(result.waiting || 0)
  const rejectedEarlier = Number(result.rejected_count || 0)

  const merge = (patch) => setStates((prev) => ({ ...prev, ...patch }))
  const statusOf = (row) => {
    const local = states[row.proposal_id]?.status
    if (local) return local
    return row.status === 'failed' ? 'failed' : 'pending'
  }
  const messageOf = (row) => states[row.proposal_id]?.message || row.message || ''

  const pendingRows = rows.filter((row) => statusOf(row) === 'pending')
  const verifiedCount = rows.filter((row) => statusOf(row) === 'verified').length
  const failedCount = rows.filter((row) => statusOf(row) === 'failed').length

  const runOne = async (row, kind) => {
    const id = row.proposal_id
    if (busy) return
    setBusy(true)
    merge({ [id]: { status: 'busy' } })
    try {
      if (kind === 'approve') {
        const res = await approveAltTextProposal(id)
        const bad = res?.verified === false || res?.status === 'failed'
        merge({
          [id]: bad
            ? { status: 'failed', message: res?.message || 'Shopify did not confirm the alt text.' }
            : { status: 'verified', message: res?.message },
        })
      } else {
        await rejectAltTextProposal(id)
        merge({ [id]: { status: 'rejected' } })
      }
    } catch (err) {
      merge({ [id]: { status: 'failed', message: errorText(err) } })
    } finally {
      setBusy(false)
    }
  }

  const runBulk = async (kind) => {
    if (busy || pendingRows.length === 0) return
    setBusy(true)
    const ids = pendingRows.map((row) => row.proposal_id)
    const start = {}
    ids.forEach((id) => { start[id] = { status: 'busy' } })
    merge(start)
    const call = kind === 'approve' ? bulkApproveAltTextProposals : bulkRejectAltTextProposals
    const done = kind === 'approve' ? 'verified' : 'rejected'
    let runFailures = 0
    for (let i = 0; i < ids.length; i += CHUNK) {
      const chunk = ids.slice(i, i + CHUNK)
      const patch = {}
      try {
        const res = await call(chunk)
        for (const r of res?.results || []) {
          patch[r.proposal_id] = r.ok
            ? { status: done, message: r.message }
            : { status: 'failed', message: r.message || 'Could not apply this alt text.' }
        }
        chunk.forEach((id) => {
          if (!patch[id]) patch[id] = { status: 'failed', message: 'No result returned.' }
        })
      } catch (err) {
        chunk.forEach((id) => { patch[id] = { status: 'failed', message: errorText(err) } })
      }
      runFailures += Object.values(patch).filter((v) => v.status === 'failed').length
      merge(patch)
    }
    setBusy(false)
    if (kind === 'approve' && runFailures === 0 && waiting > 0 && typeof onSendMessage === 'function') {
      setTimeout(() => onSendMessage(NEXT_BATCH_MESSAGE), 800)
    }
  }

  if (rows.length === 0 && waiting === 0) return null

  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="300">
          <InlineStack align="space-between" blockAlign="center" wrap>
            <BlockStack gap="100">
              <Text variant="headingSm" as="h4">Alt text proposals for product images</Text>
              <Text variant="bodyXs" as="p" tone="subdued">
                {`${result.missing_products ?? rows.length} products have images without alt text (${result.total_inspected ?? '?'} inspected). ${pendingRows.length} proposals ready. Alt text is added to existing images only, and nothing changes in Shopify until you approve.`}
              </Text>
              {verifiedCount > 0 ? (
                <Text variant="bodyXs" as="p" tone="success">
                  {`${verifiedCount} applied and verified in Shopify.`}
                </Text>
              ) : null}
            </BlockStack>
            <InlineStack gap="200">
              <Button
                variant="primary"
                tone="success"
                icon={<Check size={14} />}
                disabled={busy || pendingRows.length === 0}
                loading={busy}
                onClick={() => runBulk('approve')}
              >
                {`Approve All (${pendingRows.length})`}
              </Button>
              <Button
                tone="critical"
                icon={<X size={14} />}
                disabled={busy || pendingRows.length === 0}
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
              const status = statusOf(row)
              const working = status === 'busy'
              const images = Array.isArray(row.images) ? row.images : []
              return (
                <Box key={id} background="bg-surface-secondary" padding="300" borderRadius="200">
                  <InlineStack align="space-between" blockAlign="start" gap="300" wrap>
                    <BlockStack gap="100">
                      <Text variant="bodySm" as="span" fontWeight="semibold">{row.title || 'Product'}</Text>
                      {images.slice(0, 3).map((img, idx) => (
                        <Text key={img.media_id || idx} variant="bodyXs" as="p" tone="subdued">
                          {`Image ${idx + 1}: ${img.proposed_alt}`}
                        </Text>
                      ))}
                      {images.length > 3 ? (
                        <Text variant="bodyXs" as="p" tone="subdued">{`+${images.length - 3} more image(s)`}</Text>
                      ) : null}
                      {status === 'verified' && messageOf(row) ? (
                        <Text variant="bodyXs" as="p" tone="success">{messageOf(row)}</Text>
                      ) : null}
                      {status === 'failed' ? (
                        <Text variant="bodyXs" as="p" tone="critical">
                          {messageOf(row) || 'Could not apply this alt text.'}
                        </Text>
                      ) : null}
                    </BlockStack>

                    {status === 'verified' ? (
                      <Badge tone="success">Applied and verified in Shopify</Badge>
                    ) : status === 'rejected' ? (
                      <Badge>Rejected</Badge>
                    ) : (
                      <InlineStack gap="150">
                        <Button
                          size="slim"
                          tone="critical"
                          icon={<X size={12} />}
                          disabled={busy || working}
                          onClick={() => runOne(row, 'reject')}
                        >
                          Reject
                        </Button>
                        <Button
                          size="slim"
                          variant="primary"
                          icon={<Check size={12} />}
                          loading={working}
                          disabled={busy || working}
                          onClick={() => runOne(row, 'approve')}
                        >
                          {status === 'failed' ? 'Retry' : 'Approve & Apply'}
                        </Button>
                      </InlineStack>
                    )}
                  </InlineStack>
                </Box>
              )
            })}
          </BlockStack>

          {failedCount > 0 ? (
            <Text variant="bodyXs" as="p" tone="critical">
              {`${failedCount} update(s) failed and were not applied. Use Retry on each one.`}
            </Text>
          ) : null}
          {rejectedEarlier > 0 ? (
            <Text variant="bodyXs" as="p" tone="subdued">
              {`${rejectedEarlier} product(s) were rejected earlier and are skipped.`}
            </Text>
          ) : null}

          {waiting > 0 ? (
            <InlineStack align="space-between" blockAlign="center" wrap>
              <Text variant="bodySm" as="span" tone="subdued">{`${waiting} more products are waiting.`}</Text>
              <Button
                size="slim"
                disabled={busy || typeof onSendMessage !== 'function'}
                onClick={() => onSendMessage(NEXT_BATCH_MESSAGE)}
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

export default AltTextProposalCard
