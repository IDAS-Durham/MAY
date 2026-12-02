"""The `households` block, read by the residence step at key path `households`."""
import pytest

from may.utils import path_resolver
from tests.test_unit.may.residence.household_checks import check_households

CATEGORIES = (
    "categories:\n"
    "  - {name: Kids, symbol: K, attribute: age, type: numerical,"
    " numerical: {min: 0, max: 17}}\n"
    "  - {name: Adults, symbol: A, attribute: age, type: numerical,"
    " numerical: {min: 18, max: null}}\n"
)
DEMOTION = "demotion:\n  enabled: true\n  max_attempts: 10\n  min_household_size: 1\n"
RULES = "enabled: true\n"


@pytest.fixture(autouse=True)
def reset_resolver(monkeypatch):
    monkeypatch.setattr(path_resolver, "_resolver", None)


@pytest.fixture
def working_dir(tmp_path, monkeypatch):
    working = tmp_path / "working"
    working.mkdir()
    (working / "data").mkdir()
    monkeypatch.chdir(working)
    return working


@pytest.fixture
def write_block(working_dir):
    """Write household YAML files in the working dir, and a stub data/households.csv;
    return the block pointing at them."""

    def write(config_text=CATEGORIES + DEMOTION, rules_text=RULES, **overrides):
        (working_dir / "households.yaml").write_text(config_text)
        (working_dir / "data" / "households.csv").write_text("geo_unit\n")
        block = {
            "data_dir": "data",
            "data_file": "households.csv",
            "config_file": "households.yaml",
        }
        if rules_text is not None:
            (working_dir / "rules.yaml").write_text(rules_text)
            block["rules_file"] = "rules.yaml"
        block.update(overrides)
        return block

    return write


def problem_lines(report):
    return [(finding.key, finding.message) for finding in report.problems]


def warning_lines(report):
    return [(finding.key, finding.message) for finding in report.warnings]


@pytest.mark.parametrize("key", ["data_dir", "config_file", "rules_file"])
@pytest.mark.parametrize("value", [["a.yaml"], {"path": "a.yaml"}], ids=["list", "mapping"])
def test_a_path_that_is_a_list_or_mapping_is_problem(write_block, key, value):
    household_config, report = check_households(write_block(**{key: value}))
    assert household_config is None
    assert [finding.key for finding in report.problems] == [f"households.{key}"]
    assert report.problems[0].message.startswith("must be text; got a ")


def test_clean_block_is_parsed(write_block, working_dir):
    household_config, report = check_households(write_block())
    assert not report.problems and not report.warnings
    assert household_config.data_dir == str(working_dir / "data")
    assert household_config.config_path == str(working_dir / "households.yaml")
    assert [category["symbol"] for category in household_config.config["categories"]] == [
        "K",
        "A",
    ]
    assert household_config.rules_path == str(working_dir / "rules.yaml")
    assert household_config.data_file == [str(working_dir / "data" / "households.csv")]
    assert household_config.column_policy == "strict"


def test_column_policy_is_carried(write_block):
    household_config, _ = check_households(
        write_block(column_policy="union_zero_fill")
    )
    assert household_config.column_policy == "union_zero_fill"


@pytest.mark.parametrize("value", ["union_zerofill", 3])
def test_unknown_column_policy_is_problem(write_block, value):
    household_config, report = check_households(
        write_block(column_policy=value)
    )
    assert household_config is None
    assert [finding.key for finding in report.problems] == ["households.column_policy"]
    assert "strict" in report.problems[0].message


def test_blank_column_policy_is_problem(write_block):
    household_config, report = check_households(write_block(column_policy=None))
    assert household_config is None
    assert problem_lines(report) == [(
        "households.column_policy",
        "left blank; give a value, or remove the key to use the default",
    )]


def test_blank_rules_file_is_problem(write_block):
    household_config, report = check_households(write_block(rules_text=None, rules_file=None))
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == ["households.rules_file"]


def test_whole_number_category_name_is_read_as_text(write_block):
    household_config, report = check_households(write_block(config_text=(
        "categories:\n  - {name: 1, symbol: K, attribute: age, type: numerical}\n" + DEMOTION
    )))
    assert not report.problems
    assert household_config.config["categories"][0]["name"] == "1"


def test_data_file_list_is_carried_as_absolute_paths(write_block, working_dir):
    for name in ("a.csv", "b.csv"):
        (working_dir / "data" / name).write_text("geo_unit\n")
    household_config, report = check_households(
        write_block(data_file=["a.csv", "b.csv"])
    )
    assert not report.problems
    assert household_config.data_file == [
        str(working_dir / "data" / "a.csv"),
        str(working_dir / "data" / "b.csv"),
    ]


REQUIRED_NOUNS = {
    "config_file": "a path to the household config YAML",
    "data_file": "a path or a list of paths to household CSVs",
}


@pytest.mark.parametrize("key", list(REQUIRED_NOUNS))
def test_required_key_absent_is_problem(write_block, key):
    block = write_block()
    del block[key]
    household_config, report = check_households(block)
    assert household_config is None
    assert problem_lines(report) == [(f"households.{key}", f"not set; give {REQUIRED_NOUNS[key]}")]


@pytest.mark.parametrize("key", list(REQUIRED_NOUNS))
def test_required_key_blank_is_problem(write_block, key):
    household_config, report = check_households(write_block(**{key: None}))
    assert household_config is None
    assert problem_lines(report) == [(f"households.{key}", f"left blank; give {REQUIRED_NOUNS[key]}")]


def test_required_path_empty_is_problem(write_block):
    household_config, report = check_households(write_block(config_file=""))
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"must not be empty; give {REQUIRED_NOUNS['config_file']}")
    ]


def test_without_data_dir_data_files_are_relative_to_the_world_config(write_block, working_dir):
    (working_dir / "households.csv").write_text("geo_unit\n")
    block = write_block(data_file="households.csv")
    del block["data_dir"]
    household_config, report = check_households(block)
    assert not report.problems
    assert household_config.data_file == [str(working_dir / "households.csv")]


@pytest.mark.parametrize(
    "written, message",
    [
        (None, "left blank; give a value, or remove the key to use the default"),
        ("", "must not be empty; give the households data directory, or remove the key to use the default"),
    ],
    ids=["blank", "empty"],
)
def test_blank_or_empty_data_dir_is_problem(write_block, written, message):
    household_config, report = check_households(write_block(data_dir=written))
    assert household_config is None
    assert problem_lines(report) == [("households.data_dir", message)]


def test_every_required_key_unset_is_one_problem_each(working_dir):
    household_config, report = check_households({})
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == [
        "households.config_file",
        "households.data_file",
    ]


def test_config_file_only_under_data_dir_is_not_found(write_block, working_dir):
    block = write_block()
    (working_dir / "households.yaml").rename(working_dir / "data" / "households.yaml")
    household_config, report = check_households(block)
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"not found: {working_dir / 'households.yaml'}")
    ]


def test_config_file_not_found_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(config_file="missing.yaml")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"not found: {working_dir / 'missing.yaml'}")
    ]


def test_config_file_invalid_yaml_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(config_text="categories:\n  - [unclosed\n")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"{working_dir / 'households.yaml'} is not valid YAML at line 3, column 1")
    ]


def test_config_file_empty_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(config_text="# nothing\n")
    )
    assert household_config is None
    assert problem_lines(report) == [("households.config_file", f"{working_dir / 'households.yaml'} is empty")]


def test_config_file_not_mapping_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(config_text="- Kids\n")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"{working_dir / 'households.yaml'} must hold a mapping; got a list")
    ]


def test_categories_unset_is_problem(write_block):
    household_config, report = check_households(
        write_block(config_text=DEMOTION)
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file (households.yaml): categories", "not set; give a list of categories")
    ]


def test_categories_not_list_is_problem(write_block):
    household_config, report = check_households(
        write_block(config_text="categories:\n  Kids: K\n" + DEMOTION)
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file (households.yaml): categories", "must be a list; got a mapping")
    ]


def test_category_not_mapping_is_problem(write_block):
    household_config, report = check_households(
        write_block(config_text="categories:\n  - Kids\n" + DEMOTION)
    )
    assert household_config is None
    assert problem_lines(report) == [
        (
            "households.config_file (households.yaml): categories[1]",
            "must be a mapping; got text 'Kids'",
        )
    ]


CATEGORY_NOUNS = {
    "name": "a category name",
    "symbol": "a category symbol",
    "attribute": "the person attribute the category reads",
    "type": "numerical or categorical",
}


@pytest.mark.parametrize("key", list(CATEGORY_NOUNS))
def test_category_key_unset_is_problem(write_block, key):
    fields = {"name": "Kids", "symbol": "K", "attribute": "age", "type": "categorical"}
    del fields[key]
    entry = ", ".join(f"{field}: {value}" for field, value in fields.items())
    household_config, report = check_households(
        write_block(config_text=f"categories:\n  - {{{entry}}}\n" + DEMOTION)
    )
    assert household_config is None
    assert problem_lines(report) == [
        (f"households.config_file (households.yaml): categories[1].{key}", f"not set; give {CATEGORY_NOUNS[key]}")
    ]


def test_category_type_unknown_is_problem(write_block):
    household_config, report = check_households(
        write_block(
            config_text="categories:\n  - {name: Kids, symbol: K, attribute: age, type: range}\n"
            + DEMOTION
        )
    )
    assert household_config is None
    assert problem_lines(report) == [
        (
            "households.config_file (households.yaml): categories[1].type",
            "must be one of categorical, numerical; got text 'range'",
        )
    ]


def test_every_bad_category_is_reported(write_block):
    household_config, report = check_households(
        write_block(
            config_text=(
                "categories:\n"
                "  - {symbol: K, attribute: age, type: numerical}\n"
                "  - {name: A, symbol: A, attribute: age, type: range}\n"
                + DEMOTION
            )
        )
    )
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == [
        "households.config_file (households.yaml): categories[1].name",
        "households.config_file (households.yaml): categories[2].type",
    ]


def test_demotion_priority_unchecked_when_categories_fail(write_block):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + "  - not a category\n" + DEMOTION + "  priority:\n    Kids: 1\n")
    )
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == [
        "households.config_file (households.yaml): categories[3]",
    ]
    assert warning_lines(report) == []


def test_demotion_priority_unknown_category_is_warning(write_block):
    household_config, report = check_households(
        write_block(
            config_text=CATEGORIES + DEMOTION + "  priority:\n    Kids: 1\n    Kidz: 2\n"
        )
    )
    assert not report.problems
    assert household_config is not None
    assert warning_lines(report) == [
        (
            "households.config_file (households.yaml): demotion.priority.Kidz",
            "not a category; ignored. Categories: ['Kids', 'Adults']",
        )
    ]


def test_blank_priority_is_clean(write_block):
    _, report = check_households(
        write_block(config_text=CATEGORIES + DEMOTION + "  priority:\n")
    )
    assert not report.problems and not report.warnings


def test_demotion_unset_is_problem(write_block):
    household_config, report = check_households(write_block(config_text=CATEGORIES))
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file (households.yaml): demotion", "not set; give a mapping of demotion rules")
    ]


def test_blank_demotion_is_problem(write_block):
    household_config, report = check_households(write_block(config_text=CATEGORIES + "demotion:\n"))
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file (households.yaml): demotion", "left blank; give a mapping of demotion rules")
    ]


DEMOTION_NOUNS = {
    "enabled": "true or false",
    "max_attempts": "a whole number of demotion attempts",
    "min_household_size": "a whole number of people",
}
DEMOTION_VALUES = {"enabled": "true", "max_attempts": "10", "min_household_size": "1"}


def demotion_without(key, replacement=None):
    """DEMOTION with `key` removed, or its value swapped for `replacement` ('' for blank)."""
    lines = ["demotion:\n"]
    for name, value in DEMOTION_VALUES.items():
        if name != key:
            lines.append(f"  {name}: {value}\n")
        elif replacement is not None:
            lines.append(f"  {name}: {replacement}\n".replace(": \n", ":\n"))
    return "".join(lines)


@pytest.mark.parametrize("key", list(DEMOTION_NOUNS))
def test_demotion_key_unset_is_problem(write_block, key):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + demotion_without(key))
    )
    assert household_config is None
    assert problem_lines(report) == [
        (f"households.config_file (households.yaml): demotion.{key}", f"not set; give {DEMOTION_NOUNS[key]}")
    ]


@pytest.mark.parametrize("key", list(DEMOTION_NOUNS))
def test_demotion_key_blank_is_problem(write_block, key):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + demotion_without(key, ""))
    )
    assert household_config is None
    assert problem_lines(report) == [
        (f"households.config_file (households.yaml): demotion.{key}", f"left blank; give {DEMOTION_NOUNS[key]}")
    ]


@pytest.mark.parametrize(
    "key, value, expected",
    [
        ("enabled", "yes please", "must be true or false"),
        ("max_attempts", "2.5", "must be a whole number"),
        ("min_household_size", "one", "must be a whole number"),
    ],
)
def test_demotion_key_wrong_type_is_problem(write_block, key, value, expected):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + demotion_without(key, value))
    )
    assert household_config is None
    [(problem_key, message)] = problem_lines(report)
    assert problem_key == f"households.config_file (households.yaml): demotion.{key}"
    assert message.startswith(expected)


@pytest.mark.parametrize(
    "demotion, key",
    [
        ("demotion: [Kids]\n", "demotion"),
        (DEMOTION + "  priority: [Kids]\n", "demotion.priority"),
    ],
)
def test_demotion_not_mapping_is_problem(write_block, demotion, key):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + demotion)
    )
    assert household_config is None
    assert problem_lines(report) == [
        (f"households.config_file (households.yaml): {key}", "must be a mapping; got a list")
    ]


def test_rules_file_unset_is_warning(write_block):
    household_config, report = check_households(write_block(rules_text=None))
    assert not report.problems
    assert household_config.rules_path is None
    assert warning_lines(report) == [
        ("households.rules_file", "not set; relationship rules disabled")
    ]


def test_rules_file_only_under_data_dir_is_not_found(write_block, working_dir):
    block = write_block()
    (working_dir / "rules.yaml").rename(working_dir / "data" / "rules.yaml")
    household_config, report = check_households(block)
    assert household_config is None
    assert problem_lines(report) == [("households.rules_file", f"not found: {working_dir / 'rules.yaml'}")]


def test_rules_file_not_found_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(rules_file="missing.yaml")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.rules_file", f"not found: {working_dir / 'missing.yaml'}")
    ]


def test_rules_file_empty_is_warning_and_disables_rules(write_block, working_dir):
    household_config, report = check_households(
        write_block(rules_text="# nothing\n")
    )
    assert not report.problems
    assert household_config.rules_path is None
    assert warning_lines(report) == [
        ("households.rules_file", f"{working_dir / 'rules.yaml'} is empty; relationship rules disabled")
    ]


def test_rules_file_not_mapping_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(rules_text="- enabled\n")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.rules_file", f"{working_dir / 'rules.yaml'} must hold a mapping; got a list")
    ]


def test_rules_file_invalid_yaml_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(rules_text="enabled: [unclosed\n")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.rules_file", f"{working_dir / 'rules.yaml'} is not valid YAML at line 2, column 1")
    ]


def test_config_and_rules_problems_reported_together(write_block):
    household_config, report = check_households(
        write_block(config_file="missing.yaml", rules_file="gone.yaml")
    )
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == ["households.config_file", "households.rules_file"]


@pytest.mark.parametrize("value", ["high", "true", "[1]"])
def test_demotion_priority_not_number_is_problem(write_block, value):
    household_config, report = check_households(
        write_block(config_text=CATEGORIES + DEMOTION + f"  priority:\n    Kids: {value}\n")
    )
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == [
        "households.config_file (households.yaml): demotion.priority.Kids"
    ]
    assert problem_lines(report)[0][1].startswith("must be a number; got ")


@pytest.mark.parametrize("category_type", ["numerical", "categorical"])
@pytest.mark.parametrize("sub_block", ["", " [0, 17]"], ids=["blank", "list"])
def test_category_type_block_not_mapping_is_problem(write_block, category_type, sub_block):
    config_text = (
        "categories:\n"
        f"  - name: Kids\n    symbol: K\n    attribute: age\n    type: {category_type}\n"
        f"    {category_type}:{sub_block}\n"
        + DEMOTION
    )
    household_config, report = check_households(
        write_block(config_text=config_text)
    )
    assert household_config is None
    assert [key for key, _ in problem_lines(report)] == [
        f"households.config_file (households.yaml): categories[1].{category_type}"
    ]


@pytest.mark.parametrize("key", ["config_file", "rules_file"])
def test_directory_as_file_is_problem(write_block, working_dir, key):
    (working_dir / "folder.yaml").mkdir()
    household_config, report = check_households(
        write_block(**{key: "folder.yaml"})
    )
    assert household_config is None
    assert problem_lines(report) == [
        (f"households.{key}", f"a folder, not a file: {working_dir / 'folder.yaml'}")
    ]


def test_non_utf8_file_is_problem(write_block, working_dir):
    block = write_block()
    (working_dir / "households.yaml").write_bytes(b"categories: \xff\xfe\n")
    household_config, report = check_households(block)
    assert household_config is None
    assert problem_lines(report) == [
        ("households.config_file", f"{working_dir / 'households.yaml'} could not be read: not UTF-8 text")
    ]


def test_strategy_file_is_no_longer_read(write_block):
    household_config, report = check_households(write_block(strategy_file="gone.yaml"))
    assert household_config is not None
    assert not report.problems and not report.warnings
    assert not hasattr(household_config, "strategy_path")


def test_data_file_not_found_is_problem(write_block, working_dir):
    household_config, report = check_households(
        write_block(data_file="gone.csv")
    )
    assert household_config is None
    assert problem_lines(report) == [
        ("households.data_file", f"not found: {working_dir / 'data' / 'gone.csv'}")
    ]


@pytest.mark.parametrize(
    "value, shown", [(["a.csv", 3.5], "a list"), ({"path": "a.csv"}, "a mapping")], ids=["non_str", "mapping"]
)
def test_data_file_bad_shape_is_problem(write_block, value, shown):
    household_config, report = check_households(write_block(data_file=value))
    assert household_config is None
    assert problem_lines(report) == [
        ("households.data_file", f"must be a path or a non-empty list of paths; got {shown}")
    ]


def test_data_file_shape_checked_with_a_failed_data_dir(write_block):
    block = write_block(data_dir=["d"], data_file=["a.csv", 3.5])
    _, report = check_households(block)
    assert [key for key, _ in problem_lines(report)] == ["households.data_dir", "households.data_file"]
