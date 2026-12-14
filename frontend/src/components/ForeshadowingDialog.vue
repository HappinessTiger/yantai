<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Archive, Bookmark, CircleAlert, Plus, RefreshCw, X } from 'lucide-vue-next'
import { api, json } from '../api'
import { selectedEvidence } from '../foreshadowing'
import type { EventKind, StoryThread, ThreadBoard, ThreadEvent, ThreadPlan, ThreadSource } from '../foreshadowing'

const props = defineProps<{ workId: string; title: string; currentChapterId: string; initialThreadId?: string }>()
const emit = defineEmits<{ close: [] }>()

const kinds = { clue: '伏笔', mystery: '悬念', promise: '人物承诺', goal: '阶段目标' } as const
const events = { planted: '埋设', advanced: '推进', resolved: '回收' } as const
const statuses = { planned: '计划中', planted: '已埋设', advanced: '推进中', resolved: '已回收' } as const
const timing = { none: '', upcoming: '尚未到期', in_window: '在回收区间', overdue: '已超期' } as const
const filters = { all: '全部线索', open: '未回收', in_window: '在回收区间', overdue: '已超期', review: '待复核', resolved: '已回收', archived: '已归档' } as const

const panel = ref<HTMLElement | null>(null)
const planTitle = ref<HTMLInputElement | null>(null)
const sourceText = ref<HTMLTextAreaElement | null>(null)
const board = ref<ThreadBoard | null>(null)
const selectedId = ref(props.initialThreadId ?? '')
const filter = ref<keyof typeof filters>('all')
const search = ref('')
const busy = ref(false)
const error = ref('')
const feedback = ref('')
const plan = ref<ThreadPlan | null>(null)
const event = ref<{ kind: EventKind; repairId: string; chapterId: string; note: string } | null>(null)
const baseVersion = ref<number | null>(null)
const quote = ref<{ start: number; quote: string } | null>(null)
const draftSource = ref<Pick<ThreadSource, 'content' | 'revision_id'> | null>(null)
const sourceError = ref('')
const sourceRetry = ref(0)
const readingSource = ref(false)
const preview = ref<{ eventId: string; source: ThreadSource | null } | null>(null)
let mounted = true
let sourceRequest = 0
let previousFocus: HTMLElement | null = null

const endpoint = `/works/${props.workId}/foreshadowing`
function listUrl(id: string) { return id ? `${endpoint}?selected_id=${encodeURIComponent(id)}` : endpoint }
const selected = computed(() => board.value?.entries.find(entry => entry.id === selectedId.value))
const formOpen = computed(() => !!plan.value || !!event.value)
const versionChanged = computed(() => formOpen.value && baseVersion.value !== null && selected.value?.version !== baseVersion.value)
const lastEvent = computed(() => selected.value?.events.at(-1))
const eligibleChapters = computed(() => {
  const record = selected.value?.events.find(item => item.id === event.value?.repairId)
  const chapters = board.value?.chapters ?? []
  if (event.value?.repairId) return chapters.filter(chapter => chapter.id === record?.chapter_id)
  return chapters.filter(chapter => chapter.number >= (lastEvent.value?.chapter_number ?? 1))
})
const sourceChapter = computed(() => eligibleChapters.value.find(chapter => chapter.id === event.value?.chapterId))
const counts = computed(() => {
  const active = board.value?.entries.filter(entry => !entry.archived) ?? []
  return {
    overdue: active.filter(entry => entry.timing === 'overdue').length,
    review: active.filter(entry => entry.needs_review).length,
  }
})
const visible = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return (board.value?.entries ?? []).filter(entry => {
    if (entry.archived !== (filter.value === 'archived')) return false
    if (keyword && !`${entry.title}\n${entry.detail}`.toLocaleLowerCase().includes(keyword)) return false
    switch (filter.value) {
      case 'open': return entry.status !== 'resolved' || entry.needs_review
      case 'resolved': return entry.status === 'resolved' && !entry.needs_review
      case 'review': return entry.needs_review
      case 'in_window': case 'overdue': return entry.timing === filter.value
      default: return true
    }
  }).sort((a, b) => Number(b.timing === 'overdue') - Number(a.timing === 'overdue')
    || Number(b.priority === 'high') - Number(a.priority === 'high'))
})
const highlightedSource = computed(() => {
  const source = preview.value?.source
  if (!source) return null
  const points = Array.from(source.content)
  return { before: points.slice(0, source.start).join(''), quote: source.quote, after: points.slice(source.end).join('') }
})

function length(text: string) { return Array.from(text).length }
function message(failure: unknown) { return failure instanceof Error ? failure.message : '操作未完成，请重试。' }
function planFields(entry: StoryThread): ThreadPlan {
  const { title, kind, detail, priority, due_start, due_end, archived } = entry
  return { title, kind, detail, priority, due_start, due_end, archived }
}
function windowLabel(entry: ThreadPlan) {
  if (entry.due_start === null) return '未设回收区间'
  if (entry.due_start === entry.due_end) return `计划第 ${entry.due_start} 章回收`
  return `计划第 ${entry.due_start} 至 ${entry.due_end} 章回收`
}
function statusLabel(entry: StoryThread) {
  if (entry.archived) return '已归档'
  if (entry.needs_review && entry.status === 'resolved') return '回收待复核'
  return statuses[entry.status]
}

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  feedback.value = ''
  try { await action() }
  catch (failure) { if (mounted) error.value = message(failure) }
  finally { if (mounted) busy.value = false }
}
async function refresh() {
  await run(async () => {
    const next = await api<ThreadBoard>(listUrl(selectedId.value))
    if (!mounted) return
    if (!board.value && next.entries.some(entry => entry.id === next.selected_id && entry.archived)) filter.value = 'archived'
    board.value = next
    preview.value = null
    selectedId.value = next.selected_id
  })
}
function resetForm() {
  plan.value = null
  event.value = null
  baseVersion.value = null
  preview.value = null
  error.value = ''
  feedback.value = ''
}
function discardForm() { return !formOpen.value || window.confirm('放弃这次尚未保存的台账编辑？') }
async function selectEntry(id: string) {
  if (selectedId.value === id || !discardForm()) return
  await run(async () => {
    const next = await api<ThreadBoard>(listUrl(id))
    if (!mounted) return
    resetForm()
    board.value = next
    selectedId.value = next.selected_id
  })
}
async function editPlan(entry?: StoryThread) {
  if (!discardForm()) return
  resetForm()
  plan.value = entry ? planFields(entry) : { title: '', kind: 'clue', detail: '', priority: 'normal', due_start: null, due_end: null, archived: false }
  baseVersion.value = entry?.version ?? null
  await nextTick()
  planTitle.value?.focus()
}
async function savePlan() {
  const payload = plan.value
  const version = baseVersion.value
  if (!payload || versionChanged.value) return
  if (!payload.title.trim() || length(payload.title.trim()) > 100 || length(payload.detail) > 2000) {
    error.value = '请填写 1 至 100 字符的标题，说明最多 2,000 字符。'
    return
  }
  const start = payload.due_start
  const end = payload.due_end
  if ((start !== null || end !== null) && (start === null || end === null || !Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end > 100000 || start > end)) {
    error.value = '回收区间请填写 1 至 100,000 之间的起止章，且起始章不得晚于结束章。'
    return
  }
  await run(async () => {
    const next = version === null
      ? await api<ThreadBoard>(endpoint, json('POST', payload))
      : await api<ThreadBoard>(`${endpoint}/${selectedId.value}`, json('PUT', { ...payload, expected_version: version }))
    if (!mounted) return
    board.value = next
    if (next.selected_id) selectedId.value = next.selected_id
    if (version === null) { filter.value = 'all'; search.value = '' }
    resetForm()
    feedback.value = '回收计划已保存。'
  })
}
async function toggleArchive(entry: StoryThread) {
  await run(async () => {
    const next = await api<ThreadBoard>(`${endpoint}/${entry.id}`, json('PUT', { ...planFields(entry), archived: !entry.archived, expected_version: entry.version }))
    if (!mounted) return
    board.value = next
    filter.value = entry.archived ? 'all' : 'archived'
    search.value = ''
    feedback.value = entry.archived ? '线索已恢复。' : '已归档，可在“已归档”筛选中恢复。'
  })
}
function editEvent(kind: EventKind, repair?: ThreadEvent) {
  const entry = selected.value
  if (!entry || !discardForm()) return
  resetForm()
  event.value = { kind, repairId: repair?.id ?? '', chapterId: repair?.chapter_id ?? '', note: repair?.note ?? '' }
  baseVersion.value = entry.version
  if (!repair) {
    const preferred = eligibleChapters.value.find(chapter => chapter.id === props.currentChapterId)
    event.value.chapterId = (preferred ?? eligibleChapters.value.at(-1))?.id ?? ''
  }
}
watch([() => sourceChapter.value?.revision_id, sourceRetry], async ([revisionId]) => {
  const request = ++sourceRequest
  const chapter = sourceChapter.value
  draftSource.value = null
  quote.value = null
  sourceError.value = ''
  readingSource.value = !!revisionId && !!chapter
  if (!revisionId || !chapter) return
  try {
    const result = await api<Pick<ThreadSource, 'content' | 'revision_id'>>(`${endpoint}/sources/${chapter.id}?revision_id=${encodeURIComponent(revisionId)}`)
    if (mounted && request === sourceRequest) draftSource.value = result
  } catch (failure) {
    if (mounted && request === sourceRequest) sourceError.value = message(failure)
  } finally { if (mounted && request === sourceRequest) readingSource.value = false }
})
function captureQuote() {
  if (!sourceText.value || !draftSource.value) return
  const { selectionStart, selectionEnd } = sourceText.value
  const selection = selectedEvidence(draftSource.value.content, selectionStart, selectionEnd)
  if (!selection) { error.value = '请先在确认稿中选中一段非空白正文，最多 600 字符。'; return }
  quote.value = selection
  error.value = ''
}
async function saveEvent() {
  if (!event.value || !selected.value || !draftSource.value || !sourceChapter.value || !quote.value || versionChanged.value) return
  const editing = event.value
  const payload = { ...quote.value, chapter_id: sourceChapter.value.id, revision_id: draftSource.value.revision_id,
    expected_version: baseVersion.value, note: editing.note }
  const url = `${endpoint}/${selected.value.id}/events`
  await run(async () => {
    const next = editing.repairId
      ? await api<ThreadBoard>(`${url}/${editing.repairId}`, json('PUT', payload))
      : await api<ThreadBoard>(url, json('POST', { ...payload, kind: editing.kind }))
    if (!mounted) return
    board.value = next
    resetForm()
    feedback.value = editing.repairId ? '出处已更新到最新确认稿。' : `已记录${events[editing.kind]}。`
  })
}
async function undoEvent(entry: StoryThread, record: ThreadEvent) {
  if (!window.confirm(`撤销第 ${record.chapter_number} 章的${events[record.kind]}记录？`)) return
  await run(async () => {
    const next = await api<ThreadBoard>(`${endpoint}/${entry.id}/events/${record.id}/undo`, json('POST', { expected_version: entry.version }))
    if (!mounted) return
    board.value = next
    preview.value = null
    feedback.value = '最近一条进展已撤销。'
  })
}
async function viewSource(entry: StoryThread, record: ThreadEvent) {
  if (preview.value?.eventId === record.id) { preview.value = null; return }
  await run(async () => {
    preview.value = null
    const source = await api<ThreadSource>(`${endpoint}/${entry.id}/events/${record.id}/source`)
    if (!mounted) return
    preview.value = { eventId: record.id, source }
    await nextTick()
    const article = panel.value?.querySelector('.thread-source')
    article?.scrollIntoView({ block: 'nearest' })
    article?.querySelector('mark')?.scrollIntoView({ block: 'center' })
  })
}
function rebasePlan() {
  if (!plan.value || !selected.value || !window.confirm('以当前版本为基础保留表单？保存时会使用表单中的各项计划设置。')) return
  baseVersion.value = selected.value.version
  plan.value.archived = selected.value.archived
  error.value = ''
}
function close() { if (!busy.value && discardForm()) emit('close') }
function handleKeys(key: KeyboardEvent) {
  if (key.key === 'Escape' && !key.isComposing) {
    key.preventDefault()
    key.stopImmediatePropagation()
    close()
  } else if ((key.ctrlKey || key.metaKey) && key.key.toLowerCase() === 's') {
    key.preventDefault()
    key.stopImmediatePropagation()
    feedback.value = '请使用表单下方的保存按钮。'
  } else if (key.key === 'Tab' && panel.value) {
    const items = Array.from(panel.value.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary'))
      .filter(item => item.getClientRects().length > 0)
    const outside = !items.includes(document.activeElement as HTMLElement)
    const first = items[0]
    const last = items.at(-1)
    if (key.shiftKey && (outside || document.activeElement === first)) { key.preventDefault(); (last ?? panel.value).focus() }
    else if (!key.shiftKey && (outside || document.activeElement === last)) { key.preventDefault(); (first ?? panel.value).focus() }
  }
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (formOpen.value || busy.value) { event.preventDefault(); event.returnValue = '' }
}
onMounted(() => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  panel.value?.focus()
  window.addEventListener('keydown', handleKeys, true)
  window.addEventListener('beforeunload', beforeUnload)
  void refresh()
})
onBeforeUnmount(() => {
  mounted = false
  window.removeEventListener('keydown', handleKeys, true)
  window.removeEventListener('beforeunload', beforeUnload)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="modal-backdrop threads-backdrop" @click.self="close">
    <section ref="panel" class="modal threads-dialog" role="dialog" aria-modal="true" aria-labelledby="threads-title" tabindex="-1">
      <header class="board-heading">
        <div><h2 id="threads-title"><Bookmark :size="22" />伏笔台账</h2><p>{{ title }}</p></div>
        <div class="buttons"><button class="button secondary compact" :disabled="busy" @click="refresh"><RefreshCw :size="15" />刷新</button><button class="icon-button" aria-label="关闭伏笔台账" :disabled="busy" @click="close"><X :size="22" /></button></div>
      </header>
      <div v-if="board" class="board-summary">
        <span>{{ board.latest_chapter ? `正文写到第 ${board.latest_chapter} 章` : '尚无已保存正文' }}</span>
        <button class="summary-link" :class="{ warning: counts.overdue }" :disabled="busy" @click="filter = 'overdue'">{{ counts.overdue }} 条超期</button>
        <button class="summary-link" :class="{ warning: counts.review }" :disabled="busy" @click="filter = 'review'">{{ counts.review }} 条待复核</button>
      </div>
      <div v-if="error" class="thread-alert" role="alert"><CircleAlert :size="17" />{{ error }}</div>
      <p v-else-if="feedback" class="board-feedback" role="status">{{ feedback }}</p>
      <p v-if="!board && busy" class="board-feedback" role="status">正在读取台账…</p>

      <div v-if="board" class="board-layout">
        <aside class="thread-list">
          <button class="button primary compact full-width" :disabled="busy" @click="editPlan()"><Plus :size="17" />新增线索</button>
          <input v-model="search" type="search" aria-label="搜索线索" placeholder="搜索标题或计划说明" />
          <select v-model="filter" aria-label="筛选线索"><option v-for="(label, key) in filters" :key="key" :value="key">{{ label }}</option></select>
          <div class="thread-items">
            <button v-for="entry in visible" :key="entry.id" class="thread-item" :aria-pressed="selectedId === entry.id" :disabled="busy" @click="selectEntry(entry.id)">
              <strong>{{ entry.title }}</strong>
              <span>{{ kinds[entry.kind] }} · {{ statusLabel(entry) }}</span>
              <span v-if="entry.timing === 'overdue' || (entry.needs_review && !entry.archived)" class="warning">{{ [entry.timing === 'overdue' ? '已超期' : '', entry.needs_review ? '出处待复核' : ''].filter(Boolean).join(' · ') }}</span>
            </button>
            <p v-if="!visible.length" class="muted">当前筛选下没有线索。</p>
          </div>
        </aside>

        <main class="thread-detail">
          <form v-if="plan" class="thread-form" @submit.prevent="savePlan">
            <h3>{{ baseVersion === null ? '新增线索' : '编辑回收计划' }}</h3>
            <div v-if="versionChanged && selected" class="thread-alert conflict-details">
              <p>台账中已有更新。请先对照最新计划。</p>
              <details><summary>查看最新计划</summary><p>{{ selected.title }} · {{ kinds[selected.kind] }} · {{ selected.priority === 'high' ? '重要' : '普通' }} · {{ windowLabel(selected) }}</p><p class="preserve-lines">{{ selected.detail || '无计划说明' }}</p></details>
              <button type="button" class="button secondary compact" :disabled="busy" @click="rebasePlan">以最新版本为基础保留表单</button>
            </div>
            <fieldset :disabled="busy">
              <label>标题<input ref="planTitle" v-model="plan.title" required /></label>
              <div class="form-columns"><label>类型<select v-model="plan.kind"><option v-for="(label, key) in kinds" :key="key" :value="key">{{ label }}</option></select></label><label>重要性<select v-model="plan.priority"><option value="normal">普通</option><option value="high">重要</option></select></label></div>
              <label>计划说明<textarea v-model="plan.detail" rows="3" placeholder="这条线会让读者期待什么？打算如何回收？" /></label>
              <div class="form-columns">
                <label>回收起始章<input :value="plan.due_start" type="number" min="1" max="100000" @input="plan.due_start = ($event.target as HTMLInputElement).valueAsNumber || null" /></label>
                <label>回收结束章<input :value="plan.due_end" type="number" min="1" max="100000" @input="plan.due_end = ($event.target as HTMLInputElement).valueAsNumber || null" /></label>
              </div>
              <p class="muted">两项可一起留空。只计划一章时，填相同章号。</p>
              <div class="buttons form-actions"><button type="button" class="button secondary compact" @click="discardForm() && resetForm()">取消</button><button class="button primary compact" :disabled="versionChanged">保存计划</button></div>
            </fieldset>
          </form>

          <form v-else-if="event" class="thread-form" @submit.prevent="saveEvent">
            <h3>{{ event.repairId ? `复核${events[event.kind]}出处` : `记录${events[event.kind]}` }}</h3>
            <p v-if="versionChanged" class="thread-alert">线索在其他页面更新了。请保留所需备注，返回台账核对后重新记录。</p>
            <fieldset :disabled="busy">
              <label>来源章<select v-model="event.chapterId" :disabled="!!event.repairId"><option value="" disabled>选择一章最新确认稿</option><option v-for="chapter in eligibleChapters" :key="chapter.id" :value="chapter.id">第 {{ chapter.number }} 章 · {{ chapter.title }}</option></select></label>
              <p v-if="!eligibleChapters.length" class="muted">暂无可用确认稿。请先确认对应章节，再回来记录。</p>
              <p v-else-if="readingSource" role="status" class="muted">正在读取确认稿…</p>
              <div v-if="sourceError" class="thread-alert"><span>{{ sourceError }}</span><button type="button" class="button secondary compact" @click="sourceRetry++">重试读取</button></div>
              <template v-if="draftSource">
                <label>确认稿正文<textarea ref="sourceText" :value="draftSource.content" class="source-input" rows="9" readonly aria-describedby="evidence-help" /></label>
                <div class="evidence-actions"><p id="evidence-help" class="muted">选中一段文字，再用作本次记录的出处。</p><button type="button" class="button secondary compact" @mousedown.prevent @click="captureQuote">引用选中文字</button></div>
                <blockquote v-if="quote">{{ quote.quote }}</blockquote>
              </template>
              <label>进展备注<textarea v-model="event.note" rows="2" placeholder="可写下这里埋了什么、推进了什么，或如何回收。" /></label>
              <div class="buttons form-actions"><button type="button" class="button secondary compact" @click="discardForm() && resetForm()">取消</button><button class="button primary compact" :disabled="!quote || !draftSource || versionChanged || length(event.note) > 600">保存记录</button></div>
              <p v-if="length(event.note) > 600" class="warning">备注最多 600 字符。</p>
            </fieldset>
          </form>

          <template v-else-if="selected">
            <div class="thread-heading">
              <div><span class="muted">{{ kinds[selected.kind] }} · {{ selected.priority === 'high' ? '重要' : '普通' }}</span><h3>{{ selected.title }}</h3></div>
              <button class="button secondary compact" :disabled="busy" @click="editPlan(selected)">编辑计划</button>
            </div>
            <div class="plan-card">
              <strong>{{ statusLabel(selected) }}</strong><span>{{ windowLabel(selected) }}</span><span v-if="selected.timing !== 'none'" :class="{ warning: selected.timing === 'overdue' }">{{ timing[selected.timing] }}</span>
              <p v-if="selected.detail" class="preserve-lines">{{ selected.detail }}</p>
            </div>
            <p v-if="selected.needs_review" class="thread-alert"><CircleAlert :size="17" />正文已更新。请查看旧出处，并以最新确认稿复核受影响的记录。</p>
            <div class="timeline-heading"><h4>实际进展</h4><div v-if="!selected.archived && !selected.needs_review" class="buttons">
              <button v-if="selected.status === 'planned'" class="button primary compact" :disabled="busy" @click="editEvent('planted')">记录埋设</button>
              <template v-else-if="selected.status !== 'resolved'"><button class="button secondary compact" :disabled="busy" @click="editEvent('advanced')">记录推进</button><button class="button primary compact" :disabled="busy" @click="editEvent('resolved')">记录回收</button></template>
            </div></div>
            <p v-if="!selected.events.length" class="muted">还没有进展。确认相关章节后，可以引用原文记录埋设。</p>
            <ol v-else class="thread-timeline">
              <li v-for="record in selected.events" :key="record.id">
                <p class="record-heading"><strong>{{ events[record.kind] }}</strong><span>第 {{ record.chapter_number }} 章 · {{ record.source_title }}</span><span v-if="!record.current" class="warning">待复核</span></p>
                <blockquote>{{ record.quote }}</blockquote>
                <p v-if="record.note" class="preserve-lines">{{ record.note }}</p>
                <div class="buttons">
                  <button class="button text-button compact" :disabled="busy" @click="viewSource(selected, record)">{{ preview?.eventId === record.id ? '收起出处' : '查看出处' }}</button>
                  <button v-if="!selected.archived" class="button text-button compact" :disabled="busy" @click="editEvent(record.kind, record)">{{ record.current ? '修订记录' : '复核出处' }}</button>
                  <button v-if="!selected.archived && record.id === lastEvent?.id" class="button text-button compact" :disabled="busy" @click="undoEvent(selected, record)">撤销此条</button>
                </div>
                <section v-if="preview?.eventId === record.id && highlightedSource" class="thread-source" aria-label="引用所在的确认稿"><h5>{{ preview.source?.title }} · 记录时的确认稿</h5><pre>{{ highlightedSource.before }}<mark>{{ highlightedSource.quote }}</mark>{{ highlightedSource.after }}</pre></section>
              </li>
            </ol>
            <button class="button secondary compact archive-button" :disabled="busy" @click="toggleArchive(selected)"><Archive :size="16" />{{ selected.archived ? '恢复线索' : '归档线索' }}</button>
          </template>
          <p v-else class="muted">{{ board.entries.length ? '从列表选择一条线索。' : '新增一条线索，记下想留到后面兑现的剧情。' }}</p>
        </main>
      </div>
    </section>
  </div>
</template>

<style scoped>
.threads-backdrop { z-index: 125; }
.threads-dialog { width: min(1040px, 100%); max-height: calc(100dvh - 56px); display: flex; flex-direction: column; padding: 22px; overflow: hidden; outline: none; }
.board-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.board-heading h2 { display: flex; align-items: center; gap: 9px; margin: 0; }
.board-heading h2 svg { color: var(--accent-ink); }
.board-heading p { margin: 6px 0 0; color: var(--muted); overflow-wrap: anywhere; }
.buttons { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.board-heading .buttons { flex-shrink: 0; }
.board-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 16px 0 12px; color: var(--text-secondary); }
.summary-link { padding: 4px 9px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); }
.summary-link:hover { border-color: var(--accent-ink); }
.warning { color: var(--warning-text); }
.board-feedback { padding: 9px 12px; color: var(--info-text); background: var(--info-bg); border-radius: 8px; margin: 9px 0; }
.thread-alert { display: flex; align-items: flex-start; gap: 8px; padding: 9px 12px; border-radius: 8px; background: var(--warning-bg); color: var(--warning-text); margin: 9px 0; overflow-wrap: anywhere; }
.thread-alert svg { flex-shrink: 0; margin-top: 3px; }
.board-layout { display: grid; grid-template-columns: minmax(190px, 27%) minmax(0, 1fr); gap: 16px; min-height: 0; overflow: auto; }
.thread-list { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.thread-items { display: grid; align-content: start; gap: 6px; overflow-y: auto; }
.thread-item { display: grid; gap: 4px; text-align: left; padding: 10px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); overflow-wrap: anywhere; }
.thread-item:hover, .thread-item[aria-pressed=true] { border-color: var(--accent-ink); background: var(--soft); }
.thread-item span { font-size: .875rem; color: var(--muted); }
.thread-item span.warning { color: var(--warning-text); }
.thread-detail { min-width: 0; padding: 15px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface-soft); overflow-y: auto; overflow-wrap: anywhere; }
.thread-heading, .timeline-heading, .evidence-actions { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 10px; }
.thread-heading h3 { margin: 3px 0 0; }
.timeline-heading { margin: 16px 0 8px; align-items: center; }
.timeline-heading h4, .thread-form h3 { margin: 0; }
.plan-card { margin-top: 12px; padding: 10px; display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px 12px; background: var(--surface); border-radius: 8px; }
.plan-card span, .record-heading span { font-size: .875rem; }
.plan-card p { flex-basis: 100%; margin: 0; }
.muted { color: var(--muted); font-size: .9rem; }
.thread-form fieldset { border: 0; padding: 0; margin: 10px 0 0; min-width: 0; display: grid; gap: 10px; }
.thread-form label { display: grid; gap: 4px; }
.thread-form p { margin: 0; }
.threads-dialog :is(input, textarea, select) { width: 100%; min-width: 0; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--line); color: var(--text); background: var(--surface); font: inherit; }
.threads-dialog textarea { resize: vertical; line-height: 1.7; }
.form-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.form-actions { justify-content: flex-end; }
.conflict-details { display: grid; justify-items: start; }
.thread-timeline { list-style: none; display: grid; gap: 8px; padding: 0; margin: 0; }
.thread-timeline li { padding: 10px 12px; border-radius: 9px; border: 1px solid var(--line); background: var(--surface); }
.thread-timeline p { margin: 0 0 6px; }
.record-heading { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
.preserve-lines, blockquote, .thread-source pre { white-space: pre-wrap; line-height: 1.75; overflow-wrap: anywhere; }
blockquote { padding: 8px 10px; margin: 0 0 7px; border-left: 3px solid var(--accent); background: var(--surface-soft); }
.archive-button { margin-top: 12px; }
.thread-source { border-top: 1px solid var(--line); }
.thread-source h5 { margin: 10px 0 4px; font-size: .875rem; }
.thread-source pre { max-height: 280px; overflow: auto; overscroll-behavior: contain; background: var(--surface-soft); border-radius: 8px; padding: 10px; font: inherit; }
.thread-source mark { background: var(--warning-bg); color: var(--warning-text); outline: 1px solid currentColor; }
@media (max-width: 680px) {
  .threads-dialog { max-height: calc(100dvh - 26px); padding: 13px; }
  .board-layout { grid-template-columns: minmax(0, 1fr); }
  .thread-items { max-height: 180px; }
  .thread-detail { overflow: visible; }
}
</style>
