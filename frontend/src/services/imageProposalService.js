/**
 * Image Proposal Helper Service.
 *
 * Provides pure utility functions for determining Option A vs Option B,
 * resolving static preview URLs, and evaluating proposal lifecycle states.
 */

/**
 * Resolves local static image URLs to full backend URLs if running against a separate host.
 */
export const resolveImageUrl = (url) => {
  if (!url || typeof url !== 'string') return ''
  const trimmed = url.trim()
  if (
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://') ||
    trimmed.startsWith('data:') ||
    trimmed.startsWith('blob:')
  ) {
    return trimmed
  }
  const apiUrl = (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_URL) || ''
  if (apiUrl) {
    const base = apiUrl.replace(/\/api\/v1\/?$/, '').replace(/\/$/, '')
    return `${base}${trimmed.startsWith('/') ? '' : '/'}${trimmed}`
  }
  return trimmed
}

/**
 * Determines whether the proposal is an Option A prompt brief (read-only).
 */
export const isOptionA = (proposal) => {
  if (!proposal) return false
  if (proposal.image_action === 'generate_prompt') return true
  if (proposal.is_read_only === true) return true
  if (proposal.status === 'prompt_generated' || proposal.approval_status === 'prompt_generated') return true
  const updates = proposal.proposed_updates || {}
  const hasMediaUpdate = Boolean(updates.media && updates.media.url)
  const hasPreview = Boolean(proposal.preview_url || proposal.generated_image)
  return !hasMediaUpdate && !hasPreview
}

/**
 * Determines whether the proposal is an Option B actual image generation proposal.
 */
export const isOptionB = (proposal) => {
  if (!proposal) return false
  if (proposal.image_action === 'generate_image') return true
  const updates = proposal.proposed_updates || {}
  const hasMediaUpdate = Boolean(updates.media && (updates.media.url || updates.media.filename))
  const hasPreview = Boolean(proposal.preview_url || proposal.generated_image)
  return hasMediaUpdate || hasPreview || proposal.is_read_only === false
}

/**
 * Evaluates the approval and execution state of an image proposal.
 */
export const getImageProposalState = (proposal) => {
  if (!proposal) return { status: 'unknown', isPending: false, isVerified: false, isDeclined: false, isFailed: false }

  const rawStatus = (
    proposal.status ||
    proposal.lifecycle_status ||
    proposal.approval_status ||
    'pending'
  ).toLowerCase()

  const isVerified =
    rawStatus === 'verified' ||
    rawStatus === 'applied' ||
    rawStatus === 'completed' ||
    Boolean(proposal.verified)

  const isDeclined = rawStatus === 'declined' || rawStatus === 'rejected'

  const isFailed =
    rawStatus === 'failed' ||
    rawStatus === 'verification_failed' ||
    rawStatus === 'error' ||
    Boolean(proposal.error)

  const isPending = !isVerified && !isDeclined && !isFailed

  return {
    rawStatus,
    isPending,
    isVerified,
    isDeclined,
    isFailed,
  }
}
