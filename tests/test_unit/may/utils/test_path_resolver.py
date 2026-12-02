import os

import pytest

from may.utils import path_resolver
from may.utils.path_resolver import (
    DataFileNotFoundError,
    DataFileSpecError,
    as_path_list,
    data_file_paths,
)


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def data_dir(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return str(data)


class TestAsPathList:
    def test_single_string_becomes_one_element_list(self):
        assert as_path_list("a.csv", "x") == ["a.csv"]

    def test_list_passes_through(self):
        assert as_path_list(["a.csv", "b.csv"], "x") == ["a.csv", "b.csv"]

    def test_empty_list_raises(self):
        with pytest.raises(DataFileSpecError, match="empty"):
            as_path_list([], "households.data_file")

    def test_non_string_entry_raises(self):
        with pytest.raises(DataFileSpecError, match="path string"):
            as_path_list(["a.csv", 3], "x")

    def test_non_path_value_raises(self):
        with pytest.raises(DataFileSpecError, match="expected a path"):
            as_path_list({"a": 1}, "x")

    @pytest.mark.parametrize("spec", ["", ["a.csv", ""]])
    def test_empty_path_raises(self, spec):
        with pytest.raises(DataFileSpecError, match="households.data_file"):
            as_path_list(spec, "households.data_file")

    def test_spec_error_is_a_value_error(self):
        with pytest.raises(ValueError):
            as_path_list(3, "x")


class TestDataFilePaths:
    def _touch(self, directory, name):
        path = os.path.join(directory, name)
        open(path, "w").close()
        return path

    def test_single_relative_path_joined_onto_data_dir(self, data_dir):
        joined = self._touch(data_dir, "a.csv")
        assert data_file_paths("a.csv", data_dir, "x") == [joined]

    def test_list_keeps_order(self, data_dir):
        second = self._touch(data_dir, "b.csv")
        first = self._touch(data_dir, "a.csv")
        assert data_file_paths(["b.csv", "a.csv"], data_dir, "x") == [second, first]

    def test_relative_data_dir_gives_absolute_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        os.mkdir("data")
        self._touch("data", "a.csv")
        assert data_file_paths("a.csv", "data", "x") == [str(tmp_path / "data" / "a.csv")]

    def test_absolute_path_kept_as_written(self, tmp_path, data_dir):
        absolute = self._touch(str(tmp_path), "elsewhere.csv")
        assert data_file_paths(absolute, data_dir, "x") == [absolute]

    def test_substitutes_roots_in_path_and_data_dir(self, tmp_path, data_dir):
        path_resolver.init(config_root=str(tmp_path), data_root=data_dir, output_root="")
        absolute = self._touch(str(tmp_path), "a.csv")
        joined = self._touch(data_dir, "b.csv")
        assert data_file_paths("${config_root}/a.csv", None, "x") == [absolute]
        assert data_file_paths("b.csv", "${data_root}", "x") == [joined]

    def test_a_path_object_is_taken_as_text(self, data_dir):
        from pathlib import Path

        joined = self._touch(data_dir, "a.csv")
        assert data_file_paths(Path("a.csv"), data_dir, "x") == [joined]

    @pytest.mark.parametrize("spec", ["", [], ["a.csv", 3], {"a": 1}, None])
    def test_bad_shape_raises_spec_error_naming_label(self, data_dir, spec):
        with pytest.raises(DataFileSpecError, match="geography.hierarchy_file"):
            data_file_paths(spec, data_dir, "geography.hierarchy_file")

    def test_missing_files_all_listed(self, data_dir):
        self._touch(data_dir, "present.csv")
        missing_first = os.path.join(data_dir, "gone_a.csv")
        missing_second = os.path.join(data_dir, "gone_b.csv")
        with pytest.raises(DataFileNotFoundError) as caught:
            data_file_paths(["gone_a.csv", "present.csv", "gone_b.csv"], data_dir, "x")
        error = caught.value
        assert isinstance(error, FileNotFoundError)
        assert error.missing == [missing_first, missing_second]
        assert str(error) == f"not found: {missing_first}, {missing_second}"

    def test_folder_raises_naming_it_not_a_file(self, data_dir):
        folder = os.path.join(data_dir, "a_folder")
        os.mkdir(folder)
        with pytest.raises(DataFileNotFoundError) as caught:
            data_file_paths("a_folder", data_dir, "x")
        error = caught.value
        assert error.missing == []
        assert error.folders == [folder]
        assert str(error) == f"a folder, not a file: {folder}"

    def test_missing_and_folders_each_listed(self, data_dir):
        self._touch(data_dir, "present.csv")
        os.mkdir(os.path.join(data_dir, "folder_a"))
        os.mkdir(os.path.join(data_dir, "folder_b"))
        missing = os.path.join(data_dir, "gone.csv")
        folder_first = os.path.join(data_dir, "folder_a")
        folder_second = os.path.join(data_dir, "folder_b")
        with pytest.raises(DataFileNotFoundError) as caught:
            data_file_paths(
                ["folder_a", "gone.csv", "present.csv", "folder_b"], data_dir, "x"
            )
        error = caught.value
        assert error.missing == [missing]
        assert error.folders == [folder_first, folder_second]
        assert str(error) == (
            f"not found: {missing}; a folder, not a file: {folder_first}, {folder_second}"
        )
