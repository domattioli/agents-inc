import contextlib
import os
import unittest
import tempfile
import threading
import sqlite3
import json
from pathlib import Path
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from agents_inc.control import Control, ReplayResult
from agents_inc.envelope import Decision


@contextlib.contextmanager
def _database_out_of_reach(control):
    """Put a file where the database directory is, so sqlite3 raises "unable to open database file". That is the error
    of a directory without access, and unlike a file mode it also stops root."""
    db_dir = control.db_path.parent
    aside = db_dir.with_name("aside")
    db_dir.rename(aside)
    db_dir.write_text("", encoding="utf-8")
    try:
        yield
    finally:
        db_dir.unlink()
        aside.rename(db_dir)


class TestControlDecisions(unittest.TestCase):
    """Test decision recording and retrieval."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_record_decision_stores_and_retrieves(self):
        """Test that decisions are durable and readable."""
        decision = Decision(
            allowed=True,
            decision_id="dec-001",
            reason_code="AUTHORIZED",
            reason="User is authorized",
            policy_version="v1.0",
            checked_rules=["rule_1", "rule_2"]
        )

        # Record decision
        result = self.control.record_decision(decision, "run-001", "node-001", "hash-abc")
        self.assertTrue(result)

        # Verify it's in the database
        conn = sqlite3.connect(str(self.control.db_path))
        cur = conn.cursor()
        cur.execute("SELECT * FROM decisions WHERE decision_id = ?", ("dec-001",))
        row = cur.fetchone()
        conn.close()

        self.assertIsNotNone(row)
        self.assertEqual(row[0], "dec-001")  # decision_id
        self.assertEqual(row[4], 1)  # allowed (True -> 1)
        self.assertEqual(row[5], "AUTHORIZED")  # reason_code
        checked_rules = json.loads(row[7])
        self.assertEqual(checked_rules, ["rule_1", "rule_2"])

    def test_record_decision_denied(self):
        """Test recording a denied decision."""
        decision = Decision(
            allowed=False,
            decision_id="dec-002",
            reason_code="UNAUTHORIZED",
            reason="Insufficient permissions",
            policy_version="v1.0",
            checked_rules=["rule_3"]
        )

        result = self.control.record_decision(decision, "run-002", "node-002", "hash-def")
        self.assertTrue(result)

        conn = sqlite3.connect(str(self.control.db_path))
        cur = conn.cursor()
        cur.execute("SELECT allowed, reason_code FROM decisions WHERE decision_id = ?", ("dec-002",))
        row = cur.fetchone()
        conn.close()

        self.assertEqual(row[0], 0)  # allowed False -> 0
        self.assertEqual(row[1], "UNAUTHORIZED")


class TestControlReservations(unittest.TestCase):
    """Test budget reservations and release."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_reserve_and_release(self):
        """Test reservation creation and release."""
        # Reserve budget
        result = self.control.reserve("run-001", "node-001", calls=5, seconds=10.0)
        self.assertTrue(result)

        # Check it's unreleased
        used = self.control.used("run-001")
        self.assertEqual(used["calls"], 5)
        self.assertEqual(used["seconds"], 10.0)

        # Release it
        result = self.control.release("run-001", "node-001")
        self.assertTrue(result)

        # Check it's no longer counted
        used = self.control.used("run-001")
        self.assertEqual(used["calls"], 0)
        self.assertEqual(used["seconds"], 0.0)

    def test_reservations_serialize_per_run(self):
        self.control.reserve("run-001", "node-001", calls=3, seconds=5.0)
        self.assertFalse(self.control.reserve("run-001", "node-002", calls=2, seconds=3.0))

        used = self.control.used("run-001")
        self.assertEqual(used["calls"], 3)
        self.assertEqual(used["seconds"], 5.0)

        # Release one
        self.control.release("run-001", "node-001")

        used = self.control.used("run-001")
        self.assertEqual(used["calls"], 0)
        self.assertEqual(used["seconds"], 0.0)

    def test_used_empty_run(self):
        """Test used() on run with no reservations."""
        used = self.control.used("run-nonexistent")
        self.assertEqual(used["calls"], 0)
        self.assertEqual(used["seconds"], 0.0)

    @unittest.skipIf(os.name == "nt", 'SQLite file stays locked or read-only chmod is not honoured on Windows')
    def test_concurrent_same_run_one_denied_run_busy(self):
        barrier = threading.Barrier(2)
        results = []
        def attempt(node_id):
            control = Control(self.workspace)
            barrier.wait()
            results.append(control.reserve("run-thread", node_id))
        threads = [threading.Thread(target=attempt, args=(f"node-{i}",)) for i in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sorted(results), [False, True])
        with self.control._conn() as c:
            audit = c.execute("SELECT allowed,reason_code FROM decisions WHERE run_id='run-thread'").fetchall()
        self.assertEqual([tuple(row) for row in audit], [(0, "run_busy")])


class TestControlReplay(unittest.TestCase):
    """Test replay key deduplication and conflict detection."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_replay_new_message(self):
        """Test detecting a new message."""
        result = self.control.check_replay("msg-001", "hash-abc123")
        self.assertEqual(result.state, "new")
        self.assertIsNone(result.artifact_ref)

    @unittest.skipIf(os.name == "nt", 'SQLite file stays locked or read-only chmod is not honoured on Windows')
    def test_replay_readonly_returns_error(self):
        """Test that readonly DB returns error state, not new."""
        with _database_out_of_reach(self.control):
            result = self.control.check_replay("msg-001", "hash-abc123")
        self.assertEqual(result.state, "error")

    def test_replay_duplicate_message(self):
        """Test detecting a duplicate (same ID and hash)."""
        # Store first
        self.control.store_artifact("msg-001", "hash-abc123", "artifact-ref-1")

        # Check replay
        result = self.control.check_replay("msg-001", "hash-abc123")
        self.assertEqual(result.state, "duplicate")
        self.assertEqual(result.artifact_ref, "artifact-ref-1")

    def test_replay_conflict_message(self):
        """Test detecting a conflict (same ID, different hash)."""
        # Store first message
        self.control.store_artifact("msg-001", "hash-abc123", "artifact-ref-1")

        # Check with different hash
        result = self.control.check_replay("msg-001", "hash-different")
        self.assertEqual(result.state, "conflict")
        self.assertEqual(result.artifact_ref, "artifact-ref-1")


class TestControlCancellation(unittest.TestCase):
    """Test run cancellation tracking."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_cancel_and_check(self):
        """Test marking and checking cancellation."""
        # Initially not cancelled
        self.assertFalse(self.control.is_cancelled("run-001"))

        # Cancel
        result = self.control.cancel("run-001")
        self.assertTrue(result)

        # Now it's cancelled
        self.assertTrue(self.control.is_cancelled("run-001"))

    @unittest.skipIf(os.name == "nt", 'SQLite file stays locked or read-only chmod is not honoured on Windows')
    def test_is_cancelled_on_readonly_returns_true(self):
        """Test that is_cancelled returns True on readonly DB (fail closed)."""
        with _database_out_of_reach(self.control):
            result = self.control.is_cancelled("run-001")
        self.assertTrue(result)  # Fail closed: treat as cancelled


class TestControlLease(unittest.TestCase):
    """Test exclusive run lease acquisition and release."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_acquire_lease_exclusive(self):
        """Test that second acquire fails until release."""
        # First acquire succeeds
        result = self.control.acquire_lease("run-001")
        self.assertTrue(result)

        # Second acquire with different run fails
        result = self.control.acquire_lease("run-002")
        self.assertFalse(result)

        # Same run can re-acquire
        result = self.control.acquire_lease("run-001")
        self.assertTrue(result)

    def test_release_lease(self):
        """Test lease release and subsequent acquire by different run."""
        # Acquire with run-001
        self.control.acquire_lease("run-001")

        # Release
        result = self.control.release_lease("run-001")
        self.assertTrue(result)

        # Now run-002 can acquire
        result = self.control.acquire_lease("run-002")
        self.assertTrue(result)


class TestControlErrorHandling(unittest.TestCase):
    """Test error handling when database is unavailable."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    @unittest.skipIf(os.name == "nt", 'SQLite file stays locked or read-only chmod is not honoured on Windows')
    def test_record_decision_readonly_db_returns_false(self):
        """Test that recording to read-only DB returns False, doesn't raise."""
        decision = Decision(
            allowed=True,
            decision_id="dec-003",
            reason_code="TEST",
            reason="test",
            policy_version="v1.0"
        )

        def read_only():  # sqlite3 refuses the write itself: "attempt to write a readonly database"
            return sqlite3.connect(f"{self.control.db_path.as_uri()}?mode=ro", uri=True)

        # Should return False, not raise
        with mock.patch.object(self.control, "_conn", side_effect=read_only) as conn:
            self.assertFalse(self.control.record_decision(decision, "run-003", "node-003", "hash-xyz"))
        conn.assert_called_once()
        with _database_out_of_reach(self.control):
            self.assertFalse(self.control.record_decision(decision, "run-003", "node-003", "hash-xyz"))

    def test_record_decision_with_sqlite_error_raises(self):
        """Test that non-readonly sqlite errors raise ControlError."""
        from agents_inc.control import ControlError

        # Corrupt the database file by truncating it
        with open(self.control.db_path, "w", encoding="utf-8") as f:
            f.write("invalid sqlite content")

        decision = Decision(
            allowed=True,
            decision_id="dec-bad",
            reason_code="TEST",
            reason="test",
            policy_version="v1.0"
        )

        # Should raise ControlError, not return False
        with self.assertRaises(ControlError):
            self.control.record_decision(decision, "run-bad", "node-bad", "hash-bad")

    def test_reserve_negative_calls_returns_false(self):
        """Test that reserve with negative calls returns False."""
        result = self.control.reserve("run-001", "node-001", calls=-1, seconds=5.0)
        self.assertFalse(result)

    def test_reserve_negative_seconds_returns_false(self):
        """Test that reserve with negative seconds returns False."""
        result = self.control.reserve("run-001", "node-001", calls=5, seconds=-1.0)
        self.assertFalse(result)


class TestApprovals(unittest.TestCase):
    """Test governance approvals API."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        self.control = Control(self.workspace)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_self_approval_rejected(self):
        """Test that requester cannot be the approver."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        self.assertIsNotNone(approval_id)
        result = self.control.decide_approval(approval_id, "alice", "approved", "2026-09-05T00:00:00Z")
        self.assertFalse(result)

    def test_self_approval_case_insensitive(self):
        """Test that self-approval rejects case-insensitive with whitespace."""
        approval_id = self.control.request_approval(
            "run-001", "Alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        self.assertIsNotNone(approval_id)
        # " alice " should match "Alice" after strip+casefold
        result = self.control.decide_approval(approval_id, " alice ", "approved", "2026-09-05T00:00:00Z")
        self.assertFalse(result)

    def test_expired_approval_rejected(self):
        """Test that expired approvals cannot be decided."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2020-01-01T00:00:00Z"
        )
        self.assertIsNotNone(approval_id)
        result = self.control.decide_approval(approval_id, "bob", "approved", "2026-09-05T00:00:00Z")
        self.assertFalse(result)

    def test_iso_parsing_with_z_suffix(self):
        """Test that ISO timestamps with Z suffix parse correctly."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        # Both formats should work
        result = self.control.decide_approval(approval_id, "bob", "approved", "2026-01-01T12:00:00Z")
        self.assertTrue(result)

    def test_approved_binds_exact_action(self):
        """Test that approved binding requires exact action match."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        self.control.decide_approval(approval_id, "bob", "approved", "2026-09-05T00:00:00Z")

        # Exact match binds (now param required)
        self.assertTrue(self.control.approval_binds(approval_id, "delete", "file.txt", "hash123", "2026-09-05T00:00:00Z"))

        # Different action does not bind
        self.assertFalse(self.control.approval_binds(approval_id, "read", "file.txt", "hash123", "2026-09-05T00:00:00Z"))

    def test_approval_binds_expired_approval(self):
        """Test that expired approval does not bind."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2026-09-05T00:00:00Z"
        )
        self.control.decide_approval(approval_id, "bob", "approved", "2026-09-04T12:00:00Z")

        # Should not bind after expiry
        self.assertFalse(self.control.approval_binds(approval_id, "delete", "file.txt", "hash123", "2026-09-06T00:00:00Z"))

    def test_changed_artifact_hash_binds_false(self):
        """Test that changed artifact_hash causes binding to fail."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        self.control.decide_approval(approval_id, "bob", "approved", "2026-09-05T00:00:00Z")

        # Different artifact_hash does not bind
        self.assertFalse(self.control.approval_binds(approval_id, "delete", "file.txt", "hash456", "2026-09-05T00:00:00Z"))

    def test_field_capping_at_256_chars(self):
        """Test that TEXT fields are capped at 256 chars on insert."""
        long_action = "a" * 300
        long_resource = "b" * 300
        long_risk = "c" * 300
        approval_id = self.control.request_approval(
            "run-001", "alice", long_action, long_resource, "hash123", long_risk, ["rule1"], "2099-01-01T00:00:00Z"
        )
        self.assertIsNotNone(approval_id)

        # Verify fields are truncated in DB
        conn = sqlite3.connect(str(self.control.db_path))
        cur = conn.cursor()
        cur.execute("SELECT action, resource, risk FROM approvals WHERE approval_id = ?", (approval_id,))
        row = cur.fetchone()
        conn.close()

        self.assertEqual(len(row[0]), 256)  # action truncated to 256
        self.assertEqual(len(row[1]), 256)  # resource truncated to 256
        self.assertEqual(len(row[2]), 256)  # risk truncated to 256

    def test_double_decide_rejected(self):
        """Test that approvals cannot be decided twice."""
        approval_id = self.control.request_approval(
            "run-001", "alice", "delete", "file.txt", "hash123", "high", ["rule1"], "2099-01-01T00:00:00Z"
        )
        result1 = self.control.decide_approval(approval_id, "bob", "approved", "2026-09-05T00:00:00Z")
        self.assertTrue(result1)

        # Second decide fails
        result2 = self.control.decide_approval(approval_id, "charlie", "denied", "2026-09-06T00:00:00Z")
        self.assertFalse(result2)


if __name__ == "__main__":
    unittest.main()
