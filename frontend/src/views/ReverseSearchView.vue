<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref } from 'vue'
import { Upload, ScanSearch, Crop } from 'lucide-vue-next'
import { api } from '@/api/client'
import { formatBytes, type DownloadTemplate, type MediaItem } from '@/types'
import MediaViewerModal from '@/components/MediaViewerModal.vue'

const previewUrl = ref('')
const lastFile = ref<File | null>(null)
const minScore = ref(0.55)
const cropMode = ref(false)
const topK = ref(100)
const loading = ref(false)
const rebuilding = ref(false)
const searched = ref(false)
const embedderUsed = ref('')
const warningMsg = ref('')
const rawResults = ref<MediaItem[]>([])
const activeItem = ref<MediaItem | null>(null)
const templates = ref<DownloadTemplate[]>([])

// Live real-time filtering when user drags the similarity slider!
const filteredResults = computed(() =>
  rawResults.value.filter((it) => (it.similarity ?? 0) >= minScore.value),
)

async function runSearch(file: File) {
  lastFile.value = file
  previewUrl.value = URL.createObjectURL(file)
  loading.value = true
  searched.value = true
  warningMsg.value = ''
  try {
    // Query backend with a low recall floor (0.20) so dragging the slider up/down filters instantly with zero wait!
    const res = await api.reverseSearchImage(file, topK.value, 0.2, cropMode.value)
    embedderUsed.value = res.embedder || ''
    warningMsg.value = res.warning || ''
    rawResults.value = res.items || []
  } finally {
    loading.value = false
  }
}

function onCropModeChange() {
  if (lastFile.value) {
    runSearch(lastFile.value)
  }
}

async function rebuildAndRetry() {
  rebuilding.value = true
  try {
    await api.rebuildEmbeddings()
    warningMsg.value = ''
    if (lastFile.value) {
      await runSearch(lastFile.value)
    }
  } finally {
    rebuilding.value = false
  }
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files[0]) runSearch(input.files[0])
}

function onDrop(e: DragEvent) {
  e.preventDefault()
  const file = e.dataTransfer?.files?.[0]
  if (file) runSearch(file)
}

function onPaste(e: ClipboardEvent) {
  const item = Array.from(e.clipboardData?.items || []).find((i) => i.type.startsWith('image/'))
  const file = item?.getAsFile()
  if (file) runSearch(file)
}

onMounted(async () => {
  try {
    const res = await api.getSettings()
    templates.value = res.values?.download_templates || []
  } catch {
    // ignore
  }
})
onActivated(() => window.addEventListener('paste', onPaste))
onDeactivated(() => window.removeEventListener('paste', onPaste))
onUnmounted(() => window.removeEventListener('paste', onPaste))
</script>

<template>
  <div class="space-y-4">
    <div
      class="card p-8 border-dashed border-2 border-slate-700 hover:border-indigo-500 transition-colors text-center space-y-4"
      @dragover.prevent
      @drop="onDrop"
    >
      <div class="flex flex-col md:flex-row items-center justify-center gap-6">
        <div v-if="previewUrl" class="h-44 w-44 rounded-lg overflow-hidden border border-slate-700 bg-surface-950 shrink-0">
          <img :src="previewUrl" class="h-full w-full object-contain" />
        </div>
        <div class="space-y-3">
          <ScanSearch class="h-10 w-10 text-indigo-400 mx-auto" />
          <div class="text-base font-semibold text-white">
            拖拽图片到这里、点击上传，或直接按 <kbd class="rounded bg-slate-800 px-1.5 py-0.5 text-xs">Ctrl + V</kbd> 粘贴截图
          </div>
          <div class="text-xs text-slate-400">
            支持搜同图、差分图、线稿与成品；如果上传的是<strong>局部裁切截图</strong>，请勾选下方「局部裁切增强」
          </div>
          <div class="flex flex-wrap items-center justify-center gap-4 text-xs">
            <label class="btn-primary cursor-pointer">
              <Upload class="h-4 w-4" /> 选择本地图片
              <input type="file" accept="image/*" class="hidden" @change="onFileChange" />
            </label>

            <label
              class="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 cursor-pointer transition-colors"
              :class="cropMode ? 'border-emerald-500/70 bg-emerald-950/40 text-emerald-200' : 'border-slate-700 bg-surface-950 text-slate-300'"
            >
              <input v-model="cropMode" type="checkbox" class="accent-emerald-500" @change="onCropModeChange" />
              <Crop class="h-3.5 w-3.5" />
              <span>局部裁切增强（搜原图的一部分）</span>
            </label>

            <div class="flex items-center gap-2 text-slate-300">
              <span>最低相似度（实时过滤）</span>
              <input v-model.number="minScore" type="range" min="0.2" max="0.98" step="0.01" class="w-28 accent-indigo-500" />
              <span class="font-mono text-indigo-300 w-10">{{ Math.round(minScore * 100) }}%</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-if="loading" class="py-16 text-center text-slate-400">
      {{ cropMode ? '正在执行多尺度局部裁切滑窗匹配（请稍候数秒）...' : '正在提取视觉特征并检索向量库...' }}
    </div>
    <div v-else-if="warningMsg" class="card border-amber-600/60 bg-amber-950/30 p-5 text-center space-y-3">
      <div class="text-sm font-medium text-amber-200">{{ warningMsg }}</div>
      <button class="btn-primary text-xs" :disabled="rebuilding" @click="rebuildAndRetry">
        {{ rebuilding ? '正在重建视觉向量（请稍候）...' : '一键重建视觉向量并重新搜索' }}
      </button>
    </div>
    <div v-else-if="searched && filteredResults.length === 0" class="card p-8 text-center space-y-2">
      <div class="text-sm font-medium text-slate-300">
        未找到相似度 ≥ {{ Math.round(minScore * 100) }}% 的图片（召回池共 {{ rawResults.length }} 条）
      </div>
      <div class="text-xs text-slate-500">
        当前引擎：<code>{{ embedderUsed }}</code> · 可向左拖动「最低相似度」滑块实时放宽，或勾选上方「局部裁切增强」再试。
      </div>
    </div>
    <div v-else-if="filteredResults.length > 0" class="space-y-2">
      <div class="text-xs text-slate-400">
        引擎：<code class="text-indigo-300">{{ embedderUsed }}</code> · 显示 {{ filteredResults.length }} / {{ rawResults.length }} 条相似结果
      </div>
      <div class="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 xl:grid-cols-6 gap-3">
        <div
          v-for="item in filteredResults"
          :key="item.location_id"
          class="card overflow-hidden cursor-pointer hover:border-indigo-500/70"
          @click="activeItem = item"
        >
          <div class="relative aspect-[4/5] bg-surface-950">
            <img :src="item.thumb_url" class="h-full w-full object-cover" />
            <div class="absolute top-1.5 right-1.5 rounded bg-indigo-600/95 px-2 py-0.5 text-xs font-bold text-white">
              {{ Math.round((item.similarity || 0) * 100) }}%
            </div>
          </div>
          <div class="p-2 text-xs">
            <div class="truncate text-slate-200">{{ item.filename }}</div>
            <div class="truncate text-[10px] text-slate-500 font-mono">
              {{ item.width }}×{{ item.height }} · {{ formatBytes(item.file_size) }}
            </div>
          </div>
        </div>
      </div>
    </div>

    <MediaViewerModal
      :item="activeItem"
      :items="filteredResults"
      :templates="templates"
      @close="activeItem = null"
      @select="(it) => { activeItem = it }"
    />
  </div>
</template>
