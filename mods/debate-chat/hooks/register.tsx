import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { ChatData, ChatMsg } from '../types'
import { isMessageName, parseMessage, speakerColor } from './parse'

const PANE = 'debate-chat'
const TITLE = 'Debate chat'
const POLL_MS = 2000
const SHOW = 40 // most messages drawn
const CHAR_BUDGET = 80_000 // a tree draws only its first 100k characters, in written order

const EMPTY: ChatData = { dir: '', msgs: [], polledAt: 0, error: '' }
const data = atom({ plugin: 'debate-chat', key: 'data' } as const, EMPTY, { shape: 'data-1' })
// Session override set by `/debate-chat <dir>`; '' means use the userConfig `dir`.
const dirOverride = atom({ plugin: 'debate-chat', key: 'dir' } as const, '', { shape: 'dir-1' })

// Module state: starts over on each reload, which is fine (the atom keeps the messages).
let defaultDir = ''
let polling = false
let firstPoll = true
let lastScroll = '' // answer of the last follow-to-end scroll, for /debate-chat's reply
let timer: { cancel(): void } | undefined
const seen = new Map<string, string>() // name -> "size:mtime" already folded into the atom
const pending = new Map<string, string>() // name -> sig seen last poll, waiting to be stable

const trimDir = (d: string) => d.trim().replace(/\/+$/, '')

async function poll($: any): Promise<void> {
  if (polling) return
  polling = true
  try {
    const dir = trimDir((await read($, dirOverride)) || defaultDir)
    const now = Number(await $.clock.now())
    const prev = await read($, data)
    const sameDir = prev.dir === dir
    if (!sameDir) {
      seen.clear()
      pending.clear()
      firstPoll = true
    }
    if (!dir) {
      await update($, data, () => ({ ...EMPTY, polledAt: now, error: 'No folder set. Run /debate-chat <absolute dir>.' }))
      return
    }
    let entries: Array<{ name: string; kind: string; size: number; mtimeMs: number }>
    try {
      entries = await $.fs.list(dir)
    } catch (err) {
      const why = err instanceof Error ? err.message : String(err)
      await update($, data, d => ({ ...(sameDir ? d : EMPTY), dir, polledAt: now, error: `Cannot list folder: ${why}` }))
      return
    }
    const byName = new Map<string, ChatMsg>((sameDir ? prev.msgs : []).map(m => [m.name, m]))
    let changed = !sameDir || prev.error !== ''
    const present = new Set<string>()
    for (const f of entries) {
      if (f.kind !== 'file' || !isMessageName(f.name)) continue
      present.add(f.name)
      const sig = `${f.size}:${f.mtimeMs}`
      if (f.size === 0) continue // still being written
      if (seen.get(f.name) === sig) continue
      // A new or changed file is read once its size and mtime hold for one poll,
      // so a half-written message is not shown; files already there on load go at once.
      if (!firstPoll && pending.get(f.name) !== sig) {
        pending.set(f.name, sig)
        continue
      }
      pending.delete(f.name)
      let text: string
      try {
        text = String(await $.fs.read(`${dir}/${f.name}`))
      } catch {
        continue
      }
      seen.set(f.name, sig)
      const parsed = parseMessage(f.name, text)
      const old = byName.get(f.name)
      const same =
        old && old.body === parsed.body && old.from === parsed.from && old.model === parsed.model && old.phase === parsed.phase
      if (same) continue
      byName.set(f.name, { ...parsed, edits: old ? old.edits + 1 : 0 })
      changed = true
    }
    for (const n of [...byName.keys()]) {
      if (!present.has(n)) {
        byName.delete(n)
        seen.delete(n)
        changed = true
      }
    }
    firstPoll = false
    const grew = byName.size > (sameDir ? prev.msgs.length : 0)
    if (changed) {
      const msgs = [...byName.values()].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
      await update($, data, () => ({ dir, msgs, polledAt: now, error: '' }))
    } // no write when nothing changed: a write redraws the pane
    if (grew) {
      // Follow the newest message. Pulls the view down even if the person scrolled up.
      try {
        const r = await $.ui.scroll({ in: PANE, to: 'end' })
        lastScroll = r && (r as any).deny ? `deny: ${(r as any).deny}` : 'ok'
      } catch (err) {
        lastScroll = `threw: ${err instanceof Error ? err.message : String(err)}`
      }
    }
  } finally {
    polling = false
  }
}

function startTimer($: any): void {
  timer?.cancel()
  timer = $.clock.every(POLL_MS, () => poll($))
}

export const register: Register = (on, options) => {
  defaultDir = trimDir(String((options as any)?.dir ?? ''))
  timer?.cancel()
  timer = undefined
  polling = false
  firstPoll = true
  seen.clear()
  pending.clear()

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'debate-chat',
      description: 'Watch a debate chat folder as a live group chat (pane)',
      argumentHint: '[<absolute dir> | close]',
    })
    startTimer($)
    void poll($)
    void $.ui.open({ id: PANE, title: TITLE })
    return next(e)
  })

  on('command.run', { command: 'debate-chat' }, async ($, e) => {
    const arg = e.args.trim()
    if (arg === 'close') {
      await $.ui.close({ id: PANE })
      return { text: 'Debate chat pane closed (still polling; /debate-chat reopens).' }
    }
    if (arg) {
      if (!arg.startsWith('/')) return { text: 'Give an absolute folder path, e.g. /debate-chat /tmp/debate/chat' }
      await update($, dirOverride, () => trimDir(arg))
    }
    if (!timer) startTimer($)
    await poll($)
    await $.ui.open({ id: PANE, title: TITLE, focus: true })
    const d = await read($, data)
    const follow = lastScroll && lastScroll !== 'ok' ? ` [follow-to-end ${lastScroll}]` : ''
    return { text: `Debate chat: ${d.dir} (${d.msgs.length} messages)${d.error ? ' - ' + d.error : ''}${follow}` }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Markdown } = $.ui.resolve(e)
    const d = await read($, data)
    // Newest first back to a character budget: a tree draws only its first 100k characters.
    let budget = CHAR_BUDGET
    let start = d.msgs.length
    while (start > 0 && d.msgs.length - start < SHOW) {
      const cost = d.msgs[start - 1]!.body.length + 200
      if (cost > budget && start < d.msgs.length) break
      budget -= cost
      start--
    }
    const shown = d.msgs.slice(start)
    const hidden = d.msgs.length - shown.length
    const speakers = [...new Set(d.msgs.map(m => m.from))]

    return (
      <Box flexDirection="column">
        <Text dimColor wrap="truncate-start">{d.dir || '(no folder)'}</Text>
        <Box flexDirection="row" gap={1}>
          <Text dimColor>{`${d.msgs.length} msgs ·`}</Text>
          {speakers.map(s => (
            <Text key={`who:${s}`} color={speakerColor(s)}>{s}</Text>
          ))}
        </Box>
        {d.error ? <Text color="error">{d.error}</Text> : null}
        {hidden > 0 ? <Text dimColor>{`… ${hidden} earlier messages not shown`}</Text> : null}
        {shown.length === 0 && !d.error ? <Text dimColor>No messages yet. Polling every 2s.</Text> : null}
        {shown.map(m => {
          const tags = [m.model ? `[${m.model}]` : '', m.phase ? `phase ${m.phase}` : '', m.time, m.edits ? '(edited)' : '', ...m.extra]
            .filter(Boolean)
            .join(' · ')
          return (
            <Box key={`m:${m.name}`} flexDirection="column" marginTop={1}>
              <Box flexDirection="row" gap={1}>
                <Text bold color={speakerColor(m.from)}>{`● ${m.from}`}</Text>
                <Text dimColor wrap="truncate-end">{tags}</Text>
              </Box>
              <Box paddingLeft={1} borderStyle="quote" borderColor={speakerColor(m.from)}>
                <Markdown text={m.body || '_(empty)_'} />
              </Box>
            </Box>
          )
        })}
      </Box>
    )
  })
}
