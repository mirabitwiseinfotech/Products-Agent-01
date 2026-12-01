import test from 'node:test'
import assert from 'node:assert/strict'
import {
  normalizePreviewText,
  extractProposalPreview,
  formatPreviewSnippet,
  formatDetailText,
  resolveImageUrl,
} from '../app/src/components/agent/proposalHelpers.js'

test('1. String preview - preserves original string and strips HTML for preview', () => {
  const input = '<p>Handcrafted ceramic mug with ergonomic handle.</p>'
  const normalized = normalizePreviewText(input)
  assert.equal(normalized, input)

  const snippet = formatPreviewSnippet(input, 50)
  assert.equal(snippet, 'Handcrafted ceramic mug with ergonomic handle.')
  assert.doesNotMatch(snippet, /<[^>]+>/)
})

test('2. Null preview - returns safe fallback without error', () => {
  assert.equal(normalizePreviewText(null), '')
  assert.equal(formatPreviewSnippet(null), '')
  assert.equal(formatDetailText(null, 'Fallback text'), 'Fallback text')
})

test('3. Undefined preview - returns safe fallback without error', () => {
  assert.equal(normalizePreviewText(undefined), '')
  assert.equal(formatPreviewSnippet(undefined), '')
  assert.equal(formatDetailText(undefined, 'Default fallback'), 'Default fallback')
})

test('4. Object preview - extracts content and never returns [object Object]', () => {
  const obj = { title: 'Running Shoes', description: 'Lightweight foam sole' }
  const normalized = normalizePreviewText(obj)
  assert.notEqual(normalized, '[object Object]')
  assert.ok(!normalized.includes('[object Object]'), 'Must never contain [object Object]')
  assert.ok(normalized.includes('Running Shoes') || normalized.includes('Lightweight foam sole'))

  const snippet = formatPreviewSnippet(obj)
  assert.ok(!snippet.includes('[object Object]'))
  assert.ok(typeof snippet === 'string')
})

test('5. Array preview - extracts meaningful text from elements', () => {
  const tags = ['eco-friendly', 'organic cotton', 'fair-trade']
  const normalized = normalizePreviewText(tags)
  assert.equal(normalized, 'eco-friendly, organic cotton, fair-trade')

  const snippet = formatPreviewSnippet(tags)
  assert.equal(snippet, 'eco-friendly, organic cotton, fair-trade')
  assert.ok(!snippet.includes('[object Object]'))
})

test('6. Nested proposal preview - safely extracts deep values', () => {
  const nestedProposal = {
    proposed_updates: {
      seo: {
        title: 'Deep Nested SEO Title',
        description: 'Deep Nested SEO Meta Description',
      },
    },
  }
  const extracted = extractProposalPreview(nestedProposal)
  assert.ok(!extracted.includes('[object Object]'))
  assert.ok(extracted.includes('Deep Nested SEO Title'))
  assert.ok(extracted.includes('Deep Nested SEO Meta Description'))

  const snippet = formatPreviewSnippet(nestedProposal)
  assert.ok(!snippet.includes('[object Object]'))
  assert.ok(snippet.includes('Deep Nested SEO Title'))
})

test('7. Multiple proposals with mixed data types', () => {
  const mixedProposals = [
    { id: '1', proposed_description: 'Valid string description' },
    { id: '2', proposed_value: null },
    { id: '3', proposed_value: undefined },
    { id: '4', proposed_updates: { price: 29.99 } },
    { id: '5', proposed_updates: { tags: ['vintage', 'leather', 'brown'] } },
    { id: '6', proposed_updates: { seo: { title: 'Mixed SEO', description: 'Mixed SEO Desc' } } },
    { id: '7', proposed_value: false },
    { id: '8', proposed_value: 0 },
    { id: '9', proposed_updates: {} },
    { id: '10', foo: 'bar', proposed_updates: { details: { nested: { deep: 'value' } } } },
  ]

  for (const p of mixedProposals) {
    const extracted = extractProposalPreview(p)
    assert.equal(typeof extracted, 'string')
    assert.ok(!extracted.includes('[object Object]'))

    const snippet = formatPreviewSnippet(extracted)
    assert.equal(typeof snippet, 'string')
    assert.ok(!snippet.includes('[object Object]'))

    const detail = formatDetailText(p.proposed_updates || p.proposed_value, 'No update')
    assert.equal(typeof detail, 'string')
    assert.ok(!detail.includes('[object Object]'))
  }
})

test('8. Description proposals - extracts and cleans rich HTML', () => {
  const descProposal = {
    product_title: 'Silk Summer Scarf',
    field: 'descriptionHtml',
    proposed_description: '<h2>Luxury Silk Scarf</h2><p>100% mulberry silk with rolled edges.</p>',
    current_description: '<p>Old scarf description.</p>',
  }

  const preview = extractProposalPreview(descProposal)
  assert.equal(preview, '<h2>Luxury Silk Scarf</h2><p>100% mulberry silk with rolled edges.</p>')

  const snippet = formatPreviewSnippet(preview)
  assert.equal(snippet, 'Luxury Silk Scarf 100% mulberry silk with rolled edges.')
  assert.ok(!snippet.includes('<h2>'))
  assert.ok(!snippet.includes('</h2>'))
  assert.ok(!snippet.includes('<p>'))
})

test('9. SEO proposals - correctly formats title and meta description', () => {
  const seoProposal = {
    product_title: 'Wireless Ergonomic Keyboard',
    field: 'seo',
    proposed_updates: {
      seo: {
        title: 'Wireless Ergonomic Keyboard | Split Mechanical Keys',
        description: 'Boost typing comfort and posture with our split ergonomic wireless keyboard. Free shipping.',
      },
    },
  }

  const preview = extractProposalPreview(seoProposal)
  assert.ok(preview.includes('Wireless Ergonomic Keyboard | Split Mechanical Keys'))
  assert.ok(preview.includes('Boost typing comfort'))
  assert.ok(!preview.includes('[object Object]'))

  const snippet = formatPreviewSnippet(preview, 80)
  assert.ok(snippet.endsWith('...'))
  assert.ok(snippet.length <= 83) // 80 + '...'
})

test('10. Image proposals - extracts image info and prompts safely', () => {
  const imgProposal = {
    product_title: 'Hydration Flask 1L',
    field: 'media',
    image_url: 'https://cdn.shopify.com/products/flask-1l.jpg',
    thumbnail_url: 'https://cdn.shopify.com/products/flask-1l-thumb.jpg',
    prompt: 'Clean studio product shot on white background',
    proposed_updates: {
      media: {
        url: 'https://cdn.shopify.com/products/flask-1l.jpg',
        altText: 'Stainless steel hydration flask 1 liter',
      },
    },
  }

  const resolvedImg = resolveImageUrl(imgProposal)
  assert.equal(resolvedImg, 'https://cdn.shopify.com/products/flask-1l.jpg')

  const preview = extractProposalPreview(imgProposal)
  assert.ok(
    preview.includes('Stainless steel hydration flask 1 liter') ||
      preview.includes('https://cdn.shopify.com/products/flask-1l.jpg')
  )
  assert.ok(!preview.includes('[object Object]'))

  // Object candidate image resolution
  const objectImgProposal = {
    featured_image: { url: 'https://cdn.shopify.com/products/featured.png' },
  }
  assert.equal(
    resolveImageUrl(objectImgProposal),
    'https://cdn.shopify.com/products/featured.png'
  )
})

test('11. Action handlers simulation - approve, reject, bulk approve logic', async () => {
  let approvedItem = null
  let rejectedItem = null
  let bulkItems = null

  const mockApprove = async (proposal) => {
    approvedItem = proposal
  }
  const mockReject = async (proposal) => {
    rejectedItem = proposal
  }
  const mockBulkApprove = async (proposals) => {
    bulkItems = proposals
  }

  const sampleProposals = [
    { _id: 'prop_1', product_title: 'Shoe A', status: 'pending' },
    { id: 'prop_2', product_title: 'Shoe B', approval_status: 'pending' },
    { proposal_id: 'prop_3', product_title: 'Shoe C', lifecycle_status: 'pending' },
    { id: 'prop_4', product_title: 'Shoe D', status: 'approved' }, // Should not be pending
  ]

  // Filter logic matching PendingProposalsPanel
  const pending = sampleProposals.filter((p) => {
    if (!p || typeof p !== 'object') return false
    const rawStatus = String(
      p.status || p.lifecycle_status || p.approval_status || 'pending'
    ).toLowerCase()
    return rawStatus === 'pending'
  })

  assert.equal(pending.length, 3)

  await mockApprove(pending[0])
  assert.equal(approvedItem._id, 'prop_1')

  await mockReject(pending[1])
  assert.equal(rejectedItem.id, 'prop_2')

  await mockBulkApprove(pending)
  assert.equal(bulkItems.length, 3)
})

test('12. Regression test - verifying fix for TypeError previewText.replace is not a function', () => {
  // Exact crash conditions:
  // 1. proposed_updates is { seo: { title: '...', description: '...' } }
  // Old code did: Object.values(proposal.proposed_updates)[0] -> returns { title: ..., description: ... } (Object!)
  // Then did: previewText.replace(/<[^>]+>/g, '') -> CRASH!
  const backendSeoProposal = {
    _id: '6743b1234567890123456789',
    product_title: 'Ergonomic Desk Chair',
    field: 'seo',
    proposed_updates: {
      seo: {
        title: 'Ergonomic Desk Chair - Lumbar Support',
        description: 'Best rated office desk chair for back pain relief.',
      },
    },
  }

  // Ensure this DOES NOT THROW and produces clean preview
  assert.doesNotThrow(() => {
    const rawPreview =
      backendSeoProposal.proposed_description ||
      backendSeoProposal.proposed_value ||
      backendSeoProposal.proposed_updates ||
      backendSeoProposal

    const previewSnippet = formatPreviewSnippet(
      extractProposalPreview(backendSeoProposal) || rawPreview,
      100
    )
    assert.equal(typeof previewSnippet, 'string')
    assert.ok(previewSnippet.length > 0)
    assert.ok(!previewSnippet.includes('[object Object]'))
  })

  // 2. tags array in proposed_updates
  const backendTagsProposal = {
    _id: '6743b123456789012345678a',
    product_title: 'Wool Blanket',
    field: 'tags',
    proposed_updates: {
      tags: ['warm', 'winter', 'wool', 'handmade'],
    },
  }

  assert.doesNotThrow(() => {
    const rawPreview =
      backendTagsProposal.proposed_description ||
      backendTagsProposal.proposed_value ||
      backendTagsProposal.proposed_updates ||
      backendTagsProposal

    const previewSnippet = formatPreviewSnippet(
      extractProposalPreview(backendTagsProposal) || rawPreview,
      100
    )
    assert.equal(typeof previewSnippet, 'string')
    assert.ok(previewSnippet.includes('warm, winter, wool, handmade'))
    assert.ok(!previewSnippet.includes('[object Object]'))
  })

  // 3. media dict in proposed_updates
  const backendMediaProposal = {
    _id: '6743b123456789012345678b',
    product_title: 'Leather Wallet',
    field: 'media',
    proposed_updates: {
      media: {
        url: 'https://cdn.shopify.com/wallet.jpg',
        altText: 'Brown leather bifold wallet',
      },
    },
  }

  assert.doesNotThrow(() => {
    const rawPreview =
      backendMediaProposal.proposed_description ||
      backendMediaProposal.proposed_value ||
      backendMediaProposal.proposed_updates ||
      backendMediaProposal

    const previewSnippet = formatPreviewSnippet(
      extractProposalPreview(backendMediaProposal) || rawPreview,
      100
    )
    assert.equal(typeof previewSnippet, 'string')
    assert.ok(previewSnippet.includes('Brown leather bifold wallet'))
    assert.ok(!previewSnippet.includes('[object Object]'))
  })
})
