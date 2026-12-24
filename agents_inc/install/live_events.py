"""Spec 027: live provider events for `agents-inc dispatch`.

EventSink appends one JSON envelope per line to <run dir>/events.jsonl while the delegate runs. The streaming
runner (_stream_run) feeds provider stdout lines to a callback as they arrive."""
from __future__ import annotations
import codecs
import contextlib
import io
import json
import os
import queue
import selectors
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

LINE_CAP = 64 * 1024  # bytes of one stored provider line (FR-009)
TOTAL_CAP = 64 * 1024 * 1024  # bytes of events.jsonl before provider events stop (FR-009)
EVENTS_FILE = "events.jsonl"
DRAIN_IDLE_S = 1.0  # after the leader ended: stop reading a pipe that stays open and silent this long
DRAIN_CAP_S = 10.0  # after the leader ended: stop reading a pipe that stays open, silent or not, after this long
LATE_READS = 32  # after DRAIN_CAP_S: at most this many more reads, and only while bytes are waiting
# The lines _stream_run adds to stderr. No numbers in them: stderr is matched for HTTP status codes.
CUT_NOTE = "agents-inc: output may be cut: a process still held a pipe open when reading stopped"
STOPPED_NOTE = "agents-inc: stopped a process of the delegate that still held its output"
UNSEEN_NOTE = "agents-inc: live view: lines not delivered"
STDERR_NOTES = (CUT_NOTE, STOPPED_NOTE, UNSEEN_NOTE)
_POPEN = subprocess.Popen  # bound at import: tests patch subprocess.Popen with a Mock factory
CHILD_START = None  # callable(pid) the dispatch run sets: told the pid of every delegate process once it runs (FR-012)
# Set when a process that was not stopped still held an output pipe as reading ended: it can still write. The dispatch
# run clears it before its delegate starts and never ends green with it set.
PIPE_LEFT_OPEN = threading.Event()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _cut(text: str, cap: int) -> str:
    return text.encode("utf-8", "replace")[:cap].decode("utf-8", "ignore")


class EventSink:
    """Envelope writer for <run dir>/events.jsonl (FR-001, FR-008, FR-009). Never raises into dispatch: any OSError
    disables the sink and sets `error`, which the run path copies to run.json `events_error`."""

    def __init__(self, run_dir, safe_writes: bool = False, line_cap: int = LINE_CAP, total_cap: int = TOTAL_CAP):
        self.path = Path(run_dir) / EVENTS_FILE
        self.error: str | None = None
        self._line_cap, self._total_cap = line_cap, total_cap
        self._lock = threading.Lock()
        self._seq = self._size = 0
        self._truncated = False
        self._fd: int | None = None
        # D51: under the broker never follow a planted link and never reuse a file.
        flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) if safe_writes else os.O_APPEND)
        try:
            self._fd = os.open(self.path, flags, 0o600)
        except OSError as exc:
            self.error = f"{type(exc).__name__}: {exc}"

    @property
    def active(self) -> bool:
        return self._fd is not None

    def _write(self, source: str, event: dict, cut: bool = False) -> None:
        self._seq += 1
        envelope = {"v": 1, "seq": self._seq, "ts": _now(), "source": source, "event": event}
        if cut:
            envelope["cut"] = True
        data = (json.dumps(envelope, ensure_ascii=False) + "\n").encode("utf-8")
        view = memoryview(data)
        while view:  # the line lands whole before the next provider line is read
            view = view[os.write(self._fd, view):]
        self._size += len(data)

    def emit(self, source: str, event: dict, cut: bool = False) -> None:
        with self._lock:
            if self._fd is None:
                return
            try:
                text = json.dumps(event, ensure_ascii=False)
                if not cut and len(text.encode("utf-8", "replace")) > self._line_cap:
                    event, cut = {"type": "raw", "text": _cut(text, self._line_cap)}, True
                if source != "agents-inc":  # lifecycle events always land; provider events stop at the total cap
                    if self._truncated:
                        return
                    if self._size + len(text) > self._total_cap:
                        self._truncated = True
                        self._write("agents-inc", {"type": "events.truncated", "cap_bytes": self._total_cap})
                        return
                self._write(source, event, cut)
            except OSError as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                self._close_locked()

    def line(self, source: str, text: str) -> None:
        """Store one provider stdout line: a JSON object as is, anything else as {"type": "raw", "text": ...}."""
        text = text.rstrip("\r\n")
        if len(text.encode("utf-8", "replace")) > self._line_cap:
            self.emit(source, {"type": "raw", "text": _cut(text, self._line_cap)}, cut=True)
            return
        try:
            event = json.loads(text)
        except ValueError:
            event = None
        self.emit(source, event if isinstance(event, dict) else {"type": "raw", "text": text})

    def _close_locked(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def close(self) -> None:
        with self._lock:
            self._close_locked()


def _kill_group(proc) -> bool:
    """True when the signal reached the group."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
        return True
    return False


def _group_has_members(pid: int) -> bool:
    """Asked right after the leader was reaped. False: the number is free for the system to reuse, never signal it."""
    if os.name == "nt":
        return False
    try:
        os.killpg(pid, 0)
    except OSError:
        return False
    return True


def _give_up_on_pipes(proc, busy=()) -> None:  # a grandchild may hold the pipes open
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe not in busy:  # close() waits for a thread blocked in a read or write on the same pipe
            with contextlib.suppress(Exception):
                pipe.close()


class _Drain:
    """What the main thread tells the pipe threads, and what they report back."""

    def __init__(self):
        self.leader_gone = threading.Event()
        self.stop_at: float | None = None  # monotonic time at which the threads stop, data or not
        self.gave_up = False  # a pipe was still open when its thread stopped
        self.cut = False  # an output pipe was still open when reading it stopped: output may be missing


def _reaches_end(pipe, wait: float = 1.0) -> bool:
    """True when no process holds the write end any more. Reads and drops what is still waiting. POSIX only."""
    end = time.monotonic() + wait
    with selectors.DefaultSelector() as selector:
        selector.register(pipe.fileno(), selectors.EVENT_READ)
        while (left := end - time.monotonic()) > 0 and selector.select(left):
            if not os.read(pipe.fileno(), 65536):
                return True
    return False


class _Viewer:
    """Hands lines to on_line on its own thread, so that a slow callback never delays reading a pipe."""

    def __init__(self, callback):
        self._callback = callback
        self._lines = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._put = self._started = 0
        self._stopped = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def add(self, line: str) -> None:
        with self._lock:
            self._put += 1
        self._lines.put(line)

    def _run(self) -> None:
        for line in iter(self._lines.get, None):
            with self._lock:
                if self._stopped:
                    return
                self._started += 1
            try:
                self._callback(line.rstrip("\r\n"))
            except Exception:
                pass  # a broken viewer never stops the delegate

    def close(self, wait: float | None) -> int:
        """Give the callback `wait` seconds (None: as long as it takes) for the lines still queued. No call starts
        after this returns. Returns the number of lines that were never handed over."""
        self._lines.put(None)
        if self.thread.ident is not None and (wait is None or wait > 0):
            self.thread.join(wait)
        with self._lock:
            self._stopped = True
            return self._put - self._started


def _wait_ready(pipe, event, drain):
    """Yield each time pipe is ready for event. End when the leader is gone and the pipe stayed idle, or at stop_at.
    Bytes already waiting in an output pipe at stop_at are still read (at most LATE_READS reads)."""
    late_reads = LATE_READS if event == selectors.EVENT_READ else 0
    with selectors.DefaultSelector() as selector:
        selector.register(pipe.fileno(), event)
        idle_since = None
        while True:
            late = drain.stop_at is not None and time.monotonic() >= drain.stop_at
            gone = drain.leader_gone.is_set()
            if late and late_reads <= 0:
                break
            if selector.select(0 if late else 0.05):
                late_reads -= late
                idle_since = None
                yield
            elif late:
                break
            elif gone:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since >= DRAIN_IDLE_S:
                    break
    drain.gave_up = True
    if event == selectors.EVENT_READ:  # a reader that reaches the end of the pipe leaves before this
        drain.cut = True


def _read_lines(pipe, drain):
    """The lines of a text pipe, as readline gives them. POSIX: never blocks, so the thread can always be stopped."""
    if os.name == "nt":  # select() takes no pipes on Windows: a held pipe keeps this thread until its holder ends
        try:
            yield from iter(pipe.readline, "")
        finally:
            pipe.close()
        return
    decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder(pipe.encoding)(pipe.errors), translate=True)
    parts: list[str] = []  # the pieces of a line that has no end yet; joined once, when it ends
    for _ in _wait_ready(pipe, selectors.EVENT_READ, drain):
        data = os.read(pipe.fileno(), 65536)
        first, *rest = decoder.decode(data, final=not data).split("\n")
        parts.append(first)
        if rest:
            yield "".join(parts) + "\n"
            for line in rest[:-1]:
                yield line + "\n"
            parts = [rest[-1]]
        if not data:
            break
    if partial := "".join(parts):
        yield partial


def _write_prompt(pipe, prompt: str, drain) -> None:
    if os.name == "nt":
        pipe.write(prompt)
        return
    os.set_blocking(pipe.fileno(), False)
    view = memoryview(prompt.encode(pipe.encoding, pipe.errors))
    for _ in _wait_ready(pipe, selectors.EVENT_WRITE, drain):
        view = view[os.write(pipe.fileno(), view):]
        if not view:
            break


def _lines(text: str):
    return (ln.rstrip("\r\n") for ln in text.splitlines())


def _communicate_run(proc, prompt, limit, on_line, mark):
    """Not a piped Popen (a test double): the old blocking path; its lines reach on_line after the fact."""
    from .runtime import kill_and_reap  # runtime imports this module: resolve late
    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=limit)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            _give_up_on_pipes(proc)
            stdout, stderr = "", ""
        rc, stderr = 124, f"{stderr or ''}{mark} {limit:g} s"
    except BaseException:  # cancellation (KeyboardInterrupt included): no detached delegate survives the supervisor
        kill_and_reap(proc)
        raise
    if on_line:
        for ln in _lines(stdout or ""):
            on_line(ln)
    return rc, stdout, stderr


def _stream_run(proc, prompt: str, limit: float | None, on_line=None, mark: str = "turn timeout after",
                on_start=None, on_end=None, every_line: bool = False) -> tuple[int, str, str]:
    """Drive a Popen started with text pipes and start_new_session=True. Write prompt, close stdin, hand each
    stdout line (no line end) to on_line as it arrives, and return (rc, stdout, stderr) with the full texts.

    limit seconds (None: no deadline): at expiry kill the process group, return rc 124 and stderr + "<mark> <limit> s",
    as launch() and run_codex always did. When the child ends but another process keeps a pipe open, read until the
    pipe is silent for DRAIN_IDLE_S (at most DRAIN_CAP_S, plus the bytes then waiting), kill what is left of the
    child's group and return the child's exit code. Output already read is always returned. on_line runs on its own
    thread; it has the same DRAIN_CAP_S after the child ended, and no call starts after this function returns.
    every_line: on_line gets every line instead, waiting until the deadline (no limit: as long as it takes); lines
    still missing at the deadline end the run like any expiry. A pipe that was still open when reading stopped, a
    stopped group member and lines on_line never got each add an "agents-inc:" line to stderr. Any other exception
    (KeyboardInterrupt included) kills the group and reaps the child before it propagates. on_start(pid) runs once
    the readers are up, on_end() once the child is reaped."""
    if not isinstance(proc, _POPEN) or proc.stdout is None:
        return _communicate_run(proc, prompt, limit, on_line, mark)
    from .runtime import kill_and_reap  # runtime imports this module: resolve late
    out_buf: list[str] = []
    err_buf: list[str] = []

    drain = _Drain()
    viewer = None if on_line is None else _Viewer(on_line)

    def pump(pipe, buf, view):
        try:
            for line in _read_lines(pipe, drain):
                buf.append(line)
                if view is not None:
                    view.add(line)
        except (OSError, ValueError):
            pass

    def feed():
        try:
            _write_prompt(proc.stdin, prompt, drain)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(Exception):
                proc.stdin.close()

    pipes = (proc.stdout, proc.stderr, proc.stdin)
    threads = [threading.Thread(target=pump, args=(proc.stdout, out_buf, viewer), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, err_buf, None), daemon=True),
               threading.Thread(target=feed, daemon=True)]

    def finish(cap: float) -> None:
        """The leader is gone: let the pipe threads drain for at most cap seconds, then close the pipes."""
        nonlocal members, stopped
        drain.stop_at = time.monotonic() + cap
        drain.leader_gone.set()
        for t in threads:
            if t.ident is None:
                continue
            until = max(time.monotonic(), drain.stop_at) + 1
            while t.is_alive() and time.monotonic() < until:
                members = members and _group_has_members(proc.pid)  # once empty it stays False
                t.join(0.05)
        # members of the child's own group that still hold a pipe (cap 0: the run is being cancelled)
        if cap and drain.gave_up and members and _group_has_members(proc.pid) and _kill_group(proc):
            stopped, members = True, False
        if cap and (any(t.is_alive() for t in threads[:2]) or (drain.cut and not (
                stopped and all(_reaches_end(pipe) for pipe in pipes[:2])))):  # cap 0: cancelled, pipes may be closed
            PIPE_LEFT_OPEN.set()
        _give_up_on_pipes(proc, [pipe for t, pipe in zip(threads, pipes) if t.is_alive()])

    def stderr_with_notes(stopped: bool, unseen: int) -> str:
        notes = []
        if drain.cut or any(t.is_alive() for t in threads[:2]):
            notes.append(CUT_NOTE)
        if stopped:
            notes.append(STOPPED_NOTE)
        if unseen:
            notes.append(UNSEEN_NOTE)
        text = "".join(err_buf)
        for note in notes:
            text += f"{'' if not text or text.endswith(chr(10)) else chr(10)}{note}\n"
        return text

    def tell_end() -> None:
        if on_end is not None and proc.returncode is not None:
            try:
                on_end()
            except Exception:
                pass  # like on_start: a failing hook never costs the run

    members = False  # the group still has members after the leader was reaped
    stopped = False  # they were killed because they still held a pipe
    try:
        if viewer is not None:
            viewer.thread.start()
        for t in threads:
            t.start()
        for start in dict.fromkeys(f for f in (on_start, CHILD_START) if f is not None):  # both, each once
            try:
                start(proc.pid)
            except Exception:
                pass  # recording the group is best effort: the delegate still runs
        deadline = None if not limit else time.monotonic() + limit
        expired = False
        while proc.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                expired = True
                break
            busy = next((t for t in threads if t.is_alive()), None)
            if busy is not None:
                busy.join(0.05)
            else:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=0.05)
        if expired:
            _kill_group(proc)  # the leader is not reaped yet, so the group number is still its own
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=10)
        else:
            members = _group_has_members(proc.pid)
        tell_end()
        finish(DRAIN_CAP_S)
        if viewer is None:
            unseen = 0
        elif every_line:
            wait = None if deadline is None else max(1.0, deadline - time.monotonic())
            unseen = viewer.close(wait) or int(viewer.thread.is_alive())
            expired = expired or bool(unseen)
        else:  # what is left of DRAIN_CAP_S, and never so little that a quick callback cannot finish its queue
            unseen = viewer.close(max(1.0, drain.stop_at - time.monotonic()))
        err = stderr_with_notes(stopped, unseen)
        if expired:
            return 124, "".join(out_buf), f"{err}{mark} {limit:g} s"
        return proc.returncode, "".join(out_buf), err
    except BaseException:
        if proc.returncode is None:
            kill_and_reap(proc)
        elif members and _group_has_members(proc.pid):
            _kill_group(proc)
            members = False
        tell_end()
        finish(0)
        if viewer is not None:
            viewer.close(0)
        raise
