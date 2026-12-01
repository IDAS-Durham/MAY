"""
Config keys that select behaviour from a fixed set of strings reject anything outside it.

Each of these dispatched on string literals and ended in a bare else, so a misspelled
value was carried out as an instruction: the default distributor, the first venue in the
pool, a criterion that compared nothing, a step that never ran. None raised, and every one
of them produced a build that reported success having done the wrong thing or nothing.
"""
import pytest
import yaml

from may.population.person import Person
from may.venue_distributor import DISTRIBUTOR_TYPES
from may.venue_distributor._allocation import (
    FALLBACK_STRATEGIES, SELECT_VENUE_STRATEGIES, SPECIAL_CASE_STRATEGIES,
)
from may.venue_distributor.venue_distributor import VenueDistributor
from tests.test_unit.may.venue_distributor.distributor_checks import from_config
from may.venue_distributor import DistributorConfigError
from tests.test_unit.may.venue_distributor.distributor_checks import build_distributor


class _Venue:
    def __init__(self, name, coordinates=None, capacity=10):
        self.name = name
        self.coordinates = coordinates
        self.properties = {"capacity": capacity}


def _write(tmp_path, config):
    path = tmp_path / "distributor.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


# --- #8: distributor_type ---------------------------------------------------------


def test_error_lists_every_dispatched_type(tmp_path):
    """Six, counting the `single_venue` default that reaching deliberately is fine."""
    path = _write(tmp_path, {"distributor_type": "nonesuch", "venue_type": "company"})

    with pytest.raises(ValueError) as excinfo:
        from_config(str(path))

    assert len(DISTRIBUTOR_TYPES) == 6
    for name in DISTRIBUTOR_TYPES:
        assert name in str(excinfo.value)


def test_absent_distributor_type_still_means_single_venue(tmp_path):
    path = _write(tmp_path, {"venue_type": "company"})

    assert type(from_config(str(path))) is VenueDistributor


# --- #12: allocation.strategy -----------------------------------------------------


def _selector(strategy):
    d = build_distributor({
        "venue_type": "company",
        "allocation": {"strategy": strategy},
    })
    return d.allocation


def test_unknown_allocation_strategy_is_refused_before_build():
    with pytest.raises(DistributorConfigError, match="allocation.strategy: must be one of"):
        _selector("clsest")


def test_capacity_proportional_is_rejected_here_by_name():
    """
    It is a per-cohort batch draw. Falling through to venues[0] put
    everyone in the first venue of the pool; the message says where it does work.
    """
    venues = [_Venue("A", (0.0, 0.0)), _Venue("B", (1.0, 1.0))]

    with pytest.raises(ValueError, match="capacity_proportional"):
        _selector("capacity_proportional").select_venue(
            Person(age=30, sex="m"), venues, (0.0, 0.0)
        )

    assert "capacity_proportional" not in SELECT_VENUE_STRATEGIES


@pytest.mark.parametrize("strategy", ["closest", "proportional"])
def test_distance_strategy_without_coordinates_raises(strategy):
    """Silently becoming "first venue" is the same defect as the terminal fallthrough."""
    venues = [_Venue("A"), _Venue("B")]

    with pytest.raises(ValueError, match="needs venue coordinates"):
        _selector(strategy).select_venue(Person(age=30, sex="m"), venues, (0.0, 0.0))


def test_known_strategy_still_selects():
    near, far = _Venue("near", (0.0, 0.0)), _Venue("far", (50.0, 50.0))

    chosen = _selector("closest").select_venue(
        Person(age=30, sex="m"), [far, near], (0.0, 0.0)
    )

    assert chosen is near


# --- #14: special-case allocation rules -------------------------------------------


def _special_case_build(rule):
    return build_distributor({"venue_type": "company", "special_cases": [{"name": "c", "allocation_rule": rule}]})


def test_unknown_special_case_strategy_is_refused_before_build():
    with pytest.raises(DistributorConfigError, match=r"allocation_rule.strategy: must be one of"):
        _special_case_build({"strategy": "nearest"})

    assert SPECIAL_CASE_STRATEGIES == {"closest", "random"}


def test_setting_both_strategy_and_match_by_is_refused_before_build():
    """The if/elif chain read one and dropped the other without a word."""
    with pytest.raises(DistributorConfigError, match="sets both"):
        _special_case_build({
            "strategy": "closest",
            "match_by": [{"source": "person.employer", "target": "venue.name"}],
        })


def test_unknown_match_type_is_refused_before_build():
    """
    Guarding the comparison on `match_type == 'exact'` meant any other value compared
    nothing, so every venue satisfied the criterion and the person went to the first.
    """
    with pytest.raises(DistributorConfigError, match=r"match_by\[1\].match_type: must be one of"):
        _special_case_build({"match_by": [{
            "source": "person.employer", "target": "venue.name", "match_type": "fuzzy",
        }]})


def test_exact_match_still_matches_and_rejects():
    match_by = ({"source": "person.employer", "target": "venue.name", "match_type": "exact"},)
    person = Person(age=30, sex="m")
    person.properties["employer"] = "HQ"
    manager = _special_case_build({"match_by": list(match_by)}).allocation

    assert manager._venue_matches_criteria(person, _Venue("HQ"), match_by)
    assert not manager._venue_matches_criteria(person, _Venue("Branch"), match_by)


# --- #23: fallback.strategy -------------------------------------------------------


def test_unknown_fallback_strategy_is_refused_before_build():
    with pytest.raises(DistributorConfigError, match="fallback.strategy: must be one of"):
        build_distributor({
            "venue_type": "company",
            "fallback": {"strategy": "relax_evrything"},
        })


def test_skip_is_still_a_no_op():
    d = build_distributor({
        "venue_type": "company",
        "fallback": {"strategy": "skip"},
    })
    people = [Person(age=30, sex="m")]

    assert d.allocation.handle_fallbacks(people, [], world=None) == people
    assert "skip" in FALLBACK_STRATEGIES
