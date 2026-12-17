"""Ship what's safe: a break holds back only the parts it can reach.

A part ships when its own tests pass and every part it needs ships too.
Everything else keeps shipping.

    python3 build_after.py                  everything is healthy
    python3 build_after.py --break pricing  one bad change to pricing
"""

import sys

from build_before import NEEDS, test_everything, which_break


def decide(results):
    """Give every part a verdict: 'ships', or why it is held back."""
    verdicts = {}

    def verdict(name):
        if name not in verdicts:
            # Look at what this part needs first, so the reason names the cause.
            held = [need for need in NEEDS[name] if verdict(need) != "ships"]
            if held:
                verdicts[name] = "waits for " + ", ".join(held)
            elif not results[name]:
                verdicts[name] = "its own tests failed"
            else:
                verdicts[name] = "ships"
        return verdicts[name]

    for name in NEEDS:
        verdict(name)
    return verdicts


def main():
    results = test_everything(which_break())
    verdicts = decide(results)

    for name, ok in results.items():
        print(f"  {name:<10} {'passed' if ok else 'FAILED':<7} {verdicts[name]}")

    shipped = [name for name, v in verdicts.items() if v == "ships"]
    print(f"\nShipped {len(shipped)} of {len(verdicts)}")
    return 0 if len(shipped) == len(verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
