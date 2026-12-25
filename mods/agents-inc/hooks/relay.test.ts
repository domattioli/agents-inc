import { expect, mock, test } from 'claude-code/testing'

const TOOL = 'mcp__agents-inc__run'
const RUN_DIR = '/work/.scratch/agents-inc-runs/20261024T000000Z-sonnet-aaaaaa'
const VERDICT = 'dispatch 20261024T000000Z-sonnet-aaaaaa sonnet green'

type On = Parameters<Parameters<typeof test>[1]>[1]
type Dollar = Parameters<Parameters<typeof test>[1]>[0]

async function start($: Dollar, on: On) {
  on('agent.register', (_$, e) => ({ value: { agent: `agents-inc:${e.name}` } }))
  on('tool.register', () => ({ value: {} }))
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
}

// Stands for the engine's process layer: dispatch announces its run dir, the follower prints one batch.
function fakeProcesses(on: On, seen: string[][]) {
  on('process.spawn', async function* (_$, e) {
    seen.push([...e.argv])
    if (e.argv.includes('dispatch')) {
      yield { stream: 'stderr', text: `agents-inc dispatch: run r1 dir ${RUN_DIR}\n` }
      yield { stream: 'stdout', text: `${VERDICT}\n` }
      return { value: { code: 0, signal: null } }
    }
    yield { stream: 'stdout', text: '[00:01] sonnet say: hello\n[00:02] sonnet tool: ls\n\n' }
    return { value: { code: 0, signal: null } }
  })
}

// Spec 038 FR-016: the relay type and its tool register only when status --all says legacy_routes (install --legacy-routes).
async function registeredAtStart($: Dollar, on: On, legacy?: boolean): Promise<string[]> {
  const registered: string[] = []
  on('agent.register', (_$, e) => {
    registered.push(`agent:${e.name}`)
    return { value: { agent: `agents-inc:${e.name}` } }
  })
  on('tool.register', (_$, e) => {
    registered.push(`tool:${e.name}`)
    return { value: {} }
  })
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 's1' }))
  on('ui.log', () => ({ value: undefined }))
  on('process.spawn', async function* (_$, e) {
    const all = e.argv.includes('--all')
    const text = all
      ? JSON.stringify(legacy === undefined ? { models: [] } : { models: [], legacy_routes: legacy })
      : JSON.stringify({ offered: true, slug: 'gpt-6-luna', reason: 'ready' })
    yield { stream: 'stdout' as const, text }
    return { value: { code: 0, signal: null } }
  })
  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
  return registered
}

test('by default session.start registers no relay agent and no run tool (FR-016)', async ($, on) => {
  expect(await registeredAtStart($, on)).toEqual(['agent:luna'])
})

test('legacy_routes false registers no relay route', async ($, on) => {
  expect(await registeredAtStart($, on, false)).toEqual(['agent:luna'])
})

test('legacy_routes true keeps the relay agent and the run tool', async ($, on) => {
  expect(await registeredAtStart($, on, true)).toEqual(['agent:luna', 'agent:relay', 'tool:run'])
})

test('a direct call from the main session is no longer refused for the missing relay', async ($, on) => {
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'gpt-9', slots: '/work/s.md' })
  expect(out.deny).not.toContain('agents-inc:relay')
  expect(out.deny).toContain('unknown model')
})

test('an unknown model is refused', async ($, on) => {
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'gpt-9', slots: '/work/s.md', agentId: 'a1' })
  expect(out.deny).toBeDefined()
})

test('a free family name is refused and lists the free slugs', async ($, on) => {
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'gemini', slots: '/work/s.md', agentId: 'a1' })
  expect(out.deny).toContain('gemini-3.8-flash')
  expect(out.deny).not.toContain('agent.sh')
})

test('a free slug reaches agents-inc dispatch --model (spec 037)', async ($, on) => {
  const seen: string[][] = []
  fakeProcesses(on, seen)
  on('fs.stat', STAT)
  on('fs.read', () => ({ value: 'delegate answer' }))
  mock.clock(on)
  mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'codestral-latest', slots: '/work/s.md', agentId: 'a1' })
  expect(out.deny).toBeUndefined()
  const d = seen.find(a => a.includes('dispatch'))
  expect(d?.[d.indexOf('--model') + 1]).toBe('codestral-latest')
})

test('a free slug with slots outside the session cwd is still refused', async ($, on) => {
  on('fs.stat', (_$, e) => ({ value: { kind: 'file', size: 0, mtimeMs: 0, isLink: false, realPath: e.path } }))
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'codestral-latest', slots: '/etc/passwd', agentId: 'a1' })
  expect(out.deny).toContain('slots must be')
  expect(out.deny).toContain('then call again. refused: slots-outside-repo (')  // spec 045 FR-008: D87 shape after the old prefix
  expect(out.deny).toContain('value: /etc/passwd fix: write it to ')
})

test('a slots path outside the session cwd is refused', async ($, on) => {
  on('fs.stat', (_$, e) => ({ value: { kind: 'file', size: 0, mtimeMs: 0, isLink: false, realPath: e.path } }))
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/etc/passwd', agentId: 'a1' })
  expect(out.deny).toBeDefined()
})

test('a cwd outside the session root is refused', async ($, on) => {
  on('fs.stat', STAT)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', cwd: '/etc', agentId: 'a1' })
  expect(out.deny).toContain('cwd must be')
})

test('a cwd inside the session root reaches dispatch --cwd (#147)', async ($, on) => {
  const seen: string[][] = []
  fakeProcesses(on, seen)
  on('fs.stat', STAT)
  on('fs.read', () => ({ value: 'delegate answer' }))
  mock.clock(on)
  mock.session(on)
  await start($, on)
  await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', cwd: '/work/repo', agentId: 'a1' })
  const d = seen.find(a => a.includes('dispatch'))
  expect(d?.[d.indexOf('--cwd') + 1]).toBe('/work/repo')
})

test('happy path: rows reach the subagent and the verdict comes back', async ($, on) => {
  const seen: string[][] = []
  fakeProcesses(on, seen)
  on('fs.stat', (_$, e) => ({ value: { kind: 'file', size: 0, mtimeMs: 0, isLink: false, realPath: e.path } }))
  on('fs.read', () => ({ value: 'delegate answer' }))
  mock.clock(on)
  const session = mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  expect(out.result).toBe(`delegate answer\n\n${VERDICT}`) // a string: the engine refuses an object
  expect(seen.some(a => a.includes('follow') && a.includes(RUN_DIR))).toBe(true)
  const notices = session.appended().map(r => JSON.stringify(r.message))
  expect(notices.some(n => n.includes('sonnet say: hello'))).toBe(true)
})

const STAT = (_$: unknown, e: { path: string }) => ({
  value: { kind: /\.(json|md)$/.test(e.path) ? 'file' : 'dir', size: 0, mtimeMs: 0, isLink: false, realPath: e.path },
})

// Claude-rung rows, as `fixtures/live-events/claude.rows.txt` renders them.
test('Claude rung: rows with the haiku label reach the subagent in order', async ($, on) => {
  on('process.spawn', async function* (_$, e) {
    if (e.argv.includes('dispatch')) {
      yield { stream: 'stderr', text: `agents-inc dispatch: run r1 dir ${RUN_DIR}\n` }
      yield { stream: 'stdout', text: `${VERDICT.replace('sonnet', 'haiku')}\n` }
    } else {
      yield { stream: 'stdout', text: '[00:02] haiku think: Check the tree first.\n[00:04] haiku tool: git status --short\n\n' }
      yield { stream: 'stdout', text: '[00:06] haiku file: agents_inc/install/dispatch.py\n\n' }
    }
    return { value: { code: 0, signal: null } }
  })
  on('fs.stat', STAT)
  on('fs.read', () => ({ value: 'report' }))
  mock.clock(on)
  const session = mock.session(on)
  await start($, on)
  await $.tool.call({ tool: TOOL, model: 'haiku', slots: '/work/s.md', agentId: 'a1' })
  const notices = session.appended().map(r => JSON.stringify(r.message))
  expect(notices.length).toBe(2)
  expect(notices[0]).toContain('haiku think')
  expect(notices[1]).toContain('haiku file')
})

test('no run-dir line: a notice says the live view is unavailable', async ($, on) => {
  on('process.spawn', async function* () {
    yield { stream: 'stdout', text: 'dispatch r1 sonnet red\n' }
    return { value: { code: 1, signal: null } }
  })
  on('process.run', () => ({ value: { exitCode: 0, stdout: '', stderr: '' } }))
  on('fs.stat', STAT)
  mock.clock(on)
  const session = mock.session(on)
  await start($, on)
  await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  const notices = session.appended().map(r => JSON.stringify(r.message))
  expect(notices.some(n => n.includes('live view unavailable'))).toBe(true)
})

test('cap: 600 notices per call, the rest are held back', async ($, on) => {
  on('process.spawn', async function* (_$, e) {
    if (e.argv.includes('dispatch')) {
      yield { stream: 'stderr', text: `agents-inc dispatch: run r1 dir ${RUN_DIR}\n` }
      yield { stream: 'stdout', text: `${VERDICT}\n` }
    } else {
      for (let i = 0; i < 650; i++) yield { stream: 'stdout', text: `[00:01] sonnet say: row ${i}\n\n` }
    }
    return { value: { code: 0, signal: null } }
  })
  on('fs.stat', STAT)
  on('fs.read', () => ({ value: 'report' }))
  mock.clock(on)
  const session = mock.session(on)
  await start($, on)
  await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  expect(session.appended().length).toBe(600)
})

test('secrets: a planted key reaches no notice and no result unless redact let it through', async ($, on) => {
  const SECRET = 'sk-testABCDEFGHIJKLMNOPQRST'
  on('process.spawn', async function* () {
    yield { stream: 'stderr', text: `boom ${SECRET}\n` }
    return { value: { code: 1, signal: null } }
  })
  on('process.run', () => ({ value: { exitCode: 0, stdout: 'boom [redacted]\n', stderr: '' } }))
  on('fs.stat', STAT)
  mock.clock(on)
  const session = mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  expect(JSON.stringify(out)).not.toContain(SECRET)
  expect(JSON.stringify(session.appended())).not.toContain(SECRET)
})

// The host makes a relative path absolute from the directory the call works in before any handler sees it, and
// the dispatch child resolves it from its own start directory. So the relay must hand the child absolute paths.
// These fakes stand for a session in /work: a path that the test host resolved from its own directory is moved there.
const RELATIVE = ['.scratch/t/slots.json', 'my slots/a b.json', 'gone.json', 'my repo', 'repo']
const fromWork = (path: string) => {
  if (path === '/work' || path.startsWith('/work/') || path.startsWith('/home/op/')) return path
  const tail = RELATIVE.find(r => path.endsWith(`/${r}`))
  return tail ? `/work/${tail}` : path
}

// Where a link in the session folder lands.
const LANDS: Record<string, string> = { '/work/alias': '/work/repo', '/work/alias.json': '/work/s.json' }

type Child = { dir: string; slots: string; cwd: string }

// Records where each dispatch child starts and which paths it is given. `folder` is the call's working directory.
async function dispatched($: Dollar, on: On, input: { slots: string; cwd?: string }, folder = '/work') {
  const children: Child[] = []
  on('process.spawn', async function* (_$, e) {
    if (e.argv.includes('dispatch')) {
      const arg = (flag: string) => String(e.argv[e.argv.indexOf(flag) + 1])
      const dir = String((e as { init?: { cwd?: string } }).init?.cwd ?? (e as { cwd?: string }).cwd)
      children.push({ dir, slots: arg('--slots'), cwd: arg('--cwd') })
    }
    return { value: { code: 0, signal: null } }
  })
  on('process.run', () => ({ value: { exitCode: 0, stdout: '', stderr: '' } }))
  on('fs.stat', (_$, e) => {
    const path = fromWork(e.path)
    if (path.endsWith('gone.json') || path.endsWith('/gone')) return { deny: 'ENOENT' }
    if (path.endsWith('locked.json')) return { deny: 'EACCES' }
    const realPath = LANDS[path] ?? path
    const kind = /\.(json|md)$/.test(realPath) ? 'file' : 'dir'
    return { value: { kind, size: 0, mtimeMs: 0, isLink: realPath !== path, realPath } }
  })
  on('session.cwd', () => ({ value: folder }))
  on('env.get', () => ({ value: '/home/op' }))
  mock.clock(on)
  mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', agentId: 'a1', ...input })
  return { out, children }
}

test('relative slots and cwd: dispatch is given the absolute paths', async ($, on) => {
  const { children } = await dispatched($, on, { slots: '.scratch/t/slots.json', cwd: 'repo' })
  expect(children).toEqual([{ dir: '/work/repo', slots: '/work/.scratch/t/slots.json', cwd: '/work/repo' }])
})

test('relative slots without cwd: dispatch is given the absolute slots path', async ($, on) => {
  const { children } = await dispatched($, on, { slots: '.scratch/t/slots.json' })
  expect(children).toEqual([{ dir: '/work', slots: '/work/.scratch/t/slots.json', cwd: '/work' }])
})

test('relative cwd with absolute slots: dispatch is given the absolute cwd', async ($, on) => {
  const { children } = await dispatched($, on, { slots: '/work/s.md', cwd: 'repo' })
  expect(children).toEqual([{ dir: '/work/repo', slots: '/work/s.md', cwd: '/work/repo' }])
})

test('absolute slots and cwd reach dispatch unchanged', async ($, on) => {
  const { children } = await dispatched($, on, { slots: '/work/s.md', cwd: '/work/repo' })
  expect(children).toEqual([{ dir: '/work/repo', slots: '/work/s.md', cwd: '/work/repo' }])
})

test('a relative path starts at the working directory of the call', async ($, on) => {
  const { children } = await dispatched($, on, { slots: '.scratch/t/slots.json' }, '/work/sub')
  expect(children[0]?.slots).toBe('/work/sub/.scratch/t/slots.json')
})

test('paths with spaces stay one argument each', async ($, on) => {
  const { children } = await dispatched($, on, { slots: 'my slots/a b.json', cwd: 'my repo' })
  expect(children).toEqual([{ dir: '/work/my repo', slots: '/work/my slots/a b.json', cwd: '/work/my repo' }])
})

test('~ is the home directory, and a path outside the session root is still refused', async ($, on) => {
  const { out, children } = await dispatched($, on, { slots: '~/s.json' })
  expect(out.deny).toContain('value: /home/op/s.json')
  expect(out.deny).toContain('slots-outside-repo')
  expect(children).toEqual([])
})

test('a slots file that does not exist is refused by name', async ($, on) => {
  const { out, children } = await dispatched($, on, { slots: 'gone.json' })
  expect(out.deny).toContain('slots file not found: /work/gone.json')
  expect(out.deny).toContain('refused: slots-unreadable')
  expect(children).toEqual([])
})

test('dispatch is given the resolved paths that were checked', async ($, on) => {
  const { children } = await dispatched($, on, { slots: 'alias.json', cwd: 'alias' })
  expect(children).toEqual([{ dir: '/work/repo', slots: '/work/s.json', cwd: '/work/repo' }])
})

test('a cwd that does not exist is refused with its value', async ($, on) => {
  const { out, children } = await dispatched($, on, { slots: '/work/s.md', cwd: 'gone' })
  expect(out.deny).toContain('cwd does not exist: /work/gone')
  expect(children).toEqual([])
})

test('a cwd that is a file is refused with its value', async ($, on) => {
  const { out, children } = await dispatched($, on, { slots: '/work/s.md', cwd: '/work/s.md' })
  expect(out.deny).toContain('cwd is not a directory: /work/s.md')
  expect(children).toEqual([])
})

test('a slots file that cannot be read is not reported as missing', async ($, on) => {
  const { out, children } = await dispatched($, on, { slots: '/work/locked.json' })
  expect(out.deny).toContain('slots file cannot be read: /work/locked.json')
  expect(out.deny).not.toContain('not found')
  expect(children).toEqual([])
})

// The host cuts the child's output where the child's write ended, so a line may span two pieces.
test('a run-dir line in two pieces: the follower and the report use the whole path', async ($, on) => {
  const seen: string[][] = []
  const line = `agents-inc dispatch: run r1 dir ${RUN_DIR}\n`
  const cut = line.indexOf('-sonnet-')
  on('process.spawn', async function* (_$, e) {
    seen.push([...e.argv])
    if (e.argv.includes('dispatch')) {
      yield { stream: 'stderr', text: line.slice(0, cut) }
      yield { stream: 'stdout', text: `${VERDICT}\n` } // the other pipe may come in between
      yield { stream: 'stderr', text: line.slice(cut) }
    }
    return { value: { code: 0, signal: null } }
  })
  on('fs.stat', STAT)
  on('fs.read', (_$, e) => ({ value: e.path === `${RUN_DIR}/stdout.md` ? 'delegate answer' : '' }))
  mock.clock(on)
  mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  expect(out.result).toBe(`delegate answer\n\n${VERDICT}`)
  expect(seen.filter(a => a.includes('follow'))).toEqual([['agents-inc', 'events', 'follow', RUN_DIR]])
})

test('a last stderr line without a newline is kept, and the redactor gets a key in two pieces as one word', async ($, on) => {
  const SECRET = 'sk-testABCDEFGHIJKLMNOPQRST'
  let input = ''
  on('process.spawn', async function* () {
    yield { stream: 'stderr', text: `boom ${SECRET.slice(0, 9)}` }
    yield { stream: 'stderr', text: `${SECRET.slice(9)}\nlast words` }
    return { value: { code: 1, signal: null } }
  })
  on('process.run', (_$, e) => {
    input = String(e.init?.stdin ?? (e as { stdin?: string }).stdin ?? '')
    return { value: { exitCode: 0, stdout: input.replaceAll(SECRET, '[redacted]'), stderr: '' } }
  })
  on('fs.stat', STAT)
  mock.clock(on)
  mock.session(on)
  await start($, on)
  const out = await $.tool.call({ tool: TOOL, model: 'sonnet', slots: '/work/s.md', agentId: 'a1' })
  expect(input).toContain(`boom ${SECRET}\nlast words`)
  expect(String(out.result)).toContain('boom [redacted]\nlast words')
})
