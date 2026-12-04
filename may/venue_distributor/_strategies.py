import numpy as np
from collections import defaultdict
from typing import List
from ._allocation import _multinomial_capacity_draw
import logging

logger = logging.getLogger(__name__)


class _AllocationMixin:
    def allocate_group(
        self,
        people: List,
        venues: List,
        allow_overflow: bool = False,
        group_search_limits=None,
        allocation=None,
    ) -> List:
        """Allocate a specific group of people with geo-unit level caching and attribute batching.

        `allocation` defaults to the distributor's own. Returns the people placed, in order."""
        placed = []
        total_people = len(people)
        people_processed = 0
        progress_interval = max(1, total_people // 10)

        venue_selection = self.owner.config["venue_selection"]

        # STRICT LIMITS: the parsed default is count * 4, which avoids expensive
        # None (all venues) searches.
        search_limits = (
            group_search_limits
            if group_search_limits is not None
            else venue_selection["search_limits"]
        )
        if not search_limits:
            search_limits = [venue_selection["count"] * 4]

        # Clean search limits and remove None/unlimited cases
        clean_limits = []
        for limit in search_limits:
            if limit is None:
                continue
            clean_limits.append(min(limit, 100))  # Absolute cap at 100 venues
        if not clean_limits:
            clean_limits = [20]

        search_attempts = sorted(set(clean_limits))

        people_by_geo = defaultdict(list)
        for person in people:
            geo = self.owner._get_geo_unit_at_level(
                person, self.owner.world, target_level=self.owner.batch_geo_level
            )
            if geo:
                people_by_geo[geo].append(person)

        for geo_unit, geo_people in people_by_geo.items():
            if not (geo_unit.coordinates and len(geo_unit.coordinates) == 2):
                continue
            lat, lon = geo_unit.coordinates

            # Find nearby venues once per geo unit
            geo_nearby = self.owner._find_closest_venues(
                (lat, lon),
                self.owner.venue_type,
                search_attempts[0],
                allowed_venue_ids=getattr(self.owner, "venue_ids", None),
            )

            if not allow_overflow and not self.owner._filter_venues_by_capacity(
                geo_nearby, allocation
            ):
                people_processed += len(geo_people)
                self._log_progress(
                    people_processed, total_people, progress_interval, len(placed)
                )
                continue

            people_by_attrs = defaultdict(list)
            for person in geo_people:
                vals = tuple(getter(person) for getter in self.attr_getters)
                people_by_attrs[vals].append(person)

            for attr_vals, people_group in people_by_attrs.items():
                person_attrs = dict(zip(self.attribute_names, attr_vals))
                eligible_venues = self.filter_venues_with_expansion(
                    person=people_group[0],
                    venues=venues,
                    initial_pool=geo_nearby,
                    location=(lat, lon),
                    search_limits=search_attempts,
                    person_attrs=person_attrs,
                )

                if eligible_venues:
                    for person in people_group:
                        venue = None
                        with_cap = self.owner._filter_venues_by_capacity(
                            eligible_venues, allocation
                        )
                        if with_cap:
                            # Selection strategy (e.g., closest) will pick from available venues
                            venue = self.select_venue(person, with_cap, (lat, lon))
                        elif allow_overflow:
                            venue = self.select_venue(
                                person, eligible_venues, (lat, lon)
                            )

                        if venue:
                            venue.add_to_subset(
                                person,
                                subset_key=self.owner.subset_key,
                                activity_name=self.owner.activity_map_key,
                                activity_type=self.owner.activity_type,
                            )
                            self.owner._increment_venue_count(venue)
                            placed.append(person)

                        people_processed += 1
                        self._log_progress(
                            people_processed,
                            total_people,
                            progress_interval,
                            len(placed),
                        )
                else:
                    people_processed += len(people_group)
                    self._log_progress(
                        people_processed,
                        total_people,
                        progress_interval,
                        len(placed),
                    )

        return placed

    def allocate_by_geo_unit(self, people: List, venues: List) -> List:
        """Batch allocation by geo_unit for performance."""
        people_by_geo = defaultdict(list)
        for person in people:
            geo = self.owner._get_geo_unit_at_level(
                person, self.owner.world, target_level=self.owner.batch_geo_level
            )
            if geo:
                people_by_geo[geo].append(person)

        venues_by_geo = defaultdict(list)
        v_level = self.owner._require_venue_geo_level()
        for v in venues:
            if not v.geographical_unit:
                continue

            # Use the ancestor at the correct venue_geo_level for matching
            target_unit = v.geographical_unit
            if target_unit.level != v_level:
                target_unit = target_unit.get_ancestor_by_level(v_level)

            if target_unit:
                venues_by_geo[target_unit.name].append(v)

        total = len(people)
        processed = 0
        interval = max(1, total // 10)
        allocated = 0
        unallocated = []

        # Cache for venues by (search_unit, attribute_values) to avoid repeated attribute filtering
        # This keeps it correct even if different people in the same SGU have different eligibility
        pool_cache = {}

        # Determine strategy once
        strategy = self.owner.config["allocation_choices"]["strategy"]
        respect_capacity = self.owner.config["venue_selection"]["respect_capacity"]

        for geo_unit, geo_people in people_by_geo.items():
            venue_search_unit = (
                geo_unit
                if self.owner.batch_geo_level == self.owner.venue_geo_level
                else geo_unit.get_ancestor_by_level(self.owner.venue_geo_level)
            )
            if not venue_search_unit:
                unallocated.extend(geo_people)
                processed += len(geo_people)
                self._log_progress(processed, total, interval, allocated, prefix="  ")
                continue

            lat, lon = (
                geo_unit.coordinates
                if (geo_unit.coordinates and len(geo_unit.coordinates) == 2)
                else (None, None)
            )

            # Group by attributes within the SGU to ensure correctness for cases like schools/multisectors
            people_by_attrs = defaultdict(list)
            for person in geo_people:
                vals = tuple(getter(person) for getter in self.attr_getters)
                people_by_attrs[vals].append(person)

            # capacity_proportional randomises cohort order so a saturating venue
            # can't skew toward earlier-processed cohorts.
            attr_items = list(people_by_attrs.items())
            if strategy == "capacity_proportional":
                np.random.shuffle(attr_items)

            for attr_vals, group in attr_items:
                cache_key = (venue_search_unit.name, attr_vals)

                # 1. Get/Cache the pool of venues for this (LGU, attributes) combination
                if cache_key not in pool_cache:
                    eligible_pool = (
                        venues_by_geo.get(venue_search_unit.name, [])
                        if self.owner.config["venue_selection"]["consider_by"] == "geo_unit"
                        else self.find_eligible_venues_for_location((lat, lon), venues)
                    )

                    if eligible_pool:
                        p_attrs = dict(zip(self.attribute_names, attr_vals))
                        pool_cache[cache_key] = self.filter_venues_by_person(
                            group[0], eligible_pool, person_attrs=p_attrs
                        )
                    else:
                        pool_cache[cache_key] = []

                p_venues = pool_cache[cache_key]

                if not p_venues:
                    unallocated.extend(group)
                    processed += len(group)
                    self._log_progress(
                        processed, total, interval, allocated, prefix="  "
                    )
                    continue

                # 2. Efficient capacity iteration

                # Local available pool for this attribute group in this SGU
                if respect_capacity:
                    available_venues = [
                        v for v in p_venues if self.owner._get_remaining_capacity(v) > 0
                    ]
                else:
                    available_venues = list(p_venues)

                if not available_venues:
                    unallocated.extend(group)
                    processed += len(group)
                    self._log_progress(
                        processed, total, interval, allocated, prefix="  "
                    )
                    continue

                if strategy == "random" and lat is not None:
                    np.random.shuffle(available_venues)
                    venue_ptr = 0

                    for person in group:
                        assigned = False
                        while venue_ptr < len(available_venues):
                            v = available_venues[venue_ptr]
                            if (
                                not respect_capacity
                                or self.owner._get_remaining_capacity(v) > 0
                            ):
                                v.add_to_subset(
                                    person,
                                    subset_key=self.owner.subset_key,
                                    activity_name=self.owner.activity_map_key,
                                    activity_type=self.owner.activity_type,
                                )
                                self.owner._increment_venue_count(v)
                                allocated += 1
                                assigned = True
                                if (
                                    respect_capacity
                                    and self.owner._get_remaining_capacity(v) <= 0
                                ):
                                    venue_ptr += 1
                                break
                            else:
                                venue_ptr += 1

                        if not assigned:
                            unallocated.append(person)

                elif strategy == "closest" and lat is not None:
                    available_venues.sort(
                        key=lambda v: self.owner._haversine_distance(
                            (lat, lon), self.owner._get_venue_location(v)
                        )
                    )
                    venue_ptr = 0

                    for person in group:
                        assigned = False
                        while venue_ptr < len(available_venues):
                            v = available_venues[venue_ptr]
                            if (
                                not respect_capacity
                                or self.owner._get_remaining_capacity(v) > 0
                            ):
                                v.add_to_subset(
                                    person,
                                    subset_key=self.owner.subset_key,
                                    activity_name=self.owner.activity_map_key,
                                    activity_type=self.owner.activity_type,
                                )
                                self.owner._increment_venue_count(v)
                                allocated += 1
                                assigned = True
                                if (
                                    respect_capacity
                                    and self.owner._get_remaining_capacity(v) <= 0
                                ):
                                    venue_ptr += 1
                                break
                            else:
                                venue_ptr += 1
                        if not assigned:
                            unallocated.append(person)

                elif strategy == "capacity_proportional":
                    # Draw the whole cohort into venues in one batch multinomial,
                    # weighted by remaining capacity only, distance-free and O(venues).
                    # Age/sex mixing is emergent, not enforced.
                    remaining = np.array(
                        [
                            self.owner._get_remaining_capacity(v)
                            for v in available_venues
                        ],
                        dtype=np.int64,
                    )
                    placed, residual = _multinomial_capacity_draw(remaining, len(group))

                    # Shuffle within the cohort before slicing: the stream is
                    # sex-sorted within an age, so contiguous slices would hand a
                    # venue a single-sex block. Shuffling keeps sex mixing emergent.
                    np.random.shuffle(group)
                    i = 0
                    for v, k in zip(available_venues, placed):
                        for _ in range(int(k)):
                            person = group[i]
                            i += 1
                            v.add_to_subset(
                                person,
                                subset_key=self.owner.subset_key,
                                activity_name=self.owner.activity_map_key,
                                activity_type=self.owner.activity_type,
                            )
                            self.owner._increment_venue_count(v)
                            allocated += 1
                    if residual:
                        unallocated.extend(group[i:])

                elif strategy == "closest_balanced" and lat is not None:
                    # Weighted allocation: balance distance preference with remaining capacity
                    # Pre-compute distances once for all venues in this pool
                    venue_dists = np.array(
                        [
                            self.owner._haversine_distance(
                                (lat, lon), self.owner._get_venue_location(v)
                            )
                            for v in available_venues
                        ]
                    )

                    if self.verbose and not hasattr(self, "_cb_logged_geo"):
                        self._cb_logged_geo = set()

                    geo_name = (
                        geo_unit.name if hasattr(geo_unit, "name") else str(geo_unit)
                    )
                    group_allocated = 0

                    # Pre-compute remaining capacity ONCE for the whole group
                    remaining_caps = np.array(
                        [
                            (
                                self.owner._get_remaining_capacity(v)
                                if respect_capacity
                                else 1
                            )
                            for v in available_venues
                        ],
                        dtype=np.float64,
                    )

                    total_cap = (
                        self.owner._get_venue_capacity(available_venues[0])
                        if available_venues
                        else 1
                    )

                    # Pre-compute distance weights (constant for this SGU batch)
                    dist_weights = 1.0 / (venue_dists + 0.1)

                    for person in group:
                        # Filter to only venues with remaining capacity
                        valid_mask = remaining_caps > 0
                        if not valid_mask.any():
                            unallocated.append(person)
                            continue

                        valid_indices = np.where(valid_mask)[0]
                        valid_caps = remaining_caps[valid_indices]

                        # Capacity weight: venues with more remaining capacity are preferred
                        cap_weights = valid_caps / max(total_cap, 1)

                        # Combined weight = distance * capacity
                        weights = dist_weights[valid_indices] * cap_weights
                        weight_sum = weights.sum()

                        if weight_sum <= 0:
                            unallocated.append(person)
                            continue

                        probs = weights / weight_sum
                        chosen_idx = valid_indices[
                            np.random.choice(len(valid_indices), p=probs)
                        ]
                        v = available_venues[chosen_idx]

                        v.add_to_subset(
                            person,
                            subset_key=self.owner.subset_key,
                            activity_name=self.owner.activity_map_key,
                            activity_type=self.owner.activity_type,
                        )
                        self.owner._increment_venue_count(v)
                        allocated += 1
                        group_allocated += 1

                        # Update capacity array incrementally (avoid rebuilding)
                        if respect_capacity:
                            remaining_caps[chosen_idx] -= 1

                    # Log per-SGU summary for this group
                    if self.verbose and geo_name not in self._cb_logged_geo:
                        self._cb_logged_geo.add(geo_name)
                        venue_counts = [
                            self.owner.venue_capacity_tracker.get(id(v), 0)
                            for v in available_venues
                        ]
                        used = sum(1 for c in venue_counts if c > 0)
                        logger.debug(
                            f"  [closest_balanced] {geo_name}: {len(group)} people -> "
                            f"{group_allocated} allocated across {used}/{len(available_venues)} venues, "
                            f"counts={sorted(venue_counts, reverse=True)[:8]}"
                        )

                else:
                    # Fallback for complex strategies or missing coordinates
                    for person in group:
                        with_cap = [
                            v
                            for v in available_venues
                            if not respect_capacity
                            or self.owner._get_remaining_capacity(v) > 0
                        ]
                        if with_cap:
                            venue = self.select_venue(
                                person,
                                with_cap,
                                (lat, lon) if lat is not None else None,
                            )
                            if venue:
                                venue.add_to_subset(
                                    person,
                                    subset_key=self.owner.subset_key,
                                    activity_name=self.owner.activity_map_key,
                                    activity_type=self.owner.activity_type,
                                )
                                self.owner._increment_venue_count(venue)
                                allocated += 1
                                continue
                        unallocated.append(person)

                processed += len(group)
                self._log_progress(processed, total, interval, allocated, prefix="  ")

        self.owner.allocated_this_run += allocated
        return unallocated

    def allocate_individual(
        self, people: List, venues: List, venue_selection=None, allocation=None
    ) -> List:
        """Allocate people individually; `venue_selection` and `allocation` default to the
        distributor's own."""
        venue_selection = venue_selection or self.owner.config["venue_selection"]
        allocated = 0
        unallocated = []
        total = len(people)
        interval = max(1, total // 10)

        for i, person in enumerate(people, 1):
            loc = self.owner._get_person_location(person)
            if not loc:
                unallocated.append(person)
                continue

            pool = self.find_eligible_venues_for_location(loc, venues, venue_selection)
            p_venues = self.filter_venues_with_expansion(
                person, venues, pool, loc, venue_selection["search_limits"]
            )

            if p_venues:
                with_cap = self.owner._filter_venues_by_capacity(p_venues, allocation)
                if with_cap:
                    venue = self.select_venue(person, with_cap, loc)
                    if venue:
                        venue.add_to_subset(
                            person,
                            subset_key=self.owner.subset_key,
                            activity_name=self.owner.activity_map_key,
                            activity_type=self.owner.activity_type,
                        )
                        self.owner._increment_venue_count(venue)
                        allocated += 1
                        continue
            unallocated.append(person)
            self._log_progress(i, total, interval, allocated, prefix="  ")

        self.owner.allocated_this_run += allocated
        return unallocated

    def _log_progress(self, current, total, interval, count, prefix="    "):
        if interval <= 0:
            return

        # Calculate which interval threshold was reached/crossed
        prev_threshold = (current - 1) // interval if current > 0 else -1
        curr_threshold = current // interval

        if curr_threshold > prev_threshold or current >= total:
            logger.info(
                f"{prefix}Progress: {current}/{total} people processed ({min(100, current/total*100):.1f}%) - {count} allocated"
            )
