"""After allocation, each match attribute warns how many people had no value and got no venue."""
import logging

from may.population.person import Person
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor

WARNING_SOURCE = "may.venue_distributor"


class _Venue:
    def __init__(self, name, **properties):
        self.id = id(self)
        self.name = name
        self.type = "company"
        self.coordinates = (51.5, -0.1)
        self.properties = properties
        self.members = []

    def add_to_subset(self, person, subset_key=None, activity_name=None, activity_type=None):
        self.members.append(person)
        person.activity_map[activity_name] = self


class _World:
    def __init__(self, people, venues):
        self.people = people
        self.venues = venues
        self.geography = None

    def venues_by_type(self, venue_type):
        return [venue for venue in self.venues if venue.type == venue_type]


def _person(**properties):
    person = Person(age=30, sex="m")
    person.properties.update(properties)
    person.properties["home"] = (51.5, -0.1)
    return person


def _allocate(matching_rules, people, venues):
    distributor = build_distributor({
        "venue_type": "company",
        "activity_map_key": "primary_activity",
        "allocation": {"fixed_capacity": 10, "batch_by": "none"},
        "venue_selection": {"locate_person_by": "properties.home"},
        "eligibility": {"attributes": [{
            "name": "Occode",
            "type": "categorical",
            "venue_column": "BTCode",
            "matching_rules": matching_rules,
        }]},
    })
    distributor.allocate(_World(people, venues))


def _unplaced_warnings(caplog):
    return [
        record.getMessage() for record in caplog.records
        if record.levelno == logging.WARNING and "no value" in record.getMessage()
    ]


def test_people_with_no_value_and_no_venue_are_one_warning(caplog):
    people = [_person() for _ in range(3)] + [_person(Occode=2)]
    with caplog.at_level(logging.WARNING, logger=WARNING_SOURCE):
        _allocate({2: ["2"]}, people, [_Venue("a", BTCode=2)])

    warnings = _unplaced_warnings(caplog)
    assert len(warnings) == 1
    assert "Occode" in warnings[0] and "3" in warnings[0]


def test_no_warning_when_a_rule_lists_blank_and_there_is_room(caplog):
    people = [_person() for _ in range(3)]
    with caplog.at_level(logging.WARNING, logger=WARNING_SOURCE):
        _allocate({2: ["2", ""]}, people, [_Venue("a", BTCode=2)])

    assert all("primary_activity" in person.activity_map for person in people)
    assert _unplaced_warnings(caplog) == []


def test_no_warning_when_everyone_has_a_value(caplog):
    people = [_person(Occode=2), _person(Occode=9)]
    with caplog.at_level(logging.WARNING, logger=WARNING_SOURCE):
        _allocate({2: ["2"]}, people, [_Venue("a", BTCode=2)])

    assert _unplaced_warnings(caplog) == []
