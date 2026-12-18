"""Supply-chain checks: what the pipeline would download and run, not the shop's own code.

    python3 supply_chain.py              check this folder (the daily scan runs this on main)
    python3 supply_chain.py --offline    skip the vulnerability database

1. Packages. Every line of a requirements*.txt file must name a package on
   approved_packages.toml, pinned to exactly the approved version. Nothing
   tries to spot "fake" names: attackers can pick any name, so a list of bad
   names is always behind. A name and version nobody approved is never
   installed, whether it's made up, a typo of a real one, or a hijacked one.
2. Known vulnerabilities. Every pinned package version is looked up in OSV
   (osv.dev), the open vulnerability database that GitHub, PyPI and others
   feed. A version with a known vulnerability is blocked, even if approved:
   vulnerabilities are found after approval, so main is also scanned daily.
   If OSV can't be reached, the check fails rather than passing unchecked.
3. Actions. Every `uses:` in .github/workflows/ must point at a full commit
   SHA, not a tag. A tag can be moved to other code: that is how the
   tj-actions attack spread in March 2025.

The checks read files as text and never run them. The risk gate reads the
change's files straight from git, and the approved list from main.
"""

import argparse
import fnmatch
import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?([^'\"\s#]+)")
SHA = re.compile(r"[0-9a-f]{40}")
PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;]+)")
OSV = "https://api.osv.dev/v1/querybatch"


def normal(name):
    """Package names ignore case, and treat -, _ and . alike (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def load_approved(root=ROOT):
    text = (root / "approved_packages.toml").read_text()
    return {normal(name): version for name, version in tomllib.loads(text)["packages"].items()}


def working_tree(root=ROOT):
    """The files these checks look at, in a folder: (paths, read)."""
    paths = [p.relative_to(root).as_posix() for pattern in ("**/requirements*.txt", ".github/workflows/*")
             for p in root.glob(pattern) if p.is_file()]
    return paths, lambda path: (root / path).read_text()


def requirement_files(paths):
    for path in sorted(paths):
        parts = path.split("/")
        if not fnmatch.fnmatch(parts[-1], "requirements*.txt"):
            continue
        if parts[0] == "faults" or any(p.startswith(".") or p == "site-packages" for p in parts):
            continue  # planted drill files, a local .venv and installed packages
        yield path


def requirements(paths, read):
    """Every requirement line: (file, line, name or None, version or None)."""
    for path in requirement_files(paths):
        for line in read(path).splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                match = PIN.fullmatch(line)
                yield (path, line, match[1], match[2]) if match else (path, line, None, None)


def package_problems(paths, read, approved):
    problems = []
    for where, line, name, version in requirements(paths, read):
        if not name:
            problems.append(f"{where}: `{line}` is not pinned to one exact version (name==version)")
        elif normal(name) not in approved:
            problems.append(f"{where}: `{name}` is not on the approved package list")
        elif approved[normal(name)] != version:
            problems.append(f"{where}: `{name}` {version} is not the approved version "
                            f"({approved[normal(name)]})")
    return problems


def ask_osv(pinned):
    """Known vulnerability ids for each (name, version), from osv.dev."""
    body = json.dumps({"queries": [{"package": {"name": name, "ecosystem": "PyPI"}, "version": version}
                                   for name, version in pinned]}).encode()
    request = urllib.request.Request(OSV, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as reply:
        results = json.load(reply)["results"]
    return [[v["id"] for v in result.get("vulns", [])] for result in results]


def vulnerabilities(paths, read, ask=ask_osv):
    pinned = sorted({(name, version) for _, _, name, version in requirements(paths, read) if name})
    if not pinned:
        return []
    try:
        found = ask(pinned)
    except (OSError, ValueError, KeyError) as error:
        return [f"couldn't reach the vulnerability database ({error}), so "
                + ", ".join(f"`{n}` {v}" for n, v in pinned) + " can't be cleared"]
    return [f"`{name}` {version} has known vulnerabilities: {', '.join(ids[:5])}"
            + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")
            for (name, version), ids in zip(pinned, found) if ids]


def unpinned_actions(paths, read):
    problems = []
    for path in sorted(paths):
        if not (path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))):
            continue
        for number, line in enumerate(read(path).splitlines(), 1):
            match = USES.match(line)
            if not match or match[1].startswith(("./", "docker://")):
                continue
            if not SHA.fullmatch(match[1].rpartition("@")[2]):
                problems.append(f"{path} line {number}: `{match[1]}` is not pinned to a commit")
    return problems


def problems(paths, read, approved, offline=False):
    found = package_problems(paths, read, approved) + unpinned_actions(paths, read)
    return found if offline else found + vulnerabilities(paths, read)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="skip the vulnerability database")
    args = parser.parse_args()
    paths, read = working_tree()
    found = problems(paths, read, load_approved(), args.offline)
    for problem in found:
        print("-", problem)
    print(f"Supply chain: {len(found)} problem(s)" if found else "Supply chain: no problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
