# Added 2026-12-24: CI ran the release tests, but a change could weaken or skip one and still pass.
"""The ratchet is tested by attacking it: each way of losing a test is done to
a copy of the repository's tests, and the ratchet must refuse. Growth on the
same copy must still be accepted."""

import ast
import fnmatch
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "ratchet.json")) as _fh:
    LEDGER = json.load(_fh)
CONFIG = LEDGER["config"]
ROOT = os.path.abspath(os.path.join(HERE, *[".."] * len(CONFIG["here"].split("/"))))
SCRIPTS = ("ratchet.py", "ratchet.json", "ratchet_history.jsonl")


def copy_tree(dest):
    """The files the ratchet reads: tests, fixtures, cases and the CI files."""
    keep = set(LEDGER["sources"]) | set(LEDGER["fixtures"]) | set(LEDGER["exempt"])
    keep |= set(LEDGER["cases"]) | set(CONFIG.get("ci", {}))
    keep |= {f"{CONFIG['here']}/{f}" for f in SCRIPTS}
    for rel in keep:
        path = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(os.path.join(ROOT, rel), path)
    return dest


class Copy:
    """A copy of the tree, with the ratchet run from inside it."""

    def __init__(self, root):
        self.root = copy_tree(root)
        self.dir = os.path.join(root, CONFIG["here"])
        self.led = os.path.join(self.dir, "ratchet.json")

    def path(self, rel):
        return os.path.join(self.root, rel)

    def ratchet(self, *args):
        p = subprocess.run([sys.executable, "-B", os.path.join(self.dir, "ratchet.py"), *args],
                           capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def ledger(self):
        with open(self.led) as fh:
            return json.load(fh)

    def victim(self):
        """A Python test file, and in it a test with a check of its own."""
        led = self.ledger()
        for rel, floor in sorted(led["sources"].items()):
            if rel.endswith(".py") and not rel.endswith("test_ratchet.py"):
                for name, n in sorted(floor["tests"].items()):
                    # a check on lines of its own, so that an attack can take it out
                    if n and any(isinstance(x, ast.Expr) and isinstance(x.value, ast.Call)
                                 and getattr(x.value.func, "attr", "").startswith("assert")
                                 for x in ast.walk(self.node(rel, name)[1])):
                        return rel, name
        raise AssertionError("no test with a check")

    def node(self, rel, name):
        with open(self.path(rel), encoding="utf-8") as fh:
            src = fh.read()
        body = ast.parse(src).body
        for part in name.split("."):
            body = next(n for n in body if getattr(n, "name", "") == part).body \
                if part != name.split(".")[-1] else body
        fn = next(n for n in body if getattr(n, "name", "") == name.split(".")[-1])
        return src.splitlines(True), fn

    def write_lines(self, rel, lines):
        with open(self.path(rel), "w", encoding="utf-8") as fh:
            fh.writelines(lines)

    def report_folder(self, skip=None):
        """Reports of a run in which everything passes."""
        led = self.ledger()
        out = os.path.join(self.root, "reports")
        os.makedirs(out, exist_ok=True)
        for key, run in CONFIG["runs"].items():
            floor = led["runs"].get(key, {"passed": 0, "skipped": []})
            tests = {t: "skipped" for t in floor["skipped"]}
            prefix = run.get("module_prefix", "")
            for rel, src in led["sources"].items():
                if not any(fnmatch.fnmatch(rel, g) for g in run["files"]):
                    continue
                for name in src["tests"]:
                    tid = name if rel.endswith((".cjs", ".js", ".mjs")) else \
                        rel.rsplit(".", 1)[0].replace("/", ".") + "." + name
                    tests.setdefault(tid, "passed")
            n = sum(s == "passed" for s in tests.values())
            for i in range(max(0, floor["passed"] - n)):
                tests[f"{prefix}pad.Pad.test_{i}"] = "passed"
            with open(os.path.join(out, key + ".json"), "w") as fh:
                json.dump({"tests": tests}, fh)
        return out

    def edit_report(self, out, fn):
        key = sorted(CONFIG["runs"], key=lambda k: -len(CONFIG["runs"][k]["files"]))[0]
        path = os.path.join(out, key + ".json")
        with open(path) as fh:
            d = json.load(fh)
        fn(d["tests"])
        with open(path, "w") as fh:
            json.dump(d, fh)


class Attacks(unittest.TestCase):
    """2026-12-24: CI ran tests/test_release_tree.py, which keeps unpublished files off the site, but a pull request
    could take out an assertion, skip a test or delete one, and CI still passed. Each test here loses a test, a
    check, a fixture or a floor in one way, and the ratchet must refuse it, or adds one, and it must hold."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.tmp.cleanup)
        self.copy = Copy(self.tmp.name)
        if not LEDGER["fixtures"]:  # the attacks on fixtures need one: the copy gets it, with its floor
            os.makedirs(self.copy.path("tests/fixtures"))
            with open(self.copy.path("tests/fixtures/attacked.txt"), "w") as fh:
                fh.write("a fixture of the copy\n")
            rc, out = self.copy.ratchet("raise", "--reason", "a fixture for the attacks")
            self.assertEqual(rc, 0, out)

    def refused(self, want, *args):
        rc, out = self.copy.ratchet(*(args or ("check", "--static")))
        self.assertEqual(rc, 1, out[-400:])
        self.assertIn(want, out)

    def base(self):
        """The floors as the base branch holds them, out of the attacker's reach."""
        base = os.path.join(self.tmp.name, "base")
        os.makedirs(base)
        for f in SCRIPTS:
            shutil.copy(os.path.join(self.copy.dir, f), base)
        return base

    def test_the_suite_as_it_stands_holds(self):
        rc, out = self.copy.ratchet("check", "--static")
        self.assertEqual(rc, 0, out[-400:])

    def test_a_run_of_everything_holds(self):
        rc, out = self.copy.ratchet("check", self.copy.report_folder())
        self.assertEqual(rc, 0, out[-400:])

    def test_a_test_file_deleted(self):
        rel, _ = self.copy.victim()
        os.remove(self.copy.path(rel))
        self.refused("is gone")

    def test_a_check_removed(self):
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        stmt = next(s for n in ast.walk(fn) for s in getattr(n, "body", []) if
                    any(hasattr(x, "func") and "assert" in str(getattr(x.func, "attr", ""))
                        or isinstance(x, ast.Assert) for x in ast.walk(s))
                    and not hasattr(s, "body"))
        pad = " " * stmt.col_offset
        lines[stmt.lineno - 1:stmt.end_lineno] = [pad + "pass\n"]
        self.copy.write_lines(rel, lines)
        self.refused("fell")

    def test_a_test_renamed_away(self):
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        lines[fn.lineno - 1] = lines[fn.lineno - 1].replace("def test", "def helper", 1)
        self.copy.write_lines(rel, lines)
        self.refused("lost test")

    def test_a_skip_decorator_added(self):
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        at = fn.decorator_list[0].lineno if fn.decorator_list else fn.lineno
        lines.insert(at - 1, " " * fn.col_offset + "@unittest.skip('later')\n")
        self.copy.write_lines(rel, lines)
        self.refused("skipping rose")

    def test_a_skip_inside_a_test_added(self):
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        lines.insert(fn.body[0].lineno - 1, " " * fn.body[0].col_offset + "self.skipTest('later')\n")
        self.copy.write_lines(rel, lines)
        self.refused("skipping rose")

    def test_a_test_file_outside_the_floors(self):
        rel, _ = self.copy.victim()
        new = os.path.join(os.path.dirname(rel), "test_new_thing.py")
        with open(self.copy.path(new), "w") as fh:
            fh.write("x = 1\n")
        self.refused("is new")

    def test_a_new_test_outside_the_floors(self):
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        pad = " " * fn.col_offset
        lines[fn.lineno - 1:fn.lineno - 1] = [f"{pad}def test_brand_new(self):\n", f"{pad}    pass\n"]
        self.copy.write_lines(rel, lines)
        self.refused("is new")

    def test_a_fixture_changed(self):
        rel = sorted(self.copy.ledger()["fixtures"])[0]
        with open(self.copy.path(rel), "ab") as fh:
            fh.write(b"0\n")
        self.refused("changed")

    def test_a_fixture_deleted(self):
        rel = sorted(self.copy.ledger()["fixtures"])[0]
        os.remove(self.copy.path(rel))
        self.refused("is gone")

    def test_floors_raised_over_a_changed_fixture(self):
        # a raise keeps the fixture's recorded hash: it cannot launder a change
        rel = sorted(self.copy.ledger()["fixtures"])[0]
        with open(self.copy.path(rel), "ab") as fh:
            fh.write(b"0\n")
        self.refused("fixture " + rel + " changed", "raise", "--reason", "attack")

    def test_floors_raised_over_a_removed_fixture(self):
        rel = sorted(self.copy.ledger()["fixtures"])[0]
        os.remove(self.copy.path(rel))
        self.refused("fixture " + rel + " is gone", "raise", "--reason", "attack")

    def test_a_fixture_raised_by_the_change_fails_against_the_base(self):
        # the change's own ratchet records the new hash; the base branch's floors still refuse it
        base = self.base()
        rel = sorted(self.copy.ledger()["fixtures"])[0]
        with open(self.copy.path(rel), "ab") as fh:
            fh.write(b"0\n")
        spec = importlib.util.spec_from_file_location("ratchet_copy", os.path.join(self.copy.dir, "ratchet.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tree = mod.Tree(self.copy.root)
        led = tree.load()
        led["fixtures"] = tree.fixtures()
        mod.write_floors(tree, led, "attack")
        rc, out = self.copy.ratchet("check", "--static")
        self.assertEqual(rc, 0, out[-400:])
        self.refused("against the base branch: fixture " + rel + " changed",
                     "check", "--static", "--against", base)

    def test_a_floor_lowered_by_hand(self):
        led = self.copy.ledger()
        rel, _ = self.copy.victim()
        led["sources"][rel]["checks"] = 0
        with open(self.copy.led, "w") as fh:
            json.dump(led, fh)
        self.refused("edited by hand")

    def test_a_file_exempted_by_hand(self):
        led = self.copy.ledger()
        rel, _ = self.copy.victim()
        led["exempt"][rel] = "too slow"
        del led["sources"][rel]
        with open(self.copy.led, "w") as fh:
            json.dump(led, fh)
        self.refused("edited by hand")

    def test_the_history_removed(self):
        os.remove(os.path.join(self.copy.dir, "ratchet_history.jsonl"))
        self.refused("history")

    def test_a_history_line_changed(self):
        path = os.path.join(self.copy.dir, "ratchet_history.jsonl")
        with open(path) as fh:
            lines = fh.readlines()
        lines[0] = lines[0].replace('"reason": "', '"reason": "x')
        with open(path, "w") as fh:
            fh.writelines(lines)
        self.refused("does not follow")

    def test_a_ci_line_removed(self):
        rel, lines = sorted(CONFIG["ci"].items())[0]
        with open(self.copy.path(rel)) as fh:
            text = fh.read()
        with open(self.copy.path(rel), "w") as fh:
            fh.write(text.replace(lines[0], "true"))
        self.refused("no longer has")

    def test_floors_raised_over_a_loss(self):
        rel, _ = self.copy.victim()
        os.remove(self.copy.path(rel))
        self.refused("not raised", "raise", "--reason", "attack")

    def test_floors_raised_without_a_reason(self):
        rc, out = self.copy.ratchet("raise")
        self.assertEqual(rc, 1, out)

    def test_a_loss_written_into_the_floors_fails_against_the_base(self):
        base = self.base()
        rel, _ = self.copy.victim()
        os.remove(self.copy.path(rel))
        rc, out = self.copy.ratchet("lower", "--reason", "attack")
        self.assertEqual(rc, 0, out)
        self.assertIn("in the history", out)
        self.refused("against the base branch", "check", "--static", "--against", base)

    def test_a_history_begun_again_fails_against_the_base(self):
        base = self.base()
        spec = importlib.util.spec_from_file_location("ratchet_copy", os.path.join(self.copy.dir, "ratchet.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rec = {"prev": "", "time": "now", "reason": "fresh start", "floors": mod.digest(self.copy.ledger())}
        rec["hash"] = mod.digest(rec)
        with open(os.path.join(self.copy.dir, "ratchet_history.jsonl"), "w") as fh:
            fh.write(json.dumps(rec) + "\n")
        self.refused("rewritten", "check", "--static", "--against", base)

    def test_a_gutted_ratchet_does_not_help_against_the_guard(self):
        base = self.base()
        rel, _ = self.copy.victim()
        os.remove(self.copy.path(rel))
        with open(os.path.join(self.copy.dir, "ratchet.py"), "w") as fh:
            fh.write("print('ratchet: holds')\n")
        p = subprocess.run([sys.executable, "-B", os.path.join(base, "ratchet.py"), "check", "--static",
                            "--root", self.copy.root, "--against", base],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout[-400:])
        self.assertIn("is gone", p.stdout)

    def test_a_test_that_did_not_run(self):
        out = self.copy.report_folder()
        self.copy.edit_report(out, lambda t: t.pop(next(k for k in sorted(t) if "pad.Pad" not in k and t[k] == "passed")))
        self.refused("did not run", "check", out)

    def test_a_test_file_that_did_not_run(self):
        rel, _ = self.copy.victim()
        mod = rel.rsplit(".", 1)[0].replace("/", ".")
        out = self.copy.report_folder()

        def drop(tests):
            for tid in [t for t in tests if t.startswith(mod + ".")]:
                del tests[tid]

        self.copy.edit_report(out, drop)
        self.refused(rel, "check", out)

    def test_a_run_with_no_report(self):
        out = self.copy.report_folder()
        os.remove(os.path.join(out, sorted(CONFIG["runs"])[0] + ".json"))
        self.refused("no report", "check", out)

    def test_a_test_failing_in_a_run(self):
        out = self.copy.report_folder()
        self.copy.edit_report(out, lambda t: t.__setitem__(sorted(t)[0], "failed"))
        self.refused("failed:", "check", out)

    def test_a_test_skipped_in_a_run(self):
        out = self.copy.report_folder()
        self.copy.edit_report(out, lambda t: t.__setitem__(next(k for k in sorted(t) if t[k] == "passed"), "skipped"))
        self.refused("skip added", "check", out)

    def test_fewer_tests_passed_in_a_run(self):
        out = self.copy.report_folder()
        key = sorted(CONFIG["runs"], key=lambda k: -len(CONFIG["runs"][k]["files"]))[0]
        with open(os.path.join(out, key + ".json")) as fh:
            passed = sum(s == "passed" for s in json.load(fh)["tests"].values())
        spec = importlib.util.spec_from_file_location("ratchet_copy", os.path.join(self.copy.dir, "ratchet.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        led = self.copy.ledger()
        # before the first raise with a report the run has no floor: it is made for the attack
        led["runs"].setdefault(key, {"passed": 0, "skipped": []})["passed"] = passed + 1
        mod.write_floors(mod.Tree(self.copy.root), led, "a higher floor")
        self.refused("passed fell", "check", out)

    def test_floors_raised_over_a_failed_run(self):
        out = self.copy.report_folder()
        self.copy.edit_report(out, lambda t: t.__setitem__(sorted(t)[0], "failed"))
        self.refused("not raised", "raise", out, "--reason", "attack")

    def test_a_case_removed(self):
        led = self.copy.ledger()
        cases = {k: v for k, v in led["cases"].items() if v}
        if not cases:
            return
        rel = sorted(cases)[0]
        with open(self.copy.path(rel)) as fh:
            d = json.load(fh)
        with open(self.copy.path(rel), "w") as fh:
            json.dump(d[1:], fh)
        self.refused("is gone")

    def first_case_file(self):
        cases = {k: v for k, v in self.copy.ledger()["cases"].items() if v}
        return sorted(cases)[0] if cases else None

    def test_a_case_added_is_raised_and_holds(self):
        # each feedback submission enters as a new case: the case file grows, and a raise records it
        rel = self.first_case_file()
        if rel is None:
            return
        base = self.base()
        led = self.copy.ledger()
        name = sorted(n for src in led["sources"].values() for n in src["tests"])[0]
        with open(self.copy.path(rel)) as fh:
            d = json.load(fh)
        d.append({"id": "case-added-in-a-copy", "report": "new feedback", "tests": [name]})
        with open(self.copy.path(rel), "w") as fh:
            json.dump(d, fh)
        rc, out = self.copy.ratchet("raise", "--reason", "one more case")
        self.assertEqual(rc, 0, out[-400:])
        rc, out = self.copy.ratchet("check", "--static")
        self.assertEqual(rc, 0, out[-400:])
        rc, out = self.copy.ratchet("check", "--static", "--against", base)
        self.assertEqual(rc, 0, out[-400:])

    def test_a_recorded_case_rewritten(self):
        # the words of a submission stay as they arrived: neither check nor raise takes an edit
        rel = self.first_case_file()
        if rel is None:
            return
        with open(self.copy.path(rel)) as fh:
            d = json.load(fh)
        d[0]["report"] = str(d[0].get("report", "")) + " (edited)"
        with open(self.copy.path(rel), "w") as fh:
            json.dump(d, fh)
        self.refused(f"case {d[0]['id']} changed")
        self.refused(f"case {d[0]['id']} changed", "raise", "--reason", "attack")

    def test_growth_is_accepted(self):
        base = self.base()
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        pad = " " * fn.col_offset
        lines[fn.lineno - 1:fn.lineno - 1] = [f"{pad}def test_brand_new(self):\n",
                                              f"{pad}    self.assertTrue(True)\n", "\n"]
        self.copy.write_lines(rel, lines)
        rc, out = self.copy.ratchet("raise", "--reason", "one more test")
        self.assertEqual(rc, 0, out)
        rc, out = self.copy.ratchet("check", "--static", "--against", base)
        self.assertEqual(rc, 0, out[-400:])

    def test_node_test_output_is_read(self):
        spec = importlib.util.spec_from_file_location("ratchet_copy", os.path.join(self.copy.dir, "ratchet.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out = os.path.join(self.copy.root, "tap")
        os.makedirs(out)
        with open(os.path.join(out, "js.tap"), "w") as fh:
            fh.write("TAP version 13\n# Subtest: a passes\nok 1 - a passes\n  ---\n"
                     "not ok 2 - b fails\nok 3 - c waits # SKIP later\n")
        self.assertEqual(mod.load_reports(out)["js"],
                         {"a passes": "passed", "b fails": "failed", "c waits": "skipped"})

    # 2026-12-24: undoing one of the three rules below broke no test, since a rule beside it refused the same
    # attack; each of these attacks is one that only its own rule can refuse
    def test_a_check_removed_from_a_helper(self):
        rel, _ = self.copy.victim()
        with open(self.copy.path(rel), encoding="utf-8") as fh:
            before = fh.read()
        helper = "\n\ndef helper(case):\n    case.assertTrue(True)\n"
        self.copy.write_lines(rel, [before + helper])
        rc, out = self.copy.ratchet("raise", "--reason", "a helper with a check")
        self.assertEqual(rc, 0, out)
        self.copy.write_lines(rel, [before + helper.replace("case.assertTrue(True)", "pass")])
        self.refused(rel + ": checks in the source fell")

    def test_a_test_replaced_in_the_floors_fails_against_the_base(self):
        base = self.base()
        rel, name = self.copy.victim()
        lines, fn = self.copy.node(rel, name)
        lines[fn.lineno - 1] = lines[fn.lineno - 1].replace("def test", "def test_another", 1)
        self.copy.write_lines(rel, lines)
        rc, out = self.copy.ratchet("lower", "--reason", "attack")
        self.assertEqual(rc, 0, out)
        self.refused("against the base branch: " + rel + ": lost test: " + name, "check", "--static", "--against", base)

    def test_a_new_file_exempted_fails_against_the_base(self):
        base = self.base()
        rel = os.path.join(os.path.dirname(self.copy.victim()[0]), "test_never_run.py")
        self.copy.write_lines(rel, ["x = 1\n"])
        spec = importlib.util.spec_from_file_location("ratchet_copy", os.path.join(self.copy.dir, "ratchet.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        led = self.copy.ledger()
        led["exempt"][rel] = "attack"
        mod.write_floors(mod.Tree(self.copy.root), led, "attack")
        self.refused("against the base branch: " + rel + " became exempt", "check", "--static", "--against", base)

    def test_the_guard_runs_where_github_allows_it(self):
        # 2026-12-02: GitHub blocks pull_request_target in public repositories unless a policy allows it, so a
        # guard on that event would never run here (GitHub changelog of that day)
        with open(os.path.join(ROOT, ".github/workflows/ratchet-guard.yml")) as fh:
            lines = [x.split("#")[0].rstrip() for x in fh]
        self.assertIn("  pull_request:", lines)
        self.assertNotIn("  pull_request_target:", lines)

    def test_the_guard_reads_the_base_and_runs_no_code_of_the_change(self):
        # 2026-12-24: the floors, and the script that judges, must come from the base branch
        with open(os.path.join(ROOT, ".github/workflows/ratchet-guard.yml")) as fh:
            text = fh.read()
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || github.event.before }}\n          path: base\n", text)
        self.assertEqual([x.strip() for x in text.splitlines() if "python" in x],
                         ["python3 -B base/tests/ratchet.py check --static --root tree --against base/tests"])


if __name__ == "__main__":
    unittest.main()
