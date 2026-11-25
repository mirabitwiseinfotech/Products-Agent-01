/**
 * Guidelines & Business Rules Service.
 *
 * Connects to /api/v1/agent-chat/rules for managing store guidelines.
 */

import api from './api'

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
