export type ThreadKind = 'clue' | 'mystery' | 'promise' | 'goal'
export type EventKind = 'planted' | 'advanced' | 'resolved'

export interface ThreadPlan {
  title: string
  kind: ThreadKind
  detail: string
  priority: 'normal' | 'high'
  due_start: number | null
  due_end: number | null
  archived: boolean
}

export interface ThreadEvent {
  id: string
  kind: EventKind
  chapter_id: string
  chapter_number: number
  revision_id: string
  source_title: string
  quote: string
  start: number
  end: number
  note: string
  current: boolean
}

export interface StoryThread extends ThreadPlan {
  id: string
  version: number
  status: 'planned' | EventKind
  timing: 'none' | 'upcoming' | 'in_window' | 'overdue'
  needs_review: boolean
  events: ThreadEvent[]
}

export interface ThreadChapter { id: string; number: number; title: string; revision_id: string }
export interface ThreadBoard { entries: StoryThread[]; latest_chapter: number; chapters: ThreadChapter[]; selected_id: string }
export interface ThreadSource { revision_id: string; content: string; title: string; start: number; end: number; quote: string }

/** Convert the selection in a textarea (UTF-16, LF) to the saved revision's coordinates. */
export function selectedEvidence(text: string, from: number, to: number): { start: number; quote: string } | null {
  if (from < 0 || to <= from) return null
  let left = -1
  let right = -1
  let displayedOffset = 0
  let savedOffset = 0
  while (savedOffset < text.length) {
    if (displayedOffset === from && left === -1) left = savedOffset
    if (displayedOffset === to) { right = savedOffset; break }
    if (text.startsWith('\r\n', savedOffset)) {
      savedOffset += 2
      displayedOffset++
    } else {
      const width = text.codePointAt(savedOffset)! > 0xffff ? 2 : 1
      savedOffset += width
      displayedOffset += width
    }
  }
  if (right === -1 && displayedOffset === to) right = savedOffset
  if (left === -1 || right <= left) return null
  const quote = text.slice(left, right)
  if (!quote.trim() || Array.from(quote).length > 600) return null
  return { start: Array.from(text.slice(0, left)).length, quote }
}
