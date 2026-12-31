<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  Search,
  Copy,
  Check,
  ImagePlus,
  Sparkles,
  FileText,
  X,
  RefreshCw,
  FolderOpen,
  Layers,
  Trash2,
  Play,
  Radio,
  Lock,
  LogOut,
  ShieldCheck,
  ChevronLeft,
  ChevronRight,
  Wand2,
} from 'lucide-vue-next'
import FolderPickerModal from './components/FolderPickerModal.vue'
import LoginModal from './components/LoginModal.vue'

interface MemeTag {
  tag_name: string
  alias_zh?: string
  category: string
}

interface MemeItem {
  location_id: number
  content_hash: string
  filename: string
  dir_path: string
  width: number
  height: number
  file_size: number
  media_type: string
  thumb_url: string
  raw_url: string
  ocr_text?: string
  tags: MemeTag[]
  similarity?: number
}

interface MemeRoot {
  id: number
  path: string
  label: string
  library_type: string
  included: boolean
  is_protected: boolean
  scan_subdirs: boolean
  participate_dedup: boolean
  watch_enabled: boolean
  ocr_enabled: boolean
  exists: boolean
}

interface DedupGroup {
  group_id: number
  avg_similarity: number
  items: {
    location_id: number
    content_hash: string
    filename: string
    dir_path: string
    width: number
    height: number
    file_size: number
    thumb_url: string
    raw_url: string
    is_protected: boolean
    similarity?: number
  }[]
}

// Active tab
type TabId = 'search' | 'reverse' | 'dedup' | 'folders'
const activeTab = ref<TabId>('search')

// Shared Admin Auth (same account & session cookie as main AI Tagger!)
const authEnabled = ref(false)
const authenticated = ref(false)
const authUser = ref('')
const webauthnAvailable = ref(false)
const hasPasskeys = ref(false)
const loginOpen = ref(false)
const isAdmin = computed(() => !authEnabled.value || authenticated.value)

async function refreshAuth() {
  try {
    const res = await fetch('/api/auth/status', { credentials: 'include' }).then((r) => r.json())
    authEnabled.value = !!res.auth_enabled
    authenticated.value = !!res.authenticated
    authUser.value = res.username || ''
    webauthnAvailable.value = !!res.webauthn_available
    hasPasskeys.value = (res.passkey_count || 0) > 0
  } catch {
    // ignore
  }
}

async function logout() {
  await fetch('/api/auth/logout', { method: 'POST', credentials: 'include' })
  await refreshAuth()
  showToast('已退出管理员会话')
}

// Global toast
const toast = ref('')
let toastTimer: number | undefined
function showToast(msg: string) {
  toast.value = msg
  clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => {
    toast.value = ''
  }, 2800)
}

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let v = bytes
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

// ---------------- Tab 1: Meme Search (scope=meme) ----------------
const query = ref('')
const onlyWithOcr = ref(false)
const page = ref(1)
const pageSize = 60
const total = ref(0)
const items = ref<MemeItem[]>([])
const loading = ref(false)
const copiedId = ref<number | null>(null)
const previewItem = ref<MemeItem | null>(null)
const previewList = ref<MemeItem[]>([])

async function searchMemes(resetPage = false) {
  if (resetPage) page.value = 1
  loading.value = true
  try {
    const sp = new URLSearchParams()
    sp.set('scope', 'meme')
    if (query.value.trim()) sp.set('q', query.value.trim())
    if (onlyWithOcr.value) sp.set('only_with_ocr', 'true')
    sp.set('sort', 'mtime_desc')
    sp.set('page', String(page.value))
    sp.set('page_size', String(pageSize))
    const res = await fetch(`/api/gallery/search?${sp.toString()}`, { credentials: 'include' }).then((r) => r.json())
    total.value = res.total || 0
    items.value = res.items || []
  } finally {
    loading.value = false
  }
}

let debounceTimer: number | undefined
function onQueryInput() {
  clearTimeout(debounceTimer)
  debounceTimer = window.setTimeout(() => searchMemes(true), 220)
}

function openPreview(item: MemeItem, list: MemeItem[]) {
  previewList.value = list
  previewItem.value = item
}

function stepPreview(delta: -1 | 1) {
  if (!previewItem.value || previewList.value.length === 0) return
  const idx = previewList.value.findIndex((x) => x.location_id === previewItem.value!.location_id)
  if (idx < 0) return
  const next = idx + delta
  if (next >= 0 && next < previewList.value.length) {
    previewItem.value = previewList.value[next]
  }
}

async function deletePreviewMeme() {
  if (!previewItem.value || !isAdmin.value) return
  if (!confirm(`确定永久删除表情包「${previewItem.value.filename}」吗？`)) return
  const resp = await fetch(`/api/gallery/item/${previewItem.value.location_id}`, {
    method: 'DELETE',
    credentials: 'include',
  })
  if (!resp.ok) {
    showToast(`删除失败：${await resp.text()}`)
    return
  }
  const delId = previewItem.value.location_id
  previewItem.value = null
  items.value = items.value.filter((x) => x.location_id !== delId)
  reverseRaw.value = reverseRaw.value.filter((x) => x.location_id !== delId)
  total.value = Math.max(0, total.value - 1)
  showToast('已删除该表情包')
}

async function copyImageToClipboard(item: { location_id: number; raw_url: string }) {
  try {
    if (!navigator.clipboard || typeof ClipboardItem === 'undefined') {
      throw new Error('当前非 HTTPS/localhost 环境，浏览器限制剪贴板写入')
    }
    const resp = await fetch(item.raw_url, { credentials: 'include' })
    const blob = await resp.blob()
    const pngBlob = await new Promise<Blob>((resolve, reject) => {
      const img = new Image()
      img.crossOrigin = 'anonymous'
      img.onload = () => {
        const canvas = document.createElement('canvas')
        canvas.width = img.naturalWidth
        canvas.height = img.naturalHeight
        const ctx = canvas.getContext('2d')
        if (!ctx) return reject(new Error('canvas unavailable'))
        ctx.drawImage(img, 0, 0)
        canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('toBlob failed'))), 'image/png')
      }
      img.onerror = () => reject(new Error('图片加载失败'))
      img.src = URL.createObjectURL(blob)
    })
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })])
    copiedId.value = item.location_id
    showToast('已复制到剪贴板！直接去 QQ/微信/TG 按 Ctrl+V 发送')
    window.setTimeout(() => {
      if (copiedId.value === item.location_id) copiedId.value = null
    }, 1800)
  } catch (e: any) {
    showToast(`复制失败（${e.message}），请右键图片复制`)
  }
}

// ---------------- Tab 2: Isolated Meme Reverse Image Search (scope=meme) ----------------
const reverseLoading = ref(false)
const reversePreviewUrl = ref('')
const reverseCropMode = ref(true)
const reverseMinScore = ref(0.45)
const reverseEmbedder = ref('')
const reverseWarning = ref('')
const reverseRaw = ref<MemeItem[]>([])
const reverseFiltered = computed(() =>
  reverseRaw.value.filter((it) => (it.similarity ?? 0) >= reverseMinScore.value),
)
let lastReverseFile: File | null = null

async function runReverseSearch(file: File) {
  lastReverseFile = file
  if (reversePreviewUrl.value) URL.revokeObjectURL(reversePreviewUrl.value)
  reversePreviewUrl.value = URL.createObjectURL(file)
  activeTab.value = 'reverse'
  reverseLoading.value = true
  reverseWarning.value = ''
  try {
    const fd = new FormData()
    fd.append('file', file)
    const sp = new URLSearchParams({
      scope: 'meme',
      top_k: '80',
      min_score: '0.20',
      crop_mode: String(reverseCropMode.value),
    })
    const res = await fetch(`/api/search-image?${sp.toString()}`, {
      method: 'POST',
      credentials: 'include',
      body: fd,
    }).then((r) => r.json())
    reverseEmbedder.value = res.embedder || ''
    reverseWarning.value = res.warning || ''
    reverseRaw.value = res.items || []
    showToast(`表情包库搜图完成，找到 ${reverseFiltered.value.length} 张相似表情`)
  } finally {
    reverseLoading.value = false
  }
}

function onReverseFilePick(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (f) runReverseSearch(f)
}

function onReverseDrop(e: DragEvent) {
  const f = e.dataTransfer?.files?.[0]
  if (f) runReverseSearch(f)
}

// ---------------- Tab 3: Isolated Meme Deduplication (scope=meme) ----------------
const dedupMode = ref<'exact' | 'variant' | 'lineart' | 'custom'>('variant')
const dedupMinSim = ref(0.88)
const dedupLoading = ref(false)
const dedupGroups = ref<DedupGroup[]>([])
const dedupTotalFiles = ref(0)
const dedupMarked = ref<Set<number>>(new Set())

async function runMemeDedup() {
  dedupLoading.value = true
  dedupMarked.value = new Set()
  try {
    const res = await fetch('/api/dedup/groups', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: dedupMode.value,
        scope: 'meme',
        min_similarity: dedupMinSim.value,
        max_groups: 200,
      }),
    }).then((r) => r.json())
    dedupGroups.value = res.groups || []
    dedupTotalFiles.value = res.total_files || 0
  } finally {
    dedupLoading.value = false
  }
}

function toggleDedupMark(locId: number) {
  const next = new Set(dedupMarked.value)
  if (next.has(locId)) next.delete(locId)
  else next.add(locId)
  dedupMarked.value = next
}

function autoMarkLowerRes() {
  const next = new Set<number>()
  for (const g of dedupGroups.value) {
    if (g.items.length < 2) continue
    // Keep highest resolution (tie-breaker: largest file size), mark all others
    const sorted = [...g.items].sort((a, b) => {
      const pa = a.width * a.height
      const pb = b.width * b.height
      if (pb !== pa) return pb - pa
      return b.file_size - a.file_size
    })
    for (const item of sorted.slice(1)) {
      next.add(item.location_id)
    }
  }
  dedupMarked.value = next
  showToast(`已自动勾选每组较低分辨率重复表情，共 ${next.size} 张`)
}

async function deleteMarkedDedup() {
  if (!isAdmin.value) {
    loginOpen.value = true
    return
  }
  const ids = Array.from(dedupMarked.value)
  if (ids.length === 0) return
  if (!confirm(`确定从磁盘永久删除选中的 ${ids.length} 张重复表情包吗？`)) return
  const resp = await fetch('/api/dedup/delete', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ location_ids: ids, delete_from_disk: true, force_protected: false }),
  })
  if (!resp.ok) {
    showToast(`删除失败：${await resp.text()}`)
    return
  }
  const res = await resp.json()
  showToast(`已清理 ${res.deleted_count || ids.length} 张重复表情包`)
  await runMemeDedup()
  await searchMemes(false)
}

// ---------------- Tab 4: Isolated Meme Folders & OCR Management ----------------
const memeRoots = ref<MemeRoot[]>([])
const scanStatus = ref<any>(null)
const ocrStatus = ref<any>({ running: false, processed: 0, total: 0, matched: 0, message: '' })
const folderPickerOpen = ref(false)
const manualDirInput = ref('')

async function loadMemeFolders() {
  try {
    const [r, s, o] = await Promise.all([
      fetch('/api/scan/roots?library_type=meme', { credentials: 'include' }).then((x) => x.json()),
      fetch('/api/scan/status?library_type=meme', { credentials: 'include' }).then((x) => x.json()),
      fetch('/api/scan/ocr-status', { credentials: 'include' }).then((x) => x.json()),
    ])
    memeRoots.value = r.roots || []
    scanStatus.value = s
    ocrStatus.value = o || ocrStatus.value
  } catch {
    // ignore
  }
}

async function addMemeFolder(pathStr: string) {
  const clean = pathStr.trim()
  if (!clean) return
  if (!isAdmin.value) {
    loginOpen.value = true
    return
  }
  const resp = await fetch('/api/scan/roots', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      path: clean,
      library_type: 'meme',
      included: true,
      scan_subdirs: true,
      participate_dedup: true,
      watch_enabled: true,
      ocr_enabled: true,
    }),
  })
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: '添加失败' }))
    showToast(err.detail || '添加失败')
    return
  }
  manualDirInput.value = ''
  showToast(`已添加表情包专属目录（已自动与主图库隔离）：${clean}`)
  await loadMemeFolders()
  await searchMemes(true)
}

async function toggleMemeRootField(root: MemeRoot, field: 'watch_enabled' | 'ocr_enabled' | 'participate_dedup') {
  if (!isAdmin.value) {
    loginOpen.value = true
    return
  }
  await fetch(`/api/scan/roots/${root.id}`, {
    method: 'PATCH',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ [field]: !root[field] }),
  })
  await loadMemeFolders()
}

async function removeMemeRoot(root: MemeRoot) {
  if (!isAdmin.value) {
    loginOpen.value = true
    return
  }
  if (!confirm(`确定移除表情包目录「${root.path}」吗？（不会删除磁盘文件）`)) return
  await fetch(`/api/scan/roots/${root.id}`, { method: 'DELETE', credentials: 'include' })
  await loadMemeFolders()
  await searchMemes(true)
}

async function startMemeScan(rootIds?: number[]) {
  const resp = await fetch('/api/scan/start', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root_ids: rootIds || null, library_type: 'meme', enqueue_untagged: true }),
  }).then((r) => r.json())
  showToast(resp.message || '已开始扫描表情包目录')
  await loadMemeFolders()
}

async function startMemeOcr(dirPrefix = '') {
  if (!isAdmin.value) {
    loginOpen.value = true
    return
  }
  const sp = new URLSearchParams({ library_type: 'meme' })
  if (dirPrefix) sp.set('dir_prefix', dirPrefix)
  const resp = await fetch(`/api/scan/run-ocr?${sp.toString()}`, {
    method: 'POST',
    credentials: 'include',
  })
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: '启动失败' }))
    showToast(err.detail || 'OCR 启动失败')
    return
  }
  const data = await resp.json()
  showToast(data.message || '已启动表情包 OCR 识字')
  await loadMemeFolders()
}

// Global paste & keyboard handlers
function onPaste(e: ClipboardEvent) {
  const imgItem = Array.from(e.clipboardData?.items || []).find((i) => i.type.startsWith('image/'))
  const file = imgItem?.getAsFile()
  if (file) runReverseSearch(file)
}

function onKeydown(e: KeyboardEvent) {
  if (!previewItem.value) return
  if (e.key === 'Escape') {
    previewItem.value = null
    return
  }
  const target = e.target as HTMLElement | null
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
  if (e.key === 'ArrowLeft') {
    e.preventDefault()
    stepPreview(-1)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    stepPreview(1)
  }
}

let statusTimer: number | undefined
onMounted(async () => {
  window.addEventListener('paste', onPaste)
  window.addEventListener('keydown', onKeydown)
  await Promise.all([refreshAuth(), loadMemeFolders()])
  await searchMemes(true)
  statusTimer = window.setInterval(async () => {
    if (activeTab.value === 'folders' || scanStatus.value?.is_scanning || ocrStatus.value?.running) {
      await loadMemeFolders()
    }
  }, 3500)
})
onUnmounted(() => {
  window.removeEventListener('paste', onPaste)
  window.removeEventListener('keydown', onKeydown)
  if (statusTimer) clearInterval(statusTimer)
})
</script>

<template>
  <div class="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
    <!-- Top Header with Navigation Tabs & Shared Admin Login -->
    <header class="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/95 backdrop-blur-md">
      <div class="mx-auto max-w-7xl px-4 py-3 flex flex-wrap items-center justify-between gap-3">
        <!-- Brand -->
        <div class="flex items-center gap-2.5">
          <div class="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-amber-500 to-rose-500 text-white shadow-lg shadow-amber-500/20">
            <Sparkles class="h-5 w-5" />
          </div>
          <div>
            <div class="text-sm font-bold tracking-tight text-white">NekoMeme 表情包库</div>
            <div class="text-[11px] text-slate-400">与主图库独立隔离 · OCR 识字 + 搜图 + 查重</div>
          </div>
        </div>

        <!-- Tabs -->
        <nav class="flex flex-wrap items-center gap-1 rounded-xl border border-slate-800 bg-slate-900 p-1 text-xs">
          <button
            class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition"
            :class="activeTab === 'search' ? 'bg-amber-500 text-slate-950 font-semibold' : 'text-slate-300 hover:bg-slate-800 hover:text-white'"
            @click="activeTab = 'search'"
          >
            <Search class="h-3.5 w-3.5" /> 表情搜索
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition"
            :class="activeTab === 'reverse' ? 'bg-amber-500 text-slate-950 font-semibold' : 'text-slate-300 hover:bg-slate-800 hover:text-white'"
            @click="activeTab = 'reverse'"
          >
            <ImagePlus class="h-3.5 w-3.5" /> 以图找表情
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition"
            :class="activeTab === 'dedup' ? 'bg-amber-500 text-slate-950 font-semibold' : 'text-slate-300 hover:bg-slate-800 hover:text-white'"
            @click="() => { activeTab = 'dedup'; if (dedupGroups.length === 0) runMemeDedup() }"
          >
            <Layers class="h-3.5 w-3.5" /> 表情查重
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition"
            :class="activeTab === 'folders' ? 'bg-amber-500 text-slate-950 font-semibold' : 'text-slate-300 hover:bg-slate-800 hover:text-white'"
            @click="activeTab = 'folders'; loadMemeFolders()"
          >
            <FolderOpen class="h-3.5 w-3.5" /> 目录与识字
            <span class="rounded-full bg-slate-800 px-1.5 text-[10px] text-amber-300">{{ memeRoots.length }}</span>
          </button>
        </nav>

        <!-- Shared Admin Account Pill -->
        <div class="flex items-center gap-2 text-xs">
          <template v-if="authEnabled">
            <div
              v-if="authenticated"
              class="inline-flex items-center gap-2 rounded-full border border-emerald-700/60 bg-emerald-950/50 px-3 py-1 text-emerald-200"
            >
              <ShieldCheck class="h-3.5 w-3.5 text-emerald-400" />
              <span>{{ authUser || 'admin' }}</span>
              <button class="text-slate-400 hover:text-rose-300" title="退出登录" @click="logout">
                <LogOut class="h-3.5 w-3.5" />
              </button>
            </div>
            <button
              v-else
              class="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-900 px-3 py-1 text-slate-200 hover:border-amber-500/70"
              @click="loginOpen = true"
            >
              <Lock class="h-3.5 w-3.5 text-amber-400" /> 管理员登录
            </button>
          </template>
          <span v-else class="rounded-full border border-slate-800 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-400">
            本地免密模式
          </span>
        </div>
      </div>
    </header>

    <!-- Toast Banner -->
    <div
      v-if="toast"
      class="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 rounded-full border border-amber-500/50 bg-slate-900/95 px-5 py-2 text-xs font-medium text-amber-200 shadow-2xl"
    >
      {{ toast }}
    </div>

    <!-- Main Content -->
    <main class="mx-auto w-full max-w-7xl flex-1 px-4 py-5 space-y-4">
      <!-- Empty Meme Folder Notice -->
      <div
        v-if="memeRoots.length === 0 && activeTab !== 'folders'"
        class="rounded-2xl border border-amber-500/40 bg-amber-950/20 p-5 flex flex-wrap items-center justify-between gap-3"
      >
        <div class="space-y-1">
          <div class="text-sm font-semibold text-amber-200">尚未设置表情包专属目录（已与主二次元图库完全隔离）</div>
          <div class="text-xs text-slate-400">
            请前往「目录与识字」添加你的表情包文件夹，添加后的目录将只出现在表情包库，不会混入主站 AI 打标图库。
          </div>
        </div>
        <button
          class="rounded-xl bg-amber-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-400"
          @click="activeTab = 'folders'; loadMemeFolders()"
        >
          立即添加表情包目录 →
        </button>
      </div>

      <!-- ==================== TAB 1: MEME SEARCH ==================== -->
      <template v-if="activeTab === 'search'">
        <div class="flex flex-wrap items-center gap-2.5">
          <div class="relative flex-1 min-w-[260px]">
            <Search class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              v-model="query"
              class="w-full rounded-xl border border-slate-700 bg-slate-900 py-2.5 pl-10 pr-4 text-sm text-white placeholder-slate-500 outline-none focus:border-amber-500 focus:ring-1 focus:ring-amber-500"
              placeholder="搜表情包里的台词文字 (OCR) 或画面描述（如：猫 哭、无语、晚安），随时 Ctrl+V 贴图搜..."
              @input="onQueryInput"
              @keyup.enter="searchMemes(true)"
            />
          </div>

          <label class="inline-flex items-center gap-1.5 rounded-xl border border-slate-800 bg-slate-900 px-3 py-2.5 text-xs text-slate-300 cursor-pointer">
            <input v-model="onlyWithOcr" type="checkbox" class="accent-amber-500" @change="searchMemes(true)" />
            <FileText class="h-3.5 w-3.5 text-sky-400" /> 只看含文字 (OCR)
          </label>

          <button
            class="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-2.5 text-xs text-slate-200 hover:bg-slate-800"
            @click="searchMemes(false)"
          >
            <RefreshCw class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" /> 刷新
          </button>
        </div>

        <div class="flex items-center justify-between text-xs text-slate-400">
          <span>表情包库共 <strong class="text-white">{{ total }}</strong> 张 · 点击按钮一键复制 PNG 发 QQ/微信/TG</span>
          <div class="flex items-center gap-2" v-if="total > pageSize">
            <button
              class="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 hover:bg-slate-800 disabled:opacity-40"
              :disabled="page <= 1"
              @click="page--; searchMemes(false)"
            >
              上一页
            </button>
            <span class="font-mono text-slate-300">{{ page }} / {{ Math.max(1, Math.ceil(total / pageSize)) }}</span>
            <button
              class="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 hover:bg-slate-800 disabled:opacity-40"
              :disabled="page * pageSize >= total"
              @click="page++; searchMemes(false)"
            >
              下一页
            </button>
          </div>
        </div>

        <div v-if="items.length === 0 && !loading" class="rounded-2xl border border-slate-800 bg-slate-900/50 py-16 text-center text-sm text-slate-400">
          暂无匹配的表情包，换个关键词试试或前往「目录与识字」扫描目录。
        </div>

        <div v-else class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
          <div
            v-for="item in items"
            :key="item.location_id"
            class="group relative flex flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900 transition hover:border-amber-500/60 hover:shadow-lg hover:shadow-amber-500/10"
          >
            <div
              class="relative aspect-square bg-slate-950 overflow-hidden cursor-pointer"
              @click="openPreview(item, items)"
            >
              <img :src="item.thumb_url" :alt="item.filename" loading="lazy" class="h-full w-full object-contain p-1 transition duration-200 group-hover:scale-105" />
              <div
                v-if="item.media_type === 'gif'"
                class="absolute top-1.5 left-1.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-amber-300"
              >
                GIF
              </div>
              <button
                class="absolute bottom-2 right-2 inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold shadow-lg transition"
                :class="copiedId === item.location_id ? 'bg-emerald-600 text-white' : 'bg-amber-500 text-slate-950 hover:bg-amber-400'"
                @click.stop="copyImageToClipboard(item)"
              >
                <Check v-if="copiedId === item.location_id" class="h-3.5 w-3.5" />
                <Copy v-else class="h-3.5 w-3.5" />
                {{ copiedId === item.location_id ? '已复制' : '复制' }}
              </button>
            </div>

            <div class="p-2 space-y-1 text-[11px]">
              <div
                v-if="item.ocr_text"
                class="line-clamp-2 rounded bg-sky-950/50 border border-sky-800/40 px-1.5 py-0.5 text-sky-200 leading-snug"
                :title="item.ocr_text"
              >
                “{{ item.ocr_text }}”
              </div>
              <div class="flex flex-wrap gap-1 overflow-hidden max-h-9">
                <span
                  v-for="t in item.tags.slice(0, 3)"
                  :key="t.tag_name"
                  class="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 truncate max-w-[92px]"
                >
                  {{ t.alias_zh || t.tag_name }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- ==================== TAB 2: REVERSE IMAGE SEARCH (scope=meme) ==================== -->
      <template v-else-if="activeTab === 'reverse'">
        <div
          class="rounded-2xl border-2 border-dashed border-slate-700 bg-slate-900/60 p-6 flex flex-col md:flex-row items-center gap-5 hover:border-amber-500/60 transition"
          @dragover.prevent
          @drop.prevent="onReverseDrop"
        >
          <div class="flex-1 space-y-2 text-center md:text-left">
            <div class="text-sm font-semibold text-white">上传、拖拽或直接按 Ctrl+V 粘贴表情包 / 聊天截图</div>
            <div class="text-xs text-slate-400">
              只在「表情包库」内部检索，绝不混出主图库内容；支持裁切过的半张表情或加了文字的改图。
            </div>
            <div class="flex flex-wrap items-center justify-center md:justify-start gap-3 pt-1 text-xs">
              <label class="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-2 font-semibold text-slate-950 cursor-pointer hover:bg-amber-400">
                <ImagePlus class="h-4 w-4" /> 选择图片
                <input type="file" accept="image/*" class="hidden" @change="onReverseFilePick" />
              </label>
              <label class="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
                <input
                  v-model="reverseCropMode"
                  type="checkbox"
                  class="accent-amber-500"
                  @change="() => { if (lastReverseFile) runReverseSearch(lastReverseFile) }"
                />
                局部裁切增强匹配
              </label>
              <div class="flex items-center gap-2 text-slate-300">
                <span>最低相似度：</span>
                <input v-model.number="reverseMinScore" type="range" min="0.2" max="0.95" step="0.02" class="w-28 accent-amber-500" />
                <span class="font-mono text-amber-300">{{ Math.round(reverseMinScore * 100) }}%</span>
              </div>
            </div>
          </div>
          <img
            v-if="reversePreviewUrl"
            :src="reversePreviewUrl"
            class="h-32 w-32 rounded-xl border border-slate-700 object-contain bg-slate-950 p-1 shrink-0"
          />
        </div>

        <div v-if="reverseWarning" class="rounded-xl border border-amber-600/50 bg-amber-950/30 px-4 py-2.5 text-xs text-amber-200">
          {{ reverseWarning }}
        </div>

        <div v-if="reverseLoading" class="py-16 text-center text-sm text-amber-300">正在表情包库中检索相似表情...</div>
        <div v-else-if="reverseFiltered.length > 0" class="space-y-2.5">
          <div class="text-xs text-slate-400">
            引擎：<code class="text-amber-300">{{ reverseEmbedder }}</code> · 实时显示 {{ reverseFiltered.length }} / {{ reverseRaw.length }} 条相似表情
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
            <div
              v-for="item in reverseFiltered"
              :key="item.location_id"
              class="group overflow-hidden rounded-xl border border-slate-800 bg-slate-900 hover:border-amber-500/70"
            >
              <div class="relative aspect-square bg-slate-950 cursor-pointer" @click="openPreview(item, reverseFiltered)">
                <img :src="item.thumb_url" class="h-full w-full object-contain p-1" />
                <div class="absolute top-1.5 right-1.5 rounded bg-amber-500 px-1.5 py-0.5 text-[11px] font-bold text-slate-950">
                  {{ Math.round((item.similarity || 0) * 100) }}%
                </div>
                <button
                  class="absolute bottom-2 right-2 inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold shadow-lg"
                  :class="copiedId === item.location_id ? 'bg-emerald-600 text-white' : 'bg-amber-500 text-slate-950 hover:bg-amber-400'"
                  @click.stop="copyImageToClipboard(item)"
                >
                  <Check v-if="copiedId === item.location_id" class="h-3 w-3" />
                  <Copy v-else class="h-3 w-3" />
                  {{ copiedId === item.location_id ? '已复制' : '复制' }}
                </button>
              </div>
              <div class="p-2 text-[11px]">
                <div class="truncate text-slate-200">{{ item.filename }}</div>
                <div class="text-[10px] font-mono text-slate-500">{{ item.width }}×{{ item.height }} · {{ formatBytes(item.file_size) }}</div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- ==================== TAB 3: MEME DEDUPLICATION (scope=meme) ==================== -->
      <template v-else-if="activeTab === 'dedup'">
        <div class="rounded-2xl border border-slate-800 bg-slate-900 p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div class="flex flex-wrap items-center gap-3">
            <select v-model="dedupMode" class="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-slate-100">
              <option value="exact">完全相同（文件哈希 100%）</option>
              <option value="variant">近似变体（不同清晰度/压缩/水印）</option>
              <option value="lineart">宽松相似（改字/二次加工表情）</option>
              <option value="custom">自定义相似度阈值</option>
            </select>

            <div v-if="dedupMode !== 'exact'" class="flex items-center gap-2 text-slate-300">
              <span>相似度 ≥</span>
              <input v-model.number="dedupMinSim" type="range" min="0.70" max="0.99" step="0.01" class="w-28 accent-amber-500" />
              <span class="font-mono text-amber-300">{{ Math.round(dedupMinSim * 100) }}%</span>
            </div>

            <button
              class="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-1.5 font-semibold text-slate-950 hover:bg-amber-400"
              :disabled="dedupLoading"
              @click="runMemeDedup"
            >
              <RefreshCw class="h-3.5 w-3.5" :class="{ 'animate-spin': dedupLoading }" />
              {{ dedupLoading ? '扫描中...' : '开始表情包查重' }}
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <button
              v-if="dedupGroups.length > 0"
              class="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-slate-200 hover:bg-slate-700"
              @click="autoMarkLowerRes"
            >
              <Wand2 class="h-3.5 w-3.5 text-amber-400" /> 自动勾选低分辨率重复项
            </button>
            <button
              v-if="dedupMarked.size > 0"
              class="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-500"
              @click="deleteMarkedDedup"
            >
              <Trash2 class="h-3.5 w-3.5" /> 删除选中 ({{ dedupMarked.size }})
            </button>
          </div>
        </div>

        <div v-if="dedupGroups.length === 0 && !dedupLoading" class="rounded-2xl border border-slate-800 bg-slate-900/50 py-16 text-center text-sm text-slate-400">
          表情包库在当前阈值下未发现重复组（仅扫描表情包专属目录，不影响主图库）。
        </div>

        <div v-else class="space-y-4">
          <div class="text-xs text-slate-400">
            共发现 <strong class="text-white">{{ dedupGroups.length }}</strong> 组重复表情（{{ dedupTotalFiles }} 张）· 点击图片勾选待删除项
          </div>
          <div
            v-for="g in dedupGroups"
            :key="g.group_id"
            class="rounded-2xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-2.5"
          >
            <div class="flex items-center justify-between text-xs">
              <span class="font-semibold text-amber-300">组别 {{ g.group_id }} · 相似度 {{ Math.round(g.avg_similarity * 100) }}%（{{ g.items.length }} 张）</span>
            </div>
            <div class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-2.5">
              <div
                v-for="it in g.items"
                :key="it.location_id"
                class="rounded-xl border p-1.5 cursor-pointer transition"
                :class="dedupMarked.has(it.location_id) ? 'border-rose-500 bg-rose-950/30 ring-1 ring-rose-500' : 'border-slate-800 bg-slate-950 hover:border-slate-600'"
                @click="toggleDedupMark(it.location_id)"
              >
                <div class="flex items-center justify-between text-[10px] font-mono mb-1">
                  <span class="text-slate-400">{{ formatBytes(it.file_size) }}</span>
                  <span class="rounded bg-sky-950 px-1 text-sky-300">{{ it.width }}×{{ it.height }}</span>
                </div>
                <div class="relative aspect-square bg-black/40 rounded-lg overflow-hidden">
                  <img :src="it.thumb_url" class="h-full w-full object-contain" />
                  <div
                    v-if="dedupMarked.has(it.location_id)"
                    class="absolute inset-0 flex items-center justify-center bg-rose-950/60 text-xs font-bold text-rose-200"
                  >
                    已标记删除
                  </div>
                </div>
                <div class="mt-1.5 truncate text-[11px] text-slate-200" :title="it.filename">{{ it.filename }}</div>
                <div class="truncate text-[10px] font-mono text-slate-500" :title="it.dir_path">{{ it.dir_path }}</div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- ==================== TAB 4: MEME FOLDERS & OCR MANAGEMENT ==================== -->
      <template v-else-if="activeTab === 'folders'">
        <div class="rounded-2xl border border-slate-800 bg-slate-900 p-4 flex flex-wrap items-center justify-between gap-3">
          <div class="space-y-1">
            <div class="text-sm font-semibold text-white">表情包专属目录管理（与主二次元图库完全隔离）</div>
            <div v-if="scanStatus?.is_scanning" class="text-xs font-mono text-emerald-300">
              正在扫描表情包：{{ scanStatus.scanned_files }} / {{ scanStatus.total_files || '?' }}
              <span v-if="scanStatus.counting_done"> ({{ scanStatus.progress_pct }}%)</span>
              · {{ scanStatus.current_path }}
            </div>
            <div v-else-if="scanStatus?.queued_scans > 0" class="text-xs text-amber-300">
              已加入扫描队列（待后台其他扫描结束后自动开始，无需重复点击）
            </div>
            <div v-else-if="ocrStatus?.running" class="text-xs font-mono text-sky-300">
              正在 OCR 识字：{{ ocrStatus.processed }} / {{ ocrStatus.total }}（识别到文字 {{ ocrStatus.matched }} 张）
            </div>
            <div v-else class="text-xs text-slate-400">
              在这里添加的文件夹会自动标记为「表情包库」并开启 OCR 识字，不会混入主站 AI 打标图库、主站查重或色图整理中。
            </div>
          </div>
          <div class="flex flex-wrap gap-2 text-xs">
            <button
              class="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-2 font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-40"
              :disabled="memeRoots.length === 0"
              @click="startMemeScan()"
            >
              <Play class="h-3.5 w-3.5" /> {{ scanStatus?.is_scanning ? '扫描进行中...' : scanStatus?.queued_scans > 0 ? '已排队等待扫描' : '扫描表情包目录' }}
            </button>
            <button
              class="inline-flex items-center gap-1.5 rounded-xl border border-sky-600/60 bg-sky-950/60 px-3.5 py-2 font-medium text-sky-200 hover:bg-sky-900/60 disabled:opacity-40"
              :disabled="memeRoots.length === 0 || ocrStatus?.running"
              @click="startMemeOcr()"
            >
              <FileText class="h-3.5 w-3.5" /> {{ ocrStatus?.running ? 'OCR 识字中...' : '补跑表情包 OCR 识字' }}
            </button>
          </div>
        </div>

        <!-- Add Meme Folder Bar -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900 p-4 space-y-3">
          <div class="flex flex-wrap items-center gap-2">
            <input
              v-model="manualDirInput"
              class="flex-1 min-w-[260px] rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 outline-none focus:border-amber-500"
              placeholder="点击右侧「浏览目录」选中即自动添加，或粘贴表情包路径后回车"
              @keyup.enter="addMemeFolder(manualDirInput)"
            />
            <button
              class="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-400"
              @click="isAdmin ? (folderPickerOpen = true) : (loginOpen = true)"
            >
              <FolderOpen class="h-4 w-4" /> 浏览并添加目录
            </button>
            <button
              v-if="manualDirInput.trim()"
              class="rounded-xl border border-emerald-600/60 bg-emerald-950/60 px-3.5 py-2 text-xs text-emerald-200 hover:bg-emerald-900/60"
              @click="addMemeFolder(manualDirInput)"
            >
              添加
            </button>
          </div>

          <!-- Folder Table -->
          <div class="overflow-x-auto rounded-xl border border-slate-800">
            <table class="w-full text-left text-xs">
              <thead class="bg-slate-950 text-slate-400 border-b border-slate-800">
                <tr>
                  <th class="px-3 py-2.5">表情包文件夹路径</th>
                  <th class="px-3 py-2.5">实时监听新图</th>
                  <th class="px-3 py-2.5">OCR 识字</th>
                  <th class="px-3 py-2.5">参与表情查重</th>
                  <th class="px-3 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-800/70">
                <tr v-if="memeRoots.length === 0">
                  <td colspan="5" class="px-4 py-8 text-center text-slate-500">
                    暂无表情包专属目录，点击上方「浏览并添加目录」开始。
                  </td>
                </tr>
                <tr v-for="r in memeRoots" :key="r.id" class="hover:bg-slate-800/40">
                  <td class="px-3 py-2.5 font-mono">
                    <div class="text-slate-100">{{ r.path }}</div>
                    <div v-if="!r.exists" class="text-[10px] text-amber-400">当前目录离线或不存在</div>
                  </td>
                  <td class="px-3 py-2.5">
                    <button
                      class="inline-flex items-center gap-1 rounded px-2 py-0.5 border"
                      :class="r.watch_enabled ? 'border-emerald-600/60 bg-emerald-950/60 text-emerald-300' : 'border-slate-700 text-slate-400'"
                      @click="toggleMemeRootField(r, 'watch_enabled')"
                    >
                      <Radio class="h-3 w-3" /> {{ r.watch_enabled ? '监听中' : '关闭' }}
                    </button>
                  </td>
                  <td class="px-3 py-2.5">
                    <button
                      class="rounded px-2 py-0.5 border"
                      :class="r.ocr_enabled ? 'border-sky-600/60 bg-sky-950/60 text-sky-300' : 'border-slate-700 text-slate-400'"
                      @click="toggleMemeRootField(r, 'ocr_enabled')"
                    >
                      {{ r.ocr_enabled ? '✓ 开启' : '关闭' }}
                    </button>
                  </td>
                  <td class="px-3 py-2.5">
                    <button
                      class="rounded px-2 py-0.5 border border-slate-700 text-slate-300"
                      @click="toggleMemeRootField(r, 'participate_dedup')"
                    >
                      {{ r.participate_dedup ? '是' : '否' }}
                    </button>
                  </td>
                  <td class="px-3 py-2.5 text-right space-x-1.5">
                    <button class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700" @click="startMemeScan([r.id])">
                      扫描
                    </button>
                    <button class="rounded-lg border border-sky-700/60 bg-sky-950/60 px-2.5 py-1 text-sky-200 hover:bg-sky-900/60" @click="startMemeOcr(r.path)">
                      识字
                    </button>
                    <button class="text-slate-400 hover:text-rose-400 p-1" @click="removeMemeRoot(r)">
                      <Trash2 class="h-4 w-4 inline" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </main>

    <!-- Full Preview Modal (supports Left/Right/Esc) -->
    <div
      v-if="previewItem"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-6 backdrop-blur-sm"
      @click.self="previewItem = null"
    >
      <button
        v-if="previewList.findIndex((x) => x.location_id === previewItem?.location_id) > 0"
        class="absolute left-4 top-1/2 -translate-y-1/2 rounded-full bg-black/60 p-2.5 text-slate-200 hover:bg-black"
        @click.stop="stepPreview(-1)"
      >
        <ChevronLeft class="h-6 w-6" />
      </button>
      <button
        v-if="previewList.findIndex((x) => x.location_id === previewItem?.location_id) < previewList.length - 1"
        class="absolute right-4 top-1/2 -translate-y-1/2 rounded-full bg-black/60 p-2.5 text-slate-200 hover:bg-black"
        @click.stop="stepPreview(1)"
      >
        <ChevronRight class="h-6 w-6" />
      </button>

      <div class="relative max-w-3xl w-full rounded-2xl border border-slate-800 bg-slate-900 overflow-hidden shadow-2xl">
        <button class="absolute top-3 right-3 z-10 rounded-full bg-black/70 p-1.5 text-slate-200 hover:bg-black" @click="previewItem = null">
          <X class="h-5 w-5" />
        </button>
        <div class="bg-black flex items-center justify-center max-h-[68vh] p-4">
          <img :src="previewItem.raw_url" :alt="previewItem.filename" class="max-h-[64vh] max-w-full object-contain" />
        </div>
        <div class="p-4 space-y-2.5 text-xs">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="font-semibold text-white truncate max-w-md">{{ previewItem.filename }}</div>
            <div class="flex items-center gap-2">
              <button
                class="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 font-semibold text-slate-950 hover:bg-amber-400"
                @click="copyImageToClipboard(previewItem)"
              >
                <Copy class="h-3.5 w-3.5" /> 复制图片发聊天
              </button>
              <button
                v-if="isAdmin"
                class="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/60 px-2.5 py-1.5 text-rose-200 hover:bg-rose-900/60"
                @click="deletePreviewMeme"
              >
                <Trash2 class="h-3.5 w-3.5" /> 删除
              </button>
            </div>
          </div>
          <div v-if="previewItem.ocr_text" class="rounded-lg border border-sky-800/50 bg-sky-950/40 px-3 py-2 text-sky-200">
            <span class="font-semibold text-sky-400">识别文字 (OCR)：</span>{{ previewItem.ocr_text }}
          </div>
          <div class="flex flex-wrap gap-1.5">
            <span v-for="t in previewItem.tags.slice(0, 14)" :key="t.tag_name" class="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
              {{ t.alias_zh ? `${t.alias_zh} (${t.tag_name})` : t.tag_name }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <FolderPickerModal
      :open="folderPickerOpen"
      title="选择表情包专属目录（确认后立即添加并与主图库隔离）"
      @close="folderPickerOpen = false"
      @select="(p) => { folderPickerOpen = false; addMemeFolder(p) }"
    />
    <LoginModal
      :open="loginOpen"
      :webauthn-available="webauthnAvailable"
      :has-passkeys="hasPasskeys"
      @close="loginOpen = false"
      @logged-in="loginOpen = false; refreshAuth(); showToast('管理员登录成功')"
    />
  </div>
</template>
