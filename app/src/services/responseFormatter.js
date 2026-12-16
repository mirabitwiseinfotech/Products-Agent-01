
function humanize(value = '') {
  return String(value)
    .replaceAll('_', ' ')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}


function stripHtml(value = '') {
  return String(value)
    .replace(/<\/?[a-z][^>]*>/gi, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/\s+/g, ' ')
    .trim()
}


function readableValue(value) {

  if (
    value === null ||
    value === undefined ||
    value === ''
  ) {
    return 'Not provided'
  }

  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No'
  }

  if (Array.isArray(value)) {

    if (!value.length) return 'None'

    return value.map(readableValue).join(', ')
  }

  if (typeof value === 'object') {

    const entries = Object.entries(value)

    if (!entries.length) return 'None'

    return entries
      .map(
        ([key, item]) =>
          `${humanize(key)}: ${readableValue(item)}`
      )
      .join('\n')
  }

  return String(value)
}


function formatList(items) {

  if (!Array.isArray(items) || items.length === 0) {
    return 'None provided.'
  }

  return items
    .map((item) => {

      if (typeof item === 'string') {
        return `• ${item}`
      }

      if (item && typeof item === 'object') {

        const label =
          item.field ||
          item.title ||
          item.name ||
          item.question ||
          item.fact ||
          item.claim ||
          item.text ||
          'Item'

        const description =
          item.issue ||
          item.description ||
          item.reason ||
          item.source ||
          item.suggestion ||
          item.value ||
          item.statement ||
          ''

        return (
          `• ${humanize(label)}` +
          (description
            ? `: ${readableValue(description)}`
            : '')
        )
      }

      return `• ${String(item)}`
    })
    .join('\n')
}


function formatSuggestions(suggestions = {}) {

  if (!suggestions || typeof suggestions !== 'object') {
    return ''
  }

  const fields = [
    ['title_suggestion', 'Suggested product title'],
    ['description_suggestion', 'Suggested product description'],
    ['product_type_suggestion', 'Suggested product type'],
    ['category_suggestion', 'Suggested product category'],
    ['tags_suggestion', 'Suggested product tags'],
    ['seo_title_suggestion', 'Suggested SEO title'],
    ['seo_description_suggestion', 'Suggested SEO description'],
    ['image_alt_suggestions', 'Image alt-text suggestions'],
  ]

  const sections = []

  for (const [key, heading] of fields) {

    const value = suggestions[key]

    if (
      value === undefined ||
      value === null ||
      value === ''
    ) {
      continue
    }

    sections.push(
      `${heading}\n${readableValue(value)}`
    )
  }

  if (suggestions.missing_information?.length) {

    sections.push(
      `Information to confirm with you\n${formatList(
        suggestions.missing_information
      )}`
    )
  }

  if (suggestions.explanations?.length) {

    sections.push(
      `Why these changes are suggested\n${formatList(
        suggestions.explanations
      )}`
    )
  }

  return sections.join('\n\n')
}


function formatProduct(product = {}) {

  const sections = []

  const title =
    product.product_title ||
    product.title

  if (title) {
    sections.push(`Product: ${title}`)
  }

  const productId = product.product_id || product.id
  if (productId) {
    sections.push(`Shopify product ID: ${productId}`)
  }

  const audit =
    product.audit ||
    (product.is_ready !== undefined ? product : null)

  if (audit) {

    sections.push(
      [
        'Readiness assessment',

        `Readiness: ${
          audit.is_ready
            ? 'Ready'
            : 'Needs improvement'
        }`,

        audit.readiness_score !== undefined
          ? `Readiness score: ${audit.readiness_score}%`
          : '',

        `Issues found: ${
          audit.issue_count ??
          audit.issues?.length ??
          0
        }`,

        audit.issues?.length
          ? `Issues:\n${formatList(audit.issues)}`
          : '',
      ]
        .filter(Boolean)
        .join('\n')
    )
  }

  if (product.suggestions) {

    const suggestions = formatSuggestions(
      product.suggestions
    )

    if (suggestions) {

      sections.push(
        `Recommended improvements\n${suggestions}`
      )
    }
  }

  return sections.join('\n\n')
}

function formatProductDetails(product = {}) {

  const lines = []
  const productGid = product.product_gid || product.id

  if (product.title) {
    lines.push(`Product: ${product.title}`)
  }

  if (product.numeric_product_id) {
    lines.push(`Numeric product ID: ${product.numeric_product_id}`)
  }

  if (productGid) {
    lines.push(`Shopify GID: ${productGid}`)
  }

  if (product.status) {
    lines.push(`Status: ${product.status}`)
  }

  if (product.productType) {
    lines.push(`Product type: ${product.productType}`)
  }

  if (product.vendor) {
    lines.push(`Vendor: ${product.vendor}`)
  }

  if (product.category?.fullName) {
    lines.push(`Category: ${product.category.fullName}`)
  }

  if (product.tags) {
    lines.push(`Tags: ${readableValue(product.tags)}`)
  }

  const description = stripHtml(product.descriptionHtml || '')
  lines.push(`Description: ${description || 'Not provided'}`)

  const seo = product.seo || {}
  lines.push(`SEO title: ${seo.title || 'Not provided'}`)
  lines.push(`SEO description: ${seo.description || 'Not provided'}`)

  const images = product.images?.nodes || []
  const featuredImage = product.featuredImage
  const imageLines = images.map((image) =>
    `• ${image.url || 'Image URL unavailable'} — alt text: ${
      image.altText || 'Not provided'
    }`
  )
  if (!imageLines.length && featuredImage) {
    imageLines.push(
      `• ${featuredImage.url || 'Image URL unavailable'} — alt text: ${
        featuredImage.altText || 'Not provided'
      }`
    )
  }
  lines.push(
    `Images:\n${imageLines.length ? imageLines.join('\n') : 'None provided.'}`
  )

  const variants = product.variants?.nodes || []
  const variantLines = variants.map((variant) => {
    const weight =
      variant.inventoryItem?.measurement?.weight
    const details = [
      `Title: ${variant.title || 'Default Title'}`,
      `ID: ${variant.id || 'Not provided'}`,
      `SKU: ${variant.sku || 'Not provided'}`,
      `Barcode: ${variant.barcode || 'Not provided'}`,
      `Price: ${variant.price ?? 'Not provided'}`,
      `Compare-at price: ${variant.compareAtPrice ?? 'Not provided'}`,
      `Inventory quantity: ${variant.inventoryQuantity ?? 'Not provided'}`,
      `Inventory tracked: ${
        variant.inventoryItem?.tracked === true
          ? 'Yes'
          : variant.inventoryItem?.tracked === false
            ? 'No'
            : 'Not provided'
      }`,
      `Shipping required: ${
        variant.inventoryItem?.requiresShipping === true
          ? 'Yes'
          : variant.inventoryItem?.requiresShipping === false
            ? 'No'
            : 'Not provided'
      }`,
      `Weight: ${
        weight?.value !== undefined
          ? `${weight.value} ${weight.unit || ''}`.trim()
          : 'Not provided'
      }`,
    ]
    return `• ${details.join(' · ')}`
  })
  lines.push(
    `Variants:\n${variantLines.length ? variantLines.join('\n') : 'None provided.'}`
  )

  return `Live Shopify product details\n${lines.join('\n')}`
}


function formatProposal(proposal, index) {

  const currentValues =
    proposal.current_values || {}

  const proposedUpdates =
    proposal.proposed_updates || {}

  const research =
    proposal.research || {}

  const evidence =
    proposal.evidence || {}

  const sources = Array.isArray(research.sources)
    ? research.sources
    : []

  const sourceLines = sources.map((source) => {

    const title =
      source.title ||
      source.name ||
      'Research source'

    const url =
      source.url ||
      source.link ||
      'URL unavailable'

    return `• ${title}: ${url}`
  })

  const normalizeFields = (values) =>
    Object.entries(values).flatMap(([field, value]) => {
      if (field === 'seo' && value && typeof value === 'object') {
        return Object.entries(value).map(([seoField, seoValue]) => [
          `seo_${seoField}`,
          seoValue,
        ])
      }
      return [[field, value]]
    })

  const currentFieldValues = Object.fromEntries(
    normalizeFields(currentValues)
  )
  const proposedFieldValues = Object.fromEntries(
    normalizeFields(proposedUpdates)
  )
  const currentValueLines = Object.entries(currentFieldValues).map(
    ([field, value]) => {
      const readable = field.toLowerCase().includes('description')
        ? stripHtml(value || '') || 'Not provided'
        : readableValue(value)
      return `• ${humanize(field)}: ${readable}`
    }
  )
  const proposedValueLines = Object.entries(proposedFieldValues).map(
    ([field, value]) => {
      const currentValue = currentFieldValues[field]
      const readableCurrent = field.toLowerCase().includes('description')
        ? stripHtml(currentValue || '') || 'Not provided'
        : readableValue(currentValue)
      const readableProposed = field.toLowerCase().includes('description')
        ? stripHtml(value || '') || 'Not provided'
        : readableValue(value)
      return [
        `• ${humanize(field)}`,
        `  Current: ${readableCurrent}`,
        `  Proposed: ${readableProposed}`,
      ].join('\n')
    }
  )
  const explanations = proposal.explanations || []
  const fieldReasons = proposal.field_reasons || {}
  const missingInformation = proposal.missing_information?.length
    ? proposal.missing_information
    : evidence.missing_information

  return [
    `${index + 1}. ${
      proposal.product_title || 'Product proposal'
    }`,

    proposal.audit
      ? `Readiness before proposal: ${
        proposal.audit.is_ready ? 'Ready' : 'Needs attention'
      } (${proposal.audit.readiness_score ?? 'not available'}%)\n${
        proposal.audit.issues?.length
          ? `Current issues:\n${formatList(proposal.audit.issues)}`
          : 'No readiness issues were reported.'
      }`
      : '',

    `Current values:\n${
      currentValueLines.length
        ? currentValueLines.join('\n')
        : 'No current values were provided.'
    }`,

    `Proposed values:\n${
      proposedValueLines.length
        ? proposedValueLines.join('\n\n')
        : 'No proposed field changes were provided.'
    }`,

    `Reasons:\n${formatList(explanations)}`,

    Object.keys(fieldReasons).length
      ? `Reasons by field:\n${formatList(
        Object.entries(fieldReasons).map(([field, reason]) => ({
          field,
          reason,
        }))
      )}`
      : '',

    `Evidence validation: ${humanize(evidence.validation_status || proposal.evidence_status || 'not available')}`,

    `Verified facts:\n${formatList(
      (evidence.verified_facts || []).map((fact) => {
        if (!fact || typeof fact !== 'object') return fact
        const urls = Array.isArray(fact.source_urls)
          ? fact.source_urls.filter(Boolean)
          : []
        return {
          ...fact,
          reason: [
            fact.reason,
            urls.length ? `Sources: ${urls.join(', ')}` : '',
          ].filter(Boolean).join(' — '),
        }
      })
    )}`,

    evidence.uncertain_facts?.length
      ? `Unsupported or uncertain claims:\n${formatList(evidence.uncertain_facts)}`
      : '',

    evidence.conflicts?.length
      ? `Conflicting information:\n${formatList(evidence.conflicts)}`
      : '',

    `Research sources:\n${
      sourceLines.length
        ? sourceLines.join('\n')
        : 'No verified research sources were returned.'
    }`,

    missingInformation?.length
      ? `Information needing your confirmation:\n${formatList(
          missingInformation
        )}`
      : '',
  ]
    .filter(Boolean)
    .join('\n')
}


export function formatAgentResponse(data) {

  if (typeof data === 'string') {
    return data
  }

  if (!data || typeof data !== 'object') {

    return (
      'I could not read the agent response. Please try again.'
    )
  }

  const result =
    data.result && typeof data.result === 'object'
      ? data.result
      : {}

  const sections = []

  // Main conversational response.
  if (result.message) {

    sections.push(result.message)

  } else if (data.message) {

    sections.push(data.message)
  }

  // Product inspection.
  if (result.product) {

    const productText = formatProduct(
      result.product_details
        ? {
          audit:
            result.product.audit ||
            result.product,
        }
        : result.product
    )

    if (productText) {
      sections.push(productText)
    }
  }

  if (result.product_details) {
    sections.push(formatProductDetails(result.product_details))
  }

  // Full catalog audit.
  if (
    result.task_type === 'audit_catalog' &&
    result.audit_summary
  ) {

    const summary = result.audit_summary

    sections.push(
      [
        'Catalog audit',

        `Products inspected: ${
          summary.total_products ?? 0
        }`,

        `Products ready: ${
          summary.ready_products ?? 0
        }`,

        `Products needing attention: ${
          summary.products_with_issues ?? 0
        }`,

        `Total issues found: ${
          summary.total_issues ?? 0
        }`,
      ].join('\n')
    )
  }

  // Read-only suggestions for multiple catalog products.
  if (
    result.task_type === 'catalog_suggestions' &&
    Array.isArray(result.product_suggestions)
  ) {
    const productSections = result.product_suggestions.map((item, index) => {
      const productText = formatProduct({
        product_id: item.product_id,
        product_title: item.product_title,
        audit: item.audit,
        suggestions: item.suggestions,
      })
      return `${index + 1}. ${productText || item.product_title || 'Product'}`
    })
    if (productSections.length) {
      sections.push(`Suggestions for ${productSections.length} selected product(s):\n\n${productSections.join('\n\n')}`)
    }
  }

  // Product proposals.
  if (
    Array.isArray(result.proposals) &&
    result.proposals.length
  ) {

    sections.push(
      `Review the proposed improvements below:\n\n${
        result.proposals
          .map(formatProposal)
          .join('\n\n')
      }`
    )
  }

  // Products that failed research.
  if (
    Array.isArray(result.failures) &&
    result.failures.length
  ) {

    sections.push(
      `Products that need another review:\n${formatList(
        result.failures.map((failure) => ({
          field:
            failure.product_title ||
            failure.title ||
            (failure.product_id ? `Product #${String(failure.product_id).split('/').pop()}` : 'Product'),

          issue:
            failure.message ||
            'The proposal could not be prepared.',
        }))
      )}`
    )
  }

  // Evidence retained when research ran but no safe proposal could be prepared.
  if (result.evidence && typeof result.evidence === 'object') {
    const evidence = result.evidence
    const evidenceSections = [
      `Evidence validation: ${humanize(evidence.validation_status || 'not available')}`,
      `Verified facts:
${formatList(
        (evidence.verified_facts || []).map((fact) => {
          if (!fact || typeof fact !== 'object') return fact
          const urls = Array.isArray(fact.source_urls)
            ? fact.source_urls.filter(Boolean)
            : []
          return {
            ...fact,
            reason: [
              fact.reason,
              urls.length ? `Sources: ${urls.join(', ')}` : '',
            ].filter(Boolean).join(' — '),
          }
        })
      )}`,
      evidence.uncertain_facts?.length
        ? `Unsupported or uncertain claims:
${formatList(evidence.uncertain_facts)}`
        : '',
      evidence.missing_information?.length
        ? `Missing information:
${formatList(evidence.missing_information)}`
        : '',
      evidence.conflicts?.length
        ? `Conflicts:
${formatList(evidence.conflicts)}`
        : '',
    ].filter(Boolean)
    sections.push(`Research evidence assessment
${evidenceSections.join('\n\n')}`)
  }

  if (Array.isArray(result.missing_information) && result.missing_information.length) {
    sections.push(`Information still needed
${formatList(result.missing_information)}`)
  }

  if (result.research && Array.isArray(result.research.sources) && result.research.sources.length) {
    const researchSources = result.research.sources.map((source) => {
      const title = source.title || source.name || 'Research source'
      const url = source.url || source.link || 'URL unavailable'
      const inspected = source.fetch_status === 'inspected' ? 'page inspected' : 'not confirmed as inspected'
      return `• ${title}: ${url} (${inspected})`
    })
    sections.push(`Research sources (not all sources are verified evidence)\n${researchSources.join('\n')}`)
  }

  const readinessRefresh =
    result.readiness_refresh ||
    result.approval_result?.readiness_refresh ||
    data.readiness_refresh

  if (readinessRefresh?.status === 'completed') {
    const report = readinessRefresh.report || {}
    const summary = report
    const refreshedProductId =
      result.approval_result?.product?.id ||
      data.product?.id
    const refreshedProduct = Array.isArray(report.results)
      ? report.results.find(
        (product) => product.product_id === refreshedProductId
      )
      : null
    const readinessLines = [
      `Products inspected: ${summary.total_products ?? 0}`,
      `Products ready: ${summary.ready_products ?? 0}`,
      `Products needing attention: ${summary.products_with_issues ?? 0}`,
      `Total remaining issues: ${summary.total_issues ?? 0}`,
    ]

    if (refreshedProduct) {
      readinessLines.push(
        `Updated product status: ${refreshedProduct.is_ready ? 'Ready' : 'Needs attention'}`
      )
      if (Array.isArray(refreshedProduct.issues) && refreshedProduct.issues.length) {
        readinessLines.push(
          `Remaining product issues:\n${formatList(refreshedProduct.issues)}`
        )
      }
    }

    sections.push(`Fresh verified catalog readiness\n${readinessLines.join('\n')}`)
  } else if (readinessRefresh?.status === 'failed') {
    sections.push(
      readinessRefresh.message ||
      'The Shopify update was verified, but readiness could not be refreshed.'
    )
  }

  // API validation errors.
  if (data.detail) {

    sections.push(
      typeof data.detail === 'string'
        ? data.detail
        : 'The request could not be processed. Please try again.'
    )
  }

  if (
    !sections.length &&
    data.plan?.merchant_response
  ) {

    sections.push(data.plan.merchant_response)
  }

  // Do not automatically append task status labels or
  // repeated Shopify no-change messages.

  return (
    sections.filter(Boolean).join('\n\n') ||
    'What would you like me to check in your Shopify catalog?'
  )
}
