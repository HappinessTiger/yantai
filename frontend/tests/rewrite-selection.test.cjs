const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')
const { getSchema, getText } = require('@tiptap/core')
const Document = require('@tiptap/extension-document').default
const Paragraph = require('@tiptap/extension-paragraph').default
const Text = require('@tiptap/extension-text').default

const source = fs.readFileSync(path.join(__dirname, '../src/rewriting/selection.ts'), 'utf8')
const javascript = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const helper = {}
new Function('exports', javascript)(helper)
const { selectionFromDocument, plainTextFromDocument, documentRangeForQuote } = helper
const schema = getSchema([Document, Paragraph, Text])
function documentFor(content) {
  return schema.nodeFromJSON({ type: 'doc', content: content.split('\n').map(line => ({ type: 'paragraph', ...(line ? { content: [{ type: 'text', text: line }] } : {}) })) })
}
function boundaries(content) {
  const result = []
  let pm = 0, plain = 0
  for (const line of content.split('\n')) {
    let utf16 = 0
    const points = Array.from(line)
    for (let index = 0; index <= points.length; index++) {
      result.push({ pm: pm + 1 + utf16, plain: plain + index })
      if (index < points.length) utf16 += points[index].length
    }
    pm += line.length + 2
    plain += points.length + 1
  }
  return result
}

test('serialization agrees with installed Tiptap, including empty paragraphs', () => {
  for (const text of ['', '\n', '\n\n', '甲\n', '\n甲', '甲\n\n乙', '😀👩‍💻\n同句。\n同句。\n']) {
    const doc = documentFor(text)
    assert.equal(getText(doc, { blockSeparator: '\n' }), text)
    assert.equal(plainTextFromDocument(doc), text)
  }
})

test('every supported endpoint maps across empty paragraphs and astral characters in both directions', () => {
  const content = '\n甲😀乙\n\n同句。\n同句。\n尾🙂\n'
  const doc = documentFor(content), positions = boundaries(content), points = Array.from(content)
  for (let left = 0; left < positions.length; left++) {
    for (let right = left + 1; right < positions.length; right++) {
      const start = positions[left], end = positions[right]
      const expected = points.slice(start.plain, end.plain).join('')
      for (const [from, to] of [[start.pm, end.pm], [end.pm, start.pm]]) {
        const selection = selectionFromDocument(doc, from, to, 'chapter-one')
        if (!expected.trim()) assert.equal(selection, null)
        else assert.deepEqual(selection, { chapterId: 'chapter-one', start: start.plain, end: end.plain, text: expected, content })
      }
    }
  }
})

test('second identical fragment retains its own position and does not replace the first', () => {
  const content = '同句。\n😀同句。\n末尾'
  const doc = documentFor(content)
  const positions = boundaries(content)
  const start = positions.find(item => item.plain === 5)
  const end = positions.find(item => item.plain === 8)
  const selected = selectionFromDocument(doc, start.pm, end.pm, 'chapter-two')
  assert.equal(selected.text, '同句。')
  assert.equal(selected.start, 5)
  const points = Array.from(content)
  assert.equal(points.slice(0, selected.start).join('') + '替换。' + points.slice(selected.end).join(''), '同句。\n😀替换。\n末尾')
})

test('whole-document selection preserves trailing and leading blank paragraphs', () => {
  const content = '\n首段。\n\n尾段。\n'
  const doc = documentFor(content)
  const selected = selectionFromDocument(doc, 0, doc.content.size, 'all')
  assert.deepEqual(selected, { chapterId: 'all', start: 0, end: Array.from(content).length, text: content, content })
})

test('split surrogate pairs, invalid positions and blank selections are rejected', () => {
  const doc = documentFor('甲😀乙')
  for (const [from, to] of [[2, 3], [3, 4], [-1, 2], [0, 99], [1.2, 4], [2, 2]]) assert.equal(selectionFromDocument(doc, from, to, 'one'), null)
  const blank = documentFor(' \n\n ')
  assert.equal(selectionFromDocument(blank, 0, blank.content.size, 'one'), null)
})

test('selection size uses Unicode characters rather than UTF-16 code units', () => {
  const valid = documentFor('😀'.repeat(6000))
  assert.equal(selectionFromDocument(valid, 0, valid.content.size, 'limit').end, 6000)
  const large = documentFor('字'.repeat(6001))
  assert.equal(selectionFromDocument(large, 0, large.content.size, 'limit'), null)
})

test('review navigation selects the second quotation after an emoji, without changing the document', () => {
  const content = '同句。\n😀同句。\n末尾'
  const doc = documentFor(content)
  const range = documentRangeForQuote(doc, 5, 8, '同句。')
  assert.deepEqual(range, { from: 8, to: 11 })
  assert.equal(doc.textBetween(range.from, range.to, '\n'), '同句。')
  assert.equal(plainTextFromDocument(doc), content)
})

test('review navigation retains multiline quotation boundaries and blank paragraphs', () => {
  const content = '\n首😀段。\n\n尾段。\n'
  const doc = documentFor(content)
  const range = documentRangeForQuote(doc, 0, Array.from(content).length, content)
  assert.deepEqual(range, { from: 1, to: doc.content.size - 1 })
  assert.equal(selectionFromDocument(doc, range.from, range.to, 'reviewed').text, content)
})

test('review navigation rejects stale text and invalid coordinates instead of finding another match', () => {
  const doc = documentFor('同句。\n另一句。\n同句。')
  for (const [start, end, quote] of [[4, 7, '同句。'], [-1, 2, '同句。'], [0, 999, '同句。'], [0.5, 3, '同句。'], [0, 0, '同句。'], [0, 3, '']]) {
    assert.equal(documentRangeForQuote(doc, start, end, quote), null)
  }
})
