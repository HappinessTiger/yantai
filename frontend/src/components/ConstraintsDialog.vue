<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, CircleAlert, FileText, LoaderCircle, Plus, RefreshCw, Save, ShieldCheck, Trash2, X } from 'lucide-vue-next'
import { api, ApiError, json } from '../api'
import type { Work } from '../api'
import { constraintCharCount, validateConstraints } from '../constraints'
import type { ConstraintEntry, ConstraintsState } from '../constraints'

interface LocalDraft { schema: 1; workId: string; baseVersion: number; baseline: ConstraintEntry[]; entries: ConstraintEntry[] }
type PendingAction = 'close' | 'replace' | 'rebase' | null
const props = defineProps<{ work: Work; initialEntryId?: string }>()
const emit = defineEmits<{ close: []; saved: [state: ConstraintsState]; notice: [message: string] }>()
const panel = ref<HTMLElement | null>(null)
const confirmation = ref<HTMLElement | null>(null)
const activeWorkId = ref(props.work.id)
const entries = ref<ConstraintEntry[]>([])
const baseline = ref<ConstraintEntry[]>([])
const baseVersion = ref(0)
const serverState = ref<ConstraintsState | null>(null)
const conflict = ref(false)
const serverExpanded = ref(false)
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const error = ref('')
const info = ref('')
const storageError = ref('')
const validation = ref<string[]>([])
const pendingAction = ref<PendingAction>(null)
let alive = true
let initialized = false
let replacing = false
let readSequence = 0
let saveSequence = 0
let previousFocus: HTMLElement | null = null
let confirmationFocus: HTMLElement | null = null

const dirty = computed(() => JSON.stringify(entries.value) !== JSON.stringify(baseline.value))
const enabledCount = computed(() => entries.value.filter(entry => entry.enabled).length)
const totalLength = computed(() => entries.value.reduce((sum, entry) => sum + constraintCharCount(entry.title) + constraintCharCount(entry.content), 0))
const canSave = computed(() => initialized && dirty.value && !loading.value && !saving.value && !conflict.value)
const confirmationTitle = computed(() => pendingAction.value === 'close' ? '还有未保存的设定' : pendingAction.value === 'replace' ? '载入服务器上的设定？' : '已核对两份设定？')

function copy(value: ConstraintEntry[]): ConstraintEntry[] { return value.map(entry => ({ ...entry })) }
function cacheKey(): string { return `yantai:constraints-draft:${activeWorkId.value}` }
function message(error: unknown): string { return error instanceof Error ? error.message : '操作未完成，请稍后重试。' }
function replaceEditor(value: ConstraintEntry[], original: ConstraintEntry[], version: number) {
  replacing = true
  entries.value = copy(value)
  baseline.value = copy(original)
  baseVersion.value = version
  replacing = false
}
function persistDraft(): boolean {
  if (!initialized || replacing) return true
  try {
    if (dirty.value) {
      const draft: LocalDraft = { schema: 1, workId: activeWorkId.value, baseVersion: baseVersion.value, baseline: copy(baseline.value), entries: copy(entries.value) }
      localStorage.setItem(cacheKey(), JSON.stringify(draft))
    } else localStorage.removeItem(cacheKey())
    storageError.value = ''
    return true
  } catch {
    storageError.value = '浏览器暂存不可用。当前输入仍在页面中，请保存成功后再关闭或刷新。'
    return false
  }
}
function isEntryList(value: unknown): value is ConstraintEntry[] {
  return Array.isArray(value) && value.length <= 30 && value.every(entry => entry && typeof entry.id === 'string' && typeof entry.title === 'string' && typeof entry.content === 'string' && typeof entry.enabled === 'boolean')
}
function restoreDraft(current: ConstraintsState) {
  try {
    const raw = localStorage.getItem(cacheKey())
    if (!raw) return
    const cached: unknown = JSON.parse(raw)
    if (!cached || typeof cached !== 'object') throw new Error('invalid')
    const draft = cached as Partial<LocalDraft>
    if (draft.schema !== 1 || draft.workId !== activeWorkId.value || !Number.isInteger(draft.baseVersion) || (draft.baseVersion ?? -1) < 0 || !isEntryList(draft.entries) || !isEntryList(draft.baseline)) throw new Error('invalid')
    if (JSON.stringify(draft.entries) === JSON.stringify(draft.baseline)) { localStorage.removeItem(cacheKey()); return }
    // A saved response may have arrived just before the browser closed.
    if (JSON.stringify(draft.entries) === JSON.stringify(current.entries)) { localStorage.removeItem(cacheKey()); return }
    replaceEditor(draft.entries, draft.baseline, draft.baseVersion!)
    conflict.value = draft.baseVersion !== current.version || JSON.stringify(draft.baseline) !== JSON.stringify(current.entries)
    serverExpanded.value = conflict.value
    info.value = conflict.value ? '已恢复本机未保存的编辑。服务器版本已经变化，请先对照两份设定；本机编辑没有被覆盖。' : '已恢复本机未保存的编辑。保存后才会用于新的生成任务。'
  } catch { storageError.value = '本机恢复稿暂时无法读取，已展示服务器上的设定；不会自动覆盖服务器内容。' }
}
watch(entries, () => { if (initialized && !replacing) { validation.value = []; info.value = ''; persistDraft() } }, { deep: true, flush: 'sync' })

async function loadState(initial = false) {
  const sequence = ++readSequence
  const workId = activeWorkId.value
  loading.value = true
  loadError.value = ''
  try {
    const result = await api<ConstraintsState>(`/works/${workId}/constraints`)
    if (!alive || workId !== activeWorkId.value || sequence !== readSequence) return
    if (serverState.value && result.version < serverState.value.version) return
    serverState.value = result
    if (!initialized || initial) {
      replaceEditor(result.entries, result.entries, result.version)
      initialized = true
      restoreDraft(result)
    } else if (!dirty.value && !conflict.value) {
      replaceEditor(result.entries, result.entries, result.version)
      persistDraft()
      info.value = '已读取最新设定。'
    } else {
      conflict.value = result.version !== baseVersion.value || JSON.stringify(result.entries) !== JSON.stringify(baseline.value)
      if (conflict.value) serverExpanded.value = true
      info.value = conflict.value ? '服务器有不同版本，当前编辑仍然保留。请核对后选择如何继续。' : '已读取服务器版本，当前未保存的输入仍保留。'
    }
  } catch (failure) {
    if (alive && workId === activeWorkId.value && sequence === readSequence) loadError.value = message(failure)
  } finally { if (alive && workId === activeWorkId.value && sequence === readSequence) loading.value = false }
}
async function saveChanges() {
  if (!canSave.value) return
  validation.value = validateConstraints(entries.value)
  if (validation.value.length) return
  saving.value = true
  error.value = ''
  info.value = ''
  const workId = activeWorkId.value
  const sequence = ++saveSequence
  ++readSequence
  const snapshot = copy(entries.value)
  const expected = baseVersion.value
  try {
    const result = await api<ConstraintsState>(`/works/${workId}/constraints`, json('PUT', { expected_version: expected, entries: snapshot }))
    if (!alive || sequence !== saveSequence || workId !== activeWorkId.value) return
    if (serverState.value && result.version < serverState.value.version) {
      conflict.value = true
      serverExpanded.value = true
      error.value = '保存已返回，但服务器已有更新版本。当前编辑仍保留，请对照后处理。'
      return
    }
    serverState.value = result
    // Inputs are disabled while saving; retain any unexpected programmatic edits.
    if (JSON.stringify(entries.value) === JSON.stringify(snapshot)) replaceEditor(result.entries, result.entries, result.version)
    else replaceEditor(entries.value, result.entries, result.version)
    conflict.value = false
    persistDraft()
    info.value = '关键设定已保存，会用于之后的起草、规划和局部改写。'
    emit('saved', result)
    emit('notice', '关键设定已保存。已生成的剧情不会自动改变。')
  } catch (failure) {
    if (!alive || sequence !== saveSequence || workId !== activeWorkId.value) return
    error.value = message(failure)
    if (failure instanceof ApiError && failure.status === 409) {
      conflict.value = true
      serverExpanded.value = true
      await loadState()
    }
  } finally { if (alive && sequence === saveSequence && workId === activeWorkId.value) saving.value = false }
}
async function addEntry() {
  if (entries.value.length >= 30 || saving.value || loading.value) return
  const id = `rule_${crypto.randomUUID().replaceAll('-', '')}`
  entries.value.push({ id, title: '', content: '', enabled: true })
  await nextTick()
  panel.value?.querySelector<HTMLInputElement>(`#constraint-title-${id}`)?.focus()
}
function removeEntry(index: number) { if (!saving.value && !loading.value) entries.value.splice(index, 1) }
async function ask(action: PendingAction) {
  if (saving.value) return
  confirmationFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  pendingAction.value = action
  await nextTick()
  confirmation.value?.querySelector<HTMLElement>('button')?.focus()
}
async function cancelPrompt() {
  pendingAction.value = null
  await nextTick()
  if (confirmationFocus?.isConnected) confirmationFocus.focus()
  else panel.value?.focus()
}
function requestClose() {
  if (saving.value) return
  if (pendingAction.value) return
  if (dirty.value) { persistDraft(); void ask('close') }
  else emit('close')
}
function keepAndClose() { if (!saving.value && persistDraft()) emit('close') }
function discardAndClose() {
  if (saving.value) return
  try { localStorage.removeItem(cacheKey()) }
  catch { storageError.value = '无法清除本机恢复稿。请先保存设定，或继续编辑后再试。'; return }
  replaceEditor(baseline.value, baseline.value, baseVersion.value)
  emit('close')
}
async function confirmResolution() {
  const current = serverState.value
  if (!current || saving.value || loading.value) return
  if (pendingAction.value === 'replace') replaceEditor(current.entries, current.entries, current.version)
  else if (pendingAction.value === 'rebase') replaceEditor(entries.value, current.entries, current.version)
  else return
  conflict.value = false
  validation.value = []
  error.value = ''
  info.value = dirty.value ? '已明确选择保留当前编辑。请继续核对并点击保存，届时会替换服务器上的整份关键设定。' : '已载入服务器稿。'
  persistDraft()
  await cancelPrompt()
}
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault(); event.stopImmediatePropagation()
    if (!saving.value) { if (pendingAction.value) void cancelPrompt(); else requestClose() }
    return
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault(); event.stopImmediatePropagation()
    if (!pendingAction.value) void saveChanges()
    return
  }
  if (event.key !== 'Tab') return
  const scope = pendingAction.value ? confirmation.value : panel.value
  if (!scope) return
  const elements = Array.from(scope.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]')).filter(element => element.getClientRects().length > 0 && !element.closest('[inert]'))
  const first = elements[0], last = elements[elements.length - 1]
  if (!first || !last) { event.preventDefault(); scope.focus(); return }
  if (event.shiftKey && (document.activeElement === first || !scope.contains(document.activeElement) || document.activeElement === scope)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || !scope.contains(document.activeElement) || document.activeElement === scope)) { event.preventDefault(); first.focus() }
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (saving.value || (dirty.value && !persistDraft())) { event.preventDefault(); event.returnValue = '' }
}
watch(() => props.work.id, workId => {
  persistDraft()
  ++readSequence; ++saveSequence
  initialized = false
  activeWorkId.value = workId
  replaceEditor([], [], 0)
  serverState.value = null; conflict.value = false; saving.value = false
  pendingAction.value = null; error.value = ''; info.value = ''; storageError.value = ''; validation.value = []
  void loadState(true)
})
onMounted(async () => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  window.addEventListener('keydown', onKeys, true)
  window.addEventListener('beforeunload', beforeUnload)
  const initial = loadState(true)
  await nextTick()
  panel.value?.focus()
  await initial
  if (!alive || !props.initialEntryId || loadError.value) return
  await nextTick()
  const target = document.getElementById(`constraint-title-${props.initialEntryId}`)
  if (target && panel.value?.contains(target)) target.closest('article')?.scrollIntoView({ block: 'center' })
  else info.value = '搜索中的设定已更新，请核对当前列表。'
})
onBeforeUnmount(() => {
  persistDraft()
  alive = false
  ++readSequence; ++saveSequence
  window.removeEventListener('keydown', onKeys, true)
  window.removeEventListener('beforeunload', beforeUnload)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="constraints-backdrop" @click.self="requestClose">
    <section ref="panel" class="constraints-dialog" role="dialog" aria-modal="true" aria-labelledby="constraints-title" tabindex="-1">
      <div class="constraints-main" :inert="pendingAction ? true : undefined">
        <header class="dialog-heading"><span class="dialog-symbol"><ShieldCheck :size="25" /></span><div><span class="eyebrow">{{ work.title }}</span><h2 id="constraints-title">为故事守住关键设定</h2><p>把不能遗漏的规则写清楚，让每一次创作都有据可依。</p></div><button class="icon-button" aria-label="关闭关键设定" :disabled="saving" @click="requestClose"><X :size="22" /></button></header>
        <div class="constraints-body">
          <div class="principle"><ShieldCheck :size="19" /><p>已保存并开启的设定用于之后的正文起草、规划和局部改写。关闭某条设定后不会带入新任务；设定不是已发生的事实，也不会自动改写已有剧情。</p></div>
          <div v-if="loadError" class="feedback error" role="alert"><CircleAlert :size="18" /><span>{{ loadError }}</span><button class="secondary compact" :disabled="loading || saving" @click="loadState(!initialized)"><RefreshCw :size="15" />重新读取</button></div>
          <div v-if="error" class="feedback error" role="alert"><CircleAlert :size="18" /><span>{{ error }}</span></div>
          <div v-if="info" class="feedback info" role="status"><Check :size="18" /><span>{{ info }}</span></div>
          <div v-if="storageError" class="feedback warning" role="status"><CircleAlert :size="18" /><span>{{ storageError }}</span></div>
          <div v-if="validation.length" class="feedback error" role="alert"><CircleAlert :size="18" /><ul><li v-for="item in validation" :key="item">{{ item }}</li></ul></div>
          <section v-if="conflict" class="conflict-panel"><div class="conflict-title"><CircleAlert :size="20" /><div><h3>服务器版本已变化，先核对再保存</h3><p>你的编辑保留在下方。当前基于 v{{ baseVersion }}，服务器为 {{ serverState ? `v${serverState.version}` : '待读取' }}；不会自动覆盖或重试。</p></div></div><button class="text-button" :disabled="loading || saving" @click="loadState()"><RefreshCw :size="15" />重新读取服务器稿</button><details v-if="serverState" :open="serverExpanded" class="server-copy" @toggle="serverExpanded = ($event.target as HTMLDetailsElement).open"><summary>查看服务器稿 · {{ serverState.entries.length }} 条</summary><article v-for="entry in serverState.entries" :key="entry.id"><div><strong>{{ entry.title }}</strong><span>{{ entry.enabled ? '开启' : '关闭' }}</span></div><p>{{ entry.content }}</p></article><p v-if="!serverState.entries.length" class="empty-server">服务器上尚无关键设定。</p></details><div v-if="serverState" class="conflict-actions"><button class="secondary compact" :disabled="loading || saving || !!loadError" @click="ask('replace')">载入服务器稿</button><button class="secondary compact" :disabled="loading || saving || !!loadError" @click="ask('rebase')">已核对，保留我的编辑</button></div></section>
          <div class="list-heading"><div><h3>这本书的写作约定</h3><p>{{ enabledCount }} 条开启 · {{ entries.length }} / 30 条</p></div><span :class="{ 'over-limit': totalLength > 16000 }">{{ totalLength.toLocaleString() }} / 16,000 字符</span></div>
          <div v-if="loading && !initialized" class="loading-state"><LoaderCircle :size="24" class="spinning" /><p>正在读取关键设定…</p></div>
          <fieldset v-else-if="initialized" class="constraints-fields" :disabled="saving || loading">
            <article v-for="(entry, index) in entries" :key="entry.id" class="constraint-card" :class="{ inactive: !entry.enabled, 'search-target': entry.id === initialEntryId }">
              <div class="entry-heading"><span class="entry-number">{{ String(index + 1).padStart(2, '0') }}</span><label class="toggle-label"><input v-model="entry.enabled" type="checkbox" /><span>{{ entry.enabled ? '开启 · 新任务带入' : '关闭 · 新任务不带入' }}</span></label><button class="icon-button delete-entry" :aria-label="`删除第 ${index + 1} 条设定`" @click="removeEntry(index)"><Trash2 :size="17" /></button></div>
              <div class="field-label"><label :for="`constraint-title-${entry.id}`">设定标题</label><span :class="{ 'over-limit': constraintCharCount(entry.title) > 80 }">{{ constraintCharCount(entry.title) }} / 80</span></div><input :id="`constraint-title-${entry.id}`" v-model="entry.title" placeholder="例如：系统奖励的边界" />
              <div class="field-label"><label :for="`constraint-content-${entry.id}`">具体约束</label><span :class="{ 'over-limit': constraintCharCount(entry.content) > 1000 }">{{ constraintCharCount(entry.content) }} / 1,000</span></div><textarea :id="`constraint-content-${entry.id}`" v-model="entry.content" rows="3" placeholder="例如：系统只能给予技艺感悟，不能凭空提升内力；主角仍需自行练习。" />
            </article>
            <div v-if="!entries.length" class="empty-state"><FileText :size="30" /><h3>先记下最重要的一条</h3><p>人物底线、世界规则、能力限制或叙事要求，都可以放在这里。无需重复整份总纲。</p></div>
            <button class="add-entry secondary" :disabled="entries.length >= 30" @click="addEntry"><Plus :size="18" />{{ entries.length >= 30 ? '已达到 30 条上限' : '添加关键设定' }}</button>
          </fieldset>
        </div>
        <footer class="dialog-footer"><p><span :class="{ 'dirty-dot': dirty }"></span>{{ saving ? '正在保存，请稍候…' : conflict ? '需先处理版本差异' : dirty ? storageError ? '未保存，且本机暂存失败' : '未保存 · 已在本浏览器暂存' : initialized ? `已保存 · v${baseVersion}` : '待读取' }}</p><div><button class="secondary" :disabled="saving" @click="requestClose">关闭</button><button class="primary" :disabled="!canSave" @click="saveChanges"><LoaderCircle v-if="saving" :size="17" class="spinning" /><Save v-else :size="17" />保存关键设定</button></div></footer>
      </div>
      <div v-if="pendingAction" class="confirmation-layer"><section ref="confirmation" class="confirmation" role="alertdialog" aria-modal="true" aria-labelledby="constraints-confirm-title" aria-describedby="constraints-confirm-copy" tabindex="-1"><CircleAlert :size="25" /><h3 id="constraints-confirm-title">{{ confirmationTitle }}</h3><p id="constraints-confirm-copy">{{ pendingAction === 'close' ? '未保存的修改还不会用于生成。你可以继续编辑，或保留在本浏览器，稍后回来保存。' : pendingAction === 'replace' ? '这会用服务器稿替换当前编辑，当前未保存的内容将被放弃。' : '这会保留你现在的编辑，并以服务器最新版本作为保存基础。之后点击保存时，会替换服务器上的整份设定；请确认已补齐需要保留的内容。' }}</p><p v-if="storageError && pendingAction === 'close'" class="prompt-error">{{ storageError }}</p><div class="confirmation-actions"><button class="secondary" @click="cancelPrompt">继续编辑</button><template v-if="pendingAction === 'close'"><button class="danger-link" @click="discardAndClose">放弃修改并关闭</button><button class="primary" @click="keepAndClose">保留本机稿并关闭</button></template><button v-else class="primary" :disabled="loading || saving" @click="confirmResolution">{{ pendingAction === 'replace' ? '载入服务器稿' : '以当前编辑继续' }}</button></div></section></div>
    </section>
  </div>
</template>

<style scoped>
.constraints-backdrop { position: fixed; inset: 0; z-index: 140; display: grid; place-items: center; padding: 26px; background: #10142680; backdrop-filter: blur(5px); }
.constraints-dialog { width: min(880px, 100%); max-height: min(880px, calc(100dvh - 52px)); position: relative; overflow: hidden; border: 1px solid var(--line); border-radius: 22px; background: var(--surface); color: var(--text); box-shadow: var(--shadow); outline: none; }
.constraints-main { display: flex; flex-direction: column; max-height: inherit; }
.dialog-heading { display: flex; align-items: flex-start; gap: 15px; padding: 27px 30px 23px; border-bottom: 1px solid var(--line); }
.dialog-symbol { display: grid; place-items: center; width: 49px; height: 49px; flex-shrink: 0; color: var(--accent-ink); background: var(--soft); border-radius: 15px; }
.dialog-heading > div { min-width: 0; }
.eyebrow { font-size: 14px; color: var(--muted); overflow-wrap: anywhere; }
.dialog-heading h2 { margin: 5px 0 6px; font-size: 22px; line-height: 1.45; }
.dialog-heading p { margin: 0; font-size: 14px; line-height: 1.8; color: var(--text-secondary); }
.dialog-heading > button { margin-left: auto; flex-shrink: 0; }
.constraints-body { padding: 23px 30px 27px; overflow-y: auto; overscroll-behavior: contain; }
.principle { display: flex; gap: 11px; align-items: flex-start; padding: 15px 17px; border-radius: 13px; background: var(--soft); color: var(--accent-ink); }
.principle > svg { flex-shrink: 0; margin-top: 4px; }
.principle p { margin: 0; font-size: 14px; line-height: 1.85; }
.feedback { display: flex; align-items: flex-start; gap: 9px; padding: 12px 14px; border-radius: 10px; margin-top: 14px; font-size: 14px; line-height: 1.8; overflow-wrap: anywhere; }
.feedback > svg { flex-shrink: 0; margin-top: 3px; }
.feedback > span { flex: 1; }
.feedback ul { margin: 0; padding-left: 20px; }
.error { background: var(--error-bg); color: var(--error-text); }
.warning { background: var(--warning-bg); color: var(--warning-text); }
.info { background: var(--info-bg); color: var(--info-text); }
.list-heading { display: flex; justify-content: space-between; align-items: center; gap: 16px; margin: 25px 0 16px; }
.list-heading h3 { margin: 0 0 5px; font-size: 17px; }
.list-heading p, .list-heading > span { margin: 0; color: var(--muted); font-size: 14px; }
.constraints-fields { margin: 0; padding: 0; border: 0; min-width: 0; }
.constraint-card { padding: 18px 20px 20px; border: 1px solid var(--line); background: var(--surface); border-radius: 14px; margin-bottom: 14px; }
.constraint-card.inactive { background: var(--surface-soft); }
.constraint-card.search-target { border-color: var(--accent-ink); }
.entry-heading { display: flex; align-items: center; gap: 12px; margin-bottom: 15px; }
.entry-number { color: var(--accent-ink); background: var(--soft); border-radius: 8px; padding: 5px 8px; font-size: 14px; font-weight: 600; }
.toggle-label { display: flex; align-items: center; gap: 9px; font-size: 14px; color: var(--text-secondary); cursor: pointer; margin: 0; font-weight: 400; }
.toggle-label input { width: 17px; height: 17px; min-height: 0; margin: 0; accent-color: var(--accent); flex-shrink: 0; }
.delete-entry { margin-left: auto; }
.field-label { display: flex; justify-content: space-between; gap: 12px; align-items: center; margin: 13px 0 8px; }
.field-label label { margin: 0; color: var(--text-secondary); font-size: 14px; font-weight: 600; }
.field-label > span { font-size: 14px; color: var(--muted); }
.constraint-card > input, .constraint-card textarea { width: 100%; border: 1px solid var(--line); border-radius: 9px; background: var(--surface); color: var(--text); font: inherit; font-size: 16px; line-height: 1.7; padding: 10px 12px; }
.constraint-card textarea { resize: vertical; min-height: 100px; }
.constraint-card input::placeholder, .constraint-card textarea::placeholder { color: var(--muted); }
.over-limit, .field-label .over-limit, .list-heading .over-limit { color: var(--error-text); }
.loading-state, .empty-state { text-align: center; padding: 34px 24px; color: var(--muted); }
.empty-state > svg { color: var(--accent-ink); margin-bottom: 10px; }
.empty-state h3 { color: var(--text); font-size: 18px; margin: 0 0 9px; }
.empty-state p { max-width: 440px; margin: auto; font-size: 16px; line-height: 1.8; }
.add-entry { justify-content: center; width: 100%; border-style: dashed !important; min-height: 47px; }
.conflict-panel { padding: 17px; border: 1px solid var(--line); border-radius: 13px; margin-top: 16px; background: var(--surface-soft); }
.conflict-title { display: flex; gap: 10px; }
.conflict-title > svg { flex-shrink: 0; color: var(--warning-text); margin-top: 2px; }
.conflict-title h3 { font-size: 16px; margin: 0 0 6px; }
.conflict-title p { margin: 0; color: var(--text-secondary); font-size: 14px; line-height: 1.8; }
.conflict-panel > button { margin: 10px 0; }
.server-copy { padding: 12px 14px; background: var(--surface); border: 1px solid var(--line); border-radius: 9px; margin-top: 4px; }
.server-copy summary { cursor: pointer; font-size: 14px; font-weight: 600; }
.server-copy article { padding-top: 15px; margin-top: 14px; border-top: 1px solid var(--line); }
.server-copy article > div { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.server-copy strong { font-size: 16px; overflow-wrap: anywhere; }
.server-copy article span { white-space: nowrap; font-size: 14px; color: var(--muted); }
.server-copy article p { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 16px; line-height: 1.8; margin: 8px 0 0; }
.empty-server { font-size: 14px; color: var(--muted); }
.conflict-actions { display: flex; flex-wrap: wrap; gap: 9px; margin-top: 13px; }
.dialog-footer { padding: 19px 30px; display: flex; justify-content: space-between; align-items: center; gap: 15px; border-top: 1px solid var(--line); background: var(--surface); }
.dialog-footer p { margin: 0; color: var(--muted); font-size: 14px; display: flex; gap: 7px; align-items: center; }
.dirty-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--warning-text); flex-shrink: 0; }
.dialog-footer > div { display: flex; gap: 9px; }
.constraints-dialog button { font: inherit; font-size: 14px; cursor: pointer; }
.primary, .secondary { display: inline-flex; align-items: center; justify-content: center; gap: 8px; border: 1px solid var(--line); padding: 10px 15px; min-height: 42px; border-radius: 9px; font-weight: 600 !important; }
.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.primary:hover:not(:disabled) { background: var(--accent-dark); }
.secondary { background: var(--surface); color: var(--text-secondary); }
.secondary:hover:not(:disabled), .icon-button:hover:not(:disabled) { background: var(--surface-hover); color: var(--text); }
.compact { min-height: 35px; padding: 6px 11px; }
.icon-button { display: inline-grid; place-items: center; padding: 7px; border: 0; border-radius: 7px; background: transparent; color: var(--muted); }
.text-button, .danger-link { display: inline-flex; align-items: center; justify-content: center; gap: 6px; border: 0; background: none; color: var(--accent-ink); padding: 7px 0; }
.danger-link { color: var(--error-text); }
button:disabled, fieldset:disabled button { opacity: .5; cursor: not-allowed; }
button:focus-visible, input:focus-visible, textarea:focus-visible, summary:focus-visible { outline: 2px solid var(--accent-ink); outline-offset: 3px; }
.confirmation-layer { position: absolute; inset: 0; display: grid; place-items: center; padding: 24px; background: #10142688; backdrop-filter: blur(3px); }
.confirmation { max-width: 550px; width: 100%; max-height: 100%; overflow-y: auto; border: 1px solid var(--line); border-radius: 17px; padding: 27px; background: var(--surface); color: var(--text); box-shadow: var(--shadow); outline: none; }
.confirmation > svg { color: var(--warning-text); }
.confirmation h3 { margin: 13px 0 9px; font-size: 20px; }
.confirmation p { font-size: 16px; color: var(--text-secondary); line-height: 1.85; margin: 0; }
.confirmation .prompt-error { font-size: 14px; color: var(--error-text); margin-top: 10px; }
.confirmation-actions { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 10px; margin-top: 22px; }
.spinning { animation: constraints-spin 1s linear infinite; }
@keyframes constraints-spin { to { transform: rotate(360deg); } }
@media (max-width: 640px) {
  .constraints-backdrop { padding: 10px; }
  .constraints-dialog { border-radius: 17px; max-height: calc(100dvh - 20px); }
  .dialog-heading { padding: 21px 18px 17px; gap: 10px; }
  .dialog-heading h2 { font-size: 20px; }
  .dialog-symbol { display: none; }
  .constraints-body { padding: 18px; }
  .constraint-card { padding: 15px; }
  .list-heading { flex-wrap: wrap; gap: 9px; }
  .dialog-footer { flex-wrap: wrap; padding: 15px 18px; }
  .dialog-footer > div { width: 100%; }
  .dialog-footer button { flex: 1; }
  .feedback { flex-wrap: wrap; }
  .confirmation-layer { padding: 16px; }
  .confirmation { padding: 22px 18px; }
  .confirmation-actions { flex-direction: column; }
}
@media (prefers-reduced-motion: reduce) { .spinning { animation: none; } }
</style>
