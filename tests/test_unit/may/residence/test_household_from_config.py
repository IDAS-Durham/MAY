import logging
import pathlib

import pytest

from may.residence.allocation_strategy import AllocationStrategy
from may.residence.household_distributor import HouseholdError
from tests.test_unit.may.config_contexts import geography_context
from may.utils import path_resolver
from tests.test_unit.may.residence.household_checks import build_household_distributor

CATEGORIES = (
    "categories:\n"
    "  - {name: Kids, symbol: K, attribute: age, type: numerical,"
    " numerical: {min: 0, max: 17}}\n"
    "  - {name: Adults, symbol: A, attribute: age, type: numerical,"
    " numerical: {min: 18, max: null}}\n"
)
DEMOTION = "demotion:\n  enabled: true\n  max_attempts: 10\n  min_household_size: 1\n"


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def data_dir(tmp_path):
    directory = tmp_path / "households"
    directory.mkdir()
    return directory


def block_for(data_dir, config_text=CATEGORIES + DEMOTION, **overrides):
    (data_dir / "households.yaml").write_text(config_text)
    (data_dir / "households.csv").write_text("geo_unit\n")
    block = {
        "data_dir": str(data_dir),
        "config_file": str(data_dir / "households.yaml"),
        "data_file": "households.csv",
    }
    block.update(overrides)
    return block


def build(block):
    return build_household_distributor(
        block, geography=None, population=None, venue_manager=None
    )


def build_residence(block):
    """The residence step built over `block`, its strategy file beside the household files."""
    strategy_path = pathlib.Path(block["data_dir"]) / "strategy.yaml"
    strategy_path.write_text("enabled: false\n")
    context = geography_context(world_config={"households": block})
    return AllocationStrategy.from_config(str(strategy_path), context, key_path="timeline.steps[1].config")


def test_problems_raise_household_error_with_every_line(data_dir):
    block = block_for(
        data_dir,
        "categories:\n  - {name: Kids, symbol: K, attribute: age, type: banana}\n" + DEMOTION,
    )
    del block["data_file"]
    with pytest.raises(HouseholdError) as raised:
        build_residence(block)
    message = str(raised.value)
    assert message.startswith("Residence config cannot be used: 2 problems.")
    assert "households.data_file" in message
    assert "categories[1].type" in message
    assert len(raised.value.report.problems) == 2


def test_warnings_are_logged_at_warning(data_dir, caplog):
    with caplog.at_level(logging.INFO):
        build_residence(block_for(data_dir))
    warning_records = [
        record for record in caplog.records if "rules_file" in record.getMessage()
    ]
    assert [record.levelno for record in warning_records] == [logging.WARNING]
    assert "relationship rules disabled" in warning_records[0].getMessage()


def test_rules_file_reaches_validator(data_dir):
    (data_dir / "rules.yaml").write_text("enabled: true\n")
    distributor = build(block_for(data_dir, rules_file=str(data_dir / "rules.yaml")))
    assert distributor.relationship_rules.enabled


def test_unset_rules_file_disables_validator(data_dir):
    distributor = build(block_for(data_dir))
    assert not distributor.relationship_rules.enabled


@pytest.mark.parametrize("priority", ["", "  priority:\n"], ids=["absent", "blank"])
def test_absent_or_blank_priority_builds_with_category_order(data_dir, priority):
    distributor = build(block_for(data_dir, CATEGORIES + DEMOTION + priority))
    assert distributor.fallback_priority == [0, 1]


def test_whole_number_category_name_keeps_its_demotion_priority(data_dir):
    config_text = (
        "categories:\n"
        "  - {name: 1, symbol: K, attribute: age, type: numerical,"
        " numerical: {min: 0, max: 17}}\n"
        "  - {name: Adults, symbol: A, attribute: age, type: numerical,"
        " numerical: {min: 18, max: null}}\n"
        + DEMOTION
        + "  priority:\n    1: 1\n    Adults: 2\n"
    )
    distributor = build(block_for(data_dir, config_text))
    assert distributor.fallback_priority == [0, 1]


def test_empty_rules_file_disables_validator(data_dir):
    (data_dir / "rules.yaml").write_text("# nothing\n")
    distributor = build(block_for(data_dir, rules_file=str(data_dir / "rules.yaml")))
    assert not distributor.relationship_rules.enabled
