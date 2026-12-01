"""The build timeline: which step types exist, checking a timeline, and running its steps in order."""
import logging
import os
from dataclasses import dataclass
from typing import Any, Tuple

from may.attribute_assignment import AttributeAssignmentConfig, AttributeAssignmentError
from may.preflight.config_reader import FAILED
from may.preflight.config_stage import ConfigError, ConfigStage
from may.residence.allocation_strategy import AllocationStrategy
from may.residence.household_distributor import HouseholdError
from may.utils import build_profile as bp
from may.utils import path_resolver as pr
from may.venue_child_creator import VenueChildCreator, VenueChildCreatorError
from may.venue_distributor import DistributorConfigError, DistributorStep

logger = logging.getLogger(__name__)


class TimelineError(Exception):
    """The timeline cannot run: its config cannot be used, or a step failed (already
    logged; the cause is chained)."""


@dataclass(frozen=True)
class TimelineStep:
    """What the timeline needs to check and run one step type.

    ``step_class`` is a ``ConfigStage`` whose config is the step file; ``run`` names the
    method of the built object that runs the step on the world. ``expected_errors`` are failures the entry
    point reports in its own words, so they are logged without a traceback.
    ``config_hint`` is appended to the missing-``config:`` message where the step name
    does not say what to point at."""
    step_class: Any
    run: str
    expected_errors: tuple = ()
    config_hint: str = ""


TIMELINE_STEPS = {
    "residence_allocation": TimelineStep(
        step_class=AllocationStrategy,
        run="allocate",
        expected_errors=(HouseholdError,),
        config_hint=" (e.g. configs/<scenario>/households/allocation_strategy.yaml)",
    ),
    "attribute": TimelineStep(
        step_class=AttributeAssignmentConfig,
        run="assign_attributes",
        expected_errors=(AttributeAssignmentError,),
    ),
    "distributor": TimelineStep(
        step_class=DistributorStep,
        run="allocate",
        expected_errors=(DistributorConfigError,),
    ),
    "child_creator": TimelineStep(
        step_class=VenueChildCreator,
        run="create_children",
        expected_errors=(VenueChildCreatorError,),
    ),
}


@dataclass(frozen=True)
class ParsedStep:
    """One checked step: where it is written, its type, the stage class that parsed it,
    its parsed result, and its config path as written (resolved) for labels and logs."""
    position_key: str
    step_type: str
    step_class: Any
    parsed: Any
    config_path: str


@dataclass(frozen=True)
class ParsedTimeline:
    """Every step, in the order written; only made when no step has a problem."""
    steps: Tuple[ParsedStep, ...]


class TimelineConfigError(ConfigError, TimelineError):
    """A timeline block that cannot be used."""


ABSENT_TIMELINE = (
    "not set; every config must define `timeline.enabled: true` with `timeline.steps`, "
    "including a `residence_allocation` step when households are enabled"
)


class Timeline(ConfigStage):
    """The `timeline` block: its structure, and every step preflighted with the same context."""

    display_name = "Timeline"
    config_error = TimelineConfigError
    config_key = "timeline"

    @classmethod
    def parse(cls, reader, context):
        if not reader.keys():
            reader.problem(ABSENT_TIMELINE)
            return None
        timeline_enabled = reader.true_or_false("enabled", default=False)
        if timeline_enabled is False:
            reader.problem("must be true; every config builds its world through the timeline", at="enabled")
        step_readers = reader.items("steps", give="at least one step")
        if step_readers is FAILED:
            return None
        if not reader.value("steps"):
            reader.problem("is empty; list at least one step", at="steps")
        steps = [_parse_step(step_reader, context) for step_reader in step_readers]
        _warn_households_without_residence(reader, context, steps)
        return ParsedTimeline(steps=tuple(steps))

    @classmethod
    def build(cls, parsed, **live):
        """The parsed timeline is what `run_timeline` runs."""
        return parsed


def _parse_step(step_reader, context):
    """One step's type and config, then the step's own preflight at `<step>.config`.

    A step with a problem still returns a `ParsedStep` (its `parsed` None); the report
    already fails the timeline."""
    step_type = step_reader.one_of("type", TIMELINE_STEPS, give="a step type")
    hint = TIMELINE_STEPS[step_type].config_hint if step_type is not FAILED else ""
    written_path = step_reader.name("config", give=f"a path to a YAML file{hint}")
    if step_type is FAILED or written_path is FAILED:
        return ParsedStep(step_reader.key_path, step_type, None, None, "")
    step_class = TIMELINE_STEPS[step_type].step_class
    config_path = pr.resolve(written_path)
    parsed, report = step_class.preflight(config_path, context, key_path=f"{step_reader.key_path}.config")
    step_reader.include(report)
    return ParsedStep(step_reader.key_path, step_type, step_class, parsed, config_path)


def _warn_households_without_residence(reader, context, steps):
    """A `households:` block only wires data for the `residence_allocation` step, so a
    block with no such step is almost always a mistake."""
    if not context.world_config.get("households"):
        return
    if any(step.step_type == "residence_allocation" for step in steps):
        return
    reader.root_reader("households", {}).warning(
        "configured but the timeline has no 'residence_allocation' step; households will NOT be allocated"
    )


def step_label(step_type, step_config):
    """Name a timeline step after the config file it runs, so twelve
    distributors read as twelve stages rather than one."""
    if not step_config:
        return step_type
    return f"{step_type}:{os.path.splitext(os.path.basename(step_config))[0]}"


def run_timeline(world, parsed_timeline):
    """Run a parsed timeline's steps on `world` in the order written; reads no config."""
    logger.info("")
    logger.info("=" * 60)
    logger.info("SIMULATION TIMELINE")
    logger.info("=" * 60)

    for step in parsed_timeline.steps:
        # Steps of one type are told apart by their config file, since a
        # timeline runs a dozen distributors through the same code path.
        with bp.stage(step_label(step.step_type, step.config_path), step.step_type, detail=step.config_path):
            logger.info("")
            logger.info(f"[{step.step_type.replace('_', ' ').upper()}] {step.config_path}")
            _run_step(TIMELINE_STEPS[step.step_type], step, world)


def _run_step(entry, step, world):
    """Build and run one step, raising `TimelineError` on failure. An expected error
    already says what went wrong, so only an unexpected one carries a traceback."""
    try:
        built_step = step.step_class.build(step.parsed)
        getattr(built_step, entry.run)(world)
    except entry.expected_errors as error:
        message = f"Timeline step {step.step_type!r} failed for {step.config_path}: {error}"
        logger.error(message)
        raise TimelineError(message) from error
    except Exception as error:
        message = f"Timeline step {step.step_type!r} failed for {step.config_path}: {error}"
        logger.exception(message)
        raise TimelineError(message) from error
