<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Activity, ChevronLeft, ChevronRight, CircleAlert, FileText, RefreshCw, Save, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import { climaxLabels, currentRhythm, hasRhythm, hookLabels, latestClimax, needsRhythmReview, payoffLabels, rhythmFields, rhythmRuns } from '../rhythm'
import type { RhythmBoard, RhythmChapter, RhythmFields } from '../rhythm'

const props = defineProps<{ workId: string; title: string; chapterId: string; openChapter: (id: string) => Promise<void> }>()
const emit = defineEmits<{ close: [] }>()
const panel = ref<HTMLElement | null>(null)
const detail = ref<HTMLElement | null>(null)
const timeline = ref<HTMLElement | null>(null)
const board = ref<RhythmBoard | null>(null)
const selectedId = ref('')
const page = ref(0)
const minimumRun = ref(3)
const jumpNumber = ref<number | ''>('')
const draft = ref<RhythmFields>(rhythmFields(null))
const baseline = ref<RhythmFields>(rhythmFields(null))
const baseAnnotation = ref(0)
const baseChapter = ref(0)
const needsRefresh = ref(false)
const operation = ref<'reload' | 'save' | 'open' | ''>('')
const error = ref('')
const message = ref('')
let alive = true
let previousFocus: HTMLElement | null = null

const pageSize = 16
const chapters = computed(() => board.value?.chapters ?? [])
const pageCount = computed(() => Math.max(1, Math.ceil(chapters.value.length / pageSize)))
const visible = computed(() => chapters.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const timelineCells = computed(() => visible.value.map(chapter => ({ chapter, mark: currentRhythm(chapter), stale: needsRhythmReview(chapter) })))
const wordScale = computed(() => Math.max(1, ...visible.value.map(chapter => chapter.word_count), board.value?.target_words ?? 1))
const selected = computed(() => chapters.value.find(chapter => chapter.id === selectedId.value))
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(baseline.value))
const written = computed(() => chapters.value.filter(chapter => chapter.word_count > 0))
const averageWords = computed(() => written.value.length ? Math.round(written.value.reduce((count, chapter) => count + chapter.word_count, 0) / written.value.length) : 0)
const markedCount = computed(() => written.value.filter(chapter => hasRhythm(currentRhythm(chapter))).length)
const staleCount = computed(() => chapters.value.filter(needsRhythmReview).length)
const runs = computed(() => rhythmRuns(chapters.value, minimumRun.value))
const peaks = computed(() => [{ label: '小高潮', latest: latestClimax(chapters.value, 'minor') }, { label: '大高潮', latest: latestClimax(chapters.value, 'major') }])
const versionChanged = computed(() => !!selected.value && (selected.value.draft_version !== baseChapter.value
  || (selected.value.annotation?.version ?? 0) !== baseAnnotation.value))
const canSave = computed(() => !!selected.value?.word_count && !operation.value && !needsRefresh.value && !versionChanged.value
  && (dirty.value || needsRhythmReview(selected.value)) && Array.from(draft.value.note).length <= 600)

function labelMark(chapter: RhythmChapter) {
  if (needsRhythmReview(chapter)) return '待复核'
  if (!chapter.word_count) return '待写'
  if (hasRhythm(currentRhythm(chapter))) return '已标记'
  return '未标记'
}
function safeToLeave() { return !dirty.value || window.confirm('放弃本章尚未保存的节奏标记？') }
function bindForm(chapter: RhythmChapter) {
  draft.value = rhythmFields(chapter.annotation)
  baseline.value = rhythmFields(chapter.annotation)
  baseAnnotation.value = chapter.annotation?.version ?? 0
  baseChapter.value = chapter.draft_version
  needsRefresh.value = false
}
function select(chapter: RhythmChapter) {
  if (selectedId.value === chapter.id) return true
  if (operation.value || !safeToLeave()) return false
  selectedId.value = chapter.id
  bindForm(chapter)
  message.value = ''
  error.value = ''
  return true
}
async function showChapter(chapter: RhythmChapter, focusDetails = false) {
  if (!select(chapter)) return
  page.value = Math.floor(chapters.value.findIndex(item => item.id === chapter.id) / pageSize)
  await nextTick()
  timeline.value?.querySelector<HTMLElement>('button[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  if (focusDetails) detail.value?.focus()
}
function changePage(next: number) {
  if (operation.value || next < 0 || next >= pageCount.value) return
  page.value = next
  if (timeline.value) timeline.value.scrollLeft = 0
}
async function goToNumber() {
  const chapter = chapters.value.find(item => item.number === jumpNumber.value)
  if (chapter) await showChapter(chapter)
  else error.value = '没有找到这个章号。'
}
function friendlyError(failure: unknown) { return failure instanceof Error ? failure.message : '操作未完成，请重试。' }
async function refresh() {
  if (operation.value) return
  operation.value = 'reload'
  error.value = ''
  message.value = ''
  try {
    const data = await api<RhythmBoard>(`/works/${props.workId}/rhythm`)
    if (!alive) return
    const index = data.chapters.findIndex(chapter => chapter.id === (selectedId.value || props.chapterId))
    const choice = data.chapters[Math.max(index, 0)]
    const keepEdits = dirty.value
    board.value = data
    if (choice) {
      if (!keepEdits) bindForm(choice)
      else needsRefresh.value = false
      selectedId.value = choice.id
      page.value = Math.floor(Math.max(index, 0) / pageSize)
      await nextTick()
      timeline.value?.querySelector<HTMLElement>('button[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  } catch (failure) { if (alive) error.value = friendlyError(failure) }
  finally { if (alive) operation.value = '' }
}
function loadLatest() {
  if (selected.value && safeToLeave()) { bindForm(selected.value); error.value = '' }
}
function keepChanges() {
  if (!selected.value || !window.confirm('已对照最新标记和正文版本？保存时将使用表单里的全部标记。')) return
  baseline.value = rhythmFields(selected.value.annotation)
  baseAnnotation.value = selected.value.annotation?.version ?? 0
  baseChapter.value = selected.value.draft_version
  needsRefresh.value = false
  error.value = ''
}
async function save() {
  const chapter = selected.value
  if (!chapter || !canSave.value) return
  operation.value = 'save'
  error.value = ''
  message.value = ''
  try {
    const result = await api<RhythmChapter>(`/works/${props.workId}/rhythm/${chapter.id}`,
      json('PUT', { ...draft.value, expected_version: baseAnnotation.value, expected_draft_version: baseChapter.value }))
    if (!alive || !board.value) return
    board.value.chapters = board.value.chapters.map(item => item.id === result.id ? result : item)
    bindForm(result)
    message.value = '节奏标记已保存。'
  } catch (failure) {
    if (!alive) return
    if (failure instanceof ApiError && failure.status === 409) needsRefresh.value = true
    error.value = friendlyError(failure)
  } finally { if (alive) operation.value = '' }
}
async function openManuscript() {
  if (operation.value || !selected.value || !safeToLeave()) return
  operation.value = 'open'
  error.value = ''
  try { await props.openChapter(selected.value.id) }
  catch (failure) { if (alive) error.value = friendlyError(failure) }
  finally { if (alive) operation.value = '' }
}
function close() { if (!operation.value && safeToLeave()) emit('close') }
function handleKeys(event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Escape' || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's')) {
    event.preventDefault()
    event.stopImmediatePropagation()
    if (event.key === 'Escape') close()
    else void save()
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = Array.from(panel.value.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]'))
    .filter(element => element.getClientRects().length > 0)
  const first = items[0], last = items.at(-1)
  const outside = !items.includes(document.activeElement as HTMLElement)
  if (event.shiftKey && (outside || document.activeElement === first)) { event.preventDefault(); (last ?? panel.value).focus() }
  else if (!event.shiftKey && (outside || document.activeElement === last)) { event.preventDefault(); (first ?? panel.value).focus() }
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || operation.value === 'save') { event.preventDefault(); event.returnValue = '' }
}

onMounted(() => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  panel.value?.focus()
  window.addEventListener('keydown', handleKeys, true)
  window.addEventListener('beforeunload', beforeUnload)
  void refresh()
})
onBeforeUnmount(() => {
  alive = false
  window.removeEventListener('keydown', handleKeys, true)
  window.removeEventListener('beforeunload', beforeUnload)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="modal-backdrop rhythm-backdrop" @click.self="close">
    <section ref="panel" class="modal rhythm-dialog" role="dialog" aria-modal="true" aria-labelledby="rhythm-title" tabindex="-1">
      <header class="rhythm-heading">
        <div><h2 id="rhythm-title"><Activity :size="22" />节奏看板</h2><p>{{ title }}</p></div>
        <div class="rhythm-actions"><button class="button secondary compact" :disabled="!!operation" @click="refresh"><RefreshCw :size="16" />刷新</button><button class="icon-button" aria-label="关闭节奏看板" :disabled="!!operation" @click="close"><X :size="22" /></button></div>
      </header>
      <div class="rhythm-body">
        <div v-if="error" class="rhythm-alert" role="alert"><CircleAlert :size="17" />{{ error }}</div>
        <p v-if="operation === 'reload'" class="muted" role="status">正在读取节奏看板…</p>
        <div v-if="board" class="rhythm-summary">
          <div><strong>{{ written.length }}</strong><span>已写章节</span></div>
          <div><strong>{{ averageWords.toLocaleString() }}</strong><span>章均字数 · 目标 {{ board.target_words.toLocaleString() }}</span></div>
          <div><strong>{{ markedCount }} / {{ written.length }}</strong><span>有效标记 · {{ staleCount }} 章待复核</span></div>
        </div>
        <p v-if="board && !chapters.length" class="muted">写入并保存章节后，可以在这里标记节奏。</p>
        <template v-if="chapters.length">
          <div class="timeline-header">
            <h3>章节时间线</h3>
            <div class="rhythm-actions">
              <form class="chapter-jump" @submit.prevent="goToNumber"><input v-model="jumpNumber" type="number" min="1" max="100000" placeholder="章号" aria-label="输入章号" /><button class="button secondary compact" :disabled="!jumpNumber || !!operation">跳转</button></form>
              <button class="icon-button" aria-label="前一页章节" :disabled="page === 0 || !!operation" @click="changePage(page - 1)"><ChevronLeft :size="21" /></button><span class="page-position">{{ page + 1 }} / {{ pageCount }}</span><button class="icon-button" aria-label="后一页章节" :disabled="page + 1 >= pageCount || !!operation" @click="changePage(page + 1)"><ChevronRight :size="21" /></button>
            </div>
          </div>
          <p class="muted timeline-hint">点击章节查看或编辑标记。字数按本页最长章节与目标字数缩放。</p>
          <div ref="timeline" class="timeline-scroll" tabindex="0" role="region" aria-label="可横向滚动的章节时间线">
            <div class="timeline-grid" :style="{ gridTemplateColumns: `92px repeat(${visible.length}, minmax(66px, 1fr))` }">
              <div class="timeline-column axis" aria-hidden="true"><span>章节</span><span>字数</span><span>冲突 0–5</span><span>主要爽点</span><span>章末钩子</span><span>高潮</span><span>状态</span></div>
              <button v-for="{ chapter, mark, stale } in timelineCells" :key="chapter.id" class="timeline-column chapter-column" type="button" :aria-pressed="selectedId === chapter.id" :disabled="!!operation" :title="chapter.title" @click="showChapter(chapter, true)">
                <strong>第 {{ chapter.number }} 章</strong>
                <span class="bar-cell"><span class="bar-track words" aria-hidden="true"><i v-if="chapter.word_count" :style="{ height: `${100 * chapter.word_count / wordScale}%` }" /></span><span>{{ chapter.word_count.toLocaleString() }}<span class="sr-only"> 字</span></span></span>
                <span class="bar-cell"><span class="bar-track intensity" aria-hidden="true"><i v-if="mark?.conflict != null" :style="{ height: `${20 * mark.conflict}%` }" /></span><span><span class="sr-only">冲突强度 </span>{{ mark?.conflict ?? '—' }}</span></span>
                <span><span class="sr-only">主要爽点 </span>{{ mark?.payoff == null ? '—' : payoffLabels[mark.payoff] }}</span>
                <span><span class="sr-only">章末钩子 </span>{{ mark?.hook == null ? '—' : hookLabels[mark.hook] }}</span>
                <span class="climax-text">{{ mark?.climax == null ? '—' : climaxLabels[mark.climax] }}</span>
                <span class="mark-status" :class="{ stale }">{{ labelMark(chapter) }}</span>
              </button>
            </div>
          </div>

          <section class="peak-row" aria-label="距最近高潮">
            <div v-for="peak in peaks" :key="peak.label">
              <button v-if="peak.latest" class="peak-link" :disabled="!!operation" @click="showChapter(peak.latest.start, true)">最近{{ peak.label }} · 第 {{ peak.latest.start.number }} 章</button>
              <span v-else class="muted">{{ peak.label }}尚无有效标记</span>
              <p v-if="peak.latest">此后已写 {{ peak.latest.chapters }} 章 · {{ peak.latest.words.toLocaleString() }} 字</p>
            </div>
          </section>

          <details class="rhythm-insights">
            <summary>节奏提示 · {{ runs.length }} 处</summary>
            <label>连续至少 <select v-model="minimumRun" aria-label="连续章数"><option v-for="threshold in [2, 3, 4, 5, 6]" :key="threshold" :value="threshold">{{ threshold }}</option></select> 章</label>
            <p class="muted">根据有效标记提示连续无爽点、无钩子或钩子同类。未标记或待复核的章节会断开统计。</p>
            <ul v-if="runs.length" class="insight-list"><li v-for="run in runs" :key="`${run.start.id}:${run.label}`"><button class="peak-link" :disabled="!!operation" @click="showChapter(run.start, true)">第 {{ run.start.number }}–{{ run.end.number }} 章</button><span>{{ run.length }} 章{{ run.label }}</span></li></ul>
            <p v-else class="muted">当前有效标记里没有符合此条件的连续章节。</p>
          </details>

          <section v-if="selected" ref="detail" class="rhythm-detail" tabindex="-1" aria-labelledby="rhythm-chapter-title">
            <div class="timeline-header"><div><h3 id="rhythm-chapter-title">第 {{ selected.number }} 章 · {{ selected.title }}</h3><p class="muted">{{ selected.word_count.toLocaleString() }} 字 · 正文 v{{ selected.draft_version }} · {{ selected.confirmed ? '已确认' : '待审稿' }}</p></div><button class="button secondary compact" :disabled="!!operation" @click="openManuscript"><FileText :size="16" />打开正文</button></div>
            <p v-if="needsRhythmReview(selected)" class="rhythm-alert"><CircleAlert :size="17" />原标记对应正文 v{{ selected.annotation?.draft_version }}。核对本章后，保存标记即可用于当前统计。</p>
            <p v-if="!selected.word_count" class="muted">保存正文后可编辑本章节奏标记。</p>
            <div v-if="versionChanged" class="stale-copy">
              <p>看板读到了新版本。请对照最新标记，保存前核对对应正文。</p>
              <p>冲突 {{ selected.annotation?.conflict ?? '未标记' }} · 爽点 {{ selected.annotation?.payoff == null ? '未标记' : payoffLabels[selected.annotation.payoff] }} · 钩子 {{ selected.annotation?.hook == null ? '未标记' : hookLabels[selected.annotation.hook] }} · {{ selected.annotation?.climax == null ? '高潮未标记' : climaxLabels[selected.annotation.climax] }}</p>
              <p class="preserve-lines">{{ selected.annotation?.note || '最新标记无备注。' }}</p>
              <div class="rhythm-actions"><button type="button" class="button secondary compact" :disabled="!!operation" @click="loadLatest">载入最新标记</button><button type="button" class="button secondary compact" :disabled="!!operation" @click="keepChanges">核对后保留表单</button></div>
            </div>
            <form @submit.prevent="save">
              <fieldset :disabled="!!operation || !selected.word_count">
                <div class="rhythm-fields">
                  <label>冲突强度<select v-model="draft.conflict"><option :value="null">未标记</option><option v-for="score in [0, 1, 2, 3, 4, 5]" :key="score" :value="score">{{ score }}{{ score === 0 ? ' · 平缓' : score === 5 ? ' · 激烈' : '' }}</option></select></label>
                  <label>主要爽点<select v-model="draft.payoff"><option :value="null">未标记</option><option v-for="(label, key) in payoffLabels" :key="key" :value="key">{{ label }}</option></select></label>
                  <label>章末钩子<select v-model="draft.hook"><option :value="null">未标记</option><option v-for="(label, key) in hookLabels" :key="key" :value="key">{{ label }}</option></select></label>
                  <label>高潮<select v-model="draft.climax"><option :value="null">未标记</option><option v-for="(label, key) in climaxLabels" :key="key" :value="key">{{ label }}</option></select></label>
                </div>
                <label>节奏备注<textarea v-model="draft.note" rows="2" placeholder="例如：这一章刻意放缓，留给角色消化上章的消息。" /></label>
                <p v-if="Array.from(draft.note).length > 600" class="rhythm-alert">备注最多 600 字符。</p>
                <div class="rhythm-actions form-actions"><span v-if="message" class="muted" role="status">{{ message }}</span><button class="button primary compact" :disabled="!canSave"><Save :size="16" />{{ !dirty && needsRhythmReview(selected) ? '按当前稿确认标记' : '保存标记' }}</button></div>
              </fieldset>
            </form>
          </section>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.rhythm-backdrop { z-index: 128; }
.rhythm-dialog { width: min(1160px, 100%); display: flex; flex-direction: column; padding: 20px 24px; overflow: hidden; outline: none; }
.rhythm-heading, .timeline-header { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 8px 16px; }
.rhythm-heading h2 { margin: 0; display: flex; align-items: center; gap: 8px; }
.rhythm-heading h2 svg, .climax-text { color: var(--accent-ink); }
.rhythm-heading p { margin: 4px 0 0; color: var(--muted); overflow-wrap: anywhere; }
.rhythm-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.rhythm-body { min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding-right: 4px; }
.rhythm-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 14px 0; }
.rhythm-summary > div, .peak-row > div { display: grid; gap: 3px; padding: 9px 12px; border-radius: 8px; background: var(--surface-soft); }
.rhythm-summary strong { font-size: 1.16rem; }
.rhythm-summary span, .muted, .page-position { font-size: .9rem; color: var(--muted); }
.timeline-header { align-items: center; }
.timeline-header h3 { margin: 0; overflow-wrap: anywhere; }
.timeline-header p { margin: 4px 0 0; }
.chapter-jump { display: flex; gap: 5px; }
.chapter-jump input { width: 66px; }
.rhythm-dialog :is(input,select,textarea) { min-width: 0; padding: 6px 8px; border: 1px solid var(--line); border-radius: 7px; color: var(--text); background: var(--surface); font: inherit; }
.timeline-hint { margin: 5px 0 8px; }
.timeline-scroll { overflow-x: auto; border: 1px solid var(--line); border-radius: 9px; }
.timeline-grid { display: grid; min-width: max-content; }
.timeline-column { display: grid; grid-template-rows: 34px 78px 63px 37px 37px 37px 31px; min-width: 0; align-items: stretch; padding: 0; }
.timeline-column > * { display: grid; place-content: center; margin: 0; border-bottom: 1px solid var(--line); padding: 3px; text-align: center; font-size: .82rem; white-space: nowrap; }
.timeline-column > :last-child { border-bottom: 0; }
.axis { position: sticky; left: 0; z-index: 1; color: var(--muted); background: var(--surface-soft); border-right: 1px solid var(--line); }
.chapter-column { border: 0; border-right: 1px solid var(--line); background: var(--surface); }
.chapter-column:last-child { border-right: 0; }
.chapter-column[aria-pressed="true"], .chapter-column:hover { background: var(--soft); }
.chapter-column[aria-pressed="true"] > strong { color: var(--accent-ink); box-shadow: inset 0 2px var(--accent); }
.bar-cell { gap: 1px; font-variant-numeric: tabular-nums; }
.bar-track { width: 14px; margin: auto; border-radius: 3px; background: var(--line); display: flex; align-items: flex-end; }
.bar-track.words { height: 48px; }
.bar-track.intensity { height: 33px; }
.bar-track i { width: 100%; border-radius: 3px; min-height: 2px; background: var(--accent); }
.bar-track.intensity i { background: var(--warning-text); }
.mark-status { color: var(--muted); }
.mark-status.stale { color: var(--warning-text); font-weight: 600; }
.peak-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 10px 0; }
.peak-row p { color: var(--muted); font-size: .9rem; margin: 0; }
.peak-link { justify-self: start; border: 0; background: none; padding: 0; text-align: left; color: var(--accent-ink); text-decoration: underline; text-underline-offset: 2px; }
.rhythm-insights, .rhythm-detail { border: 1px solid var(--line); padding: 11px 12px; border-radius: 9px; margin-top: 10px; }
.rhythm-insights summary { cursor: pointer; margin-bottom: 3px; }
.rhythm-insights label { margin-top: 8px; display: inline-flex; align-items: center; gap: 6px; }
.rhythm-insights p { margin: 6px 0; }
.insight-list { list-style: none; padding: 0; display: grid; gap: 6px; max-height: 210px; overflow: auto; }
.insight-list li { display: flex; flex-wrap: wrap; gap: 5px 12px; }
.rhythm-detail { background: var(--surface-soft); outline-offset: -2px; }
.rhythm-detail fieldset { border: 0; min-width: 0; margin: 10px 0 0; padding: 0; display: grid; gap: 9px; }
.rhythm-fields { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.rhythm-detail label { display: grid; gap: 4px; }
.rhythm-detail textarea { resize: vertical; line-height: 1.65; }
.form-actions { justify-content: flex-end; }
.rhythm-alert, .stale-copy { background: var(--warning-bg); color: var(--warning-text); border-radius: 8px; padding: 8px 10px; margin: 8px 0; overflow-wrap: anywhere; }
.rhythm-alert { display: flex; align-items: flex-start; gap: 6px; }
.rhythm-alert svg { flex-shrink: 0; margin-top: 3px; }
.stale-copy p { margin: 0 0 7px; }
.preserve-lines { white-space: pre-wrap; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
@media (max-width: 680px) {
  .rhythm-dialog { max-height: calc(100dvh - 26px); padding: 12px; }
  .rhythm-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .rhythm-summary > div, .peak-row > div { padding: 8px; }
  .rhythm-heading .rhythm-actions { margin-left: auto; }
}
</style>
