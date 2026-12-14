import type { Chapter } from './api'

export type ReviewStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
export type ReviewCategory = 'conflict' | 'question' | 'style'
export type ReviewDecision = 'open' | 'ignored'

export interface ReviewScope {
  target_chars: number
  previous_chapters: number[]
  memory_chapters: number
  omitted_entries: number
  stale_chapters: number
  plan_included: boolean
  constraints_count: number
  warnings: string[]
}
export interface ReviewSource {
  id: string
  kind: 'draft' | 'confirmed' | 'constraint' | 'plan' | 'memory' | 'outline'
  label: string
  text: string
  chapter_number?: number
  revision_id?: string
}
export interface ReviewCitation { source_id: string; quote: string; start: number; end: number }
export interface ReviewIssue {
  id: string
  category: ReviewCategory
  severity: 'high' | 'medium' | 'low'
  title: string
  explanation: string
  suggestion: string
  start: number
  end: number
  quote: string
  citations: ReviewCitation[]
  status: ReviewDecision
  note: string
}
export interface ReviewJob {
  id: string
  work_id: string
  chapter_id: string
  status: ReviewStatus
  message: string
  error: string | null
  base_draft_version: number
  instruction: string
  current: boolean
  scope: ReviewScope
  sources: ReviewSource[]
  report: { summary: string; issues: ReviewIssue[] } | null
  decision_version: number
}
export interface ChapterReviewState { job: ReviewJob | null }
export interface ReviewRewriteRequest {
  jobId: string
  issueId: string
  chapterId: string
  baseVersion: number
  /** Unicode code point offsets; end is exclusive. */
  start: number
  end: number
  quote: string
  instruction: string
}

export function reviewSnapshotMatches(job: ReviewJob, chapter: Chapter): boolean {
  const draft = job.sources.find(source => source.kind === 'draft')
  return job.current && job.chapter_id === chapter.id && job.base_draft_version === chapter.draft_version
    && !!draft && draft.text === chapter.content
}

export function reviewQuoteMatches(content: string, issue: Pick<ReviewIssue, 'start' | 'end' | 'quote'>): boolean {
  const points = Array.from(content)
  return Number.isInteger(issue.start) && Number.isInteger(issue.end) && issue.start >= 0 && issue.end > issue.start
    && issue.end <= points.length && !!issue.quote.trim() && points.slice(issue.start, issue.end).join('') === issue.quote
}

export function reviewRewriteInstruction(issue: ReviewIssue): string {
  const value = `依据这条审稿建议调整选中片段。保留既有情节、人物动机及选区外正文；没有来源依据时，不新增事实。\n关注问题：${issue.title}\n疑点说明：${issue.explanation}\n修改建议：${issue.suggestion}`
  return Array.from(value).slice(0, 3000).join('')
}
