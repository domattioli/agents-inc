"""Guard for issue #138: every text file open and text subprocess names its encoding.

Without encoding="utf-8" Python uses the locale encoding, which is cp1252 on Windows. A character such as a check mark
then fails to decode there, or is stored in bytes that no other reader expects. Linux and macOS never show the fault.
"""
import ast
import functools
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("agents_inc", "workerbees", "tests")
FIX = 'add encoding="utf-8" to the call (or open the file in binary mode)'
# File (relative to the repository) -> the reason it may still leave the encoding out. An entry that is no longer needed
# fails test_exceptions_are_still_needed, so none can stay behind.
EXCEPTIONS = {
    "tests/test_cancel_honest_053.py": "the encoding lands with the change to the cancel tests (branch fix/cancel-with-zombie-group)",
}
# `.open()` on these is not a text file open: os.open returns a descriptor, the archive modules default to binary.
NOT_TEXT_OPEN = {"os", "tarfile", "zipfile", "gzip", "bz2", "lzma", "webbrowser"}
TEMP_FILES = {"NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}
SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}
MODE = re.compile(r"[rwaxbtU+]+")


def _mode(call, position):
    """The literal mode of an open call, None when the call leaves it out, "" when it is not a literal mode string."""
    node = next((k.value for k in call.keywords if k.arg == "mode"), None)
    if node is None and len(call.args) > position:
        node = call.args[position]
    if node is None:
        return None
    text = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""
    return text if MODE.fullmatch(text) else ""


def _opens_text(mode):
    return mode is None or (mode != "" and "b" not in mode)


def _problem(call):
    """What this call opens as text without naming the encoding, else None."""
    keywords = {k.arg: k.value for k in call.keywords}
    if "encoding" in keywords or None in keywords:  # None is **kwargs, which may carry the encoding
        return None
    func = call.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
    owner = ast.unparse(func.value) if isinstance(func, ast.Attribute) else None
    if name == "open" and owner in (None, "io") or name == "fdopen":
        return f"{name}()" if len(call.args) < 4 and _opens_text(_mode(call, 1)) else None
    if name == "open" and owner not in NOT_TEXT_OPEN:  # Path.open(mode, buffering, encoding)
        return ".open()" if len(call.args) < 3 and _opens_text(_mode(call, 0)) else None
    if name == "read_text" and owner is not None:
        return "read_text()" if not call.args else None
    if name == "write_text" and owner is not None:
        return "write_text()" if len(call.args) < 2 else None
    if name in TEMP_FILES:
        mode = _mode(call, 0)
        return f"{name}()" if mode and "b" not in mode else None
    if name in SUBPROCESS and owner == "subprocess":
        text = [keywords.get("text"), keywords.get("universal_newlines")]
        return f"subprocess.{name}(text=True)" if any(isinstance(n, ast.Constant) and n.value for n in text) else None
    return None


def find(source):
    """[(line, what)] for each text open or text subprocess in the source that leaves the encoding out."""
    calls = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)]
    return sorted((n.lineno, what) for n in calls if (what := _problem(n)))


@functools.cache
def scan():
    """{file relative to the repository: its hits} for every file that has at least one."""
    found = {}
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            hits = find(path.read_text(encoding="utf-8"))
            if hits:
                found[path.relative_to(ROOT).as_posix()] = hits
    return found


class TextEncodingTest(unittest.TestCase):
    def test_every_text_open_names_its_encoding(self):
        bad = [f"{name}:{line}: {what} leaves out the encoding; {FIX}"
               for name, hits in scan().items() if name not in EXCEPTIONS for line, what in hits]
        self.assertEqual(bad, [], "\nWindows reads these files as cp1252 (issue #138):\n" + "\n".join(bad))

    def test_exceptions_are_still_needed(self):
        found = scan()
        stale = [f"{name}: every text open names its encoding now; remove this file from EXCEPTIONS in tests/test_text_encoding.py"
                 for name in EXCEPTIONS if name not in found]
        self.assertEqual(stale, [], "\n" + "\n".join(stale))

    def test_finder_reports_each_form_that_uses_the_locale(self):
        for source in ("open(p)", "open(p, 'w')", "open(p, mode='a+')", "io.open(p)", "os.fdopen(fd, 'w')", "p.open()",
                       "p.open('a')", "p.read_text()", "p.write_text(s)", "tempfile.NamedTemporaryFile('w')",
                       "subprocess.run(a, text=True)", "subprocess.Popen(a, universal_newlines=True)"):
            with self.subTest(source):
                self.assertEqual([line for line, _ in find("\n" + source)], [2])

    def test_finder_accepts_binary_and_named_encodings(self):
        for source in ("open(p, 'rb')", "open(p, encoding='utf-8')", "open(p, 'r', -1, 'utf-8')", "open(p, **kw)",
                       "os.open(p, os.O_RDONLY)", "os.fdopen(fd, 'wb')", "p.open('rb')", "p.read_text('utf-8')",
                       "p.write_text(s, 'utf-8')", "p.read_bytes()", "tarfile.open(p)", "opener.open(request, timeout=3)",
                       "tempfile.NamedTemporaryFile()", "subprocess.run(a)", "subprocess.run(a, text=True, encoding='utf-8')"):
            with self.subTest(source):
                self.assertEqual(find(source), [])


if __name__ == "__main__":
    unittest.main()
