"""Preflight coordinator: run every block stage's preflight in build order.

The one module that lists the block stages; it holds no checks of its own."""

import logging
import os
from typing import Optional, Union

from may.geography.geography import Geography
from may.geography.venue_manager import VenueManager
from may.population.population import PopulationManager
from may.preflight.config_stage import PreflightError
from may.preflight.config_reader import FAILED, ConfigReader
from may.preflight.context import STAND_IN_CONFIG_NAME, ConfigContext
from may.preflight.report import PreflightReport
from may.preflight.roots import FAILED_ROOT, ROOT_NAMES, Roots
from may.relationships.romantic_relationships.romantic_distributor import RomanticDistributor
from may.serialization.world_serializer import WorldSerializer
from may.timeline import Timeline
from may.utils import path_resolver as pr

logger = logging.getLogger("preflight")

# Build order: each stage's checks see the results of the stages before it.
BLOCK_STAGES = (Geography, PopulationManager, VenueManager, WorldSerializer, Timeline, RomanticDistributor)


def parse_roots(config: dict, config_path: Union[str, os.PathLike], report: PreflightReport) -> Roots:
    """The roots `config` sets, relative ones against `config_path`'s folder. A root with a
    problem is `FAILED_ROOT`, so its uses record nothing more."""
    reader = ConfigReader({}, "", report).root_reader("", config)
    written = {}
    for name in ROOT_NAMES:
        value = reader.name(name, default=None, give="a path")
        written[name] = FAILED_ROOT if value is FAILED else value
    return Roots.for_world_config(config_path, **written)


def check_world_config(config: dict, config_path: Optional[Union[str, os.PathLike]] = None):
    """`(context, report)` for a whole world config, loading no data. No logging, no raising.

    `config_path` is the world config's file; relative paths and roots are found against its
    folder. A config built in code may leave it out: it then stands in a file in the working dir.
    A failed stage is `None` in the context; later stages still parse."""
    if config_path is None:
        config_path = os.path.join(os.getcwd(), STAND_IN_CONFIG_NAME)
    roots_report = PreflightReport()
    roots = parse_roots(config, config_path, roots_report)
    # Transitional: paths not yet resolved by the reader still use the singleton.
    pr.init(**roots.as_resolver_roots())
    context = ConfigContext(world_config=config, roots=roots)
    reports = [roots_report]
    for stage in BLOCK_STAGES:
        result, report = stage.preflight(config.get(stage.config_key, {}), context)
        context = context.with_result(stage, result)
        reports.append(report)
    return context, PreflightReport.merge(*reports)


def run_preflight(config: dict, config_path: Union[str, os.PathLike]) -> ConfigContext:
    """The checked context of the world config read from `config_path`. Logs the report once,
    at WARNING if it has any finding, else INFO; `PreflightError` if any problem."""
    context, report = check_world_config(config, config_path)
    has_findings = bool(report.problems or report.warnings)
    logger.log(logging.WARNING if has_findings else logging.INFO, report.format())
    if report.has_problems:
        raise PreflightError(report)
    return context
