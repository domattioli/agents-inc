// D118: carbon, neon and hydrogen (Gemini through the Antigravity CLI `agy`, on its own Google sign-in). The step runs in
// Python (`agents-inc native step`, antigravity.host_step) with agy's own tools denied; the host runs every tool the reply
// names under its own permission checks, as for the Codex types. agy keeps no thread here: each step sends the whole
// conversation, without the host's private session notes, and a prompt over the limit is refused, never cut.
import type { Adapter, NativeModel, Outcome } from './adapter'
import { classifyHttp, NATIVE_TIMEOUT_ENV } from './http'
import { failureText } from './loop'

const PUSH = 'You answered without running a tool the task needs. Every catalog tool is real and the host runs it for you: ' +
  'call one by naming it in "tools". A value you report must come from a tool result in this conversation, never from a guess. ' +
  'Request the tools the task needs in "tools" now. Reply with exactly one JSON object.\n'
const CONTINUE = 'Your reply says steps of the task remain. Request the tools for the remaining steps in "tools" now; report only when ' +
  'every result the report needs is in. Reply with exactly one JSON object.\n'
const OWN_TOOL = 'Your previous attempt at this step was discarded: it used one of your own tools, or asked a question nobody can ' +
  'answer. Use none of your own tools. Name the catalog tools the task needs in "tools" now.\n'

const EFFORTS: Readonly<Record<string, readonly string[]>> = {
  carbon: ['low', 'medium', 'high'],
  neon: ['low', 'medium', 'high', 'xhigh'],
  hydrogen: ['low', 'medium', 'high', 'xhigh'],
}
// The host's level when the model has it, its highest for a higher one, medium when the host sends none.
export function agyEffort(nick: string, host?: string): string {
  const levels = EFFORTS[nick] ?? []
  if (host !== undefined && levels.includes(host)) return host
  return host === 'xhigh' || host === 'max' ? levels[levels.length - 1] ?? 'medium' : 'medium'
}

function classify(nick: string, code: number | null, stderr: string, why: string, limitS: number): Outcome | null {
  const fail = (text: string): Outcome => ({ reply: why, failed: true, retry: false, fail: `${nick} ${text}` })
  if (code === 77) return { reply: why, failed: true, asked: true, fail: `${nick} failed: agy used a tool of its own; the reply was discarded (WB_NATIVE_OWN_TOOL)` }
  if (code === 3 && stderr.includes('WB_NATIVE_NEEDS_AUTHORIZATION')) {
    if (stderr.includes('records-damaged')) return classifyHttp(nick, code, stderr, why, limitS)
    const workspace = /"workspace":\s*("(?:[^"\\]|\\.)*")/.exec(stderr)?.[1]
    const ws = workspace ? String(JSON.parse(workspace)) : '<path>'
    return fail(`failed: needs-authorization: antigravity is not authorized for ${ws}. Nothing was sent. A ${nick} agent sends the conversation, ` +
      `including every tool result, to Google. Ask the operator; on a yes run \`agents-inc native allow antigravity --workspace ${ws}\` and start the agent again.`)
  }
  if (code === 3 && /not installed|OAuth login required|Quota preflight failed/.test(stderr)) {
    return fail(`failed: ${failureText(stderr).replace(/^.*?agents-inc native step:\s*/, '')}`)
  }
  return classifyHttp(nick, code, stderr, why, limitS)
}

function antigravityAdapter(nick: string, vendorName: string): Adapter {
  return {
    provider: 'antigravity',
    kind: 'stateless',
    auth: 'cli-login',
    fullCatalog: true,
    nickname: nick,
    cli: ['agents-inc', 'native', '--model', nick],
    description: slug => `General-purpose agent whose reasoning is done by ${nick} (${slug}, run through Antigravity). Sends the conversation to Google.`,
    toolHome: 'The catalog tools live in the host, not in Antigravity: the host runs each tool you name. ',
    identity: slug => `You are ${nick} (${vendorName}, model ${slug}, run through Antigravity).\n`,
    ownTools: 'Antigravity\'s own tools (run_command, read_file, write_to_file, subagents and any other) are not yours in this loop: ' +
      'never call them; a reply that used one is discarded. ',
    deltaRule: '',
    pushes: { refusal: PUSH, unfinished: CONTINUE, asked: OWN_TOOL },
    timeoutEnv: NATIVE_TIMEOUT_ENV,
    timeoutText: s => `${nick} failed: timeout: Antigravity sent no reply within ${s} s (limit ${NATIVE_TIMEOUT_ENV})`,
    argv: (_m: NativeModel, o) => ['agents-inc', 'native', 'step', '--model', nick, '--effort', agyEffort(nick, o.effort), '--cwd', o.cwd || '.',
      ...(o.timeoutS !== null ? ['--timeout', String(o.timeoutS)] : []),
      ...(o.session && o.agent ? ['--session', o.session, '--agent', o.agent] : [])],
    rejectsTimeout: () => false,
    classify: (code, stderr, why, limitS) => classify(nick, code, stderr, why, limitS),
  }
}

export const ANTIGRAVITY_ADAPTERS: readonly Adapter[] = [
  antigravityAdapter('carbon', 'Google Gemini Carbon'),
  antigravityAdapter('neon', 'Google Gemini Neon'),
  antigravityAdapter('hydrogen', 'Google Gemini Hydrogen'),
]
