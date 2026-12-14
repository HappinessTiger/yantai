<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { PlanDocument, PlanVolume } from '../../planning/types'
import { regionTrail } from '../../planning/document'
import ChapterRouteMap from './ChapterRouteMap.vue'
import WorldRegionMap from './WorldRegionMap.vue'

const props = defineProps<{ document: PlanDocument | null | undefined; focusVolumeId?: string | null; focusChapterNumber?: number | null }>()
const view = ref<'summary' | 'route' | 'map'>('summary')
const selectedId = ref('')
const counties = computed(() => props.document?.regions.filter(region => region.kind === '县') ?? [])
const totalExpanded = computed(() => props.document?.volumes.reduce((sum, volume) => sum + volume.chapters.length, 0) ?? 0)
const pages = ref<Record<string, number>>({})
function pageFor(volume: PlanVolume): number { return Math.min(pages.value[volume.id] ?? 0, Math.max(0, Math.ceil(volume.chapters.length / 20) - 1)) }
function visibleChapters(volume: PlanVolume) { return volume.chapters.slice(pageFor(volume) * 20, pageFor(volume) * 20 + 20) }
watch(() => [props.document, props.focusVolumeId, props.focusChapterNumber] as const, () => {
  const volume = props.document?.volumes.find(item => item.id === props.focusVolumeId)
  if (!volume) return
  const index = volume.chapters.findIndex(chapter => chapter.number === props.focusChapterNumber)
  selectedId.value = index >= 0 ? volume.chapters[index]!.id : volume.id
  pages.value[volume.id] = index >= 0 ? Math.floor(index / 20) : 0
}, { immediate: true })
function locationNames(ids: string[]) {
  return ids.map(id => props.document?.regions.find(region => region.id === id)?.name ?? '待核对地点').join('、')
}
</script>

<template>
  <div class="plan-readable-preview">
    <p v-if="!document" class="preview-empty">尚无规划内容。</p>
    <template v-else>
      <div class="preview-switch" role="group" aria-label="规划预览方式">
        <button :class="{ active: view === 'summary' }" @click="view = 'summary'">内容概要</button>
        <button :class="{ active: view === 'route' }" @click="view = 'route'">章节路线图</button>
        <button :class="{ active: view === 'map' }" @click="view = 'map'">世界地图</button>
      </div>
      <ChapterRouteMap v-if="view === 'route'" :document="document" :selected-id="selectedId" readonly @select="selectedId = $event.id" />
      <WorldRegionMap v-else-if="view === 'map'" :document="document" :selected-id="selectedId" readonly @select="selectedId = $event.id" />
      <div v-else class="preview-summary">
        <h4>{{ document.title }}</h4>
        <p class="preview-counts">{{ document.volumes.length }} 卷 · 已展开 {{ totalExpanded }} 章 · {{ counties.length }} 县</p>
        <p>{{ document.premise }}</p>
        <section v-if="document.world_rules.length"><h5>世界规则</h5><ul><li v-for="(rule, index) in document.world_rules" :key="index">{{ rule }}</li></ul></section>
        <section v-if="document.characters.length"><h5>主要人物</h5><article v-for="person in document.characters" :key="person.id"><strong>{{ person.name }}</strong><p>{{ person.personality }}</p><p class="preview-detail">目标：{{ person.goal || '待补充' }}</p></article></section>
        <section><h5>分卷与章节路线</h5><details v-for="(volume, index) in document.volumes" :key="volume.id" :open="focusVolumeId ? volume.id === focusVolumeId : index === 0"><summary>{{ volume.title }} · 第 {{ volume.start_chapter }}–{{ volume.end_chapter }} 章</summary><p class="preview-detail">已展开 {{ volume.chapters.length }} / {{ volume.end_chapter - volume.start_chapter + 1 }} 章</p><p>{{ volume.summary }}</p><div v-if="volume.chapters.length > 20" class="preview-pagination"><button :disabled="pageFor(volume) === 0" @click="pages[volume.id] = pageFor(volume) - 1">上一页</button><span>{{ pageFor(volume) + 1 }} / {{ Math.ceil(volume.chapters.length / 20) }}</span><button :disabled="(pageFor(volume) + 1) * 20 >= volume.chapters.length" @click="pages[volume.id] = pageFor(volume) + 1">下一页</button></div><article v-for="chapter in visibleChapters(volume)" :key="chapter.id"><strong>第 {{ chapter.number }} 章 · {{ chapter.title }}</strong><p>{{ chapter.summary }}</p><p class="preview-detail">目标：{{ chapter.goal || '待补充' }}</p><p class="preview-detail">地点：{{ locationNames(chapter.location_ids) }}</p></article><p v-if="!volume.chapters.length" class="preview-detail">该卷保留整体方向，尚未逐章展开。</p><p v-else-if="volume.chapters.length < volume.end_chapter - volume.start_chapter + 1" class="preview-detail">后续第 {{ volume.start_chapter + volume.chapters.length }}–{{ volume.end_chapter }} 章尚待展开。</p></details></section>
        <section><h5>地区与主要地点</h5><article v-for="region in document.regions" :key="region.id"><strong>{{ regionTrail(document.regions, region.id) }}</strong><p>{{ region.description || '区域说明待补充' }}</p><p v-if="region.landmarks.length" class="preview-detail">主要地点：{{ region.landmarks.join('、') }}</p></article></section>
        <section v-if="document.links.length"><h5>县域连接</h5><article v-for="link in document.links" :key="link.id"><strong>{{ locationNames([link.from_id, link.to_id]) }} · {{ link.kind }}</strong><p>{{ link.description || '连接说明待补充' }}</p></article></section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.plan-readable-preview { min-width: 0; font-size: 16px; color: var(--text); }
.preview-switch { display: flex; gap: 5px; flex-wrap: wrap; margin: 4px 0 18px; padding: 5px; background: var(--surface-soft); border-radius: 8px; }
.preview-switch button { flex: 1; border: 0; padding: 8px 9px; border-radius: 5px; color: var(--text-secondary); background: transparent; font-size: 14px; white-space: nowrap; }
.preview-switch button:hover { background: var(--surface-hover); color: var(--accent-ink); }
.preview-switch button.active { color: var(--accent-ink); background: var(--surface); box-shadow: var(--shadow); }
.preview-switch button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.preview-summary { line-height: 1.8; overflow-wrap: anywhere; }
.preview-summary h4 { font-size: 18px; color: var(--text); margin: 0 0 4px; }
.preview-summary h5 { font-size: 16px; color: var(--text); margin: 0 0 10px; }
.preview-summary section { margin-top: 22px; }
.preview-summary article { border-left: 2px solid var(--line); padding-left: 12px; margin: 12px 0; }
.preview-summary p { white-space: pre-wrap; margin: 4px 0; }
.preview-summary ul { margin: 0; padding-left: 20px; }
.preview-summary details { padding: 10px 0; border-bottom: 1px solid var(--line); }
.preview-summary summary { cursor: pointer; font-weight: 600; }
.preview-summary summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 3px; }
.preview-counts, .preview-detail, .preview-empty { color: var(--text-secondary); }
.preview-empty { padding: 18px 0; }
.preview-pagination { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 12px 0; font-size: 14px; color: var(--text-secondary); }
.preview-pagination button { border: 1px solid var(--line); border-radius: 6px; padding: 6px 9px; color: var(--text); background: var(--surface-soft); font-size: 14px; }
.preview-pagination button:hover:not(:disabled) { background: var(--surface-hover); }
</style>
