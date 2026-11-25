import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import {
  sendAgentMessage,
  confirmAgentTask,
  getConversationMessages,
  runCatalogAudit,
  getAgentHealth,
  testShopifyConnection,
  listShopifyConnections,
  authorizeShopifyStore,
  disconnectShopifyStore,
  setActiveShopifyStore,
  verifyShopifyStore,
  approveDescriptionProposal,
  rejectDescriptionProposal,
  listProposals,
  listStoreConversations,
  isValidMongoId,
} from './services/api'

import AppLayout from './components/layout/AppLayout'
import AgentChat from './components/agent/AgentChat'
import SettingsModal from './components/settings/SettingsModal'

const CONVERSATION_STORAGE_KEY = 'shopify-agent-conversation-id'
const getConversationStorageKey = (shop) =>
  shop ? `${CONVERSATION_STORAGE_KEY}_${shop}` : CONVERSATION_STORAGE_KEY

const getRecentChatsStorageKey = (shop) =>
  shop ? `shopify-agent-recent-chats_${shop}` : 'shopify-agent-recent-chats'

function generateUniqueConversationId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return `conv_${crypto.randomUUID().replace(/-/g, '').slice(0, 16)}`
  }
  return `conv_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`
}

function getFriendlyErrorMessage(error, action = 'request') {
  const status = error?.response?.status
  const backendDetail = error?.response?.data?.detail

  if (
    (status === 409 || status >= 500) &&
    typeof backendDetail === 'string' &&
    backendDetail.trim()
  ) {
    return backendDetail
  }

  if (status === 404) {
    return "I couldn't find that product or resource. Check the product ID and try again."
  }

  if (status === 400 || status === 422) {
    return "I couldn't validate that request. Please check the details and try again."
  }

  if (status === 401 || status === 403) {
    return 'The connected Shopify account needs attention. Please check the store connection and permissions.'
  }

  if (status === 429) {
    return 'A connected service is receiving too many requests. Please try again in a little while.'
  }

  if (status >= 500) {
    return `I couldn't complete this ${action} because a backend service returned an error. Please check backend logs and try again.`
  }

  if (!error?.response) {
    const targetUrl = error?.config?.baseURL || import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'
    return `Cannot connect to agent backend server at ${targetUrl}. Please ensure the FastAPI server is running (uvicorn app.main:app --port 8000) and reachable.`
  }

  return `I couldn't complete this ${action}. Please try again.`
}

export function App() {
  const [activeTab, setActiveTab] = useState('chat')
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsInitialTab, setSettingsInitialTab] = useState('connection')

  const [activeShop, setActiveShop] = useState(() => {
    return (
      (typeof window !== 'undefined' &&
        window.localStorage?.getItem('shopify-agent-shop-domain')) ||
      import.meta.env.VITE_SHOP_DOMAIN ||
      ''
    )
  })

  // Multi-conversation state map: convId -> { id, title, messages, loading, confirming, error, taskId, taskStatus, timestamp }
  const [conversations, setConversations] = useState({})

  // Active conversation ID
  const [conversationId, setConversationId] = useState(() => {
    try {
      const initialShop =
        (typeof window !== 'undefined' &&
          window.localStorage?.getItem('shopify-agent-shop-domain')) ||
        import.meta.env.VITE_SHOP_DOMAIN ||
        ''
      const saved = window.localStorage.getItem(getConversationStorageKey(initialShop))
      return saved && isValidMongoId(saved) ? saved : null
    } catch {
      return null
    }
  })

  // Unified recent chats list for sidebar
  const [recentChats, setRecentChats] = useState(() => {
    try {
      const initialShop =
        (typeof window !== 'undefined' &&
          window.localStorage?.getItem('shopify-agent-shop-domain')) ||
        import.meta.env.VITE_SHOP_DOMAIN ||
        ''
      const saved = window.localStorage.getItem(getRecentChatsStorageKey(initialShop))
      return saved ? JSON.parse(saved) : []
    } catch {
      return []
    }
  })

  // Request sequence ref for in-flight conversation loading to prevent race conditions
  const convRequestSeqRef = useRef({})

  const [auditLoading, setAuditLoading] = useState(false)
  const [proposalActionLoading, setProposalActionLoading] = useState(false)

  // Real connection status distinguishing Backend from Shopify API
  const [isHealthy, setIsHealthy] = useState(true)
  const [shopifyStatus, setShopifyStatus] = useState('checking')
  const [shopifyError, setShopifyError] = useState(null)
  const [shopDetails, setShopDetails] = useState(null)
  const [connectedStores, setConnectedStores] = useState([])

  const [auditData, setAuditData] = useState(null)
  const [proposals, setProposals] = useState([])

  // Tracking refs to eliminate duplicate and infinite conversation fetch loops
  const loadedConvRef = useRef(new Set())
  const loadingConvRef = useRef(new Set())
  const activeShopRef = useRef(activeShop)
  useEffect(() => {
    activeShopRef.current = activeShop
  }, [activeShop])

  // Active conversation object computed safely
  const activeConversation = useMemo(() => {
    if (conversationId && conversations[conversationId]) {
      return conversations[conversationId]
    }
    return {
      id: conversationId || 'new',
      title: 'New Chat',
      messages: [],
      loading: false,
      confirming: false,
      error: null,
    }
  }, [conversationId, conversations])

  // Helper to persist and update recent conversations
  const upsertRecentChat = useCallback(
    (convId, previewTitle, extra = {}) => {
      if (!convId) return
      setRecentChats((prev) => {
        const existing = prev.find((c) => c.id === convId)
        const cleanTitle =
          previewTitle && previewTitle !== 'New Chat'
            ? previewTitle
            : existing?.title && existing.title !== 'New Chat'
            ? existing.title
            : `Conversation ${convId.slice(0, 8)}`

        const filtered = prev.filter((c) => c.id !== convId)
        const updated = [
          {
            id: convId,
            title: cleanTitle,
            timestamp: new Date().toISOString(),
            ...existing,
            ...extra,
            title: cleanTitle,
          },
          ...filtered,
        ].slice(0, 30)

        try {
          window.localStorage.setItem(getRecentChatsStorageKey(activeShop), JSON.stringify(updated))
        } catch {
          // ignore
        }
        return updated
      })
    },
    [activeShop]
  )

  // Load conversation messages from backend into conversation state with cache-first and background revalidation
  const loadConversationHistory = useCallback(
    async (convId, options = {}) => {
      if (!convId || !isValidMongoId(convId)) return
      const isBackground = Boolean(options.background)
      const isForce = Boolean(options.force)

      // Guard against duplicate in-flight requests or redundant fetches
      if (loadingConvRef.current.has(convId)) return
      if (!isForce && !isBackground && loadedConvRef.current.has(convId)) return

      loadingConvRef.current.add(convId)

      // Lightly mark loading only if not already loaded in memory
      if (!isBackground) {
        setConversations((prev) => {
          const current = prev[convId]
          if (current?.messages?.length) {
            return prev // Already has cached messages, don't show full loading
          }
          return {
            ...prev,
            [convId]: {
              id: convId,
              title: current?.title || 'Loading Chat...',
              messages: current?.messages || [],
              loading: true,
              confirming: current?.confirming || false,
              error: null,
            },
          }
        })
      }

      // Track request sequence to prevent stale out-of-order responses
      const seq = (convRequestSeqRef.current[convId] || 0) + 1
      convRequestSeqRef.current[convId] = seq

      try {
        const data = await getConversationMessages(convId, 50)

        loadingConvRef.current.delete(convId)
        loadedConvRef.current.add(convId)

        // Ignore stale response if a newer request for this conversation was issued
        if (convRequestSeqRef.current[convId] !== seq) return

        if (Array.isArray(data?.messages)) {
          const loaded = data.messages.map((m) => {
            const res = m.result || m.data?.result || m.data || {}
            return {
              role: m.role,
              content: m.content,
              timestamp: m.created_at || m.timestamp,
              taskId: m.task_id,
              status: m.data?.status || m.status,
              result: res,
            }
          })
          const firstUser = loaded.find((m) => m.role === 'merchant')
          const inferredTitle = firstUser
            ? firstUser.content.slice(0, 36)
            : `Conversation ${convId.slice(0, 8)}`
          const lastMsg = loaded[loaded.length - 1]

          setConversations((prev) => {
            const current = prev[convId]
            return {
              ...prev,
              [convId]: {
                id: convId,
                title:
                  current?.title && current.title !== 'New Chat' && current.title !== 'Loading Chat...'
                    ? current.title
                    : inferredTitle,
                messages: loaded,
                loading: false,
                confirming: current?.confirming || false,
                error: null,
                taskId: lastMsg?.taskId || null,
                taskStatus: lastMsg?.status || null,
                timestamp: lastMsg?.timestamp || new Date().toISOString(),
                lastFetched: Date.now(),
                loaded: true,
              },
            }
          })

          upsertRecentChat(convId, inferredTitle, {
            taskStatus: lastMsg?.status,
          })
        }
      } catch (err) {
        loadingConvRef.current.delete(convId)
        loadedConvRef.current.add(convId)
        setConversations((prev) => {
          const current = prev[convId]
          if (!current) return prev
          return {
            ...prev,
            [convId]: {
              ...current,
              loading: false,
            },
          }
        })
      }
    },
    [upsertRecentChat]
  )

  // Load persisted proposals from MongoDB
  const loadPersistedProposals = useCallback(async () => {
    try {
      const res = await listProposals({ limit: 100 })
      if (Array.isArray(res?.proposals)) {
        setProposals((prev) => {
          const map = new Map(prev.map((p) => [p.proposal_id || p.product_id, p]))
          res.proposals.forEach((p) => map.set(p.proposal_id || p.product_id, p))
          return Array.from(map.values())
        })
      }
    } catch {
      // ignore
    }
  }, [])

  // Health and Shopify Connection Check with Dynamic Multi-Store Discovery
  const checkConnections = useCallback(async (targetShopDomain = null) => {
    // 1. Check Backend Health
    try {
      await getAgentHealth()
      setIsHealthy(true)
    } catch {
      setIsHealthy(false)
      return
    }

    // 2. Discover Connected Shopify Stores Dynamically
    let stores = []
    try {
      const connRes = await listShopifyConnections()
      stores = connRes?.connections || []
      setConnectedStores(stores)
    } catch {
      // Continue to check connection with active store
    }

    // Determine current active shop domain, prioritizing verified active stores
    let currentShop = targetShopDomain || activeShopRef.current
    if (stores.length > 0) {
      const activeObj = stores.find((s) => s.is_active_store)
      if (activeObj && (!currentShop || !stores.some((s) => s.shop_domain === currentShop))) {
        currentShop = activeObj.shop_domain
      } else if (!currentShop) {
        currentShop = stores[0].shop_domain
      }
    }

    if (currentShop && currentShop !== activeShopRef.current) {
      setActiveShop(currentShop)
      try {
        window.localStorage.setItem('shopify-agent-shop-domain', currentShop)
      } catch {
        // ignore
      }
    }

    if (!currentShop) {
      setShopDetails(null)
      setShopifyStatus('disconnected')
      setShopifyError(null)
      return
    }

    // 3. Check Shopify API Access directly against target shop
    try {
      const shopRes = await testShopifyConnection(currentShop)
      if (shopRes?.connected && shopRes?.shop) {
        setShopDetails(shopRes.shop)
        const domain = shopRes.shop.myshopifyDomain || shopRes.shop.domain
        if (domain && domain !== currentShop) {
          setActiveShop(domain)
          try {
            window.localStorage.setItem('shopify-agent-shop-domain', domain)
          } catch {
            // ignore
          }
        }
        setShopifyStatus('connected')
        setShopifyError(null)
        loadPersistedProposals()
      } else {
        setShopDetails(null)
        setShopifyStatus('attention_needed')
        setShopifyError('Shopify connection check did not return verified store details.')
      }
    } catch (err) {
      const status = err?.response?.status
      if (status === 401 || status === 403) {
        setShopifyStatus('attention_needed')
        setShopifyError(getFriendlyErrorMessage(err, 'shopify authentication'))
      } else {
        setShopifyStatus('attention_needed')
        setShopifyError(err?.response?.data?.detail || 'Shopify API connection returned an error.')
      }
    }
  }, [])

  // Initial mount: load conversations from backend and restore active conversation
  useEffect(() => {
    checkConnections()

    listStoreConversations()
      .then((res) => {
        if (Array.isArray(res?.conversations) && res.conversations.length > 0) {
          const formatted = res.conversations.map((c) => ({
            id: c.id || c.conversation_id,
            title: c.title || `Chat ${(c.id || c.conversation_id || '').slice(0, 8)}`,
            timestamp: c.updated_at || c.created_at || new Date().toISOString(),
            taskStatus: c.task_status,
          }))

          setRecentChats((prev) => {
            const seen = new Set()
            const merged = []
            for (const item of prev) {
              if (item?.id && !seen.has(item.id)) {
                seen.add(item.id)
                merged.push(item)
              }
            }
            for (const item of formatted) {
              if (item?.id && !seen.has(item.id)) {
                seen.add(item.id)
                merged.push(item)
              }
            }
            return merged
          })
        }
      })
      .catch(() => {})
  }, [checkConnections])

  // Restore active conversation history when conversationId is initialized or changes (e.g. initial mount/store switch)
  useEffect(() => {
    if (conversationId && isValidMongoId(conversationId)) {
      if (!loadedConvRef.current.has(conversationId) && !loadingConvRef.current.has(conversationId)) {
        loadConversationHistory(conversationId)
      }
    }
  }, [conversationId, loadConversationHistory])

  // Store switcher handler with strict data isolation
  const handleSelectShop = async (shopDomain) => {
    if (!shopDomain || shopDomain === activeShop) return

    try {
      window.localStorage.setItem('shopify-agent-shop-domain', shopDomain)
    } catch {
      // ignore
    }

    setActiveShop(shopDomain)
    loadedConvRef.current.clear()
    loadingConvRef.current.clear()
    setConversations({})
    setAuditData(null)
    setProposals([])
    setShopifyError(null)
    setShopDetails(null)
    setShopifyStatus('checking')
    setActiveTab('chat')

    const convKey = getConversationStorageKey(shopDomain)
    const chatsKey = getRecentChatsStorageKey(shopDomain)
    let savedConvId = null
    try {
      savedConvId = window.localStorage.getItem(convKey) || null
      const savedChats = window.localStorage.getItem(chatsKey)
      setRecentChats(savedChats ? JSON.parse(savedChats) : [])
    } catch {
      setRecentChats([])
    }

    if (savedConvId && isValidMongoId(savedConvId)) {
      setConversationId(savedConvId)
      loadConversationHistory(savedConvId)
    } else {
      setConversationId(null)
    }

    try {
      await setActiveShopifyStore(shopDomain)
    } catch {
      // continue
    }

    testShopifyConnection(shopDomain)
      .then((shopRes) => {
        if (shopRes?.connected && shopRes?.shop) {
          setShopDetails(shopRes.shop)
          setShopifyStatus('connected')
          setShopifyError(null)
        } else {
          setShopDetails(null)
          setShopifyStatus('attention_needed')
          setShopifyError('Shopify connection check did not return verified store details.')
        }
      })
      .catch((err) => {
        setShopifyStatus('attention_needed')
        setShopifyError(err?.response?.data?.detail || 'Store connection check failed.')
      })

    listStoreConversations()
      .then((res) => {
        if (Array.isArray(res?.conversations) && res.conversations.length > 0) {
          const formatted = res.conversations.map((c) => ({
            id: c.id || c.conversation_id,
            title: c.title || `Chat ${(c.id || c.conversation_id || '').slice(0, 8)}`,
            timestamp: c.updated_at || c.created_at || new Date().toISOString(),
            taskStatus: c.task_status,
          }))
          setRecentChats(formatted)
        }
      })
      .catch(() => {})

    try {
      const connRes = await listShopifyConnections()
      setConnectedStores(connRes?.connections || [])
    } catch {
      // ignore
    }
  }

  // Connect Store handler initiating official OAuth flow
  const handleConnectStore = async (shopDomain) => {
    const res = await authorizeShopifyStore(shopDomain)
    if (res?.authorization_url) {
      window.location.href = res.authorization_url
    } else {
      throw new Error('Could not retrieve authorization URL from backend.')
    }
  }

  // Disconnect Store handler
  const handleDisconnectStore = async (shopDomain) => {
    await disconnectShopifyStore(shopDomain)
    const connRes = await listShopifyConnections()
    const stores = connRes?.connections || []
    setConnectedStores(stores)
    if (shopDomain === activeShop) {
      const nextStore = stores.find((s) => s.status === 'active' && s.shop_domain !== shopDomain)
      if (nextStore) {
        handleSelectShop(nextStore.shop_domain)
      } else {
        setActiveShop('')
        try {
          window.localStorage.removeItem('shopify-agent-shop-domain')
        } catch {
          // ignore
        }
      }
    }
  }

  // Verify Store handler
  const handleVerifyStore = async (shopDomain) => {
    try {
      const targetDomain = shopDomain || activeShop
      const res = await verifyShopifyStore(targetDomain)
      await checkConnections()
      return res
    } catch (err) {
      await checkConnections()
      throw err
    }
  }

  // Run Catalog Audit
  const handleRunAudit = async () => {
    try {
      setAuditLoading(true)
      const data = await runCatalogAudit()
      setAuditData(data)
    } catch {
      // handled
    } finally {
      setAuditLoading(false)
    }
  }

  // Actionable Reconnect Shopify Store via OAuth
  const handleReconnectShopify = async () => {
    try {
      const res = await authorizeShopifyStore(activeShop)
      if (res?.reconnected) {
        await checkConnections()
      } else if (res?.authorization_url) {
        window.open(res.authorization_url, '_blank', 'noopener,noreferrer')
      } else {
        await checkConnections()
      }
    } catch {
      window.open(`https://${activeShop}/admin/apps`, '_blank')
    }
  }

  // 1. Unified New Chat handler creating a genuinely new, independent conversation
  const handleNewConversation = useCallback(() => {
    const newId = generateUniqueConversationId()

    setConversations((prev) => ({
      ...prev,
      [newId]: {
        id: newId,
        title: 'New Chat',
        messages: [],
        loading: false,
        confirming: false,
        error: null,
        taskId: null,
        taskStatus: null,
        timestamp: new Date().toISOString(),
      },
    }))

    setConversationId(newId)
    try {
      window.localStorage.setItem(getConversationStorageKey(activeShop), newId)
    } catch {
      // ignore
    }
    setActiveTab('chat')
  }, [activeShop])

  // 2. Select an existing conversation from Unified Recents (instant cache display + background revalidation)
  const handleSelectConversation = useCallback(
    (convId) => {
      if (!convId) return

      // Prevent duplicate processing if already selected and loaded
      if (convId === conversationId && conversations[convId]?.messages?.length > 0) {
        return
      }

      setConversationId(convId)
      try {
        window.localStorage.setItem(getConversationStorageKey(activeShop), convId)
      } catch {
        // ignore
      }
      setActiveTab('chat')

      if (isValidMongoId(convId)) {
        const cached = conversations[convId]
        const hasMessages = Boolean(cached?.messages?.length)
        const isFresh = cached?.lastFetched && Date.now() - cached.lastFetched < 30000

        if (hasMessages) {
          // Instantly display cached messages without waiting for network!
          // Revalidate in the background only if cache is older than 30s
          if (!isFresh) {
            loadConversationHistory(convId, { background: true })
          }
        } else {
          // Not in cache yet, load with lightweight indicator
          loadConversationHistory(convId, { background: false })
        }
      }
    },
    [activeShop, conversationId, conversations, loadConversationHistory]
  )

  // 3. Send Message in Chat with per-conversation asynchronous isolation
  const handleSendMessage = async (text, options = {}) => {
    if (!text || !text.trim()) return

    // Snapshot target conversation ID
    let targetConvId = conversationId
    if (!targetConvId) {
      targetConvId = generateUniqueConversationId()
      setConversationId(targetConvId)
      try {
        window.localStorage.setItem(getConversationStorageKey(activeShop), targetConvId)
      } catch {
        // ignore
      }
    }

    // Prevent duplicate submissions in the same conversation while processing
    if (conversations[targetConvId]?.loading) {
      return
    }

    const promptTitle = text.trim().slice(0, 36)

    const userMsg = {
      role: 'merchant',
      content: text,
      timestamp: new Date().toISOString(),
    }

    // Optimistically update target conversation state
    setConversations((prev) => {
      const current = prev[targetConvId] || {
        id: targetConvId,
        title: promptTitle,
        messages: [],
        loading: false,
        confirming: false,
        error: null,
      }
      const isFirst = !current.messages.length || current.title === 'New Chat'
      const title = isFirst ? promptTitle : current.title

      return {
        ...prev,
        [targetConvId]: {
          ...current,
          title,
          messages: [...current.messages, userMsg],
          loading: true, // Only this conversation is loading!
          error: null,
          timestamp: new Date().toISOString(),
        },
      }
    })

    // Move to top of Recents with processing indicator
    upsertRecentChat(targetConvId, promptTitle, { isLoading: true })

    // Fire API request asynchronously without blocking other conversations
    try {
      const response = await sendAgentMessage(text, targetConvId, options)
      const realConvId = response.conversation_id || targetConvId
      const result = response.result || {}
      const agentReply = result.message || response.message || 'Task completed.'

      const agentMsg = {
        role: 'agent',
        content: agentReply,
        status: response.status,
        taskId: response.task_id,
        result,
        timestamp: new Date().toISOString(),
      }

      setConversations((prev) => {
        const convData = prev[targetConvId] || prev[realConvId] || {
          id: realConvId,
          title: promptTitle,
          messages: [userMsg],
        }

        const updatedConv = {
          ...convData,
          id: realConvId,
          messages: [...(convData.messages || []), agentMsg],
          loading: false, // Finished!
          error: null,
          taskId: response.task_id || convData.taskId,
          taskStatus: response.status || 'completed',
          result,
          timestamp: new Date().toISOString(),
        }

        const next = { ...prev, [realConvId]: updatedConv }
        if (realConvId !== targetConvId && targetConvId in next) {
          delete next[targetConvId]
        }
        return next
      })

      // Sync active conversation ID if server assigned a different ID
      if (realConvId !== targetConvId) {
        setConversationId((cur) => (cur === targetConvId ? realConvId : cur))
        try {
          window.localStorage.setItem(getConversationStorageKey(activeShop), realConvId)
        } catch {
          // ignore
        }
      }

      // Update Recents list with completed status
      upsertRecentChat(realConvId, promptTitle, {
        taskStatus: response.status,
        isLoading: false,
      })

      // Capture proposals if present
      if (Array.isArray(result.proposals) && result.proposals.length > 0) {
        setProposals((prev) => {
          const map = new Map(prev.map((p) => [p.proposal_id || p.product_id, p]))
          result.proposals.forEach((p) => map.set(p.proposal_id || p.product_id, p))
          return Array.from(map.values())
        })
      }

      // Capture audit data if present
      if (result.audit_summary && (result.audit_results || result.results)) {
        setAuditData(result)
      }
    } catch (err) {
      const friendlyErr = getFriendlyErrorMessage(err, 'message processing')
      setConversations((prev) => {
        const convData = prev[targetConvId]
        if (!convData) return prev
        return {
          ...prev,
          [targetConvId]: {
            ...convData,
            loading: false,
            error: friendlyErr,
            messages: [
              ...convData.messages,
              {
                role: 'agent',
                content: friendlyErr,
                status: 'failed',
                timestamp: new Date().toISOString(),
              },
            ],
          },
        }
      })
      upsertRecentChat(targetConvId, promptTitle, {
        isLoading: false,
        taskStatus: 'failed',
      })
    }
  }

  // 4. Confirm / Decline Task in Chat scoped to active conversation
  const handleConfirmTask = async (taskId, approved, proposalId = null, proposalIds = null) => {
    const targetConvId = conversationId
    if (!targetConvId) return

    setConversations((prev) => {
      const conv = prev[targetConvId]
      if (!conv) return prev
      return {
        ...prev,
        [targetConvId]: {
          ...conv,
          confirming: true,
          error: null,
        },
      }
    })

    try {
      const response = await confirmAgentTask(taskId, approved, proposalId, proposalIds)
      const responseStatus = response.status || (approved ? 'approved' : 'declined')
      const result = response.result || {}
      const reply = result.message || (approved ? 'Approved.' : 'Declined.')

      const isResearchApproved = approved && responseStatus === 'awaiting_proposal_approval'
      const hasNewProposal = Array.isArray(result.proposals) && result.proposals.length > 0

      const bulkRes = result.bulk_approval_result || {}
      const approvedIds = new Set((bulkRes.approved || []).map((a) => String(a.proposal_id)))
      const failedItems = new Map((bulkRes.failed || []).map((f) => [String(f.proposal_id), f]))

      setConversations((prev) => {
        const conv = prev[targetConvId]
        if (!conv) return prev

        const updatedMessages = conv.messages.map((m) => {
          const hasMatchingProposal = proposalId && (m.result?.proposals || []).some((p) => p.proposal_id === proposalId)
          if ((taskId && m.taskId === taskId) || hasMatchingProposal) {
            if (isResearchApproved) {
              return {
                ...m,
                status: 'awaiting_proposal_approval',
                result: {
                  ...m.result,
                  research_approved: true,
                },
              }
            }
            const isBulk = proposalId === 'all'
            const updatedProposals = (m.result?.proposals || []).map((p) => {
              const pid = String(p.proposal_id || p._id || '')
              if (isBulk) {
                if (approvedIds.has(pid)) {
                  return {
                    ...p,
                    approval_status: 'approved',
                    lifecycle_status: 'verified',
                    status: 'verified',
                    verified: true,
                  }
                }
                if (failedItems.has(pid)) {
                  return {
                    ...p,
                    approval_status: 'failed',
                    lifecycle_status: 'failed',
                    status: 'failed',
                    verified: false,
                    error: failedItems.get(pid)?.error,
                  }
                }
                if (!approved && (!p.is_read_only && p.improvement_type !== 'image')) {
                  return {
                    ...p,
                    approval_status: 'declined',
                    lifecycle_status: 'declined',
                    status: 'declined',
                  }
                }
                return p
              }
              if (!proposalId || p.proposal_id === proposalId) {
                return {
                  ...p,
                  approval_status: approved ? 'approved' : 'declined',
                  lifecycle_status: approved ? 'verified' : 'declined',
                  status: approved ? 'verified' : 'declined',
                  verified: approved,
                }
              }
              return p
            })
            return {
              ...m,
              status: responseStatus,
              result: {
                ...m.result,
                proposals: updatedProposals,
                shopify_updated: approved && (result.shopify_updated || responseStatus === 'completed'),
              },
            }
          }
          return m
        })

        const newAgentMsg = {
          role: 'agent',
          content: reply,
          status: responseStatus,
          taskId: response.task_id || taskId,
          result: {
            ...result,
            proposals: [], // Prevent duplicate proposal cards in completion message
            requires_merchant_approval: false,
          },
          timestamp: new Date().toISOString(),
        }

        return {
          ...prev,
          [targetConvId]: {
            ...conv,
            confirming: false,
            taskStatus: responseStatus,
            messages: [...updatedMessages, newAgentMsg],
          },
        }
      })

      if (hasNewProposal) {
        setProposals((prev) => {
          const map = new Map(prev.map((p) => [p.proposal_id || p.product_id, p]))
          result.proposals.forEach((p) => map.set(p.proposal_id || p.product_id, p))
          return Array.from(map.values())
        })
      } else if (proposalId === 'all' && approved && approvedIds.size > 0) {
        setProposals((prev) =>
          prev.map((p) => {
            const pid = String(p.proposal_id || p._id || '')
            if (approvedIds.has(pid)) {
              return {
                ...p,
                approval_status: 'approved',
                lifecycle_status: 'verified',
                status: 'verified',
                verified: true,
              }
            }
            if (failedItems.has(pid)) {
              return {
                ...p,
                approval_status: 'failed',
                lifecycle_status: 'failed',
                status: 'failed',
                verified: false,
                error: failedItems.get(pid)?.error,
              }
            }
            return p
          })
        )
      }

      // Synchronize Dashboard and Catalog with live Shopify state
      if (approved && (result.shopify_updated || responseStatus === 'completed')) {
        handleRunAudit()
      }
    } catch (err) {
      const friendlyErr = getFriendlyErrorMessage(err, 'task confirmation')
      setConversations((prev) => {
        const conv = prev[targetConvId]
        if (!conv) return prev
        return {
          ...prev,
          [targetConvId]: {
            ...conv,
            confirming: false,
            error: friendlyErr,
          },
        }
      })
    }
  }

  // 5. Approve Proposal from Proposals Center or Settings
  const handleApproveProposal = async (proposal) => {
    try {
      setProposalActionLoading(true)
      const actionContext = {
        task_id: proposal.task_id || undefined,
        product_id: proposal.product_id,
        proposal_version: proposal.proposal_version || 1,
        approved_fields: proposal.proposed_updates || {},
      }
      const res = await approveDescriptionProposal(proposal.proposal_id, actionContext)
      setProposals((prev) =>
        prev.map((p) =>
          p.proposal_id === proposal.proposal_id
            ? {
                ...p,
                status: 'approved',
                approval_status: 'approved',
                lifecycle_status: 'verified',
                verified: res?.verified ?? true,
              }
            : p
        )
      )
      // Synchronize Dashboard and Catalog
      handleRunAudit()
    } catch {
      // handled
    } finally {
      setProposalActionLoading(false)
    }
  }

  // 6. Reject Proposal from Proposals Center or Settings
  const handleRejectProposal = async (proposal) => {
    try {
      setProposalActionLoading(true)
      const actionContext = {
        task_id: proposal.task_id || undefined,
        product_id: proposal.product_id,
        proposal_version: proposal.proposal_version || 1,
        approved_fields: proposal.proposed_updates || {},
      }
      await rejectDescriptionProposal(proposal.proposal_id, actionContext)
      setProposals((prev) =>
        prev.map((p) =>
          p.proposal_id === proposal.proposal_id ? { ...p, status: 'declined' } : p
        )
      )
    } catch {
      // handled
    } finally {
      setProposalActionLoading(false)
    }
  }

  // Improve product triggered from cards or settings
  const handleImproveProduct = (product, actionType = 'all') => {
    const title = product.title || product.product_title || product.product_id
    setActiveTab('chat')
    if (actionType === 'description') {
      handleSendMessage(`Improve description for ${title}`)
    } else if (actionType === 'seo') {
      handleSendMessage(`Improve SEO for ${title}`)
    } else if (actionType === 'image') {
      handleSendMessage(`Improve image for ${title}`)
    } else if (actionType === 'title') {
      handleSendMessage(`Improve title for ${title}`)
    } else if (actionType === 'tags') {
      handleSendMessage(`Improve tags for ${title}`)
    } else {
      handleSendMessage(`Improve all issues for ${title}`)
    }
  }

  return (
    <AppLayout
      sidebarCollapsed={sidebarCollapsed}
      onToggleSidebar={() => setSidebarCollapsed((prev) => !prev)}
      activeView={activeTab}
      onSelectView={setActiveTab}
      onNewChat={handleNewConversation}
      activeConversationId={conversationId}
      recentChats={recentChats}
      onSelectConversation={handleSelectConversation}
      isHealthy={isHealthy}
      onRetryHealth={checkConnections}
      activeShop={activeShop}
      connectedStores={connectedStores}
      onSelectShop={handleSelectShop}
      shopDetails={shopDetails}
      shopifyStatus={shopifyStatus}
      onOpenSettings={() => {
        setSettingsInitialTab('connection')
        setSettingsOpen(true)
        loadPersistedProposals()
      }}
      selectedTab={activeTab}
      onSelectTab={setActiveTab}
    >
      {/* Dedicated ChatGPT-style Main Experience */}
      <AgentChat
        messages={activeConversation.messages}
        onSendMessage={handleSendMessage}
        onConfirmTask={handleConfirmTask}
        loading={activeConversation.loading}
        confirming={activeConversation.confirming}
        error={activeConversation.error}
        isHealthy={isHealthy}
        onRetryHealth={checkConnections}
        shopifyStatus={shopifyStatus}
        shopifyError={shopifyError}
        activeShop={activeShop}
        onReconnectShopify={handleReconnectShopify}
        onCheckShopify={() => handleVerifyStore(activeShop)}
      />

      {/* Settings & Store Management Modal */}
      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        initialTab={settingsInitialTab}
        isHealthy={isHealthy}
        shopifyStatus={shopifyStatus}
        shopifyError={shopifyError}
        activeShop={activeShop}
        shopDetails={shopDetails}
        connectedStores={connectedStores}
        onConnectStore={handleConnectStore}
        onSelectActiveStore={handleSelectShop}
        onDisconnectStore={handleDisconnectStore}
        onVerifyStore={handleVerifyStore}
        onReconnectShopify={handleReconnectShopify}
        onCheckShopify={() => handleVerifyStore(activeShop)}
        proposals={proposals}
        onApproveProposal={handleApproveProposal}
        onRejectProposal={handleRejectProposal}
        proposalActionLoading={proposalActionLoading}
        auditData={auditData}
        onRunAudit={handleRunAudit}
        auditLoading={auditLoading}
        onImproveProduct={handleImproveProduct}
      />
    </AppLayout>
  )
}

export default App
