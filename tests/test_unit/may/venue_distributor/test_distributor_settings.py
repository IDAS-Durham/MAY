"""
`DistributorStep.parse` gives each `BaseDistributor` type a resolved `settings` dict: every key
present, defaults filled once, so the build indexes it rather than reading the raw mapping.
"""

import pytest

from may.venue_distributor import DistributorStep, ParsedDistributor, VenueDistributor
from tests.test_unit.may.venue_distributor.distributor_checks import (
    DEFAULT_ALLOCATION,
    DEFAULT_ALLOCATION_CHOICES,
    DEFAULT_ELIGIBILITY,
    DEFAULT_FALLBACK,
    DEFAULT_IDENTITY,
    DEFAULT_RUN,
    DEFAULT_VALIDATION,
    DEFAULT_VENUE_SELECTION,
    KEY_PATH,
    UNKNOWN_GEOGRAPHY,
    build_distributor,
    filter_rule,
    keys,
    match_attribute,
    venue_settings,
    write,
)


def preflight(path):
    return DistributorStep.preflight(path, UNKNOWN_GEOGRAPHY, key_path=KEY_PATH)


def test_venue_selection_defaults_when_the_section_is_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["venue_selection"] == DEFAULT_VENUE_SELECTION


def test_single_venue_top_level_keys_default_when_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert {key: parsed.config[key] for key in DEFAULT_IDENTITY} == DEFAULT_IDENTITY


def test_single_venue_top_level_keys_as_written_are_kept(tmp_path):
    text = "venue_type: school\nactivity_map_key: primary_activity\nsubset_key: student\nactivity_type: day\n"

    parsed, _ = preflight(write(tmp_path, text))

    assert {key: parsed.config[key] for key in ("activity_map_key", "subset_key", "activity_type")} == {
        "activity_map_key": "primary_activity", "subset_key": "student", "activity_type": "day"
    }


@pytest.mark.parametrize("key", ["activity_map_key", "subset_key", "activity_type"])
def test_a_single_venue_top_level_key_that_is_not_a_name_is_a_problem(tmp_path, key):
    parsed, report = preflight(write(tmp_path, f"venue_type: school\n{key}: [a]\n"))

    assert parsed is None
    assert keys(report.problems) == [key]


SPECIAL_CASES = """venue_type: school
special_cases:
  - name: dorms
    condition:
      person_residence_type: student_dorms
      filters:
        - attribute: age
          min: 18
    allocation_rule:
      strategy: closest
  - condition:
      person_residence_type: boarding_school
    allocation_rule:
      match_by:
        - source: person.residence.name
          target: venue.name
      if_no_match: warn
"""


def test_special_cases_are_resolved(tmp_path):
    parsed, report = preflight(write(tmp_path, SPECIAL_CASES))

    assert report.problems == []
    assert parsed.config["special_cases"] == (
        {
            "name": "dorms",
            "condition": {"person_residence_type": "student_dorms", "filters": (filter_rule("age", min=18),)},
            "allocation_rule": {"strategy": "closest", "match_by": (), "if_no_match": "error"},
        },
        {
            "name": None,
            "condition": {"person_residence_type": "boarding_school", "filters": ()},
            "allocation_rule": {
                "strategy": None,
                "match_by": ({"source": "person.residence.name", "target": "venue.name", "match_type": "exact"},),
                "if_no_match": "warn",
            },
        },
    )


@pytest.mark.parametrize("criterion, key", [
    ("- target: venue.name", "source"),
    ("- source: person.residence.name", "target"),
], ids=["no_source", "no_target"])
def test_a_match_by_criterion_without_source_or_target_is_a_problem(tmp_path, criterion, key):
    text = "venue_type: school\nspecial_cases:\n  - allocation_rule:\n      match_by:\n        " + criterion + "\n"

    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"special_cases[1].allocation_rule.match_by[1].{key}"]


def test_run_settings_default_when_the_section_is_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["run"] == DEFAULT_RUN


@pytest.mark.parametrize("key", ["verbose", "use_spatial_index"])
def test_run_settings_that_are_not_true_or_false_are_a_problem(tmp_path, key):
    parsed, report = preflight(write(tmp_path, f"venue_type: school\nsettings:\n  {key}: maybe\n"))

    assert parsed is None
    assert keys(report.problems) == [f"settings.{key}"]
    assert "true or false" in report.problems[0].message


def test_run_settings_as_written_are_kept(tmp_path):
    parsed, _ = preflight(write(tmp_path, "venue_type: school\nsettings:\n  verbose: true\n  use_spatial_index: false\n"))

    assert parsed.config["run"] == {"verbose": True, "use_spatial_index": False}


def test_build_takes_run_settings_from_the_resolved_config():
    settings = venue_settings(run={"verbose": True, "use_spatial_index": False})
    parsed = ParsedDistributor(VenueDistributor, settings, "nowhere/distributor.yaml")

    distributor = DistributorStep.build(parsed)

    assert distributor.verbose is True
    assert distributor.config is settings
    assert not hasattr(distributor, "settings")


def test_batch_geo_level_defaults_to_venue_geo_level(tmp_path):
    parsed, _ = preflight(write(tmp_path, "venue_type: school\nvenue_selection:\n  venue_geo_level: MGU\n"))

    assert parsed.config["venue_selection"]["batch_geo_level"] == "MGU"


def test_search_limits_default_to_four_times_count(tmp_path):
    parsed, _ = preflight(write(tmp_path, "venue_type: school\nvenue_selection:\n  count: 3\n"))

    assert parsed.config["venue_selection"]["search_limits"] == (12,)


def test_venue_selection_as_written_is_kept(tmp_path):
    text = """venue_type: school
venue_selection:
  venue_geo_level: SGU
  batch_geo_level: MGU
  locate_person_by: properties.workplace_sgu
  count: 3
  max_distance: 2.5
  max_distance_unit: miles
  search_limits: [5, 10]
  respect_capacity: false
  consider_by: distance
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["venue_selection"] == {
        "venue_geo_level": "SGU",
        "batch_geo_level": "MGU",
        "locate_person_by": "properties.workplace_sgu",
        "count": 3,
        "max_distance": 2.5,
        "max_distance_unit": "miles",
        "search_limits": (5, 10),
        "respect_capacity": False,
        "consider_by": "distance",
    }


@pytest.mark.parametrize(
    "key, value",
    [
        ("locate_person_by", "''"),
        ("count", "many"),
        ("max_distance", "far"),
        ("max_distance_unit", "furlongs"),
        ("search_limits", "20"),
        ("search_limits", "[5, lots]"),
        ("search_limits", "[]"),
        ("respect_capacity", "maybe"),
        ("consider_by", "vibes"),
    ],
)
def test_venue_selection_values_of_the_wrong_kind_are_a_problem(tmp_path, key, value):
    parsed, report = preflight(write(tmp_path, f"venue_type: school\nvenue_selection:\n  {key}: {value}\n"))

    assert parsed is None
    assert [problem_key.split("[")[0] for problem_key in keys(report.problems)] == [f"venue_selection.{key}"]


def test_consider_by_vocabulary_is_the_distributor_types_own(tmp_path):
    text = "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym]\nvenue_selection:\n  consider_by: distance\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["venue_selection.consider_by"]


def test_build_takes_geo_levels_from_the_parsed_settings_not_the_mapping():
    settings = venue_settings(
        venue_selection={**DEFAULT_VENUE_SELECTION, "venue_geo_level": "MGU", "batch_geo_level": "SGU"}
    )
    parsed = ParsedDistributor(VenueDistributor, settings, "nowhere/distributor.yaml")

    distributor = DistributorStep.build(parsed)

    assert (distributor.venue_geo_level, distributor.batch_geo_level) == ("MGU", "SGU")


def test_allocation_defaults_when_the_section_is_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["allocation"] == DEFAULT_ALLOCATION


def test_allocation_as_written_is_kept(tmp_path):
    text = """venue_type: school
allocation:
  when_full: overflow
  track_capacity: false
  fixed_capacity: 8
  capacity_column: n_students
  capacity_handling:
    if_missing: default
    if_zero: ignore
    default_capacity: 30
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["allocation"] == {
        "when_full": "overflow",
        "track_capacity": False,
        "fixed_capacity": 8,
        "capacity_column": "n_students",
        "capacity_handling": {"if_missing": "default", "if_zero": "ignore", "default_capacity": 30},
    }


@pytest.mark.parametrize(
    "key, value",
    [
        ("when_full", "explode"),
        ("track_capacity", "maybe"),
        ("fixed_capacity", "lots"),
        ("capacity_column", "''"),
        ("capacity_handling.if_missing", "panic"),
        ("capacity_handling.if_zero", "panic"),
        ("capacity_handling.default_capacity", "2.5"),
    ],
)
@pytest.mark.parametrize(
    "distributor",
    [
        "venue_type: school",
        "distributor_type: property_matching\nmapping_key: company_id\nvenue_property: id\nactivity_name: primary_activity",
    ],
)
def test_allocation_values_of_the_wrong_kind_are_a_problem_once(tmp_path, distributor, key, value):
    section, _, leaf = key.rpartition(".")
    written = f"  {section}:\n    {leaf}: {value}\n" if section else f"  {leaf}: {value}\n"
    parsed, report = preflight(write(tmp_path, f"{distributor}\nallocation:\n{written}"))

    assert parsed is None
    assert keys(report.problems) == [f"allocation.{key}"]


def test_fallback_defaults_when_the_section_is_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["fallback"] == DEFAULT_FALLBACK


def test_fallback_as_written_is_kept(tmp_path):
    text = """venue_type: school
fallback:
  strategy: relax_distance
  relax_params:
    distance_multiplier: 1.5
    max_iterations: 4
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["fallback"] == {
        "strategy": "relax_distance",
        "relax_params": {"distance_multiplier": 1.5, "max_iterations": 4},
    }


@pytest.mark.parametrize(
    "written, key",
    [
        ("  strategy: relax_everything\n", "fallback.strategy"),
        ("  relax_params:\n    distance_multiplier: twice\n", "fallback.relax_params.distance_multiplier"),
        ("  relax_params:\n    max_iterations: 2.5\n", "fallback.relax_params.max_iterations"),
        ("  relax_params: 3\n", "fallback.relax_params"),
    ],
)
def test_fallback_values_of_the_wrong_kind_are_a_problem(tmp_path, written, key):
    parsed, report = preflight(write(tmp_path, f"venue_type: school\nfallback:\n{written}"))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_fallback_follows_the_parsed_strategy_not_the_mapping(monkeypatch):
    settings = venue_settings(fallback={**DEFAULT_FALLBACK, "strategy": "relax_capacity"})
    parsed = ParsedDistributor(VenueDistributor, settings, "nowhere/distributor.yaml")
    distributor = DistributorStep.build(parsed)
    retried = []
    monkeypatch.setattr(
        distributor.allocation, "allocate_individual", lambda people, venues, **_: retried.extend(people) or []
    )

    distributor.allocation.handle_fallbacks(["someone"], [], world=None)

    assert retried == ["someone"]


class FullVenue:
    """A venue whose one place is taken."""


def full_venue_distributor(fallback_strategy, eligibility=None):
    distributor = build_distributor(
        {
            "venue_type": "school",
            "allocation": {"fixed_capacity": 1},
            "fallback": {"strategy": fallback_strategy},
            "eligibility": eligibility or {},
        }
    )
    venue = FullVenue()
    distributor._increment_venue_count(venue)
    return distributor, venue


def test_relaxing_capacity_makes_full_venues_candidates_for_the_retry(monkeypatch):
    distributor, venue = full_venue_distributor("relax_capacity")
    candidates_during_retry = []

    def retry(people, venues, allocation=None, **_):
        candidates_during_retry.extend(distributor._filter_venues_by_capacity(venues, allocation))
        return people

    monkeypatch.setattr(distributor.allocation, "allocate_individual", retry)

    distributor.allocation.handle_fallbacks(["someone"], [venue], world=None)

    assert candidates_during_retry == [venue]
    assert distributor._filter_venues_by_capacity([venue]) == []


@pytest.mark.parametrize("strategy", ["relax_capacity", "relax_distance"])
def test_a_relaxed_retry_leaves_the_parsed_settings_in_place(monkeypatch, strategy):
    distributor, venue = full_venue_distributor(strategy)
    parsed_settings = distributor.config
    settings_during_retry = []

    def retry(people, venues, **_):
        settings_during_retry.append(distributor.config)
        return people

    monkeypatch.setattr(distributor.allocation, "allocate_individual", retry)

    distributor.allocation.handle_fallbacks(["someone"], [venue], world=None)

    assert settings_during_retry
    assert all(settings is parsed_settings for settings in settings_during_retry)


class Pupil:
    def __init__(self):
        self.id = 1
        self.activity_map = {}


def test_an_overflowing_priority_group_has_full_venues_as_candidates(monkeypatch):
    distributor, venue = full_venue_distributor(
        "skip", eligibility={"priority_allocation": {"enabled": True, "groups": [{"name": "first", "allow_overflow": True}]}}
    )
    parsed_settings = distributor.config
    candidates_during_group = []
    settings_during_group = []

    def allocate_group(people, venues, allocation=None, **_):
        candidates_during_group.extend(distributor._filter_venues_by_capacity(venues, allocation))
        settings_during_group.append(distributor.config)
        return []

    monkeypatch.setattr(distributor.allocation, "allocate_group", allocate_group)

    distributor._handle_priority_allocation([Pupil()], [venue])

    assert candidates_during_group == [venue]
    assert settings_during_group == [parsed_settings] and settings_during_group[0] is parsed_settings
    assert distributor._filter_venues_by_capacity([venue]) == []


def test_relaxing_distance_widens_each_retry_by_the_parsed_multiplier(monkeypatch):
    distributor = build_distributor(
        {
            "venue_type": "school",
            "venue_selection": {"count": 5, "max_distance": 10},
            "fallback": {"strategy": "relax_distance", "relax_params": {"distance_multiplier": 2, "max_iterations": 3}},
        }
    )
    selections_tried = []

    def retry(people, venues, venue_selection=None, **_):
        selections_tried.append((venue_selection["count"], venue_selection["max_distance"]))
        return people

    monkeypatch.setattr(distributor.allocation, "allocate_individual", retry)

    distributor.allocation.handle_fallbacks(["someone"], [], world=None)

    assert selections_tried == [(10, 20), (20, 40), (40, 80)]


def test_single_venue_allocation_choices_default_when_the_section_is_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["allocation_choices"] == DEFAULT_ALLOCATION_CHOICES


def test_single_venue_allocation_choices_as_written_are_kept(tmp_path):
    text = """venue_type: school
allocation:
  strategy: capacity_proportional
  batch_by: geo_unit
  deprioritize_flag: home_schooled
  enforce_no_empty_venues: true
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["allocation_choices"] == {
        "strategy": "capacity_proportional",
        "batch_by": "geo_unit",
        "deprioritize_flag": "home_schooled",
        "enforce_no_empty_venues": True,
    }


@pytest.mark.parametrize(
    "key, value",
    [
        ("strategy", "whimsy"),
        ("batch_by", "postcode"),
        ("deprioritize_flag", "''"),
        ("enforce_no_empty_venues", "maybe"),
    ],
)
def test_single_venue_allocation_choices_of_the_wrong_kind_are_a_problem(tmp_path, key, value):
    parsed, report = preflight(write(tmp_path, f"venue_type: school\nallocation:\n  {key}: {value}\n"))

    assert parsed is None
    assert keys(report.problems) == [f"allocation.{key}"]


class VenueWithoutCoordinates:
    coordinates = None


def test_venue_choice_follows_the_parsed_strategy_not_the_mapping():
    settings = venue_settings(allocation_choices={**DEFAULT_ALLOCATION_CHOICES, "strategy": "closest"})
    parsed = ParsedDistributor(VenueDistributor, settings, "nowhere/distributor.yaml")
    distributor = DistributorStep.build(parsed)

    with pytest.raises(ValueError, match="'closest' needs venue coordinates"):
        distributor.allocation.select_venue(Pupil(), [VenueWithoutCoordinates()], (51.5, -0.1))


def test_eligibility_and_validation_default_when_the_sections_are_absent(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\n"))

    assert report.problems == []
    assert parsed.config["eligibility"] == DEFAULT_ELIGIBILITY
    assert parsed.config["validation"] == DEFAULT_VALIDATION


def test_global_filters_parse_to_filter_rules(tmp_path):
    text = """venue_type: school
eligibility:
  global_filters:
    - attribute: age
      min: 4
      max: 18.5
    - attribute: sex
      values: [female]
    - attribute: residence.type
      values: [household, 3]
      description: where they live
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["global_filters"] == (
        filter_rule("age", min=4, max=18.5),
        filter_rule("sex", type="categorical", values=("female",)),
        filter_rule("residence.type", type="categorical", values=("household", 3)),
    )


@pytest.mark.parametrize("written", ["min:", "max: null", "max: ~"], ids=["blank", "null", "tilde"])
def test_a_filter_bound_written_blank_is_one_problem_at_that_key(tmp_path, written):
    key = written.split(":")[0]
    text = f"venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      {written}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.global_filters[1].{key}"]
    assert "remove the key for no bound" in report.problems[0].message


def test_an_absent_filter_bound_is_no_bound(tmp_path):
    text = "venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      min: 18\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["global_filters"] == (filter_rule("age", min=18),)


@pytest.mark.parametrize("written", ["- attribute: age\n", "- attribute: x\n      description: anyone\n"],
                         ids=["bare", "description_only"])
def test_a_filter_with_no_condition_is_one_problem_naming_present(tmp_path, written):
    text = f"venue_type: school\neligibility:\n  global_filters:\n    {written}"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1]"]
    assert "present: true" in report.problems[0].message


@pytest.mark.parametrize("value", ["false", '"yes"', ""], ids=["false", "text", "blank"])
def test_present_other_than_true_is_one_problem(tmp_path, value):
    text = f"venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      present: {value}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1].present"]
    assert "remove the filter" in report.problems[0].message


def test_a_present_only_filter_resolves_to_type_present(tmp_path):
    text = """venue_type: school
eligibility:
  global_filters:
    - attribute: properties.workplace_mgu
      present: true
    - attribute: sector
      present: true
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["global_filters"] == (
        filter_rule("properties.workplace_mgu", type="present"),
        filter_rule("sector", type="present"),
    )


def test_present_beside_a_range_or_values_is_redundant_and_accepted(tmp_path):
    text = """venue_type: school
eligibility:
  global_filters:
    - attribute: age
      min: 18
      present: true
    - attribute: sex
      values: [female]
      present: true
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["global_filters"] == (
        filter_rule("age", min=18),
        filter_rule("sex", type="categorical", values=("female",)),
    )


def test_a_filter_mixing_a_range_with_values_is_one_problem(tmp_path):
    text = "venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      min: 18\n      values: [1]\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1]"]
    assert "min/max" in report.problems[0].message and "values" in report.problems[0].message


@pytest.mark.parametrize(
    "written, key, message",
    [
        ("type: categorical\n      values: [a]", "type", "the condition sets how values compare"),
        ("value: female", "value", "write values: [female]"),
        ("min: 1\n      operator: '=='", "operator", "not a known key"),
        ("valuse: [a]", "valuse", "did you mean values?"),
    ],
    ids=["leftover_type", "leftover_value", "unknown", "misspelt"],
)
def test_a_filter_key_that_is_not_known_is_one_problem_at_it(tmp_path, written, key, message):
    text = f"venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      {written}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.global_filters[1].{key}"]
    assert message in report.problems[0].message


class Home:
    def __init__(self, kind):
        self.type = kind


class Resident:
    def __init__(self, person_id, home_kind):
        self.id = person_id
        self.residence = Home(home_kind)
        self.activity_map = {}


def test_a_filter_reads_its_attribute_path_from_each_person():
    distributor = build_distributor(
        {
            "venue_type": "school",
            "eligibility": {
                "global_filters": [{"attribute": "residence.type", "values": ["household"]}]
            },
        }
    )

    eligible = distributor.allocation.apply_global_filters([Resident(1, "household"), Resident(2, "care_home")])

    assert [person.id for person in eligible] == [1]


@pytest.mark.parametrize(
    "key, value",
    [
        ("min", "young"),
        ("max", "[1]"),
        ("value", "[a, b]"),
        ("values", "female"),
        ("values", "[{a: 1}]"),
        ("value", ""),
        ("value", "null"),
        ("values", "~"),
        ("values", "[]"),
    ],
)
def test_filter_values_of_the_wrong_kind_are_a_problem(tmp_path, key, value):
    text = f"venue_type: school\neligibility:\n  global_filters:\n    - attribute: age\n      {key}: {value}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert [problem_key.split("[")[0] for problem_key in keys(report.problems)] == ["eligibility.global_filters"]
    assert keys(report.problems)[0].startswith(f"eligibility.global_filters[1].{key}")


def test_match_attributes_parse_with_their_venue_rules(tmp_path):
    text = """venue_type: school
eligibility:
  attributes:
    - name: age
      type: numerical
      venue_constraints:
        min_column: StatutoryLowAge
        max_column: StatutoryHighAge
    - name: sex
      type: categorical
      venue_column: Gender
      case_sensitive: true
      matching_rules:
        Mixed: [male, female]
        "": [male, female]
        2: [2]
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    age, sex = parsed.config["eligibility"]["attributes"]
    assert age == match_attribute(
        "age", "numerical", venue_constraints={"min_column": "StatutoryLowAge", "max_column": "StatutoryHighAge"}
    )
    assert sex == match_attribute(
        "sex",
        "categorical",
        venue_column="Gender",
        case_sensitive=True,
        matching_rules={"Mixed": ("male", "female"), "": ("male", "female"), "2": ("2",)},
    )


def match_rules_preflight(tmp_path, rules, case_sensitive=False):
    text = (
        "venue_type: school\neligibility:\n  attributes:\n    - name: sex\n      type: categorical\n"
        f"      venue_column: Gender\n      case_sensitive: {str(case_sensitive).lower()}\n      matching_rules:\n"
        + "".join(f"        {rule}\n" for rule in rules)
    )
    return preflight(write(tmp_path, text))


def parsed_rules(parsed):
    return parsed.config["eligibility"]["attributes"][0]["matching_rules"]


@pytest.mark.parametrize("case_sensitive", [True, False])
@pytest.mark.parametrize("rule", ["2: ['2']", '"2": [2]', '"2.0": ["2.0"]'])
def test_matching_rules_read_whole_numbers_as_text(tmp_path, rule, case_sensitive):
    parsed, report = match_rules_preflight(tmp_path, [rule], case_sensitive)

    assert report.problems == []
    assert parsed_rules(parsed) == {"2": ("2",)}


@pytest.mark.parametrize("case_sensitive, expected", [(False, {"boys": ("male",)}), (True, {"Boys": ("Male",)})])
def test_matching_rules_are_lowercased_unless_case_sensitive(tmp_path, case_sensitive, expected):
    parsed, report = match_rules_preflight(tmp_path, ["Boys: [Male]"], case_sensitive)

    assert report.problems == []
    assert parsed_rules(parsed) == expected


def test_matching_rules_accept_empty_text_venue_and_person_values(tmp_path):
    parsed, report = match_rules_preflight(tmp_path, ['"": [""]'])

    assert report.problems == []
    assert parsed_rules(parsed) == {"": ("",)}


@pytest.mark.parametrize("written, path", [("2.5", "2.5"), ("true", "True"), ("null", "None")])
def test_matching_rule_keys_not_text_are_a_problem_with_the_quoting_hint(tmp_path, written, path):
    parsed, report = match_rules_preflight(tmp_path, [f"{written}: [a]"])

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.attributes[1].matching_rules.{path}"]
    assert report.problems[0].message.endswith("put it in quotes to use it as text")


@pytest.mark.parametrize(
    "rules, case_sensitive, later, earlier",
    [
        (["Boys: [male]", "boys: [male]"], False, "boys", "Boys"),
        (["2: ['2']", '"2": ["2"]'], True, "2", "2"),
        (['"2": ["2"]', '"2.0": ["2"]'], True, "2.0", "2"),
    ],
)
def test_matching_rule_keys_the_same_once_read_are_one_problem(tmp_path, rules, case_sensitive, later, earlier):
    parsed, report = match_rules_preflight(tmp_path, rules, case_sensitive)

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.attributes[1].matching_rules.{later}"]
    assert repr(earlier) in report.problems[0].message


def test_a_match_attribute_defaults_to_case_insensitive(tmp_path):
    text = (
        "venue_type: school\neligibility:\n  attributes:\n    - name: sex\n      type: categorical\n"
        "      venue_column: Gender\n      matching_rules:\n        Boys: [Male]\n"
    )
    parsed, _ = preflight(write(tmp_path, text))

    assert parsed.config["eligibility"]["attributes"] == (
        match_attribute("sex", "categorical", venue_column="Gender", matching_rules={"boys": ("male",)}),
    )


@pytest.mark.parametrize("written", ["", "      matching_rules: {}\n"], ids=["absent", "empty"])
def test_a_categorical_match_attribute_without_matching_rules_is_a_problem(tmp_path, written):
    text = (
        "venue_type: school\neligibility:\n  attributes:\n    - name: sex\n      type: categorical\n"
        "      venue_column: Gender\n" + written
    )
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.attributes[1].matching_rules"]


def test_a_categorical_match_attribute_without_venue_column_is_a_problem(tmp_path):
    text = (
        "venue_type: school\neligibility:\n  attributes:\n    - name: sex\n      type: categorical\n"
        "      matching_rules:\n        Boys: [Male]\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.attributes[1].venue_column"]


def test_a_numerical_match_attribute_needs_no_venue_column(tmp_path):
    text = "venue_type: school\neligibility:\n  attributes:\n    - name: age\n      type: numerical\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["attributes"] == (match_attribute("age", "numerical"),)


@pytest.mark.parametrize(
    "written, key",
    [
        ("      venue_column: ''\n", "venue_column"),
        ("      case_sensitive: maybe\n", "case_sensitive"),
        ("      matching_rules: [male]\n", "matching_rules"),
        ("      matching_rules:\n        Boys: male\n", "matching_rules.Boys"),
        ("      venue_constraints: Low\n", "venue_constraints"),
        ("      venue_constraints:\n        min_column: ''\n", "venue_constraints.min_column"),
    ],
)
def test_match_attribute_values_of_the_wrong_kind_are_a_problem(tmp_path, written, key):
    venue_column = "" if "venue_column" in written else "      venue_column: Gender\n"
    matching_rules = "" if "matching_rules" in written else "      matching_rules:\n        Boys: [Male]\n"
    text = (
        "venue_type: school\neligibility:\n  attributes:\n    - name: sex\n      type: categorical\n"
        + venue_column
        + matching_rules
        + written
    )
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.attributes[1].{key}"]


def test_household_exclusions_are_kept(tmp_path):
    text = "venue_type: school\neligibility:\n  exclude:\n    households:\n      original_pattern: '0 >=0 0 0'\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["eligibility"]["exclude"] == {"households": {"original_pattern": "0 >=0 0 0"}}


@pytest.mark.parametrize(
    "written, key",
    [
        ("    people:\n      age: 3\n", "eligibility.exclude.people"),
        ("    households: original_pattern\n", "eligibility.exclude.households"),
        ("    households:\n      original_pattern: [a]\n", "eligibility.exclude.households.original_pattern"),
        ("    households:\n      original_pattern:\n", "eligibility.exclude.households.original_pattern"),
        ("    households:\n      original_pattern: null\n", "eligibility.exclude.households.original_pattern"),
    ],
)
def test_exclusions_other_than_household_properties_are_a_problem(tmp_path, written, key):
    parsed, report = preflight(write(tmp_path, "venue_type: school\neligibility:\n  exclude:\n" + written))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_require_unassigned_that_is_not_true_or_false_is_a_problem(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\neligibility:\n  require_unassigned: maybe\n"))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.require_unassigned"]


def test_priority_allocation_as_written_is_kept(tmp_path):
    text = """venue_type: school
eligibility:
  require_unassigned: false
  priority_allocation:
    enabled: true
    priority_order: age_desc
    groups:
      - name: sixth_form
        priority: 2
        allow_overflow: true
        search_limits: [10, 40]
        filters:
          - attribute: age
            min: 16
      - filters: []
"""
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    eligibility = parsed.config["eligibility"]
    assert eligibility["require_unassigned"] is False
    assert eligibility["priority_allocation"] == {
        "enabled": True,
        "priority_order": "age_desc",
        "groups": (
            {
                "name": "sixth_form",
                "priority": 2,
                "allow_overflow": True,
                "search_limits": (10, 40),
                "filters": (filter_rule("age", min=16),),
                "probability_config": None,
            },
            {
                "name": "unnamed",
                "priority": 999,
                "allow_overflow": False,
                "search_limits": None,
                "filters": (),
                "probability_config": None,
            },
        ),
    }


@pytest.mark.parametrize(
    "written, key",
    [
        ("    enabled: maybe\n", "enabled"),
        ("    priority_order: oldest\n", "priority_order"),
        ("    groups:\n      - name: ''\n", "groups[1].name"),
        ("    groups:\n      - priority: first\n", "groups[1].priority"),
        ("    groups:\n      - allow_overflow: maybe\n", "groups[1].allow_overflow"),
        ("    groups:\n      - search_limits: 10\n", "groups[1].search_limits"),
    ],
)
def test_priority_allocation_values_of_the_wrong_kind_are_a_problem(tmp_path, written, key):
    text = "venue_type: school\neligibility:\n  priority_allocation:\n" + written
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.priority_allocation.{key}"]


def test_a_priority_groups_probability_config_is_kept_as_written(tmp_path):
    text = "venue_type: school\neligibility:\n  priority_allocation:\n    groups:\n      - probability_config: 0.25\n"
    parsed, _ = preflight(write(tmp_path, text))

    assert parsed.config["eligibility"]["priority_allocation"]["groups"][0]["probability_config"] == 0.25


def test_required_person_attributes_are_kept(tmp_path):
    text = "venue_type: school\nvalidation:\n  required_person_attributes: [age, properties.work_sector]\n"
    parsed, _ = preflight(write(tmp_path, text))

    assert parsed.config["validation"] == {"required_person_attributes": ("age", "properties.work_sector")}


def test_required_person_attributes_that_are_not_a_list_of_names_are_a_problem(tmp_path):
    parsed, report = preflight(write(tmp_path, "venue_type: school\nvalidation:\n  required_person_attributes: age\n"))

    assert parsed is None
    assert keys(report.problems) == ["validation.required_person_attributes"]


def test_visitor_filters_parse_into_resident_linked_settings(tmp_path):
    text = (
        "distributor_type: resident_linked\ntarget_venue_type: care_home\n"
        "visitor_eligibility:\n  global_filters:\n    - attribute: age\n      min: 18\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["visitor_filters"] == (filter_rule("age", min=18),)


class Person:
    def __init__(self, person_id, age):
        self.id = person_id
        self.age = age
        self.sex = "female"
        self.residence = None
        self.activity_map = {}


def test_global_filters_select_people_by_the_parsed_rules_not_the_mapping():
    distributor = build_distributor(
        {"venue_type": "school", "eligibility": {"global_filters": [{"attribute": "age", "min": 5, "max": 10}]}}
    )
    distributor.config["eligibility"] = {}

    eligible = distributor.allocation.apply_global_filters([Person(1, 4), Person(2, 7), Person(3, 11)])

    assert [person.id for person in eligible] == [2]


def test_filters_are_not_pre_processed_at_build():
    from may.venue_distributor.base_distributor import BaseDistributor

    assert not hasattr(BaseDistributor, "_pre_process_filters")


def test_multi_venue_strategy_parses_into_multi_venue_settings(tmp_path):
    text = (
        "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym]\n"
        "venue_selection:\n  consider_by: geo_unit\nallocation:\n  strategy: closest_balanced\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["selection_strategy"] == "closest_balanced"


def test_multi_venue_strategy_is_none_when_absent(tmp_path):
    text = "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym]\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["selection_strategy"] is None


def test_distributors_index_their_resolved_config_and_hold_no_raw_mapping():
    """Every key of a resolved config is present, so a `.get` on it or a raw mapping is a leftover."""
    import re
    from pathlib import Path

    import may.venue_distributor as package

    raw_read = re.compile(r"\bconfig\.get\(|config_mapping")
    found = [
        f"{path.name}:{line_number}: {line.strip()}"
        for path in sorted(Path(package.__file__).parent.glob("*.py"))
        for line_number, line in enumerate(path.read_text().splitlines(), start=1)
        if raw_read.search(line)
    ]

    assert found == []


PROPERTY_MATCHING = "distributor_type: property_matching\nmapping_key: HID\nvenue_property: HID\nactivity_name: residence\n"


def own_keys(settings, *names):
    return {name: settings[name] for name in names}


def test_property_matching_keys_resolve_with_defaults(tmp_path):
    parsed, report = preflight(write(tmp_path, PROPERTY_MATCHING))

    assert report.problems == []
    assert own_keys(
        parsed.config, "target_venue_type", "mapping_key", "venue_property", "activity_name", "subset_key",
        "activity_type",
    ) == {
        "target_venue_type": ("household",),
        "mapping_key": "HID",
        "venue_property": "HID",
        "activity_name": "residence",
        "subset_key": "resident",
        "activity_type": None,
    }


@pytest.mark.parametrize("written, resolved", [
    ("prison", ("prison",)),
    ("[household, prison]", ("household", "prison")),
], ids=["single", "list"])
def test_property_matching_target_venue_type_is_always_a_list(tmp_path, written, resolved):
    parsed, _ = preflight(write(tmp_path, PROPERTY_MATCHING + f"target_venue_type: {written}\n"))

    assert parsed.config["target_venue_type"] == resolved


@pytest.mark.parametrize("key", ["subset_key", "activity_type"])
def test_property_matching_subset_key_and_activity_type_must_be_names(tmp_path, key):
    parsed, report = preflight(write(tmp_path, PROPERTY_MATCHING + f"{key}: [resident]\n"))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_property_matching_builds_without_the_raw_mapping(tmp_path):
    text = PROPERTY_MATCHING + "target_venue_type: prison\nsubset_key: inmate\nactivity_type: residence\n"
    parsed, _ = preflight(write(tmp_path, text))

    distributor = DistributorStep.build(parsed)

    assert (
        distributor.target_venue_types, distributor.mapping_key, distributor.venue_property,
        distributor.activity_name, distributor.subset_key, distributor.activity_type_override,
    ) == (["prison"], "HID", "HID", "residence", "inmate", "residence")


RESIDENT_LINKED = "distributor_type: resident_linked\n"
RESIDENT_LINKED_KEYS = (
    "target_venue_type", "resident_subset", "activity_map_key", "link_level", "multiplier", "geography_level",
    "subset_key",
)


def test_resident_linked_keys_resolve_with_defaults(tmp_path):
    parsed, report = preflight(write(tmp_path, RESIDENT_LINKED))

    assert report.problems == []
    assert own_keys(parsed.config, *RESIDENT_LINKED_KEYS) == {
        "target_venue_type": "care_home",
        "resident_subset": "resident",
        "activity_map_key": "leisure",
        "link_level": "household",
        "multiplier": 1,
        "geography_level": None,
        "subset_key": "visitor",
    }


def test_resident_linked_geography_level_defaults_to_the_batch_level(tmp_path):
    text = RESIDENT_LINKED + "venue_selection:\n  venue_geo_level: SGU\n  batch_geo_level: MGU\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["geography_level"] == "MGU"


@pytest.mark.parametrize("key", ["resident_subset", "activity_map_key", "subset_key"])
def test_resident_linked_names_must_be_names(tmp_path, key):
    parsed, report = preflight(write(tmp_path, RESIDENT_LINKED + f"{key}: [visitor]\n"))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_resident_linked_builds_without_the_raw_mapping(tmp_path):
    text = RESIDENT_LINKED + (
        "target_venue_type: hospice\nresident_subset: patient\nactivity_map_key: visits\nlink_level: person\n"
        "multiplier: 2\ngeography_level: MGU\nsubset_key: guest\n"
    )
    parsed, _ = preflight(write(tmp_path, text))

    distributor = DistributorStep.build(parsed)

    assert (
        distributor.target_venue_type, distributor.resident_subset, distributor.activity_map_key,
        distributor.link_level, distributor.multiplier, distributor.geography_level, distributor.visitor_subset,
    ) == ("hospice", "patient", "visits", "person", 2, "MGU", "guest")


SOCIAL_CONTACT_VISIT = "distributor_type: social_contact_visit\n"
SOCIAL_CONTACT_VISIT_KEYS = (
    "activity_map_key", "activity_type", "source_property_key", "subset_key", "max_contacts", "global_filters",
)


def test_social_contact_visit_keys_resolve_with_defaults(tmp_path):
    parsed, report = preflight(write(tmp_path, SOCIAL_CONTACT_VISIT))

    assert report.problems == []
    assert own_keys(parsed.config, *SOCIAL_CONTACT_VISIT_KEYS) == {
        "activity_map_key": "visit_social_contact",
        "activity_type": "household",
        "source_property_key": "social_contacts",
        "subset_key": "visitor",
        "max_contacts": None,
        "global_filters": (),
    }


def test_social_contact_visit_filters_use_the_shared_rule_shape(tmp_path):
    text = SOCIAL_CONTACT_VISIT + (
        "eligibility:\n  global_filters:\n"
        "    - {attribute: age, min: 16}\n"
        "    - {attribute: properties.status, values: [employed]}\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["global_filters"] == (
        filter_rule("age", min=16),
        filter_rule("properties.status", type="categorical", values=("employed",)),
    )


@pytest.mark.parametrize("condition, written", [
    ("min", "old"), ("max", "[60]"), ("values", "employed"),
])
def test_social_contact_visit_filter_conditions_of_the_wrong_kind_are_a_problem(tmp_path, condition, written):
    text = SOCIAL_CONTACT_VISIT + f"eligibility:\n  global_filters:\n    - {{attribute: age, {condition}: {written}}}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"eligibility.global_filters[1].{condition}"]


@pytest.mark.parametrize("written", ["", "null", "~"], ids=["empty", "null", "tilde"])
def test_social_contact_visit_blank_filter_values_are_one_problem(tmp_path, written):
    text = SOCIAL_CONTACT_VISIT + f"eligibility:\n  global_filters:\n    - {{attribute: age, values: {written}}}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1].values"]
    assert "remove the key to apply no filter" in report.problems[0].message


def test_social_contact_visit_filter_values_must_each_be_one_value(tmp_path):
    text = SOCIAL_CONTACT_VISIT + "eligibility:\n  global_filters:\n    - {attribute: age, values: [{a: 1}]}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1].values[1]"]


def test_social_contact_visit_empty_filter_values_are_one_problem(tmp_path):
    text = SOCIAL_CONTACT_VISIT + "eligibility:\n  global_filters:\n    - {attribute: age, values: []}\n"
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == ["eligibility.global_filters[1].values"]
    assert "lists no values" in report.problems[0].message


def test_social_contact_visit_builds_without_the_raw_mapping(tmp_path):
    text = SOCIAL_CONTACT_VISIT + (
        "activity_map_key: visits\nactivity_type: care_home\nsource:\n  property_key: friends\n"
        "subset_key: guest\nmax_contacts: 3\neligibility:\n  global_filters:\n    - {attribute: age, min: 16}\n"
    )
    parsed, _ = preflight(write(tmp_path, text))

    distributor = DistributorStep.build(parsed)

    assert (
        distributor.activity_map_key, distributor.activity_type, distributor.source_property_key,
        distributor.subset_key, distributor.max_contacts, distributor.global_filters,
    ) == ("visits", "care_home", "friends", "guest", 3, parsed.config["global_filters"])


def _visitor_and_world(**visitor_attributes):
    """A visitor with one contact who lives in a household, and a world holding both."""
    from types import SimpleNamespace

    contact = SimpleNamespace(id=2, activity_map={"residence": {"household": [object()]}})
    visitor_properties = {"social_contacts": [2], **visitor_attributes.pop("properties", {})}
    visitor = SimpleNamespace(id=1, properties=visitor_properties, activities=[], activity_map={}, **visitor_attributes)
    visitor.add_activity = visitor.activities.append
    people = {1: visitor, 2: contact}
    population = SimpleNamespace(get_all_people=lambda: [visitor], get_person=people.get)
    return visitor, SimpleNamespace(population=population)


@pytest.mark.parametrize("rule, visitor_attributes, eligible", [
    (filter_rule("age", min=16), {"age": 15}, False),
    (filter_rule("age", min=16), {"age": 16}, True),
    (filter_rule("age", max=60), {"age": 61}, False),
    (filter_rule("sex", type="categorical", values=("female",)), {"sex": "male"}, False),
    (filter_rule("sex", type="categorical", values=("female",)), {"sex": "female"}, True),
    (filter_rule("properties.status", type="categorical", values=("employed",)),
     {"properties": {"status": "employed"}}, True),
    (filter_rule("age", max=60), {}, False),
    (filter_rule("properties.income", max=100), {}, False),
    (filter_rule("properties.status", type="categorical", values=("employed",)), {}, False),
], ids=["below_min", "at_min", "above_max", "value_differs", "in_values", "property_in_values",
        "missing_built_in", "missing_property_numerical", "missing_property_categorical"])
def test_social_contact_visit_eligibility_follows_the_shared_person_filter(tmp_path, rule, visitor_attributes, eligible):
    parsed, _ = preflight(write(tmp_path, SOCIAL_CONTACT_VISIT))
    settings = {**parsed.config, "global_filters": (rule,)}
    distributor = DistributorStep.build(ParsedDistributor(parsed.distributor_class, settings, None))
    visitor, world = _visitor_and_world(**visitor_attributes)

    distributor.allocate(world)

    assert ("visit_social_contact" in visitor.activity_map) is eligible


MULTI_VENUE = "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym, pub]\n"


def test_multi_venue_keys_resolve_with_defaults(tmp_path):
    parsed, report = preflight(write(tmp_path, MULTI_VENUE))

    assert report.problems == []
    assert own_keys(parsed.config, "activity_map_key", "subset_key", "venue_types", "venue_type_config") == {
        "activity_map_key": "leisure",
        "subset_key": "default",
        "venue_types": ("gym", "pub"),
        "venue_type_config": {
            "gym": {"count": 5, "participation_filter": None},
            "pub": {"count": 5, "participation_filter": None},
        },
    }


def test_multi_venue_count_override_is_kept_per_venue_type(tmp_path):
    text = MULTI_VENUE + "venue_selection:\n  count: 2\nvenue_type_config:\n  pub:\n    count: 7\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert {venue_type: config["count"] for venue_type, config in parsed.config["venue_type_config"].items()} == {
        "gym": 2, "pub": 7,
    }


@pytest.mark.parametrize("written, key", [
    ("subset_key: [default]\n", "subset_key"),
    ("venue_type_config:\n  pub:\n    count: many\n", "venue_type_config.pub.count"),
])
def test_multi_venue_values_of_the_wrong_kind_are_a_problem(tmp_path, written, key):
    parsed, report = preflight(write(tmp_path, MULTI_VENUE + written))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_multi_venue_participation_filter_resolves_every_key(tmp_path):
    (tmp_path / "gym.csv").write_text("")
    text = MULTI_VENUE + (
        "venue_type_config:\n  gym:\n    participation_filter:\n"
        f"      data_file: {tmp_path / 'gym.csv'}\n"
        "      probability_column:\n        column_template: 'pct_{value}'\n        person_attribute: sex\n"
        "      row_filters:\n        - {csv_column: age_band, person_attribute: age, match_type: age_range}\n"
        "        - {csv_column: region, person_attribute: properties.region}\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert parsed.config["venue_type_config"]["gym"]["participation_filter"] == {
        "data_file": [str(tmp_path / "gym.csv")],
        "probability_column": {"column_template": "pct_{value}", "column_name": None, "person_attribute": "sex"},
        "row_filters": (
            {"csv_column": "age_band", "person_attribute": "age", "match_type": "age_range"},
            {"csv_column": "region", "person_attribute": "properties.region", "match_type": "exact"},
        ),
    }


@pytest.mark.parametrize("row_filter, key", [
    ("{person_attribute: age}", "csv_column"),
    ("{csv_column: age_band}", "person_attribute"),
])
def test_multi_venue_row_filter_needs_its_column_and_attribute(tmp_path, row_filter, key):
    (tmp_path / "gym.csv").write_text("")
    text = MULTI_VENUE + (
        "venue_type_config:\n  gym:\n    participation_filter:\n"
        f"      data_file: {tmp_path / 'gym.csv'}\n"
        "      probability_column:\n        column_name: rate\n"
        f"      row_filters:\n        - {row_filter}\n"
    )
    parsed, report = preflight(write(tmp_path, text))

    assert parsed is None
    assert keys(report.problems) == [f"venue_type_config.gym.participation_filter.row_filters[1].{key}"]


def test_multi_venue_builds_without_the_raw_mapping(tmp_path):
    (tmp_path / "gym.csv").write_text("age_band,rate\n16-24,0.5\n")
    text = MULTI_VENUE + "subset_key: member\nvenue_type_config:\n  pub:\n    count: 7\n" + (
        "  gym:\n    participation_filter:\n"
        f"      data_file: {tmp_path / 'gym.csv'}\n"
        "      probability_column:\n        column_name: rate\n"
        "      row_filters:\n        - {csv_column: age_band, person_attribute: age, match_type: age_range}\n"
    )
    parsed, report = preflight(write(tmp_path, text))
    assert report.problems == []

    distributor = DistributorStep.build(parsed)

    assert (
        distributor.activity_map_key, distributor.subset_key, distributor.venue_types,
        distributor._get_venue_count_for_type("gym"), distributor._get_venue_count_for_type("pub"),
        distributor.participation_data["gym"]["lookup_index"],
    ) == ("leisure", "member", ("gym", "pub"), 5, 7, {("16-24",): 0.5})


ROUTE = "distributor_type: route\norigin_source:\n  level: MGU\n"
ROUTE_KEYS = (
    "activity_map_key", "leg_venue_type", "leg_subset_key", "leg_metadata", "origin_source", "destination_source",
    "class_source", "class_filter", "class_map", "on_miss_set", "require_properties", "pool_rule", "catchment",
    "legs_table",
)
POOL_RULE = "pool_rule:\n  speed_kmh: 30\n  min_duration_min: 5\n  max_duration_min: 60\n"


def route_with_legs_table(tmp_path, text=ROUTE):
    (tmp_path / "legs.csv").write_text("")
    return text + f"legs_table: {tmp_path / 'legs.csv'}\n"


def test_route_keys_resolve_with_defaults(tmp_path):
    parsed, report = preflight(write(tmp_path, route_with_legs_table(tmp_path)))

    assert report.problems == []
    assert own_keys(parsed.config, *ROUTE_KEYS) == {
        "activity_map_key": "commute",
        "leg_venue_type": "transport_line",
        "leg_subset_key": "rider",
        "leg_metadata": {},
        "origin_source": {"type": "ancestor", "from": "geographical_unit", "level": "MGU"},
        "destination_source": None,
        "class_source": "properties.commute_mode",
        "class_filter": None,
        "class_map": {},
        "on_miss_set": {},
        "require_properties": (),
        "pool_rule": None,
        "catchment": None,
        "legs_table": [str(tmp_path / "legs.csv")],
    }


def test_route_pool_rule_and_catchment_resolve_with_defaults(tmp_path):
    text = ROUTE + POOL_RULE + "catchment:\n  max_access_km: 3\n  access_speed_kmh: 5\n"
    parsed, report = preflight(write(tmp_path, text))

    assert report.problems == []
    assert own_keys(parsed.config, "pool_rule", "catchment", "legs_table") == {
        "pool_rule": {
            "pool_id_prefix": "pool", "corridor_level": None, "max_distance_km": None,
            "speed_kmh": 30.0, "min_duration_min": 5, "max_duration_min": 60,
        },
        "catchment": {"max_access_km": 3.0, "access_speed_kmh": 5.0},
        "legs_table": None,
    }


@pytest.mark.parametrize("written, key", [
    ("leg_subset_key: [rider]\n", "leg_subset_key"),
    ("class_filter: [bus]\n", "class_filter"),
    ("leg_metadata: [t_board_min]\n", "leg_metadata"),
    ("class_map: [bus]\n", "class_map"),
    ("on_miss:\n  set: [car_solo]\n", "on_miss.set"),
    ("require_properties: commute_mode\n", "require_properties"),
    ("destination_source:\n  level: MGU\n  from: [geographical_unit]\n", "destination_source.from"),
])
def test_route_values_of_the_wrong_kind_are_a_problem(tmp_path, written, key):
    parsed, report = preflight(write(tmp_path, route_with_legs_table(tmp_path, ROUTE + written)))

    assert parsed is None
    assert keys(report.problems) == [key]


def test_route_builds_without_the_raw_mapping(tmp_path):
    text = ROUTE + POOL_RULE + (
        "activity_map_key: school_run\nleg_venue_type: bus_line\nleg_subset_key: pupil\n"
        "leg_metadata:\n  t_board_min: board\ndestination_source:\n  type: property\n  from: properties.school\n"
        "class_source: properties.mode\nclass_filter: bus\nclass_map:\n  bus: coach\n"
        "on_miss:\n  set:\n    mode: walk\nrequire_properties: [mode]\n"
        "catchment:\n  max_access_km: 3\n  access_speed_kmh: 5\n"
    )
    parsed, report = preflight(write(tmp_path, text))
    assert report.problems == []

    distributor = DistributorStep.build(parsed)

    assert (
        distributor.activity_map_key, distributor.leg_venue_type, distributor.leg_subset_key,
        distributor.leg_metadata, distributor.origin_source, distributor.destination_source,
        distributor.class_source, distributor.class_filter, distributor.class_map, distributor.on_miss_set,
        distributor.require_properties, distributor.legs_table_paths, distributor.max_access_km,
        distributor.pool_speed_kmh, distributor.pool_min_duration, distributor.pool_max_distance_km,
    ) == (
        "school_run", "bus_line", "pupil", {"t_board_min": "board"},
        {"type": "ancestor", "from": "geographical_unit", "level": "MGU"},
        {"type": "property", "from": "properties.school", "level": None},
        "properties.mode", "bus", {"bus": "coach"}, {"mode": "walk"}, ("mode",), None, 3.0, 30.0, 5, None,
    )
