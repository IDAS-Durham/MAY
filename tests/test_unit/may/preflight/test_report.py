import ast
import inspect

import pytest

from may.preflight import report as report_module
from may.preflight.report import Finding, PreflightReport


def make_report(problems=(), warnings=()):
    report = PreflightReport()
    for key, message in problems:
        report.problem(key, message)
    for key, message in warnings:
        report.warning(key, message)
    return report


def test_problem_and_warning_add_findings_in_order():
    report = make_report(
        problems=[("b", "second"), ("a", "first")], warnings=[("c", "third")]
    )
    assert report.problems == [Finding("b", "second"), Finding("a", "first")]
    assert report.warnings == [Finding("c", "third")]


def test_finding_is_frozen():
    with pytest.raises(AttributeError):
        Finding("key", "message").key = "other"


def test_has_problems():
    assert not PreflightReport().has_problems
    assert not make_report(warnings=[("key", "message")]).has_problems
    assert make_report(problems=[("key", "message")]).has_problems


def test_merge_keeps_order_and_drops_exact_duplicates():
    first = make_report(problems=[("a", "one"), ("b", "two")], warnings=[("w", "x")])
    second = make_report(problems=[("a", "one"), ("a", "other")], warnings=[("w", "x")])
    merged = PreflightReport.merge(first, second)
    assert merged.problems == [
        Finding("a", "one"),
        Finding("b", "two"),
        Finding("a", "other"),
    ]
    assert merged.warnings == [Finding("w", "x")]


def test_merge_returns_new_report_and_leaves_inputs_unchanged():
    first = make_report(problems=[("a", "one")])
    second = make_report(problems=[("b", "two")])
    merged = PreflightReport.merge(first, second)
    assert merged is not first and merged is not second
    assert first.problems == [Finding("a", "one")]
    assert second.problems == [Finding("b", "two")]


def test_format_full_report():
    report = make_report(
        problems=[
            ("venues.config_file", "not found; tried a, b"),
            ("timeline.steps[3] (school.yaml): venue_types.school", "unknown venue type"),
        ],
        warnings=[("households.rules_file", "not set; relationship rules disabled")],
    )
    assert report.format() == (
        "Preflight found 2 problems, 1 warning.\n"
        "\n"
        "Problems:\n"
        "  venues.config_file: not found; tried a, b\n"
        "  timeline.steps[3] (school.yaml): venue_types.school: unknown venue type\n"
        "\n"
        "Warnings:\n"
        "  households.rules_file: not set; relationship rules disabled"
    )


def test_format_singular_counts_and_omits_empty_section():
    assert make_report(problems=[("key", "message")]).format() == (
        "Preflight found 1 problem, 0 warnings.\n\nProblems:\n  key: message"
    )
    assert make_report(warnings=[("a", "x"), ("b", "y")]).format() == (
        "Preflight found 0 problems, 2 warnings.\n\nWarnings:\n  a: x\n  b: y"
    )


def test_format_clean_report():
    assert PreflightReport().format() == "Preflight passed."


@pytest.mark.parametrize(
    "name",
    [
        "PreflightError", "config_entry", "BLANK_MESSAGE", "not_mapping_message",
        "not_list_message",
    ],
)
def test_superseded_helpers_are_gone(name):
    assert not hasattr(report_module, name)


@pytest.mark.parametrize("method", ["under", "raise_if_problems"])
def test_superseded_report_methods_are_gone(method):
    assert not hasattr(PreflightReport, method)


def test_report_module_imports_nothing_from_project():
    tree = ast.parse(inspect.getsource(report_module))
    imported = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append("." if node.level else node.module)
    assert not [
        name for name in imported if name in ("may", ".") or name.startswith("may.")
    ]
