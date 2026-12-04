"""
`MultiVenueDistributor` stacks every file named by a participation filter's
`data_file` into one lookup, keyed on the `row_filters` CSV columns.
"""
import pytest

from may.utils.stacked_input import StackedInputError
from tests.test_unit.may.venue_distributor.distributor_checks import from_config, write

HEADER = "age_band,pct_male,pct_female\n"
VALID = "distributor_type: multi_venue\nactivity_map_key: leisure\nvenue_types: [gym]\n"


def participation_file(tmp_path, name, rows):
    path = tmp_path / name
    path.write_text(HEADER + rows)
    return str(path)


def distributor_reading(tmp_path, data_file):
    text = VALID + (
        "venue_type_config:\n  gym:\n    participation_filter:\n"
        f"      data_file: {data_file}\n"
        "      row_filters:\n"
        "        - person_attribute: age\n"
        "          csv_column: age_band\n"
        "          match_type: age_range\n"
        "      probability_column:\n"
        "        person_attribute: sex\n"
        "        column_template: 'pct_{value}'\n"
    )
    return from_config(write(tmp_path, text))


def lookup(distributor):
    return distributor.participation_data["gym"]["lookup_index"]


def test_a_single_path_still_loads(tmp_path):
    path = participation_file(tmp_path, "gym.csv", "16-24,0.3,0.2\n")

    distributor = distributor_reading(tmp_path, path)

    assert lookup(distributor) == {("16-24",): {"male": 0.3, "female": 0.2}}


def test_two_files_are_stacked_into_one_lookup(tmp_path):
    young = participation_file(tmp_path, "young.csv", "16-24,0.3,0.2\n")
    old = participation_file(tmp_path, "old.csv", "25-34,0.4,0.1\n")

    distributor = distributor_reading(tmp_path, f"[{young}, {old}]")

    assert set(lookup(distributor)) == {("16-24",), ("25-34",)}


def test_the_same_filter_key_in_two_files_raises(tmp_path):
    first = participation_file(tmp_path, "first.csv", "16-24,0.3,0.2\n")
    second = participation_file(tmp_path, "second.csv", "16-24,0.4,0.1\n")

    with pytest.raises(StackedInputError, match="already appear") as raised:
        distributor_reading(tmp_path, f"[{first}, {second}]")

    assert "first.csv" in str(raised.value) and "second.csv" in str(raised.value)


def test_the_same_filter_key_twice_in_one_file_raises(tmp_path):
    path = participation_file(tmp_path, "gym.csv", "16-24,0.3,0.2\n16-24,0.4,0.1\n")

    with pytest.raises(StackedInputError):
        distributor_reading(tmp_path, path)


def test_an_unreadable_file_fails_closed_rather_than_raising(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("")

    distributor = distributor_reading(tmp_path, str(empty))

    assert lookup(distributor) == {}


def distributor_matching_age_exactly(tmp_path, data_file):
    text = VALID + (
        "venue_type_config:\n  gym:\n    participation_filter:\n"
        f"      data_file: {data_file}\n"
        "      row_filters:\n"
        "        - person_attribute: age\n"
        "          csv_column: age\n"
        "          match_type: exact\n"
        "      probability_column:\n"
        "        person_attribute: sex\n"
        "        column_template: 'pct_{value}'\n"
    )
    return from_config(write(tmp_path, text))


def test_exact_keys_stay_whole_numbers_when_another_file_reads_as_decimals(tmp_path):
    whole = tmp_path / "whole.csv"
    whole.write_text("age,pct_male,pct_female\n18,0.3,0.2\n")
    decimal = tmp_path / "decimal.csv"
    decimal.write_text("age,pct_male,pct_female\n19,0.4,0.1\n19.5,0.5,0.5\n")

    distributor = distributor_matching_age_exactly(tmp_path, f"[{whole}, {decimal}]")

    assert set(lookup(distributor)) == {("18",), ("19",), ("19.5",)}


@pytest.mark.parametrize("files", [["one.csv"], ["one.csv", "two.csv"]])
def test_a_blank_filter_key_raises(tmp_path, files):
    for name in files:
        (tmp_path / name).write_text("age,pct_male,pct_female\n,0.5,0.5\n")
    data_file = "[" + ", ".join(str(tmp_path / name) for name in files) + "]"

    with pytest.raises(StackedInputError, match="blank"):
        distributor_matching_age_exactly(tmp_path, data_file)
