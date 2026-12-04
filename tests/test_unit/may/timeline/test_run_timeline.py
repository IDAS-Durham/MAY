"""
`run_timeline` runs a parsed timeline's steps in order, building each from its parsed
result through the entry point its type names, and turns any failure into a logged
`TimelineError` the entry point exits on. It reads no config.
"""
from unittest.mock import MagicMock, patch

import pytest

from may import timeline


def parsed_step(step_type, config_file, step_class=None, parsed=None, position=1):
    return timeline.ParsedStep(
        position_key=f"timeline.steps[{position}]",
        step_type=step_type,
        step_class=step_class or timeline.TIMELINE_STEPS[step_type].step_class,
        parsed=parsed if parsed is not None else f"parsed {config_file}",
        config_path=f"/configs/{config_file}",
    )


def parsed_timeline(*steps):
    return timeline.ParsedTimeline(steps=tuple(steps))


@pytest.mark.parametrize("step_type", sorted(timeline.TIMELINE_STEPS))
def test_each_step_is_built_from_its_parsed_result_and_run_on_the_world(step_type):
    world = MagicMock()
    entry = timeline.TIMELINE_STEPS[step_type]

    with patch.object(entry.step_class, "build") as build:
        timeline.run_timeline(world, parsed_timeline(parsed_step(step_type, "step.yaml")))

    build.assert_called_once_with("parsed step.yaml")
    getattr(build.return_value, entry.run).assert_called_once_with(world)


def recording_step_class(calls, failure=None):
    """Built from any parsed result; running records the result, then raises ``failure``."""
    class RecordingStep:
        @classmethod
        def build(cls, parsed):
            step = cls()
            step.parsed = parsed
            return step

        def run(self, world):
            calls.append(self.parsed)
            if failure is not None:
                raise failure
    return RecordingStep


def registry(expected_errors=()):
    return {
        step_type: timeline.TimelineStep(step_class=object, run="run", expected_errors=expected_errors)
        for step_type in timeline.TIMELINE_STEPS
    }


def recorded_timeline(step_class, *steps):
    return parsed_timeline(*[
        parsed_step(step_type, config_file, step_class=step_class, position=position)
        for position, (step_type, config_file) in enumerate(steps, start=1)
    ])


def test_steps_run_in_the_order_parsed():
    calls = []
    step_class = recording_step_class(calls)

    with patch.dict(timeline.TIMELINE_STEPS, registry()):
        timeline.run_timeline(MagicMock(), recorded_timeline(
            step_class,
            ("attribute", "age.yaml"), ("residence_allocation", "strategy.yaml"),
            ("distributor", "pubs.yaml"), ("attribute", "income.yaml"), ("child_creator", "rooms.yaml"),
        ))

    assert calls == [
        "parsed age.yaml", "parsed strategy.yaml", "parsed pubs.yaml", "parsed income.yaml", "parsed rooms.yaml",
    ]


def test_an_empty_parsed_timeline_runs_nothing():
    timeline.run_timeline(MagicMock(), parsed_timeline())


class StepFailure(Exception):
    pass


def test_an_expected_error_logs_one_line_and_raises_a_timeline_error(caplog):
    step_class = recording_step_class([], failure=StepFailure("bad marginals"))

    with patch.dict(timeline.TIMELINE_STEPS, registry(expected_errors=(StepFailure,))), \
            pytest.raises(timeline.TimelineError) as excinfo:
        timeline.run_timeline(MagicMock(), recorded_timeline(step_class, ("attribute", "age.yaml")))

    assert isinstance(excinfo.value.__cause__, StepFailure)
    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    assert len(errors) == 1
    assert "attribute" in errors[0].getMessage()
    assert "age.yaml" in errors[0].getMessage()
    assert "bad marginals" in errors[0].getMessage()
    assert errors[0].exc_info is None


def test_an_unexpected_error_logs_its_traceback_and_raises_a_timeline_error(caplog):
    step_class = recording_step_class([], failure=KeyError("venue_id"))

    with patch.dict(timeline.TIMELINE_STEPS, registry()), \
            pytest.raises(timeline.TimelineError) as excinfo:
        timeline.run_timeline(MagicMock(), recorded_timeline(step_class, ("distributor", "pubs.yaml")))

    assert isinstance(excinfo.value.__cause__, KeyError)
    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    assert any("distributor" in record.getMessage() and "pubs.yaml" in record.getMessage()
               for record in errors)
    assert any(record.exc_info is not None for record in errors)


def test_a_build_failure_is_handled_like_a_run_failure(caplog):
    class FailingBuild:
        @classmethod
        def build(cls, parsed):
            raise StepFailure("no such venue type")

    with patch.dict(timeline.TIMELINE_STEPS, registry(expected_errors=(StepFailure,))), \
            pytest.raises(timeline.TimelineError, match="no such venue type"):
        timeline.run_timeline(MagicMock(), recorded_timeline(FailingBuild, ("child_creator", "rooms.yaml")))


def test_a_failed_step_stops_the_timeline():
    calls = []
    step_class = recording_step_class(calls, failure=KeyError("x"))

    with patch.dict(timeline.TIMELINE_STEPS, registry()), pytest.raises(timeline.TimelineError):
        timeline.run_timeline(MagicMock(), recorded_timeline(
            step_class, ("distributor", "pubs.yaml"), ("distributor", "gyms.yaml"),
        ))

    assert calls == ["parsed pubs.yaml"]


def test_each_step_runs_in_a_build_profile_stage_named_by_its_label():
    step_class = recording_step_class([])

    with patch.dict(timeline.TIMELINE_STEPS, registry()), \
            patch.object(timeline.bp, "stage") as stage:
        timeline.run_timeline(MagicMock(), recorded_timeline(
            step_class, ("distributor", "pubs.yaml"), ("child_creator", "rooms.yaml"),
        ))

    stages = [(call.args, call.kwargs["detail"]) for call in stage.call_args_list]
    assert stages == [
        (("distributor:pubs", "distributor"), "/configs/pubs.yaml"),
        (("child_creator:rooms", "child_creator"), "/configs/rooms.yaml"),
    ]
    assert stage.return_value.__enter__.call_count == 2


@pytest.mark.parametrize("step_type, header", [
    ("residence_allocation", "[RESIDENCE ALLOCATION]"),
    ("attribute", "[ATTRIBUTE]"),
    ("distributor", "[DISTRIBUTOR]"),
    ("child_creator", "[CHILD CREATOR]"),
])
def test_each_step_logs_its_header(caplog, step_type, header):
    caplog.set_level("INFO")

    with patch.dict(timeline.TIMELINE_STEPS, registry()):
        timeline.run_timeline(MagicMock(), recorded_timeline(recording_step_class([]), (step_type, "step.yaml")))

    messages = [record.getMessage() for record in caplog.records]
    assert f"{header} /configs/step.yaml" in messages
