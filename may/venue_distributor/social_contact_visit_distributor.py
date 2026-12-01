"""
SocialContactVisitDistributor: Assigns visit_social_contact activity based on social contacts' residences.

This distributor creates a derived activity where the venues are the residences
of a person's social contacts. It runs AFTER relationship building so that
social_contacts are already populated.

The activity allows disease modeling to track visits to contacts' homes.
"""

import logging
from pathlib import Path
from typing import Dict, Any
from may.preflight.config_reader import FAILED, all_or_failed
from may.venue_distributor.distributor_settings import single_values

logger = logging.getLogger(__name__)

# The conditions `_check_eligibility` applies; a filter with none of them passes everyone.
FILTER_CONDITIONS = ("values", "min", "max")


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
            global_filters=cls._parse_global_filters(reader.section("eligibility", default={})),
        )
        return all_or_failed(settings)

    @staticmethod
    def _parse_global_filters(eligibility):
        """`eligibility.global_filters` as a tuple of rules, each with every condition key present."""
        filter_readers = eligibility.items("global_filters", default=None)
        if filter_readers is FAILED:
            return FAILED
        rules = []
        for rule in filter_readers or ():
            attribute = rule.name("attribute", give="the attribute the filter reads")
            if attribute is not FAILED and not any(condition in rule.keys() for condition in FILTER_CONDITIONS):
                rule.problem(f"sets none of {list(FILTER_CONDITIONS)}, so it filters nobody out")
                attribute = FAILED
            resolved_rule = dict(
                attribute=attribute,
                values=single_values(rule, "values", instead="remove the filter"),
                min=rule.number("min", default=None, give="the lowest value that passes"),
                max=rule.number("max", default=None, give="the highest value that passes"),
            )
            rules.append(all_or_failed(resolved_rule))
        return all_or_failed(tuple(rules))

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

    def _check_eligibility(self, person) -> bool:
        """
        Check if a person is eligible based on global filters.

        Args:
            person: Person object to check

        Returns:
            True if person passes all filters
        """
        for filter_config in self.global_filters:
            attribute = filter_config["attribute"]

            # Get attribute value (support nested attributes)
            if attribute.startswith("properties."):
                prop_name = attribute.split(".", 1)[1]
                value = person.properties.get(prop_name)
            elif hasattr(person, attribute):
                value = getattr(person, attribute)
            else:
                continue

            # Check filter conditions
            if filter_config["values"] is not None:
                if value not in filter_config["values"]:
                    return False

            if filter_config["min"] is not None:
                if value is None or value < filter_config["min"]:
                    return False

            if filter_config["max"] is not None:
                if value is None or value > filter_config["max"]:
                    return False

        return True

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
        logger.info(f"Starting social contact visit allocation...")
        logger.info(f"  Source property: {self.source_property_key}")
        logger.info(f"  Activity key: {self.activity_map_key}")

        all_people = world.population.get_all_people()

        for person in all_people:
            self.stats["people_processed"] += 1

            # Check eligibility
            if not self._check_eligibility(person):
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
