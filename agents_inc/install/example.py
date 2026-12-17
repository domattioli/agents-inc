"""`agents-inc example` (spec 053 US5): a stand-in delegate plants one wrong total in a temporary workspace, one real
gate runs through the same gate and outcome code as a dispatch, and a receipt names the defect and the check.
No model, no network, no key, no write under HOME, no ledger row."""
from __future__ import annotations
import shutil, sys, tempfile
from pathlib import Path

EXPECTED = "item a: 10\nitem b: 20\ntotal: 30\n"
PLANTED = "total: 31"  # the stand-in writes this line instead of `total: 30`


def _stand_in(workspace: Path) -> None:
    """The delegate: writes the file with one wrong total. Calls no model."""
    (workspace / "expected.txt").write_text(EXPECTED, encoding="utf-8")
    (workspace / "invoice.txt").write_text(EXPECTED.replace("total: 30", PLANTED), encoding="utf-8")


def _gate_argv() -> list[str]:
    # diff prints the wrong line itself and needs nothing under HOME; Windows has none, so use the interpreter there.
    if sys.platform == "win32":
        code = ("import sys;a=open('expected.txt').read().splitlines();b=open('invoice.txt').read().splitlines();"
                "d=[l for l in b if l not in a];print('\\n'.join('> '+l for l in d));sys.exit(1 if d else 0)")
        return [sys.executable, "-c", code]
    return ["diff", "expected.txt", "invoice.txt"]


def run() -> int:
    from . import dispatch  # lazy: dispatch imports from cli
    workspace = Path(tempfile.mkdtemp(prefix="agents-inc-example-"))
    try:
        _stand_in(workspace)
        argv = _gate_argv()
        spec = {"cwd": str(workspace), "gate_commands": [{"argv": argv, "cwd": ".", "timeout_s": 30, "expect_rc": 0}]}
        results, gate_reason = dispatch._run_gates(spec)
        outcome, reason = dispatch._outcome(spec, "COMPLIANT", 0, 0, None, gate_reason, gated=True)
        row = results[0]
        caught = row["state"] == "failed" and row["reason"] == "gate-failed" and PLANTED in row["excerpt"]
        print("agents-inc example: a stand-in delegate with no model and no network wrote one wrong total.")
        print(f"defect: {PLANTED} (the correct line is total: 30)")
        print(f"check: {' '.join(argv)} -> exit {row['rc']}, last line: {row['last_line'] or 'none'}")
        print(f"sandbox: {spec['gate_sandbox']}")
        print(f"outcome: {outcome} reason={reason}")
        print("review: none")
        print("accepted: not-recorded")
        if caught and (outcome, reason) == ("red", "gate-failed"):
            print("A red result is the expected success of this example: the gate caught the planted defect.")
            return 0
        why = row.get("error") or row["reason"] or row["state"]
        print(f"agents-inc example: FAILED. The gate did not fail on the planted defect ({why}). "
              "This is not the expected result.", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
