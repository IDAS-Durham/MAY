import math
import numpy as np
import pandas as pd
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from scipy.spatial import cKDTree
import logging
from may.preflight.config_reader import FAILED
from may.preflight.config_stage import ConfigError
from may.utils import path_resolver as pr
from may.utils.attribute_access import _compile_attribute, get_attribute

from ._filtering import is_missing_value
from .distributor_settings import normalise_match_value, parse_distributor_settings

logger = logging.getLogger(__name__)


def each(readers):
    """The readers an `items` read gave: none when absent or failed."""
    return [] if readers is None or readers is FAILED else readers


def check_venue_type(reader, key, default=None):
    """A venue type a distributor names: a name. Any name is accepted, since steps
    (residence allocation, routes, child creators, ...) create venue types at runtime.
    Required unless `default` is given."""
    if default is None:
        return reader.name(key, give="a venue type name")
    return reader.name(key, default=default, give="a venue type name")


def resolve_data_path(file_path, config_path):
    """
    Resolve portable path tokens (${data_root} etc.), then try the path
    as-given (CWD-relative) before resolving against the project root, taken
    as three levels above `config_path` (configs/<year>/distributors/xxx.yaml).
    """
    full_path = Path(pr.resolve(file_path))
    if not full_path.is_absolute() and not full_path.exists() and config_path:
        candidate = Path(config_path).parent.parent.parent / full_path
        if candidate.exists():
            full_path = candidate
    return str(full_path)


class DistributorConfigError(ConfigError, ValueError):
    """A distributor config cannot be built; the message lists every problem."""


class BaseDistributor:
    """
    Base class for all venue distributors, providing shared infrastructure
    for configuration, spatial queries, and geographic management.
    """

    # `venue_selection.consider_by` vocabulary; a type with a narrower one overrides it.
    CONSIDER_BY = ("count", "distance", "geo_unit")

    def __init__(self, config: Dict, config_path=None):
        """
        Initialise BaseDistributor from its parsed config; reads no file.

        Args:
            config: The resolved config, see `parse`
            config_path: Where the config file was found, for data paths written relative to it
        """
        self.config = config
        self.config_path = Path(config_path) if config_path is not None else None

        self.verbose = config["run"]["verbose"]

        # Statistics and tracking
        self.stats = {}
        self.allocated_this_run = 0

        # Geographical level configuration. Required at the point of use, so
        # distributors that skip geo venue search (e.g. route) can leave it unset.
        self.venue_geo_level = config["venue_selection"]["venue_geo_level"]
        self.batch_geo_level = config["venue_selection"]["batch_geo_level"]

        # Spatial indexing (supports multiple venue types)
        self.spatial_indices = {}  # venue_type -> cKDTree
        self.venue_lists = {}  # venue_type -> List[Venue]

        # Vectorized population arrays
        self.population_arrays = {}
        self.person_id_to_index = {}
        self.attribute_mappings = {}  # attr_name -> {value: int_index}

    @classmethod
    def parse(cls, reader, context):
        """The shared sections' settings, problems recorded through `reader`; subclasses
        extend with their own schema. Each section the constructor reads with `.get` must be a mapping."""
        return parse_distributor_settings(reader, context, cls.CONSIDER_BY)

    def person_attribute_reads(self) -> Dict[str, Tuple[str, ...]]:
        """YAML section → the person attribute paths this distributor reads from it by name;
        none unless a type reads some."""
        return {}

    def _get_person_location(self, person) -> Optional[Tuple[float, float]]:
        """Get a person's coordinates from the configured location source."""
        source = self.config["venue_selection"]["locate_person_by"]
        location = get_attribute(person, source, nested_properties=False)
        if source.startswith("properties.") and isinstance(location, str):
            world = getattr(self, "world", None)
            geography = getattr(world, "geography", None)
            location = geography.get_unit(location) if geography else None
        if location is not None and hasattr(location, "coordinates"):
            location = location.coordinates
        if location is not None and not isinstance(location, str):
            try:
                if len(location) == 2:
                    return tuple(location)
            except TypeError:
                pass
        if source.startswith("properties."):
            return None

        residence = get_attribute(person, "residence")
        lat, lon = get_attribute(residence, "lat"), get_attribute(residence, "lon")
        if lat is not None and lon is not None:
            return (lat, lon)
        return None

    def _get_venue_location(self, venue) -> Optional[Tuple[float, float]]:
        """Get venue's coordinates with fallback to geographical unit."""
        coordinates = get_attribute(venue, "coordinates")
        if coordinates and len(coordinates) == 2:
            return tuple(coordinates)
        coordinates = get_attribute(venue, "geographical_unit.coordinates")
        if coordinates:
            return tuple(coordinates)
        return None

    def _haversine_distance(
        self, loc1: Tuple[float, float], loc2: Tuple[float, float]
    ) -> float:
        """Calculate distance between two lat/lon points in km."""
        lat1, lon1 = loc1
        lat2, lon2 = loc2

        # Convert degrees to radians - math.radians is much faster than np.radians for scalars
        r_lat1 = math.radians(lat1)
        r_lon1 = math.radians(lon1)
        r_lat2 = math.radians(lat2)
        r_lon2 = math.radians(lon2)

        dlat = r_lat2 - r_lat1
        dlon = r_lon2 - r_lon1

        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
        )
        c = 2 * math.asin(math.sqrt(a))
        return c * 6371  # Earth radius in km

    def _haversine_distance_vectorized(
        self, loc1: Tuple[float, float], locs2: np.ndarray
    ) -> np.ndarray:
        """Calculate distance between one point and many points in km (Vectorized)."""
        lat1, lon1 = np.radians(loc1)
        lats2, lons2 = np.radians(locs2[:, 0]), np.radians(locs2[:, 1])

        dlat = lats2 - lat1
        dlon = lons2 - lon1

        a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lats2) * np.sin(dlon / 2) ** 2
        c = 2 * np.arcsin(np.sqrt(a))
        return c * 6371

    def _require_venue_geo_level(self):
        """The configured venue geography level, or fail loud."""
        if self.venue_geo_level is None:
            raise ValueError(
                f"{type(self).__name__}: 'venue_selection.venue_geo_level' is required "
                f"for geo-based venue allocation; there is no default."
            )
        return self.venue_geo_level

    def _get_geo_unit_at_level(self, person, world, target_level=None):
        """
        Get the person's geographical unit at a specified level.
        Enables traversal up the hierarchy (e.g. SGU -> MSOA).
        Supports custom location attributes via 'locate_person_by' config.
        """
        if target_level is None:
            target_level = self._require_venue_geo_level()

        loc_source = self.config["venue_selection"]["locate_person_by"]

        person_geo_unit = None

        # Handle common formats: 'geographical_unit', 'geographical_unit.coordinates', 'properties.workplace_sgu'
        person_geo_unit = (
            get_attribute(person, "geographical_unit")
            if loc_source.startswith("geographical_unit")
            else get_attribute(person, loc_source, nested_properties=False)
        )
        if loc_source.startswith("properties.") and person_geo_unit is not None:
            person_geo_unit = world.geography.get_unit(person_geo_unit)

        if person_geo_unit is None:
            return None

        if person_geo_unit.level == target_level:
            return person_geo_unit

        return person_geo_unit.get_ancestor_by_level(target_level)

    def _build_spatial_indices(self, venues_by_type: Dict[str, List]):
        """Build KDTree spatial indices for each provided venue type."""
        for venue_type, venues in venues_by_type.items():
            coords = []
            valid_venues = []
            for v in venues:
                v_coords = self._get_venue_location(v)

                if v_coords:
                    coords.append(v_coords)
                    valid_venues.append(v)

            if coords:
                self.spatial_indices[venue_type] = cKDTree(np.array(coords))
                self.venue_lists[venue_type] = valid_venues
                if self.verbose:
                    logger.info(
                        f"Built spatial index for {venue_type} with {len(coords)} venues"
                    )
            else:
                logger.warning(
                    f"No venues with coordinates found for {venue_type} spatial index"
                )

    def _find_closest_venues(
        self,
        location: Tuple[float, float],
        venue_type: str,
        count: int,
        k: Optional[int] = None,
        allowed_venue_ids: Optional[set] = None,
    ) -> List:
        """
        Find N closest venues of a specific type using spatial index.

        Args:
            location: (lat, lon) coordinates
            venue_type: Type of venue to search for
            count: Number of venues to return
            k: Number of candidates to query from KDTree (defaults to count if None)
            allowed_venue_ids: Optional set of venue IDs to restrict search to
        """
        index = self.spatial_indices.get(venue_type)
        venue_list = self.venue_lists.get(venue_type, [])

        if not index or not venue_list:
            return []

        # Use provided k or fallback to count
        # If allowed_venue_ids is provided, query more candidates to increase match probability
        fetch_k = k if k is not None else (count * 10 if allowed_venue_ids else count)

        fetch_k = min(fetch_k, len(venue_list))
        if fetch_k <= 0:
            return []

        try:
            distances, indices = index.query(location, k=fetch_k)
        except Exception as e:
            logger.debug(
                f"Failed to query spatial index for {venue_type} at {location}: {e}"
            )
            return []

        if np.isscalar(indices):
            indices = [indices]
        else:
            indices = indices.tolist()

        closest_venues = []
        for i in indices:
            if 0 <= i < len(venue_list):
                venue = venue_list[i]
                if not allowed_venue_ids or id(venue) in allowed_venue_ids:
                    closest_venues.append(venue)
                    if len(closest_venues) >= count:
                        break

        return closest_venues

    def _build_population_arrays(self, people: List, filters: Sequence[Dict]):
        """Read each filter path once per person into a NumPy array for vectorised filtering.

        Paths resolve as `person_matches_filters` resolves them. A numerical path is a float
        array with NaN for no value; a categorical path holds codes, 0 for no value. A path read
        only by `present` filters is categorical; `present` filters fit whichever array the path
        has. A path read both numerically and categorically gets no array, so its filters take
        the scalar path."""
        self.population_arrays = {
            "indices": np.arange(len(people), dtype=np.int32),
            "people": np.array(people, dtype=object),
        }
        self.person_id_to_index = {person.id: index for index, person in enumerate(people)}
        self.attribute_mappings = {}

        types_by_path = {}
        for filter_rule in filters:
            types_by_path.setdefault(filter_rule["attribute"], set()).add(filter_rule["type"])

        for path, rule_types in types_by_path.items():
            rule_types = (rule_types - {"present"}) or {"categorical"}
            if len(rule_types) > 1:
                continue
            getter = _compile_attribute(path)
            values = [getter(person) for person in people]
            if rule_types == {"numerical"}:
                self.population_arrays[path] = np.array(
                    [np.nan if is_missing_value(value) else value for value in values], dtype=float
                )
            else:
                # Code 0 is no value, so codes start at 1. Values the same once normalised share a code.
                normalised = [
                    None if is_missing_value(value) else normalise_match_value(value, case_sensitive=True)
                    for value in values
                ]
                mapping = {
                    value: code
                    for code, value in enumerate(sorted({value for value in normalised if value is not None}), start=1)
                }
                self.attribute_mappings[path] = mapping
                self.population_arrays[path] = np.array(
                    [mapping.get(value, 0) for value in normalised], dtype=np.int32
                )

    def _can_vectorize_filters(self, filters: Tuple[Dict, ...]) -> bool:
        """True when every filter's path has an array of the filter's type."""
        if not self.population_arrays:
            return False
        return all(
            rule["attribute"] in self.population_arrays
            and (
                rule["type"] == "present"
                or (rule["attribute"] in self.attribute_mappings) == (rule["type"] == "categorical")
            )
            for rule in filters
        )

    def _apply_filters_vectorized(
        self, indices: np.ndarray, filters: Tuple[Dict, ...]
    ) -> np.ndarray:
        """The `indices` of people who pass every filter; a person with no value fails."""
        mask = np.ones(len(indices), dtype=bool)
        for rule in filters:
            current_values = self.population_arrays[rule["attribute"]][indices]
            if rule["type"] == "numerical":
                # NaN fails every comparison, so people with no value drop out here.
                mask &= ~np.isnan(current_values)
                if rule["min"] is not None:
                    mask &= current_values >= rule["min"]
                if rule["max"] is not None:
                    mask &= current_values <= rule["max"]
            elif rule["attribute"] not in self.attribute_mappings:
                # A `present` filter on a numerical array.
                mask &= ~np.isnan(current_values)
            else:
                mask &= current_values != 0
                if rule["type"] == "present":
                    continue
                mapping = self.attribute_mappings[rule["attribute"]]
                allowed_lists = [rule["values"]] if rule["values"] is not None else []
                if rule["value"] is not None:
                    allowed_lists.append([rule["value"]])
                for allowed in allowed_lists:
                    keys = {normalise_match_value(value, case_sensitive=True) for value in allowed}
                    mask &= np.isin(current_values, [mapping[key] for key in keys if key in mapping])
        return indices[mask]

    def _increment_venue_count(self, venue):
        """Track how many people are assigned to this venue."""
        if not hasattr(self, "venue_capacity_tracker"):
            self.venue_capacity_tracker = {}
        v_id = id(venue)
        self.venue_capacity_tracker[v_id] = self.venue_capacity_tracker.get(v_id, 0) + 1

    def _get_venue_capacity(self, venue) -> int:
        """Get the total capacity of a venue from configuration or default attributes."""
        allocation = self.config["allocation"]
        # fixed_capacity overrides everything
        if allocation["fixed_capacity"] is not None:
            return allocation["fixed_capacity"]

        # Check for specific capacity column in venue object (attributes or properties)
        column = allocation["capacity_column"]
        capacity = None

        if column:
            if hasattr(venue, column):
                capacity = getattr(venue, column)
            elif hasattr(venue, "properties") and column in venue.properties:
                capacity = venue.properties[column]

        # Handle missing capacity based on config
        capacity_handling = allocation["capacity_handling"]
        if capacity is None or pd.isna(capacity):
            if capacity_handling["if_missing"] == "ignore":
                return 1_000_000  # Effective unlimited
            elif capacity_handling["if_missing"] == "default":
                return capacity_handling["default_capacity"]
            return 0

        # Handle zero capacity based on config
        if int(capacity) == 0:
            if capacity_handling["if_zero"] == "ignore":
                return 1_000_000  # Effective unlimited
            return 0

        return int(capacity)

    def _get_remaining_capacity(self, venue) -> int:
        """Get the remaining capacity of a venue."""
        v_id = id(venue)
        current = (
            self.venue_capacity_tracker.get(v_id, 0)
            if hasattr(self, "venue_capacity_tracker")
            else 0
        )
        capacity = self._get_venue_capacity(venue)
        return max(0, capacity - current)

    def _filter_venues_by_capacity(self, venues: List, allocation=None) -> List:
        """Venues that still have remaining capacity under `allocation`, by default the distributor's own."""
        allocation = allocation or self.config["allocation"]

        # Check if capacity tracking is actually enabled
        if not allocation["track_capacity"]:
            return venues

        if allocation["when_full"] == "overflow":
            return venues

        available = []
        for v in venues:
            if self._get_remaining_capacity(v) > 0:
                available.append(v)
        return available
