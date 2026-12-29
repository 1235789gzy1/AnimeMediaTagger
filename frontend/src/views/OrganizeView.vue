<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { FolderOpen, Flame, Sparkles, Camera, ArrowRight, RotateCcw, Eye, Send, Tag, X, FolderTree } from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState } from '@/stores/auth'
import { formatBytes, formatRatingZh, type MediaItem } from '@/types'
import FolderPickerModal from '@/components/FolderPickerModal.vue'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)
const activeTab = ref<'transfer' | 'folder_tagger'>('transfer')

// Tab 1: Filter & Mirror Transfer
const preset = ref<'nsfw' | 'ai_leak' | 'real_photo'>('nsfw')
const sourceRoot = ref('')
const targetRoot = ref('')
const excludeDirs = ref<string[]>([])
const minNsfw = ref(0.5)
const minAi = ref(0.8)

const items = ref<MediaItem[]>([])
const total = ref(0)
const selectedIds = ref<Set<number>>(new Set())
const loading = ref(false)
const transferring = ref(false)
const previewSamples = ref<{ src: string; dst: string }[]>([])
const historyBatches = ref<any[]>([])
const message = ref('')

// Tab 2: Batch Folder Tagger Tool
const tagBaseDir = ref('')
const tagExcludeDirs = ref<string[]>([])
const tagMode = ref<'subfolder_as_tag' | 'fixed_tag'>('subfolder_as_tag')
const tagFixedName = ref('')
const tagFixedZh = ref('')
const tagPrefix = ref('source:')
const tagLevel = ref(1)
const tagCategory = ref('meta')
const tagPreview = ref<{ tag_name: string; alias_zh: string; image_count: number }[]>([])
const tagTotalImages = ref(0)
const tagBusy = ref(false)
const tagMsg = ref('')

const pickerField = ref<'source' | 'target' | 'exclude' | 'tag_base' | 'tag_exclude' | null>(null)

async function runFilter() {
  loading.value = true
  message.value = ''
  try {
    const res = await api.filterOrganize(
      {
        source_dir: sourceRoot.value,
        exclude_dirs: excludeDirs.value,
        ratings: preset.value === 'nsfw' ? ['explicit', 'questionable'] : [],
        min_nsfw_score: preset.value === 'nsfw' ? minNsfw.value : 0,
        min_ai_score: preset.value === 'ai_leak' ? minAi.value : 0,
        only_ai: preset.value === 'ai_leak',
        page: 1,
        page_size: 120,
      },
      preset.value,
    )
    items.value = res.items || []
    total.value = res.total || 0
    selectedIds.value = new Set(items.value.map((i) => i.location_id))
    previewSamples.value = []
  } finally {
    loading.value = false
  }
}

async function loadHistory() {
  try {
    const res = await api.getTransferHistory()
    historyBatches.value = res.batches || []
  } catch {
    // ignore
  }
}

function toggleItem(id: number) {
  const s = new Set(selectedIds.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  selectedIds.value = s
}

async function previewMirror() {
  if (selectedIds.value.size === 0 || !sourceRoot.value || !targetRoot.value) {
    message.value = '请先填写源根目录与镜像目标根目录，并至少勾选 1 张图片'
    return
  }
  const res = await api.previewMirrorPaths({
    location_ids: Array.from(selectedIds.value),
    source_root: sourceRoot.value,
    target_root: targetRoot.value,
  })
  previewSamples.value = res.samples || []
}

async function executeMove() {
  if (selectedIds.value.size === 0 || !sourceRoot.value || !targetRoot.value) return
  if (
    !confirm(
      `确定将选中的 ${selectedIds.value.size} 个文件镜像转移至 ${targetRoot.value} 吗？（保留原相对目录结构，数据库路径同步更新无需重打标，且支持一键撤销）`,
    )
  ) {
    return
  }
  transferring.value = true
  try {
    const res = await api.executeTransfer({
      location_ids: Array.from(selectedIds.value),
      source_root: sourceRoot.value,
      target_root: targetRoot.value,
      reason: preset.value,
      dry_run: false,
    })
    message.value = `批次 ${res.batch_id} 完成：成功转移 ${res.moved} 个，失败 ${res.failed} 个。`
    previewSamples.value = []
    await Promise.all([runFilter(), loadHistory()])
  } catch (e: any) {
    message.value = `转移失败: ${e.message}`
  } finally {
    transferring.value = false
  }
}

async function undoBatch(batchId: string) {
  if (!confirm(`确定撤销批次 ${batchId}，将所有文件安全移回原路径吗？`)) return
  try {
    const res = await api.undoTransfer(batchId)
    message.value = `撤销完成：成功还原 ${res.restored} 个文件，失败 ${res.failed} 个。`
    await Promise.all([runFilter(), loadHistory()])
  } catch (e: any) {
    message.value = `撤销失败: ${e.message}`
  }
}

async function runFolderTag(dryRun: boolean) {
  if (!tagBaseDir.value.trim()) {
    tagMsg.value = '请先选择基础目录'
    return
  }
  if (!dryRun && !confirm(`确定将预览中的 ${tagPreview.value.length} 个标签批量写入到 ${tagTotalImages.value} 张图片中吗？（将作为锁定标签保存，换模型不会被覆盖）`)) {
    return
  }
  tagBusy.value = true
  tagMsg.value = ''
  try {
    const res = await api.batchTagByFolder({
      base_dir: tagBaseDir.value.trim(),
      exclude_dirs: tagExcludeDirs.value,
      mode: tagMode.value,
      tag_name: tagFixedName.value.trim(),
      alias_zh: tagFixedZh.value.trim(),
      tag_prefix: tagPrefix.value.trim(),
      subfolder_level: tagLevel.value,
      category: tagCategory.value,
      dry_run: dryRun,
    })
    tagPreview.value = res.preview || []
    tagTotalImages.value = res.total_images ?? res.preview?.reduce((a: number, b: any) => a + b.image_count, 0) ?? 0
    tagMsg.value = dryRun
      ? `预览完成：共生成 ${res.total_tags} 个标签，覆盖 ${tagTotalImages.value} 张图片。核对无误后点「确认批量写入」。`
      : `批量打标完成！共为 ${res.total_tags} 个标签新增写入 ${res.added_links} 条锁定标签记录。`
  } catch (e: any) {
    tagMsg.value = `操作失败: ${e.message}`
  } finally {
    tagBusy.value = false
  }
}

function onPickerSelect(p: string) {
  if (pickerField.value === 'source') sourceRoot.value = p
  else if (pickerField.value === 'target') targetRoot.value = p
  else if (pickerField.value === 'exclude') {
    if (!excludeDirs.value.includes(p)) excludeDirs.value.push(p)
  } else if (pickerField.value === 'tag_base') tagBaseDir.value = p
  else if (pickerField.value === 'tag_exclude') {
    if (!tagExcludeDirs.value.includes(p)) tagExcludeDirs.value.push(p)
  }
  pickerField.value = null
}

onMounted(() => {
  loadHistory()
})
</script>

<template>
  <div class="space-y-4">
    <!-- Sub-mode Switcher -->
    <div class="flex items-center gap-2">
      <button
        class="btn text-xs"
        :class="activeTab === 'transfer' ? 'bg-indigo-600 text-white' : 'btn-secondary'"
        @click="activeTab = 'transfer'"
      >
        <Send class="h-4 w-4" /> 色图 / AI / 三次元筛选与镜像转移
      </button>
      <button
        class="btn text-xs"
        :class="activeTab === 'folder_tagger' ? 'bg-emerald-600 text-white' : 'btn-secondary'"
        @click="activeTab = 'folder_tagger'"
      >
        <FolderTree class="h-4 w-4" /> 按目录/层级批量打标小工具（如标注来源 Tag）
      </button>
    </div>

    <!-- ==================== TAB 1: FILTER & MIRROR TRANSFER ==================== -->
    <template v-if="activeTab === 'transfer'">
      <div class="card p-4 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-2">
            <button
              class="btn text-xs"
              :class="preset === 'nsfw' ? 'bg-rose-600 text-white' : 'btn-secondary'"
              @click="preset = 'nsfw'; runFilter()"
            >
              <Flame class="h-4 w-4" /> 色情图片筛选 (NSFW)
            </button>
            <button
              class="btn text-xs"
              :class="preset === 'ai_leak' ? 'bg-purple-600 text-white' : 'btn-secondary'"
              @click="preset = 'ai_leak'; runFilter()"
            >
              <Sparkles class="h-4 w-4" /> 漏网 AI 图筛选
            </button>
            <button
              class="btn text-xs"
              :class="preset === 'real_photo' ? 'bg-amber-600 text-white' : 'btn-secondary'"
              @click="preset = 'real_photo'; runFilter()"
            >
              <Camera class="h-4 w-4" /> 混入的三次元 / 实拍照片
            </button>
          </div>

          <button class="btn-secondary text-xs" @click="pickerField = 'exclude'">
            <FolderOpen class="h-3.5 w-3.5 text-rose-400" /> + 排除文件夹（如已整理好的 AI 目录）
          </button>
        </div>

        <!-- Excluded folders chips -->
        <div v-if="excludeDirs.length > 0" class="flex flex-wrap items-center gap-1.5 text-xs">
          <span class="text-slate-400">已排除目录（不参与筛选）：</span>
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

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-3 items-end">
          <div class="lg:col-span-4 space-y-1">
            <label class="text-xs text-slate-400">源根目录（例如 /mnt/pool/图片）</label>
            <div class="flex gap-1.5">
              <input v-model="sourceRoot" class="input flex-1 font-mono text-xs" placeholder="选择源根目录..." />
              <button class="btn-secondary px-2.5" @click="pickerField = 'source'">
                <FolderOpen class="h-4 w-4" />
              </button>
            </div>
          </div>

          <div class="hidden lg:flex lg:col-span-1 justify-center pb-2 text-slate-500">
            <ArrowRight class="h-5 w-5" />
          </div>

          <div class="lg:col-span-4 space-y-1">
            <label class="text-xs text-slate-400">镜像目标根目录（例如 /mnt/pool/学习资料）</label>
            <div class="flex gap-1.5">
              <input v-model="targetRoot" class="input flex-1 font-mono text-xs" placeholder="选择镜像目标根目录..." />
              <button class="btn-secondary px-2.5" @click="pickerField = 'target'">
                <FolderOpen class="h-4 w-4" />
              </button>
            </div>
          </div>

          <div class="lg:col-span-3 flex flex-wrap gap-2">
            <button class="btn-primary flex-1 text-xs" :disabled="loading" @click="runFilter">
              <Eye class="h-4 w-4" /> 筛选预览
            </button>
            <button class="btn-secondary text-xs" @click="previewMirror">预览路径</button>
            <button
              v-if="isAdmin"
              class="btn-emerald text-xs"
              :disabled="transferring || selectedIds.size === 0 || !sourceRoot || !targetRoot"
              @click="executeMove"
            >
              <Send class="h-4 w-4" /> 转移 ({{ selectedIds.size }})
            </button>
          </div>
        </div>

        <div v-if="preset === 'nsfw'" class="flex items-center gap-3 text-xs text-slate-300">
          <span>最低 NSFW 置信度：</span>
          <input v-model.number="minNsfw" type="range" min="0" max="0.95" step="0.05" class="w-40 accent-rose-500" />
          <span class="font-mono text-rose-300">{{ Math.round(minNsfw * 100) }}%</span>
          <span class="text-slate-500">示例：/图片/二次元/pixiv/a.jpg → 自动保持子目录结构转移至 /学习资料/二次元/pixiv/a.jpg</span>
        </div>
        <div v-else-if="preset === 'ai_leak'" class="flex items-center gap-3 text-xs text-slate-300">
          <span>最低 AI 评分阈值：</span>
          <input v-model.number="minAi" type="range" min="0.5" max="1" step="0.05" class="w-40 accent-purple-500" />
          <span class="font-mono text-purple-300">{{ Math.round(minAi * 100) }}%</span>
          <span class="text-slate-500">提示：点右上角「+ 排除文件夹」把专门放 AI 图的文件夹排除，就能精准只筛出漏网的 AI 图！</span>
        </div>
        <div v-else class="text-xs text-slate-400">
          通过 Danbooru 的 <code>photo_(medium) / photorealistic / cosplay</code> 标签挑出混入二次元目录的三次元实拍图片。
        </div>

        <div v-if="message" class="rounded-lg border border-emerald-700/50 bg-emerald-950/40 px-3 py-2 text-xs text-emerald-200">
          {{ message }}
        </div>

        <!-- Mirror Path Dry-Run Preview -->
        <div v-if="previewSamples.length > 0" class="rounded-lg border border-slate-700 bg-surface-950 p-3 space-y-1.5">
          <div class="text-xs font-semibold text-indigo-300">镜像目标路径预览（前 {{ previewSamples.length }} 条）</div>
          <div v-for="(s, idx) in previewSamples.slice(0, 8)" :key="idx" class="text-[11px] font-mono text-slate-300 truncate">
            <span class="text-slate-400">{{ s.src }}</span>
            <span class="mx-2 text-emerald-400">→</span>
            <span class="text-emerald-300">{{ s.dst }}</span>
          </div>
        </div>
      </div>

      <!-- Preview Selection Grid -->
      <div class="card p-4 space-y-3">
        <div class="flex items-center justify-between text-xs">
          <span class="text-slate-300">
            命中 <strong>{{ total }}</strong> 张候选（当前预览 {{ items.length }} 张，已勾选 <strong class="text-emerald-400">{{ selectedIds.size }}</strong> 张）
          </span>
          <div class="flex gap-2">
            <button class="btn-secondary py-1 text-xs" @click="selectedIds = new Set(items.map((i) => i.location_id))">全选本页</button>
            <button class="btn-secondary py-1 text-xs" @click="selectedIds = new Set()">取消全选</button>
          </div>
        </div>

        <div v-if="items.length === 0" class="py-14 text-center text-sm text-slate-500">
          点击上方「筛选预览」查看候选图片，人工核对勾选后再执行转移。
        </div>
        <div v-else class="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 xl:grid-cols-8 gap-2.5">
          <div
            v-for="item in items"
            :key="item.location_id"
            class="relative rounded-lg border overflow-hidden cursor-pointer transition-all"
            :class="selectedIds.has(item.location_id) ? 'border-emerald-500 ring-1 ring-emerald-500' : 'border-slate-800 opacity-55'"
            @click="toggleItem(item.location_id)"
          >
            <div class="aspect-[4/5] bg-surface-950">
              <img :src="item.thumb_url" loading="lazy" class="h-full w-full object-cover" />
            </div>
            <input
              type="checkbox"
              class="absolute top-2 left-2 h-4 w-4 accent-emerald-500"
              :checked="selectedIds.has(item.location_id)"
              @click.stop
              @change="toggleItem(item.location_id)"
            />
            <div class="absolute top-1.5 right-1.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-mono text-white">
              {{ preset === 'ai_leak' ? `AI ${Math.round(item.ai_score * 100)}%` : `${formatRatingZh(item.rating)} ${Math.round(item.nsfw_score * 100)}%` }}
            </div>
            <div class="p-1.5 bg-surface-900">
              <div class="truncate text-[11px] text-slate-200">{{ item.filename }}</div>
              <div class="truncate text-[10px] text-slate-500">{{ formatBytes(item.file_size) }}</div>
            </div>
          </div>
        </div>
      </div>

      <!-- Transfer History with One-Click Undo -->
      <div class="card p-4 space-y-2">
        <div class="text-sm font-semibold text-white">转移操作历史（支持一键撤销还原）</div>
        <div v-if="historyBatches.length === 0" class="text-xs text-slate-500">暂无转移记录</div>
        <div v-else class="divide-y divide-slate-800 text-xs">
          <div v-for="b in historyBatches" :key="b.batch_id" class="flex items-center justify-between py-2">
            <div class="space-y-0.5">
              <div class="font-mono text-slate-200">
                批次 {{ b.batch_id }} · 类型 {{ b.reason }} · 共 {{ b.total }} 个（已移动 {{ b.active_moved }} / 已撤销 {{ b.undone }}）
              </div>
              <div class="text-slate-500">{{ b.created_at }}</div>
            </div>
            <button
              v-if="isAdmin && b.active_moved > 0"
              class="btn-secondary text-xs py-1"
              @click="undoBatch(b.batch_id)"
            >
              <RotateCcw class="h-3.5 w-3.5" /> 一键撤销还原
            </button>
          </div>
        </div>
      </div>
    </template>

    <!-- ==================== TAB 2: BATCH FOLDER TAGGER TOOL ==================== -->
    <template v-else>
      <div class="card p-5 space-y-4 text-xs">
        <div class="space-y-1 border-b border-slate-800 pb-3">
          <div class="text-sm font-semibold text-white flex items-center gap-2">
            <Tag class="h-4 w-4 text-emerald-400" /> 按目录 / 层级文件夹名批量打标小工具（管理员专属）
          </div>
          <div class="text-slate-400">
            可将某一级文件夹名（如 <code>pixiv</code> / <code>Twitter</code> / <code>画师名</code>）自动提取为锁定标签，或给整个目录统一打一个固定来源标签。先点「预览结果」确认再写入，绝不覆盖或丢失已有标签。
          </div>
        </div>

        <div class="flex flex-wrap gap-2">
          <button
            class="btn text-xs"
            :class="tagMode === 'subfolder_as_tag' ? 'bg-emerald-600 text-white' : 'btn-secondary'"
            @click="tagMode = 'subfolder_as_tag'"
          >
            模式 A：按某一级子文件夹名自动生成 Tag
          </button>
          <button
            class="btn text-xs"
            :class="tagMode === 'fixed_tag' ? 'bg-indigo-600 text-white' : 'btn-secondary'"
            @click="tagMode = 'fixed_tag'"
          >
            模式 B：给指定目录下所有图打统一固定 Tag
          </button>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div class="space-y-1">
            <label class="text-slate-400">基础目录（例如 E:\个人\图片）</label>
            <div class="flex gap-1.5">
              <input v-model="tagBaseDir" class="input flex-1 font-mono text-xs" placeholder="选择基础目录..." />
              <button class="btn-secondary px-2.5" @click="pickerField = 'tag_base'">
                <FolderOpen class="h-4 w-4" />
              </button>
              <button class="btn-secondary text-xs" @click="pickerField = 'tag_exclude'">
                + 排除子目录
              </button>
            </div>
          </div>

          <div class="space-y-1">
            <label class="text-slate-400">标签分类</label>
            <select v-model="tagCategory" class="input w-full text-xs">
              <option value="meta">来源/元标签 (meta，推荐标注 pixiv/twitter 等来源)</option>
              <option value="artist">画师 (artist)</option>
              <option value="character">角色/OC (character)</option>
              <option value="copyright">作品 (copyright)</option>
              <option value="general">通用 (general)</option>
            </select>
          </div>

          <template v-if="tagMode === 'subfolder_as_tag'">
            <div class="space-y-1">
              <label class="text-slate-400">提取第几级子文件夹名（1 = 直接子文件夹，如 E:\图片\<b>pixiv</b>\...）</label>
              <input v-model.number="tagLevel" type="number" min="1" max="6" class="input w-full text-xs" />
            </div>
            <div class="space-y-1">
              <label class="text-slate-400">标签前缀（可选，例如填 <code>source:</code> 会生成 <code>source:pixiv</code>，留空则直接用文件夹名）</label>
              <input v-model="tagPrefix" class="input w-full font-mono text-xs" placeholder="source: 或留空" />
            </div>
          </template>

          <template v-else>
            <div class="space-y-1">
              <label class="text-slate-400">固定英文/标识标签名（如 <code>source:pixiv</code>）</label>
              <input v-model="tagFixedName" class="input w-full font-mono text-xs" placeholder="source:pixiv" />
            </div>
            <div class="space-y-1">
              <label class="text-slate-400">中文别名（可选，如 <code>来源:Pixiv</code>）</label>
              <input v-model="tagFixedZh" class="input w-full text-xs" placeholder="来源:Pixiv" />
            </div>
          </template>
        </div>

        <div v-if="tagExcludeDirs.length > 0" class="flex flex-wrap items-center gap-1.5">
          <span class="text-slate-400">排除子目录：</span>
          <span
            v-for="(ex, idx) in tagExcludeDirs"
            :key="ex"
            class="inline-flex items-center gap-1 rounded-full border border-rose-700/60 bg-rose-950/50 px-2.5 py-0.5 font-mono text-[11px] text-rose-200"
          >
            <span>{{ ex }}</span>
            <button @click="tagExcludeDirs.splice(idx, 1)"><X class="h-3 w-3" /></button>
          </span>
        </div>

        <div class="flex flex-wrap gap-2">
          <button class="btn-primary text-xs" :disabled="tagBusy || !tagBaseDir" @click="runFolderTag(true)">
            <Eye class="h-4 w-4" /> 1. 预览将生成的标签分布
          </button>
          <button
            class="btn-emerald text-xs"
            :disabled="tagBusy || tagPreview.length === 0"
            @click="runFolderTag(false)"
          >
            <Tag class="h-4 w-4" /> 2. 确认批量写入锁定标签 ({{ tagTotalImages }} 张)
          </button>
        </div>

        <div v-if="tagMsg" class="rounded-lg border border-emerald-700/50 bg-emerald-950/40 px-3 py-2 text-emerald-200">
          {{ tagMsg }}
        </div>

        <!-- Preview table -->
        <div v-if="tagPreview.length > 0" class="rounded-lg border border-slate-800 bg-surface-950 overflow-hidden">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-slate-800 text-slate-400">
              <tr>
                <th class="px-3 py-2">将写入的 Tag</th>
                <th class="px-3 py-2">中文显示名</th>
                <th class="px-3 py-2 text-right">覆盖图片数</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              <tr v-for="row in tagPreview" :key="row.tag_name">
                <td class="px-3 py-1.5 font-mono text-indigo-300">{{ row.tag_name }}</td>
                <td class="px-3 py-1.5 text-slate-300">{{ row.alias_zh || '-' }}</td>
                <td class="px-3 py-1.5 text-right font-semibold text-emerald-300">{{ row.image_count }} 张</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <FolderPickerModal
      :open="pickerField !== null"
      :title="
        pickerField === 'source'
          ? '选择源根目录'
          : pickerField === 'target'
            ? '选择镜像目标根目录'
            : pickerField === 'exclude' || pickerField === 'tag_exclude'
              ? '选择要排除的文件夹'
              : '选择基础目录'
      "
      @close="pickerField = null"
      @select="onPickerSelect"
    />
  </div>
</template>
