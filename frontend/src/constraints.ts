export interface ConstraintEntry {
  id: string
  title: string
  content: string
  enabled: boolean
}

export interface ConstraintsState {
  work_id: string
  version: number
  entries: ConstraintEntry[]
}

export interface GenerationPreview {
  work_id: string
  operation: 'first' | 'regenerate' | 'next'
  chapter_number: number
  context_token: string
  sections: { key: string; title: string; content: string }[]
  warnings: string[]
}

export interface GenerationRequest {
  work_id: string
  operation: 'first' | 'regenerate' | 'next'
  chapter_id?: string
  instruction: string
  context_token?: string
}

export function constraintCharCount(value: string): number { return Array.from(value).length }

export function validateConstraints(entries: ConstraintEntry[]): string[] {
  const errors: string[] = []
  const ids = new Set<string>()
  if (entries.length > 30) errors.push('最多保存 30 条关键设定。')
  let total = 0
  entries.forEach((entry, index) => {
    const label = `第 ${index + 1} 条设定`
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(entry.id) || ids.has(entry.id)) errors.push(`${label}的标识无效或重复，请删除后重新添加。`)
    ids.add(entry.id)
    if (!entry.title.trim()) errors.push(`${label}需要填写标题。`)
    if (constraintCharCount(entry.title) > 80) errors.push(`${label}的标题超过 80 字符。`)
    if (!entry.content.trim()) errors.push(`${label}需要填写内容。`)
    if (constraintCharCount(entry.content) > 1000) errors.push(`${label}的内容超过 1,000 字符。`)
    total += constraintCharCount(entry.title) + constraintCharCount(entry.content)
  })
  if (total > 16000) errors.push('全部设定的标题和内容合计不能超过 16,000 字符，已关闭的设定也计入。')
  return errors
}
