// Spec 053 (A12): a synthetic first prompt of a guest agent, sized per part from the measured capture (research R8).
// Every text is made up: no real instruction file, account, path or host sentence beyond the fixed openings the code
// matches on. Sizes are in characters; each part is padded or cut to its exact size.
import type { Msg } from './loop'

type Tool = { name: string; description: string; mcp?: boolean }

export const SIZES = {
  system: 9_639,
  memorySection: 2_764, // inside `system`
  sandbox: 10_320,
  instructions: 5_687,
  deferred: 4_893,
  skills: 2_897,
  autoMemory: 1_801,
  autoMode: 1_783,
  environment: 1_593,
  context: 878,
  handback: 419,
  coordinator: 2_308, // conversation 32,979 less the nine blocks above and a 400-character brief
  brief: 400,
  catalog: 38_259,
  tools: 153,
  mcpTools: 130,
} as const

const WORDS = ['amber', 'basalt', 'cinder', 'delta', 'ember', 'fjord', 'garnet', 'harbor', 'indigo', 'juniper', 'kelp', 'lumen', 'mica', 'nectar', 'onyx', 'pebble', 'quartz', 'resin', 'sable', 'tundra']
// Made-up prose of an exact length.
export function filler(n: number, seed = 0): string {
  let out = ''
  for (let i = 0; out.length < n; i++) out += `${WORDS[(i * 7 + seed) % WORDS.length]}${i % 11 === 10 ? '.\n' : ' '}`
  return out.slice(0, n)
}
// A body of exact total length: `head`, then filler.
// One line, no sentence ends: `catalog` keeps the first sentence of an MCP description.
const oneLine = (n: number, head: string, seed: number) => (head + filler(n, seed).replace(/[.\n]/g, ' ')).slice(0, n)
const sized = (n: number, head: string, seed: number) => (head + filler(n, seed)).slice(0, n)

// A whole reminder of exact length, with or without attributes on the tag.
export function reminder(n: number, body: (room: number) => string, attrs = ''): string {
  const open = `<system-reminder${attrs ? ` ${attrs}` : ''}>`
  const close = `</system-reminder${attrs ? ` ${attrs}` : ''}>`
  const text = body(n - open.length - close.length)
  return `${open}${text.padEnd(n - open.length - close.length, ' ').slice(0, n - open.length - close.length)}${close}`
}

export const BRIEF = sized(SIZES.brief, 'Count the lines in the file named in the brief and report the number. ', 3)

export const SYSTEM = (() => {
  const memory = sized(SIZES.memorySection, '# Memory\nThis section explains where made-up notes are stored and how to add one.\n', 1)
  const rest = [
    '# Harness\n', '# Context management\n', '# Session guidance\n', '# Environment\n',
  ]
  const room = SIZES.system - memory.length - 3 // two joins of 2 chars are added by the loop; the fixture holds the sections joined by \n\n
  const per = Math.floor(room / rest.length)
  const parts = [sized(per, rest[0], 5), memory, ...rest.slice(1).map((h, i) => sized(per, h, 6 + i))]
  const joined = parts.join('\n')
  return joined.length > SIZES.system ? joined.slice(0, SIZES.system) : joined + filler(SIZES.system - joined.length, 9)
})()

const names = (prefix: string, n: number) => Array.from({ length: n }, (_, i) => `${prefix}${WORDS[i % WORDS.length]}_${i}`)

const instructionFile = (path: string, kind: string, n: number, seed: number) =>
  sized(n, `Contents of ${path} (${kind}):\n\n`, seed) + '\n'

export const INSTRUCTIONS = reminder(SIZES.instructions, room => {
  const head = 'Codebase and user instructions are shown below. Be sure to adhere to these instructions.\n\n'
  const files = [
    instructionFile('/home/user/.example/AGENTS.md', 'machine instructions', 2_950, 11),
    instructionFile('/home/user/work/AGENTS.md', 'workspace instructions', 640, 12),
    instructionFile('/home/user/work/repo/AGENTS.md', 'repository instructions', room - head.length - 2_950 - 640 - 6, 13),
  ]
  return head + files.join('\n')
})

// One merged block: deferred tool names, skill names, sandbox note and the environment section in one reminder
// (the shape a real session may send, research R3.3).
const DEFERRED_ONLY = SIZES.deferred
const SKILLS_ONLY = SIZES.skills
export const MERGED = reminder(DEFERRED_ONLY + SKILLS_ONLY + SIZES.sandbox + SIZES.environment, room => {
  const deferred = `The following deferred tools are now available via ToolSearch.\n${names('Deferred', 400).join('\n')}\n`.slice(0, DEFERRED_ONLY).padEnd(DEFERRED_ONLY, '\n')
  const skills = `The following skills are available for use with the Skill tool:\n${names('skill-', 400).map(n => `- ${n}`).join('\n')}\n`.slice(0, SKILLS_ONLY).padEnd(SKILLS_ONLY, '\n')
  const sandbox = sized(SIZES.sandbox, '## Bash command sandbox\nBy default, Bash commands run inside an OS-level sandbox (made up). Made-up allow and deny lists follow.\n', 21)
  const env = sized(SIZES.environment, '# Environment\nYou have been invoked in the following environment:\n - Platform: test\n', 22)
  return deferred + skills + sandbox + env
})

export const AUTO_MEMORY = reminder(SIZES.autoMemory, room => sized(room, "Auto-memory is shown below.\n\nContents of /home/user/.example/memory/MEMORY.md (user's auto-memory):\n\n", 31))
export const AUTO_MODE = reminder(SIZES.autoMode, room => sized(room, '## Auto mode rules\nIn auto mode an automated check reviews tool calls. Made-up rules follow.\n', 32))
export const CONTEXT = reminder(SIZES.context, room => sized(room, "As you answer the user's questions, you can use the following context:\n# gitStatus\nMade-up branch state.\n", 33))
export const HANDBACK_NOTE = reminder(SIZES.handback, room => sized(room, 'Your final report is delivered through SubagentHandback: call SubagentHandback({message: <your full report>}) last.\n', 34))
// The first block, with an attribute on the tag and the fixed opening text of the coordinator history.
export const COORDINATOR = reminder(SIZES.coordinator, room => sized(room, '\nWhat the user said to the coordinator session that started this agent, copied in when this agent was spawned:\n', 35), 'id="c0ffee"')

const text = (t: string): Msg => ({ role: 'user', content: [{ type: 'text', text: t }] })
export const MESSAGES: Msg[] = [text(COORDINATOR), text(INSTRUCTIONS), text(MERGED), text(AUTO_MEMORY), text(AUTO_MODE), text(CONTEXT), text(HANDBACK_NOTE), text(BRIEF)]

export const TYPES = [
  'declare module "claude-code" {', '  interface BuiltinToolInputs {',
  ...['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'Skill', 'Agent'].flatMap(n => [`    ${n}: {`, `      /** The made-up first argument of ${n}. */`, '      target: string', '      /** An optional made-up second argument. */', '      option?: string', '    }']),
  '  }', '}',
].join('\n')

const MCP_DESC = 185 // tuned so the catalog lands near SIZES.catalog
const CORE = ['Bash', 'Read', 'Write', 'Edit', 'Glob', 'Grep', 'Skill', 'Agent']
// 153 tools, 130 of them MCP or orchestration tools; the catalog text built from them (`catalog` in loop.ts) lands near SIZES.catalog.
export function tools(): Tool[] {
  const plain: Tool[] = CORE.map(name => ({ name, description: sized(426, `${name} does one made-up job. `, name.length), mcp: false }))
  const extra = SIZES.tools - SIZES.mcpTools - plain.length
  for (let i = 0; i < extra; i++) plain.push({ name: `Orchestrate${WORDS[i % WORDS.length]}${i}`, description: sized(300, 'Made-up orchestration tool. ', i), mcp: false })
  const mcp = names('mcp__made-up-server__', SIZES.mcpTools).map((name, i) => ({ name, description: oneLine(MCP_DESC, `Made-up MCP tool ${i} `, i + 40), mcp: true }))
  return [...plain, ...mcp]
}
