<script setup lang="ts">
import { ref, watch } from 'vue'
import { Folder, ArrowUp, X, Check } from 'lucide-vue-next'

const props = defineProps<{ open: boolean; initialPath?: string; title?: string }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'select', path: string): void }>()

const currentPath = ref('')
const parentPath = ref('')
const entries = ref<{ name: string; path: string }[]>([])
const loading = ref(false)
const error = ref('')

async function load(path = '') {
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(`/api/scan/browse?path=${encodeURIComponent(path)}`, {
      credentials: 'include',
    }).then((r) => r.json())
    currentPath.value = res.current || ''
    parentPath.value = res.parent || ''
    entries.value = res.entries || []
    if (res.error) error.value = res.error
  } catch (e: any) {
    error.value = e.message || '读取目录失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  (val) => {
    if (val) load(props.initialPath || '')
  },
)
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    @click.self="emit('close')"
  >
    <div class="w-full max-w-2xl overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl">
      <div class="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div class="font-semibold text-white text-sm">{{ title || '选择表情包目录' }}</div>
        <button class="text-slate-400 hover:text-white" @click="emit('close')">
          <X class="h-5 w-5" />
        </button>
      </div>

      <div class="p-4 space-y-3">
        <div class="flex items-center gap-2">
          <button
            class="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            :disabled="!currentPath"
            @click="load(parentPath)"
          >
            <ArrowUp class="h-4 w-4" /> 上级
          </button>
          <input
            v-model="currentPath"
            class="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 outline-none focus:border-amber-500"
            placeholder="例如 /mnt/pool/表情包 或 E:\个人\图片\搞笑"
            @keyup.enter="load(currentPath)"
          />
          <button
            class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            @click="load(currentPath)"
          >
            跳转
          </button>
        </div>

        <div v-if="error" class="rounded-lg border border-rose-700/50 bg-rose-950/60 px-3 py-2 text-xs text-rose-200">
          {{ error }}
        </div>

        <div class="h-80 overflow-y-auto rounded-xl border border-slate-800 bg-slate-950 p-2 space-y-1">
          <div v-if="loading" class="p-4 text-center text-xs text-slate-400">加载目录中...</div>
          <div v-else-if="entries.length === 0" class="p-4 text-center text-xs text-slate-500">该目录下无子文件夹</div>
          <button
            v-for="item in entries"
            :key="item.path"
            class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-slate-200 hover:bg-slate-800"
            @click="load(item.path)"
          >
            <Folder class="h-4 w-4 text-amber-400 shrink-0" />
            <span class="truncate">{{ item.name }}</span>
          </button>
        </div>
      </div>

      <div class="flex items-center justify-between border-t border-slate-800 bg-slate-950/60 px-4 py-3">
        <div class="truncate text-xs text-slate-400 font-mono max-w-md">{{ currentPath || '根目录' }}</div>
        <div class="flex gap-2">
          <button
            class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
            @click="emit('close')"
          >
            取消
          </button>
          <button
            class="inline-flex items-center gap-1 rounded-lg bg-amber-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-40"
            :disabled="!currentPath"
            @click="emit('select', currentPath)"
          >
            <Check class="h-4 w-4" /> 选择并立即添加
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
