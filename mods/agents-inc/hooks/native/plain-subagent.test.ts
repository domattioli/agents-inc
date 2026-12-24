// A plain Claude subagent keeps its own model when `$.agent.list()` fails: the spawn hook saw that it is no guest.
import { expect, test } from 'claude-code/testing'
import { fakeAdapter, harness } from './loop-harness'
import { registerAgent } from './loop'

const down = async (): Promise<never> => { throw new Error('list down') }

async function started() {
  const a = fakeAdapter()
  const h = harness(a)
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  const verbs = h.verbs.length // the status call of the registration
  const listFails = () => { h.$.agent.list = down }
  const started = () => h.verbs.length - verbs + h.runs.length // processes since the registration
  return { h, listFails, started }
}

test('one failed agent list: the step of a general-purpose agent goes to its own model and starts no process', async () => {
  const { h, listFails, started: processes } = await started()
  await h.spawn('gp1', 'fake', undefined, 'general-purpose')
  listFails()
  const { result } = await h.step('gp1')
  expect(result.answer).toBe('placeholder') // what `next` answers in this harness
  expect(h.placeholderCalls()).toBe(1)
  expect(processes()).toBe(0)
})

test('a failed agent list still fails closed for an id the spawn hook never saw', async () => {
  const { h, listFails } = await started()
  await h.spawn('gp1', 'fake', undefined, 'general-purpose')
  listFails()
  const { result } = await h.step('stranger')
  expect(String(result.answer)).toContain('cannot identify agent stranger')
  expect(h.placeholderCalls()).toBe(0)
})

test('a failed agent list never sends a guest step to the placeholder model', async () => {
  const { h, listFails } = await started()
  await h.spawn('g1')
  listFails()
  await h.step('g1')
  expect(h.placeholderCalls()).toBe(0)
  expect(h.runs.length).toBeGreaterThan(0)
})

test('a spawn that threw or was denied leaves no id behind, so its step fails closed', async () => {
  const { h, listFails } = await started()
  const spawn = h.hooks['agent.spawn'] as (...a: unknown[]) => Promise<unknown>
  const e = { subagentType: 'general-purpose', prompt: 'x' }
  let threw = false
  try { await spawn(h.$, e, async () => { throw new Error('spawn failed') }) } catch { threw = true }
  expect(threw).toBe(true)
  expect(await spawn(h.$, e, async () => ({ deny: 'no' }))).toEqual({ deny: 'no' })
  listFails()
  const { result } = await h.step('gp1')
  expect(String(result.answer)).toContain('cannot identify agent gp1')
  expect(h.placeholderCalls()).toBe(0)
})

test('an ended agent is forgotten at the next step that gets a list; a waiting one is kept', async () => {
  const { h, listFails } = await started()
  for (const id of ['done', 'waits', 'runs']) await h.spawn(id, 'fake', undefined, 'general-purpose')
  h.$.agent.list = async () => [
    { id: 'done', type: 'general-purpose', status: 'completed' },
    { id: 'waits', type: 'general-purpose', status: 'waiting' },
    { id: 'runs', type: 'general-purpose', status: 'running' },
  ]
  await h.step('runs')
  listFails()
  expect(String((await h.step('done')).result.answer)).toContain('cannot identify agent done')
  expect((await h.step('waits')).result.answer).toBe('placeholder')
})
