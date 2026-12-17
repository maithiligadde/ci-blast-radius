"""Read the shop's order log and say how customers did.

    python3 order_report.py                      reads logs/orders.jsonl
    python3 order_report.py path/to/orders.jsonl

It prints two success numbers on purpose. Counting only server errors is the
usual uptime figure; counting every order that didn't go through is what the
customer felt. When they disagree, a "customer error" may be our bug.
"""

import json
import sys
from collections import Counter
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent / "logs" / "orders.jsonl"


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    if not path.exists():
        print(f"No orders logged yet at {path}")
        return 1
    orders = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not orders:
        print("The log is empty.")
        return 1

    total = len(orders)
    outcomes = Counter(o["outcome"] for o in orders)
    server_ok = total - outcomes["server_error"]
    times = sorted(o["ms"] for o in orders)
    slowest_95 = times[min(total - 1, int(0.95 * total))]

    print(f"Orders: {total}  ({', '.join(f'{k} {v}' for k, v in outcomes.most_common())})")
    print(f"  No server error:        {server_ok / total:6.1%}   the usual uptime number")
    print(f"  Customer got an order:  {outcomes['ok'] / total:6.1%}   what customers felt")
    print(f"  95% of orders answered within {slowest_95} ms")

    misses = Counter(o["asked_for"] for o in orders if o["outcome"] == "not_on_menu")
    if misses:
        print("\nAsked for but not found (a menu or matching problem?):")
        for asked, count in misses.most_common():
            print(f"  {asked!r:<14} {count}x")

    repeats = Counter((o["time"][:19], o["asked_for"], o["quantity"]) for o in orders)
    doubles = [key for key, count in repeats.items() if count > 1]
    if doubles:
        print(f"\nSame order twice in the same second: {len(doubles)} (double-click? a real shop could charge twice)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
