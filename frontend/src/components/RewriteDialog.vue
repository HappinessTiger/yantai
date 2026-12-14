<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, CircleAlert, Copy, FileText, LoaderCircle, RefreshCw, RotateCcw, Sparkles, Square, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Chapter } from '../api'
import type { ChapterRewriteState, RewriteJob, RewriteSelection } from '../rewriting'

const props = defineProps<{
  chapter: Chapter
  selection: RewriteSelection | null
  configured: boolean
  canApply: boolean
  initialInstruction?: string
  applyReplacement: (job: RewriteJob, replacement: string) => Promise<void>
}>()
const emit = defineEmits<{ close: []; 'request-settings': []; notice: [message: string] }>()
interface LocalRewrite { schema: 1; jobId: string; baseVersion: number; text: string; savedAt: string }
interface InstructionScope { chapterId: string; baseVersion: number; start: number; end: number; selectedText: string }
interface LocalInstruction extends InstructionScope { schema: 1; instruction: string }
const presets = [
  { title: '精简描写', instruction: '精简重复和冗长的描写，保留关键细节、原有事实与情节推进。' },
  { title: '对白更自然', instruction: '让对白更自然，贴合人物身份与当下情绪，保留原有信息与人物关系。' },
  { title: '增强动作', instruction: '让动作更清楚、连贯、有画面感，保持既有事件、结果与人物能力不变。' },
  { title: '保持情节润色', instruction: '保持情节、人物设定和叙述视角，润色选中的文字，让表达更自然流畅。' },
]
const panel = ref<HTMLElement | null>(null)
const loading = ref(true)
const loadError = ref('')
const job = ref<RewriteJob | null>(null)
const replacement = ref('')
const instruction = ref(presets[3]!.instruction)
const busy = ref('')
const message = ref('')
const messageIsError = ref(false)
const storageError = ref('')
const recoveryMessage = ref('')
const pollError = ref('')
const appliedHere = ref(false)
let alive = true
let loadSequence = 0
let pollEpoch = 0
let pollTimer: ReturnType<typeof setTimeout> | undefined
let editorJobId = ''
let previousFocus: HTMLElement | null = null
const activeChapterId = ref(props.chapter.id)
let instructionScope = currentInstructionScope()
const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const complete = computed(() => job.value?.status === 'completed')
const edited = computed(() => !!job.value && complete.value && replacement.value !== job.value.text)
const replacementLength = computed(() => charCount(replacement.value))
const selectedLength = computed(() => props.selection ? props.selection.end - props.selection.start : 0)
const selectionProblem = computed(() => {
  const selected = props.selection
  if (!selected) return '请先在正文中选中 1 至 6,000 个字符，再打开局部改写。已有任务和候选仍可在这里查看。'
  if (selected.chapterId !== props.chapter.id || selected.content !== props.chapter.content) return '本次选区对应的正文已变化，请关闭弹窗并重新选择要修改的文字。'
  const points = Array.from(selected.content)
  if (!Number.isInteger(selected.start) || !Number.isInteger(selected.end) || selected.start < 0 || selected.end > points.length
    || selected.end <= selected.start || selected.end - selected.start > 6000 || !selected.text.trim()
    || points.slice(selected.start, selected.end).join('') !== selected.text) return '本次选区无效。请重新选择 1 至 6,000 个非空白字符。'
  return ''
})
const jobMatchesSelection = computed(() => {
  const selected = props.selection
  const current = job.value
  return !!selected && !!current && current.chapter_id === selected.chapterId && current.start === selected.start
    && current.end === selected.end && current.selected_text === selected.text && current.base_draft_version === props.chapter.draft_version
})
const showsPrevious = computed(() => !!props.selection && !!job.value && !jobMatchesSelection.value)
const replacementProblem = computed(() => {
  if (!replacement.value.trim()) return '候选不能是空白文字。'
  if (replacementLength.value > 12000) return '改写候选最多 12,000 个字符，请精简后再采用。'
  const current = job.value
  if (current && charCount(props.chapter.content) - (current.end - current.start) + replacementLength.value > 200000) return '采用后整章将超过 200,000 个字符，请精简候选后再采用。'
  return ''
})
const applicationProblem = computed(() => {
  const current = job.value
  if (!current) return ''
  if (current.applied) return '这份候选已采用，正文已更新。再次改写请重新选择正文。'
  if (current.status !== 'completed') return '只有完整生成的候选可以采用；取消、中断或失败的输出不会替换正文。'
  if (!props.canApply || !current.can_apply || current.chapter_id !== props.chapter.id || current.base_draft_version !== props.chapter.draft_version) return '正文或候选依据已变化，不能直接采用。可以复制候选作为参考，或关闭后重新选择正文。'
  if (Array.from(props.chapter.content).slice(current.start, current.end).join('') !== current.selected_text) return '原选区内容已变化，不能直接替换。请复制候选作为参考，或重新选择正文。'
  return replacementProblem.value
})
const canGenerate = computed(() => !loading.value && !loadError.value && !running.value && !busy.value && !selectionProblem.value && !!instruction.value.trim() && charCount(instruction.value) <= 3000)
const canAdopt = computed(() => complete.value && !!job.value && !applicationProblem.value && !busy.value)
const jobLabel = computed(() => {
  if (!job.value) return ''
  if (job.value.applied) return '已采用'
  const labels: Record<RewriteJob['status'], string> = { queued: '等待生成', running: '正在改写', completed: '待审候选', failed: '生成失败', cancelled: '已取消', interrupted: '生成中断' }
  return labels[job.value.status]
})

function charCount(value: string): number { return Array.from(value).length }
function errorText(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function notice(text: string, error = false) { message.value = text; messageIsError.value = error }
function keyFor(jobId: string): string { return `yantai:rewrite:${jobId}` }
function currentInstructionScope(): InstructionScope | null {
  const selected = props.selection
  return selected && selected.chapterId === props.chapter.id ? { chapterId: selected.chapterId, baseVersion: props.chapter.draft_version, start: selected.start, end: selected.end, selectedText: selected.text } : null
}
function instructionKey(scope: InstructionScope): string { return `yantai:rewrite-request:${scope.chapterId}:${scope.baseVersion}:${scope.start}:${scope.end}` }
function preserveInstruction(): boolean {
  if (!instructionScope) return true
  try {
    const record: LocalInstruction = { schema: 1, ...instructionScope, instruction: instruction.value }
    localStorage.setItem(instructionKey(instructionScope), JSON.stringify(record))
    return true
  } catch { storageError.value = '浏览器无法暂存改写要求。关闭或前往模型设置前，请先复制输入的要求。'; return false }
}
function restoreInstruction() {
  if (!instructionScope) return
  try {
    const raw = localStorage.getItem(instructionKey(instructionScope))
    if (!raw) return
    const saved = JSON.parse(raw) as Partial<LocalInstruction>
    if (saved.schema === 1 && saved.chapterId === instructionScope.chapterId && saved.baseVersion === instructionScope.baseVersion
      && saved.start === instructionScope.start && saved.end === instructionScope.end && saved.selectedText === instructionScope.selectedText
      && typeof saved.instruction === 'string') instruction.value = saved.instruction
  } catch { storageError.value = '无法读取本次选区暂存的改写要求，原记录仍保留。' }
}
watch(instruction, () => { if (alive) preserveInstruction() })
watch(() => JSON.stringify([props.chapter.id, props.selection, props.initialInstruction]), () => {
  preserveInstruction()
  instructionScope = currentInstructionScope()
  instruction.value = props.initialInstruction || presets[3]!.instruction
  if (!props.initialInstruction) restoreInstruction()
})
function preserveEdit(): boolean {
  const current = job.value
  if (!current || current.status !== 'completed' || editorJobId !== current.id || current.applied) return true
  try {
    if (!edited.value && !localStorage.getItem(keyFor(current.id))) return true
    const cached: LocalRewrite = { schema: 1, jobId: current.id, baseVersion: current.base_draft_version, text: replacement.value, savedAt: new Date().toISOString() }
    localStorage.setItem(keyFor(current.id), JSON.stringify(cached))
    storageError.value = ''
    return true
  } catch { storageError.value = '浏览器无法暂存本次候选编辑。请保持弹窗打开，采用或复制内容后再关闭。'; return false }
}
function restoreEdit(current: RewriteJob): string | null {
  if (current.applied) return null
  try {
    const raw = localStorage.getItem(keyFor(current.id))
    if (!raw) return null
    const value = JSON.parse(raw) as Partial<LocalRewrite>
    if (value.schema === 1 && value.jobId === current.id && value.baseVersion === current.base_draft_version && typeof value.text === 'string') return value.text
    storageError.value = '本机保存的候选编辑无法读取，原记录已保留。'
  } catch { storageError.value = '本机保存的候选编辑无法读取，原记录已保留。' }
  return null
}
watch(replacement, () => { if (alive) preserveEdit() })
function acceptJob(incoming: RewriteJob | null) {
  if (!incoming) {
    preserveEdit()
    job.value = null
    replacement.value = ''
    editorJobId = ''
    return
  }
  if (incoming.chapter_id !== activeChapterId.value) return
  const previous = job.value
  if (previous?.id === incoming.id && !['queued', 'running'].includes(previous.status) && ['queued', 'running'].includes(incoming.status)) return
  if (previous?.id === incoming.id && previous.applied && !incoming.applied) incoming = { ...incoming, applied: true, can_apply: false }
  if (previous && previous.id !== incoming.id && !preserveEdit()) {
    notice('发现另一项改写任务。当前候选编辑暂存失败，请先复制或采用，避免丢失。', true)
    return
  }
  job.value = incoming
  if (incoming.status === 'completed') {
    if (editorJobId !== incoming.id) {
      editorJobId = incoming.id
      appliedHere.value = false
      const cached = restoreEdit(incoming)
      replacement.value = cached ?? incoming.text
      recoveryMessage.value = cached !== null && cached !== incoming.text ? '已恢复这份候选的本机修改，尚未写入正文。' : ''
    }
  } else {
    editorJobId = ''
    replacement.value = incoming.text
    recoveryMessage.value = ''
  }
}
function stopPolling() { pollEpoch++; if (pollTimer) clearTimeout(pollTimer); pollTimer = undefined }
function startPolling(jobId: string) {
  stopPolling()
  pollError.value = ''
  const epoch = pollEpoch
  pollTimer = setTimeout(() => { void pollOnce(jobId, epoch) }, 1000)
}
async function pollOnce(jobId: string, epoch: number) {
  try {
    const result = await api<RewriteJob>(`/rewrites/${jobId}`)
    if (!alive || epoch !== pollEpoch || result.chapter_id !== activeChapterId.value) return
    acceptJob(result)
    if (['queued', 'running'].includes(result.status)) pollTimer = setTimeout(() => { void pollOnce(jobId, epoch) }, 1000)
    else {
      stopPolling()
      if (result.status === 'completed') notice('候选已生成。可以继续修改右侧文字，确认后才会替换原选区。')
      else if (result.status === 'failed' || result.status === 'interrupted') notice(result.error || result.message || '改写未完成，正文保持不变。', true)
    }
  } catch (error) {
    if (!alive || epoch !== pollEpoch) return
    stopPolling()
    pollError.value = `${errorText(error)} 任务查询已暂停，可以手动继续查询。`
  }
}
async function loadLatest() {
  const sequence = ++loadSequence
  const chapterId = activeChapterId.value
  loading.value = true
  loadError.value = ''
  try {
    const result = await api<ChapterRewriteState>(`/chapters/${chapterId}/rewrite`)
    if (!alive || sequence !== loadSequence || chapterId !== activeChapterId.value) return
    acceptJob(result.job)
    if (result.job && ['queued', 'running'].includes(result.job.status)) startPolling(result.job.id)
  } catch (error) { if (alive && sequence === loadSequence) loadError.value = errorText(error) }
  finally { if (alive && sequence === loadSequence) loading.value = false }
}
async function generate() {
  if (!canGenerate.value) return
  if (!props.configured) {
    if (!preserveInstruction() && !window.confirm('改写要求未能暂存。前往模型设置会关闭当前弹窗，建议先取消并复制要求。仍要继续吗？')) return
    if (!preserveEdit() && !window.confirm('候选编辑未能暂存。前往模型设置可能丢失本次修改，建议先取消并复制候选。仍要继续吗？')) return
    emit('request-settings')
    return
  }
  const selected = props.selection
  if (!selected || !preserveEdit()) return
  if (edited.value && !window.confirm('生成新候选会替换当前对照窗口，这份手动修改不会自动写入正文。若要保留，请先取消并复制或采用。仍要生成新候选吗？')) return
  const chapterId = props.chapter.id
  const expectedVersion = props.chapter.draft_version
  preserveInstruction()
  busy.value = 'generate'
  ++loadSequence
  message.value = ''
  try {
    const result = await api<RewriteJob>('/rewrites', json('POST', { chapter_id: chapterId, expected_version: expectedVersion, start: selected.start, end: selected.end, selected_text: selected.text, instruction: instruction.value.trim() }))
    if (!alive || chapterId !== activeChapterId.value) return
    acceptJob(result)
    if (['queued', 'running'].includes(result.status)) startPolling(result.id)
    notice('已开始改写。原文保持不变，完成后请审阅候选。')
  } catch (error) {
    if (!alive || chapterId !== activeChapterId.value) return
    notice(errorText(error), true)
    if (error instanceof ApiError && error.status === 409) await loadLatest()
  } finally { if (alive) busy.value = '' }
}
async function cancel() {
  const current = job.value
  if (!current || !running.value || busy.value) return
  busy.value = 'cancel'
  try {
    const result = await api<RewriteJob>(`/rewrites/${current.id}/cancel`, json('POST'))
    if (!alive || result.chapter_id !== activeChapterId.value) return
    stopPolling()
    acceptJob(result)
    if (['queued', 'running'].includes(result.status)) startPolling(result.id)
    else if (result.status === 'completed') notice('任务已先于取消完成，完整结果保留为待审候选。')
    else notice('改写已取消，原文保持不变。已返回的片段不能直接采用。')
  } catch (error) { if (alive) notice(errorText(error), true) }
  finally { if (alive) busy.value = '' }
}
async function adopt() {
  const current = job.value
  if (!current || !canAdopt.value) return
  const snapshot = replacement.value
  preserveEdit()
  busy.value = 'apply'
  try {
    await props.applyReplacement({ ...current }, snapshot)
    if (!alive || job.value?.id !== current.id) return
    appliedHere.value = true
    job.value = { ...current, applied: true, can_apply: false }
    try { localStorage.removeItem(keyFor(current.id)); storageError.value = '' } catch { storageError.value = '正文已更新，但本机的旧候选恢复稿未能清除。' }
    recoveryMessage.value = ''
    notice('已替换原选区，章节其余内容保持不变。请继续审阅正文。')
    emit('notice', '局部改写已采用')
  } catch (error) {
    if (!alive) return
    notice(errorText(error), true)
    preserveEdit()
    try {
      const refreshed = await api<RewriteJob>(`/rewrites/${current.id}`)
      if (alive && job.value?.id === current.id) acceptJob(refreshed)
    } catch { /* The visible apply error and cached draft remain authoritative. */ }
  } finally { if (alive) busy.value = '' }
}
async function copyCandidate() {
  const text = complete.value ? replacement.value : job.value?.text ?? ''
  if (!text || busy.value) return
  try { await navigator.clipboard.writeText(text); notice(complete.value ? '候选已复制，可自行粘贴到需要的位置。' : '已复制返回片段。它不是完整候选，请自行核对。') }
  catch { notice('无法访问剪贴板。请在候选区域中选择文字，使用浏览器的复制功能。', true) }
}
function restoreModelText() {
  if (!job.value || !complete.value || busy.value || !edited.value) return
  if (!window.confirm('放弃对这份候选的手动修改，恢复模型生成的原稿吗？正文不会改变。')) return
  replacement.value = job.value.text
  recoveryMessage.value = ''
  preserveEdit()
}
function close() {
  if (busy.value === 'apply') { notice('正在采用候选，请完成后再关闭。'); return }
  const instructionSaved = preserveInstruction()
  const candidateSaved = preserveEdit()
  if ((!instructionSaved || (!candidateSaved && edited.value)) && !window.confirm('改写要求或候选编辑暂存失败，关闭后可能丢失。建议取消后先复制文字。仍要放弃本次编辑并关闭吗？')) return
  emit('close')
}
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close(); return }
  if (event.key !== 'Tab' || !panel.value) return
  const elements = Array.from(panel.value.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), summary, [tabindex="0"]'))
  const first = elements[0]
  const last = elements[elements.length - 1]
  if (!first || !last) { event.preventDefault(); panel.value.focus(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || !panel.value.contains(document.activeElement))) { event.preventDefault(); first.focus() }
}
function beforeUnload(event: BeforeUnloadEvent) { if (!preserveInstruction() || (edited.value && !preserveEdit())) { event.preventDefault(); event.returnValue = '' } }
watch(() => props.chapter.id, (chapterId) => {
  preserveEdit()
  stopPolling()
  ++loadSequence
  activeChapterId.value = chapterId
  job.value = null
  appliedHere.value = false
  replacement.value = ''
  editorJobId = ''
  recoveryMessage.value = ''
  message.value = ''
  void loadLatest()
})
onMounted(async () => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  if (props.initialInstruction) instruction.value = props.initialInstruction
  else restoreInstruction()
  window.addEventListener('keydown', onKeys, true)
  window.addEventListener('beforeunload', beforeUnload)
  void loadLatest()
  await nextTick()
  panel.value?.focus()
})
onBeforeUnmount(() => {
  preserveInstruction()
  preserveEdit()
  alive = false
  ++loadSequence
  stopPolling()
  window.removeEventListener('keydown', onKeys, true)
  window.removeEventListener('beforeunload', beforeUnload)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="rewrite-backdrop" @click.self="close">
    <section ref="panel" class="rewrite-dialog" role="dialog" aria-modal="true" aria-labelledby="rewrite-title" tabindex="-1">
      <header class="rewrite-header"><span class="rewrite-symbol"><Sparkles :size="24" /></span><div><span class="eyebrow">第 {{ chapter.number }} 章 · {{ chapter.title || '未命名章节' }}</span><h2 id="rewrite-title">把这一段再写好一点</h2><p>先生成候选，你审改并采用后才替换原选区。</p></div><button class="icon-button" aria-label="关闭局部改写" :disabled="busy === 'apply'" @click="close"><X :size="22" /></button></header>
      <div class="rewrite-body">
        <div v-if="message" class="feedback" :class="messageIsError ? 'error' : 'info'" role="status"><CircleAlert v-if="messageIsError" :size="18" /><Check v-else :size="18" /><span>{{ message }}</span><button class="icon-button" aria-label="关闭提示" @click="message = ''"><X :size="16" /></button></div>
        <div v-if="storageError" class="feedback error" role="alert"><CircleAlert :size="18" /><span>{{ storageError }}</span></div>
        <section class="request-panel">
          <div class="section-heading"><div><span class="section-kicker">本次选区</span><h3>{{ selection ? '你想怎样调整这段文字？' : '从一段文字开始' }}</h3></div><span v-if="selection" class="count-label">{{ selectedLength }} 字符</span></div>
          <div v-if="selectionProblem" class="selection-notice"><CircleAlert :size="17" /><p>{{ selectionProblem }}</p></div>
          <details v-if="selection" class="selection-original"><summary><FileText :size="15" />查看本次选中的原文</summary><pre>{{ selection.text }}</pre></details>
          <template v-if="selection"><div class="preset-buttons" aria-label="改写要求预设"><button v-for="preset in presets" :key="preset.title" :class="{ selected: instruction === preset.instruction }" :aria-pressed="instruction === preset.instruction" :disabled="!!busy || running" @click="instruction = preset.instruction">{{ preset.title }}</button></div><div class="field-heading"><label for="rewrite-instruction">改写要求</label><span :class="{ 'error-text': charCount(instruction) > 3000 }">{{ charCount(instruction) }} / 3000</span></div><textarea id="rewrite-instruction" v-model="instruction" rows="3" :disabled="!!busy || running" placeholder="例如：对白更克制一些，保留人物的试探，不增加新情节。" /><div class="request-footer"><p>保留选区外的正文。会提供附近原文帮助模型衔接，整章无需先确认。</p><button class="primary" :disabled="!canGenerate" @click="generate"><LoaderCircle v-if="busy === 'generate'" class="spinning" :size="17" /><Sparkles v-else :size="17" />{{ configured ? job ? '按本次选区生成新候选' : '生成改写候选' : '设置模型后生成' }}</button></div></template>
        </section>
        <div v-if="loading" class="rewrite-state"><LoaderCircle class="spinning" :size="23" /><p>正在恢复本章的改写任务…</p></div>
        <div v-else-if="loadError" class="feedback error"><CircleAlert :size="18" /><span>{{ loadError }}</span><button class="secondary compact" :disabled="!!busy" @click="loadLatest">重新读取</button></div>
        <section v-if="job" class="candidate-section">
          <div class="candidate-heading"><div><span class="section-kicker">{{ showsPrevious ? '上次选区的改写' : selection ? '本次选区的改写' : '本章已有的改写' }}</span><h3>{{ complete ? '对照原文，审改候选' : running ? '候选正在生成' : '任务与返回内容' }}</h3></div><span class="status-pill" :class="job.applied ? 'success' : complete ? 'info' : running ? 'neutral' : 'warning'">{{ jobLabel }}</span></div>
          <div v-if="showsPrevious" class="feedback warning"><CircleAlert :size="18" /><span>下面对应的是上一次任务的原选区，与上方“本次选区”不同。{{ running ? '请等待或取消当前任务，再发起新改写。' : '采用时只会替换下方左侧原文；也可以按上方本次选区生成新候选。' }}</span></div>
          <div v-if="running || pollError" class="progress-panel"><LoaderCircle v-if="running && !pollError" class="spinning" :size="20" /><CircleAlert v-else :size="20" /><div><strong>{{ pollError ? '查询已暂停' : job.message || '正在处理改写任务' }}</strong><p>{{ pollError || '生成不会覆盖正文；关闭弹窗也不会取消任务，重开后可以继续查看。' }}</p></div><div class="progress-actions"><button v-if="pollError" class="secondary compact" :disabled="!!busy" @click="startPolling(job.id)"><RefreshCw :size="15" />继续查询</button><button v-if="running" class="secondary compact" :disabled="!!busy" @click="cancel"><Square :size="14" />取消生成</button></div></div>
          <div v-else-if="job.error || job.status === 'cancelled'" class="feedback" :class="job.status === 'cancelled' ? 'warning' : 'error'"><CircleAlert :size="18" /><span>{{ job.error || job.message || '任务已取消，原文保持不变。' }}</span></div>
          <div class="task-instruction"><span>这份候选的要求</span><p>{{ job.instruction }}</p></div>
          <div v-if="recoveryMessage" class="feedback info"><FileText :size="18" /><span>{{ recoveryMessage }}</span></div>
          <div class="comparison-grid"><section class="original-pane"><div class="pane-heading"><h4>原选区</h4><span>{{ charCount(job.selected_text) }} 字符</span></div><pre class="comparison-text">{{ job.selected_text }}</pre></section><section class="replacement-pane"><div class="pane-heading"><h4>{{ complete ? job.applied ? appliedHere ? '本次采用的文字' : edited ? '本机候选编辑 · 任务已采用' : '模型原稿 · 任务已采用' : '改写候选 · 可以继续编辑' : '已返回片段 · 尚非完整候选' }}</h4><span :class="{ 'error-text': replacementLength > 12000 }">{{ complete ? replacementLength : charCount(job.text) }} / 12000</span></div><textarea v-if="complete" v-model="replacement" class="replacement-editor" aria-label="改写候选内容" :readonly="!!busy || job.applied" spellcheck="false" placeholder="候选生成后会显示在这里，可以继续审改。" /><pre v-else class="comparison-text partial-output">{{ job.text || '等待模型返回内容…' }}</pre></section></div>
          <div class="candidate-tools"><span>{{ job.applied ? appliedHere ? '此处显示本次采用的文字。最新稿件请回到正文查看。' : '任务已采用。此处不代表实际采用稿，请回到正文或版本历史查看。' : complete ? edited ? '本次修改仅暂存在浏览器，未写入正文。' : '候选未采用前，不会改变正文。' : '部分输出只能查看或复制，不能直接采用。' }}</span><div><button v-if="edited && !job.applied" class="text-button" :disabled="!!busy" @click="restoreModelText"><RotateCcw :size="15" />恢复模型原稿</button><button class="text-button" :disabled="!!busy || !(complete ? replacement : job.text)" @click="copyCandidate"><Copy :size="15" />{{ job.applied && !appliedHere && !edited ? '复制模型原稿' : complete ? '复制候选' : '复制返回片段' }}</button></div></div>
          <div v-if="complete && applicationProblem" class="feedback" :class="job.applied ? 'info' : 'warning'"><Check v-if="job.applied" :size="18" /><CircleAlert v-else :size="18" /><span>{{ applicationProblem }}</span></div>
        </section>
        <div v-else-if="!loading && !loadError" class="no-candidate"><FileText :size="28" /><p>这一章还没有改写候选。</p><span>{{ selection ? '写下要求，生成后在这里对照审改。' : '回到正文选中想修改的一段，再打开局部改写。' }}</span></div>
      </div>
      <footer class="rewrite-footer"><p>{{ busy === 'apply' ? '正在核对版本并替换原选区…' : '只有你点击采用，候选才会写入正文。' }}</p><div><button class="secondary" :disabled="busy === 'apply'" @click="close">{{ job?.applied ? '返回正文' : '暂不采用，关闭' }}</button><button v-if="job && complete && !job.applied" class="primary" :disabled="!canAdopt" @click="adopt"><LoaderCircle v-if="busy === 'apply'" class="spinning" :size="17" /><Check v-else :size="17" />{{ busy === 'apply' ? '正在采用' : showsPrevious ? '采用上次候选' : '采用并替换选区' }}</button></div></footer>
    </section>
  </div>
</template>

<style scoped>
.rewrite-backdrop { position: fixed; z-index: 115; inset: 0; display: grid; place-items: center; padding: 24px; background: rgb(12 16 33 / 53%); backdrop-filter: blur(3px); }
.rewrite-dialog { display: flex; flex-direction: column; width: min(1160px, 100%); max-height: calc(100dvh - 48px); background: var(--surface); color: var(--text); border: 1px solid var(--line); border-radius: 17px; box-shadow: var(--shadow); overflow: hidden; font-size: 1rem; }
.rewrite-dialog:focus { outline: none; }
.rewrite-dialog button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 42px; padding: 10px 15px; border-radius: 9px; font-size: .9375rem; font-weight: 500; line-height: 1.5; }
.rewrite-dialog button:focus-visible { outline: 3px solid var(--accent-ink); outline-offset: 3px; }
.rewrite-dialog .primary { background: var(--accent); color: #fff; border: 1px solid var(--accent); }
.rewrite-dialog .primary:hover:not(:disabled) { background: var(--accent-dark); border-color: var(--accent-dark); }
.rewrite-dialog .secondary { background: var(--surface); color: var(--text); border: 1px solid var(--line); }
.rewrite-dialog .secondary:hover:not(:disabled) { background: var(--surface-hover); border-color: var(--accent-ink); }
.rewrite-dialog .text-button { background: transparent; color: var(--accent-ink); border: 1px solid transparent; padding: 7px 4px; min-height: 36px; font-size: .875rem; }
.rewrite-dialog .text-button:hover:not(:disabled) { background: var(--soft); }
.rewrite-dialog .icon-button { background: transparent; color: var(--muted); border: 1px solid transparent; min-height: 34px; width: 34px; padding: 6px; flex-shrink: 0; }
.rewrite-dialog .icon-button:hover:not(:disabled) { color: var(--text); background: var(--surface-hover); }
.rewrite-dialog .compact { font-size: .875rem; min-height: 36px; padding: 7px 10px; }
.rewrite-header { display: flex; align-items: center; gap: 16px; padding: 25px 29px; border-bottom: 1px solid var(--line); flex-shrink: 0; }
.rewrite-symbol { display: grid; place-items: center; width: 50px; height: 50px; border-radius: 14px; background: var(--soft); color: var(--accent-ink); flex-shrink: 0; }
.rewrite-header > div { min-width: 0; }
.eyebrow { display: block; color: var(--muted); font-size: .875rem; overflow-wrap: anywhere; }
.rewrite-header h2 { font-size: 1.4rem; line-height: 1.5; margin: 4px 0; }
.rewrite-header p { font-size: .9375rem; color: var(--text-secondary); line-height: 1.7; }
.rewrite-header > .icon-button { margin-left: auto; align-self: flex-start; }
.rewrite-body { padding: 25px 29px; overflow: auto; min-height: 0; }
.feedback { display: flex; align-items: flex-start; gap: 11px; padding: 13px 16px; border-radius: 9px; font-size: .9375rem; line-height: 1.8; margin-bottom: 18px; }
.feedback > svg { flex-shrink: 0; margin-top: 4px; }
.feedback > span { flex: 1; min-width: 0; }
.feedback .icon-button { margin: -4px -7px -4px 0; color: inherit; }
.feedback.info { color: var(--info-text); background: var(--info-bg); }
.feedback.error { color: var(--error-text); background: var(--error-bg); }
.feedback.warning { color: var(--warning-text); background: var(--warning-bg); }
.request-panel { padding: 22px 24px; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 12px; }
.section-heading, .field-heading, .request-footer, .candidate-heading, .pane-heading, .candidate-tools, .rewrite-footer { display: flex; justify-content: space-between; align-items: center; gap: 15px; }
.section-heading { align-items: flex-start; }
.section-kicker { display: block; color: var(--accent-ink); font-size: .875rem; margin-bottom: 5px; font-weight: 500; }
.section-heading h3, .candidate-heading h3 { font-size: 1.125rem; font-weight: 600; line-height: 1.6; }
.count-label { font-size: .875rem; color: var(--muted); white-space: nowrap; }
.selection-notice { display: flex; gap: 9px; align-items: flex-start; margin: 15px 0 0; color: var(--text-secondary); font-size: .9375rem; line-height: 1.8; }
.selection-notice > svg { flex-shrink: 0; margin-top: 5px; }
.selection-original { margin-top: 15px; border: 1px solid var(--line); background: var(--surface); border-radius: 8px; }
.selection-original summary { display: flex; align-items: center; gap: 7px; padding: 10px 13px; color: var(--text-secondary); font-size: .875rem; cursor: pointer; }
.selection-original summary:focus-visible { outline: 3px solid var(--accent-ink); outline-offset: 2px; }
.selection-original summary::before { content: '+'; font-size: 1rem; width: 13px; font-weight: 500; }
.selection-original[open] summary::before { content: '−'; }
.selection-original pre { max-height: 190px; overflow: auto; margin: 0; padding: 4px 15px 15px; line-height: 1.9; font-family: 'Noto Serif SC', 'Songti SC', serif; font-size: 1rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.preset-buttons { display: flex; flex-wrap: wrap; gap: 8px; margin: 19px 0 16px; }
.preset-buttons button { border: 1px solid var(--line); background: var(--surface); color: var(--text-secondary); font-size: .875rem; padding: 7px 11px; min-height: 35px; }
.preset-buttons button:hover:not(:disabled), .preset-buttons button.selected { border-color: var(--accent-ink); color: var(--accent-ink); background: var(--soft); }
.field-heading { margin-bottom: 8px; }
.field-heading label { margin: 0; color: var(--text); font-size: .875rem; font-weight: 500; }
.field-heading > span { color: var(--muted); font-size: .875rem; }
.rewrite-dialog textarea { background: var(--surface); color: var(--text); border: 1px solid var(--line); font-size: 1rem; line-height: 1.8; }
.rewrite-dialog textarea:focus { border-color: var(--accent-ink); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-ink) 15%, transparent); }
.request-footer { margin-top: 13px; align-items: flex-end; }
.request-footer p { color: var(--muted); font-size: .875rem; line-height: 1.75; max-width: 420px; }
.request-footer button { flex-shrink: 0; }
.candidate-section { margin-top: 29px; }
.candidate-heading { margin-bottom: 17px; align-items: flex-start; }
.status-pill { display: inline-flex; align-items: center; border-radius: 5px; padding: 4px 8px; font-size: .875rem; white-space: nowrap; }
.status-pill.info { background: var(--info-bg); color: var(--info-text); }
.status-pill.success { background: var(--success-bg); color: var(--success-text); }
.status-pill.neutral { background: var(--surface-soft); color: var(--text-secondary); }
.status-pill.warning { background: var(--warning-bg); color: var(--warning-text); }
.progress-panel { display: flex; align-items: flex-start; gap: 12px; padding: 17px 18px; background: var(--info-bg); color: var(--info-text); border-radius: 10px; margin-bottom: 18px; }
.progress-panel > svg { flex-shrink: 0; margin-top: 3px; }
.progress-panel > div:not(.progress-actions) { flex: 1; min-width: 0; }
.progress-panel strong { font-size: 1rem; font-weight: 500; }
.progress-panel p { font-size: .9375rem; line-height: 1.75; margin-top: 4px; }
.progress-actions { display: flex; gap: 7px; flex-wrap: wrap; justify-content: flex-end; }
.task-instruction { padding: 14px 17px; background: var(--surface-soft); border-left: 3px solid var(--line); margin-bottom: 18px; }
.task-instruction > span { display: block; font-size: .875rem; color: var(--muted); margin-bottom: 5px; }
.task-instruction p { font-size: .9375rem; line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.comparison-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 17px; }
.comparison-grid > section { min-width: 0; border: 1px solid var(--line); border-radius: 11px; overflow: hidden; display: flex; flex-direction: column; background: var(--surface); }
.pane-heading { padding: 13px 16px; border-bottom: 1px solid var(--line); background: var(--surface-soft); align-items: flex-start; flex-wrap: wrap; gap: 6px; }
.pane-heading h4 { font-size: .9375rem; font-weight: 500; }
.pane-heading span { font-size: .875rem; color: var(--muted); }
.comparison-text { padding: 18px; margin: 0; min-height: 360px; max-height: 560px; overflow: auto; font-size: 1.0625rem; line-height: 2; white-space: pre-wrap; overflow-wrap: anywhere; font-family: 'Noto Serif SC', 'Songti SC', serif; }
.original-pane .comparison-text { color: var(--text-secondary); background: var(--surface-soft); flex: 1; }
.replacement-pane .replacement-editor { display: block; width: 100%; min-height: 360px; flex: 1; border: 0; border-radius: 0; margin: 0; padding: 18px; font-size: 1.0625rem; line-height: 2; font-family: 'Noto Serif SC', 'Songti SC', serif; resize: vertical; }
.replacement-pane .replacement-editor:focus { box-shadow: inset 0 0 0 2px var(--accent-ink); outline: none; }
.partial-output { color: var(--text-secondary); }
.candidate-tools { align-items: flex-start; margin: 12px 0 18px; }
.candidate-tools > span { color: var(--muted); font-size: .875rem; line-height: 1.75; padding-top: 6px; }
.candidate-tools > div { display: flex; justify-content: flex-end; gap: 12px; flex-wrap: wrap; flex-shrink: 0; }
.rewrite-state, .no-candidate { display: grid; justify-items: center; gap: 12px; color: var(--text-secondary); padding: 34px 20px 15px; text-align: center; }
.rewrite-state > svg, .no-candidate > svg { color: var(--accent-ink); }
.no-candidate span { font-size: .875rem; color: var(--muted); line-height: 1.7; }
.rewrite-footer { flex-shrink: 0; padding: 19px 29px; border-top: 1px solid var(--line); background: var(--surface-soft); }
.rewrite-footer p { color: var(--text-secondary); font-size: .875rem; line-height: 1.75; }
.rewrite-footer > div { display: flex; gap: 10px; flex-shrink: 0; }
.error-text { color: var(--error-text) !important; }
.spinning { animation: rewrite-spin 1.1s linear infinite; }
@keyframes rewrite-spin { to { transform: rotate(360deg); } }
@media (max-width: 900px) {
  .rewrite-backdrop { padding: 15px; }
  .rewrite-dialog { max-height: calc(100dvh - 30px); }
  .request-footer, .candidate-tools { align-items: flex-start; flex-direction: column; }
  .request-footer p { max-width: none; }
  .request-footer button { align-self: flex-end; }
  .progress-panel { flex-wrap: wrap; }
  .progress-actions { width: 100%; justify-content: flex-start; margin-left: 32px; }
  .rewrite-footer { flex-wrap: wrap; gap: 12px; }
  .rewrite-footer > div { margin-left: auto; }
}
@media (max-width: 650px) {
  .rewrite-backdrop { padding: 6px; }
  .rewrite-dialog { max-height: calc(100dvh - 12px); border-radius: 12px; }
  .rewrite-header { padding: 20px 17px; gap: 10px; }
  .rewrite-symbol { display: none; }
  .rewrite-header h2 { font-size: 1.25rem; }
  .rewrite-header p { font-size: .875rem; }
  .rewrite-body { padding: 18px 14px; }
  .request-panel { padding: 17px 15px; }
  .request-footer button { width: 100%; }
  .section-heading h3, .candidate-heading h3 { font-size: 1.0625rem; }
  .comparison-grid { grid-template-columns: 1fr; }
  .comparison-text { min-height: 180px; max-height: 350px; }
  .replacement-pane .replacement-editor { min-height: 320px; }
  .candidate-tools { gap: 7px; }
  .candidate-tools > div { justify-content: flex-start; }
  .progress-panel { padding: 15px; }
  .progress-actions { margin-left: 0; }
  .rewrite-footer { padding: 16px; }
  .rewrite-footer > div { width: 100%; gap: 8px; }
  .rewrite-footer > div > button { flex: 1; padding: 10px; }
}
@media (prefers-reduced-motion: reduce) { .spinning { animation-duration: 2.5s; } }
</style>
