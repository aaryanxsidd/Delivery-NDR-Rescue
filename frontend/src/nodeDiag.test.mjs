import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import test from 'node:test'

import { createNodeDiagHandler } from '../../api/node-db-diag.mjs'

function makeCookieHeader(secret) {
  const payload = {
    sub: 'operator',
    iat: Math.floor(Date.now() / 1000),
    exp: Math.floor(Date.now() / 1000) + 3600,
    jti: 'test-jti-123',
    csrf: 'test-csrf',
  }
  const payloadB64 = Buffer.from(JSON.stringify(payload)).toString('base64url')
  const sigB64 = crypto
    .createHmac('sha256', Buffer.from(secret, 'utf8'))
    .update(payloadB64, 'ascii')
    .digest('base64url')
  return `dellivery_ops_session=${payloadB64}.${sigB64}`
}

function makeRes() {
  return {
    statusCode: 0,
    body: null,
    status(code) {
      this.statusCode = code
      return this
    },
    json(data) {
      this.body = data
      return this
    },
  }
}

test('node-db-diag returns 404 in production and 401 without valid cookie', async () => {
  const secret = 'test-session-secret-at-least-16-chars'
  const prodHandler = createNodeDiagHandler({
    env: { VERCEL_ENV: 'production', OPS_SESSION_SECRET: secret },
  })
  const prodRes = makeRes()
  await prodHandler({ method: 'GET', headers: { cookie: makeCookieHeader(secret) } }, prodRes)
  assert.equal(prodRes.statusCode, 404)

  const previewHandler = createNodeDiagHandler({
    env: { VERCEL_ENV: 'preview', OPS_SESSION_SECRET: secret },
  })
  const unauthRes = makeRes()
  await previewHandler({ method: 'GET', headers: {} }, unauthRes)
  assert.equal(unauthRes.statusCode, 401)
})

test('node-db-diag tests DNS, HTTPS, SELECT 1 and sanitizes secrets', async () => {
  const secret = 'test-session-secret-at-least-16-chars'
  const secretUrl = 'libsql://secret-preview-db.turso.io'
  const secretToken = 'super-secret-turso-token-abc'

  const okHandler = createNodeDiagHandler({
    env: {
      VERCEL_ENV: 'preview',
      OPS_SESSION_SECRET: secret,
      TURSO_DATABASE_URL: secretUrl,
      TURSO_AUTH_TOKEN: secretToken,
    },
    lookupFn: async (hostname) => {
      assert.equal(hostname, 'secret-preview-db.turso.io')
      return { address: '1.2.3.4', family: 4 }
    },
    fetchFn: async (url, opts) => {
      assert.equal(url, 'https://secret-preview-db.turso.io/v2/pipeline')
      assert.equal(opts.headers.Authorization, `Bearer ${secretToken}`)
      return {
        status: 200,
        json: async () => ({ results: [{ type: 'ok', response: { type: 'execute' } }] }),
      }
    },
  })

  const okRes = makeRes()
  await okHandler({ method: 'GET', headers: { cookie: makeCookieHeader(secret) } }, okRes)
  assert.equal(okRes.statusCode, 200)
  assert.deepEqual(okRes.body, {
    runtime: 'nodejs',
    configured: true,
    dns_ok: true,
    dns_error_category: null,
    https_ok: true,
    https_status: 200,
    select_ok: true,
    sql_error_category: null,
  })
  const serialized = JSON.stringify(okRes.body)
  assert.equal(serialized.includes('secret-preview-db'), false)
  assert.equal(serialized.includes(secretToken), false)

  const ebusyHandler = createNodeDiagHandler({
    env: {
      VERCEL_ENV: 'preview',
      OPS_SESSION_SECRET: secret,
      TURSO_DATABASE_URL: secretUrl,
      TURSO_AUTH_TOKEN: secretToken,
    },
    lookupFn: async () => {
      const err = new Error('EBUSY')
      err.code = 'EBUSY'
      throw err
    },
    fetchFn: async () => {
      const err = new Error('connect EBUSY')
      err.code = 'EBUSY'
      throw err
    },
  })
  const ebRes = makeRes()
  await ebusyHandler({ method: 'GET', headers: { cookie: makeCookieHeader(secret) } }, ebRes)
  assert.equal(ebRes.statusCode, 200)
  assert.equal(ebRes.body.dns_ok, false)
  assert.equal(ebRes.body.dns_error_category, 'ebusy')
  assert.equal(ebRes.body.https_ok, false)
  assert.equal(ebRes.body.sql_error_category, 'ebusy')
})
