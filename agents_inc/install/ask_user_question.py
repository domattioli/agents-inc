"""Opt-in terminal dialog for clarification, not an authorization mechanism."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Answer:
    option: int | None
    custom: str
    note: str


def ask_user_question(question, options, recommended, *, input=None, output=None):
    """Return an explicitly submitted answer, or None on cancellation.

    Options and recommendation use zero-based indexes. Prompt Toolkit is
    supplied by the Freehand frontend, not required by the installer.
    """
    app = question_application(question, options, recommended, input=input, output=output)
    try:
        return app.run()
    except (EOFError, KeyboardInterrupt):
        return None


def question_application(question, options, recommended, *, input=None, output=None):
    options = tuple(options)
    if not 3 <= len(options) <= 5 or any(not x.strip() for x in options):
        raise ValueError('provide 3–5 nonempty options')
    if not 0 <= recommended < len(options):
        raise ValueError('recommendation must name an option')

    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout
    from prompt_toolkit.widgets import Button, Label, RadioList, TextArea
    from prompt_toolkit.layout.containers import VSplit

    # Start with no option selected. Recommendation is a label, not consent.
    choices = RadioList([(None, 'Custom answer only')] + [
        (i, label + (' (recommended)' if i == recommended else ''))
        for i, label in enumerate(options)
    ])
    custom = TextArea(height=1, multiline=False)
    note = TextArea(height=2)
    feedback = Label('')

    def submit():
        value, text = choices.current_value, custom.text.strip()
        if value is None and not text:
            feedback.text = 'Select an option or type a custom answer.'
            return
        app.exit(result=Answer(value, text, note.text.strip()))

    def cancel():
        app.exit(result=None)

    keys = KeyBindings()

    @keys.add('tab')
    def next_field(event):
        event.app.layout.focus_next()

    @keys.add('s-tab')
    def previous_field(event):
        event.app.layout.focus_previous()

    @keys.add('escape', eager=True)
    @keys.add('c-c')
    def cancel_key(event):
        cancel()

    root = HSplit([
        Label(FormattedText([('', question)])), choices,
        Label('Custom answer (optional if an option is selected)'), custom,
        Label('Note (optional)'), note, feedback,
        VSplit([Button('Submit', handler=submit), Button('Cancel', handler=cancel)]),
    ])
    app = Application(layout=Layout(root, focused_element=choices), key_bindings=keys,
                      mouse_support=True, full_screen=True, input=input, output=output)
    return app


def main(argv=None):
    """Open the dialog from a real terminal and print the submitted answer."""
    import argparse
    import json
    import sys
    from dataclasses import asdict

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument('question')
    parser.add_argument('options', nargs='+')
    parser.add_argument('--recommend', required=True, type=int, metavar='NUMBER',
                        help='one-based option number')
    args = parser.parse_args(argv)
    if not 3 <= len(args.options) <= 5 or any(not x.strip() for x in args.options):
        parser.error('provide 3–5 nonempty options')
    if not 1 <= args.recommend <= len(args.options):
        parser.error('recommendation must name an option')
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error('run this command directly in an interactive terminal')
    try:
        answer = ask_user_question(args.question, args.options, args.recommend - 1)
    except ModuleNotFoundError as exc:
        if exc.name != 'prompt_toolkit':
            raise
        parser.error('use the Freehand Python environment (Prompt Toolkit required)')
    if answer is None:
        return 1
    result = asdict(answer)
    if answer.option is not None:
        result['option'] = answer.option + 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
