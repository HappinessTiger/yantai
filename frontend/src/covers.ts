export interface CoverAsset {
  id: string
  url: string
  width: number
  height: number
  source: 'upload' | 'ai'
  created_at: string
}

export interface CoverJob {
  id: string
  work_id: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
  message: string
  error: string | null
  instruction: string
  base_version: number
  asset: CoverAsset | null
  applied: boolean
  can_apply: boolean
}

export interface CoverState {
  work_id: string
  version: number
  cover: CoverAsset | null
  job: CoverJob | null
}

export interface CoverSettings {
  base_url: string
  model: string
  has_api_key: boolean
}
