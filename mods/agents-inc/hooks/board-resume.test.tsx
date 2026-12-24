// `/resume` puts another session in this process: `session.end` with reason `resume`, a new `$.session.id()`, and no
// `session.start` (the host fires that once per process and load). The Board has to go on, as after `/clear`.
import { expect, mock, test } from 'claude-code/testing'
import { TEAM_PREFIX } from './board-teams'

const T0 = Date.UTC(2026, 10, 23, 12, 0, 0)

async function start($: any, on: any, id: () => string, agents: object[] = []) {
  const store: Record<string, unknown> = {}
  const w = { store, sets: [] as string[], opens: [] as string[] }
  on('agent.register', (_$: any, e: any) => ({ value: { agent: `agents-inc:${e.name}` } }))
  on('tool.register', () => ({ value: {} }))
  on('session.start', (_$: any, e: any) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: id() }))
  on('session.end', (_$: any, e: any) => ({ sessionId: e.sessionId }))
  on('ui.log', () => ({ value: undefined }))
  on('command.register', () => ({ value: { command: 'board' } }))
  on('agent.list', () => ({ value: agents }))
  on('fs.list', () => { throw new Error('ENOENT') })
  on('ui.invalidate', () => ({ value: undefined }))
  on('ui.open', (_$: any, e: any) => (w.opens.push(String(e.id)), { value: { isPlaced: true } }))
  on('process.spawn', async function* () {
    yield { stream: 'stdout' as const, text: JSON.stringify({ offered: false, models: [] }) }
    return { value: { code: 0, signal: null } }
  })
  on('store.get', (_$: any, e: any) => ({ value: store[e.key] }))
  on('store.set', (_$: any, e: any) => ((store[e.key] = e.value), w.sets.push(e.key.slice(TEAM_PREFIX.length)), { value: undefined }))
  on('store.delete', (_$: any, e: any) => (delete store[e.key], { value: undefined }))
  on('store.keys', () => ({ value: Object.keys(store) }))
  const clock = mock.clock(on, { now: T0 })
  await $.session.start({ cwd: '/work/ainc2', surface: 'desktop', isInteractive: true })
  await clock.advance(2100)
  w.sets.length = 0
  return { ...w, clock }
}
const end = ($: any, sessionId: string, reason: string) => $.session.end({ reason, sessionId, resume: { id: 'x' } })

test('after /resume the Board polls on under the resumed session, and the old key is gone', async ($: any, on: any) => {
  let id = 'first'
  const w = await start($, on, () => id)
  expect(Object.keys(w.store)).toEqual([`${TEAM_PREFIX}first`])
  await end($, 'first', 'resume')
  id = 'second'
  await w.clock.advance(4100)
  expect([...new Set(w.sets)]).toEqual(['second'])
  expect(Object.keys(w.store)).toEqual([`${TEAM_PREFIX}second`])
})

test('two quick resumes that end in the first session: the Board still polls', async ($: any, on: any) => {
  let id = 'first'
  const w = await start($, on, () => id)
  await end($, 'first', 'resume')
  id = 'second'
  await end($, 'second', 'resume') // before the next poll read the second id
  id = 'first'
  await w.clock.advance(4100)
  expect([...new Set(w.sets)]).toEqual(['first'])
})

test('an exit still stops the poll', async ($: any, on: any) => {
  const w = await start($, on, () => 'first')
  await end($, 'first', 'prompt_input_exit')
  await w.clock.advance(6000)
  expect(w.sets).toEqual([])
  expect(Object.keys(w.store)).toEqual([])
})

test('/resume does not open the Board again; /clear does', async ($: any, on: any) => {
  let id = 'first'
  const w = await start($, on, () => id, [{ id: 'a1', type: 'general-purpose', status: 'running', description: 'read the log' }])
  expect(w.opens).toHaveLength(1)
  await end($, 'first', 'resume') // the operator may have closed the pane by now
  id = 'second'
  await w.clock.advance(4100)
  expect(w.opens).toHaveLength(1)
  await end($, 'second', 'clear')
  id = 'third'
  await w.clock.advance(4100)
  expect(w.opens).toHaveLength(2)
})
