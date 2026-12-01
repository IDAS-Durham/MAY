"""
A distributor step warns, once per path, about every person attribute it reads that no person
has, naming the config file, the sections reading it and the closest attribute names.
"""

import logging
from types import SimpleNamespace

import pytest

from may.venue_distributor._attribute_check import warn_about_attributes_nobody_has
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor

CONFIG_PATH = "configs/test/school.yaml"


class Person:
    def __init__(self, age=30, **properties):
        self.age = age
        self.sex = "female"
        self.residence = SimpleNamespace(id=1, type="household")
        self.properties = properties


POPULATION = [Person(age=4, income=0.4), Person(age=40)]


def _warnings(caplog, distributor, people=POPULATION):
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        warn_about_attributes_nobody_has(distributor.person_attribute_reads(), CONFIG_PATH, people)
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


def test_a_misspelt_global_filter_attribute_warns_with_the_closest_name(caplog):
    distributor = build_distributor(
        {"venue_type": "school", "eligibility": {"global_filters": [{"attribute": "aeg", "max": 17}]}}
    )

    assert _warnings(caplog, distributor) == [
        f"{CONFIG_PATH}: no person has attribute 'aeg' (read by eligibility.global_filters); did you mean 'age'?"
    ]


TYPO = [{"attribute": "aeg", "max": 17}]
SITES = {
    "eligibility.priority_allocation.groups.filters": {
        "venue_type": "school",
        "eligibility": {"priority_allocation": {"enabled": True, "groups": [{"name": "young", "filters": TYPO}]}},
    },
    "eligibility.attributes": {
        "venue_type": "school",
        "eligibility": {"attributes": [{"name": "aeg", "type": "numerical"}]},
    },
    "special_cases.condition.filters": {
        "venue_type": "school",
        "special_cases": [{"name": "young", "condition": {"filters": TYPO}}],
    },
    "validation.required_person_attributes": {
        "venue_type": "school",
        "validation": {"required_person_attributes": ["aeg"]},
    },
    "visitor_eligibility.global_filters": {
        "distributor_type": "resident_linked",
        "target_venue_type": "care_home",
        "visitor_eligibility": {"global_filters": TYPO},
    },
    "eligibility.global_filters": {
        "distributor_type": "social_contact_visit",
        "eligibility": {"global_filters": TYPO},
    },
}


@pytest.mark.parametrize("section", SITES)
def test_every_site_reading_a_person_attribute_is_checked(caplog, section):
    distributor = build_distributor(SITES[section])

    assert _warnings(caplog, distributor) == [
        f"{CONFIG_PATH}: no person has attribute 'aeg' (read by {section}); did you mean 'age'?"
    ]


@pytest.mark.parametrize(
    "attribute",
    ["properties.income", "income", "residence.type"],
)
def test_a_path_some_people_have_does_not_warn(caplog, attribute):
    distributor = build_distributor(
        {"venue_type": "school", "eligibility": {"global_filters": [{"attribute": attribute, "min": 0}]}}
    )

    assert _warnings(caplog, distributor) == []


def test_a_path_everyone_has_as_none_does_not_warn(caplog):
    distributor = build_distributor(
        {"venue_type": "school", "eligibility": {"global_filters": [{"attribute": "tenure", "min": 0}]}}
    )

    assert _warnings(caplog, distributor, [Person(tenure=None), Person(tenure=None)]) == []


def test_a_path_read_in_several_sections_warns_once_listing_them_all(caplog):
    distributor = build_distributor(
        {
            "venue_type": "school",
            "eligibility": {
                "global_filters": TYPO,
                "priority_allocation": {"enabled": True, "groups": [{"name": "a", "filters": TYPO}, {"name": "b", "filters": TYPO}]},
            },
            "validation": {"required_person_attributes": ["aeg"]},
        }
    )

    assert _warnings(caplog, distributor) == [
        f"{CONFIG_PATH}: no person has attribute 'aeg' (read by eligibility.global_filters, "
        "eligibility.priority_allocation.groups.filters, validation.required_person_attributes); "
        "did you mean 'age'?"
    ]


def test_a_misspelt_property_suggests_the_property(caplog):
    distributor = build_distributor(
        {"venue_type": "school", "eligibility": {"global_filters": [{"attribute": "properties.incme", "min": 0}]}}
    )

    assert _warnings(caplog, distributor) == [
        f"{CONFIG_PATH}: no person has attribute 'properties.incme' (read by eligibility.global_filters); "
        "did you mean 'properties.income'?"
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
def test_every_distributor_reading_person_attributes_warns_when_it_starts_running(caplog, distributor_type):
    written = RUN_ENTRIES[distributor_type]
    filters_key = "visitor_eligibility" if distributor_type == "resident_linked" else "eligibility"
    distributor = build_distributor({**written, filters_key: {"global_filters": TYPO}})

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        try:
            distributor.allocate(_WorldWithOnlyPeople(POPULATION))
        except _StopAfterCheck:
            pass

    assert [record.getMessage() for record in caplog.records if "no person has attribute" in record.getMessage()] == [
        f"distributor config: no person has attribute 'aeg' (read by {filters_key}.global_filters); "
        "did you mean 'age'?"
    ]
