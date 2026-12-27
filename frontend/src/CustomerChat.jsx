import { useEffect, useRef, useState } from 'react'
import {
  Send,
  ShieldCheck,
  Truck,
  AlertCircle,
  CheckCircle2,
  Ban,
  Loader2,
  Sparkles,
} from 'lucide-react'

const DEMO_SCENARIOS = [
  { value: 'CUSTOMER_NOT_REACHABLE', label: 'Customer Not Reachable (Reattempt)' },
  { value: 'ADDRESS_ISSUE', label: 'Address Issue (Correction + Pincode)' },
  { value: 'FUTURE_DELIVERY_REQUESTED', label: 'Future Delivery Requested' },
  { value: 'COD_NOT_READY', label: 'COD Not Ready (Prepaid / Reschedule)' },
  { value: 'CUSTOMER_REFUSED', label: 'Customer Refused (Confirm / RTO)' },
]

const DEMO_LANGUAGES = [
  { value: 'en', label: 'English' },
  { value: 'hi', label: 'Hindi (हिन्दी)' },
  { value: 'hinglish', label: 'Hinglish' },
  { value: 'ta', label: 'Tamil (தமிழ்)' },
]

const DEMO_BRANDS = [
  { value: 'Wakefit', label: 'Wakefit (All Actions)' },
  { value: 'Plum', label: 'Plum (All Actions)' },
  { value: 'no_prepaid_brand', label: 'COD-Only Direct (Prepaid Disabled)' },
]

function formatTime(iso) {
  if (!iso) return ''
  const parsed = Date.parse(iso)
  if (Number.isNaN(parsed)) return ''
  return new Date(parsed).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function CustomerChat() {
  const params = new URLSearchParams(window.location.search)
  const initialToken = params.get('token') || ''

  const [token, setToken] = useState(initialToken)
  const [session, setSession] = useState(null)
  const [loading, setLoading] = useState(Boolean(initialToken))
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [inputText, setInputText] = useState('')
  const [demoEnabled, setDemoEnabled] = useState(false)
  const [publicDemoChat, setPublicDemoChat] = useState(false)
  const [stateToken, setStateToken] = useState('')
  const [demoChecked, setDemoChecked] = useState(false)

  const [demoReason, setDemoReason] = useState('CUSTOMER_NOT_REACHABLE')
  const [demoLang, setDemoLang] = useState('en')
  const [demoBrand, setDemoBrand] = useState('Wakefit')

  const bottomRef = useRef(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [session?.messages?.length])

  useEffect(() => {
    let active = true

    async function init() {
      if (initialToken) {
        try {
          const res = await fetch(
            `/api/chat/session?token=${encodeURIComponent(initialToken)}`,
          )
          if (!res.ok) {
            const body = await res.json().catch(() => ({}))
            throw new Error(body.detail || 'Invalid or expired chat link.')
          }
          const data = await res.json()
          if (active) setSession(data)
        } catch (err) {
          if (active) setError(err.message || 'Unable to load conversation.')
        } finally {
          if (active) setLoading(false)
        }
      } else {
        try {
          const res = await fetch('/api/chat/demo/status')
          let enabled = false
          if (res.ok) {
            const data = await res.json()
            enabled = Boolean(data.demo_enabled)
          }
          if (!enabled) {
            const pubRes = await fetch('/api/demo/chat/status')
            if (pubRes.ok) {
              const pubData = await pubRes.json()
              if (pubData.demo_enabled && active) {
                setPublicDemoChat(true)
                enabled = true
              }
            }
          }
          if (active) setDemoEnabled(enabled)
        } catch {
          // Ignore network errors on status check
        } finally {
          if (active) setDemoChecked(true)
        }
      }
    }

    init()
    return () => {
      active = false
    }
  }, [initialToken])

  async function handleStartDemo(e) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const endpoint = publicDemoChat ? '/api/demo/chat/start' : '/api/chat/demo/start'
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          reason_code: demoReason,
          language: demoLang,
          brand: demoBrand,
        }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || 'Demo mode is unavailable.')
      }
      const data = await res.json()
      if (publicDemoChat) {
        setStateToken(data.state_token || '')
        setToken('public-demo')
      } else {
        setToken(data.token)
      }
      setSession(data)
    } catch (err) {
      setError(err.message || 'Failed to start demo chat.')
    } finally {
      setLoading(false)
    }
  }

  async function handleSend(e) {
    e.preventDefault()
    const trimmed = inputText.trim()
    if (!trimmed || !token || sending) return
    setSending(true)
    setError('')
    try {
      const res = publicDemoChat
        ? await fetch('/api/demo/chat/message', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ state_token: stateToken, text: trimmed }),
          })
        : await fetch('/api/chat/messages', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              Authorization: `Bearer ${token}`,
            },
            body: JSON.stringify({ text: trimmed }),
          })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || 'Failed to send message.')
      }
      const data = await res.json()
      if (publicDemoChat && data.state_token) {
        setStateToken(data.state_token)
      }
      setSession(data)
      setInputText('')
    } catch (err) {
      setError(err.message || 'Unable to send message.')
    } finally {
      setSending(false)
    }
  }

  const isClosed = Boolean(session?.opted_out || session?.resolution_status === 'resolved')

  return (
    <div
      style={{
        minHeight: '100vh',
        background: '#efeae2',
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        padding: '12px',
        fontFamily: 'system-ui, -apple-system, sans-serif',
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '520px',
          height: 'min(92vh, 760px)',
          background: '#ffffff',
          borderRadius: '16px',
          boxShadow: '0 12px 32px rgba(15, 23, 42, 0.14)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {/* Header */}
        <header
          style={{
            background: '#075e54',
            color: '#ffffff',
            padding: '14px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div
              style={{
                width: '38px',
                height: '38px',
                borderRadius: '50%',
                background: '#128c7e',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <Truck size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: '15px' }}>
                {session?.brand_display_name || 'Dellivery Delivery Support'}
              </div>
              <div style={{ fontSize: '12px', opacity: 0.9 }}>
                {session
                  ? `AWB ${session.awb_masked} · ${session.language.toUpperCase()}`
                  : 'Secure Delivery Assistant'}
              </div>
            </div>
          </div>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '4px',
              fontSize: '11px',
              background: 'rgba(255,255,255,0.16)',
              padding: '4px 8px',
              borderRadius: '999px',
            }}
          >
            <ShieldCheck size={13} /> Verified
          </span>
        </header>

        {/* Body */}
        {loading ? (
          <div
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '10px',
              color: '#475569',
            }}
          >
            <Loader2 size={28} className="animate-spin" />
            <span>Loading your delivery conversation...</span>
          </div>
        ) : !session ? (
          <div
            style={{
              flex: 1,
              padding: '24px 20px',
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'center',
              gap: '16px',
            }}
          >
            {error && (
              <div
                style={{
                  background: '#fef2f2',
                  border: '1px solid #fecaca',
                  color: '#b91c1c',
                  padding: '10px 12px',
                  borderRadius: '10px',
                  fontSize: '13px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                }}
              >
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            {demoChecked && demoEnabled ? (
              <form
                onSubmit={handleStartDemo}
                style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 700, color: '#0f172a' }}>
                  <Sparkles size={18} color="#075e54" />
                  <span>
                    {publicDemoChat
                      ? 'Public Synthetic Customer Chat Demo (Ephemeral)'
                      : 'Local Synthetic Customer Chat Demo'}
                  </span>
                </div>
                <p style={{ margin: 0, fontSize: '13px', color: '#475569' }}>
                  {publicDemoChat
                    ? 'Interactive synthetic demo using the multilingual NDR agent. Ephemeral session only — messages are not saved to a database and no live TMS actions are executed.'
                    : 'Start an isolated local demo conversation using synthetic NDR data. No real TMS records are modified.'}
                </p>

                <label style={{ fontSize: '12px', fontWeight: 600, color: '#334155' }}>
                  NDR Scenario
                  <select
                    value={demoReason}
                    onChange={(e) => setDemoReason(e.target.value)}
                    style={{
                      width: '100%',
                      marginTop: '4px',
                      padding: '9px 10px',
                      borderRadius: '8px',
                      border: '1px solid #cbd5e1',
                    }}
                  >
                    {DEMO_SCENARIOS.map((s) => (
                      <option key={s.value} value={s.value}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label style={{ fontSize: '12px', fontWeight: 600, color: '#334155' }}>
                  Language
                  <select
                    value={demoLang}
                    onChange={(e) => setDemoLang(e.target.value)}
                    style={{
                      width: '100%',
                      marginTop: '4px',
                      padding: '9px 10px',
                      borderRadius: '8px',
                      border: '1px solid #cbd5e1',
                    }}
                  >
                    {DEMO_LANGUAGES.map((l) => (
                      <option key={l.value} value={l.value}>
                        {l.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label style={{ fontSize: '12px', fontWeight: 600, color: '#334155' }}>
                  Brand Policy
                  <select
                    value={demoBrand}
                    onChange={(e) => setDemoBrand(e.target.value)}
                    style={{
                      width: '100%',
                      marginTop: '4px',
                      padding: '9px 10px',
                      borderRadius: '8px',
                      border: '1px solid #cbd5e1',
                    }}
                  >
                    {DEMO_BRANDS.map((b) => (
                      <option key={b.value} value={b.value}>
                        {b.label}
                      </option>
                    ))}
                  </select>
                </label>

                <button
                  type="submit"
                  style={{
                    marginTop: '6px',
                    background: '#075e54',
                    color: '#ffffff',
                    border: 'none',
                    borderRadius: '10px',
                    padding: '11px 14px',
                    fontWeight: 600,
                    cursor: 'pointer',
                  }}
                >
                  Start Demo Conversation
                </button>
              </form>
            ) : (
              <div style={{ textAlign: 'center', color: '#475569', fontSize: '14px' }}>
                Please open the personalized delivery chat link sent to you to access your shipment conversation.
              </div>
            )}
          </div>
        ) : (
          <>
            {/* Messages */}
            <div
              style={{
                flex: 1,
                background: '#efeae2',
                padding: '14px',
                overflowY: 'auto',
                display: 'flex',
                flexDirection: 'column',
                gap: '10px',
              }}
            >
              {session.messages.map((msg) => {
                const isCustomer = msg.sender === 'customer'
                return (
                  <div
                    key={msg.id}
                    style={{
                      alignSelf: isCustomer ? 'flex-end' : 'flex-start',
                      maxWidth: '82%',
                      background: isCustomer ? '#d9fdd3' : '#ffffff',
                      color: '#111b21',
                      padding: '9px 12px',
                      borderRadius: isCustomer
                        ? '12px 2px 12px 12px'
                        : '2px 12px 12px 12px',
                      boxShadow: '0 1px 2px rgba(0,0,0,0.08)',
                      fontSize: '14px',
                      lineHeight: 1.45,
                      wordBreak: 'break-word',
                    }}
                  >
                    <div>{msg.text}</div>
                    <div
                      style={{
                        fontSize: '10px',
                        color: '#667781',
                        textAlign: 'right',
                        marginTop: '4px',
                      }}
                    >
                      {msg.sender === 'operator' ? 'Specialist · ' : ''}
                      {formatTime(msg.created_at)}
                    </div>
                  </div>
                )
              })}
              <div ref={bottomRef} />
            </div>

            {/* Status banner */}
            {error && (
              <div
                style={{
                  background: '#fef2f2',
                  color: '#b91c1c',
                  padding: '8px 12px',
                  fontSize: '12px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '6px',
                }}
              >
                <AlertCircle size={14} />
                <span>{error}</span>
              </div>
            )}

            {session.opted_out ? (
              <div
                style={{
                  background: '#fef2f2',
                  color: '#991b1b',
                  padding: '12px 16px',
                  fontSize: '13px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  borderTop: '1px solid #fecaca',
                }}
              >
                <Ban size={16} />
                <span>You have opted out (STOP). No further messages will be sent.</span>
              </div>
            ) : session.resolution_status === 'resolved' ? (
              <div
                style={{
                  background: '#f0fdf4',
                  color: '#166534',
                  padding: '12px 16px',
                  fontSize: '13px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '8px',
                  borderTop: '1px solid #bbf7d0',
                }}
              >
                <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <CheckCircle2 size={16} />
                  <span>This delivery request has been resolved.</span>
                </span>
                {demoEnabled && (
                  <button
                    type="button"
                    onClick={() => {
                      setSession(null)
                      setToken('')
                      setStateToken('')
                      setError('')
                    }}
                    style={{
                      background: '#166534',
                      color: '#fff',
                      border: 'none',
                      borderRadius: '6px',
                      padding: '5px 10px',
                      fontSize: '12px',
                      cursor: 'pointer',
                    }}
                  >
                    New Demo
                  </button>
                )}
              </div>
            ) : (
              <form
                onSubmit={handleSend}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '10px 12px',
                  background: '#f0f2f5',
                  borderTop: '1px solid #e2e8f0',
                }}
              >
                <input
                  type="text"
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  placeholder="Type your reply (or STOP to opt out)..."
                  disabled={sending || isClosed}
                  style={{
                    flex: 1,
                    padding: '10px 14px',
                    borderRadius: '20px',
                    border: '1px solid #cbd5e1',
                    outline: 'none',
                    fontSize: '14px',
                    background: '#ffffff',
                  }}
                />
                <button
                  type="submit"
                  disabled={sending || !inputText.trim() || isClosed}
                  aria-label="Send message"
                  style={{
                    width: '40px',
                    height: '40px',
                    borderRadius: '50%',
                    border: 'none',
                    background: sending || !inputText.trim() ? '#94a3b8' : '#075e54',
                    color: '#ffffff',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    cursor: sending || !inputText.trim() ? 'not-allowed' : 'pointer',
                  }}
                >
                  {sending ? <Loader2 size={18} /> : <Send size={18} />}
                </button>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  )
}
