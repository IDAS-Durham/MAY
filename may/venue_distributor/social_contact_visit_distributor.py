"""
SocialContactVisitDistributor: Assigns visit_social_contact activity based on social contacts' residences.

This distributor creates a derived activity where the venues are the residences
of a person's social contacts. It runs AFTER relationship building so that
social_contacts are already populated.

The activity allows disease modeling to track visits to contacts' homes.
"""

import logging
from pathlib import Path
from typing import Any, Dict, Tuple
from may.preflight.config_reader import FAILED, all_or_failed
from may.venue_distributor._filtering import person_matches_filters
from may.venue_distributor.distributor_settings import parse_filters
from may.venue_distributor._attribute_check import (
    filter_paths,
    numerical_filter_paths,
    warn_about_attributes_nobody_has,
    warn_about_non_numeric_values,
)

logger = logging.getLogger(__name__)


class SocialContactVisitDistributor:
    """
    Distributor that assigns visit_social_contact activity based on social contacts.

    For each person with social contacts:
    1. Look up each contact's residence from their activity_map
    2. Add that residence to this person's activity_map under 'visit_social_contact'

    This creates a derived activity where venues are determined by relationships,
    not by direct venue allocation.
    """

    @classmethod
    def parse(cls, reader, context):
        """Its own schema, recorded through `reader`; it shares no checks with `BaseDistributor`,
        so its resolved config holds only its own keys."""
        source_property_key = reader.section("source", default={}).name(
            "property_key", default="social_contacts", give="the person property holding contact ids"
        )
        max_contacts = reader.whole_number("max_contacts", default=None)
        if max_contacts not in (None, FAILED) and max_contacts < 1:
            reader.problem(f"must be a whole number, 1 or more; got {max_contacts!r}", at="max_contacts")
            max_contacts = FAILED
        settings = dict(
            activity_map_key=reader.name(
                "activity_map_key", default="visit_social_contact", give="the activity visits are registered under"
            ),
            activity_type=reader.name("activity_type", default="household", give="the venue type visited"),
            source_property_key=source_property_key,
            subset_key=reader.name("subset_key", default="visitor", give="the venue subset visitors join"),
            max_contacts=max_contacts,
            global_filters=parse_filters(reader.section("eligibility", default={}), "global_filters"),
        )
        return all_or_failed(settings)

    def __init__(self, config: Dict, config_path=None):
        """
        Initialise SocialContactVisitDistributor from its resolved config; reads no file.

        Args:
            config: The resolved config, see `parse`
            config_path: Where the config file was found
        """
        self.config = config
        self.config_path = Path(config_path) if config_path is not None else None

        self.activity_map_key = config["activity_map_key"]
        self.activity_type = config["activity_type"]
        # Where to find social contacts
        self.source_property_key = config["source_property_key"]
        # Which subset to add visitors to
        self.subset_key = config["subset_key"]
        self.max_contacts = config["max_contacts"]
        self.global_filters = config["global_filters"]

        # Statistics
        self.stats = {
            "people_processed": 0,
            "people_with_contacts": 0,
            "total_visits_assigned": 0,
            "contacts_without_residence": 0,
        }

        logger.info(
            f"Initialized SocialContactVisitDistributor: "
            f"activity_map_key='{self.activity_map_key}', "
            f"source='{self.source_property_key}', "
            f"max_contacts={self.max_contacts}"
        )

    def person_attribute_reads(self) -> Dict[str, Tuple[str, ...]]:
        """YAML section → the person attribute paths this distributor reads from it by name."""
        return {"eligibility.global_filters": filter_paths(self.global_filters)}

    def numerical_filter_reads(self) -> Dict[str, Tuple[str, ...]]:
        """YAML section → the person attribute paths its `min`/`max` filters read."""
        return {"eligibility.global_filters": numerical_filter_paths(self.global_filters)}

    def allocate(self, world) -> Dict[str, Any]:
        """
        Assign visit_social_contact activity to all eligible people.

        For each person:
        1. Check eligibility
        2. Get their social contacts from properties
        3. For each contact, get their residence
        4. Add the residence to this person's visit_social_contact activity

        Args:
            world: World object containing population and venues

        Returns:
            Statistics dictionary
        """
        people = world.population.get_all_people()
        warn_about_attributes_nobody_has(self.person_attribute_reads(), self.config_path, people)
        warn_about_non_numeric_values(self.numerical_filter_reads(), self.config_path, people)
        logger.info(f"Starting social contact visit allocation...")
        logger.info(f"  Source property: {self.source_property_key}")
        logger.info(f"  Activity key: {self.activity_map_key}")

        all_people = world.population.get_all_people()

        for person in all_people:
            self.stats["people_processed"] += 1

            if not person_matches_filters(person, self.global_filters):
                continue

            # Get social contacts
            contact_ids = person.properties.get(self.source_property_key, [])
            if not contact_ids:
                continue

            self.stats["people_with_contacts"] += 1

            # Limit contacts if configured
            if self.max_contacts and len(contact_ids) > self.max_contacts:
                contact_ids = contact_ids[: self.max_contacts]

            # Initialize activity if needed
            if self.activity_map_key not in person.activities:
                person.add_activity(self.activity_map_key)

            if not isinstance(person.activity_map.get(self.activity_map_key), dict):
                person.activity_map[self.activity_map_key] = {}

            if self.activity_type not in person.activity_map[self.activity_map_key]:
                person.activity_map[self.activity_map_key][self.activity_type] = []

            # Process each contact
            for contact_id in contact_ids:
                contact = world.population.get_person(contact_id)
                if contact is None:
                    continue

                # Get contact's residence
                residence_activity = contact.activity_map.get("residence", {})

                # Try to find household or any residence type
                residence_subsets = None
                for venue_type in ["household", "farm", "manor", "cottage"]:
                    if venue_type in residence_activity:
                        residence_subsets = residence_activity[venue_type]
                        break

                # Fallback: try any key in residence activity
                if residence_subsets is None and residence_activity:
                    first_key = next(iter(residence_activity.keys()), None)
                    if first_key:
                        residence_subsets = residence_activity[first_key]

                if not residence_subsets:
                    self.stats["contacts_without_residence"] += 1
                    continue

                # Add contact's residence to this person's visit activity
                for subset in residence_subsets:
                    # Avoid duplicates (check by subset identity, not venue
                    # ID, so distinct subsets at the same venue both record)
                    already_added = any(
                        s is subset
                        for s in person.activity_map[self.activity_map_key][
                            self.activity_type
                        ]
                    )
                    if not already_added:
                        person.activity_map[self.activity_map_key][
                            self.activity_type
                        ].append(subset)
                        self.stats["total_visits_assigned"] += 1

        # Log results
        logger.info(f"Social contact visit allocation complete:")
        logger.info(f"  People processed: {self.stats['people_processed']:,}")
        logger.info(f"  People with contacts: {self.stats['people_with_contacts']:,}")
        logger.info(
            f"  Total visit venues assigned: {self.stats['total_visits_assigned']:,}"
        )
        if self.stats["contacts_without_residence"] > 0:
            logger.warning(
                f"  Contacts without residence: {self.stats['contacts_without_residence']:,}"
            )

        return self.stats
