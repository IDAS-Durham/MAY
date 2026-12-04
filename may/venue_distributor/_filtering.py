import logging
import numpy as np
from typing import Any, Dict, List, Mapping, Sequence
from .distributor_settings import normalise_match_value
from .probability import ProbabilityConfigError, probability_cache_key
from may.utils.attribute_access import _compile_attribute, get_attribute

logger = logging.getLogger(__name__)


def person_matches_filters(person, filters: Sequence[Dict]) -> bool:
    """True when `person` passes every person filter; a person with no value (None or NaN) fails."""
    for filter_rule in filters:
        # Compiled once per attribute path; later calls hit the cache.
        person_value = _compile_attribute(filter_rule["attribute"])(person)
        if is_missing_value(person_value) or not _condition_holds(person_value, filter_rule):
            return False
    return True


def is_missing_value(value) -> bool:
    """True for a value a person filter treats as no value: None, NaN or blank text."""
    if value is None:
        return True
    if isinstance(value, (float, np.floating)):
        return bool(np.isnan(value))
    return isinstance(value, str) and not value.strip()


def numeric_filter_value(value):
    """A known (not missing) value as a float for `min`/`max`, or None when it is not a number.

    Numbers and numeric text (" 17.5 ", "1e3") convert; other text and booleans are None."""
    if isinstance(value, (bool, np.bool_)):
        return None
    try:
        number = float(value.strip() if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(number) else number


def _condition_holds(person_value, filter_rule: Dict) -> bool:
    """True when a known (not missing) `person_value` meets the filter; a `present` filter always does."""
    if filter_rule["type"] == "numerical":
        number = numeric_filter_value(person_value)
        if number is None:
            return False
        if filter_rule["min"] is not None and number < filter_rule["min"]:
            return False
        if filter_rule["max"] is not None and number > filter_rule["max"]:
            return False
    elif filter_rule["type"] == "categorical":
        # Compared normalised, as the vectorised path compares them: "1", 1 and 1.0 are one value.
        key = normalise_match_value(person_value, case_sensitive=True)
        if key not in {normalise_match_value(value, case_sensitive=True) for value in filter_rule["values"]}:
            return False
    return True


class _FilteringMixin:
    def apply_global_filters(self, people: List) -> List:
        """
        Apply the owner's global filters and exclusions to a list of people.
        Vectorized where possible if people list is large.
        """
        global_filters = self.owner.global_filters
        household_exclusions = self.owner.exclusion["households"]

        # vectorized path
        if (
            hasattr(self.owner, "population_arrays")
            and self.owner.population_arrays
            and len(people) > 1000
            and self.owner._can_vectorize_filters(global_filters)
        ):

            indices = []
            pid_to_idx = self.owner.person_id_to_index
            for p in people:
                idx = pid_to_idx.get(p.id)
                if idx is not None:
                    indices.append(idx)

            if len(indices) == len(people):
                indices_arr = np.array(indices, dtype=np.int32)
                filtered_indices = self.owner._apply_filters_vectorized(
                    indices_arr, global_filters
                )
                survivors = self.owner.population_arrays["people"][
                    filtered_indices
                ].tolist()

                # Exclusions depend on residence.properties (e.g. household
                # original_pattern), so apply them scalar-ly to the
                # already-filtered survivors.
                if household_exclusions:
                    survivors = [
                        p
                        for p in survivors
                        if not self.person_excluded(p, household_exclusions)
                    ]
                return survivors

        # Scalar fallback
        eligible = []
        filtered_by_global = 0
        filtered_by_exclusions = 0

        for person in people:
            if not person_matches_filters(person, global_filters):
                filtered_by_global += 1
                continue

            if household_exclusions and self.person_excluded(
                person, household_exclusions
            ):
                filtered_by_exclusions += 1
                continue

            eligible.append(person)

        if self.verbose:
            logger.info(
                f"Global filters: {filtered_by_global} filtered by global rules, "
                f"{filtered_by_exclusions} filtered by exclusions, {len(eligible)} eligible"
            )

        return eligible

    def person_excluded(self, person, household_exclusions: Mapping[str, Any]) -> bool:
        """Check if person's household has any excluded property value."""
        res_venue = person.residence
        if res_venue is None or res_venue.type != "household":
            return False

        if not isinstance(getattr(res_venue, "properties", None), dict):
            return False
        for property_name, exclude_value in household_exclusions.items():
            actual_value = res_venue.properties.get(property_name)
            if actual_value == exclude_value:
                if self.verbose:
                    logger.debug(
                        f"Person {person.id} excluded: household.{property_name} == '{actual_value}'"
                    )
                return True
        return False

    def apply_probability_filter(
        self, people: List, prob_config, group_name: str
    ) -> List:
        """Apply probability filtering to a list of people."""
        if not prob_config:
            return people

        if isinstance(prob_config, (int, float)):
            probability = float(prob_config)
            return [p for p in people if np.random.random() < probability]

        if prob_config.get("type") == "file":
            lookup_attr = prob_config.get("lookup_attribute", "geographical_unit.name")

            cache_key = probability_cache_key(prob_config)
            cached_data = getattr(self.owner, "probability_cache", {}).get(cache_key)

            if not cached_data:
                raise ProbabilityConfigError(
                    f"Group '{group_name}': no probabilities cached for {cache_key}. "
                    f"The file was never loaded — check probability_config."
                )

            prob_lookup = cached_data["lookup"]

            selected = []
            for person in people:
                lookup_value = get_attribute(
                    person, lookup_attr, nested_properties=False
                )
                if lookup_value not in prob_lookup:
                    raise ProbabilityConfigError(
                        f"Group '{group_name}': no probability for "
                        f"{lookup_attr}={lookup_value!r}."
                    )
                if np.random.random() < prob_lookup[lookup_value]:
                    selected.append(person)
            return selected

        return people
