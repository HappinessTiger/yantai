<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { BookOpen, ChevronDown, CircleAlert, Eye, FileText, LoaderCircle, RefreshCw, Settings2, ShieldCheck, Sparkles, X } from 'lucide-vue-next'
import type { GenerationPreview } from '../constraints'

const props = defineProps<{ preview: GenerationPreview; busy: boolean; error: string; configured: boolean }>()
const emit = defineEmits<{ close: []; refresh: []; generate: []; settings: [] }>()
const panel = ref<HTMLElement | null>(null)
const shortcutNotice = ref('')
let previousFocus: HTMLElement | null = null
interface PreviewRow { label: string; text: string; depth: number; group: boolean }
const labels: Record<string, string> = {
  id: '标识', title: '标题', content: '内容', enabled: '是否开启', version: '版本', entries: '条目',
  premise: '核心冲突', characters: '人物', name: '名称', description: '说明', world_rules: '世界规则', chapter_goal: '本章目标',
  chapter_number: '来源章节', revision_id: '来源确认稿标识', source_revision_id: '来源确认稿标识', text: '原文', excerpt_only: '是否仅保留尾部片段',
  summary: '概要', kind: '类别', subject: '主体', detail: '具体内容', evidence: '原文证据', items: '选入的章节记忆',
  available_chapters: '可用记忆章节数', selected_chapters: '本次选入章节数', omitted_entries: '未选入的条目数', stale_chapters: '待复核记忆章节数',
  number: '章号', start_chapter: '起始章', end_chapter: '结束章', goal: '推进目标', beats: '情节节点',
  location_ids: '关联县域标识', parent_id: '上级地区标识', key_places: '主要地点', x: '横向坐标', y: '纵向坐标',
  from_id: '起点标识', to_id: '终点标识', label: '连接说明', role: '角色定位', motivation: '动机',
  personality: '性格与处事方式', landmarks: '主要地点', volumes: '分卷', chapters: '章节', regions: '地区', links: '地区连接',
}
const metadataKeys = new Set(['chapter', 'target_words', 'genre', 'plan_version'])
const structuredKeys = new Set(['constraints', 'confirmed_text', 'plan', 'setup', 'memory'])
const metadata = computed(() => props.preview.sections.filter(section => metadataKeys.has(section.key)))
const task = computed(() => props.preview.sections.find(section => section.key === 'task'))
const materialSections = computed(() => props.preview.sections.filter(section => !metadataKeys.has(section.key) && section.key !== 'task').map(section => ({ ...section, rows: readableRows(section.content, section.key) })))
const actionLabel = computed(() => props.preview.operation === 'first' ? '开始生成首章' : props.preview.operation === 'regenerate' ? `生成第 ${props.preview.chapter_number} 章新候选` : `开始生成第 ${props.preview.chapter_number} 章`)
const operationLabel = computed(() => props.preview.operation === 'first' ? '首章起草' : props.preview.operation === 'regenerate' ? '本章重新生成' : '承接前文续写')
const canGenerate = computed(() => !props.busy && !props.error && props.configured && !!props.preview.context_token)

function readableRows(content: string, key: string): PreviewRow[] {
  const rows: PreviewRow[] = []
  function walk(value: unknown, label = '', depth = 0) {
    if (Array.isArray(value)) {
      if (!value.length) { rows.push({ label, text: '（无条目）', depth, group: false }); return }
      if (label) rows.push({ label, text: '', depth, group: true })
      value.forEach((item, index) => walk(item, `第 ${index + 1} 项`, depth + (label ? 1 : 0)))
    } else if (value !== null && typeof value === 'object') {
      const pairs = Object.entries(value)
      if (!pairs.length) { rows.push({ label, text: '（无内容）', depth, group: false }); return }
      if (label) rows.push({ label, text: '', depth, group: true })
      pairs.forEach(([key, item]) => walk(item, labels[key] ?? key, depth + (label ? 1 : 0)))
    } else {
      const text = value === null ? '（未提供）' : typeof value === 'boolean' ? value ? '是' : '否' : String(value)
      rows.push({ label, text: text || '（空）', depth, group: false })
    }
  }
  try {
    if (structuredKeys.has(key)) walk(JSON.parse(content))
    else if (key === 'setup_request') {
      // The initial setup request contains explanatory prose followed by a JSON payload.
      const marker = content.indexOf('\n\n{')
      if (marker >= 0) {
        const value: unknown = JSON.parse(content.slice(marker + 2))
        rows.push({ label: '', text: content.slice(0, marker), depth: 0, group: false })
        walk(value)
      } else rows.push({ label: '', text: content || '（未填写）', depth: 0, group: false })
    } else rows.push({ label: '', text: content || '（未填写）', depth: 0, group: false })
  } catch { rows.push({ label: '', text: content || '（未填写）', depth: 0, group: false }) }
  return rows
}
function close() { if (!props.busy) emit('close') }
function refresh() { if (!props.busy) { shortcutNotice.value = ''; emit('refresh') } }
function settings() { if (!props.busy) emit('settings') }
function generate() { if (canGenerate.value) emit('generate') }
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close(); return }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault(); event.stopImmediatePropagation()
    shortcutNotice.value = '这里是只读预览，无需保存。需要更新资料时，可关闭后修改，再重新读取。'
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const scope = panel.value
  const elements = Array.from(scope.querySelectorAll<HTMLElement>('button:not(:disabled), summary, [tabindex="0"]')).filter(element => element.getClientRects().length > 0)
  const first = elements[0], last = elements[elements.length - 1]
  if (!first || !last) { event.preventDefault(); scope.focus(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === scope || !scope.contains(document.activeElement))) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || document.activeElement === scope || !scope.contains(document.activeElement))) { event.preventDefault(); first.focus() }
}
onMounted(async () => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  window.addEventListener('keydown', onKeys, true)
  await nextTick()
  panel.value?.focus()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeys, true)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="preview-backdrop" @click.self="close">
    <section ref="panel" class="preview-dialog" role="dialog" aria-modal="true" aria-labelledby="generation-preview-title" tabindex="-1">
      <header class="preview-heading"><span class="heading-symbol"><Eye :size="25" /></span><div><span class="eyebrow">{{ operationLabel }} · 第 {{ preview.chapter_number }} 章</span><h2 id="generation-preview-title">这一章会参考什么</h2><p>先看清带入的资料，再决定是否开始生成。</p></div><button class="icon-button" aria-label="关闭参考资料预览" :disabled="busy" @click="close"><X :size="22" /></button></header>
      <div class="preview-body">
        <section class="scope-panel"><div class="scope-title"><ShieldCheck :size="20" /><h3>资料范围与使用边界</h3><span>只读预览 · 不调用 AI</span></div><ul v-if="preview.warnings.length"><li v-for="(warning, index) in preview.warnings" :key="index">{{ warning }}</li></ul><p v-else>预览展示本次生成将参考的资料，不能据此认定模型已读过全书。未来规划与已发生的剧情需要区分。</p></section>
        <div v-if="error" class="feedback error" role="alert"><CircleAlert :size="19" /><div><strong>这份预览暂时不能用于生成</strong><p>{{ error }}</p><p>请重新读取最新资料，成功后再开始生成。</p></div><button class="secondary compact" :disabled="busy" @click="refresh"><RefreshCw :size="15" />重新读取</button></div>
        <div v-if="shortcutNotice" class="feedback info" role="status"><FileText :size="18" /><p>{{ shortcutNotice }}</p></div>
        <dl v-if="metadata.length" class="metadata-grid"><div v-for="section in metadata" :key="section.key"><dt>{{ section.title }}</dt><dd>{{ section.content || '未提供' }}</dd></div></dl>
        <section v-if="task" class="task-panel"><span><BookOpen :size="17" />本次任务</span><p>{{ task.content }}</p></section>
        <div class="materials-heading"><div><h3>本次带入的参考资料</h3><p>展开可查看完整内容和已提供的来源标识。</p></div><span>{{ materialSections.length }} 组资料</span></div>
        <div class="materials-list"><details v-for="section in materialSections" :key="`${preview.work_id}:${preview.context_token}:${section.key}`" class="material-section" :open="section.key === 'constraints' || section.key === 'instruction'"><summary><span class="section-icon"><ShieldCheck v-if="section.key === 'constraints'" :size="18" /><FileText v-else :size="18" /></span><span class="section-title">{{ section.title }}</span><span class="section-count">{{ Array.from(section.content).length.toLocaleString() }} 字符</span><ChevronDown class="disclosure-icon" :size="17" /></summary><div class="material-content"><div v-for="(row, index) in section.rows" :key="index" class="preview-row" :class="{ 'row-group': row.group, 'row-plain': !row.label }" :style="{ '--row-indent': `${Math.min(row.depth, 4) * 14}px` }"><strong v-if="row.label">{{ row.label }}</strong><p v-if="!row.group">{{ row.text }}</p></div></div></details></div>
        <p v-if="!materialSections.length" class="empty-materials">此次预览没有返回参考资料。可以重新读取后查看。</p>
        <div v-if="!configured" class="feedback warning"><Settings2 :size="19" /><div><strong>预览资料不需要配置模型</strong><p>准备开始生成时，请先填写正文模型设置。</p></div><button class="secondary compact" :disabled="busy" @click="settings">设置正文模型</button></div>
        <p class="boundary-note">已确认原文用于判断实际剧情，规划路线用于指导将来写作。关键设定和记忆不会自动改变已有章节。</p>
      </div>
      <footer class="preview-footer"><p>{{ busy ? '正在处理，请稍候…' : '点击生成才会调用模型，并可能产生服务费用。' }}</p><div><button class="secondary" :disabled="busy" @click="refresh"><RefreshCw :size="16" />重新读取资料</button><button class="primary" :disabled="!canGenerate" @click="generate"><LoaderCircle v-if="busy" class="spinning" :size="17" /><Sparkles v-else :size="17" />{{ actionLabel }}</button></div></footer>
    </section>
  </div>
</template>

<style scoped>
.preview-backdrop { position: fixed; inset: 0; z-index: 140; padding: 26px; display: grid; place-items: center; background: #10142680; backdrop-filter: blur(5px); }
.preview-dialog { width: min(920px, 100%); max-height: min(920px, calc(100dvh - 52px)); display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: 22px; background: var(--surface); color: var(--text); box-shadow: var(--shadow); outline: none; overflow: hidden; }
.preview-heading { padding: 27px 30px 23px; display: flex; align-items: flex-start; gap: 15px; border-bottom: 1px solid var(--line); }
.heading-symbol { width: 49px; height: 49px; flex-shrink: 0; border-radius: 15px; display: grid; place-items: center; background: var(--soft); color: var(--accent-ink); }
.preview-heading > div { min-width: 0; }
.eyebrow { font-size: 14px; color: var(--muted); }
.preview-heading h2 { font-size: 22px; line-height: 1.45; margin: 5px 0 6px; }
.preview-heading p { font-size: 14px; line-height: 1.8; color: var(--text-secondary); margin: 0; }
.preview-heading > button { margin-left: auto; flex-shrink: 0; }
.preview-body { padding: 23px 30px 28px; overflow-y: auto; overscroll-behavior: contain; }
.scope-panel { padding: 17px 19px; border-radius: 13px; background: var(--soft); color: var(--accent-ink); }
.scope-title { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; }
.scope-title h3 { margin: 0; font-size: 16px; }
.scope-title span { margin-left: auto; font-size: 14px; }
.scope-panel ul { margin: 11px 0 0; padding-left: 21px; }
.scope-panel li, .scope-panel > p { font-size: 14px; line-height: 1.85; margin: 5px 0 0; }
.feedback { display: flex; gap: 11px; align-items: flex-start; padding: 14px 16px; border-radius: 11px; margin-top: 16px; font-size: 14px; line-height: 1.85; }
.feedback > svg { margin-top: 3px; flex-shrink: 0; }
.feedback > div { flex: 1; }
.feedback strong { font-size: 14px; }
.feedback p { margin: 0; font-size: 14px; overflow-wrap: anywhere; }
.error { color: var(--error-text); background: var(--error-bg); }
.info { color: var(--info-text); background: var(--info-bg); }
.warning { color: var(--warning-text); background: var(--warning-bg); }
.metadata-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(115px, 1fr)); border: 1px solid var(--line); border-radius: 12px; margin: 19px 0; background: var(--surface-soft); }
.metadata-grid > div { padding: 14px 17px; }
.metadata-grid dt { font-size: 14px; color: var(--muted); margin-bottom: 5px; }
.metadata-grid dd { font-size: 17px; font-weight: 600; color: var(--text); margin: 0; overflow-wrap: anywhere; }
.task-panel { margin: 19px 0 23px; }
.task-panel > span { display: flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 600; color: var(--accent-ink); }
.task-panel p { margin: 9px 0 0; font-size: 16px; line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; }
.materials-heading { display: flex; justify-content: space-between; align-items: center; gap: 15px; margin: 23px 0 14px; }
.materials-heading h3 { font-size: 17px; margin: 0 0 5px; }
.materials-heading p, .materials-heading > span { font-size: 14px; color: var(--muted); margin: 0; line-height: 1.7; }
.materials-heading > span { white-space: nowrap; }
.materials-list { display: grid; gap: 11px; }
.material-section { border: 1px solid var(--line); border-radius: 12px; background: var(--surface); overflow: hidden; }
.material-section > summary { display: flex; align-items: center; gap: 10px; list-style: none; padding: 15px 17px; cursor: pointer; background: var(--surface-soft); }
.material-section > summary::-webkit-details-marker { display: none; }
.section-icon { display: grid; place-items: center; color: var(--accent-ink); flex-shrink: 0; }
.section-title { font-size: 16px; font-weight: 600; }
.section-count { font-size: 14px; color: var(--muted); margin-left: auto; white-space: nowrap; }
.disclosure-icon { flex-shrink: 0; color: var(--muted); transition: transform .16s; }
.material-section[open] .disclosure-icon { transform: rotate(180deg); }
.material-content { padding: 18px 20px; border-top: 1px solid var(--line); }
.preview-row { margin: 0 0 13px var(--row-indent); padding-left: 11px; border-left: 2px solid var(--line); min-width: 0; }
.preview-row:last-child { margin-bottom: 0; }
.preview-row > strong { display: block; color: var(--text-secondary); font-size: 14px; line-height: 1.7; font-weight: 600; overflow-wrap: anywhere; }
.preview-row p { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 16px; line-height: 1.9; margin: 3px 0 0; color: var(--text); }
.preview-row.row-group { margin-top: 18px; border-color: var(--accent-ink); }
.preview-row.row-group:first-child { margin-top: 0; }
.row-group > strong { color: var(--accent-ink); font-size: 16px; }
.row-plain { margin-left: 0; padding-left: 0; border-left: none; }
.empty-materials { text-align: center; padding: 25px; font-size: 16px; color: var(--muted); }
.boundary-note { color: var(--muted); font-size: 14px; line-height: 1.85; margin: 20px 0 0; }
.preview-footer { border-top: 1px solid var(--line); padding: 19px 30px; display: flex; flex-direction: column; align-items: flex-end; gap: 12px; background: var(--surface); }
.preview-footer p { font-size: 14px; line-height: 1.7; color: var(--muted); margin: 0; }
.preview-footer > div { display: flex; gap: 10px; }
.preview-dialog button { font: inherit; font-size: 14px; cursor: pointer; }
.primary, .secondary { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 42px; padding: 10px 15px; border-radius: 9px; border: 1px solid var(--line); font-weight: 600 !important; }
.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.primary:hover:not(:disabled) { background: var(--accent-dark); }
.secondary { background: var(--surface); color: var(--text-secondary); }
.secondary:hover:not(:disabled), .icon-button:hover:not(:disabled) { background: var(--surface-hover); color: var(--text); }
.compact { padding: 6px 10px; min-height: 35px; white-space: nowrap; }
.icon-button { display: grid; place-items: center; border: 0; border-radius: 7px; padding: 7px; color: var(--muted); background: none; }
button:disabled { opacity: .5; cursor: not-allowed; }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--accent-ink); outline-offset: 3px; }
.spinning { animation: preview-spin 1s linear infinite; }
@keyframes preview-spin { to { transform: rotate(360deg); } }
@media (max-width: 640px) {
  .preview-backdrop { padding: 10px; }
  .preview-dialog { max-height: calc(100dvh - 20px); border-radius: 17px; }
  .preview-heading { padding: 21px 18px 17px; }
  .heading-symbol { display: none; }
  .preview-heading h2 { font-size: 20px; }
  .preview-body { padding: 18px; }
  .scope-title span { width: 100%; margin-left: 0; }
  .metadata-grid { grid-template-columns: 1fr 1fr; }
  .feedback { flex-wrap: wrap; }
  .feedback > button { margin-left: 29px; }
  .materials-heading { align-items: flex-start; }
  .material-section > summary { padding: 14px 12px; gap: 7px; }
  .section-count { display: none; }
  .disclosure-icon { margin-left: auto; }
  .material-content { padding: 16px 13px; }
  .preview-footer { padding: 16px 18px; align-items: stretch; }
  .preview-footer > div { flex-wrap: wrap; }
  .preview-footer button { flex: 1; white-space: nowrap; }
}
@media (prefers-reduced-motion: reduce) { .spinning { animation: none; } .disclosure-icon { transition: none; } }
</style>
