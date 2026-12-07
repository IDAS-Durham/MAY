"""
`RouteDistributor._load_legs_table` stacks every file named by `legs_table` into
one routing index, keyed on (origin_mgu, dest_mgu, mode_class, leg_idx).
"""
import pytest

from may.utils.stacked_input import StackedInputError
from tests.test_unit.may.venue_distributor.distributor_checks import from_config, write

HEADER = "origin_mgu,dest_mgu,mode_class,leg_idx,line_id,board_mgu,alight_mgu\n"
SOURCES = (
    "origin_source:\n  type: ancestor\n  from: geographical_unit\n  level: MGU\n"
    "destination_source:\n  type: ancestor\n  from: properties.workplace_mgu\n  level: MGU\n"
)


def legs_file(tmp_path, name, rows, header=HEADER):
    path = tmp_path / name
    path.write_text(header + rows)
    return str(path)


def distributor_reading(tmp_path, paths, extra=""):
    listed = ", ".join(paths)
    text = (
        f"distributor_type: route\nleg_venue_type: train_line\nlegs_table: [{listed}]\n"
        + SOURCES + extra
    )
    return from_config(write(tmp_path, text))


def test_a_single_path_still_loads(tmp_path):
    path = legs_file(tmp_path, "legs.csv", "M1,M2,train,0,L1,M1,M2\n")
    text = (
        f"distributor_type: route\nleg_venue_type: train_line\nlegs_table: {path}\n" + SOURCES
    )

    index = from_config(write(tmp_path, text))._load_legs_table()

    assert list(index) == [("M1", "M2", "train")]


def test_two_files_with_different_routes_give_one_index(tmp_path):
    first = legs_file(tmp_path, "north.csv", "M1,M2,train,0,L1,M1,M2\n")
    second = legs_file(tmp_path, "south.csv", "M3,M4,train,0,L2,M3,M4\nM3,M4,train,1,L3,M4,M4\n")

    index = distributor_reading(tmp_path, [first, second])._load_legs_table()

    assert set(index) == {("M1", "M2", "train"), ("M3", "M4", "train")}
    assert [leg["line_id"] for leg in index[("M3", "M4", "train")]] == ["L2", "L3"]


def test_the_same_leg_in_two_files_raises(tmp_path):
    first = legs_file(tmp_path, "north.csv", "M1,M2,train,0,L1,M1,M2\n")
    second = legs_file(tmp_path, "south.csv", "M1,M2,train,0,L9,M1,M2\n")

    with pytest.raises(StackedInputError, match="already appear") as raised:
        distributor_reading(tmp_path, [first, second])._load_legs_table()

    assert "north.csv" in str(raised.value) and "south.csv" in str(raised.value)


def test_the_same_leg_in_another_mode_class_is_not_a_clash(tmp_path):
    first = legs_file(tmp_path, "train.csv", "M1,M2,train,0,L1,M1,M2\n")
    second = legs_file(tmp_path, "tube.csv", "M1,M2,tube,0,T1,M1,M2\n")

    index = distributor_reading(tmp_path, [first, second])._load_legs_table()

    assert set(index) == {("M1", "M2", "train"), ("M1", "M2", "tube")}


def test_files_with_mismatched_columns_raise(tmp_path):
    first = legs_file(tmp_path, "north.csv", "M1,M2,train,0,L1,M1,M2\n")
    second = legs_file(
        tmp_path, "south.csv", "M3,M4,train,0,L2,M3,M4,4\n", header=HEADER.rstrip() + ",t_board_min\n"
    )

    with pytest.raises(StackedInputError, match="column mismatch"):
        distributor_reading(tmp_path, [first, second])._load_legs_table()


def test_class_filter_applies_to_the_stacked_table(tmp_path):
    first = legs_file(tmp_path, "train.csv", "M1,M2,train,0,L1,M1,M2\n")
    second = legs_file(tmp_path, "tube.csv", "M3,M4,tube,0,T1,M3,M4\n")

    distributor = distributor_reading(tmp_path, [first, second], "class_filter: tube\n")

    assert list(distributor._load_legs_table()) == [("M3", "M4", "tube")]
