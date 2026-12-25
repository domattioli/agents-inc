// Spec 050 Phase 1: Board, the one pane of the agents-inc mod. Mechanical state only, zero model calls.
// Host loader rule: `$` appears only as `$.noun.event(...)` at call sites; never passed, bound or read as a value, and
// every event name is a literal. The poll that feeds it starts in mod.ts's session.start (one registration per event).
import type { Register } from 'claude-code'
import { alias, board, buildBoard, clearHold, clip, noteHold, RUNS, STOP_TEXT, STOPPABLE } from './board-model'
import { extractMainTurnAnswer, ingestTurn, itemKey } from './board-items'
import { keyAction, printable, renderBoard } from './board-render'
import { afterFill, closesOnSubmit, regionLines, replyText } from './board-reply'
import { cancelArgv, eventLines, refuseStop, rowName, runRegion, stopAnswer, STOP_TIMEOUT_MS, TAIL_BYTES } from './board-run'
import type { Detail } from './board-run'
import type { Line } from './board-render'
import { fillMemo, fillSend, isPerson, liveTeams, MEMO_CMD, parseTeam, screenText, TEAM_PREFIX, teamKey, parseMemo, parseSend, parseTell, planSend, SEND_CMD, settle, TELL_CMD } from './board-teams'

export const PANE = 'Board'
export const TITLE = 'Board'
export const POLL_MS = 2000

export const register: Register = on => {
  // The host announces an operator hold with this event (spike S3). The agent's status stays `running`, so the event
  // is the only signal. A hold in the main session has no agent id and makes no row.
  on('classic.PermissionRequest', async ($, e, next) => {
    const now = Number(await $.clock.now())
    if (noteHold(board, e as any, now)) {
      board.board = buildBoard(board, now) // a second prompt replaces the first hold's text at once, not at the next poll
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })
  on('classic.Notification', async ($, e, next) => {
    board.notice = String((e as any).message ?? '')
    return next(e)
  })
  // The host sends no "prompt answered" event. A hold ends when its agent stops, when its status changes (next poll), or
  // when the held tool finishes: PostToolUse, PostToolUseFailure, or PermissionDenied from the same agent. Limit: an
  // approved tool stays shown as NEEDS YOU while it runs, until PostToolUse. PermissionRequest carries no tool_use_id,
  // so the match is by agent_id; a main-session event has none and clears nothing.
  on('classic.SubagentStop', async ($, e, next) => {
    clearHold(board, String((e as any).agent_id ?? ''))
    return next(e)
  })
  on('classic.PostToolUse', async ($, e, next) => {
    if (clearHold(board, String((e as any).agent_id ?? ''))) {
      board.board = buildBoard(board, Number(await $.clock.now()))
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })
  on('classic.PostToolUseFailure', async ($, e, next) => {
    if (clearHold(board, String((e as any).agent_id ?? ''))) {
      board.board = buildBoard(board, Number(await $.clock.now()))
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })
  on('classic.PermissionDenied', async ($, e, next) => {
    if (clearHold(board, String((e as any).agent_id ?? ''))) {
      board.board = buildBoard(board, Number(await $.clock.now()))
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })

  // CoS markers: read the final answer of a successful main-loop turn (spec 050 T023). No model call, no `next` change.
  on('turn.complete', { reason: 'answer' }, async ($, e, next) => {
    const turn = extractMainTurnAnswer(e)
    if (turn) {
      const now = Number(await $.clock.now())
      ingestTurn(board.items, String((e as any).sessionId ?? ''), turn, now)
      board.board = buildBoard(board, now)
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })

  // Send and Memo through the chat composer. The operator's own Enter on the slash command is the deliberate act; a run that
  // came from a plugin, the model or the bridge is refused, so a CoS marker or reply can never send. Plugin provenance stays.
  const finish = (plan: ReturnType<typeof planSend>, text: string, result: unknown, now: number) => {
    const out = settle(plan, text, result, board.items, board.sent, now)
    board.board = buildBoard(board, now)
    return { text: out.delivered ? (plan.how === 'fyi' ? "FYI queued for that Team's Chief." : 'Queued.') : (out.line ?? 'not delivered') }
  }
  const failed = (err: unknown) => ({ isDelivered: false, reason: String((err as Error)?.message ?? 'send failed') })
  const NOT_PERSON = { text: 'not delivered: only the operator typing this in the chat sends from Board' }
  on('command.run', { command: SEND_CMD }, async ($, e) => {
    if (!isPerson((e as any).origin)) return NOT_PERSON
    // Candidates are read now, not from the last poll: every live team.* key, so a ref that became ambiguous or stale
    // is refused. Own key and stale heartbeats are left out (S1: the store cannot tell live from dead).
    const now0 = Number(await $.clock.now())
    const found: Array<ReturnType<typeof parseTeam>> = []
    for (const k of (await $.store.keys()) as string[]) if (k.startsWith(TEAM_PREFIX)) found.push(parseTeam(k, await $.store.get(k)))
    const fresh = liveTeams(found, board.sessionId, now0)
    const p = parseSend(String((e as any).args ?? ''), fresh)
    if (!p.ok) return { text: p.line }
    const bad = screenText(p.text)
    if (bad) return { text: `not delivered: ${bad}` }
    const plan = planSend(p.target, p.text, board.sessionId)
    const tooBig = screenText(plan.text) // the 64 KiB cap applies to the final payload, prefix included
    if (tooBig) return { text: `not delivered: ${tooBig}` }
    let result: unknown
    try {
      result = await $.session.send({ to: plan.to, text: plan.text })
    } catch (err) {
      result = failed(err)
    }
    const r = finish(plan, p.text, result, Number(await $.clock.now()))
    $.ui.invalidate('ui.render')
    return r
  })
  on('command.run', { command: MEMO_CMD }, async ($, e) => {
    if (!isPerson((e as any).origin)) return NOT_PERSON
    // One snapshot of `$.agent.list()` decides both the ref and the status, so a ref cannot resolve against one view and
    // be judged against another. Candidates: what the host lists now plus agents seen earlier that it no longer lists
    // (a Worker that has gone resolves, then is refused as finished).
    let listed: Array<{ id?: string; type?: string; status?: string }> = []
    let listFailed = false
    try {
      listed = ((await $.agent.list()) as typeof listed) ?? []
    } catch {
      listFailed = true
    }
    const cand = new Map<string, { id: string; alias: string }>()
    for (const a of Object.values(board.agents)) cand.set(a.id, { id: a.id, alias: alias(a.type) })
    for (const a of listed) if (typeof a.id === 'string') cand.set(a.id, { id: a.id, alias: alias(String(a.type ?? board.agents[a.id]?.type ?? '')) })
    const p = parseMemo(String((e as any).args ?? ''), [...cand.values()], board.sessionId, board.teamName)
    if (!p.ok) return { text: p.line }
    const bad = screenText(p.text)
    if (bad) return { text: `not delivered: ${bad}` }
    const plan = planSend(p.target, p.text, board.sessionId)
    const tooBig = screenText(plan.text) // the 64 KiB cap applies to the final payload, prefix included
    if (tooBig) return { text: `not delivered: ${tooBig}` }
    // D91: a Memo never starts a resume. A `{ agentId }` send to a finished subagent makes the host resume it from its
    // transcript, so send only while that same snapshot lists the agent as running. Known limit: a Worker that
    // finishes between this check and delivery is still resumed by the host (no atomic check-and-send exists).
    let result: unknown
    const target = p.target
    const running = !listFailed && target.kind === 'memo' && listed.some(a => a.id === target.agentId && a.status === 'running')
    if (listFailed) result = { isDelivered: false, reason: 'could not check that the worker is running' }
    else if (!running) result = { isDelivered: false, reason: 'worker finished' }
    if (running) {
      try {
        result = await $.session.send({ to: plan.to, text: plan.text })
      } catch (err) {
        result = failed(err)
      }
    }
    const r = finish(plan, p.text, result, Number(await $.clock.now()))
    $.ui.invalidate('ui.render')
    return r
  })
  on('command.run', { command: TELL_CMD }, async ($, e) => {
    if (!isPerson((e as any).origin)) return NOT_PERSON
    const now0 = Number(await $.clock.now())
    const found: Array<ReturnType<typeof parseTeam>> = []
    for (const k of (await $.store.keys()) as string[]) if (k.startsWith(TEAM_PREFIX)) found.push(parseTeam(k, await $.store.get(k)))
    const fresh = liveTeams(found, board.sessionId, now0)
    const p = parseTell(String((e as any).args ?? ''), fresh)
    if (!p.ok) return { text: p.line }
    const bad = screenText(p.text)
    if (bad) return { text: `not delivered: ${bad}` }
    const plan = planSend(p.target, p.text, board.sessionId)
    const tooBig = screenText(plan.text) // the 64 KiB cap applies to the final payload, prefix included
    if (tooBig) return { text: `not delivered: ${tooBig}` }
    let result: unknown
    try {
      result = await $.session.send({ to: plan.to, text: plan.text })
    } catch (err) {
      result = failed(err)
    }
    const r = finish(plan, p.text, result, Number(await $.clock.now()))
    $.ui.invalidate('ui.render')
    return r
  })

  on('ui.close', { id: PANE }, async ($, e, next) => {
    if ((e as any).origin?.kind === 'person') board.closedByPerson = true
    board.detail = undefined // a closed Board reads no events
    return next(e)
  })

  // Reopen: asked open and focused. Escape returns keys; the pane stays. It resets the person's close, so the poll may open again.
  on('command.run', { command: 'board' }, async $ => {
    board.closedByPerson = false
    board.opened = true
    await $.ui.open({ id: PANE, title: TITLE, focus: true })
    return { text: 'Board opened.' }
  })

  // Keys come from the footer Client. They move the selection or act on it; the actions use the person's own press.
  // With the reply region open: x closes it, a digit fills the chat box with that quick reply (the operator presses
  // Enter in chat), and a `reply` message fills free text. Nothing here sends: no `$.session.send` for replies.
  on('ui.message', { requestId: PANE }, async ($, e, next) => {
    const data = ((e as any).data ?? {}) as { kind?: string; key?: string; text?: string }
    const open = board.reply ? board.items.items.find(i => i.id === board.reply!.itemId) : undefined
    if (board.reply && !open) board.reply = undefined
    if (open && board.reply && (data.kind === 'reply' || (data.kind === 'key' && typeof data.key === 'string'))) {
      const text = data.kind === 'reply' ? String(data.text ?? '').trim() : (replyText(open, String(data.key)) ?? '')
      if (data.kind === 'key' && data.key === 'x') board.reply = undefined
      else if (text) {
        const r = await $.prompt.fill({ text, mode: 'replace' })
        board.reply = afterFill(board.reply, text, (r as any)?.isFilled)
        board.fillHint = true
      }
      $.ui.invalidate('ui.render')
      return next(e)
    }
    if (data.kind !== 'key' || typeof data.key !== 'string') return next(e)
    board.fillHint = false
    board.said = ''
    if (board.detail && data.key === 'x') {
      board.detail = undefined
      $.ui.invalidate('ui.render')
      return next(e)
    }
    const r = keyAction(board.board, board.selected, data.key)
    // The run region belongs to the selected row: it closes when the selection moves, so `s` never acts on another run.
    if (r.selected !== board.selected) board.detail = undefined
    board.selected = r.selected
    if (r.act === 'dismiss' && r.entry) {
      board.dismissed[r.entry.key] = true
      board.board = buildBoard(board, Number(await $.clock.now()))
    } else if (r.act === 'reply' && r.entry?.teamId) {
      board.reply = undefined
      await $.prompt.fill({ text: fillSend({ id: r.entry.teamId }), mode: 'replace' })
      board.fillHint = true
    } else if (r.act === 'memo' && r.entry?.agentId) {
      board.reply = undefined
      await $.prompt.fill({ text: fillMemo({ id: r.entry.agentId }), mode: 'replace' })
      board.fillHint = true
    } else if (r.act === 'reply' && r.entry) {
      const item = board.items.items.find(i => itemKey(i) === r.entry!.key)
      if (item) board.reply = { itemId: item.id }
    } else if (r.act === 'open' && r.entry?.agentId) {
      await $.ui.view({ agentId: r.entry.agentId })
    } else if (r.act === 'open' && r.entry?.runId) {
      const mine: Detail = { runId: r.entry.runId }
      const file = `${RUNS}/${mine.runId}/events.jsonl`
      board.reply = undefined
      board.detail = mine
      const load = async (): Promise<void> => {
        let text = ''
        try {
          const { size } = await $.fs.stat(file)
          const offset = Math.max(0, size - TAIL_BYTES)
          text = (await $.fs.read(file, { offset, length: size - offset })) as string
        } catch {
          text = '' // no events file yet
        }
        const lines = eventLines(text)
        if (board.detail !== mine || JSON.stringify(lines) === JSON.stringify(mine.lines)) return
        mine.lines = lines
        $.ui.invalidate('ui.render')
      }
      await load()
      // Follow the run while its region is open. A closed or replaced region, or a new session, ends this timer.
      const timer: any = $.clock.every(POLL_MS, async () => {
        if (board.detail === mine) await load()
        else if (typeof timer === 'function') timer()
        else timer?.cancel?.()
      })
    } else if (r.act === 'stop' && r.entry?.agentId) {
      // A message to a finished agent resumes it, and the row can be one poll old: ask again before sending.
      const { agentId } = r.entry
      const name = rowName(r.entry)
      const session = board.stopping // a new session says nothing about an old row
      let said: string
      try {
        const listed = ((await $.agent.list()) as Array<{ id: string; status: string }>) ?? []
        const status = listed.find(a => a.id === agentId)?.status
        if (!status || !STOPPABLE.has(status)) said = `not stopped: ${name}: ${status ? `worker is ${status}` : 'worker finished'}`
        else {
          const sent = (await $.session.send({ to: { agentId }, text: STOP_TEXT })) as { isDelivered?: boolean; reason?: string } | undefined
          said = sent?.isDelivered === true ? `stop requested: ${name}` : `not stopped: ${name}: ${sent?.reason ?? 'no reason given'}`
        }
      } catch (err) {
        said = `not stopped: ${name}: ${String((err as Error)?.message ?? err)}`
      }
      if (board.stopping === session) board.said = said
    } else if (r.act === 'stop' && r.entry?.runId) {
      // The run id is taken from the row now. A refresh while this waits moves rows, never this target.
      const runId = r.entry.runId
      const name = rowName(r.entry)
      const stopping = board.stopping
      if (stopping[runId]) board.said = `already stopping ${name}`
      else {
        stopping[runId] = true
        board.said = `stopping ${name}…`
        $.ui.invalidate('ui.render')
        let said: string
        try {
          let runJson: string | undefined
          try {
            runJson = (await $.fs.read(`${RUNS}/${runId}/run.json`)) as string
          } catch {
            runJson = undefined
          }
          const why = refuseStop(runId, Boolean(await $.fs.exists(`${RUNS}/${runId}`)), runJson)
          said = why ? `not stopped: ${name}: ${why}` : stopAnswer(name, await $.process.run(cancelArgv(String(await $.session.cwd()), runId), { timeoutMs: STOP_TIMEOUT_MS }))
        } catch (err) {
          said = `not stopped: ${name}: ${String((err as Error)?.message ?? err)}`
        }
        delete stopping[runId]
        if (board.stopping === stopping) board.said = said // a new session says nothing about an old run
      }
    }
    $.ui.invalidate('ui.render')
    return next(e)
  })

  // The Item closes only when the operator's own chat submission carries exactly the text Board filled for it.
  on('prompt.submit', async ($, e, next) => {
    board.fillHint = false
    if (closesOnSubmit(board.reply, e as any)) {
      const item = board.items.items.find(i => i.id === board.reply!.itemId)
      if (item) {
        board.dismissed[itemKey(item)] = true
        board.sent.push(board.reply!.pending!)
      }
      board.reply = undefined
      board.board = buildBoard(board, Number(await $.clock.now()))
      $.ui.invalidate('ui.render')
    }
    return next(e)
  })

  on('ui.render', { component: 'Pane' }, async ($, e, next) => {
    if (String((e as any).requestId ?? '') !== PANE) return next(e)
    const { Box, Text, Client } = $.ui.resolve(e) as any
    const columns = Number((e as any).props?.bodyColumns ?? (e as any).viewport?.columns ?? 80)
    const r = renderBoard(board.board, { width: columns, selected: board.selected })
    const item = board.reply ? board.items.items.find(i => i.id === board.reply!.itemId) : undefined
    const run = !item && board.detail && !r.narrow ? board.runs[board.detail.runId] : undefined
    const region = item
      ? regionLines(item, Number(await $.clock.now()), board.sent, columns)
      : run
        ? runRegion(run, alias(run.model), board.detail!, Number(await $.clock.now()), columns)
        : []
    // Host fact: no API returns the keys to the composer (ui.focus only moves the ring inside the pane; a re-open cannot
    // drop focus). After a fill the Board keeps the keys until the operator presses Escape.
    const footer = board.fillHint ? 'Esc, then type' : item ? `1-${Math.max(3, item.options.length)} fill reply  x close` : run ? `${clip(r.footer, columns - 9)}  x close` : r.footer
    const spans = (line: Line, key: string) =>
      line.length === 0 ? (
        <Text key={key}> </Text>
      ) : (
        <Text key={key}>
          {line.map((s, i) => (
            <Text key={i} color={s.color} dimColor={s.dim}>{printable(s.t)}</Text>
          ))}
        </Text>
      )

    return (
      <Box flexDirection="column">
        {r.lines.map((l, i) => spans(l, 'l' + i))}
        {region.map((l, i) => spans(l, 'r' + i))}
        {board.runsNote ? spans([{ t: clip(board.runsNote, columns), dim: true }], 'runs') : null}
        {board.said && !r.narrow ? spans([{ t: board.said }], 'said') : null}
        {footer ? <Text key="gap"> </Text> : null}
        {footer && Client ? <Client key="footer" module="./board-footer.tsx" props={{ keys: footer, hint: r.hint }} height={1} /> : null}
        {footer && !Client ? <Text key="footer" dimColor>{footer}</Text> : null}
      </Box>
    )
  })
}
