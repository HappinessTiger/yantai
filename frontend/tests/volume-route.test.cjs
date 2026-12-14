const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

function loadHelper(name) {
  const source = fs.readFileSync(path.join(__dirname, `../src/planning/${name}.ts`), 'utf8')
  const javascript = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const helper = {}
  new Function('exports', javascript)(helper)
  return helper
}
const { validatePlan, reindexVolumes } = loadHelper('document')
const { layoutChapterRoute } = loadHelper('layout')
function chapter(number, id = `chapter-${number}`) {
  return { id, number, title: `第${number}章`, summary: `推进${number}`, goal: '承接前文', location_ids: ['county'] }
}
function plan(count = 0) {
  return {
    title: '卷展开测试', premise: '循线追查', world_rules: [], characters: [], links: [],
    regions: [
      { id: 'state', name: '云州', kind: '州', parent_id: null, description: '', x: 20, y: 20, landmarks: [] },
      { id: 'prefecture', name: '临川府', kind: '府', parent_id: 'state', description: '', x: 30, y: 30, landmarks: [] },
      { id: 'county', name: '清河县', kind: '县', parent_id: 'prefecture', description: '', x: 40, y: 40, landmarks: [] },
    ],
    volumes: [
      { id: 'v1', title: '初入江湖', summary: '出发', start_chapter: 1, end_chapter: 1, chapters: [chapter(1)] },
      { id: 'v2', title: '府城风波', summary: '追查', start_chapter: 2, end_chapter: 50, chapters: Array.from({ length: count }, (_, index) => chapter(index + 2)) },
      { id: 'v3', title: '后续方向', summary: '收束', start_chapter: 51, end_chapter: 60, chapters: [] },
    ],
  }
}

test('later volume can be empty, partly expanded, or complete without changing its range', () => {
  for (const count of [0, 1, 12, 20, 49]) assert.deepEqual(validatePlan(plan(count)), [])
})

test('invalid later chapter gaps, cross-volume IDs, overflow and missing counties remain invalid', () => {
  const mutations = [
    doc => { doc.volumes[1].chapters[0].number++ },
    doc => { doc.volumes[1].chapters[1].number++ },
    doc => { doc.volumes[1].chapters[0].id = doc.volumes[0].chapters[0].id },
    doc => { doc.volumes[1].end_chapter = 2; doc.volumes[2].start_chapter = 3 },
    doc => { doc.volumes[1].chapters[0].location_ids = ['unknown'] },
    doc => { doc.volumes[1].chapters[0].location_ids = [] },
  ]
  for (const mutate of mutations) {
    const doc = plan(12)
    mutate(doc)
    assert.ok(validatePlan(doc).length > 0)
  }
})

test('first volume still must be fully expanded and later lists have a per-volume limit', () => {
  const incomplete = plan()
  incomplete.volumes[0].end_chapter = 2
  incomplete.volumes[1].start_chapter = 3
  assert.ok(validatePlan(incomplete).length > 0)
  const oversized = plan(1001)
  oversized.volumes[1].end_chapter = 1002
  oversized.volumes[2].start_chapter = 1003
  oversized.volumes[2].end_chapter = 1010
  assert.ok(validatePlan(oversized).length > 0)
})

test('reindexing after a first-volume edit retains later chapter IDs, text and lengths', () => {
  const doc = plan(12)
  const oldChapters = structuredClone(doc.volumes[1].chapters)
  doc.volumes[0].chapters.push(chapter(2, 'new-first-chapter'))
  reindexVolumes(doc)
  assert.equal(doc.volumes[1].start_chapter, 3)
  assert.equal(doc.volumes[1].end_chapter, 51)
  assert.equal(doc.volumes[2].start_chapter, 52)
  assert.deepEqual(doc.volumes[1].chapters, oldChapters.map(item => ({ ...item, number: item.number + 1 })))
  assert.deepEqual(validatePlan(doc), [])
})

test('each later-volume chapter appears on exactly one page, with the correct parent and county', () => {
  const doc = plan(49)
  const seen = []
  for (const offset of [0, 20, 40]) {
    const layout = layoutChapterRoute(doc, true, { volumeId: 'v2', offset, limit: 20 })
    const nodes = layout.nodes.filter(node => node.kind === 'chapter')
    const expected = doc.volumes[1].chapters.slice(offset, offset + 20)
    assert.equal(layout.chapterCount, 49)
    assert.equal(layout.visibleChapterCount, expected.length)
    assert.equal(layout.rangeStart, expected[0].number)
    assert.equal(layout.rangeEnd, expected.at(-1).number)
    assert.deepEqual(nodes.map(node => node.id), expected.map(item => item.id))
    assert.ok(layout.edges.some(edge => edge.id === `v2-${nodes[0].id}` && edge.kind === 'hierarchy'))
    assert.equal(layout.edges.filter(edge => edge.kind === 'sequence').length, nodes.length - 1)
    assert.ok(nodes.every(node => node.countyNames.join('') === '清河县'))
    assert.equal(layout.nodes.filter(node => node.kind === 'volume').length, 3)
    seen.push(...nodes.map(node => node.id))
  }
  assert.deepEqual(seen, doc.volumes[1].chapters.map(item => item.id))
  assert.equal(new Set(seen).size, 49)
})

test('route pagination remains bounded and nodes do not overlap for small and large expanded volumes', () => {
  for (const count of [1, 12, 20, 60, 1000]) {
    const doc = plan(count)
    for (const offset of [0, 20, count - 1, count + 50, Number.NaN]) {
      const layout = layoutChapterRoute(doc, true, { volumeId: 'v2', offset, limit: 20 })
      assert.ok(layout.visibleChapterCount >= 1 && layout.visibleChapterCount <= 20)
      for (const node of layout.nodes) {
        assert.ok(node.x >= 0 && node.y >= 0)
        assert.ok(node.x + node.width <= layout.width && node.y + node.height <= layout.height)
        for (const other of layout.nodes) {
          if (node.id === other.id) continue
          const overlaps = node.x < other.x + other.width && node.x + node.width > other.x && node.y < other.y + other.height && node.y + node.height > other.y
          assert.equal(overlaps, false, `${node.id} overlaps ${other.id}`)
        }
      }
    }
  }
})

test('empty or collapsed later volumes do not show first-volume chapters as their own', () => {
  for (const [doc, expanded] of [[plan(), true], [plan(20), false]]) {
    const layout = layoutChapterRoute(doc, expanded, { volumeId: 'v2', limit: 20 })
    assert.equal(layout.volumeId, 'v2')
    assert.equal(layout.visibleChapterCount, 0)
    assert.equal(layout.rangeStart, null)
    assert.equal(layout.rangeEnd, null)
    assert.equal(layout.nodes.filter(node => node.kind === 'chapter').length, 0)
  }
  const legacy = layoutChapterRoute(plan(20))
  assert.deepEqual(legacy.nodes.filter(node => node.kind === 'chapter').map(node => node.id), ['chapter-1'])
})
