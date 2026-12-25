// D118: carbon, neon and hydrogen (Gemini through the Antigravity CLI `agy`, on its own Google sign-in). The step runs in
// Python (`agents-inc native step`, antigravity.host_step), which asks agy to deny its own tools and stops a run that
// reports otherwise; the host runs the tools the reply names under its own permission checks, as for the Codex types.
// No failed or unparsable run is sent again by itself (`noResend`): each send gives Google the whole conversation. agy keeps no thread here: each step sends the whole
// conversation, without the host's private session notes, and a prompt over the limit is refused, never cut.
import type { Adapter, NativeModel, Outcome } from './adapter'
import { classifyHttp, NATIVE_TIMEOUT_ENV } from './http'
import { failureText } from './loop'

const PUSH = 'You answered without running a tool the task needs. Every catalog tool is real and the host runs it for you: ' +
  'call one by naming it in "tools". A value you report must come from a tool result in this conversation, never from a guess. ' +
  'Request the tools the task needs in "tools" now. Reply with exactly one JSON object.\n'
const CONTINUE = 'Your reply says steps of the task remain. Request the tools for the remaining steps in "tools" now; report only when ' +
  'every result the report needs is in. Reply with exactly one JSON object.\n'
const ASKED = 'Your previous attempt at this step asked a question: nobody can answer. Do not ask. ' +
  'Request the catalog tools the task needs in "tools" now.\n'

// A path as one shell word, for the allow command the operator copies.
const shellWord = (s: string) => /^[A-Za-z0-9_/.:@%+=,-]+$/.test(s) ? s : `'${s.replaceAll("'", `'\\''`)}'`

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

const noRetry = (o: Outcome | null): Outcome | null => o && { ...o, retry: false }

function classify(nick: string, code: number | null, stderr: string, why: string, limitS: number): Outcome | null {
  const fail = (text: string): Outcome => ({ reply: why, failed: true, retry: false, fail: `${nick} ${text}` })
  const said = () => failureText(stderr).replace(/^.*?agents-inc native step:\s*/, '')
  if (code === 77) return fail('failed: agy took a step that is not plain text; it was stopped and the reply discarded (WB_NATIVE_OWN_TOOL)')
  if (code === 3 && stderr.includes('WB_NATIVE_NEEDS_AUTHORIZATION')) {
    if (stderr.includes('records-damaged')) return noRetry(classifyHttp(nick, code, stderr, why, limitS))
    const workspace = /"workspace":\s*("(?:[^"\\]|\\.)*")/.exec(stderr)?.[1]
    const ws = workspace ? String(JSON.parse(workspace)) : '<path>'
    return fail(`failed: needs-authorization: antigravity is not authorized for ${ws}. Nothing was sent. A ${nick} agent sends the conversation, ` +
      `including every tool result, to Google. agy also sends your global rule files (~/.gemini/AGENTS.md, GEMINI.md, config/rules) and keeps ` +
      `transcripts. Ask the operator; on a yes run \`agents-inc native allow antigravity --workspace ${shellWord(ws)}\` and start the agent again.`)
  }
  if (code === 124) return fail(`failed: timeout: ${said()}`)
  if (code === 3 || code === 78) return fail(`failed: ${said()}`)
  return noRetry(classifyHttp(nick, code, stderr, why, limitS))
}

function antigravityAdapter(nick: string, vendorName: string): Adapter {
  return {
    provider: 'antigravity',
    kind: 'stateless',
    auth: 'cli-login',
    fullCatalog: true,
    noResend: true,
    nickname: nick,
    cli: ['agents-inc', 'native', '--model', nick],
    description: slug => `General-purpose agent whose reasoning is done by ${nick} (${slug}, run through Antigravity). Sends the conversation to Google.`,
    toolHome: 'The catalog tools live in the host, not in Antigravity: the host runs each tool you name. ',
    identity: slug => `You are ${nick} (${vendorName}, model ${slug}, run through Antigravity).\n`,
    ownTools: 'Antigravity\'s own tools (run_command, read_file, write_to_file, subagents and any other) are not yours in this loop: ' +
      'never call them; a run that uses one is stopped and its reply discarded. ',
    deltaRule: '',
    pushes: { refusal: PUSH, unfinished: CONTINUE, asked: ASKED },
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
