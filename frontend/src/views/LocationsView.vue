<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  Play,
  HardDrive,
  Shield,
  Eye,
  Trash2,
  Usb,
  RefreshCw,
  FolderOpen,
  Radio,
  ArrowRightCircle,
  Ban,
  ArrowUp,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import { formatBytes, type ScanRootItem, type VolumeItem } from '@/types'
import FolderTreeNode from '@/components/FolderTreeNode.vue'

const roots = ref<ScanRootItem[]>([])
const volumes = ref<VolumeItem[]>([])
const devices = ref<any[]>([])
const supportsMount = ref(false)
const scanStatus = ref<any>(null)
const ocrStatus = ref<any>({ running: false, processed: 0, total: 0, matched: 0, message: '' })

// Default flags for newly added Include folders
const newProtected = ref(false)
const newWatch = ref(true)
const newOcr = ref(false)
const msg = ref('')

// Left-pane persistent directory tree (Duplicate Cleaner Pro 5 style)
const treeRootPath = ref('')
const treeParentPath = ref('')
const treeEntries = ref<{ name: string; path: string }[]>([])
const treeLoading = ref(false)
const treeError = ref('')
const selectedTreePath = ref('')
const treeRefreshKey = ref(0)

let pollTimer: number | undefined

const addedMap = computed<Record<string, boolean>>(() => {
  const m: Record<string, boolean> = {}
  for (const r of roots.value) {
    m[r.path] = !!r.included
  }
  return m
})

async function loadTree(path = '') {
  treeLoading.value = true
  treeError.value = ''
  try {
    const res = await api.browseDir(path)
    treeRootPath.value = res.current || ''
    treeParentPath.value = res.parent || ''
    treeEntries.value = res.entries || []
    treeRefreshKey.value++
    if (res.error) treeError.value = res.error
  } catch (e: any) {
    treeError.value = e.message || '读取目录失败'
  } finally {
    treeLoading.value = false
  }
}

async function loadAll() {
  const [r, d, s, o] = await Promise.all([
    api.listScanRoots(),
    api.listDevices(),
    api.getScanStatus(),
    api.getOcrStatus(),
  ])
  roots.value = r.roots || []
  volumes.value = r.volumes || []
  devices.value = d.devices || []
  supportsMount.value = !!d.supports_mount
  scanStatus.value = s
  ocrStatus.value = o || ocrStatus.value
}

async function addRootDirect(targetPath: string, included: boolean) {
  const clean = (targetPath || '').trim()
  if (!clean) return
  msg.value = ''
  try {
    await api.createScanRoot({
      path: clean,
      library_type: 'anime',
      included,
      is_protected: included ? newProtected.value : false,
      watch_enabled: included ? newWatch.value : false,
      ocr_enabled: included ? newOcr.value : false,
      scan_subdirs: true,
      participate_dedup: true,
    })
    msg.value = `已添加${included ? '包含' : '排除'}目录：${clean}`
    await loadAll()
  } catch (e: any) {
    msg.value = e.message || '添加失败'
  }
}

async function triggerOcr(dirPrefix = '') {
  try {
    const res = await api.runOcrBackfill(dirPrefix, false)
    msg.value = res.message || '已开始后台 OCR 识字'
    await loadAll()
  } catch (e: any) {
    msg.value = e.message || 'OCR 启动失败'
  }
}

async function toggleField(root: ScanRootItem, field: keyof ScanRootItem) {
  await api.updateScanRoot(root.id, { [field]: !root[field] })
  await loadAll()
}

async function removeRoot(id: number) {
  await api.deleteScanRoot(id)
  await loadAll()
}

async function triggerScan(rootIds?: number[]) {
  const res = await api.startScan({ root_ids: rootIds || null, library_type: 'anime', enqueue_untagged: true })
  msg.value = res.message || '已开始扫描'
  await loadAll()
}

async function mountDev(dev: any) {
  const res = await api.mountDevice({ device_path: dev.device_path, mount_name: dev.label || dev.name })
  msg.value = res.ok ? `已挂载到 ${res.mount_point}，左侧目录树已自动定位到该盘` : res.error
  await loadAll()
  if (res.ok && res.mount_point) {
    selectedTreePath.value = res.mount_point
    await loadTree(res.mount_point)
  }
}

async function unmountDev(mp: string) {
  const res = await api.unmountDevice(mp)
  msg.value = res.ok ? `已安全卸载 ${mp}（该盘已打标缓存会永久保留，离线时仅隐藏）` : res.error
  await loadAll()
}

async function forgetOfflineVolume(vol: VolumeItem) {
  if (!confirm(`确定忘记离线设备「${vol.name}」吗？其独占图片的标签缓存将进入 30 天回收窗口。`)) return
  await api.removeOfflineVolume(vol.id)
  await loadAll()
}

function formatEta(sec: number | null | undefined): string {
  if (sec == null || sec < 0) return ''
  if (sec < 60) return `${sec} 秒`
  const m = Math.floor(sec / 60)
  const s = sec % 60
  if (m < 60) return `${m} 分 ${s} 秒`
  const h = Math.floor(m / 60)
  return `${h} 小时 ${m % 60} 分`
}

onMounted(() => {
  loadAll()
  loadTree('')
  pollTimer = window.setInterval(async () => {
    try {
      scanStatus.value = await api.getScanStatus()
    } catch {
      // ignore
    }
  }, 3000)
})
onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>

<template>
  <div class="space-y-4">
    <!-- Live Scan Progress Banner -->
    <div class="card p-4 space-y-2.5">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div class="space-y-1 min-w-0 flex-1">
          <div class="flex items-center gap-2 font-semibold text-white">
            <HardDrive class="h-5 w-5 text-indigo-400" />
            <span>扫描位置与文件感知管理（Duplicate Cleaner Pro 5 风格左右直选）</span>
          </div>
          <div v-if="scanStatus?.is_scanning" class="text-xs text-emerald-300 font-mono truncate">
            正在扫描：{{ scanStatus.scanned_files }} / {{ scanStatus.total_files || '?' }}
            <span v-if="!scanStatus.counting_done" class="text-sky-300"> (统计总数中...)</span>
            <span v-else class="text-indigo-300 font-bold"> ({{ scanStatus.progress_pct }}%)</span>
            · {{ scanStatus.speed_fps || 0 }} 个/秒
            <span v-if="scanStatus.eta_sec != null"> · 预计剩余 {{ formatEta(scanStatus.eta_sec) }}</span>
            · 复用 {{ scanStatus.cache_hits }} / 新增 {{ scanStatus.new_contents }}
          </div>
          <div v-else class="text-xs text-slate-400">
            实时文件感知监听目录数：{{ scanStatus?.watcher?.watched_paths?.length || 0 }} · 左侧展开目录树，悬停点 + / × 或点中间箭头即可批量快速添加包含/排除目录
          </div>
        </div>

        <div class="flex flex-wrap gap-2 items-center shrink-0">
          <span v-if="ocrStatus?.running" class="text-xs text-sky-300 font-mono">
            OCR 识字中 {{ ocrStatus.processed }}/{{ ocrStatus.total }} (有字:{{ ocrStatus.matched }})
          </span>
          <button class="btn-secondary text-xs" :disabled="ocrStatus?.running" @click="triggerOcr('')">
            补跑 OCR 识字
          </button>
          <button class="btn-secondary text-xs" @click="loadAll">
            <RefreshCw class="h-3.5 w-3.5" /> 刷新状态
          </button>
          <button class="btn-primary text-xs" :disabled="scanStatus?.is_scanning" @click="triggerScan()">
            <Play class="h-3.5 w-3.5" /> {{ scanStatus?.is_scanning ? '扫描进行中...' : '立即全量增量扫描' }}
          </button>
        </div>
      </div>

      <!-- Visual Progress Bar when scanning -->
      <div v-if="scanStatus?.is_scanning" class="space-y-1">
        <div class="h-2 w-full rounded-full bg-surface-950 overflow-hidden border border-slate-800">
          <div
            class="h-full bg-gradient-to-r from-indigo-500 via-sky-400 to-emerald-400 transition-all duration-500"
            :style="{ width: `${Math.min(100, Math.max(2, scanStatus.progress_pct || 0))}%` }"
          />
        </div>
        <div class="text-[11px] font-mono text-slate-400 truncate" :title="scanStatus.current_path">
          当前文件：{{ scanStatus.current_path }}
        </div>
      </div>
    </div>

    <div
      v-if="msg"
      class="fixed top-16 left-1/2 -translate-x-1/2 z-50 w-[min(92vw,42rem)] flex items-center justify-between gap-3 rounded-xl border border-indigo-500/60 bg-indigo-950/95 px-4 py-2.5 text-xs text-indigo-100 shadow-2xl backdrop-blur-md"
    >
      <span>{{ msg }}</span>
      <button class="shrink-0 text-indigo-300/80 hover:text-white px-1" title="关闭提示" @click="msg = ''">✕</button>
    </div>

    <!-- Duplicate Cleaner Pro 5 Style Split-Pane: Left Directory Tree -> Center Arrows -> Right Search Locations -->
    <div class="flex flex-col lg:flex-row gap-3 items-stretch lg:h-[calc(100vh-220px)] lg:min-h-[540px]">
      <!-- Left Pane: Persistent Expandable Directory Tree -->
      <div class="card w-full lg:w-[340px] shrink-0 flex flex-col overflow-hidden min-h-0">
        <div class="flex items-center justify-between border-b border-slate-800 bg-emerald-950/30 px-3 py-2">
          <span class="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
            <FolderOpen class="h-4 w-4" /> 可操作文件夹（双击展开）
          </span>
          <div class="flex items-center gap-1">
            <button
              class="rounded border border-slate-700 bg-surface-900 px-1.5 py-0.5 text-[11px] text-slate-300 hover:bg-surface-800 disabled:opacity-40"
              :disabled="!treeRootPath"
              title="返回上级目录"
              @click="loadTree(treeParentPath)"
            >
              <ArrowUp class="h-3 w-3 inline" /> 上级
            </button>
            <button
              class="rounded border border-slate-700 bg-surface-900 px-1.5 py-0.5 text-[11px] text-slate-300 hover:bg-surface-800"
              title="刷新目录树"
              @click="loadTree(treeRootPath)"
            >
              <RefreshCw class="h-3 w-3" />
            </button>
          </div>
        </div>

        <div class="p-2 border-b border-slate-800/80 flex gap-1.5">
          <input
            v-model="treeRootPath"
            class="input flex-1 py-1 text-[11px] font-mono"
            placeholder="输入路径回车跳转，如 /mnt"
            @keyup.enter="loadTree(treeRootPath)"
          />
          <button class="btn-secondary py-1 px-2 text-[11px]" @click="loadTree(treeRootPath)">跳转</button>
        </div>

        <div v-if="treeError" class="mx-2 mt-2 rounded bg-rose-950/60 border border-rose-700/50 px-2 py-1 text-[11px] text-rose-200">
          {{ treeError }}
        </div>

        <div class="flex-1 min-h-0 overflow-y-auto bg-surface-950/70 p-1.5 space-y-0.5 max-h-[460px] lg:max-h-none">
          <div v-if="treeLoading" class="p-4 text-center text-xs text-slate-400">加载目录树中...</div>
          <div v-else-if="treeEntries.length === 0" class="p-4 text-center text-xs text-slate-500">该目录下无子文件夹</div>
          <FolderTreeNode
            v-for="entry in treeEntries"
            :key="`${treeRefreshKey}-${entry.path}`"
            :node="entry"
            :depth="0"
            :selected-path="selectedTreePath"
            :added-map="addedMap"
            @select="(p) => { selectedTreePath = p }"
            @add="(p, inc) => addRootDirect(p, inc)"
          />
        </div>
      </div>

      <!-- Center Transfer Arrows (just like Duplicate Cleaner Pro 5) -->
      <div class="flex lg:flex-col items-center justify-center gap-2 py-1 lg:py-0 shrink-0">
        <button
          class="inline-flex items-center gap-1 rounded-xl border border-emerald-600/60 bg-emerald-950/60 px-2.5 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-700 hover:text-white transition disabled:opacity-35"
          :disabled="!selectedTreePath"
          :title="selectedTreePath ? `添加包含目录：${selectedTreePath}` : '先在左侧点选一个文件夹'"
          @click="addRootDirect(selectedTreePath, true)"
        >
          <ArrowRightCircle class="h-4 w-4" />
          <span>包含</span>
        </button>
        <button
          class="inline-flex items-center gap-1 rounded-xl border border-rose-600/60 bg-rose-950/60 px-2.5 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-700 hover:text-white transition disabled:opacity-35"
          :disabled="!selectedTreePath"
          :title="selectedTreePath ? `添加排除目录：${selectedTreePath}` : '先在左侧点选一个文件夹'"
          @click="addRootDirect(selectedTreePath, false)"
        >
          <Ban class="h-4 w-4" />
          <span>排除</span>
        </button>
      </div>

      <!-- Right Pane: Search Locations Table -->
      <div class="card flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-emerald-950/30 px-3 py-2 text-xs">
          <span class="font-semibold text-emerald-300">搜索位置（已添加 {{ roots.length }} 个）</span>
          <div class="flex flex-wrap items-center gap-3 text-[11px] text-slate-300">
            <span class="text-slate-400">新添加默认项：</span>
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input v-model="newProtected" type="checkbox" class="accent-amber-500" />
              受保护
            </label>
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input v-model="newWatch" type="checkbox" class="accent-emerald-500" />
              文件感知
            </label>
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input v-model="newOcr" type="checkbox" class="accent-sky-500" />
              OCR识字
            </label>
          </div>
        </div>

        <div class="flex-1 min-h-0 overflow-auto max-h-[480px] lg:max-h-none">
          <table class="w-full text-left text-xs">
            <thead class="sticky top-0 bg-surface-950 text-slate-400 border-b border-slate-800 z-10">
              <tr>
                <th class="px-3 py-2">文件夹路径</th>
                <th class="px-3 py-2">状态</th>
                <th class="px-3 py-2">已保护</th>
                <th class="px-3 py-2">子目录</th>
                <th class="px-3 py-2">查重</th>
                <th class="px-3 py-2">监听</th>
                <th class="px-3 py-2">OCR</th>
                <th class="px-3 py-2 text-right">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              <tr v-if="roots.length === 0">
                <td colspan="8" class="px-4 py-12 text-center text-slate-500">
                  尚未添加任何目录，直接在左侧目录树悬停点 <strong>+</strong>（包含）或 <strong>×</strong>（排除），或选中后点中间箭头添加。
                </td>
              </tr>
              <tr v-for="r in roots" :key="r.id" class="hover:bg-surface-800/40">
                <td class="px-3 py-2 font-mono">
                  <div class="text-slate-200 break-all">{{ r.path }}</div>
                  <div v-if="!r.exists" class="text-[10px] text-amber-400">当前目录离线或未挂载</div>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button
                    class="rounded px-2 py-0.5 font-medium"
                    :class="r.included ? 'bg-emerald-950 text-emerald-300 border border-emerald-700/50' : 'bg-rose-950 text-rose-300 border border-rose-700/50'"
                    @click="toggleField(r, 'included')"
                  >
                    {{ r.included ? '✓ 已包含' : '✕ 已排除' }}
                  </button>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button
                    class="inline-flex items-center gap-1 rounded px-2 py-0.5 border"
                    :class="r.is_protected ? 'border-amber-600/60 bg-amber-950/60 text-amber-300' : 'border-slate-700 text-slate-400'"
                    @click="toggleField(r, 'is_protected')"
                  >
                    <Shield class="h-3 w-3" /> {{ r.is_protected ? '是' : '否' }}
                  </button>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button class="rounded border border-slate-700 px-2 py-0.5 text-slate-300" @click="toggleField(r, 'scan_subdirs')">
                    {{ r.scan_subdirs ? '是' : '否' }}
                  </button>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button class="rounded border border-slate-700 px-2 py-0.5 text-slate-300" @click="toggleField(r, 'participate_dedup')">
                    {{ r.participate_dedup ? '是' : '否' }}
                  </button>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button
                    class="inline-flex items-center gap-1 rounded px-2 py-0.5 border"
                    :class="r.watch_enabled ? 'border-emerald-600/60 bg-emerald-950/60 text-emerald-300' : 'border-slate-700 text-slate-400'"
                    @click="toggleField(r, 'watch_enabled')"
                  >
                    <Radio class="h-3 w-3" /> {{ r.watch_enabled ? '开' : '关' }}
                  </button>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <button
                    class="rounded px-2 py-0.5 border"
                    :class="r.ocr_enabled ? 'border-sky-600/60 bg-sky-950/60 text-sky-300' : 'border-slate-700 text-slate-400'"
                    @click="toggleField(r, 'ocr_enabled')"
                  >
                    {{ r.ocr_enabled ? '开' : '关' }}
                  </button>
                </td>
                <td class="px-3 py-2 text-right whitespace-nowrap space-x-1">
                  <button v-if="r.included" class="btn-secondary py-0.5 px-2 text-xs" @click="triggerScan([r.id])">扫描</button>
                  <button class="text-slate-400 hover:text-rose-400 p-1" @click="removeRoot(r.id)">
                    <Trash2 class="h-4 w-4 inline" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- TrueNAS External NTFS Devices + Volume Cache Protection -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div class="card p-4 space-y-3">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 font-semibold text-sm text-white">
            <Usb class="h-4 w-4 text-sky-400" />
            外接存储设备（支持 TrueNAS 硬盘笼 NTFS 一键挂载）
          </div>
        </div>
        <div v-if="devices.length === 0" class="text-xs text-slate-500 py-4">未检测到外接分区设备</div>
        <div v-else class="space-y-2 text-xs">
          <div
            v-for="d in devices"
            :key="d.device_path"
            class="flex items-center justify-between rounded-lg border border-slate-800 bg-surface-950 p-2.5"
          >
            <div>
              <div class="font-semibold text-slate-200">
                {{ d.label || d.name }}
                <span class="ml-1 rounded bg-slate-800 px-1.5 py-0.5 uppercase text-[10px] text-sky-300">{{ d.fstype }}</span>
              </div>
              <div class="font-mono text-[11px] text-slate-400">
                {{ d.device_path }} · {{ formatBytes(d.size_bytes) }}
                <span v-if="d.mountpoint"> → {{ d.mountpoint }}</span>
              </div>
            </div>
            <div class="flex gap-1.5">
              <button
                v-if="d.mounted"
                class="btn-secondary py-1 text-xs"
                @click="selectedTreePath = d.mountpoint; loadTree(d.mountpoint)"
              >
                <FolderOpen class="h-3.5 w-3.5" /> 定位到左侧树
              </button>
              <button
                v-if="supportsMount && !d.mounted"
                class="btn-emerald py-1 text-xs"
                @click="mountDev(d)"
              >
                一键挂载
              </button>
              <button
                v-if="supportsMount && d.mounted && d.mountpoint.startsWith('/mnt/amt_external')"
                class="btn-danger py-1 text-xs"
                @click="unmountDev(d.mountpoint)"
              >
                安全卸载
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Registered Volumes (Offline Drive Cache Protection) -->
      <div class="card p-4 space-y-3">
        <div class="flex items-center gap-2 font-semibold text-sm text-white">
          <Eye class="h-4 w-4 text-emerald-400" />
          已索引存储卷（拔掉的移动盘标签永久受保护）
        </div>
        <div v-if="volumes.length === 0" class="text-xs text-slate-500 py-4">扫描目录后将自动记录所属存储卷</div>
        <div v-else class="space-y-2 text-xs">
          <div
            v-for="v in volumes"
            :key="v.id"
            class="flex items-center justify-between rounded-lg border border-slate-800 bg-surface-950 p-2.5"
          >
            <div>
              <div class="flex items-center gap-2">
                <span class="h-2 w-2 rounded-full" :class="v.is_online ? 'bg-emerald-400' : 'bg-slate-500'" />
                <span class="font-semibold text-slate-200">{{ v.name }}</span>
                <span class="text-[10px] text-slate-400">{{ v.is_online ? '在线' : '离线（缓存受保护，前端已隐藏）' }}</span>
              </div>
              <div class="font-mono text-[11px] text-slate-500 mt-0.5">{{ v.mount_point }}</div>
            </div>
            <button
              v-if="!v.is_online"
              class="btn-secondary py-1 text-xs text-rose-300"
              @click="forgetOfflineVolume(v)"
            >
              移除离线记录
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
