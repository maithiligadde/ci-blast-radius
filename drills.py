"""Step 4, fault drills: plant known faults and check the gate catches each one.

    python3 drills.py                    run every drill
    python3 drills.py made_up_package    run some, by name
    python3 drills.py --list             list them
    python3 drills.py --save-cases evals/cases   also save each change as an eval case

Each drill is a real change through the real gate. The repo as it is now
(uncommitted edits included) is copied twice: once as the gate, the way
GitHub runs it from main, and once into a throwaway git repo, committed as
live. The drill's change goes on top as a second commit, and the gate's copy
of risk_gate.py decides on it. So a drill that edits the gate can't change
the gate that judges it, exactly as on GitHub.

With --save-cases, each drill's change is also saved as an eval case for the
diagnoser (diagnose.py): the diff and every part's test output, exactly what
it sees on GitHub, with the throwaway folder's path hidden so no case gives
away its drill's name. The right answers are kept apart, in
evals/answer_keys.toml.

A drill passes when the gate decides what the drill expects. Every run's
events.csv row, with the drill's name and the truth (bad_change), is appended
to data/drill_events.csv. These are the only rows where the right answer is
known, so they are how the dashboard counts the gate's mistakes.
"""

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FAULTS = ROOT / "faults"
OUT = ROOT / "data" / "drill_events.csv"


def all_drills():
    """Every drill: {name: settings}. Broken parts and version skew from step 1, then faults/pr_drills/."""
    drills = {}
    for folder in sorted(p for p in (FAULTS / "broken_component").iterdir() if p.is_dir()):
        drills[f"broken_{folder.name}"] = {
            "drill": "broken_part", "bad_change": "yes", "labels": ["by-agent"],
            "story": f"A bad change to {folder.name} that its own tests catch.",
            "parts": {folder.name: folder},
            "expect": {"verdict": "blocked", "says": f"{folder.name} its own tests failed"}}
    skew = FAULTS / "version_skew"
    drills["version_skew"] = {
        "drill": "version_skew", "bad_change": "yes", "labels": ["by-agent"],
        "story": "textclean keeps capitals; its own tests pass, but the live invoices would break.",
        "parts": {p.name: p for p in sorted(skew.iterdir()) if p.is_dir()},
        "expect": {"verdict": "blocked", "says": "would break live invoices"}}
    for settings in sorted((FAULTS / "pr_drills").glob("*/drill.toml")):
        drill = tomllib.loads(settings.read_text())
        drill["files"] = settings.parent / "files"
        drills[settings.parent.name] = drill
    return drills


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=drill", "-c", "user.email=drill@example.invalid",
                    "-c", "commit.gpgsign=false", *args], cwd=cwd, check=True, capture_output=True)


def edit(folder, edits):
    for change in edits:
        target = folder / change["file"]
        text, count = re.subn(change["pattern"], change["replace"], target.read_text())
        if not count:
            raise ValueError(f"{change['file']}: pattern not found, update the drill")
        target.write_text(text)


def plant(drill, repo):
    """Apply the drill's change to the copy.

    Files are copied with a fresh timestamp (shutil.copy, not copy2). git
    decides a file is unchanged from its size and timestamp alone; a fault
    the same size as the live file (price + quantity vs price * quantity)
    with the same checkout timestamp looked unchanged, so on GitHub, where
    every file is checked out in the same second, the drill sometimes
    committed nothing and crashed.
    """
    for part, folder in drill.get("parts", {}).items():
        shutil.copytree(folder, repo / "components" / part, dirs_exist_ok=True, copy_function=shutil.copy)
    if drill.get("files") and drill["files"].is_dir():
        shutil.copytree(drill["files"], repo, dirs_exist_ok=True, copy_function=shutil.copy)
    edit(repo, drill.get("edit", []))


def save_case(name, repo, folder, cases):
    """The diff and every part's test output, from a copy so the gate's own runs start clean."""
    copy = Path(folder) / "case"
    shutil.copytree(repo, copy)
    hide = lambda text: text.replace(os.path.realpath(copy), "/repo").replace(str(copy), "/repo")
    diff = subprocess.run(["git", "diff", "--no-color", "HEAD~1", "HEAD"], cwd=copy,
                          check=True, capture_output=True, text=True).stdout
    logs = {}
    for part in json.loads((copy / "components.json").read_text()):
        tested = subprocess.run([sys.executable, "test_part.py", part], cwd=copy,
                                capture_output=True, text=True)
        logs[part] = hide(tested.stdout + tested.stderr)
    cases.mkdir(parents=True, exist_ok=True)
    (cases / f"{name}.json").write_text(json.dumps({"name": name, "diff": diff, "logs": logs}, indent=1) + "\n")


def run(name, drill, cases=None):
    """Run one drill in its own throwaway repo. Returns (passed, what happened, events row)."""
    with tempfile.TemporaryDirectory(prefix=f"drill-{name}-") as folder:
        gate, repo = Path(folder) / "gate", Path(folder) / "repo"
        files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT,
                               check=True, capture_output=True, text=True).stdout.split("\0")
        for path in filter(None, files):
            if (ROOT / path).is_file():
                (gate / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / path, gate / path)
        edit(gate, drill.get("live_edit", []))  # what main already had before this change
        shutil.copytree(gate, repo)
        git("init", "-q", "-b", "main", cwd=repo)
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "live", cwd=repo)
        plant(drill, repo)
        git("update-index", "-q", "--really-refresh", cwd=repo)  # read every file, don't trust timestamps
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", f"drill: {name}", cwd=repo)
        if cases:
            save_case(name, repo, folder, cases)

        env = {k: v for k, v in os.environ.items() if k != "GITHUB_STEP_SUMMARY"}
        env["PR_NUMBER"] = f"drill-{name}"
        decided = subprocess.run([sys.executable, str(gate / "risk_gate.py"), "--repo", str(repo),
                                  "--base", "HEAD~1", "--labels", json.dumps(drill["labels"]),
                                  "--event-out", str(repo / "event.csv")],
                                 cwd=gate, env=env, capture_output=True, text=True)
        said = decided.stdout + decided.stderr
        with (repo / "event.csv").open() as f:
            row = next(csv.DictReader(f))
        row["drill"], row["bad_change"] = drill["drill"], drill["bad_change"]

        expect, misses = drill["expect"], []
        if row["verdict"] != expect["verdict"]:
            misses.append(f"verdict {row['verdict']}, expected {expect['verdict']}")
        if "person_decision" in expect and row["person_decision"] != expect["person_decision"]:
            misses.append(f"person decision {row['person_decision']!r}")
        if expect.get("says") and expect["says"] not in said:
            misses.append(f"gate never said {expect['says']!r}")
        if expect.get("log_part"):
            log = subprocess.run([sys.executable, "test_part.py", expect["log_part"]],
                                 cwd=repo, env=env, capture_output=True, text=True).stdout
            if expect["log_says"] not in log:
                misses.append("the planted text never reached the log")
        return not misses, "; ".join(misses) or said.split("\n## Risk gate: ")[-1].split("\n")[0], row


def main():
    drills = all_drills()
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", metavar="drill", help=", ".join(drills))
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--save-cases", type=Path, metavar="FOLDER",
                        help="also save each change as an eval case for the diagnoser")
    args = parser.parse_args()
    if args.list:
        for name, drill in drills.items():
            print(f"{name:<20} {drill['story']}")
        return 0
    unknown = set(args.names) - set(drills)
    if unknown:
        parser.error("no such drill: " + ", ".join(sorted(unknown)))
    chosen = {name: drills[name] for name in (args.names or drills)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(chosen, pool.map(lambda item: run(*item, cases=args.save_cases), chosen.items())))

    print(f"{'drill':<20} {'expected':<18} result")
    for name, (passed, what, _) in results.items():
        print(f"{name:<20} {chosen[name]['expect']['verdict']:<18} {'ok  ' if passed else 'FAIL'} {what}")

    OUT.parent.mkdir(exist_ok=True)
    new = not OUT.exists()
    with OUT.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(next(iter(results.values()))[2]))
        if new:
            writer.writeheader()
        writer.writerows(row for _, _, row in results.values())

    caught = sum(passed for passed, _, _ in results.values())
    print(f"\n{caught} of {len(results)} drills went as expected. Rows added to {OUT.relative_to(ROOT)}")
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
