// Spec 050 FR-023: open and stop on a dispatch run row. The stop acts on the run that was selected at the key press.
import { expect, mock, test } from 'claude-code/testing'

import { buildBoard, newMem, runFrom } from './board-model'
import { cancelArgv, eventLines, refuseStop, runRegion, stopAnswer } from './board-run'
import { footerKeys, plain } from './board-render'

const T0 = Date.UTC(2099, 10, 12, 12, 0, 0)
const MIN = 60_000
const ROOT = '.scratch/agents-inc-runs'
const A = '20991112T120010Z-luna-aaa111'
const B = '20991112T120020Z-terra-bbb222'
const HINT = ' · click here to use keys'

type World = { files: Record<string, string>; mtime: Record<string, number>; runs: string[][]; answer: () => any; duringExists?: () => Promise<void>; agents?: object[]; sent?: object; ignore?: () => number | Promise<number>; gitAsked?: string[][]; gitEvents?: any[] }
const runFile = (id: string, model: string, extra: object = {}) => JSON.stringify({ run_id: id, model, kind: 'codex', ...extra })
const world = (): World => ({
  files: {
    [`${ROOT}/${A}/run.json`]: runFile(A, 'luna'), [`${ROOT}/${A}/slots.json`]: '{"TASK":"write store tests"}',
    [`${ROOT}/${B}/run.json`]: runFile(B, 'terra'), [`${ROOT}/${B}/slots.json`]: '{"TASK":"review PR 212"}',
  },
  mtime: {}, runs: [], answer: () => ({ exitCode: 0, stdout: 'cancelled group 4242\n', stderr: '' }),
})

async function start($: any, on: any, w: World) {
  const below = (p: unknown) => String(p).slice(String(p).indexOf('.scratch/'))
  on('agent.register', (_$: any, e: any) => ({ value: { agent: `agents-inc:${e.name}` } }))
  on('tool.register', () => ({ value: {} }))
  on('session.start', (_$: any, e: any) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 's1' }))
  on('session.cwd', () => ({ value: '/work' }))
  on('ui.log', () => ({ value: undefined }))
  on('command.register', () => ({ value: { command: 'board' } }))
  on('agent.list', () => ({ value: w.agents ?? [] }))
  on('session.send', () => w.sent as any)
  on('store.get', () => ({ value: undefined }))
  on('store.set', () => ({ value: undefined }))
  on('store.keys', () => ({ value: [] }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.close', () => ({}))
  on('fs.list', (_$: any, e: any) => {
    const path = below(e.path)
    if (path === ROOT) return { value: [...new Set(Object.keys(w.files).map(f => f.split('/')[2]!))].map(name => ({ name, kind: 'dir', size: 0, mtimeMs: 0, isLink: false })) }
    return { value: Object.keys(w.files).filter(f => f.startsWith(path + '/')).map(f => ({ name: f.slice(path.length + 1), kind: 'file', size: 1, mtimeMs: w.mtime[f] ?? T0 + 2000, isLink: false })) }
  })
  on('fs.exists', async (_$: any, e: any) => {
    await w.duringExists?.()
    return { value: Object.keys(w.files).some(f => f === below(e.path) || f.startsWith(below(e.path) + '/')) }
  })
  on('fs.stat', (_$: any, e: any) => {
    const text = w.files[below(e.path)]
    if (text === undefined) throw new Error('ENOENT')
    return { value: { size: text.length, kind: 'file', mtimeMs: T0 } }
  })
  on('fs.read', (_$: any, e: any) => {
    const text = w.files[below(e.path)]
    if (text === undefined) throw new Error('ENOENT')
    return { value: text }
  })
  on('process.spawn', async function* () {
    yield { stream: 'stdout' as const, text: JSON.stringify({ offered: false, models: [] }) }
    return { value: { code: 0, signal: null } }
  })
  on('process.run', async (_$: any, e: any) => {
    if (e.argv[0] === 'agents-inc' && e.argv.includes('--cancel')) return w.runs.push([...e.argv]), { value: await w.answer() }
    if (e.argv[0] === 'git') {
      w.gitAsked?.push([...e.argv])
      w.gitEvents?.push(e)
      return { value: { exitCode: (await w.ignore?.()) ?? 0, stdout: '', stderr: '' } }
    }
    return { value: { exitCode: 0, stdout: '', stderr: '' } }
  })
  const clock = mock.clock(on, { now: T0 })
  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
  await clock.advance(2100)
  return clock
}
const mount = ($: any, bodyColumns = 80) => $.ui.mount({ plugin: 'agents-inc', component: 'Pane', requestId: 'Board', surface: 'terminal', props: { title: 'Board', isFocused: false, bodyColumns, placement: 'dock', scroll: { offset: 0, bodyRows: 30 }, view: {} } } as any)
const texts = async ($: any, bodyColumns = 80): Promise<string[]> => {
  const ui = await mount($, bodyColumns)
  const out = [...new Set<string>((await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text)))]
  await ui.unmount()
  return out
}
const key = async ($: any, k: string) => {
  const ui = await mount($)
  await ui.key({ key: k })
  await ui.unmount()
}
// A key press returns before a handler that waits on a file or a command ends: wait for the line it says at the end.
const said = async ($: any, line: string) => {
  for (let i = 0; i < 100; i++) {
    if ((await texts($)).includes(line)) return
    await new Promise(r => setTimeout(r, 5))
  }
  expect(await texts($)).toContain(line)
}
const pick = async ($: any, name: string) => {
  for (let i = 0; i < 4; i++) {
    await key($, 'down')
    if ((await texts($)).some(t => t.startsWith('▸') && t.includes(name))) return
  }
  throw new Error(`no row ${name}`)
}

// --- rows ---------------------------------------------------------------------------------------------------------

test('run rows: a running run offers open and stop, an ended one open and dismiss, a free one no stop', () => {
  const m = newMem()
  const add = (id: string, extra: object, newest = T0) => (m.runs[id] = runFrom(id, { runJson: runFile(id, 'luna', extra), slotsJson: '{"TASK":"t"}' }, newest))
  add('20991112T120000Z-luna-running', {})
  add('20991112T120000Z-luna-free00', { kind: 'free' })
  add('20991112T120000Z-luna-lost00', {}, T0 - 6 * MIN)
  add('20991112T120000Z-luna-failed', { outcome: 'red', reason: 'gate-failed' })
  add('20991112T120000Z-luna-paused', { outcome: 'red', reason: 'quota-paused' })
  const b = buildBoard(m, T0)
  const keys = (part: string) => footerKeys([...b.working, ...b.trouble, ...b.needs].find(e => e.runId!.endsWith(part)))
  expect(keys('running')).toBe('↑↓ select  o open  s stop')
  expect(keys('free00')).toBe('↑↓ select  o open')
  expect(keys('lost00')).toBe('↑↓ select  o open  s stop  d dismiss')
  expect(keys('failed')).toBe('↑↓ select  o open  d dismiss')
  expect(keys('paused')).toBe('↑↓ select  o open  d dismiss')
  // before run.json exists the kind comes from the run.start event
  expect(runFrom(A, { events: '{"event":{"type":"run.start","kind":"free"}}\n' }, T0).kind).toBe('free')
})

// --- runs written outside the folder the Board reads ---------------------------------------------------------------

const UNSEEN = 'dispatch runs not visible: .scratch not ignored'

test('an empty Board says that dispatch runs are not visible when git does not ignore .scratch', async ($, on) => {
  const w = { ...world(), files: {}, ignore: () => 1, gitAsked: [] as string[][] }
  const clock = await start($, on, w)
  await clock.advance(10_000)
  expect(await texts($)).toContain(UNSEEN)
  expect(w.gitAsked).toEqual([['git', '-C', '/work', 'check-ignore', '-q', '.scratch/']]) // once, not at every poll
})

test('no such line when git ignores .scratch', async ($, on) => {
  await start($, on, { ...world(), ignore: () => 0 })
  expect(await texts($)).not.toContain(UNSEEN)
})

test('no such line when git cannot be run', async ($, on) => {
  await start($, on, {
    ...world(),
    ignore: () => {
      throw new Error('no git')
    },
  })
  expect(await texts($)).not.toContain(UNSEEN)
})

test('a folder where git cannot check .scratch is not called "not ignored"', async ($, on) => {
  await start($, on, { ...world(), files: {}, ignore: () => 128 })
  const t = await texts($)
  expect(t).toContain('dispatch runs not visible: git cannot check .scratch')
  expect(t).not.toContain(UNSEEN)
})

test('the line is checked again later, and goes once git ignores .scratch', async ($, on) => {
  let code = 1
  const clock = await start($, on, { ...world(), files: {}, ignore: () => code })
  expect(await texts($)).toContain(UNSEEN)
  code = 0
  await clock.advance(40_000)
  expect(await texts($)).not.toContain(UNSEEN)
})

test('a narrow pane shows the line too, cut to its width', async ($, on) => {
  await start($, on, { ...world(), files: {}, ignore: () => 1 })
  expect(await texts($, 29)).toContain(UNSEEN.slice(0, 28) + '…')
})

test('git gets a short time limit, so it cannot hold up the poll', async ($, on) => {
  const w = { ...world(), files: {}, gitEvents: [] as any[] }
  await start($, on, w)
  expect(JSON.stringify(w.gitEvents[0])).toContain('"timeoutMs":2000')
})

test('a failed git call keeps the line and is not repeated for five minutes', async ($, on) => {
  let fail = false
  const w = {
    ...world(), files: {}, gitAsked: [] as string[][],
    ignore: () => {
      if (fail) throw new Error('timed out')
      return 1
    },
  }
  const clock = await start($, on, w)
  fail = true
  await clock.advance(40_000)
  expect(w.gitAsked.length).toBe(2)
  await clock.advance(200_000)
  expect(w.gitAsked.length).toBe(2)
  expect(await texts($)).toContain(UNSEEN)
  await clock.advance(120_000)
  expect(w.gitAsked.length).toBe(3)
})

test('the five minutes after a git that hangs start when it gives up', async ($, on) => {
  let giveUp = () => {}
  const w = {
    ...world(), files: {}, gitAsked: [] as string[][],
    ignore: () => new Promise<number>((_, reject) => { giveUp = () => reject(new Error('timed out')) }),
  }
  const clock = await start($, on, w)
  await clock.advance(400_000)
  expect(w.gitAsked.length).toBe(1) // no second call while the first is open
  giveUp()
  await clock.advance(40_000)
  expect(w.gitAsked.length).toBe(1)
  expect(await texts($)).not.toContain(UNSEEN)
})

// --- stop ---------------------------------------------------------------------------------------------------------

test('stop runs the dispatch cancel command once, on the selected run, and says what it answered', async ($, on) => {
  const w = world()
  await start($, on, w)
  await pick($, 'terra')
  await key($, 's')
  await said($, 'stopped terra (review PR 212)')
  expect(w.runs).toEqual([['agents-inc', 'dispatch', '--cancel', `/work/${ROOT}/${B}`]])
  await key($, 'down') // the answer leaves with the next key
  expect((await texts($)).some(t => t.startsWith('stopped'))).toBe(false)
})

test('stop keeps its run when a refresh moves the rows while it waits', async ($, on) => {
  const w = world()
  const clock = await start($, on, w)
  await pick($, 'terra')
  // between the key press and the command a poll adds a run and hides the chosen one, so every row moves
  w.duringExists = async () => {
    w.duringExists = undefined
    w.files[`${ROOT}/${B}/run.json`] = runFile(B, 'terra', { outcome: 'green' })
    w.mtime[`${ROOT}/${B}/run.json`] = T0 + 9000
    w.files[`${ROOT}/20991112T120030Z-sol-ccc333/run.json`] = runFile('20991112T120030Z-sol-ccc333', 'sol')
    await clock.advance(2100)
  }
  await key($, 's')
  await said($, 'stopped terra (review PR 212)')
  expect(w.runs.map(a => a[3])).toEqual([`/work/${ROOT}/${B}`])
  const t = await texts($)
  expect(t.some(x => x.includes('● sol'))).toBe(true)
  expect(t.some(x => x.includes('● terra'))).toBe(false)
})

test('stop on a row that vanished in a refresh does nothing, and never reaches the neighbour', async ($, on) => {
  const w = world()
  const clock = await start($, on, w)
  await pick($, 'terra')
  w.files[`${ROOT}/${B}/run.json`] = runFile(B, 'terra', { outcome: 'green' })
  w.mtime[`${ROOT}/${B}/run.json`] = T0 + 9000
  await clock.advance(2100)
  expect((await texts($)).some(t => t.includes('terra'))).toBe(false) // finished: hidden
  await key($, 's')
  await new Promise(r => setTimeout(r, 50)) // a wrong stop would reach the command after the key press returned
  expect(w.runs).toEqual([])
})

test('stop refuses a run that ended since the last poll, a missing one and one with another id, with the reason', async ($, on) => {
  const w = world()
  await start($, on, w)
  await pick($, 'terra')
  const file = `${ROOT}/${B}/run.json`
  w.files[file] = runFile(B, 'terra', { outcome: 'red' })
  await key($, 's')
  await said($, 'not stopped: terra (review PR 212): already ended: red')
  w.files[file] = runFile(A, 'terra')
  await key($, 's')
  await said($, `not stopped: terra (review PR 212): its run.json names another run, ${A}`)
  delete w.files[file]
  delete w.files[`${ROOT}/${B}/slots.json`]
  await key($, 's')
  await said($, 'not stopped: terra (review PR 212): its run directory is gone')
  expect(w.runs).toEqual([])
})

test('a second stop while the first waits is not sent again', async ($, on) => {
  const w = world()
  let release: (v: any) => void = () => {}
  w.answer = () => new Promise(r => (release = r))
  await start($, on, w)
  await pick($, 'luna')
  const ui = await mount($)
  const shown = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
  const first = ui.key({ key: 's' })
  for (let i = 0; i < 50 && !w.runs.length; i++) await new Promise(r => setTimeout(r, 2))
  await ui.key({ key: 's' })
  expect(await shown()).toContain('already stopping luna (write store tests)')
  release({ exitCode: 0, stdout: 'cancelled group 1\n', stderr: '' })
  await first
  expect(w.runs).toHaveLength(1)
  expect(await shown()).toContain('stopped luna (write store tests)')
  await ui.unmount()
})

test('stopAnswer: only a confirmed cancel reads as stopped', () => {
  expect(stopAnswer('luna', { exitCode: 0, stdout: 'cancelled group 9 (killed)\n' })).toBe('stopped luna')
  expect(stopAnswer('luna', { exitCode: 0, stdout: 'nothing to cancel\n' })).toBe('not stopped: luna: nothing to cancel, it has not started yet or has just ended')
  expect(stopAnswer('luna', { exitCode: 1, stdout: 'cancel-denied group 9\n' })).toBe('not stopped: luna: cancel-denied group 9')
  expect(stopAnswer('luna', { exitCode: 2, stdout: '', stderr: 'usage\nerror: no such option\n' })).toBe('not stopped: luna: error: no such option')
  expect(stopAnswer('luna', { exitCode: 3 })).toBe('not stopped: luna: exit 3')
})

test('refuseStop: a resumed run is not ended by its older outcome; a bad id never reaches the command', () => {
  expect(refuseStop(A, true, runFile(A, 'luna', { outcome: 'red', active_turn: 2 }))).toBeUndefined()
  expect(refuseStop(A, true, undefined)).toBeUndefined() // run.json not written yet: the command decides
  expect(refuseStop('../x', true, undefined)).toBe('its run id is not valid')
  expect(cancelArgv('/work/', A)[3]).toBe(`/work/${ROOT}/${A}`)
})

// --- open ---------------------------------------------------------------------------------------------------------

test('open shows the last events of the selected run and follows them; x closes it', async ($, on) => {
  const w = world()
  const events = `${ROOT}/${A}/events.jsonl`
  w.files[events] = '{"event":{"type":"item.started","item":{"type":"command_execution","command":"/bin/bash -lc \'pytest -q\'"}}}\n'
  const clock = await start($, on, w)
  await pick($, 'luna')
  await key($, 'o')
  let t = await texts($)
  for (const want of ['RUN', 'luna  write store tests', A, 'last events', '  run pytest -q']) expect(t).toContain(want)
  expect(t.some(x => x.startsWith('running'))).toBe(true)
  w.files[events] += '{"event":{"type":"item.completed","item":{"type":"command_execution","exit_code":1}}}\n'
  await clock.advance(2100)
  expect(await texts($)).toContain('    exit 1')
  const ui = await mount($)
  expect(((await ui.find({ type: 'Client' })) as any)?.props?.props?.keys).toBe('↑↓ select  o open  s stop  x close')
  await ui.unmount()
  await key($, 'x')
  t = await texts($)
  expect(t).not.toContain('RUN')
  expect(w.runs).toEqual([])
})

test('the run region closes when the selection moves, so stop never acts on a run other than the one shown', async ($, on) => {
  const w = world()
  await start($, on, w)
  await pick($, 'luna')
  await key($, 'o')
  expect(await texts($)).toContain('RUN')
  await key($, 'down')
  expect(await texts($)).not.toContain('RUN')
})

test('events: Codex and Claude rows as short lines, control characters out, broken lines skipped', () => {
  const row = (event: object) => JSON.stringify({ event })
  const text = [
    'not json', row({ type: 'run.start', kind: 'codex' }),
    row({ type: 'item.completed', item: { type: 'agent_message', text: 'Done.\n\u001b[31mred' } }),
    row({ type: 'item.completed', item: { type: 'file_change', changes: [{ path: 'a/b.py' }] } }),
    row({ type: 'assistant', message: { content: [{ type: 'text', text: 'Checking.' }, { type: 'tool_use', name: 'Bash', input: { command: 'git status' } }] } }),
    row({ type: 'item.started', item: { type: 'command_execution', command: 'curl -H "X-Key: sk-testABCDEFGHIJKLMNOPQRST" x.test' } }),
    row({ type: 'run.end', outcome: 'green' }),
  ].join('\n')
  expect(eventLines(text)).toEqual(['Done. [31mred', 'edit a/b.py', 'Checking.', 'run git status', 'run curl -H "X-Key: [redacted]" x.test', 'ended: green'])
  expect(eventLines(Array.from({ length: 30 }, (_, i) => row({ type: 'item.completed', item: { type: 'agent_message', text: `m${i}` } })).join('\n'))).toHaveLength(8)
})

test('the run region fits 80, 34 and 30 columns', () => {
  const run = runFrom(A, { runJson: runFile(A, 'luna'), slotsJson: '{"TASK":"refactor the entire authentication subsystem and its tests"}' }, T0)
  for (const width of [80, 34, 30]) for (const l of runRegion(run, 'luna', { runId: A, lines: ['run ' + 'x'.repeat(200)] }, T0, width)) expect(plain(l).length).toBeLessThanOrEqual(width)
})

// --- why ----------------------------------------------------------------------------------------------------------

test('a TROUBLE row keeps its class; the run region says the recorded reason once, cut like the task', async ($, on) => {
  const w = world()
  w.files[`${ROOT}/${B}/run.json`] = runFile(B, 'terra', {
    outcome: 'red', reason: 'gate-failed',
    gate_results: [
      { argv: ['ruff', 'check', '.'], state: 'passed', rc: 0, last_line: 'ok' },
      { argv: ['pytest', '-q'], state: 'failed', reason: 'gate-failed', rc: 1, last_line: '3 failed, 40 passed' },
    ],
  })
  await start($, on, w)
  await pick($, 'terra')
  const row = (await texts($)).find(t => t.startsWith('▸'))!
  expect(row).toContain('failed check')
  expect(row).not.toContain('pytest')
  await key($, 'o')
  const t = await texts($)
  expect(t).toContain('red: gate-failed: pytest -q: 3 failed, 40 passed')
  expect(t.filter(x => x.includes('gate-failed'))).toHaveLength(1)
  for (const width of [80, 34, 30]) {
    const run = runFrom(B, { runJson: w.files[`${ROOT}/${B}/run.json`] }, T0)
    const line = runRegion(run, 'terra', { runId: B, lines: [] }, T0, width).map(plain).find(l => l.startsWith('red'))!
    expect(line).toBe(width === 80 ? 'red: gate-failed: pytest -q: 3 failed, 40 passed' : 'red: gate-failed: pytest -q: 3 failed, 40 passed'.slice(0, width - 1) + '…')
  }
})

test('the recorded reason: detail, a check that did not start, a silent check, a refusal, none', () => {
  const why = (extra: object) => runFrom(A, { runJson: runFile(A, 'luna', extra) }, T0).why
  expect(why({ outcome: 'red', reason: 'rc-nonzero', reason_detail: 'error:_model\u001b[31m_not_found' })).toBe('rc-nonzero: error:_model [31m_not_found')
  expect(why({ outcome: 'unverified', reason: 'gate-not-runnable', gate_results: [{ argv: ['npm', 'test'], state: 'not-checked', rc: null, error: 'FileNotFoundError', last_line: '' }] })).toBe('gate-not-runnable: npm test: FileNotFoundError')
  expect(why({ outcome: 'red', reason: 'gate-failed', gate_results: [{ argv: ['make'], state: 'failed', rc: 2, last_line: '' }] })).toBe('gate-failed: make: exit 2')
  expect(why({ outcome: 'refused-render', reason_detail: 'slot TASK is empty' })).toBe('slot TASK is empty')
  expect(why({ outcome: 'unverified', reason: 'no-gates' })).toBe('no-gates')
  expect(why({ outcome: 'cancelled' })).toBe('')
  expect(why({})).toBe('')
})

test('a red run reads as a failed check by its reason code only, never by a word in other text', () => {
  const note = (reason: string) => {
    const m = newMem()
    m.runs[A] = runFrom(A, { runJson: runFile(A, 'luna', { outcome: 'red', reason }) }, T0)
    return buildBoard(m, T0).trouble[0]!.note.replace(/ \S+ ago$/, '')
  }
  for (const code of ['gate-failed', 'gate-timeout', 'gate-refused']) expect(note(code)).toBe('failed check')
  for (const text of ['refused: /work/agents-inc-base-check is not a repository', 'cannot read /work/gate/notes', 'launch-failed', 'rc-nonzero'])
    expect(note(text)).toBe('died')
})

test('a resumed run is running, whatever its older outcome: a row in WORKING with stop', () => {
  for (const outcome of ['green', 'red']) {
    const m = newMem()
    m.runs[A] = runFrom(A, { runJson: runFile(A, 'luna', { outcome, reason: 'timeout', active_turn: 2 }) }, T0)
    const b = buildBoard(m, T0 + 1000)
    expect(b.trouble).toEqual([])
    expect(b.working.map(e => e.actions)).toEqual([['open', 'stop']])
  }
})

test('with an open run region the footer of a lost run fits a pane of 34 columns', async ($, on) => {
  const clock = await start($, on, world())
  await clock.advance(6 * MIN) // lost: open, stop and dismiss
  await pick($, 'luna')
  await key($, 'o')
  const ui = await mount($, 34)
  const keys = String(((await ui.find({ type: 'Client' })) as any)?.props?.props?.keys)
  await ui.unmount()
  expect(keys).toContain('x close')
  expect(keys.length).toBeLessThanOrEqual(34)
})

// --- control characters --------------------------------------------------------------------------------------------

test('a control character in a description or a send reason reaches the pane as a blank', async ($, on) => {
  const w: World = {
    ...world(),
    files: {},
    agents: [{ id: 'a1', type: 'agents-inc:luna', description: 'ab\ncd\re\u007f\u009bf', status: 'running' }],
    sent: { isDelivered: false, reason: 'no\r\nroom\u0000here\u0085' },
  }
  await start($, on, w)
  await pick($, 'luna')
  expect((await texts($)).join('|')).toContain('ab cd e  f')
  await key($, 's')
  await said($, 'not stopped: luna (ab cd e  f): no  room here ')
  expect((await texts($)).filter(t => /[\u0000-\u001f\u007f-\u009f]/.test(t))).toEqual([])
})
