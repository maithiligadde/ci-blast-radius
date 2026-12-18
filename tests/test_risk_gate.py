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


class TestRemovedTests(unittest.TestCase):
    def diff(self, *lines):
        return "\n".join(["--- a/components/search/test_search.py", "+++ b/components/search/test_search.py", *lines])

    def test_a_deleted_test_is_found(self):
        from risk_gate import removed_tests
        found = removed_tests(self.diff("-    def test_ignores_capitals(self):", "-        self.assertTrue(x)"))
        self.assertEqual(found, [("components/search/test_search.py", "test_ignores_capitals")])

    def test_a_renamed_or_moved_test_is_not(self):
        from risk_gate import removed_tests
        moved = self.diff("-    def test_old_name(self):", "--- a/components/search/test_more.py",
                          "+    def test_old_name(self):")
        renamed = self.diff("-    def test_a(self):", "+    def test_a(self):")
        self.assertEqual(removed_tests(moved), [])
        self.assertEqual(removed_tests(renamed), [])

    def test_adding_tests_is_fine(self):
        from risk_gate import removed_tests
        self.assertEqual(removed_tests(self.diff("+    def test_new(self):")), [])
