<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { ChevronDown, ChevronUp, GitBranch } from 'lucide-vue-next'
import type { PlanDocument } from '../../planning/types'
import { layoutChapterRoute, wrapSvgText } from '../../planning/layout'
import type { RouteNode } from '../../planning/layout'
import SvgViewport from './SvgViewport.vue'

const props = defineProps<{ document: PlanDocument; selectedId?: string; readonly?: boolean }>()
const emit = defineEmits<{ select: [selection: { kind: 'volume' | 'chapter'; id: string }] }>()
const expanded = ref(true)
const activeVolumeId = ref(props.document.volumes[0]?.id ?? '')
const page = ref(0)
const pageSize = 20
const inspectedId = ref('')
const viewport = ref<InstanceType<typeof SvgViewport> | null>(null)
const markerId = `route-marker-${useId().replace(/[^a-zA-Z0-9-]/g, '')}`
const patternId = `${markerId}-grid`
const activeVolume = computed(() => props.document.volumes.find(volume => volume.id === activeVolumeId.value) ?? props.document.volumes[0])
const pageCount = computed(() => Math.max(1, Math.ceil((activeVolume.value?.chapters.length ?? 0) / pageSize)))
const layout = computed(() => layoutChapterRoute(props.document, expanded.value, { volumeId: activeVolume.value?.id, offset: page.value * pageSize, limit: pageSize }))
const totalExpanded = computed(() => props.document.volumes.reduce((sum, volume) => sum + volume.chapters.length, 0))
const activeNodeId = computed(() => props.readonly ? inspectedId.value : props.selectedId)

function activateVolume(id: string) {
  activeVolumeId.value = id
  page.value = 0
  expanded.value = true
  inspectedId.value = id
  if (!props.readonly) emit('select', { kind: 'volume', id })
}
function chooseVolume(event: Event) { activateVolume((event.target as HTMLSelectElement).value) }
function locateSelected() {
  const selected = props.selectedId
  const volume = props.document.volumes.find(item => item.id === selected || item.chapters.some(chapter => chapter.id === selected))
  if (!volume) { if (!props.document.volumes.some(item => item.id === activeVolumeId.value)) activeVolumeId.value = props.document.volumes[0]?.id ?? ''; page.value = Math.min(page.value, pageCount.value - 1); return }
  const changed = activeVolumeId.value !== volume.id
  activeVolumeId.value = volume.id
  const index = volume.chapters.findIndex(chapter => chapter.id === selected)
  if (index >= 0) { page.value = Math.floor(index / pageSize); expanded.value = true }
  else if (changed) page.value = 0
  inspectedId.value = selected ?? ''
}

function selectNode(node: RouteNode) {
  if (node.kind === 'book') return
  inspectedId.value = node.id
  if (node.kind === 'volume') activateVolume(node.id)
  else if (!props.readonly) emit('select', { kind: node.kind, id: node.id })
}

function colorFor(node: RouteNode) {
  if (node.kind === 'book') return { background: '#343953', border: '#343953', title: '#ffffff', subtitle: '#c6c5e0', detail: '#e0dfef' }
  if (node.kind === 'volume') return { background: '#f0edf9', border: '#d9d1ed', title: '#594c7b', subtitle: '#817299', detail: '#7d748f' }
  return { background: '#ffffff', border: '#dfe3ed', title: '#48536a', subtitle: '#8c81ad', detail: '#788296' }
}

function exportSvg() { viewport.value?.exportSvg(`${props.document.title || '全书'}-${activeVolume.value?.title || '分卷'}-${expanded.value && layout.value.rangeStart !== null ? `第${layout.value.rangeStart}-${layout.value.rangeEnd}章` : '分卷总览'}-路线.svg`) }
watch(() => props.selectedId, locateSelected, { immediate: true })
watch(() => props.document, locateSelected)
watch(pageCount, count => { page.value = Math.min(page.value, count - 1) })
defineExpose({ exportSvg })
</script>

<template>
  <div class="chapter-route-map">
    <div class="diagram-summary">
      <div><GitBranch :size="19" /><span><strong>{{ document.volumes.length }} 卷</strong>全书路线<span class="summary-divider">·</span>已展开 <strong>{{ totalExpanded }} 章</strong></span></div>
      <button v-if="activeVolume?.chapters.length" type="button" @click="expanded = !expanded"><ChevronUp v-if="expanded" :size="17" /><ChevronDown v-else :size="17" />{{ expanded ? '收起当前卷章节' : '查看当前卷章节' }}</button>
    </div>
    <div class="route-navigation"><label>查看分卷<select :value="activeVolume?.id" @change="chooseVolume"><option v-for="(volume, index) in document.volumes" :key="volume.id" :value="volume.id">第 {{ index + 1 }} 卷 · {{ volume.title }}</option></select></label><div class="volume-progress"><strong>{{ activeVolume?.chapters.length ?? 0 }} / {{ activeVolume ? activeVolume.end_chapter - activeVolume.start_chapter + 1 : 0 }} 章已展开</strong><span v-if="!activeVolume?.chapters.length">本卷尚无逐章路线，选择卷节点可分批展开。</span><span v-else-if="expanded">当前显示第 {{ layout.rangeStart }}–{{ layout.rangeEnd }} 章 · 每页最多 20 章</span></div><div v-if="expanded && pageCount > 1" class="route-pages"><button :disabled="page === 0" @click="page--">上一页</button><span>{{ page + 1 }} / {{ pageCount }}</span><button :disabled="page + 1 >= pageCount" @click="page++">下一页</button></div></div>
    <SvgViewport :key="`${activeVolume?.id}-${page}-${expanded}`" ref="viewport" :width="layout.width" :height="layout.height" :title="`${document.title}：${activeVolume?.title || '分卷'}章节路线${layout.rangeStart !== null ? `，第${layout.rangeStart}至${layout.rangeEnd}章` : ''}`">
      <defs>
        <pattern :id="patternId" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="#e6e9f1" /></pattern>
        <marker :id="markerId" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M 0 0 L 7 3.5 L 0 7 Z" fill="#a397bf" /></marker>
      </defs>
      <rect x="0" y="0" :width="layout.width" :height="layout.height" :fill="`url(#${patternId})`" />
      <g aria-hidden="true" fill="none">
        <path v-for="edge in layout.edges" :key="edge.id" :d="edge.path" :stroke="edge.kind === 'sequence' ? '#a89ac0' : '#c9c3d9'" :stroke-width="edge.kind === 'sequence' ? 2.2 : 1.5" :marker-end="edge.kind === 'sequence' ? `url(#${markerId})` : undefined" stroke-linejoin="round" />
      </g>
      <g v-if="layout.chapterHeadingY !== null" aria-hidden="true">
        <rect x="62" :y="layout.chapterHeadingY - 24" width="4" height="28" rx="2" fill="#8b78b5" />
        <text x="78" :y="layout.chapterHeadingY - 4" font-size="19" font-weight="600" fill="#5f567b">第 {{ layout.rangeStart }}–{{ layout.rangeEnd }} 章路线</text>
        <text x="355" :y="layout.chapterHeadingY - 4" font-size="14" fill="#8990a2">{{ wrapSvgText(activeVolume?.title || '', 18, 1)[0] }} · {{ readonly ? '核对章节目标和关联县' : '选择节点编辑内容和关联县' }}</text>
      </g>
      <g v-for="node in layout.nodes" :key="node.id" class="route-node" :class="{ selected: activeNodeId === node.id, 'root-node': node.kind === 'book' }" :transform="`translate(${node.x},${node.y})`" :data-map-interactive="node.kind !== 'book' ? 'true' : undefined" :role="node.kind !== 'book' ? 'button' : 'group'" :tabindex="node.kind !== 'book' ? 0 : undefined" :aria-label="`${node.subtitle}，${node.title}。${node.detail}`" :aria-pressed="node.kind !== 'book' ? activeNodeId === node.id : undefined" @click="selectNode(node)" @keydown.enter.prevent="selectNode(node)" @keydown.space.prevent="selectNode(node)">
        <title>{{ node.title }}&#10;{{ node.detail }}<template v-if="node.countyNames.length">&#10;关联县：{{ node.countyNames.join('、') }}</template></title>
        <rect class="diagram-focus-ring" x="-4" y="-4" :width="node.width + 8" :height="node.height + 8" rx="14" fill="none" stroke="#b0a2d5" stroke-width="3" />
        <rect :width="node.width" :height="node.height" rx="11" :fill="colorFor(node).background" :stroke="activeNodeId === node.id ? '#7b62b0' : colorFor(node).border" :stroke-width="activeNodeId === node.id ? 3 : 1.4" />
        <rect v-if="node.kind === 'chapter'" x="0" y="13" width="4" height="25" rx="2" :fill="activeNodeId === node.id ? '#806ab3' : '#b9acd2'" />
        <text x="18" y="25" font-size="14" :fill="colorFor(node).subtitle">{{ node.subtitle }}</text>
        <text x="18" y="50" :font-size="node.kind === 'book' ? 21 : 18" font-weight="600" :fill="colorFor(node).title">
          <tspan v-for="(line, index) in wrapSvgText(node.title, node.kind === 'book' ? 16 : 12, 1)" :key="index" x="18" :dy="index ? 23 : 0">{{ line }}</tspan>
        </text>
        <text x="18" y="75" font-size="14" :fill="colorFor(node).detail">
          <tspan v-for="(line, index) in wrapSvgText(node.detail, node.kind === 'book' ? 23 : 15, node.kind === 'book' ? 1 : 2)" :key="index" x="18" :dy="index ? 21 : 0">{{ line }}</tspan>
        </text>
        <g v-if="node.kind === 'chapter'" aria-hidden="true">
          <line x1="18" :y1="node.height - 36" :x2="node.width - 18" :y2="node.height - 36" stroke="#eef0f5" />
          <circle cx="22" :cy="node.height - 18" r="3.5" fill="#a298ba" />
          <text x="33" :y="node.height - 13" font-size="14" fill="#858197">{{ wrapSvgText(node.countyNames.join('、') || '尚未关联县', 14, 1)[0] }}</text>
        </g>
      </g>
      <text x="62" :y="layout.height - 20" font-size="14" fill="#8e94a5">未来情节属于规划，不代表已发生的正文事实。</text>
    </SvgViewport>
    <p class="diagram-note">{{ readonly ? '只读预览；可切换分卷与页码查看已展开路线。' : '选择卷或章节可编辑；后续卷在卷详情中按批次继续展开。' }}“总览”和 SVG 导出包含当前卷的本页章节，未来情节仍属于计划。</p>
  </div>
</template>

<style scoped>
.chapter-route-map { min-width: 0; }
.diagram-summary { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.diagram-summary > div { display: flex; align-items: center; gap: 9px; color: var(--text-secondary); font-size: 14px; line-height: 1.9; }
.diagram-summary > div > svg { color: var(--accent-ink); flex-shrink: 0; }
.diagram-summary strong { color: var(--text); font-weight: 600; margin-right: 5px; }
.summary-divider { margin: 0 10px; color: var(--muted); }
.diagram-summary button { display: flex; align-items: center; gap: 6px; color: var(--accent-ink); border: 1px solid var(--line); background: var(--surface-soft); border-radius: 7px; padding: 8px 10px; font-size: 14px; white-space: nowrap; }
.diagram-summary button:hover { background: var(--surface-hover); }
.diagram-summary button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.route-node { cursor: pointer; outline: none; }
.root-node { cursor: grab; }
.diagram-focus-ring { display: none; }
.route-node:focus-visible .diagram-focus-ring { display: block; }
.route-node:not(.root-node):hover > rect:nth-of-type(2) { stroke: #a18ac1; stroke-width: 2; }
.diagram-note { margin: 12px 2px 0; font-size: 16px; color: var(--text-secondary); line-height: 1.85; }
.route-navigation { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; padding: 14px; margin-bottom: 13px; border: 1px solid var(--line); border-radius: 9px; background: var(--surface-soft); }
.route-navigation label { margin: 0; min-width: 190px; max-width: 320px; color: var(--text-secondary); font-size: 14px; }
.route-navigation select { display: block; margin-top: 5px; padding: 8px 10px; font-size: 16px; background: var(--surface); color: var(--text); border-color: var(--line); }
.volume-progress { flex: 1; min-width: 200px; display: grid; gap: 5px; font-size: 14px; color: var(--text-secondary); }
.volume-progress strong { font-size: 16px; color: var(--text); font-weight: 500; }
.route-pages { display: flex; align-items: center; gap: 9px; font-size: 14px; color: var(--text-secondary); }
.route-pages button { padding: 7px 11px; border: 1px solid var(--line); border-radius: 7px; color: var(--text); background: var(--surface); font-size: 14px; }
.route-pages button:hover:not(:disabled) { background: var(--surface-hover); }
.route-pages button:focus-visible, .route-navigation select:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (max-width: 700px) { .diagram-summary { align-items: flex-start; flex-wrap: wrap; } .diagram-summary button { margin-left: auto; } }
</style>
