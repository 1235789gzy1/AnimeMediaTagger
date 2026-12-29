<script setup lang="ts">
import { ref, watch } from 'vue'
import { Folder, ArrowUp, X, Check } from 'lucide-vue-next'
import { api } from '@/api/client'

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
    const res = await api.browseDir(path)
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
  <div v-if="open" class="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
    <div class="card w-full max-w-2xl overflow-hidden shadow-2xl">
      <div class="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div class="font-semibold text-white">{{ title || '选择目录' }}</div>
        <button class="text-slate-400 hover:text-white" @click="emit('close')">
          <X class="h-5 w-5" />
        </button>
      </div>

      <div class="p-4 space-y-3">
        <div class="flex items-center gap-2">
          <button class="btn-secondary px-2.5" :disabled="!currentPath" @click="load(parentPath)">
            <ArrowUp class="h-4 w-4" /> 上级
          </button>
          <input
            v-model="currentPath"
            class="input flex-1 font-mono text-xs"
            placeholder="/mnt/..."
            @keyup.enter="load(currentPath)"
          />
          <button class="btn-secondary" @click="load(currentPath)">跳转</button>
        </div>

        <div v-if="error" class="rounded bg-rose-950/60 border border-rose-700/50 px-3 py-2 text-xs text-rose-200">
          {{ error }}
        </div>

        <div class="h-80 overflow-y-auto rounded-lg border border-slate-800 bg-surface-950 p-2 space-y-1">
          <div v-if="loading" class="p-4 text-center text-sm text-slate-400">加载目录中...</div>
          <div v-else-if="entries.length === 0" class="p-4 text-center text-sm text-slate-500">该目录下无子文件夹</div>
          <button
            v-for="item in entries"
            :key="item.path"
            class="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm text-slate-200 hover:bg-surface-800"
            @click="load(item.path)"
          >
            <Folder class="h-4 w-4 text-amber-400 shrink-0" />
            <span class="truncate">{{ item.name }}</span>
          </button>
        </div>
      </div>

      <div class="flex items-center justify-between border-t border-slate-800 bg-surface-950/60 px-4 py-3">
        <div class="truncate text-xs text-slate-400 font-mono max-w-md">{{ currentPath || '根目录' }}</div>
        <div class="flex gap-2">
          <button class="btn-secondary" @click="emit('close')">取消</button>
          <button class="btn-primary" :disabled="!currentPath" @click="emit('select', currentPath)">
            <Check class="h-4 w-4" /> 选择此目录
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
