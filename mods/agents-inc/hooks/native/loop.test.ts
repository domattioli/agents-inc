// Spec 038 T015 / T021a: the shared step loop against a fake adapter, with no engine and no Codex.
// The hooks are captured from registerLoop through a stand-in `on` and driven with a stand-in `$`.
import { expect, test } from 'claude-code/testing'
import type { Adapter } from './adapter'
import { admitsGap, dropMemorySection, dropNoiseReminders, buildPrompt, catalog, fullTools, render, guestTools, instructionFiles, taskText, trimReminders, noVerdict, AUTO_NOTE, declaresBash, salvage, SALVAGE_CAP, outsideWrites, ranTool, repeatedReads, registerAgent, registerLoop, registerLoops, replyShape, skipsTools, STEP_TIMEOUT_S, stopsEarly, ungroundedValues } from './loop'

import { fakeAdapter, harness } from './loop-harness'
import type { Run } from './loop-harness'

const BASH = JSON.stringify({ say: '', tools: [{ name: 'Bash', input: { command: 'wc -l a.txt' } }] })
const message = (r: Record<string, unknown>) => String(((r.toolUses as { input: { message?: string } }[])[0]?.input)?.message ?? r.answer)

const NO_VERDICT = 'The server-side auto mode classifier gave no verdict'
const resultTurn = (content: unknown, is_error: unknown = true) => ({
  role: 'user' as const, content: [{ type: 'tool_result', tool_use_id: 'call', is_error, content }],
})
const noVerdictTurn = () => resultTurn(NO_VERDICT)
const userText = { role: 'user' as const, content: [{ type: 'text', text: 'Continue.' }] }

test('no-verdict counts only matching error results at the start of text', () => {
  const triples = (turn: ReturnType<typeof resultTurn>) => [turn, turn, turn]
  expect(noVerdict(triples(resultTurn(NO_VERDICT, false)))).toBeNull()
  expect(noVerdict(triples(resultTurn(`Exit code 1\n${NO_VERDICT}`)))).toBeNull()
  expect(noVerdict(triples(resultTurn('Permission denied')))).toBeNull()
  expect(noVerdict(triples(resultTurn(NO_VERDICT, 'true')))).toBeNull()
  expect(noVerdict(triples(resultTurn(` \n${NO_VERDICT.toLowerCase()}`)))).toContain('not an outage')
  expect(noVerdict(triples(resultTurn([{ type: 'text', text: NO_VERDICT }])))).toContain('not an outage')
  expect(noVerdict(triples(resultTurn([{ type: 'text', text: 'Exit code 1' }, { type: 'text', text: NO_VERDICT }])))).toBeNull()
})

test('salvage keeps refused Write and Edit calls and caps the block', () => {
  const call = (id: string, name: string, input: Record<string, unknown>) => ({ role: 'assistant' as const, content: [{ type: 'tool_use', id, name, input }] })
  const refuse = (id: string) => ({ role: 'user' as const, content: [{ type: 'tool_result', tool_use_id: id, is_error: true, content: NO_VERDICT }] })
  const ok = { role: 'user' as const, content: [{ type: 'tool_result', tool_use_id: 'w0', is_error: false, content: 'done' }] }
  const msgs = [call('w0', 'Write', { file_path: '/a', content: 'landed' }), ok, call('w1', 'Write', { file_path: '/b.md', content: 'DRAFT' }), refuse('w1'), call('e1', 'Edit', { file_path: '/c', new_string: 'NEW' }), refuse('e1'), call('r1', 'Read', { file_path: '/d' }), refuse('r1')]
  const text = salvage(msgs as never)
  expect(text).toContain('SALVAGE')
  expect(text).toContain('--- /b.md\nDRAFT')
  expect(text).toContain('--- /c\nNEW')
  expect(text).not.toContain('landed')
  expect(text).not.toContain('/d')
  expect(salvage([call('r1', 'Read', {}), refuse('r1')] as never)).toBe('')
  const big = salvage([call('w1', 'Write', { file_path: '/big', content: 'x'.repeat(SALVAGE_CAP * 2) }), refuse('w1')] as never)
  expect(new TextEncoder().encode(big).length).toBeLessThan(SALVAGE_CAP + 200)
  expect(big).toContain('truncated at 20 KB cap')
})

test('salvage counts the cap in UTF-8 bytes and never cuts a character in half', () => {
  const bytes = (s: string) => new TextEncoder().encode(s).length
  const refused = (id: string, file_path: string, content: string) => [
    { role: 'assistant' as const, content: [{ type: 'tool_use', id, name: 'Write', input: { file_path, content } }] },
    { role: 'user' as const, content: [{ type: 'tool_result', tool_use_id: id, is_error: true, content: NO_VERDICT }] },
  ]
  // `--- /m` and its newline take 7 bytes, so the body gets the rest. One to four leading ASCII bytes move the cut to
  // every offset inside a 4-byte emoji and a 3-byte dash.
  const room = SALVAGE_CAP - bytes('--- /m\n')
  for (const char of ['\u{1F600}', '\u2014']) {
    for (let lead = 1; lead <= 4; lead++) {
      const content = 'x'.repeat(lead) + char.repeat(SALVAGE_CAP)
      const body = salvage(refused('w1', '/m', content) as never).split('--- /m\n')[1].split('\n[truncated at 20 KB cap]')[0]
      expect(content.startsWith(body)).toBe(true) // no U+FFFD and no half of a surrogate pair at the cut
      expect(bytes(body)).toBeLessThanOrEqual(room)
      expect(bytes(body) + bytes(char)).toBeGreaterThan(room) // and not cut earlier than the cap asks
    }
  }
  // A file is measured in bytes, not in characters: 8000 dashes are 24000 bytes, over the cap.
  expect(salvage(refused('w1', '/m', '\u2014'.repeat(8000)) as never)).toContain('truncated at 20 KB cap')
  // The bytes of one file count against the next one.
  const two = salvage([...refused('w1', '/m', '\u2014'.repeat(6000)), ...refused('w2', '/n', '\u2014'.repeat(6000))] as never)
  expect(two).toContain(`--- /m\n${'\u2014'.repeat(6000)}\n`)
  expect(two).toContain('truncated at 20 KB cap')
  expect(bytes(two)).toBeLessThan(SALVAGE_CAP + 200)
})

test('a refused Write hands back the stop reason and the lost draft', async () => {
  const a = fakeAdapter()
  const draft = { role: 'assistant' as const, content: [{ type: 'tool_use', id: 'call', name: 'Write', input: { file_path: '/w/a.md', content: 'DRAFT' } }] }
  const h = harness(a, { replies: [{ out: BASH }], messages: [draft, noVerdictTurn()] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('lost')
  const { result } = await h.step('lost')
  expect(h.runs.length).toBe(0)
  expect(message(result)).toContain("agent's Write call")
  expect(message(result)).toContain('--- /w/a.md\nDRAFT')
})

test('no-verdict stops at the first refusal in the latest tool-result turn and resets on plain user text', () => {
  const bad = noVerdictTurn()
  const good = resultTurn('ok', false)
  expect(noVerdict([bad])).toContain('not an outage')
  expect(noVerdict([bad, userText])).toBeNull()
  expect(noVerdict([bad, good])).toBeNull()
  expect(noVerdict([good, bad])).toContain('not an outage')
  expect(noVerdict([bad, { role: 'assistant' as const, content: [{ type: 'text', text: 'stopped' }] }, userText])).toBeNull()
})

test('no-verdict text names the tool, has no retry-later advice and maps the Codex rungs', () => {
  const text = noVerdict([{ role: 'assistant' as const, content: [{ type: 'tool_use', id: 'call', name: 'Write', input: {} }] }, noVerdictTurn()]) ?? ''
  expect(text).toContain("agent's Write call")
  expect(text).toContain(NO_VERDICT)
  expect(text).toContain('terra, carbon, neon and hydrogen to sonnet, sol and astra to opus, luna to haiku')
  expect(text.toLowerCase()).not.toContain('retry later')
})

test('step hands back at the first no-verdict result', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: BASH }], messages: [noVerdictTurn()] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('verdict')
  const first = await h.step('verdict')
  expect(h.runs.length).toBe(0)
  expect(first.result.toolUses).toMatchObject([{ name: 'SubagentHandback' }])
  expect(message(first.result)).toContain('not an outage')
})

test('agent.spawn adds the auto-mode note only for a guest type in auto mode', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  expect(await h.spawn('s1', a.nickname, 'auto')).toBe(`Count the lines.${AUTO_NOTE}`)
  expect(await h.spawn('s2', a.nickname, 'default')).toBe('Count the lines.')
  expect(await h.spawn('s3', a.nickname)).toBe('Count the lines.')
  expect(await h.spawn('s4', a.nickname, 'auto', 'general-purpose')).toBe('Count the lines.')
})

test('a brief declares it needs Bash only with a NEEDS_BASH: yes line', () => {
  expect(declaresBash('Count the lines.')).toBe(false)
  expect(declaresBash('Count the lines.\nNEEDS_BASH: yes\nThen stop.')).toBe(true)
  expect(declaresBash('NEEDS_BASH: no')).toBe(false)
  expect(declaresBash('We discuss NEEDS_BASH: yes inline')).toBe(false)
})

test('the auto-mode note names the Bash refusal, the working directories and no scratchpad', () => {
  expect(AUTO_NOTE).toContain('refuses your Bash calls')
  expect(AUTO_NOTE).toContain('Write and Edit work inside')
  expect(AUTO_NOTE).toContain('allow rule does not change that')
  expect(AUTO_NOTE.toLowerCase()).not.toContain('scratchpad')
})

test('the prompt carries the adapter fragments and the run uses the adapter argv', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: BASH }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('a1')
  const { result } = await h.step('a1')
  expect(h.registered).toMatchObject([{ name: 'fake', description: 'fake agent (fake-1)', model: 'fake-1' }])
  expect(h.runs[0].argv).toEqual(['fake-run', '--thread', '/w/.scratch/agents-inc-fake/s1/a1.thread', '--timeout', String(STEP_TIMEOUT_S)])
  expect(h.runs[0].input).toContain('TOOL-HOME. Example')
  expect(h.runs[0].input).toContain('You are fake (fake-1).\nOWN-TOOLS. Your reply')
  expect(result.toolUses).toEqual([{ name: 'Bash', input: { command: 'wc -l a.txt' } }])
})

test('#264: the host effort reaches the adapter: turn.step first, else the agent list, else none', async () => {
  const a = fakeAdapter({ argv: (_m, o) => ['fake-run', '--effort', o.effort ?? 'none'] })
  const viaStep = harness(a, { replies: [{ out: BASH }], agents: [{ id: 'e1', type: 'agents-inc:fake', effort: 'low' }] })
  await registerAgent(viaStep.$ as never, a, { cwd: '/w' })
  await viaStep.spawn('e1')
  await viaStep.step('e1', undefined, 'high')
  expect(viaStep.runs[0].argv).toEqual(['fake-run', '--effort', 'high'])
  const viaList = harness(a, { replies: [{ out: BASH }], agents: [{ id: 'e2', type: 'agents-inc:fake', effort: 'xhigh' }] })
  await registerAgent(viaList.$ as never, a, { cwd: '/w' })
  await viaList.spawn('e2')
  await viaList.step('e2', undefined, 7)
  expect(viaList.runs[0].argv).toEqual(['fake-run', '--effort', 'xhigh'])
  const none = harness(a, { replies: [{ out: BASH }] })
  await registerAgent(none.$ as never, a, { cwd: '/w' })
  await none.spawn('e3')
  await none.step('e3')
  expect(none.runs[0].argv).toEqual(['fake-run', '--effort', 'none'])
})

test('an unparsable reply gets one correction, and a second one ends the step', async () => {
  const a = fakeAdapter()
  const ok = harness(a, { replies: [{ out: 'prose' }, { out: BASH }] })
  await registerAgent(ok.$ as never, a, { cwd: '/w' })
  await ok.spawn('c1')
  const fixed = await ok.step('c1')
  expect(ok.runs.length).toBe(2)
  expect(ok.runs[1].input).toContain('Your previous reply was rejected: no JSON object in the reply')
  expect(fixed.result.toolUses).toEqual([{ name: 'Bash', input: { command: 'wc -l a.txt' } }])

  const b = fakeAdapter()
  const bad = harness(b, { replies: [{ out: 'prose' }, { out: 'still prose' }, { out: BASH }] })
  await registerAgent(bad.$ as never, b, { cwd: '/w' })
  await bad.spawn('c2')
  const { result } = await bad.step('c2')
  expect(bad.runs.length).toBe(2)
  expect(message(result)).toBe('fake failed: unparsable reply')
})

test('replyShape reports structure without reply content', () => {
  expect(replyShape('prose')).toContain('starts=other text')
  expect(replyShape('{"say":"hello","tools":[]}')).toContain('keys=say,tools')
  expect(replyShape('')).toContain('empty=true')
  const sentence = 'private orchard zebra whispers quietly beneath distant mountains'
  const result = replyShape(sentence)
  for (const word of sentence.split(' ')) expect(result).not.toContain(word)
})

test('stateless unparsable reply reports its shape', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: 'prose' }, { out: 'still prose' }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('shape')
  const { result } = await h.step('shape')
  expect(message(result)).toContain('unparsable reply (no JSON object in the reply; shape: ')
})

test('a reply that skips the tool the task names gets the adapter push once', async () => {
  const a = fakeAdapter()
  const guess = JSON.stringify({ say: 'A=0', tools: [] })
  const h = harness(a, { replies: [{ out: guess }, { out: guess }, { out: BASH }], task: 'Run wc -l a.txt with Bash; report A=<n>.' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('p1')
  const { result } = await h.step('p1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toBe('PUSH-REFUSAL\n')
  expect(message(result)).toBe('A=0')
})

test('an agent that cannot be identified fails closed: no run, no placeholder model', async () => {
  const a = fakeAdapter()
  const h = harness(a, { agents: 'throw' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  const { chunks, result } = await h.step('unknown-1')
  expect(h.runs.length).toBe(0)
  expect(h.placeholderCalls()).toBe(0)
  expect(String(chunks[0].text)).toContain('agents-inc fake: cannot identify agent unknown-1; step not sent to the placeholder model')
  expect(result.answer).not.toBe('placeholder')
})

test('an aborted step returns no answer and the next step starts the thread over', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ hang: true }, { out: BASH }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('ab1')
  const ctl = new AbortController()
  const pending = h.step('ab1', ctl.signal)
  for (let i = 0; i < 20; i++) await Promise.resolve()
  ctl.abort()
  const { result } = await pending
  expect(result).toMatchObject({ answer: '', toolUses: [], stopReason: null })
  expect(h.runs.length).toBe(1)
  expect(h.placeholderCalls()).toBe(0)
  await h.step('ab1')
  expect(h.runs[1].input).toContain('System prompt:') // not resumed: the aborted step did not mark the thread used
})

test('a run that never answers times out, retries once fresh, then names the adapter timeout', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ hang: true }, { hang: true }], timeout: true })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  const { result } = await h.step('t1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].argv[2]).toMatch(/t1-2\.thread$/)
  expect(message(result)).toBe(`fake failed: timeout after ${STEP_TIMEOUT_S} s (after one retry on a fresh thread)`)
  expect(h.placeholderCalls()).toBe(0)
})

test('failed runs never reach the placeholder model; an unclassified exit reads run exited', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ code: 1 }, { code: 1 }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('f1')
  const { result } = await h.step('f1')
  expect(h.runs.length).toBe(2)
  expect(h.placeholderCalls()).toBe(0)
  expect(message(result)).toContain('fake failed: run exited 1:')
})

test('an unknown auth value fails closed: no status call, no registration, no run', async () => {
  const a = fakeAdapter({ auth: 'api-key' as never })
  const h = harness(a, { replies: [{ out: BASH }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  expect(h.verbs.length).toBe(0)
  expect(h.registered).toEqual([])
  expect(h.logs.some(l => l.includes('not registered: unknown auth "api-key"'))).toBe(true)
  await h.step('x1')
  expect(h.runs.length).toBe(0)
})

test('key-store is a known auth value', async () => {
  const a = fakeAdapter({ auth: 'key-store' })
  const h = harness(a)
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  expect(h.registered.length).toBe(1)
})

test('a hand-back before a tool the task names ran is pushed; Skill calls do not count as that tool', () => {
  const hb = { say: '', tools: [{ name: 'SubagentHandback', input: { message: 'A=100 B=75 L=line 50' } }] }
  const task = 'Run wc -l a.txt with Bash, then Read b.txt'
  const names = ['Bash', 'Read', 'Skill', 'SubagentHandback']
  const skill = [
    { role: 'assistant', content: [{ type: 'tool_use', id: 't1', name: 'Skill', input: { skill: 'caveman' } }] },
    { role: 'user', content: [{ type: 'tool_result', tool_use_id: 't1', content: 'ok' }] },
  ]
  const bash = [
    { role: 'assistant', content: [{ type: 'tool_use', id: 't2', name: 'Bash', input: { command: 'wc -l a.txt' } }] },
    { role: 'user', content: [{ type: 'tool_result', tool_use_id: 't2', content: '173 a.txt' }] },
  ]
  expect(ranTool([], task, names)).toBe(false)
  expect(ranTool(skill, task, names)).toBe(false)
  expect(ranTool(bash, task, names)).toBe(true)
  expect(ranTool(skill, 'Write one Latin sentence.', names)).toBe(true) // no tool named: any result counts
  expect(skipsTools(hb, ranTool(skill, task, names), task, names)).toBe(true)
  expect(skipsTools(hb, ranTool(bash, task, names), task, names)).toBe(false)
  expect(skipsTools(hb, false, 'Summarise the plan.', names)).toBe(false) // no tool named: the answer stands
})

test('a stateless adapter resends the whole conversation with its previous reply on a push', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const guess = JSON.stringify({ say: 'A=0', tools: [] })
  const h = harness(a, { replies: [{ out: guess }, { out: BASH }, { out: BASH }], task: 'Run wc -l a.txt with Bash; report A=<n>.' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toContain('System prompt:')
  expect(h.runs[1].input).toContain(`Your previous reply:\n${guess}\nPUSH-REFUSAL`)
  await h.step('s1')
  expect(h.runs[2].input).toContain('System prompt:') // a later step is never a delta
  expect(h.runs[2].input).not.toContain('DELTA-RULE')
})

test('one set of hooks serves several adapters: each agent runs on its own adapter, other types pass through', async () => {
  const a = fakeAdapter()
  const b = fakeAdapter({ nickname: 'other', argv: () => ['other-run'] })
  const h = harness(a, { replies: [{ out: BASH }, { out: BASH }, { out: BASH }], also: [b], agents: [{ id: 'b2', type: 'agents-inc:other' }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await registerAgent(h.$ as never, b, { cwd: '/w' })
  await h.spawn('a1')
  await h.spawn('b1', 'other')
  await h.step('a1')
  await h.step('b1')
  await h.step('b2') // known only from the agent list
  expect(h.runs.map(r => r.argv[0])).toEqual(['fake-run', 'other-run', 'other-run'])
  await h.step('claude-1')
  expect(h.placeholderCalls()).toBe(1)
  const offer = h.hooks['agent.offer'] as (...x: unknown[]) => unknown
  expect(offer(h.$, { agent: 'general-purpose' }, () => 'next')).toBe('next')
  expect(offer(h.$, { agent: 'agents-inc:other' }, () => 'next')).toBe('next')
})

const WRITE = (path: string, tool = 'Write') => JSON.stringify({ say: '', tools: [{ name: tool, input: tool === 'NotebookEdit' ? { notebook_path: path } : { file_path: path, content: 'x' } }] })
const nameOf = (r: Record<string, unknown>) => (r.toolUses as { name: string }[])[0].name

test('a key-store agent: a write inside the recorded directories passes to the host', async () => {
  const a = fakeAdapter({ auth: 'key-store' })
  const h = harness(a, { replies: [{ out: WRITE('/w/.scratch/out.txt') }], writeDirs: ['/w/.scratch'] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('w1')
  const { result } = await h.step('w1')
  expect(h.runs.length).toBe(1)
  expect(result.toolUses).toEqual([{ name: 'Write', input: { file_path: '/w/.scratch/out.txt', content: 'x' } }])
})

test('a key-store agent: a write outside is refused, the model reads the refusal, a second violation is dropped', async () => {
  const a = fakeAdapter({ auth: 'key-store' })
  const h = harness(a, { replies: [{ out: WRITE('/elsewhere/passwd') }, { out: WRITE('.scratch/../src/x.py', 'Edit') }], writeDirs: ['/w/.scratch'] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('w2')
  const { result } = await h.step('w2')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toContain('Tool refused: Write /elsewhere/passwd is outside the directories this agent may write in (/w/.scratch)')
  expect(nameOf(result)).toBe('SubagentHandback')
  expect(message(result)).toContain('Tool refused: Edit .scratch/../src/x.py')
})

test('a key-store agent: the begin directories replace the status directories (authorization after session start)', async () => {
  const a = fakeAdapter({ auth: 'key-store' })
  const h = harness(a, { replies: [{ out: WRITE('/w/src/a.py') }], writeDirs: [], beginDirs: ['/w/src'] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('w3')
  const { result } = await h.step('w3')
  expect(h.runs.length).toBe(1)
  expect(nameOf(result)).toBe('Write')
})

test('a cli-login agent (luna) is not path-checked', async () => {
  const a = fakeAdapter({ auth: 'cli-login' })
  const h = harness(a, { replies: [{ out: WRITE('/elsewhere/passwd') }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('w4')
  const { result } = await h.step('w4')
  expect(h.runs.length).toBe(1)
  expect(nameOf(result)).toBe('Write')
})

test('outsideWrites resolves relative paths against the cwd and treats a missing path as outside', () => {
  const r = (t: unknown) => ({ say: '', tools: [t as never] })
  expect(outsideWrites(r({ name: 'Write', input: { file_path: 'a.txt' } }), '/w/.scratch', ['/w/.scratch'])).toEqual([])
  expect(outsideWrites(r({ name: 'Write', input: { file_path: '/w/.scratch2/a' } }), '/w', ['/w/.scratch']).length).toBe(1)
  expect(outsideWrites(r({ name: 'Write', input: {} }), '/w', ['/w']).length).toBe(1)
  expect(outsideWrites(r({ name: 'Bash', input: { command: 'rm -rf x' } }), '/w', [])).toEqual([])
})

test('a chat-only model (status tools false) is registered as chat only, gets no tool catalog and is never pushed to use tools', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const guess = JSON.stringify({ say: 'A=0', tools: [] })
  const h = harness(a, { replies: [{ out: guess }, { out: BASH }], tools: false, task: 'Run wc -l a.txt with Bash; report A=<n>.' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  expect(h.registered).toMatchObject([{ description: expect.stringContaining('Chat only, no tools') }])
  await h.spawn('c1')
  const { result } = await h.step('c1')
  expect(h.runs.length).toBe(1) // no refusal push
  expect(h.runs[0].input).toContain('You have no tools')
  expect(h.runs[0].input).not.toContain('- Bash:')
  expect(h.runs[0].input).toContain('- SubagentHandback:') // the hand-back tool still ends the turn
  expect(message(result)).toBe('A=0')
})

test('a chat-only model that names a tool is corrected, since the catalog is empty', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: BASH }, { out: JSON.stringify({ say: 'done', tools: [] }) }], tools: false })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('c2')
  const { result } = await h.step('c2')
  expect(h.runs[1].input).toContain('unknown tool "Bash"')
  expect(message(result)).toBe('done')
})

test('a model with tools true or no tools field keeps the normal prompt and description', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: BASH }], tools: true })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  expect(String((h.registered[0] as { description: string }).description)).not.toContain('Chat only')
  await h.spawn('c3')
  await h.step('c3')
  expect(h.runs[0].input).toContain('- Bash:')
})

const FIVE = 'Run five wc -l commands, each its own Bash call. Report A=<n> B=<n> C=<n> D=<n> E=<n>.'
const ran = (...counts: [string, string][]) => counts.flatMap(([cmd, out], i) => [
  { role: 'assistant', content: [{ type: 'tool_use', id: `t${i}`, name: 'Bash', input: { command: cmd } }] },
  { role: 'user', content: [{ type: 'tool_result', tool_use_id: `t${i}`, content: out }] },
])
const FOUR = ran(['wc -l a.txt', '173 a.txt'], ['wc -l b.txt', '95 b.txt'], ['wc -l c.txt', '41 c.txt'], ['wc -l d.txt', '7 d.txt'])
const TWO = FOUR.slice(0, 4)
const hb = (m: string) => ({ say: '', tools: [{ name: 'SubagentHandback', input: { message: m } }] })
const asMsgs = (m: unknown[]) => m as never

test('ungroundedValues: a grounded report is clean; run 7 and run 10 reports name their invented values', () => {
  const task = [{ role: 'user', content: [{ type: 'text', text: FIVE }] }]
  expect(ungroundedValues(hb('A=173 B=95 C=41 D=7'), asMsgs(FOUR), FIVE)).toEqual([])
  expect(ungroundedValues(hb('A=173 B=95 C=41 D=7 E=2'), asMsgs(FOUR), FIVE)).toEqual(['E=2'])
  expect(ungroundedValues(hb('A=173 B=95 C=208 D=64 E=127'), asMsgs(TWO), FIVE)).toEqual(['C=208', 'D=64', 'E=127'])
  expect(ungroundedValues(hb('A: 999'), asMsgs(TWO), FIVE)).toEqual(['A=999'])
  expect(ungroundedValues(hb('A=173 B=95 C=208'), asMsgs(task), FIVE)).toEqual([]) // no tool result yet: skipsTools' business
  expect(ungroundedValues(hb('A=173 B=95 E=12'), asMsgs(TWO), `${FIVE} The expected E=12.`)).toEqual([]) // number in the task text
  expect(ungroundedValues({ say: 'x=5', tools: [{ name: 'Bash', input: {} }] }, asMsgs(TWO), FIVE)).toEqual([]) // not a hand-back
})

test('an ungrounded hand-back is pushed once, naming the pairs; a second ungrounded reply stands', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const bad = JSON.stringify({ say: '', tools: [{ name: 'SubagentHandback', input: { message: 'A=173 B=95 C=208' } }] })
  const h = harness(a, { replies: [{ out: bad }, { out: bad }], task: FIVE, messages: TWO })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('g1')
  const { result } = await h.step('g1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toContain('Your report gives C=208, but no tool result in this conversation contains that value')
  expect(message(result)).toBe('A=173 B=95 C=208')
  const good = harness(a, { replies: [{ out: bad }, { out: BASH }], task: FIVE, messages: TWO })
  await registerAgent(good.$ as never, a, { cwd: '/w' })
  await good.spawn('g2')
  expect(nameOf((await good.step('g2')).result)).toBe('Bash')
})

test('a grounded hand-back runs once with no push', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const ok = JSON.stringify({ say: '', tools: [{ name: 'SubagentHandback', input: { message: 'A=173 B=95' } }] })
  const h = harness(a, { replies: [{ out: ok }], task: FIVE, messages: TWO })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('g3')
  await h.step('g3')
  expect(h.runs.length).toBe(1)
})

test('stopsEarly catches run 9 and similar wording, not a finished report', () => {
  const say = (t: string) => ({ say: t, tools: [] })
  expect(stopsEarly(say('Ran each requested command in its own Bash call. Visible results: a.txt 173; b.txt 95; c.txt 41. Results for d.txt and e.txt have not been provided, so their counts are unavailable.'))).toBe(true)
  expect(stopsEarly(say('A=173. The counts are unavailable for the rest.'))).toBe(true)
  expect(stopsEarly(say('A=173 so far; the remaining results are not in.'))).toBe(true)
  expect(stopsEarly(say('d.txt has not yet run through wc.'))).toBe(true)
  expect(stopsEarly(say('Done. No errors were provided by the tool. A=173 B=95 C=41 D=7 E=12.'))).toBe(false)
  expect(stopsEarly(say('A=173 B=95 C=41 D=7 E=12'))).toBe(false)
})

// A real session lists 77 tools (MCP and deferred included); the first codestral step was 50032 chars against a 48000 cap.
test('a stateless guest agent is offered only the core tools, so step 0 of a real session fits', () => {
  const core = ['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'NotebookEdit', 'Agent', 'Skill', 'WebFetch', 'TodoWrite', 'ToolSearch']
  const all = Array.from({ length: 77 }, (_, i) => {
    const name = i < core.length ? core[i] : `mcp__server${i % 5}__tool_${i}`
    return { name, description: `Does thing ${i}. `.repeat(i < core.length ? 60 : 4) + 'x'.repeat(i < core.length ? 800 : 200), mcp: i >= core.length }
  })
  const offered = guestTools(all)
  expect(offered.map(t => t.name)).toEqual(['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'NotebookEdit'])
  expect(catalog(all, '').length).toBeGreaterThan(catalog(offered, '').length * 2)
  const system = 's'.repeat(7457)
  const turn = [{ role: 'user', content: [{ type: 'text', text: 'c'.repeat(14655) }] }]
  const a = fakeAdapter({ kind: 'stateless' })
  const prompt = buildPrompt(a, 'codestral-latest', system, catalog(offered, ''), turn as never)
  expect(prompt.length).toBeLessThan(48000)
})

const ADMIT = 'Verified result received: `wc -l a.txt` returned 173, so A=173. Results for b.txt through e.txt were not included in the messages available to me; their counts remain unverified.'
const ONE = ran(['wc -l a.txt', '173 a.txt'])

test('admitsGap: run 5 fixture fires; a fully grounded five-key report never does; no keys lets the cue decide', () => {
  expect(admitsGap(hb(ADMIT), asMsgs(ONE), FIVE)).toBe(true)
  expect(admitsGap(hb('A=173 B=95 C=41 D=7 E=2 (the sandbox note is unverified)'), asMsgs(ran(['a', '173 a'], ['b', '95 b'], ['c', '41 c'], ['d', '7 d'], ['e', '2 e'])), FIVE)).toBe(false)
  expect(admitsGap(hb('Counts are unavailable.'), asMsgs(ONE), 'Count the lines.')).toBe(true)
  expect(admitsGap(hb('The count is 173.'), asMsgs(ONE), 'Count the lines.')).toBe(false)
  expect(admitsGap({ say: ADMIT, tools: [{ name: 'Bash', input: {} }] }, asMsgs(ONE), FIVE)).toBe(false) // not a hand-back
})

test('an admitted gap is pushed once; a second admitting reply stands; chat-only is not pushed', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const adm = JSON.stringify(hb(ADMIT))
  const h = harness(a, { replies: [{ out: adm }, { out: adm }], task: FIVE, messages: ONE })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('g1')
  const { result } = await h.step('g1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toContain('You said some results are missing')
  expect(message(result)).toBe(ADMIT)
  const cont = harness(a, { replies: [{ out: adm }, { out: BASH }], task: FIVE, messages: ONE })
  await registerAgent(cont.$ as never, a, { cwd: '/w' })
  await cont.spawn('g2')
  expect(nameOf((await cont.step('g2')).result)).toBe('Bash')
  const chat = harness(a, { replies: [{ out: adm }], task: FIVE, messages: ONE, tools: false })
  await registerAgent(chat.$ as never, a, { cwd: '/w' })
  await chat.spawn('g3')
  await chat.step('g3')
  expect(chat.runs.length).toBe(1)
})

const rem = (body: string) => ({ role: 'user', content: [{ type: 'text', text: `<system-reminder>${body}</system-reminder>` }] })
const remId = (body: string) => ({ role: 'user', content: [{ type: 'text', text: `<system-reminder id="r1f3">${body}</system-reminder id="r1f3">` }] })
const SANDBOX = rem('\n## Bash command sandbox\nBy default, Bash commands run inside an OS-level sandbox (made up).\nFilesystem: {"write":{"allowOnly":["/x/y"]}}\n')
const SKILLS = rem('\nThe following skills are available for use with the Skill tool:\n\n- alpha: does a thing\n- beta\n')
const DEFERRED = rem('\nThe following deferred tools are now available via ToolSearch. Their schemas are NOT loaded.\n\nWebFetch\nMonitor-DEFERRED-NAME\n')
const EMPTY = rem('\n')
const INSTR = rem('\nCodebase and user instructions are shown below. Follow them.\n\nContents of /x/AGENTS.md (project instructions):\n\nSECRET-RULES\n\nContents of /x/MEMORY.md (auto-memory):\n\nMEM-INDEX\n')
const KEEP = [
  rem('\n# Environment\nYou have been invoked in the following environment:\n - Platform: test\n'),
  rem("\nToday's date is 2026-01-01.\n"),
  rem('\nYour final report is delivered through SubagentHandback: call it last.\n'),
]
const TASK_TEXT = 'Please explain the sandbox in this repo.\nThe following skills are available for use with the Skill tool: none here.\nContents of README are short. # Memory is a heading.'
const inputOf = (r: { input?: string }) => String(r.input)
const textOf = (m: { content: unknown[] }) => String((m.content[0] as { text: string }).text)

test('stateless: sandbox, skills, empty and instruction reminders are removed; kept reminders and task text survive', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const messages = [SANDBOX, INSTR, EMPTY, SKILLS, DEFERRED, ...KEEP, { role: 'user', content: [{ type: 'text', text: TASK_TEXT }] }]
  const h = harness(a, { replies: [{ out: BASH }], messages })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  const input = inputOf(h.runs[0])
  for (const gone of ['Bash command sandbox', 'allowOnly', '- alpha: does a thing', 'SECRET-RULES', 'MEM-INDEX', 'Codebase and user instructions', 'Monitor-DEFERRED-NAME']) expect(input).not.toContain(gone)
  expect(input).not.toContain('<system-reminder>\n</system-reminder>')
  for (const k of [KEEP[0], KEEP[2]]) expect(input).toContain(textOf(k).slice(18, 60))
  expect(input).not.toContain("Today's date is 2026-01-01") // an unknown reminder is dropped on this route
  expect(input).toContain(TASK_TEXT)
})

test('stateless: the prompt the cap check sees is the filtered one', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const big = rem(`\n## Bash command sandbox\n${'x'.repeat(5000)}\n`)
  const h = harness(a, { replies: [{ out: BASH }], messages: [big, KEEP[1]] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  expect(inputOf(h.runs[0]).length).toBeLessThan(4000)
})

// Spec 053 A7 to A9: what a thread guest (Codex) is sent from the main session's reminders.
const COORD = (tag: typeof rem) => tag('\nWhat the user said to the coordinator session that started this agent\nCOORD-HISTORY-LINE\n')
const COORD2 = rem('\nBackground recorded in the coordinator session that started this agent\nCOORD-BACKGROUND-LINE\n')
const MEMORY_BLOCK = rem('\nAuto-memory is shown below.\n\nContents of /x/memory/MEMORY.md (user\'s auto-memory, persists across conversations):\n\nMEM-INDEX-LINE\n')
const THREAD_CASE = [COORD(remId), COORD2, SANDBOX, SKILLS, DEFERRED, EMPTY, INSTR, MEMORY_BLOCK, ...KEEP]

test('thread adapter: main-session blocks go, instruction text and kept reminders stay, the memory section leaves the system prompt', async () => {
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies: [{ out: BASH }], messages: THREAD_CASE, system: 'Intro.\n# Memory\nWrite files to /m.\n# Other\nx' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  const input = inputOf(h.runs[0])
  for (const gone of ['COORD-HISTORY-LINE', 'COORD-BACKGROUND-LINE', 'allowOnly', 'Monitor-DEFERRED-NAME', 'MEM-INDEX-LINE', 'Auto-memory is shown below', '- alpha: does a thing', 'Write files to /m.']) expect(input).not.toContain(gone)
  for (const kept of ['SECRET-RULES', 'Codebase and user instructions', 'Platform: test', '# Other', 'Your final report is delivered through SubagentHandback', 'Count the lines.']) expect(input).toContain(kept)
  expect(input).toContain('alpha, beta')
  expect(input).toContain('Stay inside its file and network boundary, never try to bypass it, and keep temporary files in $TMPDIR')
})

test('thread adapter: a merged block is cut by section; text under an unknown heading stays', async () => {
  const a = fakeAdapter({ kind: 'thread' })
  const merged = remId('\n## Bash command sandbox\nBy default, Bash commands run inside an OS-level sandbox (made up).\nLONG-SANDBOX-TEXT\n# Environment\nYou have been invoked in the following environment:\n - Platform: test\nThe following deferred tools are now available via ToolSearch.\nDEFERRED-ONE\n## Unknown host heading\nUNKNOWN-TEXT-STAYS\n')
  const h = harness(a, { replies: [{ out: BASH }], messages: [merged] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  const input = inputOf(h.runs[0])
  expect(input).not.toContain('LONG-SANDBOX-TEXT')
  expect(input).not.toContain('DEFERRED-ONE')
  expect(input).toContain('Platform: test')
  expect(input).toContain('UNKNOWN-TEXT-STAYS')
  expect(input).toContain('<system-reminder id="r1f3">')
})

test('taskText: a coordinator history block with attributes is not task text', () => {
  const m = [{ role: 'user', content: [{ type: 'text', text: `${textOf(COORD(remId) as never)}The real task.` }] }]
  expect(taskText(m as never)).toBe('The real task.')
})

test('instructionFiles: every file stays, each cut at the cap with a read-the-rest line; the memory index goes', () => {
  const big = 'x'.repeat(13_000)
  const out = instructionFiles(`Codebase and user instructions are shown below.\n\nContents of /a/AGENTS.md (user):\n\n${big}\n\nContents of /b/AGENTS.md (project):\n\n# Own heading\nSMALL-FILE\n\nContents of /c/MEMORY.md (user's auto-memory, persists):\n\nMEM-LINE\n`)
  expect(out).toContain('SMALL-FILE')
  expect(out).toContain('# Own heading')
  expect(out).not.toContain('MEM-LINE')
  expect(out).toContain('Cut after 12000 characters. Before any work, read the rest of this file at /a/AGENTS.md; if you cannot, report a blocker and stop.')
  expect(out).toContain('x'.repeat(11_990))
  expect(out).not.toContain('x'.repeat(12_000))
  expect(instructionFiles('no files here')).toBe('no files here')
})

const T = (name: string, mcp = false) => ({ name, description: `${name} does a thing. It has more text.`, mcp })
const GUEST_LIST = [T('Read'), T('Bash'), T('Write'), T('Edit'), T('Agent'), T('ToolSearch'), T('mcp__srv__alpha', true), T('mcp__srv__beta', true), T('SubagentHandback')]

test('catalog: full entries for core tools and tools the brief names, names only for the rest', () => {
  const offered = GUEST_LIST.filter(t => t.name !== 'ToolSearch')
  const full = fullTools(offered, 'Use mcp__srv__beta to look it up.')
  expect([...full].sort()).toEqual(['Bash', 'Edit', 'Read', 'SubagentHandback', 'Write', 'mcp__srv__beta'])
  const text = catalog(offered, '', true, full)
  expect(text).toContain('- mcp__srv__beta: mcp__srv__beta does a thing.')
  expect(text).not.toContain('- Agent: ')
  expect(text).not.toContain('- mcp__srv__alpha: ')
  expect(text).toContain('names only')
  expect(text).toMatch(/names only[^\n]*: Agent, mcp__srv__alpha$/m)
  expect(fullTools(offered, 'mcp__srv__betamax is not a tool name')).not.toContain('mcp__srv__beta')
  expect(fullTools(offered, 'line one\nAgent\n')).toContain('Agent')
})

const AGENT_CALL = JSON.stringify({ say: 'Spawning.', tools: [{ name: 'Agent', input: { prompt: 'p' } }] })
const AGENT_CALL_FIXED = JSON.stringify({ say: 'Spawning.', tools: [{ name: 'Agent', input: { description: 'd', prompt: 'p' } }] })

test('thread adapter: ToolSearch is not offered; a name-only tool call holds the batch, sends the full entry once and runs the corrected batch', async () => {
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies: [{ out: AGENT_CALL }, { out: AGENT_CALL_FIXED }, { out: AGENT_CALL }], toolList: GUEST_LIST })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  const { result } = await h.step('t1')
  expect(inputOf(h.runs[0])).not.toContain('ToolSearch')
  expect(inputOf(h.runs[0])).toContain('names only')
  expect(h.runs.length).toBe(2)
  expect(inputOf(h.runs[1])).toContain('None of your calls ran')
  expect(inputOf(h.runs[1])).toContain('- Agent: Agent does a thing.')
  expect((result.toolUses as { input: unknown }[])[0].input).toEqual({ description: 'd', prompt: 'p' })
  // The entry was sent once: the same tool called again does not hold the batch.
  const again = await h.step('t1')
  expect(h.runs.length).toBe(3)
  expect(nameOf(again.result)).toBe('Agent')
})

const callOf = (name: string, input: unknown = {}) => JSON.stringify({ say: 'Go.', tools: [{ name, input }] })
const HOLD_LIST = [...GUEST_LIST, T('mcp__srv__gamma', true)]
async function holdStep(replies: Run[]) {
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies, toolList: HOLD_LIST })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  return { h, ...(await h.step('t1')) }
}
const ranNames = (r: Record<string, unknown>) => (r.toolUses as { name: string }[]).map(t => t.name)

test('held batch: a retry that fails never runs the held calls; the step fails with the reason', async () => {
  const { result } = await holdStep([{ out: AGENT_CALL }, { out: '', code: 1 }, { out: '', code: 1 }])
  expect(ranNames(result)).not.toContain('Agent')
  expect(message(result)).toContain('held batch (Agent) not corrected')
})
test('held batch: an empty retry never runs the held calls; the step fails with the reason', async () => {
  const { result } = await holdStep([{ out: AGENT_CALL }, { out: JSON.stringify({ say: '', tools: [] }) }])
  expect(ranNames(result)).not.toContain('Agent')
  expect(message(result)).toContain('held batch (Agent) not corrected')
})
test('held batch: a second cold tool holds once more; a third ends the step', async () => {
  const ok = await holdStep([{ out: callOf('Agent') }, { out: callOf('mcp__srv__alpha') }, { out: callOf('mcp__srv__alpha', { a: 1 }) }])
  expect(ok.h.runs.length).toBe(3)
  expect(ranNames(ok.result)).toEqual(['mcp__srv__alpha'])
  const bad = await holdStep([{ out: callOf('Agent') }, { out: callOf('mcp__srv__alpha') }, { out: callOf('mcp__srv__gamma') }, { out: callOf('mcp__srv__gamma') }])
  expect(bad.h.runs.length).toBe(3)
  expect(ranNames(bad.result)).not.toContain('mcp__srv__gamma')
  expect(message(bad.result)).toContain('after 2 holds')
})

// Dropped sections whose text can hold headings of its own: only a strong host sentence ends them.
const HIST = '\nWhat the user said to the coordinator session that started this agent\nHIST-TOP\n## A heading in the user message\nHIST-TAIL\n# Another\nHIST-TAIL2\n'
const MEM = '\nAuto-memory is shown below.\n\nContents of /x/MEMORY.md (user\'s auto-memory):\n\n# Index\nMEM-TAIL\n## Part\nMEM-TAIL2\n'
const AFTER = '\n## Auto mode rules\nIn auto mode an automated check reviews tool calls\nRULES-STAY\n# Environment\nYou have been invoked in the following environment:\n - Platform: test\n'
const cases: [string, string][] = [['history alone', HIST], ['memory alone', MEM], ['history merged with kept sections', HIST + AFTER], ['memory merged with kept sections', MEM + AFTER]]
for (const [label, body] of cases) {
  test(`thread adapter: ${label} leaves no tail`, () => {
    const first = trimReminders([remId(body)] as never)[0]
    const out = first ? textOf(first as never) : ''
    for (const gone of ['HIST-TOP', 'HIST-TAIL', 'HIST-TAIL2', 'MEM-TAIL', 'MEM-TAIL2', 'A heading in the user message', 'Index']) expect(out).not.toContain(gone)
    if (body.includes('RULES-STAY')) { expect(out).toContain('RULES-STAY'); expect(out).toContain('Platform: test'); expect(out.endsWith('</system-reminder id="r1f3">')).toBe(true) }
  })
}
test('stateless: a block with headings inside is dropped whole, no tail', () => {
  expect(dropNoiseReminders([rem(MEM), rem(HIST)] as never)).toEqual([])
})

// The host's closing tag carries the same attributes as the opening tag.
test('closing tag with the id: the coordinator history is dropped, and a quoted bare closing tag does not end the block', () => {
  const body = '\nWhat the user said to the coordinator session that started this agent\nHIST-A </system-reminder> HIST-B\n'
  expect(trimReminders([remId(body)] as never)).toEqual([])
  expect(taskText([{ role: 'user', content: [{ type: 'text', text: `${textOf(remId(body) as never)}Task.` }] }] as never)).toBe('Task.')
  expect(dropNoiseReminders([remId(body)] as never)).toEqual([])
})
test('stateless: both coordinator openings are dropped, with the id on both tags', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: BASH }], messages: [remId('\nWhat the user said to the coordinator session that started this agent\nOPERATOR-TYPED-1\n'), remId('\nBackground recorded in the coordinator session that started this agent\nOPERATOR-TYPED-2\n'), KEEP[0]] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  const input = inputOf(h.runs[0])
  expect(input).not.toContain('OPERATOR-TYPED')
  expect(input).toContain('Platform: test')
})
test('thread adapter: a skill section already cut to names stays unchanged', () => {
  const body = '\nThe following skills are available for use with the Skill tool:\nalpha, beta\n'
  expect(textOf(trimReminders([rem(body)] as never)[0] as never)).toBe(`<system-reminder>${body}</system-reminder>`)
})

// Host reminders appended inside a tool result reach the model too (luna Read, limit 5: 509 chars of file, ~20k of reminders).
const readCall = (input: Record<string, unknown>) => ({ role: 'assistant', content: [{ type: 'tool_use', id: 'r1', name: 'Read', input }] })
const readResult = (content: unknown) => ({ role: 'user', content: [{ type: 'tool_result', tool_use_id: 'r1', content }] })
const FILE5 = '     1\talpha\n     2\tbeta\n     3\tgamma\n     4\tdelta\n     5\tepsilon\n'
const EMBEDDED = '\n<system-reminder>\nThe following skills are available for use with the Skill tool:\n\n- alpha: does a thing\n- beta\n</system-reminder>\n<system-reminder>\nThe following deferred tools are now available via ToolSearch. Their schemas are NOT loaded.\n\nWebFetch\nMonitor-DEFERRED-NAME\n</system-reminder>'
test('thread adapter: a reminder inside a string tool result is trimmed, the file text stays byte-identical', () => {
  const out = trimReminders([readCall({ limit: 5 }), readResult(FILE5 + EMBEDDED)] as never)
  const content = (out[1].content[0] as { content: string }).content
  expect(content.startsWith(FILE5)).toBe(true)
  expect(content).toContain('alpha, beta')
  expect(content).not.toContain('does a thing')
  expect(content).not.toContain('Monitor-DEFERRED-NAME')
  expect(out[1].content[0]).toMatchObject({ type: 'tool_result', tool_use_id: 'r1' })
})
test('thread adapter: a reminder inside a text block of a tool result is trimmed', () => {
  const out = trimReminders([readResult([{ type: 'text', text: FILE5 + EMBEDDED }])] as never)
  const text = ((out[0].content[0] as { content: { text: string }[] }).content[0]).text
  expect(text.startsWith(FILE5)).toBe(true)
  expect(text).not.toContain('Monitor-DEFERRED-NAME')
})
test('thread adapter: a tool result with no reminder is unchanged', () => {
  const plain = [readCall({}), readResult(FILE5), readResult([{ type: 'text', text: 'ok' }, { type: 'image' }])]
  expect(trimReminders(plain as never)).toEqual(plain)
  const quoted = readResult('a file that mentions <system-reminder> as text, never closed')
  expect(trimReminders([quoted] as never)).toEqual([quoted])
})
test('thread adapter: a tool result that was only a reminder stays, with empty text', () => {
  const out = trimReminders([readResult('<system-reminder>\nThe following deferred tools are now available via ToolSearch.\nX-GONE\n</system-reminder>')] as never)
  expect(out.length).toBe(1)
  expect((out[0].content[0] as { content: string }).content).not.toContain('X-GONE')
})
test('render: a partial Read still carries its tag after the embedded reminder is trimmed', () => {
  const msgs = trimReminders([readCall({ offset: 2, limit: 5 }), readResult(FILE5 + EMBEDDED)] as never)
  const text = render(msgs)
  expect(text).toContain('[partial Read (offset 2, limit 5)')
  expect(text).toContain('epsilon')
  expect(text).not.toContain('Monitor-DEFERRED-NAME')
  expect(text.length).toBeLessThan(FILE5.length + 700)
})

test('thread adapter: a call to ToolSearch is not in the allowed names', async () => {
  const a = fakeAdapter({ kind: 'thread' })
  const call = JSON.stringify({ say: 'Searching.', tools: [{ name: 'ToolSearch', input: { query: 'x' } }] })
  const h = harness(a, { replies: [{ out: call }, { out: BASH }], toolList: GUEST_LIST })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  const { result } = await h.step('t1')
  expect(nameOf(result)).toBe('Bash')
  expect(inputOf(h.runs[1])).toContain('rejected')
})

test('prompt render passes a tool result with schema text through as text (it does not show that a live ToolSearch result does)', () => {
  const result = { role: 'user', content: [{ type: 'tool_result', tool_use_id: 'x', content: [{ type: 'text', text: '<functions>{"name":"WebFetch"}</functions>' }] }] }
  expect(buildPrompt(fakeAdapter({ kind: 'thread' }), 'm', 'S.', '', [result] as never)).toContain('WebFetch')
})

test('thread adapter: a resumed thread gets its delta with the same trim', async () => {
  const fs = new Map<string, string>()
  const a1 = fakeAdapter({ kind: 'thread' })
  const h1 = harness(a1, { replies: [{ out: OK }], fs })
  await registerAgent(h1.$ as never, a1, { cwd: '/w' })
  await h1.spawn('r1')
  await h1.step('r1')
  fs.set(TP('r1'), 'thread body')
  const a2 = fakeAdapter({ kind: 'thread' })
  const h2 = harness(a2, { replies: [{ out: OK }], fs, messages: [...msgs(1), SANDBOX, COORD2, MEMORY_BLOCK, KEEP[0]] })
  await registerAgent(h2.$ as never, a2, { cwd: '/w' })
  await h2.spawn('r1')
  await h2.step('r1')
  const input = inputOf(h2.runs[0])
  expect(input).toContain('DELTA-RULE')
  expect(input).toContain('Platform: test')
  for (const gone of ['allowOnly', 'COORD-BACKGROUND-LINE', 'MEM-INDEX-LINE']) expect(input).not.toContain(gone)
})

test('stateless: the Memory section leaves the system prompt', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: BASH }], system: 'Intro.\n# Memory\nWrite files to /m.\n## Sub\nmore\n# Other\nkept' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  const input = inputOf(h.runs[0])
  expect(input).not.toContain('Write files to /m.')
  expect(input).toContain('# Other\nkept')
})

test('dropMemorySection: cuts to the next top-level heading or the end; no heading, no change', () => {
  expect(dropMemorySection('A\n# Memory\nx\n## s\ny\n# B\nz')).toBe('A\n# B\nz')
  expect(dropMemorySection('A\n# Memory\nx')).toBe('A\n')
  expect(dropMemorySection('A\nsee # Memory here\n# B')).toBe('A\nsee # Memory here\n# B')
})

// Privacy (spec 053 A10): the auto-memory block and the user-context block (email address, git status) never reach a free provider.
const AUTO_MEMORY = (tag: typeof rem) => tag('\nAuto-memory is shown below.\n\nContents of /x/memory/MEMORY.md (user\'s auto-memory, persists across conversations):\n\nPRIVATE-MEMORY-LINE\n')
const USER_CONTEXT = (tag: typeof rem) => tag("\nAs you answer the user's questions, you can use the following context:\n# userEmail\nprivate.person@example.invalid\n# gitStatus\nM secret-branch-file.py\n")
for (const [label, tag] of [['bare tag', rem], ['tag with attributes', remId]] as const) {
  test(`stateless: the auto-memory block never reaches the provider (${label})`, async () => {
    const a = fakeAdapter({ kind: 'stateless' })
    const h = harness(a, { replies: [{ out: BASH }], messages: [AUTO_MEMORY(tag), KEEP[0]] })
    await registerAgent(h.$ as never, a, { cwd: '/w' })
    await h.spawn('s1')
    await h.step('s1')
    const input = inputOf(h.runs[0])
    expect(input).not.toContain('PRIVATE-MEMORY-LINE')
    expect(input).not.toContain('Auto-memory is shown below')
    expect(input).toContain('Platform: test')
  })
  test(`stateless: the user-context block never reaches the provider (${label})`, async () => {
    const a = fakeAdapter({ kind: 'stateless' })
    const h = harness(a, { replies: [{ out: BASH }], messages: [USER_CONTEXT(tag), KEEP[0]] })
    await registerAgent(h.$ as never, a, { cwd: '/w' })
    await h.spawn('s1')
    await h.step('s1')
    const input = inputOf(h.runs[0])
    expect(input).not.toContain('private.person@example.invalid')
    expect(input).not.toContain('secret-branch-file.py')
    expect(input).toContain('Platform: test')
  })
}
test('stateless: an unknown reminder with attributes is dropped whole', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const unknown = remId('\nA host note the filter does not know.\n')
  const h = harness(a, { replies: [{ out: BASH }], messages: [unknown] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  expect(inputOf(h.runs[0])).not.toContain('A host note the filter does not know.')
})

test('dropNoiseReminders: text outside spans stays; unknown spans go; a bad input never throws', () => {
  const mixed = { role: 'user' as const, content: [{ type: 'text', text: '<system-reminder>\n## Bash command sandbox\nx</system-reminder> and more text' }] }
  const two = { role: 'user' as const, content: [{ type: 'text', text: '<system-reminder>\n## Bash command sandbox\n</system-reminder><system-reminder>unknown</system-reminder>' }] }
  const quotedDeferred = { role: 'user' as const, content: [{ type: 'text', text: 'Note: The following deferred tools are now available via ToolSearch. is a host sentence.' }] }
  const odd = { role: 'user' as const, content: [{ type: 'text', text: 42 }, { type: 'image' }] }
  expect(dropNoiseReminders([mixed, two, quotedDeferred, odd] as never)).toEqual([{ role: 'user', content: [{ type: 'text', text: '[host note removed] and more text' }] }, quotedDeferred, odd])
  expect(dropNoiseReminders(null as never)).toEqual([])
})

// #187: a tool result over RESULT_CAP is cut to its head, and the model is told it was cut and how to read the rest.
test('a tool result over the cap is cut with a warning that says how to read the rest; a short one is untouched', () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const turn = (text: string) => [
    { role: 'user', content: [{ type: 'text', text: 'Index the file.' }] },
    { role: 'assistant', content: [{ type: 'tool_use', id: 'r1', name: 'Bash', input: { command: 'cat big' } }] },
    { role: 'user', content: [{ type: 'tool_result', tool_use_id: 'r1', content: text }] },
  ]
  const big = buildPrompt(a, 'm', 'S.', catalog([], ''), turn('x'.repeat(30_000)) as never)
  expect(big).toContain('[truncated 10000 chars: this result was cut at 20000 chars, head only.')
  expect(big).toContain('offset and limit')
  expect(big).toContain('is cut to its first 20000')
  const small = buildPrompt(a, 'm', 'S.', catalog([], ''), turn('short result') as never)
  expect(small).toContain('tool result: short result')
  expect(small).not.toContain('this result was cut')
})

// #188: the context cap is in the registered type description, so the dispatcher sizes the task before launch.
test('the registered description states the context cap and the result cut when status reports a cap', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { maxChars: 72000 })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  const d = String((h.registered[0] as { description: string }).description)
  expect(d).toContain('Context cap 72K chars')
  expect(d).toContain('about 3 file reads')
  expect(d).toContain('over 20K chars are cut')
  const none = harness(a)
  await registerAgent(none.$ as never, a, { cwd: '/w' })
  expect(String((none.registered[0] as { description: string }).description)).not.toContain('Context cap')
})

// #189: an identical Read already answered in the conversation gets one push; a result over the cap is named in it.
const READ_A = { name: 'Read', input: { file_path: '/w/a.md', limit: 150 } }
const READ_REPLY = JSON.stringify({ say: 'Reading.', tools: [READ_A] })
const readTurn = (len: number) => [
  { role: 'assistant', content: [{ type: 'tool_use', id: 'r1', name: 'Read', input: READ_A.input }] },
  { role: 'user', content: [{ type: 'tool_result', tool_use_id: 'r1', content: 'y'.repeat(len) }] },
]
test('repeatedReads: same call twice is found; a different range or an intervening command is not', () => {
  const reply = { say: '', tools: [READ_A] }
  expect(repeatedReads(reply, readTurn(100)).length).toBe(1)
  expect(repeatedReads({ say: '', tools: [{ name: 'Read', input: { file_path: '/w/a.md', limit: 150, offset: 150 } }] }, readTurn(100)).length).toBe(0)
  const after = [...readTurn(100), { role: 'assistant', content: [{ type: 'tool_use', id: 'w1', name: 'Bash', input: { command: 'ls' } }] }]
  expect(repeatedReads(reply, after).length).toBe(0)
  expect(repeatedReads(reply, readTurn(30_000))[0].cut).toBe(true)
})

test('a repeated Read is pushed once, naming the cut when the first result was over the cap; a second repeat stands', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: READ_REPLY }, { out: READ_REPLY }], messages: readTurn(30_000) })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('g1')
  const { result } = await h.step('g1')
  expect(h.runs.length).toBe(2)
  expect(h.runs[1].input).toContain('Tool call repeated: Read')
  expect(h.runs[1].input).toContain('cut at 20000 chars')
  expect(nameOf(result)).toBe('Read')
})

test('a fresh Read is not pushed', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const h = harness(a, { replies: [{ out: READ_REPLY }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('g2')
  await h.step('g2')
  expect(h.runs.length).toBe(1)
})

// #190: the step prompt asks for a one-line "say" on every tool step, so the subagent window shows the model's own text.
test('the step prompt asks for a one-line say on every tool step and no longer allows an empty one', () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const prompt = buildPrompt(a, 'm', 'S.', catalog([], ''), [{ role: 'user', content: [{ type: 'text', text: 'Task.' }] }] as never)
  expect(prompt).toContain('never empty when you call a tool')
  expect(prompt).not.toContain('may be empty')
  expect(prompt).not.toContain('{"say": "", "tools": [{"name": "Bash"')
})

// Spec 048: persistent delegate handles.
const OK = JSON.stringify({ say: 'x', tools: [] })
const HP = '/w/.scratch/agents-inc-fake/s1/handles.json'
const TP = (n: string) => `/w/.scratch/agents-inc-fake/s1/${n}.thread`
const stored = (files: Map<string, string>) => JSON.parse(files.get(HP) ?? '{}').handles as Record<string, Record<string, unknown>>
const msgs = (n: number) => Array.from({ length: n }, (_, i) => ({ role: i % 2 ? 'user' : 'assistant', content: [{ type: 'text', text: `m${i}` }] }))

test('a step persists its handle record to handles.json', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('p1')
  await h.step('p1')
  expect(stored(h.files).p1).toMatchObject({ id: 'p1', provider: 'gemini', nickname: 'fake', state: 'live', used: true, n: 1, restarts: 0, ceiling: 800000 })
})

test('a restart resumes the thread with the delta only; a missing thread file starts fresh as thread-missing', async () => {
  const fs = new Map<string, string>()
  const a1 = fakeAdapter()
  const h1 = harness(a1, { replies: [{ out: OK }], fs })
  await registerAgent(h1.$ as never, a1, { cwd: '/w' })
  await h1.spawn('r1')
  await h1.step('r1')
  fs.set(TP('r1'), 'thread body')
  // Restart: a new loop state, the same files, one more message.
  const a2 = fakeAdapter()
  const h2 = harness(a2, { replies: [{ out: OK }], fs, messages: msgs(2) })
  await registerAgent(h2.$ as never, a2, { cwd: '/w' })
  await h2.spawn('r1')
  await h2.step('r1')
  expect(h2.runs[0].input).toContain('DELTA-RULE')
  expect(h2.runs[0].input).not.toContain('Tools:')
  // Restart again with the thread file gone.
  fs.delete(TP('r1'))
  const a3 = fakeAdapter()
  const h3 = harness(a3, { replies: [{ out: OK }], fs })
  await registerAgent(h3.$ as never, a3, { cwd: '/w' })
  await h3.spawn('r1')
  await h3.step('r1')
  expect(h3.runs[0].input).toContain('Tools:')
  expect(h3.runs[0].argv).toContain(TP('r1-2'))
  expect(stored(fs).r1).toMatchObject({ n: 2, restarts: 1, lastRestartReason: 'thread-missing', history: [TP('r1')] })
})

test('a corrupt store warns once and the step still runs; a failing write warns once', async () => {
  const fs = new Map<string, string>([[HP, '{not json']])
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }, { out: OK }], fs, failWrite: true })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('w1')
  const r1 = await h.step('w1')
  const r2 = await h.step('w1')
  expect(message(r1.result)).toBe('x')
  expect(message(r2.result)).toBe('x')
  expect(h.logs.filter(l => l.includes('handle store')).length).toBe(1)
})

test('a failed step records the reason failed-step', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: '', code: 1 }, { out: OK }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('q1')
  await h.step('q1')
  expect(stored(h.files).q1).toMatchObject({ n: 2, restarts: 1, lastRestartReason: 'failed-step' })
})

test('a refusal that survives the push records the reason refusal', async () => {
  const a = fakeAdapter()
  const refuse = JSON.stringify({ say: "I can't run Bash from this interface", tools: [] })
  const h = harness(a, { replies: [{ out: refuse }, { out: refuse }, { out: OK }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('v1')
  await h.step('v1')
  expect(stored(h.files).v1).toMatchObject({ lastRestartReason: 'refusal', restarts: 1 })
})

test('compaction restarts with reason compaction', async () => {
  const a = fakeAdapter()
  const fs = new Map<string, string>()
  const h = harness(a, { replies: [{ out: OK }, { out: OK }], fs, messages: msgs(4) })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('k1')
  await h.step('k1')
  const shrunk = harness(a, { replies: [{ out: OK }], fs, messages: msgs(1) })
  await shrunk.spawn('k1')
  await shrunk.step('k1')
  expect(stored(fs).k1).toMatchObject({ n: 2, restarts: 1, lastRestartReason: 'compaction' })
})

test('a retired handle is refused, a provider mismatch is refused; both name the handle', async () => {
  const fs = new Map<string, string>([[HP, JSON.stringify({ version: 1, handles: {
    z1: { id: 'z1', provider: 'gemini', nickname: 'fake', state: 'retired', n: 1, used: false },
    z2: { id: 'z2', provider: 'mistral', nickname: 'other', state: 'live', n: 1, used: false },
  } })]])
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }], fs })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('z1')
  await h.spawn('z2')
  const r1 = await h.step('z1')
  const r2 = await h.step('z2')
  expect(String(r1.result.answer)).toContain('handle z1 is retired')
  expect(String(r2.result.answer)).toContain('handle z2 is bound to mistral/other')
  expect(h.runs.length).toBe(0)
})

test('the file state wins on save: a retire written during a session is kept', async () => {
  const fs = new Map<string, string>()
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }, { out: OK }], fs })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('m1')
  await h.step('m1')
  const d = JSON.parse(fs.get(HP) as string)
  d.handles.m1.state = 'retired'
  fs.set(HP, JSON.stringify(d))
  const r = await h.step('m1')
  expect(String(r.result.answer)).toContain('retired')
  expect(stored(fs).m1.state).toBe('retired')
})

test('the last per-thread total is persisted', async () => {
  const a = fakeAdapter()
  const run = { out: OK, err: [] as string[] }
  const h = harness(a, { replies: [run] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  await h.step('t1')
  expect(stored(h.files).t1).toHaveProperty('threadTotal')
})

test('the ceiling adds one advisory line and does not retire', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }], task: 'y'.repeat(810_000) })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('c9')
  const r = await h.step('c9')
  expect(String(r.result.answer)).toContain('(ceiling 800000)')
  expect(stored(h.files).c9.state).toBe('live')
})

test('a 3-step run logs 3 fingerprints, a changed flag and sent yes|no', async () => {
  const a = fakeAdapter()
  const h = harness(a, { replies: [{ out: OK }, { out: OK }, { out: OK }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('f1')
  await h.step('f1')
  await h.step('f1')
  h.$.prompt.compose = async () => ({ sections: [{ text: 'A different system.' }] })
  await h.step('f1')
  const fp = h.logs.filter(l => l.includes('sys-fp '))
  expect(fp.length).toBe(3)
  expect(fp[0]).toMatch(/sys-fp [0-9a-f]{8} len \d+ changed first sent yes/)
  expect(fp[1]).toMatch(/changed no sent no/)
  expect(fp[2]).toMatch(/changed yes sent no/)
})

// ---- Spec 053 review round: privacy of adjacent and merged reminders, tool results, scanner cost, holds, entries per thread.
const SB_REAL = 'By default, Bash commands run inside an OS-level sandbox (made up).\n'
const ENV_REAL = '# Environment\nYou have been invoked in the following environment:\n - Platform: test\n'
const RULES_REAL = '## Auto mode rules\nIn auto mode an automated check reviews tool calls\nRULES-STAY\n'
const PRIVATE_BODIES: [string, string][] = [
  ['memory', '\nAuto-memory is shown below.\n\nContents of /x/MEMORY.md (user\'s auto-memory):\n\nSENTINEL-MEMORY\n'],
  ['user context', "\nAs you answer the user's questions, you can use the following context:\n# userEmail\nSENTINEL-EMAIL\n"],
  ['instruction files', '\nCodebase and user instructions are shown below.\n\nContents of /x/AGENTS.md (project):\n\nSENTINEL-RULES-FILE\n'],
  ['coordinator history', '\nWhat the user said to the coordinator session that started this agent\nSENTINEL-HISTORY\n## A user heading\nSENTINEL-HISTORY-TAIL\n'],
  ['coordinator background', '\nBackground recorded in the coordinator session that started this agent\nSENTINEL-BACKGROUND\n'],
]
const sentinels = (s: string) => s.match(/SENTINEL-[A-Z-]+/g) ?? []
const asText = (t: string) => ({ role: 'user' as const, content: [{ type: 'text', text: t }] })

for (const [label, priv] of PRIVATE_BODIES) {
  const spanId = (b: string) => `<system-reminder id="a1">${b}</system-reminder id="a1">`
  const cases: [string, string][] = [
    ['two adjacent reminders', `${spanId(priv)}${spanId(ENV_REAL)}`],
    ['a reminder next to the brief', `${spanId(priv)}\nThe brief text.`],
    ['private first, public after, in one span', spanId(priv + ENV_REAL + RULES_REAL)],
    ['public first, private after, in one span', spanId(ENV_REAL + priv + RULES_REAL)],
    ['a span starting with # Environment and continuing', spanId(ENV_REAL + priv)],
    ['the compaction envelope before public sections', spanId('\nInstruction files were re-read after the conversation was compacted; they differ.\n\nContents of /x/AGENTS.md (project):\n\nSENTINEL-COMPACT\n' + priv + ENV_REAL + RULES_REAL)],
  ]
  for (const [where, text] of cases) {
    test(`stateless leak: ${label}, ${where}`, () => {
      const out = dropNoiseReminders([asText(text)] as never)
      const sent = out.map(m => (m.content as { text?: string }[]).map(b => b.text ?? '').join('')).join('')
      expect(sentinels(sent)).toEqual([])
      if (text.includes('Platform: test')) expect(sent).toContain('Platform: test')
      if (text.includes('RULES-STAY')) expect(sent).toContain('RULES-STAY')
      if (text.includes('The brief text.')) expect(sent).toContain('The brief text.')
    })
  }
  test(`stateless leak: ${label}, a quoted closing tag ends a bare span early`, () => {
    const text = `<system-reminder>${priv}quoted </system-reminder> SENTINEL-AFTER-QUOTE\n</system-reminder>\nTail.`
    const sent = dropNoiseReminders([asText(text)] as never).map(m => String((m.content[0] as { text: string }).text)).join('')
    expect(sentinels(sent)).toEqual([])
  })
  test(`thread leak: ${label} in both section orders loses no kept section`, () => {
    for (const body of [priv + ENV_REAL + RULES_REAL, ENV_REAL + RULES_REAL + priv, RULES_REAL + priv + ENV_REAL]) {
      const first = trimReminders([asText(`<system-reminder id="a1">${body}</system-reminder id="a1">`)] as never)[0]
      const out = first ? textOf(first as never) : ''
      if (label.startsWith('instruction')) { expect(out).toContain('SENTINEL-RULES-FILE'); continue }
      if (label === 'user context') { expect(out).toContain('SENTINEL-EMAIL'); continue }
      expect(sentinels(out)).toEqual([])
      expect(out).toContain('Platform: test')
      expect(out).toContain('RULES-STAY')
    }
  })
}

test('stateless: spans in tool results are cut to public sections or replaced by a note, string or block list; text outside spans is byte for byte', () => {
  const priv = `<system-reminder id="q1">${PRIVATE_BODIES[1][1]}${ENV_REAL}</system-reminder id="q1">`
  const plain = '<system-reminder>\nA note the filter does not know.\n</system-reminder>\nfile text  with   spaces\n'
  const turn = (content: unknown) => ({ role: 'user' as const, content: [{ type: 'tool_result', tool_use_id: 'c', content }] })
  const [a, b, c] = dropNoiseReminders([turn(`out\n${priv}`), turn([{ type: 'text', text: `out\n${priv}` }]), turn(plain)] as never)
  expect(JSON.stringify([a, b])).not.toContain('SENTINEL-EMAIL')
  expect(JSON.stringify([a, b])).toContain('Platform: test')
  expect(JSON.stringify(c)).toContain('[host note removed]')
  expect(JSON.stringify(c)).toContain('file text  with   spaces')
  expect(JSON.stringify(c)).not.toContain('A note the filter does not know')
})

test('scanner cost: 5,000 unmatched openers with ids stay linear', () => {
  const junk = Array.from({ length: 5000 }, (_, i) => `<system-reminder id="u${i}">text ${i} `).join('')
  const text = `${junk}\n<system-reminder id="ok">\nAuto-memory is shown below.\nSENTINEL-SCAN\n</system-reminder id="ok">\nBrief.`
  const t0 = Date.now()
  const out = dropNoiseReminders([asText(text)] as never)
  const kept = trimReminders([asText(text)] as never)
  const task = taskText([asText(text)] as never)
  expect(Date.now() - t0).toBeLessThan(1000)
  expect(JSON.stringify(out)).not.toContain('SENTINEL-SCAN')
  expect(JSON.stringify(kept)).not.toContain('SENTINEL-SCAN')
  expect(task.endsWith('Brief.')).toBe(true)
})

// Holds run after every push; every held call is named; a silent retry gets one more ask.
const NAMED = JSON.stringify({ say: 'Go.', tools: [{ name: 'Read', input: { file_path: '/a' } }, { name: 'Agent', input: { prompt: 'p' } }] })
test('held batch: the hold names every held call, a partial corrected batch is accepted', async () => {
  const { h, result } = await holdStep([{ out: NAMED }, { out: callOf('Agent', { description: 'd', prompt: 'p' }) }])
  expect(inputOf(h.runs[1])).toContain('These calls are held: Read, Agent')
  expect(ranNames(result)).toEqual(['Agent'])
})
test('held batch: a retry with a reason but no call gets one more ask; the second such answer stands', async () => {
  const say = JSON.stringify({ say: 'I drop the call: it is not needed.', tools: [] })
  const { h, result } = await holdStep([{ out: AGENT_CALL }, { out: say }, { out: say }])
  expect(h.runs.length).toBe(3)
  expect(inputOf(h.runs[2])).toContain('None of the held calls ran (Agent)')
  expect(ranNames(result)).not.toContain('Agent')
})
test('held batch: a reply that only passed a push still goes through the hold', async () => {
  // The first reply refuses (no tool), the push asks again, the second reply calls a name-only tool: it is held.
  const refuse = JSON.stringify({ say: "I can't run Agent from this interface.", tools: [] })
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies: [{ out: refuse }, { out: AGENT_CALL }, { out: AGENT_CALL_FIXED }], toolList: HOLD_LIST, task: 'Use the Agent tool to ask a question.' })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('t1')
  const { result } = await h.step('t1')
  expect(ranNames(result)).toEqual(['Agent']) // the brief names Agent, so its entry was already full: no hold, the pushed reply runs
  expect(h.runs.length).toBe(2)
})

// Entries per thread.
test('entries per thread: delivered names are saved and loaded; an old handle file without the field loads; a restart forgets them', async () => {
  const fs = new Map<string, string>()
  const a1 = fakeAdapter({ kind: 'thread' })
  const h1 = harness(a1, { replies: [{ out: AGENT_CALL }, { out: AGENT_CALL_FIXED }], fs, toolList: GUEST_LIST })
  await registerAgent(h1.$ as never, a1, { cwd: '/w' })
  await h1.spawn('e1')
  await h1.step('e1')
  expect(stored(fs).e1.opened).toContain('Agent')
  // An old file without the field loads with nothing opened.
  const old = JSON.parse(fs.get(HP) as string)
  delete old.handles.e1.opened
  fs.set(HP, JSON.stringify(old))
  fs.set(TP('e1'), 'thread body')
  const a2 = fakeAdapter({ kind: 'thread' })
  const h2 = harness(a2, { replies: [{ out: AGENT_CALL }, { out: AGENT_CALL_FIXED }], fs, toolList: GUEST_LIST, messages: msgs(2) })
  await registerAgent(h2.$ as never, a2, { cwd: '/w' })
  await h2.spawn('e1')
  await h2.step('e1')
  expect(h2.runs.length).toBe(2) // Agent was cold again on the loaded thread: held once
})
test('entries per thread: a follow-up on a resumed thread that names a tool brings its entry in the delta', async () => {
  const fs = new Map<string, string>()
  const a1 = fakeAdapter({ kind: 'thread' })
  const h1 = harness(a1, { replies: [{ out: OK }], fs, toolList: GUEST_LIST })
  await registerAgent(h1.$ as never, a1, { cwd: '/w' })
  await h1.spawn('e2')
  await h1.step('e2')
  fs.set(TP('e2'), 'thread body')
  const a2 = fakeAdapter({ kind: 'thread' })
  const follow = { role: 'user', content: [{ type: 'text', text: 'Now use mcp__srv__alpha to look it up.' }] }
  const h2 = harness(a2, { replies: [{ out: OK }], fs, toolList: GUEST_LIST, messages: [...msgs(1), follow] })
  await registerAgent(h2.$ as never, a2, { cwd: '/w' })
  await h2.spawn('e2')
  await h2.step('e2')
  expect(inputOf(h2.runs[0])).toContain('- mcp__srv__alpha: mcp__srv__alpha does a thing.')
})

// ---- Allow-list round: unknown envelopes, compaction re-read, stray tags, hold budgets, delivered entries.
const COMPACT = '\nInstruction files were re-read after the conversation was compacted; these differ from their earlier copies.\n\nContents of /x/AGENTS.md (project):\n\nSENTINEL-COMPACT-FILE\n'
test('stateless: the compaction envelope and a span of bare Contents entries never arrive; an unknown reminder goes whole', () => {
  const texts = [`<system-reminder>${COMPACT}</system-reminder>`, '<system-reminder>\nContents of /x/AGENTS.md (project):\n\nSENTINEL-BARE-CONTENTS\n</system-reminder>', '<system-reminder id="z9">\nA brand new host envelope SENTINEL-UNKNOWN\n</system-reminder id="z9">', `<system-reminder>${ENV_REAL}${COMPACT}</system-reminder>`]
  for (const t of texts) {
    const sent = JSON.stringify(dropNoiseReminders([asText(t)] as never))
    expect(sentinels(sent)).toEqual([])
  }
  expect(JSON.stringify(dropNoiseReminders([asText(texts[3])] as never))).toContain('Platform: test')
})
test('codex: the compaction envelope and a span that starts at a Contents line are instruction text with the cap and without the memory index', () => {
  const big = 'x'.repeat(13_000)
  const compact = `<system-reminder>\nInstruction files were re-read after the conversation was compacted; they differ.\n\nContents of /a/AGENTS.md (user):\n\n${big}\n\nContents of /b/MEMORY.md (user's auto-memory):\n\nMEM-LINE\n</system-reminder>`
  const bare = '<system-reminder>\nContents of /c/AGENTS.md (project):\n\nBARE-FILE\n\nContents of /d/MEMORY.md (user\'s auto-memory):\n\nMEM-LINE2\n</system-reminder>'
  const out = JSON.stringify(trimReminders([asText(compact), asText(bare)] as never))
  expect(out).toContain('Cut after 12000 characters')
  expect(out).toContain('BARE-FILE')
  expect(out).not.toContain('MEM-LINE')
})
test('stray closing tags: an id span never extends; a bare private span extends to a bare stray only; many spans stay linear', () => {
  const priv = '\nAuto-memory is shown below.\nSENTINEL-IN-SPAN\n'
  const idSpan = `<system-reminder id="k1">${priv}</system-reminder id="k1">The brief stays whole. </system-reminder> and this.`
  expect(dropNoiseReminders([asText(idSpan)] as never)[0].content[0].text).toBe('[host note removed]The brief stays whole. </system-reminder> and this.')
  const bareSpan = `<system-reminder>${priv}quoted </system-reminder id="k2"> SENTINEL-KEEP-ID-TAG\n</system-reminder>`
  const a = dropNoiseReminders([asText(bareSpan)] as never)
  expect(JSON.stringify(a)).not.toContain('SENTINEL-IN-SPAN')
  const many = Array.from({ length: 3000 }, (_, i) => `<system-reminder>${priv}q ${i}</system-reminder> tail ${i}</system-reminder>\n`).join('')
  const t0 = Date.now()
  dropNoiseReminders([asText(many)] as never)
  expect(Date.now() - t0).toBeLessThan(1000)
})
test('stateless: the hand-back cue is read from the original messages, even when its reminder is dropped', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const cue = rem('\nAn unknown envelope: when your work is complete, call SubagentHandback({message: <your full report>})\n')
  const h = harness(a, { replies: [{ out: BASH }], messages: [cue], toolList: [{ name: 'Read', description: 'Reads.' }, { name: 'Bash', description: 'Runs.' }] })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('s1')
  await h.step('s1')
  expect(inputOf(h.runs[0])).not.toContain('An unknown envelope')
  expect(inputOf(h.runs[0])).toContain('- SubagentHandback: Deliver your final report')
})
test('stateless: with the debug switch on, the first line of each dropped unknown span goes beside the prompt, never into it', async () => {
  const a = fakeAdapter({ kind: 'stateless' })
  const files = new Map<string, string>()
  const g = globalThis as { process?: unknown }
  const before = g.process
  g.process = { env: { AGENTS_INC_FAKE_DEBUG: '1' } } // the loop reads the debug switch from the global process
  try {
    const h = harness(a, { replies: [{ out: BASH }], messages: [rem('\nOdd envelope first line\nsecond line\n')], fs: files })
    await registerAgent(h.$ as never, a, { cwd: '/w' })
    await h.spawn('s1')
    await h.step('s1')
    expect(inputOf(h.runs[0])).not.toContain('Odd envelope')
    expect([...files.entries()].some(([k, v]) => k.endsWith('.dropped.txt') && v.includes('Odd envelope first line') && !v.includes('second line'))).toBe(true)
  } finally {
    g.process = before
  }
})
test('held batch: the extra ask after a silent retry has its own budget; the cold-hold limit of 2 stays', async () => {
  const say = JSON.stringify({ say: 'Dropping it: not needed.', tools: [] })
  // cold hold 1 -> silent -> extra ask -> tool call cold again (hold 2) -> silent again: stands without a third ask
  const r = await holdStep([{ out: callOf('Agent') }, { out: say }, { out: callOf('mcp__srv__alpha') }, { out: say }])
  expect(r.h.runs.length).toBe(4)
  expect(ranNames(r.result)).not.toContain('Agent')
})
test('entries per thread: a failed hold send does not mark the tool delivered', async () => {
  const fs = new Map<string, string>()
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies: [{ out: AGENT_CALL }, { out: '', code: 1 }, { out: '', code: 1 }], fs, toolList: GUEST_LIST })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('d1')
  await h.step('d1')
  expect(stored(fs).d1.opened ?? []).not.toContain('Agent')
})

test('stateless: a span dropped whole next to other text leaves a note; a block of only reminders goes without one', () => {
  const quote = 'Count the bytes inside this literal: <system-reminder>abc</system-reminder>'
  expect(dropNoiseReminders([asText(quote)] as never)[0].content[0].text).toBe('Count the bytes inside this literal: [host note removed]')
  expect(dropNoiseReminders([asText('<system-reminder>abc</system-reminder>\n')] as never)).toEqual([])
})
test('entries per thread: an aborted hold send leaves the entry closed, so the next call to the tool is held', async () => {
  const fs = new Map<string, string>()
  const a = fakeAdapter({ kind: 'thread' })
  const h = harness(a, { replies: [{ out: OK }, { out: AGENT_CALL }, { hang: true }, { out: AGENT_CALL }, { out: AGENT_CALL_FIXED }], fs, toolList: GUEST_LIST })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('ab9')
  await h.step('ab9') // a used thread
  const ctl = new AbortController()
  const pending = h.step('ab9', ctl.signal)
  for (let i = 0; i < 40; i++) await Promise.resolve()
  ctl.abort()
  await pending
  expect(stored(fs).ab9.opened ?? []).not.toContain('Agent')
  const { result } = await h.step('ab9')
  expect(h.runs.length).toBe(5) // the call to Agent was held again, then corrected
  expect(ranNames(result)).toEqual(['Agent'])
})
