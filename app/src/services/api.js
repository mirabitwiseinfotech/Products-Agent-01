const API_BASE = '/api/v1'

async function getShopifySessionToken() {
  if (typeof window === 'undefined') return null
  try {
    if (window.shopify && typeof window.shopify.idToken === 'function') {
      const token = await window.shopify.idToken()
      if (token) return token
    }
    const urlParams = new URLSearchParams(window.location.search)
    const sessionFromUrl = urlParams.get('id_token') || urlParams.get('session')
    if (sessionFromUrl) return sessionFromUrl
    if (window.__SHOPIFY_DEV_SESSION_TOKEN__) {
      return window.__SHOPIFY_DEV_SESSION_TOKEN__
    }
  } catch {
    // Ignore App Bridge token lookup errors and let the server-side route authenticate
  }
  return null
}

async function request(method, path, { params, data, headers = {}, signal } = {}) {
  const url = new URL(`${API_BASE}${path}`, typeof window !== 'undefined' ? window.location.origin : 'http://localhost')
  if (params) {
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value))
      }
    })
  }

  const reqHeaders = {
    'Content-Type': 'application/json',
    ...headers,
  }

  const token = await getShopifySessionToken()
  if (token && !reqHeaders.Authorization) {
    reqHeaders.Authorization = `Bearer ${token}`
  }

  let response
  try {
    response = await fetch(url.pathname + url.search, {
      method,
      headers: reqHeaders,
      body: data !== undefined ? JSON.stringify(data) : undefined,
      credentials: 'same-origin',
      signal,
    })
  } catch (networkError) {
    const err = new Error(networkError?.message || 'Network Error')
    err.friendlyMessage = 'Cannot reach the app server. Please ensure both the Shopify app and Python backend are running.'
    throw err
  }

  if (
    response.status === 401 &&
    typeof window !== 'undefined' &&
    typeof window.shopify?.idToken === 'function'
  ) {
    try {
      const freshToken = await window.shopify.idToken()
      if (freshToken) {
        response = await fetch(url.pathname + url.search, {
          method,
          headers: { ...reqHeaders, Authorization: `Bearer ${freshToken}` },
          body: data !== undefined ? JSON.stringify(data) : undefined,
          credentials: 'same-origin',
          signal,
        })
      }
    } catch {
      // keep the original 401 response; the normal error handling below runs
    }
  }

  let responseData = null
  const contentType = response.headers.get('content-type') || ''
  if (contentType.includes('application/json')) {
    try {
      responseData = await response.json()
    } catch {
      responseData = null
    }
  } else {
    const text = await response.text()
    responseData = text ? { detail: text } : null
  }

  if (!response.ok) {
    const rawDetail = typeof responseData?.detail === 'string' ? responseData.detail : ''
    if (response.status === 524 || response.status === 504 || /^\s*<(!doctype|html)/i.test(rawDetail)) {
      const timeoutErr = new Error('The agent is taking longer than expected. It may still be working - check the saved result before trying again.')
      timeoutErr.isTimeout = true
      timeoutErr.response = { status: response.status, data: { detail: timeoutErr.message } }
      throw timeoutErr
    }
    const err = new Error(responseData?.detail || `Request failed with status ${response.status}`)
    err.response = {
      status: response.status,
      data: responseData,
    }
    throw err
  }

  // Slow agent requests run as a background job: poll until the real result is ready.
  if (
    method === 'POST' &&
    /(\/agent-chat\/(message|confirm|next-batch|retry-batch)|\/report\/bulk)\/?$/.test(path) &&
    responseData?.status === 'processing' &&
    responseData?.job_id
  ) {
    const jobId = encodeURIComponent(responseData.job_id)
    const pollStartedAt = Date.now()
    let pollFails = 0
    while (Date.now() - pollStartedAt < 30 * 60 * 1000) {
      if (signal?.aborted) throw new Error('Request cancelled.')
      await new Promise((resolve) => setTimeout(resolve, 3000))
      let job
      try {
        job = await request('GET', `/agent-chat/message-jobs/${jobId}`)
        pollFails = 0
      } catch (pollErr) {
        if (pollErr?.response?.status === 404) throw pollErr
        pollFails += 1
        if (pollFails >= 20) throw pollErr
        continue
      }
      if (job?.status === 'completed') {
        responseData = job.result
        break
      }
      if (job?.status === 'failed') {
        const failErr = new Error(job.error || 'The agent could not finish this request.')
        failErr.response = { status: job.http_status || 500, data: { detail: failErr.message } }
        throw failErr
      }
    }
    if (responseData?.status === 'processing' && responseData?.job_id) {
      const slowErr = new Error('The agent is still working. Refresh in a minute to see the saved result.')
      slowErr.isTimeout = true
      slowErr.response = { status: 504, data: { detail: slowErr.message } }
      throw slowErr
    }
  }

  if (typeof window !== 'undefined' && method !== 'GET' && /\/(agent-chat|merchant-images\/generate|report)/.test(path)) {
    window.dispatchEvent(new CustomEvent('ai-usage-updated'))
    try {
      window.localStorage?.setItem('ai_usage_last_updated', String(Date.now()))
    } catch {
      // ignore storage errors in restricted contexts
    }
  }

  return responseData
}

const api = {
  get: async (path, config = {}) => ({ data: await request('GET', path, config) }),
  post: async (path, data, config = {}) => ({ data: await request('POST', path, { ...config, data }) }),
  put: async (path, data, config = {}) => ({ data: await request('PUT', path, { ...config, data }) }),
  patch: async (path, data, config = {}) => ({ data: await request('PATCH', path, { ...config, data }) }),
  delete: async (path, config = {}) => ({ data: await request('DELETE', path, config) }),
}

export default api

export const isValidMongoId = (id) =>
  typeof id === 'string' && /^[0-9a-fA-F]{24}$/.test(id.trim())

export const getAgentHealth = async () => request('GET', '/agent/health')

export const testShopifyConnection = async (shopDomain = null) => {
  const config = {}
  if (shopDomain) {
    config.headers = { 'X-Shop-Domain': shopDomain }
    config.params = { shop: shopDomain }
  }
  return request('GET', '/agent/shopify/test', config)
}

export const runCatalogAudit = async () => request('POST', '/agent/audit')

export const getProductSuggestions = async (productId) =>
  request('GET', `/agent/products/${encodeURIComponent(productId)}/suggestions`)

export const createDescriptionProposal = async (productId) =>
  request('POST', '/agent/proposals', { data: { product_id: productId } })

export const listProposals = async (params = {}) =>
  request('GET', '/agent/proposals', { params })

// Category proposals (Shopify standard taxonomy) live in the metafield enrichment API.
export const listCategoryProposals = async (params = {}) =>
  request('GET', '/agent/metafields/category-proposals', { params })

// Tells every open view (chat cards, Pending panel) that proposals changed.
export function emitProposalsChanged(detail = {}) {
  if (typeof window === 'undefined') return
  try {
    window.dispatchEvent(new CustomEvent('pga:proposals-changed', { detail }))
  } catch {
    // Syncing views is best effort and must never break an approval.
  }
}

export const approveCategoryProposal = async (proposalId, categoryId) => {
  const res = await request(
    'POST',
    `/agent/metafields/category-proposals/${encodeURIComponent(proposalId)}/approve`,
    { data: categoryId ? { category_id: categoryId } : {} }
  )
  const bad = res?.verified === false || ['failed', 'verification_failed'].includes(res?.status)
  emitProposalsChanged({ ids: [proposalId], status: bad ? 'failed' : 'verified' })
  return res
}

export const rejectCategoryProposal = async (proposalId) => {
  const res = await request(
    'POST',
    `/agent/metafields/category-proposals/${encodeURIComponent(proposalId)}/reject`
  )
  emitProposalsChanged({ ids: [proposalId], status: 'rejected' })
  return res
}

export const bulkApproveCategoryProposals = async (proposalIds) => {
  const res = await request('POST', '/agent/metafields/category-proposals/bulk-approve', {
    data: { proposal_ids: proposalIds },
  })
  const ok = (res?.results || []).filter((r) => r.ok).map((r) => r.proposal_id)
  emitProposalsChanged({ ids: ok, status: 'verified' })
  return res
}

export const bulkRejectCategoryProposals = async (proposalIds) => {
  const res = await request('POST', '/agent/metafields/category-proposals/bulk-reject', {
    data: { proposal_ids: proposalIds },
  })
  const ok = (res?.results || []).filter((r) => r.ok).map((r) => r.proposal_id)
  emitProposalsChanged({ ids: ok, status: 'rejected' })
  return res
}

const _proposalInflight = new Map()

export const getDescriptionProposal = (proposalId) => {
  const id = String(proposalId ?? '').trim()
  // "failed_<productId>" placeholders are not saved proposals: skip the network call
  if (!isValidMongoId(id)) return Promise.reject(new Error('Proposal is not saved yet.'))
  if (_proposalInflight.has(id)) return _proposalInflight.get(id)
  const p = request('GET', `/agent/proposals/${encodeURIComponent(id)}`).finally(() =>
    _proposalInflight.delete(id),
  )
  _proposalInflight.set(id, p)
  return p
}

export const approveDescriptionProposal = async (proposalId, actionContext) =>
  request('POST', `/agent/proposals/${encodeURIComponent(proposalId)}/approve`, { data: actionContext })

export const rejectDescriptionProposal = async (proposalId, actionContext) =>
  request('POST', `/agent/proposals/${encodeURIComponent(proposalId)}/reject`, { data: actionContext })

export const verifyDescriptionProposal = async (proposalId, actionContext) =>
  request('POST', `/agent/proposals/${encodeURIComponent(proposalId)}/verify`, { data: actionContext })

export const sendAgentMessage = async (message, conversationId = null, options = {}) => {
  const validConvId = isValidMongoId(conversationId) ? conversationId.trim() : null
  const payload = {
    message,
    conversation_id: validConvId,
  }
  if (options.scope) payload.scope = options.scope
  if (options.product_ids && options.product_ids.length > 0) payload.product_ids = options.product_ids
  if (options.target_fields && options.target_fields.length > 0) payload.target_fields = options.target_fields
  if (options.seo_mode === 'standard' || options.seo_mode === 'trending') payload.seo_mode = options.seo_mode
  if (options.replaceProposalId) payload.replace_proposal_id = String(options.replaceProposalId)

  return request('POST', '/agent-chat/message', { data: payload })
}

export const searchShopifyProducts = async (query = '') => {
  const data = await request('GET', '/agent-chat/products/search', { params: { query } })
  return data?.products || []
}

export const getConversationMessages = async (conversationId, limit = 50, options = {}) => {
  if (!isValidMongoId(conversationId)) {
    return { conversation_id: conversationId, messages: [] }
  }
  const params = { limit }
  if (options?.beforeId) params.before_id = options.beforeId
  if (options?.skip) params.skip = options.skip

  return request(
    'GET',
    `/agent-chat/conversations/${encodeURIComponent(conversationId.trim())}/messages`,
    { params, signal: options?.signal }
  )
}

export const deleteConversationMessage = async (conversationId, messageId) => {
  if (!isValidMongoId(conversationId) || !isValidMongoId(messageId)) {
    return { status: 'success', deleted: true, localOnly: true }
  }
  return request(
    'DELETE',
    `/agent-chat/conversations/${encodeURIComponent(conversationId.trim())}/messages/${encodeURIComponent(messageId.trim())}`
  )
}
export const deleteConversation = async (conversationId) => {
  if (!isValidMongoId(conversationId)) {
    return { status: 'success', deleted: true, localOnly: true }
  }
  return request(
    'DELETE',
    `/agent-chat/conversations/${encodeURIComponent(conversationId.trim())}`
  )
}
export const listStoreConversations = async (limit = 20) =>
  request('GET', '/agent-chat/conversations', { params: { limit } })

export const listStoreTasks = async (limit = 20) =>
  request('GET', '/agent-chat/tasks', { params: { limit } })

export const getApprovedChangesSummary = async () =>
  request('GET', '/agent-chat/approved-summary')

export const confirmAgentTask = async (
  taskId,
  approved,
  proposalId = null,
  proposalIds = null,
  confirmIdentityChange = false,
  proposalVersion = null,
) => {
  const payload = { approved }
  if (taskId && taskId !== 'null' && taskId !== 'undefined') {
    payload.task_id = taskId
  }
  if (proposalId && proposalId !== 'null' && proposalId !== 'undefined') {
    payload.proposal_id = proposalId
  }
  if (Array.isArray(proposalIds) && proposalIds.length > 0) {
    payload.proposal_ids = proposalIds
  }
  if (confirmIdentityChange) {
    payload.confirm_identity_change = true
  }
  if (typeof proposalVersion === 'number' && proposalVersion >= 1) {
    payload.proposal_version = proposalVersion
  }
  return request('POST', '/agent-chat/confirm', { data: payload })
}

export const fetchNextBulkBatch = async (taskId, jobId = null, conversationId = null, seoMode = null) => {
  const payload = {}
  if (taskId && taskId !== 'null' && taskId !== 'undefined') {
    payload.task_id = taskId
  }
  if (jobId && jobId !== 'null' && jobId !== 'undefined') {
    payload.job_id = jobId
  }
  if (isValidMongoId(conversationId)) {
    payload.conversation_id = conversationId.trim()
  }
  if (seoMode === 'standard' || seoMode === 'trending') {
    payload.seo_mode = seoMode
  }
  return request('POST', '/agent-chat/next-batch', { data: payload })
}

export const retryBulkBatch = async (taskId, jobId = null, conversationId = null) => {
  const payload = {}
  if (taskId && taskId !== 'null' && taskId !== 'undefined') {
    payload.task_id = taskId
  }
  if (jobId && jobId !== 'null' && jobId !== 'undefined') {
    payload.job_id = jobId
  }
  if (isValidMongoId(conversationId)) {
    payload.conversation_id = conversationId.trim()
  }
  return request('POST', '/agent-chat/retry-batch', { data: payload })
}

export const getActiveShopifyStore = async () =>
  request('GET', '/shopify/active-store')

export const listShopifyConnections = async (status = null) =>
  request('GET', '/shopify/connections', { params: { status: status || undefined } })

export const generateProductReport = async (productId, conversationId = null) => {
  return request('POST', '/report/product', {
    data: {
      product_id: productId,
      conversation_id: conversationId,
    },
  })
}

export const generateBulkReport = async (productIds, conversationId = null) => {
  return request('POST', '/report/bulk', {
    data: {
      product_ids: productIds,
      conversation_id: conversationId,
    },
  })
}

export const verifyShopifyStore = async (shopDomain) =>
  request('POST', `/shopify/connections/${encodeURIComponent(shopDomain)}/verify`)



export const fetchGeneratedProductImage = async (imageUrl) => {
  if (!imageUrl || typeof imageUrl !== 'string') {
    throw new Error('Generated image URL is missing.')
  }

  const url = new URL(imageUrl, window.location.origin)
  let normalizedPath = url.pathname
  if (normalizedPath.startsWith('/api/merchant-images/')) {
    normalizedPath = normalizedPath.replace('/api/merchant-images/', '/api/v1/merchant-images/')
  } else if (normalizedPath.startsWith('/merchant-images/')) {
    normalizedPath = `/api/v1${normalizedPath}`
  }

  if (!normalizedPath.startsWith('/api/v1/merchant-images/')) {
    throw new Error('Invalid generated image URL.')
  }

  const headers = {}
  const token = await getShopifySessionToken()

  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  const response = await fetch(normalizedPath + url.search, {
    method: 'GET',
    headers,
    credentials: 'same-origin',
  })

  if (!response.ok) {
    throw new Error(`Unable to load generated image (${response.status}).`)
  }

  const blob = await response.blob()
  if (!blob || blob.size === 0) {
    throw new Error('Generated image response was empty.')
  }
  if (blob.type && !blob.type.startsWith('image/')) {
    throw new Error(`Unexpected image content type: ${blob.type}`)
  }

  if (typeof createImageBitmap === 'function') {
    const bitmap = await createImageBitmap(blob)
    bitmap.close()
  }

  return URL.createObjectURL(blob)
}

export const approveGeneratedProductImage = async (imageId, productId, options = {}) => {
  if (!imageId || !productId) {
    throw new Error('Image ID and product ID are required.')
  }
  return request('POST', `/merchant-images/${encodeURIComponent(String(imageId).trim())}/approve`, {
    data: {
      product_id: String(productId).trim(),
      require_empty_product: Boolean(options.requireEmptyProduct),
      alt_text: options.altText ? String(options.altText).trim() : null,
    },
  })
}

export const rejectGeneratedProductImage = async (imageId, productId) => {
  if (!imageId || !productId) {
    throw new Error('Image ID and product ID are required.')
  }
  return request('POST', `/merchant-images/${encodeURIComponent(String(imageId).trim())}/reject`, {
    data: { product_id: String(productId).trim() },
  })
}

export const generateProductImage = async (prompt, productId, productTitle = '') => {
  if (!prompt || !String(prompt).trim()) {
    throw new Error('An image prompt is required.')
  }
  if (!productId || !String(productId).trim()) {
    throw new Error('Product ID is required.')
  }
  return request('POST', '/merchant-images/generate', {
    data: {
      prompt: String(prompt).trim(),
      product_id: String(productId).trim(),
      product_title: productTitle ? String(productTitle).trim() : '',
    },
  })
}


// Alt text proposals for existing product images (existing alt text is never overwritten).
export const approveAltTextProposal = async (proposalId) =>
  request('POST', `/agent/metafields/alt-text-proposals/${encodeURIComponent(proposalId)}/approve`)

export const rejectAltTextProposal = async (proposalId) =>
  request('POST', `/agent/metafields/alt-text-proposals/${encodeURIComponent(proposalId)}/reject`)

export const bulkApproveAltTextProposals = async (proposalIds) =>
  request('POST', '/agent/metafields/alt-text-proposals/bulk-approve', {
    data: { proposal_ids: proposalIds },
  })

export const bulkRejectAltTextProposals = async (proposalIds) =>
  request('POST', '/agent/metafields/alt-text-proposals/bulk-reject', {
    data: { proposal_ids: proposalIds },
  })

export const addCustomProposalTags = async (proposalId, tags) =>
  request('POST', `/agent/proposals/${encodeURIComponent(proposalId)}/custom-tags`, { data: { tags } })
export const removeCustomProposalTag = async (proposalId, tag) =>
  request('POST', `/agent/proposals/${encodeURIComponent(proposalId)}/custom-tags/remove`, { data: { tags: [tag] } })