<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { BookOpenText } from 'lucide-vue-next'
import type { Work } from '../api'
import type { CoverAsset } from '../covers'

const props = defineProps<{ work: Work & { cover?: CoverAsset | null }; compact?: boolean }>()
const failed = ref(false)
const imageUrl = computed(() => props.work.cover?.url ?? '')
watch(imageUrl, () => { failed.value = false })
</script>

<template>
  <figure class="book-cover-art" :class="{ compact, 'with-image': imageUrl && !failed }">
    <img v-if="imageUrl && !failed" :src="imageUrl" :alt="`${work.title}的作品封面`" loading="lazy" decoding="async" @error="failed = true" />
    <div v-else class="book-cover-placeholder" :aria-label="`${work.title}，${work.genre || '小说'}，尚无封面`">
      <span class="cover-rule" aria-hidden="true"></span><BookOpenText :size="compact ? 18 : 31" aria-hidden="true" /><strong>{{ work.title || '未命名作品' }}</strong><span class="cover-genre">{{ work.genre || '小说' }}</span>
    </div>
  </figure>
</template>

<style scoped>
.book-cover-art { width: 100%; aspect-ratio: 2 / 3; margin: 0; overflow: hidden; position: relative; border-radius: 10px; border: 1px solid var(--line); background: var(--surface-soft); color: var(--text); box-shadow: var(--shadow); container-type: inline-size; }
.book-cover-art > img { display: block; width: 100%; height: 100%; object-fit: contain; object-position: center; }
.book-cover-placeholder { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; padding: 27px 23px; text-align: center; background: linear-gradient(145deg, color-mix(in srgb, var(--accent) 13%, var(--surface)), var(--surface) 58%, color-mix(in srgb, var(--accent) 6%, var(--surface))); }
.cover-rule { position: absolute; inset: 14px; border: 1px solid color-mix(in srgb, var(--accent-ink) 24%, var(--line)); border-radius: 3px; pointer-events: none; }
.book-cover-placeholder > svg { color: var(--accent-ink); flex-shrink: 0; }
.book-cover-placeholder strong { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; font-family: 'Noto Serif SC', 'Songti SC', serif; font-size: clamp(1rem, 1.6vw, 1.5rem); font-weight: 600; line-height: 1.65; letter-spacing: .04em; overflow-wrap: anywhere; }
.cover-genre { font-size: .875rem; color: var(--text-secondary); }
.book-cover-art.compact { border-radius: 4px; box-shadow: none; }
.compact .book-cover-placeholder { padding: 7px 4px; gap: 5px; }
.compact .cover-rule { inset: 3px; }
.compact .book-cover-placeholder strong, .compact .cover-genre { display: none; }
@container (max-width: 180px) {
  .book-cover-placeholder { padding: 18px 15px; gap: 10px; }
  .book-cover-placeholder > svg { width: 24px; height: 24px; }
  .book-cover-placeholder strong { font-size: 1rem; line-height: 1.55; }
  .cover-rule { inset: 10px; }
  .compact .book-cover-placeholder { padding: 4px; }
  .compact .book-cover-placeholder > svg { width: 16px; height: 16px; }
  .compact .cover-rule { inset: 3px; }
}
</style>
