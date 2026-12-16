import { useState } from 'react'
import { Badge, BlockStack, Box, Button, Card, Divider, InlineGrid, InlineStack, Text } from '@shopify/polaris'
import { Check, X } from 'lucide-react'
import BulkProposalCenter from './BulkProposalCenter'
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
  const openCount = rows.filter((row) => ['pending', 'busy'].includes(statusOf(row))).length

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
    const ids = pendingRows.slice(0, 10).map((row) => row.proposal_id)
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
    if (kind === 'approve' && runFailures === 0 && waiting > 0 && pendingRows.length <= 10 && typeof onSendMessage === 'function') {
      setTimeout(() => onSendMessage(NEXT_BATCH_MESSAGE), 800)
    }
  }

  if (rows.length === 0 && waiting === 0) return null

  return (
    <Box paddingBlock="200">
      <Card>
        <BlockStack gap="300">
          <BlockStack gap="100">
            <Text variant="headingSm" as="h4">Alt text proposals for product images</Text>
            <Text variant="bodyXs" as="p" tone="subdued">
              {`${result.missing_products ?? rows.length} of ${result.total_inspected ?? '?'} products have images without alt text. Alt text is added to existing images only.`}
            </Text>
            {verifiedCount > 0 ? (
              <Text variant="bodyXs" as="p" tone="success">
                {`${verifiedCount} applied and verified in Shopify.`}
              </Text>
            ) : null}
          </BlockStack>

          {openCount === 0 && failedCount > 0 ? null : (
            <BulkProposalCenter
              total={rows.length}
              openCount={openCount}
              waiting={waiting}
              busy={busy}
              onApprove={() => runBulk('approve')}
              onReject={() => runBulk('reject')}
            />
          )}

          <Divider />

          <BlockStack gap="200">
            {rows.map((row) => {
              const id = row.proposal_id
              const status = statusOf(row)
              const working = status === 'busy'
              const images = Array.isArray(row.images) ? row.images : []
              return (
                <Box key={id} background="bg-surface-secondary" padding="300" borderRadius="200">
                  <BlockStack gap="200">
                    <BlockStack gap="100">
                      <Text variant="bodySm" as="span" fontWeight="semibold">{row.title || 'Product'}</Text>
                      {images.slice(0, 3).map((img, idx) => (
                        <BlockStack key={img.media_id || idx} gap="100">
                          <Text variant="bodyXs" as="p" fontWeight="semibold">{`Image ${idx + 1}`}</Text>
                          <InlineGrid columns={{ xs: 1, sm: 2 }} gap="200">
                            <Box background="bg-surface" padding="200" borderRadius="200">
                              <Text variant="bodyXs" as="p" tone="subdued">Current alt text</Text>
                              <Text variant="bodySm" as="p">{img.current_alt || 'No alt text'}</Text>
                            </Box>
                            <Box background="bg-surface-success" padding="200" borderRadius="200">
                              <Text variant="bodyXs" as="p" tone="success">Proposed alt text</Text>
                              <Text variant="bodySm" as="p">{img.proposed_alt}</Text>
                            </Box>
                          </InlineGrid>
                        </BlockStack>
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

                    <InlineStack align="end">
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
                  </BlockStack>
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
                {`Next ${Math.min(10, waiting)} ${Math.min(10, waiting) === 1 ? 'product' : 'products'}`}
              </Button>
            </InlineStack>
          ) : null}
        </BlockStack>
      </Card>
    </Box>
  )
}

export default AltTextProposalCard
