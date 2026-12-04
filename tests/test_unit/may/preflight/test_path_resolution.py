"""Roots and config files: a relative path is relative to the YAML file it is written in."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from may.attribute_assignment import AttributeAssignmentConfig
from may.attribute_assignment.data_sources import DataSourceManager
from may.geography.geography import Geography
from may.geography.venue_manager import VenueManager
from may.population.population import PopulationManager
from may.preflight.config_reader import ConfigReader
from may.preflight.context import ConfigContext
from may.preflight.preflight_coordinator import check_world_config
from may.preflight.report import PreflightReport
from may.preflight.roots import Roots
from may.residence.household_distributor import parse_households
from may.residence.relationship_rules import RelationshipRulesValidator
from may.relationships.romantic_relationships.romantic_distributor import RomanticDistributor
from may.serialization.world_serializer import WorldSerializer
from may.utils import path_resolver
from may.timeline import Timeline
from may.venue_distributor import DistributorStep
from tests.test_unit.may.config_contexts import geography_context

PREFLIGHT_DATA = Path(__file__).parents[3] / "test_data" / "preflight"
CONSTANT_ATTRIBUTE = PREFLIGHT_DATA / "constant_attribute.yaml"
EMPTY_VENUES = PREFLIGHT_DATA / "empty_venues.yaml"
HOUSEHOLD_CONFIG = (
    "categories:\n"
    "  - {name: Adults, symbol: A, attribute: age, type: numerical, numerical: {min: 18, max: null}}\n"
    "demotion:\n  enabled: true\n  max_attempts: 10\n  min_household_size: 1\n"
)


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def world_folder(tmp_path, monkeypatch):
    """The world config's folder; the working dir is elsewhere."""
    folder = tmp_path / "world"
    folder.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return folder


def clean_config():
    """Every block passes with no finding."""
    return {
        "geography": {"levels": ["SGU", "MGU"], "data_dir": str(PREFLIGHT_DATA), "hierarchy_file": "hierarchy.csv"},
        "population": {"type": "matrix", "data_dir": str(PREFLIGHT_DATA)},
        "venues": {"data_dir": str(PREFLIGHT_DATA), "config_file": str(EMPTY_VENUES)},
        "serialization": {"enabled": False},
        "timeline": {"enabled": True, "steps": [{"type": "attribute", "config": str(CONSTANT_ATTRIBUTE)}]},
    }


def problem_lines(report):
    return [(finding.key, finding.message) for finding in report.problems]


def test_data_root_used_but_not_set_is_a_problem_at_the_using_key(world_folder):
    config = clean_config()
    config["geography"]["data_dir"] = "${data_root}/geography"
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("geography.data_dir", "uses ${data_root}, but data_root is not set; set it in the world config")
    ]


def test_an_unknown_root_is_a_problem_at_the_using_key(world_folder):
    config = clean_config()
    config["geography"]["data_dir"] = "${data_rot}/geography"
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        (
            "geography.data_dir",
            "uses ${data_rot}, not a known root; give one of ${config_root}, ${data_root}, ${output_root}",
        )
    ]


def test_a_root_that_is_not_text_is_one_problem_at_the_root(world_folder):
    config = clean_config()
    config["data_root"] = ["data"]
    config["geography"]["data_dir"] = "${data_root}/geography"
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [("data_root", "must be text; got a list")]


def test_a_relative_root_is_relative_to_the_world_config_folder(world_folder):
    (world_folder / "data").mkdir()
    (world_folder / "data" / "hierarchy.csv").write_text((PREFLIGHT_DATA / "hierarchy.csv").read_text())
    config = clean_config()
    config["data_root"] = "data"
    config["geography"]["data_dir"] = "${data_root}"
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[Geography].data_dir == str(world_folder / "data")


@pytest.mark.parametrize(
    "output_root, expected", [(None, "output"), ("runs", "runs")], ids=["default", "relative"]
)
def test_output_root_is_in_the_world_config_folder(world_folder, output_root, expected):
    config = clean_config()
    if output_root is not None:
        config["output_root"] = output_root
    config["serialization"] = {"enabled": False, "output_dir": "${output_root}/world"}
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[WorldSerializer].output_dir == str(world_folder / expected / "world")


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
def test_relative_output_dir_is_relative_to_the_world_config(world_folder, enabled):
    (world_folder / "schema.yaml").write_text("population: {properties: [age_band]}\n")
    config = clean_config()
    config["serialization"] = {
        "enabled": enabled, "config_file": "schema.yaml", "output_dir": "out", "filename": "world.h5",
    }
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[WorldSerializer].output_dir == str(world_folder / "out")
    assert context[WorldSerializer].filename == "world.h5"


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
def test_absent_output_dir_is_the_world_config_folder(world_folder, enabled):
    (world_folder / "schema.yaml").write_text("population: {properties: [age_band]}\n")
    config = clean_config()
    config["serialization"] = {"enabled": enabled, "config_file": "schema.yaml"}
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[WorldSerializer].output_dir == str(world_folder)


def test_venue_config_file_is_relative_to_the_world_config(world_folder):
    (world_folder / "venues").mkdir()
    (world_folder / "venues" / "venues.yaml").write_text(EMPTY_VENUES.read_text())
    config = clean_config()
    config["venues"]["config_file"] = "venues/venues.yaml"
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[VenueManager].config_path == str(world_folder / "venues" / "venues.yaml")


def test_venue_config_file_is_not_looked_for_under_data_dir(world_folder):
    venue_data = world_folder / "venue_data"
    venue_data.mkdir()
    (venue_data / "venues.yaml").write_text(EMPTY_VENUES.read_text())
    config = clean_config()
    config["venues"] = {"data_dir": str(venue_data), "config_file": "venues.yaml"}
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [("venues.config_file", f"not found: {world_folder / 'venues.yaml'}")]


def test_absent_venue_config_file_defaults_to_venues_config_next_to_the_world_config(world_folder):
    config = clean_config()
    del config["venues"]["config_file"]
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("venues.config_file", f"not found: {world_folder / 'venues_config.yaml'}")
    ]


def test_a_config_file_naming_a_folder_is_a_problem(world_folder):
    (world_folder / "venues").mkdir()
    config = clean_config()
    config["venues"]["config_file"] = "venues"
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("venues.config_file", f"a folder, not a file: {world_folder / 'venues'}")
    ]


def test_serialisation_config_file_is_relative_to_the_world_config(world_folder):
    (world_folder / "schema.yaml").write_text("geography:\n  include_coordinates: true\n")
    config = clean_config()
    config["serialization"] = {"enabled": True, "config_file": "schema.yaml"}
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[WorldSerializer].schema_path == str(world_folder / "schema.yaml")


def check_households_in(world_folder, block):
    """`(result, report)` from reading `block` as the `households` block of a world config
    in `world_folder`."""
    report = PreflightReport()
    roots = Roots.for_world_config(world_folder / "config.yaml")
    reader = ConfigReader({}, "", report, roots).root_reader("households", block)
    return parse_households(reader, ConfigContext(roots=roots)), report


def test_household_files_are_relative_to_the_world_config_not_data_dir(world_folder):
    household_data = world_folder / "household_data"
    household_data.mkdir()
    (household_data / "households.csv").write_text("geo_unit\n")
    (world_folder / "households").mkdir()
    (world_folder / "households" / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    (world_folder / "households" / "rules.yaml").write_text("enabled: true\n")
    block = {
        "data_dir": str(household_data),
        "data_file": "households.csv",
        "config_file": "households/households.yaml",
        "rules_file": "households/rules.yaml",
    }
    parsed, report = check_households_in(world_folder, block)
    assert problem_lines(report) == []
    assert parsed.config_path == str(world_folder / "households" / "households.yaml")
    assert parsed.rules_path == str(world_folder / "households" / "rules.yaml")


def test_household_config_file_under_data_dir_only_is_not_found(world_folder):
    household_data = world_folder / "household_data"
    household_data.mkdir()
    (household_data / "households.csv").write_text("geo_unit\n")
    (household_data / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    block = {"data_dir": str(household_data), "data_file": "households.csv", "config_file": "households.yaml"}
    _, report = check_households_in(world_folder, block)
    assert problem_lines(report) == [
        ("households.config_file", f"not found: {world_folder / 'households.yaml'}")
    ]


def households_with_rules(world_folder, rules_text):
    """A `households` block whose rules file `households/rules.yaml` holds `rules_text`."""
    (world_folder / "households").mkdir()
    (world_folder / "households.csv").write_text("geo_unit\n")
    (world_folder / "households" / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    (world_folder / "households" / "rules.yaml").write_text(rules_text)
    return {
        "data_file": "households.csv",
        "config_file": "households/households.yaml",
        "rules_file": "households/rules.yaml",
    }


SAME_CATEGORY_RULES = (
    "enabled: true\nrules: []\n"
    "same_category_source:\n  attribute: sex\n  csv_path: data/same_sex.csv\n  geo_level: MGU\n"
    "  formula: [{column: a, weight: 1}]\n"
)


def test_same_category_csv_path_is_relative_to_its_rules_file(world_folder):
    block = households_with_rules(world_folder, SAME_CATEGORY_RULES)
    (world_folder / "households" / "data").mkdir()
    (world_folder / "households" / "data" / "same_sex.csv").write_text("geo_unit,a\n")
    parsed, report = check_households_in(world_folder, block)
    assert problem_lines(report) == []
    assert parsed.rules["same_category_source"]["csv_path"] == [
        str(world_folder / "households" / "data" / "same_sex.csv")
    ]


def test_same_category_csv_path_is_not_looked_for_in_the_working_dir(world_folder):
    block = households_with_rules(world_folder, SAME_CATEGORY_RULES)
    Path("data").mkdir()
    Path("data/same_sex.csv").write_text("geo_unit,a\n")
    _, report = check_households_in(world_folder, block)
    assert problem_lines(report) == [(
        "households.rules_file (households/rules.yaml): same_category_source.csv_path",
        f"not found: {world_folder / 'households' / 'data' / 'same_sex.csv'}",
    )]


def test_same_category_build_reads_the_parsed_paths(world_folder):
    block = households_with_rules(world_folder, SAME_CATEGORY_RULES)
    (world_folder / "households" / "data").mkdir()
    (world_folder / "households" / "data" / "same_sex.csv").write_text("geo_unit,a\nM_a,0.4\n")
    parsed, report = check_households_in(world_folder, block)
    assert problem_lines(report) == []
    validator = RelationshipRulesValidator(categories=[], config=parsed.rules)
    assert validator._same_category_sources["sex"]["by_code"] == {"M_a": 0.4}


# --- data_dir and world data files -----------------------------------------------------


def copy_preflight_data(folder, *names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text((PREFLIGHT_DATA / name).read_text())


def test_a_relative_data_dir_is_relative_to_the_world_config(world_folder):
    copy_preflight_data(world_folder / "geography", "hierarchy.csv")
    config = clean_config()
    config["geography"]["data_dir"] = "geography"
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[Geography].data_dir == str(world_folder / "geography")
    assert context[Geography].hierarchy_file == [str(world_folder / "geography" / "hierarchy.csv")]


def test_a_relative_data_dir_is_not_looked_for_in_the_working_dir(world_folder):
    copy_preflight_data(Path.cwd() / "geography", "hierarchy.csv")
    config = clean_config()
    config["geography"]["data_dir"] = "geography"
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("geography.hierarchy_file", f"not found: {world_folder / 'geography' / 'hierarchy.csv'}")
    ]


def test_without_data_dir_data_files_are_relative_to_the_world_config(world_folder):
    copy_preflight_data(world_folder, "hierarchy.csv", "demographics_male.csv", "demographics_female.csv")
    config = clean_config()
    del config["geography"]["data_dir"]
    del config["population"]["data_dir"]
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[Geography].hierarchy_file == [str(world_folder / "hierarchy.csv")]
    assert context[PopulationManager].male_file == [str(world_folder / "demographics_male.csv")]


def test_without_data_dir_venue_files_are_relative_to_the_venues_config_file(world_folder):
    (world_folder / "venues").mkdir()
    (world_folder / "venues" / "schools.csv").write_text("name,geo_unit\n")
    (world_folder / "venues" / "venues.yaml").write_text(
        "venue_types:\n  school:\n    filename: schools.csv\n"
    )
    config = clean_config()
    config["venues"] = {"config_file": "venues/venues.yaml"}
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[VenueManager].venue_paths == {"school": [str(world_folder / "venues" / "schools.csv")]}


def test_household_data_dir_is_relative_to_the_world_config(world_folder):
    (world_folder / "household_data").mkdir()
    (world_folder / "household_data" / "households.csv").write_text("geo_unit\n")
    (world_folder / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    block = {"data_dir": "household_data", "data_file": "households.csv", "config_file": "households.yaml"}
    parsed, report = check_households_in(world_folder, block)
    assert problem_lines(report) == []
    assert parsed.data_file == [str(world_folder / "household_data" / "households.csv")]


def test_filter_file_is_a_data_file_under_data_dir(world_folder):
    copy_preflight_data(world_folder / "geography", "hierarchy.csv")
    (world_folder / "geography" / "codes.txt").write_text("unit_b\nunit_a\n")
    config = clean_config()
    config["geography"].update(data_dir="geography", filter={"level": "SGU", "file": "codes.txt"})
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert context[Geography].filters == {"level": "SGU", "codes": ["unit_a", "unit_b"]}


def test_filter_file_is_not_looked_for_in_the_working_dir(world_folder):
    (Path.cwd() / "codes.txt").write_text("unit_a\n")
    config = clean_config()
    config["geography"]["filter"] = {"level": "SGU", "file": "codes.txt"}
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("geography.filter.file", f"not found: {PREFLIGHT_DATA / 'codes.txt'}")
    ]


def test_filter_file_naming_a_folder_is_a_problem(world_folder):
    (world_folder / "codes").mkdir()
    config = clean_config()
    del config["geography"]["data_dir"]
    copy_preflight_data(world_folder, "hierarchy.csv")
    config["geography"]["filter"] = {"level": "SGU", "file": "codes"}
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("geography.filter.file", f"a folder, not a file: {world_folder / 'codes'}")
    ]


def test_geography_build_reads_the_parsed_paths_from_any_working_dir(world_folder, tmp_path, monkeypatch):
    (world_folder / "geography").mkdir()
    (world_folder / "geography" / "hierarchy.csv").write_text("SGU,MGU\nunit_a,area_1\n")
    config = clean_config()
    config["geography"]["data_dir"] = "geography"
    context, _ = check_world_config(config, world_folder / "config.yaml")
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    geography = Geography.build(context[Geography])
    assert list(geography.units_by_level["SGU"]) == ["unit_a"]


def test_step_config_is_relative_to_the_world_config(world_folder):
    (world_folder / "steps").mkdir()
    (world_folder / "steps" / "attribute.yaml").write_text(CONSTANT_ATTRIBUTE.read_text())
    config = clean_config()
    config["timeline"]["steps"] = [{"type": "attribute", "config": "steps/attribute.yaml"}]
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []


def residence_world(world_folder, strategy):
    """A clean world config whose timeline is one residence step naming `strategy`, with its
    household data under `household_data/`."""
    household_data = world_folder / "household_data"
    household_data.mkdir()
    (household_data / "households.csv").write_text("geo_unit\n")
    (world_folder / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    config = clean_config()
    config["households"] = {
        "data_dir": "household_data",
        "data_file": "households.csv",
        "config_file": "households.yaml",
    }
    config["timeline"]["steps"] = [{"type": "residence_allocation", "config": strategy}]
    return config, household_data


def test_residence_strategy_is_relative_to_the_world_config(world_folder):
    config, _ = residence_world(world_folder, "strategies/strategy.yaml")
    copy_preflight_data(world_folder / "strategies", "minimal_allocation_strategy.yaml")
    (world_folder / "strategies" / "minimal_allocation_strategy.yaml").rename(
        world_folder / "strategies" / "strategy.yaml"
    )
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []


def test_residence_strategy_is_not_looked_for_under_households_data_dir(world_folder):
    config, household_data = residence_world(world_folder, "strategy.yaml")
    copy_preflight_data(household_data, "minimal_allocation_strategy.yaml")
    (household_data / "minimal_allocation_strategy.yaml").rename(household_data / "strategy.yaml")
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == [
        ("timeline.steps[1].config", f"not found: {world_folder / 'strategy.yaml'}")
    ]


# --- step data files -------------------------------------------------------------------

STEP_KEY = "timeline.steps[1].config"
UNIVERSITY = (
    "venue_type: university\nactivity_map_key: primary_activity\neligibility:\n"
    "  priority_allocation:\n    enabled: true\n    groups:\n      - name: uni_age\n"
    "        probability_config: {type: file, file_path: data/probabilities.csv,"
    " probability_column: probability}\n"
)
LEGS_TABLE = (
    "distributor_type: route\nleg_venue_type: train_line\nlegs_table: data/legs.csv\n"
    "origin_source: {type: ancestor, from: geographical_unit, level: MGU}\n"
    "destination_source: {type: ancestor, from: properties.workplace_mgu, level: MGU}\n"
)
PARTICIPATION = (
    "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym]\n"
    "venue_type_config:\n  gym:\n    participation_filter:\n"
    "      data_file: data/gym.csv\n      probability_column: {column_name: rate}\n"
)


def step_folder(world_folder, step_text, data_file, data_text=""):
    """A distributor step config in `<world>/configs/distributors/` naming `data_file`,
    which is written under `<world>/configs/distributors/data/`."""
    folder = world_folder / "configs" / "distributors"
    (folder / "data").mkdir(parents=True)
    (folder / "data" / data_file).write_text(data_text)
    (folder / "step.yaml").write_text(step_text)
    return folder


def preflight_step(step_path):
    return DistributorStep.preflight(str(step_path), geography_context(levels=None), key_path=STEP_KEY)


@pytest.mark.parametrize(
    "step_text, data_file, parsed_paths",
    [
        (UNIVERSITY, "probabilities.csv", None),
        (LEGS_TABLE, "legs.csv", lambda parsed: parsed.config["legs_table"]),
        (
            PARTICIPATION,
            "gym.csv",
            lambda parsed: parsed.config["venue_type_config"]["gym"]["participation_filter"]["data_file"],
        ),
    ],
    ids=["probability", "legs_table", "participation"],
)
def test_step_data_file_is_relative_to_its_step_config(world_folder, step_text, data_file, parsed_paths):
    folder = step_folder(world_folder, step_text, data_file)
    parsed, report = preflight_step(folder / "step.yaml")
    assert problem_lines(report) == []
    if parsed_paths is not None:
        assert parsed_paths(parsed) == [str(folder / "data" / data_file)]


@pytest.mark.parametrize(
    "step_text, data_file", [(UNIVERSITY, "probabilities.csv"), (LEGS_TABLE, "legs.csv"), (PARTICIPATION, "gym.csv")],
    ids=["probability", "legs_table", "participation"],
)
def test_step_data_file_has_no_three_folders_up_fallback(world_folder, step_text, data_file):
    folder = step_folder(world_folder, step_text, data_file)
    (world_folder / "data").mkdir()
    (folder / "data" / data_file).rename(world_folder / "data" / data_file)
    _, report = preflight_step(folder / "step.yaml")
    assert [message for _, message in problem_lines(report)] == [f"not found: {folder / 'data' / data_file}"]


def test_probability_build_reads_the_parsed_paths(world_folder):
    folder = step_folder(world_folder, UNIVERSITY, "probabilities.csv", "geo_unit,probability\nA001,0.5\n")
    parsed, report = preflight_step(folder / "step.yaml")
    assert problem_lines(report) == []
    distributor = DistributorStep.build(parsed)
    assert [entry["lookup"] for entry in distributor.probability_cache.values()] == [{"A001": 0.5}]


def test_step_data_file_roots_are_the_world_configs_not_the_working_dirs(world_folder):
    (world_folder / "data").mkdir()
    (world_folder / "data" / "legs.csv").write_text("")
    (world_folder / "step.yaml").write_text(LEGS_TABLE.replace("data/legs.csv", "${data_root}/legs.csv"))
    path_resolver.init(config_root=".", data_root="/nowhere", output_root="output")
    roots = Roots.for_world_config(world_folder / "config.yaml", data_root="data")
    context = geography_context(levels=None, roots=roots)
    parsed, report = DistributorStep.preflight(str(world_folder / "step.yaml"), context, key_path=STEP_KEY)
    assert problem_lines(report) == []
    assert parsed.config["legs_table"] == [str(world_folder / "data" / "legs.csv")]


def test_mixture_file_is_relative_to_its_strategy_config(world_folder):
    config, _ = residence_world(world_folder, "strategies/strategy.yaml")
    (world_folder / "strategies" / "data").mkdir(parents=True)
    (world_folder / "strategies" / "data" / "shares.csv").write_text("geo_unit,pattern,interpretation,share\n")
    (world_folder / "strategies" / "strategy.yaml").write_text(
        (PREFLIGHT_DATA / "minimal_allocation_strategy.yaml").read_text()
        + "mixture: {file: data/shares.csv, geo_level: SGU}\n"
    )
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    [step] = context[Timeline].steps
    assert step.parsed.strategy.config["mixture"]["file"] == str(world_folder / "strategies" / "data" / "shares.csv")


def test_mixture_file_is_not_looked_for_in_the_working_dir(world_folder):
    config, _ = residence_world(world_folder, "strategy.yaml")
    Path("shares.csv").write_text("geo_unit,pattern,interpretation,share\n")
    (world_folder / "strategy.yaml").write_text(
        (PREFLIGHT_DATA / "minimal_allocation_strategy.yaml").read_text()
        + "mixture: {file: shares.csv, geo_level: SGU}\n"
    )
    _, report = check_world_config(config, world_folder / "config.yaml")
    assert [message for _, message in problem_lines(report)] == [f"not found: {world_folder / 'shares.csv'}"]


GEO_ATTRIBUTE = (
    "attributes: [{name: ethnicity}]\n"
    "step: {assignment_level: person}\n"
    "data_sources:\n  geo:\n    type: csv_lookup\n    format: geo_distribution\n"
    "    files: [{path: data/geo.csv, key_columns: {geo_unit: {}}, value_columns: {White: White}}]\n"
    "assignment_rules:\n  person:\n    rules:\n"
    "      - {role: anyone, assignment: {strategy: probabilistic, data_source: geo}}\n"
)


def attribute_folder(world_folder):
    """An attribute config in `<world>/attributes/` naming `data/geo.csv` next to it."""
    folder = world_folder / "attributes"
    (folder / "data").mkdir(parents=True)
    (folder / "data" / "geo.csv").write_text("geo_unit,White\nA001,1\n")
    (folder / "attribute.yaml").write_text(GEO_ATTRIBUTE)
    return folder


def preflight_attribute(attribute_path):
    return AttributeAssignmentConfig.preflight(str(attribute_path), geography_context(), key_path=STEP_KEY)


def test_assignment_file_path_is_relative_to_its_attribute_config(world_folder):
    folder = attribute_folder(world_folder)
    parsed, report = preflight_attribute(folder / "attribute.yaml")
    assert problem_lines(report) == []
    [file_config] = parsed.config_mapping["data_sources"]["geo"]["files"]
    assert file_config["path"] == str(folder / "data" / "geo.csv")


def test_assignment_file_path_naming_a_folder_is_a_problem(world_folder):
    folder = attribute_folder(world_folder)
    (folder / "data" / "geo.csv").unlink()
    (folder / "data" / "geo.csv").mkdir()
    _, report = preflight_attribute(folder / "attribute.yaml")
    [(key, message)] = problem_lines(report)
    assert key.endswith("data_sources.geo.files[1].path")
    assert str(folder / "data" / "geo.csv") in message


def test_assignment_file_path_is_not_looked_for_in_the_working_dir(world_folder):
    folder = attribute_folder(world_folder)
    (folder / "data" / "geo.csv").unlink()
    Path("data").mkdir()
    Path("data/geo.csv").write_text("geo_unit,White\nA001,1\n")
    _, report = preflight_attribute(folder / "attribute.yaml")
    assert [message for _, message in problem_lines(report)] == [f"not found: {folder / 'data' / 'geo.csv'}"]


def test_assignment_build_reads_the_parsed_paths(world_folder):
    folder = attribute_folder(world_folder)
    parsed, report = preflight_attribute(folder / "attribute.yaml")
    assert problem_lines(report) == []
    sources = DataSourceManager(AttributeAssignmentConfig.build(parsed))
    sources.load_all()
    resident = SimpleNamespace(geographical_unit=SimpleNamespace(name="A001"))
    assert sources.lookup("geo", resident) == {"White": 1.0}


# --- romantic relationships ------------------------------------------------------------


ROMANTIC_CONFIG = (
    "name: romantic_relationships\n"
    "data_sources:\n"
    "  demographic_distribution:\n    path: data/prevalence.csv\n"
    "  geo_distribution:\n    path: [data/geo_a.csv, data/geo_b.csv]\n    geo_level: MGU\n"
)


def romantic_folder(world_folder):
    """`relationships/romantic.yaml` under the world folder, every data file present."""
    folder = world_folder / "relationships"
    (folder / "data").mkdir(parents=True)
    (folder / "romantic.yaml").write_text(ROMANTIC_CONFIG)
    for name in ("prevalence.csv", "geo_a.csv", "geo_b.csv"):
        (folder / "data" / name).write_text("geo_unit\n")
    return folder


def check_romantic_in(world_folder):
    config = clean_config()
    config["romantic_relationships"] = {"enabled": True, "config": "relationships/romantic.yaml"}
    return check_world_config(config, world_folder / "config.yaml")


def test_a_missing_romantic_data_file_is_a_preflight_problem(world_folder):
    folder = romantic_folder(world_folder)
    (folder / "data" / "prevalence.csv").unlink()
    _, report = check_romantic_in(world_folder)
    assert problem_lines(report) == [(
        "romantic_relationships.config (relationships/romantic.yaml): data_sources.demographic_distribution.path",
        f"not found: {folder / 'data' / 'prevalence.csv'}",
    )]


def test_romantic_data_paths_are_relative_to_the_romantic_file(world_folder):
    folder = romantic_folder(world_folder)
    context, report = check_romantic_in(world_folder)
    assert problem_lines(report) == []
    sources = context[RomanticDistributor].config["data_sources"]
    assert sources["demographic_distribution"]["path"] == str(folder / "data" / "prevalence.csv")
    assert sources["geo_distribution"]["path"] == [
        str(folder / "data" / "geo_a.csv"), str(folder / "data" / "geo_b.csv")
    ]


def test_a_list_for_the_romantic_demographic_path_is_a_problem(world_folder):
    folder = romantic_folder(world_folder)
    (folder / "romantic.yaml").write_text(
        ROMANTIC_CONFIG.replace("path: data/prevalence.csv", "path: [data/prevalence.csv]")
    )
    _, report = check_romantic_in(world_folder)
    assert problem_lines(report) == [(
        "romantic_relationships.config (relationships/romantic.yaml): data_sources.demographic_distribution.path",
        "must be a path; got a list",
    )]


def test_romantic_build_reads_the_parsed_paths_from_any_working_dir(world_folder, tmp_path, monkeypatch):
    folder = romantic_folder(world_folder)
    (folder / "data" / "prevalence.csv").write_text(
        "sex,orientation,age_group,probability\n"
        "male,heterosexual,16-120,0.9\nmale,homosexual,16-120,0.1\n"
        "female,heterosexual,16-120,0.9\nfemale,homosexual,16-120,0.1\n"
    )
    (folder / "data" / "geo_a.csv").write_text("geo_unit,heterosexual,homosexual\nM_a,0.9,0.1\n")
    (folder / "data" / "geo_b.csv").write_text("geo_unit,heterosexual,homosexual\nM_b,0.8,0.2\n")
    (folder / "romantic.yaml").write_text(
        ROMANTIC_CONFIG + "sexual_orientations:\n  types: [heterosexual, homosexual]\n"
    )
    context, report = check_romantic_in(world_folder)
    assert problem_lines(report) == []
    monkeypatch.chdir(tmp_path)
    world = SimpleNamespace(population=SimpleNamespace(people=[]))
    distributor = RomanticDistributor.build(context[RomanticDistributor], world=world)
    assert distributor._msoa_codes == ["M_a", "M_b"]


def test_disabled_romantic_block_checks_nothing(world_folder):
    config = clean_config()
    config["romantic_relationships"] = {"enabled": False, "config": "missing.yaml"}
    context, report = check_world_config(config, world_folder / "config.yaml")
    assert problem_lines(report) == []
    assert RomanticDistributor.build(context[RomanticDistributor]) is None
