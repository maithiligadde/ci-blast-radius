"""Gather the risk gate's decisions from GitHub into one events.csv.

Every pull request run of the risk gate uploads its row as an artifact named
event-pr<N>-run<id>-<attempt>, and every run of the fault drills uploads its
rows as event-drills-run<id>-<attempt> (change_id drill-<name>, with the
truth in bad_change). Step 5 adds two more: each release of a merge to main
(event-release-run..., change_id = the pull request's number) and each run of
the rollback eval (event-release-drills-run..., change_id release-drill-<name>).

This downloads them all, keeps the latest row for each change_id, and writes
data/events.csv (not committed: it is data, and it can always be rebuilt).
A release row doesn't replace its pull request's row: it fills in the
columns only a release knows (canary, shipped_at, minutes_to_restore), and a
rollback marks the change as bad.

    python3 collect_events.py
    python3 collect_events.py --all-runs   keep every row, not just the latest per change

Needs the GitHub CLI signed in with access to this repo. GitHub keeps
artifacts for 90 days, so collect at least that often.
"""

import argparse
import csv
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from risk_gate import COLUMNS

ROOT = Path(__file__).resolve().parent


def gh_api(path, raw=False):
    out = subprocess.run(["gh", "api", path], cwd=ROOT, check=True, capture_output=True)
    return out.stdout if raw else json.loads(out.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-runs", action="store_true")
    parser.add_argument("--out", default=str(ROOT / "data" / "events.csv"))
    args = parser.parse_args()

    repo = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
                          cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    artifacts, page = [], 1
    while True:
        batch = gh_api(f"repos/{repo}/actions/artifacts?per_page=100&page={page}")["artifacts"]
        artifacts += [a for a in batch if a["name"].startswith(("event-pr", "event-drills", "event-release")) and not a["expired"]]
        if len(batch) < 100:
            break
        page += 1

    rows = []
    for artifact in sorted(artifacts, key=lambda a: a["created_at"]):
        data = gh_api(f"repos/{repo}/actions/artifacts/{artifact['id']}/zip", raw=True)
        with zipfile.ZipFile(io.BytesIO(data)) as zipped:
            for name in (n for n in zipped.namelist() if n.endswith(".csv")):
                with zipped.open(name) as f:
                    for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
                        row["_decided_at"] = artifact["created_at"]
                        row["_release"] = artifact["name"].startswith("event-release-run")
                        rows.append(row)

    if not args.all_runs:
        latest = {}
        for row in rows:  # oldest first, so later rows replace earlier ones
            earlier = latest.get(row["change_id"])
            if row["_release"] and earlier:
                for column in ("canary", "shipped_at", "minutes_to_restore"):
                    earlier[column] = row[column]
                if row["canary"] == "rolled_back":
                    earlier["bad_change"] = "yes"
            else:
                latest[row["change_id"]] = row
        rows = list(latest.values())

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(artifacts)} gate runs found, {len(rows)} rows written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
