"""The usual build: test everything, and ship only if every test passes.

    python3 build_before.py                  everything is healthy
    python3 build_before.py --break pricing  one bad change to pricing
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


def passes(name, workspace):
    """Run one component's tests, and say whether they passed."""
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover",
         "-s", f"components/{name}", "-t", "."],
        cwd=workspace, capture_output=True, text=True,
    )
    return result.returncode == 0


def test_everything(broken=None):
    """Test every part, with one part's bad change put in if asked."""
    # Work on a copy, so breaking something never touches the real code.
    with tempfile.TemporaryDirectory() as folder:
        workspace = Path(folder)
        shutil.copytree(ROOT / "components", workspace / "components",
                        ignore=shutil.ignore_patterns("__pycache__"))
        if broken:
            shutil.copytree(ROOT / "faults" / "broken_component" / broken,
                            workspace / "components" / broken, dirs_exist_ok=True)
        return {name: passes(name, workspace) for name in NAMES}


def which_break():
    parser = argparse.ArgumentParser()
    parser.add_argument("--break", dest="broken", choices=NAMES,
                        help="put one bad change into this part")
    return parser.parse_args().broken


def main():
    results = test_everything(which_break())

    for name, ok in results.items():
        print(f"  {name:<10} {'passed' if ok else 'FAILED'}")

    everything_passed = all(results.values())
    shipped = len(NAMES) if everything_passed else 0
    print(f"\nShipped {shipped} of {len(NAMES)}")
    return 0 if everything_passed else 1


if __name__ == "__main__":
    sys.exit(main())
