import type { CoverAsset } from './covers'

export interface Settings {
  base_url: string
  model: string
  has_api_key: boolean
}

export interface Setup {
  premise: string
  characters: { name: string; description: string }[]
  world_rules: string[]
  chapter_goal: string
}

export interface Chapter {
  id: string
  work_id: string
  number: number
  title: string
  content: string
  draft_version: number
  confirmed_revision_id: string | null
  confirmed_content: string | null
  has_unconfirmed_changes: boolean
  updated_at: string
}

export interface Work {
  id: string
  title: string
  idea: string
  idea_hash: string
  genre: string
  target_words: number
  setup: Setup | null
  source: 'ai' | 'demo'
  created_at: string
  updated_at: string
  chapters: Chapter[]
  cover_version: number
  cover: CoverAsset | null
}

export interface Revision {
  id: string
  chapter_id: string
  title: string
  content: string
  kind: string
  created_at: string
}

export interface Job {
  id: string
  work_id: string
  chapter_id: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
  stage: string
  message: string
  text: string
  candidate_id: string | null
  applied: boolean
  error: string | null
}

export interface Candidate {
  id: string
  chapter_id: string
  content: string
  base_draft_version: number
  created_at: string
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...options.headers },
    })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接本地服务，请检查服务是否正在运行。编辑内容仍保留在本机。')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { code?: string; message?: string; detail?: string }
    throw new ApiError(response.status, body.code ?? 'REQUEST_ERROR', body.message ?? body.detail ?? `请求未完成（${response.status}）`)
  }
  return response.json() as Promise<T>
}

export function json(method: string, body?: unknown): RequestInit {
  return { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) }
}
