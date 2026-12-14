<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId } from 'vue'
import { MapPin, Move } from 'lucide-vue-next'
import type { PlanDocument, PlanRegion } from '../../planning/types'
import { fromMapPoint, layoutWorldRegions, linkPath, REGION_PALETTE, wrapSvgText } from '../../planning/layout'
import type { Point } from '../../planning/layout'
import SvgViewport from './SvgViewport.vue'

const props = withDefaults(defineProps<{ document: PlanDocument; selectedId?: string; highlightCountyIds?: string[]; readonly?: boolean }>(), { highlightCountyIds: () => [], readonly: false })
const emit = defineEmits<{
  select: [selection: { kind: 'region' | 'link'; id: string }]
  move: [position: { id: string; x: number; y: number }]
}>()
const viewport = ref<InstanceType<typeof SvgViewport> | null>(null)
const dragPositions = ref<Record<string, Point>>({})
const draggingId = ref<string | null>(null)
const patternId = `world-grid-${useId().replace(/[^a-zA-Z0-9-]/g, '')}`
const layout = computed(() => layoutWorldRegions(props.document.regions, dragPositions.value))
const regionsById = computed(() => new Map(props.document.regions.map((region) => [region.id, region])))
const states = computed(() => props.document.regions.filter((region) => region.kind === '州'))
const prefectures = computed(() => props.document.regions.filter((region) => region.kind === '府'))
const counties = computed(() => props.document.regions.filter((region) => region.kind === '县'))
const validLinks = computed(() => props.document.links.filter((link) => regionsById.value.get(link.from_id)?.kind === '县' && regionsById.value.get(link.to_id)?.kind === '县'))
let drag: { id: string; pointerId: number; target: Element; offset: Point; start: Point; moved: boolean } | null = null

function selectRegion(id: string) { emit('select', { kind: 'region', id }) }
function selectLink(id: string) { emit('select', { kind: 'link', id }) }

function belongsToSelection(county: PlanRegion) {
  return props.selectedId === county.id || props.selectedId === county.parent_id || props.selectedId === layout.value.stateByCounty.get(county.id)
}

function countyColor(county: PlanRegion) {
  const stateId = layout.value.stateByCounty.get(county.id)
  const index = Math.max(0, states.value.findIndex((region) => region.id === stateId)) % REGION_PALETTE.length
  return REGION_PALETTE[index]!
}

function ancestry(county: PlanRegion): string {
  const prefecture = regionsById.value.get(county.parent_id ?? '')
  const state = regionsById.value.get(prefecture?.parent_id ?? '')
  return [state?.name, prefecture?.name, county.name].filter(Boolean).join(' / ')
}

function linkColor(kind: string) { return kind === '水路' ? '#5691ae' : kind === '道路' ? '#a08064' : '#909ba8' }
function linkDash(kind: string) { return kind === '水路' ? '9 5' : kind === '相邻' ? '3 7' : undefined }

function countyStart(event: PointerEvent, county: PlanRegion) {
  if (props.readonly) return
  if (event.button !== 0 || !viewport.value) return
  event.preventDefault()
  event.stopPropagation()
  selectRegion(county.id)
  const point = viewport.value.clientToSvg(event.clientX, event.clientY)
  const node = layout.value.points.get(county.id)!
  const target = event.currentTarget as Element
  target.setPointerCapture(event.pointerId)
  drag = { id: county.id, pointerId: event.pointerId, target, offset: { x: node.x - point.x, y: node.y - point.y }, start: { x: event.clientX, y: event.clientY }, moved: false }
  draggingId.value = county.id
}

function countyMove(event: PointerEvent) {
  if (!drag || drag.pointerId !== event.pointerId || !viewport.value) return
  const moved = Math.hypot(event.clientX - drag.start.x, event.clientY - drag.start.y) > 3
  if (!moved && !drag.moved) return
  drag.moved = true
  const point = viewport.value.clientToSvg(event.clientX, event.clientY)
  dragPositions.value = { ...dragPositions.value, [drag.id]: fromMapPoint({ x: point.x + drag.offset.x, y: point.y + drag.offset.y }) }
}

function countyEnd(event: PointerEvent, cancelled = false) {
  if (!drag || drag.pointerId !== event.pointerId) return
  const ended = drag
  if (ended.target.hasPointerCapture(event.pointerId)) ended.target.releasePointerCapture(event.pointerId)
  drag = null
  draggingId.value = null
  const position = dragPositions.value[ended.id]
  if (position && ended.moved && !cancelled) emit('move', { id: ended.id, ...position })
  void nextTick(() => {
    const remaining = { ...dragPositions.value }
    delete remaining[ended.id]
    dragPositions.value = remaining
  })
}

function countyKey(event: KeyboardEvent, county: PlanRegion) {
  if (props.readonly) return
  const step = event.shiftKey ? 5 : 1
  const position = { x: county.x, y: county.y }
  switch (event.key) {
    case 'ArrowLeft': position.x -= step; break
    case 'ArrowRight': position.x += step; break
    case 'ArrowUp': position.y -= step; break
    case 'ArrowDown': position.y += step; break
    default: return
  }
  event.preventDefault()
  event.stopPropagation()
  selectRegion(county.id)
  emit('move', { id: county.id, x: Math.min(100, Math.max(0, position.x)), y: Math.min(100, Math.max(0, position.y)) })
}

function exportSvg() { viewport.value?.exportSvg(`${props.document.title || '小说'}-州府县地图.svg`) }
onBeforeUnmount(() => { drag = null })
defineExpose({ exportSvg })
</script>

<template>
  <div class="world-region-map" :class="{ 'readonly-map': readonly }">
    <div class="map-summary"><div><MapPin :size="19" /><span><strong>{{ states.length }}</strong> 州<span> / </span><strong>{{ prefectures.length }}</strong> 府<span> / </span><strong>{{ counties.length }}</strong> 县</span></div><span class="map-drag-hint"><Move :size="16" />{{ readonly ? '规划预览 · 可缩放查看' : '拖动县点调整位置' }}</span></div>
    <SvgViewport ref="viewport" :width="layout.width" :height="layout.height + 105" :title="`${document.title}：可编辑州府县地理示意地图`">
      <defs><pattern :id="patternId" width="42" height="42" patternUnits="userSpaceOnUse"><path d="M 42 0 H 0 V 42" fill="none" stroke="#e9edf3" stroke-width="1" /></pattern></defs>
      <rect x="0" y="0" :width="layout.width" :height="layout.height" fill="#f8fafc" />
      <rect x="0" y="0" :width="layout.width" :height="layout.height" :fill="`url(#${patternId})`" />
      <g v-for="shape in layout.shapes" :key="shape.id" class="region-shape" data-map-interactive="true" role="button" tabindex="0" :aria-label="`${shape.kind}：${shape.region.name}。${shape.region.description}`" :aria-pressed="selectedId === shape.id" @click="selectRegion(shape.id)" @keydown.enter.prevent="selectRegion(shape.id)" @keydown.space.prevent="selectRegion(shape.id)">
        <title>{{ shape.region.name }}（{{ shape.kind }}）&#10;{{ shape.region.description }}&#10;{{ shape.region.landmarks.join('；') }}</title>
        <path :d="shape.path" :fill="REGION_PALETTE[shape.colorIndex]!.fill" :fill-opacity="shape.kind === '州' ? .72 : .38" :stroke="selectedId === shape.id ? '#6e56a1' : REGION_PALETTE[shape.colorIndex]!.stroke" :stroke-width="selectedId === shape.id ? 3 : shape.kind === '州' ? 2.2 : 1.4" :stroke-dasharray="shape.kind === '府' ? '6 5' : undefined" stroke-linejoin="round" />
        <text :x="shape.label.x" :y="shape.label.y" :font-size="shape.kind === '州' ? 20 : 16" :font-weight="shape.kind === '州' ? 600 : 500" :fill="REGION_PALETTE[shape.colorIndex]!.text" stroke="#fbfcff" :stroke-width="shape.kind === '州' ? 4 : 3" paint-order="stroke">{{ wrapSvgText(shape.region.name, shape.kind === '州' ? 16 : 13, 1)[0] }}<tspan dx="7" font-size="14" font-weight="400">{{ shape.kind }}</tspan></text>
      </g>
      <g v-for="link in validLinks" :key="link.id" class="region-link" data-map-interactive="true" role="button" tabindex="0" :aria-label="`${regionsById.get(link.from_id)?.name}与${regionsById.get(link.to_id)?.name}，${link.kind}。${link.description}`" :aria-pressed="selectedId === link.id" @click.stop="selectLink(link.id)" @keydown.enter.prevent="selectLink(link.id)" @keydown.space.prevent="selectLink(link.id)">
        <title>{{ regionsById.get(link.from_id)?.name }} ↔ {{ regionsById.get(link.to_id)?.name }}&#10;{{ link.kind }}：{{ link.description }}</title>
        <path v-if="selectedId === link.id" :d="linkPath(layout.points.get(link.from_id)!, layout.points.get(link.to_id)!, link.kind)" fill="none" stroke="#ded6ef" stroke-width="11" stroke-linecap="round" />
        <path :d="linkPath(layout.points.get(link.from_id)!, layout.points.get(link.to_id)!, link.kind)" fill="none" :stroke="linkColor(link.kind)" :stroke-width="selectedId === link.id ? 4.5 : link.kind === '相邻' ? 2 : 3" :stroke-dasharray="linkDash(link.kind)" stroke-linecap="round" />
        <path :d="linkPath(layout.points.get(link.from_id)!, layout.points.get(link.to_id)!, link.kind)" fill="none" stroke="transparent" stroke-width="16" />
        <text v-if="selectedId === link.id" :x="(layout.points.get(link.from_id)!.x + layout.points.get(link.to_id)!.x) / 2" :y="(layout.points.get(link.from_id)!.y + layout.points.get(link.to_id)!.y) / 2 - 14" font-size="15" text-anchor="middle" fill="#65527e" stroke="#ffffff" stroke-width="5" paint-order="stroke">{{ link.kind }} · {{ wrapSvgText(link.description, 18, 1)[0] || '未填写说明' }}</text>
      </g>
      <g v-for="county in counties" :key="county.id" class="county-node" :class="{ dragging: draggingId === county.id }" data-map-interactive="true" :transform="`translate(${layout.points.get(county.id)!.x},${layout.points.get(county.id)!.y})`" role="button" tabindex="0" :aria-label="`${ancestry(county)}。${county.description}。${readonly ? '只读规划预览。' : '可拖动，或用方向键微调坐标。'}`" :aria-pressed="selectedId === county.id" @pointerdown="countyStart($event, county)" @pointermove="countyMove" @pointerup="countyEnd($event)" @pointercancel="countyEnd($event, true)" @click.stop="selectRegion(county.id)" @keydown.enter.prevent="selectRegion(county.id)" @keydown.space.prevent="selectRegion(county.id)" @keydown="countyKey($event, county)">
        <title>{{ ancestry(county) }}&#10;{{ county.description }}&#10;主要地点：{{ county.landmarks.join('、') || '未填写' }}&#10;示意坐标：{{ dragPositions[county.id]?.x ?? county.x }}，{{ dragPositions[county.id]?.y ?? county.y }}</title>
        <circle v-if="highlightCountyIds.includes(county.id)" r="23" fill="#d9ccf0" fill-opacity=".7" stroke="#a187c1" stroke-width="1.5" stroke-dasharray="4 4" />
        <circle class="diagram-focus-ring" r="20" fill="none" stroke="#ac9bcc" stroke-width="3" />
        <circle v-if="belongsToSelection(county)" r="17" fill="#e7def4" stroke="#a890c9" stroke-width="1.2" />
        <circle r="9" :fill="selectedId === county.id ? '#7c62ad' : countyColor(county).stroke" stroke="#ffffff" stroke-width="3" />
        <text x="0" y="-20" text-anchor="middle" font-size="17" :font-weight="selectedId === county.id || highlightCountyIds.includes(county.id) ? 600 : 500" :fill="selectedId === county.id ? '#665185' : '#536078'" stroke="#ffffff" stroke-width="5" paint-order="stroke">{{ wrapSvgText(county.name, 12, 1)[0] }}</text>
        <text v-if="selectedId === county.id" x="0" y="34" text-anchor="middle" font-size="14" fill="#7b7190" stroke="#ffffff" stroke-width="4" paint-order="stroke">{{ regionsById.get(county.parent_id ?? '')?.name || '待归属府' }}</text>
      </g>
      <g aria-hidden="true" :transform="`translate(${layout.width - 53},45)`"><text x="0" y="0" text-anchor="middle" font-size="14" fill="#8791a4">北</text><path d="M 0 12 L -7 34 L 0 29 L 7 34 Z" fill="#9aa7b9" /><line x1="0" y1="29" x2="0" y2="51" stroke="#9aa7b9" stroke-width="1.3" /></g>
      <g v-if="!counties.length"><text :x="layout.width / 2" :y="layout.height / 2" text-anchor="middle" font-size="20" fill="#8590a5">添加州、府和县后，地理关系将显示在这里</text></g>
      <g :transform="`translate(30,${layout.height + 15})`" aria-label="地图图例">
        <rect x="0" y="0" :width="layout.width - 60" height="78" rx="10" fill="#ffffff" stroke="#e4e8f1" />
        <text x="18" y="26" font-size="14" font-weight="600" fill="#6d758a">图例</text>
        <rect x="78" y="13" width="25" height="16" rx="4" fill="#ece9fa" stroke="#8c80bb" stroke-width="1.7" /><text x="111" y="26" font-size="14" fill="#737d92">州域</text>
        <rect x="170" y="13" width="25" height="16" rx="4" fill="#f4f1fa" stroke="#9d91be" stroke-dasharray="4 3" /><text x="203" y="26" font-size="14" fill="#737d92">府域</text>
        <circle cx="274" cy="21" r="5" fill="#8c80bb" /><text x="286" y="26" font-size="14" fill="#737d92">县</text>
        <line x1="342" y1="21" x2="374" y2="21" stroke="#909ba8" stroke-width="2" stroke-dasharray="3 7" /><text x="383" y="26" font-size="14" fill="#737d92">相邻</text>
        <line x1="452" y1="21" x2="484" y2="21" stroke="#a08064" stroke-width="3" /><text x="493" y="26" font-size="14" fill="#737d92">道路</text>
        <line x1="562" y1="21" x2="594" y2="21" stroke="#5691ae" stroke-width="3" stroke-dasharray="9 5" /><text x="603" y="26" font-size="14" fill="#737d92">水路</text>
        <text x="18" y="57" font-size="14" fill="#8b91a2">小说地理示意 · 非实测比例或真实行政边界 · 州府轮廓依据所属县位置自动描绘，边界交叠可通过调整县位置改善</text>
      </g>
    </SvgViewport>
    <p class="map-note">{{ readonly ? '预览仅供核对。地图坐标为 0–100 的示意坐标；规划可在工作台编辑。' : '选择州、府、县或连接可编辑属性。县的位置可拖动，选中县后也可用方向键微调；地图坐标为 0–100 的示意坐标。' }}</p>
  </div>
</template>

<style scoped>
.world-region-map { min-width: 0; }
.map-summary { display: flex; justify-content: space-between; align-items: center; gap: 15px; margin-bottom: 14px; color: var(--text-secondary); font-size: 14px; }
.map-summary > div { display: flex; align-items: center; gap: 9px; }
.map-summary > div > svg { color: var(--accent-ink); }
.map-summary strong { color: var(--text); font-weight: 600; }
.map-summary > div > span > span { margin: 0 7px; color: var(--muted); }
.map-drag-hint { display: inline-flex; align-items: center; gap: 6px; color: var(--text-secondary); font-size: 14px; }
.region-shape, .region-link { cursor: pointer; outline: none; }
.region-shape:hover > path { stroke-width: 2.5; }
.region-shape:focus-visible > path { stroke: #6d529c; stroke-width: 3.5; }
.region-link:focus-visible > path:nth-last-of-type(1) { stroke: #bba9d2; stroke-opacity: .3; }
.county-node { cursor: move; outline: none; touch-action: none; }
.readonly-map .county-node { cursor: pointer; }
.county-node.dragging { cursor: grabbing; }
.diagram-focus-ring { display: none; }
.county-node:focus-visible .diagram-focus-ring { display: block; }
.map-note { color: var(--text-secondary); font-size: 16px; line-height: 1.85; margin: 12px 2px 0; }
@media (max-width: 700px) { .map-summary { flex-wrap: wrap; gap: 8px; } .map-drag-hint { margin-left: auto; } }
</style>
