// Pure: one message file's name + text -> a chat message. No $ here.
import type { ChatMsg } from '../types'

const NAME = /^(\d{8}T\d{6})-(.+)\.md$/
// eslint-disable-next-line no-control-regex
const CTRL = /[\x00-\x08\x0b-\x1f\x7f]/g

export const BODY_CAP = 30_000

export function isMessageName(name: string): boolean {
  return name.endsWith('.md') && !name.startsWith('.')
}

export function parseMessage(name: string, text: string): Omit<ChatMsg, 'edits'> {
  const m = NAME.exec(name)
  const stamp = m?.[1] ?? ''
  let from = m?.[2] ?? name.replace(/\.md$/, '')
  const meta: Record<string, string> = {}
  let body = text
  const lines = text.split(/\r?\n/)
  if (lines[0]?.trim() === '---') {
    const end = lines.findIndex((l, i) => i > 0 && l.trim() === '---')
    if (end > 0) {
      for (const l of lines.slice(1, end)) {
        const i = l.indexOf(':')
        if (i <= 0) continue
        meta[l.slice(0, i).trim().toLowerCase()] = l
          .slice(i + 1)
          .trim()
          .replace(/^(["'])(.*)\1$/, '$2')
      }
      body = lines.slice(end + 1).join('\n')
    }
  }
  if (meta.from) from = meta.from
  body = body.replace(CTRL, '').replace(/^\n+|\s+$/g, '')
  if (body.length > BODY_CAP) body = body.slice(0, BODY_CAP) + `\n\n… (${body.length - BODY_CAP} more characters in ${name})`
  const time = stamp ? `${stamp.slice(9, 11)}:${stamp.slice(11, 13)}:${stamp.slice(13, 15)}` : ''
  const extra = Object.entries(meta)
    .filter(([k]) => k !== 'from' && k !== 'model' && k !== 'phase')
    .map(([k, v]) => `${k}: ${v}`)
  return { name, from, model: meta.model ?? '', phase: meta.phase ?? '', time, body, extra }
}

const FIXED: Record<string, string> = {
  chair: '#e5c07b',
  fable: '#c678dd',
  astra: '#56b6c2',
  operator: '#98c379',
  opus: '#61afef',
  sol: '#d19a66',
  sonnet: '#7aa2f7',
  terra: '#9ece6a',
  haiku: '#f7768e',
  luna: '#bb9af7',
}
const PALETTE = ['#e06c75', '#61afef', '#98c379', '#d19a66', '#c678dd', '#56b6c2', '#e5c07b', '#7dcfff']

export function speakerColor(from: string): string {
  const k = from.toLowerCase()
  if (FIXED[k]) return FIXED[k]
  let h = 0
  for (const c of k) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return PALETTE[h % PALETTE.length] ?? '#999999'
}
