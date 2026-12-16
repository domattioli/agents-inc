"""Retroactive Jev rung check: ask Jev about dispatches that already ran, and re-price them at its pick.

Reads past dispatch run directories (each holds slots.json, run.json and, since the token-bench work, usage.json),
asks Jev the same question `agents-inc dispatch` asks under AGENTS_INC_JEV_ROUTE, and writes one JSON row per run.

What this measures, and what it cannot:
  - Measured: Jev's pick per past dispatch, its Jev cost, and how often it would have moved a run down the ladder.
  - Estimated: the cost at Jev's pick, as the run's own tokens re-priced at the cheaper model's list price.
    A cheaper model would not spend the same tokens, and may fail the task. The estimate carries no quality check;
    only a live R-vs-B bench (tools/delegation_bench.py --arms B,R) tests quality. Label it as an estimate.

Usage:
  python3 tools/jev_route_replay.py --runs ~/.local/state/agents-inc/dispatch-runs --out replay.jsonl
  python3 tools/jev_route_replay.py --runs <bench-out>/homes/*/.local/state/agents-inc/dispatch-runs --out r.jsonl
  python3 tools/jev_route_replay.py --rollup replay.jsonl
  --dry-run lists the runs that would be asked, without calling Jev. Needs TYPESAFE_API_KEY otherwise.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agents_inc import jev_route  # noqa: E402


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def runs_in(roots: list[Path]):
    for root in roots:
        for run_json in sorted(root.glob("*/run.json")):
            yield run_json.parent


def replay_one(run_dir: Path, asker=None) -> dict | None:
    spec, slots = _read(run_dir / "run.json"), _read(run_dir / "slots.json")
    if not isinstance(spec, dict) or not isinstance(slots, dict):
        return None
    model = spec.get("model")
    usage = _read(run_dir / "usage.json")
    row = {"run_id": spec.get("run_id") or run_dir.name, "run_dir": str(run_dir), "model": model,
           "effort": spec.get("effort"), "status": spec.get("status"), "outcome": spec.get("outcome"),
           "has_usage": isinstance(usage, dict)}
    pick = jev_route.route(model, slots, effort_set=spec.get("effort") is not None, route_mode="advise", asker=asker)
    row["jev"] = pick.to_json()
    if isinstance(usage, dict) and pick.jev_model:
        row["usd_actual"] = jev_route.price(model, usage)
        row["usd_at_jev_pick_est"] = jev_route.price(pick.jev_model, usage)
    return row


def rollup(path: Path) -> str:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    asked = [r for r in rows if r["jev"]["source"] == "jev"]
    down = [r for r in asked if r["jev"]["jev_model"] != r["model"]]
    priced = [r for r in asked if "usd_actual" in r]
    actual = sum(r["usd_actual"] or 0 for r in priced)
    est = sum(r["usd_at_jev_pick_est"] or 0 for r in priced)
    jev_usd = sum((r["jev"].get("jev_usage") or {}).get("cost_usd", 0) for r in asked)
    by_source: dict[str, int] = {}
    for r in rows:
        by_source[r["jev"]["source"]] = by_source.get(r["jev"]["source"], 0) + 1
    moves: dict[str, int] = {}
    for r in down:
        k = f"{r['model']} -> {r['jev']['jev_model']}"
        moves[k] = moves.get(k, 0) + 1
    lines = [
        "# Jev rung check, replayed on past dispatches",
        "",
        f"- Runs read: {len(rows)}. By outcome of the check: "
        + ", ".join(f"{k} {v}" for k, v in sorted(by_source.items())),
        f"- Jev would move down: {len(down)} of {len(asked)} asked"
        + (" (" + ", ".join(f"{k}: {v}" for k, v in sorted(moves.items())) + ")" if moves else ""),
        f"- Runs with recorded token usage: {len(priced)} of {len(asked)} asked",
        f"- List price as run: ${actual:.4f}. Same tokens at Jev's pick (estimate, no quality check): ${est:.4f}."
        f" Jev's own cost: ${jev_usd:.6f}.",
        "- The estimate assumes the cheaper model spends the same tokens and still passes. Neither is known."
        " Only a live B vs R bench tests that.",
        "",
        "| run | ran | Jev pick | p(pick) | outcome | USD as run | USD at pick (est.) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in asked:
        j = r["jev"]
        p = j["probabilities"].get(j["jev_model"])
        lines.append(f"| {r['run_id']} | {r['model']} | {j['jev_model']} | {p} | {r.get('outcome')} | "
                     f"{r.get('usd_actual', '')} | {r.get('usd_at_jev_pick_est', '')} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", type=Path, nargs="*", default=[])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rollup", type=Path)
    a = ap.parse_args()
    if a.rollup:
        print(rollup(a.rollup))
        return
    if not a.runs:
        raise SystemExit("--runs is required")
    dirs = list(runs_in(a.runs))
    if a.dry_run:
        for d in dirs:
            spec = _read(d / "run.json") or {}
            print(f"{d.name}\t{spec.get('model')}\tusage={'yes' if (d / 'usage.json').is_file() else 'no'}")
        print(f"{len(dirs)} runs", file=sys.stderr)
        return
    if not a.out:
        raise SystemExit("--out is required")
    import os
    if not os.environ.get("TYPESAFE_API_KEY"):
        raise SystemExit("TYPESAFE_API_KEY is not set: every run would fall back and nothing would be measured")
    done = {json.loads(l)["run_dir"] for l in a.out.read_text().splitlines() if l.strip()} if a.out.exists() else set()
    with a.out.open("a") as f:
        for d in dirs:
            if str(d) in done:
                continue  # resumable: a rerun asks only about new runs
            row = replay_one(d)
            if row is not None:
                f.write(json.dumps(row) + "\n")
                f.flush()
                print(f"{row['run_id']}: {row['model']} -> {row['jev']['jev_model'] or row['jev']['source']}",
                      file=sys.stderr)


if __name__ == "__main__":
    main()
