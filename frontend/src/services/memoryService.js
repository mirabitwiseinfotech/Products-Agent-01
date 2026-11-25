/**
 * Store Memory Service.
 *
 * Connects to /api/v1/agent-chat/memory for persistent merchant preferences.
 */

import api from './api'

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
