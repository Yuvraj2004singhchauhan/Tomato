// Backend origin. Empty for local dev or when Django serves this build.
// On Vercel set VITE_API_BASE_URL to the Render backend URL, for example
// https://tomato-live-api.onrender.com
export const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')

export function apiUrl(path) {
  if (!API_BASE || /^https?:\/\//i.test(path)) return path
  return `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`
}

export async function api(path, { method = 'GET', token, body, headers = {} } = {}) {
  const opts = { method, headers: { ...headers } }
  if (token) opts.headers.Authorization = `Bearer ${token}`
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(apiUrl(path), opts)
  } catch (e) {
    throw new Error('Network error. Check that the server is running.')
  }
  let data = null
  const text = await res.text()
  try {
    data = text ? JSON.parse(text) : null
  } catch (e) {
    data = null
  }
  if (!res.ok) {
    const err = new Error(data?.error?.message || `Request failed (${res.status})`)
    err.status = res.status
    err.code = data?.error?.code
    err.details = data?.error?.details
    throw err
  }
  return data
}

export function fmtTime(value) {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function fmtMoney(value) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

export const STATUS_LABEL = {
  PLACED: 'Placed',
  ACCEPTED: 'Accepted',
  READY: 'Ready for pickup',
  PICKED_UP: 'Picked up',
  DELIVERED: 'Delivered',
  CANCELLED: 'Cancelled',
}
