import logging

from may.utils.attribute_access import get_attribute
from may.venue_distributor.distributor_settings import normalise_match_value

logger = logging.getLogger(__name__)


class _ReportingMixin:
    def log_allocation_summary(self, world, eligible_count: int = None):
        """Log summary statistics of allocation."""
        total_people = len(world.people)
        allocated = self.owner.allocated_this_run

        logger.info(f"Allocation summary for {self.owner.venue_type}:")
        logger.debug(f"  - Total people in world: {total_people}")
        if eligible_count is not None:
            logger.info(
                f"  - Eligible people identified: {eligible_count} "
                f"({eligible_count / total_people * 100:.1f}%)"
            )
            logger.info(
                f"  - Allocated this run: {allocated} "
                f"({allocated / eligible_count * 100:.1f}%)"
                if eligible_count > 0
                else f"  - Allocated this run: {allocated}"
            )
        else:
            logger.info(f"  - Allocated this run: {allocated}")

    def log_unplaced_without_value(self, unplaced_people):
        """Warn, per match attribute, how many people left with no venue had no value for it."""
        for attribute in self.owner.config["eligibility"]["attributes"]:
            name = attribute["name"]
            without_value = sum(
                1 for person in unplaced_people
                if normalise_match_value(get_attribute(person, name), True) == ""
            )
            if without_value:
                logger.warning(
                    f"{self.owner.venue_type}: {without_value} people with no value for "
                    f"match attribute '{name}' got no venue."
                )
