import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchBrandPolicies } from './brandSettings.js'

test('fetchBrandPolicies returns normalized populated brand policies', async () => {
  const mockFetch = async (url) => {
    assert.equal(url, '/api/ops/brands')
    return {
      ok: true,
      status: 200,
      json: async () => ({
        brands: [
          {
            brand_id: 'no_prepaid_brand',
            display_name: 'COD-Only Direct',
            supported_languages: ['en', 'hi', 'hinglish'],
            tone: 'concise',
            allowed_actions: ['address_update', 'opt_out', 'reattempt', 'rto'],
            disabled_actions: ['prepaid'],
          },
        ],
      }),
    }
  }

  const brands = await fetchBrandPolicies(mockFetch)
  assert.equal(brands.length, 1)
  assert.equal(brands[0].brand_id, 'no_prepaid_brand')
  assert.equal(brands[0].display_name, 'COD-Only Direct')
  assert.deepEqual(brands[0].disabled_actions, ['prepaid'])
  assert.equal(brands[0].tone, 'concise')
})

test('fetchBrandPolicies handles empty brands array', async () => {
  const mockFetch = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ brands: [] }),
  })

  const brands = await fetchBrandPolicies(mockFetch)
  assert.deepEqual(brands, [])
})

test('fetchBrandPolicies throws descriptive error on API failure', async () => {
  const mockFetch = async () => ({
    ok: false,
    status: 500,
    json: async () => ({ detail: 'Backend error' }),
  })

  await assert.rejects(() => fetchBrandPolicies(mockFetch), /Backend error/)
})
