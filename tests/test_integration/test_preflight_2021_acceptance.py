"""Acceptance: every shipped world config passes preflight, and a broken copy of the 2021
config has every planted step finding reported in one run, named by its key."""
import shutil
from pathlib import Path

import pytest
import yaml

from may.preflight.preflight_coordinator import check_world_config
from may.timeline import TIMELINE_STEPS
from may.utils import path_resolver as pr

SCENARIO_DIR = "configs/2021"

# One planted finding per timeline step type: (step file, step number, mutate, key).
PLANTED_FINDINGS = {
    "residence_allocation": (
        "households/allocation_strategy.yaml", 1,
        lambda config: config["steps"][0].update(type="householdz"),
        "steps[1].type",
    ),
    "attribute": (
        "attributes/attribute_assignment.yaml", 2,
        lambda config: config["step"].update(assignment_level="by_guesswork"),
        "step.assignment_level",
    ),
    "distributor": (
        "distributors/school_distributor.yaml", 4,
        lambda config: config.setdefault("allocation", {}).update(strategy="clsest"),
        "allocation.strategy",
    ),
    "child_creator": (
        "venue_child_creators/school_classrooms.yaml", 5,
        lambda config: config.update(distribution_strategy="evens"),
        "distribution_strategy",
    ),
}


@pytest.fixture(autouse=True)
def restore_resolver(monkeypatch):
    """Preflight sets the transitional path resolver; put it back after each test."""
    monkeypatch.setattr(pr, "_resolver", pr._resolver)


@pytest.fixture
def scenario_config():
    """The 2021 world config, its `data_root` pointing at this checkout's data so a copy
    elsewhere still finds it."""
    with open(f"{SCENARIO_DIR}/config.yaml", encoding="utf-8-sig") as config_file:
        world_config = yaml.safe_load(config_file)
    world_config["data_root"] = str(Path(SCENARIO_DIR, world_config["data_root"]).resolve())
    return world_config


def _plant(scenario_copy, relative_path, mutate):
    path = scenario_copy / relative_path
    config = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    mutate(config)
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")


def _planted_key(scenario_copy, relative_path, step_number, key):
    """Step findings are keyed at the step's `config`, after the found file."""
    return f"timeline.steps[{step_number}].config ({scenario_copy / relative_path}): {key}"


def test_a_finding_is_planted_for_every_step_type():
    assert set(PLANTED_FINDINGS) == set(TIMELINE_STEPS)


def _load(path):
    with open(path, encoding="utf-8-sig") as config_file:
        return yaml.safe_load(config_file)


def _world_config_paths():
    """Every YAML file under `configs/` written as a world config (it has a `timeline`)."""
    return sorted(
        path for path in Path("configs").rglob("*.yaml")
        if isinstance(_load(path), dict) and "timeline" in _load(path)
    )


def _missing_data_dirs(world_config):
    """Data dirs a world config names that are not in this checkout (data not shipped)."""
    return [
        block["data_dir"] for block in world_config.values()
        if isinstance(block, dict) and isinstance(block.get("data_dir"), str)
        and "$" not in block["data_dir"] and not Path(block["data_dir"]).exists()
    ]


def test_world_configs_are_found():
    assert Path(SCENARIO_DIR, "config.yaml") in _world_config_paths()


@pytest.mark.parametrize("from_elsewhere", [False, True], ids=["from_repo_root", "from_elsewhere"])
@pytest.mark.parametrize("config_path", _world_config_paths(), ids=str)
def test_every_shipped_world_config_passes_preflight(config_path, from_elsewhere, tmp_path, monkeypatch):
    world_config = _load(config_path)
    missing = _missing_data_dirs(world_config)
    if missing:
        pytest.skip(f"data not in this checkout: {missing}")
    config_path = config_path.resolve()
    if from_elsewhere:
        monkeypatch.chdir(tmp_path)

    _, report = check_world_config(world_config, config_path)

    assert report.problems == []


def test_every_planted_step_finding_is_reported_in_one_run(scenario_config, tmp_path):
    scenario_copy = tmp_path / "2021"
    shutil.copytree(SCENARIO_DIR, scenario_copy)
    for relative_path, _, mutate, _ in PLANTED_FINDINGS.values():
        _plant(scenario_copy, relative_path, mutate)

    _, report = check_world_config(scenario_config, scenario_copy / "config.yaml")

    problem_keys = {finding.key for finding in report.problems}
    expected_keys = {
        _planted_key(scenario_copy, relative_path, step_number, key)
        for relative_path, step_number, _, key in PLANTED_FINDINGS.values()
    }
    assert expected_keys <= problem_keys
    assert len(report.problems) == len(PLANTED_FINDINGS)
