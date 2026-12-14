<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, Palette, RotateCcw, X } from 'lucide-vue-next'
import { appearance, appearancePresets, appearanceWarning, DEFAULT_APPEARANCE, setAppearance } from '../appearance'
import type { Appearance } from '../appearance'

const emit = defineEmits<{ close: [] }>()
const panel = ref<HTMLElement | null>(null)
const backgroundInput = ref(appearance.background)
const paperInput = ref(appearance.paper)
const fieldError = ref('')
let previousFocus: HTMLElement | null = null
watch(() => appearance.background, (value) => { backgroundInput.value = value })
watch(() => appearance.paper, (value) => { paperInput.value = value })

function updateColor(key: keyof Appearance, value: string) {
  fieldError.value = setAppearance({ [key]: value }) ? '' : '请输入完整的 6 位色值，例如 #F5F6FA，也可以直接使用取色器。'
}
function applyPreset(value: Appearance) {
  setAppearance({ background: value.background, paper: value.paper })
  backgroundInput.value = appearance.background
  paperInput.value = appearance.paper
  fieldError.value = ''
}
function onKeys(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); emit('close'); return }
  if (event.key !== 'Tab' || !panel.value) return
  const elements = Array.from(panel.value.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), [tabindex="0"]'))
  const first = elements[0], last = elements[elements.length - 1]
  if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
}
onMounted(async () => { previousFocus = document.activeElement as HTMLElement; await nextTick(); panel.value?.focus() })
onBeforeUnmount(() => { if (previousFocus?.isConnected) previousFocus.focus() })
</script>

<template>
  <div class="modal-backdrop appearance-backdrop" @click.self="emit('close')">
    <section ref="panel" class="modal appearance-modal" role="dialog" aria-modal="true" aria-labelledby="appearance-title" tabindex="-1" @keydown="onKeys">
      <div class="appearance-heading"><span class="appearance-icon"><Palette :size="23" /></span><div><h2 id="appearance-title">让写作空间更合心意</h2><p>选一个喜欢的底色，安静地写下去。</p></div><button class="icon-button" aria-label="关闭外观设置" @click="emit('close')"><X :size="21" /></button></div>
      <fieldset class="appearance-presets"><legend>配色预设</legend><div class="preset-grid">
        <button v-for="preset in appearancePresets" :key="preset.name" class="preset-button" :class="{ selected: appearance.background === preset.background && appearance.paper === preset.paper }" :aria-pressed="appearance.background === preset.background && appearance.paper === preset.paper" @click="applyPreset(preset)">
          <span class="preset-scene" :style="{ background: preset.background }" aria-hidden="true"><i class="preset-sidebar"></i><i class="preset-paper" :style="{ background: preset.paper }"><i></i><i></i><i></i></i><Check v-if="appearance.background === preset.background && appearance.paper === preset.paper" :size="17" /></span><span>{{ preset.name }}</span>
        </button>
      </div></fieldset>
      <div class="appearance-colors">
        <div class="color-field"><label for="background-picker">界面背景<small>书架、规划页和写作台</small></label><div class="color-inputs"><input id="background-picker" type="color" :value="appearance.background" @input="updateColor('background', ($event.target as HTMLInputElement).value)" /><input v-model="backgroundInput" aria-label="界面背景色值" spellcheck="false" maxlength="7" @change="updateColor('background', backgroundInput)" @keydown.enter.prevent="updateColor('background', backgroundInput)" /></div></div>
        <div class="color-field"><label for="paper-picker">正文纸张<small>独立调整正文编辑区</small></label><div class="color-inputs"><input id="paper-picker" type="color" :value="appearance.paper" @input="updateColor('paper', ($event.target as HTMLInputElement).value)" /><input v-model="paperInput" aria-label="正文纸张色值" spellcheck="false" maxlength="7" @change="updateColor('paper', paperInput)" @keydown.enter.prevent="updateColor('paper', paperInput)" /></div></div>
      </div>
      <p v-if="fieldError" class="appearance-error" role="alert">{{ fieldError }}</p>
      <div class="appearance-preview"><div class="preview-caption">实时预览<span>文字随底色调整</span></div><div class="preview-paper"><small>第一章 · 夜雨过青溪</small><h3>故事，从一盏灯开始。</h3><p>窗外的雨渐渐停了。她收起旧信，推开门，沿着青石路走向远处的灯火。</p></div></div>
      <p v-if="appearanceWarning" class="appearance-error" role="status">{{ appearanceWarning }}</p>
      <div class="appearance-footer"><span><Check :size="15" />{{ appearanceWarning ? '已在当前页面生效' : '即时生效，自动记住本浏览器的选择' }}</span><div><button class="button secondary" @click="applyPreset(DEFAULT_APPEARANCE)"><RotateCcw :size="15" />恢复默认</button><button class="button primary" @click="emit('close')">完成</button></div></div>
    </section>
  </div>
</template>

<style scoped>
.appearance-backdrop { z-index: 120; }
.appearance-modal { width: 680px; padding: 30px; }
.appearance-modal:focus { outline: none; }
.appearance-heading { display: flex; align-items: center; gap: 14px; margin-bottom: 28px; }
.appearance-icon { width: 46px; height: 46px; border-radius: 14px; display: grid; place-items: center; flex-shrink: 0; background: var(--soft); color: var(--accent-ink); }
.appearance-heading h2 { font-size: 1.25rem; color: var(--text); }
.appearance-heading p { color: var(--muted); font-size: .875rem; line-height: 1.8; margin-top: 5px; }
.appearance-heading > button { margin-left: auto; align-self: flex-start; }
.appearance-presets { border: 0; margin: 0; padding: 0; min-width: 0; }
.appearance-presets legend { font-size: .875rem; font-weight: 600; color: var(--text); padding: 0; margin-bottom: 12px; }
.preset-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; }
.preset-button { min-width: 0; border: 1px solid var(--line); border-radius: 11px; background: var(--surface); padding: 5px; color: var(--text-secondary); font-size: .875rem; }
.preset-button:hover { border-color: var(--accent-ink); background: var(--surface-hover); }
.preset-button.selected { border-color: var(--accent-ink); box-shadow: 0 0 0 1px var(--accent-ink); color: var(--accent-ink); }
.preset-button > span:last-child { display: block; padding: 8px 0 4px; }
.preset-scene { height: 62px; display: flex; align-items: center; border-radius: 7px; overflow: hidden; position: relative; }
.preset-sidebar { width: 18%; height: 100%; background: #20263b; }
.preset-paper { width: 58%; height: 44px; margin: 0 auto; border-radius: 3px; padding: 10px 7px; display: grid; gap: 5px; }
.preset-paper > i { display: block; height: 2px; background: #8a93a680; }
.preset-paper > i:last-child { width: 65%; }
.preset-scene > svg { position: absolute; right: 4px; bottom: 4px; color: #fff; background: #625bd0; border-radius: 50%; padding: 2px; width: 20px; height: 20px; }
.appearance-colors { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin: 24px 0; }
.color-field label { margin: 0 0 12px; color: var(--text); }
.color-field small { display: block; font-size: .875rem; font-weight: 400; color: var(--muted); margin-top: 5px; }
.color-inputs { display: flex; align-items: center; gap: 9px; }
.color-inputs input[type=color] { padding: 4px; width: 46px; height: 44px; flex-shrink: 0; cursor: pointer; border-radius: 9px; }
.color-inputs input[type=color]::-webkit-color-swatch-wrapper { padding: 0; }
.color-inputs input[type=color]::-webkit-color-swatch { border: none; border-radius: 5px; }
.color-inputs input[type=color]::-moz-color-swatch { border: none; border-radius: 5px; }
.color-inputs input:not([type=color]) { min-width: 0; font: 14px/1.5 ui-monospace, monospace; text-transform: uppercase; height: 44px; }
.appearance-preview { border: 1px solid var(--line); border-radius: 12px; padding: 17px; background: var(--app-bg); }
.preview-caption { display: flex; justify-content: space-between; gap: 10px; color: var(--text-secondary); font-size: .875rem; margin-bottom: 13px; }
.preview-caption span { color: var(--muted); }
.preview-paper { border: 1px solid var(--paper-line); padding: 24px 28px; border-radius: 8px; background: var(--paper-bg); color: var(--paper-text); }
.preview-paper small { font-size: .875rem; color: var(--paper-muted); }
.preview-paper h3 { font: 600 1.2rem/1.7 'Songti SC', SimSun, serif; margin: 9px 0; }
.preview-paper p { font: 1rem/2 'Songti SC', SimSun, serif; }
.appearance-error { color: var(--error-text); background: var(--error-bg); padding: 10px 12px; border-radius: 8px; margin: 12px 0; font-size: .875rem; line-height: 1.8; }
.appearance-footer { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 18px; border-top: 1px solid var(--line); margin-top: 24px; padding-top: 20px; }
.appearance-footer > span { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: .875rem; }
.appearance-footer > div { display: flex; gap: 9px; margin-left: auto; }
@media (max-width: 600px) {
  .appearance-modal { padding: 22px 18px; }
  .appearance-heading { gap: 10px; margin-bottom: 22px; }
  .appearance-icon { display: none; }
  .appearance-heading h2 { font-size: 1.125rem; }
  .preset-grid { gap: 6px; }
  .preset-button { padding: 3px; font-size: .875rem; }
  .preset-scene { height: 48px; }
  .preset-paper { height: 35px; padding: 8px 4px; }
  .appearance-colors { grid-template-columns: 1fr; gap: 18px; }
  .color-field { display: grid; grid-template-columns: 1fr 145px; gap: 10px; align-items: center; }
  .color-field label { margin: 0; }
  .color-field small { font-size: .8125rem; line-height: 1.6; }
  .preview-paper { padding: 20px; }
  .appearance-footer > div { width: 100%; }
  .appearance-footer .button { flex: 1; justify-content: center; }
}
</style>
