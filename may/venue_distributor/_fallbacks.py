import logging
from typing import List

logger = logging.getLogger(__name__)


def overflowing(allocation):
    """`allocation` with full venues kept as candidates."""
    return {**allocation, "when_full": "overflow"}


class _FallbackMixin:
    def handle_fallbacks(self, unallocated_people: List, venues: List, world) -> List:
        """Handle people who couldn't be allocated during the normal pass."""
        fallback = self.owner.config["fallback"]
        strategy = fallback["strategy"]

        if strategy == "skip" or not unallocated_people:
            return unallocated_people

        logger.debug(
            f"Handling fallbacks for {len(unallocated_people)} people using strategy '{strategy}'"
        )

        if strategy == "relax_distance":
            return self._relax_distance(unallocated_people, venues, fallback["relax_params"])
        if strategy == "relax_capacity":
            return self._relax_capacity(unallocated_people, venues)
        return self._assign_closest(unallocated_people, venues)

    def _relax_distance(self, people: List, venues: List, relax_params) -> List:
        """Retry allocation with progressively relaxed distance constraints."""
        multiplier = relax_params["distance_multiplier"]
        max_iters = relax_params["max_iterations"]

        remaining = list(people)
        selection = self.owner.config["venue_selection"]
        for iteration in range(max_iters):
            if not remaining:
                break

            scale = multiplier ** (iteration + 1)
            relaxed_selection = {
                **selection,
                "max_distance": selection["max_distance"] * scale,
                "count": int(selection["count"] * scale),
            }
            logger.info(
                f"  Relaxation iteration {iteration+1}/{max_iters} (distance x{scale:.1f})..."
            )
            remaining = self.allocate_individual(remaining, venues, venue_selection=relaxed_selection)

        return remaining

    def _relax_capacity(self, people: List, venues: List) -> List:
        """Retry allocation while ignoring capacity limits."""
        logger.info("  Relaxing capacity constraints...")
        return self.allocate_individual(
            people, venues, allocation=overflowing(self.owner.config["allocation"])
        )

    def _assign_closest(self, people: List, venues: List) -> List:
        """Assign each person to their absolute closest venue, ignoring ALL other constraints."""
        allocated_count = 0
        remaining = []
        logger.debug(
            "  Assigning to closest venue regardless of eligibility or capacity..."
        )

        for person in people:
            location = self.owner._get_person_location(person)
            if location:
                closest = self.owner._find_closest_venues(
                    location, self.owner.venue_type, 1
                )
                if closest:
                    venue = closest[0]
                    venue.add_to_subset(
                        person,
                        subset_key=self.owner.subset_key,
                        activity_name=self.owner.activity_map_key,
                        activity_type=self.owner.activity_type,
                    )
                    self.owner._increment_venue_count(venue)
                    allocated_count += 1
                else:
                    logger.warning(
                        f"Could not find ANY venue for person {person.id} in assign_closest fallback"
                    )
                    remaining.append(person)
            else:
                remaining.append(person)

        self.owner.allocated_this_run += allocated_count
        logger.info(
            f"  Fallback (assign_closest): {allocated_count}/{len(people)} placed"
        )

        return remaining
