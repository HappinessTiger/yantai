<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { BookOpen, Check, CheckCheck, ChevronRight, CircleAlert, Copy, Download, FileText, GitBranch, Layers3, LoaderCircle, Map, MapPin, Plus, RefreshCw, Save, Sparkles, Square, Trash2, Users, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Work } from '../api'
import type { PlanCandidate, PlanChapter, PlanDocument, PlanJob, PlanRegion, PlanSelection, PlanState, PlanVolume, PlanningTaskMetadata } from '../planning/types'
import { clampPosition, clonePlan, planFingerprint, planId, reindexVolumes, regionTrail, validatePlan } from '../planning/document'
import ChapterRouteMap from './planning/ChapterRouteMap.vue'
import WorldRegionMap from './planning/WorldRegionMap.vue'
import PlanPreview from './planning/PlanPreview.vue'

const props = defineProps<{ work: Work; configured: boolean; autoGenerate?: boolean }>()
const emit = defineEmits<{ 'work-updated': [work: Work]; 'request-settings': []; 'write': []; 'leave': [preserve: boolean]; 'auto-started': []; 'notice': [message: string] }>()
interface LocalPlan { workId: string; baseVersion: number; sourceHash: string | null; outlineBaseHash: string; outlineBaseText: string; outline: string; document: PlanDocument | null; savedAt: string }
interface PlanDiagnostics { available: boolean; issues: { path: string; code: string; message: string }[]; raw_output: string | null }
type GraphExpose = { exportSvg: () => void }
const tab = ref<'outline' | 'route' | 'map'>('outline')
const currentWork = ref(props.work)
const state = ref<PlanState | null>(null)
const draft = ref<PlanDocument | null>(null)
const savedJson = ref('null')
const baseVersion = ref(0)
const sourceHash = ref<string | null>(null)
const outline = ref(props.work.idea)
const outlineBaseText = ref(props.work.idea)
const outlineBaseHash = ref(props.work.idea_hash)
const selected = ref<PlanSelection | null>(null)
const loading = ref(true)
const busy = ref('')
const message = ref('')
const messageError = ref(false)
const recoveryNotice = ref('')
const loadError = ref('')
const job = ref<PlanJob | null>(null)
const pollError = ref('')
const candidate = ref<PlanCandidate | null>(null)
const comparison = ref<'candidate' | 'conflict' | null>(null)
const diagnosticsOpen = ref(false)
const diagnosticsLoading = ref(false)
const diagnosticsError = ref('')
const diagnostics = ref<PlanDiagnostics | null>(null)
const diagnosticsJobId = ref('')
const diagnosticsJobMessage = ref('')
const conflict = ref(false)
const conflictReason = ref('')
const recovered = ref<LocalPlan | null>(null)
const generationInstruction = ref('')
interface ExpansionInput { count: number; instruction: string }
const expansionInputs = ref<Record<string, ExpansionInput>>({})
const routeGraph = ref<GraphExpose | null>(null)
const worldGraph = ref<GraphExpose | null>(null)
let pollTimer: ReturnType<typeof setTimeout> | undefined
let pollEpoch = 0
let stateReadSequence = 0
let mounted = true
let initialized = false
const documentJson = computed(() => planFingerprint(draft.value))
const documentDirty = computed(() => documentJson.value !== savedJson.value)
const outlineDirty = computed(() => outline.value !== outlineBaseText.value)
const dirty = computed(() => documentDirty.value || outlineDirty.value)
const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const planConfirmed = computed(() => !!state.value?.document && state.value.confirmed_version === state.value.version && !state.value.stale && !dirty.value && !conflict.value)
const counties = computed(() => draft.value?.regions.filter((item) => item.kind === '县') ?? [])
const selectedVolume = computed(() => selected.value?.kind === 'volume' ? draft.value?.volumes.find((item) => item.id === selected.value?.id) : null)
const selectedChapter = computed(() => selected.value?.kind === 'chapter' ? draft.value?.volumes.flatMap((volume) => volume.chapters).find((item) => item.id === selected.value?.id) : null)
const selectedChapterVolume = computed(() => draft.value?.volumes.find(volume => volume.chapters.some(chapter => chapter.id === selectedChapter.value?.id)) ?? null)
const canDeleteSelectedChapter = computed(() => !!selectedChapterVolume.value && (selectedChapterVolume.value.id === draft.value?.volumes[0]?.id ? selectedChapterVolume.value.chapters.length > 1 : selectedChapterVolume.value.chapters.at(-1)?.id === selectedChapter.value?.id))
const expandedChapterCount = computed(() => draft.value?.volumes.reduce((sum, volume) => sum + volume.chapters.length, 0) ?? 0)
const selectedExpansion = computed<ExpansionInput>(() => selectedVolume.value ? expansionInput(selectedVolume.value.id) : { count: 12, instruction: '' })
const expansionRemaining = computed(() => selectedVolume.value ? remainingChapters(selectedVolume.value) : 0)
const expansionBatch = computed(() => selectedVolume.value ? batchCount(selectedVolume.value) : 0)
const candidateDescription = computed(() => taskDescription(candidate.value))
const selectedRegion = computed(() => selected.value?.kind === 'region' ? draft.value?.regions.find((item) => item.id === selected.value?.id) : null)
const selectedLink = computed(() => selected.value?.kind === 'link' ? draft.value?.links.find((item) => item.id === selected.value?.id) : null)
const parentChoices = computed(() => draft.value?.regions.filter((item) => item.kind === (selectedRegion.value?.kind === '县' ? '府' : '州')) ?? [])
const candidateApplicable = computed(() => !!candidate.value && candidate.value.base_version === state.value?.version && candidate.value.source_idea_hash === currentWork.value.idea_hash && !dirty.value && !conflict.value)
const displayErrors = computed(() => draft.value ? validatePlan(draft.value) : [])
const cacheKey = computed(() => `yantai:plan:${props.work.id}`)

function notice(text: string, error = false) { message.value = text; messageError.value = error }
function errorText(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请重试。' }
function localSnapshot(): LocalPlan { return { workId: props.work.id, baseVersion: baseVersion.value, sourceHash: sourceHash.value, outlineBaseHash: outlineBaseHash.value, outlineBaseText: outlineBaseText.value, outline: outline.value, document: draft.value ? clonePlan(draft.value) : null, savedAt: new Date().toISOString() } }
function preserveDraft() {
  try { localStorage.setItem(cacheKey.value, JSON.stringify(localSnapshot())) }
  catch { throw new Error('浏览器无法暂存规划，请保持页面打开并保存到本机服务后再离开。') }
}
function clearCache() { try { localStorage.removeItem(cacheKey.value) } catch { /* Saved server versions remain available. */ } }
function readCache(): LocalPlan | null {
  try {
    const raw = localStorage.getItem(cacheKey.value)
    if (!raw) return null
    const value = JSON.parse(raw) as Partial<LocalPlan>
    return value.workId === props.work.id && typeof value.outline === 'string' && typeof value.baseVersion === 'number' && typeof value.outlineBaseHash === 'string' ? value as LocalPlan : null
  } catch { return null }
}
watch([outline, documentJson], () => {
  if (!initialized) return
  if (dirty.value) { try { preserveDraft() } catch (error) { notice(errorText(error), true) } }
  else if (!conflict.value && !recovered.value) clearCache()
})
watch(() => props.work, (work) => {
  if (work.id !== currentWork.value.id) return
  currentWork.value = work
  if (work.idea_hash !== outlineBaseHash.value) {
    if (outlineDirty.value) { conflict.value = true; conflictReason.value = '总纲已在其他操作中更新，请比较后选择。' }
    else { outline.value = work.idea; outlineBaseText.value = work.idea; outlineBaseHash.value = work.idea_hash }
  }
})

function acceptState(incoming: PlanState, replace = false) {
  if (state.value && incoming.version < state.value.version) return
  incoming = { ...incoming, stale: incoming.stale || (!!incoming.document && incoming.source_idea_hash !== currentWork.value.idea_hash) }
  if (state.value && incoming.version === state.value.version && state.value.confirmed_version === state.value.version && incoming.confirmed_version !== incoming.version) incoming = { ...incoming, confirmed_version: state.value.confirmed_version }
  const hadEdits = documentDirty.value
  state.value = incoming
  job.value = incoming.job
  candidate.value = incoming.candidate
  if (!replace && hadEdits) {
    if (incoming.version !== baseVersion.value) { conflict.value = true; conflictReason.value = '服务器有新的规划版本，本机编辑已保留。' }
    return
  }
  draft.value = incoming.document ? clonePlan(incoming.document) : null
  savedJson.value = planFingerprint(incoming.document)
  baseVersion.value = incoming.version
  sourceHash.value = incoming.source_idea_hash
  if (!selected.value && draft.value?.volumes[0]) selected.value = { kind: 'volume', id: draft.value.volumes[0].id }
}

async function refreshState() {
  const sequence = ++stateReadSequence
  const epoch = pollEpoch
  const trackedId = job.value?.id
  const incoming = await api<PlanState>(`/works/${props.work.id}/plan`)
  if (!mounted || sequence !== stateReadSequence || epoch !== pollEpoch || trackedId !== job.value?.id) return
  acceptState(incoming)
  if (incoming.job && ['queued', 'running'].includes(incoming.job.status)) schedulePoll(incoming.job.id)
}
async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const incoming = await api<PlanState>(`/works/${props.work.id}/plan`)
    acceptState(incoming, true)
    const cached = readCache()
    if (cached && (cached.outline !== outline.value || planFingerprint(cached.document) !== savedJson.value)) {
      if (cached.baseVersion === incoming.version && cached.sourceHash === incoming.source_idea_hash && cached.outlineBaseHash === currentWork.value.idea_hash) {
        outline.value = cached.outline
        draft.value = cached.document ? clonePlan(cached.document) : null
        recoveryNotice.value = '已恢复本机未保存的规划修改，检查后可保存或继续编辑。'
      } else {
        // Keep the actual recovered text in the editor, with its original base
        // versions. Further typing or leaving must not replace this recovery
        // record with the server's different document before a choice is made.
        outline.value = cached.outline
        outlineBaseText.value = cached.outlineBaseText
        outlineBaseHash.value = cached.outlineBaseHash
        draft.value = cached.document ? clonePlan(cached.document) : incoming.document ? clonePlan(incoming.document) : null
        baseVersion.value = cached.baseVersion
        sourceHash.value = cached.sourceHash
        recovered.value = null
        conflict.value = true
        conflictReason.value = '已保留本机恢复稿；它与服务器版本不同，请比较后选择。'
      }
    }
    initialized = true
    if (incoming.job && ['queued', 'running'].includes(incoming.job.status)) schedulePoll(incoming.job.id)
    if (incoming.document) tab.value = 'route'
  } catch (error) { loadError.value = errorText(error) }
  finally { loading.value = false }
}

async function reconcileConflict(error: unknown) {
  if (!(error instanceof ApiError) || error.status !== 409) return
  conflict.value = true
  conflictReason.value = error.message
  preserveDraft()
  const results = await Promise.allSettled([api<PlanState>(`/works/${props.work.id}/plan`), api<Work>(`/works/${props.work.id}`)])
  if (results[0].status === 'fulfilled') {
    // Do not replace edits during conflict recovery.
    state.value = results[0].value
    candidate.value = results[0].value.candidate
    job.value = results[0].value.job
  }
  if (results[1].status === 'fulfilled') currentWork.value = results[1].value
  comparison.value = 'conflict'
}
async function run(name: string, action: () => Promise<void>) {
  if (busy.value) return
  busy.value = name
  try { await action() }
  catch (error) { notice(errorText(error), true); await reconcileConflict(error) }
  finally { busy.value = '' }
}

async function saveOutline() {
  if (!outlineDirty.value) return
  if (!outline.value.trim()) throw new Error('请先填写故事灵感或完整纲要。')
  if (outline.value.length > 30000) throw new Error('总纲最多 30,000 字符。')
  if (conflict.value) throw new Error('请先比较并处理规划或总纲的版本差异。')
  const text = outline.value
  const result = await api<Work>(`/works/${props.work.id}/outline`, json('PATCH', { idea: text, expected_hash: outlineBaseHash.value }))
  outlineBaseText.value = text
  outlineBaseHash.value = result.idea_hash
  currentWork.value = result
  emit('work-updated', result)
  if (state.value?.document) state.value = { ...state.value, stale: state.value.source_idea_hash !== result.idea_hash }
}
async function savePlan(rebindStale = false) {
  if (!draft.value) {
    if (documentDirty.value) throw new Error('本机规划为空，不能覆盖已有规划。请在版本比较中保留服务器规划。')
    return
  }
  if (!documentDirty.value && !(rebindStale && state.value?.stale)) return
  if (conflict.value) throw new Error('请先处理版本差异，本机修改仍保留。')
  const errors = validatePlan(draft.value)
  if (errors.length) throw new Error(errors[0])
  const snapshot = clonePlan(draft.value)
  const serialized = planFingerprint(snapshot)
  const result = await api<PlanState>(`/works/${props.work.id}/plan`, json('PUT', { document: snapshot, expected_version: baseVersion.value, expected_idea_hash: currentWork.value.idea_hash }))
  if (state.value && result.version < state.value.version) {
    conflict.value = true
    conflictReason.value = '保存响应返回时，服务器已有更新的规划。本机编辑仍保留，请比较后继续。'
    throw new Error(conflictReason.value)
  }
  if (state.value?.version === result.version && state.value.confirmed_version === result.version) result.confirmed_version = result.version
  state.value = result
  baseVersion.value = result.version
  sourceHash.value = result.source_idea_hash
  savedJson.value = serialized
  candidate.value = result.candidate
  if (planFingerprint(draft.value) === serialized) {
    draft.value = result.document ? clonePlan(result.document) : null
    savedJson.value = planFingerprint(result.document)
  }
}
async function saveEverything(rebindStale = false) {
  // Inputs remain editable during saves. Repeat until every visible edit is saved.
  do { await saveOutline(); await savePlan(rebindStale) } while (dirty.value || (rebindStale && !!state.value?.stale))
  clearCache()
  recoveryNotice.value = ''
}
async function saveBeforeLeave() {
  if (busy.value) throw new Error('规划操作正在进行，请稍等完成后再切换。')
  if (conflict.value) throw new Error('请先处理规划差异，或使用“保留本机稿并返回”。')
  if (!dirty.value) return
  busy.value = 'save'
  try { await saveEverything(false) }
  catch (error) { notice(errorText(error), true); await reconcileConflict(error); throw error }
  finally { busy.value = '' }
}
async function saveExplicit() { await run('save', async () => { await saveEverything(true); notice('规划已保存为新版本，确认后用于正文生成。') }) }
async function confirmPlan() {
  await run('confirm', async () => {
    await saveEverything(true)
    if (!draft.value) throw new Error('请先生成或载入一份完整规划。')
    const result = await api<PlanState>(`/works/${props.work.id}/plan/confirm`, json('POST', { expected_version: baseVersion.value, expected_idea_hash: currentWork.value.idea_hash }))
    acceptState(result)
    notice('规划已确认。后续生成会使用这个版本，已有正文不会自动改写。')
  })
}

async function refreshWorkMetadata() {
  const workId = props.work.id
  try {
    const updated = await api<Work>(`/works/${workId}`)
    if (mounted && props.work.id === workId && updated.updated_at >= currentWork.value.updated_at) {
      currentWork.value = updated
      emit('work-updated', updated)
    }
  } catch { /* The tracked task remains recoverable if this metadata read fails. */ }
}
async function generatePlan() {
  if (running.value || busy.value) return
  if (!props.configured) { emit('request-settings'); notice('请先连接模型，再生成全书规划。', true); return }
  await run('generate', async () => {
    await saveEverything(false)
    invalidateTracking()
    job.value = await api<PlanJob>('/planning-jobs', json('POST', { work_id: props.work.id, expected_version: baseVersion.value, instruction: generationInstruction.value.trim() }))
    notice('正在根据完整纲要整理分卷路线、第一卷章节与州府县地图。')
    schedulePoll(job.value.id)
    // Starting a real model task changes a demo work's source on the server.
    // Refresh that metadata so returning to the manuscript never claims that
    // this work has only used the fixed, non-AI example.
    await refreshWorkMetadata()
  })
}
function expansionInput(volumeId: string): ExpansionInput {
  if (!expansionInputs.value[volumeId]) {
    let input: ExpansionInput = { count: 12, instruction: '' }
    try {
      const raw = localStorage.getItem(`yantai:volume-expansion:${props.work.id}:${volumeId}`)
      const cached = raw ? JSON.parse(raw) as Partial<ExpansionInput> : null
      if (cached && Number.isInteger(cached.count) && cached.count! >= 1 && cached.count! <= 20 && typeof cached.instruction === 'string') input = { count: cached.count!, instruction: cached.instruction }
    } catch { /* Optional request preferences do not replace saved planning content. */ }
    expansionInputs.value[volumeId] = input
  }
  return expansionInputs.value[volumeId]!
}
function remainingChapters(volume: PlanVolume): number { return Math.max(0, volume.end_chapter - volume.start_chapter + 1 - volume.chapters.length) }
function batchCount(volume: PlanVolume): number {
  const count = expansionInput(volume.id).count
  return Number.isInteger(count) && count >= 1 && count <= 20 ? Math.max(0, Math.min(count, remainingChapters(volume), 1000 - volume.chapters.length)) : 0
}
function taskDescription(task: PlanningTaskMetadata | null | undefined): string {
  if (task?.kind !== 'volume_expansion') return '全书规划候选'
  const volume = draft.value?.volumes.find(item => item.id === task.volume_id) ?? candidate.value?.document.volumes.find(item => item.id === task.volume_id)
  return `${volume?.title || '后续卷'} · 第 ${task.range_start ?? '—'}–${task.range_end ?? '—'} 章展开候选`
}
async function generateExpansion(volume = selectedVolume.value) {
  if (!volume || !draft.value || volume.id === draft.value.volumes[0]?.id || running.value || busy.value) return
  if (!planConfirmed.value) { notice('请先保存并确认当前规划，再展开后续卷。总纲过期或存在版本差异时不能开始。', true); return }
  const input = expansionInput(volume.id)
  const count = batchCount(volume)
  if (!count) { notice(remainingChapters(volume) === 0 ? '本卷章节已全部展开。' : volume.chapters.length >= 1000 ? '每个后续卷最多展开 1,000 章。' : '每批章数须为 1–20 之间的整数。', true); return }
  if (Array.from(input.instruction).length > 3000) { notice('展开要求最多 3,000 字符。', true); return }
  if (!props.configured) { emit('request-settings'); notice('请先连接模型，再展开后续卷。'); return }
  if (candidate.value && candidateApplicable.value && !window.confirm('已有一份尚未采用的规划候选。开始新任务后，将优先显示新的结果；若要保留旧候选，请先预览并下载。继续展开吗？')) return
  const start = volume.start_chapter + volume.chapters.length
  await run('expand-volume', async () => {
    try { localStorage.setItem(`yantai:volume-expansion:${props.work.id}:${volume.id}`, JSON.stringify(input)) } catch { notice('本次展开要求无法暂存，任务仍会按当前要求生成。') }
    invalidateTracking()
    job.value = await api<PlanJob>('/volume-expansion-jobs', json('POST', { work_id: props.work.id, volume_id: volume.id, expected_version: baseVersion.value, chapter_count: count, instruction: input.instruction.trim() }))
    pollError.value = ''
    notice(`正在为《${volume.title}》展开第 ${start}–${start + count - 1} 章；已有章节、其他卷和地图保持不变。完成后请比较候选。`)
    schedulePoll(job.value.id)
    await refreshWorkMetadata()
  })
}
async function retryJob() {
  const previous = job.value
  if (previous?.kind !== 'volume_expansion') { await generatePlan(); return }
  const volume = draft.value?.volumes.find(item => item.id === previous.volume_id)
  if (!volume) { notice('原任务对应的分卷已不存在，请重新选择要展开的卷。', true); return }
  selected.value = { kind: 'volume', id: volume.id }
  tab.value = 'route'
  const count = previous.range_start != null && previous.range_end != null ? previous.range_end - previous.range_start + 1 : 12
  expansionInput(volume.id).count = Math.min(20, Math.max(1, count))
  if (typeof previous.instruction === 'string') expansionInput(volume.id).instruction = previous.instruction
  notice('已定位原展开任务，恢复原批次章数与展开要求。重试仍只补这一批章节，不会重新推演全书。')
  if (previous.range_start != null && previous.range_start !== volume.start_chapter + volume.chapters.length) { notice('本卷的已展开范围发生变化。已定位原任务分卷，请核对下一批范围后重新展开。', true); return }
  await generateExpansion(volume)
}
function invalidateTracking() { clearTimeout(pollTimer); pollEpoch++; stateReadSequence++ }
function schedulePoll(id: string) { clearTimeout(pollTimer); const epoch = pollEpoch; if (mounted && job.value?.id === id) pollTimer = setTimeout(() => { void poll(id, epoch) }, 1100) }
async function poll(id: string, epoch = pollEpoch) {
  try {
    if (!mounted || job.value?.id !== id || epoch !== pollEpoch) return
    const result = await api<PlanJob>(`/planning-jobs/${id}`)
    if (!mounted || job.value?.id !== id || epoch !== pollEpoch) return
    job.value = result
    pollError.value = ''
    if (['queued', 'running'].includes(result.status)) { schedulePoll(id); return }
    await refreshState()
    if (!mounted || epoch !== pollEpoch || job.value?.id !== id) return
    if (currentWork.value.source === 'demo') await refreshWorkMetadata()
    if (result.status === 'completed') {
      notice(result.kind === 'volume_expansion' ? `${taskDescription(result)}已生成，请比较采用后重新确认规划。` : result.applied ? '规划已生成，可直接编辑路线与地图。审核满意后确认。' : '生成了新的规划候选，已有规划保持不变。')
      if (result.applied && !dirty.value) tab.value = 'route'
    } else notice(result.error || result.message || '规划生成未完成。', result.status !== 'cancelled')
  } catch (error) { if (mounted && job.value?.id === id && epoch === pollEpoch) { pollError.value = errorText(error); schedulePoll(id) } }
}
async function cancelJob() {
  if (!job.value) return
  const id = job.value.id
  await run('cancel', async () => {
    const result = await api<PlanJob>(`/planning-jobs/${id}/cancel`, json('POST'))
    if (!mounted || job.value?.id !== id) return
    invalidateTracking()
    job.value = result
    if (result.status === 'cancelled') { await refreshState(); notice('已取消生成，已有规划和本机修改均保留。') }
    else await poll(result.id)
  })
}
async function openDiagnostics() {
  if (!job.value || job.value.status !== 'failed') return
  const id = job.value.id
  diagnosticsJobId.value = id
  diagnosticsJobMessage.value = job.value.error || job.value.message
  diagnosticsOpen.value = true
  diagnosticsLoading.value = true
  diagnosticsError.value = ''
  diagnostics.value = null
  try {
    const result = await api<PlanDiagnostics>(`/planning-jobs/${id}/diagnostics`)
    if (mounted && diagnosticsJobId.value === id) diagnostics.value = result
  } catch (error) {
    if (mounted && diagnosticsJobId.value === id) diagnosticsError.value = errorText(error)
  } finally {
    if (mounted && diagnosticsJobId.value === id) diagnosticsLoading.value = false
  }
}
function downloadModelOutput() {
  const raw = diagnostics.value?.raw_output
  if (raw === null || raw === undefined) return
  const url = URL.createObjectURL(new Blob([raw], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${currentWork.value.title}-规划模型返回-${diagnosticsJobId.value.slice(0, 8)}.txt`
  link.click()
  URL.revokeObjectURL(url)
}
async function demoPlan() {
  await run('demo', async () => {
    const result = await api<PlanState>(`/works/${props.work.id}/plan/demo`, json('POST', { expected_version: baseVersion.value }))
    acceptState(result)
    tab.value = 'route'
    notice('已载入固定示例规划与地图，本次未调用 AI。')
  })
}
async function applyCandidate() {
  await run('apply', async () => {
    if (!candidate.value || !candidateApplicable.value) throw new Error('候选依据已变化，请查看或下载后重新生成。')
    const applied = candidate.value
    const result = await api<PlanState>(`/planning-candidates/${applied.id}/apply`, json('POST', { expected_version: baseVersion.value }))
    acceptState(result)
    comparison.value = null
    tab.value = 'route'
    if (applied.kind === 'volume_expansion' && !dirty.value) {
      const volume = draft.value?.volumes.find(item => item.id === applied.volume_id)
      const chapter = volume?.chapters.find(item => item.number === applied.range_start)
      if (volume) selected.value = chapter ? { kind: 'chapter', id: chapter.id } : { kind: 'volume', id: volume.id }
    }
    notice(applied.kind === 'volume_expansion' ? '已采用本批章节路线。规划仍待确认；确认后用于后续正文，已有正文不会改写。' : '已采用新规划。它仍为待确认版本，已有章节没有改动。')
  })
}
function chooseConflict(useLocal: boolean) {
  if (!state.value) return
  if (useLocal) {
    if (recovered.value) {
      outline.value = recovered.value.outline
      draft.value = recovered.value.document ? clonePlan(recovered.value.document) : state.value.document ? clonePlan(state.value.document) : null
    }
    outlineBaseText.value = currentWork.value.idea
    outlineBaseHash.value = currentWork.value.idea_hash
    baseVersion.value = state.value.version
    sourceHash.value = state.value.source_idea_hash
    savedJson.value = planFingerprint(state.value.document)
    notice('已按你的选择保留本机稿。请检查内容并点击保存，服务器版本尚未被覆盖。')
  } else {
    outline.value = currentWork.value.idea
    outlineBaseText.value = currentWork.value.idea
    outlineBaseHash.value = currentWork.value.idea_hash
    acceptState(state.value, true)
    notice('已使用服务器版本。')
  }
  emit('work-updated', currentWork.value)
  conflict.value = false
  conflictReason.value = ''
  recovered.value = null
  comparison.value = null
  if (dirty.value) preserveDraft(); else clearCache()
}

function choose(selection: PlanSelection) { selected.value = selection }
function editNumber(event: Event): number { return Number((event.target as HTMLInputElement).value) }
function setRules(event: Event) { if (draft.value) draft.value.world_rules = (event.target as HTMLTextAreaElement).value.split('\n').filter((line) => line.trim()) }
function setLandmarks(event: Event) { if (selectedRegion.value) selectedRegion.value.landmarks = (event.target as HTMLTextAreaElement).value.split('\n').filter((line) => line.trim()) }
function moveCounty(position: { id: string; x: number; y: number }) {
  const region = draft.value?.regions.find((item) => item.id === position.id && item.kind === '县')
  if (region) { region.x = Math.round(clampPosition(position.x) * 10) / 10; region.y = Math.round(clampPosition(position.y) * 10) / 10 }
}
function toggleLocation(id: string) {
  const chapter = selectedChapter.value
  if (!chapter) return
  if (chapter.location_ids.includes(id)) chapter.location_ids = chapter.location_ids.filter((value) => value !== id)
  else chapter.location_ids.push(id)
}
function createChapter(number: number): PlanChapter { return { id: planId('chapter'), number, title: `第${number}章`, summary: '', goal: '', location_ids: counties.value[0] ? [counties.value[0].id] : [] } }
function addChapter() {
  const first = draft.value?.volumes[0]
  if (!draft.value || !first) return
  if (first.chapters.length >= 60) { notice('第一卷最多 60 章。', true); return }
  const chapter = createChapter(first.chapters.length + 1)
  first.chapters.push(chapter)
  reindexVolumes(draft.value)
  selected.value = { kind: 'chapter', id: chapter.id }
}
function deleteChapter() {
  const volume = selectedChapterVolume.value
  if (!draft.value || !volume || !selectedChapter.value) return
  if (!canDeleteSelectedChapter.value) { notice(volume.id === draft.value.volumes[0]?.id ? '第一卷至少保留一章。' : '后续卷只能删除已展开范围的最后一章，以保持章节连续。', true); return }
  volume.chapters = volume.chapters.filter((item) => item.id !== selectedChapter.value?.id)
  reindexVolumes(draft.value)
  selected.value = { kind: 'volume', id: volume.id }
}
function addVolume() {
  if (!draft.value) return
  if (draft.value.volumes.length >= 8) { notice('全书最多 8 卷。', true); return }
  const start = (draft.value.volumes.at(-1)?.end_chapter ?? 0) + 1
  const volume: PlanVolume = { id: planId('volume'), title: `第${draft.value.volumes.length + 1}卷`, summary: '', start_chapter: start, end_chapter: start + 11, chapters: [] }
  draft.value.volumes.push(volume)
  selected.value = { kind: 'volume', id: volume.id }
}
function setVolumeLength(event: Event) {
  if (!selectedVolume.value || !draft.value) return
  const requested = editNumber(event)
  if (!Number.isFinite(requested)) return
  const minimum = Math.max(1, selectedVolume.value.chapters.length)
  const maximum = Math.max(1000, selectedVolume.value.end_chapter - selectedVolume.value.start_chapter + 1)
  const count = Math.min(maximum, Math.max(minimum, Math.floor(requested)))
  if (requested < minimum) notice(`本卷已展开 ${selectedVolume.value.chapters.length} 章，范围不能小于已展开数量。`, true)
  ;(event.target as HTMLInputElement).value = String(count)
  selectedVolume.value.end_chapter = selectedVolume.value.start_chapter + count - 1
  reindexVolumes(draft.value)
}
function deleteVolume() {
  if (!draft.value || !selectedVolume.value) return
  if (draft.value.volumes[0]?.id === selectedVolume.value.id) { notice('第一卷保留逐章路线，可编辑其内容或删除多余章节。', true); return }
  draft.value.volumes = draft.value.volumes.filter((item) => item.id !== selectedVolume.value?.id)
  reindexVolumes(draft.value)
  selected.value = { kind: 'volume', id: draft.value.volumes[0]!.id }
}
function addCharacter() { if (draft.value && draft.value.characters.length < 12) draft.value.characters.push({ id: planId('person'), name: '新人物', personality: '', goal: '' }) }
function makeRegion(kind: PlanRegion['kind'], parent: PlanRegion | null, x: number, y: number): PlanRegion { return { id: planId('region'), name: `新${kind}`, kind, parent_id: parent?.id ?? null, description: '', x: clampPosition(x), y: clampPosition(y), landmarks: [] } }
function addRegion(kind: PlanRegion['kind']) {
  if (!draft.value) return
  const needed = kind === '州' ? 3 : kind === '府' ? 2 : 1
  if (draft.value.regions.length + needed > 60) { notice('区域总数最多 60 个。', true); return }
  let parent: PlanRegion | null = null
  if (kind !== '州') {
    const requiredKind = kind === '府' ? '州' : '府'
    parent = selectedRegion.value?.kind === requiredKind ? selectedRegion.value : draft.value.regions.find((item) => item.kind === requiredKind) ?? null
    if (!parent) { notice(`请先添加${requiredKind}。`, true); return }
  }
  const offset = (draft.value.regions.length % 7) * 3
  const region = makeRegion(kind, parent, parent ? parent.x + 4 : 35 + offset, parent ? parent.y + 4 : 35 + offset)
  draft.value.regions.push(region)
  if (kind === '州') {
    const prefecture = makeRegion('府', region, region.x, region.y)
    draft.value.regions.push(prefecture, makeRegion('县', prefecture, region.x, region.y))
  } else if (kind === '府') draft.value.regions.push(makeRegion('县', region, region.x, region.y))
  selected.value = { kind: 'region', id: region.id }
}
function deleteRegion() {
  if (!draft.value || !selectedRegion.value) return
  const region = selectedRegion.value
  const ids = new Set([region.id])
  for (let level = 0; level < 2; level++) draft.value.regions.forEach((item) => { if (item.parent_id && ids.has(item.parent_id)) ids.add(item.id) })
  if (draft.value.volumes.some((volume) => volume.chapters.some((chapter) => chapter.location_ids.some((id) => ids.has(id)))) || draft.value.links.some((link) => ids.has(link.from_id) || ids.has(link.to_id))) { notice('此区域或下级县仍被章节、道路或水路引用，请先修改关联再删除。', true); return }
  if (draft.value.regions.filter((item) => item.parent_id === region.parent_id && item.kind === region.kind).length <= 1) { notice(region.kind === '州' ? '至少保留一条完整的州 → 府 → 县层级。' : '上级区域至少需要一个下级，请先添加替代区域。', true); return }
  draft.value.regions = draft.value.regions.filter((item) => !ids.has(item.id))
  selected.value = null
}
function addLink() {
  if (!draft.value) return
  if (counties.value.length < 2) { notice('至少需要两个县才能添加连接。', true); return }
  if (draft.value.links.length >= 100) { notice('地图连接最多 100 条。', true); return }
  const from = selectedRegion.value?.kind === '县' ? selectedRegion.value : counties.value[0]!
  const to = counties.value.find((region) => region.id !== from.id)!
  const link = { id: planId('link'), from_id: from.id, to_id: to.id, kind: '道路' as const, description: '' }
  draft.value.links.push(link)
  selected.value = { kind: 'link', id: link.id }
}
function deleteLink() { if (draft.value && selectedLink.value) { draft.value.links = draft.value.links.filter((item) => item.id !== selectedLink.value?.id); selected.value = null } }
function showChapterLocations() { if (selectedChapter.value) tab.value = 'map' }
function downloadJson(document = draft.value) {
  if (!document) return
  const url = URL.createObjectURL(new Blob([JSON.stringify(document, null, 2)], { type: 'application/json;charset=utf-8' }))
  const link = window.document.createElement('a')
  link.href = url; link.download = `${document.title || currentWork.value.title}-规划.json`; link.click(); URL.revokeObjectURL(url)
}
function exportSvg() { if (tab.value === 'route') routeGraph.value?.exportSvg(); else if (tab.value === 'map') worldGraph.value?.exportSvg() }
function leavePreserving() { try { preserveDraft(); emit('notice', '未保存规划已保留在本机浏览器，下次打开将恢复。'); emit('leave', true) } catch (error) { notice(errorText(error), true) } }
function beforeUnload(event: BeforeUnloadEvent) { if (dirty.value || conflict.value) { try { preserveDraft() } catch { /* The unload prompt still protects the open editor. */ } event.preventDefault(); event.returnValue = '' } }
defineExpose({ saveBeforeLeave, preserveDraft, saveExplicit })
onMounted(async () => {
  await load()
  if (!mounted) return
  window.addEventListener('beforeunload', beforeUnload)
  if (props.autoGenerate && !loadError.value) { emit('auto-started'); await generatePlan() }
})
onBeforeUnmount(() => { mounted = false; clearTimeout(pollTimer); window.removeEventListener('beforeunload', beforeUnload); if (dirty.value) { try { preserveDraft() } catch { /* Existing server data remains untouched. */ } } })
</script>

<template>
  <section class="planning-workspace">
    <div class="planning-heading"><div><div class="planning-eyebrow">STORY ATLAS</div><h1>全书规划 <span>{{ currentWork.title }}</span></h1><p>先看清故事的方向，再让人物走进每一章。</p></div><div class="planning-actions"><button class="button secondary" :disabled="!!busy" @click="emit('leave', false)"><BookOpen :size="16" />返回正文</button><button class="button secondary" :disabled="!!busy || loading" @click="saveExplicit"><Save :size="16" />保存规划</button><button class="button primary" :disabled="!!busy || !draft || conflict" @click="confirmPlan"><LoaderCircle v-if="busy === 'confirm'" class="spin" :size="16" /><CheckCheck v-else :size="16" />{{ planConfirmed ? '规划已确认' : '确认规划' }}</button></div></div>
    <div v-if="loading" class="planning-loading"><LoaderCircle class="spin" :size="26" />正在读取全书规划…</div>
    <div v-else-if="loadError" class="planning-alert error"><CircleAlert :size="18" /><span>{{ loadError }}</span><button @click="load">重试</button></div>
    <template v-else>
      <div class="planning-status"><span class="plan-status-tag" :class="{ confirmed: planConfirmed }"><CheckCheck v-if="planConfirmed" :size="14" /><FileText v-else :size="14" />{{ !draft ? '尚未生成规划' : planConfirmed ? '已确认' : dirty ? '有未保存修改' : '待审核' }}</span><span>规划 v{{ baseVersion }}</span><span>全书分卷 · 分批逐章展开</span><span v-if="draft">{{ draft.volumes.length }} 卷 / 已展开 {{ expandedChapterCount }} 章 / {{ counties.length }} 县</span><button v-if="draft" @click="downloadJson()"><Download :size="14" />下载 JSON</button></div>
      <div v-if="message" class="planning-alert" :class="messageError ? 'error' : 'info'"><CircleAlert v-if="messageError" :size="18" /><Check v-else :size="18" /><span>{{ message }}</span><button class="icon-button" aria-label="关闭提示" @click="message = ''"><X :size="15" /></button></div>
      <div v-if="recoveryNotice" class="planning-alert info"><Save :size="17" /><span>{{ recoveryNotice }}</span></div>
      <div v-if="state?.stale || outlineDirty" class="planning-alert warning"><CircleAlert :size="18" /><span>{{ outlineDirty ? '总纲有尚未保存的修改。生成规划前会先保存总纲。' : '总纲已经更新，此规划依据旧总纲。可重新生成，或审改后保存并确认。' }}</span></div>
      <div v-if="conflict" class="planning-alert warning"><CircleAlert :size="18" /><span>{{ conflictReason }}</span><button @click="comparison = 'conflict'">比较版本</button><button @click="leavePreserving">保留本机稿并返回</button></div>
      <div v-if="candidate" class="planning-alert info"><Layers3 :size="18" /><span>待审：{{ candidateDescription }}。当前路线与地图保持不变。</span><button @click="comparison = 'candidate'">预览候选</button></div>
      <div v-if="running || (job && ['failed', 'interrupted', 'cancelled'].includes(job.status))" class="planning-job"><LoaderCircle v-if="running" class="spin" :size="19" /><CircleAlert v-else :size="19" /><div><strong>{{ running ? job?.kind === 'volume_expansion' ? 'AI 正在展开后续卷章节' : 'AI 正在整理创作蓝图' : job?.status === 'cancelled' ? '任务已取消' : '任务未完成' }}</strong><p v-if="job?.kind === 'volume_expansion'">{{ taskDescription(job) }}</p><p>{{ job?.error || job?.message }}<span v-if="pollError"> · {{ pollError }}，正在重连。</span></p></div><button v-if="job?.status === 'failed'" class="button secondary compact" :disabled="diagnosticsLoading" @click="openDiagnostics"><CircleAlert :size="15" />查看原因</button><button v-if="running" class="button secondary compact" :disabled="!!busy" @click="cancelJob"><Square :size="13" />停止生成</button><button v-else class="button secondary compact" :disabled="!!busy" @click="retryJob"><RefreshCw :size="15" />{{ job?.kind === 'volume_expansion' ? '重试本批展开' : '重试全书规划' }}</button></div>

      <div class="planning-tabs"><button :class="{ active: tab === 'outline' }" @click="tab = 'outline'"><FileText :size="17" />总纲与设定</button><button :class="{ active: tab === 'route' }" @click="tab = 'route'"><GitBranch :size="17" />章节路线</button><button :class="{ active: tab === 'map' }" @click="tab = 'map'"><Map :size="17" />世界地图</button><button v-if="draft && tab !== 'outline'" class="svg-download" @click="exportSvg"><Download :size="16" />下载 SVG</button></div>

      <div v-if="tab === 'outline'" class="outline-layout"><div class="outline-main"><section class="planning-card"><div class="planning-card-title"><div><h2>小说总纲</h2><p>写下完整纲要，或从一段故事想法出发。</p></div><span>{{ outline.length.toLocaleString() }} / 30,000</span></div><textarea v-model="outline" aria-label="小说总纲" rows="14" maxlength="30000" placeholder="故事背景、主角、冲突、关键转折和结局……你已有的纲要都可以放在这里。"></textarea><div class="outline-foot"><span>这是本书总纲原文。修改不会覆盖已有章节。</span><button class="button secondary compact" :disabled="!!busy || !outlineDirty" @click="run('save-outline', async () => { await saveOutline(); notice('总纲已保存，旧规划仍保留供参考。') })"><Save :size="15" />保存总纲</button></div></section>
        <template v-if="draft"><section class="planning-card"><h2>故事主线与规则</h2><label>规划标题<input v-model="draft.title" maxlength="180" /></label><label>核心主线<textarea v-model="draft.premise" rows="3"></textarea></label><label>世界规则 <span>每行一条，最多 16 条</span><textarea :value="draft.world_rules.join('\n')" rows="5" @input="setRules"></textarea></label></section><section class="planning-card"><div class="planning-card-title"><h2>主要人物</h2><button class="button secondary compact" :disabled="draft.characters.length >= 12" @click="addCharacter"><Plus :size="15" />添加人物</button></div><div v-for="person in draft.characters" :key="person.id" class="planning-character"><div><input v-model="person.name" aria-label="人物姓名" placeholder="人物姓名" /><button class="icon-button danger-button" aria-label="删除人物" @click="draft.characters = draft.characters.filter(item => item.id !== person.id)"><Trash2 :size="16" /></button></div><label>性格与身份<textarea v-model="person.personality" rows="2"></textarea></label><label>人物目标<textarea v-model="person.goal" rows="2"></textarea></label></div></section></template>
      </div><aside class="planning-generator"><div class="generator-symbol"><Sparkles :size="25" /></div><h2>{{ draft ? '重新推演你的故事' : '把纲要变成创作蓝图' }}</h2><p>一次准备全书分卷方向、第一卷逐章路线，以及可编辑的州府县区域地图。</p><div class="generation-scope"><span><GitBranch :size="17" />全书分卷 + 首卷逐章</span><span><MapPin :size="17" />州 → 府 → 县与连接</span><span><Users :size="17" />人物、主线与世界规则</span></div><label>本次规划要求 <span>选填</span><textarea v-model="generationInstruction" rows="4" placeholder="例如：第一卷安排 12 章，以边城失镖案为主线；主要行动发生在同一州。"></textarea></label><button class="button primary full-width" :disabled="!!busy || running || conflict || !outline.trim()" @click="generatePlan"><LoaderCircle v-if="busy === 'generate'" class="spin" :size="17" /><Sparkles v-else :size="17" />{{ draft ? '重新生成规划候选' : '生成全书规划' }}</button><button v-if="currentWork.source === 'demo' && !draft" class="button secondary full-width" :disabled="!!busy || running" @click="demoPlan"><BookOpen :size="17" />载入固定示例规划</button><p v-if="draft" class="inspector-note">此入口会重新推演整份规划。如果只需补后续卷的章节，请到“章节路线”选择相应卷并展开下一批。</p><small>示例入口不调用 AI。真实生成始终使用你配置的模型。</small><div v-if="draft" class="planning-canon-note"><CheckCheck :size="17" /><span>规划中的未来事件属于计划，确认规划不会把它们当作已发生事实。</span></div><button v-if="planConfirmed" class="button secondary full-width" :disabled="!!busy" @click="emit('write')"><BookOpen :size="17" />进入正文写作</button></aside></div>

      <div v-else-if="!draft" class="empty-planning"><div><Map v-if="tab === 'map'" :size="38" /><GitBranch v-else :size="38" /></div><h2>{{ tab === 'map' ? '故事的疆域，还等待你定义' : '先有故事，再看清每一章的方向' }}</h2><p>填写总纲并生成规划后，两张可编辑的图会出现在这里。</p><button class="button primary" @click="tab = 'outline'"><FileText :size="17" />填写总纲</button></div>
      <div v-else class="planning-graph-layout"><div class="graph-main"><div class="graph-toolbar"><div v-if="tab === 'route'"><button class="button secondary compact" :disabled="draft.volumes.length >= 8" @click="addVolume"><Plus :size="15" />添加分卷</button><button class="button secondary compact" :disabled="(draft.volumes[0]?.chapters.length || 0) >= 60" @click="addChapter"><Plus :size="15" />首卷添加一章</button></div><div v-else><button class="button secondary compact" @click="addRegion('州')"><Plus :size="15" />州</button><button class="button secondary compact" @click="addRegion('府')"><Plus :size="15" />府</button><button class="button secondary compact" @click="addRegion('县')"><Plus :size="15" />县</button><button class="button secondary compact" @click="addLink"><Plus :size="15" />连接</button></div><span>{{ tab === 'map' ? '拖动县节点可调整示意位置' : '选择节点，在右侧编辑内容' }}</span></div><ChapterRouteMap v-if="tab === 'route'" ref="routeGraph" :document="draft" :selected-id="selected?.id" @select="choose" /><WorldRegionMap v-else ref="worldGraph" :document="draft" :selected-id="selected?.id" :highlight-county-ids="selectedChapter?.location_ids || []" @select="choose" @move="moveCounty" /><div class="graph-footnote"><CircleAlert :size="15" />{{ tab === 'map' ? '小说地理示意，不代表实测比例或真实行政边界。州府县的归属与道路、水路以规划数据为准。' : '后续卷可在卷详情中分批展开，每页查看 20 章。调整卷长会顺延后续章号；已展开章节的内容与顺序保留。' }}</div></div>
        <aside class="plan-inspector"><div class="inspector-title"><h2>{{ selectedVolume ? '分卷详情' : selectedChapter ? '章节详情' : selectedRegion ? '地区详情' : selectedLink ? '连接详情' : '选择一个节点' }}</h2><span v-if="selected">可编辑</span></div>
          <template v-if="selectedVolume"><label>卷名<input v-model="selectedVolume.title" /></label><div class="range-label">第 {{ selectedVolume.start_chapter }}–{{ selectedVolume.end_chapter }} 章</div><label v-if="selectedVolume.id !== draft.volumes[0]?.id">该卷章数<input type="number" :min="Math.max(1, selectedVolume.chapters.length)" :max="Math.max(1000, selectedVolume.end_chapter - selectedVolume.start_chapter + 1)" :value="selectedVolume.end_chapter - selectedVolume.start_chapter + 1" @change="setVolumeLength" /></label><label>本卷方向与转折<textarea v-model="selectedVolume.summary" rows="6"></textarea></label>
            <section v-if="selectedVolume.id !== draft.volumes[0]?.id" class="volume-expansion"><h3>逐章展开本卷</h3><p class="expansion-progress">已展开 <strong>{{ selectedVolume.chapters.length }}</strong> / {{ selectedVolume.end_chapter - selectedVolume.start_chapter + 1 }} 章 · 剩余 {{ expansionRemaining }} 章</p><progress :value="selectedVolume.chapters.length" :max="selectedVolume.end_chapter - selectedVolume.start_chapter + 1" aria-label="本卷章节展开进度"></progress><p v-if="!expansionRemaining" class="expansion-complete"><CheckCheck :size="16" />本卷已全部展开，可继续审改章节。</p><p v-else-if="selectedVolume.chapters.length >= 1000" class="inspector-note">本卷已达到 1,000 个已展开章节的上限。</p><template v-else><label>本批章数 <span>每次 1–20 章，默认 12</span><input v-model.number="selectedExpansion.count" type="number" min="1" max="20" :disabled="running || !!busy" /></label><label>本批展开要求 <span>选填 · 最多 3,000 字符</span><textarea v-model="selectedExpansion.instruction" rows="3" :disabled="running || !!busy" placeholder="例如：前半段推动调查，后半段让主角进入府城。只补接下来的章节，不重写前文。"></textarea></label><p v-if="expansionBatch" class="expansion-range">下一批：第 {{ selectedVolume.start_chapter + selectedVolume.chapters.length }}–{{ selectedVolume.start_chapter + selectedVolume.chapters.length + expansionBatch - 1 }} 章（{{ expansionBatch }} 章）</p><p v-else class="inspector-note">请输入 1–20 之间的整数章数。</p><div v-if="!planConfirmed" class="expansion-prerequisite"><CircleAlert :size="16" /><span>请先保存并确认当前规划；过期总纲或版本差异需要先处理。</span><button class="button secondary compact" :disabled="!!busy || conflict" @click="confirmPlan">保存并确认规划</button></div><button class="button primary full-width" :disabled="!!busy || running || !planConfirmed || !expansionBatch || Array.from(selectedExpansion.instruction).length > 3000" @click="generateExpansion()"><LoaderCircle v-if="busy === 'expand-volume'" class="spin" :size="16" /><Sparkles v-else :size="16" />展开下一批章节</button><p class="inspector-note">只补本卷接下来的章节。结果先作为候选，采用后需再次确认规划；已有章、其他卷与地图不会重推。</p></template></section>
            <button v-if="selectedVolume.id !== draft.volumes[0]?.id" class="button secondary danger-button full-width" @click="deleteVolume"><Trash2 :size="15" />删除此卷</button><p v-else class="inspector-note">第一卷完整展开，通过添加或删除章节调整范围，最多 60 章。后续卷可选择卷节点分批展开。</p></template>
          <template v-else-if="selectedChapter"><div class="range-label">第 {{ selectedChapter.number }} 章</div><label>章名<input v-model="selectedChapter.title" /></label><label>本章剧情<textarea v-model="selectedChapter.summary" rows="5"></textarea></label><label>章节目标<textarea v-model="selectedChapter.goal" rows="3"></textarea></label><label>关联县 <span>至少一个</span></label><div class="county-options"><label v-for="county in counties" :key="county.id"><input type="checkbox" :checked="selectedChapter.location_ids.includes(county.id)" @change="toggleLocation(county.id)" /><span>{{ regionTrail(draft.regions, county.id) }}</span></label></div><button class="button secondary full-width" @click="showChapterLocations"><MapPin :size="15" />在地图中查看关联县</button><button class="button secondary danger-button full-width" :disabled="!canDeleteSelectedChapter" @click="deleteChapter"><Trash2 :size="15" />删除本章计划</button><p v-if="selectedChapterVolume?.id !== draft.volumes[0]?.id" class="inspector-note">后续卷只可删除已展开范围的最后一章，以保持连续。删除不改写正文。</p></template>
          <template v-else-if="selectedRegion"><div class="region-kind-tag">{{ selectedRegion.kind }}级区域</div><label>地区名称<input v-model="selectedRegion.name" /></label><label v-if="selectedRegion.kind !== '州'">所属{{ selectedRegion.kind === '县' ? '府' : '州' }}<select v-model="selectedRegion.parent_id"><option v-for="parent in parentChoices" :key="parent.id" :value="parent.id">{{ regionTrail(draft.regions, parent.id) }}</option></select></label><p class="inspector-note">{{ regionTrail(draft.regions, selectedRegion.id) }}</p><label>区域说明<textarea v-model="selectedRegion.description" rows="4"></textarea></label><label>主要地点 <span>每行一处</span><textarea :value="selectedRegion.landmarks.join('\n')" rows="4" @input="setLandmarks"></textarea></label><div v-if="selectedRegion.kind === '县'" class="coordinates"><label>横向位置<input type="number" min="0" max="100" step="0.1" :value="selectedRegion.x" @change="selectedRegion.x = clampPosition(editNumber($event))" /></label><label>纵向位置<input type="number" min="0" max="100" step="0.1" :value="selectedRegion.y" @change="selectedRegion.y = clampPosition(editNumber($event))" /></label></div><small>{{ selectedRegion.kind === '县' ? '0–100 为示意坐标，不是经纬度。' : '区域轮廓随所属县的位置自动描绘。' }}</small><button class="button secondary danger-button full-width" @click="deleteRegion"><Trash2 :size="15" />删除此区域及下级</button></template>
          <template v-else-if="selectedLink"><label>起点县<select v-model="selectedLink.from_id"><option v-for="county in counties" :key="county.id" :value="county.id">{{ regionTrail(draft.regions, county.id) }}</option></select></label><label>终点县<select v-model="selectedLink.to_id"><option v-for="county in counties" :key="county.id" :value="county.id">{{ regionTrail(draft.regions, county.id) }}</option></select></label><label>连接类型<select v-model="selectedLink.kind"><option>相邻</option><option>道路</option><option>水路</option></select></label><label>连接说明<textarea v-model="selectedLink.description" rows="5"></textarea></label><button class="button secondary danger-button full-width" @click="deleteLink"><Trash2 :size="15" />删除连接</button></template>
          <div v-else class="inspector-empty"><MapPin v-if="tab === 'map'" :size="29" /><GitBranch v-else :size="29" /><p>选择图中的节点或连接，查看并修改它的内容。</p></div>
          <details v-if="tab === 'map'" class="region-directory"><summary>区域与连接目录</summary><button v-for="region in draft.regions" :key="region.id" :class="{ selected: selected?.id === region.id }" @click="selected = { kind: 'region', id: region.id }"><span>{{ region.kind }}</span>{{ regionTrail(draft.regions, region.id) }}</button><button v-for="link in draft.links" :key="link.id" :class="{ selected: selected?.id === link.id }" @click="selected = { kind: 'link', id: link.id }"><span>{{ link.kind }}</span>{{ draft.regions.find(item => item.id === link.from_id)?.name }} · {{ draft.regions.find(item => item.id === link.to_id)?.name }}</button></details>
        </aside></div>
      <div v-if="draft && displayErrors.length" class="planning-validation"><CircleAlert :size="17" /><div><strong>以下内容需要补齐后才能保存</strong><ul><li v-for="error in displayErrors" :key="error">{{ error }}</li></ul></div></div>
      <div class="planning-bottom"><span><Save :size="15" />{{ dirty ? '修改已暂存在浏览器，尚未保存到服务' : `当前规划版本 v${baseVersion}` }}</span><button v-if="dirty" @click="leavePreserving">保留本机稿并返回</button><button v-if="planConfirmed" class="button primary" @click="emit('write')"><BookOpen :size="16" />进入正文写作</button></div>
    </template>

    <div v-if="comparison" class="modal-backdrop" @click.self="comparison = null"><section class="modal wide-modal plan-comparison" role="dialog" aria-modal="true" aria-label="规划版本比较"><div class="wide-modal-heading"><div><h2>{{ comparison === 'candidate' ? candidateDescription : '比较本机与服务器规划' }}</h2><p>人物、分卷、章节与地区关系都包含在结构化文档中。已有正文不会被这次选择改写。</p></div><button class="icon-button" aria-label="关闭规划比较" @click="comparison = null"><X :size="21" /></button></div><div v-if="comparison === 'candidate' && !candidateApplicable" class="planning-alert warning"><CircleAlert :size="17" />当前规划或总纲已改变。此候选可查看和下载，不能直接覆盖。</div><div class="plan-compare-grid"><section><h3>{{ comparison === 'candidate' ? '当前编辑规划' : '本机恢复 / 编辑稿' }}</h3><div v-if="comparison === 'conflict'" class="compare-outline"><strong>总纲</strong><p>{{ recovered?.outline ?? outline }}</p></div><PlanPreview :document="comparison === 'conflict' && recovered ? recovered.document : draft" :focus-volume-id="comparison === 'candidate' ? candidate?.volume_id : null" :focus-chapter-number="comparison === 'candidate' ? candidate?.range_start : null" /></section><section><h3>{{ comparison === 'candidate' ? 'AI 新候选' : '服务器当前版本' }}</h3><div v-if="comparison === 'conflict'" class="compare-outline"><strong>总纲</strong><p>{{ currentWork.idea }}</p></div><PlanPreview :document="comparison === 'candidate' ? candidate?.document ?? null : state?.document ?? null" :focus-volume-id="comparison === 'candidate' ? candidate?.volume_id : null" :focus-chapter-number="comparison === 'candidate' ? candidate?.range_start : null" /></section></div><div class="modal-actions"><template v-if="comparison === 'candidate'"><button class="button secondary" @click="downloadJson(candidate?.document)"><Download :size="16" />下载候选 JSON</button><button class="button primary" :disabled="!candidateApplicable || !!busy" @click="applyCandidate"><Check :size="16" />采用此规划</button></template><template v-else><button class="button secondary" @click="chooseConflict(false)">使用服务器版本</button><button class="button primary" @click="chooseConflict(true)">保留本机稿并继续审改</button></template></div></section></div>
    <div v-if="diagnosticsOpen" class="modal-backdrop" @click.self="diagnosticsOpen = false">
      <section class="modal planning-diagnostics" role="dialog" aria-modal="true" aria-labelledby="planning-diagnostics-title">
        <div class="wide-modal-heading"><div><h2 id="planning-diagnostics-title">规划未通过的原因</h2><p>{{ diagnosticsJobMessage }}</p></div><button class="icon-button" aria-label="关闭失败原因" @click="diagnosticsOpen = false"><X :size="21" /></button></div>
        <div v-if="diagnosticsLoading" class="diagnostics-loading"><LoaderCircle class="spin" :size="23" /><span>正在读取这次任务的详细原因…</span></div>
        <div v-else-if="diagnosticsError" class="planning-alert error"><CircleAlert :size="18" /><span>{{ diagnosticsError }}</span></div>
        <template v-else-if="diagnostics">
          <div v-if="!diagnostics.available" class="diagnostics-unavailable"><CircleAlert :size="24" /><p>这次任务没有保存结构校验明细，请参考上方错误。旧版任务未保留的模型返回无法恢复；更新后发生的规划结构校验失败会记录详细原因。</p></div>
          <ul v-else-if="diagnostics.issues.length" class="diagnostics-issues"><li v-for="(issue, index) in diagnostics.issues" :key="`${issue.path}-${issue.code}-${index}`"><CircleAlert :size="17" /><span>{{ issue.message }}</span></li></ul>
          <p v-else class="diagnostics-empty">这次任务没有记录到可显示的校验项，请参考上方任务错误。</p>
        </template>
        <div class="modal-actions"><button v-if="diagnostics?.raw_output !== null && diagnostics?.raw_output !== undefined" class="button secondary" @click="downloadModelOutput"><Download :size="16" />下载模型返回</button><button class="button primary" @click="diagnosticsOpen = false">关闭</button></div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.planning-workspace {
  max-width: 1720px;
  margin: 0 auto;
  padding: clamp(1.25rem, 2.5vw, 2.5rem);
  color: var(--text);
}
.planning-heading { display: flex; justify-content: space-between; align-items: center; gap: 1.5rem; margin-bottom: 1.5rem; }
.planning-heading > div:first-child { min-width: 0; }
.planning-eyebrow { color: var(--accent-ink); font-size: .75rem; font-weight: 600; letter-spacing: .16em; }
.planning-heading h1 { display: flex; align-items: center; flex-wrap: wrap; gap: .875rem; margin: .55rem 0 .625rem; font-size: 1.75rem; line-height: 1.45; letter-spacing: -.025em; }
.planning-heading h1 span { min-width: 0; padding-left: .875rem; border-left: 1px solid var(--line); color: var(--text-secondary); font-size: .875rem; font-weight: 400; letter-spacing: 0; overflow-wrap: anywhere; }
.planning-heading p { color: var(--text-secondary); font-size: 1rem; line-height: 1.8; }
.planning-actions { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: .625rem; flex-shrink: 0; }
.planning-actions .button { min-height: 2.625rem; font-size: .875rem; }
.planning-status { display: flex; align-items: center; flex-wrap: wrap; gap: .625rem 1rem; margin-bottom: 1.125rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.6; }
.planning-status > button { display: inline-flex; align-items: center; gap: .375rem; margin-left: auto; padding: .375rem 0; border: 0; background: transparent; color: var(--accent-ink); font-size: .875rem; }
.plan-status-tag { display: inline-flex; align-items: center; gap: .375rem; padding: .375rem .625rem; border-radius: .5rem; background: var(--soft); color: var(--accent-ink); font-weight: 500; }
.plan-status-tag.confirmed { background: var(--success-bg); color: var(--success-text); }
.planning-workspace button:focus-visible, .region-directory summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.planning-workspace :is(input, textarea, select) { border-color: var(--line); background: var(--surface-soft); color: var(--text); font-size: 1rem; line-height: 1.65; }
.planning-workspace textarea { line-height: 1.9; }
.planning-workspace :is(input, textarea)::placeholder { color: var(--muted); }
.planning-workspace :is(input, textarea, select):focus { border-color: var(--accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 15%, transparent); }
.planning-workspace input[type='checkbox'] { accent-color: var(--accent); }
.planning-workspace label { color: var(--text-secondary); font-size: .875rem; }
.planning-alert { display: flex; align-items: center; flex-wrap: wrap; gap: .625rem; margin-bottom: .875rem; padding: .875rem 1rem; border: 1px solid var(--line); border-radius: .625rem; font-size: .875rem; line-height: 1.8; }
.planning-alert > svg { flex-shrink: 0; }
.planning-alert > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.planning-alert.info { background: var(--info-bg); color: var(--info-text); border-color: color-mix(in srgb, var(--info-text) 18%, var(--line)); }
.planning-alert.warning { background: var(--warning-bg); color: var(--warning-text); border-color: color-mix(in srgb, var(--warning-text) 18%, var(--line)); }
.planning-alert.error { background: var(--error-bg); color: var(--error-text); border-color: color-mix(in srgb, var(--error-text) 18%, var(--line)); }
.planning-alert > button:not(.icon-button) { padding: .25rem 0; border: 0; background: transparent; color: inherit; font-size: .875rem; text-decoration: underline; text-underline-offset: .2em; white-space: nowrap; }
.planning-loading { display: flex; justify-content: center; align-items: center; gap: .875rem; min-height: 25rem; color: var(--text-secondary); font-size: 1rem; }
.planning-tabs { display: flex; align-items: center; gap: 1.5rem; margin-top: 1.5rem; padding: 0 .25rem; border-bottom: 1px solid var(--line); }
.planning-tabs > button { display: flex; align-items: center; justify-content: center; gap: .5rem; min-height: 3.375rem; padding: .875rem .375rem; border: 0; border-bottom: 3px solid transparent; background: transparent; color: var(--text-secondary); font-size: .875rem; }
.planning-tabs > button:hover { color: var(--text); }
.planning-tabs > button.active { border-bottom-color: var(--accent); color: var(--accent-ink); font-weight: 600; }
.planning-tabs > .svg-download { margin-left: auto; color: var(--text-secondary); }
.outline-layout { display: grid; grid-template-columns: minmax(0, 1fr) 20rem; align-items: start; gap: 1.5rem; margin-top: 1.5rem; }
.outline-main { display: grid; min-width: 0; gap: 1.375rem; }
.planning-card, .planning-generator, .plan-inspector { border: 1px solid var(--line); border-radius: .875rem; background: var(--surface); box-shadow: var(--shadow); }
.planning-card { padding: 1.5rem; }
.planning-card h2 { color: var(--text); font-size: 1.125rem; font-weight: 600; line-height: 1.6; }
.planning-card-title { display: flex; justify-content: space-between; align-items: center; gap: 1rem; margin-bottom: 1.125rem; }
.planning-card-title p { margin-top: .375rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.8; }
.planning-card-title > span { flex-shrink: 0; color: var(--muted); font-size: .875rem; font-variant-numeric: tabular-nums; }
.planning-card textarea { min-height: 7rem; }
.planning-card label > input, .planning-card label > textarea { margin-top: .5rem; }
.planning-card label > span { color: var(--muted); font-size: .875rem; font-weight: 400; }
.outline-foot { display: flex; justify-content: space-between; align-items: center; gap: 1rem; margin-top: 1rem; }
.outline-foot > span { color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.planning-generator { position: sticky; top: 1.25rem; padding: 1.5rem; }
.generator-symbol { display: grid; place-items: center; width: 3rem; height: 3rem; margin-bottom: 1.125rem; border-radius: .875rem; background: var(--soft); color: var(--accent-ink); }
.planning-generator h2 { color: var(--text); font-size: 1.1875rem; line-height: 1.65; }
.planning-generator > p { margin-top: .75rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.85; }
.generation-scope { display: grid; gap: .875rem; margin-top: 1.25rem; padding: 1rem; border: 1px solid var(--line); border-radius: .625rem; background: var(--surface-soft); }
.generation-scope > span { display: flex; align-items: center; gap: .5rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.6; }
.generation-scope svg { flex-shrink: 0; color: var(--accent-ink); }
.planning-generator label { margin: 1.25rem 0 1rem; }
.planning-generator label > span { color: var(--muted); font-size: .875rem; }
.planning-generator textarea { margin-top: .625rem; }
.planning-generator > .button { margin-top: .625rem; }
.planning-generator > small { display: block; margin-top: .875rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.planning-canon-note { display: flex; align-items: flex-start; gap: .5rem; margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid var(--line); color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.planning-canon-note svg { flex-shrink: 0; margin-top: .2rem; color: var(--accent-ink); }
.planning-character { margin-top: 1rem; padding: 1.125rem; border: 1px solid var(--line); border-radius: .625rem; background: var(--surface-soft); }
.planning-character > div { display: flex; align-items: center; gap: .75rem; }
.planning-character > div input { min-width: 0; background: var(--surface); font-weight: 600; }
.planning-character label { margin-top: .875rem; }
.planning-character textarea { min-height: 5rem; background: var(--surface); }
.danger-button { color: var(--error-text) !important; }
.danger-button:hover { background: var(--error-bg) !important; border-color: color-mix(in srgb, var(--error-text) 25%, var(--line)) !important; }
.planning-job { display: flex; align-items: center; flex-wrap: wrap; gap: .875rem; margin-bottom: 1.125rem; padding: 1.125rem; border: 1px solid var(--line); border-left: 3px solid var(--accent); border-radius: .625rem; background: var(--surface); color: var(--accent-ink); }
.planning-job > div { flex: 1; min-width: 14rem; }
.planning-job strong { color: var(--text); font-size: 1rem; font-weight: 600; }
.planning-job p { margin-top: .375rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.8; overflow-wrap: anywhere; }
.planning-job svg { flex-shrink: 0; }
.empty-planning { padding: 4.5rem 1.5rem; border: 1px solid var(--line); border-top: 0; border-radius: 0 0 .875rem .875rem; background: var(--surface); text-align: center; }
.empty-planning > div { display: grid; place-items: center; width: 5rem; height: 5rem; margin: auto; border-radius: 1.5rem; background: var(--soft); color: var(--accent-ink); }
.empty-planning h2 { margin-top: 1.5rem; color: var(--text); font-size: 1.375rem; font-weight: 500; line-height: 1.6; }
.empty-planning p { margin: 1rem auto 1.5rem; max-width: 34rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.9; }
.planning-graph-layout { display: grid; grid-template-columns: minmax(0, 1fr) 19rem; align-items: start; gap: 1.25rem; margin-top: 1.375rem; }
.graph-main { min-width: 0; overflow: hidden; border: 1px solid var(--line); border-radius: .875rem; background: var(--surface); box-shadow: var(--shadow); }
.graph-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: .875rem; padding: .875rem 1rem; border-bottom: 1px solid var(--line); background: var(--surface-soft); }
.graph-toolbar > div { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; }
.graph-toolbar .button { min-height: 2.5rem; font-size: .875rem; }
.graph-toolbar > span { margin-left: auto; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.graph-footnote { display: flex; align-items: flex-start; gap: .5rem; padding: .875rem 1rem; border-top: 1px solid var(--line); color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.graph-footnote svg { flex-shrink: 0; margin-top: .2rem; color: var(--muted); }
.plan-inspector { position: sticky; top: 1.25rem; max-height: min(54rem, calc(100vh - 2.5rem)); overflow: auto; padding: 1.25rem; scrollbar-gutter: stable; }
.inspector-title { display: flex; justify-content: space-between; align-items: center; gap: .5rem; padding-bottom: 1rem; border-bottom: 1px solid var(--line); }
.inspector-title h2 { color: var(--text); font-size: 1rem; font-weight: 600; }
.inspector-title > span { color: var(--muted); font-size: .875rem; }
.plan-inspector label { margin-top: 1.125rem; font-size: .875rem; }
.plan-inspector label > input, .plan-inspector label > textarea, .plan-inspector label > select { margin-top: .5rem; font-size: 1rem; }
.plan-inspector label > span { color: var(--muted); font-size: .875rem; }
.range-label, .region-kind-tag { display: inline-block; margin-top: 1rem; padding: .3rem .625rem; border-radius: .375rem; background: var(--soft); color: var(--accent-ink); font-size: .875rem; line-height: 1.6; font-variant-numeric: tabular-nums; }
.plan-inspector .button.full-width { margin-top: 1.125rem; font-size: .875rem; }
.inspector-note { margin-top: 1rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; overflow-wrap: anywhere; }
.volume-expansion { margin-top: 1.375rem; padding-top: 1.25rem; border-top: 1px solid var(--line); }
.volume-expansion h3 { color: var(--text); font-size: 1rem; font-weight: 600; }
.volume-expansion .expansion-progress { margin-top: .625rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.expansion-progress strong { color: var(--accent-ink); font-size: 1rem; font-weight: 600; }
.volume-expansion progress { width: 100%; height: .5rem; display: block; margin-top: .75rem; border: 0; border-radius: 1rem; overflow: hidden; accent-color: var(--accent); background: var(--surface-soft); }
.volume-expansion progress::-webkit-progress-bar { background: var(--surface-soft); border-radius: 1rem; }
.volume-expansion progress::-webkit-progress-value { background: var(--accent); border-radius: 1rem; }
.volume-expansion progress::-moz-progress-bar { background: var(--accent); border-radius: 1rem; }
.expansion-complete { display: flex; align-items: flex-start; gap: .5rem; margin-top: 1rem; color: var(--success-text); background: var(--success-bg); border-radius: .5rem; padding: .75rem; font-size: .875rem; line-height: 1.8; }
.expansion-complete svg { flex-shrink: 0; margin-top: .25rem; }
.expansion-range { margin-top: .875rem; color: var(--accent-ink); background: var(--soft); padding: .625rem .75rem; border-radius: .5rem; font-size: .875rem; line-height: 1.8; }
.expansion-prerequisite { display: flex; align-items: flex-start; flex-wrap: wrap; gap: .5rem; margin-top: 1rem; padding: .75rem; border-radius: .5rem; background: var(--warning-bg); color: var(--warning-text); font-size: .875rem; line-height: 1.8; }
.expansion-prerequisite > svg { margin-top: .25rem; flex-shrink: 0; }
.expansion-prerequisite > span { flex: 1; min-width: 8rem; }
.expansion-prerequisite button { width: 100%; }
.plan-inspector > small { display: block; margin-top: .625rem; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.county-options { max-height: 15rem; overflow: auto; padding: .625rem .75rem; border: 1px solid var(--line); border-radius: .5rem; background: var(--surface-soft); }
.county-options label { display: flex; align-items: flex-start; gap: .625rem; margin: .5rem 0; font-size: .875rem; line-height: 1.8; }
.county-options label > input { width: 1rem; height: 1rem; flex-shrink: 0; margin-top: .3rem; }
.county-options label > span { color: var(--text-secondary); font-size: .875rem; }
.coordinates { display: flex; gap: .75rem; }
.coordinates label { min-width: 0; flex: 1; }
.inspector-empty { padding: 2.5rem .5rem; color: var(--accent-ink); text-align: center; }
.inspector-empty p { margin-top: 1rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.85; }
.region-directory { margin-top: 1.5rem; padding-top: 1rem; border-top: 1px solid var(--line); }
.region-directory summary { color: var(--text); font-size: .875rem; font-weight: 500; line-height: 1.8; cursor: pointer; }
.region-directory > button { display: flex; align-items: flex-start; gap: .5rem; width: 100%; margin-top: .375rem; padding: .5rem .375rem; border: 1px solid transparent; border-radius: .375rem; background: transparent; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; text-align: left; overflow-wrap: anywhere; }
.region-directory > button > span { flex-shrink: 0; padding: .0625rem .375rem; border-radius: .25rem; background: var(--surface-soft); color: var(--text-secondary); font-size: .875rem; white-space: nowrap; }
.region-directory > button:hover { background: var(--surface-hover); color: var(--text); }
.region-directory > button.selected { border-color: color-mix(in srgb, var(--accent) 25%, var(--line)); background: var(--soft); color: var(--accent-ink); }
.region-directory > button.selected > span { background: var(--surface); color: var(--accent-ink); }
.planning-validation { display: flex; gap: .625rem; margin-top: 1.125rem; padding: 1rem 1.125rem; border: 1px solid color-mix(in srgb, var(--warning-text) 20%, var(--line)); border-radius: .625rem; background: var(--warning-bg); color: var(--warning-text); font-size: 1rem; line-height: 1.85; }
.planning-validation > svg { flex-shrink: 0; margin-top: .3rem; }
.planning-validation strong { font-weight: 600; }
.planning-validation ul { margin: .5rem 0 0; padding-left: 1.25rem; }
.planning-validation li + li { margin-top: .3rem; }
.planning-bottom { display: flex; align-items: center; flex-wrap: wrap; gap: 1rem; margin-top: 1.5rem; padding: .5rem 0; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.planning-bottom > span { display: inline-flex; align-items: center; gap: .5rem; }
.planning-bottom > button:not(.button) { padding: .3rem 0; border: 0; background: transparent; color: var(--accent-ink); font-size: .875rem; text-decoration: underline; text-underline-offset: .2em; }
.planning-bottom > .button { margin-left: auto; }
.plan-comparison { width: 1120px; }
.planning-diagnostics { width: 720px; }
.plan-comparison, .planning-diagnostics { border-color: var(--line); background: var(--surface); color: var(--text); box-shadow: var(--shadow); }
.planning-workspace .wide-modal-heading h2 { color: var(--text); }
.planning-workspace .wide-modal-heading p { color: var(--text-secondary); font-size: 1rem; line-height: 1.8; overflow-wrap: anywhere; }
.planning-workspace .wide-modal-heading .icon-button { color: var(--text-secondary); }
.planning-workspace .wide-modal-heading .icon-button:hover { background: var(--surface-hover); color: var(--text); }
.plan-compare-grid { display: grid; grid-template-columns: 1fr 1fr; align-items: start; gap: 1rem; }
.plan-compare-grid > section { min-width: 0; overflow: hidden; border: 1px solid var(--line); border-radius: .625rem; background: var(--surface); }
.plan-compare-grid h3 { margin: 0; padding: 1rem; border-bottom: 1px solid var(--line); background: var(--surface-soft); color: var(--text); font-size: 1rem; font-weight: 600; }
.compare-outline { padding: 1rem; border-bottom: 1px solid var(--line); color: var(--text-secondary); font-size: .875rem; }
.compare-outline strong { color: var(--text); font-weight: 600; }
.compare-outline p { max-height: 12rem; overflow: auto; margin-top: .625rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; }
.diagnostics-loading { display: flex; align-items: center; justify-content: center; gap: .75rem; min-height: 10rem; color: var(--text-secondary); font-size: 1rem; }
.diagnostics-unavailable { display: flex; align-items: flex-start; gap: .875rem; padding: 1.25rem; border: 1px solid color-mix(in srgb, var(--warning-text) 20%, var(--line)); border-radius: .625rem; background: var(--warning-bg); color: var(--warning-text); }
.diagnostics-unavailable > svg { flex-shrink: 0; margin-top: .25rem; }
.diagnostics-unavailable p { font-size: 1rem; line-height: 1.85; }
.diagnostics-issues { display: grid; gap: .75rem; max-height: 55vh; overflow: auto; margin: 0; padding: 0; list-style: none; }
.diagnostics-issues li { display: flex; align-items: flex-start; gap: .625rem; padding: 1rem; border: 1px solid var(--line); border-radius: .625rem; background: var(--surface-soft); color: var(--text); font-size: 1rem; line-height: 1.85; overflow-wrap: anywhere; }
.diagnostics-issues li > svg { flex-shrink: 0; margin-top: .35rem; color: var(--error-text); }
.diagnostics-empty { padding: 1rem 0; color: var(--text-secondary); font-size: 1rem; line-height: 1.85; }

@media (min-width: 1600px) {
  .outline-layout { grid-template-columns: minmax(0, 1fr) 22rem; gap: 1.75rem; }
  .planning-graph-layout { grid-template-columns: minmax(0, 1fr) 21rem; gap: 1.5rem; }
  .planning-card { padding: 1.75rem; }
}
@media (max-width: 1250px) {
  .planning-heading { align-items: flex-start; }
  .planning-actions { max-width: 22rem; }
  .outline-layout { grid-template-columns: minmax(0, 1fr) 18rem; gap: 1.125rem; }
  .planning-graph-layout { grid-template-columns: minmax(0, 1fr) 17rem; gap: 1rem; }
  .planning-card, .planning-generator, .plan-inspector { padding: 1.25rem; }
  .planning-heading h1 { font-size: 1.5rem; }
}
@media (max-width: 1050px) {
  .planning-heading { flex-direction: column; gap: 1rem; }
  .planning-actions { max-width: none; justify-content: flex-start; }
  .outline-layout, .planning-graph-layout { grid-template-columns: minmax(0, 1fr); }
  .planning-generator, .plan-inspector { position: static; max-height: none; }
  .generation-scope { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .planning-generator > .button { width: auto; margin-right: .625rem; }
  .planning-generator label textarea { max-height: 9rem; }
}
@media (max-width: 700px) {
  .planning-workspace { padding: 1.25rem 1rem; }
  .planning-heading h1 { font-size: 1.5rem; }
  .planning-heading h1 span { padding-left: .625rem; }
  .planning-actions { width: 100%; gap: .5rem; }
  .planning-actions .button { flex: 1; min-width: 7rem; padding: .625rem .75rem; }
  .planning-status { gap: .625rem .875rem; }
  .planning-status > button { margin-left: 0; }
  .planning-tabs { flex-wrap: wrap; gap: 0 1.125rem; }
  .planning-tabs > button { padding: .75rem 0; }
  .planning-tabs > .svg-download { margin-left: 0; min-height: 2.75rem; }
  .planning-card-title { align-items: flex-start; flex-wrap: wrap; }
  .planning-card-title > span { margin-left: auto; }
  .planning-card, .planning-generator { padding: 1.125rem; }
  .outline-foot { flex-direction: column; align-items: flex-start; }
  .generation-scope { grid-template-columns: minmax(0, 1fr); }
  .planning-generator > .button { width: 100%; margin-right: 0; }
  .planning-alert { align-items: flex-start; }
  .planning-alert > svg { margin-top: .2rem; }
  .planning-alert > span { flex-basis: calc(100% - 2rem); }
  .planning-alert > button:not(.icon-button) { margin-left: 1.75rem; }
  .planning-job { align-items: flex-start; padding: 1rem; }
  .planning-job > div { min-width: 0; flex-basis: calc(100% - 2.5rem); }
  .planning-job > .button { margin-left: 2rem; }
  .graph-toolbar { padding: .875rem; }
  .graph-toolbar > div { gap: .5rem; }
  .graph-toolbar .button { padding: .5rem .625rem; }
  .graph-toolbar > span { margin-left: 0; }
  .empty-planning { padding: 3rem 1.25rem; }
  .empty-planning h2 { font-size: 1.25rem; }
  .plan-compare-grid { grid-template-columns: minmax(0, 1fr); }
  .planning-bottom { gap: .75rem; }
  .planning-bottom > .button { width: 100%; margin: 0; }
  .diagnostics-loading { align-items: flex-start; text-align: left; padding: 1.5rem 0; min-height: 8rem; }
}
</style>
