"""Resolved configs for the sections every `BaseDistributor` type shares.

Each `_parse_*` returns a plain dict holding every key the build reads, defaults filled and
values normalised, or `FAILED`. The build indexes these dicts, never the raw mapping."""

import numpy as np

from may.geography.geography import check_geo_level
from may.preflight.config_reader import FAILED, all_or_failed, wrong_type_message

DISTANCE_UNITS = ("km", "miles", "meters")
WHEN_FULL = ("exclude", "overflow")
IF_MISSING = ("ignore", "default", "skip")
IF_ZERO = ("ignore", "skip")
MATCH_TYPES = ("numerical", "categorical")
PRIORITY_ORDERS = ("age_desc",)
EXCLUSION_KINDS = ("households",)
FALLBACK_STRATEGIES = ("skip", "relax_distance", "relax_capacity", "assign_closest")


def _parse_run_settings(reader):
    settings = reader.section("settings", default={})
    return all_or_failed(
        dict(
            verbose=settings.true_or_false("verbose", default=False),
            use_spatial_index=settings.true_or_false("use_spatial_index", default=True),
        )
    )


def _parse_search_limits(selection, count):
    """How many nearest venues each search widens to, in turn; four times `count` when absent."""
    search_limits = selection.whole_numbers("search_limits", default=None, give="a list of venue counts")
    if search_limits is None:
        return FAILED if count is FAILED else (count * 4,)
    if search_limits is FAILED:
        return FAILED
    if not search_limits:
        selection.problem("is empty; list the venue counts, or remove the key to use the default", at="search_limits")
        return FAILED
    return tuple(search_limits)


def _parse_venue_selection(reader, context, consider_by_choices):
    selection = reader.section("venue_selection", default={})
    venue_geo_level = check_geo_level(selection, "venue_geo_level", context)
    batch_geo_level = check_geo_level(selection, "batch_geo_level", context)
    count = selection.whole_number("count", default=5)
    fields = dict(
        venue_geo_level=venue_geo_level,
        batch_geo_level=venue_geo_level if batch_geo_level is None else batch_geo_level,
        locate_person_by=selection.name(
            "locate_person_by", default="geographical_unit.coordinates", give="a person attribute path"
        ),
        count=count,
        max_distance=selection.number("max_distance", default=10),
        max_distance_unit=selection.one_of("max_distance_unit", DISTANCE_UNITS, default="km"),
        search_limits=_parse_search_limits(selection, count),
        respect_capacity=selection.true_or_false("respect_capacity", default=True),
        consider_by=selection.one_of("consider_by", consider_by_choices, default="count"),
    )
    return all_or_failed(fields)


def _parse_capacity_handling(allocation):
    capacity_handling = allocation.section("capacity_handling", default={})
    fields = dict(
        if_missing=capacity_handling.one_of("if_missing", IF_MISSING, default="ignore"),
        if_zero=capacity_handling.one_of("if_zero", IF_ZERO, default="skip"),
        default_capacity=capacity_handling.whole_number("default_capacity", default=1000),
    )
    return all_or_failed(fields)


def _parse_allocation(reader):
    allocation = reader.section("allocation", default={})
    fields = dict(
        when_full=allocation.one_of("when_full", WHEN_FULL, default="exclude"),
        track_capacity=allocation.true_or_false("track_capacity", default=True),
        fixed_capacity=allocation.whole_number("fixed_capacity", default=None),
        capacity_column=allocation.name("capacity_column", default=None, give="the venue capacity column"),
        capacity_handling=_parse_capacity_handling(allocation),
    )
    return all_or_failed(fields)


REMOVE_FOR_NO_FILTER = "remove the key to apply no filter"


def _written_value(reader, key, instead):
    """The raw value at `key`; None when absent; a problem and `FAILED` when left blank.

    `instead`: what to do rather than give a value, offered as the intended alternative to a blank."""
    value = reader.value(key)
    if value is None and key in reader.value():
        reader.problem(f"left blank; give a value, or {instead}", at=key)
        return FAILED
    return value


def _single_value(reader, key, instead):
    """The value at `key` as written, if it is one value (not a list or mapping); None when absent."""
    value = _written_value(reader, key, instead)
    if isinstance(value, (dict, list)):
        reader.problem(wrong_type_message("a single value", value), at=key)
        return FAILED
    return value


def single_values(reader, key, instead):
    """The list at `key` as written, each item one value; None when absent."""
    values = _written_value(reader, key, instead)
    if values is None or values is FAILED:
        return values
    if not isinstance(values, list):
        reader.problem(wrong_type_message("a list", values), at=key)
        return FAILED
    if not values:
        reader.problem(f"lists no values, so nobody passes; give at least one, or {instead}", at=key)
        return FAILED
    good = True
    for position, item in enumerate(values, start=1):
        if isinstance(item, (dict, list)):
            reader.problem(wrong_type_message("a single value", item), at=f"{key}[{position}]")
            good = False
    return tuple(values) if good else FAILED


def _bound(rule, key):
    """A filter's `min` or `max`: a number; None when absent (no bound); a problem when left blank."""
    value = _written_value(rule, key, instead="remove the key for no bound")
    return value if value is None or value is FAILED else rule.number(key)


CONDITION_KEYS = ("min", "max", "values", "present")
FILTER_KEYS = ("attribute", *CONDITION_KEYS, "description")


def _present(rule):
    """True when `present: true` is written; anything else written there is a problem."""
    if "present" not in rule.value():
        return False
    if rule.value("present") is True:
        return True
    rule.problem("takes only true; remove the filter to apply no filter", at="present")
    return FAILED


def _unknown_key_messages(rule):
    """Set messages for keys person filters no longer read."""
    written_value = rule.value("value")
    shown = written_value if written_value is not None and not isinstance(written_value, (dict, list)) else "x"
    return {
        "type": "remove it; the condition sets how values compare",
        "value": f"no longer read; write values: [{shown}]",
    }


def _filter_type(rule):
    """`numerical` for min/max, `categorical` for values, `present` for present only;
    a problem when min/max and values are both written."""
    written = rule.value()
    has_range = "min" in written or "max" in written
    has_values = "values" in written
    if has_range and has_values:
        rule.problem("mixes min/max with values; a filter compares numbers or matches values, not both")
        return FAILED
    if has_range:
        return "numerical"
    return "categorical" if has_values else "present"


def _parse_filter(rule):
    """A resolved person filter; its `type` comes from its condition."""
    if rule.failed:
        return FAILED
    if rule.only_keys(FILTER_KEYS, messages=_unknown_key_messages(rule)) is FAILED:
        return FAILED
    attribute = rule.name("attribute", give="the attribute the filter reads")
    if not any(key in rule.value() for key in CONDITION_KEYS):
        rule.problem("states no condition; give min/max, values, or present: true")
        return FAILED
    fields = dict(
        attribute=attribute,
        type=_filter_type(rule),
        min=_bound(rule, "min"),
        max=_bound(rule, "max"),
        values=single_values(rule, "values", instead=REMOVE_FOR_NO_FILTER),
        present=_present(rule),
    )
    if all_or_failed(fields) is FAILED:
        return FAILED
    del fields["present"]
    return fields


def parse_filters(reader, key):
    """The filters in the list at `key`, absent → none; `FAILED` when any is a problem."""
    rules = reader.items(key, default=None)
    if rules is None:
        return ()
    if rules is FAILED:
        return FAILED
    return all_or_failed(tuple(_parse_filter(rule) for rule in rules))


def _parse_venue_constraints(attribute):
    constraints = attribute.section("venue_constraints", default=None)
    if constraints is None:
        return None
    if constraints.failed:
        return FAILED
    fields = dict(
        min_column=constraints.name("min_column", default=None, give="the venue column of the lowest value"),
        max_column=constraints.name("max_column", default=None, give="the venue column of the highest value"),
    )
    return all_or_failed(fields)


def normalise_match_value(value, case_sensitive):
    """A venue or person value as matching rules compare it: text, whole numbers without `.0`,
    lowercased unless `case_sensitive`; none or NaN → empty text."""
    if value is None or value == "":
        return ""
    if isinstance(value, (float, np.floating)) and np.isnan(value):
        return ""
    if isinstance(value, (float, np.floating)) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value).strip()
        if text.endswith(".0"):
            text = text[:-2]
    return text if case_sensitive else text.lower()


def _parse_matching_rules(attribute, attribute_type, case_sensitive):
    """Venue value → the person values it accepts, both normalised as the build compares them.

    Required and non-empty for a categorical attribute, which places nobody without rules.
    Two venue values the same once normalised are a problem at the later one."""
    noun = "the person values each venue value accepts"
    if attribute_type == "categorical":
        rules = attribute.section("matching_rules", give=noun)
    else:
        rules = attribute.section("matching_rules", default=None, give=noun)
        if rules is None:
            return {}
    if rules.failed or case_sensitive is FAILED:
        return FAILED
    if attribute_type == "categorical" and not rules.keys():
        attribute.problem(f"must not be empty; give {noun}", at="matching_rules")
        return FAILED
    matching_rules = {}
    written_venue_values = {}
    good = True
    for written_key, venue_value in rules.keys_as_text().items():
        person_values = rules.texts(written_key, give="the person values this venue value accepts")
        if venue_value is FAILED or person_values is FAILED:
            good = False
            continue
        match_key = normalise_match_value(venue_value, case_sensitive)
        if match_key in matching_rules:
            earlier = written_venue_values[match_key]
            rules.problem(f"matches the same venues as {earlier!r}; merge the two rules", at=written_key)
            good = False
            continue
        written_venue_values[match_key] = venue_value
        matching_rules[match_key] = tuple(normalise_match_value(value, case_sensitive) for value in person_values)
    return matching_rules if good else FAILED


def _parse_match_attribute(attribute):
    case_sensitive = attribute.true_or_false("case_sensitive", default=False)
    attribute_type = attribute.one_of("type", MATCH_TYPES)
    venue_column_noun = "the venue column to match against"
    if attribute_type == "categorical":
        # A categorical rule is looked up by the venue's value, so it needs the column holding it.
        venue_column = attribute.name("venue_column", give=venue_column_noun)
    else:
        venue_column = attribute.name("venue_column", default=None, give=venue_column_noun)
    fields = dict(
        name=attribute.name("name", give="the person attribute to match"),
        type=attribute_type,
        venue_column=venue_column,
        venue_constraints=_parse_venue_constraints(attribute),
        case_sensitive=case_sensitive,
        matching_rules=_parse_matching_rules(attribute, attribute_type, case_sensitive),
    )
    return all_or_failed(fields)


def _parse_match_attributes(eligibility):
    attributes = eligibility.items("attributes", default=None)
    if attributes is None:
        return ()
    if attributes is FAILED:
        return FAILED
    return all_or_failed(tuple(_parse_match_attribute(attribute) for attribute in attributes))


def _parse_exclusion(eligibility):
    exclude = eligibility.section("exclude", default=None)
    if exclude is None:
        return {"households": {}}
    if exclude.failed:
        return FAILED
    good = True
    for kind in exclude.keys():
        if kind not in EXCLUSION_KINDS:
            exclude.problem(
                f"is not an exclusion; only {', '.join(EXCLUSION_KINDS)} (property: value) can be excluded", at=kind
            )
            good = False
    households = exclude.section("households", default=None)
    if households is None:
        return {"households": {}} if good else FAILED
    if households.failed:
        return FAILED
    properties = {}
    for property_name in households.keys():
        value = _single_value(households, property_name, instead="remove the key to exclude nobody by it")
        if value is FAILED:
            good = False
        properties[str(property_name)] = value
    return {"households": properties} if good else FAILED


def _parse_priority_group(group):
    fields = dict(
        name=group.name("name", default="unnamed", give="the group name"),
        priority=group.whole_number("priority", default=999),
        allow_overflow=group.true_or_false("allow_overflow", default=False),
        search_limits=group.whole_numbers("search_limits", default=None, give="a list of venue counts"),
        filters=parse_filters(group, "filters"),
        probability_config=group.value("probability_config"),
    )
    if all_or_failed(fields) is FAILED:
        return FAILED
    if fields["search_limits"] is not None:
        fields["search_limits"] = tuple(fields["search_limits"])
    return fields


def _parse_priority_allocation(eligibility):
    priority = eligibility.section("priority_allocation", default={})
    groups = priority.items("groups", default=None)
    fields = dict(
        enabled=priority.true_or_false("enabled", default=False),
        priority_order=priority.one_of("priority_order", PRIORITY_ORDERS, default=None),
        groups=(),
    )
    if groups is FAILED:
        fields["groups"] = FAILED
    elif groups is not None:
        fields["groups"] = all_or_failed(tuple(_parse_priority_group(group) for group in groups))
    if priority.failed:
        return FAILED
    return all_or_failed(fields)


def _parse_eligibility(reader):
    eligibility = reader.section("eligibility", default={})
    fields = dict(
        global_filters=parse_filters(eligibility, "global_filters"),
        attributes=_parse_match_attributes(eligibility),
        exclude=_parse_exclusion(eligibility),
        require_unassigned=eligibility.true_or_false("require_unassigned", default=True),
        priority_allocation=_parse_priority_allocation(eligibility),
    )
    if eligibility.failed:
        return FAILED
    return all_or_failed(fields)


def _parse_validation(reader):
    validation = reader.section("validation", default={})
    required = validation.names(
        "required_person_attributes", default=[], give="a list of person attribute paths"
    )
    if required is FAILED or validation.failed:
        return FAILED
    return {"required_person_attributes": tuple(required)}


def parse_distributor_settings(reader, context, consider_by_choices):
    """The shared sections read through `reader`; `FAILED` when any is a problem.

    `consider_by_choices` is the distributor type's own `venue_selection.consider_by` vocabulary."""
    sections = dict(
        run=_parse_run_settings(reader),
        venue_selection=_parse_venue_selection(reader, context, consider_by_choices),
        allocation=_parse_allocation(reader),
        eligibility=_parse_eligibility(reader),
        validation=_parse_validation(reader),
    )
    return all_or_failed(sections)


def parse_fallback(reader):
    """The `fallback` section, `single_venue`'s own; `FAILED` when any key is a problem."""
    fallback = reader.section("fallback", default={})
    relax_params = fallback.section("relax_params", default={})
    relaxing = all_or_failed(
        dict(
            distance_multiplier=relax_params.number("distance_multiplier", default=2.0),
            max_iterations=relax_params.whole_number("max_iterations", default=3),
        )
    )
    fields = dict(strategy=fallback.one_of("strategy", FALLBACK_STRATEGIES, default="skip"), relax_params=relaxing)
    if fallback.failed or relax_params.failed:
        return FAILED
    return all_or_failed(fields)
