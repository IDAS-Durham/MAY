"""
The vectorised filter path and `person_matches_filters` select the same people. A person with
no value (absent, None or NaN) fails every filter on that path, and categorical values compare
normalised on both paths.
"""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from may.venue_distributor._filtering import person_matches_filters
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor

_ABSENT = object()


class Person:
    def __init__(self, person_id, age=_ABSENT, **properties):
        self.id = person_id
        if age is not _ABSENT:
            self.age = age
        self.sex = "female"
        self.residence = SimpleNamespace(id=person_id, type="household")
        self.properties = properties
        self.activity_map = {}


POPULATION = [
    Person(1, age=4, income=0.4, tenure=1.0, group="a"),
    Person(2, age=17, income=0.7, tenure="1", group=" a"),
    Person(3, age=30, income=math.nan, tenure=2, group="b"),
    Person(4, age=None, income=None, tenure=None, group=None),
    Person(5, tenure=math.nan, group=math.nan),
    Person(6, age=12.5, income=3),
]


def _venue(filters):
    distributor = build_distributor({"venue_type": "school", "eligibility": {"global_filters": filters}})
    distributor._prepare_vectorized_data(POPULATION)
    return distributor


def _resident_linked(filters):
    distributor = build_distributor(
        {
            "distributor_type": "resident_linked",
            "target_venue_type": "care_home",
            "visitor_eligibility": {"global_filters": filters},
        }
    )
    distributor._prepare_vectorized_data(SimpleNamespace(people=POPULATION))
    return distributor


@pytest.mark.parametrize("make_distributor", [_venue, _resident_linked], ids=["venue", "resident_linked"])
@pytest.mark.parametrize(
    "filters, expected_ids",
    [
        ([{"attribute": "age", "max": 17}], [1, 2, 6]),
        ([{"attribute": "age", "min": 10}], [2, 3, 6]),
        ([{"attribute": "properties.income", "min": 0.5}], [2, 6]),
        ([{"attribute": "income", "max": 0.5}], [1]),
        ([{"attribute": "properties.tenure", "values": [1]}], [1, 2]),
        ([{"attribute": "tenure", "values": ["2"]}], [3]),
        ([{"attribute": "properties.group", "values": ["a"]}], [1, 2]),
        ([{"attribute": "properties.group", "values": ["nobody has this"]}], []),
        ([{"attribute": "properties.group", "present": True}], [1, 2, 3]),
        ([{"attribute": "properties.tenure", "present": True}], [1, 2, 3]),
        ([{"attribute": "age", "present": True}], [1, 2, 3, 6]),
        ([{"attribute": "age", "min": 10, "present": True}], [2, 3, 6]),
        ([{"attribute": "properties.group", "values": ["a"], "present": True}], [1, 2]),
        ([{"attribute": "age", "present": True}, {"attribute": "age", "max": 17}], [1, 2, 6]),
        (
            [{"attribute": "properties.group", "present": True}, {"attribute": "group", "values": ["b"]}],
            [3],
        ),
    ],
)
def test_vectorised_and_scalar_paths_select_the_same_people(make_distributor, filters, expected_ids):
    distributor = make_distributor(filters)
    rules = distributor.global_filters
    assert distributor._can_vectorize_filters(rules)

    indices = distributor.population_arrays["indices"]
    vectorised = distributor.population_arrays["people"][distributor._apply_filters_vectorized(indices, rules)]
    scalar = [person for person in POPULATION if person_matches_filters(person, rules)]

    assert [person.id for person in vectorised] == expected_ids
    assert [person.id for person in scalar] == expected_ids


def test_a_path_read_both_numerically_and_categorically_falls_back_to_the_scalar_path():
    distributor = _venue(
        [{"attribute": "age", "min": 1}, {"attribute": "age", "values": [4, 30]}]
    )

    assert not distributor._can_vectorize_filters(distributor.global_filters)


def test_household_ids_keep_minus_one_for_people_without_a_residence():
    homeless = Person(7, age=40)
    homeless.residence = None
    distributor = _resident_linked([])
    distributor.population_arrays = {}
    distributor._prepare_vectorized_data(SimpleNamespace(people=[*POPULATION, homeless]))

    household_ids = distributor.population_arrays["household_ids"]
    assert household_ids.dtype == np.int32
    assert household_ids.tolist() == [1, 2, 3, 4, 5, 6, -1]


def test_household_ids_read_the_residence_id_not_a_property_named_id():
    person = Person(1, age=40)
    person.residence = SimpleNamespace(id=9, type="household", properties={"id": "CH001"})
    distributor = _resident_linked([])
    distributor.population_arrays = {}
    distributor._prepare_vectorized_data(SimpleNamespace(people=[person]))

    assert distributor.population_arrays["household_ids"].tolist() == [9]


# Values read from CSV often arrive as text. Both paths read `score` the same way: numeric text
# compares as a number; blank text is no value; other text and booleans fail a numerical filter.
TEXT_POPULATION = [
    Person(1, score=25),
    Person(2, score="25"),
    Person(3, score=" 17.5 "),
    Person(4, score="1e3"),
    Person(5, score=""),
    Person(6, score="  "),
    Person(7, score="unknown"),
    Person(8, score=True),
    Person(9, score=np.int64(30)),
    Person(10, score=None),
    Person(11, score=math.nan),
    Person(12, score=False),
]


def _venue_over_text(filters):
    distributor = build_distributor({"venue_type": "school", "eligibility": {"global_filters": filters}})
    distributor._prepare_vectorized_data(TEXT_POPULATION)
    return distributor


def _resident_linked_over_text(filters):
    distributor = build_distributor(
        {
            "distributor_type": "resident_linked",
            "target_venue_type": "care_home",
            "visitor_eligibility": {"global_filters": filters},
        }
    )
    distributor._prepare_vectorized_data(SimpleNamespace(people=TEXT_POPULATION))
    return distributor


@pytest.mark.parametrize(
    "make_distributor", [_venue_over_text, _resident_linked_over_text], ids=["venue", "resident_linked"]
)
@pytest.mark.parametrize(
    "filters, expected_ids",
    [
        ([{"attribute": "properties.score", "min": 0}], [1, 2, 3, 4, 9]),
        ([{"attribute": "properties.score", "max": 25}], [1, 2, 3]),
        ([{"attribute": "properties.score", "min": 20, "max": 30}], [1, 2, 9]),
        ([{"attribute": "properties.score", "max": 1}], []),
        ([{"attribute": "properties.score", "present": True}], [1, 2, 3, 4, 7, 8, 9, 12]),
        ([{"attribute": "properties.score", "values": ["", "unknown", "25"]}], [1, 2, 7]),
    ],
)
def test_text_values_select_the_same_people_on_both_paths(make_distributor, filters, expected_ids):
    distributor = make_distributor(filters)
    rules = distributor.global_filters
    assert distributor._can_vectorize_filters(rules)

    indices = distributor.population_arrays["indices"]
    vectorised = distributor.population_arrays["people"][distributor._apply_filters_vectorized(indices, rules)]
    scalar = [person for person in TEXT_POPULATION if person_matches_filters(person, rules)]

    assert [person.id for person in vectorised] == expected_ids
    assert [person.id for person in scalar] == expected_ids


def test_a_present_filter_on_a_path_also_read_numerically_keeps_non_numeric_text():
    # Arrays are built from every filter (global and priority group), so a `present` filter can
    # meet a path another filter reads with `min`. Text such as "unknown" is still a value.
    present = {"attribute": "properties.score", "present": True}
    at_least_zero = {"attribute": "properties.score", "min": 0}
    distributor = _venue_over_text([present, at_least_zero])
    distributor._build_population_arrays(TEXT_POPULATION, distributor.global_filters)
    present_only = tuple(rule for rule in distributor.global_filters if rule["type"] == "present")
    assert distributor._can_vectorize_filters(present_only)

    indices = distributor.population_arrays["indices"]
    vectorised = distributor.population_arrays["people"][
        distributor._apply_filters_vectorized(indices, present_only)
    ]
    scalar = [person for person in TEXT_POPULATION if person_matches_filters(person, present_only)]

    assert [person.id for person in vectorised] == [1, 2, 3, 4, 7, 8, 9, 12]
    assert [person.id for person in scalar] == [1, 2, 3, 4, 7, 8, 9, 12]
