import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, apiUrl, fmtMoney, fmtTime, STATUS_LABEL } from './api.js'
import OrderDetail from './OrderDetail.jsx'

const SESSION_KEY = 'tomato_session_v1'
const DEMO_KEY = 'tomato_demo_v1'

function loadJson(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || 'null')
  } catch (e) {
    return null
  }
}

function StatusPill({ status }) {
  return <span className={`status-pill status-${(status || '').toLowerCase()}`}>{STATUS_LABEL[status] || status}</span>
}

function OrdersPanel({ orders, selectedId, onSelect, loading }) {
  return (
    <div className="panel orders-panel">
      <div className="panel-head">
        <h3>Orders</h3>
        <span className="count-badge">{orders.length}</span>
      </div>
      {loading && orders.length === 0 ? (
        <div className="spinner-wrap"><div className="spinner" /></div>
      ) : orders.length === 0 ? (
        <div className="empty-note">No orders yet.</div>
      ) : (
        <div className="order-list">
          {orders.map((o) => (
            <button
              key={o.id}
              className={`order-card ${selectedId === o.id ? 'selected' : ''}`}
              onClick={() => onSelect(o.id)}
            >
              <div className="order-card-top">
                <span className="mono-id">#{o.id.slice(0, 8)}</span>
                <StatusPill status={o.status} />
              </div>
              <div className="order-card-mid">
                <span className="rest-name">{o.restaurant?.name || 'Restaurant'}</span>
                <span className="money">{fmtMoney(o.total)}</span>
              </div>
              <div className="order-card-bottom">
                <span>{o.rider ? `Rider ${o.rider.name}` : 'No rider yet'}</span>
                <span className={`pay-dot ${o.payment_status === 'paid' ? 'paid' : ''}`}>
                  {o.payment_status === 'paid' ? 'Paid' : 'Unpaid'}
                </span>
              </div>
              {o.status !== 'DELIVERED' && o.status !== 'CANCELLED' && o.eta_minutes != null && (
                <div className="card-eta">ETA {Math.max(1, Math.round(o.eta_minutes))} min</div>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function NewOrderForm({ token, onCreated }) {
  const [restaurants, setRestaurants] = useState([])
  const [restaurantId, setRestaurantId] = useState('')
  const [itemName, setItemName] = useState('Margherita pizza')
  const [total, setTotal] = useState('18.50')
  const [notes, setNotes] = useState('')
  const [lat, setLat] = useState('12.9770')
  const [lng, setLng] = useState('77.5860')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    api('/api/restaurants')
      .then((d) => {
        const list = d.restaurants || []
        setRestaurants(list)
        if (list.length && !restaurantId) setRestaurantId(list[0].id)
      })
      .catch((e) => setError(e.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function submit(e) {
    e.preventDefault()
    setError('')
    if (!restaurantId) {
      setError('No restaurant is available yet. Register a restaurant first.')
      return
    }
    const amount = Number(total)
    if (!Number.isFinite(amount) || amount < 0) {
      setError('Enter a valid total.')
      return
    }
    setBusy(true)
    try {
      const key = (crypto.randomUUID && crypto.randomUUID()) || `web-${Date.now()}-${Math.random()}`
      const order = await api('/api/orders', {
        method: 'POST',
        token,
        headers: { 'Idempotency-Key': key },
        body: {
          restaurant_id: restaurantId,
          total: amount,
          items: [{ name: itemName || 'Meal', price: amount, qty: 1 }],
          notes,
          delivery_lat: Number(lat),
          delivery_lng: Number(lng),
        },
      })
      onCreated(order)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="panel new-order" onSubmit={submit}>
      <div className="panel-head">
        <h3>New order</h3>
      </div>
      {error && <div className="alert error">{error}</div>}
      <label>
        Restaurant
        <select value={restaurantId} onChange={(e) => setRestaurantId(e.target.value)}>
          {restaurants.length === 0 && <option value="">No restaurants</option>}
          {restaurants.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </label>
      <div className="form-row">
        <label>
          Item
          <input value={itemName} onChange={(e) => setItemName(e.target.value)} />
        </label>
        <label className="total-field">
          Total ($)
          <input value={total} onChange={(e) => setTotal(e.target.value)} inputMode="decimal" />
        </label>
      </div>
      <div className="form-row">
        <label>
          Drop-off lat
          <input value={lat} onChange={(e) => setLat(e.target.value)} inputMode="decimal" />
        </label>
        <label>
          Drop-off lng
          <input value={lng} onChange={(e) => setLng(e.target.value)} inputMode="decimal" />
        </label>
      </div>
      <label>
        Notes
        <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Ring the bell" />
      </label>
      <button className="btn primary full" disabled={busy}>
        {busy ? 'Placing order…' : 'Place order'}
      </button>
    </form>
  )
}

function RiderPanel({ token, onAccepted }) {
  const [rider, setRider] = useState(null)
  const [offers, setOffers] = useState([])
  const [autoDrive, setAutoDrive] = useState(false)
  const [error, setError] = useState('')
  const [busyOffer, setBusyOffer] = useState('')
  const locRef = useRef({ lat: 12.9716, lng: 77.5946 })
  const riderRef = useRef(null)
  const pingedRef = useRef(null)

  const refresh = useCallback(async () => {
    try {
      let r = riderRef.current
      if (!r) {
        // Load the rider profile once; later polls use the offers response.
        const me = await api('/api/riders/me', { token })
        r = me.rider
        riderRef.current = r
        setRider(r)
        if (r.lat != null && r.lng != null) locRef.current = { lat: r.lat, lng: r.lng }
      }
      if (!r?.id) return null
      const o = await api(`/api/riders/${r.id}/offers`, { token })
      if (o.rider) {
        r = o.rider
        riderRef.current = r
        setRider(r)
      }
      setOffers(o.offers || [])
      return r
    } catch (e) {
      setError(e.message)
      return null
    }
  }, [token])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, 2000)
    return () => clearInterval(t)
  }, [refresh])

  // Opening the rider console puts the rider online with a first location ping.
  // Later polls keep the rider online; auto-drive moves the position.
  useEffect(() => {
    if (!rider?.id || pingedRef.current === rider.id) return
    pingedRef.current = rider.id
    const p = locRef.current
    api(`/api/riders/${rider.id}/location`, {
      method: 'POST',
      token,
      body: { lat: Number(p.lat), lng: Number(p.lng) },
    }).catch(() => {})
  }, [rider?.id, token])

  // Auto-drive moves the rider toward the current order destination, for live SSE demos.
  useEffect(() => {
    if (!autoDrive) return
    const t = setInterval(async () => {
      const r = riderRef.current || (await refresh())
      if (!r) return
      try {
        const list = await api('/api/orders', { token })
        const orders = list.orders || []
        const active = orders.find((o) => ['READY', 'PICKED_UP'].includes(o.status))
        let target = null
        if (active) {
          target =
            active.status === 'PICKED_UP'
              ? { lat: active.delivery_lat ?? active.customer?.lat, lng: active.delivery_lng ?? active.customer?.lng }
              : { lat: active.restaurant?.lat, lng: active.restaurant?.lng }
        }
        const cur = locRef.current
        if (target && target.lat != null) {
          locRef.current = {
            lat: cur.lat + (target.lat - cur.lat) * 0.22,
            lng: cur.lng + (target.lng - cur.lng) * 0.22,
          }
        } else {
          // No active order: small orbit around the base point.
          const angle = Date.now() / 900
          locRef.current = {
            lat: 12.9716 + 0.006 * Math.sin(angle),
            lng: 77.5946 + 0.006 * Math.cos(angle),
          }
        }
        const p = locRef.current
        await api(`/api/riders/${r.id}/location`, {
          method: 'POST',
          token,
          body: { lat: Number(p.lat.toFixed(6)), lng: Number(p.lng.toFixed(6)) },
        })
      } catch (e) {
        // ignore transient errors in demo loop
      }
    }, 2000)
    return () => clearInterval(t)
  }, [autoDrive, refresh, token])

  async function accept(offer) {
    if (!rider) return
    setBusyOffer(offer.offer_id)
    setError('')
    try {
      const res = await api(`/api/riders/${rider.id}/offers/${offer.offer_id}/accept`, {
        method: 'POST',
        token,
        body: {},
      })
      setOffers((list) => list.filter((o) => o.offer_id !== offer.offer_id))
      onAccepted?.(res.order?.id || res.id, res)
      refresh()
    } catch (e) {
      setError(e.message)
      refresh()
    } finally {
      setBusyOffer('')
    }
  }

  async function manualPing() {
    if (!rider) return
    const p = locRef.current
    try {
      await api(`/api/riders/${rider.id}/location`, {
        method: 'POST',
        token,
        body: { lat: p.lat, lng: p.lng },
      })
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div className="panel rider-panel">
      <div className="panel-head">
        <h3>Rider console</h3>
        <span className={`live-pill ${rider?.online ? 'on' : 'off'}`}>
          <i className="live-dot" /> {rider?.online ? 'Online' : 'Offline'}
        </span>
      </div>
      {error && <div className="alert error">{error}</div>}
      <div className="rider-status">
        <div>
          <strong>{rider?.name || 'Rider'}</strong>
          <div className="subline">
            {rider?.lat != null ? `${Number(rider.lat).toFixed(4)}, ${Number(rider.lng).toFixed(4)}` : 'No location yet'}
          </div>
        </div>
        <div className="rider-controls">
          <button className="btn small ghost" onClick={manualPing}>
            Ping location
          </button>
          <button
            className={`btn small ${autoDrive ? 'primary' : 'ghost'}`}
            onClick={() => setAutoDrive((v) => !v)}
          >
            {autoDrive ? 'Auto-drive on' : 'Auto-drive off'}
          </button>
        </div>
      </div>
      <div className="offers-head">
        <span>Live offers</span>
        <span className="count-badge">{offers.length}</span>
      </div>
      {offers.length === 0 ? (
        <div className="empty-note">
          No offers right now. Turn on auto-drive and keep the app open while orders become ready.
        </div>
      ) : (
        offers.map((offer) => (
          <div className="offer-card" key={offer.offer_id}>
            <div className="offer-top">
              <span className="rest-name">{offer.restaurant?.name || 'Restaurant'}</span>
              <span className="money">{fmtMoney(offer.total)}</span>
            </div>
            <div className="offer-sub">
              Order #{offer.order_id.slice(0, 8)} · expires in {offer.expires_in_seconds}s
            </div>
            <button className="btn primary full" onClick={() => accept(offer)} disabled={busyOffer === offer.offer_id}>
              {busyOffer === offer.offer_id ? 'Accepting…' : 'Accept offer'}
            </button>
          </div>
        ))
      )}
    </div>
  )
}

function OpsPanel({ token }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api('/api/ops/delay-reasons?limit=50', { token })
      .then(setData)
      .catch((e) => setError(e.message))
  }, [token])
  return (
    <div className="panel ops-panel">
      <div className="panel-head">
        <h3>Ops · delay classification</h3>
      </div>
      {error && <div className="alert error">{error}</div>}
      {!data ? (
        <div className="spinner-wrap"><div className="spinner" /></div>
      ) : (
        <>
          <div className="metric-grid compact">
            <div className="metric"><span>Orders</span><strong>{data.count}</strong></div>
            <div className="metric"><span>Late</span><strong>{data.late_count}</strong></div>
          </div>
          <div className="summary-row">
            {Object.entries(data.summary || {}).map(([k, v]) => (
              <span className="tool-chip" key={k}>{k.replaceAll('_', ' ')}: {v}</span>
            ))}
          </div>
          <div className="delay-list">
            {(data.delays || []).slice(0, 12).map((d) => (
              <div className="delay-row" key={d.order_id}>
                <span className="mono-id">#{d.order_id.slice(0, 8)}</span>
                <span className="subline">{d.primary_reason.replaceAll('_', ' ')}</span>
                <span className={`pay-dot ${d.is_late ? 'unpaid' : 'paid'}`}>{d.is_late ? 'late' : 'on time'}</span>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

function Landing({ onSession, onDemo }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({
    email: '',
    password: '',
    name: '',
    role: 'customer',
    restaurant_name: '',
    capacity: '2',
    lat: '12.9716',
    lng: '77.5946',
  })
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  function set(key, value) {
    setForm((f) => ({ ...f, [key]: value }))
  }

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy('auth')
    try {
      if (mode === 'login') {
        const res = await api('/api/auth/login', {
          method: 'POST',
          body: { email: form.email, password: form.password },
        })
        onSession({ token: res.token, user: res.user })
      } else {
        const body = {
          email: form.email,
          password: form.password,
          name: form.name,
          role: form.role,
          lat: Number(form.lat),
          lng: Number(form.lng),
        }
        if (form.role === 'restaurant') body.restaurant_name = form.restaurant_name
        if (form.role === 'rider') body.capacity = Number(form.capacity)
        const res = await api('/api/auth/register', { method: 'POST', body })
        onSession({ token: res.token, user: res.user })
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy('')
    }
  }

  async function startDemo() {
    setError('')
    setBusy('demo')
    try {
      const actors = await api('/api/eval/actors', {
        method: 'POST',
        body: {
          riders: 2,
          restaurants: 1,
          customers: 1,
          near: { lat: 12.9716, lng: 77.5946 },
          rider_capacity: 2,
        },
      })
      const out = []
      const cust = actors.customers[0]
      if (cust) {
        const me = await api('/api/auth/me', { token: cust.token })
        out.push({ role: 'customer', label: 'Customer', token: cust.token, user: me.user, actorId: me.customer?.id })
      }
      const rest = actors.restaurants[0]
      if (rest) {
        const me = await api('/api/auth/me', { token: rest.token })
        out.push({ role: 'restaurant', label: 'Restaurant', token: rest.token, user: me.user, actorId: rest.id })
      }
      actors.riders.forEach((r, i) => {
        out.push({
          role: 'rider',
          label: `Rider ${i + 1}`,
          token: r.token,
          user: { id: r.id, name: `Rider ${i + 1}`, role: 'rider', rider_id: r.id, capacity: r.capacity },
          actorId: r.id,
        })
      })
      if (!out.length) throw new Error('No demo actors were created.')
      onDemo(out)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="landing">
      <header className="landing-nav">
        <div className="brand">
          <span className="brand-mark">🍅</span>
          <span>Tomato <em>Live</em></span>
        </div>
        <div className="nav-links">
          <a href={apiUrl('/docs/')} target="_blank" rel="noreferrer">API docs</a>
        </div>
      </header>

      <main className="hero">
        <section className="hero-copy">
          <div className="tagline-pill">Order dispatch · live tracking · grounded support</div>
          <h1>From kitchen to doorstep, <span>live</span>.</h1>
          <p>
            Tomato Live dispatches each order to the nearest free rider, streams the rider&apos;s position and ETA over
            live events, verifies payments with signed webhooks, and answers customer questions from real order data.
          </p>
          <div className="feature-row">
            <div className="feature"><strong>Nearest rider</strong><span>30s offer timeout, race-safe accepts</span></div>
            <div className="feature"><strong>Live SSE map</strong><span>ETA updates as riders move</span></div>
            <div className="feature"><strong>AI support</strong><span>Tool calls on real order data</span></div>
          </div>
          <div className="demo-callout">
            <div>
              <strong>Try the full flow in 30 seconds</strong>
              <p>Creates 1 customer, 1 restaurant, 2 riders. Switch actors from the top bar.</p>
            </div>
            <button className="btn primary" onClick={startDemo} disabled={busy === 'demo'}>
              {busy === 'demo' ? 'Preparing demo…' : 'Start live demo'}
            </button>
          </div>
        </section>

        <section className="auth-card panel">
          <div className="auth-tabs">
            <button className={mode === 'login' ? 'active' : ''} onClick={() => setMode('login')}>Log in</button>
            <button className={mode === 'register' ? 'active' : ''} onClick={() => setMode('register')}>Create account</button>
          </div>
          {error && <div className="alert error">{error}</div>}
          <form onSubmit={submit} className="auth-form">
            <label>
              Email
              <input type="email" required value={form.email} onChange={(e) => set('email', e.target.value)} placeholder="you@example.com" />
            </label>
            <label>
              Password
              <input type="password" required minLength={6} value={form.password} onChange={(e) => set('password', e.target.value)} placeholder="At least 6 characters" />
            </label>
            {mode === 'register' && (
              <>
                <label>
                  Name
                  <input value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="Your name" />
                </label>
                <label>
                  Role
                  <select value={form.role} onChange={(e) => set('role', e.target.value)}>
                    <option value="customer">Customer</option>
                    <option value="restaurant">Restaurant</option>
                    <option value="rider">Rider</option>
                  </select>
                </label>
                {form.role === 'restaurant' && (
                  <label>
                    Restaurant name
                    <input value={form.restaurant_name} onChange={(e) => set('restaurant_name', e.target.value)} placeholder="Tomato Kitchen" />
                  </label>
                )}
                {form.role === 'rider' && (
                  <label>
                    Order capacity
                    <input type="number" min="1" max="10" value={form.capacity} onChange={(e) => set('capacity', e.target.value)} />
                  </label>
                )}
                {form.role !== 'rider' && (
                  <div className="form-row">
                    <label>
                      Lat
                      <input value={form.lat} onChange={(e) => set('lat', e.target.value)} />
                    </label>
                    <label>
                      Lng
                      <input value={form.lng} onChange={(e) => set('lng', e.target.value)} />
                    </label>
                  </div>
                )}
              </>
            )}
            <button className="btn primary full" disabled={!!busy}>
              {busy === 'auth' ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}
            </button>
          </form>
          <p className="auth-note">
            New customers should pay through the signed webhook, or start the demo to pay with one click.
          </p>
        </section>
      </main>
    </div>
  )
}

function Dashboard({ token, user, demoActors, activeLabel, onSwitchActor, onLogout }) {
  const [orders, setOrders] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const loadOrders = useCallback(async () => {
    try {
      const data = await api('/api/orders', { token })
      setOrders(data.orders || [])
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    setOrders([])
    setSelectedId(null)
    setLoading(true)
    loadOrders()
    const t = setInterval(loadOrders, 2500)
    return () => clearInterval(t)
  }, [loadOrders])

  useEffect(() => {
    if (!selectedId && orders.length) setSelectedId(orders[0].id)
  }, [orders, selectedId])

  const onCreated = (order) => {
    setOrders((list) => [order, ...list])
    setSelectedId(order.id)
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">🍅</span>
          <span>Tomato <em>Live</em></span>
        </div>
        {demoActors && demoActors.length > 0 && (
          <div className="actor-switch" role="tablist" aria-label="Demo actors">
            {demoActors.map((a) => (
              <button
                key={a.label}
                className={a.label === activeLabel ? 'active' : ''}
                onClick={() => onSwitchActor(a)}
              >
                {a.label}
              </button>
            ))}
          </div>
        )}
        <div className="topbar-right">
          <div className="who">
            <span className="role-badge">{user.role}</span>
            <span className="who-name">{user.name || user.email}</span>
          </div>
          <button className="btn small ghost" onClick={onLogout}>Sign out</button>
        </div>
      </header>

      {error && <div className="alert error top-alert">{error}</div>}

      <main className="workspace">
        <div className="left-col">
          {user.role === 'customer' && (
            <NewOrderForm token={token} onCreated={onCreated} />
          )}
          {user.role === 'rider' && (
            <RiderPanel
              token={token}
              onAccepted={(orderId) => {
                setSelectedId(orderId)
                loadOrders()
              }}
            />
          )}
          {user.role === 'admin' && <OpsPanel token={token} />}
          {user.role !== 'rider' && (
            <OrdersPanel
              orders={orders}
              selectedId={selectedId}
              onSelect={setSelectedId}
              loading={loading}
            />
          )}
          {user.role === 'rider' && (
            <OrdersPanel
              orders={orders}
              selectedId={selectedId}
              onSelect={setSelectedId}
              loading={loading}
            />
          )}
        </div>
        <div className="right-col">
          <OrderDetail
            orderId={selectedId}
            token={token}
            user={user}
            isDemo={!!(demoActors && demoActors.length)}
            onChanged={loadOrders}
          />
        </div>
      </main>
    </div>
  )
}

export default function App() {
  const [session, setSession] = useState(() => loadJson(SESSION_KEY))
  const [demoActors, setDemoActors] = useState(() => loadJson(DEMO_KEY) || [])
  const [activeIdx, setActiveIdx] = useState(0)

  const active = useMemo(() => {
    if (demoActors && demoActors.length > 0) {
      return demoActors[Math.min(activeIdx, demoActors.length - 1)]
    }
    return session
  }, [demoActors, activeIdx, session])

  function saveSession(s) {
    setDemoActors([])
    localStorage.removeItem(DEMO_KEY)
    setActiveIdx(0)
    setSession(s)
    localStorage.setItem(SESSION_KEY, JSON.stringify(s))
  }

  function saveDemo(actors) {
    localStorage.removeItem(SESSION_KEY)
    setSession(null)
    setDemoActors(actors)
    setActiveIdx(0)
    localStorage.setItem(DEMO_KEY, JSON.stringify(actors))
  }

  function logout() {
    localStorage.removeItem(SESSION_KEY)
    localStorage.removeItem(DEMO_KEY)
    setSession(null)
    setDemoActors([])
    setActiveIdx(0)
  }

  if (!active) {
    return <Landing onSession={saveSession} onDemo={saveDemo} />
  }

  return (
    <Dashboard
      key={active.token}
      token={active.token}
      user={active.user}
      demoActors={demoActors}
      activeLabel={active.label}
      onSwitchActor={(a) => setActiveIdx(demoActors.findIndex((x) => x.label === a.label))}
      onLogout={logout}
    />
  )
}
