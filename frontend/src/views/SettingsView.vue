<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Save, FolderOpen, Plus, Trash2, BookOpen, Database, Eraser, RefreshCw, Lock } from 'lucide-vue-next'
import { api } from '@/api/client'
import { authState, openAuthModal } from '@/stores/auth'
import { formatBytes } from '@/types'
import FolderPickerModal from '@/components/FolderPickerModal.vue'

const isAdmin = computed(() => !authState.authEnabled || authState.authenticated)

const cfg = ref<any>({
  cache_dir: '',
  models_dir: '',
  hf_endpoint: 'https://hf-mirror.com',
  orphan_retention_days: 30,
  watcher_debounce_seconds: 2.5,
  tag_threshold: 0.35,
  char_threshold: 0.6,
  video_max_frames: 12,
  meme_dirs: [] as string[],
  download_templates: [],
  category_rules: [],
  source_rules: [],
})

const aliases = ref<any[]>([])
const storageStats = ref<any>(null)
const aliasQuery = ref('')
const newAliasEn = ref('')
const newAliasZh = ref('')
const newAliasCat = ref('character')
const pickerField = ref<'cache_dir' | 'models_dir' | 'meme_dir' | null>(null)
const msg = ref('')
const restarting = ref(false)

async function restartBackendService() {
  if (!confirm('确定重启后端服务吗？\n系统会先安全卸载外接盘并重启容器（约 2~3 秒恢复），重启期间页面会自动等待重连。')) return
  restarting.value = true
  msg.value = '正在安全重启后端服务，等待恢复中...'
  try {
    await api.restartBackend()
  } catch {
    // Expected if connection drops immediately
  }
  const deadline = Date.now() + 30000
  const poll = async () => {
    if (Date.now() > deadline) {
      restarting.value = false
      msg.value = '等待超时，请手动刷新页面检查服务状态。'
      return
    }
    try {
      await api.getAuthStatus()
      msg.value = '后端已重启恢复！正在刷新页面...'
      window.location.reload()
    } catch {
      window.setTimeout(poll, 1200)
    }
  }
  window.setTimeout(poll, 1800)
}

async function loadAll() {
  // Load settings & aliases first so page renders immediately; load storage stats independently
  api.getStorageStats().then((st) => {
    storageStats.value = st
  }).catch(() => {})
  const [s, a] = await Promise.all([
    api.getSettings(),
    api.listTagAliases(aliasQuery.value),
  ])
  cfg.value = { ...cfg.value, ...(s.values || {}) }
  aliases.value = a.aliases || []
}

async function purgeVolume(v: any, immediate: boolean) {
  const tip = immediate
    ? `确定彻底抹除设备「${v.name}」的所有痕迹吗？\n这会删除该设备名下 ${v.file_count} 条路径记录，并立即清除只存在于该设备上的 Tag、视觉向量、缩略图和哈希缓存！（不会删除硬盘上的原文件，且其他存储池已有的副本缓存不受影响）`
    : `确定移除设备「${v.name}」的索引记录吗？其独有缓存将进入 ${cfg.value.orphan_retention_days} 天孤立保留窗口。`
  if (!confirm(tip)) return
  const res = await api.removeOfflineVolume(v.id, immediate)
  msg.value = immediate
    ? `已彻底抹除「${v.name}」：移除 ${res.removed_locations} 条路径，立即清除 ${res.purged_contents} 条独有缓存（含 Tag/向量/缩略图）。`
    : `已移除「${v.name}」的 ${res.removed_locations} 条路径记录（独有缓存已进入孤立保留窗口）。`
  await loadAll()
}

async function runOrphanGc(forceAll: boolean) {
  if (forceAll && !confirm('确定立即彻底清空所有孤立缓存（含 Tag、向量、缩略图），不等待 30 天保留窗口吗？')) return
  const res = await api.triggerOrphanGc(forceAll)
  msg.value = `孤立缓存清理完成：共彻底清除 ${res.purged} 条无引用缓存记录（含 Tag、向量与缩略图）。`
  await loadAll()
}

async function save() {
  await api.saveSettings(cfg.value)
  msg.value = '系统设置已保存生效！'
  setTimeout(() => (msg.value = ''), 3000)
}

function addTemplate() {
  cfg.value.download_templates.push({
    id: `tpl_${Date.now()}`,
    name: '自定义命名模板',
    pattern: '{category}{rating_code}{source}-{orig_stem}.{ext}',
  })
}

async function searchAliases() {
  const a = await api.listTagAliases(aliasQuery.value)
  aliases.value = a.aliases || []
}

async function addAlias() {
  if (!newAliasEn.value.trim() || !newAliasZh.value.trim()) return
  await api.addTagAlias({
    tag_en: newAliasEn.value.trim(),
    alias_zh: newAliasZh.value.trim(),
    category: newAliasCat.value,
  })
  newAliasEn.value = ''
  newAliasZh.value = ''
  await searchAliases()
}

async function removeAlias(id: number) {
  await api.deleteTagAlias(id)
  await searchAliases()
}

onMounted(loadAll)
</script>

<template>
  <div class="space-y-4 max-w-5xl mx-auto">
    <div
      v-if="msg"
      class="fixed top-16 left-1/2 -translate-x-1/2 z-50 w-[min(92vw,42rem)] flex items-center justify-between gap-3 rounded-xl border border-emerald-500/60 bg-emerald-950/95 px-4 py-2.5 text-xs text-emerald-100 shadow-2xl backdrop-blur-md"
    >
      <span>{{ msg }}</span>
      <button class="shrink-0 text-emerald-300/80 hover:text-white px-1" title="关闭提示" @click="msg = ''">✕</button>
    </div>

    <div v-if="!isAdmin" class="rounded-lg border border-amber-700/50 bg-amber-950/35 px-4 py-2.5 text-xs text-amber-200 flex items-center justify-between">
      <span class="flex items-center gap-2"><Lock class="h-4 w-4" /> 当前为只读访客模式，管理员解锁后可修改系统设置及管理 Tag / 向量库 / 设备痕迹。</span>
      <button class="btn-primary py-1 text-xs" @click="openAuthModal('请解锁管理员权限以管理设置与向量库')">立即解锁</button>
    </div>

    <!-- Core Storage & Retention Settings -->
    <div class="card p-5 space-y-4">
      <div class="flex items-center justify-between border-b border-slate-800 pb-3">
        <div class="font-semibold text-white">路径缓存、回收窗口与推理参数</div>
        <button v-if="isAdmin" class="btn-primary text-xs" @click="save">
          <Save class="h-4 w-4" /> 保存全部设置
        </button>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
        <div class="space-y-1">
          <label class="text-slate-400">缩略图与缓存目录（建议指向 TrueNAS SSD 卷）</label>
          <div class="flex gap-1.5">
            <input v-model="cfg.cache_dir" class="input flex-1 font-mono text-xs" />
            <button class="btn-secondary px-2.5" @click="pickerField = 'cache_dir'"><FolderOpen class="h-4 w-4" /></button>
          </div>
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">ONNX 模型权重存放目录</label>
          <div class="flex gap-1.5">
            <input v-model="cfg.models_dir" class="input flex-1 font-mono text-xs" />
            <button class="btn-secondary px-2.5" @click="pickerField = 'models_dir'"><FolderOpen class="h-4 w-4" /></button>
          </div>
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">HuggingFace 下载镜像地址</label>
          <input v-model="cfg.hf_endpoint" class="input w-full font-mono text-xs" />
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">孤立缓存清理窗口（天，不影响离线外接硬盘；-1=永不自动清理）</label>
          <input v-model.number="cfg.orphan_retention_days" type="number" class="input w-full text-xs" />
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">通用标签阈值 (0.1 ~ 0.9)</label>
          <input v-model.number="cfg.tag_threshold" type="number" step="0.05" min="0.1" max="0.9" class="input w-full text-xs" />
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">角色标签阈值 (0.2 ~ 0.95)</label>
          <input v-model.number="cfg.char_threshold" type="number" step="0.05" min="0.2" max="0.95" class="input w-full text-xs" />
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">文件感知写入稳定防抖（秒，防止 SMB 传大视频读半截）</label>
          <input v-model.number="cfg.watcher_debounce_seconds" type="number" step="0.5" min="1" max="30" class="input w-full text-xs" />
        </div>

        <div class="space-y-1">
          <label class="text-slate-400">视频/MMD 抽帧上限（帧）</label>
          <input v-model.number="cfg.video_max_frames" type="number" min="3" max="32" class="input w-full text-xs" />
        </div>

        <div class="space-y-1 md:col-span-2 rounded-lg border border-slate-800 bg-surface-950/70 px-3 py-2 text-xs text-slate-400">
          独立表情包库（<code>frontend-meme</code> / <code>:8789</code>）已与本主图库完全隔离：表情包目录请在表情包前端的「目录与识字」页单独管理，两套前端共用同一管理员账号，搜索、以图搜图与查重互不混杂。
        </div>
      </div>
    </div>

    <!-- Tag / Vector / Thumbnail Cache & Per-Device Cleanup (Admin Only) -->
    <div class="card p-5 space-y-4 text-xs" v-if="isAdmin">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div class="font-semibold text-sm text-white flex items-center gap-2">
          <Database class="h-4 w-4 text-sky-400" /> Tag / 向量库 / 缩略图缓存与设备痕迹管理
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            class="btn-secondary text-xs py-1 border-amber-500/40 text-amber-200 hover:bg-amber-950/50"
            :disabled="restarting"
            title="安全卸载外接盘并重启 master 容器以加载最新后端代码"
            @click="restartBackendService"
          >
            <RefreshCw class="h-3.5 w-3.5" :class="restarting ? 'animate-spin' : ''" />
            {{ restarting ? '重启恢复中...' : '重启后端服务' }}
          </button>
          <button class="btn-secondary text-xs py-1" @click="loadAll">
            <RefreshCw class="h-3.5 w-3.5" /> 刷新统计
          </button>
          <button class="btn-secondary text-xs py-1" @click="runOrphanGc(false)">
            清理超期孤立缓存 (&gt;{{ cfg.orphan_retention_days }}天)
          </button>
          <button class="btn-danger text-xs py-1" @click="runOrphanGc(true)">
            <Eraser class="h-3.5 w-3.5" /> 立即清空全部孤立缓存 ({{ storageStats?.orphaned_contents ?? 0 }})
          </button>
        </div>
      </div>

      <div v-if="!storageStats" class="py-4 text-center text-slate-400">正在加载存储统计...</div>
      <template v-else>
      <div class="grid grid-cols-2 md:grid-cols-5 gap-2.5">
        <div class="rounded-lg border border-slate-800 bg-surface-950 p-2.5">
          <div class="text-slate-400">内容哈希缓存</div>
          <div class="mt-0.5 text-base font-bold text-white">{{ storageStats.total_contents }}</div>
        </div>
        <div class="rounded-lg border border-slate-800 bg-surface-950 p-2.5">
          <div class="text-slate-400">Tag 记录总数</div>
          <div class="mt-0.5 text-base font-bold text-indigo-300">{{ storageStats.total_tags }}</div>
        </div>
        <div class="rounded-lg border border-slate-800 bg-surface-950 p-2.5">
          <div class="text-slate-400">视觉向量 ({{ storageStats.vector_backend }})</div>
          <div class="mt-0.5 text-base font-bold text-sky-300">{{ storageStats.total_vectors }}</div>
        </div>
        <div class="rounded-lg border border-slate-800 bg-surface-950 p-2.5">
          <div class="text-slate-400">SSD 缩略图缓存</div>
          <div class="mt-0.5 text-base font-bold text-emerald-300">
            <span v-if="storageStats.thumb_count < 0" class="text-xs text-slate-400">后台统计中...</span>
            <span v-else>{{ storageStats.thumb_count }} 张 · {{ formatBytes(storageStats.thumb_bytes) }}</span>
          </div>
        </div>
        <div class="rounded-lg border border-slate-800 bg-surface-950 p-2.5">
          <div class="text-slate-400">孤立待回收</div>
          <div class="mt-0.5 text-base font-bold text-amber-300">{{ storageStats.orphaned_contents }}</div>
        </div>
      </div>

      <div class="space-y-2">
        <div class="font-medium text-slate-300">按存储卷 / 可移动设备管理（不会删除原盘文件，仅清理本系统索引、Tag、向量与缩略图）</div>
        <div v-if="storageStats.volumes.length === 0" class="text-slate-500">暂无已索引的存储卷</div>
        <div v-else class="space-y-2">
          <div
            v-for="v in storageStats.volumes"
            :key="v.id"
            class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-surface-950 p-3"
          >
            <div>
              <div class="flex items-center gap-2">
                <span class="h-2 w-2 rounded-full" :class="v.is_online ? 'bg-emerald-400' : 'bg-slate-500'" />
                <span class="font-semibold text-slate-200">{{ v.name }}</span>
                <span class="rounded bg-surface-800 px-1.5 py-0.5 uppercase text-[10px] text-slate-300">{{ v.fs_type }}</span>
                <span class="text-slate-400">{{ v.is_online ? '在线' : '离线' }} · 索引 {{ v.file_count }} 个文件</span>
              </div>
              <div class="font-mono text-[11px] text-slate-500 mt-0.5">{{ v.mount_point }}</div>
            </div>
            <div class="flex gap-2">
              <button class="btn-secondary py-1 text-xs" @click="purgeVolume(v, false)">
                仅移出索引 (进保留期)
              </button>
              <button class="btn-danger py-1 text-xs" @click="purgeVolume(v, true)">
                <Trash2 class="h-3.5 w-3.5" /> 彻底抹除该设备痕迹
              </button>
            </div>
          </div>
        </div>
      </div>
      </template>
    </div>

    <!-- Custom Download Filename Templates -->
    <div class="card p-5 space-y-3 text-xs">
      <div class="flex items-center justify-between">
        <div>
          <div class="font-semibold text-sm text-white">原图下载自定义命名模板</div>
          <div class="text-slate-400 mt-0.5">
            可用变量：<code>{category}</code> <code>{rating_code}</code> <code>{source}</code> <code>{orig_stem}</code> <code>{ext}</code> <code>{top_char}</code> <code>{width}</code> <code>{height}</code>
          </div>
        </div>
        <button v-if="isAdmin" class="btn-secondary text-xs" @click="addTemplate">
          <Plus class="h-3.5 w-3.5" /> 新增模板
        </button>
      </div>

      <div class="space-y-2">
        <div
          v-for="(tpl, idx) in cfg.download_templates"
          :key="tpl.id"
          class="grid grid-cols-1 md:grid-cols-12 gap-2 items-center"
        >
          <input v-model="tpl.name" class="input md:col-span-4 text-xs" :disabled="!isAdmin" placeholder="模板名称" />
          <input v-model="tpl.pattern" class="input md:col-span-7 font-mono text-xs" :disabled="!isAdmin" placeholder="{category}{rating_code}{source}-{orig_stem}.{ext}" />
          <button
            v-if="isAdmin"
            class="btn-secondary md:col-span-1 text-rose-400 justify-center"
            @click="cfg.download_templates.splice(idx, 1)"
          >
            <Trash2 class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>

    <!-- Chinese <-> English Danbooru Tag Dictionary -->
    <div class="card p-5 space-y-3 text-xs">
      <div class="flex items-center justify-between">
        <div class="font-semibold text-sm text-white flex items-center gap-2">
          <BookOpen class="h-4 w-4 text-emerald-400" /> 中文 ↔ 英文 Danbooru 标签词典（随时补充新二游角色外号）
        </div>
        <input v-model="aliasQuery" class="input w-56 text-xs" placeholder="搜索中文或英文词条..." @input="searchAliases" />
      </div>

      <div v-if="isAdmin" class="flex flex-wrap gap-2">
        <input v-model="newAliasZh" class="input w-44 text-xs" placeholder="中文名/外号 (如 星见雅)" />
        <input v-model="newAliasEn" class="input w-52 text-xs font-mono" placeholder="英文Tag (如 hoshimi_miyabi)" />
        <select v-model="newAliasCat" class="input text-xs">
          <option value="character">角色</option>
          <option value="copyright">作品</option>
          <option value="general">通用属性</option>
        </select>
        <button class="btn-emerald text-xs" @click="addAlias">
          <Plus class="h-3.5 w-3.5" /> 添加词条
        </button>
      </div>

      <div class="max-h-64 overflow-y-auto rounded-lg border border-slate-800 divide-y divide-slate-800/70">
        <div v-for="a in aliases" :key="a.id" class="flex items-center justify-between px-3 py-1.5">
          <div>
            <span class="font-medium text-slate-200">{{ a.alias_zh }}</span>
            <span class="mx-2 text-slate-500">↔</span>
            <span class="font-mono text-indigo-300">{{ a.tag_en }}</span>
            <span class="ml-2 text-slate-500">[{{ a.category }}]</span>
          </div>
          <button v-if="isAdmin && a.is_custom" class="text-slate-400 hover:text-rose-400" @click="removeAlias(a.id)">
            <Trash2 class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>

    <FolderPickerModal
      :open="pickerField !== null"
      :initial-path="pickerField && pickerField !== 'meme_dir' ? cfg[pickerField] : ''"
      title="选择目录"
      @close="pickerField = null"
      @select="(p) => {
        if (pickerField === 'meme_dir') {
          if (!Array.isArray(cfg.meme_dirs)) cfg.meme_dirs = []
          if (!cfg.meme_dirs.includes(p)) cfg.meme_dirs.push(p)
        } else if (pickerField) {
          cfg[pickerField] = p
        }
        pickerField = null
      }"
    />
  </div>
</template>
