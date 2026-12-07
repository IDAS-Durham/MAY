"""Categorical matching rules: the index (prefilter) and the uncached constraint path agree.

Both read the parsed rules as they are and normalise venue and person values the same way.
A blank or absent value on either side is `""`; a venue value with no rule takes nobody."""
import math
from types import SimpleNamespace

import pytest

from may.population.person import Person
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor


def _distributor(matching_rules, case_sensitive, column="BTCode", attribute="Occode"):
    return build_distributor({
        "venue_type": "company",
        "eligibility": {"attributes": [{
            "name": attribute,
            "type": "categorical",
            "venue_column": column,
            "case_sensitive": case_sensitive,
            "matching_rules": matching_rules,
        }]},
    })


def _venue(name, **properties):
    return SimpleNamespace(name=name, properties=properties)


def _person(**properties):
    person = Person(age=30, sex="m")
    person.properties.update(properties)
    return person


def _by_index(distributor, person, venues):
    allocation = distributor.allocation
    allocation.build_attribute_index(venues)
    return [venue.name for venue in allocation.filter_venues_by_person(person, venues)]


def _uncached(distributor, person, venues):
    allocation = distributor.allocation
    rules = distributor.config["eligibility"]["attributes"]
    return [venue.name for venue in venues if allocation.venue_accepts_person_uncached(person, venue, rules)]


CASES = {
    # The regression: case-sensitive, integer venue column, integer key.
    "int column, case-sensitive": (
        {2: ["2"]}, True, [_venue("a", BTCode=2), _venue("b", BTCode=3)], _person(Occode=2), ["a"],
    ),
    "float column, case-sensitive": (
        {2: ["2"]}, True, [_venue("a", BTCode=2.0), _venue("b", BTCode=3.0)], _person(Occode=2), ["a"],
    ),
    "text column, case-sensitive": (
        {2: ["2"]}, True, [_venue("a", BTCode="2"), _venue("b", BTCode="3")], _person(Occode="2"), ["a"],
    ),
    "int column, case-insensitive": (
        {2: ["2"]}, False, [_venue("a", BTCode=2), _venue("b", BTCode=3)], _person(Occode=2), ["a"],
    ),
    "float column, case-insensitive": (
        {2: ["2"]}, False, [_venue("a", BTCode=2.0), _venue("b", BTCode=3.0)], _person(Occode=2.0), ["a"],
    ),
    "text column, case-insensitive": (
        {2: ["2"]}, False, [_venue("a", BTCode="2"), _venue("b", BTCode="3")], _person(Occode="2"), ["a"],
    ),
    "case-insensitive text": (
        {"Boys": ["male"]}, False, [_venue("a", BTCode="Boys")], _person(Occode="MALE"), ["a"],
    ),
    "venue value with no rule": (
        {2: ["2"]}, False, [_venue("a", BTCode=2), _venue("b", BTCode=7)], _person(Occode=2), ["a"],
    ),
    "absent column uses the blank rule": (
        {2: ["2"], "": ["2"]}, False, [_venue("a"), _venue("b", BTCode=3)], _person(Occode=2), ["a"],
    ),
    "absent column, no blank rule": (
        {2: ["2"]}, False, [_venue("a"), _venue("b", BTCode=2)], _person(Occode=2), ["b"],
    ),
    "blank venue value uses the blank rule": (
        {2: ["2"], "": ["2"]}, False, [_venue("a", BTCode="")], _person(Occode=2), ["a"],
    ),
    "NaN venue value uses the blank rule": (
        {2: ["2"], "": ["2"]}, False, [_venue("a", BTCode=math.nan)], _person(Occode=2), ["a"],
    ),
    "person with no value, rule lists blank": (
        {2: [""], 3: ["3"]}, False, [_venue("a", BTCode=2), _venue("b", BTCode=3)], _person(), ["a"],
    ),
    "person with no value, no rule lists blank": (
        {2: ["2"]}, False, [_venue("a", BTCode=2)], _person(), [],
    ),
    "person with NaN value is blank": (
        {2: [""], 3: ["3"]}, False, [_venue("a", BTCode=2), _venue("b", BTCode=3)], _person(Occode=math.nan), ["a"],
    ),
}


@pytest.mark.parametrize("path", [_by_index, _uncached], ids=["index", "uncached"])
@pytest.mark.parametrize(
    "matching_rules, case_sensitive, venues, person, expected", CASES.values(), ids=CASES.keys()
)
def test_index_and_uncached_paths_place_the_same_people(path, matching_rules, case_sensitive, venues, person, expected):
    assert path(_distributor(matching_rules, case_sensitive), person, venues) == expected


def test_case_sensitive_keeps_case():
    distributor = _distributor({"Boys": ["male"]}, True)
    venues = [_venue("a", BTCode="Boys"), _venue("b", BTCode="boys")]
    assert _by_index(distributor, _person(Occode="male"), venues) == ["a"]
    assert _uncached(distributor, _person(Occode="male"), venues) == ["a"]
    assert _by_index(distributor, _person(Occode="MALE"), venues) == []
