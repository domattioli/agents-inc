// Spec 038 T015: the shared step loop against a fake adapter, with no engine and no Codex. Shared by loop.test.ts and
// prompt-budget.test.ts. The hooks are captured from registerLoop through a stand-in `on` and driven with a stand-in `$`.
import type { Adapter } from './adapter'
import { registerLoop, registerLoops } from './loop'

export type Run = { out?: string; code?: number; hang?: boolean }
export type Chunk = { kind: string; [k: string]: unknown }

export const fakeAdapter = (over: Partial<Adapter> = {}): Adapter => ({
  provider: 'gemini',
  kind: 'thread',
  auth: 'cli-login',
  nickname: 'fake',
  cli: ['agents-inc', 'fake'],
  description: slug => `fake agent (${slug})`,
  toolHome: 'TOOL-HOME. ',
  identity: slug => `You are fake (${slug}).\n`,
  ownTools: 'OWN-TOOLS. ',
  deltaRule: 'DELTA-RULE. ',
  pushes: { refusal: 'PUSH-REFUSAL\n', unfinished: 'PUSH-UNFINISHED\n', asked: 'PUSH-ASKED\n' },
  timeoutEnv: 'AGENTS_INC_FAKE_STEP_TIMEOUT_S',
  timeoutText: s => `fake failed: timeout after ${s} s`,
  argv: (_m, o) => ['fake-run', '--thread', o.thread, ...(o.timeoutS !== null ? ['--timeout', String(o.timeoutS)] : [])],
  rejectsTimeout: () => false,
  classify: () => null,
  ...over,
})

export function harness(adapter: Adapter, o: { replies?: Run[]; task?: string; agents?: 'throw' | unknown[]; timeout?: boolean; also?: Adapter[]; writeDirs?: string[]; beginDirs?: string[]; tools?: boolean; maxChars?: number; messages?: unknown[]; system?: string; toolList?: { name: string; description: string; mcp?: boolean }[]; fs?: Map<string, string>; failWrite?: boolean } = {}) {
  const hooks: Record<string, (...a: unknown[]) => unknown> = {}
  const on = (event: string, a: unknown, b?: unknown) => {
    hooks[event] = (b ?? a) as (...a: unknown[]) => unknown
    return { catch: () => undefined }
  }
  const runs: { argv: string[]; input?: string }[] = []
  const verbs: string[][] = []
  const registered: unknown[] = []
  const logs: string[] = []
  const replies = [...(o.replies ?? [])]
  const files = o.fs ?? new Map<string, string>()
  const $ = {
    agent: {
      list: async () => { if (o.agents === 'throw') throw new Error('list down'); return o.agents ?? [] },
      register: async (a: unknown) => { registered.push(a) },
    },
    session: {
      messages: async () => [{ role: 'user', content: [{ type: 'text', text: o.task ?? 'Count the lines.' }] }, ...(o.messages ?? [])],
      id: async () => 's1',
    },
    // Heartbeats never fire; the step limit fires at once when the test asks for a timeout.
    clock: { now: async () => 0, sleep: (ms: number) => (o.timeout && ms >= 60_000 ? Promise.resolve() : new Promise<never>(() => {})) },
    env: { get: async () => undefined },
    tool: { list: async () => o.toolList ?? [{ name: 'Read', description: 'Reads a file.' }, { name: 'Bash', description: 'Runs a command.' }, { name: 'Write', description: 'Writes a file.' }, { name: 'Edit', description: 'Edits a file.' }, { name: 'SubagentHandback', description: 'Hand back.' }] },
    prompt: { compose: async () => ({ sections: [{ text: o.system ?? 'System.' }] }) },
    // In-memory fs (spec 048): a read of a missing path is empty, as the engine's is.
    fs: {
      read: async (p: string) => files.get(p) ?? '',
      write: async (p: string, c: string) => { if (o.failWrite) throw new Error('disk full'); files.set(p, c) },
    },
    plugin: { root: '/p' },
    ui: { log: (m: string) => { logs.push(m) } },
    process: {
      spawn: (a: { argv: string[]; input?: string }) => (async function* () {
        if (a.argv[0] === 'agents-inc') {
          verbs.push(a.argv)
          const out = a.argv[2] === 'status' ? JSON.stringify({ offered: true, slug: 'fake-1', write_dirs: o.writeDirs, tools: o.tools, max_input_chars: o.maxChars }) : a.argv[2] === 'begin' ? JSON.stringify({ snapshot: 'captured', write_dirs: o.beginDirs }) : JSON.stringify({ snapshot: 'unchanged', changed: [] })
          yield { stream: 'stdout' as const, text: out }
          return { code: 0 }
        }
        runs.push(a)
        const r = replies.shift() ?? { out: '' }
        if (r.hang) await new Promise<never>(() => {})
        if (r.out) yield { stream: 'stdout' as const, text: r.out }
        return { code: r.code ?? 0 }
      })(),
    },
  }
  if (o.also) registerLoops(on as never, [adapter, ...o.also])
  else registerLoop(on as never, adapter)
  let placeholder = 0
  const step = async (agentId: string, signal = new AbortController().signal, effort?: string | number) => {
    const next = Object.assign(function* () {
      placeholder++
      yield { kind: 'text', index: 0, text: 'placeholder' }
      return { answer: 'placeholder', toolUses: [], stopReason: 'end_turn', usage: null }
    }, { signal })
    const gen = hooks['turn.step']($, { agentId, turnId: 't1', index: 0, ...(effort !== undefined ? { effort } : {}) }, next) as AsyncGenerator<Chunk, Record<string, unknown>>
    const chunks: Chunk[] = []
    for (;;) {
      const n = await gen.next()
      if (n.done) return { chunks, result: n.value }
      chunks.push(n.value)
    }
  }
  // Returns the prompt the host would pass to the subagent (the hook may rewrite it).
  const spawn = async (agentId: string, nick = adapter.nickname, permissionMode?: string, type = `agents-inc:${nick}`) => {
    let seen = ''
    await hooks['agent.spawn']($, { subagentType: type, prompt: o.task ?? 'Count the lines.', permissionMode }, async (e: { prompt?: string }) => { seen = String(e.prompt); return { agentId } })
    return seen
  }
  return { $, hooks, files, runs, verbs, registered, logs, step, spawn, placeholderCalls: () => placeholder }
}

