// Spec 050 FR-023 for a dispatch run row: open shows the run's last events under the Board, stop runs the dispatch cancel
// command. Pure functions, no `$`, no I/O, zero model calls: board.tsx reads the files and runs the command.
import { ago, clip, describeTool, LOST_MS, RUNS } from './board-model'
import type { Entry, RunRec } from './board-model'
import type { Line } from './board-render'

// The open run region. `lines` is undefined until the first read of the events file ends.
export type Detail = { runId: string; lines?: string[] }

export const EVENT_LINES = 8
// Only the end of a long events file is read; the host refuses a read over 4 MiB.
export const TAIL_BYTES = 256 * 1024
// dispatch waits up to 7 s for the process group to end; the rest covers a slow start of the command.
export const STOP_TIMEOUT_MS = 60_000
const RUN_ID = /^\d{8}T\d{6}Z-[A-Za-z0-9._-]+$/

const parseObj = (text: string | undefined): Record<string, any> => {
  try {
    const v = JSON.parse(text ?? '')
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {}
  } catch {
    return {}
  }
}
const lastLine = (s: unknown): string => String(s ?? '').split('\n').map(l => l.trim()).filter(Boolean).pop() ?? ''

export const cancelArgv = (cwd: string, runId: string): string[] => ['agents-inc', 'dispatch', '--cancel', `${cwd.replace(/[\\/]+$/, '')}/${RUNS}/${runId}`]

// The row's own words, so an answer that arrives after a refresh still names the run it is about.
export const rowName = (e: Pick<Entry, 'alias' | 'task'>): string => (e.task ? `${e.alias} (${clip(e.task, 30)})` : e.alias)

// Why a stop must not run, from the files as they are at the key press, not from the last poll. Undefined: go on.
// A resumed run keeps its older outcome while `active_turn` is set, so that outcome is not final.
export function refuseStop(runId: string, dirExists: boolean, runJson: string | undefined): string | undefined {
  if (!RUN_ID.test(runId)) return 'its run id is not valid'
  if (!dirExists) return 'its run directory is gone'
  const run = parseObj(runJson)
  if (typeof run.run_id === 'string' && run.run_id !== runId) return `its run.json names another run, ${run.run_id}`
  if (run.outcome && !run.active_turn) return `already ended: ${run.outcome}`
  return undefined
}

// What the cancel command answered. It exits 0 for `nothing to cancel` too, so the words decide, not the code alone.
export function stopAnswer(name: string, r: { exitCode?: number; stdout?: string; stderr?: string }): string {
  const out = lastLine(r.stdout)
  if (r.exitCode === 0 && out.startsWith('cancelled')) return `stopped ${name}`
  if (r.exitCode === 0 && out === 'nothing to cancel') return `not stopped: ${name}: nothing to cancel, it has not started yet or has just ended`
  return `not stopped: ${name}: ${out || lastLine(r.stderr) || `exit ${r.exitCode ?? '?'}`}`
}

// --- events -------------------------------------------------------------------------------------------------------

const oneLine = (s: unknown): string => String(s ?? '').replace(/[\u0000-\u001f\u007f-\u009f\s]+/g, ' ').trim()
// Spec 027 FR-015: an events row shown to a person carries no secret. Ported from agents_inc/install/report.py SECRET_RE.
const SECRET = /sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[_-]?key|token|secret|password)\s*[:=]\s*\S{8,}/gi
const unwrap = (cmd: string): string => cmd.replace(/^\/bin\/(?:ba|z)?sh -lc\s+/, '').replace(/^(['"])([\s\S]*)\1$/, '$2')

// One events.jsonl row (Codex or Claude shape) as short lines; none for a row with nothing to read.
export function eventLine(row: unknown): string[] {
  const ev = (row as any)?.event
  const item = ev?.item
  if (ev?.type === 'item.started' && item?.type === 'command_execution') return [`run ${oneLine(unwrap(String(item.command ?? '')))}`]
  if (ev?.type === 'item.completed' && item?.type === 'command_execution') return item.exit_code ? [`  exit ${item.exit_code}`] : []
  if (ev?.type === 'item.completed' && item?.type === 'agent_message') return [oneLine(item.text)].filter(Boolean)
  if (ev?.type === 'item.completed' && item?.type === 'file_change')
    return (Array.isArray(item.changes) ? item.changes : []).map((c: any) => `edit ${oneLine(c?.path)}`)
  if (ev?.type === 'assistant')
    return (Array.isArray(ev.message?.content) ? ev.message.content : [])
      .map((c: any) => (c?.type === 'tool_use' ? oneLine(describeTool(String(c.name ?? ''), c.input ?? {})) : c?.type === 'text' ? oneLine(c.text) : ''))
      .filter(Boolean)
  if (ev?.type === 'run.end') return [`ended: ${oneLine(ev.outcome ?? 'done')}`]
  return []
}

export function eventLines(text: string): string[] {
  const out: string[] = []
  for (const line of text.split('\n')) if (line.trim()) out.push(...eventLine(parseObj(line)))
  return out.slice(-EVENT_LINES).map(l => l.replace(SECRET, '[redacted]'))
}

// The region under the Board, like the reply region: what the run is, its state, its last events.
export function runRegion(run: RunRec, name: string, d: Detail, now: number, width: number): Line[] {
  const dim = (t: string): Line => [{ t: clip(t, width), dim: true }]
  // The row says the class of trouble; the reason itself is said here, once.
  const state = run.outcome
    ? [run.outcome, run.why].filter(Boolean).join(': ').replace(SECRET, '[redacted]')
    : now - run.newest >= LOST_MS
      ? `no update ${ago(now - run.newest)}`
      : `running ${ago(now - run.startedAt)}`
  const lines: Line[] = [[], dim('RUN'), [{ t: clip(`${name}  ${run.task}`.trim(), width) }], dim(run.id), [{ t: clip(state, width) }], dim('last events')]
  if (!d.lines) lines.push(dim('  reading…'))
  else if (!d.lines.length) lines.push(dim('  none yet'))
  else for (const l of d.lines) lines.push([{ t: clip('  ' + l, width) }])
  return lines
}
