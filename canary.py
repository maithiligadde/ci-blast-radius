"""Step 5: release a new version to a few customers first, and roll it back on its own.

    python3 canary.py --base origin/main~1 --head origin/main   release one commit after another
    python3 canary.py --stable DIR --canary DIR                 two folders (the release drills)

Two copies of the shop run side by side: stable (the version customers have
now) and canary (the new one). A small router in front sends 10% of
customers to the canary, then 50%, then everyone (slo.toml). Fake customers
place orders and search the whole time, and every answer is checked against
the right one: a bad pricing change still answers 200 OK, with a total of 53
instead of 150, so "no errors" is not enough.

While it runs, four signals are compared, canary against stable:

    wrong answers   share of answers that are wrong
    latency         p95 response time
    memory          how much the canary's memory grew since it started
    CPU             how busy each copy keeps the processor

If any rollback rule in slo.toml fires, every customer goes back to stable at
once, and the canary is stopped. That is the rollback. This is a simulation
on one machine: in production the router would be a load balancer, and the
copies whole servers, but the decision is the same.

The result says what happened, how fast, and how many customers got a wrong
answer (they spend the error budget, error_budget.py). It can also post a
"release" status on the commit and write the events.csv columns that only a
release can fill: canary, shipped_at, minutes_to_restore.
"""

import argparse
import io
import itertools
import json
import math
import os
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SLO = tomllib.loads((ROOT / "slo.toml").read_text())

# What fake customers ask, and the only right answer. tests/test_canary.py
# checks these against the shop as it is, so they can't drift unnoticed.
PROBES = [
    ("/order?item=Green+Tea&quantity=3&name=Asha",
     {"item": "Green Tea", "quantity": 3, "total": 150, "invoice": "green tea x3: 150",
      "email": "Hello Asha, your order: green tea x3: 150"}),
    ("/order?item=masala+chai&quantity=2&name=Ravi",
     {"item": "Masala Chai", "quantity": 2, "total": 80, "invoice": "masala chai x2: 80",
      "email": "Hello Ravi, your order: masala chai x2: 80"}),
    ("/search?q=++GREEN+", {"items": ["Green Tea"]}),
    ("/search?q=tea", {"items": ["Green Tea", "Lemon Tea"]}),
    ("/health", {"ok": True}),
]


# ---------- the decision: pure, so it can be tested without servers ----------

def rollback_reason(canary, stable, rules=SLO["canary"]["rollback_if"],
                    min_requests=SLO["canary"]["min_requests_for_latency"]):
    """(signal, why) if the canary must roll back, else None.

    Each side is {"n", "wrong", "p95_ms", "memory_growth_mb", "cpu_percent"}.
    """
    if canary["n"]:
        extra = canary["wrong"] / canary["n"] - (stable["wrong"] / stable["n"] if stable["n"] else 0)
        if canary["wrong"] and extra > rules["wrong_answers_above_stable"]:
            return "wrong_answers", (f"{canary['wrong']} of {canary['n']} canary answers wrong "
                                     f"(stable: {stable['wrong']} of {stable['n']})")
    if canary["cpu_percent"] - stable["cpu_percent"] > rules["cpu_percent_above_stable"]:
        return "cpu", f"canary CPU {canary['cpu_percent']:.0f}% vs stable {stable['cpu_percent']:.0f}%"
    if canary["memory_growth_mb"] > rules["memory_growth_mb"]:
        return "memory", f"canary memory grew {canary['memory_growth_mb']:.0f} MB since it started"
    if canary["n"] >= min_requests and stable["n"] >= min_requests:
        slower = canary["p95_ms"] - stable["p95_ms"]
        if slower > rules["p95_ms_slower_by"] and canary["p95_ms"] > rules["p95_times_slower"] * stable["p95_ms"]:
            return "latency", f"canary p95 {canary['p95_ms']:.0f} ms vs stable {stable['p95_ms']:.0f} ms"
    return None


def p95(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


# ---------- the two copies ----------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def usage(pid):
    """(CPU seconds used so far, memory in MB) of a process, from the operating system."""
    proc = Path(f"/proc/{pid}")
    if proc.exists():   # Linux, as on GitHub
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        cpu = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        rss = int(fields[21]) * os.sysconf("SC_PAGE_SIZE") / 2**20
        return cpu, rss
    out = subprocess.run(["ps", "-o", "rss=,time=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
    if len(out) < 2:
        return 0.0, 0.0
    seconds = 0.0
    for part in re.split(r"[:-]", out[1]):
        seconds = seconds * 60 + float(part)
    return seconds, int(out[0]) / 1024


class Copy:
    """One running copy of the shop, from a folder."""

    def __init__(self, folder, label):
        self.label, self.port = label, free_port()
        self.log = open(Path(folder) / f"{label}-server.log", "w")
        self.process = subprocess.Popen(
            [sys.executable, "app.py", "--port", str(self.port), "--label", label,
             "--log", str(Path(folder) / f"{label}-orders.jsonl")],
            cwd=folder, stdout=self.log, stderr=self.log)
        self.samples = []   # (time, cpu seconds, memory MB)

    def ready(self, seconds=8):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                return False
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=1).read()
                return True
            except OSError:
                time.sleep(0.05)
        return False

    def sample(self):
        if self.process.poll() is None:
            cpu, rss = usage(self.process.pid)
            self.samples.append((time.monotonic(), cpu, rss))

    def cpu_percent(self, over=1.0):
        recent = [s for s in self.samples if s[0] >= self.samples[-1][0] - over] if self.samples else []
        if len(recent) < 2 or recent[-1][0] == recent[0][0]:
            return 0.0
        return 100 * (recent[-1][1] - recent[0][1]) / (recent[-1][0] - recent[0][0])

    def memory_growth(self, since):
        before = [s for s in self.samples if s[0] <= since] or self.samples[:1]
        return self.samples[-1][2] - before[-1][2] if self.samples else 0.0

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.log.close()


# ---------- the router ----------

class Router:
    """Sends `weight`% of requests to the canary, spread evenly, the rest to stable."""

    def __init__(self, stable, canary):
        self.stable, self.canary, self.weight = stable, canary, 0
        self.count, self.lock = itertools.count(), threading.Lock()
        router = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                copy = router.pick()
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{copy.port}{self.path}", timeout=2) as r:
                        status, body = r.status, r.read()
                except urllib.error.HTTPError as error:
                    status, body = error.code, error.read()
                except OSError:
                    status, body = 502, b'{"error": "no answer"}'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Served-By", copy.label)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def pick(self):
        with self.lock:
            n, weight = next(self.count), self.weight
        return self.canary if (n + 1) * weight // 100 > n * weight // 100 else self.stable

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# ---------- fake customers ----------

class Customers:
    """Threads that keep asking the probes through the router and check every answer."""

    def __init__(self, port, threads=4, pause=0.02):
        self.port, self.pause, self.stop_flag = port, pause, threading.Event()
        self.answers, self.lock = [], threading.Lock()   # (time, served by, right?, ms)
        self.threads = [threading.Thread(target=self.shop, args=(i,), daemon=True) for i in range(threads)]
        for thread in self.threads:
            thread.start()

    def shop(self, offset):
        for path, expected in itertools.islice(itertools.cycle(PROBES), offset, None):
            if self.stop_flag.is_set():
                return
            started = time.monotonic()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=3) as r:
                    served, right = r.headers["X-Served-By"], r.status == 200 and json.loads(r.read()) == expected
            except urllib.error.HTTPError as error:
                served, right = error.headers.get("X-Served-By", "unknown"), False
            except (OSError, ValueError):
                served, right = "unknown", False
            with self.lock:
                self.answers.append((started, served, right, (time.monotonic() - started) * 1000))
            time.sleep(self.pause)

    def since(self, when, label):
        with self.lock:
            mine = [a for a in self.answers if a[0] >= when and a[1] == label]
        return {"n": len(mine), "wrong": sum(not a[2] for a in mine), "p95_ms": p95([a[3] for a in mine])}

    def close(self):
        self.stop_flag.set()
        for thread in self.threads:
            thread.join(timeout=5)


# ---------- one release ----------

def release(stable_dir, canary_dir, say=print):
    """Run one canary release. Returns what happened, as a dict."""
    rules = SLO["canary"]
    stable, canary = Copy(stable_dir, "stable"), Copy(canary_dir, "canary")
    router = customers = None
    sampling = threading.Event()
    try:
        if not stable.ready():
            raise RuntimeError("the stable version did not start")
        if not canary.ready():
            return {"decision": "rolled_back", "signal": "did_not_start", "seconds_to_rollback": 0.0,
                    "reason": "the new version did not start, so no customer was sent to it",
                    "customer_failures": 0, "requests": 0, "stage": 0}

        def sampler():
            while not sampling.is_set():
                stable.sample(), canary.sample()
                time.sleep(0.2)
        threading.Thread(target=sampler, daemon=True).start()

        router = Router(stable, canary)
        customers = Customers(router.port)
        time.sleep(0.6)                              # stable alone first: the baseline
        started, problem, reached = time.monotonic(), None, 0

        for weight in rules["stages"][:-1]:
            router.weight, reached = weight, weight
            say(f"  {weight}% of customers on the new version")
            stage_end = time.monotonic() + rules["seconds_per_stage"]
            while time.monotonic() < stage_end and not problem:
                time.sleep(0.1)
                sides = {label: customers.since(started, label) for label in ("canary", "stable")}
                sides["canary"].update(memory_growth_mb=canary.memory_growth(started),
                                       cpu_percent=canary.cpu_percent())
                sides["stable"].update(memory_growth_mb=stable.memory_growth(started),
                                       cpu_percent=stable.cpu_percent())
                problem = rollback_reason(sides["canary"], sides["stable"])
            if problem:
                break

        if problem:
            router.weight = 0
            restored = time.monotonic()
            say(f"  rolled back: {problem[1]}")
        else:
            router.weight = reached = rules["stages"][-1]
            say("  100%: everyone is on the new version")
        time.sleep(0.3)
        customers.close()
        hurt = customers.since(started, "canary")
        result = {
            "decision": "rolled_back" if problem else "promoted",
            "signal": problem[0] if problem else "none",
            "reason": problem[1] if problem else "healthy at every stage",
            "stage": reached,
            "seconds_to_rollback": round(restored - started, 2) if problem else None,
            "customer_failures": hurt["wrong"],
            "requests": len(customers.answers),
            "canary": sides["canary"], "stable": sides["stable"],
        }
        return result
    finally:
        sampling.set()
        if customers:
            customers.close()
        if router:
            router.close()
        stable.stop()
        canary.stop()


# ---------- a release between two commits ----------

def export(ref, folder):
    """The files of a commit, as they are in git, into a folder."""
    tar = subprocess.run(["git", "archive", "--format=tar", ref], cwd=ROOT, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        archive.extractall(folder, filter="data")


def event_row(result, change_id):
    """The events.csv columns only a release fills; the rest stay empty (docs/events_format.md)."""
    from risk_gate import COLUMNS
    row = dict.fromkeys(COLUMNS, "")
    row.update(change_id=change_id, drill="none", canary="healthy" if result["decision"] == "promoted" else "rolled_back")
    if result["decision"] == "promoted":
        row["shipped_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    elif result["customer_failures"]:
        row["minutes_to_restore"] = max(1, math.ceil(result["seconds_to_rollback"] / 60))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", help="the commit customers have now")
    parser.add_argument("--head", help="the commit being released")
    parser.add_argument("--stable", type=Path, help="a folder with the version customers have now")
    parser.add_argument("--canary", type=Path, help="a folder with the new version")
    parser.add_argument("--json", type=Path, help="write the result here")
    parser.add_argument("--event-out", type=Path, help="append this release's events.csv row")
    parser.add_argument("--ledger", type=Path, help="append this release to the error-budget ledger")
    parser.add_argument("--status-sha", help="post a 'release' status on this commit")
    args = parser.parse_args()
    if not (args.base and args.head) and not (args.stable and args.canary):
        parser.error("give --base and --head, or --stable and --canary")

    with tempfile.TemporaryDirectory(prefix="release-") as folder:
        stable_dir, canary_dir = args.stable, args.canary
        if args.base:
            stable_dir, canary_dir = Path(folder) / "stable", Path(folder) / "canary"
            export(args.base, stable_dir)
            export(args.head, canary_dir)
        print(f"Releasing {args.head or canary_dir} (customers now on {args.base or stable_dir})")
        result = release(stable_dir, canary_dir)

    print(json.dumps({k: v for k, v in result.items() if k not in ("canary", "stable")}, indent=2))
    commit = ""
    if args.head:
        commit = subprocess.run(["git", "rev-parse", args.head], cwd=ROOT, check=True,
                                capture_output=True, text=True).stdout.strip()
    if args.json:
        args.json.write_text(json.dumps(result, indent=2) + "\n")
    if args.event_out:
        import csv
        subject = subprocess.run(["git", "log", "-1", "--format=%s", args.head], cwd=ROOT,
                                 capture_output=True, text=True).stdout if args.head else ""
        pr = re.search(r"\(#(\d+)\)\s*$", subject)
        row = event_row(result, pr[1] if pr else f"release-{commit[:7] or 'local'}")
        new = not args.event_out.exists()
        with args.event_out.open("a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(row))
            if new:
                writer.writeheader()
            writer.writerow(row)
    if args.ledger:
        import error_budget
        error_budget.record(args.ledger, result, commit)
    if args.status_sha:
        said = ("promoted to everyone" if result["decision"] == "promoted"
                else f"rolled back: {result['reason']}")
        subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/statuses/{args.status_sha}",
                        "-f", f"state={'success' if result['decision'] == 'promoted' else 'failure'}",
                        "-f", "context=release", "-f", f"description={said[:140]}",
                        "-f", f"target_url={os.environ.get('RUN_URL', '')}"], check=True, capture_output=True)
    return 0 if result["decision"] == "promoted" else 1


if __name__ == "__main__":
    sys.exit(main())
