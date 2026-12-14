<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, ChevronDown, CircleAlert, Download, Image as ImageIcon, LoaderCircle, RefreshCw, Settings2, Sparkles, Square, Trash2, Upload, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Work } from '../api'
import type { CoverAsset, CoverJob, CoverSettings, CoverState } from '../covers'
import WorkCover from './WorkCover.vue'

const props = defineProps<{ work: Work }>()
const emit = defineEmits<{ close: []; updated: [state: CoverState]; notice: [message: string] }>()
const panel = ref<HTMLElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const settingsUrlInput = ref<HTMLInputElement | null>(null)
const activeWorkId = ref(props.work.id)
const tab = ref<'upload' | 'ai'>('upload')
const state = ref<CoverState | null>(null)
const job = ref<CoverJob | null>(null)
const loading = ref(true)
const loadError = ref('')
const busy = ref('')
const message = ref('')
const messageIsError = ref(false)
const pollError = ref('')
const instruction = ref('')
const instructionStorageError = ref('')
const selectedFile = ref<File | null>(null)
const previewUrl = ref('')
const uploadMime = ref('')
const previewLoading = ref(false)
const uploadError = ref('')
const uploadSize = ref<{ width: number; height: number } | null>(null)
const candidateImageFailed = ref(false)
const settings = ref<CoverSettings | null>(null)
const settingsOpen = ref(false)
const settingsLoading = ref(true)
const settingsError = ref('')
const baseUrlInput = ref('')
const modelInput = ref('')
const apiKeyInput = ref('')
const clearApiKey = ref(false)
const jobBasisSignature = ref('')
let alive = true
let instructionTouched = false
let stateSequence = 0
let settingsSequence = 0
let uploadSequence = 0
let operationSequence = 0
let pollEpoch = 0
let pollTimer: ReturnType<typeof setTimeout> | undefined
let previousFocus: HTMLElement | null = null

const currentCover = computed(() => state.value ? state.value.cover : (props.work as Work & { cover?: CoverAsset | null }).cover ?? null)
const coverVersion = computed(() => state.value?.version ?? (props.work as Work & { cover_version?: number }).cover_version ?? 0)
const previewWork = computed(() => ({ ...props.work, cover: currentCover.value, cover_version: coverVersion.value }))
const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const configured = computed(() => !!settings.value?.base_url && !!settings.value.model && settings.value.has_api_key)
const criticalBusy = computed(() => ['upload', 'remove', 'apply', 'settings'].includes(busy.value))
const candidateAsset = computed(() => job.value?.status === 'completed' ? job.value.asset : null)
const settingsDirty = computed(() => baseUrlInput.value !== (settings.value?.base_url ?? '') || modelInput.value !== (settings.value?.model ?? '') || !!apiKeyInput.value.trim() || clearApiKey.value)
const candidateProblem = computed(() => {
  const current = job.value
  if (!current || current.status !== 'completed') return ''
  if (current.applied) return '这张候选已采用。当前使用的封面以左侧预览为准。'
  if (!current.can_apply || current.base_version !== coverVersion.value || current.work_id !== activeWorkId.value || jobBasisSignature.value !== workSignature()) return '封面或作品信息已变化，不能直接采用这份旧候选。可以下载保留，或按当前信息重新生成。'
  if (!current.asset) return '任务没有返回可采用的图片，请查看任务提示。'
  if (candidateImageFailed.value) return '候选图片暂时无法显示，请先重新读取，确认预览后再采用。'
  return ''
})
const canApply = computed(() => !!candidateAsset.value && !job.value?.applied && !candidateProblem.value && !busy.value && !loading.value && !loadError.value)
const jobLabel = computed(() => {
  if (!job.value) return ''
  if (job.value.applied) return '已采用'
  const labels: Record<CoverJob['status'], string> = { queued: '等待生成', running: '正在绘制', completed: '待审候选', failed: '生成失败', cancelled: '已取消', interrupted: '生成中断' }
  return labels[job.value.status]
})

function charCount(value: string): number { return Array.from(value).length }
function workSignature(): string { return JSON.stringify([props.work.id, props.work.title, props.work.genre, props.work.idea_hash]) }
function errorText(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function notice(text: string, error = false) { message.value = text; messageIsError.value = error }
function fileSize(bytes: number): string { return `${(bytes / 1024 / 1024).toFixed(2)} MiB` }
function persistInstruction(): boolean {
  if (!instructionTouched && !instruction.value) return true
  try { localStorage.setItem(`yantai:cover-instruction:${activeWorkId.value}`, instruction.value); instructionStorageError.value = ''; return true }
  catch { instructionStorageError.value = '浏览器无法暂存本次封面要求，关闭前可先复制输入内容。'; return false }
}
function restoreInstruction() {
  instructionTouched = false
  instruction.value = ''
  try {
    const saved = localStorage.getItem(`yantai:cover-instruction:${activeWorkId.value}`)
    if (saved !== null) { instruction.value = saved; instructionTouched = true }
  } catch { instructionStorageError.value = '无法读取本机暂存的封面要求。' }
}
watch(instruction, () => { instructionTouched = true; if (alive) persistInstruction() })
watch(() => candidateAsset.value?.id, () => { candidateImageFailed.value = false })

function emitState() {
  if (!state.value || state.value.work_id !== activeWorkId.value) return
  emit('updated', { ...state.value, job: job.value })
}
function acceptJob(incoming: CoverJob | null, signature: string) {
  if (incoming && incoming.work_id !== activeWorkId.value) return
  const previous = job.value
  if (incoming && previous?.id === incoming.id) {
    if (!['queued', 'running'].includes(previous.status) && ['queued', 'running'].includes(incoming.status)) return
    if (previous.applied && !incoming.applied) incoming = { ...incoming, applied: true, can_apply: false }
  }
  job.value = incoming
  jobBasisSignature.value = signature
  if (state.value) state.value = { ...state.value, job: incoming }
  if (!instructionTouched && incoming) instruction.value = incoming.instruction
}
function acceptState(incoming: CoverState, signature: string, updateJob = true): boolean {
  if (incoming.work_id !== activeWorkId.value) return false
  const accepted = !state.value || incoming.version >= state.value.version
  if (accepted) state.value = { ...incoming, job: job.value }
  if (updateJob) acceptJob(incoming.job, signature)
  emitState()
  return accepted
}
async function loadState(initial = false) {
  const sequence = ++stateSequence
  const workId = activeWorkId.value
  const epoch = pollEpoch
  const signature = workSignature()
  if (initial) loading.value = true
  loadError.value = ''
  try {
    const incoming = await api<CoverState>(`/works/${workId}/cover`)
    if (!alive || workId !== activeWorkId.value || sequence !== stateSequence) return
    acceptState(incoming, signature, epoch === pollEpoch)
    if (initial && !selectedFile.value && job.value && !job.value.applied) tab.value = 'ai'
    if (job.value && ['queued', 'running'].includes(job.value.status)) startPolling(job.value.id)
  } catch (error) {
    if (!alive || workId !== activeWorkId.value || sequence !== stateSequence) return
    if (!state.value) loadError.value = errorText(error)
    else notice(errorText(error), true)
  } finally { if (alive && sequence === stateSequence) loading.value = false }
}
async function loadSettings() {
  const sequence = ++settingsSequence
  const workId = activeWorkId.value
  settingsLoading.value = true
  settingsError.value = ''
  try {
    const incoming = await api<CoverSettings>('/cover-settings')
    if (!alive || sequence !== settingsSequence || workId !== activeWorkId.value) return
    settings.value = incoming
    baseUrlInput.value = incoming.base_url
    modelInput.value = incoming.model
    apiKeyInput.value = ''
    clearApiKey.value = false
  } catch (error) { if (alive && sequence === settingsSequence) settingsError.value = errorText(error) }
  finally { if (alive && sequence === settingsSequence) settingsLoading.value = false }
}
async function run(name: string, action: (valid: () => boolean) => Promise<void>) {
  if (busy.value) return
  const sequence = ++operationSequence
  const workId = activeWorkId.value
  const valid = () => alive && sequence === operationSequence && workId === activeWorkId.value
  busy.value = name
  try { await action(valid) }
  catch (error) {
    if (!valid()) return
    notice(errorText(error), true)
    if (error instanceof ApiError && error.status === 409) await loadState()
  } finally { if (valid()) busy.value = '' }
}
async function saveSettings() {
  if (!baseUrlInput.value.trim() || !modelInput.value.trim()) { settingsError.value = '请填写图片服务地址和图片模型名称。'; return }
  await run('settings', async valid => {
    ++settingsSequence
    const key = apiKeyInput.value.trim()
    const body = { base_url: baseUrlInput.value.trim(), model: modelInput.value.trim(), ...(clearApiKey.value ? { api_key: '' } : key ? { api_key: key } : {}) }
    const incoming = await api<CoverSettings>('/cover-settings', json('PUT', body))
    if (!valid()) return
    settings.value = incoming
    baseUrlInput.value = incoming.base_url
    modelInput.value = incoming.model
    apiKeyInput.value = ''
    clearApiKey.value = false
    settingsError.value = ''
    notice('图片模型设置已保存，正文模型设置保持不变。')
  })
}
function clearUpload() {
  ++uploadSequence
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  selectedFile.value = null
  uploadMime.value = ''
  uploadSize.value = null
  uploadError.value = ''
  previewLoading.value = false
  if (fileInput.value) fileInput.value.value = ''
}
async function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || busy.value) return
  clearUpload()
  if (file.size > 10 * 1024 * 1024) { uploadError.value = '图片不能超过 10 MiB，请压缩后重新选择。'; return }
  const extension = file.name.split('.').at(-1)?.toLowerCase()
  const guessed: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp' }
  const mime = file.type === 'image/jpg' ? 'image/jpeg' : file.type || guessed[extension ?? ''] || ''
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(mime)) { uploadError.value = '请选择 PNG、JPEG 或 WEBP 格式的图片。'; return }
  const sequence = ++uploadSequence
  const workId = activeWorkId.value
  selectedFile.value = file
  uploadMime.value = mime
  previewUrl.value = URL.createObjectURL(file)
  previewLoading.value = true
  try {
    const image = new window.Image()
    const dimensions = await new Promise<{ width: number; height: number }>((resolve, reject) => {
      image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight })
      image.onerror = () => reject(new Error('无法读取这张图片，请检查文件是否完整，或重新导出为 PNG、JPEG、WEBP。'))
      image.src = previewUrl.value
    })
    if (alive && sequence === uploadSequence && workId === activeWorkId.value) uploadSize.value = dimensions
  } catch (error) { if (alive && sequence === uploadSequence && workId === activeWorkId.value) uploadError.value = errorText(error) }
  finally { if (alive && sequence === uploadSequence && workId === activeWorkId.value) previewLoading.value = false }
}
async function uploadCover() {
  const file = selectedFile.value
  if (!file || !state.value || previewLoading.value || uploadError.value || !uploadSize.value) return
  const workId = activeWorkId.value
  const expectedVersion = coverVersion.value
  const signature = workSignature()
  await run('upload', async valid => {
    ++stateSequence
    const incoming = await api<CoverState>(`/works/${workId}/cover?expected_version=${expectedVersion}`, { method: 'PUT', body: file, headers: { 'Content-Type': uploadMime.value } })
    if (!valid()) return
    ++stateSequence
    const accepted = acceptState(incoming, signature)
    if (!accepted) { notice('图片已保存，但服务已有更新的封面。已保留你的本机选图，请核对当前封面后再决定。', true); return }
    if (selectedFile.value === file) clearUpload()
    notice('上传的图片已设为作品封面。')
    emit('notice', '作品封面已更新')
  })
}
async function removeCover() {
  if (!currentCover.value || !state.value || busy.value) return
  if (!window.confirm('移除当前作品封面并恢复书名占位图？正文和规划不会改变。')) return
  const workId = activeWorkId.value
  const expectedVersion = coverVersion.value
  const signature = workSignature()
  await run('remove', async valid => {
    ++stateSequence
    const incoming = await api<CoverState>(`/works/${workId}/cover`, json('DELETE', { expected_version: expectedVersion }))
    if (!valid()) return
    ++stateSequence
    if (!acceptState(incoming, signature)) { notice('移除操作已返回，但服务已有更新的封面，当前显示最新版本。'); return }
    notice('封面已移除，书架恢复书名占位图。')
    emit('notice', '作品封面已移除')
  })
}
function stopPolling() { pollEpoch++; if (pollTimer) clearTimeout(pollTimer); pollTimer = undefined }
function startPolling(id: string) { stopPolling(); pollError.value = ''; const epoch = pollEpoch; if (alive && job.value?.id === id) pollTimer = setTimeout(() => { void poll(id, epoch) }, 1200) }
async function poll(id: string, epoch: number) {
  const signature = workSignature()
  const workId = activeWorkId.value
  try {
    const incoming = await api<CoverJob>(`/cover-jobs/${id}`)
    if (!alive || workId !== activeWorkId.value || epoch !== pollEpoch || job.value?.id !== id) return
    acceptJob(incoming, signature)
    emitState()
    if (['queued', 'running'].includes(incoming.status)) pollTimer = setTimeout(() => { void poll(id, epoch) }, 1200)
    else {
      stopPolling()
      if (incoming.status === 'completed') notice('封面候选已生成。先预览，再决定是否采用。')
      else if (incoming.status === 'failed' || incoming.status === 'interrupted') notice(incoming.error || incoming.message || '生成未完成，当前封面保持不变。', true)
    }
  } catch (error) {
    if (!alive || workId !== activeWorkId.value || epoch !== pollEpoch || job.value?.id !== id) return
    stopPolling()
    pollError.value = `${errorText(error)} 查询已暂停，可手动继续查询。`
  }
}
async function generateCover() {
  if (!state.value || loading.value || loadError.value || running.value || busy.value) return
  if (charCount(instruction.value) > 3000) { notice('封面要求最多 3,000 字符。', true); return }
  persistInstruction()
  if (settingsDirty.value) {
    settingsOpen.value = true
    notice('图片模型设置有未保存修改。请先保存图片设置，再生成封面，避免使用旧服务或旧模型。')
    await nextTick()
    settingsUrlInput.value?.focus()
    return
  }
  if (!configured.value) { settingsOpen.value = true; notice('请先配置独立的图片模型。正文模型不能直接用于封面生成。'); await nextTick(); settingsUrlInput.value?.focus(); return }
  const workId = activeWorkId.value
  const expectedVersion = coverVersion.value
  const signature = workSignature()
  await run('generate', async valid => {
    stopPolling()
    ++stateSequence
    const incoming = await api<CoverJob>('/cover-jobs', json('POST', { work_id: workId, expected_version: expectedVersion, instruction: instruction.value.trim() }))
    if (!valid()) return
    acceptJob(incoming, signature)
    emitState()
    tab.value = 'ai'
    if (['queued', 'running'].includes(incoming.status)) startPolling(incoming.id)
    notice('已开始生成一张封面候选，当前封面保持不变。关闭弹窗不会取消任务。')
  })
}
async function retryGeneration() {
  if (!job.value || busy.value || running.value) return
  instruction.value = job.value.instruction
  tab.value = 'ai'
  await generateCover()
}
async function cancelJob() {
  const current = job.value
  if (!current || !running.value || busy.value) return
  const signature = workSignature()
  await run('cancel', async valid => {
    const incoming = await api<CoverJob>(`/cover-jobs/${current.id}/cancel`, json('POST'))
    if (!valid() || job.value?.id !== current.id) return
    stopPolling()
    acceptJob(incoming, signature)
    emitState()
    if (['queued', 'running'].includes(incoming.status)) startPolling(incoming.id)
    else notice(incoming.status === 'completed' ? '任务已先于取消完成，图片仍保留为候选，尚未自动采用。' : '封面生成已取消，当前封面保持不变。')
  })
}
async function applyCover() {
  const current = job.value
  if (!current || !canApply.value) return
  const expectedVersion = coverVersion.value
  const signature = workSignature()
  await run('apply', async valid => {
    ++stateSequence
    const incoming = await api<CoverState>(`/cover-jobs/${current.id}/apply`, json('POST', { expected_version: expectedVersion }))
    if (!valid()) return
    ++stateSequence
    if (!acceptState(incoming, signature)) { notice('采用操作已返回，但服务已有更新的封面。当前显示最新版本，候选仍可下载。', true); return }
    notice('AI 候选已设为作品封面。')
    emit('notice', '作品封面已更新')
  })
}
function downloadCover(asset: CoverAsset, candidate = false) {
  try {
    const url = new URL(asset.url, window.location.origin)
    if (url.origin !== window.location.origin || !['http:', 'https:'].includes(url.protocol)) throw new Error('封面下载地址不是当前本地服务地址。请重新读取封面状态。')
    const anchor = document.createElement('a')
    anchor.href = url.href
    anchor.download = `${props.work.title.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_') || '作品'}-${candidate ? '封面候选' : '封面'}.jpg`
    anchor.click()
  } catch (error) { notice(errorText(error), true) }
}
function close() {
  if (criticalBusy.value) { notice('正在保存，请完成后再关闭。'); return }
  persistInstruction()
  emit('close')
}
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close(); return }
  if (event.key !== 'Tab' || !panel.value) return
  const elements = Array.from(panel.value.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled):not([type="file"]), textarea:not(:disabled), select:not(:disabled), summary, [tabindex="0"]')).filter(element => element.getClientRects().length > 0)
  const first = elements[0], last = elements.at(-1)
  if (!first || !last) { event.preventDefault(); panel.value.focus(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || !panel.value.contains(document.activeElement))) { event.preventDefault(); first.focus() }
}
watch(() => props.work.id, workId => {
  persistInstruction()
  stopPolling()
  clearUpload()
  ++stateSequence; ++settingsSequence; ++operationSequence
  activeWorkId.value = workId
  state.value = null
  job.value = null
  busy.value = ''
  apiKeyInput.value = ''
  clearApiKey.value = false
  settings.value = null
  settingsOpen.value = false
  message.value = ''; pollError.value = ''; loadError.value = ''; instructionStorageError.value = ''
  restoreInstruction()
  void loadState(true)
  void loadSettings()
})
watch(() => [(props.work as Work & { cover_version?: number }).cover_version, workSignature()] as const, ([version, signature], previous) => {
  if (activeWorkId.value !== props.work.id || !state.value || busy.value) return
  if ((version !== undefined && version > state.value.version) || signature !== previous?.[1]) void loadState()
})
onMounted(async () => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  restoreInstruction()
  window.addEventListener('keydown', onKeys, true)
  void loadState(true)
  void loadSettings()
  await nextTick()
  panel.value?.focus()
})
onBeforeUnmount(() => {
  persistInstruction()
  alive = false
  ++stateSequence; ++settingsSequence; ++operationSequence
  stopPolling()
  clearUpload()
  apiKeyInput.value = ''
  window.removeEventListener('keydown', onKeys, true)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="cover-backdrop" @click.self="close">
    <section ref="panel" class="cover-dialog" role="dialog" aria-modal="true" aria-labelledby="cover-dialog-title" tabindex="-1">
      <header class="cover-heading"><span class="cover-heading-icon"><ImageIcon :size="24" /></span><div><h2 id="cover-dialog-title">给故事一个封面</h2><p>{{ work.title }}<span> · {{ work.genre || '小说' }}</span></p></div><button class="icon-button" :disabled="criticalBusy" aria-label="关闭封面设置" @click="close"><X :size="22" /></button></header>
      <div class="cover-body">
        <div v-if="message" class="cover-feedback" :class="messageIsError ? 'error' : 'info'" role="status"><CircleAlert v-if="messageIsError" :size="18" /><Check v-else :size="18" /><span>{{ message }}</span><button class="icon-button" aria-label="关闭提示" @click="message = ''"><X :size="16" /></button></div>
        <div v-if="instructionStorageError" class="cover-feedback warning" role="status"><CircleAlert :size="18" /><span>{{ instructionStorageError }}</span></div>
        <div v-if="loading" class="cover-loading"><LoaderCircle class="spinning" :size="22" />正在读取封面与任务状态…</div>
        <div v-else-if="loadError" class="cover-feedback error"><CircleAlert :size="18" /><span>{{ loadError }}</span><button class="secondary compact" @click="loadState(true)">重新读取</button></div>
        <div class="cover-tabs" role="group" aria-label="封面来源"><button :class="{ active: tab === 'upload' }" :aria-pressed="tab === 'upload'" @click="tab = 'upload'"><Upload :size="17" />上传图片</button><button :class="{ active: tab === 'ai' }" :aria-pressed="tab === 'ai'" @click="tab = 'ai'"><Sparkles :size="17" />AI 生成</button></div>
        <div class="cover-preview-grid">
          <section class="cover-preview-card"><div class="preview-heading"><h3>当前封面</h3><span>{{ currentCover ? currentCover.source === 'ai' ? 'AI 生成' : '本机上传' : '书名占位图' }}</span></div><div class="cover-image-stage"><WorkCover :work="previewWork" class="current-cover-image" /></div><p class="image-meta">{{ currentCover ? `${currentCover.width} × ${currentCover.height} 像素` : '尚未设置封面，上传或生成后可替换。' }}</p><div v-if="currentCover" class="current-cover-actions"><button class="text-button" @click="downloadCover(currentCover)"><Download :size="15" />下载封面</button><button class="text-button danger" :disabled="!!busy || loading || !!loadError" @click="removeCover"><Trash2 :size="15" />移除封面</button></div></section>
          <section v-if="tab === 'upload'" class="cover-preview-card"><div class="preview-heading"><h3>上传预览</h3><span>{{ selectedFile ? '尚未保存' : '本机图片' }}</span></div><div class="cover-image-stage upload-stage"><img v-if="previewUrl && !uploadError" :src="previewUrl" alt="准备上传的封面，仅本机预览" class="uploaded-cover-image" /><div v-else class="cover-empty"><Upload :size="34" /><strong>选择一张封面图片</strong><p>PNG、JPEG 或 WEBP<br />不超过 10 MiB<br />建议使用 2:3 竖版图片</p></div><div v-if="previewLoading" class="image-loading"><LoaderCircle class="spinning" :size="24" />读取图片…</div></div><p v-if="selectedFile" class="image-meta">{{ selectedFile.name }} · {{ fileSize(selectedFile.size) }}<template v-if="uploadSize"><br />{{ uploadSize.width }} × {{ uploadSize.height }} 像素</template></p><p v-else class="image-meta">完整展示图片，不裁去封面上的文字。</p><div class="upload-actions"><input ref="fileInput" class="hidden-file-input" type="file" accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp" :disabled="!!busy" @change="chooseFile" /><button class="secondary" :disabled="!!busy" @click="fileInput?.click()"><Upload :size="16" />{{ selectedFile ? '换一张图片' : '选择图片' }}</button><button v-if="selectedFile" class="text-button" :disabled="!!busy" @click="clearUpload">清除选图</button></div><p v-if="uploadError" class="upload-error" role="alert">{{ uploadError }}</p></section>
          <section v-else class="cover-preview-card"><div class="preview-heading"><h3>AI 封面候选</h3><span class="candidate-status" :class="{ ready: candidateAsset, failed: job?.status === 'failed' || job?.status === 'interrupted' }">{{ jobLabel || '尚未生成' }}</span></div><div class="cover-image-stage candidate-stage"><img v-if="candidateAsset && !candidateImageFailed" :src="candidateAsset.url" alt="AI 生成的封面候选，尚未采用时不改变当前封面" class="uploaded-cover-image" @error="candidateImageFailed = true" /><div v-else class="cover-empty"><LoaderCircle v-if="running && !pollError" class="spinning" :size="35" /><Sparkles v-else :size="35" /><strong>{{ candidateImageFailed ? '暂时无法显示图片' : running ? '正在绘制你的故事' : '先生成，再挑选' }}</strong><p>{{ running ? '关闭弹窗不会取消任务，重开后可继续查看。' : '依据书名、题材与总纲生成一张图片，采用后才更新封面。' }}</p></div></div><p class="image-meta">{{ candidateAsset ? `${candidateAsset.width} × ${candidateAsset.height} 像素 · ${job?.applied ? '任务已采用' : '等待你预览采用'}` : '生成结果先保留为候选，不会自动替换当前封面。' }}</p><div class="candidate-image-actions"><button v-if="candidateAsset" class="text-button" @click="downloadCover(candidateAsset, true)"><Download :size="15" />下载候选</button><button v-if="candidateImageFailed" class="text-button" @click="candidateImageFailed = false; loadState()"><RefreshCw :size="15" />重新读取</button></div></section>
        </div>
        <template v-if="tab === 'ai'">
          <div v-if="job" class="cover-job" :class="{ 'job-error': job.status === 'failed' || job.status === 'interrupted' }"><LoaderCircle v-if="running && !pollError" class="spinning" :size="19" /><CircleAlert v-else-if="job.status !== 'completed'" :size="19" /><Check v-else :size="19" /><div><strong>{{ pollError ? '任务查询已暂停' : jobLabel }}</strong><p>{{ pollError || job.error || job.message }}</p><details v-if="job.instruction" class="previous-instruction"><summary>查看本次任务的生成要求</summary><p>{{ job.instruction }}</p></details></div><div class="job-actions"><button v-if="pollError" class="secondary compact" :disabled="!!busy" @click="startPolling(job.id)">继续查询</button><button v-if="running" class="secondary compact" :disabled="!!busy" @click="cancelJob"><Square :size="13" />取消生成</button><button v-else-if="['failed', 'cancelled', 'interrupted'].includes(job.status)" class="secondary compact" :disabled="!!busy || loading" @click="retryGeneration"><RefreshCw :size="15" />按原要求重试</button></div></div>
          <div v-if="candidateProblem" class="cover-feedback" :class="job?.applied ? 'info' : 'warning'"><CircleAlert :size="18" /><span>{{ candidateProblem }}</span></div>
          <section class="generation-form"><div class="field-heading"><label for="cover-instruction">封面要求 <span>选填</span></label><span :class="{ 'error-text': charCount(instruction) > 3000 }">{{ charCount(instruction) }} / 3000</span></div><textarea id="cover-instruction" v-model="instruction" rows="3" :disabled="!!busy || running" placeholder="例如：水墨武侠风，雨夜青石街，主角背影持剑，画面上方留出书名位置。"></textarea><div class="generation-footer"><p>结合本书书名、题材与总纲生成。文字、人物和细节请以图片预览为准。</p><button class="primary" :disabled="!!busy || loading || !!loadError || running || charCount(instruction) > 3000 || settingsLoading" @click="generateCover"><LoaderCircle v-if="busy === 'generate'" class="spinning" :size="17" /><Sparkles v-else :size="17" />{{ configured ? job ? '生成新的封面候选' : '生成一张封面候选' : '配置图片模型' }}</button></div></section>
          <details class="cover-model-settings" :open="settingsOpen" @toggle="settingsOpen = ($event.target as HTMLDetailsElement).open"><summary><Settings2 :size="18" /><span>独立的图片模型设置<small>{{ settingsLoading ? '正在读取设置' : configured ? `${settings?.model} · 已配置` : '尚未配置图片服务' }}</small></span><ChevronDown :size="18" /></summary><div class="settings-content"><p class="settings-explanation">图片模型与正文模型分开保存。这里仅支持兼容图片生成接口、以 Base64 返回图片的服务，修改不会影响写作模型。</p><div v-if="settingsLoading" class="cover-loading"><LoaderCircle class="spinning" :size="19" />正在读取图片设置…</div><template v-else><div v-if="settingsError" class="cover-feedback error"><CircleAlert :size="17" /><span>{{ settingsError }}</span><button class="text-button" :disabled="!!busy" @click="loadSettings">重新读取</button></div><label for="cover-base-url">图片服务地址</label><input id="cover-base-url" ref="settingsUrlInput" v-model="baseUrlInput" type="url" :disabled="!!busy" spellcheck="false" placeholder="https://你的图片服务地址/v1" /><label for="cover-model">图片模型名称</label><input id="cover-model" v-model="modelInput" :disabled="!!busy" spellcheck="false" placeholder="填写图片服务提供的模型名称" /><div class="field-heading key-heading"><label for="cover-api-key">API 密钥</label><span>{{ clearApiKey ? '保存后清除' : settings?.has_api_key ? '已保存密钥' : '尚无密钥' }}</span></div><input id="cover-api-key" v-model="apiKeyInput" type="password" :disabled="!!busy || clearApiKey" autocomplete="off" spellcheck="false" placeholder="留空保留原密钥；输入新密钥可替换" /><div class="key-actions"><small>密钥仅提交给本机服务，不保存在浏览器。无鉴权服务可填写占位值。</small><button v-if="settings?.has_api_key || clearApiKey" class="text-button danger" :disabled="!!busy" @click="clearApiKey = !clearApiKey; apiKeyInput = ''">{{ clearApiKey ? '取消清除' : '清除已存密钥' }}</button></div><p v-if="clearApiKey" class="clear-key-note">点击保存设置后才会清除密钥，之后需重新配置才能生成封面。</p><div class="settings-footer"><span>{{ settingsDirty ? '设置有未保存修改' : '设置已同步' }}</span><button class="secondary" :disabled="!!busy || !settingsDirty || !baseUrlInput.trim() || !modelInput.trim()" @click="saveSettings"><LoaderCircle v-if="busy === 'settings'" class="spinning" :size="16" /><Check v-else :size="16" />保存图片设置</button></div></template></div></details>
        </template>
        <div v-else-if="running" class="cover-feedback info"><LoaderCircle class="spinning" :size="18" /><span>有一项封面生成任务正在进行。上传或移除当前封面不会取消任务，旧候选可能需要重新生成。</span><button class="text-button" @click="tab = 'ai'">查看任务</button></div>
      </div>
      <footer class="cover-footer"><p>{{ tab === 'upload' ? '选图只在本机预览，保存后才会更换封面。' : '关闭不取消任务；只有采用候选才会更换封面。' }}</p><div><button class="secondary" :disabled="criticalBusy" @click="close">完成并关闭</button><button v-if="tab === 'upload'" class="primary" :disabled="!!busy || loading || !!loadError || !selectedFile || !uploadSize || previewLoading || !!uploadError" @click="uploadCover"><LoaderCircle v-if="busy === 'upload'" class="spinning" :size="17" /><Upload v-else :size="17" />保存上传封面</button><button v-else-if="candidateAsset && !job?.applied" class="primary" :disabled="!canApply" @click="applyCover"><LoaderCircle v-if="busy === 'apply'" class="spinning" :size="17" /><Check v-else :size="17" />采用这张封面</button></div></footer>
    </section>
  </div>
</template>

<style scoped>
.cover-backdrop { position: fixed; z-index: 118; inset: 0; display: grid; place-items: center; padding: 24px; background: rgb(12 16 33 / 53%); backdrop-filter: blur(3px); }
.cover-dialog { display: flex; flex-direction: column; width: min(920px, 100%); max-height: calc(100dvh - 48px); overflow: hidden; background: var(--surface); color: var(--text); border: 1px solid var(--line); border-radius: 17px; box-shadow: var(--shadow); font-size: 1rem; }
.cover-dialog:focus { outline: none; }
.cover-dialog button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; border-radius: 9px; min-height: 42px; padding: 10px 15px; font-size: .9375rem; font-weight: 500; line-height: 1.5; }
.cover-dialog button:focus-visible, .cover-dialog summary:focus-visible { outline: 3px solid var(--accent-ink); outline-offset: 3px; }
.cover-dialog .primary { background: var(--accent); color: #fff; border: 1px solid var(--accent); }
.cover-dialog .primary:hover:not(:disabled) { background: var(--accent-dark); border-color: var(--accent-dark); }
.cover-dialog .secondary { background: var(--surface); color: var(--text); border: 1px solid var(--line); }
.cover-dialog .secondary:hover:not(:disabled) { background: var(--surface-hover); border-color: var(--accent-ink); }
.cover-dialog .text-button { border: 1px solid transparent; background: transparent; color: var(--accent-ink); padding: 6px 3px; min-height: 34px; font-size: .875rem; }
.cover-dialog .text-button:hover:not(:disabled) { background: var(--soft); }
.cover-dialog .icon-button { flex-shrink: 0; width: 35px; min-height: 35px; padding: 6px; border: 1px solid transparent; color: var(--muted); background: transparent; }
.cover-dialog .icon-button:hover:not(:disabled) { background: var(--surface-hover); color: var(--text); }
.cover-dialog .compact { font-size: .875rem; min-height: 36px; padding: 7px 10px; }
.cover-dialog .danger, .error-text { color: var(--error-text) !important; }
.cover-heading { display: flex; align-items: center; gap: 15px; padding: 24px 28px; border-bottom: 1px solid var(--line); flex-shrink: 0; }
.cover-heading-icon { width: 48px; height: 48px; display: grid; place-items: center; border-radius: 13px; background: var(--soft); color: var(--accent-ink); flex-shrink: 0; }
.cover-heading > div { min-width: 0; }
.cover-heading h2 { font-size: 1.4rem; line-height: 1.5; }
.cover-heading p { color: var(--text-secondary); font-size: .9375rem; line-height: 1.8; margin-top: 5px; overflow-wrap: anywhere; }
.cover-heading p span { color: var(--muted); }
.cover-heading > .icon-button { margin-left: auto; align-self: flex-start; }
.cover-body { padding: 23px 28px; overflow: auto; min-height: 0; }
.cover-feedback { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 10px; border-radius: 9px; padding: 13px 16px; margin-bottom: 17px; font-size: .9375rem; line-height: 1.8; }
.cover-feedback > svg { flex-shrink: 0; margin-top: 4px; }
.cover-feedback > span { flex: 1; min-width: 130px; overflow-wrap: anywhere; }
.cover-feedback .icon-button { margin: -4px -6px -4px 0; color: inherit; }
.cover-feedback.info { color: var(--info-text); background: var(--info-bg); }
.cover-feedback.warning { color: var(--warning-text); background: var(--warning-bg); }
.cover-feedback.error { color: var(--error-text); background: var(--error-bg); }
.cover-loading { display: flex; align-items: center; justify-content: center; gap: 11px; padding: 20px 14px; color: var(--text-secondary); font-size: 1rem; }
.cover-tabs { display: flex; gap: 7px; margin-bottom: 20px; padding: 5px; border-radius: 10px; background: var(--surface-soft); border: 1px solid var(--line); }
.cover-tabs button { flex: 1; border: 0; background: transparent; color: var(--text-secondary); }
.cover-tabs button.active { color: var(--accent-ink); background: var(--surface); box-shadow: var(--shadow); }
.cover-preview-grid { display: grid; grid-template-columns: 1fr 1fr; align-items: stretch; gap: 19px; margin-bottom: 24px; }
.cover-preview-card { display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); min-width: 0; overflow: hidden; padding: 17px; }
.preview-heading { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 15px; }
.preview-heading h3 { font-size: 1rem; font-weight: 600; }
.preview-heading > span { font-size: .875rem; color: var(--muted); }
.preview-heading .candidate-status { padding: 3px 7px; border-radius: 5px; background: var(--surface-soft); color: var(--text-secondary); }
.preview-heading .candidate-status.ready { background: var(--info-bg); color: var(--info-text); }
.preview-heading .candidate-status.failed { background: var(--error-bg); color: var(--error-text); }
.cover-image-stage { position: relative; display: flex; align-items: center; justify-content: center; width: min(100%, 225px); aspect-ratio: 2 / 3; margin: 0 auto; background: var(--surface-soft); border-radius: 9px; overflow: hidden; }
.current-cover-image { width: 100%; height: 100%; }
.uploaded-cover-image { display: block; width: 100%; height: 100%; object-fit: contain; object-position: center; border-radius: 8px; }
.upload-stage, .candidate-stage { border: 1px dashed var(--line); }
.cover-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 15px; padding: 20px 17px; text-align: center; color: var(--text-secondary); height: 100%; }
.cover-empty > svg { color: var(--accent-ink); flex-shrink: 0; }
.cover-empty strong { font-size: 1rem; color: var(--text); font-weight: 500; line-height: 1.6; }
.cover-empty p { font-size: .875rem; line-height: 1.85; }
.image-loading { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; background: color-mix(in srgb, var(--surface) 90%, transparent); color: var(--text-secondary); font-size: .9375rem; }
.image-meta { margin-top: 13px; min-height: 25px; text-align: center; color: var(--muted); font-size: .875rem; line-height: 1.8; overflow-wrap: anywhere; }
.current-cover-actions, .upload-actions, .candidate-image-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 11px; margin-top: auto; padding-top: 11px; }
.hidden-file-input { display: none; }
.upload-error { padding: 10px 12px; border-radius: 7px; color: var(--error-text); background: var(--error-bg); margin-top: 13px; font-size: .875rem; line-height: 1.8; }
.cover-job { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 11px; padding: 17px 18px; background: var(--info-bg); color: var(--info-text); border-radius: 10px; margin-bottom: 18px; }
.cover-job > svg { flex-shrink: 0; margin-top: 3px; }
.cover-job > div:not(.job-actions) { flex: 1; min-width: 200px; }
.cover-job strong { font-size: 1rem; font-weight: 500; }
.cover-job p { font-size: .9375rem; line-height: 1.8; margin-top: 5px; overflow-wrap: anywhere; }
.cover-job.job-error { background: var(--error-bg); color: var(--error-text); }
.job-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.previous-instruction { margin-top: 9px; font-size: .875rem; }
.previous-instruction summary { cursor: pointer; }
.previous-instruction p { white-space: pre-wrap; font-size: .875rem; }
.generation-form { padding: 21px; border: 1px solid var(--line); border-radius: 11px; background: var(--surface-soft); }
.field-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 9px; }
.cover-dialog label { color: var(--text); font-size: .875rem; font-weight: 500; }
.field-heading label { margin: 0; }
.field-heading > span, .field-heading label span { font-size: .875rem; color: var(--muted); }
.cover-dialog input, .cover-dialog textarea { background: var(--surface); color: var(--text); border: 1px solid var(--line); font-size: 1rem; line-height: 1.8; }
.cover-dialog input:focus, .cover-dialog textarea:focus { border-color: var(--accent-ink); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-ink) 15%, transparent); }
.generation-footer { display: flex; align-items: flex-end; justify-content: space-between; gap: 18px; margin-top: 14px; }
.generation-footer p { max-width: 400px; color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.generation-footer button { flex-shrink: 0; }
.cover-model-settings { margin-top: 20px; border: 1px solid var(--line); border-radius: 11px; overflow: hidden; background: var(--surface); }
.cover-model-settings > summary { display: flex; align-items: center; gap: 12px; padding: 17px 19px; color: var(--text); font-size: 1rem; cursor: pointer; list-style: none; }
.cover-model-settings > summary::-webkit-details-marker { display: none; }
.cover-model-settings > summary > svg:first-child { color: var(--accent-ink); flex-shrink: 0; }
.cover-model-settings > summary > svg:last-child { margin-left: auto; color: var(--muted); }
.cover-model-settings[open] > summary > svg:last-child { transform: rotate(180deg); }
.cover-model-settings summary small { display: block; margin-top: 4px; font-size: .875rem; color: var(--muted); }
.settings-content { padding: 0 20px 20px; border-top: 1px solid var(--line); }
.settings-explanation { color: var(--text-secondary); font-size: .9375rem; line-height: 1.85; margin: 17px 0; }
.settings-content label { margin-top: 17px; }
.settings-content .key-heading { margin-top: 19px; }
.settings-content .key-heading label { margin: 0; }
.key-actions { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; margin-top: 9px; }
.key-actions small { color: var(--muted); font-size: .875rem; line-height: 1.8; }
.key-actions .text-button { flex-shrink: 0; }
.clear-key-note { color: var(--warning-text); background: var(--warning-bg); border-radius: 7px; padding: 10px 12px; margin-top: 12px; font-size: .875rem; line-height: 1.8; }
.settings-footer { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-top: 19px; }
.settings-footer > span { color: var(--muted); font-size: .875rem; }
.cover-footer { flex-shrink: 0; display: flex; justify-content: space-between; align-items: center; gap: 19px; padding: 19px 28px; border-top: 1px solid var(--line); background: var(--surface-soft); }
.cover-footer p { color: var(--text-secondary); font-size: .875rem; line-height: 1.8; }
.cover-footer > div { display: flex; gap: 10px; flex-shrink: 0; }
.spinning { animation: cover-spin 1.1s linear infinite; }
@keyframes cover-spin { to { transform: rotate(360deg); } }
@media (max-width: 800px) {
  .generation-footer { align-items: flex-start; flex-direction: column; }
  .generation-footer p { max-width: none; }
  .generation-footer button { align-self: flex-end; }
  .cover-footer { flex-wrap: wrap; gap: 12px; }
  .cover-footer > div { margin-left: auto; }
  .job-actions { width: 100%; justify-content: flex-start; margin-left: 30px; }
}
@media (max-width: 580px) {
  .cover-backdrop { padding: 7px; }
  .cover-dialog { max-height: calc(100dvh - 14px); border-radius: 12px; }
  .cover-heading { padding: 19px 16px; gap: 11px; }
  .cover-heading-icon { width: 39px; height: 39px; border-radius: 10px; }
  .cover-heading h2 { font-size: 1.2rem; }
  .cover-body { padding: 18px 13px; }
  .cover-preview-grid { gap: 11px; }
  .cover-preview-card { padding: 12px 9px; }
  .preview-heading { flex-direction: column; align-items: flex-start; gap: 4px; }
  .cover-empty { gap: 9px; padding: 13px 7px; }
  .cover-empty strong { font-size: .9375rem; }
  .cover-empty p { font-size: .875rem; }
  .cover-empty > svg { width: 27px; height: 27px; }
  .upload-actions .secondary { width: 100%; font-size: .875rem; padding: 8px 5px; }
  .current-cover-actions, .candidate-image-actions { gap: 4px; }
  .generation-form { padding: 17px 14px; }
  .generation-footer button { width: 100%; }
  .cover-model-settings > summary { padding: 15px 14px; }
  .settings-content { padding: 0 14px 17px; }
  .key-actions { flex-wrap: wrap; gap: 6px; }
  .cover-footer { padding: 15px; }
  .cover-footer > div { width: 100%; gap: 8px; }
  .cover-footer > div > button { flex: 1; padding: 10px; font-size: .875rem; }
  .job-actions { margin-left: 0; }
}
@media (max-width: 370px) { .cover-preview-grid { grid-template-columns: 1fr; } .cover-image-stage { width: min(100%, 200px); } }
@media (prefers-reduced-motion: reduce) { .spinning { animation-duration: 2.5s; } }
</style>
