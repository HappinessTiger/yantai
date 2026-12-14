<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { BookOpen, Check, CircleAlert, FileText, Library, LoaderCircle, Plus, RefreshCw, Save, Sparkles, Square, Trash2, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Work } from '../api'
import type { MemoryChapter, MemoryDocument, MemoryEntryKind, MemoryJob, MemorySource, WorkMemoryState } from '../memory'

const props = defineProps<{ work: Work; configured: boolean; initialChapterId?: string }>()
const emit = defineEmits<{ 'request-settings': []; notice: [message: string]; leave: [chapterId: string] }>()
interface DraftBasis { chapterId: string; baseVersion: number; sourceRevisionId: string | null; basisHash: string; jobId: string | null; needsRebind: boolean }
interface LocalMemoryDraft { schema: 1; workId: string; basis: DraftBasis; document: MemoryDocument; savedAt: string }
const kinds: { value: MemoryEntryKind; label: string; hint: string }[] = [
  { value: 'character', label: '人物状态', hint: '位置、身体状况、关系或已经发生的变化' },
  { value: 'event', label: '已发生事件', hint: '本章已经发生、后续需要承接的事情' },
  { value: 'item', label: '物品与归属', hint: '物品当前由谁持有，是否交接、消耗或遗失' },
  { value: 'knowledge', label: '人物认知', hint: '谁已知道、相信或误解了什么，区分客观事实' },
  { value: 'foreshadow', label: '伏笔线索', hint: '正文已经埋下或实际回收的线索' },
]
const activeWorkId = ref(props.work.id)
const state = ref<WorkMemoryState | null>(null)
const selectedId = ref('')
const draft = ref<MemoryDocument | null>(null)
const basis = ref<DraftBasis | null>(null)
const savedDocument = ref('null')
const pendingCommit = ref(false)
const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const busy = ref('')
const message = ref('')
const messageIsError = ref(false)
const recoveryMessage = ref('')
const storageError = ref('')
const validationErrors = ref<string[]>([])
const job = ref<MemoryJob | null>(null)
const pollError = ref('')
const proposalOpen = ref(false)
const sourceOpen = ref(false)
const sourceLoading = ref(false)
const sourceError = ref('')
const source = ref<MemorySource | null>(null)
const proposalDialog = ref<HTMLElement | null>(null)
const sourceDialog = ref<HTMLElement | null>(null)
const sourceCache = reactive(new Map<string, MemorySource>())
let proposalPreviousFocus: HTMLElement | null = null
let sourcePreviousFocus: HTMLElement | null = null
let stateRequest = 0
let sourceRequest = 0
let pollEpoch = 0
let pollTimer: ReturnType<typeof setTimeout> | undefined
let alive = true
let editorReady = false
const currentChapter = computed(() => state.value?.chapters.find(chapter => chapter.chapter_id === selectedId.value) ?? null)
const serialized = computed(() => fingerprint(draft.value))
const dirty = computed(() => !!draft.value && (pendingCommit.value || serialized.value !== savedDocument.value))
const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const proposal = computed(() => currentChapter.value?.proposal ?? null)
const hasProposal = computed(() => !!proposal.value && proposal.value.status === 'completed' && !!proposal.value.document && !proposal.value.reviewed)
const proposalUsable = computed(() => {
  const chapter = currentChapter.value
  const suggestion = proposal.value
  return !!chapter && !!suggestion && hasProposal.value && suggestion.current && chapter.source_ready
    && suggestion.base_version === chapter.memory_version && suggestion.source_revision_id === chapter.confirmed_revision_id
    && suggestion.basis_hash === chapter.basis_hash
})
const bindingCurrent = computed(() => {
  const chapter = currentChapter.value
  const origin = basis.value
  if (!chapter || !origin || origin.needsRebind || !chapter.source_ready) return false
  if (origin.chapterId !== chapter.chapter_id || origin.baseVersion !== chapter.memory_version
    || origin.sourceRevisionId !== chapter.confirmed_revision_id || origin.basisHash !== chapter.basis_hash) return false
  if (!origin.jobId) return true
  const suggestion = chapter.proposal
  return !!suggestion && suggestion.id === origin.jobId && suggestion.current && !suggestion.reviewed
    && suggestion.base_version === origin.baseVersion && suggestion.source_revision_id === origin.sourceRevisionId
    && suggestion.basis_hash === origin.basisHash
})
const sourceLength = computed(() => {
  const revisionId = currentChapter.value?.confirmed_revision_id
  const known = revisionId ? sourceCache.get(revisionId) : null
  const localChapter = props.work.chapters.find(chapter => chapter.id === selectedId.value && chapter.confirmed_revision_id === revisionId)
  const content = known?.content ?? localChapter?.confirmed_content
  return content == null ? null : charCount(content)
})
const tooLongForAi = computed(() => sourceLength.value !== null && sourceLength.value > 30000)
const validCount = computed(() => state.value?.chapters.filter(chapter => chapter.document && chapter.current).length ?? 0)
const staleCount = computed(() => state.value?.chapters.filter(chapter => chapter.document && !chapter.current).length ?? 0)
const emptyCount = computed(() => state.value?.chapters.filter(chapter => !chapter.document).length ?? 0)

function clone(document: MemoryDocument): MemoryDocument { return { summary: document.summary, entries: document.entries.map(entry => ({ ...entry })) } }
function fingerprint(document: MemoryDocument | null): string { return JSON.stringify(document ? { summary: document.summary, entries: document.entries.map(entry => ({ kind: entry.kind, subject: entry.subject, detail: entry.detail, evidence: entry.evidence })) } : null) }
function charCount(value: string): number { return Array.from(value).length }
function errorText(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function notice(text: string, error = false) { message.value = text; messageIsError.value = error }
function kindLabel(kind: MemoryEntryKind): string { return kinds.find(option => option.value === kind)?.label ?? kind }
function kindHint(kind: MemoryEntryKind): string { return kinds.find(option => option.value === kind)?.hint ?? '' }
function chapterStatus(chapter: MemoryChapter): { label: string; tone: string } {
  if (chapter.document) return chapter.current ? { label: '有效', tone: 'success' } : { label: '待复核', tone: 'warning' }
  return { label: '未整理', tone: 'neutral' }
}
function keyFor(chapterId: string, workId = activeWorkId.value): string { return `yantai:memory:${workId}:${chapterId}` }
function validDocument(value: unknown): value is MemoryDocument {
  if (!value || typeof value !== 'object') return false
  const record = value as Partial<MemoryDocument>
  return typeof record.summary === 'string' && Array.isArray(record.entries) && record.entries.every(entry => entry && kinds.some(kind => kind.value === entry.kind) && typeof entry.subject === 'string' && typeof entry.detail === 'string' && typeof entry.evidence === 'string')
}
function preserveDraft(): boolean {
  if (!basis.value || !draft.value) return true
  try {
    // If the author undoes an edit back to the saved document, replace its
    // previous recovery text too. Do not resurrect the undone edit next time.
    if (!dirty.value && !localStorage.getItem(keyFor(basis.value.chapterId))) return true
    const record: LocalMemoryDraft = { schema: 1, workId: activeWorkId.value, basis: { ...basis.value }, document: clone(draft.value), savedAt: new Date().toISOString() }
    localStorage.setItem(keyFor(basis.value.chapterId), JSON.stringify(record))
    storageError.value = ''
    return true
  } catch { storageError.value = '浏览器暂存失败。请保持页面打开，保存记忆成功后再离开。'; return false }
}
function readDraft(chapterId: string): LocalMemoryDraft | null {
  try {
    const raw = localStorage.getItem(keyFor(chapterId))
    if (!raw) return null
    const value = JSON.parse(raw) as Partial<LocalMemoryDraft>
    const origin = value.basis
    if (value.schema !== 1 || value.workId !== activeWorkId.value || !origin || origin.chapterId !== chapterId || !Number.isInteger(origin.baseVersion)
      || typeof origin.basisHash !== 'string' || !(origin.sourceRevisionId === null || typeof origin.sourceRevisionId === 'string')
      || !(origin.jobId === null || typeof origin.jobId === 'string') || typeof origin.needsRebind !== 'boolean' || !validDocument(value.document)) {
      notice('发现无法读取的本机记忆草稿，原暂存记录已保留。', true)
      return null
    }
    return value as LocalMemoryDraft
  } catch { notice('无法读取本机记忆草稿，原暂存记录已保留。', true); return null }
}
function clearSavedDraft(chapterId: string) { try { localStorage.removeItem(keyFor(chapterId)) } catch { storageError.value = '记忆已保存，但浏览器中的旧恢复稿未能清除。' } }
watch([serialized, () => JSON.stringify(basis.value), pendingCommit], () => { if (editorReady) preserveDraft() })

function loadChapterEditor(chapter: MemoryChapter, recover = true) {
  editorReady = false
  selectedId.value = chapter.chapter_id
  savedDocument.value = fingerprint(chapter.document)
  draft.value = chapter.document ? clone(chapter.document) : null
  basis.value = {
    chapterId: chapter.chapter_id, baseVersion: chapter.memory_version,
    sourceRevisionId: chapter.document ? chapter.source_revision_id : chapter.confirmed_revision_id,
    basisHash: chapter.basis_hash, jobId: null, needsRebind: !!chapter.document && !chapter.current,
  }
  pendingCommit.value = false
  recoveryMessage.value = ''
  validationErrors.value = []
  proposalOpen.value = false
  sourceOpen.value = false
  if (recover) {
    const cached = readDraft(chapter.chapter_id)
    const isSavedCopy = cached && fingerprint(cached.document) === savedDocument.value && !cached.basis.jobId
      && cached.basis.baseVersion === basis.value.baseVersion && cached.basis.sourceRevisionId === basis.value.sourceRevisionId
      && cached.basis.basisHash === basis.value.basisHash && cached.basis.needsRebind === basis.value.needsRebind
    if (cached && !isSavedCopy) {
      draft.value = clone(cached.document)
      basis.value = { ...cached.basis }
      pendingCommit.value = true
      recoveryMessage.value = '已恢复本章未保存的记忆草稿。请核对来源与条目，再保存。'
    }
  }
  editorReady = true
}
function acceptState(incoming: WorkMemoryState) {
  if (incoming.work_id !== activeWorkId.value) return
  // Versions never regress when an older read finishes after a save.
  if (state.value) incoming = { ...incoming, chapters: incoming.chapters.map(chapter => {
    const known = state.value?.chapters.find(item => item.chapter_id === chapter.chapter_id)
    return known && known.memory_version > chapter.memory_version ? known : chapter
  }) }
  state.value = incoming
  job.value = incoming.latest_job
  if (!selectedId.value || !incoming.chapters.some(chapter => chapter.chapter_id === selectedId.value)) {
    const first = incoming.chapters.find(chapter => chapter.chapter_id === props.initialChapterId) ?? incoming.chapters[0]
    if (first) loadChapterEditor(first)
  } else if (!dirty.value) {
    const selected = incoming.chapters.find(chapter => chapter.chapter_id === selectedId.value)
    if (selected && (savedDocument.value !== fingerprint(selected.document) || basis.value?.baseVersion !== selected.memory_version
      || basis.value?.sourceRevisionId !== (selected.document ? selected.source_revision_id : selected.confirmed_revision_id)
      || (!!selected.document && basis.value?.needsRebind !== !selected.current))) loadChapterEditor(selected, false)
  }
}
async function refreshState(initial = false): Promise<void> {
  const request = ++stateRequest
  const workId = activeWorkId.value
  if (initial) loading.value = true
  else refreshing.value = true
  try {
    const incoming = await api<WorkMemoryState>(`/works/${workId}/memory`)
    if (!alive || request !== stateRequest || workId !== activeWorkId.value) return
    acceptState(incoming)
    loadError.value = ''
    if (incoming.latest_job && ['queued', 'running'].includes(incoming.latest_job.status)) startPolling(incoming.latest_job.id)
  } catch (error) {
    if (request !== stateRequest || !alive) return
    if (!state.value) loadError.value = errorText(error)
    else notice(errorText(error), true)
  } finally {
    if (request === stateRequest && alive) { loading.value = false; refreshing.value = false }
  }
}
async function selectChapter(chapterId: string) {
  if (busy.value || chapterId === selectedId.value) return
  if (!preserveDraft()) return
  const chapter = state.value?.chapters.find(item => item.chapter_id === chapterId)
  if (chapter) { message.value = ''; loadChapterEditor(chapter) }
}
async function beforeLeave(): Promise<boolean> {
  if (busy.value) { notice('正在处理当前操作，请完成后再离开。'); return false }
  if (!dirty.value) return true
  if (!preserveDraft()) return false
  return window.confirm('记忆尚未保存到本机服务。离开后会保留浏览器中的恢复草稿，但它暂不参与后续写作。确定离开吗？')
}
function leave() { emit('leave', selectedId.value) }
defineExpose({ beforeLeave })

function invalidateStateReads() { ++stateRequest; refreshing.value = false }

function stopPolling() { pollEpoch++; if (pollTimer) clearTimeout(pollTimer); pollTimer = undefined }
function startPolling(jobId: string) {
  stopPolling()
  const epoch = pollEpoch
  pollError.value = ''
  pollTimer = setTimeout(() => { void pollOnce(jobId, epoch) }, 1200)
}
async function pollOnce(jobId: string, epoch: number) {
  try {
    const result = await api<MemoryJob>(`/memory-jobs/${jobId}`)
    if (!alive || epoch !== pollEpoch || result.work_id !== activeWorkId.value) return
    job.value = result
    if (['queued', 'running'].includes(result.status)) pollTimer = setTimeout(() => { void pollOnce(jobId, epoch) }, 1200)
    else {
      stopPolling()
      await refreshState()
      if (result.status === 'completed') notice('记忆建议已生成，请预览、审改并保存后再使用。')
      else if (result.status === 'failed' || result.status === 'interrupted') notice(result.error || result.message || '提取未完成，已有记忆与编辑已保留。', true)
    }
  } catch (error) {
    if (epoch !== pollEpoch || !alive) return
    stopPolling()
    pollError.value = `${errorText(error)} 查询已暂停，可手动继续查询。`
  }
}
async function run(name: string, action: () => Promise<void>) {
  if (busy.value) return
  busy.value = name
  validationErrors.value = []
  try { await action() }
  catch (error) {
    notice(errorText(error), true)
    if (error instanceof ApiError && error.status === 409) { preserveDraft(); await refreshState() }
  } finally { if (alive) busy.value = '' }
}
async function fetchSource(revisionId: string): Promise<MemorySource> {
  const known = sourceCache.get(revisionId)
  if (known) return known
  const workId = activeWorkId.value
  const result = await api<MemorySource>(`/works/${workId}/memory/sources/${revisionId}`)
  if (workId === activeWorkId.value && alive) sourceCache.set(revisionId, result)
  return result
}
async function showSource(revisionId = basis.value?.sourceRevisionId ?? currentChapter.value?.confirmed_revision_id) {
  if (!revisionId) return
  const request = ++sourceRequest
  sourceOpen.value = true
  sourceLoading.value = true
  sourceError.value = ''
  source.value = null
  try {
    const result = await fetchSource(revisionId)
    if (request === sourceRequest && alive) source.value = result
  } catch (error) { if (request === sourceRequest && alive) sourceError.value = errorText(error) }
  finally { if (request === sourceRequest && alive) sourceLoading.value = false }
}
function freshBasis(chapter: MemoryChapter): DraftBasis { return { chapterId: chapter.chapter_id, baseVersion: chapter.memory_version, sourceRevisionId: chapter.confirmed_revision_id, basisHash: chapter.basis_hash, jobId: null, needsRebind: false } }
function startManual() {
  const chapter = currentChapter.value
  if (!chapter?.source_ready || busy.value) return
  if ((dirty.value || draft.value) && !window.confirm('从空白重新整理会替换当前编辑区内容，已保存的记忆仍保留。确认放弃当前未保存的编辑并开始吗？')) return
  basis.value = freshBasis(chapter)
  draft.value = { summary: '', entries: [] }
  pendingCommit.value = true
  recoveryMessage.value = ''
  validationErrors.value = []
  notice('已开始手工整理。只有保存记忆后，这些内容才会用于后续写作。')
}
function rebindCurrent() {
  const chapter = currentChapter.value
  if (!chapter?.source_ready || !draft.value || busy.value) return
  if (!window.confirm('保留当前内容作为参考，改为依据本章最新确认稿手工复核。请重新核对摘要、事实及每条证据；保存后才会生效。继续吗？')) return
  basis.value = freshBasis(chapter)
  pendingCommit.value = true
  validationErrors.value = []
  notice('已重新绑定当前确认稿。旧内容尚未生效，请逐条复核后保存。')
  void showSource(chapter.confirmed_revision_id)
}
function addEntry() { if (draft.value && draft.value.entries.length < 32) draft.value.entries.push({ kind: 'character', subject: '', detail: '', evidence: '' }) }
function useProposal() {
  const suggestion = proposal.value
  if (!suggestion?.document || !proposalUsable.value || busy.value) return
  if (dirty.value && !window.confirm('载入 AI 建议会替换当前未保存的记忆编辑。已保存记忆保持不变；如需保留当前编辑，请取消并先保存。仍要替换吗？')) return
  draft.value = clone(suggestion.document)
  basis.value = { chapterId: suggestion.chapter_id, baseVersion: suggestion.base_version, sourceRevisionId: suggestion.source_revision_id, basisHash: suggestion.basis_hash, jobId: suggestion.id, needsRebind: false }
  pendingCommit.value = true
  recoveryMessage.value = ''
  validationErrors.value = []
  proposalOpen.value = false
  notice('AI 建议已载入编辑区，仍未生效。请审改后点击“保存记忆”。')
}
async function generateMemory() {
  if (!props.configured) { emit('request-settings'); return }
  const chapter = currentChapter.value
  if (!chapter?.source_ready || !chapter.confirmed_revision_id || running.value || busy.value) return
  if (!preserveDraft()) return
  if (hasProposal.value && !window.confirm('本章已有待审建议。再次提取会生成一份新建议，当前编辑仍会保留。确定再次调用模型吗？')) return
  await run('generate', async () => {
    const original = await fetchSource(chapter.confirmed_revision_id as string)
    if (charCount(original.content) > 30000) throw new Error('本章确认稿超过 30,000 字符，暂不支持 AI 提取。可以继续手工整理记忆。')
    invalidateStateReads()
    const result = await api<MemoryJob>('/memory-jobs', json('POST', { chapter_id: chapter.chapter_id, expected_version: chapter.memory_version, expected_revision_id: chapter.confirmed_revision_id, expected_basis_hash: chapter.basis_hash }))
    invalidateStateReads()
    job.value = result
    if (state.value) state.value.latest_job = result
    startPolling(result.id)
    notice('已开始从确认稿提取记忆。完成后只生成待审建议，不会自动采用。')
  })
}
async function cancelJob() {
  if (!job.value || !running.value) return
  const jobId = job.value.id
  await run('cancel', async () => {
    const result = await api<MemoryJob>(`/memory-jobs/${jobId}/cancel`, json('POST'))
    stopPolling()
    job.value = result
    await refreshState()
    if (result.status === 'completed') notice('任务已先于取消完成，结果保留为待审建议。')
    else if (['queued', 'running'].includes(result.status)) startPolling(result.id)
    else notice('提取已取消，已有记忆与未保存编辑保持不变。')
  })
}
async function dismissProposal() {
  const suggestion = proposal.value
  if (!suggestion || busy.value) return
  if (!window.confirm('忽略这份 AI 建议？已保存记忆保持不变。')) return
  await run('dismiss', async () => {
    await api<unknown>(`/memory-jobs/${suggestion.id}/dismiss`, json('POST'))
    invalidateStateReads()
    proposalOpen.value = false
    await refreshState()
    notice('已忽略这份建议。')
  })
}
function validateDocument(document: MemoryDocument, original: string): string[] {
  const errors: string[] = []
  if (!document.summary.trim() && !document.entries.length) errors.push('请填写本章摘要，或至少整理一条记忆。')
  if (charCount(document.summary) > 1600) errors.push('本章摘要最多 1,600 字符。')
  if (document.entries.length > 32) errors.push('每章最多整理 32 条记忆。')
  document.entries.forEach((entry, index) => {
    const label = `第 ${index + 1} 条`
    if (!entry.subject.trim()) errors.push(`${label}请填写主体。`)
    else if (charCount(entry.subject) > 100) errors.push(`${label}主体最多 100 字符。`)
    if (!entry.detail.trim()) errors.push(`${label}请填写具体内容。`)
    else if (charCount(entry.detail) > 700) errors.push(`${label}具体内容最多 700 字符。`)
    if (!entry.evidence.trim()) errors.push(`${label}请引用一段本章确认稿原文作为证据。`)
    else if (charCount(entry.evidence) > 500) errors.push(`${label}原文证据最多 500 字符。`)
    else if (!original.includes(entry.evidence)) errors.push(`${label}证据不是本章确认稿的完整原句片段，请对照来源复制，保留原有标点与换行。`)
  })
  return errors
}
async function saveMemory() {
  if (!draft.value || !basis.value || !bindingCurrent.value || !dirty.value) return
  const snapshot = clone(draft.value)
  const origin = { ...basis.value }
  const snapshotJson = fingerprint(snapshot)
  await run('save', async () => {
    if (!origin.sourceRevisionId) throw new Error('请先确认本章正文。')
    const original = await fetchSource(origin.sourceRevisionId)
    validationErrors.value = validateDocument(snapshot, original.content)
    if (validationErrors.value.length) { notice('请先修改下方标出的内容，编辑已保留。', true); return }
    invalidateStateReads()
    const result = await api<WorkMemoryState>(`/chapters/${origin.chapterId}/memory`, json('PUT', {
      document: snapshot, expected_version: origin.baseVersion, source_revision_id: origin.sourceRevisionId,
      expected_basis_hash: origin.basisHash, ...(origin.jobId ? { job_id: origin.jobId } : {}),
    }))
    invalidateStateReads()
    const saved = result.chapters.find(chapter => chapter.chapter_id === origin.chapterId)
    if (!saved?.document) throw new Error('服务已响应，但未返回保存后的记忆，请刷新确认；当前编辑仍保留。')
    const known = state.value?.chapters.find(chapter => chapter.chapter_id === origin.chapterId)
    if (known && (known.memory_version > saved.memory_version || (known.memory_version === saved.memory_version
      && (known.basis_hash !== saved.basis_hash || known.confirmed_revision_id !== saved.confirmed_revision_id || (!known.current && saved.current))))) {
      pendingCommit.value = true
      preserveDraft()
      notice('本次保存已返回，但服务器已有更新的记忆或确认稿。当前编辑已保留，请核对来源后重新整理。', true)
      return
    }
    acceptState(result)
    if (selectedId.value === origin.chapterId && fingerprint(draft.value) === snapshotJson) {
      loadChapterEditor(saved, false)
      clearSavedDraft(origin.chapterId)
      recoveryMessage.value = ''
    } else if (selectedId.value === origin.chapterId) {
      basis.value = { ...origin, baseVersion: saved.memory_version, jobId: null, needsRebind: !saved.current }
      savedDocument.value = snapshotJson
      pendingCommit.value = false
      preserveDraft()
    }
    notice('记忆已保存，后续写作将使用与确认稿一致的有效记忆。')
    emit('notice', '作品记忆已保存')
  })
}
function unload(event: BeforeUnloadEvent) { if (dirty.value) { preserveDraft(); event.preventDefault(); event.returnValue = '' } }
function modalKeyboard(event: KeyboardEvent) {
  const dialog = sourceOpen.value ? sourceDialog.value : proposalOpen.value ? proposalDialog.value : null
  if (!dialog) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopImmediatePropagation()
    if (sourceOpen.value) sourceOpen.value = false
    else proposalOpen.value = false
  } else if (event.key === 'Tab') {
    const targets = Array.from(dialog.querySelectorAll<HTMLElement>('button:not(:disabled), [href], input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex="0"]'))
    const first = targets[0]
    const last = targets[targets.length - 1]
    if (!first || !last) { event.preventDefault(); dialog.focus(); return }
    if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) { event.preventDefault(); first.focus() }
  }
}
watch(proposalOpen, async open => {
  if (open) { proposalPreviousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null; await nextTick(); if (proposalOpen.value) proposalDialog.value?.focus() }
  else if (proposalPreviousFocus?.isConnected) proposalPreviousFocus.focus()
})
watch(sourceOpen, async open => {
  if (open) { sourcePreviousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null; await nextTick(); if (sourceOpen.value) sourceDialog.value?.focus() }
  else if (sourcePreviousFocus?.isConnected) sourcePreviousFocus.focus()
})
onMounted(() => { void refreshState(true); window.addEventListener('beforeunload', unload); window.addEventListener('keydown', modalKeyboard, true) })
watch(() => props.work.id, (id) => {
  preserveDraft()
  stopPolling()
  ++stateRequest
  ++sourceRequest
  editorReady = false
  activeWorkId.value = id
  state.value = null
  selectedId.value = ''
  draft.value = null
  basis.value = null
  pendingCommit.value = false
  sourceCache.clear()
  message.value = ''
  loadError.value = ''
  void refreshState(true)
})
watch(() => props.work.chapters.map(chapter => `${chapter.id}:${chapter.confirmed_revision_id}:${chapter.has_unconfirmed_changes}`).join('|'), () => { if (state.value && !busy.value) void refreshState() })
onBeforeUnmount(() => { preserveDraft(); alive = false; ++stateRequest; ++sourceRequest; stopPolling(); window.removeEventListener('beforeunload', unload); window.removeEventListener('keydown', modalKeyboard, true) })
</script>

<template>
  <section class="memory-workspace">
    <header class="memory-header">
      <div class="heading-copy"><span class="eyebrow"><Library :size="15" /> 作品记忆</span><h1>{{ work.title }}</h1><p>把已发生的故事整理清楚，让下一章承接你的确认稿。</p></div>
      <div class="header-actions"><button class="secondary" :disabled="loading || refreshing || !!busy" @click="refreshState()"><RefreshCw :size="16" :class="{ spinning: refreshing }" />刷新状态</button><button class="secondary" :disabled="!!busy" @click="leave"><BookOpen :size="16" />返回正文</button></div>
    </header>
    <div class="memory-principle"><CircleAlert :size="18" /><p>记忆绑定确认稿，保存后才进入后续写作。旧章改动后，相关记忆需要复核；未来规划与已经发生的事实分开记录。</p></div>
    <div v-if="message" class="feedback" :class="messageIsError ? 'error' : 'info'" role="status"><CircleAlert v-if="messageIsError" :size="18" /><Check v-else :size="18" /><span>{{ message }}</span><button class="icon-button" aria-label="关闭提示" @click="message = ''"><X :size="16" /></button></div>
    <div v-if="storageError" class="feedback error" role="alert"><CircleAlert :size="18" /><span>{{ storageError }}</span></div>
    <div v-if="loading" class="state-panel"><LoaderCircle class="spinning" :size="25" /><p>正在读取作品记忆…</p></div>
    <div v-else-if="loadError" class="state-panel"><CircleAlert :size="26" /><h2>暂时无法读取记忆</h2><p>{{ loadError }}</p><button class="secondary" @click="refreshState(true)">重新读取</button></div>
    <template v-else-if="state">
      <div class="memory-metrics"><span><strong>{{ validCount }}</strong> 章有效记忆</span><span><strong>{{ staleCount }}</strong> 章待复核</span><span><strong>{{ emptyCount }}</strong> 章未整理</span><span class="metric-note">AI 建议未经保存不会生效</span></div>
      <div v-if="job && (running || pollError || job.status === 'failed' || job.status === 'interrupted' || job.status === 'cancelled')" class="job-banner" :class="{ 'job-failed': job.status === 'failed' || job.status === 'interrupted' }">
        <LoaderCircle v-if="running && !pollError" class="spinning" :size="20" /><CircleAlert v-else :size="20" />
        <div><strong>{{ pollError ? '任务查询已暂停' : running ? '正在提取记忆' : job.status === 'cancelled' ? '任务已取消' : '提取未完成' }}</strong><p>{{ pollError || job.error || job.message }}</p><small>只读取确认稿，不会修改正文或自动保存记忆。</small></div>
        <div class="job-actions"><button v-if="job.chapter_id !== selectedId" class="secondary compact" :disabled="!!busy" @click="selectChapter(job.chapter_id)">查看任务章节</button><button v-if="pollError" class="secondary compact" :disabled="!!busy" @click="startPolling(job.id)">继续查询</button><button v-if="running" class="secondary compact" :disabled="!!busy" @click="cancelJob"><Square :size="14" />取消提取</button></div>
      </div>
      <div v-if="state.chapters.length" class="memory-layout">
        <aside class="chapter-sidebar"><div class="sidebar-heading"><h2>按章整理</h2><span>{{ state.chapters.length }} 章</span></div><nav aria-label="记忆章节"><button v-for="chapter in state.chapters" :key="chapter.chapter_id" class="chapter-choice" :class="{ selected: chapter.chapter_id === selectedId }" :disabled="!!busy" @click="selectChapter(chapter.chapter_id)"><span class="chapter-number">第 {{ chapter.number }} 章</span><strong>{{ chapter.title || '未命名章节' }}</strong><span class="chapter-badges"><span class="status-pill" :class="chapterStatus(chapter).tone">{{ chapterStatus(chapter).label }}</span><span v-if="chapter.proposal?.status === 'completed' && !chapter.proposal.reviewed && chapter.proposal.document" class="status-pill info">待审建议</span><span v-if="chapter.chapter_id === selectedId && dirty" class="unsaved-dot" title="编辑尚未保存">编辑中</span></span></button></nav></aside>
        <main v-if="currentChapter" class="memory-main">
          <section class="chapter-top card"><div class="chapter-title-row"><div><span class="section-kicker">第 {{ currentChapter.number }} 章</span><h2>{{ currentChapter.title || '未命名章节' }}</h2></div><span class="status-pill" :class="chapterStatus(currentChapter).tone">{{ chapterStatus(currentChapter).label }}</span></div>
            <p v-if="!currentChapter.source_ready" class="source-warning">请先确认本章及前面各章的最新正文，再整理记忆。已有内容可以查看，暂不进入新的保存或提取流程。</p>
            <p v-else class="source-description">当前来源已就绪。记忆只依据确认稿；本章和前章的修改会使原有记忆需要重新复核。</p>
            <div class="chapter-actions"><button class="primary" :disabled="!currentChapter.source_ready || running || !!busy || tooLongForAi" @click="generateMemory"><LoaderCircle v-if="busy === 'generate'" class="spinning" :size="17" /><Sparkles v-else :size="17" />{{ configured ? '从确认稿提取建议' : '设置模型后提取' }}</button><button class="secondary" :disabled="!currentChapter.source_ready || !!busy" @click="startManual"><Plus :size="17" />从空白手工整理</button><button class="text-button" :disabled="!currentChapter.confirmed_revision_id" @click="showSource(currentChapter.confirmed_revision_id)"><FileText :size="16" />查看当前确认稿</button></div>
            <p v-if="tooLongForAi" class="helper warning-text">本章超过 30,000 字符，可手工整理；当前不支持 AI 提取。</p><p v-else-if="!configured" class="helper">手工整理无需模型。AI 提取只在点击后调用已配置的模型。</p>
          </section>
          <div v-if="hasProposal" class="proposal-banner"><div><span class="section-kicker">待审建议</span><strong>{{ proposalUsable ? 'AI 已整理好一份记忆建议' : '这份建议的依据已经变化' }}</strong><p>{{ proposalUsable ? '先查看摘要、事实和原文证据，载入编辑区后仍需你保存。' : '可以查看内容，但不能直接采用。请依据当前确认稿重新整理。' }}</p></div><button class="secondary" :disabled="!!busy" @click="proposalOpen = true">预览建议</button></div>
          <div v-if="recoveryMessage" class="feedback info"><FileText :size="18" /><span>{{ recoveryMessage }}</span></div>
          <section v-if="draft" class="editor-card card">
            <div class="editor-heading"><div><h2>记忆审改</h2><p>{{ basis?.jobId ? '正在审改 AI 建议，尚未保存生效。' : '保留与未来章节有关的事实，不必复述整章。' }}</p></div><span class="status-pill" :class="dirty ? 'warning' : 'neutral'">{{ dirty ? '有未保存编辑' : '已保存版本' }}</span></div>
            <div v-if="!bindingCurrent" class="binding-warning"><CircleAlert :size="18" /><div><strong>这份内容需要重新核对来源</strong><p>原记忆、建议或本机草稿的来源与当前版本不一致，不能直接保存。可保留内容作为参考，再明确绑定当前确认稿。</p><button class="secondary compact" :disabled="!currentChapter.source_ready || !!busy" @click="rebindCurrent">以当前确认稿重新整理</button></div></div>
            <div class="source-bar"><span>{{ basis?.jobId ? '来源：AI 建议对应的确认稿' : '来源：记忆绑定的确认稿' }}</span><button class="text-button" :disabled="!basis?.sourceRevisionId" @click="showSource()"><FileText :size="15" />对照原文来源</button></div>
            <fieldset :disabled="!!busy" class="memory-fields"><div class="field-heading"><label for="memory-summary">本章摘要</label><span :class="{ 'error-text': charCount(draft.summary) > 1600 }">{{ charCount(draft.summary) }} / 1600</span></div><textarea id="memory-summary" v-model="draft.summary" rows="5" placeholder="概括本章实际发生的关键变化，保留后续需要承接的因果。" /><div class="entries-heading"><div><h3>事实与线索</h3><p>每条附一段完整、连续的原文证据，保留原有标点和换行。</p></div><span>{{ draft.entries.length }} / 32 条</span></div>
              <article v-for="(entry, index) in draft.entries" :key="index" class="memory-entry"><div class="entry-top"><span class="entry-index">{{ String(index + 1).padStart(2, '0') }}</span><select v-model="entry.kind" :aria-label="`第 ${index + 1} 条类别`"><option v-for="kind in kinds" :key="kind.value" :value="kind.value">{{ kind.label }}</option></select><button class="icon-button delete-entry" :aria-label="`删除第 ${index + 1} 条`" @click="draft.entries.splice(index, 1)"><Trash2 :size="17" /></button></div><p class="entry-hint">{{ kindHint(entry.kind) }}</p><label :for="`memory-subject-${index}`">主体 <span>人物、物品、事件或线索名称 · 最多 100 字符</span></label><input :id="`memory-subject-${index}`" v-model="entry.subject" placeholder="例如：林舟、玄铁钥匙、矿洞失踪案" /><label :for="`memory-detail-${index}`">具体内容 <span>最多 700 字符</span></label><textarea :id="`memory-detail-${index}`" v-model="entry.detail" rows="3" placeholder="明确是谁、发生了什么变化；人物相信的事不等于客观事实。" /><label :for="`memory-evidence-${index}`">原文证据 <span>直接复制本章确认稿中的连续文字 · 最多 500 字符</span></label><textarea :id="`memory-evidence-${index}`" v-model="entry.evidence" class="evidence-input" rows="3" placeholder="粘贴原句，不改写、不使用省略号拼接。" /></article>
              <div v-if="!draft.entries.length" class="entries-empty">暂时没有条目。可以只保存摘要，也可以添加人物、事件或伏笔。</div><button class="secondary add-entry" :disabled="draft.entries.length >= 32" @click="addEntry"><Plus :size="17" />添加一条记忆</button>
            </fieldset>
            <div v-if="validationErrors.length" class="validation-panel" role="alert"><strong>以下内容需要调整</strong><ul><li v-for="error in validationErrors" :key="error">{{ error }}</li></ul></div>
            <footer class="save-bar"><div><strong>{{ dirty ? '本次编辑尚未用于后续写作' : currentChapter.current ? '已保存的有效记忆可用于续写' : '待复核内容不会作为有效记忆使用' }}</strong><p>保存前请核对事实及引用，AI 建议不会自行生效。</p></div><button class="primary" :disabled="!dirty || !bindingCurrent || !!busy" @click="saveMemory"><LoaderCircle v-if="busy === 'save'" class="spinning" :size="17" /><Save v-else :size="17" />{{ busy === 'save' ? '正在保存' : '保存记忆' }}</button></footer>
          </section>
          <section v-else class="empty-memory card"><div class="empty-icon"><Library :size="31" /></div><h2>这一章还没有作品记忆</h2><p>从确认稿提取建议，或从空白开始手工整理。先把重要事实记下来，再继续下一章。</p><span>作者审改的正文始终是依据。</span></section>
        </main>
      </div>
      <div v-else class="state-panel"><BookOpen :size="30" /><h2>先完成一个章节</h2><p>确认正文后，就可以在这里整理作品记忆。</p><button class="secondary" @click="leave">返回正文</button></div>
    </template>

    <div v-if="proposalOpen && proposal?.document" class="memory-modal-backdrop" @click.self="proposalOpen = false"><section ref="proposalDialog" class="memory-modal proposal-modal" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="memory-proposal-title"><header><div><span class="section-kicker">AI 待审建议</span><h2 id="memory-proposal-title">先核对，再载入审改</h2></div><button class="icon-button" aria-label="关闭建议预览" @click="proposalOpen = false"><X :size="21" /></button></header><div class="modal-body"><p class="modal-intro">这份建议尚未保存，不参与后续写作。载入后可以修改摘要、调整条目或剔除不准确的信息。</p><div v-if="!proposalUsable" class="feedback warning"><CircleAlert :size="18" /><span>建议的来源或记忆版本已变化，只可查看，不能直接采用。</span></div><h3>本章摘要</h3><p class="preview-text">{{ proposal.document.summary || '未提供摘要' }}</p><div class="preview-entries"><article v-for="(entry, index) in proposal.document.entries" :key="index"><div><span class="status-pill neutral">{{ kindLabel(entry.kind) }}</span><h3>{{ entry.subject }}</h3></div><p>{{ entry.detail }}</p><blockquote>{{ entry.evidence }}</blockquote></article></div><button class="text-button" @click="showSource(proposal.source_revision_id)"><FileText :size="16" />对照建议引用的确认稿</button></div><footer><button class="text-button" :disabled="!!busy || basis?.jobId === proposal.id" @click="dismissProposal">忽略这份建议</button><button class="primary" :disabled="!proposalUsable || !!busy" @click="useProposal">载入建议并审改</button></footer></section></div>
    <div v-if="sourceOpen" class="memory-modal-backdrop source-backdrop" @click.self="sourceOpen = false"><section ref="sourceDialog" class="memory-modal source-modal" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="memory-source-title"><header><div><span class="section-kicker">只读来源 · 不改动正文</span><h2 id="memory-source-title">{{ source ? `第 ${source.number} 章 · ${source.title || '未命名章节'}` : '确认稿原文' }}</h2></div><button class="icon-button" aria-label="关闭原文来源" @click="sourceOpen = false"><X :size="21" /></button></header><div class="modal-body"><div v-if="sourceLoading" class="state-panel"><LoaderCircle class="spinning" :size="24" /><p>正在读取来源…</p></div><div v-else-if="sourceError" class="feedback error">{{ sourceError }}</div><template v-else-if="source"><div class="source-explanation">这是该份记忆对应的冻结确认稿。可选中文字复制到“原文证据”，不会修改当前编辑稿。</div><pre class="source-content">{{ source.content }}</pre></template></div><footer><span>记忆条目的证据必须完整出现在这份原文中。</span><button class="secondary" @click="sourceOpen = false">返回审改</button></footer></section></div>
  </section>
</template>

<style scoped>
.memory-workspace { max-width: 1560px; margin: 0 auto; padding: clamp(22px, 3vw, 44px); color: var(--text); font-size: 1rem; }
.memory-workspace button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; border-radius: 9px; font-size: .9375rem; line-height: 1.5; min-height: 42px; padding: 10px 15px; font-weight: 500; }
.memory-workspace button:focus-visible { outline: 3px solid var(--accent-ink); outline-offset: 3px; }
.memory-workspace .primary { background: var(--accent); color: #fff; border: 1px solid var(--accent); }
.memory-workspace .primary:hover:not(:disabled) { background: var(--accent-dark); border-color: var(--accent-dark); }
.memory-workspace .secondary { background: var(--surface); color: var(--text); border: 1px solid var(--line); }
.memory-workspace .secondary:hover:not(:disabled) { background: var(--surface-hover); border-color: var(--accent-ink); }
.memory-workspace .text-button { background: transparent; color: var(--accent-ink); border: 1px solid transparent; padding: 8px 4px; }
.memory-workspace .text-button:hover:not(:disabled) { background: var(--soft); }
.memory-workspace .icon-button { background: transparent; color: var(--muted); border: 1px solid transparent; padding: 6px; min-height: 34px; width: 34px; flex-shrink: 0; }
.memory-workspace .icon-button:hover:not(:disabled) { color: var(--text); background: var(--surface-hover); }
.memory-workspace .compact { font-size: .875rem; min-height: 36px; padding: 7px 11px; }
.memory-header, .header-actions, .chapter-title-row, .chapter-actions, .editor-heading, .field-heading, .entries-heading, .save-bar, .sidebar-heading, .source-bar { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.memory-header { align-items: flex-start; margin-bottom: 24px; }
.heading-copy { min-width: 0; }
.eyebrow { display: inline-flex; align-items: center; gap: 7px; color: var(--accent-ink); font-size: .875rem; font-weight: 600; margin-bottom: 9px; }
.memory-header h1 { font-family: 'Noto Serif SC', 'Songti SC', serif; font-size: clamp(1.65rem, 2.4vw, 2.15rem); line-height: 1.45; overflow-wrap: anywhere; }
.heading-copy p { color: var(--text-secondary); margin-top: 10px; line-height: 1.8; }
.header-actions { flex-shrink: 0; flex-wrap: wrap; justify-content: flex-end; }
.memory-principle, .feedback { display: flex; gap: 11px; align-items: flex-start; padding: 14px 17px; border-radius: 10px; font-size: 1rem; line-height: 1.75; margin-bottom: 16px; }
.memory-principle { background: var(--surface); color: var(--text-secondary); border: 1px solid var(--line); }
.memory-principle > svg, .feedback > svg { margin-top: 4px; flex-shrink: 0; }
.feedback span { flex: 1; }
.feedback .icon-button { margin: -4px -6px -4px 0; color: inherit; }
.feedback.info { color: var(--info-text); background: var(--info-bg); }
.feedback.error { color: var(--error-text); background: var(--error-bg); }
.feedback.warning { color: var(--warning-text); background: var(--warning-bg); }
.memory-metrics { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 25px; margin: 23px 0; color: var(--text-secondary); font-size: .875rem; }
.memory-metrics strong { font-size: 1.25rem; font-weight: 600; color: var(--text); margin-right: 3px; }
.metric-note { margin-left: auto; color: var(--muted); }
.memory-layout { display: grid; grid-template-columns: 252px minmax(0, 1fr); gap: 24px; align-items: start; }
.chapter-sidebar { position: sticky; top: 24px; border: 1px solid var(--line); border-radius: 14px; background: var(--surface); overflow: hidden; }
.sidebar-heading { padding: 19px 18px 15px; }
.sidebar-heading h2 { font-size: 1rem; }
.sidebar-heading > span { color: var(--muted); font-size: .875rem; }
.chapter-sidebar nav { padding: 0 9px 10px; max-height: calc(100vh - 190px); overflow-y: auto; }
.memory-workspace .chapter-choice { display: flex; flex-direction: column; align-items: flex-start; text-align: left; gap: 7px; width: 100%; padding: 15px 13px; border: 1px solid transparent; background: transparent; margin-bottom: 4px; color: var(--text); }
.memory-workspace .chapter-choice:hover:not(:disabled) { background: var(--surface-hover); }
.memory-workspace .chapter-choice.selected { background: var(--soft); border-color: color-mix(in srgb, var(--accent-ink) 30%, var(--line)); }
.chapter-number, .section-kicker { color: var(--muted); font-size: .875rem; font-weight: 500; }
.chapter-choice.selected .chapter-number { color: var(--accent-ink); }
.chapter-choice strong { font-size: 1rem; font-weight: 500; overflow-wrap: anywhere; line-height: 1.6; }
.chapter-badges { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.status-pill { display: inline-flex; align-items: center; width: fit-content; flex-shrink: 0; border-radius: 5px; padding: 3px 7px; font-size: .875rem; font-weight: 400; line-height: 1.45; }
.status-pill.neutral { color: var(--text-secondary); background: var(--surface-soft); }
.status-pill.success { color: var(--success-text); background: var(--success-bg); }
.status-pill.warning, .unsaved-dot { color: var(--warning-text); background: var(--warning-bg); }
.status-pill.info { color: var(--info-text); background: var(--info-bg); }
.unsaved-dot { font-size: .875rem; border-radius: 5px; padding: 3px 6px; }
.memory-main { display: grid; gap: 20px; min-width: 0; }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--shadow); }
.chapter-top { padding: 24px 26px; }
.chapter-title-row { align-items: flex-start; }
.chapter-title-row h2 { margin-top: 5px; font-size: 1.4rem; font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; }
.source-description { color: var(--text-secondary); margin: 14px 0 18px; line-height: 1.8; }
.source-warning { color: var(--warning-text); background: var(--warning-bg); padding: 12px 14px; border-radius: 8px; margin: 16px 0; line-height: 1.8; }
.chapter-actions { justify-content: flex-start; flex-wrap: wrap; gap: 9px; }
.helper { margin-top: 12px; font-size: .875rem; color: var(--muted); line-height: 1.7; }
.warning-text { color: var(--warning-text); }
.error-text { color: var(--error-text) !important; }
.job-banner { display: flex; align-items: flex-start; gap: 13px; background: var(--info-bg); color: var(--info-text); border-radius: 12px; padding: 18px 20px; margin-bottom: 23px; }
.job-banner > svg { flex-shrink: 0; margin-top: 3px; }
.job-banner > div:not(.job-actions) { flex: 1; }
.job-banner strong { font-size: 1rem; }
.job-banner p { margin: 4px 0; line-height: 1.7; }
.job-banner small { font-size: .875rem; }
.job-banner.job-failed { background: var(--error-bg); color: var(--error-text); }
.job-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.proposal-banner { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 20px 24px; background: var(--info-bg); color: var(--info-text); border: 1px solid color-mix(in srgb, var(--info-text) 22%, transparent); border-radius: 12px; }
.proposal-banner .section-kicker { display: block; color: inherit; margin-bottom: 5px; }
.proposal-banner strong { font-size: 1.0625rem; font-weight: 600; }
.proposal-banner p { font-size: .9375rem; margin-top: 6px; line-height: 1.7; }
.proposal-banner button { flex-shrink: 0; }
.editor-card { padding: 25px 26px 0; overflow: hidden; }
.editor-heading { align-items: flex-start; margin-bottom: 20px; }
.editor-heading h2 { font-size: 1.2rem; }
.editor-heading p { color: var(--text-secondary); margin-top: 6px; line-height: 1.7; }
.binding-warning { display: flex; gap: 11px; padding: 16px; background: var(--warning-bg); color: var(--warning-text); border-radius: 9px; margin-bottom: 18px; }
.binding-warning > svg { flex-shrink: 0; margin-top: 3px; }
.binding-warning p { margin: 6px 0 12px; line-height: 1.7; }
.source-bar { background: var(--surface-soft); color: var(--text-secondary); border: 1px solid var(--line); border-radius: 8px; padding: 5px 13px; margin-bottom: 22px; font-size: .875rem; }
.source-bar .text-button { font-size: .875rem; }
.memory-fields { border: 0; margin: 0; padding: 0; min-width: 0; }
.memory-fields label { margin: 16px 0 8px; color: var(--text); font-size: .875rem; font-weight: 500; line-height: 1.6; }
.memory-fields label span { color: var(--muted); font-size: .875rem; font-weight: 400; }
.memory-fields input, .memory-fields textarea, .memory-fields select { color: var(--text); background: var(--surface-soft); border: 1px solid var(--line); font-size: 1rem; }
.memory-fields textarea { line-height: 1.85; }
.memory-fields input:focus, .memory-fields textarea:focus, .memory-fields select:focus { background: var(--surface); border-color: var(--accent-ink); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-ink) 15%, transparent); }
.field-heading { margin-bottom: 9px; }
.field-heading label { margin: 0; }
.field-heading > span { color: var(--muted); font-size: .875rem; }
.entries-heading { align-items: flex-start; margin: 27px 0 16px; }
.entries-heading h3 { font-size: 1.0625rem; }
.entries-heading p { margin-top: 6px; color: var(--text-secondary); font-size: .9375rem; line-height: 1.7; }
.entries-heading > span { white-space: nowrap; color: var(--muted); font-size: .875rem; }
.memory-entry { padding: 20px; border: 1px solid var(--line); border-radius: 10px; margin-bottom: 15px; background: var(--surface); }
.entry-top { display: flex; align-items: center; gap: 12px; }
.entry-index { font-size: .9375rem; color: var(--muted); font-variant-numeric: tabular-nums; }
.entry-top select { width: 180px; padding: 8px 10px; }
.entry-top .delete-entry { margin-left: auto; }
.entry-top .delete-entry:hover { color: var(--error-text); background: var(--error-bg); }
.entry-hint { color: var(--muted); font-size: .875rem; margin-top: 12px; line-height: 1.7; }
.evidence-input { font-family: 'Noto Serif SC', 'Songti SC', serif; }
.entries-empty { text-align: center; color: var(--muted); background: var(--surface-soft); border: 1px dashed var(--line); border-radius: 9px; padding: 25px 20px; line-height: 1.8; }
.memory-workspace .add-entry { margin: 5px 0 25px; width: 100%; background: var(--surface-soft); }
.validation-panel { color: var(--error-text); background: var(--error-bg); padding: 16px 18px; border-radius: 9px; margin-bottom: 20px; }
.validation-panel ul { padding-left: 22px; margin: 9px 0 0; }
.validation-panel li { margin-top: 6px; line-height: 1.7; }
.save-bar { margin: 0 -26px; padding: 20px 26px; background: var(--surface-soft); border-top: 1px solid var(--line); }
.save-bar strong { font-size: .9375rem; font-weight: 500; }
.save-bar p { color: var(--muted); font-size: .875rem; margin-top: 5px; line-height: 1.7; }
.save-bar button { flex-shrink: 0; min-width: 127px; }
.empty-memory { display: grid; justify-items: center; padding: 54px 32px; text-align: center; }
.empty-icon { display: grid; place-items: center; width: 67px; height: 67px; border-radius: 17px; background: var(--soft); color: var(--accent-ink); margin-bottom: 21px; }
.empty-memory h2 { font-size: 1.3rem; }
.empty-memory p { color: var(--text-secondary); max-width: 470px; margin: 12px 0 18px; line-height: 1.85; }
.empty-memory > span { font-size: .875rem; color: var(--muted); }
.state-panel { display: grid; justify-items: center; gap: 15px; padding: 58px 26px; text-align: center; color: var(--text-secondary); }
.state-panel > svg { color: var(--accent-ink); }
.state-panel h2 { font-size: 1.3rem; color: var(--text); }
.state-panel p { max-width: 600px; line-height: 1.8; }
.memory-modal-backdrop { position: fixed; z-index: 80; inset: 0; display: grid; place-items: center; background: rgb(12 16 33 / 53%); padding: 25px; backdrop-filter: blur(3px); }
.source-backdrop { z-index: 90; }
.memory-modal { width: min(880px, 100%); max-height: calc(100dvh - 50px); display: flex; flex-direction: column; background: var(--surface); color: var(--text); border: 1px solid var(--line); border-radius: 16px; box-shadow: var(--shadow); overflow: hidden; }
.memory-modal > header, .memory-modal > footer { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 22px 26px; flex-shrink: 0; }
.memory-modal > header { border-bottom: 1px solid var(--line); align-items: flex-start; }
.memory-modal h2 { font-size: 1.3rem; line-height: 1.6; margin-top: 5px; }
.memory-modal > footer { border-top: 1px solid var(--line); background: var(--surface-soft); }
.memory-modal > footer > span { color: var(--text-secondary); font-size: .875rem; }
.modal-body { overflow: auto; padding: 23px 26px; }
.modal-intro { color: var(--text-secondary); line-height: 1.8; margin-bottom: 23px; }
.modal-body h3 { font-size: 1.0625rem; }
.preview-text { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.9; margin: 11px 0 24px; }
.preview-entries { display: grid; gap: 14px; }
.preview-entries article { border: 1px solid var(--line); border-radius: 10px; padding: 18px; }
.preview-entries article > div { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 11px; }
.preview-entries article > p { white-space: pre-wrap; line-height: 1.8; overflow-wrap: anywhere; }
.preview-entries blockquote { margin: 14px 0 0; padding: 12px 15px; border-left: 3px solid var(--line); background: var(--surface-soft); color: var(--text-secondary); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.85; }
.source-explanation { background: var(--info-bg); color: var(--info-text); font-size: .9375rem; padding: 13px 16px; border-radius: 8px; line-height: 1.75; margin-bottom: 24px; }
.source-content { margin: 0; font-family: 'Noto Serif SC', 'Songti SC', serif; font-size: 1.0625rem; line-height: 2.1; white-space: pre-wrap; overflow-wrap: anywhere; }
.spinning { animation: memory-spin 1.1s linear infinite; }
@keyframes memory-spin { to { transform: rotate(360deg); } }
@media (max-width: 1150px) {
  .memory-header { flex-direction: column; gap: 19px; }
  .header-actions { justify-content: flex-start; }
  .memory-layout { grid-template-columns: 213px minmax(0, 1fr); gap: 17px; }
  .chapter-top, .editor-card { padding: 21px 20px; }
  .editor-card { padding-bottom: 0; }
  .save-bar { margin: 0 -20px; padding: 18px 20px; }
  .job-banner { flex-wrap: wrap; }
  .job-actions { width: 100%; justify-content: flex-start; margin-left: 33px; }
  .source-bar { align-items: flex-start; flex-direction: column; gap: 1px; padding: 10px 12px; }
}
@media (max-width: 850px) {
  .memory-workspace { padding: 24px 18px; }
  .memory-layout { display: block; }
  .chapter-sidebar { position: static; margin-bottom: 19px; }
  .chapter-sidebar nav { display: flex; overflow-x: auto; padding: 0 10px 9px; gap: 7px; max-height: none; }
  .memory-workspace .chapter-choice { min-width: 190px; max-width: 240px; margin: 0; }
  .metric-note { margin-left: 0; width: 100%; }
  .memory-modal-backdrop { padding: 15px; }
  .memory-modal { max-height: calc(100dvh - 30px); }
}
@media (max-width: 560px) {
  .memory-workspace { padding: 20px 12px; }
  .memory-header h1 { font-size: 1.7rem; }
  .header-actions { width: 100%; gap: 8px; }
  .header-actions > button { flex: 1; }
  .memory-principle { padding: 13px; }
  .memory-metrics { gap: 9px 16px; }
  .chapter-top, .editor-card { padding: 18px 15px; }
  .editor-card { padding-bottom: 0; }
  .chapter-title-row h2 { font-size: 1.2rem; }
  .chapter-actions > .primary, .chapter-actions > .secondary { width: 100%; }
  .editor-heading, .proposal-banner, .save-bar, .entries-heading { flex-direction: column; align-items: flex-start; gap: 11px; }
  .proposal-banner { padding: 18px; }
  .proposal-banner button { width: 100%; }
  .memory-entry { padding: 14px; }
  .memory-fields label span { display: block; margin: 4px 0 0; }
  .entry-top select { width: min(180px, 70%); }
  .save-bar { margin: 0 -15px; padding: 17px 15px; }
  .save-bar button { width: 100%; }
  .job-banner { padding: 15px; }
  .job-actions { margin-left: 0; }
  .memory-modal-backdrop { padding: 7px; }
  .memory-modal { max-height: calc(100dvh - 14px); border-radius: 12px; }
  .memory-modal > header, .memory-modal > footer, .modal-body { padding: 18px 16px; }
  .memory-modal > footer { flex-wrap: wrap; }
  .memory-modal > footer > button { flex: 1; }
  .source-modal > footer > span { width: 100%; }
}
@media (prefers-reduced-motion: reduce) { .spinning { animation-duration: 2.5s; } }
</style>
