<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref } from 'vue'
import {
  Wand2,
  Grid2x2,
  List,
  TableProperties,
  Trash2,
  ArrowUp,
  ArrowDown,
  Maximize2,
  FolderOpen,
  Shield,
  RefreshCw,
  Pencil,
  ArrowLeftRight,
  Filter,
  Sparkles,
  X,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState } from '@/stores/auth'
import { formatBytes, formatRatingZh, type DedupGroup } from '@/types'
import DedupCompareModal from '@/components/DedupCompareModal.vue'
import FolderPickerModal from '@/components/FolderPickerModal.vue'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)

// Query controls
const mode = ref<'exact' | 'variant' | 'lineart' | 'custom'>('variant')
const minSimilarity = ref(0.82)
const ignoreSameFolder = ref(false)
const maxGroups = ref(1000)
const dirPrefix = ref('')
const excludeDirs = ref<string[]>([])
const includeTagsInput = ref('')
const excludeTagsInput = ref('')
const ratingFilter = ref('')
const excludeAi = ref(false)
const maxAiScore = ref(0.7)
const showFilters = ref(true)
const loading = ref(false)
const rebuilding = ref(false)
const groups = ref<DedupGroup[]>([])
const totalFiles = ref(0)
const totalBytes = ref(0)

// View controls (Duplicate Cleaner Pro 5 style)
const showAssistant = ref(true)
const viewMode = ref<'grid' | 'list' | 'detail'>('grid')
const thumbSize = ref(200)
const showSize = ref(true)
const showFilename = ref(true)
const showFolder = ref(true)

// Selection & keyboard focus
const markedIds = ref<Set<number>>(new Set())
const focusedLocationId = ref<number | null>(null)
const compareOpen = ref(false)
const compareGroupIdx = ref(0)
const compareItemIdx = ref(0)
const pickerTarget = ref<'filter' | 'exclude' | 'assistant' | null>(null)

// Selection Assistant rules (ordered by priority, matching screenshot #3)
const assistantRules = ref([
  { rule: 'smallest_resolution', label: '最小图像尺寸 (分辨率)', enabled: true, value: '' },
  { rule: 'smallest_size', label: '每组中最小的文件体积', enabled: true, value: '' },
  { rule: 'earliest_mtime', label: '文件修改日期最早', enabled: false, value: '' },
  { rule: 'highest_ai_score', label: 'AI 生成评分更高', enabled: false, value: '' },
  { rule: 'longest_filename', label: '每组中最长文件名', enabled: false, value: '' },
  { rule: 'longest_path', label: '每组中最长路径名', enabled: false, value: '' },
  { rule: 'filename_contains', label: '文件名包含文本', enabled: false, value: '' },
  { rule: 'filename_not_contains', label: '文件名不包含文本', enabled: false, value: '' },
])
const keepExistingMarks = ref(true)
const textField = ref<'filename' | 'dir_path' | 'tag'>('filename')
const textPattern = ref('')
const textRegex = ref(false)
const targetDir = ref('')
const targetIncludeSubdirs = ref(true)

const statusMsg = ref('')
const DEDUP_CACHE_KEY = 'amt_dedup_cache_v1'

function saveDedupCache() {
  try {
    const payload = {
      ts: Date.now(),
      mode: mode.value,
      minSimilarity: minSimilarity.value,
      ignoreSameFolder: ignoreSameFolder.value,
      maxGroups: maxGroups.value,
      dirPrefix: dirPrefix.value,
      excludeDirs: excludeDirs.value,
      includeTagsInput: includeTagsInput.value,
      excludeTagsInput: excludeTagsInput.value,
      ratingFilter: ratingFilter.value,
      excludeAi: excludeAi.value,
      maxAiScore: maxAiScore.value,
      groups: groups.value,
      totalFiles: totalFiles.value,
      totalBytes: totalBytes.value,
      markedIds: Array.from(markedIds.value),
    }
    localStorage.setItem(DEDUP_CACHE_KEY, JSON.stringify(payload))
  } catch {
    // Quota exceeded on very large result sets — safely ignore
  }
}

function loadDedupCache(): boolean {
  try {
    const raw = localStorage.getItem(DEDUP_CACHE_KEY)
    if (!raw) return false
    const data = JSON.parse(raw)
    if (!data || !Array.isArray(data.groups)) return false
    if (data.mode) mode.value = data.mode
    if (typeof data.minSimilarity === 'number') minSimilarity.value = data.minSimilarity
    if (typeof data.ignoreSameFolder === 'boolean') ignoreSameFolder.value = data.ignoreSameFolder
    if (typeof data.maxGroups === 'number') maxGroups.value = data.maxGroups
    if (typeof data.dirPrefix === 'string') dirPrefix.value = data.dirPrefix
    if (Array.isArray(data.excludeDirs)) excludeDirs.value = data.excludeDirs
    if (typeof data.includeTagsInput === 'string') includeTagsInput.value = data.includeTagsInput
    if (typeof data.excludeTagsInput === 'string') excludeTagsInput.value = data.excludeTagsInput
    if (typeof data.ratingFilter === 'string') ratingFilter.value = data.ratingFilter
    if (typeof data.excludeAi === 'boolean') excludeAi.value = data.excludeAi
    if (typeof data.maxAiScore === 'number') maxAiScore.value = data.maxAiScore
    groups.value = data.groups
    totalFiles.value = data.totalFiles || 0
    totalBytes.value = data.totalBytes || 0
    markedIds.value = new Set(Array.isArray(data.markedIds) ? data.markedIds : [])
    if (data.ts) {
      const t = new Date(data.ts)
      const hh = String(t.getHours()).padStart(2, '0')
      const mm = String(t.getMinutes()).padStart(2, '0')
      statusMsg.value = `已从本地缓存恢复上次查重结果（${hh}:${mm}，共 ${groups.value.length} 组）；点「查找相似组」可重新扫描`
    }
    return true
  } catch {
    return false
  }
}

const allLocationIds = computed(() => groups.value.flatMap((g) => g.items.map((i) => i.location_id)))

async function rebuildVectors() {
  rebuilding.value = true
  statusMsg.value = '正在从缩略图快速重建零均值视觉特征索引（无需重新打标）...'
  try {
    const res = await api.rebuildEmbeddings()
    statusMsg.value = `特征索引重建完成：已更新 ${res.updated} 张图（引擎：${res.embedder}），正在重新聚簇...`
    await runQuery()
  } finally {
    rebuilding.value = false
  }
}

function parseTagList(raw: string): string[] {
  return raw
    .split(/[\s,，]+/)
    .map((x) => x.trim())
    .filter(Boolean)
}

async function runQuery() {
  loading.value = true
  statusMsg.value = ''
  try {
    const res = await api.queryDedupGroups({
      mode: mode.value,
      min_similarity: minSimilarity.value,
      ignore_same_folder: ignoreSameFolder.value,
      dir_prefix: dirPrefix.value.trim(),
      exclude_dirs: excludeDirs.value,
      include_tags: parseTagList(includeTagsInput.value),
      exclude_tags: parseTagList(excludeTagsInput.value),
      ratings: ratingFilter.value ? ratingFilter.value.split(',') : [],
      include_ai: !excludeAi.value,
      max_ai_score: excludeAi.value ? maxAiScore.value : 1.0,
      max_groups: maxGroups.value,
    })
    groups.value = res.groups || []
    totalFiles.value = res.total_files || 0
    totalBytes.value = res.total_bytes || 0
    markedIds.value = new Set()
    if (groups.value.length >= maxGroups.value) {
      statusMsg.value = `已达当前上限（${maxGroups.value} 组），实际可能还有更多相似组，可在上方调大「最多显示组数」`
    }
    saveDedupCache()
  } finally {
    loading.value = false
  }
}

function toggleMark(locationId: number) {
  const s = new Set(markedIds.value)
  if (s.has(locationId)) s.delete(locationId)
  else s.add(locationId)
  markedIds.value = s
  saveDedupCache()
}

function openCompare(gIdx: number, iIdx: number) {
  compareGroupIdx.value = gIdx
  compareItemIdx.value = iIdx
  compareOpen.value = true
}

function moveRule(idx: number, delta: number) {
  const target = idx + delta
  if (target < 0 || target >= assistantRules.value.length) return
  const arr = [...assistantRules.value]
  const tmp = arr[idx]
  arr[idx] = arr[target]
  arr[target] = tmp
  assistantRules.value = arr
}

async function applyGroupAssistant() {
  if (groups.value.length === 0) return
  const res = await api.runSelectionAssistant({
    groups: groups.value.map((g) => g.items.map((i) => i.location_id)),
    action: 'by_group',
    rules: assistantRules.value.map((r) => ({ rule: r.rule, value: r.value, enabled: r.enabled })),
    keep_existing: keepExistingMarks.value,
    existing_marked: Array.from(markedIds.value),
  })
  markedIds.value = new Set(res.marked_ids || [])
}

async function applyTextAssistant(unmark = false) {
  if (!textPattern.value.trim() || groups.value.length === 0) return
  const res = await api.runSelectionAssistant({
    groups: groups.value.map((g) => g.items.map((i) => i.location_id)),
    action: 'by_text',
    text_field: textField.value,
    text_pattern: textPattern.value,
    use_regex: textRegex.value,
    unmark_mode: unmark,
    keep_existing: true,
    existing_marked: Array.from(markedIds.value),
  })
  markedIds.value = new Set(res.marked_ids || [])
}

async function applyDirAssistant(dirMode: 'mark_outside' | 'mark_inside') {
  if (!targetDir.value.trim() || groups.value.length === 0) return
  const res = await api.runSelectionAssistant({
    groups: groups.value.map((g) => g.items.map((i) => i.location_id)),
    action: 'by_dir',
    target_dir: targetDir.value,
    include_subdirs: targetIncludeSubdirs.value,
    dir_mode: dirMode,
    keep_existing: true,
    existing_marked: Array.from(markedIds.value),
  })
  markedIds.value = new Set(res.marked_ids || [])
}

function invertAllMarks() {
  const next = new Set<number>()
  for (const id of allLocationIds.value) {
    if (!markedIds.value.has(id)) next.add(id)
  }
  markedIds.value = next
}

async function renameCard(item: any) {
  const next = prompt('请输入新的文件名（留空扩展名会自动保留原扩展名）：', item.filename)
  if (!next || !next.trim() || next.trim() === item.filename) return
  try {
    const res = await api.renameItem(item.location_id, next.trim())
    item.filename = res.filename
    item.file_path = res.file_path
    item.ext = res.ext
    statusMsg.value = `已重命名为 ${res.filename}`
  } catch (e: any) {
    statusMsg.value = `重命名失败: ${e.message}`
  }
}

async function swapGroupPair(grp: DedupGroup) {
  if (grp.items.length < 2) return
  // If user checked exactly 2 items in this group, swap those two; otherwise swap top 2 items
  const checkedInGroup = grp.items.filter((i) => markedIds.value.has(i.location_id))
  const [a, b] = checkedInGroup.length === 2 ? checkedInGroup : [grp.items[0], grp.items[1]]
  try {
    const res = await api.swapFilenames(a.location_id, b.location_id, true)
    a.filename = res.a.filename
    a.file_path = res.a.file_path
    b.filename = res.b.filename
    b.file_path = res.b.file_path
    statusMsg.value = `已互换文件名：${res.a.filename} ↔ ${res.b.filename}`
  } catch (e: any) {
    statusMsg.value = `互换文件名失败: ${e.message}`
  }
}

async function deleteMarked() {
  if (markedIds.value.size === 0) return
  if (!confirm(`确定要从磁盘永久删除已标记的 ${markedIds.value.size} 个重复文件吗？（受保护目录中的文件会自动跳过）`)) {
    return
  }
  const res = await api.deleteDuplicates({
    location_ids: Array.from(markedIds.value),
    delete_from_disk: true,
  })
  statusMsg.value = `已删除 ${res.deleted} 个文件` + (res.skipped_protected?.length ? `，跳过受保护目录 ${res.skipped_protected.length} 个` : '')
  await runQuery()
}

function onKeydown(e: KeyboardEvent) {
  if (compareOpen.value) return
  const tag = (e.target as HTMLElement)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  if (e.key === ' ' && focusedLocationId.value !== null) {
    e.preventDefault()
    toggleMark(focusedLocationId.value)
  }
}

onMounted(() => {
  if (!loadDedupCache()) {
    runQuery()
  }
})
onActivated(() => window.addEventListener('keydown', onKeydown))
onDeactivated(() => window.removeEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="flex flex-col gap-3 h-[calc(100vh-88px)]">
    <!-- Top Duplicate Cleaner Pro 5 Inspired Toolbar -->
    <div class="card px-3 py-2.5 flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <button
          class="btn text-xs"
          :class="showAssistant ? 'bg-emerald-600 text-white' : 'btn-secondary'"
          @click="showAssistant = !showAssistant"
        >
          <Wand2 class="h-4 w-4" /> 选择助手
        </button>

        <button
          class="btn text-xs"
          :class="showFilters ? 'bg-indigo-600/80 text-white' : 'btn-secondary'"
          @click="showFilters = !showFilters"
        >
          <Filter class="h-3.5 w-3.5" /> 筛选过滤
        </button>

        <select v-model="mode" class="input text-xs py-1">
          <option value="exact">完全一致 (BLAKE3 哈希)</option>
          <option value="variant">高度相似 (差分/微调/缩放 ≥88%)</option>
          <option value="lineart">结构相似 (线稿-半成品-成品 ≥72%)</option>
          <option value="custom">自定义视觉阈值</option>
        </select>

        <div v-if="mode !== 'exact'" class="flex items-center gap-1.5 text-xs text-slate-300">
          <span>阈值</span>
          <input v-model.number="minSimilarity" type="range" min="0.55" max="0.99" step="0.01" class="w-24 accent-indigo-500" />
          <span class="font-mono text-indigo-300 w-10">{{ Math.round(minSimilarity * 100) }}%</span>
        </div>

        <label class="inline-flex items-center gap-1 text-xs text-slate-300 cursor-pointer">
          <input v-model="ignoreSameFolder" type="checkbox" class="accent-indigo-500" />
          忽略同目录重复
        </label>

        <select v-model.number="maxGroups" class="input text-xs py-1" title="最多返回多少组相似文件">
          <option :value="200">最多 200 组</option>
          <option :value="500">最多 500 组</option>
          <option :value="1000">最多 1000 组</option>
          <option :value="2000">最多 2000 组</option>
          <option :value="5000">最多 5000 组</option>
        </select>

        <button class="btn-primary text-xs py-1" :disabled="loading" @click="runQuery">
          <RefreshCw class="h-3.5 w-3.5" :class="loading ? 'animate-spin' : ''" /> 查找相似组
        </button>

        <button
          class="btn-secondary text-xs py-1"
          :disabled="rebuilding"
          title="切换向量模型（如升级到 v2 或 DINOv2）后点此快速重算特征，无需重打标"
          @click="rebuildVectors"
        >
          {{ rebuilding ? '重建特征中...' : '重建视觉特征' }}
        </button>
      </div>

      <!-- Right View Switchers & Delete Action -->
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex rounded-lg border border-slate-700 overflow-hidden">
          <button
            class="px-2 py-1 text-xs"
            :class="viewMode === 'grid' ? 'bg-indigo-600 text-white' : 'bg-surface-950 text-slate-400'"
            title="网格视图"
            @click="viewMode = 'grid'"
          >
            <Grid2x2 class="h-4 w-4" />
          </button>
          <button
            class="px-2 py-1 text-xs"
            :class="viewMode === 'list' ? 'bg-indigo-600 text-white' : 'bg-surface-950 text-slate-400'"
            title="列表视图"
            @click="viewMode = 'list'"
          >
            <List class="h-4 w-4" />
          </button>
          <button
            class="px-2 py-1 text-xs"
            :class="viewMode === 'detail' ? 'bg-indigo-600 text-white' : 'bg-surface-950 text-slate-400'"
            title="详细信息视图"
            @click="viewMode = 'detail'"
          >
            <TableProperties class="h-4 w-4" />
          </button>
        </div>

        <div class="hidden xl:flex items-center gap-1 text-[11px]">
          <button
            class="rounded px-1.5 py-0.5 border"
            :class="showSize ? 'border-rose-500/60 bg-rose-950/60 text-rose-200' : 'border-slate-700 text-slate-500'"
            @click="showSize = !showSize"
          >
            大小
          </button>
          <button
            class="rounded px-1.5 py-0.5 border"
            :class="showFilename ? 'border-rose-500/60 bg-rose-950/60 text-rose-200' : 'border-slate-700 text-slate-500'"
            @click="showFilename = !showFilename"
          >
            文件名
          </button>
          <button
            class="rounded px-1.5 py-0.5 border"
            :class="showFolder ? 'border-rose-500/60 bg-rose-950/60 text-rose-200' : 'border-slate-700 text-slate-500'"
            @click="showFolder = !showFolder"
          >
            文件夹
          </button>
        </div>

        <input
          v-if="viewMode === 'grid'"
          v-model.number="thumbSize"
          type="range"
          min="140"
          max="340"
          step="10"
          class="w-20 accent-indigo-500"
          title="缩略图大小"
        />

        <button v-if="isAdmin" class="btn-danger text-xs py-1" :disabled="markedIds.size === 0" @click="deleteMarked">
          <Trash2 class="h-3.5 w-3.5" /> 删除已标记 ({{ markedIds.size }})
        </button>
      </div>
    </div>

    <!-- Dedup Scope & Exclusion Filter Bar -->
    <div v-if="showFilters" class="card px-3 py-2.5 space-y-2 text-xs">
      <div class="flex flex-wrap items-center gap-2.5">
        <!-- Include Folder Prefix -->
        <div class="flex items-center gap-1">
          <span class="text-slate-400 shrink-0">限定目录:</span>
          <input v-model="dirPrefix" class="input py-1 w-44 font-mono text-xs" placeholder="留空=全部扫描目录" />
          <button class="btn-secondary py-1 px-2" title="选择限定目录" @click="pickerTarget = 'filter'">
            <FolderOpen class="h-3.5 w-3.5" />
          </button>
        </div>

        <!-- Add Excluded Folder -->
        <button class="btn-secondary py-1 text-xs" @click="pickerTarget = 'exclude'">
          <FolderOpen class="h-3.5 w-3.5 text-rose-400" /> + 排除文件夹
        </button>

        <!-- Exclude AI Score Threshold -->
        <label class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-surface-950 px-2.5 py-1 cursor-pointer">
          <input v-model="excludeAi" type="checkbox" class="accent-purple-500" />
          <Sparkles class="h-3.5 w-3.5 text-purple-400" />
          <span>排除 AI ≥</span>
          <input v-model.number="maxAiScore" type="range" min="0.3" max="0.99" step="0.05" class="w-16 accent-purple-500" />
          <span class="font-mono text-purple-300 w-9">{{ Math.round(maxAiScore * 100) }}%</span>
        </label>

        <!-- Rating filter -->
        <select v-model="ratingFilter" class="input py-1 text-xs">
          <option value="">全部分级</option>
          <option value="general">仅全年龄</option>
          <option value="sensitive">仅轻微擦边</option>
          <option value="questionable">仅擦边/可疑</option>
          <option value="explicit">仅 R18 色情</option>
          <option value="questionable,explicit">仅 NSFW (Q+R)</option>
        </select>

        <!-- Include / Exclude Tags (ZH or EN) -->
        <input
          v-model="includeTagsInput"
          class="input py-1 w-40 text-xs"
          placeholder="仅包含标签(中/英,空格分隔)"
          @keyup.enter="runQuery"
        />
        <input
          v-model="excludeTagsInput"
          class="input py-1 w-44 text-xs"
          placeholder="排除标签(如 漫画 三次元)"
          @keyup.enter="runQuery"
        />
      </div>

      <!-- Active Excluded Folders Chips -->
      <div v-if="excludeDirs.length > 0" class="flex flex-wrap items-center gap-1.5 pt-0.5">
        <span class="text-slate-400">已排除目录:</span>
        <span
          v-for="(ex, idx) in excludeDirs"
          :key="ex"
          class="inline-flex items-center gap-1 rounded-full border border-rose-700/60 bg-rose-950/50 px-2.5 py-0.5 font-mono text-[11px] text-rose-200"
        >
          <span>{{ ex }}</span>
          <button class="hover:text-white" @click="excludeDirs.splice(idx, 1)">
            <X class="h-3 w-3" />
          </button>
        </span>
      </div>
    </div>

    <div
      v-if="statusMsg"
      class="fixed top-16 left-1/2 -translate-x-1/2 z-50 w-[min(92vw,42rem)] flex items-center justify-between gap-3 rounded-xl border border-emerald-500/60 bg-emerald-950/95 px-4 py-2.5 text-xs text-emerald-100 shadow-2xl backdrop-blur-md"
    >
      <span>{{ statusMsg }}</span>
      <button class="shrink-0 text-emerald-300/80 hover:text-white px-1" title="关闭提示" @click="statusMsg = ''">✕</button>
    </div>

    <!-- Main Split: Selection Assistant Sidebar + Duplicate Groups Canvas -->
    <div class="flex-1 flex gap-3 overflow-hidden">
      <!-- Left Collapsible Selection Assistant (Screenshot #3) -->
      <aside
        v-if="showAssistant"
        class="w-80 shrink-0 card overflow-y-auto p-3 space-y-4 text-xs"
      >
        <div class="flex items-center justify-between border-b border-slate-800 pb-2">
          <span class="font-semibold text-emerald-400">快速选择助手</span>
          <span class="text-slate-400">每组自动保留1张</span>
        </div>

        <!-- 1. By Group Priority Rules -->
        <div class="space-y-2">
          <div class="font-medium text-slate-200">按文件组别选择（按勾选优先级）</div>
          <div class="space-y-1.5">
            <div
              v-for="(r, idx) in assistantRules"
              :key="r.rule"
              class="rounded-md border border-slate-800 bg-surface-950 p-1.5 space-y-1"
            >
              <div class="flex items-center justify-between gap-1">
                <label class="flex items-center gap-1.5 cursor-pointer flex-1 truncate">
                  <input v-model="r.enabled" type="checkbox" class="accent-emerald-500" />
                  <span class="truncate">{{ r.label }}</span>
                </label>
                <div class="flex gap-0.5 shrink-0">
                  <button class="p-0.5 text-slate-400 hover:text-white" @click="moveRule(idx, -1)">
                    <ArrowUp class="h-3 w-3" />
                  </button>
                  <button class="p-0.5 text-slate-400 hover:text-white" @click="moveRule(idx, 1)">
                    <ArrowDown class="h-3 w-3" />
                  </button>
                </div>
              </div>
              <input
                v-if="r.rule.includes('contains')"
                v-model="r.value"
                class="input w-full py-0.5 text-[11px]"
                placeholder="输入匹配关键词..."
              />
            </div>
          </div>

          <label class="flex items-center gap-1.5 text-slate-400 cursor-pointer">
            <input v-model="keepExistingMarks" type="checkbox" class="accent-emerald-500" />
            保留已选择标记不变
          </label>
          <button class="btn-emerald w-full text-xs" @click="applyGroupAssistant">按文件组别执行标记</button>
        </div>

        <!-- 2. By Text / Regex / Tag -->
        <div class="space-y-2 border-t border-slate-800 pt-3">
          <div class="font-medium text-slate-200">按文本 / 正则 / AI 标签选择</div>
          <select v-model="textField" class="input w-full text-xs py-1">
            <option value="filename">文件名</option>
            <option value="dir_path">文件夹路径</option>
            <option value="tag">AI 标签</option>
          </select>
          <input v-model="textPattern" class="input w-full text-xs" placeholder="输入文本或正则..." />
          <label class="flex items-center gap-1.5 text-slate-400 cursor-pointer">
            <input v-model="textRegex" type="checkbox" class="accent-indigo-500" />
            使用正则表达式
          </label>
          <div class="grid grid-cols-2 gap-2">
            <button class="btn-secondary text-xs" @click="applyTextAssistant(false)">标记</button>
            <button class="btn-secondary text-xs" @click="applyTextAssistant(true)">取消标记</button>
          </div>
        </div>

        <!-- 3. By Directory Location -->
        <div class="space-y-2 border-t border-slate-800 pt-3">
          <div class="font-medium text-slate-200">按目录位置选择</div>
          <div class="flex gap-1">
            <input v-model="targetDir" class="input flex-1 text-xs font-mono" placeholder="选择基准目录..." />
            <button class="btn-secondary px-2" @click="pickerTarget = 'assistant'">
              <FolderOpen class="h-3.5 w-3.5" />
            </button>
          </div>
          <label class="flex items-center gap-1.5 text-slate-400 cursor-pointer">
            <input v-model="targetIncludeSubdirs" type="checkbox" class="accent-indigo-500" />
            包含子文件夹
          </label>
          <div class="grid grid-cols-1 gap-1.5">
            <button class="btn-secondary text-xs" @click="applyDirAssistant('mark_outside')">
              标记其它目录中与此目录重复的文件
            </button>
            <button class="btn-secondary text-xs" @click="applyDirAssistant('mark_inside')">
              标记此目录中与其它目录重复的文件
            </button>
          </div>
        </div>

        <div class="grid grid-cols-2 gap-2 border-t border-slate-800 pt-3">
          <button class="btn-secondary text-xs" @click="markedIds = new Set()">取消所有标记</button>
          <button class="btn-secondary text-xs" @click="invertAllMarks">反选所有标记</button>
        </div>
      </aside>

      <!-- Main Grouped Results Area (Screenshot #1) -->
      <section class="flex-1 overflow-y-auto space-y-3 pr-1">
        <div v-if="loading" class="card py-20 text-center text-slate-400">正在聚簇计算相似图片组...</div>
        <div v-else-if="groups.length === 0" class="card py-20 text-center space-y-2">
          <div class="text-slate-300 font-medium">未检测到满足当前阈值的重复/相似图片组</div>
          <div class="text-xs text-slate-500">可尝试调低相似度阈值（如 80%~86% 查线稿-成品），或先在「扫描与外接盘」中扫描图片。</div>
        </div>

        <div
          v-for="(grp, gIdx) in groups"
          :key="grp.group_id"
          class="card overflow-hidden border-slate-800"
        >
          <div class="flex items-center justify-between bg-surface-800/80 px-3 py-1.5 text-xs">
            <div class="flex items-center gap-2">
              <span class="font-bold text-white">组别 {{ grp.group_id }}</span>
              <span class="rounded bg-indigo-950 border border-indigo-700/50 px-1.5 py-0.5 text-[11px] text-indigo-300">
                相似度 {{ Math.round(grp.avg_similarity * 100) }}%
              </span>
              <span class="text-slate-400">{{ grp.items.length }} 张</span>
            </div>
            <div class="flex items-center gap-1.5">
              <button
                v-if="isAdmin && grp.items.length >= 2"
                class="btn-secondary py-0.5 text-xs"
                :title="grp.items.length === 2 ? '直接互换这两张图片的文件名' : '勾选同组内 2 张图则互换它们，否则互换前 2 张'"
                @click="swapGroupPair(grp)"
              >
                <ArrowLeftRight class="h-3.5 w-3.5 text-indigo-400" /> 互换文件名
              </button>
              <button class="btn-secondary py-0.5 text-xs" @click="openCompare(gIdx, 0)">
                <Maximize2 class="h-3.5 w-3.5" /> 大图找茬 / 热点图对比
              </button>
            </div>
          </div>

          <!-- Grid View -->
          <div
            v-if="viewMode === 'grid'"
            class="p-2.5 flex flex-wrap gap-2.5"
          >
            <div
              v-for="(item, iIdx) in grp.items"
              :key="item.location_id"
              tabindex="0"
              class="rounded-lg border p-1.5 transition-all cursor-pointer outline-none"
              :style="{ width: `${thumbSize}px` }"
              :class="[
                markedIds.has(item.location_id)
                  ? 'border-rose-500 bg-rose-950/35'
                  : focusedLocationId === item.location_id
                    ? 'border-indigo-400 bg-surface-800/60'
                    : 'border-slate-800 bg-surface-950 hover:border-slate-600',
              ]"
              @click="focusedLocationId = item.location_id"
              @dblclick="openCompare(gIdx, iIdx)"
            >
              <div v-if="showSize" class="flex items-center justify-center gap-1 mb-1 text-[10px] font-mono">
                <span class="text-slate-200">{{ formatBytes(item.file_size) }}</span>
                <span class="rounded bg-sky-600/90 px-1 text-white">{{ item.width }}×{{ item.height }}</span>
              </div>
              <div class="relative aspect-square bg-black/40 rounded overflow-hidden flex items-center justify-center">
                <img :src="item.thumb_url" :alt="item.filename" loading="lazy" class="max-h-full max-w-full object-contain" />
                <div
                  v-if="markedIds.has(item.location_id)"
                  class="absolute inset-0 bg-rose-700/35 flex items-center justify-center"
                >
                  <span class="rounded bg-rose-600 px-2 py-0.5 text-xs font-bold text-white shadow">已标删</span>
                </div>
              </div>
              <div class="mt-1.5 flex items-center gap-1.5">
                <input
                  type="checkbox"
                  class="h-3.5 w-3.5 accent-rose-500 shrink-0"
                  :checked="markedIds.has(item.location_id)"
                  @click.stop
                  @change="toggleMark(item.location_id)"
                />
                <span v-if="showFilename" class="truncate text-[11px] text-slate-200 flex-1" :title="item.filename">{{ item.filename }}</span>
                <button
                  v-if="isAdmin"
                  class="text-slate-500 hover:text-indigo-300 shrink-0"
                  title="重命名此文件"
                  @click.stop="renameCard(item)"
                >
                  <Pencil class="h-3 w-3" />
                </button>
                <Shield v-if="item.is_protected" class="h-3 w-3 text-amber-400 shrink-0" title="受保护目录" />
              </div>
              <div v-if="showFolder" class="truncate text-[10px] font-mono text-slate-500 mt-0.5" :title="item.dir_path">
                {{ item.dir_path }}
              </div>
            </div>
          </div>

          <!-- List / Detail Table View -->
          <div v-else class="overflow-x-auto">
            <table class="w-full text-left text-xs">
              <thead class="bg-surface-950/60 text-slate-400 border-b border-slate-800">
                <tr>
                  <th class="px-3 py-1.5 w-8">选</th>
                  <th class="px-3 py-1.5 w-16">预览</th>
                  <th class="px-3 py-1.5">文件名</th>
                  <th class="px-3 py-1.5">路径</th>
                  <th class="px-3 py-1.5">分辨率</th>
                  <th class="px-3 py-1.5">大小</th>
                  <th v-if="viewMode === 'detail'" class="px-3 py-1.5">分级 / AI</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(item, iIdx) in grp.items"
                  :key="item.location_id"
                  class="border-b border-slate-800/60 hover:bg-surface-800/50 cursor-pointer"
                  :class="markedIds.has(item.location_id) ? 'bg-rose-950/30' : ''"
                  @click="focusedLocationId = item.location_id"
                  @dblclick="openCompare(gIdx, iIdx)"
                >
                  <td class="px-3 py-1.5">
                    <input
                      type="checkbox"
                      class="accent-rose-500"
                      :checked="markedIds.has(item.location_id)"
                      @click.stop
                      @change="toggleMark(item.location_id)"
                    />
                  </td>
                  <td class="px-3 py-1">
                    <img :src="item.thumb_url" class="h-10 w-10 rounded object-cover" />
                  </td>
                  <td class="px-3 py-1.5 font-medium text-slate-200">
                    <div class="flex items-center gap-1.5">
                      <span>{{ item.filename }}</span>
                      <button v-if="isAdmin" class="text-slate-500 hover:text-indigo-300" title="重命名" @click.stop="renameCard(item)">
                        <Pencil class="h-3 w-3" />
                      </button>
                    </div>
                  </td>
                  <td class="px-3 py-1.5 font-mono text-slate-400 max-w-xs truncate">{{ item.dir_path }}</td>
                  <td class="px-3 py-1.5 font-mono text-sky-300">{{ item.width }}×{{ item.height }}</td>
                  <td class="px-3 py-1.5 font-mono">{{ formatBytes(item.file_size) }}</td>
                  <td v-if="viewMode === 'detail'" class="px-3 py-1.5">
                    {{ formatRatingZh(item.rating) }} / AI {{ Math.round(item.ai_score * 100) }}%
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>

    <!-- Bottom Status Strip (Duplicate Cleaner Pro 5 green bar) -->
    <div class="rounded-lg bg-emerald-800/90 px-4 py-1.5 text-xs text-white flex items-center justify-between">
      <div>共 {{ groups.length }} 组 · {{ totalFiles }} 个文件 · 总计 {{ formatBytes(totalBytes) }}（选中卡片按 Space 快捷标删，双击打开大图找茬）</div>
      <div class="rounded bg-black/30 px-2.5 py-0.5 font-semibold">{{ markedIds.size }} 已标记删除</div>
    </div>

    <!-- Immersive Compare Modal -->
    <DedupCompareModal
      :open="compareOpen"
      :groups="groups"
      :initial-group-idx="compareGroupIdx"
      :initial-item-idx="compareItemIdx"
      :marked-ids="markedIds"
      @close="compareOpen = false"
      @toggle-mark="toggleMark"
    />

    <FolderPickerModal
      :open="pickerTarget !== null"
      :title="pickerTarget === 'exclude' ? '选择要从查重中排除的文件夹' : '选择目录'"
      @close="pickerTarget = null"
      @select="(p) => {
        if (pickerTarget === 'assistant') targetDir = p
        else if (pickerTarget === 'exclude') { if (!excludeDirs.includes(p)) excludeDirs.push(p) }
        else dirPrefix = p
        pickerTarget = null
      }"
    />
  </div>
</template>
