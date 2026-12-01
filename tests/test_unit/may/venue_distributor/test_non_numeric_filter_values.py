"""
A distributor step warns, once per path, when people have a value a `min`/`max` filter cannot
read as a number (text such as 'unknown', or a boolean). They fail the filter; the warning
gives the count and one example. No value (absent, None, NaN, blank text) and numeric text
do not warn.
"""

import logging
import math
from types import SimpleNamespace

import pytest

from may.venue_distributor._attribute_check import warn_about_non_numeric_values
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor

CONFIG_PATH = "configs/test/school.yaml"


class Person:
    def __init__(self, age=30, **properties):
        self.age = age
        self.sex = "female"
        self.residence = SimpleNamespace(id=1, type="household")
        self.properties = properties


def _venue(filters):
    return build_distributor({"venue_type": "school", "eligibility": {"global_filters": filters}})


def _warnings(caplog, distributor, people):
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        warn_about_non_numeric_values(distributor.numerical_filter_reads(), CONFIG_PATH, people)
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


def test_text_that_is_not_a_number_warns_with_a_count_and_an_example(caplog):
    people = [Person(score="unknown"), Person(score=3), Person(score="unknown"), Person(score="n/a")]

    assert _warnings(caplog, _venue([{"attribute": "properties.score", "min": 1}]), people) == [
        f"{CONFIG_PATH}: 3 people have a value for 'properties.score' that is not a number, "
        "e.g. 'unknown' (read by eligibility.global_filters as min/max); they fail those filters"
    ]


def test_one_person_with_a_boolean_warns(caplog):
    people = [Person(score=True), Person(score=3)]

    assert _warnings(caplog, _venue([{"attribute": "properties.score", "max": 5}]), people) == [
        f"{CONFIG_PATH}: 1 person has a value for 'properties.score' that is not a number, "
        "e.g. True (read by eligibility.global_filters as min/max); they fail those filters"
    ]


@pytest.mark.parametrize("value", [None, math.nan, "", "  ", "25", " 17.5 ", "1e3", 4, 4.5])
def test_no_value_and_numbers_do_not_warn(caplog, value):
    people = [Person(score=value), Person()]

    assert _warnings(caplog, _venue([{"attribute": "properties.score", "min": 1}]), people) == []


def test_paths_only_categorical_or_present_filters_read_are_not_checked(caplog):
    people = [Person(score="unknown")]
    filters = [
        {"attribute": "properties.score", "values": ["unknown"]},
        {"attribute": "properties.score", "present": True},
    ]

    assert _warnings(caplog, _venue(filters), people) == []


def test_a_path_read_in_several_sections_warns_once_listing_them_all(caplog):
    bounds = [{"attribute": "properties.score", "min": 1}]
    distributor = build_distributor(
        {
            "venue_type": "school",
            "eligibility": {
                "global_filters": bounds,
                "priority_allocation": {"enabled": True, "groups": [{"name": "a", "filters": bounds}]},
            },
            "special_cases": [{"name": "b", "condition": {"filters": bounds}}],
        }
    )

    assert _warnings(caplog, distributor, [Person(score="unknown")]) == [
        f"{CONFIG_PATH}: 1 person has a value for 'properties.score' that is not a number, "
        "e.g. 'unknown' (read by eligibility.global_filters, eligibility.priority_allocation.groups.filters, "
        "special_cases.condition.filters as min/max); they fail those filters"
    ]


class _StopAfterCheck(Exception):
    pass


class _WorldWithOnlyPeople:
    """A world holding only people: anything else a distributor reads stops the run."""

    def __init__(self, people):
        self.people = people
        self.population = SimpleNamespace(get_all_people=lambda: people)

    def __getattr__(self, name):
        raise _StopAfterCheck(name)


RUN_ENTRIES = {
    "single_venue": {"venue_type": "school"},
    "multi_venue": {"distributor_type": "multi_venue", "activity_map_key": "leisure", "venue_types": ["gym"]},
    "resident_linked": {"distributor_type": "resident_linked", "target_venue_type": "care_home"},
    "social_contact_visit": {"distributor_type": "social_contact_visit"},
}


@pytest.mark.parametrize("distributor_type", RUN_ENTRIES)
def test_every_distributor_with_person_filters_warns_when_it_starts_running(caplog, distributor_type):
    written = RUN_ENTRIES[distributor_type]
    filters_key = "visitor_eligibility" if distributor_type == "resident_linked" else "eligibility"
    distributor = build_distributor({**written, filters_key: {"global_filters": [{"attribute": "age", "min": 1}]}})

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        try:
            distributor.allocate(_WorldWithOnlyPeople([Person(age="unknown"), Person(age=40)]))
        except _StopAfterCheck:
            pass

    assert [record.getMessage() for record in caplog.records if "not a number" in record.getMessage()] == [
        "distributor config: 1 person has a value for 'age' that is not a number, "
        f"e.g. 'unknown' (read by {filters_key}.global_filters as min/max); they fail those filters"
    ]
