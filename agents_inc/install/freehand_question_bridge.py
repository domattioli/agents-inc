"""Freehand frontend adapter: no shell, file, or authorization side effects."""
import asyncio
from concurrent.futures import TimeoutError
from dataclasses import asdict
import json
import time

from .ask_user_question import question_application

NAME = 'ask_user_question'
SPEC = {
    'type': 'function', 'name': NAME,
    'description': 'Pause for operator clarification. Not an authorization tool. Stop at a required clarification gate.',
    'parameters': {
        'type': 'object', 'additionalProperties': False,
        'required': ['question', 'options', 'recommended'],
        'properties': {
            'question': {'type': 'string'},
            'options': {'type': 'array', 'items': {'type': 'string'}},
            'recommended': {'type': 'integer', 'description': 'One-based recommended option'},
        },
    },
}


def validate(args):
    def text(s, limit):
        return (isinstance(s, str) and bool(s.strip()) and len(s) <= limit
                and s.isprintable())

    if not isinstance(args, dict) or set(args) != {'question', 'options', 'recommended'}:
        raise ValueError('expected question, options and recommended')
    question, options, recommended = (args[k] for k in ('question', 'options', 'recommended'))
    if (not text(question, 500) or not isinstance(options, list) or not 3 <= len(options) <= 5
            or any(not text(x, 350) for x in options)
            or type(recommended) is not int or not 1 <= recommended <= len(options)):
        raise ValueError('expected plain text, 3–5 options and a valid recommendation')
    return question, options, recommended - 1


def ask(frontend, agent, args):
    try:
        question = validate(args)
    except ValueError as exc:
        return json.dumps({'status': 'invalid', 'message': str(exc)})

    async def show(parent):
        from prompt_toolkit.application import in_terminal
        from prompt_toolkit.application.current import set_app

        with set_app(parent):
            async with in_terminal():
                modal = question_application(*question, input=parent.input, output=parent.output)
                return await modal.run_async(handle_sigint=False)

    # The worker can start before the editor loop takes terminal ownership.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        agent._check_cancel()
        parent = getattr(frontend.prompt, 'app', None)
        loop = getattr(parent, 'loop', None)
        if parent is not None and parent.is_running and loop is not None and loop.is_running():
            break
        time.sleep(0.025)
    else:
        return json.dumps({'status': 'unavailable'})

    coro = show(parent)
    try:
        pending = asyncio.run_coroutine_threadsafe(coro, loop)
    except RuntimeError:
        coro.close()
        return json.dumps({'status': 'unavailable'})
    try:
        while True:
            agent._check_cancel()
            if not parent.is_running or not loop.is_running():
                return json.dumps({'status': 'unavailable'})
            try:
                answer = pending.result(timeout=0.1)
                break
            except TimeoutError:
                if pending.done():
                    raise
    except (EOFError, KeyboardInterrupt):
        answer = None
    finally:
        pending.cancel()
    if answer is None:
        return json.dumps({'status': 'cancelled'})
    result = asdict(answer)
    if answer.option is not None:
        result['option'] = answer.option + 1
    return json.dumps({'status': 'submitted', **result})
