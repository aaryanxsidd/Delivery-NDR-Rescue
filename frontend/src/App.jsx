import { useEffect, useState } from 'react'
import {
  BrowserRouter,
  Routes,
  Route,
  NavLink,
  useLocation,
} from 'react-router-dom'

import {
  LayoutDashboard,
  PackageSearch,
  MessagesSquare,
  ChartNoAxesCombined,
  FlaskConical,
  Settings,
  Bell,
  Search,
  Menu,
  X,
  ChevronRight,
  Truck,
  ShieldCheck,
  CircleHelp,
  CheckCircle2,
  AlertCircle,
  Activity,
  Clock3,
  ArrowUpRight,
  MessageCircle,
  Bot,
  Languages,
  Database,
  Building2,
  SlidersHorizontal,
  ClipboardCheck,
  FileBarChart,
  LockKeyhole,
  Eye,
  EyeOff,
  LogOut,
} from 'lucide-react'

import {
  apiFetch,
  clearAuthState,
  setCsrfToken,
  setSessionExpiredHandler,
} from './apiClient'

import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts'

import NDRManagement from './NDRManagement'
import CustomerChat from './CustomerChat'
import { fetchBrandPolicies } from './brandSettings'

import './App.css'

const navigation = [
  { label: 'Overview', path: '/', icon: LayoutDashboard },
  { label: 'NDR Management', path: '/ndr', icon: PackageSearch },
  { label: 'Conversations', path: '/conversations', icon: MessagesSquare },
  { label: 'Analytics', path: '/analytics', icon: ChartNoAxesCombined },
  { label: 'AI Evaluation', path: '/evaluation', icon: FlaskConical },
]

const secondaryNavigation = [
  { label: 'Settings', path: '/settings', icon: Settings },
]

const pageTitles = {
  '/': 'Overview',
  '/ndr': 'NDR Management',
  '/conversations': 'Conversations',
  '/analytics': 'Analytics',
  '/evaluation': 'AI Evaluation',
  '/settings': 'Settings',
}

function Sidebar({ open, onClose, username, onLogout }) {
  return (
    <>
      {open && <div className="sidebar-overlay" onClick={onClose} />}

      <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
        <div className="brand">
          <div className="brand-mark">
            <Truck size={22} strokeWidth={2.2} />
          </div>

          <div className="brand-copy">
            <span className="brand-name">dellivery</span>
            <span className="brand-caption">NDR RESCUE PLATFORM</span>
          </div>

          <button className="mobile-close" onClick={onClose} aria-label="Close menu">
            <X size={19} />
          </button>
        </div>

        <div className="workspace-switcher">
          <div className="workspace-avatar">D</div>
          <div className="workspace-info">
            <span className="workspace-name">Operations</span>
            <span className="workspace-caption">Main workspace</span>
          </div>
          <ChevronRight size={16} className="workspace-chevron" />
        </div>

        <div className="nav-section">
          <span className="nav-heading">WORKSPACE</span>

          <nav className="nav-list">
            {navigation.map((item) => {
              const Icon = item.icon

              return (
                <NavLink
                  key={item.path}
                  to={item.path}
                  end={item.path === '/'}
                  onClick={onClose}
                  className={({ isActive }) =>
                    `nav-item ${isActive ? 'nav-item-active' : ''}`
                  }
                >
                  <Icon size={19} strokeWidth={1.9} />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </nav>
        </div>

        <div className="nav-section secondary-nav">
          <span className="nav-heading">PREFERENCES</span>

          <nav className="nav-list">
            {secondaryNavigation.map((item) => {
              const Icon = item.icon

              return (
                <NavLink
                  key={item.path}
                  to={item.path}
                  onClick={onClose}
                  className={({ isActive }) =>
                    `nav-item ${isActive ? 'nav-item-active' : ''}`
                  }
                >
                  <Icon size={19} strokeWidth={1.9} />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </nav>
        </div>

        <div className="sidebar-bottom">
          <div className="help-card">
            <CircleHelp size={19} />
            <div>
              <strong>Need assistance?</strong>
              <span>Visit the help centre</span>
            </div>
          </div>

          <div className="sidebar-user">
            <div className="user-avatar">
              {(username || 'A').charAt(0).toUpperCase()}
            </div>
            <div className="user-info">
              <strong>{username || 'Operator'}</strong>
              <span>Operations team</span>
            </div>
            <button
              type="button"
              onClick={onLogout}
              title="Log out"
              aria-label="Log out"
              style={{
                border: 'none',
                background: 'transparent',
                color: 'inherit',
                cursor: 'pointer',
                padding: '6px',
                display: 'inline-flex',
                alignItems: 'center',
              }}
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </aside>
    </>
  )
}

function Topbar({ onMenuClick }) {
  const location = useLocation()
  const title = pageTitles[location.pathname] || 'Overview'
  const [searchOpen, setSearchOpen] = useState(false)

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          className="mobile-menu"
          onClick={onMenuClick}
          aria-label="Open menu"
        >
          <Menu size={21} />
        </button>

        <div className="breadcrumb">
          <span>Workspace</span>
          <ChevronRight size={15} />
          <strong>{title}</strong>
        </div>
      </div>

      <div className="topbar-right">
        {searchOpen && (
          <input
            className="topbar-search-input"
            autoFocus
            placeholder="Search is awaiting API connection"
            aria-label="Search"
          />
        )}

        <div className="environment-label">
          <span className="environment-dot" />
          Sandbox environment
        </div>

        <button
          className={`icon-button ${searchOpen ? 'icon-button-active' : ''}`}
          aria-label="Toggle search"
          onClick={() => setSearchOpen(!searchOpen)}
        >
          <Search size={20} />
        </button>

        <button
          className="icon-button"
          aria-label="Notifications (not connected)"
          title="Notifications are not connected yet"
        >
          <Bell size={20} />
        </button>

        <div className="topbar-divider" />

        <div className="topbar-profile">
          <div className="user-avatar top-avatar">A</div>
          <ChevronRight size={15} className="profile-chevron" />
        </div>
      </div>
    </header>
  )
}

function PageHeader({ eyebrow, title, description, action }) {
  return (
    <div className="page-heading-row">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p className="page-description">{description}</p>
      </div>

      {action && <div className="page-heading-action">{action}</div>}
    </div>
  )
}

function MetricCard({ title, value, subtitle, icon: Icon, accent }) {
  return (
    <article className="metric-card">
      <div className="metric-top">
        <span className="metric-title">{title}</span>
        <div className={`metric-icon ${accent}`}>
          <Icon size={20} strokeWidth={1.9} />
        </div>
      </div>

      <div className="metric-value">{value}</div>
      <div className="metric-footer">{subtitle}</div>
    </article>
  )
}

function EmptyState({ icon: Icon = Database, title, description }) {
  return (
    <div className="page-empty-state">
      <div className="page-empty-icon">
        <Icon size={27} />
      </div>
      <h3>{title}</h3>
      <p>{description}</p>
    </div>
  )
}

// OVERVIEW — CONNECTED TO BACKEND METRICS

function Overview({ isDemoMode = false }) {
  const [metrics, setMetrics] = useState(null)
  const [analytics, setAnalytics] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()

    async function fetchMetrics() {
      try {
        setLoading(true)
        setError('')

        const prefix = isDemoMode ? '/api/demo' : '/api/ops'
        const [metricsRes, analyticsRes] = await Promise.all([
          apiFetch(`${prefix}/metrics`, { signal: controller.signal }),
          apiFetch(`${prefix}/analytics`, { signal: controller.signal }),
        ])

        if (!metricsRes.ok) {
          throw new Error(`Backend returned HTTP ${metricsRes.status}`)
        }

        const metricsData = await metricsRes.json()
        setMetrics(metricsData)

        if (analyticsRes.ok) {
          const analyticsData = await analyticsRes.json()
          setAnalytics(analyticsData)
        }
      } catch (err) {
        if (err.name !== 'AbortError') {
          setError(err.message || 'Unable to load dashboard metrics')
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    fetchMetrics()

    return () => controller.abort()
  }, [])

  const metricCards = [
    {
      title: 'Total conversations',
      value: metrics?.total_conversations ?? '—',
      subtitle: isDemoMode ? 'Synthetic demo conversations (read-only)' : 'Conversations stored in database',
      icon: MessagesSquare,
      accent: 'navy',
    },
    {
      title: 'Resolved conversations',
      value: metrics?.resolved_conversations ?? '—',
      subtitle: isDemoMode ? 'Synthetic demo outcomes' : 'Marked as resolved',
      icon: CheckCircle2,
      accent: 'green',
    },
    {
      title: 'Awaiting action',
      value: metrics?.awaiting_action ?? '—',
      subtitle: isDemoMode ? 'Synthetic pending follow-ups' : 'Waiting for an action',
      icon: AlertCircle,
      accent: 'amber',
    },
    {
      title: 'Human takeovers',
      value: metrics?.human_takeovers ?? '—',
      subtitle: isDemoMode ? 'Synthetic escalated cases' : 'Under operator control',
      icon: ShieldCheck,
      accent: 'blue',
    },
  ]

  return (
    <div className="page-content">
      <PageHeader
        eyebrow={isDemoMode ? 'PUBLIC DEMO OVERVIEW' : 'OPERATIONS OVERVIEW'}
        title={isDemoMode ? 'Public Demo Overview' : 'Good day, Administrator'}
        description={
          isDemoMode
            ? 'Synthetic non-PII delivery operations preview (not connected to live TMS or database).'
            : "Here's what's happening across your delivery operations."
        }
        action={
          <div className="date-indicator">
            <Clock3 size={16} />
            {isDemoMode ? 'Synthetic demo metrics' : 'Database metrics'}
          </div>
        }
      />

      <section className="metrics-grid">
        {metricCards.map((metric) => (
          <MetricCard
            key={metric.title}
            title={metric.title}
            value={loading ? '...' : metric.value}
            subtitle={loading ? 'Loading metrics...' : metric.subtitle}
            icon={metric.icon}
            accent={metric.accent}
          />
        ))}
      </section>

      {error && (
        <div className="info-note">
          <AlertCircle size={18} />
          <span>
            Unable to load backend metrics: {error}.
            Make sure the FastAPI server is running.
          </span>
        </div>
      )}

      <section className="dashboard-grid">
        <article className="panel performance-panel">
          <div className="panel-heading">
            <div>
              <h2>Delivery performance</h2>
              <p>
                {isDemoMode
                  ? 'Synthetic shipment outcomes for public demo preview'
                  : 'Verified shipment outcomes recorded in SQLite'}
              </p>
            </div>

            <span className="panel-status-label">
              {loading ? 'Loading' : isDemoMode ? 'Demo data' : analytics ? 'Live data' : 'Unavailable'}
            </span>
          </div>

          {analytics && Array.isArray(analytics.outcome_breakdown) ? (
            <div style={{ width: '100%', height: 240 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={analytics.outcome_breakdown}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#2563eb" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              icon={ChartNoAxesCombined}
              title="Performance analytics"
              description="No verified outcome data recorded yet."
            />
          )}

          <div className="chart-legend">
            <span>
              <i className="legend-dot navy-dot" /> Rescued: {analytics?.rescued_shipments ?? 0}
            </span>
            <span>
              <i className="legend-dot slate-dot" /> RTO: {analytics?.rto_confirmed ?? 0}
            </span>
          </div>
        </article>

        <article className="panel activity-panel">
          <div className="panel-heading">
            <div>
              <h2>Recent activity</h2>
              <p>Latest shipment &amp; conversation events</p>
            </div>

            <div className="subtle-icon-button">
              <Activity size={19} />
            </div>
          </div>

          {analytics && Array.isArray(analytics.recent_events) && analytics.recent_events.length > 0 ? (
            <div style={{ display: 'grid', gap: '10px', maxHeight: 260, overflowY: 'auto' }}>
              {analytics.recent_events.map((ev) => (
                <div
                  key={ev.id}
                  style={{
                    padding: '10px 12px',
                    borderRadius: '8px',
                    border: '1px solid #e2e8f0',
                    background: '#f8fafc',
                    fontSize: '13px',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px' }}>
                    <strong>{ev.awb}</strong>
                    <span style={{ color: '#64748b', fontSize: '12px' }}>
                      {ev.event_type}
                    </span>
                  </div>
                  <div style={{ color: '#475569', marginTop: '4px' }}>{ev.detail}</div>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={Activity}
              title="No recent events"
              description="Events will appear here as NDRs and conversations are processed."
            />
          )}
        </article>
      </section>

      <section className="panel system-panel">
        <div className="system-heading">
          <div className="system-icon">
            <ShieldCheck size={21} />
          </div>

          <div>
            <h2>System status</h2>
            <p>Application environment information</p>
          </div>
        </div>

        <div className="system-status-row">
          <div>
            <span className="status-indicator status-success" />
            Frontend
          </div>
          <strong className="status-text-success">Running</strong>
        </div>

        <div className="system-status-row">
          <div>
            <span className="status-indicator status-pending" />
            {isDemoMode ? 'Demo dataset' : 'Backend metrics'}
          </div>
          <strong>
            {loading ? 'Checking...' : error ? 'Unavailable' : isDemoMode ? 'Synthetic' : 'Connected'}
          </strong>
        </div>

        <div className="system-status-row">
          <div>
            <span className="status-indicator status-pending" />
            TMS connection
          </div>
          <strong>{isDemoMode ? 'Disabled in demo' : 'Not verified'}</strong>
        </div>
      </section>

      <footer className="page-footer">
        <span>Dellivery NDR Rescue</span>
        <span>Operations workspace</span>
      </footer>
    </div>
  )
}

// CONVERSATIONS — CONNECTED TO OPERATIONS API

function Conversations({ isDemoMode = false }) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('All conversations')
  const [conversations, setConversations] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [selectedConversation, setSelectedConversation] = useState(null)
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState('')
  const [actionError, setActionError] = useState('')
  const [actionLoading, setActionLoading] = useState(false)
  const [messageText, setMessageText] = useState('')

  // Load the inbox.
  useEffect(() => {
    const controller = new AbortController()

    async function loadConversations() {
      try {
        setLoading(true)
        setError('')

        const params = new URLSearchParams()

        if (search.trim()) {
          params.set('search', search.trim())
        }

        if (filter === 'Awaiting action') {
          params.set('status', 'awaiting_action')
        } else if (filter === 'Resolved') {
          params.set('status', 'resolved')
        }

        const query = params.toString()

        const prefix = isDemoMode ? '/api/demo' : '/api/ops'
        const response = await apiFetch(
          `${prefix}/conversations${query ? `?${query}` : ''}`,
          { signal: controller.signal }
        )

        if (!response.ok) {
          throw new Error(
            `Unable to load conversations (HTTP ${response.status})`
          )
        }

        const data = await response.json()
        let records = data.conversations || []

        // Human takeover is a boolean, not a backend status.
        if (filter === 'Human takeover') {
          records = records.filter((item) => item.human_takeover)
        }

        setConversations(records)

        setSelectedId((currentId) => {
          if (
            currentId &&
            records.some((item) => item.conversation_id === currentId)
          ) {
            return currentId
          }

          return records.length > 0
            ? records[0].conversation_id
            : null
        })
      } catch (err) {
        if (err.name !== 'AbortError') {
          setError(err.message || 'Unable to load conversations')
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    loadConversations()

    return () => controller.abort()
  }, [search, filter])

  // Load the selected conversation and its messages.
  useEffect(() => {
    if (!selectedId) {
      setSelectedConversation(null)
      setMessages([])
      return
    }

    const controller = new AbortController()

    async function loadConversationDetails() {
      try {
        setDetailLoading(true)
        setActionError('')

        const prefix = isDemoMode ? '/api/demo' : '/api/ops'
        const response = await apiFetch(
          `${prefix}/conversations/${encodeURIComponent(selectedId)}`,
          { signal: controller.signal }
        )

        if (!response.ok) {
          throw new Error(
            `Unable to load conversation (HTTP ${response.status})`
          )
        }

        const data = await response.json()

        setSelectedConversation(data.conversation)
        setMessages(data.messages || [])
      } catch (err) {
        if (err.name !== 'AbortError') {
          setActionError(
            err.message || 'Unable to load conversation details'
          )
        }
      } finally {
        if (!controller.signal.aborted) {
          setDetailLoading(false)
        }
      }
    }

    loadConversationDetails()

    return () => controller.abort()
  }, [selectedId])

  // Refresh the currently selected conversation.
  async function refreshSelectedConversation() {
    if (!selectedId) return

    const response = await apiFetch(
      `/api/ops/conversations/${encodeURIComponent(selectedId)}`
    )

    if (!response.ok) {
      throw new Error(
        'The action completed, but the conversation could not be refreshed.'
      )
    }

    const data = await response.json()

    setSelectedConversation(data.conversation)
    setMessages(data.messages || [])
  }

  // Refresh the inbox after an action.
  async function refreshConversationList() {
    const params = new URLSearchParams()

    if (search.trim()) {
      params.set('search', search.trim())
    }

    if (filter === 'Awaiting action') {
      params.set('status', 'awaiting_action')
    } else if (filter === 'Resolved') {
      params.set('status', 'resolved')
    }

    const query = params.toString()

    const response = await apiFetch(
      `/api/ops/conversations${query ? `?${query}` : ''}`
    )

    if (!response.ok) {
      throw new Error('Unable to refresh the inbox.')
    }

    const data = await response.json()
    let records = data.conversations || []

    if (filter === 'Human takeover') {
      records = records.filter((item) => item.human_takeover)
    }

    setConversations(records)
  }

  // Enable or release human takeover.
  async function handleTakeover() {
    if (!selectedId || actionLoading) return

    const endpoint = selectedConversation?.human_takeover
      ? 'release'
      : 'takeover'

    try {
      setActionLoading(true)
      setActionError('')

      const response = await apiFetch(
        `/api/ops/conversations/${encodeURIComponent(selectedId)}/${endpoint}`,
        { method: 'POST' }
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(
          data.detail || 'Unable to update human takeover'
        )
      }

      await refreshSelectedConversation()
      await refreshConversationList()
    } catch (err) {
      setActionError(err.message)
    } finally {
      setActionLoading(false)
    }
  }

  // Update conversation resolution status.
  async function handleStatusChange(event) {
    const newStatus = event.target.value

    if (!selectedId || actionLoading) return

    try {
      setActionLoading(true)
      setActionError('')

      const response = await apiFetch(
        `/api/ops/conversations/${encodeURIComponent(selectedId)}/status`,
        {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ status: newStatus }),
        }
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(
          data.detail || 'Unable to update conversation status'
        )
      }

      await refreshSelectedConversation()
      await refreshConversationList()
    } catch (err) {
      setActionError(err.message)
    } finally {
      setActionLoading(false)
    }
  }

  // Save an operator message in the database.
  async function handleSendMessage(event) {
    event.preventDefault()

    const text = messageText.trim()

    if (!text || !selectedId || actionLoading) return

    if (!selectedConversation?.human_takeover) {
      setActionError(
        'Enable human takeover before saving an operator message.'
      )
      return
    }

    try {
      setActionLoading(true)
      setActionError('')

      const response = await apiFetch(
        `/api/ops/conversations/${encodeURIComponent(selectedId)}/messages`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ text }),
        }
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(
          data.detail || 'Unable to save operator message'
        )
      }

      setMessageText('')

      await refreshSelectedConversation()
      await refreshConversationList()
    } catch (err) {
      setActionError(err.message)
    } finally {
      setActionLoading(false)
    }
  }

  function formatDate(value) {
    if (!value) return 'No activity yet'

    const date = new Date(value)

    if (Number.isNaN(date.getTime())) {
      return value
    }

    return date.toLocaleString()
  }

  function statusLabel(status) {
    if (status === 'awaiting_action') return 'Awaiting action'
    if (status === 'resolved') return 'Resolved'
    return 'Open'
  }

  const selectedIsTakenOver = Boolean(
    selectedConversation?.human_takeover
  )

  return (
    <div className="page-content">
      <PageHeader
        eyebrow="CUSTOMER SUPPORT"
        title="Conversations"
        description="Review customer interactions and manage human handovers."
      />

      <section className="conversation-workspace panel">
        {/* INBOX */}
        <div className="conversation-sidebar">
          <div className="conversation-list-heading">
            <div>
              <h2>Inbox</h2>
              <p>{conversations.length} conversations</p>
            </div>

            <span className="panel-status-label">
              {loading ? 'Loading...' : isDemoMode ? 'Demo data' : 'Connected'}
            </span>
          </div>

          <div className="table-search conversation-search">
            <Search size={17} />

            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search AWB or conversation..."
            />
          </div>

          <select
            className="conversation-filter"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          >
            <option>All conversations</option>
            <option>Awaiting action</option>
            <option>Resolved</option>
            <option>Human takeover</option>
          </select>

          {error && (
            <div className="info-note">
              <AlertCircle size={17} />
              <span>{error}</span>
            </div>
          )}

          {loading ? (
            <div className="conversation-list-empty">
              <Activity size={24} />
              <strong>Loading conversations...</strong>
            </div>
          ) : conversations.length === 0 ? (
            <div className="conversation-list-empty">
              <MessagesSquare size={24} />
              <strong>No conversations found</strong>
              <span>Try changing your search or filter.</span>
            </div>
          ) : (
            <div className="conversation-record-list">
              {conversations.map((conversation) => {
                const active =
                  selectedId === conversation.conversation_id

                return (
                  <button
                    key={conversation.conversation_id}
                    type="button"
                    className={`conversation-record ${
                      active ? 'conversation-record-active' : ''
                    }`}
                    onClick={() =>
                      setSelectedId(conversation.conversation_id)
                    }
                  >
                    <div className="conversation-record-top">
                      <strong>
                        {conversation.awb || 'Unknown AWB'}
                      </strong>

                      {conversation.human_takeover && (
                        <span className="takeover-indicator">
                          Human
                        </span>
                      )}
                    </div>

                    <span className="conversation-record-id">
                      {conversation.conversation_id}
                    </span>

                    <div className="conversation-record-bottom">
                      <span>
                        {statusLabel(conversation.resolution_status)}
                      </span>

                      <span>
                        {formatDate(
                          conversation.last_message_at ||
                          conversation.created_at
                        )}
                      </span>
                    </div>

                    {conversation.last_message && (
                      <p className="conversation-preview">
                        {conversation.last_message}
                      </p>
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* CONVERSATION DETAILS */}
        <div className="conversation-thread">
          <div className="thread-topbar">
            <div className="thread-heading">
              <div className="thread-avatar">
                <MessageCircle size={21} />
              </div>

              <div>
                <h2>
                  {selectedConversation
                    ? selectedConversation.awb
                    : 'Conversation workspace'}
                </h2>

                <p>
                  {selectedConversation
                    ? selectedConversation.conversation_id
                    : 'Select a conversation from the inbox'}
                </p>
              </div>
            </div>

            {selectedConversation && (
              <span className="panel-status-label">
                {selectedIsTakenOver
                  ? 'Human takeover'
                  : 'AI agent'}
              </span>
            )}
          </div>

          {detailLoading ? (
            <EmptyState
              icon={Activity}
              title="Loading conversation"
              description="Retrieving conversation details and messages."
            />
          ) : !selectedConversation ? (
            <EmptyState
              icon={MessagesSquare}
              title="Select a conversation"
              description="Choose a customer conversation from the inbox to view its messages and available operator actions."
            />
          ) : (
            <>
              <div className="conversation-details-bar">
                <div>
                  <span>STATUS</span>

                  <select
                    value={selectedConversation.resolution_status}
                    onChange={handleStatusChange}
                    disabled={actionLoading}
                  >
                    <option value="open">Open</option>
                    <option value="awaiting_action">
                      Awaiting action
                    </option>
                    <option value="resolved">Resolved</option>
                  </select>
                </div>

                <div>
                  <span>AGENT STATE</span>
                  <strong>
                    {selectedConversation.agent_state || 'Unknown'}
                  </strong>
                </div>

                <div>
                  <span>CREATED</span>
                  <strong>
                    {formatDate(selectedConversation.created_at)}
                  </strong>
                </div>

                {!isDemoMode && (
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={handleTakeover}
                    disabled={actionLoading}
                  >
                    <ShieldCheck size={16} />

                    {actionLoading
                      ? 'Please wait...'
                      : selectedIsTakenOver
                        ? 'Release to AI'
                        : 'Take over'}
                  </button>
                )}
              </div>

              {actionError && (
                <div className="info-note">
                  <AlertCircle size={17} />
                  <span>{actionError}</span>
                </div>
              )}

              <div className="conversation-message-list">
                {messages.length === 0 ? (
                  <EmptyState
                    icon={MessageCircle}
                    title="No messages yet"
                    description="This conversation does not have any recorded messages."
                  />
                ) : (
                  messages.map((message, index) => {
                    const sender = (
                      message.sender || ''
                    ).toLowerCase()

                    const isOperator = sender === 'operator'
                    const isAssistant = sender === 'assistant'

                    return (
                      <div
                        key={`${message.created_at || index}-${index}`}
                        className={`conversation-message ${
                          isOperator || isAssistant
                            ? 'conversation-message-outgoing'
                            : 'conversation-message-incoming'
                        }`}
                      >
                        <span className="conversation-message-sender">
                          {isOperator
                            ? 'Operator'
                            : isAssistant
                              ? 'AI assistant'
                              : 'Customer'}
                        </span>

                        <p>{message.message_text}</p>

                        <span className="conversation-message-time">
                          {formatDate(message.created_at)}
                        </span>
                      </div>
                    )
                  })
                )}
              </div>

              <form
                className="message-composer"
                onSubmit={handleSendMessage}
              >
                <input
                  value={messageText}
                  onChange={(event) =>
                    setMessageText(event.target.value)
                  }
                  placeholder={
                    selectedIsTakenOver
                      ? 'Write an operator message...'
                      : 'Enable human takeover to write a message...'
                  }
                  disabled={
                    !selectedIsTakenOver || actionLoading
                  }
                  maxLength={5000}
                />

                <button
                  type="submit"
                  disabled={
                    !selectedIsTakenOver ||
                    !messageText.trim() ||
                    actionLoading
                  }
                >
                  Send
                </button>
              </form>

              <p className="conversation-message-disclaimer">
                Operator messages are saved to the database only. They are
                not delivered to WhatsApp.
              </p>
            </>
          )}
        </div>
      </section>
    </div>
  )
}

// ANALYTICS

function Analytics({ isDemoMode = false }) {
  const [analytics, setAnalytics] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()

    async function loadAnalytics() {
      try {
        setLoading(true)
        setError('')
        const prefix = isDemoMode ? '/api/demo' : '/api/ops'
        const response = await apiFetch(`${prefix}/analytics`, {
          signal: controller.signal,
        })
        if (!response.ok) {
          throw new Error(`Backend returned HTTP ${response.status}`)
        }
        const data = await response.json()
        setAnalytics(data)
      } catch (err) {
        if (err.name !== 'AbortError') {
          setError(err.message || 'Unable to load analytics')
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    loadAnalytics()
    return () => controller.abort()
  }, [])

  const rescueRateText =
    analytics?.rescue_rate_percent !== null &&
    analytics?.rescue_rate_percent !== undefined
      ? `${analytics.rescue_rate_percent}%`
      : '—'

  const medianTimeText =
    analytics?.median_resolution_minutes !== null &&
    analytics?.median_resolution_minutes !== undefined
      ? `${analytics.median_resolution_minutes} min`
      : '—'

  return (
    <div className="page-content">
      <PageHeader
        eyebrow="BUSINESS INTELLIGENCE"
        title="Analytics"
        description={
          isDemoMode
            ? 'Synthetic demo metrics for read-only public preview.'
            : 'Real metrics computed from verified outcomes in SQLite.'
        }
        action={
          <span className="panel-status-label">
            {loading ? 'Loading...' : error ? 'Error' : isDemoMode ? 'Synthetic demo data' : 'Live SQLite data'}
          </span>
        }
      />

      {error && (
        <div className="info-note">
          <AlertCircle size={18} />
          <span>Unable to load analytics: {error}</span>
        </div>
      )}

      <section className="metrics-grid">
        <MetricCard
          title="Rescued shipments (interventions)"
          value={loading ? '...' : (analytics?.rescued_shipments ?? 0)}
          subtitle={`Out of ${analytics?.total_shipments_tracked ?? 0} tracked AWBs`}
          icon={CheckCircle2}
          accent="green"
        />
        <MetricCard
          title="Intervention / rescue rate"
          value={loading ? '...' : rescueRateText}
          subtitle="Verified interventions / distinct tracked AWBs"
          icon={ArrowUpRight}
          accent="blue"
        />
        <MetricCard
          title="Median resolution time"
          value={loading ? '...' : medianTimeText}
          subtitle={
            analytics?.avg_resolution_minutes !== null &&
            analytics?.avg_resolution_minutes !== undefined
              ? `Average: ${analytics.avg_resolution_minutes} min`
              : 'Measured on resolved conversations'
          }
          icon={Clock3}
          accent="amber"
        />
        <MetricCard
          title="Human takeovers"
          value={loading ? '...' : (analytics?.human_takeovers ?? 0)}
          subtitle={`RTO confirmed: ${analytics?.rto_confirmed ?? 0}`}
          icon={ShieldCheck}
          accent="teal"
        />
      </section>

      <section className="analytics-grid">
        <article className="panel analytics-chart-panel">
          <div className="panel-heading">
            <div>
              <h2>Delivery outcomes</h2>
              <p>Distinct shipments by verified outcome</p>
            </div>
            <FileBarChart size={21} />
          </div>

          {analytics && Array.isArray(analytics.outcome_breakdown) ? (
            <div style={{ width: '100%', height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={analytics.outcome_breakdown}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#2563eb" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              icon={ChartNoAxesCombined}
              title="No outcome data yet"
              description="Outcomes will appear as shipments are resolved."
            />
          )}
        </article>

        <article className="panel analytics-chart-panel">
          <div className="panel-heading">
            <div>
              <h2>Language distribution</h2>
              <p>Conversations by customer language</p>
            </div>
            <Languages size={21} />
          </div>

          {analytics &&
          Array.isArray(analytics.language_breakdown) &&
          analytics.language_breakdown.length > 0 ? (
            <div style={{ width: '100%', height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={analytics.language_breakdown}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="language" tick={{ fontSize: 12 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#0d9488" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              icon={Activity}
              title="No conversation data yet"
              description="Language breakdown will appear once conversations exist."
            />
          )}
        </article>
      </section>

      <div className="info-note">
        <AlertCircle size={18} />
        <span>
          {analytics?.metric_definitions?.rescue_rate_percent ||
            'All figures above are computed directly from recorded SQLite events and conversations; no estimates or fabricated savings are displayed.'}
        </span>
      </div>
    </div>
  )
}

// AI EVALUATION

function Evaluation() {
  return (
    <div className="page-content">
      <PageHeader
        eyebrow="AGENT QUALITY"
        title="AI Evaluation"
        description="Review offline benchmark performance and agent behaviour."
        action={
          <span className="benchmark-badge">
            <FlaskConical size={15} /> Offline benchmark
          </span>
        }
      />

      <section className="evaluation-summary">
        <article className="panel evaluation-score-card">
          <div className="evaluation-score-icon">
            <ClipboardCheck size={24} />
          </div>
          <span className="evaluation-label">Benchmark result</span>
          <div className="evaluation-score">300 / 300</div>
          <p>Correct predictions on the supplied evaluation dataset.</p>
        </article>

        <article className="panel evaluation-score-card">
          <div className="evaluation-score-icon teal">
            <CheckCircle2 size={24} />
          </div>
          <span className="evaluation-label">Dataset accuracy</span>
          <div className="evaluation-score">100%</div>
          <p>Result from the fixed offline benchmark only.</p>
        </article>

        <article className="panel evaluation-score-card">
          <div className="evaluation-score-icon amber">
            <Languages size={24} />
          </div>
          <span className="evaluation-label">Languages represented</span>
          <div className="evaluation-score">4</div>
          <p>English, Hindi, Hinglish and Tamil.</p>
        </article>
      </section>

      <section className="panel evaluation-details">
        <div className="panel-heading">
          <div>
            <h2>Evaluation overview</h2>
            <p>What the current benchmark does and does not measure</p>
          </div>
          <FlaskConical size={21} />
        </div>

        <div className="evaluation-detail-grid">
          <div className="evaluation-detail-item">
            <CheckCircle2 size={19} />
            <div>
              <strong>Tested</strong>
              <p>
                Intent and expected action matching on the supplied
                300-conversation dataset.
              </p>
            </div>
          </div>

          <div className="evaluation-detail-item">
            <AlertCircle size={19} />
            <div>
              <strong>Not established</strong>
              <p>
                Real-world accuracy, live customer satisfaction or production
                performance.
              </p>
            </div>
          </div>

          <div className="evaluation-detail-item">
            <Bot size={19} />
            <div>
              <strong>Agent implementation</strong>
              <p>
                The current conversation agent uses rule-based phrase
                matching, not a general-purpose LLM.
              </p>
            </div>
          </div>
        </div>
      </section>

      <div className="info-note">
        <ShieldCheck size={18} />
        <span>
          These are offline benchmark results, not live operational metrics
          or a guarantee of real-world accuracy.
        </span>
      </div>
    </div>
  )
}

// SETTINGS

function SettingsPage({ isDemoMode = false }) {
  const [brands, setBrands] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  async function loadBrands() {
    setLoading(true)
    setError('')
    try {
      const endpoint = isDemoMode ? '/api/demo/brands' : '/api/ops/brands'
      const list = await fetchBrandPolicies(apiFetch, endpoint)
      setBrands(list)
    } catch (err) {
      setError(err.message || 'Unable to load brand policies.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadBrands()
  }, [isDemoMode])

  return (
    <div className="page-content">
      <PageHeader
        eyebrow="PREFERENCES"
        title="Brand Policies & Settings"
        description="Active backend-enforced brand policies retrieved from /api/ops/brands (read-only)."
      />

      {loading ? (
        <section className="panel" style={{ padding: '24px', color: '#475569' }}>
          Loading brand policies from backend...
        </section>
      ) : error ? (
        <section className="panel" style={{ padding: '24px' }}>
          <div style={{ color: '#b91c1c', marginBottom: '12px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <AlertCircle size={18} />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={loadBrands}
            style={{ padding: '8px 14px', borderRadius: '8px', border: 'none', background: '#1e3a8a', color: '#fff', cursor: 'pointer' }}
          >
            Retry
          </button>
        </section>
      ) : brands.length === 0 ? (
        <section className="panel" style={{ padding: '24px', color: '#475569' }}>
          No brand policies returned by the backend.
        </section>
      ) : (
        <div className="settings-list">
          {brands.map((brand) => (
            <section className="panel settings-card" key={brand.brand_id}>
              <div className="settings-card-icon">
                <Building2 size={22} />
              </div>

              <div className="settings-card-content">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap' }}>
                  <h2>{brand.display_name}</h2>
                  <span style={{ fontSize: '11px', fontWeight: 600, padding: '3px 8px', borderRadius: '999px', background: '#f1f5f9', color: '#475569' }}>
                    Read-only · {brand.brand_id}
                  </span>
                </div>
                <p>Backend-enforced conversation and action policy for this brand.</p>

                <div className="settings-options">
                  <div className="settings-option">
                    <span>Tone</span>
                    <span>{brand.tone}</span>
                  </div>
                  <div className="settings-option">
                    <span>Supported languages</span>
                    <span>{brand.supported_languages.join(', ') || 'None'}</span>
                  </div>
                  <div className="settings-option">
                    <span>Allowed actions</span>
                    <span style={{ color: '#166534', fontWeight: 600 }}>
                      {brand.allowed_actions.join(', ') || 'None'}
                    </span>
                  </div>
                  <div className="settings-option">
                    <span>Disallowed actions</span>
                    <span style={{ color: brand.disabled_actions.length ? '#b91c1c' : '#64748b', fontWeight: 600 }}>
                      {brand.disabled_actions.length ? brand.disabled_actions.join(', ') : 'None'}
                    </span>
                  </div>
                </div>
              </div>
            </section>
          ))}
        </div>
      )}

      <div className="info-note">
        <ShieldCheck size={18} />
        <span>
          Brand policies are enforced on the backend across both customer chat and manual NDR operations. Policy editing is read-only in this UI.
        </span>
      </div>
    </div>
  )
}

// OPERATOR LOGIN SCREEN

function LoginScreen({ onSuccess, onBackToDemo }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(event) {
    event.preventDefault()
    if (loading) return
    setLoading(true)
    setError('')

    try {
      const response = await apiFetch('/api/ops/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      })
      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        if (response.status === 429) {
          throw new Error(
            data.detail || 'Too many failed login attempts. Please wait and try again.'
          )
        }
        if (response.status === 401) {
          throw new Error('Invalid operator credentials.')
        }
        throw new Error(data.detail || `Login failed (HTTP ${response.status}).`)
      }

      setCsrfToken(data.csrf_token || '')
      onSuccess({ username: data.username || username.trim() })
    } catch (err) {
      setError(err.message || 'Unable to reach the authentication server.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '24px',
        background: '#f1f5f9',
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '400px',
          background: '#ffffff',
          borderRadius: '14px',
          padding: '32px',
          boxShadow: '0 10px 30px rgba(15, 23, 42, 0.08)',
          border: '1px solid #e2e8f0',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '18px' }}>
          <div className="brand-mark">
            <Truck size={20} strokeWidth={2.2} />
          </div>
          <div>
            <strong style={{ display: 'block', fontSize: '18px', color: '#0f172a' }}>
              dellivery
            </strong>
            <span style={{ fontSize: '11px', color: '#64748b', letterSpacing: '0.06em' }}>
              NDR RESCUE OPERATIONS
            </span>
          </div>
        </div>

        <h1 style={{ fontSize: '20px', margin: '0 0 6px', color: '#0f172a' }}>
          Operator sign in
        </h1>
        <p style={{ fontSize: '13px', color: '#64748b', margin: '0 0 20px' }}>
          Sign in to access live NDR management and customer conversations.
        </p>

        {error && (
          <div
            role="alert"
            style={{
              padding: '10px 12px',
              borderRadius: '8px',
              background: '#fef2f2',
              border: '1px solid #fecaca',
              color: '#b91c1c',
              fontSize: '13px',
              marginBottom: '16px',
            }}
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: 'grid', gap: '14px' }}>
          <div>
            <label
              htmlFor="ops-username"
              style={{ display: 'block', fontSize: '13px', fontWeight: 500, marginBottom: '6px', color: '#334155' }}
            >
              Username
            </label>
            <input
              id="ops-username"
              type="text"
              autoComplete="username"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              style={{
                width: '100%',
                padding: '9px 12px',
                borderRadius: '8px',
                border: '1px solid #cbd5e1',
                fontSize: '14px',
                boxSizing: 'border-box',
              }}
            />
          </div>

          <div>
            <label
              htmlFor="ops-password"
              style={{ display: 'block', fontSize: '13px', fontWeight: 500, marginBottom: '6px', color: '#334155' }}
            >
              Password
            </label>
            <div style={{ position: 'relative' }}>
              <input
                id="ops-password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                style={{
                  width: '100%',
                  padding: '9px 38px 9px 12px',
                  borderRadius: '8px',
                  border: '1px solid #cbd5e1',
                  fontSize: '14px',
                  boxSizing: 'border-box',
                }}
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                style={{
                  position: 'absolute',
                  right: '8px',
                  top: '50%',
                  transform: 'translateY(-50%)',
                  border: 'none',
                  background: 'transparent',
                  color: '#64748b',
                  cursor: 'pointer',
                  padding: '4px',
                  display: 'inline-flex',
                }}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            style={{
              marginTop: '4px',
              padding: '10px 16px',
              borderRadius: '8px',
              border: 'none',
              background: '#1e3a8a',
              color: '#ffffff',
              fontSize: '14px',
              fontWeight: 600,
              cursor: loading ? 'not-allowed' : 'pointer',
              opacity: loading ? 0.7 : 1,
            }}
          >
            {loading ? 'Signing in...' : 'Sign in'}
          </button>

          {onBackToDemo && (
            <button
              type="button"
              onClick={onBackToDemo}
              style={{
                padding: '8px 14px',
                borderRadius: '8px',
                border: '1px solid #cbd5e1',
                background: '#ffffff',
                color: '#334155',
                fontSize: '13px',
                cursor: 'pointer',
              }}
            >
              Back to Public Read-Only Demo
            </button>
          )}
        </form>
      </div>
    </div>
  )
}

// MAIN DASHBOARD LAYOUT

function DashboardLayout({ username, onLogout, isDemoMode = false, onRequestAdminLogin }) {
  const [sidebarOpen, setSidebarOpen] = useState(false)

  return (
    <div className="app-shell">
      <Sidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        username={isDemoMode ? 'Public Demo (Read-Only)' : username}
        onLogout={isDemoMode ? onRequestAdminLogin : onLogout}
      />

      <main className="main-area">
        <Topbar onMenuClick={() => setSidebarOpen(true)} />

        {isDemoMode && (
          <div
            style={{
              margin: '12px 24px 0',
              padding: '10px 16px',
              borderRadius: '10px',
              background: '#eff6ff',
              border: '1px solid #bfdbfe',
              color: '#1e3a8a',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '12px',
              flexWrap: 'wrap',
              fontSize: '13px',
            }}
          >
            <span>
              <strong>DEMO DATA — READ-ONLY PREVIEW:</strong> Showing synthetic non-PII shipments, conversations, and metrics. Write actions are disabled.
            </span>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <a
                href="/chat"
                style={{
                  padding: '6px 12px',
                  borderRadius: '7px',
                  border: '1px solid #93c5fd',
                  background: '#ffffff',
                  color: '#1e3a8a',
                  textDecoration: 'none',
                  fontWeight: 600,
                }}
              >
                Open Customer Chat
              </a>
              <button
                type="button"
                onClick={onRequestAdminLogin}
                style={{
                  padding: '6px 12px',
                  borderRadius: '7px',
                  border: 'none',
                  background: '#1e3a8a',
                  color: '#ffffff',
                  fontWeight: 600,
                  cursor: 'pointer',
                }}
              >
                Admin Login
              </button>
            </div>
          </div>
        )}

        <Routes>
          <Route path="/" element={<Overview isDemoMode={isDemoMode} />} />
          <Route path="/ndr" element={<NDRManagement isDemoMode={isDemoMode} />} />
          <Route path="/conversations" element={<Conversations isDemoMode={isDemoMode} />} />
          <Route path="/analytics" element={<Analytics isDemoMode={isDemoMode} />} />
          <Route path="/evaluation" element={<Evaluation />} />
          <Route path="/settings" element={<SettingsPage isDemoMode={isDemoMode} />} />
        </Routes>
      </main>
    </div>
  )
}

function App() {
  if (typeof window !== 'undefined' && window.location.pathname === '/chat') {
    return <CustomerChat />
  }
  return <OperatorApp />
}

function OperatorApp() {
  const [authStatus, setAuthStatus] = useState('checking')
  const [username, setUsername] = useState('')
  const [networkError, setNetworkError] = useState('')
  const [showAdminLogin, setShowAdminLogin] = useState(false)

  async function checkSession() {
    setAuthStatus('checking')
    setNetworkError('')
    try {
      const response = await apiFetch('/api/ops/auth/me')
      if (response.status === 401) {
        clearAuthState()
        setUsername('')
        setAuthStatus('unauthenticated')
        return
      }
      if (!response.ok) {
        throw new Error(`Backend returned HTTP ${response.status}`)
      }
      const data = await response.json()
      setCsrfToken(data.csrf_token || '')
      setUsername(data.username || 'operator')
      setAuthStatus('authenticated')
    } catch (err) {
      // Do not destroy auth state on temporary network/backend unavailability.
      setNetworkError(err.message || 'Unable to reach backend server.')
      setAuthStatus('network_error')
    }
  }

  async function handleLogout() {
    try {
      await apiFetch('/api/ops/auth/logout', { method: 'POST' })
    } catch {
      // Safe fallback even if session already expired or network blipped.
    } finally {
      clearAuthState()
      setUsername('')
      setAuthStatus('unauthenticated')
    }
  }

  useEffect(() => {
    setSessionExpiredHandler(() => {
      setUsername('')
      setAuthStatus('unauthenticated')
    })
    checkSession()
    return () => setSessionExpiredHandler(null)
  }, [])

  if (authStatus === 'checking') {
    return (
      <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', color: '#475569' }}>
        Checking operator session...
      </div>
    )
  }

  if (authStatus === 'network_error') {
    return (
      <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', padding: '24px' }}>
        <div style={{ maxWidth: '420px', textAlign: 'center', background: '#fff', padding: '28px', borderRadius: '12px', border: '1px solid #e2e8f0' }}>
          <h2 style={{ margin: '0 0 8px' }}>Backend unavailable</h2>
          <p style={{ color: '#64748b', fontSize: '14px', margin: '0 0 16px' }}>
            {networkError}
          </p>
          <button
            type="button"
            onClick={checkSession}
            style={{ padding: '9px 16px', borderRadius: '8px', border: 'none', background: '#1e3a8a', color: '#fff', cursor: 'pointer' }}
          >
            Retry connection
          </button>
        </div>
      </div>
    )
  }

  if (authStatus !== 'authenticated') {
    if (showAdminLogin) {
      return (
        <LoginScreen
          onBackToDemo={() => setShowAdminLogin(false)}
          onSuccess={({ username: loggedInUser }) => {
            setUsername(loggedInUser)
            setShowAdminLogin(false)
            setAuthStatus('authenticated')
          }}
        />
      )
    }
    return (
      <BrowserRouter>
        <DashboardLayout
          isDemoMode={true}
          onRequestAdminLogin={() => setShowAdminLogin(true)}
        />
      </BrowserRouter>
    )
  }

  return (
    <BrowserRouter>
      <DashboardLayout username={username} onLogout={handleLogout} isDemoMode={false} />
    </BrowserRouter>
  )
}

export default App