"""
`AllocationStrategy` is the residence step: it reads the world config's `households`
block, then the step's allocation-strategy YAML, found under `households.data_dir`.
Both are checked before any household data is loaded; the build uses what was parsed.
"""
from unittest.mock import MagicMock, patch

import pytest

from may.preflight.config_stage import ConfigError
from may.residence.allocation_strategy import (
    AllocationStrategy,
    ParsedResidence,
    ParsedStrategy,
    ResidenceConfigError,
    execute_allocation_strategy,
)
from may.residence.household_distributor import HouseholdError
from may.utils import path_resolver
from tests.test_unit.may.config_contexts import geography_context
from tests.test_unit.may.residence.household_checks import check_strategy

GOOD_STRATEGY = "steps:\n  - {name: everyone, type: household}\n"
HOUSEHOLD_CONFIG = (
    "categories:\n  - {name: Kids, symbol: K, attribute: age, type: numerical}\n"
    "demotion:\n  enabled: true\n  max_attempts: 10\n  min_household_size: 1\n"
)
KEY_PATH = "timeline.steps[1].config"


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def working_dir(tmp_path, monkeypatch):
    working = tmp_path / "working"
    (working / "data").mkdir(parents=True)
    (working / "data" / "households.yaml").write_text(HOUSEHOLD_CONFIG)
    (working / "data" / "households.csv").write_text("geo_unit\n")
    (working / "data" / "rules.yaml").write_text("enabled: true\n")
    monkeypatch.chdir(working)
    return working


def households_block(**overrides):
    block = {
        "data_dir": "data", "config_file": "households.yaml",
        "data_file": "households.csv", "rules_file": "rules.yaml",
    }
    block.update(overrides)
    return block


def world_context(levels=("SGU", "MGU", "LGU"), **households_overrides):
    return geography_context(levels=levels, world_config={"households": households_block(**households_overrides)})


def preflight(path="strategy.yaml", context=None):
    return AllocationStrategy.preflight(path, context or world_context(), key_path=KEY_PATH)


def lines(findings):
    return [(finding.key, finding.message) for finding in findings]


def keys(findings):
    """Finding keys with the strategy file prefix taken off."""
    return [finding.key.split("): ", 1)[1] if "): " in finding.key else finding.key for finding in findings]


# --- the residence step -------------------------------------------------------------------


def test_clean_step_gives_households_and_strategy(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text(GOOD_STRATEGY)

    result, report = preflight()

    assert report.problems == [] and report.warnings == []
    assert isinstance(result, ParsedResidence)
    assert result.households.config_path == "data/households.yaml"
    assert result.strategy == ParsedStrategy(
        "data/strategy.yaml", {"steps": [{"name": "everyone", "type": "household"}]}
    )


def test_strategy_findings_are_keyed_under_the_step_and_its_found_file(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text("steps: household\n")

    result, report = preflight()

    assert result is None
    assert lines(report.problems) == [
        (f"{KEY_PATH} (data/strategy.yaml): steps", "must be a list; got text 'household'")
    ]


def test_missing_strategy_file_is_one_problem_at_the_step(working_dir):
    result, report = preflight("gone.yaml")

    assert result is None
    assert lines(report.problems) == [(KEY_PATH, "not found; tried gone.yaml, data/gone.yaml")]


def test_households_problem_skips_the_strategy(working_dir):
    result, report = preflight("gone.yaml", world_context(config_file="missing.yaml"))

    assert result is None
    assert lines(report.problems) == [
        ("households.config_file", "not found; tried missing.yaml, data/missing.yaml")
    ]


def test_blank_households_block_is_one_problem(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text(GOOD_STRATEGY)
    context = geography_context(world_config={"households": None})

    result, report = preflight(context=context)

    assert result is None
    assert lines(report.problems) == [("households", "left blank; give a value")]


def test_absent_households_block_reports_its_required_keys(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text(GOOD_STRATEGY)

    result, report = preflight(context=geography_context(world_config={}))

    assert result is None
    assert [finding.key for finding in report.problems] == [
        "households.data_dir", "households.config_file", "households.data_file",
    ]


def test_households_strategy_file_is_ignored(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text(GOOD_STRATEGY)

    result, report = preflight(context=world_context(strategy_file="other.yaml"))

    assert result is not None
    assert report.problems == [] and report.warnings == []


def test_mixture_geo_level_is_checked_against_the_context_geography(working_dir):
    (working_dir / "shares.csv").write_text("")
    (working_dir / "data" / "strategy.yaml").write_text(
        GOOD_STRATEGY + "mixture: {file: shares.csv, geo_level: MSOA}\n"
    )

    _, report = preflight()

    assert lines(report.problems) == [(
        f"{KEY_PATH} (data/strategy.yaml): mixture.geo_level",
        "unknown geo level 'MSOA'; expected one of ['LGU', 'MGU', 'SGU']",
    )]


def test_from_config_raises_residence_config_error_on_a_geo_level_problem(working_dir):
    (working_dir / "shares.csv").write_text("")
    (working_dir / "data" / "strategy.yaml").write_text(
        GOOD_STRATEGY + "mixture: {file: shares.csv, geo_level: MSOA}\n"
    )

    with pytest.raises(ResidenceConfigError) as raised:
        AllocationStrategy.from_config("strategy.yaml", world_context(), key_path=KEY_PATH)

    assert isinstance(raised.value, HouseholdError) and isinstance(raised.value, ConfigError)
    assert str(raised.value).startswith("Residence config cannot be used: 1 problem.")


def test_allocate_sets_up_households_with_the_parsed_residence(working_dir):
    (working_dir / "data" / "strategy.yaml").write_text(GOOD_STRATEGY)
    parsed, _ = preflight()
    world = MagicMock()

    with patch("may.world.setup_households") as setup_households:
        AllocationStrategy.build(parsed).allocate(world)

    setup_households.assert_called_once_with(world.geography, world.population, world.venues, parsed)
    assert world.household_distributor is setup_households.return_value


# --- the strategy file --------------------------------------------------------------------


def test_clean_strategy_has_no_findings(working_dir):
    (working_dir / "strategy.yaml").write_text(GOOD_STRATEGY)

    _, report = check_strategy("strategy.yaml")

    assert report.problems == [] and report.warnings == []


def test_invalid_yaml_is_problem(working_dir):
    (working_dir / "strategy.yaml").write_text("steps: [\n")

    _, report = check_strategy("strategy.yaml")

    assert [finding.key for finding in report.problems] == ["config"]


def test_no_steps_is_warning(working_dir):
    (working_dir / "strategy.yaml").write_text("enabled: true\n")

    _, report = check_strategy("strategy.yaml")

    assert report.problems == []
    assert keys(report.warnings) == ["steps"]


def test_unknown_step_type_and_non_mapping_step_are_problems_in_one_run(working_dir):
    (working_dir / "strategy.yaml").write_text(
        "steps:\n  - {name: a, type: houshold}\n  - just a string\n  - {name: c, type: venue}\n"
    )

    _, report = check_strategy("strategy.yaml")

    assert keys(report.problems) == ["steps[1].type", "steps[2]"]
    assert "'houshold'" in report.problems[0].message


def test_interpretation_without_mixture_is_problem(working_dir):
    (working_dir / "strategy.yaml").write_text(
        "steps:\n  - {name: a, type: household, interpretation: couple}\n"
    )

    _, report = check_strategy("strategy.yaml")

    assert keys(report.problems) == ["mixture"]


def test_missing_mixture_file_is_problem(working_dir):
    (working_dir / "strategy.yaml").write_text(
        GOOD_STRATEGY + "mixture: {file: shares.csv, geo_level: MSOA}\n"
    )

    _, report = check_strategy("strategy.yaml")

    assert keys(report.problems) == ["mixture.file"]


def test_mixture_file_is_checked_for_existence_only(working_dir):
    (working_dir / "shares.csv").write_text("")
    (working_dir / "strategy.yaml").write_text(
        GOOD_STRATEGY + "mixture: {file: shares.csv, geo_level: MSOA}\n"
    )

    with patch("builtins.open", wraps=open) as opened:
        _, report = check_strategy("strategy.yaml")

    assert report.problems == []
    assert not any("shares.csv" in str(call.args[0]) for call in opened.call_args_list)


@pytest.mark.parametrize("value", ["[a.csv]", "{path: a.csv}", "3.5"])
def test_mixture_file_that_is_not_a_path_is_problem(working_dir, value):
    (working_dir / "strategy.yaml").write_text(GOOD_STRATEGY + f"mixture: {{file: {value}, geo_level: MSOA}}\n")

    _, report = check_strategy("strategy.yaml")

    assert keys(report.problems) == ["mixture.file"]


def test_disabled_strategy_steps_and_mixture_are_not_checked(working_dir):
    (working_dir / "strategy.yaml").write_text(
        "enabled: false\nsteps:\n  - {name: a, type: legacy_round, interpretation: couple}\n"
    )

    _, report = check_strategy("strategy.yaml")

    assert report.problems == []


def test_mixture_geo_level_unset_is_problem(working_dir):
    (working_dir / "shares.csv").write_text("")
    (working_dir / "strategy.yaml").write_text(GOOD_STRATEGY + "mixture: {file: shares.csv}\n")

    _, report = check_strategy("strategy.yaml")

    assert lines(report.problems) == [
        ("config (strategy.yaml): mixture.geo_level", "not set; give a geo level name")
    ]


def test_mixture_geo_level_known_is_clean(working_dir):
    (working_dir / "shares.csv").write_text("")
    (working_dir / "strategy.yaml").write_text(
        GOOD_STRATEGY + "mixture: {file: shares.csv, geo_level: MGU}\n"
    )

    _, report = check_strategy("strategy.yaml", context=geography_context())

    assert report.problems == []


# --- executing a parsed strategy ----------------------------------------------------------


def test_execute_runs_the_parsed_strategy_without_loading_a_file():
    with patch("may.utils.yaml_loader.load_yaml", side_effect=AssertionError("loaded")):
        stats = execute_allocation_strategy(
            MagicMock(), MagicMock(), MagicMock(), ParsedStrategy("strategy.yaml", {"enabled": False})
        )

    assert stats == {}


def _distributor_without_data():
    distributor = MagicMock()
    distributor.household_pattern_vocabulary = set()
    distributor.categories = []
    return distributor


@pytest.mark.parametrize("steps", [
    [{"name": "typo", "type": "housheold"}],
    [{"name": "everyone", "type": "household"}, {"name": "typo", "type": "housheold"}],
], ids=["unknown first", "unknown after a known step"])
def test_execute_rejects_an_unknown_step_type_before_any_step_runs(steps):
    with patch(
        "may.residence.allocation_strategy._execute_household_step", return_value={}
    ) as household_step, pytest.raises(HouseholdError) as raised:
        execute_allocation_strategy(
            MagicMock(), MagicMock(), _distributor_without_data(),
            ParsedStrategy("strategy.yaml", {"steps": steps}),
        )

    assert "typo" in str(raised.value) and "housheold" in str(raised.value)
    household_step.assert_not_called()
