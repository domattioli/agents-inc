import { expect, mock, test } from 'claude-code/testing'

import { parseMessage, speakerColor } from './parse'

const DIR = '/d/chat'
const NOW = Date.parse('2026-12-20T12:00:00.000Z')
const PANE = {
  plugin: 'debate-chat',
  component: 'Pane',
  requestId: 'debate-chat',
  props: { title: 'Debate chat', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

const fm = (from: string, phase: string, body: string, model = '') =>
  `---\nfrom: ${from}\n${model ? `model: ${model}\n` : ''}phase: ${phase}\n---\n${body}\n`

type Disk = Map<string, Map<string, { text: string; mtimeMs: number }>>
function world(on: any, disk: Disk) {
  const clock = mock.clock(on, { now: NOW })
  const scrolls: unknown[] = []
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.close', () => ({ value: undefined }))
  on('ui.scroll', { requestId: 'debate-chat' }, (_: any, e: any) => {
    scrolls.push(e.requestId)
    return {}
  })
  on('command.register', () => ({ value: undefined }))
  on('fs.list', (_: any, e: any) => {
    const d = disk.get(String(e.path))
    if (!d) throw new Error('ENOENT ' + e.path)
    return { value: [...d].map(([name, f]) => ({ name, kind: 'file', size: f.text.length, mtimeMs: f.mtimeMs, isLink: false })) }
  })
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path)
    const f = disk.get(p.slice(0, p.lastIndexOf('/')))?.get(p.slice(p.lastIndexOf('/') + 1))
    if (!f) throw new Error('ENOENT')
    return { value: f.text }
  })
  return { clock, scrolls }
}

test('parse: front matter, model with colon and parens, no front matter', () => {
  const a = parseMessage('20261220T124434-chair.md', fm('chair', 'kickoff', 'Hello: all', 'claude-opus (CoS): x'))
  expect(a.from).toBe('chair')
  expect(a.model).toBe('claude-opus (CoS): x')
  expect(a.phase).toBe('kickoff')
  expect(a.time).toBe('12:44:34')
  expect(a.body).toBe('Hello: all')
  const b = parseMessage('20261220T100000-gemini.md', 'just text\n')
  expect(b.from).toBe('gemini')
  expect(b.model).toBe('')
  expect(b.body).toBe('just text')
  expect(speakerColor('fable')).toBe(speakerColor('Fable'))
  expect(speakerColor('newseat')).toMatch(/^#/)
})

test('pane: shows existing messages, follows a new one once stable, marks an edit', { options: { dir: DIR } }, async ($, on) => {
  const disk: Disk = new Map([[DIR, new Map([['20261220T120000-chair.md', { text: fm('chair', 'kickoff', 'Debate open.', 'opus'), mtimeMs: NOW - 5000 }]])]])
  const { clock, scrolls } = world(on, disk)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ key: 'm:20261220T120000-chair.md' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /● chair/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /\[opus\] · phase kickoff · 12:00:00/ })).toBeDefined()
    await ui.unmount()
  }

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  disk.get(DIR)!.set('20261220T120100-fable.md', { text: fm('fable', '1', 'My list.'), mtimeMs: clock.now() })
  await clock.advance(2000) // seen once: pending
  expect(await ui.find({ key: 'm:20261220T120100-fable.md' })).toBeUndefined()
  await clock.advance(2000) // stable: shown
  expect(await ui.find({ key: 'm:20261220T120100-fable.md' })).toBeDefined()
  const reply = JSON.stringify(await $.command.run({ command: 'debate-chat', args: '' } as any))
  expect(reply).toMatch(/2 messages/)
  // The kit answers $.ui.scroll with "no implementation for ui.scroll" (it resolves no window),
  // so follow-to-end is checked only in a live session; /debate-chat's reply shows its failure.
  expect(reply).toMatch(/follow-to-end threw: no implementation for ui\.scroll/)
  void scrolls

  disk.get(DIR)!.set('20261220T120000-chair.md', { text: fm('chair', 'kickoff', 'Debate open (fixed).'), mtimeMs: clock.now() })
  await clock.advance(4000)
  expect(await ui.find({ type: 'Text', text: /\(edited\)/ })).toBeDefined()
  await ui.unmount()
})

test('pane: a missing folder says so; /debate-chat <dir> switches folder', { options: { dir: '/nope' } }, async ($, on) => {
  const disk: Disk = new Map([[DIR, new Map([['20261220T120000-astra.md', { text: fm('astra', '1', 'Astra here.'), mtimeMs: NOW }]])]])
  world(on, disk)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Cannot list folder/ })).toBeDefined()
  await ui.unmount()

  const r = await $.command.run({ command: 'debate-chat', args: DIR } as any)
  expect(JSON.stringify(r)).toMatch(/1 messages/)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ key: 'm:20261220T120000-astra.md' })).toBeDefined()
  await ui.unmount()
})
