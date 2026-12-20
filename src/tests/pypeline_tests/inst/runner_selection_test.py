#!/usr/bin/env python3
"""The runner's test selection (common.filter_tests): repeated `-t` and `-k`
select the union of what they name instead of keeping only the last one, a
name or substring that matches nothing is an error, and `--list` marks the
tests that would skip for a missing tool.

Run standalone: python3 runner_selection_test.py
"""

import contextlib
import io
import os
import sys

INST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(INST_DIR, ".."))

import common
from common import Test, filter_tests, make_arg_parser


def _never_met():
    """a check that is never met"""
    return False


def _always_met():
    """a check that is always met"""
    return True


def _tests():
    return [
        Test(name="alpha_comb", category="unit", cmd=[]),
        Test(name="alpha_sim", category="unit", cmd=[]),
        Test(name="beta", category="unit", cmd=[]),
        Test(name="gamma", category="unit", cmd=[]),
    ]


def _select(*argv):
    args = make_arg_parser("selection test").parse_args(list(argv))
    return [t.name for t in filter_tests(_tests(), args)]


def _exit_code(*argv):
    try:
        _select(*argv)
    except SystemExit as exit_:
        return exit_.code
    return None


def test_repeated_t_runs_every_named_test_once_in_command_line_order():
    assert _select("-t", "gamma", "-t", "alpha_sim") == ["gamma", "alpha_sim"]
    assert _select("-t", "beta", "-t", "beta") == ["beta"]
    # A list index and a name select like two names.
    assert _select("-t", "3", "-t", "alpha_comb") == ["gamma", "alpha_comb"]


def test_k_filters_within_the_tests_named_by_t_and_repeats_as_a_union():
    assert _select("-k", "beta", "-k", "gamma") == ["beta", "gamma"]
    assert _select("-t", "alpha_comb", "-t", "beta", "-k", "alpha") == ["alpha_comb"]


def test_a_name_or_substring_that_matches_nothing_is_an_error():
    assert _exit_code("-t", "alpha_comb", "-t", "no_such_test") == 1
    assert _exit_code("-t", "9") == 1
    assert _exit_code("-k", "beta", "-k", "no_such_substring") == 1


def test_list_marks_tests_whose_required_tools_are_missing():
    tests = [
        Test(
            name="needs_missing_exe",
            category="unit",
            cmd=[],
            requires=["no_such_tool_xyz"],
        ),
        Test(
            name="needs_failed_check",
            category="unit",
            cmd=[],
            requires=[_always_met, _never_met],
        ),
        Test(name="needs_nothing", category="unit", cmd=[]),
        Test(name="needs_met_check", category="unit", cmd=[], requires=[_always_met]),
    ]
    args = make_arg_parser("selection test").parse_args(["--list"])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            filter_tests(tests, args)
        except SystemExit as exit_:
            assert exit_.code == 0
    lines = {line.split()[2]: line for line in out.getvalue().splitlines()}
    assert (
        "would SKIP" in lines["needs_missing_exe"]
        and "no_such_tool_xyz" in lines["needs_missing_exe"]
    )
    assert (
        "would SKIP" in lines["needs_failed_check"]
        and "a check that is never met" in lines["needs_failed_check"]
    )
    assert "would SKIP" not in lines["needs_nothing"]
    assert "would SKIP" not in lines["needs_met_check"]
    # The same answer the runner skips on.
    assert common.missing_requirements(tests[0]) == ["no_such_tool_xyz"]
    assert common.missing_requirements(tests[3]) == []


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
