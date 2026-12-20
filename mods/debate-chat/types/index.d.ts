export type ChatMsg = {
  /** file name, the sort key */
  name: string
  from: string
  model: string
  phase: string
  /** HH:MM:SS from the file name, or '' */
  time: string
  body: string
  /** front-matter keys other than from/model/phase, as "k: v" */
  extra: string[]
  /** times the file changed after it was first read */
  edits: number
}

export type ChatData = {
  dir: string
  msgs: ChatMsg[]
  /** epoch ms of the last poll, 0 before the first */
  polledAt: number
  /** why the last poll failed, '' when it worked */
  error: string
}

declare module 'claude-code' {
  interface PluginState {
    'debate-chat': { data: Shaped<ChatData>; dir: Shaped<string> }
  }
}
