import test from 'node:test'
import assert from 'node:assert/strict'
import {
  isOptionA,
  isOptionB,
  resolveImageUrl,
  getImageProposalState,
} from './imageProposalService.js'

test('isOptionA identifies prompt-only proposals correctly', () => {
  const promptProposal1 = {
    improvement_type: 'image',
    image_action: 'generate_prompt',
    is_read_only: true,
    status: 'prompt_generated',
    prompt: 'A professional photo of a silk scarf on marble',
    negative_prompt: 'blurry, low quality',
    proposed_updates: {},
  }
  assert.equal(isOptionA(promptProposal1), true)
  assert.equal(isOptionB(promptProposal1), false)

  const promptProposal2 = {
    is_read_only: true,
    proposed_updates: {},
  }
  assert.equal(isOptionA(promptProposal2), true)
  assert.equal(isOptionB(promptProposal2), false)
})

test('isOptionB identifies actual image generation proposals correctly', () => {
  const imageProposal = {
    improvement_type: 'image',
    image_action: 'generate_image',
    is_read_only: false,
    status: 'pending',
    approval_status: 'pending',
    preview_url: '/static/generated_images/store.myshopify.com/123/gen.webp',
    proposed_updates: {
      media: {
        url: '/static/generated_images/store.myshopify.com/123/gen.webp',
        filename: 'gen.webp',
        altText: 'Silk scarf',
      },
    },
    generated_image: {
      illustrative_note: 'AI-generated illustrative candidate. Verify product accuracy before publishing.',
      width: 512,
      height: 512,
      seed: 42,
    },
  }
  assert.equal(isOptionB(imageProposal), true)
  assert.equal(isOptionA(imageProposal), false)
})

test('resolveImageUrl preserves absolute URLs and formats relative paths', () => {
  assert.equal(resolveImageUrl(''), '')
  assert.equal(resolveImageUrl(null), '')

  const cdnUrl = 'https://cdn.shopify.com/s/files/1/0001/products/sample.png'
  assert.equal(resolveImageUrl(cdnUrl), cdnUrl)

  const httpUrl = 'http://example.com/photo.jpg'
  assert.equal(resolveImageUrl(httpUrl), httpUrl)

  const dataUrl = 'data:image/webp;base64,UklGR...'
  assert.equal(resolveImageUrl(dataUrl), dataUrl)

  const relativeUrl = '/static/generated_images/store.myshopify.com/123/gen.webp'
  const resolved = resolveImageUrl(relativeUrl)
  assert.ok(resolved.endsWith(relativeUrl))
})

test('Option A proposals remain strictly read-only with empty proposed updates', () => {
  const optionA = {
    product_id: 'gid://shopify/Product/123',
    improvement_type: 'image',
    image_action: 'generate_prompt',
    is_read_only: true,
    proposed_updates: {},
  }
  assert.equal(Object.keys(optionA.proposed_updates).length, 0)
  assert.equal(optionA.is_read_only, true)
  assert.equal(isOptionA(optionA), true)
})

test('Option B proposals require explicit merchant approval and supply illustrative warning', () => {
  const optionB = {
    product_id: 'gid://shopify/Product/123',
    improvement_type: 'image',
    image_action: 'generate_image',
    status: 'pending',
    approval_status: 'pending',
    is_read_only: false,
    preview_url: '/static/generated_images/store.myshopify.com/123/candidate.webp',
    proposed_updates: {
      media: {
        url: '/static/generated_images/store.myshopify.com/123/candidate.webp',
      },
    },
    generated_image: {
      illustrative_note: 'AI-generated illustrative candidate. Verify product accuracy before publishing.',
    },
  }
  assert.equal(optionB.status, 'pending')
  assert.equal(optionB.is_read_only, false)
  assert.ok(optionB.generated_image.illustrative_note.includes('illustrative candidate'))
  assert.equal(isOptionB(optionB), true)

  const state = getImageProposalState(optionB)
  assert.equal(state.isPending, true)
  assert.equal(state.isVerified, false)
  assert.equal(state.isDeclined, false)

  const verifiedState = getImageProposalState({ status: 'verified', verified: true })
  assert.equal(verifiedState.isVerified, true)
  assert.equal(verifiedState.isPending, false)

  const declinedState = getImageProposalState({ status: 'declined' })
  assert.equal(declinedState.isDeclined, true)
  assert.equal(declinedState.isPending, false)
})
