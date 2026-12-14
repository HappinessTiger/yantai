import type { PlanDocument, PlanRegion } from './types'

export function clonePlan(document: PlanDocument): PlanDocument { return JSON.parse(JSON.stringify(document)) as PlanDocument }
export function planFingerprint(document: PlanDocument | null): string {
  return JSON.stringify(document, (_key: string, value: unknown) => {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      return Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right)))
    }
    return value
  })
}
export function planId(prefix: string): string { return `${prefix}_${crypto.randomUUID().replace(/-/g, '').slice(0, 12)}` }
export function clampPosition(value: number): number { return Math.min(100, Math.max(0, Number.isFinite(value) ? value : 50)) }

export function reindexVolumes(document: PlanDocument): void {
  let next = 1
  document.volumes.forEach((volume, index) => {
    const count = index === 0 ? volume.chapters.length : Math.max(1, volume.chapters.length, volume.end_chapter - volume.start_chapter + 1)
    volume.start_chapter = next
    volume.end_chapter = next + count - 1
    volume.chapters.forEach((chapter, chapterIndex) => { chapter.number = next + chapterIndex })
    next = volume.end_chapter + 1
  })
}

export function regionTrail(regions: PlanRegion[], id: string): string {
  const names: string[] = []
  let region = regions.find((item) => item.id === id)
  const visited = new Set<string>()
  while (region && !visited.has(region.id)) {
    visited.add(region.id)
    names.unshift(region.name)
    region = regions.find((item) => item.id === region?.parent_id)
  }
  return names.join(' / ')
}

export function validatePlan(document: PlanDocument): string[] {
  const errors: string[] = []
  const ids = new Set<string>()
  function checkId(id: string) { if (!id || ids.has(id)) errors.push('存在空 ID 或重复 ID。'); ids.add(id) }
  if (!document.title.trim() || !document.premise.trim()) errors.push('请填写规划标题与故事主线。')
  if (document.characters.length > 12 || document.world_rules.length > 16) errors.push('人物最多 12 位，世界规则最多 16 条。')
  document.characters.forEach((item) => { checkId(item.id); if (!item.name.trim()) errors.push('人物姓名不能为空。') })
  if (document.volumes.length < 1 || document.volumes.length > 8) errors.push('全书需包含 1–8 卷。')
  const counties = new Set(document.regions.filter((item) => item.kind === '县').map((item) => item.id))
  let nextChapter = 1
  document.volumes.forEach((volume, index) => {
    checkId(volume.id)
    if (!volume.title.trim()) errors.push('卷名不能为空。')
    if (volume.start_chapter !== nextChapter || volume.end_chapter < volume.start_chapter) errors.push('卷章范围须从 1 开始，连续且不重叠。')
    if (index === 0 && (volume.chapters.length < 1 || volume.chapters.length > 60 || volume.chapters.length !== volume.end_chapter - volume.start_chapter + 1)) errors.push('第一卷须逐章覆盖完整范围，共 1–60 章。')
    if (index > 0 && volume.chapters.length > volume.end_chapter - volume.start_chapter + 1) errors.push('后续卷已展开章节不能超出该卷范围。')
    if (index > 0 && volume.chapters.length > 1000) errors.push('每个后续卷最多展开 1,000 章。')
    if (!Number.isInteger(volume.start_chapter) || !Number.isInteger(volume.end_chapter) || volume.end_chapter > 100000) errors.push('卷章范围须为 1–100,000 之间的整数。')
    volume.chapters.forEach((chapter, chapterIndex) => {
      checkId(chapter.id)
      if (!chapter.title.trim() || chapter.number !== volume.start_chapter + chapterIndex) errors.push('请补齐章节标题，并保持章节序号连续。')
      if (!chapter.location_ids.length || chapter.location_ids.some((id) => !counties.has(id))) errors.push(`第 ${chapter.number} 章至少需要关联一个有效县。`)
    })
    nextChapter = volume.end_chapter + 1
  })
  if (document.regions.length > 60 || !document.regions.some((item) => item.kind === '州')) errors.push('地图需包含州、府、县，区域总数不超过 60。')
  document.regions.forEach((region) => {
    checkId(region.id)
    if (!region.name.trim()) errors.push('地区名称不能为空。')
    if (!Number.isFinite(region.x) || !Number.isFinite(region.y) || region.x < 0 || region.x > 100 || region.y < 0 || region.y > 100) errors.push(`${region.name} 的示意坐标须在 0–100 之间。`)
    const parent = document.regions.find((item) => item.id === region.parent_id)
    if ((region.kind === '州' && region.parent_id !== null) || (region.kind === '府' && parent?.kind !== '州') || (region.kind === '县' && parent?.kind !== '府')) errors.push(`${region.name} 的上级归属不符合州 → 府 → 县层级。`)
    if (region.kind !== '县' && !document.regions.some((item) => item.parent_id === region.id)) errors.push(`${region.name} 至少需要一个下级区域。`)
  })
  if (document.links.length > 100) errors.push('地图连接最多 100 条。')
  document.links.forEach((link) => {
    checkId(link.id)
    if (link.from_id === link.to_id || !counties.has(link.from_id) || !counties.has(link.to_id)) errors.push('每条地图连接必须连接两个不同的有效县。')
  })
  if (Array.from(JSON.stringify(document)).length > 100000) errors.push('规划内容过长，请精简摘要、章节说明或地图描述后保存。')
  return [...new Set(errors)]
}
