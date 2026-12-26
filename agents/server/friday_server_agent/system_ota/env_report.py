"""A pytest plugin inside the test container (`-p env_report`): what each test said, in the file $FRIDAY_REPORT. The
text that pytest prints also has the log of the tests, so it cannot be read as an answer."""
import json
import os

OUT = os.environ["FRIDAY_REPORT"]
_passed, _not_passed, _started = set(), set(), []


def pytest_collectreport(report):
    (_passed if report.passed else _not_passed).add(report.nodeid)      # a module that does not load has no tests


def pytest_runtest_logreport(report):
    if report.when == "setup":
        _started.append(report.nodeid)
    if not report.passed:
        _not_passed.add(report.nodeid)      # skipped too: a library that does not load can make a test skip itself
    elif report.when == "call":
        _passed.add(report.nodeid)


def pytest_sessionfinish(session):
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"complete": len(_started) == session.testscollected, "passed": sorted(_passed - _not_passed),
                   "not_passed": sorted(_not_passed)}, f)
