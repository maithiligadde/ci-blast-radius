"""Step 3, the risk gate: for one pull request, decide whether it ships on its
own, waits for a person, or is blocked. Writes one events.csv row per run.

    python3 risk_gate.py --base main
    python3 risk_gate.py --base origin/main --labels '["by-agent"]' --event-out row.csv

1. Ship what's safe (build_after.py) runs first. If a changed part can't
   ship, the pull request is blocked.
2. Otherwise it gets a score from size, reach, who wrote it and whether
   tests changed with the code. The points and the cutoff are in
   risk_policy.toml.
3. Some files always wait for a person, whatever the score. The score can
   add a reviewer, never remove one.
4. The supply-chain check (supply_chain.py) blocks a package nobody approved
   and a workflow action that isn't pinned to a commit.
5. A person approves by adding the risk-approved label. New commits after
   that remove the label, so an approval never covers code it didn't see.
"""

import argparse
import csv
import json
import os
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from build_after import live_check, relies_on
from build_before import NAMES, ROOT, git, release_from_git
from supply_chain import problems as supply_chain_problems

POLICY = tomllib.loads((ROOT / "risk_policy.toml").read_text())
COLUMNS = ["change_id", "opened_at", "author", "agent_name", "parts_touched", "files_changed",
           "lines_added", "lines_deleted", "touches_sensitive", "blast_radius", "tests_passed",
           "risk_score", "verdict", "person_decision", "canary", "shipped_at", "drill",
           "bad_change", "minutes_to_restore"]


def part_of(path):
    """Which part a file belongs to, or None if it is outside every part."""
    bits = path.split("/")
    return bits[1] if len(bits) > 2 and bits[0] == "components" and bits[1] in NAMES else None


def reached_by(parts):
    """Parts that rely on any of these, directly or through another part, not counting themselves."""
    return sorted({name for name in NAMES if relies_on(name) & set(parts)} - set(parts))


def needs_a_person(paths, policy=POLICY):
    """Files that always wait for a person, each with the reason."""
    rules = policy["always_a_person"]
    found = []
    for path in paths:
        if any(path == p or path.startswith(p) for p in rules["paths"]):
            found.append((path, "sensitive file"))
        elif part_of(path) is None and not any(path == p or path.startswith(p)
                                               for p in rules["safe_outside_parts"]):
            found.append((path, "outside the parts the gate tests"))
    return found


def score(changes, labels, policy=POLICY):
    """Score 0-100, and the reasons, from {path: (added, deleted)} and the labels."""
    points = policy["points"]
    lines = sum(a + d for a, d in changes.values())
    parts = sorted({part_of(p) for p in changes} - {None})
    reached = reached_by(parts)
    tests = [p for p in changes if Path(p).name.startswith("test_")]
    code = [p for p in changes if p.endswith(".py") and p not in tests]
    why = [
        ("size", min(points["most_for_size"], lines // 10 * points["per_10_lines"]), f"{lines} lines"),
        ("reach", len(reached) * points["per_part_reached"], ", ".join(reached) or "no other parts"),
        ("by agent", points["by_agent"] if "by-agent" in labels else 0,
         "by-agent label" if "by-agent" in labels else "no by-agent label"),
        ("code without test change", points["code_without_test_change"] if code and not tests else 0,
         "tests changed too" if tests else ("no code changed" if not code else "no test changed")),
    ]
    return min(100, sum(p for _, p, _ in why)), why


def changed_lines(base):
    changes = {}
    for line in git("diff", "--numstat", "--no-renames", f"{base}...HEAD").splitlines():
        added, deleted, path = line.split("\t", 2)
        changes[path] = (int(added) if added != "-" else 0, int(deleted) if deleted != "-" else 0)
    return changes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="the live branch, e.g. origin/main")
    parser.add_argument("--labels", default="[]", help="the pull request's labels, as JSON")
    parser.add_argument("--action", default="", help="the GitHub event action, e.g. synchronize")
    parser.add_argument("--event-out", help="append this run's events.csv row here")
    args = parser.parse_args()
    labels = set(json.loads(args.labels or "[]"))

    release = release_from_git(args.base)
    verdicts = live_check(release)
    held = [name for name in release if verdicts[name] != "ships"]
    supply = supply_chain_problems()

    changes = changed_lines(args.base)
    total, why = score(changes, labels)
    person = needs_a_person(changes)
    cutoff = POLICY["cutoff"]["waits_for_person"]
    # New commits remove the approval (the workflow drops the label), and this
    # run must not count a label it saw before that happened.
    approved = "risk-approved" in labels and args.action != "synchronize"

    if held or supply:
        verdict, decision = "blocked", ""
    elif total >= cutoff or person:
        verdict, decision = "waits_for_person", "approved" if approved else ""
    else:
        verdict, decision = "ships", ""
    passes = verdict == "ships" or decision == "approved"

    lines = [f"## Risk gate: {verdict.replace('_', ' ')}" + (" (approved by a person)" if decision else ""),
             "",
             f"Score **{total}** (waits for a person at {cutoff} or more). "
             f"Numbers in risk_policy.toml: **{POLICY['status']}**, set by {POLICY['set_by']}.",
             "", "| Points | For | Because |", "|---|---|---|"]
    lines += [f"| {p} | {name} | {because} |" for name, p, because in why]
    if held:
        lines += ["", "Blocked: " + "; ".join(f"{n} {verdicts[n]}" for n in held)]
    if supply:
        lines += ["", "Blocked by the supply-chain check:"] + [f"- {p}" for p in supply]
    if person:
        lines += ["", "Always a person:"] + [f"- `{path}`: {reason}" for path, reason in person]
    if verdict == "waits_for_person" and not decision:
        lines += ["", "To approve: a person adds the `risk-approved` label. New commits remove it."]
    report = "\n".join(lines)
    print("\n" + report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(report + "\n")

    if args.event_out:
        parts = sorted({part_of(p) for p in changes} - {None})
        row = {
            "change_id": os.environ.get("PR_NUMBER", "local"),
            "opened_at": os.environ.get("PR_OPENED_AT") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "author": "agent" if "by-agent" in labels else "human",
            "agent_name": POLICY["agent"]["name"] if "by-agent" in labels else "none",
            "parts_touched": ";".join(parts),
            "files_changed": len(changes),
            "lines_added": sum(a for a, _ in changes.values()),
            "lines_deleted": sum(d for _, d in changes.values()),
            "touches_sensitive": "yes" if person else "no",
            "blast_radius": len(reached_by(parts)),
            "tests_passed": "no" if held or supply else "yes",
            "risk_score": total,
            "verdict": verdict,
            "person_decision": decision,
            "canary": "not_run",
            "drill": "none",
            "bad_change": "yes" if held or supply else "unknown",
        }
        out = Path(args.event_out)
        new = not out.exists()
        with out.open("a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS, restval="")
            if new:
                writer.writeheader()
            writer.writerow(row)

    return 0 if passes else 1


if __name__ == "__main__":
    sys.exit(main())
