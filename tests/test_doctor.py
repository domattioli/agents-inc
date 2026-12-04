import json, subprocess, tempfile, unittest
from pathlib import Path
from agents_inc import doctor
from agents_inc.adapters.base import WorkerResult

def fake(status, out="", err=""):
    def r(cmd, stdin_text, timeout=300, cwd=None): return WorkerResult(status, out, err, 0 if status=="returned" else 1)
    return r

class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        self.codex = self.ws / "codex"
        self.codex.touch()
    def test_pong_is_ok(self):
        self.assertEqual(doctor.probe_cli("claude", runner=fake("returned", "PONG"))["status"], "ok")
    def test_not_logged_in(self):
        self.assertEqual(doctor.probe_cli("claude", runner=fake("returned", "Not logged in · Please run /login"))["status"], "WB_AUTH_REQUIRED")
    def test_missing_cli(self):
        self.assertEqual(doctor.probe_cli("codex", runner=fake("failed", "", "WB_CLI_NOT_FOUND: x"), codex_executable=str(self.codex))["status"], "WB_CLI_NOT_FOUND")
    def test_codex_without_executable_fails_closed(self):
        self.assertEqual(doctor.probe_cli("codex", runner=fake("returned", "PONG"))["status"], "WB_CLI_NOT_FOUND")
    def test_quota(self):
        self.assertEqual(doctor.probe_cli("codex", runner=fake("paused", "", "usage limit"), codex_executable=str(self.codex))["status"], "WB_QUOTA_EXHAUSTED")
    def test_run_writes_cache_and_available_skips_failed(self):
        calls = {"n": 0}
        def r(cmd, stdin_text, timeout=300, cwd=None):
            calls["n"] += 1
            return WorkerResult("returned", "PONG" if cmd[0] == "claude" else "Not logged in", "", 0)
        doctor.run(self.ws, runner=r, codex_executable=str(self.codex))
        cache = json.loads((self.ws / ".workerbees" / "doctor.json").read_text(encoding="utf-8"))
        self.assertEqual(cache["results"]["codex"]["status"], "WB_AUTH_REQUIRED")
        self.assertEqual(doctor.available(self.ws, env_path=self.ws / "no.env", extra_env_paths=[]), {"claude"})
    def test_quota_paused_listed(self):
        def r(cmd, stdin_text, timeout=300, cwd=None):
            if cmd[0] == "claude": return WorkerResult("paused", "", "usage limit", 1)
            else: return WorkerResult("returned", "PONG", "", 0)
        result = doctor.run(self.ws, runner=r, codex_executable=str(self.codex))
        self.assertIn("paused", result)
        self.assertEqual(result["paused"], ["claude"])
        paused = doctor.quota_paused(self.ws)
        self.assertEqual(paused, ["claude"])

    def test_openrouter_probe_writes_cache_and_keeps_failures(self):
        def runner(cmd, **kwargs):
            model = kwargs["env"]["MODEL"]
            if model == "openrouter/auto:free":
                return subprocess.CompletedProcess(cmd, 1, "", "oask error 429: quota")
            return subprocess.CompletedProcess(cmd, 0, "PONG\nPOSITIVE\n", "")
        out = doctor.probe_openrouter_models(self.ws, runner=runner)
        cache = json.loads((self.ws / ".workerbees/model_probes.json").read_text(encoding="utf-8"))
        self.assertEqual(cache, out)
        self.assertEqual(out["results"]["openrouter/auto:free"]["status"], "quota")
        self.assertTrue(any(v["status"] == "probed_ok" for v in out["results"].values()))

class DoctorLedgerTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        self.codex = self.ws / "codex"
        self.codex.touch()

    def test_doctor_run_creates_ledger_with_probe_nodes(self):
        """T022: doctor.run() records N probe nodes with edge_type='probes'."""
        from agents_inc.ledger import load
        
        calls = {"n": 0}
        def r(cmd, stdin_text, timeout=300, cwd=None):
            calls["n"] += 1
            return WorkerResult("returned", "PONG", "", 0)
        
        doctor.run(self.ws, runner=r, codex_executable=str(self.codex))
        ledger = load(self.ws)
        
        # Should have 2 nodes (claude and codex probes)
        self.assertEqual(len(ledger.nodes), 2)
        
        # All should have edge_type="probes" and parent_id=None
        for node in ledger.nodes.values():
            self.assertEqual(node.edge_type, "probes")
            self.assertIsNone(node.parent_id)
            self.assertEqual(node.task, "probe")
