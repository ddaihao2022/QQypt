<template>
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 64 64"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    :aria-label="label"
    role="img"
    class="brand-mark"
  >
    <!-- 底板：圆角方块，蓝色是主形态，深色用于管理后台 -->
    <rect v-if="tone !== 'plain'" width="64" height="64" rx="18" :fill="tileColor" />
    <!-- 对话气泡（字母 Q 的轮廓） -->
    <path
      d="M19 32.5C19 23.94 25.94 17 34.5 17h1C44.06 17 51 23.94 51 32.5v1C51 41.4 45.08 47.92 37.43 48.87l-7.1 4.44c-1.13.7-2.58-.2-2.44-1.53l.36-3.4C21.97 46.53 17.5 40.72 17.5 33.5l1.5-1Z"
      :fill="bubbleColor"
    />
    <!-- Q 的尾巴：荧光绿，标志里的信号点 -->
    <path d="M37.5 44.5 43 50" stroke="#C9FF3D" stroke-width="5" stroke-linecap="round" />
    <!-- 眼睛与微笑 -->
    <circle cx="29" cy="32.5" r="2.5" :fill="inkColor" />
    <circle cx="42" cy="32.5" r="2.5" :fill="inkColor" />
    <path
      d="M30.5 39c2.5 1.6 5.5 1.6 8 0"
      :stroke="inkColor"
      stroke-width="2.5"
      stroke-linecap="round"
    />
    <!-- 天线 -->
    <path d="M35 17v-4" stroke="#C9FF3D" stroke-width="3" stroke-linecap="round" />
    <circle cx="35" cy="10.5" r="2.5" fill="#C9FF3D" />
  </svg>
</template>

<script setup>
/**
 * 品牌标志（来自 brand kit）。
 *
 * 结构不能随便动：圆角方块 + 白气泡 + 荧光绿尾巴/天线 + 两点微笑，
 * 缩小到 24px 也要能认出来，所以内部留白按 64 画布等比缩。
 */
import { computed } from 'vue'

const props = defineProps({
  size: { type: [Number, String], default: 36 },
  /** brand=蓝色主形态 / ink=深色（管理后台）/ plain=只要图形不要底板 */
  tone: { type: String, default: 'brand' },
  label: { type: String, default: 'QBot 品牌标志' },
})

const tileColor = computed(() => (props.tone === 'ink' ? '#111827' : '#146BFF'))
const bubbleColor = computed(() => (props.tone === 'plain' ? '#146BFF' : '#FFFFFF'))
const inkColor = computed(() => (props.tone === 'plain' ? '#FFFFFF' : '#146BFF'))
</script>

<style scoped>
.brand-mark {
  display: block;
  flex: none;
}
</style>
