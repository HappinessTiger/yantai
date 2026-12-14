<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowRight, CircleAlert, LoaderCircle, Search, X } from 'lucide-vue-next'
import { api } from '../api'
import type { SearchCategory, WorkSearchHit, WorkSearchPage } from '../workSearch'

const props = defineProps<{ workId: string; title: string; openResult: (hit: WorkSearchHit) => Promise<void> }>()
const emit = defineEmits<{ close: [] }>()
const categories = { manuscript: '章节正文', outline: '总纲与规划', constraints: '关键设定', memory: '作品记忆', foreshadowing: '伏笔台账' }
const actions = { manuscript: '定位原文', outline: '打开规划', constraints: '打开设定', memory: '打开章节记忆', foreshadowing: '打开线索' }
const panel = ref<HTMLElement | null>(null)
const input = ref<HTMLInputElement | null>(null)
const keyword = ref('')
const category = ref<'all' | SearchCategory>('all')
const onlyConfirmed = ref(false)
const page = ref<WorkSearchPage | null>(null)
const busy = ref<'search' | 'more' | 'opening' | ''>('')
const error = ref('')
let alive = true
let previousFocus: HTMLElement | null = null

const includeManuscript = computed(() => category.value === 'all' || category.value === 'manuscript')
const trimmedKeyword = computed(() => keyword.value.trim())
const canSearch = computed(() => !!trimmedKeyword.value && Array.from(trimmedKeyword.value).length <= 100)
const formMatches = computed(() => page.value?.query === trimmedKeyword.value && page.value?.category === category.value
  && page.value?.confirmed_only === (includeManuscript.value && onlyConfirmed.value))

function message(failure: unknown) { return failure instanceof Error ? failure.message : '操作未完成，请重试。' }
async function find(more = false) {
  if (busy.value || !canSearch.value) return
  const previous = page.value
  if (more && (!formMatches.value || !previous || previous.next_offset === null)) return
  const query = new URLSearchParams({ q: trimmedKeyword.value, category: category.value,
    confirmed_only: String(includeManuscript.value && onlyConfirmed.value), offset: String(more ? previous!.next_offset : 0) })
  busy.value = more ? 'more' : 'search'
  error.value = ''
  if (!more) page.value = null
  try {
    const result = await api<WorkSearchPage>(`/works/${props.workId}/search?${query}`)
    if (alive) page.value = more && previous ? { ...result, results: [...previous.results, ...result.results] } : result
  } catch (failure) { if (alive) error.value = message(failure) }
  finally { if (alive) busy.value = '' }
}
watch([category, onlyConfirmed], () => { if (page.value && canSearch.value) void find() })

async function openHit(hit: WorkSearchHit) {
  if (busy.value) return
  busy.value = 'opening'
  error.value = ''
  try { await props.openResult(hit) }
  catch (failure) { if (alive) error.value = message(failure) }
  finally { if (alive) busy.value = '' }
}
function close() { if (busy.value !== 'opening') emit('close') }
function handleKeys(event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Escape' || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's')) {
    event.preventDefault()
    event.stopImmediatePropagation()
    if (event.key === 'Escape') close()
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const focusable = Array.from(panel.value.querySelectorAll<HTMLElement>('input:not(:disabled), select:not(:disabled), button:not(:disabled)'))
  const first = focusable[0]
  const last = focusable.at(-1)
  const outside = !focusable.includes(document.activeElement as HTMLElement)
  if (event.shiftKey && (outside || document.activeElement === first)) { event.preventDefault(); (last ?? panel.value).focus() }
  else if (!event.shiftKey && (outside || document.activeElement === last)) { event.preventDefault(); (first ?? panel.value).focus() }
}
onMounted(() => {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  input.value?.focus()
  window.addEventListener('keydown', handleKeys, true)
})
onBeforeUnmount(() => {
  alive = false
  window.removeEventListener('keydown', handleKeys, true)
  if (previousFocus?.isConnected) previousFocus.focus()
})
</script>

<template>
  <div class="modal-backdrop search-backdrop" @click.self="close">
    <section ref="panel" class="modal work-search" role="dialog" aria-modal="true" aria-labelledby="work-search-title" tabindex="-1">
      <header class="search-heading">
        <div><h2 id="work-search-title"><Search :size="22" />搜索本书</h2><p>{{ title }}</p></div>
        <button type="button" class="icon-button" aria-label="关闭搜索" :disabled="busy === 'opening'" @click="close"><X :size="22" /></button>
      </header>
      <form class="search-form" @submit.prevent="find()">
        <div class="query-row">
          <input ref="input" v-model="keyword" type="search" aria-label="搜索关键词" autocomplete="off" placeholder="输入人物、地点、别名或一段原话" :disabled="busy === 'opening'" />
          <button class="button primary compact" :disabled="!!busy || !canSearch"><Search :size="16" />搜索</button>
        </div>
        <div class="query-options">
          <label>范围 <select v-model="category" :disabled="!!busy"><option value="all">全部资料</option><option v-for="(label, key) in categories" :key="key" :value="key">{{ label }}</option></select></label>
          <label v-if="includeManuscript" class="confirm-toggle"><input v-model="onlyConfirmed" type="checkbox" :disabled="!!busy" />正文仅查当前确认稿</label>
        </div>
        <p v-if="trimmedKeyword && !canSearch" class="search-alert">关键词最多 100 字符。</p>
      </form>
      <div v-if="error" class="search-alert" role="alert"><CircleAlert :size="17" />{{ error }}</div>
      <div v-if="busy === 'search'" class="search-message" role="status"><LoaderCircle class="spin" :size="17" />正在搜索保存的内容…</div>
      <div v-else-if="page" class="search-results">
        <p class="search-caption" role="status">“{{ page.query }}” · {{ page.next_offset === null ? '' : '已显示 ' }}{{ page.results.length }} 处匹配</p>
        <p v-if="!page.results.length" class="search-message">这个范围内没有匹配。可以试试更短的原文，或者换一个范围。</p>
        <ol v-else>
          <li v-for="(hit, index) in page.results" :key="index">
            <div class="result-heading">
              <div><span>{{ categories[hit.kind] }} · {{ hit.field }} · {{ hit.status }}</span><h3>{{ hit.number === undefined ? '' : `第 ${hit.number} 章 · ` }}{{ hit.title }}</h3></div>
              <button type="button" class="button secondary compact" :disabled="!!busy" @click="openHit(hit)">{{ actions[hit.kind] }}<ArrowRight :size="15" /></button>
            </div>
            <p class="snippet">{{ hit.before }}<mark>{{ hit.match }}</mark>{{ hit.after }}</p>
          </li>
        </ol>
        <button v-if="page.next_offset !== null && formMatches" type="button" class="button secondary compact more-button" :disabled="!!busy" @click="find(true)">{{ busy === 'more' ? '正在读取…' : '加载更多' }}</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.search-backdrop { z-index: 128; }
.work-search { width: min(850px, 100%); display: flex; flex-direction: column; padding: 22px; overflow: hidden; outline: none; }
.search-heading, .query-row, .result-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.search-heading h2 { display: flex; align-items: center; gap: 8px; margin: 0; }
.search-heading h2 svg { color: var(--accent-ink); }
.search-heading p { color: var(--muted); margin: 4px 0 0; overflow-wrap: anywhere; }
.search-form { margin: 16px 0 8px; }
.query-row { align-items: stretch; }
.query-row input { min-width: 0; flex: 1; padding: 8px 12px; border: 1px solid var(--line); border-radius: 8px; }
.query-options { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; margin-top: 10px; color: var(--text-secondary); }
.query-options select { padding: 5px 9px; border-radius: 7px; border: 1px solid var(--line); }
.confirm-toggle { display: flex; align-items: center; gap: 6px; }
.search-results { min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
.search-caption { color: var(--muted); font-size: .9rem; margin: 4px 0 8px; overflow-wrap: anywhere; }
.search-message, .search-alert { display: flex; align-items: flex-start; gap: 8px; color: var(--text-secondary); margin: 10px 0; }
.search-alert { background: var(--warning-bg); color: var(--warning-text); border-radius: 8px; padding: 9px; }
.search-alert svg { flex-shrink: 0; }
.search-results ol { list-style: none; display: grid; gap: 8px; padding: 0; margin: 0; }
.search-results li { border: 1px solid var(--line); border-radius: 10px; padding: 12px; background: var(--surface-soft); }
.result-heading h3 { margin: 3px 0 0; font-size: 1rem; overflow-wrap: anywhere; }
.result-heading span { font-size: .85rem; color: var(--muted); }
.snippet { margin: 8px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.75; }
.snippet mark { background: var(--warning-bg); color: var(--warning-text); font-weight: 600; border-bottom: 1px solid currentColor; }
.more-button { margin-top: 10px; }
@media (max-width: 680px) {
  .work-search { padding: 13px; max-height: calc(100dvh - 26px); }
  .result-heading { flex-wrap: wrap; }
}
</style>
