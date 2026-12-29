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

export async function refreshAuthStatus() {
  try {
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
  authState.modalOpen = true
}
