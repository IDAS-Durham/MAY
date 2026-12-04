"""
The `Timeline` config stage checks a timeline block's structure and preflights every
step with the same context, keyed `timeline.steps[N].config (<file>)`. Its result is a
`ParsedTimeline`, or `None` when any structure or step problem is found.
"""
from pathlib import Path
from unittest.mock import patch

import pytest

from may import timeline
from may.geography.geography import Geography
from may.preflight.config_stage import ConfigError
from may.preflight.context import ConfigContext
from may.preflight.report import PreflightReport
from tests.test_unit.may.config_contexts import geography_context


CONSTANT_ATTRIBUTE = str(Path(__file__).parents[3] / "test_data" / "preflight" / "constant_attribute.yaml")
# An attribute step whose config passes preflight.
PASSING_STEP = {"type": "attribute", "config": CONSTANT_ATTRIBUTE}
STEP_TYPES = "attribute, child_creator, distributor, residence_allocation"


def keys(findings):
    return [finding.key for finding in findings]


def lines(findings):
    return [f"{finding.key}: {finding.message}" for finding in findings]


def enabled(*steps):
    return {"enabled": True, "steps": list(steps)}


def preflight(timeline_block, context=None):
    return timeline.Timeline.preflight(timeline_block, context or ConfigContext())


class FlaggingStep:
    """Step class whose preflight reports one problem under an inner key of its file."""
    @staticmethod
    def preflight(config_path, context, key_path=None, folder=None):
        report = PreflightReport()
        report.problem(f"{key_path} ({Path(config_path).name}): distribution_strategy", "unknown")
        return None, report


def recording_registry(seen):
    """Every step type parses to `("parsed", <file name>)` and records the context it saw."""
    def preflight_step(config_path, context, key_path=None, folder=None):
        seen.append(context)
        return ("parsed", Path(config_path).name), PreflightReport()

    step_class = type("RecordingStep", (), {"preflight": staticmethod(preflight_step)})
    return {
        step_type: timeline.TimelineStep(step_class=step_class, run="run")
        for step_type in timeline.TIMELINE_STEPS
    }


def registry_of(step_class):
    return {
        step_type: timeline.TimelineStep(step_class=step_class, run="allocate")
        for step_type in timeline.TIMELINE_STEPS
    }


# --- the parsed timeline -------------------------------------------------------------


def test_a_passing_timeline_parses_to_its_steps_in_order():
    seen = []
    timeline_block = enabled(
        {"type": "distributor", "config": "pubs.yaml"},
        {"type": "attribute", "config": "age.yaml"},
    )

    registry = recording_registry(seen)
    with patch.dict(timeline.TIMELINE_STEPS, registry):
        parsed, report = preflight(timeline_block)

    assert report.problems == []
    assert [(step.position_key, step.step_type, step.parsed) for step in parsed.steps] == [
        ("timeline.steps[1]", "distributor", ("parsed", "pubs.yaml")),
        ("timeline.steps[2]", "attribute", ("parsed", "age.yaml")),
    ]
    assert parsed.steps[0].step_class is registry["distributor"].step_class
    assert parsed.steps[0].config_path.endswith("pubs.yaml")


def test_every_step_is_preflighted_with_the_timeline_context():
    seen = []
    context = geography_context(world_config={"households": {"data_dir": "d"}})

    with patch.dict(timeline.TIMELINE_STEPS, recording_registry(seen)):
        preflight(enabled({"type": "attribute", "config": "a.yaml"}, {"type": "attribute", "config": "b.yaml"}), context)

    assert seen == [context, context]


def test_a_real_step_parses_to_its_stage_result():
    parsed, report = preflight(enabled(PASSING_STEP))

    assert report.problems == []
    (step,) = parsed.steps
    assert step.step_class is timeline.AttributeAssignmentConfig
    assert step.parsed.config_mapping["attributes"] == [{"name": "flag"}]


def test_one_step_problem_fails_the_whole_timeline():
    with patch.dict(timeline.TIMELINE_STEPS, registry_of(FlaggingStep)):
        parsed, report = preflight(enabled({"type": "distributor", "config": "pubs.yaml"}))

    assert parsed is None
    assert len(report.problems) == 1


def test_a_structure_problem_fails_the_whole_timeline():
    parsed, report = preflight({"enabled": False, "steps": [PASSING_STEP]})

    assert parsed is None
    assert keys(report.problems) == ["timeline.enabled"]


def test_from_config_raises_with_the_uniform_header():
    with pytest.raises(timeline.TimelineConfigError) as excinfo:
        timeline.Timeline.from_config({"enabled": False, "steps": [PASSING_STEP]}, ConfigContext())

    assert isinstance(excinfo.value, ConfigError)
    assert isinstance(excinfo.value, timeline.TimelineError)
    assert str(excinfo.value).startswith("Timeline config cannot be used: 1 problem.")


# --- structure -----------------------------------------------------------------------


@pytest.mark.parametrize("timeline_block", [{}], ids=["absent_or_empty"])
def test_an_absent_timeline_is_one_problem_naming_what_to_write(timeline_block):
    _, report = preflight(timeline_block)

    assert keys(report.problems) == ["timeline"]
    assert report.problems[0].message.startswith("not set; every config must define `timeline.enabled: true`")


@pytest.mark.parametrize("timeline_block, expected", [
    (None, "timeline: left blank; give a value"),
    ("timeline", "timeline: must be a mapping; got text 'timeline'"),
    (["a"], "timeline: must be a mapping; got a list"),
    ({"enabled": False, "steps": [PASSING_STEP]},
     "timeline.enabled: must be true; every config builds its world through the timeline"),
    ({"enabled": "yes", "steps": [PASSING_STEP]},
     "timeline.enabled: must be true or false; got text 'yes'"),
    ({"enabled": True}, "timeline.steps: not set; give at least one step"),
    ({"enabled": True, "steps": None}, "timeline.steps: left blank; give at least one step"),
    ({"enabled": True, "steps": []}, "timeline.steps: is empty; list at least one step"),
    ({"enabled": True, "steps": "residence_allocation"},
     "timeline.steps: must be a list; got text 'residence_allocation'"),
    ({"enabled": True, "steps": {"type": "attribute"}}, "timeline.steps: must be a list; got a mapping"),
], ids=["blank", "text", "list", "disabled", "enabled_not_bool", "no_steps", "blank_steps", "empty_steps",
        "steps_text", "steps_mapping"])
def test_an_unrunnable_timeline_is_one_problem(timeline_block, expected):
    _, report = preflight(timeline_block)

    assert lines(report.problems) == [expected]


@pytest.mark.parametrize("step, shown", [
    ("attribute", "text 'attribute'"), (["attribute", "age.yaml"], "a list"),
], ids=["text", "list"])
def test_a_step_that_is_not_a_mapping_is_a_problem(step, shown):
    _, report = preflight(enabled(step))

    assert lines(report.problems) == [f"timeline.steps[1]: must be a mapping; got {shown}"]


def test_a_blank_step_is_a_problem():
    _, report = preflight(enabled(None))

    assert keys(report.problems) == ["timeline.steps[1]"]


def test_an_unknown_step_type_lists_the_valid_ones():
    _, report = preflight(enabled({"type": "attribut", "config": "age.yaml"}))

    assert lines(report.problems) == [
        f"timeline.steps[1].type: must be one of {STEP_TYPES}; got text 'attribut'"
    ]


@pytest.mark.parametrize("step_type, shown", [
    (["attribute"], "a list"), ({"attribute": 1}, "a mapping"),
], ids=["list", "mapping"])
def test_a_step_type_that_is_a_list_or_mapping_is_a_problem(step_type, shown):
    _, report = preflight(enabled({"type": step_type, "config": "age.yaml"}))

    assert lines(report.problems) == [f"timeline.steps[1].type: must be one of {STEP_TYPES}; got {shown}"]


def test_an_absent_step_type_is_a_problem():
    _, report = preflight(enabled({"config": "age.yaml"}))

    assert lines(report.problems) == ["timeline.steps[1].type: not set; give a step type"]


@pytest.mark.parametrize("config", [["age.yaml"], {"file": "age.yaml"}], ids=["list", "mapping"])
def test_a_config_that_is_a_list_or_mapping_is_a_problem(config):
    _, report = preflight(enabled({"type": "attribute", "config": config}))

    assert keys(report.problems) == ["timeline.steps[1].config"]
    assert report.problems[0].message.startswith("must be text; got a ")


@pytest.mark.parametrize("step_type", sorted(timeline.TIMELINE_STEPS))
@pytest.mark.parametrize("empty, opening", [
    ("absent", "not set"), (None, "left blank"), ("", "must not be empty"),
])
def test_every_step_type_reports_a_missing_config(step_type, empty, opening):
    step = {"type": step_type} if empty == "absent" else {"type": step_type, "config": empty}

    _, report = preflight(enabled(step))

    assert keys(report.problems) == ["timeline.steps[1].config"]
    assert report.problems[0].message.startswith(f"{opening}; give a path to a YAML file")


def test_residence_allocation_keeps_its_example_path():
    _, report = preflight(enabled({"type": "residence_allocation"}))

    assert "allocation_strategy.yaml" in report.problems[0].message


def test_several_structure_problems_are_all_reported():
    timeline_block = {"enabled": False, "steps": [
        PASSING_STEP,
        {"type": "attribut", "config": "income.yaml"},
        {"type": "distributor"},
    ]}

    _, report = preflight(timeline_block)

    assert keys(report.problems) == [
        "timeline.enabled",
        "timeline.steps[2].type",
        "timeline.steps[3].config",
    ]


def test_a_step_not_a_mapping_leaves_the_other_steps_unchecked():
    timeline_block = {"enabled": True, "steps": [
        "distributor",
        {"type": "attribut", "config": "income.yaml"},
    ]}

    _, report = preflight(timeline_block)

    assert keys(report.problems) == ["timeline.steps[1]"]


# --- step findings -------------------------------------------------------------------


def test_step_findings_are_keyed_at_the_step_config_and_its_file():
    timeline_block = enabled(
        {"type": "distributor", "config": "pubs.yaml"},
        {"type": "child_creator", "config": "rooms/classrooms.yaml"},
    )

    with patch.dict(timeline.TIMELINE_STEPS, registry_of(FlaggingStep)):
        _, report = preflight(timeline_block)

    assert keys(report.problems) == [
        "timeline.steps[1].config (pubs.yaml): distribution_strategy",
        "timeline.steps[2].config (classrooms.yaml): distribution_strategy",
    ]


def test_a_step_with_a_structure_problem_is_not_preflighted():
    with patch.dict(timeline.TIMELINE_STEPS, registry_of(FlaggingStep)):
        _, report = preflight(enabled({"type": "distributor"}))

    assert keys(report.problems) == ["timeline.steps[1].config"]


def test_steps_are_still_preflighted_when_the_timeline_is_disabled():
    with patch.dict(timeline.TIMELINE_STEPS, registry_of(FlaggingStep)):
        _, report = preflight({"enabled": False, "steps": [{"type": "distributor", "config": "pubs.yaml"}]})

    assert keys(report.problems) == [
        "timeline.enabled", "timeline.steps[1].config (pubs.yaml): distribution_strategy",
    ]


def test_a_step_geo_level_is_checked_against_the_context_geography(tmp_path):
    distributor_path = tmp_path / "schools.yaml"
    distributor_path.write_text(
        "venue_type: school\nactivity_map_key: primary_activity\nvenue_selection:\n  venue_geo_level: LSOA\n"
    )

    _, report = preflight(enabled({"type": "distributor", "config": str(distributor_path)}), geography_context())

    assert keys(report.problems) == [
        f"timeline.steps[1].config ({distributor_path}): venue_selection.venue_geo_level"
    ]


# --- the households warning ----------------------------------------------------------


def test_a_households_block_without_a_residence_step_is_a_warning():
    context = ConfigContext(world_config={"households": {"data_dir": "d"}})

    parsed, report = preflight(enabled(PASSING_STEP), context)

    assert parsed is not None
    assert report.problems == []
    assert keys(report.warnings) == ["households"]
    assert "residence_allocation" in report.warnings[0].message


def test_a_households_block_with_a_residence_step_does_not_warn():
    context = ConfigContext(world_config={"households": {"data_dir": "d"}})

    with patch.dict(timeline.TIMELINE_STEPS, recording_registry([])):
        _, report = preflight(enabled({"type": "residence_allocation", "config": "s.yaml"}), context)

    assert report.warnings == []


def test_no_households_block_does_not_warn():
    _, report = preflight(enabled(PASSING_STEP))

    assert report.warnings == []


def test_the_residence_step_reads_households_from_the_context_world_config():
    context = ConfigContext(world_config={"households": None}, results={Geography: None})

    _, report = preflight(enabled({"type": "residence_allocation", "config": "s.yaml"}), context)

    assert lines(report.problems) == ["households: left blank; give a value"]


def creator_step(tmp_path, name, parent, child):
    path = tmp_path / name
    path.write_text(f"parent_venue_type: {parent}\nchild_venue_type: {child}\n")
    return {"type": "child_creator", "config": str(path)}


def test_a_venue_type_made_by_a_later_step_is_accepted(tmp_path):
    distributor = tmp_path / "teachers.yaml"
    distributor.write_text("venue_type: classroom\n")
    timeline_block = enabled(
        {"type": "distributor", "config": str(distributor)},
        creator_step(tmp_path, "classrooms.yaml", "school", "classroom"),
    )

    _, report = preflight(timeline_block, geography_context())

    assert report.problems == []
