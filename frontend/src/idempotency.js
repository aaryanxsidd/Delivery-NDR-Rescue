// In-memory idempotency key manager for NDR write actions.
// Reuses the same key on retries for identical (awb, actionType, payload),
// generates a new key when any meaningful field changes, and clears on success.

export function buildActionSignature(awb, actionType, payload = {}) {
  const normalized = Object.keys(payload || {})
    .sort()
    .reduce((acc, key) => {
      acc[key] = payload[key]
      return acc
    }, {})
  return JSON.stringify({ awb, actionType, payload: normalized })
}

export function createIdempotencyStore() {
  let pendingSignature = null
  let pendingKey = null

  return {
    getOrCreateKey(awb, actionType, payload = {}) {
      const signature = buildActionSignature(awb, actionType, payload)
      if (pendingSignature === signature && pendingKey) {
        return pendingKey
      }
      const rand =
        typeof globalThis.crypto?.randomUUID === 'function'
          ? globalThis.crypto.randomUUID().slice(0, 12)
          : `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
      pendingSignature = signature
      pendingKey = `ops-${actionType}-${awb}-${rand}`
      return pendingKey
    },

    clearOnSuccess() {
      pendingSignature = null
      pendingKey = null
    },

    getPendingKey() {
      return pendingKey
    },
  }
}
