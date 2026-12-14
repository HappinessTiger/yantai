import { reactive, ref } from 'vue'

export interface Appearance { background: string; paper: string }
export const DEFAULT_APPEARANCE: Appearance = { background: '#f5f6fa', paper: '#ffffff' }
export const APPEARANCE_KEY = 'yantai:appearance:v1'
export const appearance = reactive<Appearance>({ ...DEFAULT_APPEARANCE })
export const appearanceWarning = ref('')
export const appearancePresets = [
  { name: '雾紫', background: '#f5f6fa', paper: '#ffffff' },
  { name: '暖纸', background: '#eee7db', paper: '#fff8eb' },
  { name: '青竹', background: '#e4eee7', paper: '#f4faf3' },
  { name: '晴空', background: '#e6eef7', paper: '#f8fbff' },
  { name: '夜墨', background: '#1d2433', paper: '#252d3b' },
]

export function normalizeColor(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const hex = value.trim()
  return /^#[0-9a-f]{6}$/i.test(hex) ? hex.toLowerCase() : null
}
function rgb(hex: string): number[] { return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) }
function mix(base: string, other: string, weight: number): string {
  const a = rgb(base), b = rgb(other)
  return '#' + a.map((channel, i) => Math.round(channel + (b[i]! - channel) * weight).toString(16).padStart(2, '0')).join('')
}
function luminance(hex: string): number {
  const linear = rgb(hex).map((value) => { const c = value / 255; return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4 })
  return linear[0]! * .2126 + linear[1]! * .7152 + linear[2]! * .0722
}
export function contrast(a: string, b: string): number {
  const x = luminance(a), y = luminance(b)
  return (Math.max(x, y) + .05) / (Math.min(x, y) + .05)
}
function readable(preferred: string, backgrounds: string[], dark: boolean): string {
  const endpoint = dark ? '#ffffff' : '#000000'
  for (let step = 0; step <= 20; step++) {
    const candidate = mix(preferred, endpoint, step / 20)
    if (backgrounds.every((background) => contrast(candidate, background) >= 4.5)) return candidate
  }
  return endpoint
}

export function appearanceTokens(value: Appearance): Record<string, string> {
  const background = normalizeColor(value.background) ?? DEFAULT_APPEARANCE.background
  const paper = normalizeColor(value.paper) ?? DEFAULT_APPEARANCE.paper
  const dark = luminance(background) < .179
  const paperDark = luminance(paper) < .179
  const surface = mix(background, dark ? '#000000' : '#ffffff', dark ? .2 : .94)
  const softSurface = mix(background, dark ? '#000000' : '#ffffff', dark ? .1 : .65)
  const hover = mix(background, dark ? '#000000' : '#ffffff', dark ? .05 : .4)
  const soft = dark ? '#302b4c' : '#eeebfb'
  const backgrounds = [background, surface, softSurface, hover]
  return {
    '--app-bg': background, '--surface': surface, '--surface-soft': softSurface, '--surface-hover': hover,
    '--text': readable(dark ? '#edf1f8' : '#273047', backgrounds, dark),
    '--text-secondary': readable(dark ? '#c4cddd' : '#566178', backgrounds, dark),
    '--muted': readable(dark ? '#abb8ce' : '#69758b', backgrounds, dark),
    '--line': mix(surface, dark ? '#ffffff' : '#26344d', dark ? .19 : .15),
    '--accent': '#625bd0', '--accent-dark': '#5147b8', '--soft': soft,
    '--accent-ink': readable(dark ? '#c7bcff' : '#6252aa', [...backgrounds, soft], dark),
    '--shadow': dark ? '0 10px 32px #00000026' : '0 8px 28px #27314909',
    '--success-bg': dark ? '#1b3833' : '#eaf5ee', '--success-text': dark ? '#9ddbbe' : '#2c704c',
    '--warning-bg': dark ? '#3d3220' : '#fff5df', '--warning-text': dark ? '#ebcc8d' : '#805d22',
    '--error-bg': dark ? '#422b32' : '#fff0ed', '--error-text': dark ? '#f3b2b5' : '#a34241',
    '--info-bg': dark ? '#25334b' : '#edf2fc', '--info-text': dark ? '#b5c9ef' : '#466490',
    '--paper-bg': paper, '--paper-text': readable(paperDark ? '#e5e9ef' : '#30384a', [paper], paperDark),
    '--paper-muted': readable(paperDark ? '#acb9cd' : '#788196', [paper], paperDark),
    '--paper-line': mix(paper, paperDark ? '#ffffff' : '#26344d', .17),
    '--paper-scheme': paperDark ? 'dark' : 'light',
  }
}

function applyAppearance() {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  for (const [key, value] of Object.entries(appearanceTokens(appearance))) root.style.setProperty(key, value)
  root.style.colorScheme = luminance(appearance.background) < .179 ? 'dark' : 'light'
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', appearance.background)
}
export function initializeAppearance() {
  try {
    const raw = localStorage.getItem(APPEARANCE_KEY)
    if (raw) {
      const saved: unknown = JSON.parse(raw)
      if (saved && typeof saved === 'object') {
        const value = saved as Partial<Appearance>
        appearance.background = normalizeColor(value.background) ?? DEFAULT_APPEARANCE.background
        appearance.paper = normalizeColor(value.paper) ?? DEFAULT_APPEARANCE.paper
      }
    }
  } catch { /* Invalid or unavailable browser preferences must not block opening a manuscript. */ }
  applyAppearance()
}
export function setAppearance(update: Partial<Appearance>): boolean {
  if (Object.values(update).some((value) => normalizeColor(value) === null)) return false
  if (update.background) appearance.background = normalizeColor(update.background)!
  if (update.paper) appearance.paper = normalizeColor(update.paper)!
  applyAppearance()
  try {
    localStorage.setItem(APPEARANCE_KEY, JSON.stringify({ background: appearance.background, paper: appearance.paper }))
    appearanceWarning.value = ''
  } catch { appearanceWarning.value = '颜色已应用，但浏览器暂时无法保存偏好，刷新后可能恢复默认。' }
  return true
}
