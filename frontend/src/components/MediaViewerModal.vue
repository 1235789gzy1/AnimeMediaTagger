<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  X,
  Download,
  Plus,
  Lock,
  Ban,
  Sparkles,
  ExternalLink,
  Pencil,
  FolderInput,
  Trash2,
  Check,
  ChevronLeft,
  ChevronRight,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState } from '@/stores/auth'
import { formatAiSourceZh, formatBytes, formatRatingZh, type DownloadTemplate, type MediaItem } from '@/types'
import FolderPickerModal from '@/components/FolderPickerModal.vue'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)

const props = defineProps<{
  item: MediaItem | null
  items?: MediaItem[]
  hasPrevPage?: boolean
  hasNextPage?: boolean
  templates: DownloadTemplate[]
}>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'updated', item?: MediaItem): void
  (e: 'select', item: MediaItem): void
  (e: 'boundary', dir: -1 | 1): void
}>()

const currentIndex = computed(() => {
  if (!props.item || !props.items || props.items.length === 0) return -1
  return props.items.findIndex((x) => x.location_id === props.item!.location_id)
})
const canPrev = computed(() => currentIndex.value > 0 || (currentIndex.value === 0 && !!props.hasPrevPage))
const canNext = computed(
  () =>
    (currentIndex.value >= 0 && !!props.items && currentIndex.value < props.items.length - 1) ||
    (currentIndex.value >= 0 && !!props.items && currentIndex.value === props.items.length - 1 && !!props.hasNextPage),
)

function goStep(delta: -1 | 1) {
  if (!props.items || props.items.length === 0 || currentIndex.value < 0) return
  const nextIdx = currentIndex.value + delta
  if (nextIdx >= 0 && nextIdx < props.items.length) {
    emit('select', props.items[nextIdx])
  } else if (delta === -1 && props.hasPrevPage) {
    emit('boundary', -1)
  } else if (delta === 1 && props.hasNextPage) {
    emit('boundary', 1)
  }
}

const detail = ref<MediaItem | null>(null)
const selectedTemplate = ref('anime_code')
const newTagEn = ref('')
const newTagZh = ref('')
const newTagCat = ref('character')
const tagSuggestions = ref<{ tag_en: string; alias_zh?: string; category: string; count: number; source: string }[]>([])
const showTagSuggestions = ref(false)
const saving = ref(false)
const actionMsg = ref('')

// Video preview quality & transcode seek state
type VideoQuality = 'original' | '1080p' | '720p'
const savedQ = (typeof window !== 'undefined' ? window.localStorage.getItem('amt_video_quality') : null) as VideoQuality | null
const videoQuality = ref<VideoQuality>(savedQ && ['original', '1080p', '720p'].includes(savedQ) ? savedQ : 'original')
const videoEl = ref<HTMLVideoElement | null>(null)
const transcodeStartSec = ref(0)
const transcodePlayedSec = ref(0)

const BROWSER_NATIVE_VIDEO_EXTS = new Set(['mp4', 'webm', 'm4v', 'mov'])
const effectiveVideoQuality = computed<VideoQuality>(() => {
  if (!detail.value || detail.value.media_type !== 'video') return 'original'
  const ext = (detail.value.ext || '').toLowerCase().replace(/^\./, '')
  if (videoQuality.value === 'original' && ext && !BROWSER_NATIVE_VIDEO_EXTS.has(ext)) {
    return '1080p'
  }
  return videoQuality.value
})

const videoSrc = computed(() => {
  if (!detail.value) return ''
  if (detail.value.media_type !== 'video' || effectiveVideoQuality.value === 'original') {
    return detail.value.raw_url
  }
  const maxH = effectiveVideoQuality.value === '720p' ? 720 : 1080
  const startParam = transcodeStartSec.value > 0.2 ? `&start=${transcodeStartSec.value.toFixed(1)}` : ''
  return `/api/gallery/video-preview/${detail.value.location_id}?max_h=${maxH}&fps=30${startParam}`
})

const videoBitrateMbps = computed(() => {
  if (!detail.value || detail.value.media_type !== 'video' || !detail.value.duration_sec) return 0
  return Number(((detail.value.file_size * 8) / Math.max(detail.value.duration_sec, 0.1) / 1e6).toFixed(1))
})

function setVideoQuality(q: VideoQuality) {
  const curPos =
    effectiveVideoQuality.value === 'original'
      ? videoEl.value?.currentTime || 0
      : transcodeStartSec.value + (videoEl.value?.currentTime || 0)
  videoQuality.value = q
  try {
    window.localStorage.setItem('amt_video_quality', q)
  } catch {
    // ignore
  }
  if (q === 'original') {
    transcodeStartSec.value = 0
    transcodePlayedSec.value = 0
    window.setTimeout(() => {
      if (videoEl.value && curPos > 0.5) {
        try {
          videoEl.value.currentTime = curPos
        } catch {
          // ignore
        }
      }
    }, 150)
  } else {
    transcodeStartSec.value = Math.max(0, Math.floor(curPos))
    transcodePlayedSec.value = transcodeStartSec.value
  }
}

function jumpTranscodeTime(targetSec: number) {
  transcodeStartSec.value = Math.max(0, Math.floor(targetSec))
  transcodePlayedSec.value = transcodeStartSec.value
}

function onVideoTimeUpdate() {
  if (!videoEl.value) return
  if (effectiveVideoQuality.value !== 'original') {
    transcodePlayedSec.value = transcodeStartSec.value + (videoEl.value.currentTime || 0)
  }
}

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec || 0))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

let tagAcTimer: number | undefined
function fetchManualTagSuggestions(query: string) {
  clearTimeout(tagAcTimer)
  tagAcTimer = window.setTimeout(async () => {
    try {
      const res = await api.autocompleteTags(query, 'manual')
      tagSuggestions.value = res.items || []
      showTagSuggestions.value = tagSuggestions.value.length > 0
    } catch {
      tagSuggestions.value = []
    }
  }, 140)
}

function pickManualSuggestion(s: { tag_en: string; alias_zh?: string; category: string }) {
  newTagEn.value = s.tag_en
  if (s.alias_zh) newTagZh.value = s.alias_zh
  if (['character', 'copyright', 'general', 'artist', 'meta'].includes(s.category)) {
    newTagCat.value = s.category
  }
  showTagSuggestions.value = false
}

// File management states
const renaming = ref(false)
const renameText = ref('')
const movePickerOpen = ref(false)

// History state guard for mouse Back side-button support
let pushedHistory = false

function closeModal(fromPopstate = false) {
  if (!detail.value) return
  renaming.value = false
  movePickerOpen.value = false
  if (pushedHistory && !fromPopstate) {
    pushedHistory = false
    window.history.back()
  } else {
    pushedHistory = false
  }
  emit('close')
}

let detailLoadSeq = 0

watch(
  () => props.item,
  async (val, oldVal) => {
    const seq = ++detailLoadSeq
    if (val?.location_id !== oldVal?.location_id) {
      transcodeStartSec.value = 0
      transcodePlayedSec.value = 0
    }
    detail.value = val ? { ...val } : null
    actionMsg.value = ''
    renaming.value = false
    showTagSuggestions.value = false
    if (val && !oldVal) {
      window.history.pushState({ amtModal: 'viewer' }, '')
      pushedHistory = true
    } else if (!val && pushedHistory) {
      pushedHistory = false
    }
    if (val) {
      try {
        const fresh = await api.getMediaDetail(val.location_id)
        if (seq === detailLoadSeq) {
          detail.value = fresh
        }
      } catch {
        // fallback to passed item
      }
    }
  },
  { immediate: true },
)

function onKeydown(e: KeyboardEvent) {
  if (!detail.value) return
  if (movePickerOpen.value) return
  const target = e.target as HTMLElement | null
  const tag = target?.tagName
  const isEditing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!target?.isContentEditable
  if (e.key === 'Escape') {
    if (renaming.value) {
      renaming.value = false
      return
    }
    if (isEditing) {
      target?.blur()
      return
    }
    e.preventDefault()
    closeModal(false)
    return
  }
  if (isEditing || renaming.value) return
  if (e.key === 'ArrowLeft') {
    e.preventDefault()
    goStep(-1)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    goStep(1)
  }
}

function onPopstate() {
  if (detail.value && pushedHistory) {
    closeModal(true)
  }
}

function onMouseUp(e: MouseEvent) {
  // Mouse back side button (button === 3)
  if (detail.value && !movePickerOpen.value && e.button === 3) {
    e.preventDefault()
    closeModal(false)
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('popstate', onPopstate)
  window.addEventListener('mouseup', onMouseUp)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('popstate', onPopstate)
  window.removeEventListener('mouseup', onMouseUp)
})

function downloadFile() {
  if (!detail.value) return
  const tpl = selectedTemplate.value
  const url = `/api/gallery/download/${detail.value.location_id}?template_id=${encodeURIComponent(tpl)}`
  window.open(url, '_blank')
}

function startRename() {
  if (!detail.value) return
  renameText.value = detail.value.filename
  renaming.value = true
  actionMsg.value = ''
}

async function confirmRename() {
  if (!detail.value || !renameText.value.trim()) return
  saving.value = true
  actionMsg.value = ''
  try {
    await api.renameItem(detail.value.location_id, renameText.value.trim())
    const fresh = await api.getMediaDetail(detail.value.location_id)
    detail.value = fresh
    renaming.value = false
    actionMsg.value = `已重命名为 ${fresh.filename}`
    emit('updated', fresh)
  } catch (e: any) {
    actionMsg.value = `重命名失败: ${e.message}`
  } finally {
    saving.value = false
  }
}

async function confirmMove(targetDir: string) {
  movePickerOpen.value = false
  if (!detail.value || !targetDir) return
  saving.value = true
  actionMsg.value = ''
  try {
    await api.moveItem(detail.value.location_id, targetDir)
    const fresh = await api.getMediaDetail(detail.value.location_id)
    detail.value = fresh
    actionMsg.value = `已移动到 ${fresh.dir_path}（可在「分类整理转移」历史中撤销）`
    emit('updated', fresh)
  } catch (e: any) {
    actionMsg.value = `移动失败: ${e.message}`
  } finally {
    saving.value = false
  }
}

async function confirmDelete() {
  if (!detail.value) return
  const tip = detail.value.is_protected
    ? `警告：该图片位于受保护目录中！确定要从磁盘永久删除「${detail.value.filename}」吗？`
    : `确定要从磁盘永久删除「${detail.value.filename}」吗？`
  if (!confirm(tip)) return
  saving.value = true
  try {
    await api.deleteItem(detail.value.location_id, detail.value.is_protected)
    emit('updated')
    closeModal(false)
  } catch (e: any) {
    actionMsg.value = `删除失败: ${e.message}`
  } finally {
    saving.value = false
  }
}

async function addManualTag() {
  if (!detail.value || !newTagEn.value.trim()) return
  saving.value = true
  try {
    await api.updateManualTags({
      content_hashes: [detail.value.content_hash],
      add_tags: [
        {
          tag_name: newTagEn.value.trim(),
          category: newTagCat.value,
          alias_zh: newTagZh.value.trim() || undefined,
        },
      ],
    })
    newTagEn.value = ''
    newTagZh.value = ''
    const fresh = await api.getMediaDetail(detail.value.location_id)
    detail.value = fresh
    emit('updated', fresh)
  } finally {
    saving.value = false
  }
}

async function blockTag(tagName: string) {
  if (!detail.value) return
  saving.value = true
  try {
    await api.updateManualTags({
      content_hashes: [detail.value.content_hash],
      remove_tags: [tagName],
    })
    const fresh = await api.getMediaDetail(detail.value.location_id)
    detail.value = fresh
    emit('updated', fresh)
  } finally {
    saving.value = false
  }
}

function catClass(cat: string) {
  if (cat === 'character') return 'border-emerald-500/40 bg-emerald-950/60 text-emerald-300'
  if (cat === 'copyright') return 'border-fuchsia-500/40 bg-fuchsia-950/60 text-fuchsia-300'
  if (cat === 'artist') return 'border-amber-500/40 bg-amber-950/60 text-amber-300'
  if (cat === 'rating') return 'border-rose-500/40 bg-rose-950/60 text-rose-300'
  return 'border-slate-700 bg-surface-800 text-slate-300'
}
</script>

<template>
  <div
    v-if="detail"
    class="fixed inset-0 z-50 flex"
    :class="detail.media_type === 'video' ? 'bg-black/95' : 'bg-black/90 backdrop-blur-sm'"
    @click.self="closeModal(false)"
  >
    <!-- Main Media Preview Canvas (clicking any blank area closes!) -->
    <div
      class="relative flex-1 flex flex-col items-center justify-center p-6 overflow-hidden cursor-zoom-out"
      @click.self="closeModal(false)"
    >
      <!-- Video Quality Switcher Pill (Original 1MB Range vs GPU Hardware 1080p/720p) -->
      <div
        v-if="detail.media_type === 'video'"
        class="absolute top-4 left-1/2 -translate-x-1/2 z-20 flex items-center gap-1 rounded-full border border-slate-700/80 bg-black/80 px-2 py-1 text-[11px] shadow-lg"
        @click.stop
      >
        <button
          class="rounded-full px-2.5 py-0.5 transition"
          :class="effectiveVideoQuality === 'original' ? 'bg-indigo-600 text-white font-semibold' : 'text-slate-300 hover:text-white'"
          title="1MB 大块 Range 直出原画（适合本地与可拖动进度条）"
          @click="setVideoQuality('original')"
        >
          原画直出
        </button>
        <button
          class="rounded-full px-2.5 py-0.5 transition"
          :class="effectiveVideoQuality === '1080p' ? 'bg-emerald-600 text-white font-semibold' : 'text-slate-300 hover:text-white'"
          title="本机 GPU/核显实时硬转 1080p@30fps 流畅预览"
          @click="setVideoQuality('1080p')"
        >
          流畅 1080p
        </button>
        <button
          class="rounded-full px-2.5 py-0.5 transition"
          :class="effectiveVideoQuality === '720p' ? 'bg-sky-600 text-white font-semibold' : 'text-slate-300 hover:text-white'"
          title="低码率 720p@30fps 省流硬转预览"
          @click="setVideoQuality('720p')"
        >
          省流 720p
        </button>
        <span v-if="videoBitrateMbps > 0" class="px-1.5 font-mono text-[10px] text-slate-400 border-l border-slate-700">
          {{ detail.width }}×{{ detail.height }} · {{ videoBitrateMbps }}Mbps
        </span>
      </div>

      <video
        v-if="detail.media_type === 'video'"
        ref="videoEl"
        :key="videoSrc"
        :src="videoSrc"
        controls
        autoplay
        playsinline
        preload="metadata"
        :loop="effectiveVideoQuality === 'original'"
        class="max-h-[82vh] max-w-full rounded-lg shadow-2xl cursor-default"
        @timeupdate="onVideoTimeUpdate"
        @click.stop
      />
      <img
        v-else
        :src="detail.raw_url"
        :alt="detail.filename"
        class="max-h-full max-w-full object-contain rounded-lg shadow-2xl cursor-default"
        @click.stop
      />

      <!-- Fast Jump Seek Bar for Live GPU-Transcoded Stream -->
      <div
        v-if="detail.media_type === 'video' && effectiveVideoQuality !== 'original' && (detail.duration_sec || 0) > 1"
        class="mt-2.5 flex items-center gap-2.5 w-full max-w-xl rounded-full bg-black/75 border border-slate-800 px-3.5 py-1.5 text-[11px] text-slate-300 cursor-default"
        @click.stop
      >
        <span class="text-emerald-400 shrink-0 font-medium">硬转跳点</span>
        <span class="font-mono text-[10px] text-slate-400 shrink-0">{{ formatClock(transcodePlayedSec) }}</span>
        <input
          type="range"
          min="0"
          :max="Math.max(1, Math.floor(detail.duration_sec || 0))"
          :value="Math.min(Math.floor(transcodePlayedSec), Math.floor(detail.duration_sec || 0))"
          class="flex-1 accent-emerald-500 cursor-pointer"
          @change="(e: any) => jumpTranscodeTime(Number(e.target.value))"
        />
        <span class="font-mono text-[10px] text-slate-400 shrink-0">{{ formatClock(detail.duration_sec || 0) }}</span>
      </div>

      <button
        class="absolute top-4 left-4 rounded-full bg-black/60 p-2 text-slate-200 hover:bg-black"
        title="关闭 (Esc / 鼠标侧键 / 点击空白处)"
        @click="closeModal(false)"
      >
        <X class="h-5 w-5" />
      </button>

      <div
        v-if="currentIndex >= 0 && props.items"
        class="pointer-events-none absolute top-4 right-4 rounded-full bg-black/60 px-2.5 py-1 font-mono text-xs text-slate-200"
      >
        {{ currentIndex + 1 }} / {{ props.items.length }}
      </div>

      <button
        v-if="canPrev"
        class="absolute left-3 top-1/2 -translate-y-1/2 rounded-full bg-black/55 p-2.5 text-slate-200 hover:bg-black/85 hover:text-white transition"
        title="上一张 (←)"
        @click.stop="goStep(-1)"
      >
        <ChevronLeft class="h-6 w-6" />
      </button>
      <button
        v-if="canNext"
        class="absolute right-3 top-1/2 -translate-y-1/2 rounded-full bg-black/55 p-2.5 text-slate-200 hover:bg-black/85 hover:text-white transition"
        title="下一张 (→)"
        @click.stop="goStep(1)"
      >
        <ChevronRight class="h-6 w-6" />
      </button>

      <div class="pointer-events-none absolute bottom-3 left-4 rounded bg-black/50 px-2.5 py-1 text-[11px] text-slate-400">
        ← / → 切换上下张 · 点击空白处 / 按 Esc / 鼠标侧键返回关闭
      </div>
    </div>

    <!-- Right Info & File Action Sidebar -->
    <aside class="w-[390px] shrink-0 border-l border-slate-800 bg-surface-900 flex flex-col h-full overflow-hidden">
      <div class="border-b border-slate-800 p-4 space-y-2.5">
        <!-- Filename + Inline Rename -->
        <div v-if="renaming" class="flex items-center gap-1.5">
          <input
            v-model="renameText"
            class="input flex-1 text-xs font-mono"
            @keyup.enter="confirmRename"
            @keyup.esc="renaming = false"
          />
          <button class="btn-emerald px-2 py-1 text-xs" :disabled="saving" @click="confirmRename">
            <Check class="h-3.5 w-3.5" />
          </button>
          <button class="btn-secondary px-2 py-1 text-xs" @click="renaming = false">
            <X class="h-3.5 w-3.5" />
          </button>
        </div>
        <div v-else class="flex items-start justify-between gap-2">
          <div class="font-semibold text-sm text-white break-all">{{ detail.filename }}</div>
          <a
            :href="detail.raw_url"
            target="_blank"
            class="text-slate-400 hover:text-indigo-400 shrink-0"
            title="新标签页打开原图"
          >
            <ExternalLink class="h-4 w-4" />
          </a>
        </div>

        <div class="text-xs font-mono text-slate-400 break-all">{{ detail.dir_path }}</div>

        <!-- Quick File Operations: Rename / Move / Delete (Admin Only) -->
        <div v-if="isAdmin" class="grid grid-cols-3 gap-1.5 pt-1">
          <button class="btn-secondary py-1 text-xs" :disabled="saving" @click="startRename">
            <Pencil class="h-3.5 w-3.5" /> 重命名
          </button>
          <button class="btn-secondary py-1 text-xs" :disabled="saving" @click="movePickerOpen = true">
            <FolderInput class="h-3.5 w-3.5" /> 移动
          </button>
          <button class="btn-danger py-1 text-xs" :disabled="saving" @click="confirmDelete">
            <Trash2 class="h-3.5 w-3.5" /> 删除
          </button>
        </div>

        <div v-if="actionMsg" class="rounded bg-indigo-950/70 border border-indigo-700/50 px-2.5 py-1 text-[11px] text-indigo-200">
          {{ actionMsg }}
        </div>

        <div class="flex flex-wrap gap-1.5 pt-1 text-xs">
          <span class="rounded bg-sky-950/70 border border-sky-700/40 px-2 py-0.5 text-sky-300">
            {{ detail.width }}×{{ detail.height }}
          </span>
          <span class="rounded bg-surface-800 border border-slate-700 px-2 py-0.5 text-slate-300">
            {{ formatBytes(detail.file_size) }}
          </span>
          <span class="rounded bg-surface-800 border border-slate-700 px-2 py-0.5 uppercase text-slate-300">
            {{ detail.ext }}
          </span>
          <span
            class="rounded px-2 py-0.5 font-medium"
            :class="
              detail.rating === 'explicit'
                ? 'bg-rose-950 text-rose-300 border border-rose-700/50'
                : detail.rating === 'questionable'
                  ? 'bg-amber-950 text-amber-300 border border-amber-700/50'
                  : detail.rating === 'sensitive'
                    ? 'bg-yellow-950/70 text-yellow-300 border border-yellow-700/50'
                    : 'bg-emerald-950 text-emerald-300 border border-emerald-700/50'
            "
          >
            {{ formatRatingZh(detail.rating) }}
          </span>
          <span
            class="inline-flex items-center gap-1 rounded px-2 py-0.5 border"
            :class="
              detail.ai_score >= 0.75
                ? 'bg-purple-950 border-purple-600/60 text-purple-200 font-medium'
                : detail.ai_score >= 0.4
                  ? 'bg-purple-950/50 border-purple-800/60 text-purple-300'
                  : 'bg-surface-800 border-slate-700 text-slate-300'
            "
            :title="`来源：${formatAiSourceZh(detail.ai_source)}`"
          >
            <Sparkles class="h-3 w-3" />
            AI率 {{ detail.ai_source === 'none' && detail.ai_score === 0 ? '未测' : `${Math.round(detail.ai_score * 100)}%` }}
          </span>
        </div>

        <!-- Custom Template Download -->
        <div class="pt-1 flex gap-2">
          <select v-model="selectedTemplate" class="input flex-1 text-xs">
            <option v-for="t in templates" :key="t.id" :value="t.id">{{ t.name }}</option>
            <option v-if="templates.length === 0" value="original">保留原文件名</option>
          </select>
          <button class="btn-primary shrink-0 text-xs" @click="downloadFile">
            <Download class="h-3.5 w-3.5" /> 下载原图
          </button>
        </div>
      </div>

      <!-- Manual Tag Add (Admin Only, with Prioritized Autocomplete: User Custom -> Model Vocab -> Dict) -->
      <div v-if="isAdmin" class="border-b border-slate-800 p-3 space-y-2 bg-surface-950/40 relative">
        <div class="text-xs font-medium text-slate-300 flex items-center gap-1">
          <Lock class="h-3.5 w-3.5 text-emerald-400" />
          手动添加锁定标签（优先联想自建标签 → 模型词表）
        </div>
        <div class="grid grid-cols-2 gap-1.5">
          <input
            v-model="newTagEn"
            class="input text-xs"
            placeholder="英文Tag或搜中文联想..."
            @focus="fetchManualTagSuggestions(newTagEn || newTagZh)"
            @input="fetchManualTagSuggestions(newTagEn)"
            @blur="() => { showTagSuggestions = false }"
          />
          <input
            v-model="newTagZh"
            class="input text-xs"
            placeholder="中文别名 (可输入联想)"
            @focus="fetchManualTagSuggestions(newTagZh || newTagEn)"
            @input="fetchManualTagSuggestions(newTagZh)"
            @blur="() => { showTagSuggestions = false }"
          />
        </div>
        <!-- Prioritized Autocomplete Dropdown -->
        <div
          v-if="showTagSuggestions && tagSuggestions.length > 0"
          class="absolute left-3 right-3 top-[74px] z-40 max-h-56 overflow-y-auto rounded-lg border border-slate-700 bg-surface-900 shadow-2xl divide-y divide-slate-800/60"
        >
          <button
            v-for="s in tagSuggestions"
            :key="s.tag_en"
            class="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-surface-800"
            @mousedown.prevent="pickManualSuggestion(s)"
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
        <div class="flex gap-1.5">
          <select v-model="newTagCat" class="input text-xs flex-1">
            <option value="character">角色 (character)</option>
            <option value="copyright">作品 (copyright)</option>
            <option value="general">通用 (general)</option>
            <option value="artist">画师 (artist)</option>
            <option value="meta">来源/元标签 (meta)</option>
          </select>
          <button class="btn-emerald text-xs" :disabled="saving || !newTagEn.trim()" @click="addManualTag">
            <Plus class="h-3.5 w-3.5" /> 添加锁定
          </button>
        </div>
      </div>

      <!-- Tag List -->
      <div class="flex-1 overflow-y-auto p-3 space-y-2">
        <div class="text-xs text-slate-400">
          标签列表 ({{ detail.tags.length }})<span v-if="isAdmin"> · 点击右侧屏蔽按钮可永久移除误标</span>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <div
            v-for="t in detail.tags"
            :key="t.tag_name"
            class="group inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs"
            :class="catClass(t.category)"
          >
            <Lock v-if="t.source_type === 'manual_add'" class="h-3 w-3 text-emerald-400" />
            <span>{{ t.alias_zh ? `${t.alias_zh} (${t.tag_name})` : t.tag_name }}</span>
            <span class="opacity-60 text-[10px]">{{ Math.round(t.confidence * 100) }}%</span>
            <button
              v-if="isAdmin"
              class="ml-0.5 opacity-40 hover:opacity-100 hover:text-rose-400"
              title="永久屏蔽此错误标签"
              @click="blockTag(t.tag_name)"
            >
              <Ban class="h-3 w-3" />
            </button>
          </div>
        </div>
      </div>

      <div class="border-t border-slate-800 px-4 py-2 text-[11px] font-mono text-slate-500">
        BLAKE3: {{ detail.content_hash.slice(0, 20) }}...
      </div>
    </aside>

    <FolderPickerModal
      :open="movePickerOpen"
      :initial-path="detail.dir_path"
      title="选择要移动到的目标目录"
      @close="movePickerOpen = false"
      @select="confirmMove"
    />
  </div>
</template>
