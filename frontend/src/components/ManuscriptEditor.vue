<script setup lang="ts">
import { watch, onBeforeUnmount } from 'vue'
import { useEditor, EditorContent } from '@tiptap/vue-3'
import Document from '@tiptap/extension-document'
import Paragraph from '@tiptap/extension-paragraph'
import Text from '@tiptap/extension-text'
import { UndoRedo } from '@tiptap/extensions'
import type { Editor } from '@tiptap/core'
import type { RewriteSelection } from '../rewriting'
import { selectionFromDocument, documentRangeForQuote } from '../rewriting/selection'

const props = defineProps<{ modelValue: string; chapterId: string; disabled?: boolean }>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  composition: [active: boolean]
  selection: [value: RewriteSelection | null]
}>()
let composing = false
let lastSelection: RewriteSelection | null = null

function captureSelection(activeEditor: Editor | undefined = editor.value): RewriteSelection | null {
  if (!activeEditor || composing || activeEditor.isDestroyed) lastSelection = null
  else lastSelection = selectionFromDocument(activeEditor.state.doc, activeEditor.state.selection.from, activeEditor.state.selection.to, props.chapterId)
  emit('selection', lastSelection)
  return lastSelection ? { ...lastSelection } : null
}
function getSelection(): RewriteSelection | null { return captureSelection() }
function selectQuote(start: number, end: number, quote: string): boolean {
  const activeEditor = editor.value
  if (!activeEditor || activeEditor.isDestroyed || composing) return false
  const range = documentRangeForQuote(activeEditor.state.doc, start, end, quote)
  return !!range && activeEditor.chain().focus().setTextSelection(range).scrollIntoView().run()
}
defineExpose({ getSelection, selectQuote })

function documentFor(text: string) {
  return {
    type: 'doc',
    content: text.split('\n').map((line) => ({
      type: 'paragraph',
      ...(line ? { content: [{ type: 'text', text: line }] } : {}),
    })),
  }
}

const editor = useEditor({
  extensions: [Document, Paragraph, Text, UndoRedo],
  content: documentFor(props.modelValue),
  editable: !props.disabled,
  editorProps: {
    attributes: {
      class: 'manuscript-text',
      'aria-label': '章节正文',
      'data-placeholder': '故事从这里开始。你可以直接写，也可以让 AI 先起草。',
      spellcheck: 'false',
    },
    handleDOMEvents: {
      compositionstart: () => { composing = true; emit('composition', true); captureSelection(); return false },
      compositionend: () => { composing = false; emit('composition', false); queueMicrotask(() => captureSelection()); return false },
    },
  },
  onUpdate: ({ editor: activeEditor }) => {
    emit('update:modelValue', activeEditor.getText({ blockSeparator: '\n' }))
    captureSelection(activeEditor)
  },
  onSelectionUpdate: ({ editor: activeEditor }) => { captureSelection(activeEditor) },
  onCreate: ({ editor: activeEditor }) => { captureSelection(activeEditor) },
})

watch(() => props.modelValue, (value) => {
  if (editor.value && editor.value.getText({ blockSeparator: '\n' }) !== value) {
    editor.value.commands.setContent(documentFor(value), { emitUpdate: false })
  }
  captureSelection()
})
watch(() => props.chapterId, () => { composing = false; emit('composition', false); captureSelection() })
watch(() => props.disabled, (value) => { editor.value?.setEditable(!value, false) })

onBeforeUnmount(() => editor.value?.destroy())
</script>

<template>
  <EditorContent :editor="editor" />
</template>
