import logging
import random
import time
from typing import Dict, List
import numpy as np
from may.geography.geography import check_geo_level
from may.preflight.config_reader import FAILED, all_or_failed
from .distributor_settings import parse_filters
from .base_distributor import BaseDistributor, check_venue_type
from ._allocation import VenueAllocation
from ._attribute_check import (
    filter_paths,
    numerical_filter_paths,
    warn_about_attributes_nobody_has,
    warn_about_non_numeric_values,
)

logger = logging.getLogger("resident_linked_distributor")

# Any other value links people one by one; a typo would silently do that.
LINK_LEVELS = ("household", "person")


def _household_id(person) -> int:
    """The person's residence id, or -1 with no residence. Reads the venue's own `id`,
    never a residence property named `id` (a CSV column may set one)."""
    residence = getattr(person, "residence", None)
    return -1 if residence is None else residence.id


class ResidentLinkedDistributor(BaseDistributor):
    """
    Generic distributor that links 'visitors' to 'venues' based on the residents
    already present in those venues. Matches residents to visitor units
    (individuals or households) geographically.

    This replicates the JUNE 1 care home linking behavior while remaining generic.
    """

    @classmethod
    def parse(cls, reader, context):
        settings = super().parse(reader, context)
        multiplier = reader.number("multiplier", default=1)
        if multiplier is not FAILED and multiplier < 0:
            reader.problem(
                f"must be a number of visitor units per resident, 0 or more; got {multiplier!r}", at="multiplier"
            )
            multiplier = FAILED
        own_settings = dict(
            target_venue_type=check_venue_type(reader, "target_venue_type", default="care_home"),
            resident_subset=reader.name("resident_subset", default="resident", give="the venue subset residents are in"),
            activity_map_key=reader.name(
                "activity_map_key", default="leisure", give="the activity visitors are registered under"
            ),
            link_level=reader.one_of("link_level", LINK_LEVELS, default="household"),
            multiplier=multiplier,
            geography_level=check_geo_level(reader, "geography_level", context),
            subset_key=reader.name("subset_key", default="visitor", give="the venue subset visitors join"),
        )
        visitor_eligibility = reader.section("visitor_eligibility", default={})
        visitor_filters = parse_filters(visitor_eligibility, "global_filters")
        if settings is FAILED or visitor_eligibility.failed:
            return FAILED
        if own_settings["geography_level"] is None:
            own_settings["geography_level"] = settings["venue_selection"]["batch_geo_level"]
        return all_or_failed({**settings, **own_settings, "visitor_filters": visitor_filters})

    def __init__(self, config: Dict, config_path=None):
        super().__init__(config, config_path)

        self.target_venue_type = config["target_venue_type"]
        self.resident_subset = config["resident_subset"]
        self.activity_map_key = config["activity_map_key"]
        self.link_level = config["link_level"]
        self.multiplier = config["multiplier"]  # Visitor units per resident
        self.geography_level = config["geography_level"]
        self.visitor_subset = config["subset_key"]

        # Component managers
        self._allocation = VenueAllocation(self)

        # The shared filtering reads these; visitors have no household exclusions.
        self.global_filters = config["visitor_filters"]
        self.exclusion = {"households": {}}

        logger.info(
            f"Initialized ResidentLinkedDistributor for '{self.target_venue_type}'"
        )
        logger.info(f"  Link level: {self.link_level}, Multiplier: {self.multiplier}")

    def person_attribute_reads(self):
        return {"visitor_eligibility.global_filters": filter_paths(self.global_filters)}

    def numerical_filter_reads(self):
        return {"visitor_eligibility.global_filters": numerical_filter_paths(self.global_filters)}

    def allocate(self, world):
        """
        Main allocation logic for large-scale populations.
        """
        warn_about_attributes_nobody_has(self.person_attribute_reads(), self.config_path, world.people)
        warn_about_non_numeric_values(self.numerical_filter_reads(), self.config_path, world.people)
        start_time = time.time()
        logger.info("=" * 60)
        logger.info(f"Starting ResidentLinkedDistributor: {self.target_venue_type}")
        logger.info("=" * 60)

        venues = world.venues_by_type(self.target_venue_type)
        if not venues:
            return {"total_links": 0}

        # 1. Prepare vectorized population data
        logger.info(f"  Preparing population data...")
        self._prepare_vectorized_data(world)

        # 2. Setup filtering manager
        logger.info(f"  Setting up filtering manager...")

        # 3. Batch processing by geography level
        geo_level = self.geography_level
        geo_units = list(world.geography.get_units_by_level(geo_level).values())

        logger.info(
            f"  Building '{self.target_venue_type}' links for {len(geo_units)} {geo_level}s"
        )

        # Calculate total residents for summary stats
        total_residents = 0
        for venue in venues:
            res_subset = venue.subsets.get(self.resident_subset)
            if res_subset:
                total_residents += len(res_subset.members)

        logger.info(
            f"  Found {len(venues)} target venues with {total_residents:,} total residents"
        )

        total_links = 0
        total_venues_processed = 0
        unit_count = len(geo_units)
        report_interval = max(1, unit_count // 10)

        for i, geo_unit in enumerate(geo_units):
            people_in_unit = list(geo_unit.get_people())
            if not people_in_unit:
                continue

            # B. Filter by eligibility
            eligible_people = self._allocation.apply_global_filters(people_in_unit)

            if not eligible_people:
                continue

            # C. Group by household units if configured
            visitor_units = self._group_visitors(eligible_people)

            if not visitor_units:
                continue

            # C. Get venues in this geo unit
            unit_venues = [
                v for v in venues if self._venue_matches_geo_unit(v, geo_unit)
            ]
            if not unit_venues:
                continue

            links_created = self._allocate_batch(visitor_units, unit_venues)
            total_links += links_created
            total_venues_processed += len(unit_venues)

            # Progress reporting
            if (i + 1) % report_interval == 0 or (i + 1) == unit_count:
                percent = ((i + 1) / unit_count) * 100
                logger.info(
                    f"    Progress: {i+1:,}/{unit_count:,} {geo_level}s processed ({percent:.1f}%)"
                )

        elapsed = time.time() - start_time
        avg_links = total_links / total_residents if total_residents > 0 else 0
        logger.info(
            f"Built {total_links:,} total links (avg {avg_links:.1f} per resident) in {elapsed:.2f}s"
        )
        return {"total_links": total_links}

    def _prepare_vectorized_data(self, world):
        """Build the visitor filter arrays and each person's household id (-1 for none)."""
        if self.population_arrays:
            return
        self._build_population_arrays(world.people, self.global_filters)
        self.population_arrays["household_ids"] = np.array(
            [_household_id(person) for person in world.people],
            dtype=np.int32,
        )

    def _allocate_batch(self, visitor_units: List[List], venues: List) -> int:
        """
        Fast pairing logic for a batch of venues and visitors.
        """
        link_data = []  # List of (visitor_unit, venue)

        # 1. Flatten residents from all venues in batch
        # We just need to know how many visits are available across all venues
        venue_capacities = []
        for venue in venues:
            res_subset = venue.subsets.get(self.resident_subset)
            if not res_subset:
                continue

            num_residents = len(res_subset.members)
            if num_residents == 0:
                continue

            venue_capacities.append((venue, num_residents))

        logger.debug(
            f"      Batch matching: {len(visitor_units)} visitor units, {len(venue_capacities)} eligible venues"
        )
        if not venue_capacities:
            return 0

        # 2. Match with visitor units using multiplier
        multiplier = self.multiplier
        v_idx = 0

        logger.debug(f"      Multiplier: {multiplier}")

        for venue, num_residents in venue_capacities:
            # For each resident, we link 'multiplier' units
            for _ in range(num_residents):
                num_to_link = int(multiplier)
                if multiplier % 1 > 0 and random.random() < (multiplier % 1):
                    num_to_link += 1

                for _ in range(num_to_link):
                    if v_idx >= len(visitor_units):
                        break
                    link_data.append((visitor_units[v_idx], venue))
                    v_idx += 1

                if v_idx >= len(visitor_units):
                    break
            if v_idx >= len(visitor_units):
                break

        # 3. Bulk apply links
        if link_data:
            self._bulk_link_units_to_venues(link_data)

        return len(link_data)

    def _bulk_link_units_to_venues(self, link_data: List):
        """
        Apply links in bulk to subsets and activity maps.
        """
        from may.population import Subset

        venue_subset_to_people = {}  # (venue, subset_key) -> [list of people]

        subset_key = self.visitor_subset
        activity_key = self.activity_map_key
        venue_type = self.target_venue_type

        for unit, venue in link_data:
            key = (venue, subset_key)
            if key not in venue_subset_to_people:
                venue_subset_to_people[key] = []
            venue_subset_to_people[key].extend(unit)

        # Apply in bulk
        for (venue, subset_key), people in venue_subset_to_people.items():
            # Get or create subset
            if subset_key not in venue.subsets:
                subset = Subset(
                    venue=venue, subset_index=len(venue.subsets), subset_name=subset_key
                )
                venue.subsets[subset_key] = subset
            else:
                subset = venue.subsets[subset_key]

            # Bulk add members
            subset.members.update(people)

            # Bulk update people
            for p in people:
                if activity_key not in p.activity_map:
                    p.activity_map[activity_key] = {}
                if venue_type not in p.activity_map[activity_key]:
                    p.activity_map[activity_key][venue_type] = []

                # IMPORTANT: Use a list of unique subsets per (activity, venue_type)
                if subset not in p.activity_map[activity_key][venue_type]:
                    p.activity_map[activity_key][venue_type].append(subset)

                if activity_key not in p.activities:
                    p.add_activity(activity_key)

    def _venue_matches_geo_unit(self, venue, geo_unit) -> bool:
        """Efficiently check if venue belongs to geo_unit."""
        v_geo = venue.geographical_unit
        while v_geo:
            if v_geo.id == geo_unit.id:
                return True
            if v_geo.level == geo_unit.level:  # Reached same level, no match
                return False
            v_geo = v_geo.parent
        return False

    def _group_visitors(self, people: List) -> List[List]:
        """Group people into visitor units."""
        if self.link_level != "household":
            return [[p] for p in people]

        # Read household IDs from the prepared population arrays, then group
        # the original Person objects by those IDs.
        p_indices = [self.person_id_to_index[p.id] for p in people]
        hh_ids = self.population_arrays["household_ids"][p_indices]

        # The dictionary groups the original Person objects for this batch.
        hh_to_members = {}
        for i, person in enumerate(people):
            hh_id = hh_ids[i]
            if hh_id == -1:
                continue
            if hh_id not in hh_to_members:
                hh_to_members[hh_id] = []
            hh_to_members[hh_id].append(person)

        return list(hh_to_members.values())
