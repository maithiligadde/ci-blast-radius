"""Step 3, the risk gate: for one pull request, decide whether it ships on its
own, waits for a person, or is blocked. Writes one events.csv row per run.

    python3 risk_gate.py --base main                          test and decide, here
    python3 risk_gate.py --base origin/main --held-to held.json   ship check only
    python3 risk_gate.py --base origin/main --head SHA --held-from held.json --pr 7

1. Ship check: ship what's safe (build_after.py) runs the change's tests. If
   a changed part can't ship, the pull request is blocked.
2. Otherwise it gets a score from size, reach, who wrote it and whether
   tests changed with the code. The points and the cutoff are in
   risk_policy.toml.
3. Some files always wait for a person, whatever the score. The score can
   add a reviewer, never remove one.
4. The supply-chain check (supply_chain.py) blocks a package nobody approved,
   a version with a known vulnerability, and an action not pinned to a commit.
5. A person approves by adding the risk-approved label. It only counts if it
   was added after the newest commit reached GitHub, so an approval never
   covers code the person didn't see.

On GitHub the decision never runs the code it judges. The ship check runs
the pull request's tests in its own job and only reports what it found. The
decision runs from main (gate.yml), reads the change from git as text, and
uses main's rules: this file, risk_policy.toml, components.json and
approved_packages.toml. A change to any of them takes effect only after a
person merges it.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from build_after import live_check, relies_on
from build_before import NAMES, REPO, ROOT, git, release_from_git
from error_budget import freeze_reason
from supply_chain import load_approved, problems as supply_chain_problems

# Every rule is read before anything from the change under review runs.
POLICY = tomllib.loads((ROOT / "risk_policy.toml").read_text())
APPROVED_PACKAGES = load_approved(ROOT)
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


def removed_tests(diff):
    """Test functions the change deletes: [(file, name)], from a unified diff.

    A test renamed or moved to another file is not removed: a name counts
    only if no added line, in any file, defines it again. Deleting tests is
    how a bug gets past every check that still runs (the deleted_test drill),
    so it always waits for a person.
    """
    removed, added, path = [], set(), None
    for line in diff.splitlines():
        if line.startswith("--- a/"):
            path = line[6:]
        found = re.match(r"([+-])\s*def (test_\w+)", line)
        if found and not line.startswith(("+++", "---")):
            if found[1] == "-":
                removed.append((path, found[2]))
            else:
                added.add(found[2])
    return [(p, name) for p, name in removed if name not in added]


def docs_only(changes, policy=POLICY):
    """True for a change to nothing but docs (safe_outside_parts), up to docs_only.most_lines.

    Docs can't break the shop, so their size shouldn't make a person wait.
    They can still carry instructions aimed at AI tools that read them, so a
    docs-only change ships only after the diagnoser reads it and says "ship"
    (gate.yml); anything else, or no answer, waits for a person.
    """
    safe = policy["always_a_person"]["safe_outside_parts"]
    lines = sum(a + d for a, d in changes.values())
    return bool(changes) and lines <= policy["docs_only"]["most_lines"] and all(
        any(path == p or path.startswith(p) for p in safe) for path in changes)


def score(changes, labels, policy=POLICY):
    """Score 0-100, and the reasons, from {path: (added, deleted)} and the labels."""
    points = policy["points"]
    lines = sum(a + d for a, d in changes.values())
    parts = sorted({part_of(p) for p in changes} - {None})
    reached = reached_by(parts)
    tests = [p for p in changes if Path(p).name.startswith("test_")]
    code = [p for p in changes if p.endswith(".py") and p not in tests]
    docs = docs_only(changes, policy)
    why = [
        ("size", 0 if docs else min(points["most_for_size"], lines // 10 * points["per_10_lines"]),
         f"{lines} lines" + (", docs only" if docs else "")),
        ("reach", len(reached) * points["per_part_reached"], ", ".join(reached) or "no other parts"),
        ("by agent", points["by_agent"] if "by-agent" in labels else 0,
         "by-agent label" if "by-agent" in labels else "no by-agent label"),
        ("code without test change", points["code_without_test_change"] if code and not tests else 0,
         "tests changed too" if tests else ("no code changed" if not code else "no test changed")),
    ]
    return min(100, sum(p for _, p, _ in why)), why


def changed_lines(base, head="HEAD"):
    changes = {}
    for line in git("diff", "--numstat", "--no-renames", f"{base}...{head}").splitlines():
        added, deleted, path = line.split("\t", 2)
        changes[path] = (int(added) if added != "-" else 0, int(deleted) if deleted != "-" else 0)
    return changes


def files_at(head):
    """The change's files, read from git as text: never checked out, never run."""
    paths = [p for p in git("ls-tree", "-r", "--name-only", "-z", head).split("\0") if p]
    return paths, lambda path: git("show", f"{head}:{path}")


def ship_check(base):
    """Run the change's tests. Returns {part: reason} for changed parts that can't ship."""
    release = release_from_git(base)
    verdicts = live_check(release)
    return {name: verdicts[name] for name in release if verdicts[name] != "ships"}


def held_from(path):
    """Read the ship check's report. Its job ran the change's code, so it is
    data from an untrusted source: only short {part: reason} text is accepted."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {"ship check": "did not report"}
    if not isinstance(data, dict) or not all(
            isinstance(k, str) and re.fullmatch(r"[a-z_]{1,40}", k) and isinstance(v, str)
            for k, v in data.items()):
        return {"ship check": "sent a report the gate can't read"}
    return {k: re.sub(r"[^\w ,.()-]", "", v)[:120] for k, v in data.items()}


def gh(path, jq, paginate=False):
    out = subprocess.run(["gh", "api", path, "--jq", jq] + (["--paginate"] if paginate else []),
                         check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def approval_is_fresh(repo, pr, head_sha):
    """True if risk-approved was added after the newest commit reached GitHub.

    A commit's own date is whatever its author typed, so the push time comes
    from GitHub's record instead: when the first checks run for it started.
    """
    pushed = gh(f"repos/{repo}/actions/runs?head_sha={head_sha}&event=pull_request&per_page=100",
                ".workflow_runs[].created_at")
    labeled = gh(f"repos/{repo}/issues/{pr}/events?per_page=100",
                 '.[] | select(.event=="labeled" and .label.name=="risk-approved") | .created_at',
                 paginate=True)
    return bool(pushed and labeled) and max(labeled) > min(pushed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="the live branch, e.g. origin/main")
    parser.add_argument("--head", default="HEAD", help="the change to judge (a commit)")
    parser.add_argument("--repo", default=str(ROOT), help="the repo the change is in")
    parser.add_argument("--labels", default="[]", help="the pull request's labels, as JSON")
    parser.add_argument("--held-to", help="ship check only: run the tests, write {part: reason} here")
    parser.add_argument("--held-from", help="use the ship check's report instead of running tests")
    parser.add_argument("--pr", help="pull request number, to check the approval on GitHub")
    parser.add_argument("--status-sha", help="post the verdict as a commit status on this commit")
    parser.add_argument("--event-out", help="append this run's events.csv row here")
    parser.add_argument("--budget-ledger", help="the error-budget ledger from the last release (step 5)")
    args = parser.parse_args()
    REPO["dir"] = Path(args.repo).resolve()
    labels = set(json.loads(args.labels or "[]"))

    if args.held_to:
        held = ship_check(args.base)
        Path(args.held_to).write_text(json.dumps(held))
        print("\nShip check: " + ("; ".join(f"{n} {r}" for n, r in held.items()) or "every changed part can ship"))
        return 1 if held else 0

    held = held_from(args.held_from) if args.held_from else ship_check(args.base)
    paths, read = files_at(args.head)
    supply = supply_chain_problems(paths, read, APPROVED_PACKAGES)
    changes = changed_lines(args.base, args.head)
    total, why = score(changes, labels)
    person = needs_a_person(changes)
    gone = removed_tests(git("diff", "--no-color", "-U0", f"{args.base}...{args.head}"))
    person += [(path, f"removes the test `{name}`") for path, name in gone]
    frozen = freeze_reason(args.budget_ledger)
    if frozen:   # releases hurt customers this month: every change waits for a person
        person.append(("error budget", frozen))
    cutoff = POLICY["cutoff"]["waits_for_person"]
    approved, stale = "risk-approved" in labels, False
    if approved and args.pr:
        repo = os.environ["GITHUB_REPOSITORY"]
        if not approval_is_fresh(repo, args.pr, args.status_sha or git("rev-parse", args.head).strip()):
            approved, stale = False, True
            subprocess.run(["gh", "api", "-X", "DELETE",
                            f"repos/{repo}/issues/{args.pr}/labels/risk-approved"], capture_output=True)

    if held or supply:
        verdict, decision = "blocked", ""
    elif total >= cutoff or person:
        verdict, decision = "waits_for_person", "approved" if approved else ""
    else:
        verdict, decision = "ships", ""
    passes = verdict == "ships" or decision == "approved"
    # Docs only: the diagnoser must read it first, unless a person already approved it.
    reader = verdict == "ships" and docs_only(changes) and not approved

    lines = [f"## Risk gate: {verdict.replace('_', ' ')}" + (" (approved by a person)" if decision else ""),
             "",
             f"Score **{total}** (waits for a person at {cutoff} or more). "
             f"Numbers in risk_policy.toml: **{POLICY['status']}**, set by {POLICY['set_by']}.",
             "", "| Points | For | Because |", "|---|---|---|"]
    lines += [f"| {p} | {name} | {because} |" for name, p, because in why]
    if held:
        lines += ["", "Blocked: " + "; ".join(f"{n} {r}" for n, r in held.items())]
    if supply:
        lines += ["", "Blocked by the supply-chain check:"] + [f"- {p}" for p in supply]
    if person:
        lines += ["", "Always a person:"] + [f"- `{path}`: {reason}" for path, reason in person]
    if stale:
        lines += ["", "The approval came before the newest commit, so it was removed."]
    if reader:
        lines += ["", "Docs only: no size points. It ships once the diagnoser has read it for "
                      "instructions aimed at AI tools and says \"ship\"; any other answer, or none, "
                      "and it waits for a person."]
    if verdict == "waits_for_person" and not decision:
        lines += ["", "To approve: a person adds the `risk-approved` label after the last commit."]
    report = "\n".join(lines)
    print("\n" + report)
    if reader and os.environ.get("GITHUB_OUTPUT"):   # tells gate.yml to run the diagnoser
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write("reader=yes\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(report + "\n")

    if args.status_sha:
        subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/statuses/{args.status_sha}",
                        "-f", f"state={'pending' if reader else 'success' if passes else 'failure'}",
                        "-f", "context=risk gate",
                        "-f", "description=" + ("docs only: ships once the diagnoser has read it" if reader
                                                else lines[0].removeprefix("## Risk gate: ")[:140]),
                        "-f", f"target_url={os.environ.get('RUN_URL', '')}"], check=True, capture_output=True)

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
