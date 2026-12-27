import crypto from 'node:crypto'
import dns from 'node:dns'

const SESSION_COOKIE_NAME = 'dellivery_ops_session'

function parseCookies(cookieHeader) {
  const cookies = {}
  if (!cookieHeader || typeof cookieHeader !== 'string') return cookies
  for (const part of cookieHeader.split(';')) {
    const idx = part.indexOf('=')
    if (idx === -1) continue
    const key = part.slice(0, idx).trim()
    const val = part.slice(idx + 1).trim()
    if (key) cookies[key] = decodeURIComponent(val)
  }
  return cookies
}

function verifyOperatorCookie(req, secret) {
  if (!secret || secret.length < 16) return false
  const cookies = parseCookies(req.headers?.cookie || '')
  const token = cookies[SESSION_COOKIE_NAME]
  if (!token || !token.includes('.')) return false

  const parts = token.split('.')
  if (parts.length !== 2) return false
  const [payloadB64, sigB64] = parts

  const expectedSig = crypto
    .createHmac('sha256', Buffer.from(secret, 'utf8'))
    .update(payloadB64, 'ascii')
    .digest()

  let providedSig
  try {
    providedSig = Buffer.from(sigB64, 'base64url')
  } catch {
    return false
  }

  if (expectedSig.length !== providedSig.length) return false
  if (!crypto.timingSafeEqual(expectedSig, providedSig)) return false

  try {
    const payload = JSON.parse(Buffer.from(payloadB64, 'base64url').toString('utf8'))
    const now = Math.floor(Date.now() / 1000)
    if (typeof payload.exp !== 'number' || payload.exp <= now) return false
    if (!payload.jti) return false
    return true
  } catch {
    return false
  }
}

function categorizeError(err) {
  const code = err?.code || err?.cause?.code
  if (code) return String(code).toLowerCase()
  const name = err?.name
  return name ? String(name) : 'unknown_error'
}

export function createNodeDiagHandler({
  lookupFn = dns.promises.lookup,
  fetchFn = globalThis.fetch,
  env = process.env,
} = {}) {
  return async function handler(req, res) {
    if (env.VERCEL_ENV === 'production') {
      res.status(404).json({ detail: 'Not Found' })
      return
    }

    if (req.method !== 'GET') {
      res.status(405).json({ detail: 'Method Not Allowed' })
      return
    }

    if (!verifyOperatorCookie(req, env.OPS_SESSION_SECRET || '')) {
      res.status(401).json({ detail: 'Operator authentication required' })
      return
    }

    const rawUrl = (env.TURSO_DATABASE_URL || '').trim().replace(/\/+$/, '')
    const token = (env.TURSO_AUTH_TOKEN || '').trim()

    if (!rawUrl) {
      res.status(200).json({
        runtime: 'nodejs',
        configured: false,
        dns_ok: false,
        dns_error_category: 'missing_turso_url',
        https_ok: false,
        https_status: null,
        select_ok: false,
        sql_error_category: null,
      })
      return
    }

    const httpUrl = rawUrl.startsWith('libsql://')
      ? 'https://' + rawUrl.slice('libsql://'.length)
      : rawUrl

    let hostname = null
    let schemeOk = false
    try {
      const parsed = new URL(httpUrl)
      hostname = parsed.hostname
      schemeOk = parsed.protocol === 'https:'
    } catch {
      schemeOk = false
    }

    let dnsOk = false
    let dnsErrorCategory = null
    if (!hostname || !schemeOk) {
      dnsErrorCategory = 'invalid_url_format'
    } else {
      try {
        await lookupFn(hostname)
        dnsOk = true
      } catch (err) {
        dnsErrorCategory = categorizeError(err)
      }
    }

    let httpsOk = false
    let httpsStatus = null
    let selectOk = false
    let sqlErrorCategory = null

    if (!token) {
      sqlErrorCategory = 'missing_auth_token'
    } else if (dnsErrorCategory === 'invalid_url_format') {
      sqlErrorCategory = 'invalid_url_format'
    } else {
      try {
        const resp = await fetchFn(`${httpUrl}/v2/pipeline`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            requests: [
              { type: 'execute', stmt: { sql: 'SELECT 1' } },
              { type: 'close' },
            ],
          }),
          signal: AbortSignal.timeout(5000),
        })
        httpsStatus = resp.status
        httpsOk = resp.status >= 200 && resp.status < 300
        if (!httpsOk) {
          sqlErrorCategory = `http_${resp.status}`
        } else {
          const data = await resp.json()
          const first = Array.isArray(data?.results) ? data.results[0] : null
          if (first?.type === 'ok') {
            selectOk = true
          } else {
            sqlErrorCategory = first?.type === 'error' ? 'hrana_sql_error' : 'unexpected_hrana_response'
          }
        }
      } catch (err) {
        sqlErrorCategory = categorizeError(err)
      }
    }

    res.status(200).json({
      runtime: 'nodejs',
      configured: true,
      dns_ok: dnsOk,
      dns_error_category: dnsErrorCategory,
      https_ok: httpsOk,
      https_status: httpsStatus,
      select_ok: selectOk,
      sql_error_category: sqlErrorCategory,
    })
  }
}

export default createNodeDiagHandler()
