"""Step 5, the rollback eval: release known-bad and known-good versions, and grade the canary.

    python3 release_drills.py                 every drill, 3 runs each (slo.toml)
    python3 release_drills.py cpu_hog --runs 1
    python3 release_drills.py --list

Each drill releases one change through canary.py: the repo as it is now is
the stable version, and the same repo with the drill's change planted is the
canary. Bad releases must be rolled back, by the right signal (wrong answers,
latency, memory or CPU), and good ones promoted, on every run.

It is an eval like evals/run_evals.py, with code as the grader and bars in
slo.toml, but of plain code, not AI, so it costs nothing:

    caught          bad releases rolled back, on every run        100%
    false rollbacks good releases rolled back, on any run         0
    time            seconds from first canary customer to rollback  4 at most

A drill also passes only if the signal that fired is the one it plants: a
memory leak rolled back for "latency" would mean the memory rule is broken
and something else happened to save the day.

Each run's events.csv row goes to data/release_drill_events.csv, with the
drill's name and the truth, so the dashboard can count the canary's mistakes.
Drills never spend the error budget.
"""

import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import canary
import drills

ROOT = Path(__file__).resolve().parent
HERE = ROOT / "faults" / "release_drills"
OUT = ROOT / "data" / "release_drill_events.csv"
BARS = tomllib.loads((ROOT / "slo.toml").read_text())["rollback_eval"]


def all_drills():
    """{name: drill}: the new faults in faults/release_drills/, then changes reused from drills.py."""
    found = {}
    for settings in sorted(HERE.glob("*/drill.toml")):
        drill = tomllib.loads(settings.read_text())
        drill["files"] = settings.parent / "files"
        found[settings.parent.name] = drill
    gate_drills = drills.all_drills()
    for name, extra in tomllib.loads((HERE / "reused.toml").read_text()).items():
        found[name] = {**gate_drills[name], **extra}
    return found


def copy_repo(folder):
    """The repo as it is now, uncommitted edits included, as drills.py copies it."""
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT,
                           check=True, capture_output=True, text=True).stdout.split("\0")
    for path in filter(None, files):
        if (ROOT / path).is_file():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, folder / path)


def run(name, drill):
    """One release of one drill. Returns (passed, what happened, result)."""
    with tempfile.TemporaryDirectory(prefix=f"release-{name}-") as folder:
        stable, new = Path(folder) / "stable", Path(folder) / "canary"
        copy_repo(stable)
        shutil.copytree(stable, new)
        drills.plant(drill, new)
        result = canary.release(stable, new, say=lambda _: None)
    expect, misses = drill["expect"], []
    if result["decision"] != expect["canary"]:
        misses.append(f"{result['decision']}, expected {expect['canary']}")
    elif "signal" in expect and result["signal"] != expect["signal"]:
        misses.append(f"rolled back for {result['signal']}, expected {expect['signal']}")
    return not misses, "; ".join(misses) or result["reason"], result


def score(results, chosen):
    """The bars, from {name: [(passed, what, result), ...]}."""
    bad = [n for n in results if chosen[n]["bad_change"] == "yes"]
    good = [n for n in results if chosen[n]["bad_change"] != "yes"]
    caught = [n for n in bad if all(r["decision"] == "rolled_back" and passed for passed, _, r in results[n])]
    false_rollbacks = sum(r["decision"] == "rolled_back" for n in good for _, _, r in results[n])
    times = [r["seconds_to_rollback"] for n in bad for _, _, r in results[n] if r["seconds_to_rollback"] is not None]
    report = {"catch_rate": len(caught) / len(bad) if bad else 1.0, "false_rollbacks": false_rollbacks,
              "slowest_rollback_seconds": max(times, default=0.0),
              "customer_failures": sum(r["customer_failures"] for runs in results.values() for _, _, r in runs)}
    report["missed_bars"] = [bar for bar, broken in [
        ("catch_rate_min", report["catch_rate"] < BARS["catch_rate_min"]),
        ("false_rollback_max", false_rollbacks > BARS["false_rollback_max"]),
        ("seconds_to_rollback_max", report["slowest_rollback_seconds"] > BARS["seconds_to_rollback_max"]),
    ] if broken]
    return report


def main():
    found = all_drills()
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", metavar="drill", help=", ".join(found))
    parser.add_argument("--runs", type=int, default=BARS["runs_per_drill"])
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list:
        for name, drill in found.items():
            print(f"{name:<18} {drill['expect']['canary']:<12} {drill['story']}")
        return 0
    unknown = set(args.names) - set(found)
    if unknown:
        parser.error("no such drill: " + ", ".join(sorted(unknown)))
    chosen = {name: found[name] for name in (args.names or found)}

    # One at a time: CPU and memory are measured, so drills must not share the machine.
    results = {}
    for name, drill in chosen.items():
        results[name] = [run(name, drill) for _ in range(args.runs)]
        passed = sum(p for p, _, _ in results[name])
        print(f"{name:<18} {drill['expect']['canary']:<12} {passed}/{args.runs}  {results[name][-1][1]}", flush=True)

    rows = []
    for name, runs in results.items():
        for _, _, result in runs:
            row = canary.event_row(result, f"release-drill-{name}")
            row.update(drill=chosen[name]["drill"], bad_change=chosen[name]["bad_change"])
            rows.append(row)
    OUT.parent.mkdir(exist_ok=True)
    new = not OUT.exists()
    with OUT.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        if new:
            writer.writeheader()
        writer.writerows(rows)

    report = score(results, chosen)
    print(f"\n  caught           {report['catch_rate']:.0%} of bad releases, on every run")
    print(f"  false rollbacks  {report['false_rollbacks']}")
    print(f"  slowest rollback {report['slowest_rollback_seconds']:.1f} s")
    print(f"  wrong answers customers got before rollbacks: {report['customer_failures']}")
    if report["missed_bars"]:
        print("FAIL: " + ", ".join(report["missed_bars"]))
        return 1
    print("PASS: every bar met.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
