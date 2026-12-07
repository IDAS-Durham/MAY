import logging
import numpy as np
from typing import List, Dict, Tuple, Optional, Any
from may.utils.attribute_access import get_attribute
from may.venue_distributor.distributor_settings import normalise_match_value

logger = logging.getLogger(__name__)
SELECT_VENUE_STRATEGIES = {
    "random",
    "closest",
    "proportional",
    "closest_balanced",
    "largest_capacity",
}


class _MatchingMixin:
    def build_attribute_index(self, venues: List):
        """
        Pre-process venue attributes for fast filtering.
        """
        attributes = self.owner.config["eligibility"]["attributes"]

        # Reset and initialize basic indices
        self.venue_attribute_cache = {}
        self.categorical_index = {}
        self.num_constraints = {}
        self.venue_id_to_idx = {id(v): i for i, v in enumerate(venues)}

        if not attributes:
            self.attribute_index_built = True
            return

        # Pre-filter rules to those that actually have venue components
        active_rules = []
        for rule in attributes:
            attr_name = rule["name"]
            attr_type = rule["type"]

            if attr_type == "numerical" and rule["venue_constraints"]:
                v_con = rule["venue_constraints"]
                active_rules.append(
                    {
                        "name": attr_name,
                        "type": "numerical",
                        "min_col": v_con["min_column"],
                        "max_col": v_con["max_column"],
                    }
                )
                # Initialize arrays with int32 min/max as "no constraint" sentinels
                _INT32_MIN = np.iinfo(np.int32).min
                _INT32_MAX = np.iinfo(np.int32).max
                self.num_constraints[attr_name] = {
                    "min": np.full(len(venues), _INT32_MIN, dtype=np.int32),
                    "max": np.full(len(venues), _INT32_MAX, dtype=np.int32),
                }
            elif attr_type == "categorical" and rule["venue_column"]:
                active_rules.append(
                    {
                        "name": attr_name,
                        "type": "categorical",
                        "col": rule["venue_column"],
                        "case_sensitive": rule["case_sensitive"],
                        "rules": rule["matching_rules"],
                    }
                )

        if not active_rules:
            self.attribute_index_built = True
            return

        # Single pass over venues
        for i, venue in enumerate(venues):
            v_props = venue.properties
            v_id = id(venue)

            for rule in active_rules:
                attr_name = rule["name"]

                if rule["type"] == "numerical":
                    min_val = v_props.get(rule["min_col"]) if rule["min_col"] else None
                    max_val = v_props.get(rule["max_col"]) if rule["max_col"] else None

                    if min_val is not None and min_val != "":
                        self.num_constraints[attr_name]["min"][i] = int(float(min_val))
                    if max_val is not None and max_val != "":
                        self.num_constraints[attr_name]["max"][i] = int(float(max_val))

                else:  # categorical
                    venue_value = normalise_match_value(v_props.get(rule["col"]), rule["case_sensitive"])
                    for person_value in rule["rules"].get(venue_value, ()):
                        self.categorical_index.setdefault((attr_name, person_value), set()).add(v_id)

        self.numerical_match_rules = [
            r for r in active_rules if r["type"] == "numerical"
        ]
        self.indexed_categorical_rules = [
            r for r in active_rules if r["type"] == "categorical"
        ]

        self.attribute_index_built = True

        if self.verbose:
            logger.info(
                f"Built attribute index for {len(venues)} venues with {len(attributes)} attributes"
            )
            if self.categorical_index:
                logger.info(
                    f"Built categorical index: {len(self.categorical_index)} unique value combinations"
                )

    def filter_venues_with_expansion(
        self,
        person,
        venues: List,
        initial_pool: List,
        location: Tuple[float, float],
        search_limits: List[int],
        person_attrs: Optional[Dict] = None,
    ) -> List:
        """
        Filter venues for a person.
        """
        # Tier 1: Try the initial pool (fast path)
        eligible = self.filter_venues_by_person(
            person, initial_pool, person_attrs=person_attrs
        )
        if eligible:
            return eligible

        # Expansion Tiers: Only triggered if explicitly configured and initial failed
        # Performance trade-off: skip people when the initial pool fails, keeping searches bounded.
        if self.owner.config["venue_selection"]["consider_by"] == "count":
            # Strict mode: expand only when multiple search limits are configured
            if len(search_limits) <= 1:
                return []

            for search_count in search_limits:
                # Skip if already tried this many or fewer
                if search_count <= len(initial_pool):
                    continue

                # RESTRAIN EXPANSION: Max 100 venues for performance
                limit = min(search_count, 100)

                if self.verbose:
                    logger.debug(
                        f"Expanding search for person {person.id} to k={limit}"
                    )

                expanded_pool = self.owner._find_closest_venues(
                    location,
                    self.owner.venue_type,
                    limit,
                    allowed_venue_ids=getattr(self.owner, "venue_ids", None),
                )
                eligible = self.filter_venues_by_person(
                    person, expanded_pool, person_attrs=person_attrs
                )

                if eligible:
                    return eligible

                # If we've reached the safety cap, stop expanding
                if limit >= 100:
                    break

        return []

    def filter_venues_by_person(
        self, person, venues: List, person_attrs: Optional[Dict] = None
    ) -> List:
        """Filter venues based on person's attributes (age, gender, etc.)."""
        match_attrs = self.owner.config["eligibility"]["attributes"]

        # Step 1: Pre-filter using categorical index
        venues = self.prefilter_venues_by_categorical(
            person, venues, person_attrs=person_attrs
        )
        if not venues:
            return []

        # Step 2: Filter remaining venues by other attributes
        eligible_venues = []
        for venue in venues:
            if self.venue_accepts_person(
                person, venue, match_attrs, person_attrs=person_attrs
            ):
                eligible_venues.append(venue)

        return eligible_venues

    def venue_accepts_person(
        self,
        person,
        venue,
        attribute_rules: Tuple[Dict, ...],
        person_attrs: Optional[Dict] = None,
    ) -> bool:
        """Check if venue accepts person based on attribute rules using pre-computed arrays."""
        v_id = id(venue)
        v_idx = self.venue_id_to_idx.get(v_id)

        if v_idx is None:
            return self.venue_accepts_person_uncached(person, venue, attribute_rules)

        # Separate loops and pre-defined lists avoid dictionary lookups on 'rule'
        for rule in self.numerical_match_rules:
            attr_name = rule["name"]
            if attr_name in self.num_constraints:
                person_value = self._get_person_attr(person, attr_name, person_attrs)
                if person_value is None:
                    return False

                constraints = self.num_constraints[attr_name]
                # Direct array access is much faster than dict lookup
                v_min = constraints["min"][v_idx]
                if v_min != np.iinfo(np.int32).min and person_value < v_min:
                    return False

                v_max = constraints["max"][v_idx]
                if v_max != np.iinfo(np.int32).max and person_value > v_max:
                    return False

        return True

    def venue_accepts_person_uncached(
        self, person, venue, attribute_rules: Tuple[Dict, ...]
    ) -> bool:
        """Fallback for venues without cache."""
        for rule in attribute_rules:
            person_value = get_attribute(person, rule["name"])

            if rule["type"] == "numerical":
                if person_value is None:
                    return False
                if not self._check_numerical_constraint(person_value, venue, rule):
                    return False
            elif rule["type"] == "categorical":
                if not self._check_categorical_constraint(person_value, venue, rule):
                    return False
        return True

    def prefilter_venues_by_categorical(
        self, person, venues: List, person_attrs: Optional[Dict] = None
    ) -> List:
        """Pre-filter venues using categorical index for massive speedup.

        Venues the index has not seen pass through to the uncached check."""
        if not self.attribute_index_built or not self.indexed_categorical_rules:
            return venues

        filtered_ids = None
        for rule in self.indexed_categorical_rules:
            person_value = normalise_match_value(
                self._get_person_attr(person, rule["name"], person_attrs), rule["case_sensitive"]
            )
            accepting_ids = self.categorical_index.get((rule["name"], person_value), set())
            filtered_ids = accepting_ids if filtered_ids is None else filtered_ids & accepting_ids

        return [
            v for v in venues
            if id(v) in filtered_ids or id(v) not in self.venue_id_to_idx
        ]

    def select_venue(
        self, person, venues: List, person_location: Tuple[float, float]
    ) -> Optional[Any]:
        """Select final venue from eligible list based on strategy."""
        if not venues:
            return None

        strategy = self.owner.config["allocation_choices"]["strategy"]
        if strategy == "random":
            return np.random.choice(venues)
        elif strategy == "closest":
            valid_venues = [v for v in venues if v.coordinates]
            if not valid_venues:
                raise ValueError(
                    f"allocation.strategy 'closest' needs venue coordinates, and none "
                    f"of the {len(venues)} candidate venues has any."
                )

            # Use scalar math for small sets, vectorized for large sets
            if len(valid_venues) < 50:
                return min(
                    valid_venues,
                    key=lambda v: self.owner._haversine_distance(
                        person_location, v.coordinates
                    ),
                )
            else:
                coords = np.array([v.coordinates for v in valid_venues])
                dists = self.owner._haversine_distance_vectorized(
                    person_location, coords
                )
                return valid_venues[np.argmin(dists)]
        elif strategy == "proportional":
            valid = [v for v in venues if v.coordinates]
            if not valid:
                raise ValueError(
                    f"allocation.strategy 'proportional' needs venue coordinates, and "
                    f"none of the {len(venues)} candidate venues has any."
                )

            # Use scalar math for small sets, vectorized for large sets
            if len(valid) < 50:
                dists = [
                    self.owner._haversine_distance(person_location, v.coordinates)
                    for v in valid
                ]
            else:
                coords = np.array([v.coordinates for v in valid])
                dists = self.owner._haversine_distance_vectorized(
                    person_location, coords
                )

            weights = np.array([1.0 / (d + 0.1) for d in dists])
            return np.random.choice(valid, p=weights / weights.sum())
        elif strategy == "closest_balanced":
            valid = [v for v in venues if v.coordinates]
            if not valid:
                return np.random.choice(venues)

            if len(valid) < 50:
                dists = np.array(
                    [
                        self.owner._haversine_distance(person_location, v.coordinates)
                        for v in valid
                    ]
                )
            else:
                coords = np.array([v.coordinates for v in valid])
                dists = self.owner._haversine_distance_vectorized(
                    person_location, coords
                )

            dist_weights = 1.0 / (dists + 0.1)

            # Factor in remaining capacity
            remaining_caps = np.array(
                [self.owner._get_remaining_capacity(v) for v in valid], dtype=np.float64
            )

            total_cap = max(self.owner._get_venue_capacity(valid[0]), 1)
            cap_weights = remaining_caps / total_cap

            weights = dist_weights * cap_weights
            weight_sum = weights.sum()

            if weight_sum <= 0:
                # All venues full — fall back to closest
                return valid[np.argmin(dists)]

            probs = weights / weight_sum
            return np.random.choice(valid, p=probs)
        elif strategy == "largest_capacity":
            return max(venues, key=lambda v: self.owner._get_venue_capacity(v))

        raise ValueError(
            f"allocation.strategy {strategy!r} is not available on this allocation "
            f"path; expected one of {sorted(SELECT_VENUE_STRATEGIES)}. "
            f"'capacity_proportional' is implemented only for batched allocation "
            f"by geo unit."
        )

    def find_eligible_venues_for_location(
        self, location: Tuple[float, float], venues: List, venue_selection=None
    ) -> List:
        """Candidate venues under `venue_selection`, by default the distributor's own."""
        selection = venue_selection or self.owner.config["venue_selection"]
        consider_by = selection["consider_by"]

        if consider_by == "count":
            count = selection["count"]
            return self.owner._find_closest_venues(
                location,
                self.owner.venue_type,
                count,
                allowed_venue_ids=getattr(self.owner, "venue_ids", None),
            )

        elif consider_by == "distance":
            max_dist = selection["max_distance"]
            unit = selection["max_distance_unit"]
            if unit == "miles":
                max_dist *= 1.60934
            elif unit == "meters":
                max_dist /= 1000

            eligible = []
            valid = [v for v in venues if v.coordinates]
            if valid:
                coords = np.array([v.coordinates for v in valid])
                dists = self.owner._haversine_distance_vectorized(location, coords)
                eligible = [v for v, d in zip(valid, dists) if d <= max_dist]
            else:
                eligible = []

            return eligible

        return venues

    def _get_person_attr(
        self, person, attr_name: str, person_attrs: Optional[Dict]
    ) -> Any:
        """
        Get person attribute using the distributor's lookup method.
        """
        if person_attrs and attr_name in person_attrs:
            return person_attrs[attr_name]

        return get_attribute(person, attr_name)

    def _check_numerical_constraint(self, val, venue, rule: Dict) -> bool:
        constraints = rule["venue_constraints"] or {"min_column": None, "max_column": None}
        min_v = (
            venue.properties.get(constraints["min_column"])
            if constraints["min_column"]
            else None
        )
        max_v = (
            venue.properties.get(constraints["max_column"])
            if constraints["max_column"]
            else None
        )
        if min_v is not None and val < min_v:
            return False
        if max_v is not None and val > max_v:
            return False
        return True

    def _check_categorical_constraint(self, val, venue, rule: Dict) -> bool:
        venue_value = normalise_match_value(venue.properties.get(rule["venue_column"]), rule["case_sensitive"])
        person_value = normalise_match_value(val, rule["case_sensitive"])
        return person_value in rule["matching_rules"].get(venue_value, ())
