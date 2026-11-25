import { useState, useEffect } from 'react'
import {
  Modal,
  Tabs,
  Box,
  Banner,
  BlockStack,
  InlineStack,
  Text,
  Badge,
  Button,
  TextField,
  Divider,
  Spinner,
} from '@shopify/polaris'
import GuidelinesPage from '../../features/guidelines/GuidelinesPage'
import MemoryPage from '../../features/memory/MemoryPage'
import ProposalsPage from '../../features/proposals/ProposalsPage'
import CatalogPage from '../../features/catalog/CatalogPage'
import {
  getAiProviders,
  getAiUsage,
  saveAiCredentials,
} from '../../services/api'

const SETTINGS_TABS = [
  { id: 'connection', content: 'Store Connection' },
  { id: 'guidelines', content: 'Merchant Guidelines' },
  { id: 'memory', content: 'Store Memory' },
  { id: 'proposals', content: 'Proposals Center' },
  { id: 'catalog', content: 'Catalog Readiness' },
  { id: 'ai_providers', content: 'AI Providers & Usage' },
]

export function SettingsModal({
  open,
  onClose,
  initialTab = 'connection',
  isHealthy = true,
  shopifyStatus = 'connected',
  shopifyError = null,
  activeShop = null,
  shopDetails = null,
  connectedStores = [],
  onConnectStore,
  onSelectActiveStore,
  onDisconnectStore,
  onVerifyStore,
  onReconnectShopify,
  onCheckShopify,
  // props for embedded features
  proposals = [],
  onApproveProposal,
  onRejectProposal,
  proposalActionLoading = false,
  auditData = null,
  onRunAudit,
  auditLoading = false,
  onImproveProduct,
}) {
  const [selectedTab, setSelectedTab] = useState(initialTab)
  const [newStoreDomain, setNewStoreDomain] = useState('')
  const [connectLoading, setConnectLoading] = useState(false)
  const [connectError, setConnectError] = useState(null)
  const [actionLoadingShop, setActionLoadingShop] = useState(null)

  // AI Providers & Usage state
  const [aiProviders, setAiProviders] = useState([])
  const [aiUsage, setAiUsage] = useState(null)
  const [aiLoading, setAiLoading] = useState(false)
  const [merchantGeminiKey, setMerchantGeminiKey] = useState('')
  const [merchantGroqKey, setMerchantGroqKey] = useState('')
  const [merchantGrokKey, setMerchantGrokKey] = useState('')
  const [savingCreds, setSavingCreds] = useState(false)
  const [credsSuccess, setCredsSuccess] = useState(null)

  const selectedIndex = Math.max(
    0,
    SETTINGS_TABS.findIndex((t) => t.id === selectedTab)
  )

  const handleTabChange = (index) => {
    if (SETTINGS_TABS[index]) {
      setSelectedTab(SETTINGS_TABS[index].id)
    }
  }

  useEffect(() => {
    if (selectedTab === 'ai_providers' && open) {
      loadAiData()
    }
  }, [selectedTab, open])

  const loadAiData = async () => {
    setAiLoading(true)
    try {
      const [providersData, usageData] = await Promise.all([
        getAiProviders(),
        getAiUsage(),
      ])
      setAiProviders(providersData || [])
      setAiUsage(usageData || null)
    } catch (err) {
      console.warn('Could not load AI data:', err)
    } finally {
      setAiLoading(false)
    }
  }

  const handleSaveCredentials = async () => {
    setSavingCreds(true)
    setCredsSuccess(null)
    try {
      await saveAiCredentials({
        gemini_key: merchantGeminiKey,
        groq_key: merchantGroqKey,
        grok_key: merchantGrokKey,
      })
      setCredsSuccess('Credentials saved successfully.')
      setMerchantGeminiKey('')
      setMerchantGroqKey('')
      setMerchantGrokKey('')
      await loadAiData()
    } catch (err) {
      console.warn('Could not save credentials:', err)
    } finally {
      setSavingCreds(false)
    }
  }

  const handleConnect = async () => {
    setConnectError(null)
    const raw = newStoreDomain.trim()
    if (!raw) {
      setConnectError('Please enter your Shopify store URL.')
      return
    }

    let clean = raw.toLowerCase().replace(/^https?:\/\//, '').replace(/\/$/, '')
    if (!clean.includes('.myshopify.com')) {
      clean = `${clean}.myshopify.com`
    }

    if (!clean.endsWith('.myshopify.com') || clean.split('.').length < 3) {
      setConnectError('Please enter a valid Shopify domain (e.g. your-store.myshopify.com).')
      return
    }

    try {
      setConnectLoading(true)
      if (onConnectStore) {
        await onConnectStore(clean)
      }
    } catch (err) {
      const errorMsg =
        err?.response?.data?.detail ||
        err?.friendlyMessage ||
        (err?.message === 'Network Error'
          ? `Backend server is unreachable at ${import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'}. Ensure the backend is running on port 8000.`
          : err?.message) ||
        'Failed to initiate store connection.'
      setConnectError(errorMsg)
    } finally {
      setConnectLoading(false)
    }
  }

  const handleVerify = async (shopDomain) => {
    try {
      setActionLoadingShop(shopDomain)
      setConnectError(null)
      if (onVerifyStore) {
        await onVerifyStore(shopDomain)
      }
    } catch (err) {
      const errorMsg =
        err?.response?.data?.detail ||
        err?.friendlyMessage ||
        (err?.message === 'Network Error'
          ? `Backend server is unreachable at ${import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'}. Ensure the backend is running on port 8000.`
          : err?.message) ||
        'Store verification failed.'
      setConnectError(errorMsg)
    } finally {
      setActionLoadingShop(null)
    }
  }

  const handleSetActive = async (shopDomain) => {
    try {
      setActionLoadingShop(shopDomain)
      if (onSelectActiveStore) {
        await onSelectActiveStore(shopDomain)
      }
    } finally {
      setActionLoadingShop(null)
    }
  }

  const handleDisconnect = async (shopDomain) => {
    if (!window.confirm(`Are you sure you want to disconnect ${shopDomain}?`)) {
      return
    }
    try {
      setActionLoadingShop(shopDomain)
      if (onDisconnectStore) {
        await onDisconnectStore(shopDomain)
      }
    } finally {
      setActionLoadingShop(null)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Settings & Store Management"
      size="large"
    >
      <Modal.Section>
        <Tabs
          tabs={SETTINGS_TABS}
          selected={selectedIndex}
          onSelect={handleTabChange}
        >
          <Box paddingBlockStart="400">
            {/* 1. Connection & Diagnostics */}
            {selectedTab === 'connection' && (
              <BlockStack gap="400">
                {/* A. Connect Store Section */}
                <div
                  style={{
                    backgroundColor: '#ffffff',
                    border: '1px solid #e1e3e5',
                    borderRadius: '8px',
                    padding: '16px',
                  }}
                >
                  <BlockStack gap="300">
                    <Text variant="headingSm" as="h3">
                      Connect a Shopify Store
                    </Text>
                    <Text variant="bodySm" tone="subdued">
                      Enter your store's Shopify domain to connect via official OAuth authorization.
                      You will be redirected to Shopify to securely sign in and approve access.
                      Our Agent never asks for or stores your Shopify password.
                    </Text>

                    {connectError && (
                      <Banner tone="critical" onDismiss={() => setConnectError(null)}>
                        <p>{connectError}</p>
                      </Banner>
                    )}

                    <InlineStack gap="300" blockAlign="end">
                      <div style={{ flex: 1 }}>
                        <TextField
                          label="Shopify Store URL"
                          value={newStoreDomain}
                          onChange={setNewStoreDomain}
                          placeholder="e.g. aura-jewllery.myshopify.com"
                          autoComplete="off"
                          helpText="Must be a valid .myshopify.com store domain"
                        />
                      </div>
                      <Button
                        variant="primary"
                        onClick={handleConnect}
                        loading={connectLoading}
                      >
                        Connect Store
                      </Button>
                    </InlineStack>
                  </BlockStack>
                </div>

                {/* B. Connected Stores & Active Store Selection */}
                <div
                  style={{
                    backgroundColor: '#ffffff',
                    border: '1px solid #e1e3e5',
                    borderRadius: '8px',
                    padding: '16px',
                  }}
                >
                  <BlockStack gap="300">
                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="headingSm" as="h3">
                        Connected Stores ({connectedStores.length})
                      </Text>
                      {activeShop && (
                        <InlineStack gap="100" blockAlign="center">
                          <Text variant="bodySm" tone="subdued">Current Active:</Text>
                          <Badge tone="success">{activeShop}</Badge>
                        </InlineStack>
                      )}
                    </InlineStack>

                    {connectedStores.length === 0 ? (
                      <Box padding="300">
                        <Text variant="bodySm" tone="subdued" alignment="center">
                          No Shopify stores connected yet. Enter a store URL above to connect.
                        </Text>
                      </Box>
                    ) : (
                      <BlockStack gap="200">
                        {connectedStores.map((store) => {
                          const isStoreActive = store.shop_domain === activeShop
                          const isDisconnected = store.status === 'disconnected'
                          const isLoadingThis = actionLoadingShop === store.shop_domain

                          return (
                            <div
                              key={store.shop_domain}
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'space-between',
                                padding: '12px 14px',
                                borderRadius: '6px',
                                backgroundColor: isStoreActive ? '#f1f8f5' : '#fafbfb',
                                border: isStoreActive ? '1px solid #008060' : '1px solid #e1e3e5',
                              }}
                            >
                              <InlineStack gap="300" blockAlign="center">
                                <div
                                  style={{
                                    width: '10px',
                                    height: '10px',
                                    borderRadius: '50%',
                                    backgroundColor: isStoreActive ? '#008060' : isDisconnected ? '#d82c0d' : store.verification_status === 'failed' ? '#d82c0d' : '#8c9196',
                                  }}
                                />
                                <div>
                                  <InlineStack gap="150" blockAlign="center">
                                    <Text variant="bodyMd" fontWeight={isStoreActive ? 'bold' : 'medium'}>
                                      {store.shop_name || store.shop_domain}
                                    </Text>
                                    {store.product_count != null && (
                                      <Badge tone="info">{`${store.product_count} products`}</Badge>
                                    )}
                                  </InlineStack>
                                  <Text variant="bodySm" tone="subdued">
                                    {store.shop_domain}
                                    {store.connected_at ? ` • Connected ${new Date(store.connected_at).toLocaleDateString()}` : ''}
                                  </Text>
                                  {store.verification_error && (
                                    <Text variant="bodyXs" tone="critical">
                                      {`Verification: ${store.verification_error}`}
                                    </Text>
                                  )}
                                </div>
                                <Badge tone={isStoreActive ? 'success' : isDisconnected ? 'critical' : store.verification_status === 'failed' ? 'critical' : 'info'}>
                                  {isStoreActive ? 'Active Store' : isDisconnected ? 'Disconnected' : store.verification_status === 'verified' ? 'Verified' : 'Inactive'}
                                </Badge>
                              </InlineStack>

                              <InlineStack gap="200" blockAlign="center">
                                {!isDisconnected && onVerifyStore && (
                                  <Button
                                    size="slim"
                                    onClick={() => handleVerify(store.shop_domain)}
                                    loading={isLoadingThis}
                                  >
                                    Verify
                                  </Button>
                                )}
                                {!isStoreActive && !isDisconnected && (
                                  <Button
                                    size="slim"
                                    onClick={() => handleSetActive(store.shop_domain)}
                                    loading={isLoadingThis}
                                  >
                                    Set as Active
                                  </Button>
                                )}
                                {!isDisconnected && (
                                  <Button
                                    size="slim"
                                    tone="critical"
                                    variant="plain"
                                    onClick={() => handleDisconnect(store.shop_domain)}
                                    loading={isLoadingThis}
                                  >
                                    Disconnect
                                  </Button>
                                )}
                              </InlineStack>
                            </div>
                          )
                        })}
                      </BlockStack>
                    )}
                  </BlockStack>
                </div>

                {/* C. Active Store Diagnostics */}
                {shopifyStatus === 'attention_needed' && (
                  <Banner
                    title="The active Shopify store needs attention"
                    tone="warning"
                    action={onReconnectShopify ? { content: 'Authorize / Reconnect', onAction: onReconnectShopify } : undefined}
                    secondaryAction={onCheckShopify ? { content: 'Verify Connection', onAction: onCheckShopify } : undefined}
                  >
                    <p>
                      {shopifyError ||
                        'Shopify API returned unauthorized or expired credentials. Please reconnect via OAuth to authorize the agent.'}
                    </p>
                  </Banner>
                )}

                {shopifyStatus === 'connected' && (
                  <Banner tone="success" title="Active Store Verified">
                    <p>
                      The agent has active GraphQL API access to <strong>{activeShop || 'your active store'}</strong>.
                      All agent requests, catalog audits, and proposals will strictly use this store.
                    </p>
                  </Banner>
                )}

                <div
                  style={{
                    backgroundColor: '#ffffff',
                    border: '1px solid #e1e3e5',
                    borderRadius: '8px',
                    padding: '16px',
                  }}
                >
                  <BlockStack gap="300">
                    <Text variant="headingSm" as="h4">
                      Active Store Security & Architecture
                    </Text>
                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="bodyMd" fontWeight="semibold">Backend Agent Service</Text>
                      <Badge tone={isHealthy ? 'success' : 'critical'}>
                        {isHealthy ? 'Running (Healthy)' : 'Offline'}
                      </Badge>
                    </InlineStack>

                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="bodyMd" fontWeight="semibold">Selected Active Store</Text>
                      <InlineStack gap="200" blockAlign="center">
                        <Text variant="bodyMd">{shopDetails?.name || activeShop || 'None'}</Text>
                        <Badge tone="info">{activeShop || 'Not Selected'}</Badge>
                      </InlineStack>
                    </InlineStack>

                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="bodyMd" fontWeight="semibold">Shopify API Status</Text>
                      <Badge
                        tone={
                          shopifyStatus === 'connected'
                            ? 'success'
                            : shopifyStatus === 'disconnected'
                              ? 'critical'
                              : 'attention'
                        }
                      >
                        {shopifyStatus === 'connected'
                          ? 'Connected & Verified'
                          : shopifyStatus === 'disconnected'
                            ? 'Not Connected'
                            : shopifyStatus === 'checking'
                              ? 'Checking'
                              : 'Needs Attention'}
                      </Badge>
                    </InlineStack>

                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="bodyMd" fontWeight="semibold">Store Data Isolation</Text>
                      <Badge tone="success">Strict Multi-Tenant (Isolated DB & Memory)</Badge>
                    </InlineStack>

                    <InlineStack align="space-between" blockAlign="center">
                      <Text variant="bodyMd" fontWeight="semibold">Token Security</Text>
                      <Badge tone="success">Fernet Encrypted at Rest (Zero Leaks)</Badge>
                    </InlineStack>
                  </BlockStack>
                </div>

                <InlineStack gap="300">
                  {onCheckShopify && (
                    <Button onClick={onCheckShopify}>
                      Test Active Store Connection
                    </Button>
                  )}
                  {onReconnectShopify && (
                    <Button variant="primary" onClick={onReconnectShopify}>
                      Re-authorize Active Store via OAuth
                    </Button>
                  )}
                </InlineStack>
              </BlockStack>
            )}

            {/* 2. Guidelines Management */}
            {selectedTab === 'guidelines' && (
              <GuidelinesPage />
            )}

            {/* 3. Memory Management */}
            {selectedTab === 'memory' && (
              <MemoryPage />
            )}

            {/* 4. Proposals Center */}
            {selectedTab === 'proposals' && (
              <ProposalsPage
                proposals={proposals}
                onApproveProposal={onApproveProposal}
                onRejectProposal={onRejectProposal}
                actionLoading={proposalActionLoading}
              />
            )}

            {/* 5. Catalog Readiness */}
            {selectedTab === 'catalog' && (
              <CatalogPage
                auditResults={auditData?.audit_results || auditData?.results || []}
                onImproveProduct={(prod, actionType) => {
                  if (onImproveProduct) {
                    onImproveProduct(prod, actionType)
                    onClose()
                  }
                }}
                onRunAudit={onRunAudit}
                loading={auditLoading}
              />
            )}

            {/* 6. AI Providers & Usage */}
            {selectedTab === 'ai_providers' && (
              <BlockStack gap="400">
                <InlineStack align="space-between" blockAlign="center">
                  <BlockStack gap="100">
                    <Text variant="headingMd" as="h3">
                      AI Providers & Usage Management
                    </Text>
                    <Text variant="bodySm" tone="subdued">
                      Failover order: Gemini (Primary) → Groq (Cloud Fast) → Ollama (Local) → Grok (Fallback).
                    </Text>
                  </BlockStack>
                  <Button onClick={loadAiData} loading={aiLoading}>
                    Refresh Metrics
                  </Button>
                </InlineStack>

                {aiLoading && !aiUsage ? (
                  <Box padding="400">
                    <InlineStack align="center" gap="200">
                      <Spinner size="small" />
                      <Text variant="bodySm">Loading provider status and usage...</Text>
                    </InlineStack>
                  </Box>
                ) : (
                  <>
                    {/* Usage Stats Summary Grid */}
                    <div
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
                        gap: '12px',
                      }}
                    >
                      <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                        <BlockStack gap="100">
                          <Text variant="bodyXs" tone="subdued">Total Requests</Text>
                          <Text variant="headingLg" as="p">
                            {aiUsage?.total_requests || 0}
                          </Text>
                          <Text variant="bodyXs" tone="subdued">
                            Cloud: {aiUsage?.cloud_requests || 0} | Local: {aiUsage?.local_requests || 0}
                          </Text>
                        </BlockStack>
                      </Box>

                      <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                        <BlockStack gap="100">
                          <Text variant="bodyXs" tone="subdued">Cloud Tokens</Text>
                          <Text variant="headingLg" as="p">
                            {(aiUsage?.cloud_tokens || 0).toLocaleString()}
                          </Text>
                          <Text variant="bodyXs" tone="subdued">
                            API usage only
                          </Text>
                        </BlockStack>
                      </Box>

                      <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                        <BlockStack gap="100">
                          <Text variant="bodyXs" tone="subdued">Local (Ollama) Tokens</Text>
                          <Text variant="headingLg" as="p">
                            {(aiUsage?.local_tokens || 0).toLocaleString()}
                          </Text>
                          <Text variant="bodyXs" tone="success">
                            Free (Local hardware)
                          </Text>
                        </BlockStack>
                      </Box>

                      <Box background="bg-surface-secondary" padding="300" borderRadius="200">
                        <BlockStack gap="100">
                          <Text variant="bodyXs" tone="subdued">Estimated Cost</Text>
                          <Text variant="headingLg" as="p">
                            ${(aiUsage?.estimated_cost_usd || 0).toFixed(4)}
                          </Text>
                          <Text variant="bodyXs" tone="subdued">
                            USD estimated total
                          </Text>
                        </BlockStack>
                      </Box>
                    </div>

                    {/* Provider Health & Connection Status */}
                    <BlockStack gap="200">
                      <Text variant="headingSm" as="h4">
                        Provider Health & Fallback Order
                      </Text>
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
                          gap: '12px',
                        }}
                      >
                        {aiProviders.map((p) => {
                          const isLocal = p.type === 'local'
                          const tone = p.status === 'healthy' ? 'success' : p.status === 'standby' ? 'info' : 'warning'
                          return (
                            <Box
                              key={p.id}
                              borderWidth="025"
                              borderColor="border"
                              padding="300"
                              borderRadius="200"
                              background="bg-surface"
                            >
                              <BlockStack gap="200">
                                <InlineStack align="space-between" blockAlign="center">
                                  <Text variant="headingSm" as="h5">
                                    {p.name}
                                  </Text>
                                  <Badge tone={tone}>
                                    {p.status.toUpperCase()}
                                  </Badge>
                                </InlineStack>
                                <InlineStack gap="100">
                                  <Badge tone={isLocal ? 'info' : 'attention'}>
                                    {isLocal ? 'LOCAL LLM' : 'CLOUD API'}
                                  </Badge>
                                  {p.credential_source && (
                                    <Badge tone="subdued">
                                      {p.credential_source.toUpperCase()} KEY
                                    </Badge>
                                  )}
                                </InlineStack>
                                <Text variant="bodyXs" tone="subdued">
                                  <strong>Models:</strong> {(p.models || []).slice(0, 2).join(', ')}
                                </Text>
                                {p.masked_key && (
                                  <Text variant="bodyXs" tone="subdued">
                                    Key: <code>{p.masked_key}</code>
                                  </Text>
                                )}
                              </BlockStack>
                            </Box>
                          )
                        })}
                      </div>
                    </BlockStack>

                    <Divider />

                    {/* Per-Store Breakdown */}
                    {aiUsage?.by_store && Object.keys(aiUsage.by_store).length > 0 && (
                      <BlockStack gap="200">
                        <Text variant="headingSm" as="h4">
                          Per-Store Usage Breakdown
                        </Text>
                        <div
                          style={{
                            border: '1px solid #e1e3e5',
                            borderRadius: '8px',
                            overflow: 'hidden',
                          }}
                        >
                          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
                            <thead>
                              <tr style={{ background: '#f6f6f7', textAlign: 'left', borderBottom: '1px solid #e1e3e5' }}>
                                <th style={{ padding: '8px 12px' }}>Store Domain</th>
                                <th style={{ padding: '8px 12px' }}>Requests</th>
                                <th style={{ padding: '8px 12px' }}>Tokens</th>
                                <th style={{ padding: '8px 12px' }}>Est. Cost</th>
                              </tr>
                            </thead>
                            <tbody>
                              {Object.entries(aiUsage.by_store).map(([domain, stat]) => (
                                <tr key={domain} style={{ borderBottom: '1px solid #f1f2f3' }}>
                                  <td style={{ padding: '8px 12px', fontWeight: domain === activeShop ? 'bold' : 'normal' }}>
                                    {domain} {domain === activeShop && '(Active)'}
                                  </td>
                                  <td style={{ padding: '8px 12px' }}>{stat.requests}</td>
                                  <td style={{ padding: '8px 12px' }}>{stat.tokens.toLocaleString()}</td>
                                  <td style={{ padding: '8px 12px' }}>${stat.cost_usd.toFixed(4)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </BlockStack>
                    )}

                    <Divider />

                    {/* Merchant-Owned API Credentials */}
                    <BlockStack gap="300">
                      <BlockStack gap="100">
                        <Text variant="headingSm" as="h4">
                          Merchant-Owned Provider Credentials
                        </Text>
                        <Text variant="bodyXs" tone="subdued">
                          Optionally provide your own API keys. Platform keys are used as automatic fallback. Keys are encrypted at rest and never revealed.
                        </Text>
                      </BlockStack>

                      {credsSuccess && (
                        <Banner tone="success" onDismiss={() => setCredsSuccess(null)}>
                          {credsSuccess}
                        </Banner>
                      )}

                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
                          gap: '12px',
                        }}
                      >
                        <TextField
                          label="Google Gemini API Key"
                          type="password"
                          value={merchantGeminiKey}
                          onChange={setMerchantGeminiKey}
                          placeholder="AIzaSy..."
                          autoComplete="off"
                        />
                        <TextField
                          label="Groq API Key"
                          type="password"
                          value={merchantGroqKey}
                          onChange={setMerchantGroqKey}
                          placeholder="gsk_..."
                          autoComplete="off"
                        />
                        <TextField
                          label="Grok (xAI) API Key"
                          type="password"
                          value={merchantGrokKey}
                          onChange={setMerchantGrokKey}
                          placeholder="xai-..."
                          autoComplete="off"
                        />
                      </div>

                      <InlineStack align="end">
                        <Button
                          variant="primary"
                          onClick={handleSaveCredentials}
                          loading={savingCreds}
                          disabled={!merchantGeminiKey && !merchantGroqKey && !merchantGrokKey}
                        >
                          Save Credentials
                        </Button>
                      </InlineStack>
                    </BlockStack>
                  </>
                )}
              </BlockStack>
            )}
          </Box>
        </Tabs>
      </Modal.Section>
    </Modal>
  )
}

export default SettingsModal
