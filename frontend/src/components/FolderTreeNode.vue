<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronRight, ChevronDown, Folder, FolderOpen, Plus, Ban } from 'lucide-vue-next'
import { api } from '@/api/client'

defineOptions({ name: 'FolderTreeNode' })

const props = defineProps<{
  node: { name: string; path: string }
  depth: number
  selectedPath: string
  addedMap: Record<string, boolean>
}>()

const emit = defineEmits<{
  (e: 'select', path: string): void
  (e: 'add', path: string, included: boolean): void
}>()

const expanded = ref(false)
const loading = ref(false)
const loaded = ref(false)
const children = ref<{ name: string; path: string }[]>([])

const isSelected = computed(() => props.selectedPath === props.node.path)
const addedState = computed<boolean | undefined>(() => props.addedMap[props.node.path])

async function toggleExpand() {
  if (expanded.value) {
    expanded.value = false
    return
  }
  expanded.value = true
  if (!loaded.value) {
    loading.value = true
    try {
      const res = await api.browseDir(props.node.path)
      children.value = res.entries || []
      loaded.value = true
    } catch {
      children.value = []
    } finally {
      loading.value = false
    }
  }
}
</script>

<template>
  <div>
    <div
      class="group flex items-center gap-1 rounded px-1.5 py-1 text-xs cursor-pointer select-none transition-colors"
      :class="
        isSelected
          ? 'bg-indigo-600/30 text-white ring-1 ring-indigo-500/60'
          : 'text-slate-200 hover:bg-surface-800/80'
      "
      :style="{ paddingLeft: `${depth * 14 + 4}px` }"
      @click="emit('select', node.path)"
      @dblclick="toggleExpand"
    >
      <button
        class="p-0.5 text-slate-400 hover:text-white shrink-0"
        title="展开/折叠子目录"
        @click.stop="toggleExpand"
      >
        <ChevronDown v-if="expanded" class="h-3.5 w-3.5" />
        <ChevronRight v-else class="h-3.5 w-3.5" />
      </button>

      <component
        :is="expanded ? FolderOpen : Folder"
        class="h-3.5 w-3.5 shrink-0"
        :class="
          addedState === true
            ? 'text-emerald-400'
            : addedState === false
              ? 'text-rose-400'
              : 'text-amber-400'
        "
      />

      <span class="truncate flex-1" :title="node.path">{{ node.name }}</span>

      <!-- Status indicator if already in right-hand list -->
      <span
        v-if="addedState === true"
        class="rounded bg-emerald-950/80 border border-emerald-700/50 px-1 text-[10px] text-emerald-300 shrink-0"
      >
        包含
      </span>
      <span
        v-else-if="addedState === false"
        class="rounded bg-rose-950/80 border border-rose-700/50 px-1 text-[10px] text-rose-300 shrink-0"
      >
        排除
      </span>

      <!-- Ultra-fast 1-click Include / Exclude buttons on hover -->
      <div
        v-else
        class="hidden group-hover:flex items-center gap-0.5 shrink-0"
      >
        <button
          class="rounded bg-emerald-600/90 p-0.5 text-white hover:bg-emerald-500"
          title="一键添加到右侧：包含此目录"
          @click.stop="emit('add', node.path, true)"
        >
          <Plus class="h-3 w-3" />
        </button>
        <button
          class="rounded bg-rose-600/90 p-0.5 text-white hover:bg-rose-500"
          title="一键添加到右侧：排除此目录"
          @click.stop="emit('add', node.path, false)"
        >
          <Ban class="h-3 w-3" />
        </button>
      </div>
    </div>

    <div v-if="expanded">
      <div
        v-if="loading"
        class="py-1 text-[11px] text-slate-500"
        :style="{ paddingLeft: `${(depth + 1) * 14 + 22}px` }"
      >
        加载中...
      </div>
      <div
        v-else-if="children.length === 0"
        class="py-0.5 text-[10px] text-slate-600"
        :style="{ paddingLeft: `${(depth + 1) * 14 + 22}px` }"
      >
        (无子文件夹)
      </div>
      <FolderTreeNode
        v-for="child in children"
        :key="child.path"
        :node="child"
        :depth="depth + 1"
        :selected-path="selectedPath"
        :added-map="addedMap"
        @select="(p) => emit('select', p)"
        @add="(p, inc) => emit('add', p, inc)"
      />
    </div>
  </div>
</template>
