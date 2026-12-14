export type MemoryEntryKind = 'character' | 'event' | 'item' | 'knowledge' | 'foreshadow'

export interface MemoryEntry {
  kind: MemoryEntryKind
  subject: string
  detail: string
  evidence: string
}

export interface MemoryDocument {
  summary: string
  entries: MemoryEntry[]
}

export interface MemoryJob {
  id: string
  work_id: string
  chapter_id: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
  message: string
  error: string | null
  document: MemoryDocument | null
  source_revision_id: string
  base_version: number
  basis_hash: string
  current: boolean
  reviewed: boolean
}

export interface MemoryChapter {
  chapter_id: string
  number: number
  title: string
  confirmed_revision_id: string | null
  has_unconfirmed_changes: boolean
  source_ready: boolean
  basis_hash: string
  memory_version: number
  document: MemoryDocument | null
  source_revision_id: string | null
  current: boolean
  proposal: MemoryJob | null
}

export interface WorkMemoryState {
  work_id: string
  chapters: MemoryChapter[]
  latest_job: MemoryJob | null
}

export interface MemorySource {
  revision_id: string
  chapter_id: string
  number: number
  title: string
  content: string
  current: boolean
}
