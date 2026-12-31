<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Search,
  FolderOpen,
  Sparkles,
  SlidersHorizontal,
  Tag,
  CheckSquare,
  Film,
  Image as ImageIcon,
  Ban,
  Filter,
  ArrowUpDown,
  RotateCcw,
  Shuffle,
  LayoutGrid,
  Columns3,
  Infinity as InfinityIcon,
  X,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState } from '@/stores/auth'
import { formatBytes, type DownloadTemplate, type MediaItem } from '@/types'
import MediaViewerModal from '@/components/MediaViewerModal.vue'
import FolderPickerModal from '@/components/FolderPickerModal.vue'
import DualRangeSlider from '@/components/DualRangeSlider.vue'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)

const queryText = ref('')
const suggestions = ref<{ tag_en: string; alias_zh?: string; category: string; count: number }[]>([])
const showSuggestions = ref(false)
const activeSuggestionIdx = ref(-1)
const isComposing = ref(false)
const dirPrefix = ref('')
const ratingFilter = ref('')
const mediaType = ref('')
const excludeAi = ref(false)
const excludeRealPhoto = ref(false)
const excludeUntagged = ref(false)
const onlyManualTagged = ref(false)

// Bidirectional Sort + Deterministic Random Shuffle
const sortField = ref<'mtime' | 'res' | 'size' | 'duration' | 'ai' | 'nsfw' | 'name' | 'random'>('mtime')
const sortDir = ref<'desc' | 'asc'>('desc')
const randomSeed = ref(Math.floor(Math.random() * 900000) + 10000)

// Layout mode: grid | masonry (waterfall)
const layoutMode = ref<'grid' | 'masonry'>('grid')
// Pagination vs Infinite Scroll (流式加载)
const infiniteScroll = ref(false)
const loadingMore = ref(false)
const hasMore = computed(() => items.value.length < total.value)
const loadMoreSentinel = ref<HTMLElement | null>(null)
let sentinelObserver: IntersectionObserver | null = null

// Excluded folders in gallery search
const excludeDirs = ref<string[]>([])
const folderPickerMode = ref<'include' | 'exclude'>('include')

// Advanced Dual-Range & Attribute Filters
const showAdvanced = ref(false)
const orientation = ref('')
const extFilter = ref('')
const WIDTH_CAP = 8000
const HEIGHT_CAP = 8000
const SIZE_CAP = 500
const DUR_CAP = 600
const minWidth = ref(0)
const maxWidth = ref(WIDTH_CAP)
const minHeight = ref(0)
const maxHeight = ref(HEIGHT_CAP)
const minSizeMb = ref(0)
const maxSizeMb = ref(SIZE_CAP)
const minDuration = ref(0)
const maxDuration = ref(DUR_CAP)
const minAiPct = ref(0)
const maxAiPct = ref(100)

const activeAdvancedCount = computed(() => {
  let c = 0
  if (minWidth.value > 0 || maxWidth.value < WIDTH_CAP) c++
  if (minHeight.value > 0 || maxHeight.value < HEIGHT_CAP) c++
  if (minSizeMb.value > 0 || maxSizeMb.value < SIZE_CAP) c++
  if (minDuration.value > 0 || maxDuration.value < DUR_CAP) c++
  if (minAiPct.value > 0 || maxAiPct.value < 100) c++
  if (orientation.value) c++
  if (extFilter.value) c++
  if (onlyManualTagged.value) c++
  if (excludeDirs.value.length > 0) c++
  return c
})

function resetAdvancedFilters() {
  minWidth.value = 0
  maxWidth.value = WIDTH_CAP
  minHeight.value = 0
  maxHeight.value = HEIGHT_CAP
  minSizeMb.value = 0
  maxSizeMb.value = SIZE_CAP
  minDuration.value = 0
  maxDuration.value = DUR_CAP
  minAiPct.value = 0
  maxAiPct.value = 100
  orientation.value = ''
  extFilter.value = ''
  onlyManualTagged.value = false
  excludeDirs.value = []
  search(true)
}

function triggerRandomShuffle() {
  sortField.value = 'random'
  randomSeed.value = Math.floor(Math.random() * 900000) + 10000
  search(true)
}

const page = ref(1)
const pageSize = ref(48)
const jumpPageInput = ref<number | string>(1)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / Math.max(1, pageSize.value))))
const remainingPages = computed(() => Math.max(0, totalPages.value - page.value))

function goToPage(target: number) {
  const clamped = Math.max(1, Math.min(totalPages.value, Math.floor(target || 1)))
  page.value = clamped
  jumpPageInput.value = clamped
  search(false)
}
const cardWidth = ref(210)

const total = ref(0)
const items = ref<MediaItem[]>([])
const loading = ref(false)
const activeItem = ref<MediaItem | null>(null)
const templates = ref<DownloadTemplate[]>([])
const folderPickerOpen = ref(false)

// Batch manual tagging & batch blocking (for Custom OC training)
const batchMode = ref(false)
const selectedHashes = ref<Set<string>>(new Set())
const lastBatchIdx = ref<number | null>(null)
const lastBatchSelectVal = ref(true)
const batchTagEn = ref('')
const batchTagZh = ref('')
const batchTagCat = ref('character')
const batchTagSuggestions = ref<{ tag_en: string; alias_zh?: string; category: string; count: number; source: string }[]>([])
const showBatchSuggestions = ref(false)
const batchMsg = ref('')
const batchBusy = ref(false)

let batchAcTimer: number | undefined
function fetchBatchSuggestions(query: string) {
  clearTimeout(batchAcTimer)
  batchAcTimer = window.setTimeout(async () => {
    try {
      const res = await api.autocompleteTags(query, 'manual')
      batchTagSuggestions.value = res.items || []
      showBatchSuggestions.value = batchTagSuggestions.value.length > 0
    } catch {
      batchTagSuggestions.value = []
    }
  }, 140)
}

function pickBatchSuggestion(s: { tag_en: string; alias_zh?: string; category: string }) {
  batchTagEn.value = s.tag_en
  if (s.alias_zh) batchTagZh.value = s.alias_zh
  if (['character', 'copyright', 'general', 'artist', 'meta'].includes(s.category)) {
    batchTagCat.value = s.category
  }
  showBatchSuggestions.value = false
}

async function loadSettings() {
  try {
    const res = await api.getSettings()
    templates.value = res.values?.download_templates || []
  } catch {
    // ignore
  }
}

async function search(resetPage = false, append = false) {
  if (resetPage) page.value = 1
  if (append) {
    if (loadingMore.value || loading.value || !hasMore.value) return
    loadingMore.value = true
  } else {
    loading.value = true
    showSuggestions.value = false
  }
  try {
    const res = await api.searchGallery({
      q: queryText.value,
      dir_prefix: dirPrefix.value,
      exclude_dirs: excludeDirs.value.length > 0 ? excludeDirs.value.join('||') : undefined,
      rating: ratingFilter.value,
      media_type: mediaType.value,
      ext: extFilter.value,
      orientation: orientation.value,
      exclude_ai: excludeAi.value,
      min_ai_score: excludeAi.value ? 0 : minAiPct.value / 100,
      max_ai_score: excludeAi.value ? 0.85 : maxAiPct.value / 100,
      exclude_real_photo: excludeRealPhoto.value,
      exclude_untagged: excludeUntagged.value,
      only_manual_tagged: onlyManualTagged.value,
      min_width: minWidth.value > 0 ? minWidth.value : undefined,
      max_width: maxWidth.value < WIDTH_CAP ? maxWidth.value : undefined,
      min_height: minHeight.value > 0 ? minHeight.value : undefined,
      max_height: maxHeight.value < HEIGHT_CAP ? maxHeight.value : undefined,
      min_size_mb: minSizeMb.value > 0 ? minSizeMb.value : undefined,
      max_size_mb: maxSizeMb.value < SIZE_CAP ? maxSizeMb.value : undefined,
      min_duration: minDuration.value > 0 ? minDuration.value : undefined,
      max_duration: maxDuration.value < DUR_CAP ? maxDuration.value : undefined,
      sort: sortField.value === 'random' ? 'random' : `${sortField.value}_${sortDir.value}`,
      seed: sortField.value === 'random' ? randomSeed.value : undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    total.value = res.total
    if (append) {
      const existingIds = new Set(items.value.map((x: MediaItem) => x.location_id))
      const fresh = res.items.filter((x: MediaItem) => !existingIds.has(x.location_id))
      items.value = [...items.value, ...fresh]
    } else {
      items.value = res.items
      lastBatchIdx.value = null
    }
    jumpPageInput.value = page.value
  } finally {
    loading.value = false
    loadingMore.value = false
  }
}

async function loadNextInfinitePage() {
  if (!infiniteScroll.value || loading.value || loadingMore.value || !hasMore.value) return
  page.value += 1
  await search(false, true)
}

function toggleInfiniteScroll(enable: boolean) {
  if (infiniteScroll.value === enable) return
  infiniteScroll.value = enable
  search(true)
}

async function onViewerBoundary(dir: -1 | 1) {
  const maxPage = Math.max(1, Math.ceil(total.value / pageSize.value))
  const targetPage = page.value + dir
  if (targetPage < 1 || targetPage > maxPage) return
  page.value = targetPage
  await search(false)
  if (items.value.length > 0) {
    activeItem.value = dir === 1 ? items.value[0] : items.value[items.value.length - 1]
  }
}

let acTimer: number | undefined
let autoSearchTimer: number | undefined

function scheduleAutoSearch(delayMs = 700) {
  clearTimeout(autoSearchTimer)
  autoSearchTimer = window.setTimeout(() => {
    if (!isComposing.value) {
      search(true)
    }
  }, delayMs)
}

watch(queryText, (val) => {
  clearTimeout(acTimer)
  activeSuggestionIdx.value = -1
  if (!isComposing.value) {
    scheduleAutoSearch(700)
  }
  const parts = val.trim().split(/\s+/)
  const last = parts[parts.length - 1]?.replace(/^-/, '') || ''
  if (!last) {
    suggestions.value = []
    showSuggestions.value = false
    return
  }
  acTimer = window.setTimeout(async () => {
    try {
      const res = await api.autocompleteTags(last)
      suggestions.value = res.items || []
      showSuggestions.value = suggestions.value.length > 0
      activeSuggestionIdx.value = -1
    } catch {
      suggestions.value = []
    }
  }, 150)
})

function onSearchKeydown(e: KeyboardEvent) {
  if (isComposing.value) return
  if (e.key === 'ArrowDown') {
    if (suggestions.value.length > 0) {
      e.preventDefault()
      showSuggestions.value = true
      activeSuggestionIdx.value = (activeSuggestionIdx.value + 1) % suggestions.value.length
    }
  } else if (e.key === 'ArrowUp') {
    if (suggestions.value.length > 0) {
      e.preventDefault()
      showSuggestions.value = true
      activeSuggestionIdx.value =
        activeSuggestionIdx.value <= 0 ? suggestions.value.length - 1 : activeSuggestionIdx.value - 1
    }
  } else if (e.key === 'Enter') {
    e.preventDefault()
    if (showSuggestions.value && activeSuggestionIdx.value >= 0 && suggestions.value[activeSuggestionIdx.value]) {
      applySuggestion(suggestions.value[activeSuggestionIdx.value].tag_en)
    } else {
      clearTimeout(autoSearchTimer)
      search(true)
    }
  } else if (e.key === 'Escape') {
    showSuggestions.value = false
    activeSuggestionIdx.value = -1
  }
}

function applySuggestion(tagEn: string) {
  const parts = queryText.value.trim().split(/\s+/)
  const last = parts[parts.length - 1] || ''
  const prefix = last.startsWith('-') ? '-' : ''
  parts[parts.length - 1] = prefix + tagEn
  queryText.value = parts.join(' ') + ' '
  showSuggestions.value = false
  activeSuggestionIdx.value = -1
  scheduleAutoSearch(450)
}

function toggleBatchSelectAt(idx: number, shiftKey: boolean) {
  const item = items.value[idx]
  if (!item) return
  const s = new Set(selectedHashes.value)
  if (shiftKey && lastBatchIdx.value !== null && lastBatchIdx.value >= 0 && lastBatchIdx.value < items.value.length) {
    const start = Math.min(lastBatchIdx.value, idx)
    const end = Math.max(lastBatchIdx.value, idx)
    for (let i = start; i <= end; i++) {
      const h = items.value[i].content_hash
      if (lastBatchSelectVal.value) s.add(h)
      else s.delete(h)
    }
  } else {
    const willSelect = !s.has(item.content_hash)
    if (willSelect) s.add(item.content_hash)
    else s.delete(item.content_hash)
    lastBatchSelectVal.value = willSelect
  }
  lastBatchIdx.value = idx
  selectedHashes.value = s
}

function selectAllCurrentPage() {
  const s = new Set(selectedHashes.value)
  for (const it of items.value) s.add(it.content_hash)
  selectedHashes.value = s
}

function invertCurrentPageSelection() {
  const s = new Set(selectedHashes.value)
  for (const it of items.value) {
    if (s.has(it.content_hash)) s.delete(it.content_hash)
    else s.add(it.content_hash)
  }
  selectedHashes.value = s
}

async function submitBatchTag() {
  if (selectedHashes.value.size === 0 || !batchTagEn.value.trim()) return
  batchBusy.value = true
  batchMsg.value = ''
  try {
    const targetHashes = new Set(selectedHashes.value)
    const cnt = targetHashes.size
    const tagEn = batchTagEn.value.trim().toLowerCase()
    const tagZh = batchTagZh.value.trim() || undefined
    const tagLabel = tagZh ? `${tagZh} (${tagEn})` : tagEn
    await api.updateManualTags({
      content_hashes: Array.from(targetHashes),
      add_tags: [
        {
          tag_name: tagEn,
          category: batchTagCat.value,
          alias_zh: tagZh,
        },
      ],
    })
    // In-place optimistic update: zero page reload, preserves exact scroll position!
    for (const it of items.value) {
      if (!targetHashes.has(it.content_hash)) continue
      const filtered = it.tags.filter((t) => t.tag_name !== tagEn)
      it.tags = [
        {
          tag_name: tagEn,
          alias_zh: tagZh,
          category: batchTagCat.value,
          confidence: 1.0,
          source_type: 'manual_add',
          model_id: 'manual',
        },
        ...filtered,
      ]
    }
    selectedHashes.value = new Set()
    lastBatchIdx.value = null
    batchMsg.value = `已为 ${cnt} 张图片批量写入锁定标签「${tagLabel}」（正样本，已局部更新）`
  } catch (e: any) {
    batchMsg.value = `批量打标失败：${e.message}`
  } finally {
    batchBusy.value = false
  }
}

async function submitBatchBlock() {
  if (selectedHashes.value.size === 0 || !batchTagEn.value.trim()) return
  batchBusy.value = true
  batchMsg.value = ''
  try {
    const targetHashes = new Set(selectedHashes.value)
    const cnt = targetHashes.size
    const tagEn = batchTagEn.value.trim().toLowerCase()
    const tagLabel = batchTagZh.value.trim() ? `${batchTagZh.value.trim()} (${tagEn})` : tagEn
    await api.updateManualTags({
      content_hashes: Array.from(targetHashes),
      remove_tags: [tagEn],
    })
    // In-place optimistic update: remove blocked tag locally without reloading the whole gallery!
    for (const it of items.value) {
      if (!targetHashes.has(it.content_hash)) continue
      it.tags = it.tags.filter((t) => t.tag_name !== tagEn)
    }
    selectedHashes.value = new Set()
    lastBatchIdx.value = null
    batchMsg.value = `已为 ${cnt} 张图片批量禁用/屏蔽「${tagLabel}」（已自动记为 3× 权重纠错负样本，已局部更新）`
  } catch (e: any) {
    batchMsg.value = `批量禁用失败：${e.message}`
  } finally {
    batchBusy.value = false
  }
}

async function onViewerUpdated() {
  // Refresh ONLY the active item in-place instead of reloading the entire 200-image grid!
  const cur = activeItem.value
  if (!cur) return
  try {
    const fresh = await api.getMediaDetail(cur.location_id)
    const idx = items.value.findIndex((x) => x.location_id === cur.location_id)
    if (idx >= 0) {
      items.value[idx] = fresh
    }
    if (activeItem.value?.location_id === cur.location_id) {
      activeItem.value = fresh
    }
  } catch {
    // Item was deleted/moved -> remove it in-place without full reload
    items.value = items.value.filter((x) => x.location_id !== cur.location_id)
    total.value = Math.max(0, total.value - 1)
    if (activeItem.value?.location_id === cur.location_id) {
      activeItem.value = null
    }
  }
}

function onCardClick(item: MediaItem, idx: number, e: MouseEvent) {
  if (batchMode.value) {
    if (e.shiftKey) e.preventDefault()
    toggleBatchSelectAt(idx, e.shiftKey)
  } else {
    activeItem.value = item
  }
}

watch(loadMoreSentinel, (el) => {
  if (sentinelObserver) {
    sentinelObserver.disconnect()
    sentinelObserver = null
  }
  if (el) {
    sentinelObserver = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          loadNextInfinitePage()
        }
      },
      { rootMargin: '400px' },
    )
    sentinelObserver.observe(el)
  }
})

onMounted(() => {
  loadSettings()
  search(true)
})

onBeforeUnmount(() => {
  clearTimeout(acTimer)
  clearTimeout(autoSearchTimer)
  if (sentinelObserver) sentinelObserver.disconnect()
})
</script>

<template>
  <div class="space-y-4">
    <!-- Search & Filter Toolbar -->
    <div class="card p-4 space-y-3">
      <div class="flex flex-wrap items-center gap-2">
        <div class="relative flex-1 min-w-[280px]">
          <Search class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            v-model="queryText"
            class="input w-full pl-9"
            placeholder="支持中文 / 拼音(如 baizi / slbz) / 英文 Tag（↑↓选择、回车键入、停顿自动搜索）"
            @keydown="onSearchKeydown"
            @compositionstart="isComposing = true"
            @compositionend="isComposing = false; scheduleAutoSearch(700)"
            @focus="showSuggestions = suggestions.length > 0"
            @blur="() => { showSuggestions = false }"
          />
          <!-- Autocomplete dropdown -->
          <div
            v-if="showSuggestions"
            class="absolute left-0 right-0 top-10 z-30 max-h-64 overflow-y-auto rounded-lg border border-slate-700 bg-surface-900 shadow-2xl"
          >
            <button
              v-for="(s, sIdx) in suggestions"
              :key="s.tag_en"
              class="flex w-full items-center justify-between px-3 py-1.5 text-left text-xs transition-colors"
              :class="sIdx === activeSuggestionIdx ? 'bg-indigo-600/40 text-white' : 'hover:bg-surface-800'"
              @mouseenter="activeSuggestionIdx = sIdx"
              @mousedown.prevent="applySuggestion(s.tag_en)"
            >
              <div>
                <span class="font-medium text-white">{{ s.alias_zh || s.tag_en }}</span>
                <span v-if="s.alias_zh" class="ml-2 font-mono text-slate-400">{{ s.tag_en }}</span>
              </div>
              <span class="text-slate-500">{{ s.category }} · {{ s.count }}</span>
            </button>
          </div>
        </div>

        <div class="flex items-center gap-1.5">
          <input v-model="dirPrefix" class="input w-48 font-mono text-xs" placeholder="按目录前缀筛选..." />
          <button class="btn-secondary px-2.5" title="选择包含目录" @click="folderPickerMode = 'include'; folderPickerOpen = true">
            <FolderOpen class="h-4 w-4" />
          </button>
        </div>

        <button class="btn-primary" @click="search(true)">
          <Search class="h-4 w-4" /> 搜索
        </button>

        <button
          class="btn-secondary text-xs"
          :class="sortField === 'random' ? 'border-fuchsia-500/60 bg-fuchsia-950/50 text-fuchsia-200' : ''"
          title="随机出图（每次点击换一批全新随机顺序，翻页不重复）"
          @click="triggerRandomShuffle"
        >
          <Shuffle class="h-4 w-4 text-fuchsia-400" /> 随机出图
        </button>
      </div>

      <!-- Secondary Filters -->
      <div class="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
        <div class="flex flex-wrap items-center gap-2.5">
          <select v-model="ratingFilter" class="input text-xs py-1" @change="search(true)">
            <option value="">全部分级</option>
            <option value="general">全年龄 (general)</option>
            <option value="sensitive">轻微擦边 (sensitive)</option>
            <option value="questionable">可疑擦边 (questionable)</option>
            <option value="explicit">R18 色情 (explicit)</option>
            <option value="questionable,explicit">全部 NSFW (Q+R)</option>
          </select>

          <select v-model="mediaType" class="input text-xs py-1" @change="search(true)">
            <option value="">图片 + 动图 + 视频</option>
            <option value="image">仅静态图片</option>
            <option value="gif">仅动图 (GIF/WebP)</option>
            <option value="video">仅视频 (MMD等)</option>
          </select>

          <label class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-surface-950 px-2.5 py-1 cursor-pointer">
            <input v-model="excludeAi" type="checkbox" class="accent-purple-500" @change="search(true)" />
            <Sparkles class="h-3.5 w-3.5 text-purple-400" />
            <span>排除 AI 图</span>
          </label>

          <label class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-surface-950 px-2.5 py-1 cursor-pointer">
            <input v-model="excludeRealPhoto" type="checkbox" class="accent-indigo-500" @change="search(true)" />
            <span>排除三次元/实拍</span>
          </label>

          <label class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-surface-950 px-2.5 py-1 cursor-pointer">
            <input v-model="excludeUntagged" type="checkbox" class="accent-emerald-500" @change="search(true)" />
            <span>排除未打标</span>
          </label>

          <button
            class="btn text-xs py-1"
            :class="showAdvanced || activeAdvancedCount > 0 ? 'bg-indigo-600/80 text-white' : 'btn-secondary'"
            @click="showAdvanced = !showAdvanced"
          >
            <Filter class="h-3.5 w-3.5" />
            <span>高级范围筛选</span>
            <span v-if="activeAdvancedCount > 0" class="rounded-full bg-white/20 px-1.5 text-[10px]">{{ activeAdvancedCount }}</span>
          </button>
        </div>

        <div class="flex items-center gap-2">
          <button
            v-if="isAdmin"
            class="btn text-xs py-1"
            :class="batchMode ? 'bg-emerald-600 text-white' : 'btn-secondary'"
            @click="batchMode = !batchMode"
          >
            <CheckSquare class="h-3.5 w-3.5" /> {{ batchMode ? `批量打标中 (${selectedHashes.size})` : '批量手动打标' }}
          </button>

          <!-- Bidirectional Sort: Dimension + Asc/Desc Toggle -->
          <div class="flex items-center gap-1">
            <select v-model="sortField" class="input text-xs py-1" @change="search(true)">
              <option value="mtime">按修改时间</option>
              <option value="res">按分辨率像素</option>
              <option value="size">按文件体积</option>
              <option value="duration">按视频时长</option>
              <option value="ai">按 AI 评分</option>
              <option value="nsfw">按 NSFW 评分</option>
              <option value="name">按文件名</option>
              <option value="random">随机顺序</option>
            </select>
            <button
              v-if="sortField !== 'random'"
              class="btn-secondary py-1 px-2 text-xs whitespace-nowrap"
              :title="sortDir === 'desc' ? '当前降序，点击切换升序' : '当前升序，点击切换降序'"
              @click="sortDir = sortDir === 'desc' ? 'asc' : 'desc'; search(true)"
            >
              <ArrowUpDown class="h-3.5 w-3.5" />
              {{ sortDir === 'desc' ? '降序' : '升序' }}
            </button>
          </div>

          <!-- Grid / Masonry Waterfall Switcher -->
          <div class="inline-flex rounded-lg border border-slate-700 bg-surface-950 p-0.5">
            <button
              class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs"
              :class="layoutMode === 'grid' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'"
              title="整齐网格视图"
              @click="layoutMode = 'grid'"
            >
              <LayoutGrid class="h-3.5 w-3.5" /> 网格
            </button>
            <button
              class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs"
              :class="layoutMode === 'masonry' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'"
              title="瀑布流视图（保留原图长宽比不裁切）"
              @click="layoutMode = 'masonry'"
            >
              <Columns3 class="h-3.5 w-3.5" /> 瀑布流
            </button>
          </div>

          <div class="inline-flex items-center rounded-lg border border-slate-700 bg-surface-900 p-0.5">
            <button
              class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs"
              :class="!infiniteScroll ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'"
              title="传统分页模式（支持跳页与总页数显示）"
              @click="toggleInfiniteScroll(false)"
            >
              分页
            </button>
            <button
              class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs"
              :class="infiniteScroll ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'"
              title="流式加载模式（无限下滑自动加载下一页）"
              @click="toggleInfiniteScroll(true)"
            >
              <InfinityIcon class="h-3.5 w-3.5" /> 无限下滑
            </button>
          </div>

          <div class="hidden md:flex items-center gap-1.5 text-slate-400">
            <SlidersHorizontal class="h-3.5 w-3.5" />
            <input v-model.number="cardWidth" type="range" min="140" max="340" step="10" class="w-20 accent-indigo-500" />
          </div>
        </div>
      </div>

      <!-- Collapsible Advanced Dual-Range Filter Drawer -->
      <div
        v-if="showAdvanced"
        class="rounded-xl border border-indigo-500/30 bg-surface-950/80 p-3.5 space-y-3.5 text-xs"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-slate-400">画面方向：</span>
            <select v-model="orientation" class="input py-1 text-xs" @change="search(true)">
              <option value="">全部比例</option>
              <option value="portrait">竖图 (高 &gt; 宽)</option>
              <option value="landscape">横图 (宽 &gt; 高)</option>
              <option value="square">方图 (宽 = 高)</option>
            </select>

            <span class="text-slate-400 ml-1">文件格式：</span>
            <select v-model="extFilter" class="input py-1 text-xs" @change="search(true)">
              <option value="">全部格式</option>
              <option value="png">PNG</option>
              <option value="jpg,jpeg">JPG / JPEG</option>
              <option value="webp">WebP</option>
              <option value="gif">GIF</option>
              <option value="mp4">MP4</option>
              <option value="mkv,webm,mov">MKV / WebM / MOV</option>
            </select>

            <label class="inline-flex items-center gap-1.5 ml-1 cursor-pointer text-slate-300">
              <input v-model="onlyManualTagged" type="checkbox" class="accent-emerald-500" @change="search(true)" />
              只看手动标过的图
            </label>
          </div>

          <button class="btn-secondary py-1 text-xs" @click="resetAdvancedFilters">
            <RotateCcw class="h-3.5 w-3.5" /> 重置范围筛选
          </button>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4">
          <DualRangeSlider
            label="宽度范围"
            :min="0"
            :max="WIDTH_CAP"
            :step="100"
            unit="px"
            max-unlimited-label="不限"
            v-model:model-min="minWidth"
            v-model:model-max="maxWidth"
            @change="search(true)"
          />
          <DualRangeSlider
            label="高度范围"
            :min="0"
            :max="HEIGHT_CAP"
            :step="100"
            unit="px"
            max-unlimited-label="不限"
            v-model:model-min="minHeight"
            v-model:model-max="maxHeight"
            @change="search(true)"
          />
          <DualRangeSlider
            label="文件大小"
            :min="0"
            :max="SIZE_CAP"
            :step="1"
            unit="MB"
            max-unlimited-label="不限"
            v-model:model-min="minSizeMb"
            v-model:model-max="maxSizeMb"
            @change="search(true)"
          />
          <DualRangeSlider
            label="视频时长"
            :min="0"
            :max="DUR_CAP"
            :step="5"
            unit="秒"
            max-unlimited-label="不限"
            v-model:model-min="minDuration"
            v-model:model-max="maxDuration"
            @change="search(true)"
          />
          <DualRangeSlider
            label="AI 率区间"
            :min="0"
            :max="100"
            :step="5"
            unit="%"
            v-model:model-min="minAiPct"
            v-model:model-max="maxAiPct"
            @change="excludeAi = false; search(true)"
          />
        </div>

        <!-- Exclude Folders in Search -->
        <div class="flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-2.5">
          <span class="text-slate-400 shrink-0">排除文件夹：</span>
          <button
            class="btn-secondary py-0.5 text-xs"
            @click="folderPickerMode = 'exclude'; folderPickerOpen = true"
          >
            <FolderOpen class="h-3.5 w-3.5" /> + 添加排除目录
          </button>
          <span
            v-for="(ex, idx) in excludeDirs"
            :key="ex"
            class="inline-flex items-center gap-1 rounded-full border border-rose-700/60 bg-rose-950/40 px-2.5 py-0.5 font-mono text-[11px] text-rose-200"
          >
            <span>{{ ex }}</span>
            <button class="hover:text-white" @click="excludeDirs.splice(idx, 1); search(true)">
              <X class="h-3 w-3" />
            </button>
          </span>
          <span v-if="excludeDirs.length === 0" class="text-[11px] text-slate-500">未设置排除目录</span>
        </div>
      </div>
    </div>

    <!-- Sticky Floating Batch Manual Tagging & Blocking Bar (stays pinned at top while scrolling!) -->
    <div
      v-if="batchMode"
      class="sticky top-14 z-20 space-y-2 rounded-xl border border-emerald-500/60 bg-surface-900/95 p-3 shadow-2xl backdrop-blur-md"
    >
        <div class="flex flex-wrap items-center gap-2">
          <Tag class="h-4 w-4 text-emerald-400" />
          <span class="text-xs text-emerald-200 font-medium">已选 {{ selectedHashes.size }} 张：</span>
          <div class="relative">
            <input
              v-model="batchTagEn"
              class="input text-xs w-52"
              placeholder="英文Tag或输中文联想..."
              @focus="fetchBatchSuggestions(batchTagEn || batchTagZh)"
              @input="fetchBatchSuggestions(batchTagEn)"
              @blur="() => { showBatchSuggestions = false }"
            />
            <div
              v-if="showBatchSuggestions && batchTagSuggestions.length > 0"
              class="absolute left-0 top-9 z-40 w-80 max-h-60 overflow-y-auto rounded-lg border border-slate-700 bg-surface-900 shadow-2xl divide-y divide-slate-800/60"
            >
              <button
                v-for="s in batchTagSuggestions"
                :key="s.tag_en"
                class="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-surface-800"
                @mousedown.prevent="pickBatchSuggestion(s)"
              >
                <div class="min-w-0 truncate">
                  <span
                    class="mr-1.5 rounded px-1 py-0.5 text-[10px] font-semibold"
                    :class="
                      s.source === 'user_custom'
                        ? 'bg-emerald-950 text-emerald-300 border border-emerald-700/50'
                        : s.source === 'model_vocab'
                          ? 'bg-indigo-950 text-indigo-300 border border-indigo-700/50'
                          : 'bg-slate-800 text-slate-400'
                    "
                  >
                    {{ s.source === 'user_custom' ? '自建' : s.source === 'model_vocab' ? '模型' : '词典' }}
                  </span>
                  <span class="font-medium text-white">{{ s.alias_zh || s.tag_en }}</span>
                  <span v-if="s.alias_zh" class="ml-1.5 font-mono text-[11px] text-slate-400">{{ s.tag_en }}</span>
                </div>
                <span class="text-[10px] text-slate-500 shrink-0">{{ s.category }}<template v-if="s.count > 0"> · {{ s.count }}</template></span>
              </button>
            </div>
          </div>
          <input
            v-model="batchTagZh"
            class="input text-xs w-36"
            placeholder="中文别名 (可联想)"
            @focus="fetchBatchSuggestions(batchTagZh || batchTagEn)"
            @input="fetchBatchSuggestions(batchTagZh)"
            @blur="() => { showBatchSuggestions = false }"
          />
          <select v-model="batchTagCat" class="input text-xs">
            <option value="character">角色</option>
            <option value="copyright">作品</option>
            <option value="general">通用</option>
            <option value="artist">画师</option>
            <option value="meta">来源/元标签</option>
          </select>
          <button
            class="btn-emerald text-xs"
            :disabled="batchBusy || selectedHashes.size === 0 || !batchTagEn.trim()"
            @click="submitBatchTag"
          >
            批量写入锁定 (正样本)
          </button>
          <button
            class="btn-danger text-xs"
            title="永久屏蔽该标签，并自动记为自定义 OC 小模型的 3× 权重纠错负样本"
            :disabled="batchBusy || selectedHashes.size === 0 || !batchTagEn.trim()"
            @click="submitBatchBlock"
          >
            <Ban class="h-3.5 w-3.5" /> 批量禁用 (负样本)
          </button>
          <button class="btn-secondary text-xs py-1" @click="selectAllCurrentPage">全选本页</button>
          <button class="btn-secondary text-xs py-1" @click="invertCurrentPageSelection">反选本页</button>
          <button class="btn-secondary text-xs py-1" @click="selectedHashes = new Set(); lastBatchIdx = null">清空</button>
          <button class="btn-secondary text-xs py-1 text-slate-400 hover:text-white" @click="batchMode = false">退出批量</button>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
          <span>快捷操作：先点击一张图片，再按住 <kbd class="rounded border border-slate-700 bg-surface-950 px-1 py-0.5 font-mono text-slate-200">Shift</kbd> 点击另一张即可区间连选；操作完成后会保留标签名方便翻页继续打标/禁用。</span>
          <span v-if="batchMsg" class="text-emerald-300 font-medium">{{ batchMsg }}</span>
        </div>
      </div>

    <!-- Result Meta & Full Pagination Bar -->
    <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 px-1">
      <div class="flex flex-wrap items-center gap-2">
        <span v-if="!infiniteScroll">
          共找到 <strong class="text-white">{{ total }}</strong> 个文件 ·
          第 <strong class="text-indigo-300">{{ page }}</strong> / <strong class="text-white">{{ totalPages }}</strong> 页
          （剩余 <strong class="text-slate-200">{{ remainingPages }}</strong> 页）
        </span>
        <span v-else>
          共找到 <strong class="text-white">{{ total }}</strong> 个文件 ·
          已流式加载 <strong class="text-indigo-300">{{ items.length }}</strong> / <strong class="text-white">{{ total }}</strong> 个
        </span>
        <select v-model.number="pageSize" class="input py-0.5 text-xs" @change="search(true)">
          <option :value="24">24 张/批</option>
          <option :value="48">48 张/批</option>
          <option :value="96">96 张/批</option>
          <option :value="150">150 张/批</option>
          <option :value="200">200 张/批</option>
        </select>
      </div>
      <div v-if="!infiniteScroll" class="flex flex-wrap items-center gap-1.5">
        <button class="btn-secondary py-1 px-2 text-xs" :disabled="page <= 1" @click="goToPage(1)">首页</button>
        <button class="btn-secondary py-1 px-2.5 text-xs" :disabled="page <= 1" @click="goToPage(page - 1)">上一页</button>
        <div class="inline-flex items-center gap-1">
          <input
            v-model.number="jumpPageInput"
            type="number"
            min="1"
            :max="totalPages"
            class="input py-0.5 px-2 w-16 text-center text-xs font-mono"
            @keyup.enter="goToPage(Number(jumpPageInput))"
          />
          <button class="btn-secondary py-1 px-2 text-xs" @click="goToPage(Number(jumpPageInput))">跳转</button>
        </div>
        <button class="btn-secondary py-1 px-2.5 text-xs" :disabled="page >= totalPages" @click="goToPage(page + 1)">下一页</button>
        <button class="btn-secondary py-1 px-2 text-xs" :disabled="page >= totalPages" @click="goToPage(totalPages)">末页</button>
      </div>
    </div>

    <!-- Responsive Media Grid / Masonry Waterfall -->
    <div v-if="loading" class="py-20 text-center text-slate-400">加载图库中...</div>
    <div v-else-if="items.length === 0" class="card py-20 text-center space-y-2">
      <div class="text-slate-300 font-medium">暂无匹配的媒体文件</div>
      <div class="text-xs text-slate-500">请先前往「扫描与外接盘」添加图片目录并开始扫描，或放宽筛选条件。</div>
    </div>
    <div
      v-else
      :class="layoutMode === 'grid' ? 'grid gap-3' : ''"
      :style="
        layoutMode === 'grid'
          ? { gridTemplateColumns: `repeat(auto-fill, minmax(${cardWidth}px, 1fr))` }
          : { columnWidth: `${cardWidth}px`, columnGap: '12px' }
      "
    >
      <div
        v-for="(item, idx) in items"
        :key="item.location_id"
        class="group card overflow-hidden cursor-pointer transition-all hover:border-indigo-500/70"
        :class="[
          selectedHashes.has(item.content_hash) ? 'ring-2 ring-emerald-500' : '',
          batchMode ? 'select-none' : '',
          layoutMode === 'masonry' ? 'break-inside-avoid mb-3 inline-block w-full' : '',
        ]"
        @click="onCardClick(item, idx, $event)"
      >
        <div
          class="relative bg-surface-950 flex items-center justify-center overflow-hidden"
          :class="layoutMode === 'grid' ? 'aspect-[4/5]' : ''"
        >
          <img
            :src="item.thumb_url"
            :alt="item.filename"
            loading="lazy"
            class="w-full transition-transform duration-200 group-hover:scale-105"
            :class="layoutMode === 'grid' ? 'h-full object-cover' : 'h-auto object-contain'"
          />
          <!-- Top badges -->
          <div class="absolute top-1.5 left-1.5 flex flex-wrap gap-1">
            <span
              v-if="item.media_type === 'video'"
              class="inline-flex items-center gap-0.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] text-sky-300"
            >
              <Film class="h-3 w-3" /> {{ Math.round(item.duration_sec) }}s
            </span>
            <span
              v-else-if="item.media_type === 'gif'"
              class="inline-flex items-center gap-0.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] text-amber-300"
            >
              <ImageIcon class="h-3 w-3" /> GIF
            </span>
            <span
              v-if="item.rating === 'explicit'"
              class="rounded bg-rose-600/90 px-1.5 py-0.5 text-[10px] font-bold text-white"
            >
              R18
            </span>
            <span
              v-else-if="item.rating === 'questionable'"
              class="rounded bg-amber-600/90 px-1.5 py-0.5 text-[10px] font-bold text-white"
            >
              Q
            </span>
            <span
              v-if="item.ai_score >= 0.5"
              class="rounded bg-purple-600/90 px-1.5 py-0.5 text-[10px] font-bold text-white"
            >
              AI {{ Math.round(item.ai_score * 100) }}%
            </span>
            <span
              v-else-if="item.ai_source === 'model_real'"
              class="rounded bg-black/75 px-1.5 py-0.5 text-[10px] text-slate-300"
            >
              AI {{ Math.round(item.ai_score * 100) }}%
            </span>
          </div>

          <div class="absolute bottom-1.5 right-1.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-mono text-slate-200">
            {{ item.width }}×{{ item.height }} · {{ formatBytes(item.file_size) }}
          </div>
        </div>

        <div class="p-2 space-y-1">
          <div class="truncate text-xs font-medium text-slate-200" :title="item.filename">{{ item.filename }}</div>
          <div class="flex flex-wrap gap-1 overflow-hidden max-h-10">
            <span
              v-for="t in item.tags.slice(0, 4)"
              :key="t.tag_name"
              class="rounded bg-surface-800 px-1.5 py-0.5 text-[10px] text-slate-300 truncate max-w-[110px]"
            >
              {{ t.alias_zh || t.tag_name }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- Bottom Pagination Bar (Paged Mode) -->
    <div v-if="!infiniteScroll && !loading && totalPages > 1" class="flex flex-wrap items-center justify-center gap-2 pt-2 text-xs text-slate-400">
      <button class="btn-secondary py-1 px-2 text-xs" :disabled="page <= 1" @click="goToPage(1)">首页</button>
      <button class="btn-secondary py-1 px-3 text-xs" :disabled="page <= 1" @click="goToPage(page - 1)">上一页</button>
      <span>第 <strong class="text-indigo-300">{{ page }}</strong> / {{ totalPages }} 页（余 {{ remainingPages }} 页）</span>
      <input
        v-model.number="jumpPageInput"
        type="number"
        min="1"
        :max="totalPages"
        class="input py-0.5 px-2 w-16 text-center text-xs font-mono"
        @keyup.enter="goToPage(Number(jumpPageInput))"
      />
      <button class="btn-secondary py-1 px-2 text-xs" @click="goToPage(Number(jumpPageInput))">跳转</button>
      <button class="btn-secondary py-1 px-3 text-xs" :disabled="page >= totalPages" @click="goToPage(page + 1)">下一页</button>
      <button class="btn-secondary py-1 px-2 text-xs" :disabled="page >= totalPages" @click="goToPage(totalPages)">末页</button>
    </div>

    <!-- Bottom Infinite Scroll Sentinel -->
    <div
      v-if="infiniteScroll && !loading && items.length > 0"
      ref="loadMoreSentinel"
      class="flex flex-col items-center justify-center gap-2 py-6 text-xs text-slate-400"
    >
      <span v-if="loadingMore" class="text-indigo-300">正在流式加载下一批图片...</span>
      <button
        v-else-if="hasMore"
        class="btn-secondary py-1.5 px-4 text-xs"
        @click="loadNextInfinitePage"
      >
        加载更多（已显示 {{ items.length }} / {{ total }}）
      </button>
      <span v-else class="text-slate-500">—— 已加载全部 {{ total }} 个文件 ——</span>
    </div>

    <!-- Modals -->
    <MediaViewerModal
      :item="activeItem"
      :items="items"
      :has-prev-page="page > 1"
      :has-next-page="page * pageSize < total"
      :templates="templates"
      @close="activeItem = null"
      @select="(it) => { activeItem = it }"
      @boundary="onViewerBoundary"
      @updated="onViewerUpdated"
    />
    <FolderPickerModal
      :open="folderPickerOpen"
      :initial-path="folderPickerMode === 'include' ? dirPrefix : ''"
      :title="folderPickerMode === 'include' ? '选择筛选目录' : '选择要排除的目录'"
      @close="folderPickerOpen = false"
      @select="(p) => {
        if (folderPickerMode === 'include') {
          dirPrefix = p
        } else if (!excludeDirs.includes(p)) {
          excludeDirs.push(p)
        }
        folderPickerOpen = false
        search(true)
      }"
    />
  </div>
</template>
