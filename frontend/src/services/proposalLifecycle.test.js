import assert from 'node:assert/strict'
import test from 'node:test'

import {
  getProposalAction,
  getProposalLifecycleStatus,
} from './proposalLifecycle.js'

test('pending proposal offers approval and never verification', () => {
  const proposal = {
    proposal_id: 'new-proposal',
    lifecycle_status: 'pending',
    approval_status: 'pending',
  }

  assert.equal(getProposalAction(proposal), 'approve_or_reject')
})

test('verification is limited to the exact uncertain proposal state', () => {
  assert.equal(
    getProposalAction({ lifecycle_status: 'verification_required' }),
    'verify',
  )
  assert.equal(
    getProposalAction({ lifecycle_status: 'verification_failed' }),
    'none',
  )
  assert.equal(
    getProposalAction({ lifecycle_status: 'rejected' }),
    'none',
  )
})

test('legacy verified status is treated as verified only with a matched read-back', () => {
  assert.equal(
    getProposalLifecycleStatus({
      approval_status: 'approved',
      verification_result: 'matched',
    }),
    'verified',
  )
})
