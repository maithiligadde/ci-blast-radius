"""Ship what's safe: a break holds back only the parts it can reach.

A part ships when its own tests pass and every part it needs ships too.
Held parts aren't switched off: their live (old) version keeps running.

Then the live check: test what customers will really run, the new versions
of the parts that ship next to the live versions of the parts that are held.
If that breaks a live part, the new parts it relies on are held too.

    python3 build_after.py                       nothing changed
    python3 build_after.py --break pricing       one bad change to pricing
    python3 build_after.py --drill version_skew  a release that changes several parts
"""

import sys

from build_before import NEEDS, test_everything, which_release


def relies_on(name):
    """Every part this one needs, directly or through another part."""
    found, todo = set(), list(NEEDS[name])
    while todo:
        need = todo.pop()
        if need not in found:
            found.add(need)
            todo.extend(NEEDS[need])
    return found


def decide(results, holds):
    """Give every part a verdict: 'ships', or why it is held back."""
    verdicts = {}

    def verdict(name):
        if name not in verdicts:
            # Look at what this part needs first, so the reason names the cause.
            held = [need for need in NEEDS[name] if verdict(need) != "ships"]
            if name in holds:
                verdicts[name] = holds[name]
            elif held:
                verdicts[name] = "waits for " + ", ".join(held)
            elif results[name] == "failed":
                verdicts[name] = "its own tests failed"
            elif results[name] != "passed":
                verdicts[name] = f"its own tests are {results[name]}"
            else:
                verdicts[name] = "ships"
        return verdicts[name]

    for name in NEEDS:
        verdict(name)
    return verdicts


def live_check(release):
    """Test what customers will really run, and hold back whatever breaks it.

    Start with every changed part going out. Each round, a changed part that is
    held goes back to its live version, and so does any new part that a failing
    live part relies on. Test again, until nothing more needs holding.
    """
    going_out, holds = dict(release), {}
    while True:
        results = test_everything(going_out)
        verdicts = decide(results, holds)
        hold = {name: verdicts[name] for name in going_out if verdicts[name] != "ships"}
        for name, status in results.items():
            if status != "passed" and name not in going_out:  # live code breaking next to new parts
                for culprit in sorted(relies_on(name) & going_out.keys()):
                    hold.setdefault(culprit, f"would break live {name}")
        if not hold:
            print(f"Live check: new {', '.join(going_out) or 'nothing'} with everything else live ... passed")
            return verdicts
        print("Live check: holding " + "; ".join(f"{n} ({r})" for n, r in hold.items()))
        holds.update(hold)
        going_out = {name: files for name, files in going_out.items() if name not in hold}


def main():
    release = which_release()
    verdicts = live_check(release)

    print()
    for name, verdict in verdicts.items():
        changed = "changed" if name in release else ""
        print(f"  {name:<10} {changed:<8} {verdict}")

    shipped = [name for name, v in verdicts.items() if v == "ships"]
    print(f"\nShipped {len(shipped)} of {len(verdicts)}")
    return 0 if len(shipped) == len(verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
