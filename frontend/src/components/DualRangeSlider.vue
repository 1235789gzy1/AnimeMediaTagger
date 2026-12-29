<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  label: string
  min: number
  max: number
  step: number
  modelMin: number
  modelMax: number
  unit?: string
  maxUnlimitedLabel?: string
}>()

const emit = defineEmits<{
  (e: 'update:modelMin', v: number): void
  (e: 'update:modelMax', v: number): void
  (e: 'change'): void
}>()

const leftPct = computed(() => Math.max(0, Math.min(100, ((props.modelMin - props.min) / Math.max(1e-6, props.max - props.min)) * 100)))
const rightPct = computed(() => Math.max(0, Math.min(100, ((props.modelMax - props.min) / Math.max(1e-6, props.max - props.min)) * 100)))

function onMinInput(e: Event) {
  const v = Number((e.target as HTMLInputElement).value)
  emit('update:modelMin', Math.min(v, props.modelMax))
}

function onMaxInput(e: Event) {
  const v = Number((e.target as HTMLInputElement).value)
  emit('update:modelMax', Math.max(v, props.modelMin))
}

function fmt(v: number, isMax: boolean): string {
  if (isMax && v >= props.max && props.maxUnlimitedLabel) return props.maxUnlimitedLabel
  return `${v}${props.unit || ''}`
}
</script>

<template>
  <div class="space-y-1.5">
    <div class="flex items-center justify-between text-[11px]">
      <span class="text-slate-300 font-medium">{{ label }}</span>
      <span class="font-mono text-indigo-300">
        {{ fmt(modelMin, false) }} ~ {{ fmt(modelMax, true) }}
      </span>
    </div>
    <div class="relative h-5 flex items-center">
      <!-- Track background -->
      <div class="w-full h-1.5 rounded-full bg-slate-800 relative">
        <div
          class="absolute h-1.5 rounded-full bg-indigo-500"
          :style="{ left: `${leftPct}%`, width: `${Math.max(0, rightPct - leftPct)}%` }"
        />
      </div>
      <!-- Min thumb -->
      <input
        type="range"
        :min="min"
        :max="max"
        :step="step"
        :value="modelMin"
        class="dual-range-input"
        @input="onMinInput"
        @change="emit('change')"
      />
      <!-- Max thumb -->
      <input
        type="range"
        :min="min"
        :max="max"
        :step="step"
        :value="modelMax"
        class="dual-range-input"
        @input="onMaxInput"
        @change="emit('change')"
      />
    </div>
  </div>
</template>

<style scoped>
.dual-range-input {
  position: absolute;
  inset: 0;
  width: 100%;
  margin: 0;
  background: transparent;
  pointer-events: none;
  -webkit-appearance: none;
  appearance: none;
}
.dual-range-input::-webkit-slider-thumb {
  pointer-events: auto;
  -webkit-appearance: none;
  appearance: none;
  height: 14px;
  width: 14px;
  border-radius: 9999px;
  background: #818cf8;
  border: 2px solid #0f172a;
  cursor: pointer;
  box-shadow: 0 0 0 1px rgba(129, 140, 248, 0.5);
}
.dual-range-input::-moz-range-thumb {
  pointer-events: auto;
  height: 14px;
  width: 14px;
  border-radius: 9999px;
  background: #818cf8;
  border: 2px solid #0f172a;
  cursor: pointer;
}
</style>
