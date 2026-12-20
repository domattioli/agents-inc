"""Local, offline custom status panel. Installed under ~/.freehand/statusline."""
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from freehand import session
from freehand.local_statusline_data import usage, cache_metrics

_lock = threading.Lock()
_cache = {}

def settings_command():
    try:
        settings = session.load_settings()
        return settings.get("statusline_command") if isinstance(settings, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def enabled():
    return bool(settings_command())

def panel(host):
    agent = getattr(host, "agent", None)
    command = settings_command()
    if agent is None or not command:
        return []
    key = str(agent.h)
    with _lock:
        state = _cache.setdefault(key, {"text": "Status panel loading…", "at": float("-inf"), "busy": False})
        if not state["busy"] and time.monotonic() - state["at"] >= 10:
            state["busy"] = True
            try:
                cfg, meta = dict(agent.cfg), dict(agent.meta)
                threading.Thread(target=_render, args=(command, key, cfg, meta), daemon=True).start()
            except (TypeError, ValueError, RuntimeError):
                state.update(text="Status panel unavailable", at=time.monotonic(), busy=False)
        text = state["text"]
    return to_formatted_text(ANSI(text))

def _render(command, key, cfg, meta):
    try:
        cwd = cfg.get("workdir") or os.getcwd()
        window = cfg.get("context_window")
        model = cfg.get("model", "")
        payload = {
            "cwd": cwd, "workspace": {"current_dir": cwd, "project_dir": cwd},
            "session_id": "freehand-" + str(meta.get("session_id") or Path(key).name),
            "_freehand_session": {"models": usage(key), "cache": cache_metrics(key)},
            "model": {"id": model, "display_name": model},
            "effort": {"level": cfg.get("reasoning_effort", "")},
            "cost": {"total_cost_usd": meta.get("cost_usd") if meta.get("cost_known", True) else None,
                     "total_duration_ms": max(0, int((time.time()-(meta.get("t0") or time.time()))*1000))},
            "context_window": {"context_window_size": window,
                               "used_percentage": 100*meta["last_context_tokens"]/window if window and meta.get("last_context_tokens") is not None else None},
        }
        # Quota fallback belongs to the renderer, preserving observation age.
        env = dict(os.environ, STATUSLINE_SESSION_NAME=Path(cwd).name)
        result = subprocess.run(command, shell=True, input=json.dumps(payload), text=True,
                                capture_output=True, timeout=12, cwd=cwd, env=env)
        text = result.stdout.rstrip() if result.returncode == 0 else "Status panel unavailable"
        # Bound the panel to its eight reserved rows; never write directly to the terminal.
        text = "\n".join(text.splitlines()[:8])
    except Exception:
        text = "Status panel unavailable"
    with _lock:
        _cache[key].update(text=text, at=time.monotonic(), busy=False)
