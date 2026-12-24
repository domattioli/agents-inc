"""Spec 060 (#244): `agents-inc run --model <free slug>` sends the caller's bytes as one message and prints only the
reply, and `agents-inc caps` reads and sets the daily caps. Fake provider on loopback only: no network, no real key."""
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agents_inc import free_caps, free_health
from agents_inc.install import cli, native, native_http
from agents_inc.install.paths import InstallPaths
from agents_inc.install.receipt import InstallReceipt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures"))
from fake_provider import FakeProvider, Reply  # noqa: E402

PROVIDERS = {
    "gemini": ("gemini-3.8-flash", "AGENTS_INC_NATIVE_GEMINI_URL", "GEMINI_API_KEY", "AIzaFAKE-run-bare-gemini-0000000000001"),
    "mistral": ("ministral-3b-latest", "AGENTS_INC_NATIVE_MISTRAL_URL", "MISTRAL_API_KEY", "FAKE-run-bare-mistral-0000000000002"),
    "openrouter": ("google/gemma-4-31b-it:free", "AGENTS_INC_NATIVE_OPENROUTER_URL", "OPENROUTER_API_KEY", "FAKE-run-bare-openrouter-00000000003"),
}
PROMPT = "  sys\n\nuser text\n\n"
SENT = ("AGENTS_INC_ALLOW_SANDBOXED", "SANDBOX_RUNTIME", "CODEX_SANDBOX", "CLAUDE_SCRATCHPAD")


def reply_body(provider, text="the reply", model=True, reasoning=True):
    if provider == "gemini":
        usage = {"promptTokenCount": 40, "candidatesTokenCount": 7}
        if reasoning: usage["thoughtsTokenCount"] = 3
        body = {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}], "usageMetadata": usage}
        if model: body["modelVersion"] = "gemini-3.8-flash-001"
        return body
    usage = {"prompt_tokens": 20, "completion_tokens": 4}
    if reasoning: usage["completion_tokens_details"] = {"reasoning_tokens": 2}
    body = {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}], "usage": usage}
    if model: body["model"] = "answering-model-x"
    return body


class NoStdin(io.TextIOBase):
    def read(self, *args): raise AssertionError("stdin must not be read")
    @property
    def buffer(self): raise AssertionError("stdin must not be read")


@unittest.skipIf(os.name == "nt", "fake-home setup is POSIX-only (HOME, POSIX absolute paths)")
class RunBareBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.home = root / "home"; self.home.mkdir()
        self.ws = root / "ws"; self.ws.mkdir()
        self.scratch = root / "scratch"; self.scratch.mkdir()
        self.paths = InstallPaths.for_home(self.home)
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "TMPDIR": str(self.scratch)})
        patcher.start(); self.addCleanup(patcher.stop)
        for name in SENT: os.environ.pop(name, None)  # run is operator-only: the suite may start inside the Bash sandbox
        store = native_http.key_store(self.home); store.parent.mkdir(parents=True)
        store.write_text("".join(f"{var}={key}\n" for _, _, var, key in PROVIDERS.values()), encoding="utf-8"); store.chmod(0o600)

    # ---- helpers ----
    def key(self, provider): return PROVIDERS[provider][3]
    def slug(self, provider): return PROVIDERS[provider][0]

    def point(self, provider, srv):
        os.environ[PROVIDERS[provider][1]] = srv.url if hasattr(srv, "url") else srv

    def run_cli(self, argv, stdin=PROMPT.encode(), out=None, **env):
        out, err = out or io.StringIO(), io.StringIO()
        if isinstance(stdin, (bytes, bytearray)): stream = io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8", newline="")
        else: stream = stdin
        with mock.patch.dict(os.environ, env), mock.patch("sys.stdin", stream), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_model(self, provider, extra=(), stdin=PROMPT.encode(), slug=None, out=None, **env):
        return self.run_cli(["run", "--model", slug or self.slug(provider), "--cwd", str(self.ws), *extra], stdin, out, **env)

    def record(self, err):
        for line in err.splitlines():
            if line.startswith("agents-inc run: run directory "):
                return json.loads((Path(line.split("run directory ", 1)[1]) / "usage.json").read_text(encoding="utf-8"))
        self.fail(f"no run directory line in stderr: {err!r}")

    def run_dirs(self): return list((self.scratch / "agents-inc-runs").glob("*")) if (self.scratch / "agents-inc-runs").exists() else []

    def usage_rows(self):
        path = self.home / ".codex-bridge" / "usage.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def write_settings(self, data):
        self.paths.settings.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def install_fixture(self):
        """A receipt with no Codex path, an empty effort table and a mocked run_codex (for the checks after the receipt)."""
        rel = self.paths.releases / "h"; rel.mkdir(parents=True)
        self.paths.current.parent.mkdir(parents=True, exist_ok=True); self.paths.current.symlink_to(rel)
        InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), None).save_atomic(self.paths.receipt)
        p1 = mock.patch.object(cli, "_efforts", return_value={}); p1.start(); self.addCleanup(p1.stop)
        p2 = mock.patch.object(cli, "run_codex", return_value=0); self.run_codex = p2.start(); self.addCleanup(p2.stop)


class Success(RunBareBase):
    def test_bytes_reach_each_provider_unchanged(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider), FakeProvider([Reply(200, reply_body(provider))]) as srv:
                self.point(provider, srv)
                code, out, err = self.run_model(provider)
                self.assertEqual(code, 0, err)
                self.assertEqual(out, "the reply")  # no added newline
                [req] = srv.requests
                body = req.json()
                if provider == "gemini":
                    self.assertEqual(body, {"contents": [{"role": "user", "parts": [{"text": PROMPT}]}]})
                else:
                    self.assertEqual(body, {"model": self.slug(provider), "messages": [{"role": "user", "content": PROMPT}]})
                self.assertNotIn(self.key(provider), req.body.decode())

    def test_record_and_usage_out_hold_the_same_object(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider), FakeProvider([Reply(200, reply_body(provider))]) as srv:
                self.point(provider, srv)
                target = self.ws / f"{provider.replace('/', '-')}.usage.json"
                code, out, err = self.run_model(provider, ["--usage-out", str(target)])
                self.assertEqual(code, 0, err)
                rec = self.record(err)
                self.assertEqual(rec, json.loads(target.read_text(encoding="utf-8")))
                self.assertEqual((rec["schema"], rec["route"], rec["provider"], rec["requested_model"]),
                                 (1, "run-bare", provider, self.slug(provider)))
                self.assertEqual((rec["outcome"], rec["exit_code"], rec["retries"], rec["detail"], rec["classification"]),
                                 ("ok", 0, 0, None, None))
                want = {"gemini": ("gemini-3.8-flash-001", 40, 10, 3), "mistral": ("answering-model-x", 20, 4, 2),
                        "openrouter": ("answering-model-x", 20, 4, 2)}[provider]
                self.assertEqual((rec["answering_model"], rec["input_tokens"], rec["output_tokens"], rec["reasoning_tokens"]), want)
                self.assertEqual(oct(Path(rec["run_dir"], "usage.json").stat().st_mode & 0o777), "0o600")
                self.assertNotIn("the reply", json.dumps(rec)); self.assertNotIn("user text", json.dumps(rec))
                self.assertNotIn(self.key(provider), json.dumps(rec))

    def test_unknown_model_and_reasoning_are_null_and_the_row_leaves_the_key_out(self):
        with FakeProvider([Reply(200, reply_body("mistral", model=False, reasoning=False))]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral")
        rec = self.record(err)
        self.assertEqual((code, rec["answering_model"], rec["reasoning_tokens"]), (0, None, None))
        [row] = self.usage_rows()
        self.assertNotIn("reasoning_tokens", row)
        self.assertEqual((row["backend"], row["model"], row["input_tokens"], row["output_tokens"]), ("mistral", "ministral-3b-latest", 20, 4))

    def test_count_rises_by_one_per_call(self):
        with FakeProvider([], fallback=Reply(200, reply_body("mistral"))) as srv:
            self.point("mistral", srv)
            self.assertEqual(free_caps.calls_today("mistral"), 0)
            for n in (1, 2, 3):
                self.assertEqual(self.run_model("mistral")[0], 0)
                self.assertEqual(free_caps.calls_today("mistral"), n)
            self.assertEqual(len(srv.requests), 3)

    def test_non_ascii_crlf_and_whitespace_only_arrive_unchanged(self):
        for text in ("caf\u00e9 \u2603 \U0001f600\n", "a\r\nb\r\n\r\n", "   \n\t \n"):
            with self.subTest(text=text), FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
                self.point("mistral", srv)
                self.assertEqual(self.run_model("mistral", stdin=text.encode("utf-8"))[0], 0)
                self.assertEqual(srv.requests[0].json()["messages"][0]["content"], text)

    def test_text_stream_stdin_without_buffer(self):
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, out, _ = self.run_model("mistral", stdin=io.StringIO("plain text\n"))
        self.assertEqual((code, out, srv.requests[0].json()["messages"][0]["content"]), (0, "the reply", "plain text\n"))

    def test_effort_no_tools_and_thread_are_accepted_and_ignored(self):
        thread = self.ws / "thread.json"
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral", ["--effort", "high", "--no-tools", "--thread", str(thread)])
        self.assertEqual(code, 0, err)
        self.assertFalse(thread.exists())

    def test_prompt_file_wins_over_stdin_and_keeps_every_byte(self):
        path = self.ws / "prompt.txt"; path.write_bytes(b"a\r\nb\r\n\r\n")
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral", ["--prompt-file", str(path)], stdin=NoStdin())
        self.assertEqual((code, out), (0, "the reply"), err)
        self.assertEqual(srv.requests[0].json()["messages"][0]["content"], "a\r\nb\r\n\r\n")

    def test_prompt_file_refusals_exit_2_before_the_run_directory(self):
        bad = self.ws / "bad.bin"; bad.write_bytes(b"\xff\xfe")
        for name, path in (("missing", self.ws / "nope.txt"), ("directory", self.ws), ("not utf-8", bad)):
            with self.subTest(name), FakeProvider([]) as srv:
                self.point("mistral", srv)
                code, out, err = self.run_model("mistral", ["--prompt-file", str(path)], stdin=NoStdin())
                self.assertEqual((code, out), (2, ""))
                self.assertIn(str(path), err)
                self.assertEqual((srv.requests, self.run_dirs()), ([], []))


class HoldsAndQuota(RunBareBase):
    def seed_row(self, provider, n=1):
        folder = self.home / ".codex-bridge"; folder.mkdir(exist_ok=True)
        with open(folder / "usage.jsonl", "a", encoding="utf-8") as fh:
            for i in range(n):
                fh.write(json.dumps({"ts": f"{time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())}.{i:06d}+00:00",
                                     "backend": provider, "model": self.slug(provider), "input_tokens": i, "output_tokens": 1}) + "\n")

    def test_daily_cap_from_settings_ends_75_with_no_request(self):
        self.write_settings({"daily_caps": {"mistral": 1}}); self.seed_row("mistral")
        with FakeProvider([]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        self.assertEqual((code, out, srv.requests), (75, "", []))
        self.assertIn("daily cap reached", err); self.assertIn("resets at", err); self.assertIn("nothing was sent", err)
        rec = self.record(err)
        self.assertEqual((rec["outcome"], rec["exit_code"]), ("quota-paused", 75))

    def test_n_plus_one_after_caps_set_n_ends_75_without_a_request(self):
        self.assertEqual(self.run_cli(["caps", "set", "mistral", "2"])[0], 0)
        with FakeProvider([], fallback=Reply(200, reply_body("mistral"))) as srv:
            self.point("mistral", srv)
            self.assertEqual([self.run_model("mistral")[0] for _ in range(2)], [0, 0])
            code, _, err = self.run_model("mistral")
            self.assertEqual(code, 75); self.assertIn("2 of 2 today", err)
            self.assertEqual(len(srv.requests), 2)
        caps = json.loads(self.run_cli(["caps", "--json"])[1])
        self.assertEqual((caps["providers"]["mistral"]["cap"], caps["providers"]["mistral"]["source"]), (2, "settings"))

    def test_cooldown_ends_75_with_no_request(self):
        free_health.report("mistral", "ministral-3b-latest", "rate_limited", retry_after=900)
        with FakeProvider([]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral")
        self.assertEqual((code, srv.requests), (75, []))
        self.assertIn("cooldown until", err); self.assertIn("nothing was sent", err)
        self.assertEqual(self.record(err)["outcome"], "quota-paused")

    def test_recorded_openrouter_daily_limit_ends_75_with_no_request(self):
        native.record_daily_limit(self.paths, "openrouter", time.time() + 3600, time.time())
        with FakeProvider([]) as srv:
            self.point("openrouter", srv)
            code, _, err = self.run_model("openrouter")
        self.assertEqual((code, srv.requests), (75, []))
        self.assertIn("daily limit spent", err); self.assertIn("nothing was sent", err)

    def test_settings_outrank_the_recorded_openrouter_limit(self):
        folder = self.home / ".codex-bridge"; folder.mkdir(exist_ok=True)
        (folder / "free-caps.json").write_text(json.dumps({"openrouter": {"cap": 1, "source": "probe"}}), encoding="utf-8")
        self.seed_row("openrouter")
        with FakeProvider([Reply(200, reply_body("openrouter"))]) as srv:
            self.point("openrouter", srv)
            self.assertEqual((self.run_model("openrouter")[0], srv.requests), (75, []))  # the recorded limit of 1 holds the call
            self.write_settings({"daily_caps": {"openrouter": 500}})
            self.assertEqual(self.run_model("openrouter")[0], 0)  # the settings value outranks it
            self.assertEqual(len(srv.requests), 1)

    def test_an_exhausted_openrouter_429_records_the_daily_limit_and_the_next_call_sends_nothing(self):
        with FakeProvider([Reply(429, {"error": "free-models-per-day limit exhausted"})]) as srv:
            self.point("openrouter", srv)
            code, out, err = self.run_model("openrouter")
            self.assertEqual((code, out, len(srv.requests)), (75, "", 1))
            self.assertIsNotNone(native.daily_limit(self.paths, "openrouter"))
            code, _, err = self.run_model("openrouter")
            self.assertEqual((code, len(srv.requests)), (75, 1))  # no second request
            self.assertIn("nothing was sent", err)  # the cooldown from the same 429 may hold the call before the daily-limit record

    def test_http_429_ends_75_and_sets_a_cooldown(self):
        with FakeProvider([Reply(429, {"error": "rate"})]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        self.assertEqual((code, out), (75, ""))
        rec = self.record(err)
        self.assertEqual((rec["outcome"], rec["exit_code"]), ("quota-paused", 75))
        self.assertIsNotNone(free_health.load_health()["mistral"]["cooldown_until"])
        self.assertEqual(self.usage_rows(), [])  # a failed call adds a health count and no usage row
        self.assertEqual(free_caps.calls_today("mistral"), 1)


class Failures(RunBareBase):
    MARKER = "PROVIDER-ECHOED-PROMPT-MARKER"

    def check_failure(self, code, want_code, outcome, err, out):
        self.assertEqual((code, out), (want_code, ""))
        self.assertNotEqual(code, 75)
        rec = self.record(err)
        self.assertEqual((rec["outcome"], rec["exit_code"]), (outcome, want_code))
        self.assertNotIn(self.MARKER, err); self.assertNotIn(self.MARKER, json.dumps(rec))
        self.assertNotIn(self.key("mistral"), err + json.dumps(rec))
        return rec

    def test_http_500_is_1_and_provider_text_never_leaves_the_route(self):
        with FakeProvider([Reply(500, {"error": f"you sent: {self.MARKER}"})]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        rec = self.check_failure(code, 1, "error", err, out)
        self.assertIn("HTTP 500", rec["detail"])
        health = free_health.load_health()["mistral"]
        self.assertNotIn(self.MARKER, json.dumps(health))
        self.assertEqual((self.usage_rows(), free_caps.calls_today("mistral")), ([], 1))  # counts toward the cap, no row

    def test_http_200_with_no_text_is_1(self):
        with FakeProvider([Reply(200, reply_body("mistral", text=""))]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        self.check_failure(code, 1, "error", err, out)

    def test_http_503_is_1_and_reports_overloaded(self):
        with FakeProvider([Reply(503, {"error": self.MARKER})]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        rec = self.check_failure(code, 1, "error", err, out)
        self.assertIn("HTTP 503", rec["detail"])
        self.assertIsNotNone(free_health.load_health()["mistral"]["cooldown_until"])

    def test_timeout_is_124(self):
        with mock.patch.object(native_http._OPENER, "open", side_effect=TimeoutError()):
            code, out, err = self.run_model("mistral")
        self.check_failure(code, 124, "timeout", err, out)

    def test_unreachable_host_is_69(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        os.environ[PROVIDERS["mistral"][1]] = f"http://127.0.0.1:{port}"
        code, out, err = self.run_model("mistral")
        self.check_failure(code, 69, "host-unreachable", err, out)
        self.assertEqual((self.usage_rows(), free_caps.calls_today("mistral")), ([], 0))  # never delivered: not counted (F5)
        self.assertNotIn("mistral", free_health.load_health())

    def test_a_timeout_still_counts_toward_the_cap(self):
        with mock.patch.object(native_http._OPENER, "open", side_effect=TimeoutError()):
            self.run_model("mistral")
        self.assertEqual(free_caps.calls_today("mistral"), 1)

    def test_a_flash_lite_failure_counts_toward_the_gemini_cap(self):
        with FakeProvider([Reply(500, {"error": "x"})]) as srv:
            self.point("gemini", srv)
            code, _, err = self.run_model("gemini", slug="gemini-flash-lite-latest")
        self.assertEqual(code, 1, err)
        self.assertEqual(free_caps.calls_today("gemini"), 1)

    def test_detail_in_the_record_carries_no_rate_limit_headers(self):
        with FakeProvider([Reply(429, {"error": "slow"}, {"Retry-After": "30", "x-ratelimit-remaining": "0"})]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral")
        self.assertEqual(code, 75)
        self.assertIn("x-ratelimit-remaining", err)  # headers may stay on stderr
        rec = self.record(err)
        self.assertNotIn("ratelimit", json.dumps(rec).lower()); self.assertNotIn("retry-after", json.dumps(rec).lower())
        self.assertIn("rate limit (HTTP 429)", rec["detail"])

    def test_429_body_echoing_the_prompt_and_the_reply_stays_out_of_stderr_and_the_record(self):
        marker = "PROMPT-AND-REPLY-ECHO-MARKER"
        with FakeProvider([Reply(429, {"error": f"quota for {marker}: you sent {PROMPT.strip()}"})]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral", stdin=(PROMPT + marker).encode())
        self.assertEqual((code, out), (75, ""))
        blob = err + json.dumps(self.record(err)) + json.dumps(free_health.load_health())
        self.assertNotIn(marker, blob); self.assertNotIn("user text", blob)

    def test_a_retry_is_counted_in_the_record(self):
        with FakeProvider([Reply(429, {"error": "slow"}), Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral", AGENTS_INC_NATIVE_RETRY_WAITS="0")
        self.assertEqual((code, out, len(srv.requests)), (0, "the reply", 2), err)
        rec = self.record(err)
        self.assertEqual((rec["retries"], rec["outcome"]), (1, "ok"))
        self.assertIn("retry 1 of", err)

    def test_an_unexpected_error_is_1_with_a_record_and_no_error_text(self):
        secret = "SECRET-TEXT-OF-AN-UNEXPECTED-ERROR"
        with mock.patch.object(native_http, "ask", side_effect=RuntimeError(secret)):
            code, out, err = self.run_model("mistral")
        self.assertEqual((code, out), (1, ""))
        rec = self.record(err)
        self.assertEqual((rec["outcome"], rec["exit_code"]), ("error", 1))
        self.assertIn("internal error (RuntimeError)", rec["detail"])
        self.assertNotIn(secret, err + json.dumps(rec))

    def test_a_bad_retry_waits_setting_is_1_with_a_record(self):
        with FakeProvider([]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral", AGENTS_INC_NATIVE_RETRY_WAITS="not-a-number")
        self.assertEqual((code, out, srv.requests), (1, "", []))
        self.assertEqual(self.record(err)["outcome"], "error")
        self.assertNotIn("not-a-number", err)
        self.assertNotIn("Traceback", err)

    def test_a_reply_whose_usage_field_is_not_an_object_still_answers(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                data = reply_body(provider)
                data["usageMetadata" if provider == "gemini" else "usage"] = "oops"
                with FakeProvider([Reply(200, data)]) as srv:
                    self.point(provider, srv)
                    code, out, err = self.run_model(provider)
                self.assertEqual((code, out), (0, "the reply"), err)
                self.assertEqual((self.record(err)["input_tokens"], self.record(err)["reasoning_tokens"]), (0, None))

    def test_a_closed_stdout_still_counts_and_records_the_call(self):
        class Closed(io.StringIO):
            def write(self, text): raise BrokenPipeError("closed")
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral", out=Closed())
        self.assertEqual(code, 1)
        self.assertEqual(self.record(err)["outcome"], "error")
        self.assertEqual((len(self.usage_rows()), free_caps.calls_today("mistral")), (1, 1))
        self.assertEqual(free_health.load_health()["mistral"]["status"], "ok")

    def test_missing_key_is_3_and_names_places_not_values(self):
        native_http.key_store(self.home).unlink()
        with FakeProvider([]) as srv:
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        self.assertEqual((code, out, srv.requests), (3, "", []))
        self.assertIn("~/.config/workerbees/.env", err)
        rec = self.record(err)
        self.assertEqual((rec["outcome"], rec["exit_code"]), ("key-missing", 3))

    def test_no_failure_reaches_another_provider(self):
        with FakeProvider([Reply(500, {"error": "x"})]) as a, FakeProvider([], fallback=Reply(200, reply_body("gemini"))) as b, \
             FakeProvider([], fallback=Reply(200, reply_body("openrouter"))) as c:
            self.point("mistral", a); self.point("gemini", b); self.point("openrouter", c)
            self.assertEqual(self.run_model("mistral")[0], 1)
            self.assertEqual((len(a.requests), b.requests, c.requests), (1, [], []))

    def test_key_never_appears_in_any_output_or_file(self):
        cases = ((Reply(200, reply_body("mistral")), 0), (Reply(500, {"error": "bad"}), 1), (Reply(429, {"error": "r"}), 75))
        for reply, want in cases:
            with self.subTest(code=want), FakeProvider([reply]) as srv:
                self.point("mistral", srv)
                target = self.ws / f"u{want}.json"
                code, out, err = self.run_model("mistral", ["--usage-out", str(target)])
                self.assertEqual(code, want)
                rec = self.record(err)
                blob = out + err + json.dumps(rec) + target.read_text(encoding="utf-8")
                self.assertNotIn(self.key("mistral"), blob)

    def test_unwritable_usage_out_after_the_reply_keeps_stdout_and_exit_code(self):
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            with mock.patch("agents_inc.install.bare_run._write_json_file", side_effect=OSError("disk full")) as w:
                code, out, err = self.run_model("mistral", ["--usage-out", str(self.ws / "u.json")])
        self.assertEqual((code, out), (0, "the reply"))
        self.assertIn("cannot write", err)
        self.assertTrue(w.called)

    def test_state_file_errors_do_not_change_the_exit_code(self):
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            with mock.patch.object(free_health, "report", side_effect=OSError("locked")), \
                 mock.patch.object(free_caps, "record_call", side_effect=OSError("read-only")):
                code, out, _ = self.run_model("mistral")
        self.assertEqual((code, out), (0, "the reply"))

    def test_usage_out_is_0600_and_overwritten(self):
        target = self.ws / "u.json"; target.write_text("old", encoding="utf-8"); target.chmod(0o644)
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            self.assertEqual(self.run_model("mistral", ["--usage-out", str(target)])[0], 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["outcome"], "ok")
        self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")


class Refusals(RunBareBase):
    def refused(self, argv_extra, stdin=PROMPT.encode(), provider="mistral", want_in_err=()):
        with FakeProvider([]) as srv:
            self.point(provider, srv)
            code, out, err = self.run_model(provider, argv_extra, stdin)
        self.assertEqual((code, out, srv.requests), (2, "", []), err)
        for text in want_in_err: self.assertIn(text, err)
        self.assertEqual(self.run_dirs(), [])
        return err

    def test_flags_with_no_meaning_for_a_free_model(self):
        for flag, extra in (("--tools", []), ("--write", []), ("--host-tools", []), ("--network", []),
                            ("--lead", ["x"]), ("--run-dir", ["x"]), ("--home-repo", ["x"])):
            with self.subTest(flag=flag):
                self.refused([flag, *extra], want_in_err=(flag,))

    def test_empty_invalid_utf8_and_oversize_prompts(self):
        self.refused([], stdin=b"", want_in_err=("empty",))
        self.refused([], stdin=b"\xff\xfe\x00", want_in_err=("UTF-8",))
        self.refused([], stdin=b"x" * 48001, want_in_err=("48000",))

    def test_oversize_is_counted_in_characters_not_bytes(self):
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_model("mistral", stdin=("\u00e9" * 48000).encode("utf-8"))  # 96000 bytes, 48000 chars
        self.assertEqual(code, 0, err)

    def test_bad_usage_out_cwd_and_classification_value(self):
        self.refused(["--usage-out", str(self.ws / "no" / "such" / "u.json")], want_in_err=("--usage-out",))
        with FakeProvider([]) as srv:
            self.point("mistral", srv)
            code, _, err = self.run_cli(["run", "--model", self.slug("mistral"), "--cwd", str(self.ws / "gone")])
            self.assertEqual((code, srv.requests), (2, []))
            self.assertIn("--cwd", err)
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            self.run_model("mistral", ["--classification", "secret"])
        self.assertEqual(cm.exception.code, 2)

    def test_a_timeout_that_is_not_above_zero_is_refused_before_any_work(self):
        for value in ("0", "-1", "-0.5", "nan"):
            with self.subTest(timeout=value):
                self.refused(["--timeout", value], want_in_err=("--timeout",))

    def test_a_stale_usage_out_record_never_survives_a_refusal(self):
        target = self.ws / "stale.json"
        for extra in (["--tools"], ["--timeout", "0"]):
            with self.subTest(extra=extra):
                target.write_text('{"old": true}\n', encoding="utf-8")
                self.refused(["--usage-out", str(target), *extra])
                self.assertFalse(target.exists())
        target.write_text('{"old": true}\n', encoding="utf-8")
        self.refused(["--usage-out", str(target)], stdin=b"")  # an empty prompt is refused after the check of the flags
        self.assertFalse(target.exists())

    def test_run_directory_that_cannot_be_created_is_1(self):
        blocker = self.ws / "blocker"; blocker.write_text("a file", encoding="utf-8")
        with FakeProvider([]) as srv, mock.patch("agents_inc.install.dispatch.default_parent", return_value=blocker / "runs"):
            self.point("mistral", srv)
            code, out, err = self.run_model("mistral")
        self.assertEqual((code, out, srv.requests), (1, "", []))
        self.assertIn("run directory", err)

    def test_unknown_slug_is_refused_with_2_before_any_codex_lookup(self):
        self.install_fixture()
        for slug in ("google/gemma-4-31b-it", "no-such-model"):  # a paid OpenRouter slug and a typo
            with self.subTest(slug=slug), FakeProvider([]) as srv:
                for provider in PROVIDERS: self.point(provider, srv)
                code, out, err = self.run_cli(["run", "--model", slug, "--cwd", str(self.ws)])
                self.assertEqual((code, out, srv.requests), (2, "", []))
                self.assertIn("FREE_MODELS", err)
        self.run_codex.assert_not_called()

    def test_claude_alias_still_points_to_dispatch(self):
        self.install_fixture()
        code, _, err = self.run_cli(["run", "--model", "opus", "--cwd", str(self.ws)])
        self.assertEqual(code, 2); self.assertIn("agents-inc dispatch --model opus", err)
        self.run_codex.assert_not_called()

    def test_free_only_flags_on_a_codex_slug_are_refused(self):
        self.install_fixture()
        for flag, value in (("--classification", "public"), ("--usage-out", str(self.ws / "u.json"))):
            with self.subTest(flag=flag):
                code, _, err = self.run_cli(["run", "--model", "luna", "--cwd", str(self.ws), flag, value])
                self.assertEqual(code, 2); self.assertIn(flag, err)
        self.run_codex.assert_not_called()
        self.assertEqual(self.run_cli(["run", "--model", "luna", "--cwd", str(self.ws)])[0], 0)
        self.run_codex.assert_called_once()

    def test_the_free_branch_needs_no_install_receipt(self):
        self.assertFalse(self.paths.receipt.exists())
        with FakeProvider([Reply(200, reply_body("mistral"))]) as srv:
            self.point("mistral", srv)
            self.assertEqual(self.run_model("mistral")[0], 0)

    def test_run_stays_operator_only_inside_the_sandbox(self):
        code, _, err = self.run_model("mistral", SANDBOX_RUNTIME="1")
        self.assertEqual(code, 69); self.assertIn("refused inside the sandbox", err)


class Classification(RunBareBase):
    def run_cls(self, value=None, provider="mistral", cwd=None):
        argv = ["run", "--model", self.slug(provider), "--cwd", str(cwd or self.ws)]
        if value: argv += ["--classification", value]
        with FakeProvider([], fallback=Reply(200, reply_body(provider))) as srv:
            self.point(provider, srv)
            code, out, err = self.run_cli(argv)
        return code, err, srv.requests

    def test_confidential_without_a_grant_is_3_with_no_request_and_no_run_directory(self):
        code, err, requests = self.run_cls("confidential")
        self.assertEqual((code, requests, self.run_dirs()), (3, [], []))
        self.assertIn(f"agents-inc native allow mistral --workspace {self.ws}", err)

    def test_native_allow_covers_the_directory_and_its_subdirectories(self):
        native.allow(self.paths, "mistral", str(self.ws))
        code, err, requests = self.run_cls("confidential")
        self.assertEqual((code, len(requests)), (0, 1), err)
        self.assertEqual(self.record(err)["classification"], "confidential")
        sub = self.ws / "deep" / "er"; sub.mkdir(parents=True)
        self.assertEqual(self.run_cls("confidential", cwd=sub)[0], 0)

    def test_workspace_authorization_file_is_a_grant_for_the_exact_directory(self):
        (self.ws / ".workerbees").mkdir()
        (self.ws / ".workerbees" / "authorization.json").write_text(json.dumps({"optional_providers": True}), encoding="utf-8")
        self.assertEqual(self.run_cls("confidential")[0], 0)

    def test_the_refusal_names_the_grant_value(self):
        _, err, _ = self.run_cls("confidential")
        self.assertIn('with "optional_providers": true)', err)

    def test_a_damaged_record_file_refuses_when_a_classification_is_given(self):
        (self.paths.state / native.ALLOW_FILE).parent.mkdir(parents=True, exist_ok=True)
        (self.paths.state / native.ALLOW_FILE).write_text("{", encoding="utf-8")
        for value in ("public", "confidential"):
            code, err, requests = self.run_cls(value)
            self.assertEqual((code, requests), (3, []), value)
            self.assertIn("records-damaged", err)

    def test_the_install_default_all_is_not_a_grant(self):
        native.write_default(self.paths, "mistral", "all")
        self.assertEqual(self.run_cls("confidential")[0], 3)

    def test_a_deny_record_refuses_when_a_classification_is_given(self):
        native.allow(self.paths, "mistral", str(self.ws))
        native.deny(self.paths, "mistral", str(self.ws))
        (self.ws / ".workerbees").mkdir()
        (self.ws / ".workerbees" / "authorization.json").write_text(json.dumps({"optional_providers": True}), encoding="utf-8")
        for value in ("confidential", "public", "internal"):
            with self.subTest(value=value):
                code, _, requests = self.run_cls(value)
                self.assertEqual((code, requests), (3, []))

    def test_without_the_flag_no_check_runs_even_with_a_deny_record(self):
        native.deny(self.paths, "mistral", str(self.ws))
        code, err, requests = self.run_cls(None)
        self.assertEqual((code, len(requests)), (0, 1), err)
        self.assertIsNone(self.record(err)["classification"])

    def test_public_and_internal_run_no_further_check(self):
        for value in ("public", "internal"):
            with self.subTest(value=value):
                code, err, _ = self.run_cls(value)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.record(err)["classification"], value)


class Caps(RunBareBase):
    def caps_json(self): return json.loads(self.run_cli(["caps", "--json"])[1])["providers"]

    def test_caps_set_and_default_round_trip_keeping_other_keys(self):
        self.write_settings({"agent_gate": "advisory"})
        self.assertEqual(self.run_cli(["caps", "--json"])[0], 0)
        self.assertEqual(self.caps_json()["mistral"]["source"], "routing")
        code, out, _ = self.run_cli(["caps", "set", "mistral", "2000"])
        self.assertEqual(code, 0); self.assertIn("mistral", out)
        self.assertEqual((self.caps_json()["mistral"]["cap"], self.caps_json()["mistral"]["source"]), (2000, "settings"))
        data = json.loads(self.paths.settings.read_text(encoding="utf-8"))
        self.assertEqual(data, {"agent_gate": "advisory", "daily_caps": {"mistral": 2000}})
        code, out, _ = self.run_cli(["caps", "set", "mistral", "default"])
        self.assertEqual(code, 0)
        self.assertEqual(self.caps_json()["mistral"]["source"], "routing")
        self.assertNotEqual(self.caps_json()["mistral"]["cap"], 2000)
        self.assertIn(f"default cap {self.caps_json()['mistral']['cap']})", out)  # the default now in force, not the removed override
        self.assertNotIn("default cap 2000", out)
        data = json.loads(self.paths.settings.read_text(encoding="utf-8"))
        self.assertEqual(data, {"agent_gate": "advisory", "daily_caps": {}})
        self.assertEqual(oct(self.paths.settings.stat().st_mode & 0o777), "0o600")

    def test_the_read_form_prints_one_line_per_provider(self):
        code, out, _ = self.run_cli(["caps"])
        self.assertEqual(code, 0)
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertEqual([x.split(":")[0] for x in lines], ["gemini", "mistral", "openrouter"])
        self.assertIn("cap 500 (routing)", lines[1]); self.assertIn("resets", lines[1])

    def test_invalid_stored_values_are_ignored_and_noted(self):
        for bad in (0, 1_000_001, True, "5"):
            with self.subTest(bad=bad):
                self.write_settings({"daily_caps": {"mistral": bad}})
                row = self.caps_json()["mistral"]
                self.assertEqual((row["cap"], row["source"], row["note"]), (500, "routing", "settings value ignored"))
                self.assertIn("settings value ignored", self.run_cli(["caps"])[1])

    def test_caps_set_refuses_a_bad_provider_or_value_with_2(self):
        for argv in (["caps", "set", "ollama", "5"], ["caps", "set", "mistral", "0"], ["caps", "set", "mistral", "1000001"],
                     ["caps", "set", "mistral", "five"], ["caps", "set", "mistral", "2.5"], ["caps", "set", "mistral"],
                     ["caps", "set"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(argv)[0], 2)
        self.assertFalse(self.paths.settings.exists())
        self.assertEqual(self.run_cli(["caps", "set", "mistral", "1000000"])[0], 0)

    def test_caps_set_on_a_malformed_settings_file_is_1_and_leaves_it_alone(self):
        self.write_settings("{not json")
        code, _, err = self.run_cli(["caps", "set", "mistral", "5"])
        self.assertEqual(code, 1); self.assertIn("settings.json", err)
        self.assertEqual(self.paths.settings.read_text(encoding="utf-8"), "{not json")

    def test_caps_set_is_refused_in_the_bash_sandbox_but_reading_works(self):
        before = {"daily_caps": {"gemini": 9}}; self.write_settings(before)
        code, _, err = self.run_cli(["caps", "set", "mistral", "5"], SANDBOX_RUNTIME="1")
        self.assertEqual(code, 69); self.assertIn("caps set", err)
        self.assertEqual(json.loads(self.paths.settings.read_text(encoding="utf-8")), before)
        with FakeProvider([]) as srv:
            for provider in PROVIDERS: self.point(provider, srv)
            self.assertEqual(self.run_cli(["caps", "--json"], SANDBOX_RUNTIME="1")[0], 0)
            self.assertEqual(self.run_cli(["caps"], CODEX_SANDBOX="1")[0], 0)
            self.assertEqual(srv.requests, [])

    def test_caps_names_ignored_providers(self):
        self.write_settings({"daily_caps": {"ollama": 3}})
        report = json.loads(self.run_cli(["caps", "--json"])[1])
        self.assertEqual(report["ignored"], ["ollama"])


if __name__ == "__main__":
    unittest.main()
