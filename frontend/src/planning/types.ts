export interface PlanCharacter { id: string; name: string; personality: string; goal: string }
export interface PlanChapter { id: string; number: number; title: string; summary: string; goal: string; location_ids: string[] }
export interface PlanVolume { id: string; title: string; summary: string; start_chapter: number; end_chapter: number; chapters: PlanChapter[] }
export interface PlanRegion { id: string; name: string; kind: '州' | '府' | '县'; parent_id: string | null; description: string; x: number; y: number; landmarks: string[] }
export interface PlanLink { id: string; from_id: string; to_id: string; kind: '相邻' | '道路' | '水路'; description: string }
export interface PlanDocument {
  title: string
  premise: string
  world_rules: string[]
  characters: PlanCharacter[]
  volumes: PlanVolume[]
  regions: PlanRegion[]
  links: PlanLink[]
}
export interface PlanningTaskMetadata {
  kind?: 'full' | 'volume_expansion'
  volume_id?: string | null
  range_start?: number | null
  range_end?: number | null
}
export interface PlanJob extends PlanningTaskMetadata {
  id: string
  work_id: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
  stage: string
  message: string
  error: string | null
  candidate_id: string | null
  applied: boolean
  instruction?: string
}
export interface PlanCandidate extends PlanningTaskMetadata { id: string; work_id: string; document: PlanDocument; base_version: number; source_idea_hash: string; created_at: string }
export interface PlanState {
  work_id: string
  version: number
  document: PlanDocument | null
  source_idea_hash: string | null
  confirmed_version: number | null
  stale: boolean
  updated_at: string | null
  job: PlanJob | null
  candidate: PlanCandidate | null
}
export type PlanSelection = { kind: 'volume' | 'chapter' | 'region' | 'link'; id: string }
