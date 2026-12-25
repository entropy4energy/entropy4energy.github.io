#!/usr/bin/env python3
# Added 2026-12-24: CI ran the release tests, but a change could weaken or skip one and still pass.
"""unittest as usual, plus a report of each test's outcome for ratchet.py:
RATCHET_REPORT names the file, and the arguments are those of python -m unittest.

  RATCHET_REPORT=out/py3.13.json python tests/ratchet_run.py discover -s tests -v
"""

import json
import os
import sys
import unittest


class ReportResult(unittest.TextTestResult):
    """Writes {"tests": {id: passed|skipped|failed}} when the run stops."""

    def __init__(self, *args, **kwargs):
        super(ReportResult, self).__init__(*args, **kwargs)
        self.outcomes = {}

    def _put(self, test, state):
        tid = test.id()
        if self.outcomes.get(tid) != "failed":
            self.outcomes[tid] = state

    def addSuccess(self, test):
        super(ReportResult, self).addSuccess(test)
        self._put(test, "passed")

    def addFailure(self, test, err):
        super(ReportResult, self).addFailure(test, err)
        self._put(test, "failed")

    def addError(self, test, err):
        super(ReportResult, self).addError(test, err)
        self._put(test, "failed")

    def addSkip(self, test, reason):
        super(ReportResult, self).addSkip(test, reason)
        self._put(test, "skipped")

    def addExpectedFailure(self, test, err):
        super(ReportResult, self).addExpectedFailure(test, err)
        self._put(test, "skipped")

    def addUnexpectedSuccess(self, test):
        super(ReportResult, self).addUnexpectedSuccess(test)
        self._put(test, "failed")

    def addSubTest(self, test, subtest, err):
        super(ReportResult, self).addSubTest(test, subtest, err)
        if err is not None:
            self._put(test, "failed")

    def stopTestRun(self):
        super(ReportResult, self).stopTestRun()
        path = os.environ.get("RATCHET_REPORT")
        if path:
            folder = os.path.dirname(path)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder)
            with open(path, "w") as fh:
                json.dump({"tests": self.outcomes}, fh, indent=0, sort_keys=True)


if __name__ == "__main__":
    # the same import path as python -m unittest: the current folder, not this one
    sys.path[0] = os.getcwd()
    runner = unittest.TextTestRunner(resultclass=ReportResult, verbosity=2)
    unittest.main(module=None, argv=["python -m unittest"] + sys.argv[1:], testRunner=runner)
