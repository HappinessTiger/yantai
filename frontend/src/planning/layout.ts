import type { PlanDocument, PlanRegion } from './types'

export interface Point { x: number; y: number }
export interface RouteNode {
  id: string
  kind: 'book' | 'volume' | 'chapter'
  x: number
  y: number
  width: number
  height: number
  title: string
  subtitle: string
  detail: string
  countyNames: string[]
}
export interface RouteEdge { id: string; path: string; kind: 'hierarchy' | 'sequence' }
export interface RouteLayout {
  width: number
  height: number
  nodes: RouteNode[]
  edges: RouteEdge[]
  chapterHeadingY: number | null
  chapterCount: number
  visibleChapterCount: number
  chapterOffset: number
  volumeId: string | null
  rangeStart: number | null
  rangeEnd: number | null
}
export interface RoutePageOptions { volumeId?: string; offset?: number; limit?: number }

export const MAP_WIDTH = 1280
export const MAP_HEIGHT = 850
export const MAP_PADDING_X = 95
export const MAP_PADDING_Y = 85
export const REGION_PALETTE = [
  { fill: '#ece9fa', stroke: '#8c80bb', text: '#625484' },
  { fill: '#e8f2ee', stroke: '#7da897', text: '#4e7c6b' },
  { fill: '#e7eef8', stroke: '#819bbc', text: '#536e91' },
  { fill: '#f6ece4', stroke: '#b7997f', text: '#8b6b51' },
  { fill: '#f3e8ef', stroke: '#af87a0', text: '#805b73' },
  { fill: '#ecf0df', stroke: '#99a773', text: '#6b7c49' },
]

export function clampCoordinate(value: number): number {
  return Math.min(100, Math.max(0, Number.isFinite(value) ? value : 50))
}

export function toMapPoint(x: number, y: number): Point {
  return {
    x: MAP_PADDING_X + clampCoordinate(x) / 100 * (MAP_WIDTH - 2 * MAP_PADDING_X),
    y: MAP_PADDING_Y + clampCoordinate(y) / 100 * (MAP_HEIGHT - 2 * MAP_PADDING_Y),
  }
}

export function fromMapPoint(point: Point): Point {
  return {
    x: Math.round(clampCoordinate((point.x - MAP_PADDING_X) / (MAP_WIDTH - 2 * MAP_PADDING_X) * 100) * 10) / 10,
    y: Math.round(clampCoordinate((point.y - MAP_PADDING_Y) / (MAP_HEIGHT - 2 * MAP_PADDING_Y) * 100) * 10) / 10,
  }
}

/** Deterministic bounded view. The legacy call shows the full first volume (<=60). */
export function layoutChapterRoute(document: PlanDocument, expanded = true, options: RoutePageOptions = {}): RouteLayout {
  const width = 1280
  const nodes: RouteNode[] = []
  const edges: RouteEdge[] = []
  const root: RouteNode = { id: '__book__', kind: 'book', x: 450, y: 30, width: 380, height: 104, title: document.title, subtitle: '全书故事方向', detail: document.premise, countyNames: [] }
  nodes.push(root)
  const volumeColumns = Math.min(4, Math.max(1, document.volumes.length))
  const volumeWidth = 264
  const volumeGap = 30
  const volumeStartX = (width - (volumeColumns * volumeWidth + (volumeColumns - 1) * volumeGap)) / 2
  document.volumes.forEach((volume, index) => {
    const node: RouteNode = {
      id: volume.id, kind: 'volume', x: volumeStartX + (index % volumeColumns) * (volumeWidth + volumeGap),
      y: 205 + Math.floor(index / volumeColumns) * 148, width: volumeWidth, height: 112,
      title: volume.title, subtitle: `第 ${index + 1} 卷 · 第 ${volume.start_chapter}–${volume.end_chapter} 章`,
      detail: volume.summary, countyNames: [],
    }
    nodes.push(node)
    const endX = node.x + node.width / 2
    const trunkY = 164 + Math.floor(index / volumeColumns) * 12
    const path = index < volumeColumns
      ? `M ${root.x + root.width / 2} ${root.y + root.height} V ${trunkY} H ${endX} V ${node.y}`
      : `M ${root.x + root.width / 2} ${root.y + root.height} V ${trunkY} H ${node.x + node.width + 15} V ${node.y - 15} H ${endX} V ${node.y}`
    edges.push({ id: `book-${volume.id}`, kind: 'hierarchy', path })
  })
  const volumeRows = Math.max(1, Math.ceil(document.volumes.length / volumeColumns))
  const volumeBottom = 205 + (volumeRows - 1) * 148 + 112
  const shownVolume = document.volumes.find(volume => volume.id === options.volumeId) ?? document.volumes[0]
  const chapterCount = shownVolume?.chapters.length ?? 0
  const limit = Math.min(60, Math.max(1, Number.isFinite(options.limit) ? Math.floor(options.limit!) : 60))
  const requestedOffset = Math.max(0, Number.isFinite(options.offset) ? Math.floor(options.offset!) : 0)
  const chapterOffset = Math.min(Math.max(0, chapterCount - 1), requestedOffset)
  const chapters = shownVolume?.chapters.slice(chapterOffset, chapterOffset + limit) ?? []
  const pagination = { chapterCount, chapterOffset, volumeId: shownVolume?.id ?? null, visibleChapterCount: expanded ? chapters.length : 0, rangeStart: expanded ? chapters[0]?.number ?? null : null, rangeEnd: expanded ? chapters.at(-1)?.number ?? null : null }
  if (!expanded || !shownVolume || chapterCount === 0) return { width, height: volumeBottom + 70, nodes, edges, chapterHeadingY: null, ...pagination }

  const headingY = volumeBottom + 73
  const chapterStartY = headingY + 42
  const chapterColumns = 4
  const chapterWidth = 264
  const chapterHeight = 146
  const chapterGapX = 30
  const chapterGapY = 42
  const chapterStartX = (width - (chapterColumns * chapterWidth + (chapterColumns - 1) * chapterGapX)) / 2
  const counties = new Map(document.regions.filter((region) => region.kind === '县').map((region) => [region.id, region.name]))
  const chapterNodes: RouteNode[] = []
  chapters.forEach((chapter, index) => {
    const row = Math.floor(index / chapterColumns)
    const column = row % 2 ? chapterColumns - 1 - (index % chapterColumns) : index % chapterColumns
    const node: RouteNode = {
      id: chapter.id, kind: 'chapter', x: chapterStartX + column * (chapterWidth + chapterGapX),
      y: chapterStartY + row * (chapterHeight + chapterGapY), width: chapterWidth, height: chapterHeight,
      title: chapter.title, subtitle: `第 ${chapter.number} 章`, detail: chapter.goal || chapter.summary,
      countyNames: chapter.location_ids.map((id) => counties.get(id) ?? '待核对地点'),
    }
    chapterNodes.push(node)
    nodes.push(node)
    const previous = chapterNodes[index - 1]
    if (previous) {
      if (index % chapterColumns === 0) {
        const centerX = node.x + node.width / 2
        edges.push({ id: `${previous.id}-${node.id}`, kind: 'sequence', path: `M ${centerX} ${previous.y + previous.height} V ${node.y}` })
      } else {
        const forward = row % 2 === 0
        const startX = previous.x + (forward ? previous.width : 0)
        const endX = node.x + (forward ? 0 : node.width)
        edges.push({ id: `${previous.id}-${node.id}`, kind: 'sequence', path: `M ${startX} ${node.y + chapterHeight / 2} H ${endX}` })
      }
    }
  })
  const firstVolumeNode = nodes.find((node) => node.kind === 'volume' && node.id === shownVolume.id)
  const firstChapterNode = chapterNodes[0]
  if (firstVolumeNode && firstChapterNode) {
    edges.unshift({
      id: `${firstVolumeNode.id}-${firstChapterNode.id}`, kind: 'hierarchy',
      path: `M ${firstVolumeNode.x} ${firstVolumeNode.y + firstVolumeNode.height / 2} H 24 V ${firstChapterNode.y + firstChapterNode.height / 2} H ${firstChapterNode.x}`,
    })
  }
  return { width, height: chapterStartY + Math.ceil(chapters.length / chapterColumns) * (chapterHeight + chapterGapY) + 12, nodes, edges, chapterHeadingY: headingY, ...pagination }
}

export function wrapSvgText(value: string, maxCharacters: number, maxLines: number): string[] {
  const chars = Array.from(value.replace(/\s+/g, ' ').trim())
  const lines: string[] = []
  for (let index = 0; index < chars.length && lines.length < maxLines; index += maxCharacters) {
    const line = chars.slice(index, index + maxCharacters).join('')
    lines.push(lines.length === maxLines - 1 && index + maxCharacters < chars.length ? `${line.slice(0, -1)}…` : line)
  }
  return lines.length ? lines : ['']
}

function cross(origin: Point, a: Point, b: Point): number {
  return (a.x - origin.x) * (b.y - origin.y) - (a.y - origin.y) * (b.x - origin.x)
}

export function convexHull(points: Point[]): Point[] {
  const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y)
  if (sorted.length <= 2) return sorted
  const lower: Point[] = []
  for (const point of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2]!, lower[lower.length - 1]!, point) <= 0) lower.pop()
    lower.push(point)
  }
  const upper: Point[] = []
  for (const point of [...sorted].reverse()) {
    while (upper.length >= 2 && cross(upper[upper.length - 2]!, upper[upper.length - 1]!, point) <= 0) upper.pop()
    upper.push(point)
  }
  lower.pop()
  upper.pop()
  return lower.concat(upper)
}

function regionHull(points: Point[], padding: number): Point[] {
  const expanded = points.flatMap((point) => Array.from({ length: 12 }, (_, index) => {
    const angle = index / 12 * Math.PI * 2
    return {
      x: Math.min(MAP_WIDTH - 20, Math.max(20, point.x + Math.cos(angle) * padding)),
      y: Math.min(MAP_HEIGHT - 20, Math.max(20, point.y + Math.sin(angle) * padding)),
    }
  }))
  return convexHull(expanded)
}

export interface RegionShape {
  id: string
  kind: '州' | '府'
  region: PlanRegion
  points: Point[]
  path: string
  label: Point
  colorIndex: number
}
export interface WorldLayout {
  width: number
  height: number
  points: Map<string, Point>
  stateByCounty: Map<string, string>
  shapes: RegionShape[]
}

/** Coordinates remain authored 0–100 values; only the display transform is applied. */
export function layoutWorldRegions(regions: PlanRegion[], positions: Record<string, Point> = {}): WorldLayout {
  const points = new Map(regions.map((region) => {
    const position = positions[region.id] ?? region
    return [region.id, toMapPoint(position.x, position.y)] as const
  }))
  const byId = new Map(regions.map((region) => [region.id, region]))
  const states = regions.filter((region) => region.kind === '州')
  const stateByCounty = new Map<string, string>()
  const stateIdFor = (region: PlanRegion): string => region.kind === '州' ? region.id : region.kind === '府' ? region.parent_id ?? '' : byId.get(region.parent_id ?? '')?.parent_id ?? ''
  for (const county of regions.filter((region) => region.kind === '县')) stateByCounty.set(county.id, stateIdFor(county))
  const shapes: RegionShape[] = []
  for (const region of regions.filter((item) => item.kind !== '县')) {
    const children = regions.filter((item) => region.kind === '州' ? item.kind === '县' && stateIdFor(item) === region.id : item.kind === '县' && item.parent_id === region.id)
    const memberPoints = children.map((item) => points.get(item.id)!).filter(Boolean)
    if (!memberPoints.length) memberPoints.push(points.get(region.id)!)
    const polygon = regionHull(memberPoints, region.kind === '州' ? 72 : 38)
    const minX = Math.min(...polygon.map((point) => point.x))
    const minY = Math.min(...polygon.map((point) => point.y))
    shapes.push({
      id: region.id, kind: region.kind as '州' | '府', region, points: polygon,
      path: `${polygon.map((point, index) => `${index ? 'L' : 'M'} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`).join(' ')} Z`,
      label: { x: minX + 17, y: minY + (region.kind === '州' ? 23 : 19) },
      colorIndex: Math.max(0, states.findIndex((state) => state.id === stateIdFor(region))) % REGION_PALETTE.length,
    })
  }
  shapes.sort((a, b) => a.kind === b.kind ? 0 : a.kind === '州' ? -1 : 1)
  return { width: MAP_WIDTH, height: MAP_HEIGHT, points, stateByCounty, shapes }
}

export function linkPath(from: Point, to: Point, kind: string): string {
  if (kind === '相邻') return `M ${from.x} ${from.y} L ${to.x} ${to.y}`
  const middle = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 }
  const dx = to.x - from.x
  const dy = to.y - from.y
  const length = Math.max(1, Math.hypot(dx, dy))
  const bend = Math.min(35, length * .12) * (kind === '水路' ? 1 : -.6)
  return `M ${from.x} ${from.y} Q ${middle.x - dy / length * bend} ${middle.y + dx / length * bend} ${to.x} ${to.y}`
}
