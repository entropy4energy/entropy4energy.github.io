#!/usr/bin/env python3
# Added 2026-12-24: CI ran the release tests, but a change could weaken or skip one and still pass.
"""The test ratchet: the test suite only grows. ratchet.json, beside this file,
holds the floors, and a change may raise them but never lower them:

- every test file is listed in the floors and belongs to a run, or is listed
  in "exempt" with its reason; a listed file never goes;
- per file, the checks and test functions in the source never fall, and marks
  of skipping never rise; every test keeps its name and its number of checks;
- in a run, every test in the source passes, no test fails, no new test is
  skipped, and the number passed never falls;
- every fixture stays byte for byte, every case stays, and each case's tests
  exist; a raise refuses a changed or missing fixture, so it cannot launder one;
  a case file only grows: each recorded case keeps its digest, and new cases
  enter with a raise;
- the CI files keep the lines that run all of this;
- ratchet_history.jsonl is a hash chain ending at ratchet.json, so a floor
  edited by hand fails, and --against compares with the floors of the base
  branch, which a change cannot reach.

  python3 ratchet.py check --static              files and chain, no run needed
  python3 ratchet.py check REPORTS [--require A,B]  after a run wrote REPORTS/
  python3 ratchet.py check --static --against BASE_TESTS_DIR [--root TREE]
  python3 ratchet.py raise [REPORTS] --reason "..."  new tests enter the floors
  python3 ratchet.py lower --reason "..."        a loss the maintainer agreed to

"raise" refuses any loss. "lower" writes the loss into the history, and the
comparison with the base branch still fails, so such a change lands only when
the maintainer merges it over the failing check.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import glob
import hashlib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK_NAMES = {"check", "ok", "expect", "fail"}
SKIP_NAMES = {"skip", "skipIf", "skipUnless", "skipTest", "expectedFailure",
              "SkipTest", "xfail"}
JS_TEST = re.compile(r"^\s*(?:test|it)\(\s*(['\"`])(.+?)\1", re.M)
JS_CHECK = re.compile(r"\bassert(?:\.\w+)?\(")
JS_SKIP = re.compile(r"\b(?:test|it)\.(?:skip|todo)\b|\bskip:\s*(?!false)|\btodo:\s*(?!false)")
TAP = re.compile(r"^\s*(not ok|ok) \d+ - (.+?)(\s+# (?:SKIP|TODO).*)?$", re.I)


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def is_check(node):
    if isinstance(node, ast.Assert):
        return True
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
    return name.startswith("assert") or name in CHECK_NAMES


def count_checks(node):
    return sum(is_check(n) for n in ast.walk(node))


def count_skips(tree):
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            n += node.attr in SKIP_NAMES
        elif isinstance(node, ast.Name):
            n += node.id in SKIP_NAMES
    return n


def python_counts(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    tests = {}

    def walk(body, prefix):
        for node in body:
            if isinstance(node, ast.ClassDef):
                walk(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test") and prefix:
                    tests[prefix + node.name] = count_checks(node)

    walk(tree.body, "")
    return {"checks": count_checks(tree), "functions": len(tests),
            "skips": count_skips(tree), "tests": tests}


def js_counts(path):
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    tests = {m.group(2): 0 for m in JS_TEST.finditer(src)}
    return {"checks": len(JS_CHECK.findall(src)), "functions": len(tests),
            "skips": len(JS_SKIP.findall(src)), "tests": tests}


def source_counts(path):
    return js_counts(path) if path.endswith((".js", ".cjs", ".mjs")) else python_counts(path)


class Tree:
    """The repository under test: ratchet.json and the files it names."""

    def __init__(self, root=None):
        with open(os.path.join(HERE, "ratchet.json")) as fh:
            own = json.load(fh)
        self.config = own["config"]
        here = self.config["here"]
        self.root = os.path.abspath(root) if root else \
            os.path.abspath(os.path.join(HERE, *[".."] * len(here.split("/"))))
        self.dir = os.path.join(self.root, here)
        self.ledger = os.path.join(self.dir, "ratchet.json")
        self.history = os.path.join(self.dir, "ratchet_history.jsonl")

    def path(self, rel):
        return os.path.join(self.root, rel)

    def rel(self, path):
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def load(self):
        with open(self.ledger) as fh:
            return json.load(fh)

    def test_files(self):
        out = set()
        for pattern in self.config["test_globs"]:
            out.update(self.rel(p) for p in glob.glob(self.path(pattern), recursive=True))
        return sorted(out)

    def fixtures(self):
        """Files in the fixture roots that are not tests or the ratchet."""
        tests = set(self.test_files())
        out = {}
        for root in self.config["fixture_roots"]:
            for d, dirs, files in os.walk(self.path(root)):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for f in files:
                    rel = self.rel(os.path.join(d, f))
                    if rel in tests or f == ".DS_Store" or f.endswith(".pyc") \
                            or any(fnmatch.fnmatch(rel, g)
                                   for g in self.config.get("not_fixtures", [])):
                        continue
                    out[rel] = sha(self.path(rel))
        return out

    def case_digests(self):
        """{case file: {id: digest of the case}}: a recorded case never changes."""
        out = {}
        for rel in self.config.get("cases", []):
            p = self.path(rel)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as fh:
                    out[rel] = {c["id"]: digest(c) for c in json.load(fh)}
        return out

    def cases(self):
        """{case file: {id: [tests]}}."""
        out = {}
        for rel in self.config.get("cases", []):
            p = self.path(rel)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as fh:
                    out[rel] = {c["id"]: c.get("tests", []) for c in json.load(fh)}
        return out


class Report:
    def __init__(self):
        self.fails = []

    def fail(self, msg):
        self.fails.append(msg)
        print("RATCHET FAIL " + msg)


def run_of(cfg, rel):
    return [k for k, v in cfg["runs"].items()
            if any(fnmatch.fnmatch(rel, g) for g in v["files"])]


def check_chain(tree, led, rep):
    if not os.path.exists(tree.history):
        rep.fail("ratchet_history.jsonl is missing: the history is gone")
        return []
    prev, last, hashes = "", None, []
    with open(tree.history) as fh:
        for i, line in enumerate(fh, 1):
            rec = json.loads(line)
            body = {k: v for k, v in rec.items() if k != "hash"}
            if rec.get("prev") != prev or digest(body) != rec.get("hash"):
                rep.fail(f"history line {i} does not follow from the one before")
                return hashes
            prev = rec["hash"]
            hashes.append(prev)
            last = rec
    if last is None or last["floors"] != digest(led):
        rep.fail("ratchet.json is not the state the history ends at: "
                 "a floor was edited by hand")
    return hashes


def check_static(tree, led, rep):
    cfg = led["config"]
    exempt = led["exempt"]
    now = tree.test_files()
    for t in now:
        if t not in led["sources"] and t not in exempt:
            rep.fail(f"{t} is new: run it in CI and raise the floors "
                     "(ratchet.py raise --reason ...)")
        if t not in exempt and not run_of(cfg, t):
            rep.fail(f"{t} belongs to no run: no CI step runs it")
    for t in exempt:
        if not os.path.exists(tree.path(t)):
            rep.fail(f"{t} is gone")
    for t, floor in led["sources"].items():
        if not os.path.exists(tree.path(t)):
            rep.fail(f"{t} is gone")
            continue
        got = source_counts(tree.path(t))
        for k in ("checks", "functions"):
            if got[k] < floor[k]:
                rep.fail(f"{t}: {k} in the source fell {floor[k]} -> {got[k]}")
        if got["skips"] > floor["skips"]:
            rep.fail(f"{t}: marks of skipping rose {floor['skips']} -> {got['skips']}")
        for name, n in floor["tests"].items():
            if name not in got["tests"]:
                rep.fail(f"{t}: lost test: {name}")
            elif got["tests"][name] < n:
                rep.fail(f"{t}: {name}: checks fell {n} -> {got['tests'][name]}")
        for name in sorted(set(got["tests"]) - set(floor["tests"])):
            rep.fail(f"{t}: {name} is new: raise the floors "
                     "(ratchet.py raise --reason ...)")
    fx = tree.fixtures()
    grows = set(cfg.get("cases", []))
    for rel, h in led["fixtures"].items():
        if rel not in fx:
            rep.fail(f"fixture {rel} is gone")
        elif fx[rel] != h and rel not in grows:
            rep.fail(f"fixture {rel} changed")
    check_case_digests(tree, led, rep)
    for rel in sorted(set(fx) - set(led["fixtures"])):
        rep.fail(f"fixture {rel} is new: raise the floors")
    cases = tree.cases()
    names = set()
    for floor in led["sources"].values():
        names.update(floor["tests"])
    for rel, ids in led["cases"].items():
        have = cases.get(rel, {})
        for i in ids:
            if i not in have:
                rep.fail(f"{rel}: case {i} is gone")
    for rel, have in cases.items():
        for i, tests in have.items():
            if i not in led["cases"].get(rel, []):
                rep.fail(f"{rel}: case {i} is new: raise the floors")
            for t in tests:
                if t.split("::")[-1] not in names:
                    rep.fail(f"{rel}: case {i} names {t}, which is not a test")
    for rel, lines in cfg.get("ci", {}).items():
        text = open(tree.path(rel)).read() if os.path.exists(tree.path(rel)) else ""
        for line in lines:
            if line not in text:
                rep.fail(f"{rel} no longer has: {line}")
    return check_chain(tree, led, rep)


def check_case_digests(tree, led, rep):
    """A case file may gain cases, but a recorded case keeps its text."""
    now = tree.case_digests()
    for rel, ids in led.get("case_digests", {}).items():
        for i, h in ids.items():
            got = now.get(rel, {}).get(i)
            if got is not None and got != h:
                rep.fail(f"{rel}: case {i} changed")


def load_reports(outdir):
    """{run: {test id: passed|skipped|failed}}. A .tap file is node --test."""
    out = {}
    for p in sorted(glob.glob(os.path.join(outdir, "*.json"))):
        with open(p) as fh:
            out[os.path.basename(p)[:-5]] = json.load(fh)["tests"]
    for p in sorted(glob.glob(os.path.join(outdir, "*.tap"))):
        got = {}
        with open(p, errors="replace") as fh:
            for line in fh:
                m = TAP.match(line.rstrip())
                if m:
                    name = m.group(2).replace("\\#", "#").replace("\\\\", "\\")
                    got[name] = "skipped" if m.group(3) else \
                        "passed" if m.group(1).lower() == "ok" else "failed"
        out[os.path.basename(p)[:-4]] = got
    return out


def module_of(rel):
    return rel.rsplit(".", 1)[0].replace("/", ".")


def outcomes(cfg, key, floor_src, got):
    """Each test in the source with its outcome in a run. A test written in a
    base class runs under its subclasses, so a method name finds it in the module."""
    prefix = cfg["runs"][key].get("module_prefix", "")
    by_exact, by_module = {}, {}
    for tid, state in got.items():
        parts = tid.split(".")
        method = parts[-1]
        mod = ".".join(parts[:-2]) if len(parts) > 2 else parts[0]
        if prefix and not mod.startswith(prefix):
            tid, mod = prefix + tid, prefix + mod
        by_exact[tid] = state
        by_module.setdefault((mod, method), []).append(state)

    def best(states):
        return "failed" if "failed" in states else \
            "passed" if "passed" in states else "skipped"

    out = {}
    for rel, floor in floor_src.items():
        if not any(fnmatch.fnmatch(rel, g) for g in cfg["runs"][key]["files"]):
            continue
        mod = module_of(rel)
        for name in floor["tests"]:
            if rel.endswith((".cjs", ".js", ".mjs")):
                out[f"{rel}::{name}"] = got.get(name)
                continue
            method = name.split(".")[-1]
            exact = by_exact.get(mod + "." + name)
            near = by_module.get((mod, method))
            out[f"{rel}::{name}"] = exact or (best(near) if near else None)
    return out


def check_runtime(tree, led, rep, outdir, require):
    cfg = led["config"]
    reports = load_reports(outdir)
    wanted = require or list(cfg["runs"])
    for key in wanted:
        if key not in reports:
            rep.fail(f"run {key} did not run: no report")
    for key, got in reports.items():
        if key not in cfg["runs"]:
            rep.fail(f"run {key} is not in the floors")
            continue
        floor = led["runs"].get(key, {"passed": 0, "skipped": []})
        for tid, state in sorted(got.items()):
            if state == "failed":
                rep.fail(f"{key}: failed: {tid}")
            elif state == "skipped" and tid not in floor["skipped"]:
                rep.fail(f"{key}: skip added: {tid}")
        n = sum(s == "passed" for s in got.values())
        if n < floor["passed"]:
            rep.fail(f"{key}: tests passed fell {floor['passed']} -> {n}")
        for name, state in sorted(outcomes(cfg, key, led["sources"], got).items()):
            if state is None:
                rep.fail(f"{key}: did not run: {name}")
    return reports


def do_check(args, tree):
    led = tree.load()
    rep = Report()
    hashes = check_static(tree, led, rep)
    if args.reports:
        require = args.require.split(",") if args.require else None
        check_runtime(tree, led, rep, args.reports, require)
    if args.against:
        check_against(led, hashes, args.against, rep)
    names = sum(len(s["tests"]) for s in led["sources"].values())
    print(f"ratchet: {len(rep.fails)} failed" if rep.fails else
          f"ratchet: holds ({len(led['sources'])} test files, {names} named "
          f"tests, {len(led['fixtures'])} fixture files, "
          f"{sum(len(v) for v in led['cases'].values())} cases)")
    return 1 if rep.fails else 0


def check_against(led, hashes, base, rep):
    """The floors of the base branch stand, whatever this tree's ledger says."""
    with open(os.path.join(base, "ratchet.json")) as fh:
        old = json.load(fh)
    say = "against the base branch"
    for t, floor in old["sources"].items():
        new = led["sources"].get(t)
        if new is None:
            rep.fail(f"{say}: {t} is gone")
            continue
        for k in ("checks", "functions"):
            if new[k] < floor[k]:
                rep.fail(f"{say}: {t} {k} fell {floor[k]} -> {new[k]}")
        if new["skips"] > floor["skips"]:
            rep.fail(f"{say}: {t} marks of skipping rose")
        for name, n in floor["tests"].items():
            if new["tests"].get(name, -1) < n:
                rep.fail(f"{say}: {t}: lost test: {name}")
    for rel, h in old["fixtures"].items():
        if rel not in led["fixtures"]:
            rep.fail(f"{say}: fixture {rel} is gone")
        elif led["fixtures"][rel] != h and rel not in old["config"].get("cases", []):
            rep.fail(f"{say}: fixture {rel} changed")
    for rel, ids in old.get("case_digests", {}).items():
        for i, h in ids.items():
            if led.get("case_digests", {}).get(rel, {}).get(i, h) != h:
                rep.fail(f"{say}: {rel}: case {i} changed")
    for rel, ids in old["cases"].items():
        for i in sorted(set(ids) - set(led["cases"].get(rel, []))):
            rep.fail(f"{say}: {rel}: case {i} is gone")
    for t in sorted(set(led["exempt"]) - set(old["exempt"])):
        rep.fail(f"{say}: {t} became exempt")
    for key, floor in old["runs"].items():
        new = led["runs"].get(key, {"passed": 0, "skipped": []})
        if new["passed"] < floor["passed"]:
            rep.fail(f"{say}: {key} passed fell {floor['passed']} -> {new['passed']}")
        for tid in sorted(set(new["skipped"]) - set(floor["skipped"])):
            rep.fail(f"{say}: {key}: skip added: {tid}")
    for rel, lines in old["config"].get("ci", {}).items():
        for line in lines:
            if line not in led["config"].get("ci", {}).get(rel, []):
                rep.fail(f"{say}: {rel} no longer has to hold: {line}")
    path = os.path.join(base, "ratchet_history.jsonl")
    with open(path) as fh:
        was = [json.loads(line)["hash"] for line in fh]
    if hashes[:len(was)] != was:
        rep.fail(f"{say}: the history was rewritten, not extended")


def current(tree, led):
    src = {}
    for t in tree.test_files():
        if t not in led["exempt"]:
            src[t] = source_counts(tree.path(t))
    return src


def write_floors(tree, led, reason, lost=None):
    with open(tree.ledger, "w") as fh:
        json.dump(led, fh, indent=0, sort_keys=True)
        fh.write("\n")
    prev = ""
    if os.path.exists(tree.history):
        with open(tree.history) as fh:
            for line in fh:
                prev = json.loads(line)["hash"]
    rec = {"prev": prev, "time": time.strftime("%Y-%m-%d %H:%M"),
           "reason": reason, "floors": digest(led)}
    if lost:
        rec["lost"] = lost
    rec["hash"] = digest(rec)
    with open(tree.history, "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def absorb(tree, led, reports):
    """Reports enter the floors: passed counts rise and skips only leave."""
    for key, got in reports.items():
        floor = led["runs"].get(key, {"passed": 0, "skipped": []})
        led["runs"][key] = {
            "passed": max(floor["passed"], sum(s == "passed" for s in got.values())),
            "skipped": sorted(t for t, s in got.items() if s == "skipped")}


def do_raise(args, tree):
    if not args.reason:
        print("raise needs --reason")
        return 1
    led = tree.load()
    rep = Report()
    cases = tree.cases()
    for t, floor in led["sources"].items():
        p = tree.path(t)
        got = source_counts(p) if os.path.exists(p) else None
        if got is None:
            rep.fail(f"{t} is gone")
            continue
        for k in ("checks", "functions"):
            if got[k] < floor[k]:
                rep.fail(f"{t}: {k} fell {floor[k]} -> {got[k]}")
        if got["skips"] > floor["skips"]:
            rep.fail(f"{t}: marks of skipping rose")
        for name, n in floor["tests"].items():
            if got["tests"].get(name, -1) < n:
                rep.fail(f"{t}: lost test: {name}")
    for rel, ids in led["cases"].items():
        for i in ids:
            if i not in cases.get(rel, {}):
                rep.fail(f"{rel}: case {i} is gone")
    # a fixture or case that changed or went stays refused: a raise cannot launder it
    fx = tree.fixtures()
    grows = set(led["config"].get("cases", []))
    for rel, h in led["fixtures"].items():
        if rel not in fx:
            rep.fail(f"fixture {rel} is gone")
        elif fx[rel] != h and rel not in grows:
            rep.fail(f"fixture {rel} changed")
    check_case_digests(tree, led, rep)
    if args.reports:
        reports = load_reports(args.reports)
        for key, got in reports.items():
            floor = led["runs"].get(key, {"passed": 0, "skipped": []})
            for tid, state in sorted(got.items()):
                if state == "failed":
                    rep.fail(f"{key}: failed: {tid}")
                elif state == "skipped" and tid not in floor["skipped"]:
                    rep.fail(f"{key}: skip added: {tid}")
            if sum(s == "passed" for s in got.values()) < floor["passed"]:
                rep.fail(f"{key}: tests passed fell")
    if rep.fails:
        print("floors not raised: the suite fell")
        return 1
    for t, got in current(tree, led).items():
        floor = led["sources"].get(t)
        if floor:
            got["checks"] = max(got["checks"], floor["checks"])
            got["functions"] = max(got["functions"], floor["functions"])
            got["skips"] = min(got["skips"], floor["skips"])
        led["sources"][t] = got
    led["fixtures"] = fx
    led["cases"] = {rel: sorted(ids) for rel, ids in cases.items()}
    if cases:
        led["case_digests"] = tree.case_digests()
    if args.reports:
        absorb(tree, led, reports)
    write_floors(tree, led, args.reason)
    print(f"floors raised: {len(led['sources'])} test files, "
          f"{sum(len(s['tests']) for s in led['sources'].values())} named tests")
    return 0


def do_lower(args, tree):
    """Floors go to the state of the tree, and the loss goes in the history."""
    if not args.reason:
        print("lower needs --reason")
        return 1
    led = tree.load()
    src = current(tree, led)
    lost = []
    for t, floor in led["sources"].items():
        got = src.get(t)
        if got is None:
            lost.append(t)
            continue
        lost += [f"{t}::{n}" for n in floor["tests"] if n not in got["tests"]]
        lost += [f"{t}: {k}" for k in ("checks", "functions")
                 if got[k] < floor[k]]
        lost += [f"{t}: skips" for _ in [0] if got["skips"] > floor["skips"]]
    fx = tree.fixtures()
    lost += [f"fixture {rel}" for rel, h in led["fixtures"].items() if fx.get(rel) != h]
    led["sources"] = src
    led["fixtures"] = fx
    write_floors(tree, led, args.reason, lost=lost)
    print(f"floors lowered, {len(lost)} losses in the history: "
          "the base-branch comparison still fails until the maintainer merges this")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("check", "raise", "lower"))
    ap.add_argument("reports", nargs="?")
    ap.add_argument("--static", action="store_true")
    ap.add_argument("--against")
    ap.add_argument("--root")
    ap.add_argument("--require")
    ap.add_argument("--reason")
    args = ap.parse_args()
    if args.cmd == "check" and not args.static and not args.reports:
        print("check needs --static or a folder of reports")
        return 1
    tree = Tree(args.root)
    return {"check": do_check, "raise": do_raise, "lower": do_lower}[args.cmd](args, tree)


if __name__ == "__main__":
    sys.exit(main())
