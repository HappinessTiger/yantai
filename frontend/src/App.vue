<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  BookOpen, BookOpenText, Library, Plus, Settings2, PanelLeftClose, PanelLeftOpen,
  Sparkles, FileText, ChevronRight, ChevronDown, Check, CheckCheck, Clock3,
  RotateCcw, Download, X, LoaderCircle, CircleAlert, Wifi, HardDrive, PenLine,
  WandSparkles, Copy, History, Square, Users, Feather, Layers3, RefreshCw, Eye,
  KeyRound, ExternalLink, Menu, GitBranch, Palette, Brain, Image as ImageIcon, Pin, ShieldCheck, Bookmark, Search, Activity,
} from 'lucide-vue-next'
import ManuscriptEditor from './components/ManuscriptEditor.vue'
import PlanningWorkspace from './components/PlanningWorkspace.vue'
import AppearanceSettings from './components/AppearanceSettings.vue'
import MemoryWorkspace from './components/MemoryWorkspace.vue'
import RewriteDialog from './components/RewriteDialog.vue'
import CoverDialog from './components/CoverDialog.vue'
import WorkCover from './components/WorkCover.vue'
import ConstraintsDialog from './components/ConstraintsDialog.vue'
import GenerationPreviewDialog from './components/GenerationPreviewDialog.vue'
import ReviewDialog from './components/ReviewDialog.vue'
import ForeshadowingDialog from './components/ForeshadowingDialog.vue'
import WorkSearchDialog from './components/WorkSearchDialog.vue'
import RhythmDialog from './components/RhythmDialog.vue'
import type { WorkSearchHit } from './workSearch'
import type { ReviewJob, ReviewRewriteRequest } from './reviewing'
import type { GenerationPreview, GenerationRequest } from './constraints'
import type { CoverState } from './covers'
import type { RewriteJob, RewriteSelection } from './rewriting'
import { api, ApiError, json } from './api'
import type { Candidate, Chapter, Job, Revision, Settings, Work } from './api'

type View = 'library' | 'editor' | 'planning' | 'memory'
type SaveStatus = 'saved' | 'dirty' | 'saving' | 'error' | 'conflict'
interface LocalDraft { workId: string; chapterId: string; content: string; title: string; baseVersion: number; savedAt: string }

const works = ref<Work[]>([])
const settings = ref<Settings>({ base_url: '', model: '', has_api_key: false })
const view = ref<View>('library')
const selectedWorkId = ref('')
const selectedChapterId = ref('')
const content = ref('')
const chapterTitle = ref('')
const loading = ref(true)
const loadError = ref('')
const actionBusy = ref('')
const mobileSidebar = ref(false)
const sidebarCollapsed = ref(false)
const inspectorTab = ref<'materials' | 'assistant'>('materials')
const saveStatus = ref<SaveStatus>('saved')
const saveMessage = ref('所有修改已保存')
const recoveryMessage = ref('')
const storageWarning = ref('')
const composing = ref(false)
const serverConflict = ref<Chapter | null>(null)
const conflictOpen = ref(false)
const job = ref<Job | null>(null)
const jobPollError = ref('')
const candidate = ref<Candidate | null>(null)
const candidateOpen = ref(false)
const instruction = ref('')
const toast = ref<{ message: string; kind: 'success' | 'error' | 'info' } | null>(null)
const newWorkOpen = ref(false)
const newWorkMode = ref<'plan' | 'chapter'>('plan')
const newIdea = ref('')
const newGenre = ref('通用')
const newTargetWords = ref(2000)
const newWorkError = ref('')
const settingsOpen = ref(false)
const appearanceOpen = ref(false)
const coverWorkId = ref('')
const constraintsWorkId = ref('')
const constraintEntryId = ref('')
const generationPreview = ref<GenerationPreview | null>(null)
const previewRequest = ref<GenerationRequest | null>(null)
const previewError = ref('')
const settingsBase = ref('')
const settingsModel = ref('')
const settingsKey = ref('')
const clearKey = ref(false)
const settingsMessage = ref('')
const settingsMessageOk = ref(false)
const historyOpen = ref(false)
const revisions = ref<Revision[]>([])
const selectedRevision = ref<Revision | null>(null)
const historyLoading = ref(false)
const historyError = ref('')
const planningRef = ref<InstanceType<typeof PlanningWorkspace> | null>(null)
const memoryRef = ref<InstanceType<typeof MemoryWorkspace> | null>(null)
const memoryChapterId = ref('')
const manuscriptRef = ref<InstanceType<typeof ManuscriptEditor> | null>(null)
const chapterTitleInput = ref<HTMLInputElement | null>(null)
const rewriteOpen = ref(false)
const reviewOpen = ref(false)
const foreshadowingOpen = ref(false)
const initialThreadId = ref('')
const workSearchOpen = ref(false)
const rhythmOpen = ref(false)
const rewriteInitialInstruction = ref('')
const rewriteSelection = ref<RewriteSelection | null>(null)
const activeSelection = ref<RewriteSelection | null>(null)
const planningAutoGenerate = ref(false)

let saveTimer: ReturnType<typeof setTimeout> | undefined
let toastTimer: ReturnType<typeof setTimeout> | undefined
let pollTimer: ReturnType<typeof setTimeout> | undefined
let pendingSave: Promise<void> | null = null
let compositionWaiters: (() => void)[] = []
let alive = true

const currentWork = computed(() => works.value.find((item) => item.id === selectedWorkId.value) ?? null)
const coverWork = computed(() => works.value.find((item) => item.id === coverWorkId.value) ?? null)
const constraintsWork = computed(() => works.value.find((item) => item.id === constraintsWorkId.value) ?? null)
const currentChapter = computed(() => currentWork.value?.chapters.find((item) => item.id === selectedChapterId.value) ?? null)
const dirty = computed(() => !!currentChapter.value && (content.value !== currentChapter.value.content || chapterTitle.value !== currentChapter.value.title))
const wordCount = computed(() => Array.from(content.value.replace(/\s/g, '')).length)
const totalWords = computed(() => works.value.reduce((total, work) => total + work.chapters.reduce((count, item) => count + Array.from(item.content.replace(/\s/g, '')).length, 0), 0))
const totalChapters = computed(() => works.value.reduce((sum, work) => sum + work.chapters.length, 0))
const running = computed(() => !!job.value && ['queued', 'running'].includes(job.value.status))
const currentJob = computed(() => job.value?.work_id === currentWork.value?.id ? job.value : null)
const configured = computed(() => !!settings.value.base_url && !!settings.value.model && settings.value.has_api_key)
const confirmed = computed(() => !!currentChapter.value?.confirmed_revision_id && !currentChapter.value.has_unconfirmed_changes && !dirty.value)
const canApplyCandidate = computed(() => !!candidate.value && !!currentChapter.value && candidate.value.chapter_id === currentChapter.value.id && candidate.value.base_draft_version === currentChapter.value.draft_version && !dirty.value && !serverConflict.value)
const pendingCandidateInWork = computed(() => !!candidate.value && !!currentWork.value?.chapters.some((chapter) => chapter.id === candidate.value?.chapter_id))
const sortedChapters = computed(() => [...(currentWork.value?.chapters ?? [])].sort((a, b) => a.number - b.number))
const editorLocked = computed(() => actionBusy.value === 'apply-rewrite' || actionBusy.value === 'open-search-result')
const canApplyRewrite = computed(() => view.value === 'editor' && !dirty.value && !serverConflict.value && !composing.value && !actionBusy.value)

function notify(message: string, kind: 'success' | 'error' | 'info' = 'success') {
  toast.value = { message, kind }
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = null }, kind === 'error' ? 8500 : 4500)
}

function errorMessage(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function workWords(work: Work): string { return work.chapters.reduce((sum, item) => sum + Array.from(item.content.replace(/\s/g, '')).length, 0).toLocaleString() }
function localKey(chapterId: string): string { return `yantai:draft:${chapterId}` }
function persistLocal() {
  const chapter = currentChapter.value
  if (!chapter) return
  const draft: LocalDraft = { workId: chapter.work_id, chapterId: chapter.id, content: content.value, title: chapterTitle.value, baseVersion: chapter.draft_version, savedAt: new Date().toISOString() }
  try { localStorage.setItem(localKey(chapter.id), JSON.stringify(draft)); storageWarning.value = '' }
  catch { storageWarning.value = '浏览器暂存不可用，请保持页面打开并确认保存成功。' }
}
function removeLocal(chapterId: string) { try { localStorage.removeItem(localKey(chapterId)) } catch { /* Server-saved content remains safe. */ } }
function getLocal(chapterId: string): LocalDraft | null {
  try {
    const raw = localStorage.getItem(localKey(chapterId))
    if (!raw) return null
    const data: unknown = JSON.parse(raw)
    if (typeof data !== 'object' || data === null) return null
    const item = data as Partial<LocalDraft>
    return typeof item.content === 'string' && typeof item.title === 'string' && typeof item.baseVersion === 'number' && item.chapterId === chapterId ? item as LocalDraft : null
  } catch { return null }
}

function updateChapter(chapter: Chapter) {
  const work = works.value.find((item) => item.id === chapter.work_id)
  if (!work) return
  const index = work.chapters.findIndex((item) => item.id === chapter.id)
  if (index >= 0) work.chapters[index] = chapter
  else work.chapters.push(chapter)
  if (chapter.updated_at > work.updated_at) work.updated_at = chapter.updated_at
}

function newerChapter(known: Chapter, incoming: Chapter): Chapter {
  if (known.draft_version !== incoming.draft_version) {
    return known.draft_version > incoming.draft_version ? known : incoming
  }
  // Confirmation does not increase draft_version. Within the same draft,
  // confirmation is monotonic, so a late pre-confirmation GET cannot undo it.
  const knownConfirmed = !!known.confirmed_revision_id && !known.has_unconfirmed_changes
  const incomingConfirmed = !!incoming.confirmed_revision_id && !incoming.has_unconfirmed_changes
  if (knownConfirmed !== incomingConfirmed) return knownConfirmed ? known : incoming
  return known.updated_at > incoming.updated_at ? known : incoming
}

function mergeWorkSnapshot(incoming: Work): Work {
  const index = works.value.findIndex((work) => work.id === incoming.id)
  if (index < 0) { works.value.unshift(incoming); return incoming }
  const knownWork = works.value[index]!
  const knownChapters = new Map(knownWork.chapters.map((chapter) => [chapter.id, chapter]))
  const chapters = incoming.chapters.map((chapter) => {
    const known = knownChapters.get(chapter.id)
    knownChapters.delete(chapter.id)
    return known ? newerChapter(known, chapter) : chapter
  })
  chapters.push(...knownChapters.values())
  const metadata = knownWork.updated_at > incoming.updated_at ? knownWork : incoming
  const coverMetadata = (knownWork.cover_version ?? 0) > (incoming.cover_version ?? 0) ? knownWork : incoming
  const merged = { ...metadata, chapters, cover: coverMetadata.cover, cover_version: coverMetadata.cover_version,
    source: knownWork.source === 'ai' ? knownWork.source : metadata.source }
  works.value[index] = merged
  return merged
}

function openCover(work: Work) { coverWorkId.value = work.id }
function openConstraints() {
  if (!currentWork.value || actionBusy.value) return
  constraintEntryId.value = ''
  constraintsWorkId.value = currentWork.value.id
  mobileSidebar.value = false
}
function onCoverUpdated(state: CoverState) {
  const index = works.value.findIndex(work => work.id === state.work_id)
  if (index < 0) return
  const known = works.value[index]!
  if (state.version < (known.cover_version ?? 0)) return
  // Covers have their own version. Do not reload or overwrite any manuscript buffer.
  works.value[index] = { ...known, cover_version: state.version, cover: state.cover,
    source: state.job ? 'ai' : known.source }
}

function onPlanningWorkUpdated(work: Work) {
  const wasDirty = dirty.value || !!serverConflict.value
  const previousVersion = currentChapter.value?.draft_version
  const merged = mergeWorkSnapshot(work)
  if (selectedWorkId.value !== work.id) return
  const chapter = merged.chapters.find((item) => item.id === selectedChapterId.value)
  if (!chapter) return
  if (wasDirty) {
    if (previousVersion !== chapter.draft_version || serverConflict.value) {
      serverConflict.value = chapter
      saveStatus.value = 'conflict'
      saveMessage.value = '本机正文已保留，请与服务器新版本对比'
    }
    return
  }
  loadChapter(chapter)
}

function loadChapter(chapter: Chapter) {
  clearTimeout(saveTimer)
  selectedChapterId.value = chapter.id
  activeSelection.value = null
  content.value = chapter.content
  chapterTitle.value = chapter.title
  serverConflict.value = null
  recoveryMessage.value = ''
  saveStatus.value = 'saved'
  saveMessage.value = '所有修改已保存'
  const cached = getLocal(chapter.id)
  if (cached && (cached.content !== chapter.content || cached.title !== chapter.title)) {
    content.value = cached.content
    chapterTitle.value = cached.title
    if (cached.baseVersion === chapter.draft_version) {
      recoveryMessage.value = '已恢复本机尚未保存的修改，正在保存。'
      saveStatus.value = 'dirty'
      scheduleSave()
    } else {
      serverConflict.value = chapter
      saveStatus.value = 'conflict'
      saveMessage.value = '本机恢复稿与服务器版本不同，请对比后选择'
      recoveryMessage.value = '已保留本机恢复稿。服务器上有更新版本，尚未覆盖任何内容。'
    }
  } else if (cached) removeLocal(chapter.id)
}

async function initialize() {
  loading.value = true
  loadError.value = ''
  const results = await Promise.allSettled([api<{ works: Work[] }>('/works'), api<Settings>('/settings')])
  const [workResult, settingsResult] = results
  if (workResult.status === 'fulfilled') works.value = workResult.value.works
  else loadError.value = errorMessage(workResult.reason)
  if (settingsResult.status === 'fulfilled') settings.value = settingsResult.value
  else if (!loadError.value) loadError.value = errorMessage(settingsResult.reason)
  loading.value = false
  try {
    const savedJob = localStorage.getItem('yantai:active-job')
    if (savedJob) await pollJob(savedJob)
  } catch { /* A fresh page remains usable if storage is disabled. */ }
}

function scheduleSave() {
  clearTimeout(saveTimer)
  if (!dirty.value || composing.value || serverConflict.value) return
  saveTimer = setTimeout(() => { void flushSave().catch(() => undefined) }, 750)
}
function onEdit(value: string) {
  content.value = value
  persistLocal()
  if (!serverConflict.value) { saveStatus.value = dirty.value ? 'dirty' : 'saved'; saveMessage.value = dirty.value ? '等待保存…' : '所有修改已保存' }
  scheduleSave()
}
function onTitleEdit(event: Event) {
  chapterTitle.value = (event.target as HTMLInputElement).value
  persistLocal()
  if (!serverConflict.value) { saveStatus.value = 'dirty'; saveMessage.value = '等待保存…' }
  scheduleSave()
}
function onComposition(active: boolean) {
  composing.value = active
  if (!active) {
    // Tiptap publishes its final input transaction before the next microtask.
    void nextTick().then(() => { compositionWaiters.splice(0).forEach((resolve) => resolve()); scheduleSave() })
  }
}

async function saveLoop() {
  while (dirty.value && currentChapter.value) {
    if (serverConflict.value) { conflictOpen.value = true; throw new Error('请先处理版本差异，再继续操作。') }
    const chapter = currentChapter.value
    const snapshot = { content: content.value, title: chapterTitle.value, expected_version: chapter.draft_version }
    saveStatus.value = 'saving'
    saveMessage.value = '正在保存…'
    try {
      const saved = await api<Chapter>(`/chapters/${chapter.id}`, json('PATCH', snapshot))
      updateChapter(saved)
      if (dirty.value) persistLocal()
      else removeLocal(chapter.id)
    } catch (error) {
      persistLocal()
      if (error instanceof ApiError && error.status === 409) {
        saveStatus.value = 'conflict'
        saveMessage.value = '有更新版本，请对比后保存'
        try {
          const latest = await api<Work>(`/works/${chapter.work_id}`)
          serverConflict.value = latest.chapters.find((item) => item.id === chapter.id) ?? null
        } catch { /* Keep local text and original conflict message. */ }
        conflictOpen.value = true
      } else {
        saveStatus.value = 'error'
        saveMessage.value = errorMessage(error)
      }
      throw error
    }
  }
  if (!serverConflict.value) { saveStatus.value = 'saved'; saveMessage.value = '所有修改已保存' }
}

async function flushSave() {
  clearTimeout(saveTimer)
  if (composing.value) await new Promise<void>((resolve) => compositionWaiters.push(resolve))
  await nextTick()
  if (pendingSave) await pendingSave
  if (!dirty.value) return
  const task = saveLoop()
  pendingSave = task
  try { await task } finally { if (pendingSave === task) pendingSave = null }
}

async function safeAction(name: string, action: () => Promise<void>) {
  if (actionBusy.value) return
  actionBusy.value = name
  try { await action() } catch (error) { notify(errorMessage(error), 'error') }
  finally { actionBusy.value = '' }
}

async function saveBeforeNavigation() {
  if (view.value === 'memory' && memoryRef.value) {
    if (!await memoryRef.value.beforeLeave()) throw new Error('已留在作品记忆，继续处理当前修改。')
    if (currentWork.value) await refreshWork(currentWork.value.id)
  }
  if (view.value === 'planning' && planningRef.value) await planningRef.value.saveBeforeLeave()
  await flushSave()
}

async function openNewWork() {
  await safeAction('new-work', async () => {
    await saveBeforeNavigation()
    newWorkMode.value = 'plan'
    newWorkError.value = ''
    newWorkOpen.value = true
    mobileSidebar.value = false
  })
}

async function openPlanning() {
  if (!currentWork.value) return
  if (view.value === 'planning') { mobileSidebar.value = false; return }
  await safeAction('planning', async () => {
    await saveBeforeNavigation()
    planningAutoGenerate.value = false
    view.value = 'planning'
    mobileSidebar.value = false
  })
}

async function openMemory() {
  if (!currentWork.value || view.value === 'memory') { mobileSidebar.value = false; return }
  await safeAction('memory', async () => {
    await saveBeforeNavigation()
    memoryChapterId.value = ''
    planningAutoGenerate.value = false
    view.value = 'memory'
    mobileSidebar.value = false
  })
}

async function leavePlanning(preserve = false) {
  await safeAction('leave-planning', async () => {
    if (!preserve) await saveBeforeNavigation()
    planningAutoGenerate.value = false
    view.value = 'editor'
    mobileSidebar.value = false
    if (!currentChapter.value && currentWork.value?.chapters[0]) loadChapter(currentWork.value.chapters[0])
  })
}

async function returnFromMemory(chapterId: string) {
  await safeAction('leave-memory', async () => {
    await saveBeforeNavigation()
    if (!currentWork.value) return
    const chapter = currentWork.value?.chapters.find((item) => item.id === chapterId)
    if (chapter) loadChapter(chapter)
    view.value = 'editor'
    mobileSidebar.value = false
  })
}

async function writeFromPlanning() {
  await safeAction('planning-write', async () => {
    await saveBeforeNavigation()
    const work = currentWork.value
    if (!work) return
    const firstChapter = [...work.chapters].sort((a, b) => a.number - b.number)[0]
    const shouldGenerateFirst = firstChapter?.number === 1 && !firstChapter.content.trim() && configured.value && !running.value
    const chapter = shouldGenerateFirst ? firstChapter : currentChapter.value ?? firstChapter
    planningAutoGenerate.value = false
    view.value = 'editor'
    mobileSidebar.value = false
    if (chapter) loadChapter(chapter)
    if (shouldGenerateFirst && !content.value.trim()) await beginGeneration('first')
  })
}

async function openWork(work: Work, chapterId?: string) {
  await safeAction('open', async () => {
    await saveBeforeNavigation()
    const latestWork = works.value.find((item) => item.id === work.id) ?? work
    selectedWorkId.value = latestWork.id
    view.value = 'editor'
    mobileSidebar.value = false
    const chapter = latestWork.chapters.find((item) => item.id === chapterId) ?? [...latestWork.chapters].sort((a, b) => a.number - b.number)[0]
    if (chapter) loadChapter(chapter)
    instruction.value = ''
  })
}

async function switchChapter(chapter: Chapter) {
  if (chapter.id === selectedChapterId.value) return
  await safeAction('switch', async () => {
    await flushSave()
    const latest = currentWork.value?.chapters.find((item) => item.id === chapter.id)
    if (latest) loadChapter(latest)
  })
}

async function goLibrary() {
  await safeAction('library', async () => { await saveBeforeNavigation(); planningAutoGenerate.value = false; view.value = 'library'; mobileSidebar.value = false })
}

function openSettings() {
  settingsBase.value = settings.value.base_url
  settingsModel.value = settings.value.model
  settingsKey.value = ''
  clearKey.value = false
  settingsMessage.value = ''
  settingsOpen.value = true
  mobileSidebar.value = false
}
function closeSettings() { settingsOpen.value = false; settingsKey.value = ''; clearKey.value = false }
async function storeSettings() {
  const payload: { base_url: string; model: string; api_key?: string } = { base_url: settingsBase.value.trim(), model: settingsModel.value.trim() }
  if (settingsKey.value.trim()) payload.api_key = settingsKey.value.trim()
  else if (clearKey.value) payload.api_key = ''
  settings.value = await api<Settings>('/settings', json('PUT', payload))
  settingsKey.value = ''
  clearKey.value = false
}
async function saveSettings(test = false) {
  await safeAction(test ? 'test-settings' : 'save-settings', async () => {
    settingsMessage.value = ''
    try {
      await storeSettings()
      if (test) {
        const result = await api<{ ok: boolean; message: string }>('/settings/test', json('POST'))
        settingsMessage.value = result.message
        settingsMessageOk.value = result.ok
      } else {
        settingsMessage.value = '模型配置已保存在本机。'
        settingsMessageOk.value = true
        notify('模型配置已保存')
      }
    } catch (error) { settingsMessage.value = errorMessage(error); settingsMessageOk.value = false; throw error }
  })
}
function needModel(): boolean {
  if (configured.value) return true
  openSettings()
  notify('先连接模型服务，即可在这里生成小说。也可以先打开示例体验编辑。', 'info')
  return false
}

async function createWork() {
  if (!newIdea.value.trim()) { newWorkError.value = '写下故事想法或粘贴完整纲要，就可以开始。'; return }
  if (!needModel()) return
  const submittedMode = newWorkMode.value
  await safeAction('create', async () => {
    newWorkError.value = ''
    try {
      await saveBeforeNavigation()
      const work = await api<Work>('/works', json('POST', { idea: newIdea.value.trim(), genre: newGenre.value, target_words: Number(newTargetWords.value) }))
      works.value.unshift(work)
      selectedWorkId.value = work.id
      loadChapter(work.chapters[0]!)
      newWorkOpen.value = false
      newIdea.value = ''
      if (submittedMode === 'plan') {
        planningAutoGenerate.value = true
        view.value = 'planning'
      } else {
        planningAutoGenerate.value = false
        view.value = 'editor'
        await beginGeneration('first')
      }
    } catch (error) { newWorkError.value = errorMessage(error); throw error }
  })
}

async function createDemo() {
  await safeAction('demo', async () => {
    await saveBeforeNavigation()
    const work = await api<Work>('/works/demo', json('POST'))
    works.value.unshift(work)
    selectedWorkId.value = work.id
    view.value = 'editor'
    loadChapter(work.chapters[0]!)
    newWorkOpen.value = false
    notify('已打开示例作品。本次未调用 AI，可以直接修改正文。', 'info')
  })
}

async function refreshWork(workId: string, targetChapterId?: string) {
  const requestedFromChapter = selectedChapterId.value
  const latest = await api<Work>(`/works/${workId}`)
  // Read state after the request. The writer may have kept typing or switched
  // chapters while the server was responding.
  const oldChapterId = selectedChapterId.value
  const hadDirty = dirty.value || !!serverConflict.value
  const localContent = content.value
  const localTitle = chapterTitle.value
  const oldVersion = currentChapter.value?.draft_version
  const merged = mergeWorkSnapshot(latest)
  if (selectedWorkId.value !== workId) return
  const mayNavigate = targetChapterId && requestedFromChapter === oldChapterId && !hadDirty
  const target = merged.chapters.find((chapter) => chapter.id === (mayNavigate ? targetChapterId : oldChapterId))
  if (!target) return
  if (hadDirty && target.id === oldChapterId && (localContent !== target.content || localTitle !== target.title)) {
    content.value = localContent
    chapterTitle.value = localTitle
    if (oldVersion !== target.draft_version || serverConflict.value) {
      serverConflict.value = target
      saveStatus.value = 'conflict'
      saveMessage.value = '已保留本机输入，请与新的服务器稿对比'
      // The prior base version stays in the browser recovery record.
    } else {
      saveStatus.value = 'dirty'
      saveMessage.value = '等待保存…'
      scheduleSave()
    }
  } else loadChapter(target)
}

async function beginGeneration(operation: 'first' | 'regenerate' | 'next') {
  if (!currentWork.value || !currentChapter.value || running.value) return
  await flushSave()
  await submitGeneration({ work_id: currentWork.value.id, operation, chapter_id: currentChapter.value.id, instruction: instruction.value.trim() })
}

async function submitGeneration(request: GenerationRequest) {
  const result = await api<Job>('/generations', json('POST', request))
  job.value = result
  candidate.value = null
  jobPollError.value = ''
  try { localStorage.setItem('yantai:active-job', result.id) } catch { /* Polling still works for this session. */ }
  // Poll even if the first work refresh fails after a job was successfully started.
  schedulePoll(result.id)
  inspectorTab.value = 'assistant'
  try { await refreshWork(result.work_id, result.chapter_id) }
  catch (error) { notify(`生成任务已开始，作品刷新失败：${errorMessage(error)}`, 'info') }
}

async function generate(operation: 'first' | 'regenerate' | 'next') {
  if (!needModel()) return
  await safeAction('generate', () => beginGeneration(operation))
}

async function openGenerationPreview(operation: GenerationRequest['operation']) {
  if (!currentWork.value || !currentChapter.value || running.value) return
  await safeAction('preview', async () => {
    await flushSave()
    if (serverConflict.value) throw new Error('请先处理正文版本冲突，再查看生成资料。')
    const request: GenerationRequest = { work_id: currentWork.value!.id, operation, chapter_id: currentChapter.value!.id, instruction: instruction.value.trim() }
    const result = await api<GenerationPreview>('/generation-preview', json('POST', request))
    if (!alive || currentWork.value?.id !== request.work_id || currentChapter.value?.id !== request.chapter_id) return
    previewRequest.value = request
    generationPreview.value = result
    previewError.value = ''
  })
}

function closeGenerationPreview() {
  if (actionBusy.value) return
  generationPreview.value = null
  previewRequest.value = null
  previewError.value = ''
}

async function refreshGenerationPreview() {
  const request = previewRequest.value
  if (!request || running.value) return
  if (currentWork.value?.id !== request.work_id || currentChapter.value?.id !== request.chapter_id) {
    previewError.value = '当前作品或章节已切换，请关闭此预览并重新打开。'
    return
  }
  await safeAction('preview-refresh', async () => {
    try {
      await flushSave()
      if (serverConflict.value) throw new Error('请先处理正文版本冲突，再查看生成资料。')
      const result = await api<GenerationPreview>('/generation-preview', json('POST', request))
      if (!alive || previewRequest.value !== request) return
      generationPreview.value = result
      previewError.value = ''
    } catch (error) { previewError.value = errorMessage(error) }
  })
}

async function generateFromPreview() {
  const request = previewRequest.value
  const preview = generationPreview.value
  if (!request || !preview || running.value || actionBusy.value) return
  if (currentWork.value?.id !== request.work_id || currentChapter.value?.id !== request.chapter_id) {
    previewError.value = '当前作品或章节已切换，请关闭此预览并重新打开。'
    return
  }
  if (!configured.value) { closeGenerationPreview(); openSettings(); return }
  await safeAction('preview-generate', async () => {
    try {
      await flushSave()
      if (serverConflict.value) throw new Error('请先处理正文版本冲突，再开始生成。')
      await submitGeneration({ ...request, context_token: preview.context_token })
      generationPreview.value = null
      previewRequest.value = null
      previewError.value = ''
    } catch (error) { previewError.value = errorMessage(error) }
  })
}

function schedulePoll(id: string) {
  clearTimeout(pollTimer)
  if (alive) pollTimer = setTimeout(() => { void pollJob(id) }, 1000)
}

async function pollJob(id: string) {
  try {
    const result = await api<Job>(`/jobs/${id}`)
    if (!alive) return
    job.value = result
    jobPollError.value = ''
    if (['queued', 'running'].includes(result.status)) { schedulePoll(id); return }
    if (result.status !== 'completed' || result.applied || !result.candidate_id) {
      try { localStorage.removeItem('yantai:active-job') } catch { /* No effect on persisted server result. */ }
    }
    if (result.status === 'completed') {
      await refreshWork(result.work_id)
      if (result.candidate_id && !result.applied) {
        candidate.value = await api<Candidate>(`/candidates/${result.candidate_id}`)
        notify('新版本已生成，当前正文保持不变。请对比后决定是否采用。', 'info')
      } else notify('章节已生成，现在可以直接审核修改。')
    } else if (result.status === 'failed' || result.status === 'interrupted') {
      notify(result.error || result.message || '生成未完成，当前正文已保留。', 'error')
    } else notify('生成已取消，当前正文已保留。', 'info')
  } catch (error) {
    jobPollError.value = errorMessage(error)
    if (error instanceof ApiError && error.status === 404) {
      try { localStorage.removeItem('yantai:active-job') } catch { /* No stored session. */ }
      return
    }
    schedulePoll(id)
  }
}

function generationForCurrentChapter(): 'first' | 'regenerate' {
  return currentChapter.value?.number === 1 && !content.value.trim() ? 'first' : 'regenerate'
}

async function cancelGeneration() {
  if (!job.value) return
  await safeAction('cancel', async () => {
    const result = await api<Job>(`/jobs/${job.value!.id}/cancel`, json('POST'))
    job.value = result
    clearTimeout(pollTimer)
    if (result.status === 'cancelled') {
      try { localStorage.removeItem('yantai:active-job') } catch { /* Local tracking only. */ }
      notify('生成已取消，已有正文保持不变。', 'info')
    } else if (['queued', 'running'].includes(result.status)) {
      schedulePoll(result.id)
    } else {
      await pollJob(result.id)
    }
  })
}

async function confirmChapter(andContinue = false) {
  if (!currentChapter.value) return
  if (andContinue && !needModel()) return
  await safeAction('confirm', async () => {
    await flushSave()
    if (!content.value.trim()) throw new Error('本章还没有正文，请先写下内容或生成首章。')
    const saved = await api<Chapter>(`/chapters/${currentChapter.value!.id}/confirm`, json('POST', { expected_version: currentChapter.value!.draft_version }))
    updateChapter(saved)
    notify('本章已确认。可进入作品记忆整理本章事实，审核保存后用于后续生成。')
    if (andContinue) await beginGeneration('next')
  })
}

async function openHistory() {
  if (!currentChapter.value) return
  await safeAction('history', async () => {
    await flushSave()
    historyOpen.value = true
    historyLoading.value = true
    historyError.value = ''
    selectedRevision.value = null
    try {
      const result = await api<{ revisions: Revision[] }>(`/chapters/${currentChapter.value!.id}/revisions`)
      revisions.value = result.revisions
      selectedRevision.value = result.revisions[0] ?? null
    } catch (error) { historyError.value = errorMessage(error) }
    finally { historyLoading.value = false }
  })
}

async function restoreRevision() {
  if (!selectedRevision.value || !currentChapter.value) return
  await safeAction('restore', async () => {
    await flushSave()
    const restored = await api<Chapter>(`/chapters/${currentChapter.value!.id}/restore`, json('POST', { revision_id: selectedRevision.value!.id, expected_version: currentChapter.value!.draft_version }))
    updateChapter(restored)
    removeLocal(restored.id)
    loadChapter(restored)
    historyOpen.value = false
    notify('已恢复为新的待审稿，原有历史仍然保留。')
  })
}

async function applyCandidate() {
  if (!candidate.value || !currentChapter.value) return
  await safeAction('apply', async () => {
    await flushSave()
    const applied = await api<Chapter>(`/candidates/${candidate.value!.id}/apply`, json('POST', { expected_version: currentChapter.value!.draft_version }))
    updateChapter(applied)
    removeLocal(applied.id)
    loadChapter(applied)
    candidateOpen.value = false
    candidate.value = null
    try { localStorage.removeItem('yantai:active-job') } catch { /* Local tracking only. */ }
    notify('已采用新版本。修改完成后，请确认本章。')
  })
}

async function openRewrite() {
  if (!currentChapter.value || view.value !== 'editor') return
  await safeAction('open-rewrite', async () => {
    if (composing.value) throw new Error('请先完成当前输入，再选择要改写的文字。')
    const selected = manuscriptRef.value?.getSelection() ?? null
    await flushSave()
    if (selected && (selected.chapterId !== currentChapter.value?.id || selected.content !== content.value)) {
      throw new Error('保存期间正文发生了变化，请重新选中文字后打开局部改写。')
    }
    rewriteSelection.value = selected ? { ...selected } : null
    rewriteInitialInstruction.value = ''
    rewriteOpen.value = true
  })
}

async function openReview() {
  if (!currentChapter.value || view.value !== 'editor') return
  await safeAction('open-review', async () => {
    await flushSave()
    if (serverConflict.value) throw new Error('请先处理正文版本冲突，再打开审稿。')
    reviewOpen.value = true
  })
}

async function openForeshadowing() {
  await safeAction('open-foreshadowing', async () => {
    if (!serverConflict.value) await flushSave()
    if (alive && currentWork.value && view.value === 'editor') {
      initialThreadId.value = ''
      foreshadowingOpen.value = true
    }
  })
}

async function openWorkSearch() {
  await safeAction('open-search', async () => {
    if (!serverConflict.value) await flushSave()
    if (alive && currentWork.value && view.value === 'editor') workSearchOpen.value = true
  })
}

async function openRhythm() {
  await safeAction('open-rhythm', async () => {
    if (!serverConflict.value) await flushSave()
    if (alive && currentWork.value && view.value === 'editor') rhythmOpen.value = true
  })
}

async function openRhythmChapter(id: string) {
  const work = currentWork.value
  if (!work || !rhythmOpen.value || actionBusy.value || composing.value || serverConflict.value) {
    throw new Error('请完成当前编辑，再打开章节。')
  }
  actionBusy.value = 'open-rhythm-chapter'
  try {
    await flushSave()
    const incoming = await api<Chapter>(`/works/${work.id}/chapters/${id}`)
    if (!alive) return
    if (currentWork.value?.id !== work.id || view.value !== 'editor' || dirty.value || composing.value || serverConflict.value) {
      throw new Error('编辑状态已变化，请处理当前编辑后重试。')
    }
    const known = currentWork.value.chapters.find(chapter => chapter.id === id)
    const chapter = known ? newerChapter(known, incoming) : incoming
    updateChapter(chapter)
    if (selectedChapterId.value !== chapter.id || chapterTitle.value !== chapter.title || content.value !== chapter.content) loadChapter(chapter)
    rhythmOpen.value = false
    await nextTick()
    chapterTitleInput.value?.focus()
  } finally { actionBusy.value = '' }
}

async function openSearchResult(hit: WorkSearchHit) {
  const work = currentWork.value
  if (!work || !workSearchOpen.value || view.value !== 'editor' || actionBusy.value || composing.value) {
    throw new Error('请完成当前操作后再打开搜索结果。')
  }
  actionBusy.value = 'open-search-result'
  try {
    if (hit.kind === 'manuscript' || hit.kind === 'memory' || hit.kind === 'outline') await flushSave()
    if (hit.kind !== 'manuscript') {
      workSearchOpen.value = false
      await nextTick()
      if (hit.kind === 'outline') {
        planningAutoGenerate.value = false
        view.value = 'planning'
      } else if (hit.kind === 'memory') {
        memoryChapterId.value = hit.target_id
        view.value = 'memory'
      } else if (hit.kind === 'constraints') {
        constraintEntryId.value = hit.target_id
        constraintsWorkId.value = work.id
      } else {
        initialThreadId.value = hit.target_id
        foreshadowingOpen.value = true
      }
      return
    }

    const incoming = await api<Chapter>(`/works/${work.id}/chapters/${hit.target_id}`)
    if (!alive) return
    if (currentWork.value?.id !== work.id || view.value !== 'editor' || dirty.value || composing.value || serverConflict.value) {
      throw new Error('编辑状态已变化，请处理当前编辑后再定位。')
    }
    const known = currentWork.value.chapters.find(chapter => chapter.id === hit.target_id)
    const chapter = known ? newerChapter(known, incoming) : incoming
    const characters = Array.from(chapter[hit.target_field])
    if (chapter.work_id !== work.id || chapter.draft_version !== hit.version
      || characters.slice(hit.start, hit.end).join('') !== hit.match) {
      throw new Error('对应章节已更新，请重新搜索以获取新位置。')
    }
    updateChapter(chapter)
    if (selectedChapterId.value !== chapter.id || chapterTitle.value !== chapter.title || content.value !== chapter.content) loadChapter(chapter)
    workSearchOpen.value = false
    actionBusy.value = ''
    await nextTick()
    if (dirty.value || serverConflict.value || composing.value) {
      notify('已打开章节并保留本机编辑。保存后可重新搜索定位。', 'info')
    } else if (hit.target_field === 'title' && chapterTitleInput.value?.value === chapter.title) {
      const from = characters.slice(0, hit.start).join('').length
      chapterTitleInput.value.focus()
      chapterTitleInput.value.setSelectionRange(from, from + hit.match.length)
    } else if (hit.target_field !== 'content' || !manuscriptRef.value?.selectQuote(hit.start, hit.end, hit.match)) {
      notify('已打开章节，可以按搜索结果中的原句查找。', 'info')
    }
  } finally { actionBusy.value = '' }
}

function markReviewStarted(workId: string) {
  const work = works.value.find(item => item.id === workId)
  if (work) work.source = 'ai'
}

async function useReviewIssue(request: ReviewRewriteRequest, rewrite: boolean) {
  if (!reviewOpen.value) return
  await safeAction(rewrite ? 'review-rewrite' : 'review-locate', async () => {
    await flushSave()
    const chapter = currentChapter.value
    if (!chapter || chapter.id !== request.chapterId || chapter.draft_version !== request.baseVersion || serverConflict.value || dirty.value || composing.value) {
      throw new Error('正文已变化，请重新审稿后再处理这个问题。')
    }
    const report = await api<ReviewJob>(`/reviews/${request.jobId}`)
    if (!alive || !reviewOpen.value || view.value !== 'editor') return
    const issue = report.report?.issues.find(item => item.id === request.issueId)
    if (!alive || currentChapter.value?.id !== chapter.id || currentChapter.value?.draft_version !== chapter.draft_version
      || dirty.value || composing.value || serverConflict.value || !report.current || report.chapter_id !== chapter.id
      || report.base_draft_version !== chapter.draft_version || report.status !== 'completed' || !issue || issue.status !== 'open') {
      throw new Error('审稿报告或正文依据已变化，请重新读取或重新审稿。')
    }
    if (Array.from(content.value).slice(issue.start, issue.end).join('') !== issue.quote) {
      throw new Error('报告引用与当前正文不一致，请重新审稿。')
    }
    // Use the freshly verified report, never coordinates supplied by a stale dialog.
    if (rewrite) {
      rewriteSelection.value = { chapterId: chapter.id, start: issue.start, end: issue.end, text: issue.quote, content: content.value }
      rewriteInitialInstruction.value = `请核对并处理以下审稿建议，只改选中片段，保留上下文衔接。疑点：${issue.title}\n说明：${issue.explanation}\n建议：${issue.suggestion}`
    }
    reviewOpen.value = false
    await nextTick()
    if (rewrite) rewriteOpen.value = true
    else if (!manuscriptRef.value?.selectQuote(issue.start, issue.end, issue.quote)) notify('无法自动定位，请按报告中的原句查找。', 'info')
  })
}

async function applyRewrite(job: RewriteJob, replacement: string): Promise<void> {
  if (actionBusy.value || composing.value || view.value !== 'editor') throw new Error('请先完成当前操作，再采用局部改写。')
  actionBusy.value = 'apply-rewrite'
  try {
    await flushSave()
    const chapter = currentChapter.value
    if (!chapter || chapter.id !== job.chapter_id || chapter.draft_version !== job.base_draft_version || serverConflict.value) {
      throw new Error('正文已变化或已切换章节，候选已保留，请重新选择片段生成或复制候选。')
    }
    const before = { content: content.value, title: chapterTitle.value, version: chapter.draft_version }
    const applied = await api<Chapter>(`/rewrites/${job.id}/apply`, json('POST', { expected_version: before.version, replacement }))
    const known = works.value.find((work) => work.id === applied.work_id)?.chapters.find((item) => item.id === applied.id)
    const latest = known ? newerChapter(known, applied) : applied
    // Keep any late IME/local edit intact even if it arrived as the editor was locked.
    const sameLocalDraft = selectedChapterId.value === chapter.id && content.value === before.content && chapterTitle.value === before.title
      && currentChapter.value?.draft_version === before.version
    if (sameLocalDraft) {
      updateChapter(latest)
      removeLocal(applied.id)
      loadChapter(latest)
    } else if (selectedChapterId.value === chapter.id) {
      persistLocal()
      updateChapter(latest)
      serverConflict.value = latest
      saveStatus.value = 'conflict'
      saveMessage.value = '局部改写已保存，本机新输入已保留，请对比后决定'
      conflictOpen.value = true
    } else updateChapter(latest)
    rewriteOpen.value = false
    notify('已替换选中片段并保存为待审稿，原文版本仍保留。')
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && currentWork.value) await refreshWork(currentWork.value.id).catch(() => undefined)
    throw error
  } finally { actionBusy.value = '' }
}

async function reviewPendingCandidate() {
  if (!candidate.value) return
  await safeAction('review-candidate', async () => {
    await flushSave()
    const chapter = currentWork.value?.chapters.find((item) => item.id === candidate.value?.chapter_id)
    if (!chapter) return
    if (chapter.id !== currentChapter.value?.id) loadChapter(chapter)
    inspectorTab.value = 'assistant'
    candidateOpen.value = true
  })
}

async function resolveConflict(useLocal: boolean) {
  if (!serverConflict.value) {
    await safeAction('reload-conflict', async () => {
      if (!currentChapter.value) return
      const latest = await api<Work>(`/works/${currentChapter.value.work_id}`)
      serverConflict.value = latest.chapters.find((item) => item.id === selectedChapterId.value) ?? null
    })
    return
  }
  await safeAction('resolve', async () => {
    const latest = serverConflict.value!
    const localContent = content.value
    const localTitle = chapterTitle.value
    updateChapter(latest)
    serverConflict.value = null
    if (useLocal) {
      content.value = localContent
      chapterTitle.value = localTitle
      persistLocal()
      await flushSave()
      notify('已按你的选择保存本机稿，服务器旧稿保留在历史中。')
    } else {
      removeLocal(latest.id)
      loadChapter(latest)
      notify('已使用服务器版本。')
    }
    conflictOpen.value = false
    recoveryMessage.value = ''
  })
}

async function copyText(value: string) {
  try { await navigator.clipboard.writeText(value); notify('已复制到剪贴板') }
  catch { notify('无法读取剪贴板权限，请在正文区域选中文字后复制。', 'error') }
}
async function exportWork() {
  if (!currentWork.value) return
  await safeAction('export', async () => {
    await flushSave()
    const response = await fetch(`/api/works/${currentWork.value!.id}/export`)
    if (!response.ok) throw new Error('导出失败，请稍后重试。')
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${currentWork.value!.title}.txt`
    link.click()
    URL.revokeObjectURL(url)
    notify('TXT 已导出，包含本书当前已保存的待审稿。')
  })
}

function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || pendingSave || serverConflict.value) { persistLocal(); event.preventDefault(); event.returnValue = '' }
}
function handleKey(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault()
    if (view.value === 'planning') {
      void planningRef.value?.saveExplicit().catch((error: unknown) => notify(errorMessage(error), 'error'))
    } else if (view.value === 'memory') {
      // Memory is reviewed explicitly in its workspace, not silently committed by prose shortcuts.
      notify('请在作品记忆中核对来源后，点击“保存记忆”。', 'info')
    } else {
      void flushSave().then(() => notify('已保存')).catch((error: unknown) => notify(errorMessage(error), 'error'))
    }
  }
  if (event.key === 'Escape' && !actionBusy.value) {
    if (settingsOpen.value) closeSettings()
    else if (candidateOpen.value) candidateOpen.value = false
    else if (historyOpen.value) historyOpen.value = false
    else if (conflictOpen.value) conflictOpen.value = false
    else if (newWorkOpen.value) newWorkOpen.value = false
    else mobileSidebar.value = false
  }
}

onMounted(() => { void initialize(); window.addEventListener('beforeunload', beforeUnload); window.addEventListener('keydown', handleKey) })
onBeforeUnmount(() => {
  alive = false
  clearTimeout(saveTimer); clearTimeout(pollTimer); clearTimeout(toastTimer)
  window.removeEventListener('beforeunload', beforeUnload); window.removeEventListener('keydown', handleKey)
})
</script>

<template>
  <div class="app-shell" :class="{ 'sidebar-collapsed': sidebarCollapsed }">
    <button v-if="mobileSidebar" class="sidebar-scrim" aria-label="收起导航" @click="mobileSidebar = false"></button>
    <aside class="sidebar" :class="{ 'mobile-open': mobileSidebar }">
      <button class="brand" aria-label="砚台作品书架" @click="goLibrary">
        <span class="brand-mark"><Feather :size="23" :stroke-width="1.7" /></span>
        <span class="brand-copy"><strong>砚台</strong><small>让故事落在纸上</small></span>
      </button>
      <button class="sidebar-new" @click="openNewWork"><Plus :size="19" /><span>开始一个新故事</span></button>
      <nav class="primary-nav" aria-label="主导航">
        <button :class="{ active: view === 'library' }" @click="goLibrary"><Library :size="20" /><span>作品书架</span><span class="nav-count">{{ works.length }}</span></button>
        <button v-if="currentWork" :class="{ active: view === 'editor' }" @click="leavePlanning(false)"><PenLine :size="20" /><span>写作工作台</span></button>
        <button v-if="currentWork" :class="{ active: view === 'planning' }" @click="openPlanning()"><GitBranch :size="20" /><span>全书规划</span></button>
        <button v-if="currentWork" :class="{ active: view === 'memory' }" @click="openMemory"><Brain :size="20" /><span>作品记忆</span></button>
        <button v-if="currentWork" :disabled="!!actionBusy" @click="openConstraints"><Pin :size="20" /><span>关键设定</span></button>
      </nav>
      <div class="sidebar-section-label"><span>最近创作</span><BookOpen :size="15" /></div>
      <div class="recent-list">
        <button v-for="work in works.slice(0, 7)" :key="work.id" :class="{ selected: selectedWorkId === work.id && view !== 'library' }" @click="openWork(work)">
          <span v-if="work.cover" class="recent-cover-slot"><WorkCover :work="work" compact /></span><span v-else class="recent-book"><BookOpenText :size="17" /></span>
          <span class="recent-copy"><strong>{{ work.title }}</strong><small>{{ work.chapters.length }} 章 · {{ workWords(work) }} 字</small></span>
        </button>
        <p v-if="!works.length" class="sidebar-empty">你的下一部作品<br />会从这里开始。</p>
      </div>
      <div class="sidebar-bottom">
        <button class="settings-nav" @click="openSettings"><Settings2 :size="19" /><span>模型设置</span><span class="connection-dot" :class="{ connected: configured }"></span></button>
        <div class="local-note"><HardDrive :size="16" /><span>个人空间 · 本机存储</span></div>
        <button class="collapse-button" :aria-label="sidebarCollapsed ? '展开侧栏' : '收起侧栏'" @click="sidebarCollapsed = !sidebarCollapsed"><PanelLeftOpen v-if="sidebarCollapsed" :size="18" /><PanelLeftClose v-else :size="18" /><span>收起侧栏</span></button>
      </div>
    </aside>

    <main class="main-shell">
      <header class="topbar">
        <div class="breadcrumb"><button class="icon-button mobile-menu" aria-label="打开导航" @click="mobileSidebar = true"><Menu :size="21" /></button><span>创作空间</span><ChevronRight :size="15" /><strong>{{ view === 'library' ? '作品书架' : view === 'planning' ? `全书规划 · ${currentWork?.title ?? ''}` : view === 'memory' ? `作品记忆 · ${currentWork?.title ?? ''}` : currentWork?.title }}</strong></div>
        <div class="topbar-right"><span class="local-pill"><span></span>本地工作台</span><button class="button secondary appearance-trigger" aria-haspopup="dialog" :aria-expanded="appearanceOpen" @click="appearanceOpen = true"><Palette :size="18" /><span>外观</span></button><button class="icon-button" aria-label="打开模型设置" @click="openSettings"><Settings2 :size="19" /></button><span class="avatar">作</span></div>
      </header>

      <div v-if="loadError" class="page-error"><CircleAlert :size="20" /><div><strong>暂时无法读取本地数据</strong><p>{{ loadError }}</p></div><button class="button secondary" @click="initialize">重新连接</button></div>
      <div v-else-if="loading" class="loading-page"><LoaderCircle class="spin" :size="28" /><p>正在打开你的创作空间…</p></div>

      <section v-else-if="view === 'library'" class="library-page">
        <div class="page-title-row"><div><div class="eyebrow">YOUR WRITING SPACE</div><h1>作品书架<span class="title-dot">.</span></h1><p>每一个值得讲述的故事，都从一点灵感开始。</p></div><button class="button primary" @click="openNewWork"><Plus :size="18" />新建作品</button></div>
        <section class="welcome-card">
          <div class="welcome-copy"><div class="welcome-kicker"><Sparkles :size="17" />先看清故事，再写下章节</div><h2>你的故事，<br />先有一张蓝图。</h2><p>输入想法或完整纲要，生成分卷路线、首卷逐章计划，<br class="desktop-break" />以及可编辑的州府县地图。由你审改，再进入正文。</p><div class="welcome-actions"><button class="button primary" @click="openNewWork"><GitBranch :size="18" />开始规划新故事</button><button class="button text-button" :disabled="!!actionBusy" @click="createDemo"><BookOpen :size="18" />打开示例体验</button></div><small class="welcome-footnote">示例不调用 AI · 真实生成需先连接模型</small></div>
          <div class="book-illustration" aria-hidden="true"><div class="orbit orbit-one"></div><div class="orbit orbit-two"></div><div class="floating-spark spark-one">✦</div><div class="floating-spark spark-two">✧</div><div class="illustration-page back-page"></div><div class="illustration-page front-page"><span class="illustration-label">一个故事的开始</span><Feather :size="45" :stroke-width="1" /><span class="illustration-line"></span><span class="illustration-line short"></span><span class="illustration-line"></span><span class="illustration-line medium"></span><span class="page-bottom">始于灵感，成于笔下</span></div><div class="mini-note"><PenLine :size="17" />把灵感写成故事</div></div>
        </section>
        <div class="library-toolbar"><div class="section-heading"><h2>我的作品</h2><span>{{ works.length }} 部作品</span></div><div class="library-summary"><span>{{ totalChapters }} 个章节</span><span class="divider-dot">·</span><span>累计 {{ totalWords.toLocaleString() }} 字</span></div></div>
        <div class="work-grid">
          <article v-for="work in works" :key="work.id" class="work-card">
            <button class="work-open" :aria-label="`打开作品：${work.title}`" @click="openWork(work)">
            <div class="library-cover-stage"><div class="library-cover-slot"><WorkCover :work="work" /></div><span v-if="work.source === 'demo'" class="demo-badge">示例</span></div>
            <div class="work-card-body"><h3>{{ work.title }}</h3><p>{{ work.idea }}</p><div class="work-card-meta"><span>{{ work.chapters.length }} 章 · {{ workWords(work) }} 字</span><span>打开作品</span></div><div class="work-updated"><Clock3 :size="13" />{{ formatDate(work.updated_at) }}</div></div>
            </button><div class="work-card-actions"><button @click="openCover(work)"><ImageIcon :size="16" />{{ work.cover ? '管理封面' : '设置作品封面' }}</button><span>{{ work.cover?.source === 'ai' ? 'AI 封面' : work.cover ? '本机图片' : '上传或 AI 生成' }}</span></div>
          </article>
          <button class="new-work-card" @click="openNewWork"><span><Plus :size="26" :stroke-width="1.5" /></span><strong>开启下一段旅程</strong><p>一个想法，就足够出发</p></button>
        </div>
        <footer class="library-footer"><HardDrive :size="15" />正文与版本保存在本机；使用云模型时，会发送生成所需的资料。</footer>
      </section>

      <PlanningWorkspace v-else-if="view === 'planning' && currentWork" :key="currentWork.id" ref="planningRef" :work="currentWork" :configured="configured" :auto-generate="planningAutoGenerate" @work-updated="onPlanningWorkUpdated" @request-settings="openSettings" @write="writeFromPlanning" @leave="leavePlanning" @auto-started="planningAutoGenerate = false" @notice="notify($event, 'info')" />

      <MemoryWorkspace v-else-if="view === 'memory' && currentWork" :key="currentWork.id" ref="memoryRef" :work="currentWork" :configured="configured" :initial-chapter-id="memoryChapterId || selectedChapterId" @request-settings="openSettings" @leave="returnFromMemory" @notice="notify($event, 'info')" />

      <section v-else-if="currentWork && currentChapter" class="editor-page">
        <div class="editor-page-heading"><div class="work-heading"><button class="work-heading-cover" aria-label="管理作品封面" @click="openCover(currentWork)"><WorkCover :work="currentWork" compact /></button><div><h1>{{ currentWork.title }}<span v-if="currentWork.source === 'demo'" class="tag demo-tag">示例作品</span></h1><p>{{ currentWork.genre || '通用' }}<span>·</span>{{ currentWork.chapters.length }} 个章节<span>·</span>目标约 {{ currentWork.target_words }} 字 / 章</p></div></div><div class="heading-actions"><button class="button secondary compact" :disabled="!!actionBusy || composing" @click="openWorkSearch"><Search :size="16" />搜索本书</button><button class="button secondary compact" @click="openCover(currentWork)"><ImageIcon :size="16" />作品封面</button><button class="button secondary compact planning-entry" :disabled="!!actionBusy" @click="openPlanning()"><GitBranch :size="16" />全书规划</button><button class="button secondary compact" :disabled="!!actionBusy" title="导出当前已保存正文，包含待审稿" @click="exportWork"><Download :size="16" />导出 TXT</button><button class="button secondary compact" @click="openNewWork"><Plus :size="17" />新建作品</button></div></div>
        <div v-if="currentWork.source === 'demo'" class="demo-notice"><BookOpen :size="16" /><span>你正在编辑示例作品，本次未调用 AI。连接模型后，可以基于你修改后的正文继续创作。</span><button @click="openSettings">连接模型</button></div>
        <div v-if="pendingCandidateInWork" class="inline-alert candidate-alert"><Layers3 :size="17" /><span>这部作品有一个生成的新版本等待比较，当前工作稿保持不变。</span><button @click="reviewPendingCandidate">查看新版本</button></div>
        <div v-if="recoveryMessage || storageWarning" class="inline-alert warning"><CircleAlert :size="17" /><span>{{ storageWarning || recoveryMessage }}</span><button v-if="!serverConflict && !storageWarning" class="icon-button" aria-label="关闭恢复提示" @click="recoveryMessage = ''"><X :size="15" /></button></div>
        <div v-if="serverConflict || saveStatus === 'conflict'" class="inline-alert danger"><CircleAlert :size="18" /><span>{{ saveMessage }}。本机文本已保留。</span><button @click="conflictOpen = true">查看差异</button></div>
        <div class="writing-layout">
          <aside class="chapter-panel"><div class="panel-heading"><h2>章节目录</h2><span>{{ sortedChapters.length }}</span></div><div class="volume-label"><Layers3 :size="15" />正文</div><button v-for="chapter in sortedChapters" :key="chapter.id" class="chapter-item" :class="{ active: currentChapter.id === chapter.id }" @click="switchChapter(chapter)"><span class="chapter-number">{{ String(chapter.number).padStart(2, '0') }}</span><span class="chapter-item-copy"><strong>{{ chapter.title || `第${chapter.number}章` }}</strong><small><Check v-if="chapter.confirmed_revision_id && !chapter.has_unconfirmed_changes" :size="12" />{{ chapter.confirmed_revision_id && !chapter.has_unconfirmed_changes ? '已确认' : '待审核' }} · {{ Array.from(chapter.content.replace(/\s/g, '')).length }} 字</small></span></button><div class="chapter-help"><Feather :size="18" /><p>每一章都值得<br />认真落笔。</p></div></aside>
          <div class="manuscript-column">
            <div class="editor-toolbar"><span class="manuscript-mode"><FileText :size="16" />正文编辑</span><div><span class="tag" :class="confirmed ? 'confirmed-tag' : 'draft-tag'"><CheckCheck v-if="confirmed" :size="13" />{{ confirmed ? '已确认' : '待审核' }}</span><button class="toolbar-button rewrite-entry" :class="{ 'has-selection': !!activeSelection }" :disabled="!!actionBusy || composing" title="选中文字后改写，或查看本章上次候选" @mousedown.prevent @click="openRewrite"><WandSparkles :size="16" /><span>局部改写</span></button><button class="toolbar-button review-entry" :disabled="!!actionBusy || composing" @click="openReview"><ShieldCheck :size="16" /><span>AI 审稿</span></button><button class="toolbar-button" :disabled="!!actionBusy" @click="openHistory"><History :size="16" /><span>版本历史</span></button></div></div>
            <article class="paper">
              <div class="paper-topline"><span>第 {{ currentChapter.number }} 章</span><span>{{ wordCount.toLocaleString() }} 字</span></div>
              <input ref="chapterTitleInput" class="chapter-title-input" aria-label="章节标题" :value="chapterTitle" :disabled="editorLocked" placeholder="为这一章起个名字" @input="onTitleEdit" @compositionstart="onComposition(true)" @compositionend="onComposition(false)" />
              <div class="paper-rule"></div>
              <div v-if="currentJob && running && currentJob.chapter_id === currentChapter.id" class="generation-preview"><div><LoaderCircle class="spin" :size="17" /><strong>{{ currentJob.message || 'AI 正在准备本章…' }}</strong></div><p v-if="currentJob.text" class="stream-text">{{ currentJob.text }}</p><p v-else class="stream-placeholder">正在结合你的想法与写作资料，组织这一章的故事。</p><small>生成预览尚未定稿。你仍可在下方编辑，已有输入不会被覆盖。</small></div>
              <ManuscriptEditor :key="currentChapter.id" ref="manuscriptRef" :model-value="content" :chapter-id="currentChapter.id" :disabled="editorLocked" @update:model-value="onEdit" @composition="onComposition" @selection="activeSelection = $event" />
              <div v-if="!content && !running" class="empty-manuscript-actions"><button class="button primary" :disabled="!!actionBusy" @click="generate(generationForCurrentChapter())"><Sparkles :size="17" />生成本章</button><p>也可以点击上方，直接写下你的文字。</p></div>
            </article>
            <footer class="editor-statusbar"><span :class="{ 'status-error': saveStatus === 'error' || saveStatus === 'conflict' }"><LoaderCircle v-if="saveStatus === 'saving'" class="spin" :size="14" /><CircleAlert v-else-if="saveStatus === 'error' || saveStatus === 'conflict'" :size="14" /><Check v-else :size="14" />{{ saveStatus === 'error' ? '保存失败，本机稿已保留' : saveMessage }}<button v-if="saveStatus === 'error'" @click="safeAction('retry-save', flushSave)">重试</button></span><span class="version-meta">v{{ currentChapter.draft_version }}<span>·</span>Ctrl + S 保存</span></footer>
            <div class="chapter-bottom-actions"><div><CheckCheck v-if="confirmed" :size="19" /><PenLine v-else :size="19" /><span>{{ confirmed ? '本章已确认，可整理记忆或继续下一章' : '读一遍，改到满意，再让故事继续' }}</span></div><div class="bottom-buttons"><button v-if="confirmed" class="button secondary" :disabled="!!actionBusy" @click="openMemory"><Brain :size="17" />整理本章记忆</button><button v-if="!confirmed" class="button secondary" :disabled="!!actionBusy || running || !content.trim()" @click="confirmChapter(false)"><Check :size="17" />确认本章</button><button class="button primary" :disabled="!!actionBusy || running || !content.trim()" @click="confirmed ? generate('next') : confirmChapter(true)"><Sparkles :size="17" />{{ confirmed ? '生成下一章' : '确认并写下一章' }}</button></div></div>
          </div>
          <aside class="inspector-panel">
            <div class="inspector-tabs"><button :class="{ active: inspectorTab === 'materials' }" @click="inspectorTab = 'materials'">创作资料</button><button :class="{ active: inspectorTab === 'assistant' }" @click="inspectorTab = 'assistant'"><Sparkles :size="15" />AI 助手</button></div>
            <template v-if="inspectorTab === 'materials'">
              <div class="inspector-section"><div class="inspector-section-title"><Activity :size="17" /><h3>节奏看板</h3></div><button class="outline-entry" :disabled="!!actionBusy || composing" @click="openRhythm">查看章节节奏与标记</button></div>
              <div class="inspector-section"><div class="inspector-section-title"><Bookmark :size="17" /><h3>伏笔台账</h3></div><button class="outline-entry" :disabled="!!actionBusy || composing" @click="openForeshadowing">查看计划、进展与回收提醒</button></div>
              <div class="inspector-section fixed-context-entry"><div class="inspector-section-title"><Pin :size="17" /><h3>关键设定</h3></div><p>固定系统规则、人物底线等要求，供起草、规划与局部改写参考。</p><button class="outline-entry" :disabled="!!actionBusy" @click="openConstraints">管理关键设定</button><button class="outline-entry" :disabled="!!actionBusy || running" @click="openGenerationPreview(generationForCurrentChapter())"><Eye :size="14" />预览本章参考资料</button></div>
              <div class="inspector-section"><div class="inspector-section-title"><Feather :size="17" /><h3>故事灵感</h3></div><p class="idea-copy outline-preview">{{ currentWork.idea }}</p><button class="outline-entry" @click="openPlanning()">查看完整纲要与规划</button></div>
              <template v-if="currentWork.setup"><div class="setup-label"><Sparkles :size="14" />AI 暂拟资料 · 不代表已发生剧情</div><div class="inspector-section"><div class="inspector-section-title"><Users :size="17" /><h3>主要人物</h3></div><div v-for="(character, index) in currentWork.setup.characters" :key="`${character.name}-${index}`" class="character"><span class="character-avatar" :class="`character-${index % 3}`">{{ character.name.slice(0, 1) }}</span><div><strong>{{ character.name }}</strong><p>{{ character.description }}</p></div></div></div><div class="inspector-section"><div class="inspector-section-title"><Layers3 :size="17" /><h3>世界与规则</h3></div><ul class="rules-list"><li v-for="(rule, index) in currentWork.setup.world_rules" :key="index">{{ rule }}</li></ul></div><div class="chapter-goal"><span>开篇目标</span><p>{{ currentWork.setup.chapter_goal }}</p></div></template>
              <div v-else class="setup-empty"><Layers3 :size="27" /><h3>资料会随故事准备好</h3><p>生成首章时，AI 会自动拟出必要的人物、规则和本章目标。</p></div>
              <div class="memory-note"><Brain :size="17" /><div><p>续章参考最近确认原文与已审核的作品记忆。人物状态、事件与伏笔可按章整理，并查看原文来源。</p><button class="outline-entry" @click="openMemory">管理作品记忆</button></div></div>
            </template>
            <template v-else>
              <div class="inspector-section assistant-intro"><div class="assistant-mark"><Sparkles :size="22" /></div><h3>给故事一点新方向</h3><p>修改要求会用于重新生成本章，或接下来的新章节。</p><label for="instruction">本次写作要求 <span>选填</span></label><textarea id="instruction" v-model="instruction" rows="5" placeholder="例如：让主角在对话中发现线索，节奏放慢一点。"></textarea><button class="button secondary full-width" :disabled="!!actionBusy || running" @click="generate(generationForCurrentChapter())"><RefreshCw :size="16" />{{ content.trim() ? '重新生成本章' : '生成本章' }}</button><small>新版本先对比，采用后才会替换工作稿。</small></div>
              <div class="context-preview-actions"><span>生成前查看实际带入的资料</span><button class="button secondary full-width compact" :disabled="!!actionBusy || running" @click="openGenerationPreview(generationForCurrentChapter())"><Eye :size="16" />本章参考资料</button><button class="button secondary full-width compact" :disabled="!!actionBusy || running || !confirmed" @click="openGenerationPreview('next')"><Eye :size="16" />下一章参考资料</button><small>预览不调用 AI；续章预览需要先确认本章。</small></div>
              <div v-if="currentJob" class="job-card" :class="{ 'job-error': ['failed', 'interrupted'].includes(currentJob.status) }"><div><LoaderCircle v-if="running" class="spin" :size="17" /><Check v-else-if="currentJob.status === 'completed'" :size="17" /><CircleAlert v-else :size="17" /><strong>{{ running ? '正在创作' : currentJob.status === 'completed' ? '生成完成' : currentJob.status === 'cancelled' ? '已取消' : '生成未完成' }}</strong></div><p>{{ currentJob.error || currentJob.message }}</p><p v-if="jobPollError" class="status-error">{{ jobPollError }} 正在尝试重新连接。</p><button v-if="running" class="button text-button compact" :disabled="!!actionBusy" @click="cancelGeneration"><Square :size="13" />停止生成</button><button v-else-if="['failed', 'interrupted', 'cancelled'].includes(currentJob.status)" class="button secondary compact" :disabled="!!actionBusy" @click="generate(generationForCurrentChapter())"><RotateCcw :size="14" />重新尝试</button></div>
              <div v-if="candidate && candidate.chapter_id === currentChapter.id" class="candidate-card"><span><Layers3 :size="17" />有一个新版本待比较</span><p>当前正文保持不变，比较后决定要保留哪一版。</p><button class="button primary full-width" @click="candidateOpen = true"><Eye :size="16" />查看版本对比</button></div>
              <button class="model-indicator" @click="openSettings"><span><span class="connection-dot" :class="{ connected: configured }"></span>{{ configured ? settings.model : '尚未连接模型' }}</span><Settings2 :size="15" /></button>
            </template>
          </aside>
        </div>
      </section>
    </main>

    <AppearanceSettings v-if="appearanceOpen" @close="appearanceOpen = false" />
    <WorkSearchDialog v-if="workSearchOpen && currentWork && view === 'editor'" :key="currentWork.id" :work-id="currentWork.id" :title="currentWork.title" :open-result="openSearchResult" @close="workSearchOpen = false" />
    <RhythmDialog v-if="rhythmOpen && currentWork && view === 'editor'" :key="currentWork.id" :work-id="currentWork.id" :title="currentWork.title" :chapter-id="selectedChapterId" :open-chapter="openRhythmChapter" @close="rhythmOpen = false" />
    <ForeshadowingDialog v-if="foreshadowingOpen && currentWork && view === 'editor'" :key="currentWork.id" :work-id="currentWork.id" :title="currentWork.title" :current-chapter-id="selectedChapterId" :initial-thread-id="initialThreadId" @close="foreshadowingOpen = false" />
    <ConstraintsDialog v-if="constraintsWork" :key="constraintsWork.id" :work="constraintsWork" :initial-entry-id="constraintEntryId" @close="constraintsWorkId = ''" @notice="notify($event, 'info')" />
    <GenerationPreviewDialog v-if="generationPreview" :preview="generationPreview" :busy="!!actionBusy" :error="previewError" :configured="configured" @close="closeGenerationPreview" @refresh="refreshGenerationPreview" @generate="generateFromPreview" @settings="closeGenerationPreview(); openSettings()" />
    <CoverDialog v-if="coverWork" :key="coverWork.id" :work="coverWork" @close="coverWorkId = ''" @updated="onCoverUpdated" @notice="notify($event, 'info')" />
    <ReviewDialog v-if="reviewOpen && currentChapter && view === 'editor'" :key="currentChapter.id" :chapter="currentChapter" :configured="configured" :can-rewrite="canApplyRewrite" @close="reviewOpen = false" @request-settings="reviewOpen = false; openSettings()" @notice="notify($event, 'info')" @started="markReviewStarted" @rewrite="useReviewIssue($event, true)" @locate="useReviewIssue($event, false)" />
    <RewriteDialog v-if="rewriteOpen && currentChapter && view === 'editor'" :key="currentChapter.id" :chapter="currentChapter" :selection="rewriteSelection" :initial-instruction="rewriteInitialInstruction" :configured="configured" :can-apply="canApplyRewrite" :apply-replacement="applyRewrite" @close="rewriteOpen = false" @request-settings="rewriteOpen = false; openSettings()" @notice="notify($event, 'info')" />

    <div v-if="newWorkOpen" class="modal-backdrop" @click.self="!actionBusy && (newWorkOpen = false)">
      <section class="modal new-work-modal" role="dialog" aria-modal="true" aria-labelledby="new-title">
        <div class="modal-heading"><span class="modal-icon"><Feather :size="25" /></span><button class="icon-button" aria-label="关闭新建作品" @click="newWorkOpen = false"><X :size="21" /></button></div>
        <div class="eyebrow">A NEW STORY BEGINS</div><h2 id="new-title">把你的故事纲要带进来</h2>
        <p class="modal-description">一句想法或完整纲要都可以。先看全书路线与区域地图，再开始逐章创作。</p>
        <form @submit.prevent="createWork">
          <label for="new-idea">故事想法或完整纲要 <span class="required-mark">*</span></label>
          <textarea id="new-idea" v-model="newIdea" autofocus rows="7" maxlength="30000" placeholder="可粘贴完整小说纲要，包括人物、世界背景、主要转折和结局方向；也可以从一句故事想法开始。"></textarea>
          <div class="outline-length">{{ newIdea.length.toLocaleString() }} / 30,000 字符</div>
          <div class="creation-mode" role="radiogroup" aria-label="新建作品方式">
            <button type="button" role="radio" :aria-checked="newWorkMode === 'plan'" :class="{ selected: newWorkMode === 'plan' }" @click="newWorkMode = 'plan'"><GitBranch :size="19" /><span><strong>先生成规划</strong><small>全书分卷、首卷逐章与区域地图</small></span><Check v-if="newWorkMode === 'plan'" :size="16" /></button>
            <button type="button" role="radio" :aria-checked="newWorkMode === 'chapter'" :class="{ selected: newWorkMode === 'chapter' }" @click="newWorkMode = 'chapter'"><Feather :size="19" /><span><strong>直接生成首章</strong><small>沿用一步起草，之后也能补规划</small></span><Check v-if="newWorkMode === 'chapter'" :size="16" /></button>
          </div>
          <div class="form-row"><div><label for="genre">题材</label><div class="select-wrap"><select id="genre" v-model="newGenre"><option>通用</option><option>玄幻</option><option>武侠</option><option>都市</option><option>悬疑</option></select><ChevronDown :size="16" /></div></div><div><label for="target-words">每章目标字数</label><div class="select-wrap"><select id="target-words" v-model="newTargetWords"><option :value="1500">约 1,500 字</option><option :value="2000">约 2,000 字</option><option :value="3000">约 3,000 字</option><option :value="4000">约 4,000 字</option></select><ChevronDown :size="16" /></div></div></div>
          <div v-if="newWorkError" class="form-error"><CircleAlert :size="16" />{{ newWorkError }}</div>
          <div class="new-work-note"><Sparkles :size="16" /><span>{{ newWorkMode === 'plan' ? '规划和地图生成后可以编辑、保存并确认，不会自动生成整卷正文。' : 'AI 自动准备必要的起步资料，首章生成后由你直接审改。' }}</span></div>
          <button type="submit" class="button primary full-width large" :disabled="!!actionBusy || running"><LoaderCircle v-if="actionBusy === 'create'" class="spin" :size="18" /><Sparkles v-else :size="18" />{{ actionBusy === 'create' ? '正在准备你的故事…' : newWorkMode === 'plan' ? '创建作品并生成规划' : '生成第一章' }}</button>
        </form>
        <button class="demo-link" :disabled="!!actionBusy" @click="createDemo">先打开示例体验 <span>不调用 AI</span></button>
      </section>
    </div>

    <div v-if="settingsOpen" class="modal-backdrop" @click.self="!actionBusy && closeSettings()"><section class="modal settings-modal" role="dialog" aria-modal="true" aria-labelledby="settings-title"><div class="modal-heading"><span class="modal-icon"><Settings2 :size="24" /></span><button class="icon-button" aria-label="关闭模型设置" @click="closeSettings"><X :size="21" /></button></div><h2 id="settings-title">连接你的写作模型</h2><p class="modal-description">支持兼容 Chat Completions 的云端 API 或本地模型服务。</p><form @submit.prevent="saveSettings(false)"><label for="base-url">API 服务地址</label><input id="base-url" v-model="settingsBase" type="url" autocomplete="off" placeholder="https://api.example.com/v1" /><small class="field-hint">填写 API 根路径，或完整的 /chat/completions 地址。</small><label for="model-name">模型名称</label><input id="model-name" v-model="settingsModel" autocomplete="off" placeholder="填写服务商提供的模型名称" /><label for="api-key">API 密钥 <span>{{ settings.has_api_key ? '已保存，留空保留原值' : '无鉴权本地服务可填占位值' }}</span></label><input id="api-key" v-model="settingsKey" type="password" autocomplete="new-password" placeholder="输入新的 API 密钥" @input="clearKey = false" /><div v-if="settings.has_api_key" class="key-status"><KeyRound :size="14" /><span>{{ clearKey ? '保存设置时将清除现有密钥' : '现有密钥仅保存在后端本机配置中' }}</span><button type="button" @click="clearKey = !clearKey; settingsKey = ''">{{ clearKey ? '撤销清除' : '清除密钥' }}</button></div><div v-if="settingsMessage" class="settings-feedback" :class="settingsMessageOk ? 'success-feedback' : 'error-feedback'"><Check v-if="settingsMessageOk" :size="17" /><CircleAlert v-else :size="17" /><span>{{ settingsMessage }}</span></div><div class="privacy-note"><HardDrive :size="18" /><p>密钥不会保存在浏览器。使用云模型时，生成需要的正文与资料会发送到你配置的服务。</p></div><div class="modal-actions"><button type="button" class="button secondary" :disabled="!!actionBusy || !settingsBase.trim() || !settingsModel.trim()" @click="saveSettings(true)"><LoaderCircle v-if="actionBusy === 'test-settings'" class="spin" :size="16" /><Wifi v-else :size="16" />保存并测试连接</button><button type="submit" class="button primary" :disabled="!!actionBusy || !settingsBase.trim() || !settingsModel.trim()"><LoaderCircle v-if="actionBusy === 'save-settings'" class="spin" :size="16" /><Check v-else :size="16" />保存设置</button></div></form></section></div>

    <div v-if="historyOpen" class="modal-backdrop" @click.self="historyOpen = false"><section class="modal wide-modal history-modal" role="dialog" aria-modal="true" aria-labelledby="history-title"><div class="wide-modal-heading"><div><h2 id="history-title"><History :size="23" />章节版本历史</h2><p>恢复会生成一份新的待审稿，现有历史不会删除。</p></div><button class="icon-button" aria-label="关闭版本历史" @click="historyOpen = false"><X :size="22" /></button></div><div v-if="historyLoading" class="modal-loading"><LoaderCircle class="spin" :size="24" />正在读取历史…</div><p v-else-if="historyError" class="form-error">{{ historyError }}</p><div v-else-if="revisions.length" class="history-layout"><div class="revision-list"><button v-for="revision in revisions" :key="revision.id" :class="{ selected: selectedRevision?.id === revision.id }" @click="selectedRevision = revision"><span>{{ revision.kind === 'confirmed' || revision.kind === 'confirm' ? '确认版本' : revision.kind === 'restore' ? '恢复版本' : '正文快照' }}</span><strong>{{ revision.title }}</strong><small>{{ formatDate(revision.created_at) }}</small></button></div><div v-if="selectedRevision" class="revision-preview"><h3>{{ selectedRevision.title }}</h3><pre>{{ selectedRevision.content || '（空白章节）' }}</pre></div></div><div v-else class="empty-history"><History :size="29" /><p>本章还没有历史快照。保存修改后，版本会记录在这里。</p></div><div class="modal-actions"><button class="button secondary" @click="historyOpen = false">关闭</button><button class="button primary" :disabled="!selectedRevision || !!actionBusy" @click="restoreRevision"><RotateCcw :size="17" />恢复为新的待审稿</button></div></section></div>

    <div v-if="candidateOpen && candidate" class="modal-backdrop" @click.self="candidateOpen = false"><section class="modal wide-modal compare-modal" role="dialog" aria-modal="true" aria-labelledby="candidate-title"><div class="wide-modal-heading"><div><h2 id="candidate-title"><Layers3 :size="23" />比较这次生成的新版本</h2><p>采用后只更新待审工作稿，当前版本会保留在历史中。</p></div><button class="icon-button" aria-label="关闭版本对比" @click="candidateOpen = false"><X :size="22" /></button></div><div v-if="!canApplyCandidate" class="inline-alert warning"><CircleAlert :size="17" /><span>当前稿已发生变化。这份候选仅供查看和复制，不能直接覆盖；可按新稿重新生成。</span></div><div class="compare-grid"><section><div><h3>当前工作稿</h3><span>{{ wordCount }} 字</span></div><pre>{{ content || '（空白章节）' }}</pre></section><section><div><h3>AI 新版本</h3><span>待采用</span></div><pre>{{ candidate.content }}</pre></section></div><div class="modal-actions"><button class="button secondary" @click="copyText(candidate.content)"><Copy :size="17" />复制新版本</button><button class="button primary" :disabled="!canApplyCandidate || !!actionBusy" @click="applyCandidate"><Check :size="17" />采用这个版本</button></div></section></div>

    <div v-if="conflictOpen" class="modal-backdrop" @click.self="conflictOpen = false"><section class="modal wide-modal compare-modal" role="dialog" aria-modal="true" aria-labelledby="conflict-title"><div class="wide-modal-heading"><div><h2 id="conflict-title"><CircleAlert :size="23" />保留哪一份修改？</h2><p>服务器有不同的版本。请先比较；你的本机输入还在，不会自动覆盖。</p></div><button class="icon-button" aria-label="关闭冲突对比" @click="conflictOpen = false"><X :size="22" /></button></div><div class="compare-grid"><section><div><h3>本机编辑稿</h3><button class="toolbar-button" @click="copyText(content)"><Copy :size="14" />复制</button></div><h4>{{ chapterTitle }}</h4><pre>{{ content || '（空白章节）' }}</pre></section><section><div><h3>服务器最新稿</h3><span v-if="serverConflict">v{{ serverConflict.draft_version }}</span></div><h4>{{ serverConflict?.title }}</h4><pre>{{ serverConflict?.content ?? '最新版本尚未读取成功，请重新读取。' }}</pre></section></div><div class="modal-actions"><button v-if="!serverConflict" class="button secondary" :disabled="!!actionBusy" @click="resolveConflict(false)"><RefreshCw :size="17" />重新读取服务器稿</button><template v-else><button class="button secondary" :disabled="!!actionBusy" @click="resolveConflict(false)">使用服务器版本</button><button class="button primary" :disabled="!!actionBusy" @click="resolveConflict(true)"><Check :size="17" />确认以本机稿保存</button></template></div></section></div>

    <Transition name="toast"><div v-if="toast" class="toast-notice" :class="`toast-${toast.kind}`" role="status"><CircleAlert v-if="toast.kind === 'error'" :size="19" /><Check v-else-if="toast.kind === 'success'" :size="19" /><Sparkles v-else :size="19" /><span>{{ toast.message }}</span><button class="icon-button" aria-label="关闭提示" @click="toast = null"><X :size="16" /></button></div></Transition>
  </div>
</template>

<style scoped>
.outline-length { margin-top: 6px; text-align: right; color: #8b8fa2; font-size: 14px; }
.creation-mode { display: grid; gap: 10px; margin-top: 18px; }
.creation-mode > button { display: flex; align-items: center; gap: 10px; padding: 13px; border: 1px solid #e4e2ed; border-radius: 9px; background: #fff; color: #8b829f; text-align: left; }
.creation-mode > button.selected { background: #f3f0fc; border-color: #ada0d3; color: #7b65a8; }
.creation-mode > button > span { flex: 1; display: flex; flex-direction: column; gap: 5px; }
.creation-mode strong { color: #626079; font-size: 14px; font-weight: 500; }
.creation-mode small { color: #8b879c; font-size: 14px; line-height: 1.6; }
.planning-entry { color: #77649e; }
.heading-actions { flex-wrap: wrap; }
.outline-preview { display: -webkit-box; -webkit-line-clamp: 5; -webkit-box-orient: vertical; overflow: hidden; white-space: pre-line; }
.outline-entry { background: transparent; border: 0; padding: 0; margin-top: 12px; font-size: 14px; color: #8a75ab; text-align: left; }
.outline-entry:hover { color: #655185; }
@media (max-width: 600px) { .heading-actions { justify-content: flex-end; max-width: 130px; } .creation-mode > button { padding: 11px; } }
</style>
