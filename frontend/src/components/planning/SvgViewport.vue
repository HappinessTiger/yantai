<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Maximize2, Minus, Plus, RotateCcw } from 'lucide-vue-next'

const props = withDefaults(defineProps<{ width: number; height: number; title: string; filename?: string }>(), { filename: '规划图.svg' })
const canvas = ref<SVGSVGElement | null>(null)
const frameSize = ref({ width: props.width, height: Math.min(props.height, props.width * .6) })
const camera = ref({ x: 0, y: 0, width: props.width, height: Math.min(props.height, props.width * .6) })
const panning = ref(false)
let pan: { pointerId: number; x: number; y: number; cameraX: number; cameraY: number; scaleX: number; scaleY: number } | null = null
let resizeObserver: ResizeObserver | null = null
const viewBox = computed(() => `${camera.value.x} ${camera.value.y} ${camera.value.width} ${camera.value.height}`)
const zoomPercent = computed(() => Math.round(Math.min(
  props.width / camera.value.width,
  props.width * frameSize.value.height / (Math.max(1, frameSize.value.width) * camera.value.height),
) * 100))

function clientToSvg(clientX: number, clientY: number) {
  const svg = canvas.value
  const matrix = svg?.getScreenCTM()
  if (!svg || !matrix) return { x: 0, y: 0 }
  const point = new DOMPoint(clientX, clientY).matrixTransform(matrix.inverse())
  return { x: point.x, y: point.y }
}

function reset() {
  const rectangle = canvas.value?.getBoundingClientRect()
  if (rectangle && rectangle.width > 0) frameSize.value = { width: rectangle.width, height: rectangle.height }
  const aspect = rectangle && rectangle.width > 0 ? rectangle.height / rectangle.width : .6
  camera.value = { x: 0, y: 0, width: props.width, height: Math.min(props.height, props.width * aspect) }
}

function fit() { camera.value = { x: -24, y: -24, width: props.width + 48, height: props.height + 48 } }

function zoom(factor: number, anchor = { x: camera.value.x + camera.value.width / 2, y: camera.value.y + camera.value.height / 2 }) {
  const width = Math.min(props.width * 12, Math.max(props.width / 4, camera.value.width / factor))
  const ratio = width / camera.value.width
  camera.value = { x: anchor.x - (anchor.x - camera.value.x) * ratio, y: anchor.y - (anchor.y - camera.value.y) * ratio, width, height: camera.value.height * ratio }
}

function onWheel(event: WheelEvent) {
  if (event.deltaY === 0) return
  zoom(Math.exp(-event.deltaY * .0015), clientToSvg(event.clientX, event.clientY))
}

function startPan(event: PointerEvent) {
  if (event.button !== 0 || (event.target as Element).closest('[data-map-interactive]')) return
  const matrix = canvas.value?.getScreenCTM()
  if (!matrix) return
  canvas.value?.setPointerCapture(event.pointerId)
  pan = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, cameraX: camera.value.x, cameraY: camera.value.y, scaleX: matrix.a, scaleY: matrix.d }
  panning.value = true
}

function movePan(event: PointerEvent) {
  if (!pan || pan.pointerId !== event.pointerId) return
  camera.value.x = pan.cameraX - (event.clientX - pan.x) / pan.scaleX
  camera.value.y = pan.cameraY - (event.clientY - pan.y) / pan.scaleY
}

function stopPan(event: PointerEvent) {
  if (pan?.pointerId !== event.pointerId) return
  if (canvas.value?.hasPointerCapture(event.pointerId)) canvas.value.releasePointerCapture(event.pointerId)
  pan = null
  panning.value = false
}

function onKey(event: KeyboardEvent) {
  if (event.target !== canvas.value) return
  const amount = camera.value.width * .08
  switch (event.key) {
    case 'ArrowLeft': camera.value.x -= amount; break
    case 'ArrowRight': camera.value.x += amount; break
    case 'ArrowUp': camera.value.y -= amount; break
    case 'ArrowDown': camera.value.y += amount; break
    case '+': case '=': zoom(1.25); break
    case '-': zoom(.8); break
    case '0': reset(); break
    default: return
  }
  event.preventDefault()
}

function exportSvg(filename = props.filename) {
  if (!canvas.value) return
  const copy = canvas.value.cloneNode(true) as SVGSVGElement
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  copy.setAttribute('viewBox', `-24 -24 ${props.width + 48} ${props.height + 48}`)
  copy.setAttribute('width', String(props.width + 48))
  copy.setAttribute('height', String(props.height + 48))
  copy.removeAttribute('tabindex')
  copy.style.background = '#fbfcff'
  const style = document.createElementNS('http://www.w3.org/2000/svg', 'style')
  style.textContent = 'text{font-family:"Microsoft YaHei","Noto Sans SC",sans-serif} .diagram-focus-ring{display:none}'
  copy.insertBefore(style, copy.firstChild)
  const blob = new Blob([new XMLSerializer().serializeToString(copy)], { type: 'image/svg+xml;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename.replace(/[\\/:*?"<>|]/g, '_')
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

watch(() => [props.width, props.height], () => { void nextTick(reset) })
onMounted(() => {
  void nextTick(reset)
  if (canvas.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(([entry]) => {
      if (entry && entry.contentRect.width > 0) frameSize.value = { width: entry.contentRect.width, height: entry.contentRect.height }
    })
    resizeObserver.observe(canvas.value)
  }
})
onBeforeUnmount(() => { pan = null; resizeObserver?.disconnect() })
defineExpose({ exportSvg, fit, reset, clientToSvg, getSvgElement: () => canvas.value })
</script>

<template>
  <div class="svg-viewport">
    <div class="viewport-toolbar" role="group" aria-label="图形视图控制">
      <span class="viewport-hint">拖动画布平移 · 滚轮缩放</span>
      <div class="viewport-controls">
        <button aria-label="缩小图形" title="缩小" @click="zoom(.8)"><Minus :size="17" /></button>
        <span class="zoom-level" aria-live="polite">{{ zoomPercent }}%</span>
        <button aria-label="放大图形" title="放大" @click="zoom(1.25)"><Plus :size="17" /></button>
        <span class="control-divider"></span>
        <button title="适应整个画布" @click="fit"><Maximize2 :size="16" /><span>总览</span></button>
        <button title="恢复初始视角" @click="reset"><RotateCcw :size="16" /><span>复位</span></button>
      </div>
    </div>
    <svg ref="canvas" class="diagram-svg" :class="{ panning }" :viewBox="viewBox" preserveAspectRatio="xMidYMid meet" role="img" :aria-label="title" tabindex="0" font-family="Microsoft YaHei, Noto Sans SC, sans-serif" @wheel.prevent="onWheel" @pointerdown="startPan" @pointermove="movePan" @pointerup="stopPan" @pointercancel="stopPan" @keydown="onKey">
      <title>{{ title }}</title>
      <desc>可以拖动画布、滚轮缩放，或使用上方视图按钮。画布聚焦后，方向键平移，加减号缩放，数字零复位。节点可用键盘选择。</desc>
      <slot />
    </svg>
  </div>
</template>

<style scoped>
.svg-viewport { border: 1px solid var(--line); border-radius: 12px; overflow: hidden; background: var(--surface); min-width: 0; }
.viewport-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 11px 13px; border-bottom: 1px solid var(--line); background: var(--surface); }
.viewport-hint { color: var(--text-secondary); font-size: 14px; }
.viewport-controls { display: flex; align-items: center; gap: 5px; }
.viewport-controls button { border: 0; background: transparent; color: var(--text-secondary); display: inline-flex; gap: 6px; align-items: center; justify-content: center; border-radius: 6px; padding: 6px 7px; font-size: 14px; min-height: 31px; }
.viewport-controls button:hover { background: var(--surface-hover); color: var(--accent-ink); }
.viewport-controls button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.zoom-level { color: var(--text-secondary); min-width: 43px; font-size: 14px; text-align: center; font-variant-numeric: tabular-nums; }
.control-divider { height: 18px; border-left: 1px solid var(--line); margin: 0 5px; }
.diagram-svg { display: block; width: 100%; height: min(64vh, 720px); min-height: 430px; touch-action: none; cursor: grab; user-select: none; background: #fbfcff; }
.diagram-svg.panning { cursor: grabbing; }
.diagram-svg:focus-visible { outline: 3px solid var(--accent); outline-offset: -3px; }
@media (max-width: 700px) { .viewport-toolbar { flex-wrap: wrap; justify-content: flex-end; padding: 9px; } .viewport-hint { flex: 1 0 100%; font-size: 14px; } .diagram-svg { min-height: 390px; height: 55vh; } .viewport-controls { gap: 4px; } }
</style>
