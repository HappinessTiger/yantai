export const payoffLabels = { none: '无', comeback: '逆袭反击', growth: '成长收获', reveal: '揭秘反转', emotion: '情感兑现', other: '其他' } as const
export const hookLabels = { none: '无', suspense: '悬念', crisis: '危机', reversal: '反转', goal: '新目标', emotion: '情感期待', other: '其他' } as const
export const climaxLabels = { minor: '小高潮', major: '大高潮' } as const

export interface RhythmFields {
  conflict: number | null
  payoff: keyof typeof payoffLabels | null
  hook: keyof typeof hookLabels | null
  climax: keyof typeof climaxLabels | null
  note: string
}

export interface RhythmAnnotation extends RhythmFields { version: number; draft_version: number }
export interface RhythmChapter {
  id: string
  number: number
  title: string
  word_count: number
  draft_version: number
  confirmed: boolean
  annotation: RhythmAnnotation | null
}
export interface RhythmBoard { chapters: RhythmChapter[]; target_words: number }

export function rhythmFields(annotation: RhythmAnnotation | null): RhythmFields {
  return { conflict: annotation?.conflict ?? null, payoff: annotation?.payoff ?? null, hook: annotation?.hook ?? null,
    climax: annotation?.climax ?? null, note: annotation?.note ?? '' }
}
export function hasRhythm(fields: RhythmFields | null): boolean {
  return !!fields && (fields.conflict !== null || fields.payoff !== null || fields.hook !== null || fields.climax !== null || !!fields.note.trim())
}
export function currentRhythm(chapter: RhythmChapter): RhythmAnnotation | null {
  return chapter.word_count > 0 && chapter.annotation?.draft_version === chapter.draft_version ? chapter.annotation : null
}
export function needsRhythmReview(chapter: RhythmChapter): boolean {
  return hasRhythm(chapter.annotation) && !currentRhythm(chapter)
}

export interface RhythmRun { start: RhythmChapter; end: RhythmChapter; length: number; label: string }

/** A gap, an unread chapter, or a change to the selected marker ends the run. */
function collectRuns(chapters: RhythmChapter[], minimum: number, labelFor: (mark: RhythmAnnotation) => string | null): RhythmRun[] {
  const results: RhythmRun[] = []
  let run: RhythmRun | null = null
  for (const chapter of chapters) {
    const mark = currentRhythm(chapter)
    const label = mark ? labelFor(mark) : null
    if (run && chapter.number === run.end.number + 1 && label === run.label) {
      run.end = chapter
      run.length++
      continue
    }
    if (run && run.length >= minimum) results.push(run)
    run = label ? { start: chapter, end: chapter, length: 1, label } : null
  }
  if (run && run.length >= minimum) results.push(run)
  return results
}

export function rhythmRuns(chapters: RhythmChapter[], minimum: number): RhythmRun[] {
  return [
    ...collectRuns(chapters, minimum, mark => mark.payoff === 'none' ? '无主要爽点' : null),
    ...collectRuns(chapters, minimum, mark => mark.hook === null ? null : mark.hook === 'none' ? '无章末钩子' : `钩子均为「${hookLabels[mark.hook]}」`),
  ].sort((first, second) => second.end.number - first.end.number || first.start.number - second.start.number)
}

export function latestClimax(chapters: RhythmChapter[], kind: NonNullable<RhythmFields['climax']>) {
  let written = 0
  let words = 0
  for (let index = chapters.length - 1; index >= 0; index--) {
    const chapter = chapters[index]!
    if (currentRhythm(chapter)?.climax === kind) return { start: chapter, chapters: written, words }
    if (chapter.word_count > 0) written++
    words += chapter.word_count
  }
  return null
}
