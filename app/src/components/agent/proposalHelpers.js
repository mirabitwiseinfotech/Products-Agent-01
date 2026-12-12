/**
 * proposalHelpers.js
 * 
 * Reusable and resilient helpers for normalizing and formatting proposal preview text,
 * before/after diff details, and media assets across Polaris cards and panels.
 */

/**
 * Recursively and safely normalizes any proposal preview value into a clean, displayable string.
 * Handles strings, null/undefined, numbers, booleans, arrays, nested proposal objects, and arbitrary structures.
 * Never outputs '[object Object]' and never calls string methods on non-string primitives.
 *
 * @param {any} value
 * @returns {string}
 */
export function normalizePreviewText(value) {
  if (value === null || value === undefined) {
    return ''
  }

  if (typeof value === 'string') {
    return value
  }

  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }

  if (Array.isArray(value)) {
    return value
      .map((item) => normalizePreviewText(item))
      .filter((text) => typeof text === 'string' && text.trim().length > 0)
      .join(', ')
  }

  if (typeof value === 'object') {
    // 1. Direct proposed description or value
    if (value.proposed_description) {
      return normalizePreviewText(value.proposed_description)
    }

    if (value.proposed_value !== undefined && value.proposed_value !== null) {
      return normalizePreviewText(value.proposed_value)
    }

    // 2. Container updates
    if (value.proposed_updates && typeof value.proposed_updates === 'object') {
      return normalizePreviewText(value.proposed_updates)
    }

    // 3. SEO container or combined title + description object
    if (value.seo && typeof value.seo === 'object') {
      const seoTitle = value.seo.title || value.seo.seo_title
      const seoDesc = value.seo.description || value.seo.seo_description
      const parts = []
      if (seoTitle) parts.push(`Title: ${normalizePreviewText(seoTitle)}`)
      if (seoDesc) parts.push(`Description: ${normalizePreviewText(seoDesc)}`)
      if (parts.length > 0) return parts.join(' | ')
      return normalizePreviewText(value.seo)
    }
    if (value.seo_title || value.seo_description) {
      const parts = []
      if (value.seo_title) parts.push(`Title: ${normalizePreviewText(value.seo_title)}`)
      if (value.seo_description) parts.push(`Description: ${normalizePreviewText(value.seo_description)}`)
      return parts.join(' | ')
    }
    if (value.title && (value.description || value.descriptionHtml)) {
      const desc = value.description || value.descriptionHtml
      return `Title: ${normalizePreviewText(value.title)} | Description: ${normalizePreviewText(desc)}`
    }

    // Description
    if (value.descriptionHtml) {
      return normalizePreviewText(value.descriptionHtml)
    }
    if (value.description && typeof value.description === 'string') {
      return value.description
    }

    // Tags
    if (value.tags) {
      const tagStr = normalizePreviewText(value.tags)
      return tagStr ? `Tags: ${tagStr}` : ''
    }

    // Media / Image
    if (value.media && typeof value.media === 'object') {
      const alt = value.media.altText || value.media.alt_text
      const url = value.media.url || value.media.image_url
      if (alt && url) return `Image: ${alt} (${url})`
      if (alt) return `Image Alt: ${alt}`
      if (url) return `Image: ${url}`
      return normalizePreviewText(value.media)
    }
    if (value.image_url || value.imageUrl) {
      const url = value.image_url || value.imageUrl
      const alt = value.altText || value.alt_text
      return alt ? `Image: ${alt} (${url})` : `Image: ${url}`
    }
    if (value.prompt) {
      return `Prompt: ${normalizePreviewText(value.prompt)}`
    }

    // Title / productType
    if (value.title && typeof value.title === 'string') {
      return value.title
    }
    if (value.productType && typeof value.productType === 'string') {
      return `Type: ${value.productType}`
    }

    // Common text keys
    for (const key of ['text', 'value', 'content', 'message', 'summary', 'name', 'label']) {
      if (value[key] !== undefined && value[key] !== null) {
        const extracted = normalizePreviewText(value[key])
        if (extracted) return extracted
      }
    }

    // Generic key-value extraction for remaining object (ignoring internal IDs and metadata)
    const ignoredKeys = new Set([
      '_id',
      'id',
      'store',
      'product_id',
      'task_id',
      'proposal_id',
      'application_id',
      'created_at',
      'updated_at',
      'applied_at',
      'verified_at',
      'lifecycle_status',
      'approval_status',
      'status',
      'proposal_version',
    ])

    const entries = Object.entries(value).filter(
      ([k, v]) => !ignoredKeys.has(k) && v !== undefined && v !== null
    )
    if (entries.length > 0) {
      const parts = entries
        .map(([k, v]) => {
          const valStr = normalizePreviewText(v)
          return valStr ? `${k}: ${valStr}` : ''
        })
        .filter(Boolean)
      if (parts.length > 0) return parts.join('; ')
    }

    // Safe fallback: serialize to JSON without ever throwing or returning '[object Object]'
    try {
      const json = JSON.stringify(value)
      return json === '{}' ? '' : json
    } catch {
      return ''
    }
  }

  return ''
}

/**
 * Extracts the most relevant preview text from a proposal structure.
 *
 * @param {any} proposal
 * @returns {string}
 */
export function extractProposalPreview(proposal) {
  if (!proposal || typeof proposal !== 'object') {
    return normalizePreviewText(proposal)
  }

  // Priority 1: Direct proposed description or value
  if (proposal.proposed_description) {
    return normalizePreviewText(proposal.proposed_description)
  }
  if (proposal.proposed_value !== undefined && proposal.proposed_value !== null) {
    return normalizePreviewText(proposal.proposed_value)
  }

  // Priority 2: proposed_updates dict
  if (proposal.proposed_updates && typeof proposal.proposed_updates === 'object') {
    const updates = proposal.proposed_updates
    if (updates.descriptionHtml) return normalizePreviewText(updates.descriptionHtml)
    if (updates.seo) return normalizePreviewText(updates.seo)
    if (updates.seo_title || updates.seo_description) return normalizePreviewText(updates)
    if (updates.tags) return normalizePreviewText(updates.tags)
    if (updates.title) return normalizePreviewText(updates.title)
    if (updates.media) return normalizePreviewText(updates.media)
    if (updates.productType) return normalizePreviewText(updates.productType)

    const values = Object.values(updates)
    if (values.length > 0) {
      const firstVal = normalizePreviewText(values[0])
      if (firstVal) return firstVal
    }
  }

  // Priority 3: Image proposals
  if (proposal.prompt) {
    return `Prompt: ${proposal.prompt}`
  }
  if (proposal.image_url) {
    return `Image: ${proposal.image_url}`
  }

  // Priority 4: Summary / reason / message
  if (proposal.summary) return normalizePreviewText(proposal.summary)
  if (proposal.reason) return normalizePreviewText(proposal.reason)
  if (proposal.message) return normalizePreviewText(proposal.message)

  // Priority 5: Category proposal (only when no preview exists above)
  if (proposal.category_proposal && typeof proposal.category_proposal === 'object') {
    const catVal =
      proposal.category_proposal.proposed?.fullName ||
      proposal.category_proposal.proposed?.name ||
      proposal.category_proposal.proposed
    const catText = normalizePreviewText(catVal)
    if (catText) return `Category: ${catText}`
  }

  return normalizePreviewText(proposal)
}

/**
 * Strips HTML tags, collapses whitespace, and truncates safely.
 * Guaranteed to only call string operations on verified strings.
 *
 * @param {any} rawVal
 * @param {number} [maxLength=100]
 * @returns {string}
 */
export function formatPreviewSnippet(rawVal, maxLength = 100) {
  const normalized = typeof rawVal === 'string' ? rawVal : normalizePreviewText(rawVal)
  if (!normalized || typeof normalized !== 'string') return ''

  const clean = normalized
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, ' ')
    .trim()

  if (!clean) return ''
  if (clean.length <= maxLength) return clean
  return `${clean.slice(0, maxLength)}...`
}

/**
 * Formats details for the Before/After review modal safely.
 * Returns a displayable string and never an unrendered raw object.
 *
 * @param {any} value
 * @param {string} [fallback='']
 * @returns {string}
 */
export function formatDetailText(value, fallback = '') {
  if (value === null || value === undefined) return fallback
  if (typeof value === 'string') {
    const trimmed = value.trim()
    return trimmed || fallback
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }
  if (Array.isArray(value)) {
    const str = value.map((v) => normalizePreviewText(v)).filter(Boolean).join(', ')
    return str || fallback
  }
  if (typeof value === 'object') {
    if (value.descriptionHtml && typeof value.descriptionHtml === 'string') {
      return value.descriptionHtml.trim() || fallback
    }
    const normalized = normalizePreviewText(value)
    if (normalized && normalized.trim()) {
      return normalized.trim()
    }
    try {
      const json = JSON.stringify(value, null, 2)
      return json !== '{}' ? json : fallback
    } catch {
      return fallback
    }
  }
  return fallback
}

/**
 * Safely extracts image URL from a proposal object.
 *
 * @param {any} proposal
 * @returns {string}
 */
export function resolveImageUrl(proposal) {
  if (!proposal || typeof proposal !== 'object') return ''
  const candidate =
    proposal.product_image_url ||
    proposal.image_url ||
    proposal.thumbnail_url ||
    proposal.featured_image ||
    proposal.featuredImage ||
    proposal.current_values?.media?.url ||
    proposal.proposed_updates?.media?.url ||
    proposal.generated_image?.shopify_image_url ||
    proposal.generated_image?.image_url ||
    ''

  if (typeof candidate === 'string') {
    return candidate.trim()
  }
  if (candidate && typeof candidate === 'object') {
    if (typeof candidate.url === 'string') return candidate.url.trim()
    if (typeof candidate.src === 'string') return candidate.src.trim()
  }
  return ''
}
