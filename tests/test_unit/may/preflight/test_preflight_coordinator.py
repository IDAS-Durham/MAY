import logging
from pathlib import Path

import pytest

from may.geography.geography import Geography
from may.geography.venue_manager import VenueManager
from may.population.population import PopulationManager
from may.preflight.preflight_coordinator import BLOCK_STAGES, check_world_config, run_preflight
from may.serialization.world_serializer import WorldSerializer
from may.timeline import Timeline
from may.preflight.config_stage import ConfigError, PreflightError
from may.relationships.romantic_relationships.romantic_distributor import RomanticDistributor
from may.utils import path_resolver


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def venues_dir(tmp_path):
    directory = tmp_path / "venues"
    directory.mkdir()
    return directory


def keys(findings):
    return [finding.key for finding in findings]


# Passes the timeline preflight, so tests of other blocks see only their own findings.
CONSTANT_ATTRIBUTE = Path(__file__).parents[3] / "test_data" / "preflight" / "constant_attribute.yaml"
VALID_TIMELINE = {"enabled": True, "steps": [{"type": "attribute", "config": str(CONSTANT_ATTRIBUTE)}]}
# Passes the geography preflight; there the file must exist but is not opened.
PREFLIGHT_DATA = Path(__file__).parents[3] / "test_data" / "preflight"
VALID_GEOGRAPHY = {
    "levels": ["SGU", "MGU"],
    "data_dir": str(PREFLIGHT_DATA),
    "hierarchy_file": "hierarchy.csv",
}
# Passes the population preflight with no warning; an absent block warns.
VALID_POPULATION = {"type": "matrix", "data_dir": str(PREFLIGHT_DATA)}
EMPTY_VENUES = PREFLIGHT_DATA / "empty_venues.yaml"


def test_venue_problems_are_prefixed_with_venues(venues_dir):
    config = {
        "venues": {"data_dir": str(venues_dir), "config_file": "missing.yaml"},
        "serialization": {"enabled": False},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": VALID_TIMELINE,
    }
    _, report = check_world_config(config)
    assert keys(report.problems) == ["venues.config_file"]


def test_absent_venues_block_checks_the_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, report = check_world_config({"geography": VALID_GEOGRAPHY, "population": VALID_POPULATION, "serialization": {"enabled": False}, "timeline": VALID_TIMELINE})
    assert keys(report.problems) == ["venues.config_file"]
    assert report.problems[0].message == f"not found: {tmp_path / 'venues_config.yaml'}"


def world_config(venues_dir, venues_yaml, serialization_path, serialization_yaml):
    (venues_dir / "venues.yaml").write_text(venues_yaml)
    (venues_dir / "companies.csv").write_text("geo_unit,industry_code\nA,C\n")
    serialization_path.write_text(serialization_yaml)
    return {
        "venues": {"data_dir": str(venues_dir), "config_file": str(venues_dir / "venues.yaml")},
        "serialization": {"enabled": True, "config_file": str(serialization_path)},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": VALID_TIMELINE,
    }


GIVE_SCHEMA = "give a schema file, or set enabled: false"
COMPANY_VENUES = "venue_types:\n  company:\n    filename: companies.csv\n"
WORK_SECTOR_SCHEMA = "venues:\n  types:\n    company:\n      properties: [work_sector]\n"


def test_property_missing_from_venue_files_is_a_warning(venues_dir, tmp_path):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(venues_dir, COMPANY_VENUES, serialization_path, WORK_SECTOR_SCHEMA)
    _, report = check_world_config(config)
    assert report.problems == []
    assert [(finding.key, finding.message) for finding in report.warnings] == [
        (
            f"serialization.config_file ({serialization_path}): "
            "venues.types.company.properties",
            "'work_sector' not in the venue files; they carry ['geo_unit', 'industry_code']",
        )
    ]


def test_venue_problems_skip_the_gap_check(venues_dir, tmp_path):
    broken_venues = "venue_types:\n  company:\n    enabled: 'yes'\n    filename: companies.csv\n"
    config = world_config(
        venues_dir, broken_venues, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    _, report = check_world_config(config)
    assert keys(report.problems) == [
        f"venues.config_file ({venues_dir / 'venues.yaml'}): venue_types.company.enabled"
    ]
    assert report.warnings == []


@pytest.mark.parametrize(
    "serialization_block",
    [{"enabled": False, "config_file": "missing.yaml"}, {"enabled": False}],
    ids=["disabled_with_missing_file", "disabled_without_file"],
)
def test_no_serialization_findings_without_an_enabled_schema(
    venues_dir, tmp_path, serialization_block
):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    config["serialization"] = serialization_block
    _, report = check_world_config(config)
    assert report.problems == []
    assert report.warnings == []


@pytest.mark.parametrize(
    "serialization_block, expected",
    [
        (None, ("serialization", "left blank; give a value")),
        ({}, ("serialization.config_file", f"not set; {GIVE_SCHEMA}")),
        ({"enabled": True}, ("serialization.config_file", f"not set; {GIVE_SCHEMA}")),
        ({"output_dir": "out"}, ("serialization.config_file", f"not set; {GIVE_SCHEMA}")),
        ({"config_file": ""}, ("serialization.config_file", f"must not be empty; {GIVE_SCHEMA}")),
    ],
    ids=["blank", "empty", "enabled", "output_dir_only", "empty_config_file"],
)
def test_enabled_serialization_without_config_file_is_problem(
    venues_dir, tmp_path, serialization_block, expected
):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    config["serialization"] = serialization_block
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [expected]


def test_serialization_absent_is_problem(venues_dir, tmp_path):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    del config["serialization"]
    _, report = check_world_config(config)
    assert keys(report.problems) == ["serialization.config_file"]


@pytest.mark.parametrize(
    "block_name, block_value, expected_message",
    [
        ("venues", "configs/venues_config.yaml", "must be a mapping; got text 'configs/venues_config.yaml'"),
        ("venues", ["a"], "must be a mapping; got a list"),
        ("serialization", "schema.yaml", "must be a mapping; got text 'schema.yaml'"),
        ("serialization", ["a"], "must be a mapping; got a list"),
    ],
    ids=["venues_string", "venues_list", "serialization_string", "serialization_list"],
)
def test_block_not_mapping_is_problem(
    venues_dir, tmp_path, block_name, block_value, expected_message
):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    config[block_name] = block_value
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        (block_name, expected_message)
    ]
    assert report.warnings == []


def test_missing_schema_file_is_problem(venues_dir, tmp_path):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    missing_path = tmp_path / "missing.yaml"
    config["serialization"]["config_file"] = str(missing_path)
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("serialization.config_file", f"not found: {missing_path}")
    ]


def test_invalid_schema_yaml_is_problem(venues_dir, tmp_path):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(venues_dir, COMPANY_VENUES, serialization_path, "venues: [unclosed\n")
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        (
            "serialization.config_file",
            f"{serialization_path} is not valid YAML at line 2, column 1",
        )
    ]


def test_unreadable_schema_is_problem_even_when_venues_are_broken(venues_dir, tmp_path):
    config = {
        "venues": {"data_dir": str(venues_dir), "config_file": "missing.yaml"},
        "serialization": {"enabled": True, "config_file": str(tmp_path / "missing.yaml")},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": VALID_TIMELINE,
    }
    _, report = check_world_config(config)
    assert keys(report.problems) == ["venues.config_file", "serialization.config_file"]


def test_bad_enabled_is_problem_prefixed_with_serialization(venues_dir, tmp_path):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    config["serialization"]["enabled"] = "yes"
    _, report = check_world_config(config)
    assert keys(report.problems) == ["serialization.enabled"]
    assert report.warnings == []


def test_unknown_schema_section_is_warning(venues_dir, tmp_path):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(
        venues_dir, COMPANY_VENUES, serialization_path, "extras: {}\n" + WORK_SECTOR_SCHEMA
    )
    (venues_dir / "companies.csv").write_text("geo_unit,work_sector\nA,C\n")
    _, report = check_world_config(config)
    assert report.problems == []
    assert keys(report.warnings) == [f"serialization.config_file ({serialization_path}): extras"]


def test_run_preflight_raises_on_problems_after_logging(venues_dir, tmp_path, caplog):
    config = {
        "venues": {"data_dir": str(venues_dir), "config_file": "missing.yaml"},
        "serialization": {"enabled": False},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": VALID_TIMELINE,
    }
    with caplog.at_level(logging.INFO):
        with pytest.raises(PreflightError) as raised:
            run_preflight(config, tmp_path / "config.yaml")
    assert isinstance(raised.value, ConfigError)
    assert keys(raised.value.report.problems) == ["venues.config_file"]
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert caplog.records[0].getMessage() == raised.value.report.format()


def test_run_preflight_logs_warnings_once_at_warning_and_returns_the_context(venues_dir, tmp_path, caplog):
    config = world_config(
        venues_dir, COMPANY_VENUES, tmp_path / "serialization.yaml", WORK_SECTOR_SCHEMA
    )
    with caplog.at_level(logging.INFO):
        context = run_preflight(config, tmp_path / "config.yaml")
    _, report = check_world_config(config)
    assert len(report.warnings) == 1
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert caplog.records[0].getMessage() == report.format()
    assert list(context.stages()) == list(BLOCK_STAGES)


def test_run_preflight_logs_a_clean_report_once_at_info(tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        context = run_preflight(clean_config(), tmp_path / "config.yaml")
    assert [record.levelno for record in caplog.records] == [logging.INFO]
    assert context[Timeline] is not None


# --- the driver ----------------------------------------------------------------------


def clean_config():
    """Every block passes with no finding."""
    return {
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "venues": {"data_dir": str(PREFLIGHT_DATA), "config_file": str(EMPTY_VENUES)},
        "serialization": {"enabled": False},
        "timeline": VALID_TIMELINE,
    }


def test_the_block_stages_are_geography_population_venues_serialisation_timeline_romantic():
    assert BLOCK_STAGES == (
        Geography, PopulationManager, VenueManager, WorldSerializer, Timeline, RomanticDistributor
    )


def test_a_clean_config_gives_every_block_stage_result_in_build_order():
    context, report = check_world_config(clean_config())

    assert report.problems == [] and report.warnings == []
    assert list(context.stages()) == list(BLOCK_STAGES)
    assert all(context[stage] is not None for stage in BLOCK_STAGES)
    assert context.world_config["timeline"] == VALID_TIMELINE


def test_a_failed_stage_is_none_and_later_stages_still_parse():
    config = {**clean_config(), "geography": None}

    context, report = check_world_config(config)

    assert keys(report.problems) == ["geography"]
    assert context[Geography] is None
    assert context[Timeline] is not None
    assert list(context.stages()) == list(BLOCK_STAGES)


@pytest.mark.parametrize("block_key", ["geography", "population", "venues", "serialization", "timeline"])
def test_a_blank_top_level_block_is_one_problem_at_its_key(block_key):
    config = {**clean_config(), block_key: None}

    context, report = check_world_config(config)

    assert [(finding.key, finding.message) for finding in report.problems] == [
        (block_key, "left blank; give a value")
    ]


RESIDENCE_TIMELINE = {
    "enabled": True,
    "steps": [{"type": "residence_allocation", "config": "allocation_strategy.yaml"}],
}


def households_config(venues_dir, households_block, timeline=RESIDENCE_TIMELINE):
    (venues_dir / "venues.yaml").write_text("venue_types: {}\n")
    return {
        "venues": {"data_dir": str(venues_dir), "config_file": str(venues_dir / "venues.yaml")},
        "serialization": {"enabled": False},
        "households": households_block,
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": timeline,
    }


def test_household_problems_are_prefixed_with_households(venues_dir):
    config = households_config(venues_dir, {"config_file": "c.yaml", "data_file": "h.csv"})
    _, report = check_world_config(config)
    assert {"households.config_file", "households.data_file"} <= set(keys(report.problems))


@pytest.mark.parametrize(
    "timeline",
    [None, {"steps": []}, {"steps": [{"type": "venue_allocation"}, "not a step"]}],
    ids=["no_timeline", "no_steps", "other_steps"],
)
def test_households_not_checked_without_residence_step(venues_dir, timeline):
    config = households_config(venues_dir, "not a mapping", timeline=timeline)
    _, report = check_world_config(config)
    assert "households" not in keys(report.problems)


def test_households_not_mapping_is_problem(venues_dir):
    config = households_config(venues_dir, ["a"])
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("households", "must be a mapping; got a list")
    ]


def test_blank_households_block_is_problem(venues_dir):
    config = households_config(venues_dir, None)
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("households", "left blank; give a value")
    ]


@pytest.mark.parametrize(
    "timeline, expected_key, expected_message",
    [
        (["a"], "timeline", "must be a mapping; got a list"),
        ({"steps": "residence_allocation"}, "timeline.steps", "must be a list; got text 'residence_allocation'"),
        ({"steps": {"type": "residence_allocation"}}, "timeline.steps", "must be a list; got a mapping"),
    ],
    ids=["timeline_list", "steps_string", "steps_mapping"],
)
def test_malformed_timeline_is_problem_and_skips_households(
    venues_dir, timeline, expected_key, expected_message
):
    config = households_config(venues_dir, "not a mapping", timeline=timeline)
    _, report = check_world_config(config)
    findings = [(finding.key, finding.message) for finding in report.problems]
    assert findings.count((expected_key, expected_message)) == 1
    assert "households" not in keys(report.problems)


@pytest.mark.parametrize("schema_yaml", ["", "# nothing\n"], ids=["empty", "comment"])
def test_empty_schema_is_problem(venues_dir, tmp_path, schema_yaml):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(venues_dir, COMPANY_VENUES, serialization_path, schema_yaml)
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("serialization.config_file", f"{serialization_path} is empty")
    ]


def test_schema_not_mapping_is_problem(venues_dir, tmp_path):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(venues_dir, COMPANY_VENUES, serialization_path, "- population\n")
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("serialization.config_file", f"{serialization_path} must hold a mapping; got a list")
    ]
    assert report.warnings == []


def test_non_utf8_schema_is_problem(venues_dir, tmp_path):
    serialization_path = tmp_path / "serialization.yaml"
    config = world_config(venues_dir, COMPANY_VENUES, serialization_path, "")
    serialization_path.write_bytes(b"venues: \xff\xfe\n")
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("serialization.config_file", f"{serialization_path} could not be read: not UTF-8 text")
    ]


SCHOOL_VENUES = "venue_types:\n  school:\n    filename: schools.csv\n"


def child_creator_config(venues_dir, tmp_path, venues_yaml, parent_venue_type):
    (venues_dir / "venues.yaml").write_text(venues_yaml)
    (venues_dir / "schools.csv").write_text("geo_unit\nA\n")
    creator_path = tmp_path / "classrooms.yaml"
    creator_path.write_text(f"parent_venue_type: {parent_venue_type}\nchild_venue_type: classroom\n")
    return {
        "venues": {"data_dir": str(venues_dir), "config_file": str(venues_dir / "venues.yaml")},
        "serialization": {"enabled": False},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": {
            "enabled": True,
            "steps": [{"type": "child_creator", "config": str(creator_path)}],
        },
    }, creator_path


def test_timeline_step_problem_is_reported_with_step_prefix(venues_dir, tmp_path):
    config, creator_path = child_creator_config(venues_dir, tmp_path, SCHOOL_VENUES, "school")
    creator_path.write_text("parent_venue_type: school\n")
    _, report = check_world_config(config)
    assert keys(report.problems) == [f"timeline.steps[1].config ({creator_path}): child_venue_type"]


def test_valid_child_creator_step_passes(venues_dir, tmp_path):
    config, _ = child_creator_config(venues_dir, tmp_path, SCHOOL_VENUES, "school")
    _, report = check_world_config(config)
    assert report.problems == []


def test_venue_type_not_in_venues_config_is_accepted(venues_dir, tmp_path):
    """Steps create venue types at runtime, so the timeline accepts any name."""
    disabled_school = "venue_types:\n  school:\n    enabled: false\n    filename: schools.csv\n"
    config, _ = child_creator_config(venues_dir, tmp_path, disabled_school, "made_at_runtime")
    _, report = check_world_config(config)
    assert report.problems == []


def test_broken_venues_and_broken_step_are_both_reported(venues_dir, tmp_path):
    config, creator_path = child_creator_config(venues_dir, tmp_path, SCHOOL_VENUES, "school")
    config["venues"]["config_file"] = "missing.yaml"
    creator_path.write_text("parent_venue_type: school\n")
    _, report = check_world_config(config)
    assert keys(report.problems) == [
        "venues.config_file",
        f"timeline.steps[1].config ({creator_path}): child_venue_type",
    ]


def test_absent_timeline_is_problem(venues_dir, tmp_path):
    config, _ = child_creator_config(venues_dir, tmp_path, SCHOOL_VENUES, "school")
    del config["timeline"]
    _, report = check_world_config(config)
    assert keys(report.problems) == ["timeline"]


def test_households_block_without_residence_step_is_warning(venues_dir, tmp_path):
    config, _ = child_creator_config(venues_dir, tmp_path, SCHOOL_VENUES, "school")
    config["households"] = {"data_dir": "h"}
    _, report = check_world_config(config)
    assert report.problems == []
    assert keys(report.warnings) == ["households"]


STRATEGY = "steps:\n  - {name: everyone, type: household}\n"


def residence_config(venues_dir, tmp_path, **households_overrides):
    """A config whose households block and residence step both pass preflight."""
    households_dir = tmp_path / "households"
    households_dir.mkdir()
    (households_dir / "households.yaml").write_text(
        "categories:\n  - {name: Adults, symbol: A, attribute: age, type: numerical,"
        " numerical: {min: 18, max: null}}\n"
        "demotion:\n  enabled: true\n  max_attempts: 10\n  min_household_size: 1\n"
    )
    (households_dir / "rules.yaml").write_text("enabled: true\n")
    (households_dir / "step_strategy.yaml").write_text(STRATEGY)
    (households_dir / "h.csv").write_text("geo_unit\n")
    block = {
        "data_dir": str(households_dir), "data_file": "h.csv",
        "config_file": "households.yaml", "rules_file": "rules.yaml",
        **households_overrides,
    }
    strategy = str(households_dir / "step_strategy.yaml")
    timeline = {"enabled": True, "steps": [{"type": "residence_allocation", "config": strategy}]}
    return households_config(venues_dir, block, timeline=timeline), households_dir


def check_residence_config(config, households_dir):
    """Preflight `config` as a world config in `households_dir`, where its household files are."""
    return check_world_config(config, households_dir / "config.yaml")


def test_residence_config_passes(venues_dir, tmp_path):
    config, households_dir = residence_config(venues_dir, tmp_path)
    _, report = check_residence_config(config, households_dir)
    assert report.problems == [] and report.warnings == []


def test_households_strategy_file_is_ignored(venues_dir, tmp_path):
    config, households_dir = residence_config(venues_dir, tmp_path, strategy_file="gone.yaml")
    _, report = check_residence_config(config, households_dir)
    assert report.problems == [] and report.warnings == []


def test_missing_residence_step_file_is_problem(venues_dir, tmp_path):
    config, households_dir = residence_config(venues_dir, tmp_path)
    (households_dir / "step_strategy.yaml").unlink()
    _, report = check_residence_config(config, households_dir)
    assert keys(report.problems) == ["timeline.steps[1].config"]


def test_residence_problem_in_households_skips_the_strategy(venues_dir, tmp_path):
    config, households_dir = residence_config(venues_dir, tmp_path, config_file="missing.yaml")
    (households_dir / "step_strategy.yaml").unlink()
    _, report = check_residence_config(config, households_dir)
    assert keys(report.problems) == ["households.config_file"]


def geography_config(tmp_path, geography_block, distributor_yaml="venue_type: school\nactivity_map_key: primary_activity\n"):
    """A config whose only possible findings come from geography and one distributor step."""
    venues_dir = tmp_path / "venues"
    venues_dir.mkdir()
    (venues_dir / "venues.yaml").write_text("venue_types: {}\n")
    distributor_path = tmp_path / "distributor.yaml"
    distributor_path.write_text(distributor_yaml)
    return {
        "geography": geography_block,
        "population": VALID_POPULATION,
        "venues": {"data_dir": str(venues_dir), "config_file": str(venues_dir / "venues.yaml")},
        "serialization": {"enabled": False},
        "timeline": {"enabled": True, "steps": [{"type": "distributor", "config": str(distributor_path)}]},
    }, distributor_path


@pytest.mark.parametrize("absent", [True, False], ids=["absent", "empty"])
def test_geography_is_always_checked(tmp_path, absent):
    config, _ = geography_config(tmp_path, {})
    if absent:
        del config["geography"]
    _, report = check_world_config(config)
    assert keys(report.problems) == ["geography.levels", "geography.hierarchy_file"]


def test_blank_geography_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, None)
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("geography", "left blank; give a value")
    ]


def test_geography_problems_are_prefixed_with_geography(tmp_path):
    config, _ = geography_config(tmp_path, {**VALID_GEOGRAPHY, "load_all": "yes"})
    _, report = check_world_config(config)
    assert keys(report.problems) == ["geography.load_all"]


def test_geography_warnings_are_prefixed_with_geography(tmp_path):
    config, _ = geography_config(tmp_path, {**VALID_GEOGRAPHY, "filter": {"codes": ["A"]}})
    _, report = check_world_config(config)
    assert report.problems == []
    assert keys(report.warnings) == ["geography.filter.level"]


def test_geography_not_mapping_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, ["SGU"])
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("geography", "must be a mapping; got a list")
    ]


UNKNOWN_LEVEL_DISTRIBUTOR = (
    "venue_type: school\nactivity_map_key: primary_activity\n"
    "venue_selection:\n  venue_geo_level: LSOA\n"
)


def test_step_naming_unknown_geo_level_is_problem(tmp_path):
    config, distributor_path = geography_config(tmp_path, VALID_GEOGRAPHY, UNKNOWN_LEVEL_DISTRIBUTOR)
    _, report = check_world_config(config)
    assert keys(report.problems) == [
        f"timeline.steps[1].config ({distributor_path}): venue_selection.venue_geo_level"
    ]
    assert "['MGU', 'SGU']" in report.problems[0].message


def test_step_naming_known_geo_level_passes(tmp_path):
    known_level = UNKNOWN_LEVEL_DISTRIBUTOR.replace("LSOA", "MGU")
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY, known_level)
    _, report = check_world_config(config)
    assert report.problems == []


@pytest.mark.parametrize(
    "geography_block",
    [["SGU"], {"hierarchy_file": "hierarchy.csv"}, {**VALID_GEOGRAPHY, "load_all": "yes"}],
    ids=["not_mapping", "no_levels", "other_problem"],
)
def test_bad_geography_skips_geo_level_checks(tmp_path, geography_block):
    config, _ = geography_config(tmp_path, geography_block, UNKNOWN_LEVEL_DISTRIBUTOR)
    _, report = check_world_config(config)
    assert all(key.startswith("geography") for key in keys(report.problems))


def test_population_problems_are_prefixed_with_population(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    config["population"] = {"type": "census"}
    _, report = check_world_config(config)
    assert keys(report.problems) == ["population.type"]


def test_population_not_mapping_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    config["population"] = "matrix"
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("population", "must be a mapping; got text 'matrix'")
    ]


@pytest.mark.parametrize("absent", [True, False], ids=["absent", "empty"])
def test_absent_population_is_defaults_warning(tmp_path, monkeypatch, absent):
    for name in ("demographics_male.csv", "demographics_female.csv"):
        (tmp_path / name).write_text("")
    monkeypatch.chdir(tmp_path)
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    config["population"] = {}
    if absent:
        del config["population"]
    _, report = check_world_config(config)
    assert report.problems == []
    assert keys(report.warnings) == ["population"]
    assert "defaults in use" in report.warnings[0].message


def test_blank_population_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    config["population"] = None
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("population", "left blank; give a value")
    ]


def test_blank_venues_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    config["venues"] = None
    _, report = check_world_config(config)
    assert [(finding.key, finding.message) for finding in report.problems] == [
        ("venues", "left blank; give a value")
    ]


def with_batch_venues(tmp_path, config, level):
    venues_dir = tmp_path / "venues"
    (venues_dir / "pubs_M1.csv").write_text("geo_unit\n")
    (venues_dir / "venues.yaml").write_text(
        f"venue_types:\n  pub:\n    batch_mode: true\n    level: {level}\n    filename: 'pubs_{{unit}}.csv'\n"
    )


def test_venue_batch_level_unknown_to_geography_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    with_batch_venues(tmp_path, config, "LSOA")
    _, report = check_world_config(config)
    assert keys(report.problems) == [
        f"venues.config_file ({tmp_path / 'venues' / 'venues.yaml'}): venue_types.pub.level"
    ]
    assert "['MGU', 'SGU']" in report.problems[0].message


def test_venue_batch_level_unchecked_when_geography_failed(tmp_path):
    config, _ = geography_config(tmp_path, {})
    with_batch_venues(tmp_path, config, "LSOA")
    _, report = check_world_config(config)
    assert keys(report.problems) == ["geography.levels", "geography.hierarchy_file"]


BATCH_POPULATION_UNKNOWN_LEVEL = {"type": "explicit_batch", "level": "LSOA"}


def with_batch_population(tmp_path, config):
    """Point the batch block at a data_dir holding one per-unit file."""
    batch_dir = tmp_path / "batch_population"
    batch_dir.mkdir()
    (batch_dir / "M1_pop.csv").write_text("")
    config["population"] = {**BATCH_POPULATION_UNKNOWN_LEVEL, "data_dir": str(batch_dir)}


def test_population_batch_level_unknown_to_geography_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    with_batch_population(tmp_path, config)
    _, report = check_world_config(config)
    assert keys(report.problems) == ["population.level"]
    assert "['MGU', 'SGU']" in report.problems[0].message


@pytest.mark.parametrize(
    "geography_block",
    [["SGU"], {"hierarchy_file": "hierarchy.csv"}, {**VALID_GEOGRAPHY, "load_all": "yes"}],
    ids=["not_mapping", "no_levels", "other_problem"],
)
def test_bad_geography_skips_population_level_check(tmp_path, geography_block):
    config, _ = geography_config(tmp_path, geography_block)
    with_batch_population(tmp_path, config)
    _, report = check_world_config(config)
    assert not any(key.startswith("population") for key in keys(report.problems))


BATCH_VENUES_UNKNOWN_LEVEL = (
    "venue_types:\n  pub:\n    batch_mode: true\n    level: LSOA\n    filename: 'pubs_{unit}.csv'\n"
)


def test_venue_batch_level_unknown_to_geography_is_problem(tmp_path):
    config, _ = geography_config(tmp_path, VALID_GEOGRAPHY)
    venues_yaml = tmp_path / "venues" / "venues.yaml"
    venues_yaml.write_text(BATCH_VENUES_UNKNOWN_LEVEL)
    (tmp_path / "venues" / "pubs_M1.csv").write_text("")
    _, report = check_world_config(config)
    assert keys(report.problems) == [f"venues.config_file ({venues_yaml}): venue_types.pub.level"]
    assert "['MGU', 'SGU']" in report.problems[0].message


@pytest.mark.parametrize(
    "geography_block",
    [["SGU"], {"hierarchy_file": "hierarchy.csv"}, {**VALID_GEOGRAPHY, "load_all": "yes"}],
    ids=["not_mapping", "no_levels", "other_problem"],
)
def test_bad_geography_skips_venue_level_check(tmp_path, geography_block):
    config, _ = geography_config(tmp_path, geography_block)
    (tmp_path / "venues" / "venues.yaml").write_text(BATCH_VENUES_UNKNOWN_LEVEL)
    (tmp_path / "venues" / "pubs_M1.csv").write_text("")
    _, report = check_world_config(config)
    assert not any(key.startswith("venues") for key in keys(report.problems))


def test_attribute_step_geo_level_is_checked_against_the_parsed_geography(venues_dir, tmp_path):
    """The attribute step reads the geography the coordinator parsed: an unknown level is a problem."""
    (tmp_path / "geo.csv").write_text("geo_unit,W\nA,1\n")
    attribute_path = tmp_path / "attributes.yaml"
    attribute_path.write_text(
        CONSTANT_ATTRIBUTE.read_text()
        + f"data_sources:\n  geo:\n    format: multi_key\n    files:\n"
        f"      - path: {tmp_path / 'geo.csv'}\n        destination_level: LGU\n"
    )
    (venues_dir / "venues.yaml").write_text(SCHOOL_VENUES)
    (venues_dir / "schools.csv").write_text("geo_unit\nA\n")
    config = {
        "venues": {"data_dir": str(venues_dir), "config_file": str(venues_dir / "venues.yaml")},
        "serialization": {"enabled": False},
        "geography": VALID_GEOGRAPHY,
        "population": VALID_POPULATION,
        "timeline": {"enabled": True, "steps": [{"type": "attribute", "config": str(attribute_path)}]},
    }

    _, report = check_world_config(config)

    assert keys(report.problems) == [
        f"timeline.steps[1].config ({attribute_path}): data_sources.geo.files[1].destination_level"
    ]
