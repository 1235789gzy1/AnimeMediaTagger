<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  Cpu,
  Play,
  Pause,
  RotateCcw,
  Trash2,
  Download,
  CheckCircle2,
  Server,
  Sparkles,
  FolderOpen,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import type { ModelItem, WorkerNodeItem } from '@/types'
import FolderPickerModal from '@/components/FolderPickerModal.vue'

const stats = ref<any>(null)
const workers = ref<WorkerNodeItem[]>([])
const models = ref<ModelItem[]>([])
const settingsVals = ref<any>({})
const aiDetectStatus = ref<any>({ running: false, processed: 0, total: 0, detected_ai: 0, message: '' })
const rebuildingEmb = ref(false)
const customOcModels = ref<any[]>([])
const ocCandidates = ref<any[]>([])
const ocForm = ref({ tag_name: '', alias_zh: '', category: 'character', threshold: 0.75 })
const ocBusy = ref(false)
const msg = ref('')

const modelGroups = [
  {
    role: 'tagger',
    badge: '槽位 ①',
    title: '主力打标模型（角色 / 服装 / NSFW / 兼任三次元实拍识别）',
    accent: 'border-indigo-500/40 bg-indigo-950/15',
    badgeClass: 'bg-indigo-600 text-white',
    desc: '新图入库时的核心打标模型；其内置的 photo_(medium) / cosplay 标签可直接用来挑出混入的三次元实拍照片。',
  },
  {
    role: 'embedder',
    badge: '槽位 ②',
    title: '视觉查重与以图搜图模型（线稿-半成品-成品结构向量）',
    accent: 'border-sky-500/40 bg-sky-950/15',
    badgeClass: 'bg-sky-600 text-white',
    desc: '与主力打标同时生效，专门提取构图与边缘向量，驱动「相似查重」和「以图搜图」。',
  },
  {
    role: 'ai_detector',
    badge: '槽位 ③',
    title: 'AI 生成图鉴别模型（元数据 + 二次元视觉鉴图双保险）',
    accent: 'border-purple-500/40 bg-purple-950/15',
    badgeClass: 'bg-purple-600 text-white',
    desc: '与前两个槽位同时生效！启用视觉模型后，即使 Pixiv 抹掉了 PNG 元数据也能精准打上 AI 评分与角标。',
  },
]

// Partial Retag / Multi-Slot Backfill form
const retagModelId = ref('wd-vit-tagger-v3')
const retagDir = ref('')
const retagStrategy = ref<'overwrite_keep_manual' | 'cross_validate'>('cross_validate')
const retagOnlyUntagged = ref(true)
const pickerOpen = ref(false)

const selectedRetagModel = computed(() => models.value.find((m) => m.id === retagModelId.value) || null)

// Add custom ONNX model form
const showAddModel = ref(false)
const customModel = ref({
  id: '',
  name: '',
  role: 'tagger',
  repo_id: '',
  model_filename: 'model.onnx',
  tags_filename: 'selected_tags.csv',
  input_size: 448,
  description: '',
})

let timer: number | undefined

async function loadAll(includeSettings = false) {
  const [st, wk, md, aid, oc] = await Promise.all([
    api.getTaskStats(),
    api.listWorkers(),
    api.listModels(),
    api.getAiDetectStatus(),
    api.listCustomOc(),
  ])
  stats.value = st
  workers.value = wk.workers || []
  models.value = md.models || []
  aiDetectStatus.value = aid || aiDetectStatus.value
  customOcModels.value = oc.models || []
  ocCandidates.value = oc.candidates || []
  if (includeSettings || Object.keys(settingsVals.value).length === 0) {
    const cfg = await api.getSettings()
    settingsVals.value = cfg.values || {}
  }
}

async function trainOc(
  tagName: string,
  aliasZh = '',
  category = 'character',
  threshold = 0.75,
  includeAiPositives = false,
) {
  if (!tagName.trim()) return
  if (
    includeAiPositives &&
    !confirm(`将把「${aliasZh || tagName}」下所有手动标注 + AI自动补标（且未被你屏蔽）的图片全部作为正样本重训。\n\n请确认你已先把误标的图点过屏蔽（⊘），继续吗？`)
  ) {
    return
  }
  ocBusy.value = true
  try {
    const res = await api.trainCustomOc({
      tag_name: tagName.trim(),
      alias_zh: aliasZh.trim(),
      category,
      threshold,
      include_ai_positives: includeAiPositives,
    })
    msg.value = `OC 小模型「${res.alias_zh || res.tag_name}」1 秒训练完成！正样本 ${res.positive_count} 张（均分 ${Math.round(res.pos_avg_score * 100)}% vs 负样本 ${Math.round(res.neg_avg_score * 100)}%）`
    ocForm.value = { tag_name: '', alias_zh: '', category: 'character', threshold: 0.75 }
    await loadAll(false)
  } catch (e: any) {
    msg.value = `训练失败: ${e.message}`
  } finally {
    ocBusy.value = false
  }
}

async function scanOcLibrary(m: any) {
  ocBusy.value = true
  try {
    const res = await api.scanLibraryWithOc(m.id)
    msg.value = `毫秒级全库扫描完成：共扫描 ${res.scanned} 张向量，自动为 ${res.tagged} 张图打上了「${m.alias_zh || m.tag_name}」标签！`
  } catch (e: any) {
    msg.value = `扫描失败: ${e.message}`
  } finally {
    ocBusy.value = false
  }
}

async function toggleOc(m: any, patch: any) {
  try {
    await api.updateCustomOc(m.id, patch)
    await loadAll()
  } catch (e: any) {
    msg.value = e.message
  }
}

async function removeOc(m: any) {
  if (!confirm(`确定删除自定义 OC 模型「${m.alias_zh || m.tag_name}」及其自动预测的标签吗？（你手动锁定的样本标签会被保留）`)) return
  try {
    await api.deleteCustomOc(m.id, true)
    await loadAll()
  } catch (e: any) {
    msg.value = e.message
  }
}

async function triggerAiBackfill() {
  try {
    const res = await api.runAiDetect(true)
    msg.value = res.message || '已开始后台 AI 鉴图'
    await loadAll()
  } catch (e: any) {
    msg.value = e.message || '启动失败'
  }
}

async function triggerRebuildEmb() {
  rebuildingEmb.value = true
  try {
    const res = await api.rebuildEmbeddings()
    msg.value = `已使用「${res.embedder}」重建 ${res.updated} 张图的视觉向量（无需重新打标）`
  } finally {
    rebuildingEmb.value = false
  }
}

async function toggleQueuePause() {
  if (stats.value?.paused) await api.resumeQueue()
  else await api.pauseQueue()
  await loadAll()
}

async function saveLocalCompute() {
  try {
    const res = await api.saveSettings({
      local_cpu_enabled: settingsVals.value.local_cpu_enabled,
      local_infer_device: settingsVals.value.local_infer_device || 'auto',
      local_cpu_threads: Number(settingsVals.value.local_cpu_threads || 4),
      local_batch_size: Number(settingsVals.value.local_batch_size || 4),
      local_gpu_mem_limit_mb: Number(settingsVals.value.local_gpu_mem_limit_mb || 0),
    })
    if (res?.values) settingsVals.value = res.values
    msg.value = `本机计算设置已保存（批量=${settingsVals.value.local_batch_size}张/批，CPU线程=${settingsVals.value.local_cpu_threads}，下一批任务起立即生效）`
    await loadAll(false)
  } catch (e: any) {
    msg.value = `保存失败：${e.message || '请先登录管理员账号'}`
    await loadAll(true)
  }
}

async function updateWorker(w: WorkerNodeItem, patch: any) {
  await api.updateWorkerControl(w.worker_id, patch)
  await loadAll()
}

async function downloadModel(m: ModelItem) {
  const res = await api.downloadModel(m.id)
  msg.value = res.message || '已开始下载'
  await loadAll()
}

async function setDefault(m: ModelItem) {
  await api.setDefaultModel(m.id)
  msg.value = `已将「${m.name}」设为默认 ${m.role}`
  await loadAll()
}

async function submitCustomModel() {
  if (!customModel.value.id.trim() || !customModel.value.name.trim()) return
  await api.createModel(customModel.value)
  showAddModel.value = false
  customModel.value = { id: '', name: '', role: 'tagger', repo_id: '', model_filename: 'model.onnx', tags_filename: 'selected_tags.csv', input_size: 448, description: '' }
  await loadAll()
}

async function runPartialRetag() {
  const m = selectedRetagModel.value
  try {
    if (m?.role === 'ai_detector') {
      const res = await api.runAiDetect(retagOnlyUntagged.value, m.id, retagDir.value.trim())
      msg.value = res.message || '已启动 AI 视觉鉴图补跑'
      await loadAll()
      return
    }
    if (m?.role === 'embedder') {
      rebuildingEmb.value = true
      try {
        const res = await api.rebuildEmbeddings(m.id, retagDir.value.trim())
        msg.value = `向量补跑完成：已使用「${res.embedder}」更新 ${res.updated} 张图`
      } finally {
        rebuildingEmb.value = false
      }
      return
    }
    const res = await api.triggerRetag({
      model_id: retagModelId.value,
      dir_prefix: retagDir.value,
      only_untagged_by_model: retagOnlyUntagged.value,
      merge_strategy: retagStrategy.value,
    })
    msg.value = `已入队 ${res.enqueued} 张图片，使用模型 ${res.model_id}（融合策略：${res.merge_strategy}）`
    await loadAll()
  } catch (e: any) {
    msg.value = `补跑失败: ${e.message}`
  }
}

async function runGc(forceAll = false) {
  const res = await api.triggerOrphanGc(forceAll)
  msg.value = `孤立缓存清理完成：共清理 ${res.purged} 条僵尸记录（保留窗口 ${res.retention_days} 天）`
  await loadAll()
}

onMounted(() => {
  loadAll(true)
  timer = window.setInterval(() => loadAll(false), 4000)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="space-y-4">
    <div
      v-if="msg"
      class="fixed top-16 left-1/2 -translate-x-1/2 z-50 w-[min(92vw,42rem)] flex items-center justify-between gap-3 rounded-xl border border-emerald-500/60 bg-emerald-950/95 px-4 py-2.5 text-xs text-emerald-100 shadow-2xl backdrop-blur-md"
    >
      <span>{{ msg }}</span>
      <button class="shrink-0 text-emerald-300/80 hover:text-white px-1" title="关闭提示" @click="msg = ''">✕</button>
    </div>

    <!-- Queue Overview Cards -->
    <div class="grid grid-cols-2 md:grid-cols-5 gap-3" v-if="stats">
      <div class="card p-3.5">
        <div class="text-xs text-slate-400">已打标 / 总图库</div>
        <div class="mt-1 text-xl font-bold text-white">{{ stats.tagged_media }} / {{ stats.total_media }}</div>
      </div>
      <div class="card p-3.5">
        <div class="text-xs text-slate-400">待处理队列</div>
        <div class="mt-1 text-xl font-bold text-indigo-400">{{ stats.queued }}</div>
      </div>
      <div class="card p-3.5">
        <div class="text-xs text-slate-400">正在推理中</div>
        <div class="mt-1 text-xl font-bold text-emerald-400">{{ stats.leased }}</div>
      </div>
      <div class="card p-3.5">
        <div class="text-xs text-slate-400">失败任务</div>
        <div class="mt-1 text-xl font-bold text-rose-400">{{ stats.failed }}</div>
      </div>
      <div class="card p-3.5">
        <div class="text-xs text-slate-400">孤立待回收缓存</div>
        <div class="mt-1 text-xl font-bold text-amber-400">{{ stats.orphaned_cache_count }}</div>
      </div>
    </div>

    <!-- Queue Controls & Local Compute (CPU / iGPU / Discrete GPU) -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div class="card p-4 space-y-3">
        <div class="flex items-center justify-between gap-2">
          <div class="font-semibold text-sm text-white flex items-center gap-2">
            <Cpu class="h-4 w-4 text-indigo-400" /> 主节点任务调度 & 本机推理加速（CPU / 核显 / 独显）
          </div>
          <span class="text-xs text-slate-400 truncate max-w-[260px]" :title="stats?.local_status">
            {{ stats?.local_status }}
            <strong v-if="stats?.local_speed_ips > 0" class="ml-1 text-emerald-400">({{ stats.local_speed_ips }} 张/秒)</strong>
          </span>
        </div>

        <div class="flex flex-wrap gap-2">
          <button class="btn-primary text-xs" @click="toggleQueuePause">
            <component :is="stats?.paused ? Play : Pause" class="h-3.5 w-3.5" />
            {{ stats?.paused ? '恢复全部队列' : '暂停全部队列' }}
          </button>
          <button class="btn-secondary text-xs" @click="api.enqueuePending().then(loadAll)">补全未打标入队</button>
          <button class="btn-secondary text-xs" @click="api.retryFailed().then(loadAll)">
            <RotateCcw class="h-3.5 w-3.5" /> 重试失败任务
          </button>
          <button class="btn-secondary text-xs" @click="runGc(false)">
            <Trash2 class="h-3.5 w-3.5" /> 清理超期孤立缓存
          </button>
        </div>

        <div class="space-y-2.5 border-t border-slate-800 pt-3 text-xs">
          <div class="flex flex-wrap items-center gap-3">
            <label class="inline-flex items-center gap-2 cursor-pointer">
              <input v-model="settingsVals.local_cpu_enabled" type="checkbox" class="accent-indigo-500" @change="saveLocalCompute" />
              启用本机推理
            </label>

            <div class="flex items-center gap-1.5">
              <span class="text-slate-400">推理设备：</span>
              <select
                v-model="settingsVals.local_infer_device"
                class="input py-1 text-xs"
                @change="saveLocalCompute"
              >
                <option value="auto">自动优先（CUDA → DirectML → OpenVINO → CPU）</option>
                <option value="cuda">NVIDIA CUDA 独显</option>
                <option value="directml">Windows DirectML（独显 / Intel & AMD 核显）</option>
                <option value="openvino_gpu">Intel OpenVINO GPU（核显 / Arc 独显）</option>
                <option value="openvino_cpu">Intel OpenVINO CPU 加速</option>
                <option value="cpu">纯 CPU（限线程防卡顿）</option>
              </select>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-4">
            <div class="flex items-center gap-1.5" title="一次同时送入推理的图片数，直接决定上方「正在推理中」的数量">
              <span class="text-slate-400">推理批量(Batch/并发张数)：</span>
              <input
                v-model.number="settingsVals.local_batch_size"
                type="number"
                min="1"
                max="32"
                class="input py-0.5 px-2 w-16 text-xs font-mono"
                @change="saveLocalCompute"
              />
            </div>

            <div class="flex items-center gap-2" title="控制单次 CPU 算子线程数与读图解码并发，不直接改变并发张数">
              <span class="text-slate-400">CPU 线程上限(算子/解码)：</span>
              <input
                v-model.number="settingsVals.local_cpu_threads"
                type="range"
                min="1"
                max="16"
                class="w-24 accent-indigo-500"
                @change="saveLocalCompute"
              />
              <span class="font-mono text-indigo-300">{{ settingsVals.local_cpu_threads || 4 }} 线程</span>
            </div>

            <div class="flex items-center gap-1.5">
              <span class="text-slate-400">CUDA 显存上限(MB, 0不限)：</span>
              <input
                v-model.number="settingsVals.local_gpu_mem_limit_mb"
                type="number"
                min="0"
                step="512"
                class="input py-0.5 px-2 w-20 text-xs font-mono"
                @change="saveLocalCompute"
              />
            </div>
          </div>

          <!-- Detected ONNX Runtime Providers & FFmpeg HW Decode -->
          <div v-if="stats?.device_info" class="rounded-lg bg-surface-950 border border-slate-800 px-2.5 py-1.5 text-[11px] text-slate-400 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span>AI 推理后端：</span>
              <span
                v-for="p in stats.device_info.available_providers"
                :key="p"
                class="rounded px-1.5 py-0.5 font-mono"
                :class="p === 'CPUExecutionProvider' ? 'bg-slate-800 text-slate-300' : 'bg-emerald-950 text-emerald-300 border border-emerald-700/50'"
              >
                {{ p }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <span>FFmpeg 视频硬解：</span>
              <span
                v-if="stats.device_info.ffmpeg_available"
                class="rounded px-1.5 py-0.5 font-mono"
                :class="stats.device_info.ffmpeg_hwaccel_primary === 'cpu' ? 'bg-slate-800 text-slate-300' : 'bg-sky-950 text-sky-300 border border-sky-700/50'"
              >
                {{ (stats.device_info.ffmpeg_hwaccel_plan || ['cpu']).join(' → ') }}
              </span>
              <span v-else class="text-amber-300">未检测到 ffmpeg</span>
              <span v-if="stats.device_info.ffmpeg_last_used" class="text-slate-500">
                (上次实际使用: <code class="text-emerald-300">{{ stats.device_info.ffmpeg_last_used }}</code>)
              </span>
            </div>
            <div
              v-if="!stats.device_info.has_cuda && !stats.device_info.has_directml && !stats.device_info.has_openvino"
              class="text-amber-300/90"
            >
              提示：当前安装的是纯 CPU 版 onnxruntime。Windows 测试如需启用独显/核显，请在虚拟环境中安装 <code>onnxruntime-directml</code>（免装 CUDA）或 <code>onnxruntime-gpu</code>。
            </div>
          </div>
        </div>
      </div>

      <!-- LAN GPU Accelerated Workers -->
      <div class="card p-4 space-y-3">
        <div class="flex items-center justify-between">
          <div class="font-semibold text-sm text-white flex items-center gap-2">
            <Server class="h-4 w-4 text-emerald-400" /> 局域网 GPU 加速节点（远程限流控制）
          </div>
          <span class="text-xs text-slate-400">向量引擎: {{ stats?.vector_backend }}</span>
        </div>

        <div v-if="workers.length === 0" class="rounded-lg border border-slate-800 bg-surface-950 p-3 text-xs text-slate-400 space-y-1">
          <div>当前尚无局域网 GPU 节点接入。</div>
          <div class="font-mono text-[11px] text-slate-500">
            在局域网独显 PC 上进入 worker 目录运行：python worker.py --server http://你的NAS_IP:8788
          </div>
        </div>
        <div v-else class="space-y-2.5">
          <div
            v-for="w in workers"
            :key="w.worker_id"
            class="rounded-lg border border-slate-800 bg-surface-950 p-3 space-y-2 text-xs"
          >
            <div class="flex items-center justify-between">
              <div>
                <span class="inline-block h-2 w-2 rounded-full mr-1.5" :class="w.status === 'online' ? 'bg-emerald-400' : w.status === 'paused' ? 'bg-amber-400' : 'bg-slate-600'" />
                <span class="font-semibold text-white">{{ w.name }}</span>
                <span class="ml-2 text-slate-400">{{ w.gpu_name }} ({{ w.device_type }})</span>
              </div>
              <button
                class="btn py-0.5 px-2 text-xs"
                :class="w.paused ? 'btn-emerald' : 'btn-secondary'"
                @click="updateWorker(w, { paused: !w.paused })"
              >
                {{ w.paused ? '恢复' : '暂停' }}
              </button>
            </div>
            <div class="flex flex-wrap items-center gap-4 text-[11px] text-slate-400">
              <span>速度 <strong class="text-emerald-300">{{ w.current_speed_ips }} 张/秒</strong></span>
              <span>累计 {{ w.processed_count }} 张</span>
              <label class="flex items-center gap-1">
                批量:
                <input
                  type="number"
                  min="1"
                  max="32"
                  class="input py-0.5 px-1.5 w-14 text-xs"
                  :value="w.max_batch_size"
                  @change="(e: any) => updateWorker(w, { max_batch_size: Number(e.target.value) })"
                />
              </label>
              <label class="flex items-center gap-1">
                限流休眠(ms):
                <input
                  type="number"
                  min="0"
                  max="5000"
                  step="50"
                  class="input py-0.5 px-1.5 w-16 text-xs"
                  :value="w.throttle_ms"
                  @change="(e: any) => updateWorker(w, { throttle_ms: Number(e.target.value) })"
                />
              </label>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Model Registry & Partial Re-Tagging (Cross-Validation) -->
    <div class="card p-4 space-y-4">
      <div class="flex items-center justify-between">
        <div class="font-semibold text-sm text-white flex items-center gap-2">
          <Sparkles class="h-4 w-4 text-fuchsia-400" /> AI 模型管理（支持随时更换新模型识别新二游角色）
        </div>
        <button class="btn-secondary text-xs" @click="showAddModel = !showAddModel">+ 注册自定义 ONNX 模型</button>
      </div>

      <!-- Custom ONNX Model Form -->
      <div v-if="showAddModel" class="rounded-lg border border-slate-700 bg-surface-950 p-3 grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
        <input v-model="customModel.id" class="input text-xs" placeholder="模型ID (如 camie-tagger-v2)" />
        <input v-model="customModel.name" class="input text-xs" placeholder="显示名称" />
        <select v-model="customModel.role" class="input text-xs">
          <option value="tagger">打标模型 (tagger)</option>
          <option value="embedder">视觉向量模型 (embedder)</option>
          <option value="ai_detector">AI 鉴图模型 (ai_detector)</option>
        </select>
        <input v-model="customModel.repo_id" class="input text-xs" placeholder="HuggingFace Repo (留空则读本地models目录)" />
        <input v-model="customModel.model_filename" class="input text-xs" placeholder="ONNX 文件名 (model.onnx)" />
        <input v-model="customModel.tags_filename" class="input text-xs" placeholder="词表文件 (selected_tags.csv)" />
        <button class="btn-emerald text-xs md:col-span-3" @click="submitCustomModel">保存新模型</button>
      </div>

      <!-- Categorized Parallel Pipeline Model Slots -->
      <div class="text-xs text-slate-400">
        以下三类模型槽位<strong class="text-emerald-300">互不冲突、同时启用</strong>：每张新图入库都会自动串联跑完这三个槽位中各自选定的默认模型。
      </div>

      <div class="space-y-4">
        <div
          v-for="grp in modelGroups"
          :key="grp.role"
          class="rounded-xl border p-3.5 space-y-3"
          :class="grp.accent"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="space-y-0.5">
              <div class="flex items-center gap-2">
                <span class="rounded px-2 py-0.5 text-[11px] font-bold" :class="grp.badgeClass">{{ grp.badge }}</span>
                <span class="font-semibold text-sm text-white">{{ grp.title }}</span>
              </div>
              <div class="text-xs text-slate-400">{{ grp.desc }}</div>
            </div>

            <!-- Per-slot quick backfill button -->
            <button
              v-if="grp.role === 'embedder'"
              class="btn-secondary text-xs"
              :disabled="rebuildingEmb"
              @click="triggerRebuildEmb"
            >
              {{ rebuildingEmb ? '重建向量中...' : '仅重算全库视觉向量' }}
            </button>
            <div v-else-if="grp.role === 'ai_detector'" class="flex items-center gap-2">
              <span v-if="aiDetectStatus.running" class="text-xs text-purple-300 font-mono">
                鉴图中 {{ aiDetectStatus.processed }}/{{ aiDetectStatus.total }} (疑似AI: {{ aiDetectStatus.detected_ai }})
              </span>
              <span v-else-if="aiDetectStatus.message" class="text-xs text-emerald-300">
                {{ aiDetectStatus.message }}
              </span>
              <button
                class="btn-primary text-xs bg-purple-600 hover:bg-purple-500"
                :disabled="aiDetectStatus.running"
                @click="triggerAiBackfill"
              >
                {{ aiDetectStatus.running ? '鉴图运行中...' : '仅补跑全库 AI 视觉鉴图' }}
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3 text-xs">
            <div
              v-for="m in models.filter((x) => x.role === grp.role)"
              :key="m.id"
              class="rounded-lg border p-3 flex flex-col justify-between gap-2"
              :class="m.is_default ? 'border-indigo-400 bg-surface-900 shadow-lg shadow-indigo-500/10' : 'border-slate-800 bg-surface-950/90'"
            >
              <div class="space-y-1.5">
                <div class="flex items-start justify-between gap-2">
                  <span class="font-semibold text-white leading-snug">{{ m.name }}</span>
                </div>
                <div v-if="m.dataset_cutoff || m.vocab_label" class="flex flex-wrap items-center gap-1.5">
                  <span
                    v-if="m.dataset_cutoff"
                    class="inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold border"
                    :class="
                      m.dataset_cutoff.includes('2025')
                        ? 'border-fuchsia-500/50 bg-fuchsia-950/60 text-fuchsia-200'
                        : m.dataset_cutoff.includes('2024')
                          ? 'border-amber-500/40 bg-amber-950/50 text-amber-200'
                          : 'border-slate-700 bg-slate-800/70 text-slate-300'
                    "
                  >
                    {{ m.dataset_cutoff }}
                  </span>
                  <span
                    v-if="m.vocab_label"
                    class="inline-flex items-center rounded border border-indigo-500/35 bg-indigo-950/50 px-1.5 py-0.5 text-[10px] font-mono text-indigo-200"
                  >
                    {{ m.vocab_label }}
                  </span>
                </div>
                <div class="text-slate-400 leading-relaxed">{{ m.description }}</div>
                <div v-if="m.repo_id" class="font-mono text-[10px] text-slate-500">{{ m.repo_id }}</div>
                <div v-if="m.download_state?.state === 'downloading'" class="text-amber-300">{{ m.download_state.message }}</div>
                <div v-else-if="m.download_state?.state === 'error'" class="text-rose-400">{{ m.download_state.message }}</div>
              </div>

              <div class="flex items-center justify-between pt-2 border-t border-slate-800/70">
                <span v-if="m.is_downloaded" class="inline-flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 class="h-3.5 w-3.5" /> 已就绪
                </span>
                <button v-else class="btn-secondary py-1 text-xs" @click="downloadModel(m)">
                  <Download class="h-3.5 w-3.5" /> 下载权重
                </button>

                <button v-if="!m.is_default" class="btn-primary py-1 text-xs" @click="setDefault(m)">设为本槽位默认</button>
                <span v-else class="text-emerald-400 font-semibold">✓ 本槽位生效中</span>
              </div>
            </div>
          </div>
        </div>
        <!-- Slot 4: Few-Shot Custom OC / Character 1-Second Trainer (Admin Only) -->
        <div class="rounded-xl border border-emerald-500/40 bg-emerald-950/15 p-3.5 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="space-y-0.5">
              <div class="flex items-center gap-2">
                <span class="rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white">槽位 ④</span>
                <span class="font-semibold text-sm text-white">自定义 OC / 新角色 1 秒训练小模型（管理员专属）</span>
              </div>
              <div class="text-xs text-slate-400">
                在图库里先手动给某位画师的 OC 或新二游角色标 5~20 张图，点此 1 秒训练轻量分类头，之后新图和 Telegram 预检都会自动识别！建议槽位②切到 <code>DINOv2-Small</code> 以获得最高精度。
              </div>
            </div>
          </div>

          <!-- Auto-discovered trainable candidates from manual tags -->
          <div v-if="ocCandidates.length > 0" class="flex flex-wrap items-center gap-1.5 text-xs">
            <span class="text-slate-400">检测到可直接训练的手动标签：</span>
            <button
              v-for="c in ocCandidates"
              :key="c.tag_name"
              class="inline-flex items-center gap-1 rounded-full border border-emerald-600/50 bg-emerald-950/60 px-2.5 py-0.5 text-emerald-200 hover:bg-emerald-800/60"
              :disabled="ocBusy"
              @click="trainOc(c.tag_name, c.alias_zh, c.category, 0.75)"
            >
              <span>{{ c.alias_zh ? `${c.alias_zh} (${c.tag_name})` : c.tag_name }}</span>
              <span class="text-[10px] text-emerald-400">{{ c.manual_count }}张 · 点此1秒训练</span>
            </button>
          </div>

          <!-- Manual Train Form -->
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <input v-model="ocForm.tag_name" class="input w-44 text-xs font-mono" placeholder="英文Tag (如 oc_alice)" />
            <input v-model="ocForm.alias_zh" class="input w-36 text-xs" placeholder="中文名 (如 爱丽丝OC)" />
            <select v-model="ocForm.category" class="input text-xs">
              <option value="character">角色/OC</option>
              <option value="artist">画师画风</option>
              <option value="copyright">作品</option>
              <option value="general">自定义属性</option>
            </select>
            <label class="flex items-center gap-1 text-slate-400">
              阈值:
              <input v-model.number="ocForm.threshold" type="number" min="0.4" max="0.98" step="0.05" class="input py-0.5 px-1.5 w-16 text-xs font-mono" />
            </label>
            <button
              class="btn-emerald text-xs"
              :disabled="ocBusy || !ocForm.tag_name.trim()"
              @click="trainOc(ocForm.tag_name, ocForm.alias_zh, ocForm.category, ocForm.threshold)"
            >
              {{ ocBusy ? '训练中...' : '1 秒训练 OC 小模型' }}
            </button>
          </div>

          <!-- Trained Custom OC Model Cards -->
          <div v-if="customOcModels.length > 0" class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5 text-xs">
            <div
              v-for="m in customOcModels"
              :key="m.id"
              class="rounded-lg border p-3 space-y-2"
              :class="m.enabled ? 'border-emerald-500/50 bg-surface-900' : 'border-slate-800 bg-surface-950 opacity-65'"
            >
              <div class="flex items-center justify-between gap-2">
                <div>
                  <span class="font-semibold text-white">{{ m.alias_zh || m.tag_name }}</span>
                  <span v-if="m.alias_zh" class="ml-1.5 font-mono text-[11px] text-slate-400">{{ m.tag_name }}</span>
                </div>
                <label class="inline-flex items-center gap-1 text-[11px] cursor-pointer">
                  <input type="checkbox" class="accent-emerald-500" :checked="m.enabled" @change="toggleOc(m, { enabled: !m.enabled })" />
                  启用
                </label>
              </div>

              <div class="text-[11px] text-slate-400 space-y-0.5">
                <div>正样本 {{ m.positive_count }} 张 · 纠错负样本 {{ m.hard_negative_count }} 张 · 基底 {{ m.embedding_model }}</div>
                <div>
                  区分度：正样本均分 <strong class="text-emerald-300">{{ Math.round(m.pos_avg_score * 100) }}%</strong>
                  vs 负样本均分 <strong class="text-slate-300">{{ Math.round(m.neg_avg_score * 100) }}%</strong>
                </div>
              </div>

              <div class="flex flex-wrap items-center justify-between gap-1.5 pt-1.5 border-t border-slate-800/70">
                <label class="flex items-center gap-1 text-[11px] text-slate-400">
                  阈值
                  <input
                    type="number"
                    min="0.4"
                    max="0.99"
                    step="0.05"
                    class="input py-0.5 px-1.5 w-14 text-[11px] font-mono"
                    :value="m.threshold"
                    @change="(e: any) => toggleOc(m, { threshold: Number(e.target.value) })"
                  />
                </label>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    class="btn-secondary py-0.5 px-2 text-[11px]"
                    title="仅使用你亲手标注的图作为正样本重训"
                    :disabled="ocBusy"
                    @click="trainOc(m.tag_name, m.alias_zh, m.category, m.threshold, false)"
                  >
                    重训
                  </button>
                  <button
                    class="btn-secondary py-0.5 px-2 text-[11px] border-emerald-600/50 text-emerald-300"
                    title="把人工标注 + AI自动补标（已排除屏蔽图）全部纳入正样本滚雪球重训"
                    :disabled="ocBusy"
                    @click="trainOc(m.tag_name, m.alias_zh, m.category, m.threshold, true)"
                  >
                    含AI标重训
                  </button>
                  <button class="btn-primary py-0.5 px-2 text-[11px]" :disabled="ocBusy" @click="scanOcLibrary(m)">
                    扫全库补标
                  </button>
                  <button class="text-slate-400 hover:text-rose-400 p-1" @click="removeOc(m)">
                    <Trash2 class="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Unified Multi-Slot Partial/Full Backfill (Tagger + Embedder + AI Detector) -->
      <div class="rounded-lg border border-slate-800 bg-surface-950 p-3.5 space-y-2.5 text-xs">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="font-semibold text-slate-200">换新模型局部 / 全库补跑（支持主力打标、视觉向量、AI 率鉴图全部槽位）</div>
          <span v-if="aiDetectStatus.running" class="text-purple-300 font-mono">
            AI 鉴图进度：{{ aiDetectStatus.processed }} / {{ aiDetectStatus.total }}（疑似AI: {{ aiDetectStatus.detected_ai }}）
          </span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <select v-model="retagModelId" class="input text-xs">
            <optgroup label="① 主力打标模型 (tagger)">
              <option v-for="m in models.filter((x) => x.role === 'tagger')" :key="m.id" :value="m.id">
                {{ m.name }}{{ m.dataset_cutoff ? ` [${m.dataset_cutoff}]` : '' }}
              </option>
            </optgroup>
            <optgroup label="② 视觉查重向量模型 (embedder)">
              <option v-for="m in models.filter((x) => x.role === 'embedder')" :key="m.id" :value="m.id">
                {{ m.name }}{{ m.dataset_cutoff ? ` [${m.dataset_cutoff}]` : '' }}
              </option>
            </optgroup>
            <optgroup label="③ AI 生成图鉴图模型 (ai_detector)">
              <option v-for="m in models.filter((x) => x.role === 'ai_detector' && x.id !== 'metadata-only')" :key="m.id" :value="m.id">
                {{ m.name }}{{ m.dataset_cutoff ? ` [${m.dataset_cutoff}]` : '' }}
              </option>
            </optgroup>
          </select>

          <div class="flex gap-1">
            <input v-model="retagDir" class="input w-56 font-mono text-xs" placeholder="留空=全库，或指定目录前缀" />
            <button class="btn-secondary px-2" @click="pickerOpen = true"><FolderOpen class="h-3.5 w-3.5" /></button>
          </div>

          <select v-if="selectedRetagModel?.role === 'tagger'" v-model="retagStrategy" class="input text-xs">
            <option value="cross_validate">交叉验证融合（共有Tag互证加权 + 补全新角色）</option>
            <option value="overwrite_keep_manual">新模型覆盖旧AI标（永久保留手动锁定Tag）</option>
          </select>

          <label v-if="selectedRetagModel?.role !== 'embedder'" class="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
            <input v-model="retagOnlyUntagged" type="checkbox" class="accent-indigo-500" />
            <span>{{ selectedRetagModel?.role === 'ai_detector' ? '仅补跑未测过 AI 率的图' : '仅跑未用过此模型的图' }}</span>
          </label>

          <button class="btn-primary text-xs" :disabled="rebuildingEmb || aiDetectStatus.running" @click="runPartialRetag">
            {{
              selectedRetagModel?.role === 'ai_detector'
                ? '开始补跑 AI 率'
                : selectedRetagModel?.role === 'embedder'
                  ? '开始补跑视觉向量'
                  : '加入重打标队列'
            }}
          </button>
        </div>
      </div>
    </div>

    <FolderPickerModal
      :open="pickerOpen"
      title="选择局部重打标目录"
      @close="pickerOpen = false"
      @select="(p) => { retagDir = p; pickerOpen = false }"
    />
  </div>
</template>
