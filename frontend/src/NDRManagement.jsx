
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Search,
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  PackageSearch,
  AlertCircle,
  MapPin,
  Filter,
} from 'lucide-react'
import { apiFetch } from './apiClient'
import { createIdempotencyStore } from './idempotency'

const ndrIdempotencyStore = createIdempotencyStore()

const API_URL = '/api/ops/ndr'
const PAGE_SIZE = 25

function formatDate(value) {
  if (!value) return '—'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) return value

  return date.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatAmount(value) {
  if (value === null || value === undefined) return '—'

  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(value)
}

function NDRManagement({ isDemoMode = false }) {
  const [records, setRecords] = useState([])
  const [filters, setFilters] = useState({
    brands: [],
    reason_codes: [],
    payment_modes: [],
    attempt_numbers: [],
  })

  const [search, setSearch] = useState('')
  const [brand, setBrand] = useState('')
  const [reasonCode, setReasonCode] = useState('')
  const [paymentMode, setPaymentMode] = useState('')
  const [attemptNo, setAttemptNo] = useState('')

  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [dataWarning, setDataWarning] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const forceRefreshRef = useRef(false)

  // Shipment details modal state
  const [selectedShipment, setSelectedShipment] = useState(null)
  const [localEvents, setLocalEvents] = useState([])
  const [selectedShipmentAwb, setSelectedShipmentAwb] = useState('')
  const [shipmentLoading, setShipmentLoading] = useState(false)
  const [shipmentError, setShipmentError] = useState('')

  // NDR write action state
  const [activeAction, setActiveAction] = useState('')
  const [actionLoading, setActionLoading] = useState(false)
  const [actionError, setActionError] = useState('')
  const [actionSuccess, setActionSuccess] = useState('')
  const [reattemptForm, setReattemptForm] = useState({
    date: '',
    slot: 'morning',
    note: 'Customer requested reattempt',
  })
  const [addressForm, setAddressForm] = useState({
    line1: '',
    landmark: '',
    city: '',
    pincode: '',
  })
  const [rtoReason, setRtoReason] = useState('Customer refused delivery')

  // Fetch shipment details when an AWB is clicked
  async function openShipmentDetails(awb) {
    setSelectedShipment(null)
    setLocalEvents([])
    setSelectedShipmentAwb(awb)
    setShipmentError('')
    setActionError('')
    setActionSuccess('')
    setActiveAction('')
    setShipmentLoading(true)

    try {
      const prefix = isDemoMode ? '/api/demo' : '/api/ops'
      const response = await apiFetch(
        `${prefix}/shipments/${encodeURIComponent(awb)}`
      )

      const data = await response.json().catch(() => ({}))

      if (!response.ok) {
        throw new Error(
          data.detail ||
          `Unable to retrieve shipment details (HTTP ${response.status}).`
        )
      }

      if (!data.shipment || typeof data.shipment !== 'object') {
        throw new Error(
          'The server returned an unexpected shipment response.'
        )
      }

      setSelectedShipment(data.shipment)
      setLocalEvents(Array.isArray(data.local_events) ? data.local_events : [])

      const addr = data.shipment.address || {}
      setAddressForm({
        line1: addr.line1 || '',
        landmark: addr.landmark || '',
        city: addr.city || '',
        pincode: addr.pincode || '',
      })
    } catch (error) {
      setShipmentError(
        error.message || 'Something went wrong.'
      )
    } finally {
      setShipmentLoading(false)
    }
  }

  // Close shipment details modal
  function closeShipmentDetails() {
    setSelectedShipment(null)
    setLocalEvents([])
    setSelectedShipmentAwb('')
    setShipmentError('')
    setShipmentLoading(false)
    setActiveAction('')
    setActionError('')
    setActionSuccess('')
  }

  async function executeNdrAction(actionType, payload) {
    if (!selectedShipmentAwb) return
    setActionLoading(true)
    setActionError('')
    setActionSuccess('')

    const idempotencyKey = ndrIdempotencyStore.getOrCreateKey(
      selectedShipmentAwb,
      actionType,
      payload
    )

    try {
      const response = await apiFetch(
        `/api/ops/ndr/${encodeURIComponent(selectedShipmentAwb)}/${actionType}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...payload,
            idempotency_key: idempotencyKey,
          }),
        }
      )

      const data = await response.json().catch(() => ({}))
      if (!response.ok) {
        throw new Error(data.detail || `Action failed (HTTP ${response.status})`)
      }

      ndrIdempotencyStore.clearOnSuccess()
      setActionSuccess(
        `Action "${actionType}" completed${data.deduplicated ? ' (deduplicated)' : ''}.`
      )
      setActiveAction('')
      await openShipmentDetails(selectedShipmentAwb)
      setActionSuccess(`Action "${actionType}" completed successfully.`)
    } catch (err) {
      setActionError(err.message || 'Unable to execute NDR action.')
    } finally {
      setActionLoading(false)
    }
  }

  // Fetch NDR records
  const fetchRecords = useCallback(async (signal) => {
    setLoading(true)
    setError('')
    const shouldForceRefresh = forceRefreshRef.current
    forceRefreshRef.current = false

    try {
      const params = new URLSearchParams({
        limit: String(PAGE_SIZE),
        offset: String(offset),
      })

      if (shouldForceRefresh) params.set('refresh', 'true')
      if (search.trim()) params.set('search', search.trim())
      if (brand) params.set('brand', brand)
      if (reasonCode) params.set('reason_code', reasonCode)
      if (paymentMode) params.set('payment_mode', paymentMode)
      if (attemptNo) params.set('attempt_no', attemptNo)

      const endpoint = isDemoMode ? '/api/demo/ndr' : API_URL
      const response = await apiFetch(
        `${endpoint}?${params.toString()}`,
        { signal }
      )

      if (!response.ok) {
        throw new Error(`Server returned HTTP ${response.status}`)
      }

      const data = await response.json()

      setRecords(data.records || [])
      setTotal(data.total || 0)
      setDataWarning(data.data_warning || '')

      setFilters(data.filters || {
        brands: [],
        reason_codes: [],
        payment_modes: [],
        attempt_numbers: [],
      })
    } catch (err) {
      if (err.name !== 'AbortError') {
        setError(
          err.message || 'Unable to load shipment records.'
        )
      }
    } finally {
      if (!signal.aborted) {
        setLoading(false)
      }
    }
  }, [
    search,
    brand,
    reasonCode,
    paymentMode,
    attemptNo,
    offset,
    refreshKey,
  ])

  useEffect(() => {
    const controller = new AbortController()

    fetchRecords(controller.signal)

    return () => controller.abort()
  }, [fetchRecords])

  function resetFilters() {
    setSearch('')
    setBrand('')
    setReasonCode('')
    setPaymentMode('')
    setAttemptNo('')
    setOffset(0)
  }

  function updateFilter(setter, value) {
    setter(value)
    setOffset(0)
  }

  const currentPage = Math.floor(offset / PAGE_SIZE) + 1
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  return (
    <div className="page-content ndr-page">

      <div className="page-heading-row">
        <div>
          <div className="eyebrow">DELIVERY OPERATIONS</div>
          <h1>NDR Management</h1>
          <p className="page-description">
            Track, review and manage non-delivery reports.
          </p>
        </div>

        <button
          className="ndr-refresh-button"
          onClick={() => {
            forceRefreshRef.current = true
            setRefreshKey(value => value + 1)
          }}
          disabled={loading}
        >
          <RefreshCw size={16} />
          Refresh
        </button>
      </div>

      {dataWarning && (
        <div
          style={{
            marginBottom: '14px',
            padding: '10px 14px',
            borderRadius: '10px',
            background: '#fffbeb',
            border: '1px solid #fde68a',
            color: '#92400e',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
          }}
        >
          <AlertCircle size={16} />
          <span>{dataWarning}</span>
        </div>
      )}

      <section className="ndr-summary-row">
        <div className="ndr-summary-card">
          <span>Total matching NDRs</span>
          <strong>
            {loading ? '—' : total.toLocaleString('en-IN')}
          </strong>
          <small>Based on current filters</small>
        </div>

        <div className="ndr-summary-card">
          <span>Records displayed</span>
          <strong>{loading ? '—' : records.length}</strong>
          <small>Current page</small>
        </div>

        <div className="ndr-summary-card">
          <span>Page</span>
          <strong>
            {loading ? '—' : `${currentPage} / ${totalPages}`}
          </strong>
          <small>{PAGE_SIZE} records per page maximum</small>
        </div>
      </section>

      <section className="panel ndr-data-panel">

        <div className="ndr-panel-heading">
          <div>
            <h2>Shipment records</h2>
            <p>
              {isDemoMode
                ? 'Synthetic non-PII demo records (read-only preview, not live TMS).'
                : 'Live records retrieved from the TMS through FastAPI.'}
            </p>
          </div>

          <span className="ndr-connected-label">
            <span />
            {isDemoMode ? 'Demo mode (synthetic)' : 'API connected'}
          </span>
        </div>

        <div className="ndr-filter-area">

          <div className="ndr-search-box">
            <Search size={18} />

            <input
              value={search}
              onChange={event => {
                setSearch(event.target.value)
                setOffset(0)
              }}
              placeholder="Search AWB, brand or reason..."
              aria-label="Search NDR records"
            />
          </div>

          <div className="ndr-filter-control">
            <Filter size={16} />

            <select
              value={brand}
              onChange={event =>
                updateFilter(setBrand, event.target.value)
              }
              aria-label="Filter by brand"
            >
              <option value="">All brands</option>
              {filters.brands.map(item => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </div>

          <div className="ndr-filter-control">
            <select
              value={reasonCode}
              onChange={event =>
                updateFilter(setReasonCode, event.target.value)
              }
              aria-label="Filter by NDR reason"
            >
              <option value="">All reasons</option>
              {filters.reason_codes.map(item => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </div>

          <div className="ndr-filter-control">
            <select
              value={paymentMode}
              onChange={event =>
                updateFilter(setPaymentMode, event.target.value)
              }
              aria-label="Filter by payment mode"
            >
              <option value="">All payment modes</option>
              {filters.payment_modes.map(item => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </div>

          <div className="ndr-filter-control">
            <select
              value={attemptNo}
              onChange={event =>
                updateFilter(setAttemptNo, event.target.value)
              }
              aria-label="Filter by attempt number"
            >
              <option value="">All attempts</option>
              {filters.attempt_numbers.map(item => (
                <option key={item} value={item}>
                  Attempt {item}
                </option>
              ))}
            </select>
          </div>

          <button
            className="ndr-reset-button"
            onClick={resetFilters}
          >
            Reset
          </button>

        </div>

        {error && (
          <div className="ndr-error-state">
            <AlertCircle size={20} />

            <div>
              <strong>Unable to load NDR records</strong>
              <p>{error}</p>
              <small>
                Check that the FastAPI backend is running.
              </small>
            </div>

            <button
              onClick={() => {
                forceRefreshRef.current = true
                setRefreshKey(value => value + 1)
              }}
            >
              Retry
            </button>
          </div>
        )}

        {!error && (
          <>
            <div className="ndr-table-scroll">
              <table className="ndr-table">
                <thead>
                  <tr>
                    <th>Shipment / AWB</th>
                    <th>Brand</th>
                    <th>NDR reason</th>
                    <th>Attempt</th>
                    <th>Payment</th>
                    <th>COD amount</th>
                    <th>Location</th>
                    <th>Last attempted</th>
                  </tr>
                </thead>

                <tbody>
                  {loading ? (
                    <tr>
                      <td colSpan="8" className="ndr-table-message">
                        Loading shipment records...
                      </td>
                    </tr>
                  ) : records.length === 0 ? (
                    <tr>
                      <td colSpan="8" className="ndr-table-message">
                        <PackageSearch size={25} />
                        <strong>No matching shipments found</strong>
                        <span>
                          Try changing your search or filters.
                        </span>
                      </td>
                    </tr>
                  ) : (
                    records.map(record => (
                      <tr key={record.awb}>
                        <td>
                          <button
                            type="button"
                            className="ndr-awb"
                            onClick={() =>
                              openShipmentDetails(record.awb)
                            }
                            style={{
                              border: 'none',
                              padding: 0,
                              background: 'transparent',
                              color: '#2563eb',
                              font: 'inherit',
                              fontWeight: 700,
                              cursor: 'pointer',
                              textAlign: 'left',
                            }}
                          >
                            {record.awb}
                          </button>

                          <small>{record.ndr_id || '—'}</small>
                        </td>

                        <td>{record.brand || '—'}</td>

                        <td>
                          <span className="ndr-reason">
                            {(record.reason_code || 'UNKNOWN')
                              .replaceAll('_', ' ')}
                          </span>
                        </td>

                        <td>
                          <span className="ndr-attempt">
                            {record.attempt_no ?? '—'}
                          </span>
                        </td>

                        <td>
                          <span className="ndr-payment">
                            {record.payment_mode || '—'}
                          </span>
                        </td>

                        <td className="ndr-amount">
                          {formatAmount(record.cod_amount)}
                        </td>

                        <td>
                          <span className="ndr-location">
                            <MapPin size={13} />
                            {record.city || '—'}
                          </span>
                          <small>{record.pincode || ''}</small>
                        </td>

                        <td className="ndr-date">
                          {formatDate(record.attempted_at)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <div className="ndr-pagination">
              <span>
                {total === 0
                  ? 'No records'
                  : `Showing ${offset + 1}–${Math.min(
                      offset + records.length,
                      total
                    )} of ${total.toLocaleString('en-IN')}`}
              </span>

              <div>
                <button
                  disabled={loading || offset === 0}
                  onClick={() =>
                    setOffset(value =>
                      Math.max(0, value - PAGE_SIZE)
                    )
                  }
                  aria-label="Previous page"
                >
                  <ChevronLeft size={17} />
                  Previous
                </button>

                <button
                  disabled={loading || offset + PAGE_SIZE >= total}
                  onClick={() =>
                    setOffset(value => value + PAGE_SIZE)
                  }
                  aria-label="Next page"
                >
                  Next
                  <ChevronRight size={17} />
                </button>
              </div>
            </div>
          </>
        )}

      </section>

      <div className="ndr-footnote">
        <AlertCircle size={15} />
        {isDemoMode
          ? 'Select a demo AWB to view synthetic shipment details.'
          : 'Select an AWB to view the shipment details returned by TMS.'}
      </div>

      {/* Shipment Details Modal */}
      {(shipmentLoading || shipmentError || selectedShipment) && (
        <div
          role="presentation"
          onClick={closeShipmentDetails}
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 1000,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '20px',
            background: 'rgba(0, 0, 0, 0.55)',
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="shipment-details-title"
            onClick={event => event.stopPropagation()}
            style={{
              width: '100%',
              maxWidth: '680px',
              maxHeight: '85vh',
              overflowY: 'auto',
              padding: '24px',
              borderRadius: '12px',
              background: '#ffffff',
              color: '#1f2937',
              boxShadow: '0 20px 60px rgba(0, 0, 0, 0.25)',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: '16px',
                marginBottom: '20px',
              }}
            >
              <div>
                <h2
                  id="shipment-details-title"
                  style={{ margin: 0 }}
                >
                  Shipment Details
                </h2>

                {selectedShipmentAwb && (
                  <p
                    style={{
                      margin: '6px 0 0',
                      color: '#6b7280',
                    }}
                  >
                    AWB: {selectedShipmentAwb}
                  </p>
                )}
              </div>

              <button
                type="button"
                onClick={closeShipmentDetails}
                aria-label="Close shipment details"
                style={{
                  border: 'none',
                  background: 'transparent',
                  color: '#374151',
                  fontSize: '26px',
                  lineHeight: 1,
                  cursor: 'pointer',
                }}
              >
                ×
              </button>
            </div>

            {shipmentLoading && (
              <p role="status">
                Loading shipment details...
              </p>
            )}

            {shipmentError && (
              <p role="alert" style={{ color: '#b91c1c' }}>
                {shipmentError}
              </p>
            )}

            {selectedShipment && (
              <div style={{ display: 'grid', gap: '14px' }}>
                {Object.entries(selectedShipment)
                  .filter(([key]) => !["address", "timeline"].includes(key))
                  .map(([key, value]) => (
                    <div
                      key={key}
                      style={{
                        paddingBottom: "10px",
                        borderBottom: "1px solid #e5e7eb",
                      }}
                    >
                      <strong
                        style={{
                          display: "block",
                          marginBottom: "5px",
                          fontSize: "13px",
                          color: "#4b5563",
                        }}
                      >
                        {key.replaceAll("_", " ").toUpperCase()}
                      </strong>

                      {value !== null && typeof value === "object" ? (
                        <pre
                          style={{
                            margin: 0,
                            whiteSpace: "pre-wrap",
                            overflowWrap: "anywhere",
                            fontSize: "13px",
                            fontFamily: "monospace",
                          }}
                        >
                          {JSON.stringify(value, null, 2)}
                        </pre>
                      ) : (
                        <span>
                          {value === null || value === undefined
                            ? "?"
                            : String(value)}
                        </span>
                      )}
                    </div>
                  ))}

                {selectedShipment && (
                  isDemoMode ? (
                    <section
                      style={{
                        padding: "12px 14px",
                        background: "#f8fafc",
                        borderRadius: "8px",
                        border: "1px solid #cbd5e1",
                        color: "#475569",
                        fontSize: "13px",
                      }}
                    >
                      Read-only Public Demo: shipment write actions require Admin login.
                    </section>
                  ) : (
                  <section
                    style={{
                      padding: "14px",
                      background: "#f8fafc",
                      borderRadius: "8px",
                      border: "1px solid #cbd5e1",
                    }}
                  >
                    <strong style={{ fontSize: "13px", color: "#1e293b", display: "block", marginBottom: "10px" }}>
                      OPERATIONS ACTIONS
                    </strong>

                    <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginBottom: "10px" }}>
                      <button
                        type="button"
                        disabled={actionLoading}
                        onClick={() => setActiveAction(activeAction === 'reattempt' ? '' : 'reattempt')}
                        style={{ padding: "6px 12px", borderRadius: "6px", border: "1px solid #2563eb", background: activeAction === 'reattempt' ? '#2563eb' : '#fff', color: activeAction === 'reattempt' ? '#fff' : '#2563eb', cursor: 'pointer', fontSize: '13px' }}
                      >
                        Schedule Reattempt
                      </button>
                      <button
                        type="button"
                        disabled={actionLoading}
                        onClick={() => setActiveAction(activeAction === 'address' ? '' : 'address')}
                        style={{ padding: "6px 12px", borderRadius: "6px", border: "1px solid #2563eb", background: activeAction === 'address' ? '#2563eb' : '#fff', color: activeAction === 'address' ? '#fff' : '#2563eb', cursor: 'pointer', fontSize: '13px' }}
                      >
                        Update Address
                      </button>
                      <button
                        type="button"
                        disabled={actionLoading}
                        onClick={() => executeNdrAction('prepaid', {})}
                        style={{ padding: "6px 12px", borderRadius: "6px", border: "1px solid #0d9488", background: '#fff', color: '#0d9488', cursor: 'pointer', fontSize: '13px' }}
                      >
                        Convert to Prepaid
                      </button>
                      <button
                        type="button"
                        disabled={actionLoading}
                        onClick={() => setActiveAction(activeAction === 'rto' ? '' : 'rto')}
                        style={{ padding: "6px 12px", borderRadius: "6px", border: "1px solid #dc2626", background: activeAction === 'rto' ? '#dc2626' : '#fff', color: activeAction === 'rto' ? '#fff' : '#dc2626', cursor: 'pointer', fontSize: '13px' }}
                      >
                        Mark RTO
                      </button>
                      <button
                        type="button"
                        disabled={actionLoading}
                        onClick={() => executeNdrAction('opt-out', {})}
                        style={{ padding: "6px 12px", borderRadius: "6px", border: "1px solid #6b7280", background: '#fff', color: '#374151', cursor: 'pointer', fontSize: '13px' }}
                      >
                        Opt-Out Customer
                      </button>
                    </div>

                    {actionError && (
                      <p role="alert" style={{ color: "#b91c1c", fontSize: "13px", margin: "6px 0" }}>
                        {actionError}
                      </p>
                    )}
                    {actionSuccess && (
                      <p role="status" style={{ color: "#15803d", fontSize: "13px", margin: "6px 0" }}>
                        {actionSuccess}
                      </p>
                    )}

                    {activeAction === 'reattempt' && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          executeNdrAction('reattempt', reattemptForm)
                        }}
                        style={{ display: "grid", gap: "8px", marginTop: "8px" }}
                      >
                        <input
                          type="date"
                          required
                          value={reattemptForm.date}
                          onChange={(e) => setReattemptForm({ ...reattemptForm, date: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <select
                          value={reattemptForm.slot}
                          onChange={(e) => setReattemptForm({ ...reattemptForm, slot: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        >
                          <option value="morning">Morning</option>
                          <option value="afternoon">Afternoon</option>
                          <option value="evening">Evening</option>
                        </select>
                        <input
                          type="text"
                          required
                          placeholder="Delivery note"
                          value={reattemptForm.note}
                          onChange={(e) => setReattemptForm({ ...reattemptForm, note: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <button
                          type="submit"
                          disabled={actionLoading}
                          style={{ padding: "7px 12px", borderRadius: "6px", border: "none", background: "#2563eb", color: "#fff", cursor: "pointer" }}
                        >
                          {actionLoading ? "Submitting..." : "Confirm Reattempt"}
                        </button>
                      </form>
                    )}

                    {activeAction === 'address' && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          executeNdrAction('address', addressForm)
                        }}
                        style={{ display: "grid", gap: "8px", marginTop: "8px" }}
                      >
                        <input
                          type="text"
                          required
                          minLength={3}
                          placeholder="Address line 1"
                          value={addressForm.line1}
                          onChange={(e) => setAddressForm({ ...addressForm, line1: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <input
                          type="text"
                          required
                          placeholder="Landmark"
                          value={addressForm.landmark}
                          onChange={(e) => setAddressForm({ ...addressForm, landmark: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <input
                          type="text"
                          required
                          minLength={2}
                          placeholder="City"
                          value={addressForm.city}
                          onChange={(e) => setAddressForm({ ...addressForm, city: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <input
                          type="text"
                          required
                          minLength={6}
                          maxLength={6}
                          pattern="\d{6}"
                          placeholder="6-digit Pincode"
                          value={addressForm.pincode}
                          onChange={(e) => setAddressForm({ ...addressForm, pincode: e.target.value })}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <button
                          type="submit"
                          disabled={actionLoading}
                          style={{ padding: "7px 12px", borderRadius: "6px", border: "none", background: "#2563eb", color: "#fff", cursor: "pointer" }}
                        >
                          {actionLoading ? "Updating..." : "Confirm Address Update"}
                        </button>
                      </form>
                    )}

                    {activeAction === 'rto' && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          executeNdrAction('rto', { reason: rtoReason })
                        }}
                        style={{ display: "grid", gap: "8px", marginTop: "8px" }}
                      >
                        <input
                          type="text"
                          required
                          minLength={3}
                          placeholder="RTO reason"
                          value={rtoReason}
                          onChange={(e) => setRtoReason(e.target.value)}
                          style={{ padding: "6px 8px", borderRadius: "4px", border: "1px solid #cbd5e1" }}
                        />
                        <button
                          type="submit"
                          disabled={actionLoading}
                          style={{ padding: "7px 12px", borderRadius: "6px", border: "none", background: "#dc2626", color: "#fff", cursor: "pointer" }}
                        >
                          {actionLoading ? "Marking RTO..." : "Confirm Mark RTO"}
                        </button>
                      </form>
                    )}
                  </section>
                  )
                )}

                {selectedShipment.address && (
                  <section
                    style={{
                      padding: "14px",
                      background: "#f9fafb",
                      borderRadius: "8px",
                      border: "1px solid #e5e7eb",
                    }}
                  >
                    <strong style={{ fontSize: "13px", color: "#4b5563" }}>
                      DELIVERY ADDRESS
                    </strong>

                    <p style={{ margin: "10px 0 4px" }}>
                      {[
                        selectedShipment.address.line1,
                        selectedShipment.address.line2,
                      ]
                        .filter(Boolean)
                        .join(", ") || "Address not available"}
                    </p>

                    <p style={{ margin: "4px 0", color: "#4b5563" }}>
                      {[
                        selectedShipment.address.city,
                        selectedShipment.address.state,
                        selectedShipment.address.pincode,
                      ]
                        .filter(Boolean)
                        .join(", ")}
                    </p>
                  </section>
                )}

                {(() => {
                  const tmsTimeline = Array.isArray(selectedShipment.timeline)
                    ? selectedShipment.timeline.map((ev) => ({
                        source: 'TMS',
                        event: ev.event || 'Shipment update',
                        detail: ev.detail || 'No additional details',
                        at: ev.at || '',
                      }))
                    : []
                  const appTimeline = Array.isArray(localEvents)
                    ? localEvents.map((ev) => ({
                        source: `APP (${ev.actor || 'system'})`,
                        event: ev.event_type || 'Local event',
                        detail: ev.detail || '',
                        at: ev.created_at || '',
                      }))
                    : []
                  const mergedTimeline = [...tmsTimeline, ...appTimeline].sort((a, b) => {
                    const ta = a.at ? Date.parse(a.at) : Number.NaN
                    const tb = b.at ? Date.parse(b.at) : Number.NaN
                    const aValid = !Number.isNaN(ta)
                    const bValid = !Number.isNaN(tb)
                    if (aValid && bValid) return ta - tb
                    if (aValid && !bValid) return -1
                    if (!aValid && bValid) return 1
                    return 0
                  })

                  return (
                    <section
                      style={{
                        padding: "14px",
                        background: "#f9fafb",
                        borderRadius: "8px",
                        border: "1px solid #e5e7eb",
                      }}
                    >
                      <strong style={{ fontSize: "13px", color: "#4b5563" }}>
                        COMPLETE SHIPMENT TIMELINE ({mergedTimeline.length})
                      </strong>

                      {mergedTimeline.length === 0 ? (
                        <p>No timeline events available.</p>
                      ) : (
                        <div
                          style={{
                            display: "grid",
                            gap: "16px",
                            marginTop: "16px",
                          }}
                        >
                          {mergedTimeline.map((event, index) => (
                            <div
                              key={`${event.source}-${event.at || "event"}-${index}`}
                              style={{
                                display: "flex",
                                gap: "12px",
                                alignItems: "flex-start",
                              }}
                            >
                              <div
                                style={{
                                  width: "10px",
                                  height: "10px",
                                  minWidth: "10px",
                                  marginTop: "5px",
                                  borderRadius: "50%",
                                  background: event.source === 'TMS' ? "#2563eb" : "#0d9488",
                                }}
                              />

                              <div>
                                <strong style={{ fontSize: "13px" }}>
                                  [{event.source}] {event.event.replaceAll("_", " ")}
                                </strong>

                                <p
                                  style={{
                                    margin: "4px 0",
                                    color: "#4b5563",
                                    fontSize: "13px",
                                  }}
                                >
                                  {event.detail || "No additional details"}
                                </p>

                                <small style={{ color: "#6b7280" }}>
                                  {formatDate(event.at)}
                                </small>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </section>
                  )
                })()}
              </div>
            )}
          </section>
        </div>
      )}

    </div>
  )
}

export default NDRManagement
