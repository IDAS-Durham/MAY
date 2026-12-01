"""Warn about person attributes a distributor step reads that no person has, and about values
a `min`/`max` filter cannot read as a number.

A misspelt path, or text such as 'unknown' under a bound, makes people fail a filter silently. Each distributor runs
this check once when it starts, in the main process, before distribution; the step then runs
unchanged.
"""

import difflib
import logging
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from may.population.person import Person
from may.utils.attribute_access import _MISSING, _compile_attribute, _resolve_attribute

from ._filtering import is_missing_value, numeric_filter_value

logger = logging.getLogger(__name__)

_BUILT_IN_ATTRIBUTES = (*Person.__slots__, "residence", "residence_type")


def filter_paths(filters: Iterable[Mapping[str, Any]]) -> Tuple[str, ...]:
    """The person attribute path each resolved filter reads."""
    return tuple(rule["attribute"] for rule in filters)


def numerical_filter_paths(filters: Iterable[Mapping[str, Any]]) -> Tuple[str, ...]:
    """The person attribute path each resolved `min`/`max` filter reads."""
    return tuple(rule["attribute"] for rule in filters if rule["type"] == "numerical")


def _sections_by_path(reads: Mapping[str, Sequence[str]]) -> Dict[str, List[str]]:
    sections_by_path: Dict[str, List[str]] = {}
    for section, paths in reads.items():
        for path in paths:
            sections = sections_by_path.setdefault(path, [])
            if section not in sections:
                sections.append(section)
    return sections_by_path


def _attribute_names(people: Iterable[Any]) -> List[str]:
    """Names a person attribute path could be: built-ins, `properties` keys and `residence.` paths."""
    names = set(_BUILT_IN_ATTRIBUTES)
    for person in people:
        properties = getattr(person, "properties", None)
        if isinstance(properties, dict):
            for key in properties:
                names.update((str(key), f"properties.{key}"))
        residence = getattr(person, "residence", None)
        if hasattr(residence, "__dict__"):
            names.update(f"residence.{name}" for name in vars(residence) if not name.startswith("_"))
        residence_properties = getattr(residence, "properties", None)
        if isinstance(residence_properties, dict):
            names.update(f"residence.{key}" for key in residence_properties)
    return sorted(names)


def warn_about_attributes_nobody_has(
    reads: Mapping[str, Sequence[str]], config_path: Optional[Any], people: Iterable[Any]
) -> None:
    """Log one warning per path in `reads` (YAML section → person attribute paths) that
    resolves for no person in `people`, naming every section reading it and the closest name.

    A path counts as had when it resolves to anything for one person, `None` included."""
    absent = _sections_by_path(reads)
    if not absent:
        return
    people = list(people)
    getters = {path: _resolve_attribute(path) for path in absent}
    for person in people:
        for path in [path for path in absent if getters[path](person) is not _MISSING]:
            del absent[path]
        if not absent:
            return
    candidates = _attribute_names(people)
    source = config_path if config_path is not None else "distributor config"
    for path, sections in absent.items():
        message = f"{source}: no person has attribute '{path}' (read by {', '.join(sections)})"
        closest = difflib.get_close_matches(path, candidates, n=1)
        if closest:
            message += f"; did you mean '{closest[0]}'?"
        logger.warning(message)


def warn_about_non_numeric_values(
    reads: Mapping[str, Sequence[str]], config_path: Optional[Any], people: Iterable[Any]
) -> None:
    """Log one warning per path in `reads` (YAML section → paths `min`/`max` filters read)
    where people have a value that is not a number, giving the count and the first such value.

    No value (absent, None, NaN, blank text) and numeric text do not count."""
    sections_by_path = _sections_by_path(reads)
    if not sections_by_path:
        return
    getters = {path: _compile_attribute(path) for path in sections_by_path}
    counts = {path: 0 for path in sections_by_path}
    examples: Dict[str, Any] = {}
    for person in people:
        for path, getter in getters.items():
            value = getter(person)
            if is_missing_value(value) or numeric_filter_value(value) is not None:
                continue
            counts[path] += 1
            examples.setdefault(path, value)
    source = config_path if config_path is not None else "distributor config"
    for path, count in counts.items():
        if not count:
            continue
        who = "1 person has" if count == 1 else f"{count} people have"
        logger.warning(
            f"{source}: {who} a value for '{path}' that is not a number, e.g. {examples[path]!r} "
            f"(read by {', '.join(sections_by_path[path])} as min/max); they fail those filters"
        )
