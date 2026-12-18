"""Tests for the supply-chain checks, the flaky-test re-run, and how the gate
reads the ship check's report."""

import tempfile
import unittest
from pathlib import Path

from build_before import run_tests
from risk_gate import held_from
from supply_chain import normal, package_problems, unpinned_actions, vulnerabilities

PINNED = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"


def files(contents):
    """Files as the checks see them: (paths, read)."""
    return list(contents), contents.__getitem__


def repo(contents):
    """A throwaway folder holding these files: {path: text}."""
    folder = tempfile.TemporaryDirectory()
    for path, text in contents.items():
        (Path(folder.name) / path).parent.mkdir(parents=True, exist_ok=True)
        (Path(folder.name) / path).write_text(text)
    return folder


class TestPackages(unittest.TestCase):
    def check(self, requirements, approved=None):
        approved = {"requests": "2.32.4"} if approved is None else approved
        return package_problems(*files({"requirements.txt": requirements}), approved)

    def test_approved_package_at_the_approved_version(self):
        self.assertEqual(self.check("requests==2.32.4  # http\n"), [])

    def test_made_up_package(self):
        self.assertIn("not on the approved package list", self.check("pricecalc-utils==1.0.2")[0])

    def test_wrong_version_and_no_pin(self):
        self.assertIn("not the approved version", self.check("requests==2.0.0")[0])
        self.assertIn("not pinned", self.check("requests>=2")[0])

    def test_names_compare_like_pip_does(self):
        self.assertEqual(normal("Price_Calc.Utils"), "price-calc-utils")

    def test_drill_files_and_virtualenvs_are_not_the_repos_choices(self):
        found = package_problems(*files({"faults/x/requirements.txt": "evil==1\n",
                                         ".venv/lib/requirements.txt": "evil==1\n"}), {})
        self.assertEqual(found, [])


class TestVulnerabilities(unittest.TestCase):
    def test_known_vulnerability_blocks(self):
        found = vulnerabilities(*files({"requirements.txt": "requests==2.19.0\n"}),
                                ask=lambda pinned: [["GHSA-x84v-xcm2-53pg"]])
        self.assertIn("has known vulnerabilities: GHSA-x84v-xcm2-53pg", found[0])

    def test_clean_version_passes(self):
        self.assertEqual(vulnerabilities(*files({"requirements.txt": "requests==9.9.9\n"}),
                                         ask=lambda pinned: [[]]), [])

    def test_no_packages_means_no_lookup(self):
        def ask(pinned):
            raise AssertionError("looked up nothing")
        self.assertEqual(vulnerabilities(*files({"README.md": ""}), ask=ask), [])

    def test_database_down_fails_closed(self):
        def ask(pinned):
            raise OSError("network down")
        found = vulnerabilities(*files({"requirements.txt": "requests==2.19.0\n"}), ask=ask)
        self.assertIn("can't be cleared", found[0])


class TestActions(unittest.TestCase):
    def check(self, uses):
        return unpinned_actions(*files({".github/workflows/ci.yml": f"steps:\n  - uses: {uses}\n"}))

    def test_pinned_to_a_commit(self):
        self.assertEqual(self.check(PINNED + " # v7.0.1"), [])

    def test_tag_or_branch(self):
        self.assertEqual(len(self.check("actions/checkout@v7")), 1)
        self.assertEqual(len(self.check("actions/checkout@main")), 1)

    def test_local_action(self):
        self.assertEqual(self.check("./.github/actions/setup"), [])


class TestShipCheckReport(unittest.TestCase):
    def read(self, text):
        with repo({"held.json": text}) as folder:
            return held_from(Path(folder) / "held.json")

    def test_normal_report(self):
        self.assertEqual(self.read('{"pricing": "its own tests failed"}'), {"pricing": "its own tests failed"})
        self.assertEqual(self.read("{}"), {})

    def test_missing_or_odd_report_blocks(self):
        self.assertEqual(self.read("not json"), {"ship check": "did not report"})
        self.assertEqual(self.read('["pricing"]'), {"ship check": "sent a report the gate can't read"})

    def test_report_text_is_tamed(self):
        held = self.read('{"pricing": "failed <script> ` | rm"}')
        self.assertNotIn("<", held["pricing"])
        self.assertNotIn("`", held["pricing"])


class TestFlaky(unittest.TestCase):
    def run_part(self, test):
        contents = {"components/__init__.py": "", "components/demo/__init__.py": "",
                    "components/demo/test_demo.py": test}
        with repo(contents) as folder:
            return run_tests("demo", Path(folder))[0]

    def test_steady_pass_and_fail(self):
        body = "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        self.assertTrue({})\n"
        self.assertEqual(self.run_part(body.format("True")), "passed")
        self.assertEqual(self.run_part(body.format("False")), "failed")

    def test_left_over_state_is_flaky(self):
        test = ("import unittest\nfrom pathlib import Path\nMARK = Path(__file__).with_name('mark')\n"
                "class T(unittest.TestCase):\n    def test(self):\n"
                "        self.assertFalse(MARK.exists())\n        MARK.write_text('x')\n")
        self.assertEqual(self.run_part(test), "flaky (passed 1 of 3)")


if __name__ == "__main__":
    unittest.main()
