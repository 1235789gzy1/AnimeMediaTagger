import { reactive } from 'vue'
import { api } from '@/api/client'

export const authState = reactive({
  loaded: false,
  authEnabled: true,
  authenticated: false,
  username: '',
  hasPasskeys: false,
  passkeys: [] as { id: number; device_name: string; rp_id: string; created_at: string; last_used_at: string }[],
  modalOpen: false,
  promptReason: '',
})

let _lastAuthCheckTs = 0

export async function refreshAuthStatus() {
  try {
    _lastAuthCheckTs = Date.now()
    const res = await api.getAuthStatus()
    authState.loaded = true
    authState.authEnabled = !!res.auth_enabled
    authState.authenticated = !!res.authenticated
    authState.username = res.username || ''
    authState.hasPasskeys = !!res.has_passkeys
    authState.passkeys = res.passkeys || []
  } catch {
    // ignore
  }
}

export function openAuthModal(reason = '') {
  authState.promptReason = reason
  // If opened due to a 401 unauthorized response, immediately mark session expired so login form shows!
  if (reason) {
    authState.authenticated = false
  }
  authState.modalOpen = true
  // Always re-verify live session state with backend (fixes stale state after PC sleep/wake or restart)
  refreshAuthStatus()
}

// Re-sync auth session automatically when waking from PC sleep or returning to the browser tab
if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  const onWake = () => {
    if (document.visibilityState === 'visible' && Date.now() - _lastAuthCheckTs > 15000) {
      refreshAuthStatus()
    }
  }
  document.addEventListener('visibilitychange', onWake)
  window.addEventListener('focus', onWake)
}
