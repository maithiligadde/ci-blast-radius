"""Tests for step 5: the canary's rules, the router, the error budget and the rollback eval's grading.

No servers start here: release_drills.py runs real releases.
"""

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import canary
import error_budget
import release_drills
from components.shop.app import ROUTES

NOW = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)


def side(n=100, wrong=0, p95_ms=5.0, memory_growth_mb=0.0, cpu_percent=5.0):
    return {"n": n, "wrong": wrong, "p95_ms": p95_ms, "memory_growth_mb": memory_growth_mb, "cpu_percent": cpu_percent}


class TestProbes(unittest.TestCase):
    def test_every_probe_matches_the_shop_as_it_is(self):
        for path, expected in canary.PROBES:
            url = urlparse(path)
            ask = {k: v[0] for k, v in parse_qs(url.query).items()}
            status, body = ROUTES[url.path](ask)
            self.assertEqual((status, body), (200, expected), path)


class TestRollbackRules(unittest.TestCase):
    def test_a_healthy_canary_stays(self):
        self.assertIsNone(canary.rollback_reason(side(p95_ms=7), side(p95_ms=5)))

    def test_one_wrong_answer_rolls_back(self):
        self.assertEqual(canary.rollback_reason(side(n=10, wrong=1), side())[0], "wrong_answers")

    def test_wrong_answers_stable_also_gives_are_not_the_canarys_fault(self):
        self.assertIsNone(canary.rollback_reason(side(wrong=1), side(wrong=1)))

    def test_latency_needs_both_slower_by_and_times_slower(self):
        self.assertEqual(canary.rollback_reason(side(p95_ms=120), side(p95_ms=5))[0], "latency")
        self.assertIsNone(canary.rollback_reason(side(p95_ms=40), side(p95_ms=5)))      # only 35 ms slower
        self.assertIsNone(canary.rollback_reason(side(p95_ms=260), side(p95_ms=200)))   # 60 ms, but 1.3x

    def test_latency_is_not_judged_on_a_handful_of_requests(self):
        self.assertIsNone(canary.rollback_reason(side(n=5, p95_ms=500), side()))

    def test_memory_and_cpu(self):
        self.assertEqual(canary.rollback_reason(side(memory_growth_mb=41), side())[0], "memory")
        self.assertEqual(canary.rollback_reason(side(cpu_percent=90), side(cpu_percent=10))[0], "cpu")
        self.assertIsNone(canary.rollback_reason(side(cpu_percent=50), side(cpu_percent=10)))

    def test_p95(self):
        self.assertEqual(canary.p95(list(range(1, 101))), 95)
        self.assertEqual(canary.p95([]), 0.0)


class TestRouter(unittest.TestCase):
    def counts(self, weight, requests=200):
        router = canary.Router.__new__(canary.Router)
        router.stable, router.canary, router.weight = "stable", "canary", weight
        router.count, router.lock = canary.itertools.count(), canary.threading.Lock()
        picks = [router.pick() for _ in range(requests)]
        return picks.count("canary"), picks

    def test_weight_is_exact_and_spread_out(self):
        self.assertEqual(self.counts(0)[0], 0)
        self.assertEqual(self.counts(100)[0], 200)
        n, picks = self.counts(10)
        self.assertEqual(n, 20)
        self.assertNotIn(["canary", "canary"], [picks[i:i + 2] for i in range(len(picks) - 1)])


class TestEventRow(unittest.TestCase):
    def test_promoted_and_rolled_back(self):
        shipped = canary.event_row({"decision": "promoted", "customer_failures": 0}, "9")
        self.assertEqual((shipped["canary"], shipped["minutes_to_restore"]), ("healthy", ""))
        self.assertTrue(shipped["shipped_at"])
        back = canary.event_row({"decision": "rolled_back", "customer_failures": 3, "seconds_to_rollback": 1.2}, "9")
        self.assertEqual((back["canary"], back["shipped_at"], back["minutes_to_restore"]), ("rolled_back", "", 1))


class TestErrorBudget(unittest.TestCase):
    def line(self, days_ago, wrong):
        return {"at": (NOW - timedelta(days=days_ago)).isoformat(), "commit": "abc", "decision": "rolled_back",
                "signal": "wrong_answers", "wrong_answers": wrong}

    def test_budget_size_from_the_slo(self):
        # 0.5% of 2,000 requests a day for 30 days
        self.assertEqual(error_budget.status([], NOW)["allowed_wrong_answers"], 300)

    def test_spent_budget_freezes_and_old_days_roll_out(self):
        self.assertFalse(error_budget.status([self.line(1, 299)], NOW)["frozen"])
        self.assertTrue(error_budget.status([self.line(1, 200), self.line(5, 100)], NOW)["frozen"])
        self.assertFalse(error_budget.status([self.line(31, 400)], NOW)["frozen"])

    def test_the_gate_reads_the_ledger_and_skips_bad_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "error_budget.jsonl"
            self.assertIsNone(error_budget.freeze_reason(ledger, NOW))           # no ledger yet: no freeze
            error_budget.record(ledger, {"decision": "rolled_back", "signal": "wrong_answers",
                                         "customer_failures": 300}, "abc", now=NOW)
            with ledger.open("a") as f:
                f.write("not json\n" + json.dumps({"at": NOW.isoformat(), "wrong_answers": -1000}) + "\n")
            self.assertIn("error budget is spent", error_budget.freeze_reason(ledger, NOW))


class TestRollbackEval(unittest.TestCase):
    def result(self, decision, signal="none", seconds=None, hurt=0):
        return {"decision": decision, "signal": signal, "seconds_to_rollback": seconds, "customer_failures": hurt}

    def test_bars(self):
        chosen = {"bad": {"bad_change": "yes"}, "good": {"bad_change": "no"}}
        ok = {"bad": [(True, "", self.result("rolled_back", "cpu", 1.0, 2))] * 3,
              "good": [(True, "", self.result("promoted"))] * 3}
        self.assertEqual(release_drills.score(ok, chosen)["missed_bars"], [])
        missed_once = dict(ok, bad=ok["bad"][:2] + [(False, "", self.result("promoted"))])
        self.assertIn("catch_rate_min", release_drills.score(missed_once, chosen)["missed_bars"])
        wolf = dict(ok, good=[(False, "", self.result("rolled_back", "latency", 1.0))])
        self.assertIn("false_rollback_max", release_drills.score(wolf, chosen)["missed_bars"])
        slow = dict(ok, bad=[(True, "", self.result("rolled_back", "cpu", 9.0))])
        self.assertIn("seconds_to_rollback_max", release_drills.score(slow, chosen)["missed_bars"])

    def test_every_drill_plants_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            live = Path(folder) / "live"
            release_drills.copy_repo(live)
            for name, drill in release_drills.all_drills().items():
                with self.subTest(name):
                    copy = Path(folder) / name
                    shutil.copytree(live, copy)
                    release_drills.drills.plant(drill, copy)
                    self.assertIn(drill["expect"]["canary"], ("promoted", "rolled_back"))


if __name__ == "__main__":
    unittest.main()
