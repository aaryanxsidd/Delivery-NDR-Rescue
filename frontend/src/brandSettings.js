export function normalizeBrandPolicy(raw) {
  return {
    brand_id: String(raw?.brand_id || ''),
    display_name: String(raw?.display_name || raw?.brand_id || 'Unknown Brand'),
    supported_languages: Array.isArray(raw?.supported_languages)
      ? raw.supported_languages
      : [],
    tone: String(raw?.tone || '—'),
    allowed_actions: Array.isArray(raw?.allowed_actions) ? raw.allowed_actions : [],
    disabled_actions: Array.isArray(raw?.disabled_actions) ? raw.disabled_actions : [],
  }
}

export async function fetchBrandPolicies(fetchFn, endpoint = '/api/ops/brands') {
  const response = await fetchFn(endpoint)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(data.detail || `Unable to load brand policies (HTTP ${response.status}).`)
  }
  if (!Array.isArray(data.brands)) {
    throw new Error('Unexpected response format from /api/ops/brands.')
  }
  return data.brands.map(normalizeBrandPolicy)
}
