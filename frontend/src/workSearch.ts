export type SearchCategory = 'manuscript' | 'outline' | 'constraints' | 'memory' | 'foreshadowing'

interface Match {
  title: string
  field: string
  status: string
  before: string
  match: string
  after: string
  start: number
  end: number
  number?: number
}

export type WorkSearchHit = Match & (
  | { kind: 'manuscript'; target_field: 'title' | 'content'; target_id: string; version: number }
  | { kind: 'outline' }
  | { kind: 'constraints' | 'memory' | 'foreshadowing'; target_id: string }
)

export interface WorkSearchPage {
  query: string
  category: 'all' | SearchCategory
  confirmed_only: boolean
  results: WorkSearchHit[]
  next_offset: number | null
}
