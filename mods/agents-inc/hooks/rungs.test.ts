// Issue #197: the Claude rungs as named agent types. The first tests drive the whole mod against a fake host; what only
// a live session can show is the row in the agent list and the model that answers.
import { expect, mock, test } from 'claude-code/testing'
import { READ_ONLY_TOOLS, registerClaudeRungs, rungOf } from './rungs'

type On = Parameters<Parameters<typeof test>[1]>[1]
type Dollar = Parameters<Parameters<typeof test>[1]>[0]
type Spec = { name: string; model?: string; tools?: readonly string[]; description: string; prompt: string }

// Made-up names and models: the mod must take both from the answer and hold no list of its own.
const RUNGS = [
  { name: 'upper', model: 'opus-x', read_only: false, use: 'For design.' },
  { name: 'reader', model: 'haiku-x', read_only: true, use: 'For scouts.' },
]
const LUNA = { offered: true, reason: 'ready', slug: 'gpt-6-luna' }
const TERRA = { nickname: 'terra', offered: true, reason: 'ready', slug: 'gpt-6.1-terra' }

async function start($: Dollar, on: On, o: { report?: object; refuse?: string; agents?: 'throw' | { id: string; type: string }[] } = {}) {
  const w = { registered: [] as Spec[], logs: [] as string[], processes: [] as string[][], steps: [] as (string | undefined)[] }
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 's1' }))
  on('session.messages', () => ({ value: [] }))
  on('ui.log', (_$, e) => { w.logs.push(e.text); return { value: undefined } })
  on('tool.register', () => ({ value: {} }))
  on('agent.register', (_$, e) => {
    if (e.name === o.refuse) throw new Error('refused by the host')
    w.registered.push(e as Spec)
    return { value: { agent: `agents-inc:${e.name}` } }
  })
  on('agent.offer', () => ({ isOffered: true }))
  on('agent.spawn', (_$, e) => ({ model: 'opus-x', agentId: `id-${e.subagentType}` }))
  on('agent.list', () => {
    if (o.agents === 'throw') throw new Error('list down')
    return { value: o.agents ?? [] }
  })
  on('process.spawn', async function* (_$, e) {
    w.processes.push([...e.argv])
    yield { stream: 'stdout' as const, text: JSON.stringify(e.argv.includes('--all') ? o.report ?? { models: [TERRA], claude_rungs: RUNGS } : LUNA) }
    return { value: { code: 0, signal: null } }
  })
  on('turn.step', async function* (_$, e) {
    w.steps.push(e.model)
    yield { kind: 'text', index: 0, text: 'from the host' }
    return { turnId: e.turnId, index: e.index, answer: 'from the host', toolUses: [], stopReason: 'end_turn', usage: null }
  })
  on('turn.complete', (_$, e) => ({ text: e.answer }))
  mock.clock(on)
  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
  return w
}

async function step($: Dollar, agentId: string) {
  const stream = $.turn.step({ turnId: 't1', index: 0, model: 'opus-x', messageCount: 1, agentId })
  for (;;) {
    const n = await stream.next()
    if (n.done) return n.value
  }
}
const names = (w: { registered: Spec[] }) => w.registered.map(r => r.name)

test('session start registers each rung with the name and the model of the status answer, beside the guests', async ($, on) => {
  const w = await start($, on)
  expect(names(w)).toEqual(['luna', 'terra', 'upper', 'reader'])
  const upper = w.registered[2]!
  expect(upper.model).toBe('opus-x')
  expect(upper).not.toHaveProperty('tools') // takes the parent's tools
  expect(upper).not.toHaveProperty('permissionMode')
  expect(upper.description).toContain('Claude opus-x, the upper rung')
  expect(w.processes.length).toBe(2) // luna's status and the one read of all models: no extra process for the rungs
})

test('a read-only rung gets Read, Glob and Grep and nothing that writes or runs', async ($, on) => {
  const w = await start($, on)
  const reader = w.registered[3]!
  expect(reader.tools).toEqual(['Read', 'Glob', 'Grep'])
  expect(reader.prompt).toContain('You are read-only')
})

test('a rung agent runs on its own Claude model: its step goes to the host and no process starts', async ($, on) => {
  const w = await start($, on, { agents: [{ id: 'id-agents-inc:upper', type: 'agents-inc:upper' }] })
  const before = w.processes.length
  expect(await $.agent.spawn({ prompt: 'x', subagentType: 'agents-inc:upper' })).toMatchObject({ agentId: 'id-agents-inc:upper' })
  const result = await step($, 'id-agents-inc:upper')
  expect(result.answer).toBe('from the host')
  expect(w.steps).toEqual(['opus-x'])
  await $.turn.complete({ turnId: 't1', agentId: 'id-agents-inc:upper', answer: 'done', reason: 'answer', isAborted: false } as never)
  expect(w.processes.length).toBe(before) // no begin, no run, no end
})

test('a rung agent keeps its own model when the agent list fails', async ($, on) => {
  const w = await start($, on, { agents: 'throw' })
  const before = w.processes.length
  await $.agent.spawn({ prompt: 'x', subagentType: 'agents-inc:upper' })
  expect((await step($, 'id-agents-inc:upper')).answer).toBe('from the host')
  expect(w.processes.length).toBe(before)
})

test('the mod does not hide a rung type', async ($, on) => {
  await start($, on)
  expect(await $.agent.offer({ agent: 'agents-inc:upper', description: 'x' })).toMatchObject({ isOffered: true })
})

test('an older agents-inc without claude_rungs: no rung type, one log line, the guests stay', async ($, on) => {
  const w = await start($, on, { report: { models: [TERRA] } })
  expect(names(w)).toEqual(['luna', 'terra'])
  expect(w.logs.filter(l => l.startsWith('agents-inc rungs:'))).toEqual(['agents-inc rungs: not registered: agents-inc status gave no claude_rungs (is agents-inc older than the mod?)'])
})

test('a refused registration is logged; the other rung, the guests and the session go on', async ($, on) => {
  const w = await start($, on, { refuse: 'upper' })
  expect(names(w)).toEqual(['luna', 'terra', 'reader'])
  expect(w.logs.filter(l => l.startsWith('agents-inc rungs: upper not registered: $.agent.register failed: ')).length).toBe(1)
})

test('a rung named like a guest type, the relay or an earlier rung never replaces it', async ($, on) => {
  const row = (name: string) => ({ name, model: 'opus-x', read_only: false, use: '' })
  const w = await start($, on, { report: { models: [TERRA], claude_rungs: [row('terra'), row('luna'), row('codestral'), row('relay'), row('upper'), row('upper')] } })
  expect(names(w)).toEqual(['luna', 'terra', 'upper'])
  expect(w.registered[1]!.model).toBe('gpt-6.1-terra')
  expect(w.logs.filter(l => l.includes('is already an agent type of this mod')).length).toBe(5)
})

test('an unusable row registers nothing, and a row without a clear read_only is read-only', async () => {
  for (const row of [null, 'senior', {}, { name: 'Senior', model: 'opus' }, { name: 'a:b', model: 'opus' }, { name: 'a' }, { name: 'a', model: '' }]) expect(rungOf(row)).toBeNull()
  for (const read_only of [undefined, null, 0, 'false', true]) expect(rungOf({ name: 'a', model: 'm', read_only })?.readOnly).toBe(true)
  expect(rungOf({ name: 'a', model: 'm', read_only: false })?.readOnly).toBe(false)
  const seen: Record<string, unknown>[] = []
  await registerClaudeRungs({ agent: { register: async a => { seen.push(a) } }, ui: { log: () => undefined } }, [{ name: 'a', model: 'm' }], [])
  expect(seen[0]?.tools).toEqual(READ_ONLY_TOOLS)
})
