<script setup lang="ts">
import { ref } from 'vue'
import { Lock, X, Fingerprint, LogIn } from 'lucide-vue-next'

const props = defineProps<{
  open: boolean
  webauthnAvailable: boolean
  hasPasskeys: boolean
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'logged-in'): void }>()

const username = ref('admin')
const password = ref('')
const busy = ref(false)
const err = ref('')

function b64urlToBuf(b64u: string): ArrayBuffer {
  const pad = '='.repeat((4 - (b64u.length % 4)) % 4)
  const b64 = (b64u + pad).replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(b64)
  const arr = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i)
  return arr.buffer
}

function bufToB64url(buf: ArrayBuffer): string {
  const arr = new Uint8Array(buf)
  let s = ''
  for (const b of arr) s += String.fromCharCode(b)
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function loginPassword() {
  if (!username.value.trim() || !password.value) return
  busy.value = true
  err.value = ''
  try {
    const resp = await fetch('/api/auth/login', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: username.value.trim(), password: password.value }),
    })
    if (!resp.ok) {
      const txt = await resp.text()
      throw new Error(txt || '登录失败')
    }
    password.value = ''
    emit('logged-in')
  } catch (e: any) {
    err.value = e.message || '账号或密码错误'
  } finally {
    busy.value = false
  }
}

async function loginWindowsHello() {
  busy.value = true
  err.value = ''
  try {
    const optsRes = await fetch('/api/auth/webauthn/login/options', {
      method: 'POST',
      credentials: 'include',
    })
    if (!optsRes.ok) throw new Error(await optsRes.text())
    const opts = await optsRes.json()
    const pubKey: PublicKeyCredentialRequestOptions = {
      ...opts,
      challenge: b64urlToBuf(opts.challenge),
      allowCredentials: (opts.allowCredentials || []).map((c: any) => ({
        ...c,
        id: b64urlToBuf(c.id),
      })),
    }
    const cred = (await navigator.credentials.get({ publicKey: pubKey })) as PublicKeyCredential | null
    if (!cred) throw new Error('已取消验证')
    const ar = cred.response as AuthenticatorAssertionResponse
    const verifyRes = await fetch('/api/auth/webauthn/login/verify', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        credential: {
          id: cred.id,
          rawId: bufToB64url(cred.rawId),
          type: cred.type,
          response: {
            authenticatorData: bufToB64url(ar.authenticatorData),
            clientDataJSON: bufToB64url(ar.clientDataJSON),
            signature: bufToB64url(ar.signature),
            userHandle: ar.userHandle ? bufToB64url(ar.userHandle) : null,
          },
        },
      }),
    })
    if (!verifyRes.ok) throw new Error(await verifyRes.text())
    emit('logged-in')
  } catch (e: any) {
    err.value = e.message || 'Windows Hello 解锁失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    @mousedown.self="emit('close')"
  >
    <div class="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-5 shadow-2xl space-y-4">
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2 font-semibold text-white">
          <Lock class="h-4 w-4 text-amber-400" />
          管理员登录（与主图库共用账号）
        </div>
        <button class="text-slate-400 hover:text-white" @click="emit('close')">
          <X class="h-4 w-4" />
        </button>
      </div>

      <p class="text-xs text-slate-400 leading-relaxed">
        登录后可管理表情包专属目录、触发扫描与 OCR 识字、删除重复表情包（单次浏览器会话有效）。
      </p>

      <div v-if="err" class="rounded-lg border border-rose-700/50 bg-rose-950/60 px-3 py-2 text-xs text-rose-200">
        {{ err }}
      </div>

      <div class="space-y-2.5">
        <input
          v-model="username"
          class="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-amber-500"
          placeholder="管理员用户名"
          @keyup.enter="loginPassword"
        />
        <input
          v-model="password"
          type="password"
          class="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-amber-500"
          placeholder="管理员密码"
          @keyup.enter="loginPassword"
        />
        <button
          class="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-amber-500 py-2 text-sm font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
          :disabled="busy || !password"
          @click="loginPassword"
        >
          <LogIn class="h-4 w-4" /> {{ busy ? '验证中...' : '密码登录' }}
        </button>
        <button
          v-if="webauthnAvailable && hasPasskeys"
          class="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-emerald-600/50 bg-emerald-950/50 py-2 text-sm font-medium text-emerald-200 hover:bg-emerald-900/60 disabled:opacity-50"
          :disabled="busy"
          @click="loginWindowsHello"
        >
          <Fingerprint class="h-4 w-4" /> Windows Hello 一键解锁
        </button>
      </div>
    </div>
  </div>
</template>
