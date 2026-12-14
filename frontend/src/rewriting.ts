export interface RewriteSelection {
  chapterId: string
  /** Unicode code point offsets into content; end is exclusive. */
  start: number
  end: number
  text: string
  content: string
}

export interface RewriteJob {
  id: string
  work_id: string
  chapter_id: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
  message: string
  error: string | null
  text: string
  base_draft_version: number
  start: number
  end: number
  selected_text: string
  instruction: string
  applied: boolean
  can_apply: boolean
}

export interface ChapterRewriteState {
  job: RewriteJob | null
}
