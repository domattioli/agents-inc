"""statusline.d/sections.py (user layout and sections) and its use by statusline.sh and session_cache.py."""
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "statusline.d"
SH = D.parent / "statusline.sh"
_spec = importlib.util.spec_from_file_location("sections", str(D / "sections.py"))
sections = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(sections)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def write(path, data):
    Path(path).write_text(data if isinstance(data, str) else json.dumps(data))
    return str(path)


class Resolve(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "statusline.json")

    def test_absent_file_is_default(self):
        self.assertEqual(sections.resolve(self.path), (None, None, []))

    def test_layout_and_builtins(self):
        write(self.path, {"layout": "classic", "sections": ["gemini", "anthropic"]})
        layout, slots, warnings = sections.resolve(self.path)
        self.assertEqual(layout, "classic")
        self.assertEqual([s["kind"] for s in slots], ["gemini", "anthropic"])
        self.assertEqual(warnings, [])

    def test_bad_entries_are_skipped_with_warnings(self):
        write(self.path, {"layout": "wide", "sections": ["free", "gemini", "nope", "free", {"command": []}]})
        layout, slots, warnings = sections.resolve(self.path)
        self.assertIsNone(layout)
        self.assertEqual([s["kind"] for s in slots], ["free"])  # only 3 entries are read; gemini shares free's table
        self.assertTrue(any("share one table" in w for w in warnings))
        self.assertTrue(any("first 3" in w for w in warnings))

    def test_unusable_file_falls_back(self):
        write(self.path, "{oops")
        layout, slots, warnings = sections.resolve(self.path)
        self.assertEqual((layout, slots), (None, None))
        self.assertIn("unusable", warnings[0])
        write(self.path, {"sections": ["nope"]})
        self.assertIsNone(sections.resolve(self.path)[1])

    def test_custom_normalized(self):
        write(self.path, {"sections": [{"title": "Wx\x07Y", "command": ["echo", "hi"], "width": 999, "ttl_s": -1}]})
        slot = sections.resolve(self.path)[1][0]
        self.assertEqual(slot, {"kind": "custom", "title": "WxY", "command": ["echo", "hi"], "width": sections.WIDTH_MAX, "ttl_s": 60})

    def test_validate_names(self):
        self.assertIsNone(sections.validate_names(["anthropic", "openai", "gemini"]))
        self.assertIsNotNone(sections.validate_names(["free", "gemini"]))
        self.assertIsNotNone(sections.validate_names(["anthropic", "anthropic"]))
        self.assertIsNotNone(sections.validate_names([]))


class Titles(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "statusline.json")

    def test_cleaned_with_warnings(self):
        write(self.path, {"titles": {"anthropic": "\x1b[31mA\u00e9B", "openai": "", "nope": "X", "gemini": 3}})
        out, warnings = sections.titles(self.path)
        self.assertEqual(out, {"anthropic": "AB"})
        self.assertEqual(len(warnings), 4)
        write(self.path, {"titles": []})
        self.assertEqual(sections.titles(self.path)[0], {})

    def test_update_merges_and_rejects(self):
        write(self.path, {"titles": {"anthropic": "A"}})
        self.assertEqual(sections.title_update([("openai", "B")], self.path), ({"anthropic": "A", "openai": "B"}, None))
        self.assertEqual(sections.title_update([("anthropic", "")], self.path), (None, None))
        for bad in [("nope", "X"), ("openai", "x" * 11), ("openai", "a\nb")]:
            self.assertIsNotNone(sections.title_update([bad], self.path)[1], bad)


class Custom(unittest.TestCase):
    def setUp(self):
        self.cache = os.path.join(tempfile.mkdtemp(), "c.json")

    def slot(self, cmd, ttl=60):
        return {"kind": "custom", "title": "T", "command": cmd, "width": 20, "ttl_s": ttl}

    def test_runs_without_shell_caches_and_keeps_last_good(self):
        flag = os.path.join(tempfile.mkdtemp(), "n")
        cmd = ["python3", "-c", "import sys;p=sys.argv[1];n=int(open(p).read()) if __import__('os').path.exists(p) else 0;open(p,'w').write(str(n+1));print('run',n);print('x\\ty');print('$(id)')", flag]
        self.assertEqual(sections.run_custom(self.slot(cmd), now=1000, cache_path=self.cache), ["run 0", "xy", "$(id)"])
        self.assertEqual(sections.run_custom(self.slot(cmd), now=1030, cache_path=self.cache)[0], "run 0")  # cached
        self.assertEqual(sections.run_custom(self.slot(cmd), now=1100, cache_path=self.cache)[0], "run 1")  # ttl passed
        bad = self.slot(["false"])
        self.assertEqual(sections.run_custom(bad, now=1, cache_path=self.cache), [])

    def test_timeout_keeps_previous_lines(self):
        slot = self.slot(["sleep", "5"], ttl=0)
        json.dump({json.dumps(slot["command"]): {"at": 0, "lines": ["old"]}}, open(self.cache, "w"))
        self.assertEqual(sections.run_custom(slot, now=10, cache_path=self.cache), ["old"])


class CustomHardening(unittest.TestCase):
    def setUp(self):
        self.cache = os.path.join(tempfile.mkdtemp(), "c.json")

    def slot(self, cmd, ttl=60):
        return {"kind": "custom", "title": "T", "command": cmd, "width": 20, "ttl_s": ttl}

    def test_failed_run_is_cached_for_ttl(self):
        flag = os.path.join(tempfile.mkdtemp(), "n")
        cmd = ["python3", "-c", "import sys;open(sys.argv[1],'a').write('x');sys.exit(1)", flag]
        sections.run_custom(self.slot(cmd), now=1000, cache_path=self.cache)
        sections.run_custom(self.slot(cmd), now=1010, cache_path=self.cache)
        self.assertEqual(open(flag).read(), "x")  # second render inside ttl did not run it again
        sections.run_custom(self.slot(cmd), now=1100, cache_path=self.cache)
        self.assertEqual(open(flag).read(), "xx")

    def test_output_capped_and_escapes_stripped(self):
        cmd = ["python3", "-c", "import sys;sys.stdout.write('\\x1b[31mred\\x1b[0m \\x1b]0;title\\x07ok' + 'y'*500 + '\\n');sys.stdout.write('z'*10**7)"]
        lines = sections.run_custom(self.slot(cmd), now=1, cache_path=self.cache)
        self.assertTrue(lines[0].startswith("red ok"), lines[0])
        self.assertNotIn("[31m", lines[0])
        self.assertLessEqual(max(len(l) for l in lines), sections.WIDTH_MAX)
        self.assertLess(os.path.getsize(self.cache), 10000)


def render(home, cfg=None, entry="sh", payload=None, extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENTS_INC_STATUSLINE", "STATUSLINE_"))}
    env.update(HOME=home, COLORTERM="truecolor", STATUSLINE_SESSION_NAME="T")
    env.pop("NO_COLOR", None); env.pop("COLUMNS", None)
    if cfg is not None:
        env["AGENTS_INC_STATUSLINE_SECTIONS"] = cfg
    env.update(extra or {})
    argv = ["bash", str(SH)] if entry == "sh" else ["python3", str(D / "session_cache.py")]
    done = subprocess.run(argv, input=json.dumps(payload or {"session_id": "sec-t"}), capture_output=True, text=True, env=env, timeout=60)
    return ANSI.sub("", done.stdout).splitlines()


class Render(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.home, ".claude"))
        self.cfg = os.path.join(self.home, "s.json")

    def test_missing_file_equals_default(self):
        tables = lambda lines: [l.split("│", 1)[-1] for l in lines]  # the left column carries live CPU/RAM gauges
        self.assertEqual(tables(render(self.home, os.path.join(self.home, "absent.json"))), tables(render(self.home, write(self.cfg, {}))))

    def test_order_and_count(self):
        lines = render(self.home, write(self.cfg, {"sections": ["openai", "anthropic"]}))
        self.assertEqual(len(lines), 8)
        self.assertLess(lines[0].index("OPENAI"), lines[0].index("CLAUDE"))
        self.assertNotIn("OTHER", lines[0])
        self.assertEqual(len({len(l) for l in lines}), 1)

    def test_custom_section(self):
        cfg = write(self.cfg, {"sections": ["anthropic", {"title": "HI", "command": ["printf", "a\\nbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\\n"], "width": 12}]})
        lines = render(self.home, cfg, extra={"STATUSLINE_STRICT": "1"})
        self.assertIn("═ HI ═", lines[0])
        self.assertTrue(lines[1].endswith("│a           ║"), lines[1])
        self.assertTrue(lines[2].endswith("│bbbbbbbbbbbb║"), lines[2])
        self.assertEqual(len({len(l) for l in lines}), 1)

    def test_classic_layout_through_session_cache(self):
        free = render(self.home, write(self.cfg, {}), entry="py")
        self.assertIn("WARM", free[1])
        classic = render(self.home, write(self.cfg, {"layout": "classic"}), entry="py")
        self.assertIn("CLK", classic[1])
        self.assertNotIn("GEMINI", classic[0])

    def test_narrow_terminal_drops_tables_from_the_right(self):
        lines = render(self.home, write(self.cfg, {"sections": ["openai", "anthropic"]}), extra={"COLUMNS": "70"})
        self.assertIn("OPENAI", lines[0])
        self.assertNotIn("CLAUDE", lines[0])

    def test_titles_default_override_and_widths(self):
        base = render(self.home, write(self.cfg, {}), entry="py")
        for name in ("CLAUDE", "OPENAI", "GEMINI"):
            self.assertIn("═ %s ═" % name, base[0])
        for layout in ("session", "classic"):
            plain = render(self.home, write(self.cfg, {"layout": layout}), entry="py")
            named = render(self.home, write(self.cfg, {"layout": layout, "titles": {"anthropic": "ABCDEFGHIJKLMN", "openai": "My\tGPT"}}), entry="py")
            self.assertIn("═ ABCDEFGHIJ ═", named[0])
            self.assertIn("═ MyGPT ═", named[0])
            self.assertEqual([len(l) for l in named], [len(l) for l in plain])
            self.assertEqual(len({len(l) for l in named}), 1)
        free = render(self.home, write(self.cfg, {"sections": ["free"], "titles": {"free": "LOCALMODEL"}}))
        self.assertIn("═ LOCALMODEL ═", free[0])
        self.assertEqual(len({len(l) for l in free}), 1)

    def test_gemini_table_names_and_session_total(self):
        import time
        cache = os.path.join(self.home, '.claude/statusline-cache'); os.makedirs(cache)
        cell = lambda n: {'tokens': n, 'cost': None, 'equiv_cost': None}
        row = lambda m, n: dict({w: cell(n) for w in ('session', 'h5', 'd1', 'd7', 'd28', 'all')}, backend='gemini', model=m, tokens=n)
        data = {'session_id': 'fx', 'generated_at': int(time.time()), 'models': {},
                'gemini_rows': [row('gemini-4-neon-low', 500), row('gemini-helium-high', 400), row('claude-opus-5-5-low', 300),
                                row('claude-sonnet-5-5', 200), row('gemini-4-carbon-low', 100)],
                'gemini_windows': {w: {'tokens': 1500, 'cost': 0} for w in ('session', 'h5', 'd1', 'd7', 'd28', 'all')}}
        Path(cache, 'fx.json').write_text(json.dumps(data))
        lines = render(self.home, write(self.cfg, {'sections': ['gemini']}), payload={'session_id': 'fx'})
        names = [l.split('│')[1][:13].rstrip() for l in lines[1:5]]
        self.assertEqual(names, ['Neon 4', 'Helium', 'Opus 5.5', 'Sonnet 5.5'])
        self.assertIn('Σ 2k', lines[5].split('│')[1].replace('   ', ' ').replace('  ', ' '))  # 1500, not the 1400 of the rows
        self.assertEqual(len({len(l) for l in lines}), 1)

    def test_session_payload_keys(self):
        for key in ("_session", "_freehand_session"):
            self.assertIn("WARM", render(self.home, write(self.cfg, {}), payload={"session_id": "sec-t", key: {"cache": {}}})[1], key)


if __name__ == "__main__":
    unittest.main()
