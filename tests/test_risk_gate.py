"""Tests for the risk gate itself. The gate guards the shop, so it needs tests too."""

import unittest

from risk_gate import needs_a_person, part_of, reached_by, score


class TestWhereFilesBelong(unittest.TestCase):
    def test_files_in_a_part(self):
        self.assertEqual(part_of("components/pricing/pricing.py"), "pricing")
        self.assertEqual(part_of("components/shop/app.py"), "shop")

    def test_files_outside_every_part(self):
        self.assertIsNone(part_of("app.py"))
        self.assertIsNone(part_of("components/__init__.py"))
        self.assertIsNone(part_of("components.json"))

    def test_reach_counts_parts_that_rely_on_it(self):
        self.assertEqual(reached_by(["pricing"]), ["email", "invoices", "shop"])
        self.assertEqual(reached_by(["shop"]), [])


class TestAlwaysAPerson(unittest.TestCase):
    def test_money_map_pipeline_and_gate(self):
        paths = ["components/pricing/pricing.py", "components.json",
                 ".github/workflows/checks.yml", "risk_policy.toml", "risk_gate.py"]
        self.assertEqual([p for p, _ in needs_a_person(paths)], paths)

    def test_code_outside_the_parts(self):
        self.assertEqual(needs_a_person(["app.py"]), [("app.py", "outside the parts the gate tests")])

    def test_docs_and_ordinary_parts_are_fine(self):
        self.assertEqual(needs_a_person(["docs/events_format.md", "README.md",
                                         "components/email/email_text.py"]), [])


class TestScore(unittest.TestCase):
    def test_small_agent_typo_fix_in_email_stays_under_the_cutoff(self):
        changes = {"components/email/email_text.py": (1, 1),
                   "components/email/test_email_text.py": (1, 1)}
        total, _ = score(changes, {"by-agent"})
        self.assertEqual(total, 8 + 15)  # reach: shop relies on email; by agent

    def test_wide_untested_agent_change_goes_over(self):
        changes = {"components/textclean/textclean.py": (40, 20)}
        total, why = score(changes, {"by-agent"})
        # size 12 + reach 4 parts x 8 + agent 15 + no test change 15
        self.assertEqual(total, 74)
        self.assertEqual(dict((n, p) for n, p, _ in why)["reach"], 32)

    def test_score_never_goes_over_100(self):
        changes = {"components/textclean/textclean.py": (900, 900)}
        self.assertLessEqual(score(changes, {"by-agent"})[0], 100)


if __name__ == "__main__":
    unittest.main()
