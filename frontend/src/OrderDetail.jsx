import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api, apiUrl, fmtMoney, fmtTime, STATUS_LABEL } from './api.js'
import MapView from './MapView.jsx'

const FLOW = ['PLACED', 'ACCEPTED', 'READY', 'PICKED_UP', 'DELIVERED']
const STEP_LABEL = { PLACED: 'Placed', ACCEPTED: 'Accepted', READY: 'Ready', PICKED_UP: 'Picked up', DELIVERED: 'Delivered' }

export default function OrderDetail({ orderId, token, user, isDemo, onChanged }) {
  const [order, setOrder] = useState(null)
  const [live, setLive] = useState(false)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [messages, setMessages] = useState([])
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const esRef = useRef(null)

  const refresh = useCallback(async () => {
    if (!orderId) return
    try {
      const data = await api(`/api/orders/${orderId}`, { token })
      setOrder(data)
    } catch (e) {
      setError(e.message)
    }
  }, [orderId, token])

  useEffect(() => {
    if (!orderId) {
      setOrder(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError('')
    setMessages([])
    setOrder(null)
    refresh().finally(() => !cancelled && setLoading(false))

    if (esRef.current) esRef.current.close()
    const es = new EventSource(apiUrl(`/api/orders/${orderId}/track?token=${encodeURIComponent(token)}`))
    esRef.current = es
    es.onopen = () => !cancelled && setLive(true)
    es.onmessage = (event) => {
      if (cancelled) return
      try {
        const s = JSON.parse(event.data)
        setLive(true)
        if (['DELIVERED', 'CANCELLED'].includes(s.status)) {
          es.close()
          setLive(false)
        }
        setOrder((prev) => ({
          ...(prev || {}),
          id: prev?.id || s.order_id,
          status: s.status,
          payment_status: s.payment_status,
          total: s.total,
          rider_id: s.rider_id,
          rider: s.rider,
          rider_location: s.rider_location,
          restaurant: s.restaurant || prev?.restaurant,
          delivery_lat: s.destination?.lat ?? prev?.delivery_lat,
          delivery_lng: s.destination?.lng ?? prev?.delivery_lng,
          eta_seconds: s.eta_seconds,
          eta_minutes: s.eta_minutes,
          eta_at: s.eta_at,
          eta_basis: s.eta_basis,
          live_timestamp: s.timestamp,
        }))
      } catch (e) {
        // ignore malformed event
      }
    }
    es.addEventListener('done', () => {
      es.close()
      if (!cancelled) setLive(false)
    })
    es.onerror = () => {
      if (!cancelled) setLive(false)
    }
    return () => {
      cancelled = true
      es.close()
      if (esRef.current === es) esRef.current = null
    }
  }, [orderId, token, refresh])

  if (!orderId) {
    return (
      <div className="panel detail-empty">
        <div className="empty-illustration">🍅</div>
        <h3>Select an order</h3>
        <p>Choose an order on the left to see live rider location, ETA, and actions.</p>
      </div>
    )
  }

  if (!order) {
    return (
      <div className="panel detail-empty">
        <div className="spinner" />
        <p>{error || (loading ? 'Loading order…' : 'Order not available.')}</p>
      </div>
    )
  }

  async function act(newStatus) {
    setBusy(newStatus)
    setError('')
    try {
      await api(`/api/orders/${order.id}/status`, { method: 'POST', token, body: { status: newStatus } })
      await refresh()
      onChanged?.()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }

  async function payDemo() {
    setBusy('PAY')
    setError('')
    try {
      await api('/api/eval/pay', { method: 'POST', body: { order_id: order.id } })
      await refresh()
      onChanged?.()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }

  async function ask(text) {
    const q = (text ?? question).trim()
    if (!q) return
    setAsking(true)
    setError('')
    setQuestion('')
    setMessages((m) => [...m, { role: 'user', text: q }])
    try {
      const res = await api('/api/support/ask', {
        method: 'POST',
        token,
        body: { message: q, order_id: order.id },
      })
      setMessages((m) => [
        ...m,
        { role: 'bot', text: res.answer, tools: res.tool_calls || [], delay: res.delay },
      ])
    } catch (e) {
      setMessages((m) => [...m, { role: 'bot', text: `Error: ${e.message}`, tools: [] }])
    } finally {
      setAsking(false)
    }
  }

  const isCustomer = user.role === 'customer'
  const isRestaurant = user.role === 'restaurant'
  const isRider = user.role === 'rider'
  const isAssignedRider = isRider && order.rider_id && order.rider_id === user.rider_id
  const paid = order.payment_status === 'paid'
  const terminal = ['DELIVERED', 'CANCELLED'].includes(order.status)
  const activeIndex = FLOW.indexOf(order.status)

  return (
    <div className="panel detail-panel">
      <div className="detail-head">
        <div>
          <div className="eyebrow">Order</div>
          <h2 className="mono-id">#{order.id.slice(0, 8)}</h2>
          <div className="subline">
            {order.restaurant?.name} → {order.customer?.name || 'Customer'}
          </div>
        </div>
        <div className="detail-head-right">
          <span className={`status-pill status-${order.status.toLowerCase()}`}>
            {STATUS_LABEL[order.status] || order.status}
          </span>
          <span className={`live-pill ${live && !terminal ? 'on' : 'off'}`}>
            <i className="live-dot" /> {terminal ? 'Final' : live ? 'Live' : 'Connecting…'}
          </span>
        </div>
      </div>

      {order.status === 'CANCELLED' ? (
        <div className="timeline cancelled"><span>Order cancelled</span></div>
      ) : (
        <div className="timeline">
          {FLOW.map((step, i) => (
            <div key={step} className={`step ${i <= activeIndex ? 'done' : ''} ${i === activeIndex ? 'current' : ''}`}>
              <div className="step-dot">{i < activeIndex ? '✓' : i + 1}</div>
              <div className="step-label">{STEP_LABEL[step]}</div>
            </div>
          ))}
        </div>
      )}

      <div className="metric-grid">
        <div className="metric">
          <span>Total</span>
          <strong>{fmtMoney(order.total)}</strong>
        </div>
        <div className="metric">
          <span>Payment</span>
          <strong className={paid ? 'good' : 'warn'}>{paid ? 'Paid' : order.payment_status}</strong>
        </div>
        <div className="metric">
          <span>ETA</span>
          <strong>
            {terminal
              ? '—'
              : order.eta_seconds != null
                ? `${Math.max(1, Math.round(order.eta_seconds / 60))} min`
                : '—'}
          </strong>
          {!terminal && order.eta_at && <small>by {fmtTime(order.eta_at)}</small>}
        </div>
        <div className="metric">
          <span>Rider</span>
          <strong>{order.rider?.name || 'Not assigned'}</strong>
          {order.rider && (
            <small className={order.rider.online ? 'good' : ''}>
              {order.rider.online ? 'online' : 'offline'} · capacity {order.rider.capacity}
            </small>
          )}
        </div>
      </div>

      <MapView order={order} />
      {order.rider_location && (
        <div className="coords-line">
          Rider at {Number(order.rider_location.lat).toFixed(4)}, {Number(order.rider_location.lng).toFixed(4)} · pinged{' '}
          {fmtTime(order.rider_location.last_seen)}
        </div>
      )}

      {error && <div className="alert error">{error}</div>}

      <div className="action-row">
        {isCustomer && !paid && order.status === 'PLACED' && (
          isDemo ? (
            <button className="btn primary" onClick={payDemo} disabled={busy === 'PAY'}>
              {busy === 'PAY' ? 'Paying…' : 'Pay now (demo webhook)'}
            </button>
          ) : (
            <span className="hint">Waiting for payment webhook.</span>
          )
        )}
        {isRestaurant && order.status === 'PLACED' && (
          <button className="btn primary" onClick={() => act('ACCEPTED')} disabled={!!busy || !paid}>
            {busy === 'ACCEPTED' ? 'Accepting…' : 'Accept order'}
          </button>
        )}
        {isRestaurant && order.status === 'ACCEPTED' && (
          <button className="btn primary" onClick={() => act('READY')} disabled={!!busy}>
            {busy === 'READY' ? 'Saving…' : 'Mark ready for pickup'}
          </button>
        )}
        {isAssignedRider && order.status === 'READY' && (
          <button className="btn primary" onClick={() => act('PICKED_UP')} disabled={!!busy}>
            {busy === 'PICKED_UP' ? 'Saving…' : 'Mark picked up'}
          </button>
        )}
        {isAssignedRider && order.status === 'PICKED_UP' && (
          <button className="btn primary" onClick={() => act('DELIVERED')} disabled={!!busy}>
            {busy === 'DELIVERED' ? 'Saving…' : 'Mark delivered'}
          </button>
        )}
        {isCustomer && ['PLACED', 'ACCEPTED'].includes(order.status) && !order.rider_id && (
          <button className="btn ghost danger" onClick={() => act('CANCELLED')} disabled={!!busy}>
            Cancel order
          </button>
        )}
        {isRestaurant && ['PLACED', 'ACCEPTED', 'READY'].includes(order.status) && (
          <button className="btn ghost danger" onClick={() => act('CANCELLED')} disabled={!!busy}>
            Cancel order
          </button>
        )}
        {order.status === 'PLACED' && !paid && isRestaurant && (
          <span className="hint">Payment is required before accepting.</span>
        )}
      </div>

      <div className="support-box">
        <div className="support-head">
          <h3>Support assistant</h3>
          <span className="grounded-tag">grounded in live order data</span>
        </div>
        <div className="chat">
          {messages.length === 0 && (
            <div className="chat-empty">Ask about this order. Answers use real status, rider, and delay data.</div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`bubble ${m.role}`}>
              <div>{m.text}</div>
              {m.tools?.length > 0 && (
                <div className="tool-row">
                  {m.tools.map((t, j) => (
                    <span key={j} className="tool-chip">
                      {t.tool}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
          {asking && <div className="bubble bot muted">Thinking through order tools…</div>}
        </div>
        <div className="quick-asks">
          {['Where is my order?', 'Why is it late?'].map((q) => (
            <button key={q} className="chip-btn" onClick={() => ask(q)} disabled={asking}>
              {q}
            </button>
          ))}
        </div>
        <form
          className="chat-form"
          onSubmit={(e) => {
            e.preventDefault()
            ask()
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask where is my order? why is it late?"
          />
          <button className="btn primary" disabled={asking || !question.trim()}>
            Send
          </button>
        </form>
      </div>
    </div>
  )
}
