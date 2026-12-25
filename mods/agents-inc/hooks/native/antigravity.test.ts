// D118: the Antigravity guest types: Codex-equivalent tools, no private host notes, host-run calls. No agy, no network.
import { expect, test } from 'claude-code/testing'
import { agyEffort, ANTIGRAVITY_ADAPTERS } from './antigravity'
import { harness } from './loop-harness'
import { registerAgent } from './loop'
import { ADAPTERS } from './registry'

const neon = ANTIGRAVITY_ADAPTERS[1]!
const TOOLS = [{ name: 'Read', description: 'Reads a file.' }, { name: 'ToolSearch', description: 'Loads tools.' },
  { name: 'WebFetch', description: 'Fetches a page.' }, { name: 'mcp__x__send', description: 'Sends.', mcp: true }]
const CALL = JSON.stringify({ say: '', tools: [{ name: 'Read', input: { file_path: '/w/a.txt' } }] })

test('three stateless cli-login adapters are registered and take the full catalog', () => {
  expect(ANTIGRAVITY_ADAPTERS.map(a => a.nickname)).toEqual(['carbon', 'neon', 'hydrogen'])
  for (const a of ANTIGRAVITY_ADAPTERS) {
    expect([a.provider, a.kind, a.auth, a.fullCatalog]).toEqual(['antigravity', 'stateless', 'cli-login', true])
    expect(ADAPTERS).toContain(a)
  }
})

test('effort is medium by default, follows the host and caps at the model\'s highest level', () => {
  expect(agyEffort('neon')).toBe('medium')
  expect(agyEffort('neon', 'low')).toBe('low')
  expect(agyEffort('hydrogen', 'max')).toBe('xhigh')
  expect(agyEffort('carbon', 'xhigh')).toBe('high')
  expect(neon.argv({} as never, { thread: '/t', cwd: '/w', timeoutS: null, session: 's1', agent: 'a1' }))
    .toEqual(['agents-inc', 'native', 'step', '--model', 'neon', '--effort', 'medium', '--cwd', '/w', '--session', 's1', '--agent', 'a1'])
})

test('a step offers every tool but ToolSearch and the reply\'s call is run by the host', async () => {
  // The harness answers every `agents-inc` argv as a status verb, so the step is spawned under another name.
  const fake = { ...neon, argv: () => ['step'], cli: ['agents-inc', 'neon'] }
  const h = harness(fake, { replies: [{ out: CALL }], toolList: TOOLS })
  await registerAgent(h.$ as never, fake, { cwd: '/w' })
  await h.spawn('a1')
  const { result } = await h.step('a1')
  const sent = h.runs[0]?.input ?? ''
  for (const name of ['Read', 'WebFetch', 'mcp__x__send']) expect(sent).toContain(name)
  expect(sent).not.toContain('Loads tools.')
  expect(result.stopReason).toBe('tool_use')
  expect(result.toolUses).toMatchObject([{ name: 'Read' }])
})

test('a discarded reply that used agy\'s own tool is a failure that runs nothing', () => {
  const out = neon.classify(77, 'agents-inc native step: WB_NATIVE_OWN_TOOL', 'why', 60)
  expect(out?.failed).toBe(true)
  expect(out?.fail).toContain('WB_NATIVE_OWN_TOOL')
  expect(out?.retry).toBe(false)
})

test('no failed or unparsable run is sent again', async () => {
  for (const reply of [{ out: 'not json' }, { out: 'I cannot run tools here.' }, { out: '', code: 3, err: 'agents-inc native step: exit 3' }]) {
    const fake = { ...neon, argv: () => ['step'], cli: ['agents-inc', 'neon'] }
    const h = harness(fake, { replies: [reply, { out: CALL }], toolList: TOOLS })
    await registerAgent(h.$ as never, fake, { cwd: '/w' })
    await h.spawn('a1')
    const { result } = await h.step('a1')
    expect(h.runs.length).toBe(1)
    expect(result.toolUses).toEqual([])
  }
})

test('needs-authorization names the antigravity allow command and no write directories', () => {
  const err = `agents-inc native step: WB_NATIVE_NEEDS_AUTHORIZATION: ${JSON.stringify({ workspace: '/w' })}`
  const out = neon.classify(3, err, 'why', 60)
  expect(out?.fail).toContain('agents-inc native allow antigravity --workspace /w')
  expect(out?.fail).not.toContain('write-dir')
  const spaced = neon.classify(3, `agents-inc native step: WB_NATIVE_NEEDS_AUTHORIZATION: ${JSON.stringify({ workspace: '/w d' })}`, 'why', 60)
  expect(spaced?.fail).toContain("--workspace '/w d'")
})
