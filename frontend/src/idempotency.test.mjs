import assert from 'node:assert/strict'
import test from 'node:test'
import { createIdempotencyStore } from './idempotency.js'

test('reuses same key on retry for identical AWB, action, and payload', () => {
  const store = createIdempotencyStore()
  const k1 = store.getOrCreateKey('AWB1', 'reattempt', { date: '2026-12-28', slot: 'morning' })
  const k2 = store.getOrCreateKey('AWB1', 'reattempt', { slot: 'morning', date: '2026-12-28' })
  assert.equal(k1, k2)
  assert.equal(store.getPendingKey(), k1)
})

test('generates new key when AWB, action, or payload changes', () => {
  const store = createIdempotencyStore()
  const k1 = store.getOrCreateKey('AWB1', 'reattempt', { date: '2026-12-28', slot: 'morning' })
  const kDiffSlot = store.getOrCreateKey('AWB1', 'reattempt', { date: '2026-12-28', slot: 'evening' })
  assert.notEqual(k1, kDiffSlot)

  const kDiffAction = store.getOrCreateKey('AWB1', 'prepaid', {})
  assert.notEqual(kDiffSlot, kDiffAction)

  const kDiffAwb = store.getOrCreateKey('AWB2', 'prepaid', {})
  assert.notEqual(kDiffAction, kDiffAwb)
})

test('clears pending key after confirmed success', () => {
  const store = createIdempotencyStore()
  const k1 = store.getOrCreateKey('AWB1', 'rto', { reason: 'Refused' })
  store.clearOnSuccess()
  assert.equal(store.getPendingKey(), null)
  const k2 = store.getOrCreateKey('AWB1', 'rto', { reason: 'Refused' })
  assert.notEqual(k1, k2)
})
