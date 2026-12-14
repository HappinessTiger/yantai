const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const source = fs.readFileSync(path.join(__dirname, '../src/rhythm.ts'), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const rhythm = {}
new Function('exports', js)(rhythm)

function chapter(number, markers = {}, data = {}) {
  return { number, id: String(number), word_count: 4000, draft_version: 2, confirmed: false,
    annotation: { version: 1, draft_version: 2, conflict: null, payoff: null, hook: null, climax: null, note: '', ...markers }, ...data }
}

test('consecutive alerts follow explicit markers across a page boundary', () => {
  const entries = [chapter(15), chapter(16, { payoff: 'none', hook: 'suspense' }),
    chapter(17, { payoff: 'none', hook: 'suspense' }), chapter(18, { payoff: 'none', hook: 'suspense' }), chapter(19)]
  assert.deepEqual(rhythm.rhythmRuns(entries, 3).map(run => [run.start.number, run.end.number, run.label]),
    [[16, 18, '无主要爽点'], [16, 18, '钩子均为「悬念」']])
  assert.deepEqual(rhythm.rhythmRuns(entries, 4), [])
})

test('missing, stale, blank or unmarked chapters break runs', () => {
  const marked = { payoff: 'none', hook: 'none' }
  const entries = [chapter(1, marked), chapter(2, marked, { draft_version: 3 }), chapter(3, marked),
    chapter(5, marked), chapter(6, marked, { word_count: 0 }), chapter(7, marked), chapter(8), chapter(9, marked)]
  assert.deepEqual(rhythm.rhythmRuns(entries, 2), [])
  assert.equal(rhythm.needsRhythmReview(entries[1]), true)
  assert.equal(rhythm.needsRhythmReview(entries[4]), true)
  assert.equal(rhythm.needsRhythmReview(entries[6]), false)
})

test('climax distance skips stale marks and counts only saved prose after the latest valid peak', () => {
  const entries = [chapter(1, { climax: 'major' }), chapter(2, { climax: 'minor' }),
    chapter(3, { climax: 'major' }, { draft_version: 3 }), chapter(4, {}, { word_count: 0 }), chapter(5, {}, { word_count: 1200 })]
  const major = rhythm.latestClimax(entries, 'major')
  const minor = rhythm.latestClimax(entries, 'minor')
  assert.deepEqual([major.start.number, major.chapters, major.words], [1, 3, 9200])
  assert.deepEqual([minor.start.number, minor.chapters, minor.words], [2, 2, 5200])
})
