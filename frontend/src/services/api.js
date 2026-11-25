
import axios from 'axios'

const api = axios.create({
  baseURL: `${(import.meta.env.VITE_API_URL || '').replace(/\/$/, '')}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Authentication helper supporting both Shopify App Bridge and standalone development
export const getAuthContext = () => {
  // 1. Check for Shopify App Bridge embedded session token
  try {
    if (typeof window !== 'undefined') {
      const urlParams = new URLSearchParams(window.location.search)
      const sessionFromUrl = urlParams.get('session')
      if (sessionFromUrl) {
        return { type: 'session_token', token: sessionFromUrl }
      }
      if (window.__SHOPIFY_DEV_SESSION_TOKEN__) {
        return { type: 'session_token', token: window.__SHOPIFY_DEV_SESSION_TOKEN__ }
      }
    }
  } catch {
    // Ignore window errors
  }

  // 2. Standalone / Local development credentials
  const apiKey =
    (typeof window !== 'undefined' && window.localStorage?.getItem('shopify-agent-api-key')) ||
    import.meta.env.VITE_AGENT_API_KEY ||
    ''

  const shopDomain =
    (typeof window !== 'undefined' && window.localStorage?.getItem('shopify-agent-shop-domain')) ||
    import.meta.env.VITE_SHOP_DOMAIN ||
    ''

  return {
    type: 'api_key',
    apiKey,
    shopDomain,
  }
}

// Attach authentication and store headers
api.interceptors.request.use((config) => {
  const auth = getAuthContext()

  if (auth.type === 'session_token' && auth.token) {
    config.headers.Authorization = `Bearer ${auth.token}`
  } else if (auth.apiKey) {
    config.headers['X-API-Key'] = auth.apiKey
  }

  if (auth.shopDomain) {
    config.headers['X-Shop-Domain'] = auth.shopDomain
  }

  return config
})

// Enforce friendly, transparent network error messages instead of generic Network Error
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (!error.response) {
      const targetUrl = error.config?.baseURL || import.meta.env.VITE_API_URL || 'the API server'
      error.friendlyMessage = `Cannot reach backend server at ${targetUrl}. Please ensure the FastAPI backend is running and reachable.`
    }
    return Promise.reject(error)
  }
)

// Existing API functions — preserved
export const getAgentHealth = async () => {
  const response = await api.get('/agent/health')
  return response.data
}

export const testShopifyConnection = async (shopDomain = null) => {
  const config = {}
  if (shopDomain) {
    config.headers = { 'X-Shop-Domain': shopDomain }
    config.params = { shop: shopDomain }
  }
  const response = await api.get('/agent/shopify/test', config)
  return response.data
}

export const runCatalogAudit = async () => {
  const response = await api.post('/agent/audit')
  return response.data
}

export const getProductSuggestions = async (productId) => {
  const response = await api.get(
    `/agent/products/${encodeURIComponent(productId)}/suggestions`
  )
  return response.data
}

export const createDescriptionProposal = async (productId) => {
  const response = await api.post('/agent/proposals', {
    product_id: productId,
  })
  return response.data
}

export const listProposals = async (params = {}) => {
  const response = await api.get('/agent/proposals', { params })
  return response.data
}

export const getDescriptionProposal = async (proposalId) => {
  const response = await api.get(
    `/agent/proposals/${encodeURIComponent(proposalId)}`
  )
  return response.data
}

export const approveDescriptionProposal = async (proposalId, actionContext) => {
  const response = await api.post(
    `/agent/proposals/${encodeURIComponent(proposalId)}/approve`,
    actionContext
  )
  return response.data
}

export const rejectDescriptionProposal = async (proposalId, actionContext) => {
  const response = await api.post(
    `/agent/proposals/${encodeURIComponent(proposalId)}/reject`,
    actionContext
  )
  return response.data
}

export const verifyDescriptionProposal = async (proposalId, actionContext) => {
  const response = await api.post(
    `/agent/proposals/${encodeURIComponent(proposalId)}/verify`,
    actionContext
  )
  return response.data
}

export const isValidMongoId = (id) =>
  typeof id === 'string' && /^[0-9a-fA-F]{24}$/.test(id.trim())

// Chatbot API
export const sendAgentMessage = async (message, conversationId = null, options = {}) => {
  const validConvId = isValidMongoId(conversationId) ? conversationId.trim() : null

  const payload = {
    message,
    conversation_id: validConvId,
  }
  if (options.scope) payload.scope = options.scope
  if (options.product_ids && options.product_ids.length > 0) payload.product_ids = options.product_ids
  if (options.target_fields && options.target_fields.length > 0) payload.target_fields = options.target_fields

  const response = await api.post('/agent-chat/message', payload)
  return response.data
}

export const searchShopifyProducts = async (query = '') => {
  const response = await api.get('/agent-chat/products/search', {
    params: { query },
  })
  return response.data?.products || []
}

export const getConversationMessages = async (conversationId, limit = 50, options = {}) => {
  if (!isValidMongoId(conversationId)) {
    return { conversation_id: conversationId, messages: [] }
  }
  const params = { limit }
  if (options?.beforeId) params.before_id = options.beforeId
  if (options?.skip) params.skip = options.skip

  const response = await api.get(
    `/agent-chat/conversations/${encodeURIComponent(conversationId.trim())}/messages`,
    {
      params,
      signal: options?.signal,
    }
  )
  return response.data
}

export const listStoreConversations = async (limit = 20) => {
  const response = await api.get('/agent-chat/conversations', {
    params: { limit },
  })
  return response.data
}

export const listStoreTasks = async (limit = 20) => {
  const response = await api.get('/agent-chat/tasks', {
    params: { limit },
  })
  return response.data
}

// Merchant approval / rejection
export const confirmAgentTask = async (taskId, approved, proposalId = null, proposalIds = null) => {
  const payload = {
    approved,
  }
  if (taskId && taskId !== 'null' && taskId !== 'undefined') {
    payload.task_id = taskId
  }
  if (proposalId && proposalId !== 'null' && proposalId !== 'undefined') {
    payload.proposal_id = proposalId
  }
  if (Array.isArray(proposalIds) && proposalIds.length > 0) {
    payload.proposal_ids = proposalIds
  }
  const response = await api.post('/agent-chat/confirm', payload)
  return response.data
}

// Rules & Guidelines API
export const listGuidelines = async (activeOnly = false) => {
  const response = await api.get('/agent-chat/rules', {
    params: { active_only: activeOnly },
  })
  return response.data
}

export const createGuideline = async (payload) => {
  const response = await api.post('/agent-chat/rules', payload)
  return response.data
}

export const getGuideline = async (ruleId) => {
  const response = await api.get(`/agent-chat/rules/${encodeURIComponent(ruleId)}`)
  return response.data
}

export const updateGuideline = async (ruleId, payload) => {
  const response = await api.put(`/agent-chat/rules/${encodeURIComponent(ruleId)}`, payload)
  return response.data
}

export const toggleGuidelineStatus = async (ruleId, isActive) => {
  const response = await api.patch(
    `/agent-chat/rules/${encodeURIComponent(ruleId)}/status`,
    { is_active: isActive }
  )
  return response.data
}

export const deleteGuideline = async (ruleId) => {
  const response = await api.delete(`/agent-chat/rules/${encodeURIComponent(ruleId)}`)
  return response.data
}

// Store Memory API
export const listStoreMemories = async (params = {}) => {
  const response = await api.get('/agent-chat/memory', { params })
  return response.data
}

export const createStoreMemory = async (payload) => {
  const response = await api.post('/agent-chat/memory', payload)
  return response.data
}

export const getStoreMemory = async (memoryId) => {
  const response = await api.get(`/agent-chat/memory/${encodeURIComponent(memoryId)}`)
  return response.data
}

export const updateStoreMemory = async (memoryId, payload) => {
  const response = await api.put(`/agent-chat/memory/${encodeURIComponent(memoryId)}`, payload)
  return response.data
}

export const deleteStoreMemory = async (memoryId) => {
  const response = await api.delete(`/agent-chat/memory/${encodeURIComponent(memoryId)}`)
  return response.data
}

export const getRelevantMemories = async (query = '', tags = '', limit = 4) => {
  const response = await api.get('/agent-chat/memory/relevant', {
    params: {
      query: query || undefined,
      tags: tags || undefined,
      limit,
    },
  })
  return response.data
}

// Shopify OAuth & Connections API
export const authorizeShopifyStore = async (shopDomain, redirectUri = null) => {
  const frontendOrigin = typeof window !== 'undefined' ? window.location.origin : undefined
  const response = await api.post('/shopify/oauth/authorize', {
    shop: shopDomain,
    redirect_uri: redirectUri || undefined,
    frontend_origin: frontendOrigin,
  })
  return response.data
}

export const listShopifyConnections = async (status = null) => {
  const response = await api.get('/shopify/connections', {
    params: { status: status || undefined },
  })
  return response.data
}

export const disconnectShopifyStore = async (shopDomain) => {
  const response = await api.post(
    `/shopify/connections/${encodeURIComponent(shopDomain)}/disconnect`
  )
  return response.data
}

export const setActiveShopifyStore = async (shopDomain) => {
  const response = await api.post(
    `/shopify/connections/${encodeURIComponent(shopDomain)}/active`
  )
  return response.data
}

export const verifyShopifyStore = async (shopDomain) => {
  const response = await api.post(
    `/shopify/connections/${encodeURIComponent(shopDomain)}/verify`
  )
  return response.data
}

export const getActiveShopifyStore = async () => {
  const response = await api.get('/shopify/active-store')
  return response.data
}

// AI Providers & Usage API
export const getAiProviders = async () => {
  const response = await api.get('/agent/ai/providers')
  return response.data
}

export const getAiUsage = async () => {
  const response = await api.get('/agent/ai/usage')
  return response.data
}

export const saveAiCredentials = async (credentials) => {
  const response = await api.post('/agent/ai/credentials', credentials)
  return response.data
}

export default api
