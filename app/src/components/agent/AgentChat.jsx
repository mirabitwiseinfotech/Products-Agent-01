import { useRef, useEffect, useState } from 'react'
import {
  Banner,
  BlockStack,
  Box,
  Button,
  Card,
  InlineGrid,
  InlineStack,
  Spinner,
  Text,
} from '@shopify/polaris'
import { Bot, Search, FileText, Image, ClipboardList } from 'lucide-react'
import ChatMessage from './ChatMessage'
import ChatInput from './ChatInput'
// import layout from './agentLayout.module.css'

const PROGRESSIVE_LOADING_STAGES = [
  'Finding your product...',
  'Inspecting product information...',
  'Generating AI recommendations...',
  'Preparing your approval proposal...',
]

const WELCOME_PROMPT_CARDS = [
  {
    Icon: Search,
    title: 'Audit Catalog Readiness',
    desc: 'Scan live products for missing descriptions, images, and SEO.',
    prompt: 'Audit my catalog.',
  },
  {
    Icon: FileText,
    title: 'Find Missing Descriptions',
    desc: 'Identify incomplete products and prepare content improvements.',
    prompt: 'Find products with missing descriptions.',
  },
  {
    Icon: Image,
    title: 'Check Product Media',
    desc: 'Detect products lacking images or essential catalog fields.',
    prompt: 'Find products with missing images.',
  },
  {
    Icon: ClipboardList,
    title: 'Review Proposals',
    desc: 'Inspect AI content proposals and approve Shopify mutations.',
    prompt: 'Show my pending proposals.',
  },
]

const isSilentRegenPrompt = (m) =>
  m?.role === 'merchant' &&
  /^Regenerate SEO for .+ using trending keywords$/i.test(String(m?.content || '').trim())

const normProductId = (v) => (v ? String(v).split('/').pop() : '')

// A pending SEO card is "superseded" when a later, non-rejected SEO card exists for the same product (or same proposal_id).
function computeSupersededIds(messages) {
  const entries = []
  ;(messages || []).forEach((m, msgIdx) => {
    const msgKey = String(m?.id || msgIdx)
    const list = Array.isArray(m?.result?.proposals) ? m.result.proposals : []
    list.forEach((p) => {
      const id = String(p?.proposal_id || p?.id || '')
      if (!id || !p?.proposed_updates?.seo) return
      const state = String(p?.lifecycle_status || p?.status || p?.approval_status || '').toLowerCase()
      entries.push({
        key: `${msgKey}:${id}`,
        id,
        product: normProductId(p.product_id),
        dead: ['declined', 'rejected', 'failed', 'verification_failed'].includes(state),
      })
    })
  })
  const out = new Set()
  entries.forEach((e, i) => {
    if (!e.product) return
    if (entries.slice(i + 1).some((n) => (n.product === e.product || n.id === e.id) && !n.dead)) {
      out.add(e.key)
    }
  })
  return out
}

export function AgentChat({
  messages = [],
  onSendMessage,
  onConfirmTask,
  onNextBatch,
  onRetryBatch,
  onViewReport,
  onBulkReport,
  loading = false,
  confirming = false,
  nextBatchLoading = false,
  error = null,
  isHealthy = true,
  onRetryHealth,
  shopifyStatus = 'connected',
  shopifyError = null,
  activeShop = null,
  onReconnectShopify,
  onCheckShopify,
  onDeleteMessage,
}) {
  const messagesRef = useRef(null)
  const [loadingStageIndex, setLoadingStageIndex] = useState(0)
  const supersededIds = computeSupersededIds(messages)

  useEffect(() => {
    if (!loading) {
      setLoadingStageIndex(0)
      return
    }

    const timers = [
      setTimeout(() => setLoadingStageIndex(1), 1500),
      setTimeout(() => setLoadingStageIndex(2), 3500),
      setTimeout(() => setLoadingStageIndex(3), 6000),
    ]

    const verifiedProductIds = (() => {
    const set = new Set()
    for (const m of messages) {
      const props = m?.result?.proposals
      if (!Array.isArray(props)) continue
      for (const p of props) {
        if (!p) continue
        const st = String(p.approval_status || p.status || '').toLowerCase()
        const life = String(p.lifecycle_status || '').toLowerCase()
        if (p.verified === true || st === 'approved' || st === 'verified' || life === 'verified') {
          const nid = normProductId(p.product_id)
          if (nid) set.add(nid)
        }
      }
    }
    return set
  })()

  return () => {
      timers.forEach(clearTimeout)
    }
  }, [loading])

  useEffect(() => {
    // Scroll only the message area, never the page
    const area = messagesRef.current
    if (!area || (messages.length === 0 && !loading)) return
    area.scrollTo({ top: area.scrollHeight, behavior: 'smooth' })
  }, [messages, loading, loadingStageIndex])

  const verifiedProductIds = (() => {
    const set = new Set()
    for (const m of messages) {
      const props = m?.result?.proposals
      if (!Array.isArray(props)) continue
      for (const p of props) {
        if (!p) continue
        const st = String(p.approval_status || p.status || '').toLowerCase()
        const life = String(p.lifecycle_status || '').toLowerCase()
        if (p.verified === true || st === 'approved' || st === 'verified' || life === 'verified') {
          const nid = normProductId(p.product_id)
          if (nid) set.add(nid)
        }
      }
    }
    return set
  })()

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: 'calc(100vh - 110px)', minHeight: '480px' }}>
      {/* 1. Header / Alert Banners (Fixed at top) */}
      <Box>
        {/* Backend Server Offline Alert Banner */}
        {!isHealthy && (
          <Box paddingBlockEnd="200">
            <Banner
              title="Backend Agent Offline"
              tone="critical"
              action={onRetryHealth ? { content: 'Retry Connection', onAction: onRetryHealth } : undefined}
            >
              <p>
                Could not reach the Python backend service. Ensure the FastAPI backend is running and reachable from the Shopify app server.
              </p>
            </Banner>
          </Box>
        )}

        {/* Shopify Connection Attention Banner */}
        {isHealthy && shopifyStatus === 'attention_needed' && (
          <Box paddingBlockEnd="200">
            <Banner
              title="The connected Shopify account needs attention"
              tone="warning"
              action={onReconnectShopify ? { content: 'Reconnect Store', onAction: onReconnectShopify } : undefined}
              secondaryAction={onCheckShopify ? { content: 'Verify Connection', onAction: onCheckShopify } : undefined}
            >
              <p>
                The connected Shopify store <strong>{activeShop || 'store'}</strong> requires authorization. {shopifyError || 'Please re-authenticate via OAuth or verify store permissions to allow mutations.'}
              </p>
            </Banner>
          </Box>
        )}

        {isHealthy && shopifyStatus === 'disconnected' && (
          <Box paddingBlockEnd="200">
            <Banner
              title="No Shopify store connected"
              tone="warning"
            >
              <p>
                Connect a store from Settings before requesting catalog audits or product recommendations.
              </p>
            </Banner>
          </Box>
        )}

        {/* General Error Alert */}
        {error && (
          <Box paddingBlockEnd="200">
            <Banner tone="critical">
              <p>{error}</p>
            </Banner>
          </Box>
        )}
      </Box>

      {/* 2. Main Conversation Stream (Independently Scrollable) */}
      <div ref={messagesRef} style={{ flex: '1 1 auto', minHeight: 0, overflowY: 'auto' }}>
        {messages.length === 0 ? (
          <Card padding="600">
            <BlockStack gap="500">
              <BlockStack gap="300" inlineAlign="center">
                <Box
                  background="bg-fill-success"
                  color="text-success-on-bg-fill"
                  padding="400"
                  borderRadius="full"
                  shadow="200"
                >
                  <Bot size={32} />
                </Box>

                <Text variant="headingXl" as="h2" alignment="center">
                  Product Growth Agent
                </Text>

                <Box maxWidth="560px">
                  <Text variant="bodyMd" as="p" tone="subdued" alignment="center">
                    Audit your live catalog, optimize descriptions and SEO, detect missing media, and approve intelligent improvements with instant push to Shopify.
                  </Text>
                </Box>
              </BlockStack>

              {/* 2x2 Suggestion Grid */}
              <InlineGrid columns={{ xs: 1, sm: 2 }} gap="400">
                {WELCOME_PROMPT_CARDS.map((card) => {
                  const IconComponent = card.Icon
                  const verifiedProductIds = (() => {
    const set = new Set()
    for (const m of messages) {
      const props = m?.result?.proposals
      if (!Array.isArray(props)) continue
      for (const p of props) {
        if (!p) continue
        const st = String(p.approval_status || p.status || '').toLowerCase()
        const life = String(p.lifecycle_status || '').toLowerCase()
        if (p.verified === true || st === 'approved' || st === 'verified' || life === 'verified') {
          const nid = normProductId(p.product_id)
          if (nid) set.add(nid)
        }
      }
    }
    return set
  })()

  return (
                    <Card key={card.title} background="bg-surface-secondary" padding="400">
                      <BlockStack gap="200">
                        <InlineStack align="start">
                          <Button
                            variant="plain"
                            textAlign="start"
                            icon={<IconComponent size={18} />}
                            disabled={loading}
                            onClick={() => !loading && onSendMessage(card.prompt)}
                          >
                            {card.title}
                          </Button>
                        </InlineStack>
                        <Text variant="bodySm" as="p" tone="subdued">
                          {card.desc}
                        </Text>
                      </BlockStack>
                    </Card>
                  )
                })}
              </InlineGrid>
            </BlockStack>
          </Card>
        ) : (
          <BlockStack gap="400">
            {messages.filter((m) => !isSilentRegenPrompt(m)).map((msg, idx) => (
              <ChatMessage
                key={msg.id || idx}
                message={msg}
                onConfirmTask={onConfirmTask}
                onNextBatch={onNextBatch}
                onRetryBatch={onRetryBatch}
                confirming={confirming}
                nextBatchLoading={nextBatchLoading}
                loading={loading}
                onSendMessage={onSendMessage}
                onViewReport={onViewReport}
                onBulkReport={onBulkReport}
                onDeleteMessage={onDeleteMessage}
                supersededIds={supersededIds}
                verifiedProductIds={verifiedProductIds}
              />
            ))}

            {loading && (
              <Card padding="300">
                <InlineStack gap="300" blockAlign="center">
                  <Box
                    background="bg-fill-success"
                    color="text-success-on-bg-fill"
                    padding="200"
                    borderRadius="full"
                  >
                    <Bot size={16} />
                  </Box>
                  <Spinner
                    size="small"
                    accessibilityLabel={PROGRESSIVE_LOADING_STAGES[loadingStageIndex]}
                  />
                  <Text variant="bodyMd" as="span" fontWeight="medium">
                    {PROGRESSIVE_LOADING_STAGES[loadingStageIndex]}
                  </Text>
                </InlineStack>
              </Card>
            )}
          </BlockStack>
        )}
      </div>

      {/* 3. Pinned Bottom Input Bar (Fixed at bottom) */}
      {/* sticky composer (added) */}
      <div style={{ flex: '0 0 auto', paddingTop: 'var(--p-space-300)' }}>
        <ChatInput onSendMessage={onSendMessage} loading={loading} disabled={!isHealthy} />
      </div>
    </div>
  )
}

export default AgentChat
