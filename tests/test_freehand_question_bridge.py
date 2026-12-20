import asyncio
import json
from types import SimpleNamespace
import unittest

from agents_inc.install.freehand_question_bridge import ask, validate

ARGS = {'question': 'Retention?', 'options': ['Three', 'One', 'Manual'], 'recommended': 1}


class QuestionBridgeTest(unittest.TestCase):
    def test_invalid_values_rejected(self):
        for update in ({'recommended': True}, {'recommended': 4}, {'question': '\x1b[2J'},
                       {'options': ['One', 'Two']}, {'extra': 'value'}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate({**ARGS, **update})

    def test_editor_can_submit_and_cancel(self):
        try:
            from prompt_toolkit.application import Application
        except ImportError:
            self.skipTest('requires the Freehand Python environment')
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.layout import Layout, Window
        from prompt_toolkit.output import DummyOutput
        from unittest.mock import patch
        from agents_inc.install.freehand_question_bridge import question_application

        async def exercise(keys):
            with create_pipe_input() as pipe:
                parent = Application(layout=Layout(Window()), input=pipe, output=DummyOutput())
                frontend = SimpleNamespace(prompt=SimpleNamespace(app=parent))
                agent = SimpleNamespace(_check_cancel=lambda: None)

                def modal(*args, **kwargs):
                    app = question_application(*args, **kwargs)
                    app.pre_run_callables.append(lambda: pipe.send_text(keys))
                    return app

                editor = asyncio.create_task(parent.run_async(handle_sigint=False))
                try:
                    with patch('agents_inc.install.freehand_question_bridge.question_application', modal):
                        return json.loads(await asyncio.wait_for(asyncio.to_thread(ask, frontend, agent, ARGS), 3))
                finally:
                    if parent.is_running:
                        parent.exit()
                    await editor

        self.assertEqual(asyncio.run(exercise('\x1b[B\r\tCustom\tNote\t\r')),
                         {'status': 'submitted', 'option': 1, 'custom': 'Custom', 'note': 'Note'})
        self.assertEqual(asyncio.run(exercise('\x03')), {'status': 'cancelled'})
