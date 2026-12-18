"""Run one part's tests the way the gate does: several times, flaky counts as a failure.

    python3 test_part.py search

Used by the per-part jobs on GitHub, so the checks there and the gate agree.
Prints every run's output, so a failure (or a flaky run) can be read in the log.
"""

import sys

from build_before import NAMES, REPEATS, ROOT, run_tests


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in NAMES:
        print(f"usage: python3 test_part.py {{{','.join(NAMES)}}}")
        return 2
    name = sys.argv[1]
    status, outputs = run_tests(name, ROOT)
    for number, output in enumerate(outputs, 1):
        print(f"--- {name}: run {number} of {REPEATS} ---\n{output}")
    print(f"{name}: {status}")
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
