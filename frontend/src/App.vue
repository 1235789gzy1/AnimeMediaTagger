<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  Images,
  CopyCheck,
  FolderSync,
  ScanSearch,
  HardDrive,
  Cpu,
  Settings,
  Activity,
  Lock,
  Unlock,
} from 'lucide-vue-next'
import { api, setUnauthorizedHandler } from '@/api/client'
import { authState, openAuthModal, refreshAuthStatus } from '@/stores/auth'
import AuthModal from '@/components/AuthModal.vue'

const route = useRoute()

const navItems = [
  { to: '/', label: '图库检索', icon: Images },
  { to: '/dedup', label: '相似查重', icon: CopyCheck },
  { to: '/organize', label: '分类整理转移', icon: FolderSync },
  { to: '/reverse-search', label: '以图搜图', icon: ScanSearch },
  { to: '/locations', label: '扫描与外接盘', icon: HardDrive },
  { to: '/workers', label: '任务与GPU节点', icon: Cpu },
  { to: '/settings', label: '系统设置', icon: Settings },
]

const stats = ref<any>(null)
const scanStatus = ref<any>(null)
let timer: number | undefined

async function pollStatus() {
  try {
    const [t, s] = await Promise.all([api.getTaskStats(), api.getScanStatus()])
    stats.value = t
    scanStatus.value = s
  } catch {
    // ignore transient offline
  }
}

onMounted(() => {
  setUnauthorizedHandler((msg) => openAuthModal(msg))
  refreshAuthStatus()
  pollStatus()
  timer = window.setInterval(pollStatus, 5000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="min-h-screen flex flex-col bg-surface-950 text-slate-100">
    <!-- Top Studio Navigation Bar -->
    <header class="sticky top-0 z-30 border-b border-slate-800 bg-surface-900/95 backdrop-blur">
      <div class="mx-auto flex max-w-[1920px] items-center justify-between px-4 py-2.5 gap-4">
        <div class="flex items-center gap-3 shrink-0">
          <div class="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-fuchsia-600 font-bold text-white shadow-lg shadow-indigo-500/20">
            AT
          </div>
          <div class="leading-tight">
            <div class="text-sm font-bold tracking-wide text-white">AnimeMediaTagger</div>
            <div class="text-[11px] text-slate-400">TrueNAS 二次元图库 AI 整理台</div>
          </div>
        </div>

        <nav class="flex items-center gap-1 overflow-x-auto py-0.5">
          <router-link
            v-for="item in navItems"
            :key="item.to"
            :to="item.to"
            class="flex items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition-all"
            :class="
              route.path === item.to
                ? 'bg-indigo-600 text-white shadow shadow-indigo-600/30'
                : 'text-slate-300 hover:bg-surface-800 hover:text-white'
            "
          >
            <component :is="item.icon" class="h-4 w-4" />
            <span>{{ item.label }}</span>
          </router-link>
        </nav>

        <div class="flex items-center gap-2 shrink-0">
          <!-- Live queue / scan pill -->
          <router-link
            to="/workers"
            class="hidden xl:flex items-center gap-2 rounded-full border border-slate-700/80 bg-surface-800 px-3 py-1 text-xs text-slate-300 hover:border-indigo-500/60"
          >
            <Activity
              class="h-3.5 w-3.5"
              :class="scanStatus?.is_scanning || (stats?.queued ?? 0) > 0 ? 'text-emerald-400 animate-pulse' : 'text-slate-400'"
            />
            <span v-if="scanStatus?.is_scanning">
              扫描中: {{ scanStatus.counting_done ? `${scanStatus.progress_pct}%` : '' }}
              ({{ scanStatus.scanned_files }}/{{ scanStatus.total_files || '?' }})
            </span>
            <span v-else-if="stats">
              图库 {{ stats.tagged_media }}/{{ stats.total_media }} · 队列 {{ stats.queued + stats.leased }}
            </span>
            <span v-else>连接中...</span>
          </router-link>

          <!-- Admin Lock / Windows Hello Unlock Pill -->
          <button
            v-if="authState.authEnabled"
            class="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors"
            :class="
              authState.authenticated
                ? 'border-emerald-700/60 bg-emerald-950/50 text-emerald-300 hover:bg-emerald-900/50'
                : 'border-amber-600/60 bg-amber-950/50 text-amber-200 hover:bg-amber-900/60'
            "
            @click="openAuthModal()"
          >
            <component :is="authState.authenticated ? Unlock : Lock" class="h-3.5 w-3.5" />
            <span>{{ authState.authenticated ? '已解锁' : '只读锁定 · 解锁' }}</span>
          </button>
        </div>
      </div>
    </header>

    <!-- Main Route Workspace (Keep search, reverse-search, dedup & organize results across tab switches) -->
    <main class="flex-1 mx-auto w-full max-w-[1920px] p-4">
      <router-view v-slot="{ Component }">
        <keep-alive :include="['GalleryView', 'ReverseSearchView', 'DedupView', 'OrganizeView']">
          <component :is="Component" />
        </keep-alive>
      </router-view>
    </main>

    <AuthModal />
  </div>
</template>
