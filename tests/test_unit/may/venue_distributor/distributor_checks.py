"""Plain helpers running a distributor class's `parse`, or the whole `DistributorStep`."""

from pathlib import Path

import yaml

from may.preflight.config_reader import ConfigReader
from may.preflight.report import PreflightReport
from may.preflight.roots import Roots
from may.venue_distributor import DistributorConfigError, DistributorStep
from tests.test_unit.may.config_contexts import geography_context

KNOWN_GEOGRAPHY = geography_context(levels=("SGU", "MGU"))
UNKNOWN_GEOGRAPHY = geography_context(levels=None)
KEY_PATH = "timeline.steps[1].config"
# What `settings` parses to when the section is absent.
DEFAULT_RUN = {"verbose": False, "use_spatial_index": True}
# What `venue_selection` parses to when the section is absent.
DEFAULT_VENUE_SELECTION = {
    "venue_geo_level": None,
    "batch_geo_level": None,
    "locate_person_by": "geographical_unit.coordinates",
    "count": 5,
    "max_distance": 10,
    "max_distance_unit": "km",
    "search_limits": (20,),
    "respect_capacity": True,
    "consider_by": "count",
}
# What `allocation`'s shared keys parse to when the section is absent.
DEFAULT_ALLOCATION = {
    "when_full": "exclude",
    "track_capacity": True,
    "fixed_capacity": None,
    "capacity_column": None,
    "capacity_handling": {"if_missing": "ignore", "if_zero": "skip", "default_capacity": 1000},
}
# What `single_venue`'s own `allocation` keys parse to when absent.
DEFAULT_ALLOCATION_CHOICES = {
    "strategy": "random",
    "batch_by": "geo_unit",
    "deprioritize_flag": None,
    "enforce_no_empty_venues": False,
}

# What `eligibility` and `validation` parse to when the sections are absent.
DEFAULT_ELIGIBILITY = {
    "global_filters": (),
    "attributes": (),
    "exclude": {"households": {}},
    "require_unassigned": True,
    "priority_allocation": {"enabled": False, "groups": (), "priority_order": None},
}
DEFAULT_VALIDATION = {"required_person_attributes": ()}
# What `single_venue`'s `fallback` parses to when the section is absent.
DEFAULT_FALLBACK = {"strategy": "skip", "relax_params": {"distance_multiplier": 2.0, "max_iterations": 3}}


# What `single_venue`'s top-level keys parse to with only `venue_type: school` written.
DEFAULT_IDENTITY = {
    "venue_type": "school",
    "activity_map_key": "unknown",
    "subset_key": None,
    "activity_type": None,
    "special_cases": (),
}


def venue_settings(**sections):
    """`single_venue`'s resolved settings: every section at its default unless given."""
    return {
        **DEFAULT_IDENTITY,
        "run": DEFAULT_RUN,
        "venue_selection": DEFAULT_VENUE_SELECTION,
        "allocation": DEFAULT_ALLOCATION,
        "eligibility": DEFAULT_ELIGIBILITY,
        "validation": DEFAULT_VALIDATION,
        "allocation_choices": DEFAULT_ALLOCATION_CHOICES,
        "fallback": DEFAULT_FALLBACK,
        **sections,
    }


def filter_rule(attribute, type="numerical", **written):
    """A resolved filter: keys not `written` are None."""
    return {"attribute": attribute, "type": type, "min": None, "max": None, "values": None, **written}


def match_attribute(name, type, **written):
    """A resolved `eligibility.attributes` rule: keys not `written` at their defaults."""
    return {
        "name": name,
        "type": type,
        "venue_column": None,
        "venue_constraints": None,
        "case_sensitive": False,
        "matching_rules": {},
        **written,
    }

def keys(findings):
    """Finding keys with the file prefix taken off; a finding at the naming key stays whole."""
    return [finding.key.split("): ", 1)[1] if "): " in finding.key else finding.key for finding in findings]


def write(tmp_path, text, name="distributor.yaml"):
    path = tmp_path / name
    path.write_text(text)
    return str(path)


def shipped_roots(step_path):
    """Roots of the shipped world config `configs/<scenario>/config.yaml` a shipped step
    config at `step_path` belongs to."""
    world_config = Path("configs") / Path(step_path).parts[1] / "config.yaml"
    with open(world_config, encoding="utf-8") as stream:
        data_root = yaml.safe_load(stream).get("data_root")
    return Roots.for_world_config(world_config, data_root=data_root)


def parse_report(distributor_class, path, context=UNKNOWN_GEOGRAPHY, roots=None):
    """The report from loading `path` as a step file and running `distributor_class.parse` on
    it; `roots` the world config's (default: a stand-in in the working dir)."""
    report = PreflightReport()
    reader = ConfigReader({}, "", report, roots).root_config_file(KEY_PATH, str(Path(path).absolute()))
    if not reader.failed:
        distributor_class.parse(reader, context)
    return report


def from_config(path, context=UNKNOWN_GEOGRAPHY):
    return DistributorStep.from_config(path, context, key_path=KEY_PATH)


def build_distributor(config_mapping, context=UNKNOWN_GEOGRAPHY):
    """The distributor `DistributorStep` parses and builds from `config_mapping`, written in
    code rather than a file; raises `DistributorConfigError` on any problem."""
    report = PreflightReport()
    reader = ConfigReader({}, "", report).root_reader(KEY_PATH, config_mapping)
    parsed = DistributorStep.parse(reader, context)
    if report.has_problems:
        raise DistributorConfigError(report.body(), report)
    return DistributorStep.build(parsed)
