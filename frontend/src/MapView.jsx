import React from 'react'

function project(points, width, height, pad) {
  const lats = points.map((p) => p.lat)
  const lngs = points.map((p) => p.lng)
  let minLat = Math.min(...lats), maxLat = Math.max(...lats)
  let minLng = Math.min(...lngs), maxLng = Math.max(...lngs)
  // Keep a minimum span so a single point or close points still render nicely.
  const span = 0.012
  if (maxLat - minLat < span) {
    const c = (maxLat + minLat) / 2
    minLat = c - span / 2
    maxLat = c + span / 2
  }
  if (maxLng - minLng < span * 1.3) {
    const c = (maxLng + minLng) / 2
    minLng = c - (span * 1.3) / 2
    maxLng = c + (span * 1.3) / 2
  }
  return (p) => ({
    x: pad + ((p.lng - minLng) / (maxLng - minLng)) * (width - pad * 2),
    y: height - pad - ((p.lat - minLat) / (maxLat - minLat)) * (height - pad * 2),
  })
}

export default function MapView({ order }) {
  if (!order) return null
  const width = 560
  const height = 300
  const pad = 52
  const restaurant = order.restaurant
  const dest = {
    lat: order.delivery_lat ?? order.customer?.lat,
    lng: order.delivery_lng ?? order.customer?.lng,
  }
  const riderLoc = order.rider_location || order.rider
  const pts = [restaurant, dest]
  if (riderLoc?.lat != null) pts.push(riderLoc)
  const p = project(pts, width, height, pad)
  const rp = p(restaurant)
  const dp = p(dest)
  const lp = riderLoc?.lat != null ? p(riderLoc) : null
  const route = `M ${rp.x} ${rp.y} Q ${(rp.x + dp.x) / 2} ${Math.min(rp.y, dp.y) - 36} ${dp.x} ${dp.y}`

  return (
    <div className="map-wrap">
      <svg viewBox={`0 0 ${width} ${height}`} className="map-svg" role="img" aria-label="Order route map">
        <defs>
          <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M 32 0 L 0 0 0 32" fill="none" stroke="#e7e0d8" strokeWidth="1" />
          </pattern>
          <filter id="shadow" x="-30%" y="-30%" width="160%" height="160%">
            <feDropShadow dx="0" dy="2" stdDeviation="2.5" floodOpacity="0.25" />
          </filter>
        </defs>
        <rect width={width} height={height} fill="#f8f4ee" />
        <rect width={width} height={height} fill="url(#grid)" />
        <path d={route} fill="none" stroke="#f0b29f" strokeWidth="5" strokeLinecap="round" strokeDasharray="2 10" />
        {lp && (
          <>
            <line x1={lp.x} y1={lp.y} x2={rp.x} y2={rp.y} stroke="#d9482b" strokeWidth="2" strokeDasharray="7 6" opacity="0.65" />
            <line x1={lp.x} y1={lp.y} x2={dp.x} y2={dp.y} stroke="#d9482b" strokeWidth="2" strokeDasharray="7 6" opacity="0.35" />
          </>
        )}
        {/* Restaurant marker */}
        <g filter="url(#shadow)" transform={`translate(${rp.x}, ${rp.y})`}>
          <circle r="15" fill="#fff" stroke="#d9482b" strokeWidth="3" />
          <path d="M -6 3 L -6 -6 L 6 -6 L 6 3 L 2 3 L 2 8 L -2 8 L -2 3 Z" fill="#d9482b" />
        </g>
        <text
          x={rp.x}
          y={rp.y - 23}
          textAnchor={rp.x > width - 130 ? 'end' : rp.x < 130 ? 'start' : 'middle'}
          className="map-label"
        >
          {restaurant?.name?.slice(0, 26) || 'Restaurant'}
        </text>
        {/* Destination */}
        <g filter="url(#shadow)" transform={`translate(${dp.x}, ${dp.y})`}>
          <circle r="14" fill="#fff" stroke="#1f7a5c" strokeWidth="3" />
          <path d="M 0 7 C -7 0 -6 -6 0 -6 C 6 -6 7 0 0 7 Z" fill="#1f7a5c" />
        </g>
        <text x={dp.x} y={dp.y + 29} textAnchor={dp.x > width - 100 ? 'end' : 'middle'} className="map-label">
          Drop-off
        </text>
        {/* Rider */}
        {lp && (
          <g filter="url(#shadow)" transform={`translate(${lp.x}, ${lp.y})`}>
            <circle r="16" fill="#d9482b" className="rider-pulse" opacity="0.25">
              <animate attributeName="r" values="13;24;13" dur="2s" repeatCount="indefinite" />
              <animate attributeName="opacity" values="0.35;0;0.35" dur="2s" repeatCount="indefinite" />
            </circle>
            <circle r="13" fill="#d9482b" stroke="#fff" strokeWidth="3" />
            <text y="4.5" textAnchor="middle" fill="#fff" fontSize="12" fontWeight="700">R</text>
          </g>
        )}
      </svg>
      <div className="map-legend">
        <span><i className="dot dot-rest" /> Restaurant</span>
        <span><i className="dot dot-rider" /> Rider</span>
        <span><i className="dot dot-dest" /> Customer</span>
      </div>
    </div>
  )
}
