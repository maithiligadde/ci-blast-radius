"""Step 5: the error budget, and the change freeze when it is spent.

    python3 error_budget.py LEDGER      how much of the budget is left

The SLO (slo.toml) says 99.5% of customer requests get the right answer over
30 days. So 0.5% may go wrong: that is the error budget. With the expected
traffic (requests_per_day x 30 days) it is a number of wrong answers.

Every real release adds one line to the ledger (canary.py --ledger): when,
which commit, and how many customers got a wrong answer from it before the
rollback. A canary that is rolled back after 5 wrong answers spends 5. A
release that only leaked memory spent nothing: no customer saw it.

When the wrong answers in the last 30 days reach the budget, the risk gate
makes every change wait for a person (the freeze). Releasing is what spent
the budget, so releasing gets more careful until bad days roll out of the
window. Drills never spend it: only release.yml writes the ledger.
"""

import json
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SLO = tomllib.loads((ROOT / "slo.toml").read_text())


def record(ledger, result, commit, now=None):
    """Add one release to the ledger."""
    line = {"at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "commit": commit,
            "decision": result["decision"], "signal": result["signal"],
            "wrong_answers": result["customer_failures"]}
    ledger = Path(ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a") as f:
        f.write(json.dumps(line) + "\n")


def status(lines, now=None, slo=SLO):
    """How much of the budget the last window_days spent, and whether changes are frozen."""
    now = now or datetime.now(timezone.utc)
    days = slo["slo"]["window_days"]
    # whole wrong answers: 0.5% of 60,000 is 300, not 300.0000000003
    allowed = round((1 - slo["slo"]["objective"]) * slo["slo"]["requests_per_day"] * days)
    recent = [x for x in lines if datetime.fromisoformat(x["at"]) > now - timedelta(days=days)]
    spent = sum(x["wrong_answers"] for x in recent)
    return {"window_days": days, "allowed_wrong_answers": allowed, "wrong_answers": spent,
            "spent": spent / allowed, "releases": len(recent),
            "rolled_back": sum(x["decision"] == "rolled_back" for x in recent),
            "frozen": spent / allowed >= slo["budget"]["freeze_at"]}


def read(ledger):
    """The ledger's lines. A line that isn't valid is skipped, never trusted."""
    lines = []
    for text in Path(ledger).read_text().splitlines():
        try:
            line = json.loads(text)
            datetime.fromisoformat(line["at"])
            if isinstance(line["wrong_answers"], int) and line["wrong_answers"] >= 0:
                lines.append(line)
        except (ValueError, KeyError, TypeError):
            continue
    return lines


def freeze_reason(ledger, now=None):
    """Why every change must wait for a person, or None. No ledger yet: no freeze, and it says so."""
    if not ledger or not Path(ledger).is_file():
        return None
    state = status(read(ledger), now)
    if not state["frozen"]:
        return None
    return (f"the error budget is spent: {state['wrong_answers']} wrong answers in {state['window_days']} days, "
            f"{state['allowed_wrong_answers']} allowed ({state['spent']:.0%})")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.split("\n\n")[1])
    state = status(read(sys.argv[1]))
    print(f"Error budget, last {state['window_days']} days: {state['wrong_answers']} of "
          f"{state['allowed_wrong_answers']} wrong answers spent ({state['spent']:.0%}), "
          f"{state['releases']} releases, {state['rolled_back']} rolled back.")
    print("FROZEN: every change waits for a person." if state["frozen"] else "Not frozen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
