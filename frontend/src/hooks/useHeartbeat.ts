import { useEffect } from 'react'
import { isAuthenticated } from '../utils/auth'
import { BASE_URL } from '../utils/urls'

const HEARTBEAT_INTERVAL_MS = 20_000

function sendBeaconLogout() {
  const token = localStorage.getItem('token')
  if (!token) return
  // fetch with keepalive fires even as the page unloads
  fetch(`${BASE_URL}/users/logout/`, {
    method: 'POST',
    headers: { Authorization: `Token ${token}` },
    keepalive: true,
  }).catch(() => {})
}

export function useHeartbeat() {
  useEffect(() => {
    if (!isAuthenticated()) return

    const sendPing = () => {
      if (!isAuthenticated()) return
      const token = localStorage.getItem('token')
      if (!token) return
      fetch(`${BASE_URL}/users/heartbeat/`, {
        method: 'POST',
        headers: { Authorization: `Token ${token}` },
      }).catch(() => {})
    }

    sendPing()
    const interval = setInterval(sendPing, HEARTBEAT_INTERVAL_MS)

    window.addEventListener('beforeunload', sendBeaconLogout)

    return () => {
      clearInterval(interval)
      window.removeEventListener('beforeunload', sendBeaconLogout)
    }
  }, [])
}
