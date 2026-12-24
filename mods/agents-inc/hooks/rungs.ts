// Issue #197: the Claude rungs as named agent types, so the agent list shows the rung and not `general-purpose`.
// Names, models and duties come from CLAUDE_RUNG_TYPES in agents_inc/native_names.py, through the status read that
// native/registry.ts makes at session start; this file holds none of them. These are plain Claude subagents: no adapter
// owns the type, so the guest loop hands every step to the host and starts no process.

// What a read-only type may call. An allow list, so a tool that is added later (or an MCP tool) is out by default.
export const READ_ONLY_TOOLS: readonly string[] = ['Read', 'Glob', 'Grep']

type Rung$ = {
  agent: { register: (a: Record<string, unknown>) => Promise<unknown> }
  ui: { log: (text: string, o: { to: 'debug' }) => unknown }
}
type Rung = { name: string; model: string; readOnly: boolean; use: string }

// One row of the status answer, or null when it cannot name a type. Read-only unless the row says exactly `false`.
export function rungOf(row: unknown): Rung | null {
  if (typeof row !== 'object' || row === null) return null
  const r = row as Record<string, unknown>
  if (typeof r.name !== 'string' || !/^[a-z][a-z0-9-]{0,63}$/.test(r.name)) return null
  if (typeof r.model !== 'string' || !r.model) return null
  return { name: r.name, model: r.model, readOnly: r.read_only !== false, use: typeof r.use === 'string' ? r.use : '' }
}

// The prompt replaces the session's system prompt for the agent, so it says what a subagent has to know.
export function rungPrompt(r: Rung): string {
  return [
    `You are a Claude Code subagent on the ${r.name} rung. Do the task in your prompt, all of it and nothing beyond it.`,
    r.readOnly
      ? `You are read-only. Your tools are ${READ_ONLY_TOOLS.join(', ')}. You have no shell and cannot change a file. If the task needs a command or a write, say so in your report; never claim that you ran or changed anything.`
      : 'Read a file before you change it. Follow the instruction files of the repository. Keep a change as small as the task allows. Run the check that your prompt names, and report its real result, red or green.',
    'Your caller sees only your final report. Put the result first. Then give the absolute path of each file that matters, the evidence, and what you could not do. Do not write the report to a file unless your prompt asks for one.',
  ].join('\n\n')
}

// Called from native/registry.ts. `rows`: `claude_rungs` of the status answer; an older agents-inc sends none.
// `taken`: names that already have a type. A second registration of a name replaces the first, so a clash is skipped.
// Every failure is one debug line; the other types and the session go on.
export async function registerClaudeRungs($: Rung$, rows: unknown, taken: readonly string[]): Promise<void> {
  if (!Array.isArray(rows)) {
    $.ui.log('agents-inc rungs: not registered: agents-inc status gave no claude_rungs (is agents-inc older than the mod?)', { to: 'debug' })
    return
  }
  const used = new Set(taken)
  for (const row of rows) {
    const r = rungOf(row)
    if (r === null || used.has(r.name)) {
      $.ui.log(`agents-inc rungs: not registered: ${r === null ? `unusable row ${JSON.stringify(row)}` : `${r.name} is already an agent type of this mod`}`, { to: 'debug' })
      continue
    }
    used.add(r.name)
    try {
      await $.agent.register({
        name: r.name,
        description: `Claude ${r.model}, the ${r.name} rung${r.readOnly ? `, read-only (${READ_ONLY_TOOLS.join(', ')})` : ''}. ${r.use} Use it in place of general-purpose with model ${r.model}.`,
        prompt: rungPrompt(r),
        model: r.model,
        // No `tools` on a type that may write: it takes the parent's, like any native subagent.
        ...(r.readOnly ? { tools: READ_ONLY_TOOLS } : {}),
      })
    } catch (err) {
      $.ui.log(`agents-inc rungs: ${r.name} not registered: $.agent.register failed: ${String((err as Error)?.message ?? err)}`, { to: 'debug' })
    }
  }
}
