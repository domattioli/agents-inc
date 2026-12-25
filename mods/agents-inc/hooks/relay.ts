import type { Register } from 'claude-code'

const TOOL = 'mcp__agents-inc__run'
const MODELS = ['fable', 'opus', 'sonnet', 'haiku', 'astra', 'sol', 'terra', 'luna']
// Free slugs that `agents-inc dispatch` runs since spec 037: exactly agents_inc/install/free_launch.py FREE_MODELS
// (tests/test_relay_free_models.py pins the two equal). Family names (gemini, mistral, openrouter) are not slugs.
const FREE_MODELS = [
  'gemini-3.8-flash',
  'gemini-flash-lite-latest',
  'ministral-3b-latest',
  'codestral-latest',
  'nvidia/nemotron-3.5-lightning:free',
  'nvidia/nemotron-3-ultra-550b-a55b:free',
  'nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free',
  'google/gemma-4-26b-a4b-it:free',
  'google/gemma-4-31b-it:free',
  'dots-studio/dots-3-note-preview:free',
]
const MAX_NOTICES = 600 // notices per call before the throttle (FR-018)
const MAX_DIRECT_NOTICES = 40 // main-session calls (no relay subagent): keep the transcript small
const THROTTLE_MS = 60_000
const DRAIN_MS = 3_000
const RUN_DIR_LINE = /^agents-inc dispatch: run \S+ dir (.+)$/
const VERDICT_LINE = /^dispatch \S+ \S+ \S+/

const RELAY_PROMPT =
  'Call the mcp__agents-inc__run tool once with the model and slots path you were given, and the cwd if one was given. ' +
  'Then answer with the tool text exactly, and add nothing.'

let sessionCwd = ''

const isInside = (real: string | undefined, root: string | undefined): boolean =>
  real !== undefined && root !== undefined && (real === root || real.startsWith(root.replace(/\/$/, '') + '/'))

const isAbsolute = (path: string): boolean => /^(\/|[A-Za-z]:[\\/]|\\\\)/.test(path)

// The host resolves a relative path from the directory the call works in, the dispatch child from its own start
// directory. Make each path absolute once, so the path that is checked is the path that dispatch gets.
async function absolutePath(
  $: { env: { get: (name: string) => Promise<string | undefined> }; session: { cwd: () => Promise<string> } },
  path: string,
): Promise<string> {
  if (path === '~' || path.startsWith('~/')) {
    const home = (await $.env.get('HOME')) ?? (await $.env.get('USERPROFILE'))
    return home ? home + path.slice(1) : path
  }
  if (path === '' || isAbsolute(path)) return path
  const base = await $.session.cwd().catch(() => sessionCwd)
  return `${base.replace(/[\\/]$/, '')}/${path}`
}

// Called from mod.ts: a plugin's hooks.json names one module, and a module may register session.start once.
export async function registerRelay(
  $: {
    agent: { register: (a: Record<string, unknown>) => Promise<unknown> }
    tool: { register: (t: Record<string, unknown>) => Promise<unknown> }
  },
  e: { cwd: string },
  legacyRoutes = true,
): Promise<void> {
  sessionCwd = e.cwd
  // Spec 038 FR-016: native agent types are the one route; the relay type and its tool stay only after
  // `agents-inc install --legacy-routes` (status --all reports legacy_routes).
  if (!legacyRoutes) return
  await $.agent.register({
    name: 'relay',
    description: 'Runs one agents-inc delegate and relays its live rows. Use only for agents-inc dispatch.',
    prompt: RELAY_PROMPT,
    tools: [TOOL],
    model: 'haiku',
    maxTurns: 3,
  })
  await $.tool.register({
    name: 'run',
    description: 'Run one agents-inc dispatch and stream its rows into the subagent transcript.',
    inputSchema: {
      type: 'object',
      properties: {
        model: { type: 'string' },
        slots: { type: 'string' },
        effort: { type: 'string' },
        cwd: { type: 'string', description: 'Run directory (a git repo) inside the session root. Default: the session root.' },
      },
      required: ['model', 'slots'],
    },
    isDeferred: false,
  })
}

export const register: Register = on => {

  on('tool.call', { tool: TOOL }, async ($, e, next) => {
    const agentId = e.agentId as string | undefined
    const model = String(e.model ?? '')
    const slots = await absolutePath($, String(e.slots ?? ''))
    const effort = e.effort === undefined ? undefined : String(e.effort)

    // No agentId: the main session called the tool directly (no haiku relay). Rows go to the main transcript, capped lower.
    const cap = agentId ? MAX_NOTICES : MAX_DIRECT_NOTICES
    if (!MODELS.includes(model) && !FREE_MODELS.includes(model))
      return { deny: `unknown model ${model}; use one of ${MODELS.join(' ')} or a free slug: ${FREE_MODELS.join(' ')}` }
    // Check the kind and the root on the resolved path, and give dispatch that same path: a spelling with a link or
    // `..` in it may land elsewhere when another process resolves it.
    const look = (path: string) =>
      $.fs.stat(path, { resolve: true }).catch((why: unknown) => (/ENOENT/.test(String(why)) ? ('missing' as const) : undefined))
    const short = slots.slice(0, 200)
    const slotsFix = `write it to ${sessionCwd}/.scratch/<task>/slots.json, then call again`
    const unreadable = (what: string) =>
      ({ deny: `${what}: ${short}. refused: slots-unreadable (--slots names a readable JSON object) value: ${short} fix: ${slotsFix}` })
    const slotsStat = await look(slots)
    if (slotsStat === 'missing') return unreadable('slots file not found')
    if (!slotsStat?.realPath) return unreadable('slots file cannot be read')
    if (slotsStat.kind !== 'file') return unreadable('slots is not a file')
    const slotsReal = slotsStat.realPath
    const rootReal = (await $.fs.stat(sessionCwd, { resolve: true }).catch(() => undefined))?.realPath
    if (!isInside(slotsReal, rootReal)) return { deny: `slots must be a file inside ${sessionCwd}: write it to ${sessionCwd}/.scratch/<task>/slots.json (not the scratchpad or /tmp), then call again. refused: slots-outside-repo (the slots file is inside the dispatch cwd, in a git-ignored .scratch/<task>/) value: ${short} fix: write it to ${sessionCwd}/.scratch/<task>/slots.json` }

    let runCwd = rootReal as string // isInside() above holds only with a root
    if (e.cwd !== undefined) {
      const asked = await absolutePath($, String(e.cwd))
      const value = asked.slice(0, 200)
      const cwdStat = await look(asked)
      if (cwdStat === 'missing') return { deny: `cwd does not exist: ${value}` }
      if (!cwdStat?.realPath) return { deny: `cwd cannot be read: ${value}` }
      if (cwdStat.kind !== 'dir') return { deny: `cwd is not a directory: ${value}` }
      if (!isInside(cwdStat.realPath, rootReal)) return { deny: `cwd must be a directory inside ${sessionCwd}: ${value}` }
      runCwd = cwdStat.realPath
    }

    const argv = ['agents-inc', 'dispatch', '--model', model, '--slots', slotsReal as string, '--cwd', runCwd]
    if (effort) argv.push('--effort', effort)

    let runDir: string | undefined
    let aborted = false
    let dispatchDone = false
    let followerP: Promise<void> | undefined
    let sent = 0
    let held = 0
    let lastNotice = 0
    const stderr: string[] = []
    let stdout = ''

    const notice = async (text: string) =>
      $.session
        .append({ message: { type: 'system', content: [{ type: 'text', text }] }, agentId })
        .catch(() => undefined)

    const relayBatch = async (batch: string) => {
      if (sent >= cap) {
        held++
        const now = await $.clock.now()
        if (now - lastNotice >= THROTTLE_MS) {
          lastNotice = now
          await notice(`${held} rows held back; full log at ${runDir}/events.jsonl`)
        }
        return
      }
      sent++
      await notice(batch)
    }

    const follow = async (dir: string) => {
      let buf = ''
      for await (const piece of $.process.spawn({ argv: ['agents-inc', 'events', 'follow', dir] })) {
        if (aborted) break
        if (piece.stream !== 'stdout') continue
        buf += piece.text
        let at: number
        while ((at = buf.indexOf('\n\n')) >= 0) {
          const batch = buf.slice(0, at).trim()
          buf = buf.slice(at + 2)
          if (batch) await relayBatch(batch)
        }
      }
      if (buf.trim()) await relayBatch(buf.trim())
    }

    const onAbort = () => {
      aborted = true
      if (runDir) {
        $.process.run(['agents-inc', 'dispatch', '--cancel', runDir]).catch(() => undefined)
      }
    }
    next.signal.addEventListener('abort', onAbort)

    // Whole stderr lines only: a line may span two pieces, and half a line gives a wrong run dir or hides a key from redact.
    let pending = ''
    const takeLine = (line: string) => {
      if (!line) return
      stderr.push(line)
      const m = !runDir ? RUN_DIR_LINE.exec(line) : null
      if (m) {
        runDir = m[1]
        followerP = follow(runDir).catch(() => undefined)
      }
    }

    try {
      for await (const piece of $.process.spawn({ argv, cwd: runCwd })) {
        if (aborted) break
        if (piece.stream === 'stdout') {
          stdout += piece.text
          continue
        }
        pending += piece.text
        const lines = pending.split('\n')
        pending = lines.pop() ?? ''
        lines.forEach(takeLine)
      }
      takeLine(pending)
      dispatchDone = true
    } finally {
      next.signal.removeEventListener('abort', onAbort)
    }

    if (!runDir && !aborted) await notice('live view unavailable: dispatch did not announce its run dir')
    if (followerP) await Promise.race([followerP, $.clock.sleep(DRAIN_MS)])
    aborted = aborted || dispatchDone // stops the follower loop at its next piece

    const verdict = stdout.split('\n').find(l => VERDICT_LINE.test(l))
    let text: string
    if (verdict && runDir) {
      const body = await $.fs.read(`${runDir}/stdout.md`).catch(() => '')
      text = `${typeof body === 'string' ? body : ''}\n\n${verdict}`.trim()
    } else {
      const tail = stderr.slice(-20).join('\n')
      const redacted = await $.process.run(['agents-inc', 'events', 'redact'], { stdin: `${stdout}\n${tail}` })
        .then(r => r.stdout)
        .catch(() => '[output withheld: redaction failed]')
      text = `dispatch ended without a verdict\n${redacted}`
    }
    return { result: text } // the tool's output shape is a string (T043: an object was refused)
  }).catch(($, e, next) => (next.called ? next(e) : { deny: 'agents-inc relay: its guard failed.' }))
}
