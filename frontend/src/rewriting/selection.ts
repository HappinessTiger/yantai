import type { RewriteSelection } from '../rewriting'

/** Structural subset of a ProseMirror Node, with no runtime dependency. */
export interface PlainTextNode {
  type: { name: string }
  textContent: string
  nodeSize: number
  childCount: number
  child(index: number): PlainTextNode
}

interface TextParagraph { text: string; nodeStart: number; textStart: number; textEnd: number; outputStart: number }
function paragraphMap(document: PlainTextNode): { paragraphs: TextParagraph[]; content: string; documentSize: number } | null {
  if (document.type.name !== 'doc' || document.childCount === 0) return null
  const paragraphs: TextParagraph[] = []
  let nodeStart = 0
  let outputStart = 0
  for (let index = 0; index < document.childCount; index++) {
    const paragraph = document.child(index)
    if (paragraph.type.name !== 'paragraph') return null
    for (let childIndex = 0; childIndex < paragraph.childCount; childIndex++) {
      if (paragraph.child(childIndex).type.name !== 'text') return null
    }
    const text = paragraph.textContent
    if (paragraph.nodeSize !== text.length + 2) return null
    paragraphs.push({ text, nodeStart, textStart: nodeStart + 1, textEnd: nodeStart + 1 + text.length, outputStart })
    nodeStart += paragraph.nodeSize
    outputStart += text.length + (index < document.childCount - 1 ? 1 : 0)
  }
  return { paragraphs, content: paragraphs.map(paragraph => paragraph.text).join('\n'), documentSize: nodeStart }
}

/** Identical plain text to getText({ blockSeparator: '\n' }) for supported docs. */
export function plainTextFromDocument(document: PlainTextNode): string | null { return paragraphMap(document)?.content ?? null }

function utf16Offset(paragraphs: TextParagraph[], content: string, position: number): number {
  for (const paragraph of paragraphs) {
    if (position <= paragraph.textEnd) return paragraph.outputStart + Math.max(0, position - paragraph.textStart)
  }
  return content.length
}
function codePointBoundary(text: string, index: number): boolean {
  if (index <= 0 || index >= text.length) return true
  const previous = text.charCodeAt(index - 1)
  const next = text.charCodeAt(index)
  return !(previous >= 0xd800 && previous <= 0xdbff && next >= 0xdc00 && next <= 0xdfff)
}

/** Map PM positions (including reversed anchors) to exact Unicode text offsets. */
export function selectionFromDocument(document: PlainTextNode, from: number, to: number, chapterId: string): RewriteSelection | null {
  const mapped = paragraphMap(document)
  if (!mapped || !chapterId || !Number.isInteger(from) || !Number.isInteger(to)) return null
  const lower = Math.min(from, to)
  const upper = Math.max(from, to)
  if (lower < 0 || upper > mapped.documentSize || lower === upper) return null
  const startUtf16 = utf16Offset(mapped.paragraphs, mapped.content, lower)
  const endUtf16 = utf16Offset(mapped.paragraphs, mapped.content, upper)
  if (!codePointBoundary(mapped.content, startUtf16) || !codePointBoundary(mapped.content, endUtf16)) return null
  const text = mapped.content.slice(startUtf16, endUtf16)
  const length = Array.from(text).length
  if (!text.trim() || length < 1 || length > 6000) return null
  const start = Array.from(mapped.content.slice(0, startUtf16)).length
  return { chapterId, start, end: start + length, text, content: mapped.content }
}

/** Resolve a reviewed quotation to editor positions without finding a different occurrence. */
export function documentRangeForQuote(document: PlainTextNode, start: number, end: number, quote: string): { from: number; to: number } | null {
  const mapped = paragraphMap(document)
  if (!mapped || !Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || !quote.trim()) return null
  const points = Array.from(mapped.content)
  if (end > points.length || points.slice(start, end).join('') !== quote) return null
  const startUtf16 = points.slice(0, start).join('').length
  const endUtf16 = startUtf16 + quote.length
  const position = (offset: number): number | null => {
    const paragraph = mapped.paragraphs.find(item => offset >= item.outputStart && offset <= item.outputStart + item.text.length)
    return paragraph ? paragraph.textStart + offset - paragraph.outputStart : null
  }
  const from = position(startUtf16), to = position(endUtf16)
  return from === null || to === null ? null : { from, to }
}
