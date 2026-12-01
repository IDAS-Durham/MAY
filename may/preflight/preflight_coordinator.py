"""Preflight coordinator: run every block stage's preflight in build order.

The one module that lists the block stages; it holds no checks of its own."""

import logging

from may.geography.geography import Geography
from may.geography.venue_manager import VenueManager
from may.population.population import PopulationManager
from may.preflight.config_stage import PreflightError
from may.preflight.context import ConfigContext
from may.preflight.report import PreflightReport
from may.serialization.world_serializer import WorldSerializer
from may.timeline import Timeline

logger = logging.getLogger("preflight")

# Build order: each stage's checks see the results of the stages before it.
BLOCK_STAGES = (Geography, PopulationManager, VenueManager, WorldSerializer, Timeline)


def check_world_config(config: dict):
    """`(context, report)` for a whole world config, loading no data. Pure: no logging, no raising.

    A failed stage is `None` in the context; later stages still parse."""
    context = ConfigContext(world_config=config)
    reports = []
    for stage in BLOCK_STAGES:
        result, report = stage.preflight(config.get(stage.config_key, {}), context)
        context = context.with_result(stage, result)
        reports.append(report)
    return context, PreflightReport.merge(*reports)


def run_preflight(config: dict) -> ConfigContext:
    """The checked context of a world config. Logs the report once, at WARNING if it has any
    finding, else INFO; `PreflightError` if any problem."""
    context, report = check_world_config(config)
    has_findings = bool(report.problems or report.warnings)
    logger.log(logging.WARNING if has_findings else logging.INFO, report.format())
    if report.has_problems:
        raise PreflightError(report)
    return context
