<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { BookOpen, Check, CircleAlert, FileSearch, FileText, Focus, LoaderCircle, MessageSquare, RefreshCw, RotateCcw, Save, Settings2, ShieldCheck, Sparkles, Square, WandSparkles, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Chapter } from '../api'
import { reviewQuoteMatches, reviewRewriteInstruction, reviewSnapshotMatches } from '../reviewing'
import type { ChapterReviewState, ReviewCategory, ReviewDecision, ReviewIssue, ReviewJob, ReviewRewriteRequest, ReviewSource } from '../reviewing'

const props = defineProps<{ chapter: Chapter; configured: boolean; canRewrite: boolean }>()
const emit = defineEmits<{ close: []; 'request-settings': []; notice: [message: string]; started: [workId: string]; rewrite: [request: ReviewRewriteRequest]; locate: [request: ReviewRewriteRequest] }>()
interface NoteDraft { text: string; baseNote: string; baseVersion: number; conflict: boolean }
interface NoteCache { schema: 1; jobId: string; chapterId: string; notes: Record<string, NoteDraft> }
type Filter = 'all' | ReviewCategory | 'ignored'
type ExitAction = 'close' | 'settings' | null
const categories: Record<ReviewCategory, string> = { conflict: '疑似冲突', question: '待作者判断', style: '文风建议' }
const severities = { high: '优先核对', medium: '建议核对', low: '可选调整' }
const panel = ref<HTMLElement | null>(null)
const exitPanel = ref<HTMLElement | null>(null)
const activeChapterId = ref(props.chapter.id)
const job = ref<ReviewJob | null>(null)
const instruction = ref('')
const notes = ref<Record<string, NoteDraft>>({})
const filter = ref<Filter>('all')
const expandedSources = ref<Record<string, boolean>>({})
const loading = ref(true)
const loadError = ref('')
const busy = ref('')
const feedback = ref('')
const feedbackError = ref(false)
const pollError = ref('')
const storageError = ref('')
const pendingExit = ref<ExitAction>(null)
const decisionReloadRequired = ref(false)
let alive = true
let instructionTouched = false
let synchronizing = false
let readSequence = 0
let operationSequence = 0
let pollEpoch = 0
let pollTimer: ReturnType<typeof setTimeout> | undefined
let previousFocus: HTMLElement | null = null
let exitPreviousFocus: HTMLElement | null = null

const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const complete = computed(() => job.value?.status === 'completed' && !!job.value.report)
const chapterLength = computed(() => chars(props.chapter.content))
const snapshotCurrent = computed(() => !!job.value && reviewSnapshotMatches(job.value, props.chapter))
const canDecide = computed(() => complete.value && snapshotCurrent.value && props.canRewrite && !busy.value && !loading.value && !decisionReloadRequired.value)
const canStart = computed(() => !loading.value && !loadError.value && !running.value && !busy.value && props.canRewrite && !!props.chapter.content.trim() && chapterLength.value <= 30000 && chars(instruction.value) <= 2000)
const issueList = computed(() => job.value?.report?.issues ?? [])
const openCount = computed(() => issueList.value.filter(issue => issue.status === 'open').length)
const ignoredCount = computed(() => issueList.value.length - openCount.value)
const dirtyNotes = computed(() => issueList.value.filter(issue => notes.value[issue.id] && (notes.value[issue.id]!.text !== issue.note || notes.value[issue.id]!.conflict)))
const visibleIssues = computed(() => issueList.value.filter(issue => filter.value === 'all' || (filter.value === 'ignored' ? issue.status === 'ignored' : issue.category === filter.value && issue.status === 'open')))
const sourceMap = computed(() => new Map((job.value?.sources ?? []).map(source => [source.id, source])))
const draftSource = computed(() => job.value?.sources.find(source => source.kind === 'draft'))
const staleReason = computed(() => {
  if (!job.value) return ''
  if (!snapshotCurrent.value) return '正文或参考资料已变化，这份报告仅供回看。不能据此更改处理状态、定位或转入改写；请依据最新稿重新审稿。'
  if (!props.canRewrite) return '正文有尚未保存的修改，或当前编辑状态暂不允许处理。报告仍可查看；请回正文完成保存、处理版本差异后再继续。'
  return ''
})
const jobLabel = computed(() => {
  const labels: Record<ReviewJob['status'], string> = { queued: '等待审稿', running: '正在审稿', completed: '报告已生成', failed: '审稿失败', cancelled: '已取消', interrupted: '审稿中断' }
  return job.value ? labels[job.value.status] : ''
})

function chars(value: string): number { return Array.from(value).length }
function errorText(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function notice(message: string, isError = false) { feedback.value = message; feedbackError.value = isError }
function noteKey(jobId: string): string { return `yantai:review-notes:${jobId}` }
function persistInstruction(): boolean {
  if (!instructionTouched) return true
  try { localStorage.setItem(`yantai:review-instruction:${activeChapterId.value}`, instruction.value); return true }
  catch { storageError.value = '浏览器无法暂存审稿关注点或备注。关闭前请先复制输入，或保存可处理的备注。'; return false }
}
function restoreInstruction() {
  instructionTouched = false
  instruction.value = ''
  try {
    const saved = localStorage.getItem(`yantai:review-instruction:${activeChapterId.value}`)
    if (saved !== null) { instruction.value = saved; instructionTouched = true }
  } catch { storageError.value = '无法读取本浏览器暂存的审稿关注点。' }
}
function persistNotes(): boolean {
  const current = job.value
  if (!current?.report || synchronizing) return true
  try {
    if (dirtyNotes.value.length) {
      const cache: NoteCache = { schema: 1, jobId: current.id, chapterId: current.chapter_id, notes: notes.value }
      localStorage.setItem(noteKey(current.id), JSON.stringify(cache))
    } else localStorage.removeItem(noteKey(current.id))
    return true
  } catch { storageError.value = '浏览器无法暂存审稿关注点或备注。关闭前请先复制输入，或保存可处理的备注。'; return false }
}
function preserveLocal(): boolean {
  const instructionSaved = persistInstruction()
  const notesSaved = persistNotes()
  if (instructionSaved && notesSaved) storageError.value = ''
  return instructionSaved && notesSaved
}
function restoreNotes(current: ReviewJob) {
  try {
    const raw = localStorage.getItem(noteKey(current.id))
    if (!raw) return
    const cache = JSON.parse(raw) as Partial<NoteCache>
    if (cache.schema !== 1 || cache.jobId !== current.id || cache.chapterId !== current.chapter_id || !cache.notes || typeof cache.notes !== 'object') return
    let restored = false
    for (const issue of current.report?.issues ?? []) {
      const draft = cache.notes[issue.id]
      if (!draft || typeof draft.text !== 'string' || typeof draft.baseNote !== 'string' || !Number.isInteger(draft.baseVersion) || typeof draft.conflict !== 'boolean') continue
      if (draft.text === issue.note && !draft.conflict) continue
      notes.value[issue.id] = { ...draft, conflict: draft.conflict || draft.baseNote !== issue.note }
      restored = true
    }
    if (restored) notice('已恢复本机未保存的审稿备注。若服务器备注有变化，请核对后再保存。')
  } catch { storageError.value = '无法读取本机审稿备注，服务器上的处理状态仍可查看。' }
}
watch(instruction, () => { if (!synchronizing) { instructionTouched = true; persistInstruction() } })
watch(notes, () => { if (!synchronizing) persistNotes() }, { deep: true, flush: 'sync' })

function syncNotes(current: ReviewJob, newJob: boolean) {
  synchronizing = true
  const next: Record<string, NoteDraft> = {}
  for (const issue of current.report?.issues ?? []) {
    const draft = newJob ? undefined : notes.value[issue.id]
    if (!draft || (!draft.conflict && (draft.text === draft.baseNote || draft.text === issue.note))) {
      next[issue.id] = { text: issue.note, baseNote: issue.note, baseVersion: current.decision_version, conflict: false }
    } else {
      next[issue.id] = { ...draft, conflict: draft.conflict || draft.baseNote !== issue.note }
    }
  }
  notes.value = next
  if (newJob) restoreNotes(current)
  synchronizing = false
}
function acceptJob(incoming: ReviewJob | null): boolean {
  if (incoming && incoming.chapter_id !== activeChapterId.value) return false
  const previous = job.value
  if (incoming && previous?.id === incoming.id) {
    if (incoming.decision_version < previous.decision_version) {
      if (!incoming.current) job.value = { ...previous, current: false }
      return false
    }
    if (!['queued', 'running'].includes(previous.status) && ['queued', 'running'].includes(incoming.status)) return false
    if (!previous.current) incoming = { ...incoming, current: false }
  }
  const newJob = previous?.id !== incoming?.id
  if (newJob) persistNotes()
  job.value = incoming
  if (incoming) {
    syncNotes(incoming, newJob)
    if (!instructionTouched) { synchronizing = true; instruction.value = incoming.instruction; synchronizing = false }
  } else notes.value = {}
  if (newJob) { filter.value = 'all'; expandedSources.value = {}; decisionReloadRequired.value = false }
  return true
}
function stopPolling() { ++pollEpoch; if (pollTimer) clearTimeout(pollTimer); pollTimer = undefined }
async function poll(jobId: string, epoch: number) {
  if (!alive || epoch !== pollEpoch || job.value?.id !== jobId) return
  const chapterId = activeChapterId.value
  try {
    const result = await api<ReviewJob>(`/reviews/${jobId}`)
    if (!alive || epoch !== pollEpoch || chapterId !== activeChapterId.value || job.value?.id !== jobId) return
    acceptJob(result)
    pollError.value = ''
    if (['queued', 'running'].includes(result.status)) pollTimer = setTimeout(() => void poll(jobId, epoch), 1200)
    else if (result.status === 'completed') notice('审稿报告已生成。以下是待核对的建议，不会自动改变正文。')
  } catch (error) { if (alive && epoch === pollEpoch && chapterId === activeChapterId.value && job.value?.id === jobId) pollError.value = errorText(error) }
}
function startPolling(jobId: string) { stopPolling(); pollError.value = ''; void poll(jobId, pollEpoch) }
async function loadLatest() {
  const sequence = ++readSequence
  const chapterId = activeChapterId.value
  const epoch = pollEpoch
  loading.value = true
  loadError.value = ''
  try {
    const result = await api<ChapterReviewState>(`/chapters/${chapterId}/review`)
    if (!alive || sequence !== readSequence || chapterId !== activeChapterId.value || epoch !== pollEpoch) return
    if (job.value && result.job?.id !== job.value.id && dirtyNotes.value.length) {
      notice('另一个页面的最新审稿任务已变化。当前备注尚未保存，已保留这份报告；请先保存或恢复备注，再重新读取。', true)
      return
    }
    acceptJob(result.job)
    decisionReloadRequired.value = false
    if (result.job && ['queued', 'running'].includes(result.job.status)) startPolling(result.job.id)
  } catch (error) { if (alive && sequence === readSequence && chapterId === activeChapterId.value) loadError.value = errorText(error) }
  finally { if (alive && sequence === readSequence && chapterId === activeChapterId.value) loading.value = false }
}
async function reloadReport(jobId: string) {
  const currentChapter = activeChapterId.value
  const result = await api<ReviewJob>(`/reviews/${jobId}`)
  if (!alive || currentChapter !== activeChapterId.value || job.value?.id !== jobId) return
  acceptJob(result)
  decisionReloadRequired.value = false
}
async function run(name: string, action: (valid: () => boolean) => Promise<void>) {
  if (busy.value) return
  const sequence = ++operationSequence
  const chapterId = activeChapterId.value
  const valid = () => alive && sequence === operationSequence && chapterId === activeChapterId.value
  busy.value = name
  ++readSequence
  loading.value = false
  try { await action(valid) }
  catch (error) { if (valid()) notice(errorText(error), true) }
  finally { if (valid()) busy.value = '' }
}
async function generateReview(originalInstruction?: string) {
  if (loading.value || loadError.value || running.value || busy.value || !props.canRewrite || !props.chapter.content.trim()) return
  if (chapterLength.value > 30000) { notice('本章超过 30,000 字符，暂不支持整章审稿；不会截断正文后声称已检查全章。', true); return }
  if (!props.configured) { requestExit('settings'); return }
  const requested = originalInstruction ?? instruction.value
  if (chars(requested) > 2000) { notice('审稿关注点最多 2,000 字符，请精简后再开始。', true); return }
  if (dirtyNotes.value.length) { notice('当前报告还有未保存的备注。请先保存备注，或点击对应条目的“恢复报告备注”，再开始新的审稿。', true); return }
  await run('generate', async valid => {
    stopPolling()
    const result = await api<ReviewJob>('/reviews', json('POST', { chapter_id: activeChapterId.value, expected_version: props.chapter.draft_version, instruction: requested }))
    if (!valid()) return
    acceptJob(result)
    emit('started', result.work_id)
    notice(originalInstruction === undefined ? '审稿已开始。只生成报告，不会改写正文。' : '已按上次任务的关注点重新审稿，输入框中的新关注点仍保留。')
    startPolling(result.id)
  })
}
async function cancelReview() {
  const current = job.value
  if (!current || !running.value) return
  await run('cancel', async valid => {
    stopPolling()
    const result = await api<ReviewJob>(`/reviews/${current.id}/cancel`, json('POST'))
    if (!valid() || job.value?.id !== current.id) return
    acceptJob(result)
    if (['queued', 'running'].includes(result.status)) startPolling(result.id)
    notice(result.status === 'completed' ? '报告已在取消前完成，可以继续核对。' : result.status === 'cancelled' ? '审稿已取消，正文没有变化。' : result.error || result.message || '任务状态已更新。', result.status === 'failed' || result.status === 'interrupted')
  })
}
function noteChanged(issue: ReviewIssue): boolean { const draft = notes.value[issue.id]; return !!draft && (draft.text !== issue.note || draft.conflict) }
function restoreServerNote(issue: ReviewIssue) {
  if (busy.value || !job.value) return
  notes.value[issue.id] = { text: issue.note, baseNote: issue.note, baseVersion: job.value.decision_version, conflict: false }
  persistNotes()
}
function keepMyNote(issue: ReviewIssue) {
  const draft = notes.value[issue.id]
  if (!draft || !job.value || busy.value || decisionReloadRequired.value) return
  notes.value[issue.id] = { ...draft, baseNote: issue.note, baseVersion: job.value.decision_version, conflict: false }
  persistNotes()
  notice('已保留本机备注。请再次点击保存或处理按钮，明确提交你的决定。')
}
async function saveDecision(issue: ReviewIssue, status: ReviewDecision) {
  const current = job.value
  const draft = notes.value[issue.id]
  if (!current || !draft || !canDecide.value || draft.conflict) return
  if (chars(draft.text) > 1000) { notice('每条备注最多 1,000 字符，请精简后再保存。', true); return }
  const note = draft.text
  await run(`decision:${issue.id}`, async valid => {
    try {
      const result = await api<ReviewJob>(`/reviews/${current.id}/issues/${issue.id}`, json('PATCH', { expected_version: current.decision_version, status, note }))
      if (!valid() || job.value?.id !== current.id) return
      acceptJob(result)
      persistNotes()
      notice(status === issue.status ? '备注已保存。' : status === 'ignored' ? '已标记为忽略。这只记录你的判断，不修改正文。' : '已恢复为待处理。')
    } catch (error) {
      if (!valid() || job.value?.id !== current.id) return
      if (error instanceof ApiError && error.status === 409) {
        decisionReloadRequired.value = true
        try { await reloadReport(current.id) }
        catch (reloadError) { if (valid()) notice(`${errorText(error)} 最新报告读取失败：${errorText(reloadError)} 当前备注仍保留，请重新读取。`, true); return }
        if (!valid() || job.value?.id !== current.id) return
        const preserved = notes.value[issue.id]
        if (preserved) notes.value[issue.id] = { ...preserved, text: note, conflict: true }
        persistNotes()
        notice('报告依据或处理状态已在其他页面变化。当前备注仍保留，请对照最新状态和服务器备注后明确选择；没有自动重试。', true)
      } else throw error
    }
  })
}
function canLocate(issue: ReviewIssue): boolean { return canDecide.value && issue.status === 'open' && reviewQuoteMatches(props.chapter.content, issue) }
function canSendRewrite(issue: ReviewIssue): boolean { return canLocate(issue) && issue.end - issue.start <= 6000 }
function sendIssue(issue: ReviewIssue, action: 'locate' | 'rewrite') {
  const current = job.value
  if (!current || !(action === 'locate' ? canLocate(issue) : canSendRewrite(issue))) return
  if (!preserveLocal()) { notice('本机暂存失败。请先复制未保存的关注点或备注，再离开审稿报告。', true); return }
  const request: ReviewRewriteRequest = { jobId: current.id, issueId: issue.id, chapterId: current.chapter_id, baseVersion: current.base_draft_version, start: issue.start, end: issue.end, quote: issue.quote, instruction: action === 'rewrite' ? reviewRewriteInstruction(issue) : '' }
  if (action === 'locate') emit('locate', request)
  else emit('rewrite', request)
}
function sourceName(sourceId: string): string { return sourceMap.value.get(sourceId)?.label ?? '对应来源未提供，暂时无法核对' }
function sourceText(sourceId: string): string { return sourceMap.value.get(sourceId)?.text ?? '' }
function sourceMetadata(source: ReviewSource): string { return [source.chapter_number ? `第 ${source.chapter_number} 章` : '', source.revision_id ? `确认稿 ${source.revision_id}` : ''].filter(Boolean).join(' · ') }
function countCategory(category: ReviewCategory): number { return issueList.value.filter(issue => issue.category === category && issue.status === 'open').length }
async function requestExit(action: Exclude<ExitAction, null>) {
  if (busy.value || pendingExit.value) return
  if (preserveLocal()) { finishExit(action); return }
  exitPreviousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  pendingExit.value = action
  await nextTick()
  exitPanel.value?.querySelector<HTMLElement>('button')?.focus()
}
function finishExit(action: Exclude<ExitAction, null>) {
  if (dirtyNotes.value.length) emit('notice', '审稿备注尚未保存处理状态，仅保留在本浏览器。')
  if (action === 'settings') emit('request-settings')
  else emit('close')
}
async function cancelExit() { pendingExit.value = null; await nextTick(); if (exitPreviousFocus?.isConnected) exitPreviousFocus.focus(); else panel.value?.focus() }
function discardExit() {
  if (busy.value || !pendingExit.value) return
  const action = pendingExit.value
  pendingExit.value = null
  if (action === 'settings') emit('request-settings')
  else emit('close')
}
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault(); event.stopImmediatePropagation()
    if (!busy.value) { if (pendingExit.value) void cancelExit(); else void requestExit('close') }
    return
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault(); event.stopImmediatePropagation()
    if (!pendingExit.value) notice('审稿报告不会保存正文。备注请使用各条问题下方的“保存备注”按钮提交。')
    return
  }
  if (event.key !== 'Tab') return
  const scope = pendingExit.value ? exitPanel.value : panel.value
  if (!scope) return
  const elements = Array.from(scope.querySelectorAll<HTMLElement>('button:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]')).filter(element => element.getClientRects().length > 0 && !element.closest('[inert]'))
  const first = elements[0], last = elements[elements.length - 1]
  if (!first || !last) { event.preventDefault(); scope.focus(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === scope || !scope.contains(document.activeElement))) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || document.activeElement === scope || !scope.contains(document.activeElement))) { event.preventDefault(); first.focus() }
}
function beforeUnload(event: BeforeUnloadEvent) { if (busy.value || !preserveLocal()) { event.preventDefault(); event.returnValue = '' } }
watch(() => props.chapter.id, chapterId => {
  preserveLocal()
  stopPolling()
  ++readSequence; ++operationSequence
  activeChapterId.value = chapterId
  synchronizing = true
  job.value = null; notes.value = {}; restoreInstruction()
  synchronizing = false
  busy.value = ''; feedback.value = ''; storageError.value = ''; pendingExit.value = null; decisionReloadRequired.value = false
  void loadLatest()
})
onMounted(async () => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  synchronizing = true; restoreInstruction(); synchronizing = false
  window.addEventListener('keydown', onKeys, true)
  window.addEventListener('beforeunload', beforeUnload)
  void loadLatest()
  await nextTick(); panel.value?.focus()
})
onBeforeUnmount(() => {
  preserveLocal()
  alive = false
  ++readSequence; ++operationSequence
  stopPolling()
  window.removeEventListener('keydown', onKeys, true)
  window.removeEventListener('beforeunload', beforeUnload)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="review-backdrop" @click.self="requestExit('close')">
    <section ref="panel" class="review-dialog" role="dialog" aria-modal="true" aria-labelledby="review-title" tabindex="-1">
      <div class="review-main" :inert="pendingExit ? true : undefined">
        <header class="review-heading"><span class="heading-symbol"><FileSearch :size="25" /></span><div><span class="eyebrow">第 {{ chapter.number }} 章 · {{ chapter.title || '未命名章节' }}</span><h2 id="review-title">再读一遍，找出值得推敲的地方</h2><p>AI 提出疑点，你对照原文作判断。审稿不会自动修改正文。</p></div><button class="icon-button" aria-label="关闭审稿报告" :disabled="!!busy" @click="requestExit('close')"><X :size="22" /></button></header>
        <div class="review-body">
          <div v-if="feedback" class="feedback" :class="feedbackError ? 'error' : 'info'" role="status"><CircleAlert v-if="feedbackError" :size="18" /><Check v-else :size="18" /><span>{{ feedback }}</span><button class="icon-button" aria-label="关闭提示" @click="feedback = ''"><X :size="16" /></button></div>
          <div v-if="storageError" class="feedback warning" role="alert"><CircleAlert :size="18" /><span>{{ storageError }}</span></div>
          <section class="request-panel"><div class="section-heading"><div><h3>{{ job ? '根据当前稿件再次审读' : '这次想重点看什么？' }}</h3><p>可留空，或说明你最担心的情节、人物和表达问题。</p></div><span :class="{ 'error-text': chars(instruction) > 2000 }">{{ chars(instruction) }} / 2,000</span></div><label class="sr-only" for="review-instruction">审稿关注点</label><textarea id="review-instruction" v-model="instruction" rows="3" :disabled="!!busy || running" placeholder="例如：重点检查人物是否知道了不该知道的秘密，前后行动是否矛盾；对白是否符合人物身份。" /><div class="request-actions"><p>点击开始才会调用正文模型。关闭弹窗不会取消已启动的审稿。</p><button class="primary" :disabled="!canStart" @click="generateReview()"><LoaderCircle v-if="busy === 'generate'" class="spinning" :size="17" /><Sparkles v-else :size="17" />{{ configured ? job ? '按当前稿重新审稿' : '开始审稿' : '设置模型后审稿' }}</button></div><p v-if="chapterLength > 30000" class="field-hint error-text">本章超过 30,000 字符，暂不支持整章审稿；不会截断正文后声称已检查全章。</p><p v-if="!canRewrite" class="field-hint">当前正文暂不能提交新的审稿。请先回正文完成保存或处理版本差异。</p><button v-if="!configured" class="text-button" :disabled="!!busy" @click="requestExit('settings')"><Settings2 :size="15" />设置正文模型</button></section>
          <div v-if="loading" class="loading-state"><LoaderCircle class="spinning" :size="22" /><p>正在读取本章审稿任务…</p></div>
          <div v-if="loadError" class="feedback error" role="alert"><CircleAlert :size="18" /><span>{{ loadError }}</span><button class="secondary compact" :disabled="!!busy || loading" @click="loadLatest"><RefreshCw :size="15" />重新读取</button></div>
          <template v-if="job">
            <section class="task-state"><div class="task-state-heading"><div><span class="section-kicker">本章审稿记录</span><h3>{{ jobLabel }}</h3></div><span class="status-pill" :class="running ? 'neutral' : complete ? 'info-pill' : 'warning-pill'">正文 v{{ job.base_draft_version }}</span><button class="text-button" :disabled="!!busy || loading" @click="loadLatest"><RefreshCw :size="15" />重新读取报告</button></div><details class="task-focus"><summary>这份报告的审稿关注点</summary><p>{{ job.instruction || '未填写额外关注点，按审稿规则检查。' }}</p></details>
              <div v-if="running || pollError" class="progress-panel"><LoaderCircle v-if="running && !pollError" class="spinning" :size="21" /><CircleAlert v-else :size="21" /><div><strong>{{ pollError ? '任务查询已暂停' : job.message || '正在审读稿件…' }}</strong><p>{{ pollError || '完成后会显示报告；模型建议需要你核对，程序不会自动采纳。' }}</p></div><div><button v-if="pollError" class="secondary compact" :disabled="!!busy" @click="startPolling(job.id)">继续查询</button><button v-if="running" class="secondary compact" :disabled="!!busy" @click="cancelReview"><Square :size="14" />取消审稿</button></div></div>
              <div v-else-if="!complete" class="feedback" :class="job.status === 'cancelled' ? 'warning' : 'error'"><CircleAlert :size="18" /><div><strong>{{ job.status === 'cancelled' ? '审稿已取消' : '这次没有得到完整报告' }}</strong><p>{{ job.error || job.message || '请核对模型设置后手动重试。' }}</p></div><button class="secondary compact" :disabled="!!busy || loading || !canRewrite" @click="generateReview(job.instruction)">按原关注点重试</button></div>
            </section>
            <section class="scope-panel"><div class="scope-heading"><ShieldCheck :size="20" /><h3>这份报告看了哪些资料</h3></div><dl><div><dt>当前章</dt><dd>{{ job.scope.target_chars.toLocaleString() }} 字符</dd></div><div><dt>已确认前文</dt><dd>{{ job.scope.previous_chapters.length ? `第 ${job.scope.previous_chapters.join('、')} 章` : '未带入' }}</dd></div><div><dt>已审核记忆</dt><dd>{{ job.scope.memory_chapters }} 章</dd></div><div><dt>确认规划</dt><dd>{{ job.scope.plan_included ? '已带入相关规划' : '未带入' }}</dd></div><div><dt>关键设定</dt><dd>{{ job.scope.constraints_count }} 条开启</dd></div></dl><ul><li>这是一次有限范围的辅助审读，不代表全书已通过检查；未来计划、人物认知与已发生事实需要区分。</li><li v-if="job.scope.omitted_entries || job.scope.stale_chapters">{{ job.scope.omitted_entries }} 条记忆未选入，{{ job.scope.stale_chapters }} 章记忆待复核；这些资料不能视为已经核对。</li><li v-for="(warning, index) in job.scope.warnings" :key="index">{{ warning }}</li></ul></section>
            <div v-if="staleReason" class="feedback warning stale-report" role="alert"><CircleAlert :size="21" /><div><strong>{{ snapshotCurrent ? '当前仅可查看报告' : '这份报告的依据已经过期' }}</strong><p>{{ staleReason }}</p></div></div>
            <div v-if="decisionReloadRequired" class="feedback error"><CircleAlert :size="18" /><span>最新处理状态尚未读取，暂不能保存判断。当前备注仍保留。</span><button class="secondary compact" :disabled="!!busy || loading" @click="loadLatest">重新读取</button></div>
            <section v-if="complete && job.report" class="report-section"><div v-if="issueList.length" class="report-summary"><span class="section-kicker">AI 报告摘要 · 供作者核对</span><p>{{ job.report.summary }}</p></div><template v-if="issueList.length"><div class="report-list-heading"><h3>逐项核对</h3><span>{{ openCount }} 项待处理 · {{ ignoredCount }} 项已忽略</span></div><div class="issue-filters" aria-label="筛选审稿问题"><button :class="{ active: filter === 'all' }" :aria-pressed="filter === 'all'" @click="filter = 'all'">全部 {{ issueList.length }}</button><button v-for="(label, category) in categories" :key="category" :class="{ active: filter === category }" :aria-pressed="filter === category" @click="filter = category">{{ label }} {{ countCategory(category) }}</button><button :class="{ active: filter === 'ignored' }" :aria-pressed="filter === 'ignored'" @click="filter = 'ignored'">已忽略 {{ ignoredCount }}</button></div>
              <article v-for="issue in visibleIssues" :key="issue.id" class="issue-card" :class="{ ignored: issue.status === 'ignored' }"><div class="issue-heading"><div><span class="category-tag" :class="issue.category">{{ categories[issue.category] }}</span><span class="severity-label">{{ severities[issue.severity] }}</span><span v-if="issue.status === 'ignored'" class="ignored-label"><Check :size="14" />已忽略</span><h4>{{ issue.title }}</h4></div></div><p class="issue-explanation">{{ issue.explanation }}</p>
                <div class="evidence-grid"><section class="evidence-pane"><div class="evidence-heading"><FileText :size="16" /><h5>本章原文</h5></div><blockquote>{{ issue.quote }}</blockquote><details v-if="draftSource" class="source-details" @toggle="expandedSources[`${issue.id}:draft`] = ($event.target as HTMLDetailsElement).open"><summary>查看当前章审稿快照</summary><p class="source-label">{{ draftSource.label }}</p><pre v-if="expandedSources[`${issue.id}:draft`]">{{ draftSource.text }}</pre></details></section><section class="evidence-pane"><div class="evidence-heading"><BookOpen :size="16" /><h5>对照依据</h5></div><div v-for="(citation, index) in issue.citations" :key="`${citation.source_id}:${index}`" class="citation"><p class="source-label">{{ sourceName(citation.source_id) }}</p><blockquote>{{ citation.quote }}</blockquote><details v-if="sourceMap.has(citation.source_id)" class="source-details" @toggle="expandedSources[`${issue.id}:${index}`] = ($event.target as HTMLDetailsElement).open"><summary>展开完整来源</summary><p v-if="sourceMap.get(citation.source_id)" class="source-id">{{ sourceMetadata(sourceMap.get(citation.source_id)!) }}</p><pre v-if="expandedSources[`${issue.id}:${index}`]">{{ sourceText(citation.source_id) }}</pre></details></div><p v-if="!issue.citations.length" class="no-citation">没有额外引用来源，请结合本章原文自行判断；这不能视为已证实的冲突。</p></section></div>
                <div class="suggestion"><WandSparkles :size="17" /><div><strong>修改建议</strong><p>{{ issue.suggestion }}</p></div></div>
                <div v-if="notes[issue.id]" class="decision-area"><div class="field-heading"><label :for="`review-note-${issue.id}`"><MessageSquare :size="15" />作者备注 <span>选填</span></label><span :class="{ 'error-text': chars(notes[issue.id]!.text) > 1000 }">{{ chars(notes[issue.id]!.text) }} / 1,000</span></div><textarea :id="`review-note-${issue.id}`" v-model="notes[issue.id]!.text" rows="2" :disabled="!!busy || !snapshotCurrent || !canRewrite" placeholder="例如：人物在这里有意说谎，保留当前写法。备注不会送去改写正文。" />
                  <div v-if="notes[issue.id]!.conflict" class="note-conflict"><strong>处理状态或备注已有新版本</strong><p>服务器备注：<span class="server-note">{{ issue.note || '（空）' }}</span></p><p>当前状态：{{ issue.status === 'ignored' ? '已忽略' : '待处理' }}。上方保留的是你的本机编辑。</p><div><button class="secondary compact" :disabled="!!busy" @click="restoreServerNote(issue)">载入服务器备注</button><button class="secondary compact" :disabled="!!busy || decisionReloadRequired" @click="keepMyNote(issue)">已核对，保留我的备注</button></div></div>
                  <div class="note-actions"><span>{{ noteChanged(issue) ? '本机编辑尚未提交' : '备注与处理状态已同步' }}</span><div><button v-if="noteChanged(issue)" class="text-button" :disabled="!!busy" @click="restoreServerNote(issue)"><RotateCcw :size="14" />恢复报告备注</button><button class="secondary compact" :disabled="!canDecide || notes[issue.id]!.conflict || !noteChanged(issue) || chars(notes[issue.id]!.text) > 1000" @click="saveDecision(issue, issue.status)"><Save :size="14" />保存备注</button></div></div>
                </div>
                <footer class="issue-actions"><div><button class="secondary" :disabled="!canDecide || notes[issue.id]?.conflict || chars(notes[issue.id]?.text ?? '') > 1000" @click="saveDecision(issue, issue.status === 'ignored' ? 'open' : 'ignored')"><LoaderCircle v-if="busy === `decision:${issue.id}`" class="spinning" :size="16" /><RotateCcw v-else-if="issue.status === 'ignored'" :size="16" /><Check v-else :size="16" />{{ issue.status === 'ignored' ? '恢复待处理' : '忽略此项' }}</button></div><div><button class="secondary" :disabled="!canLocate(issue)" @click="sendIssue(issue, 'locate')"><Focus :size="16" />定位原文</button><button class="primary" :disabled="!canSendRewrite(issue)" @click="sendIssue(issue, 'rewrite')"><WandSparkles :size="16" />转入局部改写</button></div></footer><p class="rewrite-hint">{{ issue.end - issue.start > 6000 ? '引文超过局部改写的 6,000 字符上限，可定位原文后重新选择较短片段。' : '转入后先审阅改写要求，再自行点击生成；不会立即调用模型或替换原文。' }}</p>
              </article><p v-if="!visibleIssues.length" class="filter-empty">此筛选下没有问题。</p>
            </template><section v-else class="no-issues"><ShieldCheck :size="30" /><h3>本次范围内未发现问题</h3><p>这不代表全书没有矛盾，也不代表文风无需调整。你仍可对照上方资料范围，继续人工审读。</p></section></section>
          </template>
          <div v-else-if="!loading && !loadError" class="empty-review"><FileSearch :size="35" /><h3>给这一章留一次认真回看的机会</h3><p>报告会区分疑似冲突、待作者判断的问题和文风建议，并展示原文依据。是否采纳，始终由你决定。</p></div>
        </div>
        <footer class="review-footer"><p>{{ busy ? '正在处理，请稍候…' : running ? '关闭后任务继续运行，重新打开可恢复进度。' : dirtyNotes.length ? `${dirtyNotes.length} 条备注尚未保存处理状态。` : '审稿报告仅供辅助判断，正文保持不变。' }}</p><button class="secondary" :disabled="!!busy" @click="requestExit('close')">关闭报告</button></footer>
      </div>
      <div v-if="pendingExit" class="exit-layer"><section ref="exitPanel" class="exit-confirm" role="alertdialog" aria-modal="true" aria-labelledby="review-exit-title" tabindex="-1"><CircleAlert :size="26" /><h3 id="review-exit-title">本机暂存未成功</h3><p>关闭后，未保存的关注点或备注可能丢失。请先继续编辑并复制重要内容，或明确选择离开。</p><div><button class="secondary" @click="cancelExit">继续编辑</button><button class="danger-button" @click="discardExit">仍然离开</button></div></section></div>
    </section>
  </div>
</template>

<style scoped>
.review-backdrop { position: fixed; inset: 0; z-index: 140; padding: 24px; display: grid; place-items: center; background: #10142680; backdrop-filter: blur(5px); }
.review-dialog { position: relative; width: min(1080px, 100%); max-height: calc(100dvh - 48px); overflow: hidden; border: 1px solid var(--line); border-radius: 22px; background: var(--surface); color: var(--text); box-shadow: var(--shadow); outline: none; }
.review-main { display: flex; flex-direction: column; max-height: inherit; }
.review-heading { display: flex; align-items: flex-start; gap: 15px; padding: 25px 30px 22px; border-bottom: 1px solid var(--line); }
.heading-symbol { width: 49px; height: 49px; flex-shrink: 0; display: grid; place-items: center; border-radius: 15px; background: var(--soft); color: var(--accent-ink); }
.review-heading > div { min-width: 0; }
.eyebrow, .section-kicker { color: var(--muted); font-size: 14px; overflow-wrap: anywhere; }
.review-heading h2 { margin: 5px 0 7px; font-size: 22px; line-height: 1.5; }
.review-heading p { color: var(--text-secondary); font-size: 14px; line-height: 1.8; margin: 0; }
.review-heading > button { margin-left: auto; flex-shrink: 0; }
.review-body { padding: 22px 30px 28px; overflow-y: auto; overscroll-behavior: contain; }
.feedback { display: flex; align-items: flex-start; gap: 10px; padding: 13px 15px; margin-bottom: 15px; border-radius: 11px; font-size: 14px; line-height: 1.85; overflow-wrap: anywhere; }
.feedback > svg { flex-shrink: 0; margin-top: 3px; }
.feedback > span, .feedback > div { flex: 1; min-width: 0; }
.feedback p { margin: 0; font-size: 14px; }
.error { color: var(--error-text); background: var(--error-bg); }
.info { color: var(--info-text); background: var(--info-bg); }
.warning { color: var(--warning-text); background: var(--warning-bg); }
.error-text { color: var(--error-text) !important; }
.request-panel { padding: 20px; border: 1px solid var(--line); border-radius: 14px; background: var(--surface-soft); margin-bottom: 20px; }
.section-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 12px; }
.section-heading h3 { font-size: 17px; margin: 0 0 6px; }
.section-heading p { color: var(--muted); font-size: 14px; margin: 0; line-height: 1.7; }
.section-heading > span { white-space: nowrap; font-size: 14px; color: var(--muted); }
.review-dialog textarea { width: 100%; min-height: 77px; padding: 11px 13px; border: 1px solid var(--line); border-radius: 9px; background: var(--surface); color: var(--text); font: inherit; font-size: 16px; line-height: 1.8; resize: vertical; }
.review-dialog textarea::placeholder { color: var(--muted); }
.request-actions { display: flex; justify-content: space-between; align-items: center; gap: 20px; margin-top: 12px; }
.request-actions p, .field-hint { color: var(--muted); font-size: 14px; line-height: 1.8; margin: 0; }
.request-actions button { flex-shrink: 0; }
.field-hint { margin-top: 10px; }
.task-state { margin: 20px 0; }
.task-state-heading { display: flex; align-items: center; gap: 14px; }
.task-state-heading h3 { font-size: 18px; margin: 5px 0 0; }
.task-state-heading > button { margin-left: auto; }
.status-pill { font-size: 14px; padding: 5px 10px; border-radius: 7px; white-space: nowrap; }
.neutral { background: var(--surface-soft); color: var(--muted); }
.info-pill { background: var(--info-bg); color: var(--info-text); }
.warning-pill { background: var(--warning-bg); color: var(--warning-text); }
.task-focus { margin: 14px 0; padding: 10px 13px; border-radius: 9px; border: 1px solid var(--line); }
.task-focus summary { font-size: 14px; cursor: pointer; color: var(--text-secondary); }
.task-focus p { font-size: 16px; line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; margin: 11px 0 2px; }
.progress-panel { display: flex; align-items: flex-start; gap: 12px; border-radius: 12px; padding: 17px; background: var(--soft); color: var(--accent-ink); }
.progress-panel > svg { flex-shrink: 0; margin-top: 3px; }
.progress-panel > div:first-of-type { flex: 1; }
.progress-panel strong { font-size: 16px; }
.progress-panel p { font-size: 14px; line-height: 1.8; margin: 5px 0 0; }
.progress-panel > div:last-of-type { display: flex; gap: 8px; flex-wrap: wrap; }
.scope-panel { padding: 19px 20px; border: 1px solid var(--line); border-radius: 14px; margin: 20px 0; background: var(--surface-soft); }
.scope-heading { display: flex; align-items: center; gap: 9px; color: var(--accent-ink); }
.scope-heading h3 { font-size: 16px; margin: 0; }
.scope-panel dl { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 16px; margin: 18px 0 13px; }
.scope-panel dt { color: var(--muted); font-size: 14px; margin-bottom: 6px; }
.scope-panel dd { margin: 0; color: var(--text); font-size: 16px; line-height: 1.7; }
.scope-panel ul { color: var(--text-secondary); font-size: 14px; line-height: 1.85; margin: 12px 0 0; padding-left: 19px; }
.scope-panel li + li { margin-top: 5px; }
.stale-report strong { font-size: 16px; }
.report-summary { margin: 22px 0; }
.report-summary p { margin: 8px 0 0; font-size: 16px; line-height: 1.9; white-space: pre-wrap; overflow-wrap: anywhere; }
.report-list-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.report-list-heading h3 { margin: 0; font-size: 18px; }
.report-list-heading span { color: var(--muted); font-size: 14px; }
.issue-filters { display: flex; flex-wrap: wrap; gap: 8px; margin: 15px 0 20px; }
.issue-filters button { background: var(--surface); border: 1px solid var(--line); color: var(--text-secondary); border-radius: 9px; padding: 8px 12px; }
.issue-filters button.active { background: var(--soft); border-color: var(--accent-ink); color: var(--accent-ink); }
.issue-card { border: 1px solid var(--line); border-radius: 15px; padding: 22px; margin-bottom: 20px; background: var(--surface); }
.issue-card.ignored { background: var(--surface-soft); }
.category-tag { display: inline-flex; padding: 4px 8px; border-radius: 6px; font-size: 14px; }
.category-tag.conflict { color: var(--warning-text); background: var(--warning-bg); }
.category-tag.question { color: var(--info-text); background: var(--info-bg); }
.category-tag.style { color: var(--accent-ink); background: var(--soft); }
.severity-label, .ignored-label { display: inline-flex; align-items: center; gap: 4px; font-size: 14px; color: var(--muted); margin-left: 10px; }
.ignored-label { color: var(--success-text); }
.issue-heading h4 { font-size: 19px; line-height: 1.65; margin: 12px 0 8px; overflow-wrap: anywhere; }
.issue-explanation { color: var(--text-secondary); font-size: 16px; line-height: 1.9; margin: 0 0 17px; white-space: pre-wrap; overflow-wrap: anywhere; }
.evidence-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.evidence-pane { min-width: 0; border: 1px solid var(--line); background: var(--surface-soft); border-radius: 11px; padding: 15px; }
.evidence-heading { display: flex; align-items: center; gap: 7px; color: var(--text-secondary); margin-bottom: 11px; }
.evidence-heading h5 { font-size: 14px; margin: 0; }
.review-dialog blockquote { margin: 0; border-left: 3px solid var(--accent-ink); padding-left: 12px; font-size: 16px; line-height: 1.95; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text); }
.citation + .citation { border-top: 1px solid var(--line); padding-top: 15px; margin-top: 16px; }
.source-label { font-size: 14px; font-weight: 600; color: var(--text-secondary); line-height: 1.7; margin: 0 0 8px; overflow-wrap: anywhere; }
.source-details { margin-top: 13px; }
.source-details summary { color: var(--accent-ink); font-size: 14px; cursor: pointer; line-height: 1.7; }
.source-details .source-label { margin: 11px 0; }
.source-id { font-size: 14px; color: var(--muted); overflow-wrap: anywhere; margin: 10px 0; line-height: 1.7; }
.source-details pre { max-height: 360px; overflow: auto; padding: 13px; margin: 11px 0 0; background: var(--surface); border: 1px solid var(--line); border-radius: 8px; font: inherit; font-size: 16px; line-height: 1.95; white-space: pre-wrap; overflow-wrap: anywhere; }
.no-citation { color: var(--muted); margin: 0; font-size: 14px; line-height: 1.85; }
.suggestion { display: flex; gap: 10px; padding: 15px 0 18px; }
.suggestion > svg { flex-shrink: 0; color: var(--accent-ink); margin-top: 4px; }
.suggestion strong { color: var(--accent-ink); font-size: 14px; }
.suggestion p { margin: 5px 0 0; color: var(--text); white-space: pre-wrap; overflow-wrap: anywhere; font-size: 16px; line-height: 1.85; }
.decision-area { padding-top: 16px; border-top: 1px solid var(--line); }
.field-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 9px; }
.field-heading label { display: flex; align-items: center; gap: 7px; margin: 0; font-size: 14px; color: var(--text-secondary); }
.field-heading label span { color: var(--muted); font-weight: 400; }
.field-heading > span { font-size: 14px; color: var(--muted); }
.note-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 9px; }
.note-actions > span { font-size: 14px; color: var(--muted); }
.note-actions > div { display: flex; gap: 11px; align-items: center; }
.note-conflict { padding: 14px 15px; margin-top: 12px; background: var(--warning-bg); color: var(--warning-text); border-radius: 10px; font-size: 14px; line-height: 1.8; }
.note-conflict p { margin: 6px 0; }
.server-note { white-space: pre-wrap; overflow-wrap: anywhere; }
.note-conflict > div { display: flex; flex-wrap: wrap; gap: 9px; margin-top: 10px; }
.issue-actions { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-top: 18px; }
.issue-actions > div { display: flex; flex-wrap: wrap; gap: 9px; }
.rewrite-hint { font-size: 14px; line-height: 1.8; color: var(--muted); margin: 12px 0 0; }
.loading-state, .empty-review, .no-issues, .filter-empty { text-align: center; padding: 35px 24px; color: var(--muted); font-size: 16px; }
.empty-review > svg, .no-issues > svg { color: var(--accent-ink); }
.empty-review h3, .no-issues h3 { margin: 14px 0 10px; font-size: 19px; color: var(--text); }
.empty-review p, .no-issues p { max-width: 580px; line-height: 1.9; margin: auto; }
.review-footer { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding: 18px 30px; border-top: 1px solid var(--line); background: var(--surface); }
.review-footer p { margin: 0; color: var(--muted); font-size: 14px; line-height: 1.8; }
.review-footer button { flex-shrink: 0; }
.review-dialog button { font: inherit; font-size: 14px; cursor: pointer; }
.primary, .secondary, .danger-button { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 40px; padding: 9px 13px; border: 1px solid var(--line); border-radius: 9px; font-weight: 600 !important; }
.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.primary:hover:not(:disabled) { background: var(--accent-dark); }
.secondary { background: var(--surface); color: var(--text-secondary); }
.danger-button { color: var(--error-text); background: var(--error-bg); border-color: transparent; }
.secondary:hover:not(:disabled), .icon-button:hover:not(:disabled) { color: var(--text); background: var(--surface-hover); }
.compact { padding: 6px 10px; min-height: 34px; }
.icon-button { display: inline-grid; place-items: center; padding: 6px; border: 0; border-radius: 7px; background: none; color: var(--muted); }
.text-button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 6px 0; border: 0; background: none; color: var(--accent-ink); }
button:disabled { opacity: .48; cursor: not-allowed; }
button:focus-visible, textarea:focus-visible, summary:focus-visible { outline: 2px solid var(--accent-ink); outline-offset: 3px; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.exit-layer { position: absolute; inset: 0; display: grid; place-items: center; padding: 25px; background: #10142688; backdrop-filter: blur(3px); }
.exit-confirm { max-width: 510px; padding: 27px; border: 1px solid var(--line); border-radius: 17px; background: var(--surface); box-shadow: var(--shadow); outline: none; }
.exit-confirm > svg { color: var(--warning-text); }
.exit-confirm h3 { font-size: 20px; margin: 13px 0 9px; }
.exit-confirm p { color: var(--text-secondary); font-size: 16px; line-height: 1.85; margin: 0; }
.exit-confirm > div { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 10px; margin-top: 22px; }
.spinning { animation: review-spin 1s linear infinite; }
@keyframes review-spin { to { transform: rotate(360deg); } }
@media (max-width: 760px) {
  .review-backdrop { padding: 10px; }
  .review-dialog { border-radius: 17px; max-height: calc(100dvh - 20px); }
  .review-heading { padding: 20px 18px 17px; }
  .heading-symbol { display: none; }
  .review-heading h2 { font-size: 20px; }
  .review-body { padding: 18px; }
  .request-panel { padding: 16px; }
  .request-actions { align-items: stretch; flex-direction: column; gap: 12px; }
  .task-state-heading { flex-wrap: wrap; }
  .scope-panel dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .issue-card { padding: 17px; }
  .evidence-grid { grid-template-columns: 1fr; }
  .progress-panel { flex-wrap: wrap; }
  .progress-panel > div:last-of-type { margin-left: 33px; }
  .note-actions { flex-wrap: wrap; }
  .note-actions > div { margin-left: auto; }
  .issue-actions > div:last-child { margin-left: auto; }
  .review-footer { padding: 16px 18px; }
  .feedback { flex-wrap: wrap; }
  .section-heading { gap: 10px; flex-wrap: wrap; }
}
@media (max-width: 430px) { .issue-actions > div, .issue-actions > div:last-child { width: 100%; margin-left: 0; } .issue-actions button { flex: 1; } .report-list-heading { align-items: flex-start; flex-direction: column; gap: 7px; } }
@media (prefers-reduced-motion: reduce) { .spinning { animation: none; } }
</style>
