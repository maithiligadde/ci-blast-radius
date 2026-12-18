"""Tests for the supply-chain checks and the flaky-test re-run."""

import tempfile
import unittest
from pathlib import Path

from build_before import run_tests
from supply_chain import normal, package_problems, unpinned_actions

PINNED = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"


def repo(files):
    """A throwaway folder holding these files: {path: text}."""
    folder = tempfile.TemporaryDirectory()
    for path, text in files.items():
        (Path(folder.name) / path).parent.mkdir(parents=True, exist_ok=True)
        (Path(folder.name) / path).write_text(text)
    return folder


class TestPackages(unittest.TestCase):
    def check(self, requirements, approved='requests = "2.32.4"'):
        with repo({"approved_packages.toml": f"[packages]\n{approved}\n",
                   "requirements.txt": requirements}) as folder:
            return package_problems(Path(folder))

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
        with repo({"approved_packages.toml": "[packages]\n",
                   "faults/x/requirements.txt": "evil==1\n",
                   ".venv/lib/requirements.txt": "evil==1\n"}) as folder:
            self.assertEqual(package_problems(Path(folder)), [])


class TestActions(unittest.TestCase):
    def check(self, uses):
        with repo({".github/workflows/ci.yml": f"steps:\n  - uses: {uses}\n"}) as folder:
            return unpinned_actions(Path(folder))

    def test_pinned_to_a_commit(self):
        self.assertEqual(self.check(PINNED + " # v7.0.1"), [])

    def test_tag_or_branch(self):
        self.assertEqual(len(self.check("actions/checkout@v7")), 1)
        self.assertEqual(len(self.check("actions/checkout@main")), 1)

    def test_local_action(self):
        self.assertEqual(self.check("./.github/actions/setup"), [])


class TestFlaky(unittest.TestCase):
    def run_part(self, test):
        files = {"components/__init__.py": "", "components/demo/__init__.py": "",
                 "components/demo/test_demo.py": test}
        with repo(files) as folder:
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
