<script setup lang="ts">
import { computed, ref } from 'vue'
import { X, Lock, Unlock, Fingerprint, KeyRound, LogOut, Trash2, ShieldCheck } from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState, refreshAuthStatus } from '@/stores/auth'
import { isWebAuthnSupported, runWebAuthnLogin, runWebAuthnRegister } from '@/utils/webauthn'

const username = ref('admin')
const password = ref('')
const deviceName = ref('Windows Hello')
const busy = ref(false)
const err = ref('')
const info = ref('')

const canUseHello = computed(() => isWebAuthnSupported())

async function loginWithPassword() {
  busy.value = true
  err.value = ''
  info.value = ''
  try {
    await api.loginPassword(username.value, password.value)
    password.value = ''
    await refreshAuthStatus()
    authState.modalOpen = false
  } catch (e: any) {
    err.value = e.message || '登录失败'
  } finally {
    busy.value = false
  }
}

async function loginWithHello() {
  busy.value = true
  err.value = ''
  info.value = ''
  try {
    const optRes = await api.webauthnLoginOptions()
    const credential = await runWebAuthnLogin(optRes.options)
    await api.webauthnLoginVerify({ challenge_id: optRes.challenge_id, credential })
    await refreshAuthStatus()
    authState.modalOpen = false
  } catch (e: any) {
    err.value = e.message || 'Windows Hello 解锁失败'
  } finally {
    busy.value = false
  }
}

async function registerHello() {
  busy.value = true
  err.value = ''
  info.value = ''
  try {
    const optRes = await api.webauthnRegisterOptions()
    const credential = await runWebAuthnRegister(optRes.options)
    await api.webauthnRegisterVerify({
      challenge_id: optRes.challenge_id,
      device_name: deviceName.value.trim() || 'Windows Hello',
      credential,
    })
    info.value = '已成功绑定本机 Windows Hello！下次可直接刷脸/指纹/PIN 解锁。'
    await refreshAuthStatus()
  } catch (e: any) {
    err.value = e.message || '绑定失败'
  } finally {
    busy.value = false
  }
}

async function removePasskey(id: number) {
  await api.deleteWebauthnCred(id)
  await refreshAuthStatus()
}

async function doLogout() {
  await api.logout()
  await refreshAuthStatus()
  info.value = '已切换回访客只读锁定状态'
}
</script>

<template>
  <div
    v-if="authState.modalOpen"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    @mousedown.self="authState.modalOpen = false"
  >
    <div class="card w-full max-w-md overflow-hidden shadow-2xl">
      <div class="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div class="flex items-center gap-2 font-semibold text-white">
          <component :is="authState.authenticated ? Unlock : Lock" class="h-4 w-4 text-indigo-400" />
          <span>{{ authState.authenticated ? '管理员已解锁 & Windows Hello 管理' : '管理员解锁（防误删/防他人乱动）' }}</span>
        </div>
        <button class="text-slate-400 hover:text-white" @click="authState.modalOpen = false">
          <X class="h-5 w-5" />
        </button>
      </div>

      <div class="p-4 space-y-4 text-xs">
        <div v-if="authState.promptReason && !authState.authenticated" class="rounded-lg border border-amber-700/50 bg-amber-950/40 px-3 py-2 text-amber-200">
          {{ authState.promptReason }}
        </div>
        <div v-if="err" class="rounded-lg border border-rose-700/50 bg-rose-950/50 px-3 py-2 text-rose-200">
          {{ err }}
        </div>
        <div v-if="info" class="rounded-lg border border-emerald-700/50 bg-emerald-950/40 px-3 py-2 text-emerald-200">
          {{ info }}
        </div>

        <!-- Logged Out View -->
        <template v-if="!authState.authenticated">
          <button
            v-if="canUseHello && authState.hasPasskeys"
            class="btn w-full py-2.5 bg-gradient-to-r from-sky-600 to-indigo-600 text-white hover:from-sky-500 hover:to-indigo-500 shadow-lg"
            :disabled="busy"
            @click="loginWithHello"
          >
            <Fingerprint class="h-4 w-4" /> 使用 Windows Hello 一键解锁（指纹 / 人脸 / PIN）
          </button>

          <form class="space-y-3" @submit.prevent="loginWithPassword">
            <div class="space-y-1">
              <label class="text-slate-400">管理员用户名（可在 .env 中修改）</label>
              <input v-model="username" class="input w-full" autocomplete="username" />
            </div>
            <div class="space-y-1">
              <label class="text-slate-400">密码（初始默认 admin123，建议在 .env 改成自己的）</label>
              <input v-model="password" type="password" class="input w-full" autocomplete="current-password" />
            </div>
            <button type="submit" class="btn-primary w-full py-2" :disabled="busy || !password">
              <KeyRound class="h-4 w-4" /> 账号密码解锁（仅本次浏览器会话有效）
            </button>
          </form>

          <div class="text-[11px] text-slate-500 leading-relaxed">
            未解锁时可正常浏览、搜索与以图搜图；删除、重命名、互换名、移动、镜像转移、设备痕迹抹除及修改设置需管理员解锁。
          </div>
        </template>

        <!-- Logged In View: Manage Windows Hello & Logout -->
        <template v-else>
          <div class="rounded-lg border border-emerald-700/40 bg-emerald-950/25 p-3 flex items-center justify-between">
            <div class="flex items-center gap-2 text-emerald-300">
              <ShieldCheck class="h-4 w-4" />
              <span>当前已以 <strong>{{ authState.username }}</strong> 身份解锁</span>
            </div>
            <button class="btn-secondary py-1 text-xs" @click="doLogout">
              <LogOut class="h-3.5 w-3.5" /> 立即锁定
            </button>
          </div>

          <div class="space-y-2 border-t border-slate-800 pt-3">
            <div class="font-semibold text-slate-200 flex items-center gap-1.5">
              <Fingerprint class="h-4 w-4 text-sky-400" /> 绑定 Windows Hello（指纹 / 人脸 / PIN 免密解锁）
            </div>
            <div class="flex gap-2">
              <input v-model="deviceName" class="input flex-1 text-xs" placeholder="设备备注（如：我的3060笔记本）" />
              <button class="btn-primary text-xs shrink-0" :disabled="busy || !canUseHello" @click="registerHello">
                绑定本机 Hello
              </button>
            </div>
            <div class="text-[11px] text-slate-500 leading-relaxed">
              提示：浏览器安全策略要求 Windows Hello 运行在 <code>localhost</code> 或 <strong>HTTPS 域名</strong>下（局域网纯 HTTP IP 无法调用 WebAuthn，建议在 TrueNAS 上通过反代域名 + HTTPS 访问，或在本地测试时用 <code>http://localhost:8788</code>）。
            </div>

            <div v-if="authState.passkeys.length > 0" class="space-y-1.5 pt-1">
              <div class="text-slate-400">已绑定设备 ({{ authState.passkeys.length }})：</div>
              <div
                v-for="pk in authState.passkeys"
                :key="pk.id"
                class="flex items-center justify-between rounded border border-slate-800 bg-surface-950 px-2.5 py-1.5"
              >
                <div>
                  <span class="font-medium text-slate-200">{{ pk.device_name }}</span>
                  <span class="ml-2 font-mono text-[10px] text-slate-500">{{ pk.rp_id }}</span>
                </div>
                <button class="text-slate-400 hover:text-rose-400" @click="removePasskey(pk.id)">
                  <Trash2 class="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
