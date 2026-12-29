<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight, Flame, ShieldAlert, X, Pencil, ArrowLeftRight, Check } from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState } from '@/stores/auth'
import { formatBytes, type DedupGroup } from '@/types'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)

const props = defineProps<{
  open: boolean
  groups: DedupGroup[]
  initialGroupIdx: number
  initialItemIdx: number
  markedIds: Set<number>
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'toggle-mark', locationId: number): void
  (e: 'renamed'): void
}>()

const groupIdx = ref(0)
const itemIdx = ref(0)
const showHeatmap = ref(false)
const heatmapMode = ref<'pixel' | 'structural'>('pixel')
const heatmapOpacity = ref(0.72)

// Inline rename & swap state
const renaming = ref(false)
const renameText = ref('')
const opMsg = ref('')
const busy = ref(false)
let pushedHistory = false

function closeModal(fromPopstate = false) {
  renaming.value = false
  if (pushedHistory && !fromPopstate) {
    pushedHistory = false
    window.history.back()
  } else {
    pushedHistory = false
  }
  emit('close')
}

watch(
  () => [props.open, props.initialGroupIdx, props.initialItemIdx] as const,
  ([isOpen, gIdx, iIdx], prev) => {
    if (isOpen) {
      groupIdx.value = Math.max(0, Math.min(gIdx, props.groups.length - 1))
      itemIdx.value = Math.max(0, iIdx)
      renaming.value = false
      opMsg.value = ''
      if (!prev?.[0]) {
        window.history.pushState({ amtModal: 'dedupCompare' }, '')
        pushedHistory = true
      }
    } else if (pushedHistory) {
      pushedHistory = false
    }
  },
  { immediate: true },
)

const currentGroup = computed(() => props.groups[groupIdx.value] || null)
const currentItem = computed(() => currentGroup.value?.items[itemIdx.value] || null)

const refItem = computed(() => {
  const items = currentGroup.value?.items || []
  if (items.length < 2) return null
  return itemIdx.value === 0 ? items[1] : items[0]
})

const heatmapUrl = computed(() => {
  if (!showHeatmap.value || !currentItem.value || !refItem.value) return ''
  return `/api/dedup/diff-heatmap?loc_a=${currentItem.value.location_id}&loc_b=${refItem.value.location_id}&mode=${heatmapMode.value}`
})

function prevGroup() {
  if (groupIdx.value > 0) {
    groupIdx.value--
    itemIdx.value = 0
    renaming.value = false
  }
}

function nextGroup() {
  if (groupIdx.value < props.groups.length - 1) {
    groupIdx.value++
    itemIdx.value = 0
    renaming.value = false
  }
}

function prevItem() {
  if (!currentGroup.value) return
  renaming.value = false
  if (itemIdx.value > 0) itemIdx.value--
  else itemIdx.value = currentGroup.value.items.length - 1
}

function nextItem() {
  if (!currentGroup.value) return
  renaming.value = false
  if (itemIdx.value < currentGroup.value.items.length - 1) itemIdx.value++
  else itemIdx.value = 0
}

function startRename() {
  if (!currentItem.value) return
  renameText.value = currentItem.value.filename
  renaming.value = true
  opMsg.value = ''
}

async function confirmRename() {
  if (!currentItem.value || !renameText.value.trim()) return
  busy.value = true
  try {
    const res = await api.renameItem(currentItem.value.location_id, renameText.value.trim())
    currentItem.value.filename = res.filename
    currentItem.value.file_path = res.file_path
    currentItem.value.ext = res.ext
    renaming.value = false
    opMsg.value = `已重命名为 ${res.filename}`
    emit('renamed')
  } catch (e: any) {
    opMsg.value = `重命名失败: ${e.message}`
  } finally {
    busy.value = false
  }
}

async function swapWithRef() {
  if (!currentItem.value || !refItem.value) return
  busy.value = true
  try {
    const res = await api.swapFilenames(currentItem.value.location_id, refItem.value.location_id, true)
    currentItem.value.filename = res.a.filename
    currentItem.value.file_path = res.a.file_path
    refItem.value.filename = res.b.filename
    refItem.value.file_path = res.b.file_path
    opMsg.value = `已互换文件名：${res.a.filename} ↔ ${res.b.filename}`
    emit('renamed')
  } catch (e: any) {
    opMsg.value = `互换失败: ${e.message}`
  } finally {
    busy.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (!props.open) return
  const tag = (e.target as HTMLElement)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA') {
    if (e.key === 'Escape') renaming.value = false
    return
  }
  if (e.key === 'Escape') {
    closeModal(false)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    prevItem()
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    nextItem()
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    prevGroup()
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    nextGroup()
  } else if (e.key === ' ') {
    e.preventDefault()
    if (currentItem.value) emit('toggle-mark', currentItem.value.location_id)
  } else if (e.key.toLowerCase() === 'd') {
    e.preventDefault()
    showHeatmap.value = !showHeatmap.value
  } else if (e.key === 'F2') {
    e.preventDefault()
    startRename()
  }
}

function onPopstate() {
  if (props.open && pushedHistory) closeModal(true)
}

function onMouseUp(e: MouseEvent) {
  if (props.open && e.button === 3) {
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
</script>

<template>
  <div v-if="open && currentGroup && currentItem" class="fixed inset-0 z-50 flex flex-col bg-[#141417] text-slate-100 select-none">
    <!-- Top Control Bar -->
    <div class="flex flex-wrap items-center justify-between border-b border-slate-800 bg-[#1b1c20] px-4 py-2 gap-3">
      <div class="flex items-center gap-3 min-w-0 flex-1">
        <input
          type="checkbox"
          class="h-4 w-4 accent-rose-500 cursor-pointer shrink-0"
          :checked="markedIds.has(currentItem.location_id)"
          @change="emit('toggle-mark', currentItem.location_id)"
        />
        <div class="min-w-0 flex-1">
          <div v-if="renaming" class="flex items-center gap-1.5 max-w-md">
            <input
              v-model="renameText"
              class="input flex-1 py-0.5 text-xs font-mono"
              @keyup.enter="confirmRename"
              @keyup.esc="renaming = false"
            />
            <button class="btn-emerald py-0.5 px-2 text-xs" :disabled="busy" @click="confirmRename">
              <Check class="h-3.5 w-3.5" />
            </button>
            <button class="btn-secondary py-0.5 px-2 text-xs" @click="renaming = false">
              <X class="h-3.5 w-3.5" />
            </button>
          </div>
          <div v-else class="flex items-center gap-2">
            <span class="font-semibold text-sm truncate text-white">{{ currentItem.filename }}</span>
            <button v-if="isAdmin" class="btn-secondary py-0.5 px-2 text-[11px]" title="重命名 (F2)" @click="startRename">
              <Pencil class="h-3 w-3" /> 重命名
            </button>
            <button
              v-if="isAdmin && refItem"
              class="btn-secondary py-0.5 px-2 text-[11px]"
              :disabled="busy"
              :title="`与「${refItem.filename}」互换文件名（保留各自真实扩展名）`"
              @click="swapWithRef"
            >
              <ArrowLeftRight class="h-3 w-3 text-indigo-400" /> 与参考图互换名
            </button>
            <span
              v-if="currentItem.is_protected"
              class="inline-flex items-center gap-1 rounded bg-amber-950 border border-amber-600/50 px-1.5 py-0.5 text-[11px] text-amber-300"
            >
              <ShieldAlert class="h-3 w-3" /> 受保护目录
            </span>
          </div>
          <div class="text-xs font-mono text-slate-400 truncate">
            {{ currentItem.dir_path }}
            <span v-if="opMsg" class="ml-3 text-emerald-300 font-sans">{{ opMsg }}</span>
          </div>
        </div>
      </div>

      <!-- Diff Heatmap Controls + Group Switcher -->
      <div class="flex items-center gap-2.5 shrink-0">
        <div class="flex items-center gap-2 rounded-lg border border-slate-700 bg-surface-900 px-2.5 py-1">
          <button
            class="flex items-center gap-1 text-xs font-medium"
            :class="showHeatmap ? 'text-orange-400' : 'text-slate-300 hover:text-white'"
            @click="showHeatmap = !showHeatmap"
            title="快捷键 D：叠加两张图的差异热点图"
          >
            <Flame class="h-4 w-4" />
            差异热点图 (D)
          </button>
          <template v-if="showHeatmap">
            <select v-model="heatmapMode" class="rounded bg-surface-800 border border-slate-700 px-1.5 py-0.5 text-xs">
              <option value="pixel">像素差分</option>
              <option value="structural">线稿结构</option>
            </select>
            <input
              v-model.number="heatmapOpacity"
              type="range"
              min="0.15"
              max="1"
              step="0.05"
              class="w-20 accent-orange-500"
            />
          </template>
        </div>

        <div class="flex items-center gap-1 text-xs font-mono">
          <span class="rounded bg-slate-100 px-2 py-0.5 font-semibold text-slate-900">
            {{ formatBytes(currentItem.file_size) }}
          </span>
          <span class="rounded bg-sky-600 px-2 py-0.5 font-semibold text-white">
            {{ currentItem.width }}×{{ currentItem.height }}
          </span>
          <span class="rounded bg-orange-600 px-2 py-0.5 font-semibold uppercase text-white">
            {{ currentItem.ext }}
          </span>
        </div>

        <div class="flex items-center rounded-lg bg-emerald-700 text-white overflow-hidden">
          <button class="px-2 py-1 hover:bg-emerald-600 disabled:opacity-40" :disabled="groupIdx === 0" @click="prevGroup">
            <ChevronLeft class="h-4 w-4" />
          </button>
          <span class="px-3 text-xs font-semibold">
            组别 {{ currentGroup.group_id }} / {{ groups.length }}
          </span>
          <button
            class="px-2 py-1 hover:bg-emerald-600 disabled:opacity-40"
            :disabled="groupIdx === groups.length - 1"
            @click="nextGroup"
          >
            <ChevronRight class="h-4 w-4" />
          </button>
        </div>

        <button class="rounded-lg p-1.5 text-slate-400 hover:bg-surface-800 hover:text-white" @click="closeModal(false)">
          <X class="h-5 w-5" />
        </button>
      </div>
    </div>

    <!-- Main Split: Fixed Center Compare Canvas (click blank area to close!) + Right Thumbnail Strip -->
    <div class="flex-1 flex overflow-hidden">
      <div
        class="relative flex-1 flex items-center justify-center bg-[#18191d] p-4 overflow-hidden cursor-zoom-out"
        @click.self="closeModal(false)"
      >
        <div class="relative inline-flex items-center justify-center max-h-full max-w-full cursor-default" @click.stop>
          <img
            :src="currentItem.raw_url"
            :alt="currentItem.filename"
            class="max-h-[calc(100vh-110px)] max-w-full object-contain shadow-2xl"
          />
          <img
            v-if="showHeatmap && heatmapUrl"
            :src="heatmapUrl"
            alt="差异热点图"
            class="pointer-events-none absolute inset-0 h-full w-full object-contain mix-blend-screen"
            :style="{ opacity: heatmapOpacity }"
          />
          <div
            v-if="markedIds.has(currentItem.location_id)"
            class="absolute top-3 left-3 rounded-md bg-rose-600/90 px-3 py-1 text-xs font-bold text-white shadow-lg"
          >
            已标记删除 (按 Space 取消)
          </div>
        </div>
      </div>

      <!-- Right Thumbnail Strip -->
      <aside class="w-60 shrink-0 border-l border-slate-800 bg-[#121317] overflow-y-auto p-2 space-y-2.5">
        <div
          v-for="(item, idx) in currentGroup.items"
          :key="item.location_id"
          class="relative rounded-lg border-2 p-1.5 cursor-pointer transition-all"
          :class="[
            idx === itemIdx ? 'border-indigo-400 bg-indigo-950/30' : 'border-slate-800 bg-surface-900 hover:border-slate-600',
            markedIds.has(item.location_id) ? 'bg-rose-950/60' : '',
          ]"
          @click="itemIdx = idx; renaming = false"
        >
          <div class="flex items-center justify-between gap-1 mb-1 text-[10px] font-mono">
            <input
              type="checkbox"
              class="h-3.5 w-3.5 accent-rose-500"
              :checked="markedIds.has(item.location_id)"
              @click.stop
              @change="emit('toggle-mark', item.location_id)"
            />
            <span class="rounded bg-slate-200 px-1 text-slate-900 font-semibold">{{ formatBytes(item.file_size) }}</span>
            <span class="rounded bg-sky-600 px-1 text-white">{{ item.width }}×{{ item.height }}</span>
            <span class="rounded bg-orange-600 px-1 text-white uppercase">{{ item.ext }}</span>
          </div>

          <div class="relative aspect-[3/4] w-full overflow-hidden rounded bg-black/40 flex items-center justify-center">
            <img :src="item.thumb_url" :alt="item.filename" class="max-h-full max-w-full object-contain" />
            <svg
              v-if="markedIds.has(item.location_id)"
              viewBox="0 0 100 100"
              class="pointer-events-none absolute inset-0 h-full w-full bg-rose-700/45"
              preserveAspectRatio="none"
            >
              <line x1="6" y1="6" x2="94" y2="94" stroke="white" stroke-width="6" stroke-linecap="round" />
              <line x1="94" y1="6" x2="6" y2="94" stroke="white" stroke-width="6" stroke-linecap="round" />
              <line x1="6" y1="6" x2="94" y2="94" stroke="#ef4444" stroke-width="2.5" stroke-linecap="round" />
              <line x1="94" y1="6" x2="6" y2="94" stroke="#ef4444" stroke-width="2.5" stroke-linecap="round" />
            </svg>
          </div>
          <div class="mt-1 truncate text-[11px] text-slate-300" :title="item.filename">{{ item.filename }}</div>
        </div>
      </aside>
    </div>

    <!-- Bottom Shortcut Hints -->
    <div class="flex items-center justify-between border-t border-slate-800 bg-[#1b1c20] px-4 py-1.5 text-xs text-slate-400">
      <div class="flex flex-wrap items-center gap-3">
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">↑ / ↓</kbd> 同组找茬</span>
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">← / →</kbd> 切组</span>
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">Space</kbd> 标删</span>
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">D</kbd> 热点图</span>
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">F2</kbd> 重命名</span>
        <span><kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">Esc / 侧键 / 点空白</kbd> 关闭</span>
      </div>
      <div>相似度: {{ Math.round((currentGroup.avg_similarity || 1) * 100) }}% · 同组第 {{ itemIdx + 1 }} / {{ currentGroup.items.length }} 张</div>
    </div>
  </div>
</template>
