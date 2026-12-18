"""Supply-chain checks: what the pipeline would download and run, not the shop's own code.

    python3 supply_chain.py      prints any problems; exits 1 if there are some

1. Packages. Every line of a requirements*.txt file must name a package on
   approved_packages.toml, pinned to exactly the approved version. AI agents
   sometimes invent package names, and attackers register those names with
   malware inside ("slopsquatting"). A name nobody approved is never installed.
2. Actions. Every `uses:` in .github/workflows/ must point at a full commit
   SHA, not a tag. A tag can be moved to other code: that is how the
   tj-actions attack spread in March 2025. The repo setting refuses unpinned
   actions on GitHub too; this check also catches it on a laptop, before push.

The risk gate blocks a change that has either problem.
"""

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?([^'\"\s#]+)")
SHA = re.compile(r"[0-9a-f]{40}")


def normal(name):
    """Package names ignore case, and treat -, _ and . alike (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def package_problems(root=ROOT):
    approved = {normal(name): version for name, version in
                tomllib.loads((root / "approved_packages.toml").read_text())["packages"].items()}
    problems = []
    for req in sorted(root.glob("**/requirements*.txt")):
        where = req.relative_to(root)
        if where.parts[0] == "faults" or any(p.startswith(".") or p == "site-packages"
                                             for p in where.parts):
            continue  # planted drill files, .git, a local .venv and installed packages
        for line in req.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;]+)", line)
            if not match:
                problems.append(f"{where}: `{line}` is not pinned to one exact version (name==version)")
            elif normal(match[1]) not in approved:
                problems.append(f"{where}: `{match[1]}` is not on the approved package list")
            elif approved[normal(match[1])] != match[2]:
                problems.append(f"{where}: `{match[1]}` {match[2]} is not the approved version "
                                f"({approved[normal(match[1])]})")
    return problems


def unpinned_actions(root=ROOT):
    problems = []
    for workflow in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        for number, line in enumerate(workflow.read_text().splitlines(), 1):
            match = USES.match(line)
            if not match or match[1].startswith(("./", "docker://")):
                continue
            ref = match[1].rpartition("@")[2]
            if not SHA.fullmatch(ref):
                problems.append(f"{workflow.relative_to(root)} line {number}: `{match[1]}` "
                                f"is not pinned to a commit")
    return problems


def problems(root=ROOT):
    return package_problems(root) + unpinned_actions(root)


if __name__ == "__main__":
    found = problems()
    for problem in found:
        print("-", problem)
    print(f"Supply chain: {len(found)} problem(s)" if found else "Supply chain: no problems")
    sys.exit(1 if found else 0)
