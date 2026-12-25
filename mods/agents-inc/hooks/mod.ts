import type { Register } from 'claude-code'
import { register as relay, registerRelay } from './relay'
import { registerLunaAgent } from './luna'
import { register as native, registerNativeAgents } from './native/registry'
import { register as boardPane, PANE as BOARD_PANE, POLL_MS as BOARD_POLL_MS, TITLE as BOARD_TITLE } from './board'
import { liveTeams, parseTeam, summary, teamKey, TEAM_PREFIX } from './board-teams'
import { board, buildBoard, dirTime, hasActivity, ingestAgents, noteStep, resetMem, RUNS as BOARD_RUNS, runFrom, sessionRunNames, stepDue } from './board-model'

// hooks.json allows one hooks module per plugin, and a module may register session.start once,
// so this entry owns session.start and hands it to every feature.
// The host hands back a Timer ({ cancel }); a plain function is accepted too.
const RUNS_CHECK_MS = 30_000
const RUNS_GIT_TIMEOUT_MS = 2_000 // the poll waits for git, so git gets little time
const RUNS_BACKOFF_MS = 300_000 // wait after a git call that failed or timed out

const cancelPoll = (h: unknown): void => {
  if (typeof h === 'function') h()
  else if (h && typeof (h as { cancel?: unknown }).cancel === 'function') (h as { cancel: () => void }).cancel()
}

export const register: Register = (on, options) => {
  on('session.start', async ($, e, next) => {
    await registerLunaAgent($, e)
    // Board (spec 050): the one poll behind the pane. `$` calls stay inline here (host loader rule); every decision is a
    // pure function in board-model.ts. Zero model calls: the agent list, transcript tails and dispatch run files only.
    resetMem(board)
    board.endedId = ''
    board.teamName = String((e as any).cwd ?? '').split('/').filter(Boolean).pop() ?? ''
    try {
      await $.command.register({ name: 'board', description: 'Open the Board: what needs you, trouble, and what each delegate is doing' })
    } catch {
      // the command stays unregistered; the pane still opens on its first event
    }
    for (const [name, description] of [
      ['board-send', 'Send text to another Team\'s Chief: /board-send <teamRef> <text> (Board fills the ref)'],
      ['board-memo', 'Send a Memo to one of your own delegates: /board-memo <agentRef> <text>'],
      ['board-tell', 'Ask another Team\'s Chief to tell its delegate: /board-tell <teamRef> <delegate> <text>'],
    ] as const) {
      try {
        await $.command.register({ name, description })
      } catch {
        // an unregistered command only means the operator cannot type it
      }
    }
    // One poll per process: a new session.start cancels the previous interval and bumps the generation.
    cancelPoll(board.stop)
    board.pollGen++
    board.stop = $.clock.every(BOARD_POLL_MS, async () => {
      if (board.busy) return
      // This tick's generation: after every await, a changed one (new session.start, /clear, session end) means stop
      // before any write, so an old tick never overwrites new state or republishes an ended session's key.
      const mine = board.pollGen
      board.busy = true
      try {
        const now = Number(await $.clock.now())
        if (!board.start) board.start = now
        let listed: any[] = []
        try {
          listed = ((await $.agent.list()) as any[]) ?? []
        } catch {
          listed = []
        }
        if (mine !== board.pollGen) return
        ingestAgents(board, listed, now)
        // Dispatch keeps its runs under the cwd only when git ignores .scratch (dispatch.py default_parent). The folder
        // it uses otherwise is not known here, so Board only says so. Checked again now and then: .gitignore can change.
        if (now >= board.runsAt) {
          let note: string | undefined
          try {
            const cwd = String(await $.session.cwd())
            const r = await $.process.run(['git', '-C', cwd, 'check-ignore', '-q', '.scratch/'], { timeoutMs: RUNS_GIT_TIMEOUT_MS })
            if (r.exitCode === 1) note = 'dispatch runs not visible: .scratch not ignored'
            else if (r.exitCode > 1) note = 'dispatch runs not visible: git cannot check .scratch'
            else note = ''
          } catch {
            note = undefined // unknown: keep the line as it was
          }
          // The wait is counted from the end of the call, which may have been slow.
          const done = Number(await $.clock.now())
          if (mine !== board.pollGen) return
          board.runsAt = done + (note === undefined ? RUNS_BACKOFF_MS : RUNS_CHECK_MS)
          if (note !== undefined) {
            if (note !== (board.runsNote ?? '')) $.ui.invalidate('ui.render')
            board.runsNote = note
          }
        }
        for (const a of listed) {
          if (a.status !== 'running' || !stepDue(board, a.id, now)) continue
          try {
            const msgs = await $.session.messages({ agentId: a.id, as: 'api' })
            noteStep(board, a.id, msgs && typeof msgs === 'object' && 'deny' in (msgs as object) ? undefined : msgs, now)
          } catch {
            noteStep(board, a.id, undefined, now)
          }
          if (mine !== board.pollGen) return
        }
        let names: string[] = []
        try {
          names = ((await $.fs.list(BOARD_RUNS)) as Array<{ name: string; kind: string }>).filter(x => x.kind === 'dir').map(x => x.name)
        } catch {
          names = []
        }
        if (mine !== board.pollGen) return
        for (const name of sessionRunNames(names, board.start)) {
          if (mine !== board.pollGen) return
          let newest: number | undefined
          try {
            const files = ((await $.fs.list(`${BOARD_RUNS}/${name}`)) as Array<{ kind: string; mtimeMs: number }>).filter(x => x.kind === 'file')
            newest = files.length ? Math.max(...files.map(f => Number(f.mtimeMs) || 0)) : dirTime(name)
          } catch {
            newest = undefined
          }
          const had = board.runs[name]
          if (had && newest !== undefined && newest <= had.newest) continue
          let runJson: string | undefined
          let slotsJson: string | undefined
          let events: string | undefined
          try {
            runJson = (await $.fs.read(`${BOARD_RUNS}/${name}/run.json`)) as string
          } catch {
            runJson = undefined
          }
          try {
            slotsJson = (await $.fs.read(`${BOARD_RUNS}/${name}/slots.json`)) as string
          } catch {
            slotsJson = undefined
          }
          if (runJson === undefined) {
            try {
              events = (await $.fs.read(`${BOARD_RUNS}/${name}/events.jsonl`)) as string
            } catch {
              events = undefined
            }
          }
          if (mine !== board.pollGen) return
          board.runs[name] = runFrom(name, { runJson, slotsJson, events }, newest)
        }
        // Teams across sessions (spec 050 Phase 3): publish this session's own key, read the others, ignore stale heartbeats.
        // Never a shared counter: each key has one writer. Own Team is always the open one.
        try {
          let sid = board.sessionId
          if (!sid) {
            sid = String(await $.session.id())
            if (mine !== board.pollGen) return
            // After /clear the host may still answer with the ended id for a moment: publish nothing under it.
            if (board.endedId && sid === board.endedId) return
            board.endedId = ''
            board.sessionId = sid
          }
          const prior = buildBoard(board, now)
          await $.store.set(teamKey(sid), summary(sid, board.teamName, prior.needs.length, prior.working.length, now))
          if (mine !== board.pollGen || board.sessionId !== sid) {
            // the session changed while the write was in flight: take our own (old) key back out, nothing else
            await $.store.delete(teamKey(sid))
            return
          }
          const all: Array<[string, ReturnType<typeof parseTeam>]> = []
          for (const k of (await $.store.keys()) as string[]) {
            if (k.startsWith(TEAM_PREFIX) && k !== teamKey(sid)) all.push([k, parseTeam(k, await $.store.get(k))])
          }
          if (mine !== board.pollGen || board.sessionId !== sid) return
          board.teams = liveTeams(all.map(x => x[1]), sid, now)
          // Never delete another session's key: readers only ignore stale or malformed peers (S1: one writer per key).
        } catch {
          board.teams = [] // the store is unreadable: show no other Teams rather than stale ones
        }
        if (mine !== board.pollGen) return
        const built = buildBoard(board, now)
        const sig = JSON.stringify(built)
        board.board = built
        if (sig !== board.sig) {
          board.sig = sig
          $.ui.invalidate('ui.render')
        }
        // Open without taking focus on the first delegate or first NEEDS YOU row; stay closed with nothing to show.
        if (!board.opened && !board.closedByPerson && hasActivity(built)) {
          board.opened = true
          await $.ui.open({ id: BOARD_PANE, title: BOARD_TITLE })
        }
      } catch {
        // one failed poll changes nothing: the next one runs
      } finally {
        if (mine === board.pollGen) board.busy = false
      }
    })
    const legacyRoutes = await registerNativeAgents($, e)
    await registerRelay($, e, legacyRoutes)
    return next(e)
  })
  // The session ends. Only for the session this Board polls for (a stray end for another id changes nothing). `clear` and
  // `resume` keep the process: no session.start follows, so reset the Board and let the running poll continue under the new
  // id (it reads `$.session.id()` again). Any other reason stops the poll. Either way the old session's own key is removed.
  on('session.end', async ($, e, next) => {
    const ended = String((e as any).sessionId ?? '')
    const goesOn = (e as any).reason === 'clear' || (e as any).reason === 'resume'
    if (board.sessionId && ended === board.sessionId) {
      if (goesOn) {
        const { teamName, opened, closedByPerson } = board
        resetMem(board)
        board.teamName = teamName
        // The pane outlives a resume: one that the operator closed stays closed.
        if ((e as any).reason === 'resume') Object.assign(board, { opened, closedByPerson })
        board.endedId = ended
        board.pollGen++
        $.ui.invalidate('ui.render')
      } else {
        cancelPoll(board.stop)
        board.stop = undefined
        board.pollGen++
      }
      try {
        await $.store.delete(teamKey(ended))
      } catch {
        // readers ignore the key once its heartbeat is stale
      }
    } else if (goesOn && !board.sessionId) {
      // A second switch before a poll read the new id: this one is the ended id now, and a resume may bring the first back.
      board.endedId = ended
    }
    return next(e)
  })
  relay(on, options)
  // One set of loop hooks for luna and every guest type: the engine allows one registration per event.
  native(on, options)
  boardPane(on, options)
}
