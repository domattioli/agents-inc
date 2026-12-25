import type { Register } from 'claude-code'
import { type Adapter, authKnown, type Outcome, type Reply } from './adapter'

// Spec 038 slice 1: the provider-neutral step loop. One state record per adapter (stateFor); the adapter supplies the
// model-specific prompt lines, pushes, argv and exit-code mapping (contracts/step-adapter.md).
export type { Adapter, Outcome, Reply } from './adapter'

const HANDBACK = 'SubagentHandback'
const HANDBACK_ARGS = '{ message: string }'
const HANDBACK_CUE = 'call SubagentHandback('
const RESULT_CAP = 20_000
const DESC_CAP = 500
const MCP_DESC_CAP = 200
// The step timer runs on $.clock.sleep, which is monotonic: time the host spends asleep does not count, so a Mac that
// sleeps mid-step does not fail the step on time alone (macOS stress run, 2026-10-25).
// Per run: the adapter's run timeout flag (`agents-inc run --timeout`) kills the model process at the limit; this
// hook's own timer is a backstop STEP_GRACE_S later. A Codex model call stalled with no output for the whole 300 s
// limit, then the step failed (macOS, 2026-11-11; rollout 01a1cb10 stops at 14:45:01). Default 300 s; normal steps take
// 3-25 s. The adapter's timeoutEnv (AGENTS_INC_LUNA_STEP_TIMEOUT_S for luna) overrides it.
export const STEP_TIMEOUT_S = 300
const STEP_GRACE_S = 15
// A stateless guest sleeps inside `agents-inc native step` between rate-limit retries (up to 65 s, native_http.WAIT_BUDGET_S).
// `--timeout` is only the socket timeout of each request, so the sleeps are bounded by this hook timer alone: it waits
// that long extra, or a 65 s wait would be killed at limit + grace = 75 s.
export const RETRY_WAIT_S = 65
// A live "still working" line this often while a run is in flight.
const HEARTBEAT_MS = 10_000
export function stepTimeoutS(raw: string | undefined): number {
  const n = Number(raw)
  return raw !== undefined && raw.trim() !== '' && Number.isFinite(n) && n >= 5 && n <= 3600 ? Math.round(n) : STEP_TIMEOUT_S
}
const MODEL_LINE = /You are powered by the model|The exact model ID is/
// luna asked "May I run these five requested wc commands?" and "Proceed?" on later steps, after a first step that
// worked (macOS stress, 2026-11-11, tools.9 and par.4): the rule rides every prompt, the delta header included.
const NO_ASK = 'This worker cannot receive conversational answers. Carry out the authorized task without asking again; ' +
  'use the host tool permission flow when required. Respect denials and report a blocker; never bypass them.\n'
// The host's instructions carry session-start steps for the main session ("Call Skill caveman", a handoff check);
// luna asked whether to follow them instead of the task (rollout 01a1cb50-d730, 2026-11-11).
const SUBAGENT_NOTE = 'You are a subagent. Session-start steps in the instructions (a required Skill call, a handoff ' +
  'check) are for the main session: skip them unless the task asks for them.\n'
const deltaHeader = (a: Adapter) =>
  'New messages since your last reply. Same rules: reply with one JSON object {say, tools}; act on the latest messages; finish as the rules said. ' +
  a.deltaRule +
  NO_ASK
// luna sometimes reads Codex's read-only sandbox note as its own and answers that it cannot run a tool, calling none.
// luna also read Codex's filesystem note (`<permission_profile>... :root`) as "read access only to root" and handed back
// "Blocked before reading any files" with no tool run (macOS, 2026-11-11, rollout 01a1cb0e).
const REFUSAL = /(can['’]?t|cannot|unable to|not able to)\s+(run|read|inspect|execute|access|use|report|request|call|make|issue|perform)|tools?\b[^.]*\b(disabled|unavailable|not available)|permission profile|read access only|\bsandbox(ed)?\b[^.]*\b(denies|blocks|only|restrict)|^\s*blocked\b|\b(did not|didn['’]t) (read|run) (any|the)\b/im
const handbackText = (reply: Reply) =>
  [reply.say, ...reply.tools.map(t => { const m = (t.input as { message?: unknown } | null)?.message; return typeof m === 'string' ? m : '' })].join('\n')
// A refusal: the reply says it cannot run the tools, in "say" or in a hand-back message.
export const refuses = (reply: Reply | string | null): boolean =>
  reply !== null && typeof reply !== 'string' && reply.tools.every(t => t.name === HANDBACK) && REFUSAL.test(handbackText(reply))
// A first reply that runs nothing is pushed once when it refuses a tool, or when the task names a catalog tool:
// luna answered "A=0" for `wc -l a.txt` without running Bash (Docker stress run, 2026-10-24).
export function skipsTools(reply: Reply | string | null, ranTool: boolean, task = '', names: readonly string[] = []): boolean {
  if (ranTool || reply === null || typeof reply === 'string') return false
  // A hand-back alone, before a needed tool ran, counts when it refuses (run 2 above) or when the task names a catalog
  // tool: luna handed back "A=100 B=75" for `wc -l a.txt with Bash` after running only two Skill calls, the values taken
  // from a conversation it wrote itself (macOS stress, 2026-11-11, rollout 01a1cc20-74b1).
  const named = names.some(n => n !== HANDBACK && namesTool(task, n))
  if (reply.tools.length > 0) return reply.tools.every(t => t.name === HANDBACK) && (refuses(reply) || named)
  return REFUSAL.test(reply.say) || named
}
// Whether the conversation already holds a tool run that counts for skipsTools: any tool result, unless the task names
// catalog tools, in which case one of those must have been called (a Skill call from a session-start rule does not count).
export function ranTool(messages: readonly unknown[], task: string, names: readonly string[]): boolean {
  const raw = JSON.stringify(messages)
  if (!raw.includes('"tool_result"')) return false
  const named = names.filter(n => n !== HANDBACK && namesTool(task, n))
  return named.length === 0 || named.some(n => raw.includes(`"name":${JSON.stringify(n)}`))
}
// A tool name counts only mid-sentence after a lowercase word ("with Bash", "then Read") or before "tool":
// "Write one Latin sentence" names no tool.
function namesTool(task: string, name: string): boolean {
  const n = name.replace(/[^\w]/g, '\\$&')
  return new RegExp(`(?<=[a-z,;:] )${n}\\b|\\b${n} tool\\b`).test(task)
}
function withoutReminders(text: string): string {
  let out = ''
  let at = 0
  for (const s of reminderSpans(text).spans) { out += text.slice(at, s.start); at = s.end }
  return out + text.slice(at)
}
// The task text: every user text block without harness reminders, which name tools the task never asked for.
export function taskText(messages: readonly Msg[]): string {
  return messages.filter(m => m.role === 'user').flatMap(m => m.content ?? []).filter(b => b.type === 'text')
    .map(b => withoutReminders(String(b.text ?? ''))).join('\n')
}
// steps5 run 9 (2026-11-11): "Results for d.txt and e.txt have not been provided, so their counts are unavailable."
// luna ran one of five commands and answered "A=173. I haven't run the other four commands yet." (steps5, spec 028 Docker run).
// luna also said "the other four remain unrun" and "their results have not arrived".
const UNFINISHED = /\b(haven['’]?t|have not|not yet|yet to)\b[^.]*\b(run|read|done|finish|complete|execute)|\bremaining (\w+ )?(commands?|steps?)\b|\bremain(s)? (unrun|to run|undone)\b|\bunrun\b|\b(have|has) not arrived\b|\b(haven|hasn)['’]?t arrived\b|\b(have|has|had) not been (provided|returned|received|run)\b|\b(results?|counts?|values?|outputs?) (are|is|were) (still )?(unavailable|missing|pending)\b|\bnot yet (available|provided)\b|\bremaining (\w+ )?results?\b/i
export const stopsEarly = (reply: Reply | string | null): boolean =>
  reply !== null && typeof reply !== 'string' && reply.tools.length === 0 && UNFINISHED.test(reply.say)
const CORRECTION = (why: string) => `Your previous reply was rejected: ${why}. Reply with exactly one JSON object, only tools from the Tools list.\n`
const TOOL_TYPES_PATH = '.claude-plugin/types/claude-code-tools/index.d.ts'

// The slug comes from the adapter's status verb, never from a fixed string here.
const header = (a: Adapter, slug: string) =>
  'You drive an agent loop with real tools. To run a tool, name it in "tools"; the host runs it and its result arrives ' +
  'in the next step. Bash, Read and every other catalog tool work this way, so never answer that you cannot run one.\n' +
  a.toolHome +
  'Example, to run a shell command: {"say": "Listing the files.", "tools": [{"name": "Bash", "input": {"command": "ls"}}]}\n' +
  a.identity(slug) +
  a.ownTools +
  'Your reply is the JSON object itself, written as your final message text. Every tool in the catalog below is real and available: call it ' +
  'by naming it in "tools", and its result arrives in the next step. Never report a catalog tool as unavailable.\n' +
  'Report only values you read in a tool result in this conversation; never guess one. The git status and other context ' +
  'in the system prompt is a snapshot from session start and may be stale: when the task asks for a command, run it.\n' +
  'A Read result starts each line with its line number and a tab: the last of those numbers is the line count of the part ' +
  'read. To count a file\'s lines, Read it whole (no offset or limit) or run wc -l.\n' +
  'A task is done only when every step it names has run: keep requesting tools until each result the report needs is in.\n' +
  `A tool result over ${RESULT_CAP} characters is cut to its first ${RESULT_CAP}: read files about 150 lines at a time with Read offset and limit, never a whole large file, and never repeat a tool call whose result is already in the conversation.\n` +
  'Act on the latest messages; earlier ones are history.\n' + NO_ASK + SUBAGENT_NOTE +
  'Reply with exactly one JSON object and nothing else:\n' +
  '{"say": "<one short line on what you are doing now; never empty when you call a tool>", "tools": [{"name": "<tool from the catalog>", "input": {...}}]}\n' +
  'Use "tools": [] only when you have nothing to call.\n'
const HANDBACK_RULES =
  'When the task is done, call SubagentHandback with your full report.\n' +
  'Call SubagentHandback alone, in a step after you have read the results it reports; never in the same step as another tool.\n'
// A background subagent on some builds has no SubagentHandback: its last plain reply is its report.
const FINAL_RULES =
  'When the task is done, reply with your full report in "say" and "tools": []. That reply ends your run.\n' +
  'There is no SubagentHandback tool here; never call it.\n'

const AGENT_PROMPT = 'You are a general-purpose agent. Complete the task you are given, then hand your report back. ' +
  'Start steps for a guest agent: apply caveman ultra wording to your chat replies, skip any session-resume or session-start script, and start the task at once. Decide routine choices yourself and proceed; nobody can answer a question. A target file that does not exist yet is not a blocker when the task is to create it: write it.'

// Ungrounded values (steps5 runs 7 and 10, 2026-11-11): luna handed back "A=173 B=95 C=41 D=7 E=2" after four Bash steps, and
// "C=208 D=64 E=127" after two, numbers no tool produced. In a hand-back, a KEY=<number> or KEY: <number> whose number is in
// no tool result and not in the task text is ungrounded. Only checked once the conversation holds a tool result.
const KEYED_NUMBER = /\b([A-Za-z][A-Za-z0-9_]*)\s*[=:]\s*(-?\d+(?:\.\d+)?)(?![\d.]*\d)/g
export function ungroundedValues(reply: Reply | string | null, messages: readonly Msg[], task: string): string[] {
  if (reply === null || typeof reply === 'string' || !reply.tools.every(t => t.name === HANDBACK)) return []
  const text = handbackText(reply)
  if (text.trim() === '') return []
  const results = messages.flatMap(m => m.content ?? []).filter(b => b.type === 'tool_result')
  if (results.length === 0) return []
  const known = `${results.map(b => resultText(b.content)).join('\n')}\n${task}`
  const bad: string[] = []
  for (const m of text.matchAll(KEYED_NUMBER)) {
    const n = m[2].replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    if (!new RegExp(`(?<![\\d.])${n}(?![\\d])`).test(known) && !bad.includes(`${m[1]}=${m[2]}`)) bad.push(`${m[1]}=${m[2]}`)
  }
  return bad
}
const ungroundedPush = (pairs: readonly string[]) =>
  `Your report gives ${pairs.join(', ')}, but no tool result in this conversation contains ${pairs.length > 1 ? 'those values' : 'that value'}. ` +
  'A reported value must come from a tool result in this conversation, never from a guess. Run the missing tool calls now: name them in "tools". ' +
  'Reply with exactly one JSON object.\n'
// Admitted gap (steps5 run 5, 2026-11-11): luna ran one wc -l and handed back "A=173 ... Results for b.txt through e.txt were not
// included in the messages available to me; their counts remain unverified." The value was grounded, so nothing else fired.
// A hand-back that says a result is not obtained gets one push. Cue: a result noun followed, in the same clause, by a
// not-obtained phrase, or the word "unverified". Guard: when the task has countable KEY=<n> tokens and the hand-back gives
// a grounded value for every one, whatever it says stands.
const NOUN = '(?:results?|counts?|outputs?|values?|files?)'
const GAP = new RegExp(`\\b${NOUN}\\b[^\\n;]{0,80}?\\b(?:not (?:included|provided|available|obtained)|unavailable)\\b|\\bunverified\\b`, 'i')
const TASK_KEY = /\b([A-Za-z][A-Za-z0-9_]*)=<n>/g
export function admitsGap(reply: Reply | string | null, messages: readonly Msg[], task: string): boolean {
  if (reply === null || typeof reply === 'string' || !reply.tools.every(t => t.name === HANDBACK)) return false
  const text = handbackText(reply)
  if (text.trim() === '' || !GAP.test(text)) return false
  const keys = [...new Set([...task.matchAll(TASK_KEY)].map(m => m[1]))]
  if (keys.length === 0) return true
  const bad = ungroundedValues(reply, messages, task).map(p => p.split('=')[0])
  const given = new Set([...text.matchAll(KEYED_NUMBER)].map(m => m[1]))
  return !keys.every(k => given.has(k) && !bad.includes(k))
}
const GAP_PUSH = 'You said some results are missing. Run the missing tool calls now, then hand back. Reply with exactly one JSON object.\n'
type Block = { type: string; [field: string]: unknown }
export type Msg = { role: 'user' | 'assistant'; content: Block[] }
type Tool = { name: string; description: string; mcp?: boolean }
type Thinking = { kind: 'thinking'; index: number; text: string }
type Usage = { input_tokens: number; cached_input_tokens: number; output_tokens: number }
type Cli = {
  process: { spawn: (a: { argv: string[]; cwd?: string; input?: string }) => AsyncGenerator<{ stream: 'stdout' | 'stderr'; text: string }, { code: number | null }> }
  ui: { log: (message: string, options: { to: 'debug' }) => unknown }
  session: { id: () => unknown }
}
export type Status = { offered: boolean; slug: string; reason?: string; write_dirs?: string[]; tools?: boolean; max_input_chars?: number }
type Ran = { outcome: 'done' | 'failed' | 'quota-paused' | 'aborted'; usage: Usage }
// Per subagent: the thread file it keeps, whether a run has used it, and how many api messages the model has seen.
type RestartReason = 'compaction' | 'failed-step' | 'refusal' | 'thread-missing'
type AgentState = {
  n: number; used: boolean; sent: number
  // Spec 048 handle record, persisted per session in handles.json.
  provider: string; nickname: string; slug: string | null
  charsSent: number; state: 'live' | 'retired'; restarts: number; lastRestartReason: RestartReason | null
  history: string[]; opened: Set<string>; fingerprint: string; fingerprintLen: number; fingerprintChanged: boolean; threadTotal: Usage | null
}
const CEILING = 800000 // characters sent to one thread, every guest (spec 048 FR-006)
const ZERO: Usage = { input_tokens: 0, cached_input_tokens: 0, output_tokens: 0 }
let toolTypes: string | undefined // text of the engine-written built-in tool argument types, read once

type TurnUsageOut = {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
  model: string
}

// The system prompt names a placeholder Claude model; luna is not that model, so those lines go.
// The harness's commit-attribution reminder names a Claude model to credit; luna read it as its own identity (2026-11-07).
// The host's closing tag repeats the opening tag's attributes: `<system-reminder id="x">...</system-reminder id="x">`.
const ATTRIBUTION = /<system-reminder((?:\s[^<>]*)?)>\s*Attribution for git commits[\s\S]*?<\/system-reminder\1>/g
const stripModelLines = (text: string) =>
  text.replace(ATTRIBUTION, '').split('\n').filter(l => !MODEL_LINE.test(l)).join('\n')

// The harness's skill-listing reminder, cut to the skill names: luna can still call Skill by name, without ~25k chars
// of descriptions in every fresh prompt.
const SKILL_LIST = /(<system-reminder((?:\s[^<>]*)?)>\nThe following skills are available for use with the Skill tool:\n)([\s\S]*?)(<\/system-reminder\2>)/
export const trimSkillList = (text: string) =>
  text.replace(SKILL_LIST, (_, head: string, _attrs: string, body: string, tail: string) => {
    const names = body.split('\n').map(l => /^- (\S+?)(?::\s|$)/.exec(l)?.[1]).filter(Boolean)
    return names.length === 0 ? `${head}${body}${tail}` : `${head}${names.join(', ')}\n${tail}` // a list already cut to names stays
  })

const safe = (s: string) => s.replace(/[^\w.-]/g, '_')
// AGENTS_INC_LUNA_DEBUG for luna.
const debugOn = (nick: string) =>
  (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env?.[`AGENTS_INC_${nick.toUpperCase()}_DEBUG`] === '1'

const cap = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}\n[truncated ${s.length - n} chars]` : s)
// #187: a tool result is cut to its head; the model is told so, and how to read the rest in pieces that fit.
export const capResult = (s: string, n = RESULT_CAP) =>
  s.length > n ? `${s.slice(0, n)}\n[truncated ${s.length - n} chars: this result was cut at ${n} chars, head only. Read about 150 lines at a time with offset and limit, or narrow with grep, to see the rest.]` : s

// A field's `/** doc */` cut to its first sentence and FIELD_DOC_CAP chars; the field itself stays.
const FIELD_DOC_CAP = 160
const shortDoc = (line: string) =>
  line.replace(/\/\*\* (.*?) \*\//, (_, doc: string) => { const first = doc.split(/(?<=[.!?])\s/)[0]; return `/** ${first.length > FIELD_DOC_CAP ? `${first.slice(0, FIELD_DOC_CAP)}…` : first} */` })

// The stderr lines that explain a failed run: Codex's MCP start-up noise and the streamed progress lines left out.
const NOISE = /rmcp::|^agents-inc run: (event|usage|record|tools) /
export const failureText = (stderr: string) =>
  stderr.split('\n').filter(l => l.trim() && !NOISE.test(l)).join('\n').slice(-600) || '(no other stderr)'

// The `Name: {...}` block of one tool in the BuiltinToolInputs interface; '' when the tool has none.
export function argBlock(types: string, name: string): string {
  const lines = types.split('\n')
  const start = lines.findIndex(l => l.startsWith(`    ${name}: {`))
  if (start < 0) return ''
  if (lines[start].trimEnd().endsWith('{}')) return lines[start].trim()
  const end = lines.findIndex((l, i) => i > start && l === '    }')
  return end < 0 ? '' : lines.slice(start, end + 1).map(l => shortDoc(l.slice(4))).join('\n')
}

// The tools a stateless guest agent is offered: the core file and shell tools. A real session lists 70+ tools (MCP,
// deferred, orchestration); sent whole they pushed the first step of a codestral agent over its prompt cap (2026-11-11).
// SubagentHandback is added by the caller, not listed here.
export const GUEST_TOOLS: readonly string[] = ['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'NotebookEdit']
export const guestTools = (tools: readonly Tool[]): Tool[] => tools.filter(t => !t.mcp && GUEST_TOOLS.includes(t.name))

// The tools a thread guest (Codex) gets in full: the core file and shell tools, the tools the brief names and the tools
// whose full entry was already sent (spec 053 A11). The rest are listed by name. ToolSearch is left out: a guest cannot
// load a deferred tool, so the deferred tools are out of reach.
export const CORE_FULL: readonly string[] = ['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'Skill', HANDBACK]
const escapeName = (name: string) => name.replace(/[^\w]/g, '\\$&')
// Exact name match anywhere in the brief, including a line-initial name and an `mcp__` name.
const briefNames = (brief: string, name: string) => new RegExp(`(?<![\\w-])${escapeName(name)}(?![\\w-])`).test(brief)
export const fullTools = (tools: readonly Tool[], brief: string, opened: ReadonlySet<string> = new Set()): Set<string> =>
  new Set(tools.filter(t => CORE_FULL.includes(t.name) || opened.has(t.name) || briefNames(brief, t.name)).map(t => t.name))

// `full`: the names that get a full entry; the others are listed by name. Absent: every tool gets a full entry.
export function catalog(tools: readonly Tool[], types: string, hand = true, full?: ReadonlySet<string>): string {
  const shown = full ? tools.filter(t => full.has(t.name) && t.name !== HANDBACK) : tools
  const entries = shown.map(t => {
    const block = argBlock(types, t.name)
    const description = t.mcp ? cap(t.description.split(/(?<=[.!?])\s/)[0], MCP_DESC_CAP) : cap(t.description, DESC_CAP)
    return `- ${t.name}: ${description}${block ? `\n  Arguments:\n${block.replace(/^/gm, '  ')}` : ''}`
  })
  if (hand) entries.push(`- ${HANDBACK}: Deliver your final report and end your run.\n  Arguments: ${HANDBACK_ARGS}`)
  const rest = full ? tools.filter(t => !full.has(t.name) && t.name !== HANDBACK).map(t => t.name) : []
  if (rest.length > 0) entries.push(`- Also available, names only. The first call of one is held and its full entry is sent before it runs: ${rest.join(', ')}`)
  return entries.join('\n')
}

function resultText(content: unknown): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return content === undefined ? '' : JSON.stringify(content)
  return content.map(b => (b && typeof b === 'object' && typeof (b as Block).text === 'string' ? (b as Block).text : `[${(b as Block)?.type ?? 'block'}]`)).join('\n')
}

// The caller's declaration that a dispatch needs Bash: a line `NEEDS_BASH: yes` in the brief (no declaration: no Bash needed).
export const declaresBash = (brief: string): boolean => /^\s*NEEDS[_ ]BASH:\s*(yes|true)\b/im.test(brief)

const CLAUDE_FOR = 'terra, carbon, neon and hydrogen to sonnet, sol and astra to opus, luna to haiku'

// Auto mode cannot review a guest agent's Bash calls, so the host refuses them; the first refusal in the latest tool-result turn
// ends the run: a retry gets the same refusal. A user message with no tool result resets.
export function noVerdict(messages: readonly Msg[]): string | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i]
    if (message.role !== 'user') continue
    const results = (message.content ?? []).filter(b => b.type === 'tool_result')
    if (results.length === 0) return null
    const latest = results.find(b => b.is_error === true && /^\s*The server-side auto mode classifier gave no verdict/i.test(resultText(b.content)))
    if (!latest) return null
    const call = messages.flatMap(m => m.content ?? []).find(b => b.type === 'tool_use' && b.id === latest.tool_use_id)
    const name = typeof call?.name === 'string' ? call.name : 'tool'
    return `the host refused this agent's ${name} call ("${resultText(latest.content).slice(0, 200)}"). Auto mode cannot review a Codex or free-model agent's Bash calls, so the host refuses them. This is how auto mode works, not an outage, and a retry or an allow rule gets the same refusal. Write and Edit inside the session's working directories work. Send work that needs Bash to a Claude agent (${CLAUDE_FOR}) or run without auto mode.`
  }
  return null
}

// Circuit breaker (agents_inc/install/no_verdict.py): Write/Edit calls whose result was a no-verdict refusal keep their
// path and content, so the hand-back can carry the work the host never let land. Capped at SALVAGE_CAP bytes in total.
export const SALVAGE_CAP = 20 * 1024
const utf8 = new TextEncoder() // a hooks module has no Node, so no `Buffer`
const byteLength = (text: string) => utf8.encode(text).length
// The longest start of `text` that fits in `room` UTF-8 bytes. It counts whole characters, so the cut never leaves half of one.
function headBytes(text: string, room: number): string {
  let end = 0
  let used = 0
  for (const char of text) {
    used += byteLength(char)
    if (used > room) break
    end += char.length
  }
  return text.slice(0, end)
}
const NO_VERDICT_RE = /^\s*The server-side auto mode classifier gave no verdict/i
export function salvage(messages: readonly Msg[]): string {
  const refused = new Set<unknown>()
  for (const m of messages) {
    if (m.role !== 'user') continue
    for (const b of m.content ?? []) if (b.type === 'tool_result' && b.is_error === true && NO_VERDICT_RE.test(resultText(b.content))) refused.add(b.tool_use_id)
  }
  const out = ['SALVAGE (Write/Edit calls that got no verdict; review, then land them):']
  let used = 0
  for (const b of messages.flatMap(m => m.content ?? [])) {
    if (b.type !== 'tool_use' || (b.name !== 'Write' && b.name !== 'Edit') || !refused.has(b.id)) continue
    const input = (b.input ?? {}) as Record<string, unknown>
    const file = String(input.file_path ?? input.path ?? '')
    const body = String(input.content ?? input.new_string ?? '')
    const head = `--- ${file}\n`
    const room = SALVAGE_CAP - used - byteLength(head)
    if (room <= 0) { out.push('--- (further files dropped: 20 KB cap)'); break }
    const size = byteLength(body)
    if (size > room) { out.push(`${head}${headBytes(body, room)}\n[truncated at 20 KB cap]`); used = SALVAGE_CAP; continue }
    out.push(head + body)
    used += byteLength(head) + size
  }
  return out.length > 1 ? out.join('\n') : ''
}

// Every message in order, every block kept: text as written, calls as name + JSON, results capped.
export function render(messages: readonly Msg[]): string {
  const out: string[] = []
  const toolNames = new Map<unknown, string>()
  const toolInputs = new Map<unknown, Record<string, unknown>>()
  for (const m of messages) {
    for (const b of m.content ?? []) {
      if (b.type === 'text') out.push(`${m.role}: ${trimSkillList(stripModelLines(String(b.text ?? '')))}`)
      else if (b.type === 'tool_use') {
        toolNames.set(b.id, String(b.name))
        toolInputs.set(b.id, (b.input ?? {}) as Record<string, unknown>)
        out.push(`assistant tool call: ${String(b.name)} ${JSON.stringify(b.input ?? {})}`)
      } else if (b.type === 'tool_result') {
        let text = resultText(b.content)
        // Read numbers the empty line after a file's final newline: luna counted 96 lines in a 95-line file.
        // The harness may append reminders after the file text, so the empty line is found before them.
        if (toolNames.get(b.tool_use_id) === 'Read') text = text.replace(/\n[ \t]*\d+\t?[ \t]*(?=(\n*<system-reminder(?:\s[^<>]*)?>[\s\S]*)?$)/, '')
        // luna read b.txt with offset or limit and reported the last line number shown as the file's line count
        // (B=1, B=50, B=60 for a 95-line file; spec 028 Docker runs), so a partial Read says it is partial.
        const input = toolInputs.get(b.tool_use_id) ?? {}
        if (toolNames.get(b.tool_use_id) === 'Read' && (input.offset !== undefined || input.limit !== undefined)) {
          text += `\n[partial Read (offset ${input.offset ?? 'none'}, limit ${input.limit ?? 'none'}): these lines are part of the file; the last line number is not the file's line count]`
        }
        out.push(`tool result${b.is_error ? ' (error)' : ''}: ${capResult(text)}`)
      }
      else out.push(`${m.role}: [${b.type}]`)
    }
  }
  return out.join('\n')
}

// ---- Reminder scanner (spec 053). One forward pass finds every reminder span in a text; the host's closing tag repeats
// the opening tag's attributes (`<system-reminder id="x">...</system-reminder id="x">`), so a closer only ends a span
// with the same attributes and a bare closing tag quoted inside an id'd block is text. Linear in the text length: the
// closers are indexed once, and every search for `>` or `<` only moves forward. Text outside a span is never touched.
type Span = { start: number; end: number; attrs: string; bodyStart: number; bodyEnd: number }
const OPEN_TAG = '<system-reminder'
const CLOSE_TAG = '</system-reminder'
function scanTags(text: string, from: number, tag: string, next: (at: number, attrs: string, end: number) => void) {
  let gt = -2
  let lt = -2
  const nextGt = (at: number) => (gt === -1 || gt >= at ? gt : (gt = text.indexOf('>', at)))
  const nextLt = (at: number) => (lt === -1 || lt >= at ? lt : (lt = text.indexOf('<', at)))
  for (let i = text.indexOf(tag, from); i >= 0; i = text.indexOf(tag, i + tag.length)) {
    const at = i + tag.length
    const c = text[at]
    if (c === '>') { next(i, '', at + 1); continue }
    if (c === undefined || !/\s/.test(c)) continue
    const end = nextGt(at)
    if (end < 0) break // no `>` anywhere after: no later tag can close either
    const stop = nextLt(at)
    if (stop >= 0 && stop < end) continue
    next(i, text.slice(at, end), end + 1)
  }
}
type Stray = { pos: number; end: number; attrs: string }
export function reminderSpans(text: string): { spans: Span[]; strays: Stray[] } {
  const closers = new Map<string, { pos: number; end: number }[]>()
  const all: Stray[] = []
  scanTags(text, 0, CLOSE_TAG, (pos, attrs, end) => {
    const c = { pos, end }
    all.push({ pos, end, attrs })
    const list = closers.get(attrs)
    if (list) list.push(c)
    else closers.set(attrs, [c])
  })
  const at = new Map<string, number>()
  const spans: Span[] = []
  let resume = 0
  scanTags(text, 0, OPEN_TAG, (start, attrs, bodyStart) => {
    if (start < resume) return
    const list = closers.get(attrs)
    if (!list) return
    let k = at.get(attrs) ?? 0
    while (k < list.length && list[k].pos < bodyStart) k++
    at.set(attrs, k)
    if (k >= list.length) return
    spans.push({ start, end: list[k].end, attrs, bodyStart, bodyEnd: list[k].pos })
    resume = list[k].end
  })
  // Stray closers: not the end of a span and not inside one (both lists are in text order).
  const strays: Stray[] = []
  let j = 0
  for (const c of all) {
    while (j < spans.length && spans[j].end <= c.pos) j++
    if (!(j < spans.length && c.pos >= spans[j].start)) strays.push(c)
  }
  return { spans, strays }
}

// ---- Known host sections. A sentence head is the host's own opening sentence. A real heading is a markdown heading
// followed by the start of its known next line, so a heading inside user text or a memory index does not end a section.
const COORDINATOR_HEADS = [
  'What the user said to the coordinator session that started this agent',
  'Background recorded in the coordinator session that started this agent',
]
const SANDBOX_HEAD = '## Bash command sandbox'
const SKILLS_HEAD = 'The following skills are available for use with the Skill tool:'
const DEFERRED_HEAD = 'The following deferred tools are now available via ToolSearch.'
const MEMORY_HEAD = 'Auto-memory is shown below.'
const INSTRUCTIONS_HEAD = 'Codebase and user instructions are shown below.'
const CONTEXT_HEAD = "As you answer the user's questions, you can use the following context"
const FINAL_HEAD = 'Your final report is delivered through'
// After a compaction the host re-sends the instruction files under this sentence.
const COMPACT_HEAD = 'Instruction files were re-read after the conversation was compacted'
const REAL_HEADINGS: readonly (readonly [string, string])[] = [
  ['## Auto mode rules', 'In auto mode an automated check reviews tool calls'],
  ['# Environment', 'You have been invoked in the following environment'],
  [SANDBOX_HEAD, 'By default, Bash commands run inside an OS-level sandbox'],
]
const PUBLIC_REAL = [REAL_HEADINGS[0][0], REAL_HEADINGS[1][0]]
const SENTENCE_HEADS = [...COORDINATOR_HEADS, SKILLS_HEAD, DEFERRED_HEAD, MEMORY_HEAD, INSTRUCTIONS_HEAD, COMPACT_HEAD, CONTEXT_HEAD, FINAL_HEAD]
// What belongs to the operator or the main session: never sent to a free provider.
const PRIVATE_HEADS = [...COORDINATOR_HEADS, MEMORY_HEAD, INSTRUCTIONS_HEAD, COMPACT_HEAD, CONTEXT_HEAD]
const startsWithAny = (line: string, heads: readonly string[]) => heads.some(h => line.startsWith(h))
const realHeading = (lines: readonly string[], i: number) => REAL_HEADINGS.some(([h, n]) => lines[i].startsWith(h) && (lines[i + 1] ?? '').startsWith(n))
const isStrong = (lines: readonly string[], i: number) => startsWithAny(lines[i], SENTENCE_HEADS) || realHeading(lines, i)
const isContentsLine = (line: string) => /^Contents of \S/.test(line)
const hasPrivateHead = (body: string) => body.split('\n').some(l => startsWithAny(l, PRIVATE_HEADS))
const splitLines = (body: string) => body.split(/(?<=\n)/)

// A span with a private head keeps only its sections that start at a public head (auto-mode rules, environment,
// final-report delivery); everything else in it goes, unknown text too. A section ends at the next strong head.
function publicSections(body: string): string {
  const lines = splitLines(body)
  const out: string[] = []
  let keep = false
  lines.forEach((line, i) => {
    if (isStrong(lines, i) || isContentsLine(line)) keep = (startsWithAny(line, PUBLIC_REAL) && realHeading(lines, i)) || line.startsWith(FINAL_HEAD)
    if (keep) out.push(line)
  })
  return out.join('')
}

// Stateless guests send the whole conversation to a third-party provider on every step. Allow-list: every reminder span
// keeps only its sections that start at a public head (auto-mode rules, environment, final-report delivery); the rest of
// the span goes, unknown text too, and a span with no public section goes whole. The host has envelopes this code does
// not list (the compaction re-read is one), so nothing is kept for being unknown. Text outside spans stays.
// A quoted closing tag can end a span without attributes early: only such a span can reach a later closing tag
// without attributes, and the text up to it then goes too. A span that found its own closing tag with an id never extends.
export const REMOVED_NOTE = '[host note removed]'
export function filterStateless(text: string, note = '', onDrop?: (firstLine: string) => void): string {
  const { spans, strays } = reminderSpans(text)
  if (spans.length === 0) return text
  const bare = strays.filter(c => c.attrs === '')
  // A brief can quote the tag as text and we cannot tell who wrote it: with text around, the model sees that something is missing.
  const mark = note || (withoutReminders(text).trim() !== '' ? REMOVED_NOTE : '')
  let k = 0
  let out = ''
  let at = 0
  for (const s of spans) {
    if (s.start < at) continue
    const body = text.slice(s.bodyStart, s.bodyEnd)
    const kept = publicSections(body)
    out += text.slice(at, s.start)
    if (kept.trim() === '') {
      out += mark
      onDrop?.(body.split('\n').find(l => l.trim() !== '')?.trim() ?? '')
    } else out += `<system-reminder${s.attrs}>${kept}</system-reminder${s.attrs}>`
    at = s.end
    if (s.attrs === '' && hasPrivateHead(body)) {
      while (k < bare.length && bare[k].pos < s.end) k++
      if (k < bare.length) at = bare[k].end
    }
  }
  return out + text.slice(at)
}
export const isNoiseReminder = (text: unknown): boolean => typeof text === 'string' && filterStateless(text) !== text
// Tool results can carry reminders too (a file the guest read can hold the tag as text): a dropped span leaves a note there.
const filterResult = (content: unknown, onDrop?: (l: string) => void): unknown => {
  if (typeof content === 'string') return filterStateless(content, REMOVED_NOTE, onDrop)
  if (!Array.isArray(content)) return content
  return content.map(c => (c && typeof c === 'object' && (c as Block).type === 'text' && typeof (c as Block).text === 'string' ? { ...c, text: filterStateless((c as Block).text as string, REMOVED_NOTE, onDrop) } : c))
}
export function dropNoiseReminders(messages: readonly Msg[], onDrop?: (firstLine: string) => void): Msg[] {
  try {
    const clean = (b: Block): Block | null => {
      if (b.type === 'text' && typeof b.text === 'string') {
        const text = filterStateless(b.text, '', onDrop)
        return text === b.text ? b : text.trim() === '' ? null : { ...b, text }
      }
      if (b.type === 'tool_result') {
        const content = filterResult(b.content, onDrop)
        return JSON.stringify(content) === JSON.stringify(b.content) ? b : { ...b, content }
      }
      return b
    }
    return messages.map(m => ({ ...m, content: (m.content ?? []).map(clean).filter((b): b is Block => b !== null) }))
      .filter((m, i) => m.content.length > 0 || (messages[i].content ?? []).length === 0)
  } catch {
    return Array.isArray(messages) ? [...messages] : [] // removal never fails a step
  }
}

// Thread guests (Codex, spec 053 A7 to A9). The thread is the operator's own provider, so the instruction files stay as
// text, but what belongs to the main session only does not go: the coordinator history, the memory index, the deferred
// tool list, the long Bash sandbox note. Work is done on sections inside one system reminder, because the host can merge
// several into one block and the tag can carry attributes. A section starts at a host sentence or a real heading and ends
// at the next one (a markdown heading also ends a note, a list or a sandbox text, but not an instruction file, a user
// message or a memory index, which have headings of their own). Text under anything unknown is kept.
const SANDBOX_STUB = `${SANDBOX_HEAD}\nBash runs in a host sandbox. Stay inside its file and network boundary, never try to bypass it, and keep temporary files in $TMPDIR.\n`
export const FILE_CAP = 12_000

// One instruction-files section: the text of every file, FILE_CAP characters per file, the memory index left out. No
// repository lookup and no git call. A cut file ends with a line that orders the guest to read the rest.
export function instructionFiles(text: string): string {
  const header = /^Contents of (.+?)(?: \(([^\n]*)\))?:?[ \t]*$/gm
  const marks = [...text.matchAll(header)]
  if (marks.length === 0) return text
  const parts = [text.slice(0, marks[0].index)]
  marks.forEach((m, i) => {
    const body = text.slice(m.index + m[0].length, marks[i + 1]?.index ?? text.length)
    const memory = /auto-memory/i.test(m[2] ?? '') || /(^|\/)MEMORY\.md$/.test(m[1])
    if (memory) return
    const kept = body.length > FILE_CAP
      ? `${body.slice(0, FILE_CAP)}\n[Cut after ${FILE_CAP} characters. Before any work, read the rest of this file at ${m[1]}; if you cannot, report a blocker and stop.]\n`
      : body
    parts.push(m[0] + kept)
  })
  return parts.join('')
}

const skillNames = (section: string) => {
  const [head, ...lines] = section.split('\n')
  const names = lines.map(l => /^- (\S+?)(?::\s|$)/.exec(l)?.[1]).filter(Boolean)
  return names.length === 0 ? section : `${head}\n${names.join(', ')}\n` // a list already cut to names stays
}

function trimBody(body: string): string {
  const lines = splitLines(body)
  const out: string[] = []
  // A span that starts straight at a `Contents of <path>` line is instruction text too.
  let mode: 'stub' | 'skills' | 'instructions' | 'drop' | 'hard' | 'keep' = isContentsLine(body.trimStart()) ? 'instructions' : 'keep'
  let section: string[] = []
  const flush = () => {
    const text = section.join('')
    if (mode === 'stub') out.push(SANDBOX_STUB)
    else if (mode === 'skills') out.push(skillNames(text))
    else if (mode === 'instructions') out.push(instructionFiles(text))
    else if (mode === 'keep') out.push(text)
    section = []
  }
  lines.forEach((line, i) => {
    const weak = /^#{1,6} /.test(line) && (mode === 'stub' || mode === 'skills' || mode === 'drop')
    if (isStrong(lines, i) || weak) {
      flush()
      mode = line.startsWith(SANDBOX_HEAD) && realHeading(lines, i) ? 'stub' : line.startsWith(SKILLS_HEAD) ? 'skills'
        : startsWithAny(line, [INSTRUCTIONS_HEAD, COMPACT_HEAD]) ? 'instructions'
        : startsWithAny(line, [...COORDINATOR_HEADS, MEMORY_HEAD]) ? 'hard' // only a strong head ends these: user text and the memory index have headings of their own
        : line.startsWith(DEFERRED_HEAD) ? 'drop' : 'keep'
    }
    section.push(line)
  })
  flush()
  return out.join('')
}

// The messages a thread guest is sent. The count of messages and the order stay; a block that held only dropped
// sections goes. Never throws: on a bad input the messages pass unchanged.
export function trimReminders(messages: readonly Msg[]): Msg[] {
  try {
    const trimText = (src: string): string => {
      let text = ''
      let at = 0
      for (const s of reminderSpans(src).spans) {
        const trimmed = trimBody(src.slice(s.bodyStart, s.bodyEnd))
        text += src.slice(at, s.start) + (trimmed.trim() === '' ? '' : `<system-reminder${s.attrs}>${trimmed}</system-reminder${s.attrs}>`)
        at = s.end
      }
      return text + src.slice(at)
    }
    // A host reminder can ride inside a tool result (a Read of 5 lines came back with about 20k chars of agent list, MCP
    // notes and skills list). The result block stays, even when emptied: its call needs an answer.
    const trimResult = (content: unknown): unknown => {
      if (typeof content === 'string') return trimText(content)
      if (!Array.isArray(content)) return content
      return content.map(c => (c && typeof c === 'object' && (c as Block).type === 'text' && typeof (c as Block).text === 'string' ? { ...c, text: trimText((c as Block).text as string) } : c))
    }
    const trimBlock = (b: Block): Block | null => {
      if (b.type === 'tool_result') {
        const content = trimResult(b.content)
        return JSON.stringify(content) === JSON.stringify(b.content) ? b : { ...b, content }
      }
      if (b.type !== 'text' || typeof b.text !== 'string') return b
      const src = b.text
      const text = trimText(src)
      return text.trim() === '' && src.trim() !== '' ? null : { ...b, text }
    }
    return messages.map(m => ({ ...m, content: (m.content ?? []).map(trimBlock).filter((b): b is Block => b !== null) }))
      .filter((m, i) => m.content.length > 0 || (messages[i].content ?? []).length === 0)
  } catch {
    return Array.isArray(messages) ? [...messages] : []
  }
}

// The system prompt's "# Memory" section (how to write memory files, with the memory directory) is of no use to a guest
// and holds a host path. Cut from its heading to the next top-level heading; no heading, no change.
export function dropMemorySection(system: string): string {
  try {
    return system.replace(/^# Memory\n[\s\S]*?(?=^# |(?![\s\S]))/m, '')
  } catch {
    return system
  }
}

// A chat-only model (failed tool probe, D76 condition 4) is never told to use tools.
const chatHeader = (a: Adapter, slug: string) =>
  a.identity(slug) +
  'You have no tools: nothing in this conversation can be run, read or written by you. Answer from the conversation alone and never ask for a tool.\n' +
  NO_ASK + SUBAGENT_NOTE +
  'Reply with exactly one JSON object and nothing else: {"say": "<your answer>", "tools": []}\n'
export function buildPrompt(a: Adapter, slug: string, system: string, tools: string, messages: readonly Msg[], hand = true, chat = false): string {
  return `${chat ? chatHeader(a, slug) : header(a, slug)}${hand ? HANDBACK_RULES : FINAL_RULES}\nSystem prompt:\n${system}\n\nTools:\n${tools}\n\nConversation:\n${render(messages) || '(empty)'}\n`
}

// First balanced {...} in the text, parsed; a reason string when none parses or the shape is wrong.
// luna may write a tool request as one message and, with no Codex tool to run it, go on to a final message that guesses
// the results ("B=1" for `wc -l b.txt`; Docker stress run, 2026-10-25). The first message that requests tools ends the step.
export function pickReply(messages: readonly string[], stdout: string, allowed?: ReadonlySet<string>): Reply | string {
  for (const text of messages) {
    const r = parseReply(text, allowed)
    if (typeof r !== 'string' && r.tools.length > 0) return r
  }
  return parseReply(stdout, allowed)
}

export function replyShape(text: string): string {
  const trimmed = text.trimStart()
  const start = trimmed.startsWith('{') ? '{' : trimmed.startsWith('[') ? '[' : trimmed.startsWith('```') ? 'code fence' : 'other text'
  let keys: string[] | null = null
  try {
    const value: unknown = JSON.parse(trimmed)
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) keys = Object.keys(value)
  } catch { /* The shape records only whether parsing succeeded. */ }
  const safe = keys?.filter(k => /^[A-Za-z_]{1,24}$/.test(k)).sort() ?? []
  const shown = safe.slice(0, 8)
  return `length=${text.length}; empty=${text.length === 0}; starts=${start}; object=${keys !== null}${keys === null ? '' : `; keys=${shown.join(',')}; other_keys=${keys.length - shown.length}`}`
}

export function parseReply(stdout: string, allowed?: ReadonlySet<string>): Reply | string {
  for (let start = stdout.indexOf('{'); start >= 0; start = stdout.indexOf('{', start + 1)) {
    let depth = 0
    let inStr = false
    for (let i = start; i < stdout.length; i++) {
      const c = stdout[i]
      if (inStr) {
        if (c === '\\') i++
        else if (c === '"') inStr = false
      } else if (c === '"') inStr = true
      else if (c === '{') depth++
      else if (c === '}' && --depth === 0) {
        let obj: unknown
        try {
          obj = JSON.parse(stdout.slice(start, i + 1))
        } catch {
          break
        }
        return shape(obj, allowed)
      }
    }
  }
  return 'no JSON object in the reply'
}

function shape(obj: unknown, allowed?: ReadonlySet<string>): Reply | string {
  if (typeof obj !== 'object' || obj === null) return 'reply is not an object'
  const o = obj as { say?: unknown; tools?: unknown }
  const tools = o.tools === undefined ? [] : o.tools
  if (!Array.isArray(tools)) return '"tools" is not a list'
  const list: Reply['tools'] = []
  for (const t of tools) {
    const name = (t as { name?: unknown } | null)?.name
    if (typeof name !== 'string' || (allowed && !allowed.has(name))) return `unknown tool ${JSON.stringify(name)}; use only a tool name from the Tools list`
    list.push({ name, input: (t as { input?: unknown }).input ?? {} })
  }
  return { say: typeof o.say === 'string' ? o.say : '', tools: list }
}

// Where the harness offers SubagentHandback, plain final text is ignored: the report has to travel through it.
export function handback(out: Reply, hand = true): Reply {
  if (!hand) return out
  // A hand-back next to other calls would report before their results exist: drop it, the next step can hand back.
  const others = out.tools.filter(t => t.name !== HANDBACK)
  if (others.length > 0 && others.length < out.tools.length) return { ...out, tools: others }
  return out.tools.length === 0 && out.say ? { say: out.say, tools: [{ name: HANDBACK, input: { message: out.say } }] } : out
}

// The text a step shows in the agent's window. The window did not show the message of a hand-back call (#190), so the
// report goes out as text beside the call. The parent takes its report from the call alone, and the call does not change.
export function windowText(out: Reply): string {
  const report = (out.tools.find(t => t.name === HANDBACK)?.input as { message?: unknown } | null | undefined)?.message
  if (typeof report !== 'string' || out.say.includes(report)) return out.say
  return report.includes(out.say) ? report : `${out.say}\n\n${report}`
}

async function readToolTypes($: { plugin: { root: string }; fs: { read: (p: string) => Promise<unknown> } }): Promise<string> {
  if (toolTypes !== undefined) return toolTypes
  try {
    const text = await $.fs.read(`${$.plugin.root}/${TOOL_TYPES_PATH}`)
    if (typeof text === 'string') return (toolTypes = text)
  } catch {
    // missing file: descriptions only
  }
  return ''
}

type Register$ = Cli & { agent: { register: (a: Record<string, unknown>) => Promise<unknown> } }

// Per adapter, the state that was module-level in luna.ts. One record per adapter for the life of the module, so state
// survives across steps the way luna.ts module variables did. The engine accepts `on` only when passed to a top-level
// function, so the hooks live in registerLoop (below) and read this record, not a closure.
type LoopState = {
  agent: string // nickname
  types: string[] // `agents-inc:<nickname>`
  log: string // debug-line prefix
  quota: string // `<nickname> quota-paused`
  ids: Set<string>
  agents: Map<string, AgentState>
  threadTotals: Map<string, Usage> // last running total a thread adapter reported per thread file
  cwd: string
  sessionId: string
  slug: string
  offered: boolean // what the adapter's status verb said at session start
  chatOnly: boolean // status said `tools: false` (probe failed): no tool catalog, no pushes to use tools
  writeDirs: string[] // write directories from status at session start (key-store adapters)
  dirs: Map<string, string[]> // per agent: write directories the begin call returned (authorization can come later)
  begun: Map<string, Promise<void>> // per agent: the begin call
  ran: Map<string, Ran> // per agent: what its steps cost and how the last one ended
  runTimeoutFlag: boolean // false once the installed runtime refused the timeout flag
  handlesLoaded: boolean // handles.json was read for this session (spec 048)
  warned: boolean // one handle-store warning per session
}
const states = new Map<Adapter, LoopState>()
const gated = new Set<string>() // agents already checked by the circuit-breaker gate
function stateFor(adapter: Adapter): LoopState {
  let S = states.get(adapter)
  if (!S) {
    const agent = adapter.nickname
    S = {
      agent, types: [`agents-inc:${agent}`], log: `agents-inc ${agent}:`, quota: `${agent} quota-paused`,
      ids: new Set(), agents: new Map(), threadTotals: new Map(), cwd: '', sessionId: 'session', slug: agent,
      offered: false, chatOnly: false, writeDirs: [], dirs: new Map(), begun: new Map(), ran: new Map(), runTimeoutFlag: true, handlesLoaded: false, warned: false,
    }
    states.set(adapter, S)
  }
  return S
}

// The dir is git-ignored; agents-inc creates it. A fresh thread after a failed resume gets the suffix -2, -3...
const threadPath = (S: LoopState, agentId: string, n: number) =>
  `${S.cwd || '.'}/.scratch/agents-inc-${safe(S.agent)}/${safe(S.sessionId)}/${safe(agentId)}${n > 1 ? `-${n}` : ''}.thread`

// Spec 048: the per-session handle store, beside the thread files. Every failure is swallowed after one warning (FR-011).
const handlesPath = (S: LoopState) => `${S.cwd || '.'}/.scratch/agents-inc-${safe(S.agent)}/${safe(S.sessionId)}/handles.json`
type HandleIO = { fs: { read: (p: string) => Promise<unknown>; write: (p: string, c: string) => Promise<unknown> }; ui: Cli['ui'] }
const newAgentState = (adapter: Adapter, S: LoopState): AgentState => ({
  n: 1, used: false, sent: 0, provider: adapter.provider, nickname: S.agent, slug: null, charsSent: 0, state: 'live',
  restarts: 0, lastRestartReason: null, history: [], opened: new Set(), fingerprint: '', fingerprintLen: 0, fingerprintChanged: false, threadTotal: null,
})
function warnOnce($: HandleIO, S: LoopState, why: unknown) {
  if (S.warned) return
  S.warned = true
  try { $.ui.log(`${S.log} handle store ${handlesPath(S)}: ${String((why as Error)?.message ?? why)}; continuing without it`, { to: 'debug' }) } catch { /* never block a step */ }
}
async function readHandles($: HandleIO, S: LoopState): Promise<Record<string, Record<string, unknown>>> {
  try {
    const raw = await $.fs.read(handlesPath(S))
    if (typeof raw !== 'string' || raw.trim() === '') return {}
    const d = JSON.parse(raw) as { version?: unknown; handles?: unknown }
    if (d.version !== 1 || typeof d.handles !== 'object' || d.handles === null) throw new Error('unrecognised handles.json')
    return d.handles as Record<string, Record<string, unknown>>
  } catch (err) {
    warnOnce($, S, err)
    return {}
  }
}
// First step of a session: seed S.agents from the file; every step: let the file's `state` win. Never throws.
async function loadHandles($: HandleIO, S: LoopState, adapter: Adapter): Promise<void> {
  try {
    const file = await readHandles($, S)
    for (const [id, h] of Object.entries(file)) {
      const have = S.agents.get(id)
      if (have) {
        if (h.state === 'retired') have.state = 'retired'
        continue
      }
      if (S.handlesLoaded) continue
      const st = newAgentState(adapter, S)
      const num = (v: unknown, d: number) => (typeof v === 'number' && Number.isFinite(v) ? v : d)
      Object.assign(st, {
        n: Math.max(1, num(h.n, 1)), used: h.used === true, sent: num(h.seen, 0), charsSent: num(h.charsSent, 0),
        provider: typeof h.provider === 'string' ? h.provider : st.provider, nickname: typeof h.nickname === 'string' ? h.nickname : st.nickname,
        slug: typeof h.slug === 'string' ? h.slug : null, state: h.state === 'retired' ? 'retired' : 'live', restarts: num(h.restarts, 0),
        lastRestartReason: (['compaction', 'failed-step', 'refusal', 'thread-missing'] as const).find(r => r === h.lastRestartReason) ?? null,
        history: Array.isArray(h.history) ? h.history.map(String) : [], fingerprint: typeof h.fingerprint === 'string' ? h.fingerprint : '',
        fingerprintLen: num(h.fingerprintLen, 0), fingerprintChanged: h.fingerprintChanged === true, opened: new Set(Array.isArray(h.opened) ? h.opened.map(String) : []),
        threadTotal: typeof h.threadTotal === 'object' && h.threadTotal !== null ? (h.threadTotal as Usage) : null,
      })
      if (st.used && adapter.kind === 'thread') {
        // $.fs has only read and write: a missing thread file reads as empty.
        const tp = threadPath(S, id, st.n)
        const body = await $.fs.read(tp).catch(() => '')
        if (typeof body !== 'string' || body === '') restartAgent(st, S, id, 'thread-missing', true)
        else if (st.threadTotal) S.threadTotals.set(tp, st.threadTotal)
      }
      S.agents.set(id, st)
    }
  } catch (err) {
    warnOnce($, S, err)
  }
  S.handlesLoaded = true
}
async function saveHandles($: HandleIO, S: LoopState): Promise<void> {
  try {
    const file = await readHandles($, S)
    const handles: Record<string, unknown> = { ...file }
    for (const [id, st] of S.agents) {
      if (file[id]?.state === 'retired') st.state = 'retired'
      handles[id] = {
        id, provider: st.provider, nickname: st.nickname, slug: st.slug, thread: threadPath(S, id, st.n), cwd: S.cwd,
        charsSent: st.charsSent, seen: st.sent, ceiling: CEILING, state: st.state, restarts: st.restarts,
        lastRestartReason: st.lastRestartReason, history: st.history, fingerprint: st.fingerprint, fingerprintLen: st.fingerprintLen,
        fingerprintChanged: st.fingerprintChanged, threadTotal: st.threadTotal, n: st.n, used: st.used, opened: [...st.opened],
      }
    }
    await $.fs.write(handlesPath(S), JSON.stringify({ version: 1, handles }, null, 2))
  } catch (err) {
    warnOnce($, S, err)
  }
}
// A new thread for the handle: FR-009 counters and reason; the old thread ref goes to history.
function restartAgent(st: AgentState, S: LoopState, id: string, reason: RestartReason, resetSent = false) {
  st.history.push(threadPath(S, id, st.n))
  st.n++
  st.used = false
  st.opened = new Set() // the new thread has seen no full entry yet
  if (resetSent) st.sent = 0
  st.charsSent = 0
  st.restarts++
  st.lastRestartReason = reason
}
// FNV-1a 32-bit over UTF-16 code units: 8 hex, no crypto (spec 048 FR-008).
function fnv1a(text: string): string {
  let h = 0x811c9dc5
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193) >>> 0
  return h.toString(16).padStart(8, '0')
}

// The adapter's status|begin|end verbs (`agents-inc luna ...` for luna).
async function verbCli($: Cli, adapter: Adapter, args: string[], cwd?: string): Promise<{ code: number | null; out: string; err: string }> {
  const argv = [...adapter.cli, ...args]
  const stream = $.process.spawn({ argv, cwd })
  let out = ''
  let err = ''
  for (;;) {
    const n = await stream.next()
    if (n.done) return { code: n.value.code, out, err }
    if (n.value.stream === 'stdout') out += n.value.text
    else err += n.value.text
  }
}

async function verbStatus($: Cli, adapter: Adapter): Promise<Status | null> {
  try {
    const r = await verbCli($, adapter, ['status', '--json'])
    const d = JSON.parse(r.out) as Status
    if (r.code === 0 && typeof d.offered === 'boolean' && typeof d.slug === 'string') return d
  } catch {
    // no readable status: the type is not offered
  }
  return null
}

// Spec 028 D6 item 1: pin the working tree once per agent. Failures are logged; the run goes on (Q2).
function ensureBegin($: Cli, adapter: Adapter, id: string, task: string): Promise<void> {
  const S = stateFor(adapter)
  let p = S.begun.get(id)
  if (!p) {
    p = verbCli($, adapter, ['begin', '--session', S.sessionId, '--agent', id, '--cwd', S.cwd || '.', '--task', task.slice(0, 200)])
      .then(r => {
        if (r.code !== 0) $.ui.log(`${S.log} begin exited ${r.code}: ${failureText(r.err)}`, { to: 'debug' })
        try {
          const dirs = (JSON.parse(r.out) as { write_dirs?: unknown }).write_dirs
          if (r.code === 0 && Array.isArray(dirs)) S.dirs.set(id, dirs.filter((d): d is string => typeof d === 'string'))
        } catch {
          // no readable begin answer: the status dirs stay in force
        }
      })
      .catch(err => { $.ui.log(`${S.log} begin failed: ${String((err as Error)?.message ?? err)}`, { to: 'debug' }) })
    S.begun.set(id, p)
  }
  return p
}

// Called from mod.ts (through luna.ts): a plugin's hooks.json names one module, and a module may register session.start once.
// The type is registered only when the engine gives what the native type needs and the adapter's status verb offers it.
// `known`: a status already read for this adapter (registry.ts reads every model in one `native status` call); omitted,
// the adapter's own status verb is asked (luna).
export async function registerAgent($: Register$, adapter: Adapter, e: { cwd: string }, known?: Status | null): Promise<void> {
  const S = stateFor(adapter)
  S.cwd = e.cwd
  S.offered = false
  S.runTimeoutFlag = true
  // T021a: an adapter whose auth the loop does not know registers nothing, so no step can reach it.
  if (!authKnown(adapter)) {
    $.ui.log(`${S.log} not registered: unknown auth ${JSON.stringify((adapter as { auth?: unknown }).auth)}`, { to: 'debug' })
    return
  }
  // The contract check: the status call needs a streaming $.process.spawn, the registration needs $.agent.register.
  // A build without either leaves the type unregistered, and the debug log says which.
  const status = known === undefined ? await verbStatus($, adapter) : known
  if (!status) {
    $.ui.log(`${S.log} not registered: ${adapter.cli.join(' ')} status gave no usable answer (needs a streaming $.process.spawn)`, { to: 'debug' })
    return
  }
  S.slug = status.slug
  S.chatOnly = status.tools === false
  S.writeDirs = Array.isArray(status.write_dirs) ? status.write_dirs.filter((d): d is string => typeof d === 'string') : []
  if (!status.offered) {
    $.ui.log(`${S.log} not registered: ${status.reason ?? 'not offered'}`, { to: 'debug' })
    return
  }
  try {
    S.sessionId = String((await $.session.id()) || S.sessionId)
  } catch {
    // keep the default
  }
  try {
    // No tools and no permissionMode: the agent inherits the parent's, like any native subagent.
    await $.agent.register({
      name: S.agent,
      description: (S.chatOnly ? `${adapter.description(status.slug)} Chat only, no tools: its tool-protocol probe failed, so it answers from the conversation alone.` : adapter.description(status.slug)) + limitsNote(status),
      prompt: AGENT_PROMPT,
      model: status.slug, // the window header names it; the engine accepts any string at register (probe), and turn.step never calls it for this agent
    })
    S.offered = true
  } catch (err) {
    $.ui.log(`${S.log} not registered: $.agent.register failed: ${String((err as Error)?.message ?? err)}`, { to: 'debug' })
  }
}

// #188: the context cap and the result cut, in the type description, so the dispatcher sizes the task before launch.
export const limitsNote = (s: Pick<Status, 'max_input_chars'>) =>
  typeof s.max_input_chars === 'number' && s.max_input_chars > 0
    ? ` Context cap ${Math.round(s.max_input_chars / 1000)}K chars for the whole conversation (about ${Math.max(1, Math.floor(s.max_input_chars / RESULT_CAP))} file reads); tool results over ${RESULT_CAP / 1000}K chars are cut. Keep the task small and name line ranges for large files.`
    : ''

// #189: a Read, Grep or Glob call identical to one already answered in the conversation, with no write or command between.
const READS = new Set(['Read', 'Grep', 'Glob'])
const CHANGES = new Set(['Write', 'Edit', 'NotebookEdit', 'Bash'])
export function repeatedReads(reply: Reply | string | null, messages: readonly unknown[]): { name: string; input: string; cut: boolean }[] {
  if (reply === null || typeof reply === 'string') return []
  const seen = new Map<string, string>() // key -> tool_use id
  const lens = new Map<string, number>()
  for (const m of messages as Msg[]) {
    for (const b of Array.isArray(m.content) ? m.content : []) {
      if (b.type === 'tool_use') {
        const name = String(b.name)
        if (CHANGES.has(name)) seen.clear()
        else if (READS.has(name)) seen.set(`${name} ${JSON.stringify(b.input ?? {})}`, String(b.id))
      } else if (b.type === 'tool_result') lens.set(String(b.tool_use_id), resultText(b.content).length)
    }
  }
  const out: { name: string; input: string; cut: boolean }[] = []
  for (const t of reply.tools) {
    const id = seen.get(`${t.name} ${JSON.stringify(t.input ?? {})}`)
    if (id !== undefined) out.push({ name: t.name, input: JSON.stringify(t.input ?? {}), cut: (lens.get(id) ?? 0) > RESULT_CAP })
  }
  return out
}
const repeatPush = (rep: readonly { name: string; input: string; cut: boolean }[]) =>
  `Tool call repeated: ${rep.map(r => `${r.name} ${r.input}`).join('; ')} already ran and its result is in the conversation above. ` +
  (rep.some(r => r.cut) ? `That result was cut at ${RESULT_CAP} chars, so you saw only its start: read about 150 lines at a time with Read offset and limit, or use grep to find the lines you need. ` : 'Use that result; do not run the call again. ') +
  'Reply with exactly one JSON object.\n'

const FILE_WRITERS: Readonly<Record<string, string>> = { Write: 'file_path', Edit: 'file_path', NotebookEdit: 'notebook_path' }
// Lexical path resolution against the agent cwd (the mod has no filesystem stat, so symlinks are not followed).
function resolvePath(raw: string, cwd: string): string {
  const out: string[] = []
  for (const part of (raw.startsWith('/') ? raw : `${cwd || '.'}/${raw}`).split('/')) {
    if (part === '..') out.pop()
    else if (part !== '' && part !== '.') out.push(part)
  }
  return `/${out.join('/')}`
}
// D76 condition 3: the file-writing tool calls in a reply whose target lies outside every write directory (a missing
// path counts as outside). Bash is not checked.
export function outsideWrites(reply: Reply | string | null, cwd: string, dirs: readonly string[]): { name: string; path: string }[] {
  if (reply === null || typeof reply === 'string') return []
  const roots = dirs.map(d => resolvePath(d, cwd))
  const bad: { name: string; path: string }[] = []
  for (const t of reply.tools) {
    const field = FILE_WRITERS[t.name]
    if (field === undefined) continue
    const raw = (t.input as Record<string, unknown> | null)?.[field]
    const path = typeof raw === 'string' && raw !== '' ? resolvePath(raw, cwd) : ''
    if (path === '' || !roots.some(r => path === r || path.startsWith(`${r}/`))) bad.push({ name: t.name, path: typeof raw === 'string' ? raw : '(none)' })
  }
  return bad
}
const writeRefusal = (bad: readonly { name: string; path: string }[], dirs: readonly string[]) =>
  `Tool refused: ${bad.map(b => `${b.name} ${b.path}`).join(', ')} is outside the directories this agent may write in (${dirs.join(', ') || 'none recorded'}). ` +
  'Nothing was written. Write only inside those directories, or report without writing.'

const RETRIED = ' (after one retry on a fresh thread)'

// The hooks of one native type (loop.test.ts drives one adapter this way).
export function registerLoop(on: Parameters<Register>[0], adapter: Adapter): void {
  registerLoops(on, [adapter])
}

// The hooks of every native type, registered once: the engine refuses a second registration of an event in one module
// (`on("agent.spawn") registered twice`), so one set of hooks serves all adapters and picks the one that owns the agent.
export const AUTO_NOTE = '\n\nNote: in auto mode the host refuses your Bash calls (no classifier verdict); a retry or an allow rule does not change that. Write and Edit work inside this session\'s working directories. Do read and review work and write files there, such as in a git-ignored .scratch/ folder, and leave work that needs Bash to a Claude agent: say in your report what you could not run.'

const ENDED: ReadonlySet<string> = new Set(['completed', 'failed', 'killed'])

export function registerLoops(on: Parameters<Register>[0], adapters: readonly Adapter[]): void {
  const byType = new Map<string, Adapter>(adapters.map(a => [stateFor(a).types[0], a]))
  const owner = (id: string) => adapters.find(a => stateFor(a).ids.has(id))
  // Agents the spawn hook saw start as another type (a plain Claude subagent). Read only when the agent list fails; an
  // ended agent drops out at the next step that gets a list, and a resume spawns it again.
  const plain = new Set<string>()

  on('agent.spawn', async ($, e, next) => {
    const adapter = byType.get(e.subagentType)
    const task = String(e.prompt ?? '')
    const r = await next(adapter && e.permissionMode === 'auto' ? { ...e, prompt: `${task}${AUTO_NOTE}` } : e)
    if (adapter && r.agentId) {
      stateFor(adapter).ids.add(r.agentId)
      void ensureBegin($, adapter, r.agentId, task)
    }
    if (!adapter && r.agentId) plain.add(r.agentId)
    return r
  })

  // A session that registered the type before a switch-off still hides it; a failed guard hides it too. Other types
  // pass through untouched.
  on('agent.offer', (_$, e, next) => {
    const a = byType.get(e.agent)
    return a === undefined || stateFor(a).offered ? next(e) : { isOffered: false }
  }).catch((_$, e, next) => (byType.has(e.agent) ? (next.called ? next(e) : { isOffered: false }) : next(e)))

  // Spec 028 D6 item 2: verify the tree against the begin snapshot and write the return row. The parent verifies (Q2).
  on('turn.complete', async ($, e, next) => {
    const r = await next(e)
    const id = e.agentId
    const adapter = id === undefined ? undefined : owner(id)
    if (id === undefined || adapter === undefined) return r
    const S = stateFor(adapter)
    const done = S.ran.get(id) ?? { outcome: 'failed' as const, usage: ZERO }
    const outcome = e.isAborted ? 'aborted' : done.outcome
    try {
      await S.begun.get(id)
      const end = await verbCli($, adapter, ['end', '--session', S.sessionId, '--agent', id, '--cwd', S.cwd || '.', '--outcome', outcome, '--usage', JSON.stringify(done.usage)])
      if (end.code !== 0) {
        $.ui.log(`${S.log} end exited ${end.code}: ${failureText(end.err)}`, { to: 'debug' })
        return r
      }
      const rec = JSON.parse(end.out) as { snapshot?: string; changed?: string[] }
      if (typeof rec.snapshot === 'string' && rec.snapshot.startsWith('changed')) {
        const paths = (rec.changed ?? []).slice(0, 5).join(', ')
        return { ...r, text: `${r.text}\n[agents-inc ${S.agent}] The working tree changed while this agent ran (${rec.snapshot}): ${paths}. Check it before you rely on the report.` }
      }
    } catch (err) {
      $.ui.log(`${S.log} end failed: ${String((err as Error)?.message ?? err)}`, { to: 'debug' })
    }
    return r
  })

  on('turn.step', async function* ($, e, next) {
    const id = e.agentId
    const live = adapters.filter(a => stateFor(a).offered)
    if (id === undefined || live.length === 0) return yield* next(e)
    let adapter = owner(id)
    if (adapter === undefined) {
      // The spawn hook may not have recorded the id yet; the agent list knows the type.
      const listed = await $.agent.list().then(l => {
        for (const a of l) if (a.id !== id && ENDED.has(a.status)) plain.delete(a.id)
        return l.find(a => a.id === id)?.type ?? ''
      }, () => null)
      if (listed === null) {
        // The spawn hook saw this agent start as another type: its own model answers, as when the list works.
        if (plain.has(id)) return yield* next(e)
        // Fail closed: a native step must never reach the placeholder model.
        const text = `${stateFor(live[0]).log} cannot identify agent ${id}; step not sent to the placeholder model`
        yield { kind: 'text', index: 0, text }
        yield { kind: 'stop', stopReason: 'end_turn', usage: null }
        return { turnId: e.turnId, index: e.index, answer: text, toolUses: [], stopReason: 'end_turn', usage: null }
      }
      adapter = byType.get(listed)
      if (adapter === undefined) return yield* next(e)
      stateFor(adapter).ids.add(id)
    }
    if (!stateFor(adapter).offered) return yield* next(e)
    const S = stateFor(adapter)
    const brief0 = taskText((await $.session.messages({ agentId: id, as: 'api' }).catch(() => [])) as Msg[])
    await ensureBegin($, adapter, id, brief0)
    await loadHandles($ as unknown as HandleIO, S, adapter)
    const bound = S.agents.get(id)
    if (bound && (bound.state === 'retired' || bound.provider !== adapter.provider || bound.nickname !== S.agent)) {
      const text = bound.state === 'retired'
        ? `${S.log} handle ${id} is retired; start a new Agent and paste the handoff note into its prompt. Step not sent.`
        : `${S.log} handle ${id} is bound to ${bound.provider}/${bound.nickname}, not ${adapter.provider}/${S.agent}; step not sent.`
      yield { kind: 'text', index: 0, text }
      yield { kind: 'stop', stopReason: 'end_turn', usage: null }
      return { turnId: e.turnId, index: e.index, answer: text, toolUses: [], stopReason: 'end_turn', usage: null }
    }

    // Circuit breaker: after a Bash refusal in this session, a dispatch whose brief declares it needs Bash (a line
    // `NEEDS_BASH: yes`) is refused with the Claude rung to use; any other task runs. The brief is the carrier because it
    // is the one thing the caller writes and this hook already reads. One gate call per agent; a failed call lets the step run.
    if ((adapter.provider === 'codex' || adapter.provider === 'antigravity') && !gated.has(id)) {
      gated.add(id)
      const bash = declaresBash(brief0)
      const g = await verbCli($, adapter, ['gate', '--model', S.agent, '--session', S.sessionId, ...(bash ? ['--bash'] : [])]).then(r => (r.code === 0 ? JSON.parse(r.out) as { action?: string; text?: string } : null), () => null)
      if (g?.action === 'reroute' && g.text) {
        const text = `${S.log} ${g.text} Step not sent.`
        yield { kind: 'text', index: 0, text }
        yield { kind: 'stop', stopReason: 'end_turn', usage: null }
        return { turnId: e.turnId, index: e.index, answer: text, toolUses: [], stopReason: 'end_turn', usage: null }
      }
    }
    const t0 = await $.clock.now()
    // Shown live, not recorded: the window has something to show while luna works.
    yield { kind: 'thinking', index: 0, text: `${S.agent} is working on step ${e.index}…` }
    const aborted = new Promise<null>(res => {
      if (next.signal.aborted) res(null)
      else next.signal.addEventListener('abort', () => res(null), { once: true })
    })

    const acc: { usage: Usage | null; slug?: string; tools: string[] } = { usage: null, tools: [] } // summed over this step's runs
    const STOP = Symbol('stop')
    const TICK = Symbol('tick')
    // The engine takes only a literal name in $.env.get, so each adapter's env var is read here by name.
    const limitS = stepTimeoutS(adapter.timeoutEnv === 'AGENTS_INC_LUNA_STEP_TIMEOUT_S'
      ? await $.env.get('AGENTS_INC_LUNA_STEP_TIMEOUT_S').catch(() => undefined)
      : adapter.timeoutEnv === 'AGENTS_INC_NATIVE_STEP_TIMEOUT_S'
        ? await $.env.get('AGENTS_INC_NATIVE_STEP_TIMEOUT_S').catch(() => undefined)
        : undefined)
    const never = () => new Promise<never>(() => {})

    // One run: stderr progress lines become thinking chunks as they arrive; stdout is the reply.
    // #264: the host's effort for this step (turn.step `effort`, a level), else the agent's own (definition or call) from
    // the agent list. A number or nothing leaves it to the adapter's rung default.
    const effort = typeof e.effort === 'string' ? e.effort
      : await $.agent.list().then(l => { const v = l.find(a => a.id === id)?.effort; return typeof v === 'string' ? v : undefined }, () => undefined)
    const ask = async function* (prompt: string, thread: string, allowed: ReadonlySet<string>): AsyncGenerator<Thinking, Outcome> {
      const timer = new AbortController()
      const started = await $.clock.now()
      const flag = S.runTimeoutFlag
      const stop = Promise.race([
        aborted.then(() => STOP),
        $.clock.sleep((flag ? limitS + STEP_GRACE_S + (adapter.kind === 'stateless' ? RETRY_WAIT_S : 0) : limitS) * 1000, { signal: timer.signal }).then(() => STOP, never),
      ])
      const stream = $.process.spawn({
        argv: adapter.argv({ nickname: S.agent, provider: adapter.provider, slug: S.slug }, { thread, cwd: S.cwd, timeoutS: flag ? limitS : null, session: S.sessionId, agent: id, ...(effort ? { effort } : {}) }),
        cwd: S.cwd || undefined,
        input: prompt,
      })
      let stdout = ''
      let stderr = ''
      let pending = ''
      const lines: string[] = []
      const said: string[] = [] // agent_message texts, in order
      const take = (line: string) => {
        const m = /^agents-inc run: (event|usage|record|tools) (.*)$/.exec(line)
        if (!m) return
        if (m[1] === 'tools') {
          acc.tools.push(m[2])
          return
        }
        let data: Record<string, unknown>
        try {
          data = JSON.parse(m[2])
        } catch {
          return
        }
        if (m[1] === 'record' && typeof data.slug === 'string') acc.slug = data.slug
        else if (m[1] === 'usage') {
          // A thread adapter (Codex) reports the thread's running total: this run's share is the rise since the last report.
          // A stateless adapter reports each run's own usage.
          const total: Usage = {
            input_tokens: Number(data.input_tokens) || 0,
            cached_input_tokens: Number(data.cached_input_tokens) || 0,
            output_tokens: Number(data.output_tokens) || 0,
          }
          const before = adapter.kind === 'thread' ? S.threadTotals.get(thread) ?? ZERO : ZERO
          if (adapter.kind === 'thread') S.threadTotals.set(thread, total)
          const u = acc.usage ?? ZERO
          acc.usage = {
            input_tokens: u.input_tokens + Math.max(0, total.input_tokens - before.input_tokens),
            cached_input_tokens: u.cached_input_tokens + Math.max(0, total.cached_input_tokens - before.cached_input_tokens),
            output_tokens: u.output_tokens + Math.max(0, total.output_tokens - before.output_tokens),
          }
        } else if (m[1] === 'event' && typeof data.text === 'string') {
          lines.push(data.text)
          if (data.kind === 'agent_message') said.push(data.text)
        }
      }
      const feed = (text: string) => {
        pending += text
        const parts = pending.split('\n')
        pending = parts.pop() ?? ''
        parts.forEach(take)
      }
      try {
        let chunk = stream.next() // held across heartbeats: a tick must not ask the stream twice
        for (;;) {
          const tick = new AbortController()
          const n = await Promise.race([chunk, stop, $.clock.sleep(HEARTBEAT_MS, { signal: tick.signal }).then(() => TICK, never)])
          tick.abort()
          if (n === TICK) {
            // Shown live while Codex is silent, so a slow or stalled step is visible before the limit.
            const s = Math.round(((await $.clock.now()) - started) / 1000)
            yield { kind: 'thinking', index: 0, text: `${S.agent} is still working on step ${e.index} (${s} s of ${limitS} s)…` }
            continue
          }
          if (n === STOP) {
            void stream.return(undefined as never).catch(() => {})
            return next.signal.aborted ? { reply: null, failed: false } : { reply: 'agents-inc run timed out', failed: true, fail: adapter.timeoutText(limitS) }
          }
          chunk = stream.next()
          if (n.done) {
            lastRaw = stdout
            lastOut = stdout.slice(0, RESULT_CAP)
            if (pending) take(pending)
            for (const text of lines.splice(0)) yield { kind: 'thinking', index: 0, text }
            if (n.value.code === 0) return { reply: pickReply(said, stdout, allowed), failed: false }
            if (flag && adapter.rejectsTimeout(n.value.code, stderr)) {
              // An installed agents-inc older than this mod has no --timeout: run again without it; this hook's timer
              // then holds the limit alone.
              S.runTimeoutFlag = false
              $.ui.log(`${S.log} agents-inc run has no --timeout; the step limit falls back to this hook's timer`, { to: 'debug' })
              timer.abort()
              return yield* ask(prompt, thread, allowed)
            }
            const why = `agents-inc run exited ${n.value.code ?? n.value.signal}, stdout ${stdout.length} chars: ${failureText(stderr)}`
            $.ui.log(`${S.log} ${why}`, { to: 'debug' })
            return adapter.classify(n.value.code, stderr, why, limitS) ?? { reply: why, failed: true, fail: `${S.agent} failed: run exited ${n.value.code}: ${failureText(stderr)}` }
          }
          if (n.value.stream === 'stdout') stdout += n.value.text
          else {
            stderr += n.value.text
            feed(n.value.text)
            for (const text of lines.splice(0)) yield { kind: 'thinking', index: 0, text }
          }
        }
      } catch (err) {
        const why = String((err as Error)?.message ?? err)
        return { reply: `agents-inc run failed: ${why}`, failed: true, fail: `${S.agent} failed: could not run agents-inc: ${why}` }
      } finally {
        timer.abort()
      }
    }

    const tools: Tool[] = await $.tool.list().catch(() => [])
    const api = await $.session.messages({ agentId: id, as: 'api' }).catch(() => [])
    const messages = Array.isArray(api) ? (api as Msg[]) : []
    // The harness announces SubagentHandback in a reminder when it serves it; a background agent on some builds has none
    // and loops on "No such tool available" if told to call it (Linux, Claude Code 2.1.310, 2026-10-24).
    const hand = tools.some(t => t.name === HANDBACK) || JSON.stringify(messages).includes(HANDBACK_CUE)
    const verdict = noVerdict(messages)
    if (verdict !== null) {
      const lost = salvage(messages)
      const text = `${S.agent} failed: ${verdict}${lost ? `\n${lost}` : ''}`
      if (adapter.provider === 'codex') {
        // Best effort: one stop makes Codex write dispatch reroute for the rest of this session.
        const tool = /'s (\w+) call \(/.exec(verdict)?.[1] ?? ''
        await verbCli($, adapter, ['no-verdict', '--model', S.agent, '--session', S.sessionId, '--tool', tool]).catch(() => undefined)
      }
      const out = handback({ say: text, tools: [] }, hand)
      S.ran.set(id, { outcome: 'failed', usage: S.ran.get(id)?.usage ?? ZERO })
      yield { kind: 'text', index: 0, text }
      for (const [index, tool] of out.tools.entries()) {
        yield { kind: 'tool', index: index + 1, id: `${S.agent}_${e.turnId}_${e.index}_${index}`, name: tool.name }
        yield { kind: 'input', index: index + 1, json: JSON.stringify(tool.input) }
      }
      const stopReason = out.tools.length ? 'tool_use' : 'end_turn'
      yield { kind: 'stop', stopReason, usage: null }
      return { turnId: e.turnId, index: e.index, answer: text, toolUses: out.tools, stopReason, usage: null }
    }
    // A chat-only model gets an empty catalog; the hand-back tool stays, because it is how the turn ends.
    // Thread guests and full-catalog guests (antigravity) get every tool but ToolSearch, rarely used ones by name.
    const wide = adapter.kind === 'thread' || adapter.fullCatalog === true
    const offeredTools = S.chatOnly ? [] : wide ? tools.filter(t => t.name !== 'ToolSearch') : guestTools(tools)
    const names = [...offeredTools.filter(t => t.name !== HANDBACK).map(t => t.name), ...(hand ? [HANDBACK] : [])]
    const allowed = new Set(names)
    const composed = await $.prompt.compose({ tools: names }).catch(() => ({ sections: [] }))
    const fullSystem = [...composed.sections.map(s => stripModelLines(s.text)), AGENT_PROMPT].join('\n\n')
    const system = dropMemorySection(fullSystem)
    const types = await readToolTypes($)
    // Stateless guests lose the host's noise reminders. Thread guests (Codex) keep the instruction files and lose what
    // belongs to the main session only (spec 053); a resumed thread gets the same trim on its delta.
    // The filter reads the conversation; the hand-back cue, the task text and the tool checks below read the original messages.
    const dropped: string[] = []
    const sentMessages = adapter.kind === 'stateless' ? dropNoiseReminders(messages, l => dropped.push(l)) : trimReminders(messages)
    const st = S.agents.get(id) ?? newAgentState(adapter, S)
    S.agents.set(id, st)
    // Thread guests: full entries for the core tools, the tools the brief names and the tools already opened; names for the rest.
    const brief = taskText(messages)
    const catalogText = () => catalog(offeredTools, types, hand, wide ? fullTools(offeredTools, brief, st.opened) : undefined)
    let freshOpened: Set<string> | null = null
    const commit = (r: { failed: boolean; reply: unknown }) => {
      if (!r.failed && r.reply !== null && freshOpened) st.opened = freshOpened
      if (!r.failed && r.reply !== null) freshOpened = null
    }
    const full = () => {
      // The entries this prompt carries are the entries this thread has seen.
      // Recorded as delivered only when the send completes (see `commit`).
      if (wide) freshOpened = fullTools(offeredTools, brief, st.opened)
      return buildPrompt(adapter, S.slug, system, catalogText(), sentMessages, hand, S.chatOnly)
    }
    // A stateless adapter keeps no thread: every run gets the whole conversation, and a correction or push rides after
    // it with the reply it answers (spec 038 R3). A thread adapter sends the follow-up text alone.
    const stateless = adapter.kind === 'stateless'
    let lastOut = ''
    let lastRaw = ''
    const more = (text: string) => (stateless ? `${full()}\nYour previous reply:\n${lastOut || '(empty)'}\n${text}` : text)

    let bumpedAt = 0 // `chars` when the thread last restarted: charsSent counts what the current thread received
    // A compacted conversation holds fewer messages than luna has seen: the thread no longer matches it, so start over.
    if (st.used && messages.length < st.sent) restartAgent(st, S, id, 'compaction', true)
    let resumed = st.used && !stateless
    const sentBefore = st.sent
    // A resumed thread: a follow-up that names a tool whose entry this thread never got brings the entry with it.
    const newEntries = () => {
      const seen = new Set<string>([...CORE_FULL, ...st.opened])
      const fresh = offeredTools.filter(t => !seen.has(t.name) && briefNames(taskText(messages.slice(st.sent)), t.name))
      return { names: fresh.map(t => t.name), text: fresh.length > 0 ? `Full entries of tools this follow-up names:\n${catalog(fresh, types, false)}\n` : '' }
    }
    const entries = resumed && adapter.kind === 'thread' ? newEntries() : { names: [] as string[], text: '' }
    let prompt = resumed ? `${deltaHeader(adapter)}${entries.text}${render(trimReminders(messages.slice(st.sent))) || '(nothing new)'}\n` : full()
    let chars = prompt.length
    // Debug only: keep the last fresh prompt beside the thread file, to see what fills it.
    if (!resumed && debugOn(S.agent)) {
      await $.fs.write(`${threadPath(S, id, st.n)}.prompt.txt`, prompt).catch(() => undefined)
      // The first line of each unknown reminder the stateless filter removed: for the operator, never for the provider.
      if (dropped.length > 0) await $.fs.write(`${threadPath(S, id, st.n)}.dropped.txt`, `${dropped.join('\n')}\n`).catch(() => undefined)
    }
    let run = yield* ask(prompt, threadPath(S, id, st.n), allowed)
    // An entry counts as delivered only once the send worked; a failed start leaves the state unchanged.
    commit(run)
    if (!run.failed && run.reply !== null) for (const n of entries.names) st.opened.add(n)
    if (run.failed && run.retry !== false && !adapter.noResend) {
      // A thread that failed may be half-written: start another one with the whole conversation.
      restartAgent(st, S, id, 'failed-step')
      bumpedAt = chars
      resumed = false
      prompt = run.asked ? adapter.pushes.asked + full() : full()
      chars += prompt.length
      run = yield* ask(prompt, threadPath(S, id, st.n), allowed)
      commit(run)
      if (run.failed && run.fail && !run.fail.startsWith(S.quota)) run = { ...run, fail: run.fail + RETRIED }
    }
    // After a retry too: the fresh thread answered in prose once and the step ended "unparsable reply" with no
    // correction (macOS, 2026-11-11, rollout 01a1cb16-2b78).
    if (!run.failed && typeof run.reply === 'string' && !adapter.noResend) {
      // The thread already holds the prompt: the correction alone is enough.
      prompt = more(CORRECTION(run.reply))
      chars += prompt.length
      run = yield* ask(prompt, threadPath(S, id, st.n), allowed)
    }
    // Under noResend an unparsed reply gets no push either: a push would send the conversation again.
    const pushable = !(adapter.noResend && typeof run.reply === 'string')
    if (pushable && !run.failed && !S.chatOnly && skipsTools(run.reply, ranTool(messages, taskText(messages), names), taskText(messages), names)) {
      // One push; a second reply without tools stands as luna's answer.
      prompt = more(adapter.pushes.refusal)
      chars += prompt.length
      const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
      // An empty pushed reply keeps the first one: luna once answered the push with {"say": "", "tools": []}.
      if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
      // A refusal can stick to its thread: luna answered "I can't run Bash from this interface" to the push and then to
      // an unrelated follow-up (follow scenario, spec 028 Docker run). One fresh thread gets one more try.
      if (!run.failed && skipsTools(run.reply, false, taskText(messages), names) && refuses(run.reply)) {
        restartAgent(st, S, id, 'refusal')
        bumpedAt = chars
        resumed = false
        prompt = full()
        chars += prompt.length
        const fresh = yield* ask(prompt, threadPath(S, id, st.n), allowed)
        commit(fresh)
        if (!fresh.failed && fresh.reply !== null && typeof fresh.reply !== 'string' && (fresh.reply.tools.length > 0 || fresh.reply.say)) run = fresh
      }
    } else if (pushable && !run.failed && !S.chatOnly && stopsEarly(run.reply)) {
      // One push to go on; a second early stop stands as luna's answer.
      prompt = more(adapter.pushes.unfinished)
      chars += prompt.length
      const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
      if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
    } else if (pushable && !run.failed && !S.chatOnly && ungroundedValues(run.reply, messages, taskText(messages)).length > 0) {
      // One push naming the pairs (built here, since it needs the list); a second ungrounded report stands as the answer.
      prompt = more(ungroundedPush(ungroundedValues(run.reply, messages, taskText(messages))))
      chars += prompt.length
      const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
      if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
    } else if (pushable && !run.failed && !S.chatOnly && admitsGap(run.reply, messages, taskText(messages))) {
      // One push; a second admitting reply stands as the answer. The chain is else-if: at most one push per step.
      prompt = more(GAP_PUSH)
      chars += prompt.length
      const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
      if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
    }
    // #189: a repeated read gets one push naming why; a second repeat stands (the host runs it, the guard never loops).
    if (!run.failed && !S.chatOnly) {
      const rep = repeatedReads(run.reply, messages)
      if (rep.length > 0) {
        prompt = more(repeatPush(rep))
        chars += prompt.length
        const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
        if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
      }
    }
    // D76 condition 3: a free model's file-writing call outside the recorded write directories never reaches the host.
    // The model reads the refusal and gets one more try; a second violation is dropped and the step reports the refusal.
    if (!run.failed && adapter.auth === 'key-store') {
      const dirs = S.dirs.get(id) ?? S.writeDirs
      const bad = outsideWrites(run.reply, S.cwd, dirs)
      if (bad.length > 0) {
        prompt = more(`${writeRefusal(bad, dirs)} Reply with exactly one JSON object.\n`)
        chars += prompt.length
        const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
        if (!again.failed && again.reply !== null && typeof again.reply !== 'string' && (again.reply.tools.length > 0 || again.reply.say)) run = again
        const still = outsideWrites(run.reply, S.cwd, dirs)
        if (still.length > 0 && run.reply !== null && typeof run.reply !== 'string') {
          const kept = run.reply.tools.filter(t => outsideWrites({ say: '', tools: [t] }, S.cwd, dirs).length === 0)
          run = { ...run, reply: { say: kept.length > 0 ? run.reply.say : writeRefusal(still, dirs), tools: kept } }
        }
      }
    }
    // Thread guests: a call to a tool whose full entry this thread has not seen holds the whole batch. The full entry goes
    // once, and only the corrected batch runs; a held batch never runs. This comes after every push, so every reply that
    // can reach tool emission passes it. At most 2 holds per step: a retry that fails, is unparsable, or says nothing,
    // or a third cold tool, ends the step as failed. A retry with no tool call but a reason gets one more ask (counted
    // as a hold); the second such answer stands. A partial batch is accepted.
    {
      let holds = 0 // holds on cold tools: at most 2 per step
      let silent = false // the retry came back with no tool call but a reason: one more ask
      let silentSpent = false // that extra ask has its own budget of one per step
      let heldNames: string[] = []
      while (!run.failed && !S.chatOnly && wide && run.reply !== null && typeof run.reply !== 'string') {
        const seen = new Set<string>([...CORE_FULL, ...st.opened])
        const cold = [...new Set(run.reply.tools.map(t => t.name))].filter(n => n !== HANDBACK && offeredTools.some(t => t.name === n) && !seen.has(n))
        if (!silent && cold.length === 0) break
        const stop = (why: string) => { run = { reply: why, failed: true, retry: false, fail: `${S.agent} failed: ${why}` } }
        if (!silent) heldNames = run.reply.tools.map(t => t.name)
        const heldText = [...new Set(heldNames)].join(', ')
        if (!silent && holds >= 2) { stop(`held batch (${heldText}) not corrected after 2 holds`); break }
        if (!silent) holds++
        prompt = more(silent
          ? `None of the held calls ran (${heldText}). Send the batch, or say why you drop it. Reply with exactly one JSON object.\n`
          : `These calls are held: ${heldText}. Their tools were listed by name only: ${cold.join(', ')}. None of your calls ran. Full entries:\n${catalog(offeredTools.filter(t => cold.includes(t.name)), types, false)}\nReply again with the whole batch as exactly one JSON object.\n`)
        chars += prompt.length
        const again = yield* ask(prompt, threadPath(S, id, st.n), allowed)
        if (!again.failed && again.reply !== null) for (const n of silent ? [] : cold) st.opened.add(n) // delivered: the send worked
        if (again.failed || again.reply === null || typeof again.reply === 'string') { stop(`held batch (${heldText}) not corrected: the retry ${again.failed ? 'failed' : 'was unparsable'}, so no call ran`); break }
        if (again.reply.tools.length > 0) { run = again; silent = false; continue }
        if (silent || silentSpent) {
          if (again.reply.say) run = again
          else stop(`held batch (${heldText}) not corrected: the retry sent no call and no reason, so no call ran`)
          break
        }
        if (!again.reply.say) { stop(`held batch (${heldText}) not corrected: the retry sent no call and no reason, so no call ran`); break }
        silent = true
        silentSpent = true
      }
    }
    // An aborted step is not marked used: the thread may be half-written, so the next step starts it over.
    const wasAborted = next.signal.aborted
    if (!run.failed && !wasAborted) st.used = true
    const reply = run.reply
    if (typeof reply !== 'string' && reply !== null) st.sent = messages.length
    const ms = (await $.clock.now()) - t0
    // Spec 048 FR-006/FR-008: characters on this thread, the system fingerprint and the changed flag.
    const sysText = (S.chatOnly ? chatHeader(adapter, S.slug) : header(adapter, S.slug)) + system + catalogText()
    const fp = fnv1a(sysText)
    const fpFlag = st.fingerprint === '' ? 'first' : st.fingerprint === fp ? 'no' : 'yes'
    st.charsSent = stateless ? prompt.length : st.charsSent + (chars - bumpedAt)
    st.fingerprintChanged = fpFlag === 'yes'
    st.fingerprint = fp
    st.fingerprintLen = sysText.length
    if (!run.failed && !wasAborted && acc.slug && !st.slug) st.slug = acc.slug
    st.threadTotal = S.threadTotals.get(threadPath(S, id, st.n)) ?? st.threadTotal
    $.ui.log(`${S.log} step ${e.index} of ${id} took ${ms} ms, prompt ${chars} chars, ${resumed ? 'resumed' : 'fresh'} thread, system ${system.length} catalog ${catalogText().length} conversation ${render(sentMessages).length} chars, ${names.length} tools, handback ${hand ? 'on' : 'off'}, messages ${messages.length} sent ${sentBefore}, codex_tools ${acc.tools.length ? acc.tools.join(' ') : 'none'}, usage ${acc.usage ? `in ${acc.usage.input_tokens} cached ${acc.usage.cached_input_tokens} out ${acc.usage.output_tokens}` : 'none'}, sys-fp ${fp} len ${sysText.length} changed ${fpFlag} sent ${resumed ? 'no' : 'yes'}`, { to: 'debug' })
    const tokens = acc.usage
    const failure = run.failed ? (run.fail ?? `${S.agent} failed: run failed`) : typeof reply === 'string' ? (adapter.kind === 'stateless' ? `${S.agent} failed: unparsable reply (${reply}; shape: ${replyShape(lastRaw)})` : `${S.agent} failed: unparsable reply`) : null
    const before = S.ran.get(id)?.usage ?? ZERO
    S.ran.set(id, {
      outcome: wasAborted ? 'aborted' : failure === null ? 'done' : failure.startsWith(S.quota) ? 'quota-paused' : 'failed',
      usage: {
        input_tokens: before.input_tokens + (tokens?.input_tokens ?? 0),
        cached_input_tokens: before.cached_input_tokens + (tokens?.cached_input_tokens ?? 0),
        output_tokens: before.output_tokens + (tokens?.output_tokens ?? 0),
      },
    })
    const turnUsage: TurnUsageOut | null = tokens
      ? {
          input_tokens: tokens.input_tokens - tokens.cached_input_tokens,
          output_tokens: tokens.output_tokens,
          cache_read_input_tokens: tokens.cached_input_tokens,
          cache_creation_input_tokens: 0,
          model: acc.slug ?? S.agent,
        }
      : null

    await saveHandles($ as unknown as HandleIO, S)
    if (reply === null) return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: null, usage: turnUsage }

    const out: Reply = failure !== null ? handback({ say: failure, tools: [] }, hand) : handback(reply as Reply, hand)
    let index = 1 // block 0 is the live thinking line
    // FR-006: at or over the ceiling the result carries one advisory line; the handle is never retired automatically.
    const shown = windowText(out)
    const say = st.charsSent >= CEILING
      ? `${shown}${shown ? '\n' : ''}[agents-inc ${S.agent}] handle ${id} has been sent ${st.charsSent} chars (ceiling ${CEILING}): ask it for a handoff note, then start a new Agent with the note.`
      : shown
    if (say) yield { kind: 'text', index: index++, text: say }
    for (const [n, tool] of out.tools.entries()) {
      yield { kind: 'tool', index, id: `${S.agent}_${e.turnId}_${e.index}_${n}`, name: tool.name }
      yield { kind: 'input', index, json: JSON.stringify(tool.input) }
      index++
    }
    const stopReason = out.tools.length > 0 ? 'tool_use' : 'end_turn'
    yield { kind: 'stop', stopReason, usage: turnUsage }
    return { turnId: e.turnId, index: e.index, answer: say, toolUses: out.tools, stopReason, usage: turnUsage }
  })
}

