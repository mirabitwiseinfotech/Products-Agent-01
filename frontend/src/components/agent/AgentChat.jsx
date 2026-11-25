import { useRef, useEffect, useState } from 'react'
import { Text, Banner } from '@shopify/polaris'
import ChatMessage from './ChatMessage'
import ChatInput from './ChatInput'

const PROGRESSIVE_LOADING_STAGES = [
  'Finding your product...',
  'Inspecting product information...',
  'Generating AI recommendations...',
  'Preparing your approval proposal...',
]

const WELCOME_PROMPT_CARDS = [
  {
    icon: '🔍',
    title: 'Audit Catalog Readiness',
    desc: 'Scan live products for missing descriptions, images, and SEO.',
    prompt: 'Audit my catalog.',
  },
  {
    icon: '📝',
    title: 'Find Missing Descriptions',
    desc: 'Identify incomplete products and prepare content improvements.',
    prompt: 'Find products with missing descriptions.',
  },
  {
    icon: '🖼️',
    title: 'Check Product Media',
    desc: 'Detect products lacking images or essential catalog fields.',
    prompt: 'Find products with missing images.',
  },
  {
    icon: '📋',
    title: 'Review Proposals',
    desc: 'Inspect AI content proposals and approve Shopify mutations.',
    prompt: 'Show my pending proposals.',
  },
]

export function AgentChat({
  messages = [],
  onSendMessage,
  onConfirmTask,
  loading = false,
  confirming = false,
  error = null,
  isHealthy = true,
  onRetryHealth,
  shopifyStatus = 'connected',
  shopifyError = null,
  activeShop = null,
  onReconnectShopify,
  onCheckShopify,
}) {
  const bottomRef = useRef(null)
  const [loadingStageIndex, setLoadingStageIndex] = useState(0)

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

    return () => {
      timers.forEach(clearTimeout)
    }
  }, [loading])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading, loadingStageIndex])

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        minHeight: 'calc(100vh - 40px)',
        position: 'relative',
        backgroundColor: '#f6f6f7',
      }}
    >
      {/* 1. Backend Server Offline Alert Banner */}
      {!isHealthy && (
        <div style={{ maxWidth: '840px', width: '100%', margin: '0 auto', padding: '12px 16px 0 16px' }}>
          <Banner
            title="Backend Agent Offline"
            tone="critical"
            action={onRetryHealth ? { content: 'Retry Connection', onAction: onRetryHealth } : undefined}
          >
            <p>
              Could not connect to the agent server at <code>http://127.0.0.1:8000</code>. Ensure the FastAPI backend is running via <code>python -m uvicorn app.main:app --port 8000</code>.
            </p>
          </Banner>
        </div>
      )}

      {/* 2. Shopify Connection Attention Banner (Distinguishing Shopify API from Backend Health) */}
      {isHealthy && shopifyStatus === 'attention_needed' && (
        <div style={{ maxWidth: '840px', width: '100%', margin: '0 auto', padding: '12px 16px 0 16px' }}>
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
        </div>
      )}

      {isHealthy && shopifyStatus === 'disconnected' && (
        <div style={{ maxWidth: '840px', width: '100%', margin: '0 auto', padding: '12px 16px 0 16px' }}>
          <Banner
            title="No Shopify store connected"
            tone="warning"
          >
            <p>
              Connect a store from Settings before requesting catalog audits or product recommendations.
            </p>
          </Banner>
        </div>
      )}

      {/* 3. General Error Alert */}
      {error && (
        <div style={{ maxWidth: '840px', width: '100%', margin: '0 auto', padding: '12px 16px 0 16px' }}>
          <Banner tone="critical">
            <p>{error}</p>
          </Banner>
        </div>
      )}

      {/* 4. Main Conversation Stream */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '24px 16px 120px 16px',
        }}
      >
        <div style={{ maxWidth: '840px', margin: '0 auto', width: '100%' }}>
          {messages.length === 0 ? (
            /* ChatGPT-style Welcome Screen */
            <div style={{ padding: '60px 0 40px 0', textAlign: 'center' }}>
              <div
                style={{
                  width: '64px',
                  height: '64px',
                  borderRadius: '50%',
                  backgroundColor: '#008060',
                  color: '#ffffff',
                  fontSize: '32px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  margin: '0 auto 20px auto',
                  boxShadow: '0 4px 12px rgba(0, 128, 96, 0.25)',
                }}
              >
                🤖
              </div>

              <Text variant="headingXl" as="h2">
                Shopify Commerce Readiness Agent
              </Text>
              <div style={{ marginTop: '8px', marginBottom: '36px' }}>
                <Text variant="bodyMd" tone="subdued">
                  Audit your catalog, discover missing descriptions or images, and approve safe AI-generated improvements directly through conversation.
                </Text>
              </div>

              {/* 2x2 Suggestion Grid */}
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
                  gap: '16px',
                  textAlign: 'left',
                }}
              >
                {WELCOME_PROMPT_CARDS.map((card) => (
                  <div
                    key={card.title}
                    onClick={() => !loading && onSendMessage(card.prompt)}
                    style={{
                      backgroundColor: '#ffffff',
                      border: '1px solid #e1e3e5',
                      borderRadius: '12px',
                      padding: '16px 20px',
                      cursor: loading ? 'not-allowed' : 'pointer',
                      transition: 'transform 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease',
                      boxShadow: '0 1px 3px rgba(0,0,0,0.04)',
                    }}
                    onMouseEnter={(e) => {
                      if (!loading) {
                        e.currentTarget.style.borderColor = '#008060'
                        e.currentTarget.style.transform = 'translateY(-2px)'
                        e.currentTarget.style.boxShadow = '0 4px 12px rgba(0,0,0,0.08)'
                      }
                    }}
                    onMouseLeave={(e) => {
                      if (!loading) {
                        e.currentTarget.style.borderColor = '#e1e3e5'
                        e.currentTarget.style.transform = 'translateY(0)'
                        e.currentTarget.style.boxShadow = '0 1px 3px rgba(0,0,0,0.04)'
                      }
                    }}
                  >
                    <div style={{ fontSize: '20px', marginBottom: '8px' }}>{card.icon}</div>
                    <div style={{ fontWeight: '600', fontSize: '14px', marginBottom: '4px', color: '#202223' }}>
                      {card.title}
                    </div>
                    <div style={{ fontSize: '12px', color: '#6d7175', lineHeight: '1.4' }}>
                      {card.desc}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            /* Conversation Stream */
            <div>
              {messages.map((msg, idx) => (
                <ChatMessage
                  key={msg.id || idx}
                  message={msg}
                  onConfirmTask={onConfirmTask}
                  confirming={confirming}
                  loading={loading}
                  onSendMessage={onSendMessage}
                />
              ))}

              {loading && (
                <div style={{ display: 'flex', gap: '12px', alignItems: 'center', margin: '16px 0' }}>
                  <div
                    style={{
                      width: '32px',
                      height: '32px',
                      borderRadius: '50%',
                      backgroundColor: '#008060',
                      color: '#fff',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      fontSize: '14px',
                    }}
                  >
                    🤖
                  </div>
                  <div
                    style={{
                      backgroundColor: '#ffffff',
                      border: '1px solid #e1e3e5',
                      borderRadius: '4px 16px 16px 16px',
                      padding: '12px 18px',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '8px',
                    }}
                  >
                    <span style={{ fontSize: '13px', color: '#202223', fontWeight: 500 }}>
                      {PROGRESSIVE_LOADING_STAGES[loadingStageIndex]}
                    </span>
                    <span style={{ display: 'inline-flex', gap: '3px' }}>
                      <span className="dot" style={{ width: '4px', height: '4px', borderRadius: '50%', backgroundColor: '#008060' }} />
                      <span className="dot" style={{ width: '4px', height: '4px', borderRadius: '50%', backgroundColor: '#008060' }} />
                      <span className="dot" style={{ width: '4px', height: '4px', borderRadius: '50%', backgroundColor: '#008060' }} />
                    </span>
                  </div>
                </div>
              )}
              <div ref={bottomRef} />
            </div>
          )}
        </div>
      </div>

      {/* 5. Pinned Bottom Input Bar */}
      <div
        style={{
          position: 'sticky',
          bottom: 0,
          left: 0,
          right: 0,
          backgroundColor: 'linear-gradient(180deg, rgba(246,246,247,0) 0%, #f6f6f7 20%)',
          paddingTop: '16px',
        }}
      >
        <ChatInput onSendMessage={onSendMessage} loading={loading} disabled={!isHealthy} />
      </div>
    </div>
  )
}

export default AgentChat
