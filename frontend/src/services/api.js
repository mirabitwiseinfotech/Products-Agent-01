
import axios from 'axios'

const api = axios.create({
  baseURL: `${(import.meta.env.VITE_API_URL || '').replace(/\/$/, '')}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Existing API functions — preserved
export const getAgentHealth = async () => {
  const response = await api.get('/agent/health')
  return response.data
}

export const testShopifyConnection = async () => {
  const response = await api.get('/agent/shopify/test')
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

// Chatbot API
export const sendAgentMessage = async (message, conversationId = null) => {
  const response = await api.post('/agent-chat/message', {
    message,
    conversation_id: conversationId,
  })
  return response.data
}

export const getConversationMessages = async (conversationId) => {
  const response = await api.get(
    `/agent-chat/conversations/${encodeURIComponent(conversationId)}/messages`
  )
  return response.data
}

// Merchant approval / rejection
export const confirmAgentTask = async (taskId, approved) => {
  const response = await api.post('/agent-chat/confirm', {
    task_id: taskId,
    approved,
  })
  return response.data
}

export default api
