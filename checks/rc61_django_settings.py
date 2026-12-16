"""Django 5.2 unittest receipt adapter; selected by a trusted operator."""
import json
import os
from pathlib import Path
import platform
import unittest

from test_sqlite import *  # noqa: F403
from django.test.runner import DiscoverRunner


class MatrixResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []
        self.browsers = set()

    def record(self, test, outcome):
        self.cases.append({"id": test.id(), "outcome": outcome})
        session = getattr(test, "selenium", None)
        if session:
            cap = session.capabilities
            self.browsers.add((str(cap.get("browserName")), str(cap.get("browserVersion"))))

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "passed")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "skipped")

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "error")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "failed")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, "expected_failure")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "unexpected_success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None and not any(c["id"] == test.id() for c in self.cases):
            self.record(test, "failed")

    def stopTestRun(self):
        super().stopTestRun()
        p = Path(os.environ["RC61_DJANGO_RAW"])
        p.write_text(json.dumps({
            "reported_tests": self.testsRun,
            "tests": self.cases,
            "runtime": {"os": platform.system(), "python": platform.python_version(),
                        "browsers": sorted(self.browsers)},
        }), encoding="utf-8")


class MatrixRunner(DiscoverRunner):
    def get_resultclass(self):
        return MatrixResult


TEST_RUNNER = "rc61_django_settings.MatrixRunner"
