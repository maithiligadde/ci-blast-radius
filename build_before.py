"""The usual build: test everything, and ship only if every test passes.

    python3 build_before.py                       nothing changed
    python3 build_before.py --break pricing       one bad change to pricing
    python3 build_before.py --drill version_skew  a release that changes several parts
    python3 build_before.py --changed-since main  this branch's changes, with main as live

A release is the set of parts that change, each with its new files. Normally the
code in components/ is what customers run now: the live versions. With
--changed-since, live is that git ref's components/ and the release is every
part this branch changed.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NEEDS = {name: part["needs"]
         for name, part in json.loads((ROOT / "components.json").read_text()).items()}
NAMES = list(NEEDS)
FAULTS = ROOT / "faults"
DRILLS = sorted(p.name for p in FAULTS.iterdir() if p.is_dir() and p.name != "broken_component")
LIVE = {"components": ROOT / "components"}  # where the live versions come from


def passes(name, workspace):
    """Run one component's tests, and say whether they passed."""
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover",
         "-s", f"components/{name}", "-t", "."],
        cwd=workspace, capture_output=True, text=True,
    )
    return result.returncode == 0


def test_everything(release):
    """Test every part: the release's new files where it has them, live code elsewhere."""
    # Work on a copy, so a release never touches the real code.
    with tempfile.TemporaryDirectory() as folder:
        workspace = Path(folder)
        shutil.copytree(LIVE["components"], workspace / "components",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name, new_files in release.items():
            shutil.copytree(new_files, workspace / "components" / name, dirs_exist_ok=True)
        return {name: passes(name, workspace) for name in NAMES}


def which_release():
    """Read --break or --drill and return the release: {part: folder of its new files}."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--break", dest="broken", choices=NAMES,
                        help="a release with one bad change to this part")
    parser.add_argument("--drill", choices=DRILLS,
                        help="a release from faults/<drill>/, one folder per changed part")
    parser.add_argument("--changed-since", metavar="REF",
                        help="git ref that is live (e.g. origin/main); release = parts changed since")
    args = parser.parse_args()
    if args.changed_since:
        return release_from_git(args.changed_since)
    if args.broken:
        return {args.broken: FAULTS / "broken_component" / args.broken}
    if args.drill:
        return {p.name: p for p in sorted((FAULTS / args.drill).iterdir()) if p.is_dir()}
    return {}


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def release_from_git(ref):
    """Live = components/ at ref. Release = the parts whose files changed since ref."""
    live = Path(tempfile.mkdtemp(prefix="live-"))
    archive = subprocess.run(["git", "archive", ref, "components"], cwd=ROOT,
                             check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(live)], input=archive, check=True)
    LIVE["components"] = live / "components"
    changed = {path.split("/")[1] for path in git("diff", "--name-only", f"{ref}...HEAD",
                                                  "--", "components/").split()
               if path.count("/") >= 2}
    parts = sorted(changed & set(NAMES))
    print(f"Live: {ref}. Changed since then: {', '.join(parts) or 'no parts'}")
    return {name: ROOT / "components" / name for name in parts}


def main():
    results = test_everything(which_release())

    for name, ok in results.items():
        print(f"  {name:<10} {'passed' if ok else 'FAILED'}")

    everything_passed = all(results.values())
    shipped = len(NAMES) if everything_passed else 0
    print(f"\nShipped {shipped} of {len(NAMES)}")
    return 0 if everything_passed else 1


if __name__ == "__main__":
    sys.exit(main())
