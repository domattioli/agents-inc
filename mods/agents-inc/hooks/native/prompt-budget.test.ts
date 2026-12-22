// Spec 053 FR-013: the fixed part of a guest prompt on a synthetic first prompt (prompt-budget.fixture.ts, sizes from
// the measured capture, research R8). Characters; the brief is not counted.
//
// Baselines, measured before the trim:
//   Codex guest, untrimmed loop.ts at b0ac70f: fixed part 83,241 characters
//     (header and rules 2,710; system 9,639; catalog 38,258 in 153 tools; conversation 32,634 without the brief).
//   Stateless guest, loop.ts at b0ac70f with the privacy fix only: fixed part 17,565 characters
//     (header 2,479; system 6,874; catalog 3,675; conversation 4,537). The fixture's merged block starts with a dropped
//     head, so the whole block goes there, the environment text with it (the known latent fault, an issue draft).
//     Since the coordinator history is dropped on that route too (id on both tags), it is 15,250 (conversation 2,222).
//   After the Codex trim: 27,168 characters (header 2,710; system 6,874; catalog 8,783; conversation 8,801), 32.6%.
import { expect, test } from 'claude-code/testing'
import { buildPrompt, catalog, dropMemorySection, dropNoiseReminders, fullTools, guestTools, render, trimReminders } from './loop'
import { codexAdapter } from './codex'
import { geminiFlash } from './http'
import { registerAgent } from './loop'
import { fakeAdapter, harness } from './loop-harness'
import { BRIEF, MESSAGES, SYSTEM, TYPES, tools } from './prompt-budget.fixture'

const CODEX_BASELINE = 83_241
const STATELESS_BASELINE = 17_565

type Parts = { header: number; system: number; catalog: number; conversation: number; total: number }
const parts = (kind: 'codex' | 'stateless', trimmed: boolean): Parts => {
  const all = tools()
  const adapter = kind === 'codex' ? codexAdapter : geminiFlash
  const offered = kind === 'stateless' ? guestTools(all) : trimmed ? all.filter(t => t.name !== 'ToolSearch') : all
  const system = trimmed || kind === 'stateless' ? dropMemorySection(SYSTEM) : SYSTEM
  const messages = kind === 'stateless' ? dropNoiseReminders(MESSAGES) : trimmed ? trimReminders(MESSAGES) : MESSAGES
  const cat = catalog(offered, TYPES, true, kind === 'codex' && trimmed ? fullTools(offered, BRIEF) : undefined)
  const prompt = buildPrompt(adapter, 'model-x', system, cat, messages, true)
  const conversation = render(messages).length - BRIEF.length
  const total = prompt.length - BRIEF.length
  return { header: total - system.length - cat.length - conversation, system: system.length, catalog: cat.length, conversation, total }
}
const named = (p: Parts) => Object.entries(p).map(([k, v]) => `${k} ${v}`).join(', ')

test('fixture: 153 tools, 130 of them MCP; catalog and system near the measured sizes', () => {
  const t = tools()
  expect(t.length).toBe(153)
  expect(t.filter(x => x.mcp).length).toBe(130)
  expect(Math.abs(catalog(t, TYPES, true).length - 38_259)).toBeLessThan(500)
  expect(SYSTEM.length).toBe(9_639)
})

test('baseline: the untrimmed Codex prompt on the fixture is the recorded size', () => {
  expect(parts('codex', false).total).toBe(CODEX_BASELINE)
})

test('Codex guest: the fixed part is at most 50% of its baseline', () => {
  const p = parts('codex', true)
  const limit = Math.floor(CODEX_BASELINE / 2)
  if (p.total > limit) throw new Error(`Codex guest fixed part ${p.total} chars, limit ${limit} (baseline ${CODEX_BASELINE}); parts: ${named(p)}`)
})

test('Codex guest: no part is larger than before', () => {
  const before = parts('codex', false)
  const after = parts('codex', true)
  for (const k of ['header', 'system', 'catalog', 'conversation'] as const) {
    if (after[k] > before[k]) throw new Error(`Codex guest part ${k} grew: ${before[k]} to ${after[k]}`)
  }
})

test('stateless guest: the fixed part stays at or under its baseline', () => {
  const p = parts('stateless', true)
  if (p.total > STATELESS_BASELINE) throw new Error(`stateless guest fixed part ${p.total} chars, baseline ${STATELESS_BASELINE}; parts: ${named(p)}`)
})

// The prompt as the live loop builds it, through the fake adapter (not the helper functions): this is what the trim must shrink.
async function livePrompt(kind: 'thread' | 'stateless'): Promise<string> {
  const a = fakeAdapter({ kind })
  const fs = new Map([['/p/.claude-plugin/types/claude-code-tools/index.d.ts', TYPES]])
  const h = harness(a, { replies: [{ out: JSON.stringify({ say: '', tools: [{ name: 'Bash', input: { command: 'ls' } }] }) }], task: BRIEF, messages: MESSAGES.slice(0, -1), system: SYSTEM, toolList: tools(), fs })
  await registerAgent(h.$ as never, a, { cwd: '/w' })
  await h.spawn('b1')
  await h.step('b1')
  return String(h.runs[0].input)
}

test('live loop, thread guest: the prompt is at most 50% of the untrimmed baseline and keeps the binding text', async () => {
  const input = await livePrompt('thread')
  const fixed = input.length - BRIEF.length
  const limit = Math.floor(CODEX_BASELINE / 2)
  if (fixed > limit) throw new Error(`live thread guest fixed part ${fixed} chars, limit ${limit} (baseline ${CODEX_BASELINE})`)
  expect(input).toContain(BRIEF)
  expect(input).toContain('Contents of /home/user/work/repo/AGENTS.md')
  expect(input).toContain('In auto mode an automated check reviews tool calls')
  expect(input).toContain('Your final report is delivered through SubagentHandback')
  expect(input).toContain('Reply with exactly one JSON object')
  for (const gone of ['What the user said to the coordinator session', 'Auto-memory is shown below', 'The following deferred tools', '# Memory\nThis section explains']) expect(input).not.toContain(gone)
})

test('live loop, stateless guest: private blocks never arrive and the prompt stays at or under its baseline', async () => {
  const input = await livePrompt('stateless')
  expect(input.length - BRIEF.length).toBeLessThanOrEqual(STATELESS_BASELINE)
  for (const gone of ['What the user said to the coordinator session', 'Auto-memory is shown below', 'Codebase and user instructions', "As you answer the user's questions"]) expect(input).not.toContain(gone)
})
