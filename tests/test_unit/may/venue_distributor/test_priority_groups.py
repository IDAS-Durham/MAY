"""
Priority groups whose filters overlap: a person a group places is not offered to the
groups after it, so nobody is placed twice in one run (once in each of two venues).
"""

from may.geography.venue import Venue
from may.population.person import Person
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor

AGE_18_22 = {"attribute": "age", "min": 18, "max": 22}


def overlapping_groups_distributor():
    """`narrow` (18-22 with a flag) runs first; `wide` (any 18-22) also matches everyone in it."""
    return build_distributor(
        {
            "venue_type": "university",
            "activity_map_key": "primary_activity",
            "subset_key": "student",
            "eligibility": {
                "priority_allocation": {
                    "enabled": True,
                    "groups": [
                        {
                            "name": "narrow",
                            "priority": 1,
                            "filters": [AGE_18_22, {"attribute": "properties.flag", "values": ["yes"]}],
                        },
                        {"name": "wide", "priority": 2, "filters": [AGE_18_22]},
                    ],
                }
            },
        }
    )


def place_with(distributor, plan):
    """Stand in for `allocate_group`: group n places the people `plan[n]` names, each in its venue.

    Records who each group was offered, so a test can see what a later group sees."""
    offered = []

    def allocate_group(people, venues, **_):
        placements = plan[len(offered)]
        offered.append(list(people))
        placed = []
        for person in people:
            venue = placements.get(person)
            if venue is not None:
                venue.add_to_subset(
                    person,
                    subset_key=distributor.subset_key,
                    activity_name=distributor.activity_map_key,
                    activity_type=distributor.activity_type,
                )
                placed.append(person)
        return placed

    distributor.allocation.allocate_group = allocate_group
    return offered


def universities():
    return Venue("A", "university", None), Venue("B", "university", None)


def students_of(venue):
    return venue.subsets["student"].members if "student" in venue.subsets else set()


def test_a_person_an_earlier_group_placed_is_not_offered_to_a_later_group():
    distributor = overlapping_groups_distributor()
    uni_a, uni_b = universities()
    flagged = Person(20, "f", properties={"flag": "yes"})
    other = Person(19, "m", properties={"flag": "no"})
    offered = place_with(distributor, [{flagged: uni_a}, {flagged: uni_b, other: uni_b}])

    distributor._handle_priority_allocation([flagged, other], [uni_a, uni_b])

    assert offered == [[flagged], [other]]
    assert flagged in students_of(uni_a) and flagged not in students_of(uni_b)
    assert [s.venue for s in flagged.activity_map["primary_activity"]["university"]] == [uni_a]
    assert distributor.allocated_this_run == 2


def test_a_person_an_earlier_group_selected_but_could_not_place_is_offered_to_a_later_group():
    distributor = overlapping_groups_distributor()
    uni_a, uni_b = universities()
    flagged = Person(20, "f", properties={"flag": "yes"})
    offered = place_with(distributor, [{}, {flagged: uni_b}])

    remaining, unallocated = distributor._handle_priority_allocation([flagged], [uni_a, uni_b])

    assert offered == [[flagged], [flagged]]
    assert flagged in students_of(uni_b)
    assert unallocated == []
    assert remaining == []
    assert distributor.allocated_this_run == 1


def test_people_no_group_placed_are_reported_once_and_people_no_group_selected_go_on_to_normal_allocation():
    distributor = overlapping_groups_distributor()
    uni_a, uni_b = universities()
    flagged = Person(20, "f", properties={"flag": "yes"})
    too_old = Person(30, "m", properties={"flag": "yes"})
    place_with(distributor, [{}, {}])

    remaining, unallocated = distributor._handle_priority_allocation([flagged, too_old], [uni_a, uni_b])

    assert unallocated == [flagged]
    assert remaining == [too_old]
    assert distributor.allocated_this_run == 0
