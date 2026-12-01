"""Plain helpers running the households parse, or the strategy parse, outside the residence step."""

from may.preflight.config_reader import FAILED, ConfigReader
from may.preflight.context import ConfigContext
from may.preflight.report import PreflightReport
from may.residence.allocation_strategy import parse_strategy
from may.residence.household_distributor import HouseholdDistributor, parse_households
from tests.test_unit.may.config_contexts import geography_context


def check_households(block, context=None):
    """`(result, report)` from reading `block` as the world config's `households` block;
    the result is `None` when the report has any problem."""
    report = PreflightReport()
    reader = ConfigReader({}, "", report).root_reader("households", block)
    result = None if reader.failed else parse_households(reader, context or ConfigContext())
    if report.has_problems or result is FAILED:
        return None, report
    return result, report


def household_config(block):
    """The parsed `households` block; `AssertionError` naming every problem otherwise."""
    result, report = check_households(block)
    assert result is not None, report.format()
    return result


def build_household_distributor(block, geography, population, venue_manager):
    """A distributor built from the parsed `households` block, as the residence step builds it."""
    return HouseholdDistributor(geography, population, venue_manager, household_config(block))


def check_strategy(path, data_dir=None, context=None):
    """`(ParsedStrategy | None, report)` from reading `path` as a strategy file found under
    `data_dir`, keyed `config`."""
    report = PreflightReport()
    reader = ConfigReader({}, "", report).root_config_file("config", path, data_dir=data_dir)
    result = None if reader.failed else parse_strategy(reader, context or geography_context(levels=None))
    if report.has_problems:
        return None, report
    return result, report


def parsed_strategy(path, data_dir=None):
    """The parsed strategy file; `AssertionError` naming every problem otherwise."""
    result, report = check_strategy(path, data_dir)
    assert result is not None, report.format()
    return result
