"""Config reader: how every config stage reads its config.

A reader is one place in the config (its key path) plus the stage parse's shared report.
Blank, absent and wrong-type values mean the same thing at every key in every stage:

- blank (`key:`, `null`, `~`) is always a problem;
- absent takes the default silently, or is a problem when no `default=` is given;
- wrong type is a problem; the only coercion is a whole number read as text, which is
  written back as text, so the build gets what preflight accepted.

A path is found once: `${...}` roots replaced, then a relative path joined to the folder of
the file the reader reads (the world config's for its blocks). A reader built in code stands
in a world config in the working dir.

A key with a problem reads as `FAILED`. A failed section or config file gives an inert
reader whose reads return `FAILED` and record nothing, so one mistake gives one finding.
"""

import copy
import difflib
import os

import yaml

from may.preflight.report import PreflightReport
from may.preflight.roots import FAILED_ROOT, RootError, Roots, folder_of
from may.utils import path_resolver as pr
from may.utils.yaml_loader import invalid_yaml_message, load_yaml, unreadable_file_message

_SHOWN_LENGTH = 40
_QUOTE_HINT = "put it in quotes to use it as text"
_DEFAULT_NOUN = "a value"


class _Failed:
    """A read that had a problem: neither absent nor its default."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "FAILED"

    def __bool__(self):
        raise TypeError("a failed config read has no truth value; test `is FAILED`")


FAILED = _Failed()


def all_or_failed(values):
    """`values` (a list, or a mapping's values) unchanged, or FAILED if any is FAILED."""
    found = values.values() if isinstance(values, dict) else values
    return FAILED if any(value is FAILED for value in found) else values


class _Marker:
    def __init__(self, name: str):
        self._name = name

    def __repr__(self) -> str:
        return self._name


_REQUIRED = _Marker("_REQUIRED")
_INERT = _Marker("_INERT")
_WHOLE_VALUE = _Marker("_WHOLE_VALUE")


def _is_whole_number(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _repeated_files(paths):
    """Paths naming a file an earlier entry already named, as first written; the build would
    stack that file twice."""
    first_written = {}
    repeated = []
    for path in paths:
        real_path = os.path.realpath(path)
        if real_path not in first_written:
            first_written[real_path] = path
        elif first_written[real_path] not in repeated:
            repeated.append(first_written[real_path])
    return repeated


def _whole_numbers_as_text(spec):
    """A value read as text, alone or in a list, with its whole numbers as text."""
    if _is_whole_number(spec):
        return str(spec)
    if isinstance(spec, list):
        return [str(item) if _is_whole_number(item) else item for item in spec]
    return spec


def _shown(value) -> str:
    """A value as a message shows it: its YAML term, with the value for scalars."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return "a mapping"
    if isinstance(value, (list, tuple)):
        return "a list"
    text = repr(value)
    if len(text) > _SHOWN_LENGTH:
        text = text[:_SHOWN_LENGTH] + "…"
    if isinstance(value, str):
        return f"text {text}"
    if isinstance(value, int):
        return f"a whole number {text}"
    if isinstance(value, float):
        return f"a number {text}"
    return text


def wrong_type_message(expected: str, value, hint: str = None) -> str:
    """The standard wrong-type message, for checks that read a raw value."""
    message = f"must be {expected}; got {_shown(value)}"
    return f"{message}; {hint}" if hint else message


class ConfigReader:
    """One place in the config. Reads record findings at their key path in the shared report."""

    def __init__(self, value, key_path: str, report: PreflightReport, roots: Roots = None, folder: str = None):
        self._value = value
        self.key_path = key_path
        self._report = report
        if roots is None:
            roots = Roots.for_world_config(os.path.join(os.getcwd(), "config.yaml"))
        self._roots = roots
        # Relative paths written here are relative to this folder.
        self._folder = roots.world_config_folder if folder is None else folder
        # A config file's own keys follow its path after `: `, not `.`.
        self._file_root = False
        self._found_path = None

    @property
    def found_path(self):
        """Where a `config_file` reader's file was found; None for any other reader."""
        return self._found_path

    @property
    def folder(self) -> str:
        """The folder relative paths written here are relative to."""
        return self._folder

    @property
    def problem_count(self) -> int:
        """Problems in the shared report so far, wherever recorded."""
        return len(self._report.problems)

    @property
    def failed(self) -> bool:
        """True only for an inert reader (a failed or missing section or config file)."""
        return self._value is _INERT

    # --- key paths and findings --------------------------------------------------------

    def _child_path(self, key) -> str:
        key = str(key)
        if key.startswith("["):
            return f"{self.key_path}{key}"
        if not self.key_path:
            return key
        separator = ": " if self._file_root else "."
        return f"{self.key_path}{separator}{key}"

    def _item_path(self, parent_path: str, position: int) -> str:
        return f"{parent_path}[{position}]"

    def _reader_at(self, value, key_path: str) -> "ConfigReader":
        return ConfigReader(value, key_path, self._report, self._roots, self._folder)

    def _record(self, key_path: str, message: str) -> None:
        self._report.problem(key_path, message)

    def problem(self, message: str, at=None) -> None:
        """Record a domain problem here, or `at=` a child key or list position `[n]`."""
        self._record(self.key_path if at is None else self._child_path(at), message)

    def warning(self, message: str, at=None) -> None:
        self._report.warning(self.key_path if at is None else self._child_path(at), message)

    def include(self, report: PreflightReport) -> None:
        """Record every finding of `report` (another stage's preflight) under its own key."""
        for finding in report.problems:
            self._report.problem(finding.key, finding.message)
        for finding in report.warnings:
            self._report.warning(finding.key, finding.message)

    # --- the read shared by every primitive --------------------------------------------

    def _read(self, key, default, give, convert, convert_default=False, text_form=False):
        """Inert → FAILED; absent → default or problem; blank → problem; else `convert`.

        `text_form`: a written value read as text has its whole numbers written back as text."""
        if self.failed:
            return FAILED
        key_path = self._child_path(key)
        noun = give or _DEFAULT_NOUN
        if key not in self._value:
            if default is _REQUIRED:
                self._record(key_path, f"not set; give {noun}")
                return FAILED
            if default is None or not convert_default:
                return default
            return convert(default, key_path)
        raw = self._value[key]
        if raw is None:
            if default is _REQUIRED:
                self._record(key_path, f"left blank; give {noun}")
            else:
                self._record(
                    key_path, f"left blank; give {_DEFAULT_NOUN}, or remove the key to use the default"
                )
            return FAILED
        result = convert(raw, key_path)
        if text_form and result is not FAILED:
            self._value[key] = _whole_numbers_as_text(raw)
        return result

    def _wrong(self, key_path: str, expected: str, value, hint: str = None):
        self._record(key_path, wrong_type_message(expected, value, hint))
        return FAILED

    def _to_text(self, raw, key_path):
        if isinstance(raw, str):
            return raw
        if _is_whole_number(raw):
            return str(raw)
        # A null key reaches here; a null value is caught earlier as blank.
        hint = _QUOTE_HINT if raw is None or isinstance(raw, (bool, float)) else None
        return self._wrong(key_path, "text", raw, hint)

    def _to_name(self, raw, key_path, noun):
        text = self._to_text(raw, key_path)
        if text is FAILED:
            return FAILED
        if not text:
            self._record(key_path, f"must not be empty; give {noun}")
            return FAILED
        return text

    # --- navigation --------------------------------------------------------------------

    def section(self, key, default=_REQUIRED, give=None) -> "ConfigReader":
        """Reader over the mapping at `key`; inert when it is failed or required and absent;
        None when absent with `default=None`."""

        def convert(raw, key_path):
            if not isinstance(raw, dict):
                return self._wrong(key_path, "a mapping", raw)
            return self._reader_at(raw, key_path)

        result = self._read(key, default, give, convert, convert_default=True)
        if result is FAILED:
            return self._reader_at(_INERT, self._child_path(key))
        return result

    def items(self, key, default=_REQUIRED, give=None):
        """Readers for each mapping in the list at `key`; FAILED if any item is not a mapping.

        Every item is read, so each bad item is its own problem."""

        def convert(raw, key_path):
            if not isinstance(raw, list):
                return self._wrong(key_path, "a list", raw)
            readers = []
            for position, item in enumerate(raw, start=1):
                item_path = self._item_path(key_path, position)
                if isinstance(item, dict):
                    readers.append(self._reader_at(item, item_path))
                else:
                    readers.append(self._wrong(item_path, "a mapping", item))
            return all_or_failed(readers)

        return self._read(key, default, give, convert, convert_default=True)

    def entries(self, key, default=_REQUIRED, give=None):
        """Name → reader for a mapping of mappings; whole-number names read as text.

        A name not text, or the same as an earlier one once read as text, is a problem, left out."""

        def read_entry(entry, entry_path):
            if isinstance(entry, dict):
                return self._reader_at(entry, entry_path)
            return self._wrong(entry_path, "a mapping", entry)

        return self._by_name(key, default, give, read_entry)

    def numbers_by_name(self, key, default=_REQUIRED, give=None):
        """Name → number for a mapping of numbers; names as `entries`, numbers as `number`."""

        def read_number(entry, entry_path):
            if isinstance(entry, float) or _is_whole_number(entry):
                return entry
            return self._wrong(entry_path, "a number", entry)

        return self._by_name(key, default, give, read_number)

    def _by_name(self, key, default, give, read_entry):
        """Name → `read_entry(entry, entry_path)` for the mapping at `key`; FAILED if any entry
        or name is bad, each its own problem.

        Whole-number names read as text and are written back as text."""

        def convert(raw, key_path):
            if not isinstance(raw, dict):
                return self._wrong(key_path, "a mapping", raw)
            read_entries = {}
            any_failed = False
            renamed = set()
            entry_parent = self._reader_at(raw, key_path)
            for name, entry in raw.items():
                entry_path = entry_parent._child_path(name)
                if not isinstance(name, str) and not _is_whole_number(name):
                    hint = _QUOTE_HINT if isinstance(name, (bool, float)) else None
                    self._record(entry_path, "entry name " + wrong_type_message("text", name, hint))
                    any_failed = True
                    continue
                if str(name) in read_entries:
                    self._record(entry_path, "named twice; give each entry a different name")
                    any_failed = True
                    continue
                read_entries[str(name)] = read_entry(entry, entry_path)
                if _is_whole_number(name) and str(name) not in raw:
                    renamed.add(name)
            if renamed:
                entries_as_written = list(raw.items())
                raw.clear()
                raw.update((str(name) if name in renamed else name, entry) for name, entry in entries_as_written)
            return FAILED if any_failed else all_or_failed(read_entries)

        return self._read(key, default, give, convert, convert_default=True)

    def keys(self):
        """Names written at this place, as written."""
        if self.failed:
            return FAILED
        return list(self._value)

    def only_keys(self, allowed, messages=None):
        """True when every written key is in `allowed`; else `FAILED`, with one problem per other key.

        A key in `messages` gets that message; any other gets the closest allowed key as a hint."""
        if self.failed:
            return FAILED
        unknown = [key for key in self._value if key not in allowed]
        for key in unknown:
            message = (messages or {}).get(key)
            if message is None:
                closest = difflib.get_close_matches(str(key), [str(name) for name in allowed], n=1)
                hint = f"did you mean {closest[0]}?" if closest else f"give one of {', '.join(sorted(allowed))}"
                message = f"not a known key; {hint}"
            self._record(self._child_path(key), message)
        return FAILED if unknown else True

    def keys_as_text(self):
        """Name as written → name read as text; whole numbers read as text.

        Any other name is a problem at it, and maps to FAILED."""
        if self.failed:
            return FAILED
        return {name: self._to_text(name, self._child_path(name)) for name in self._value}

    def config_file(self, key, default=_REQUIRED, give=None, allow_empty=False) -> "ConfigReader":
        """Reader over the YAML file `key` names, found once (as `path`) and loaded once.

        Every failure is one problem at `key` and gives an inert reader. Absent with
        `default=None` gives None; a default is found as if written.
        `allow_empty`: an empty file reads as no keys."""
        key_path = self._child_path(key)
        written_path = self.name(key, default=default, give=give)
        if written_path is None:
            return None
        return self._file_reader(key_path, written_path, allow_empty)

    def root_config_file(self, key_path: str, written_path, give=None, folder=None) -> "ConfigReader":
        """Reader over the YAML file `written_path` names, as if read by `config_file` at
        absolute `key_path`: the path written as a step's whole config. Same report; relative
        to `folder=` when given, else this reader's folder.
        A `Path` from code is taken as its text; a config value must be text."""
        if written_path is None:
            self._record(key_path, f"left blank; give {give or _DEFAULT_NOUN}")
            return self._reader_at(_INERT, key_path)
        if isinstance(written_path, os.PathLike):
            written_path = os.fspath(written_path)
        written_path = self._to_name(written_path, key_path, give or _DEFAULT_NOUN)
        reader = self if folder is None else ConfigReader(self._value, self.key_path, self._report, self._roots, folder)
        return reader._file_reader(key_path, written_path)

    def _file_reader(self, key_path, written_path, allow_empty=False) -> "ConfigReader":
        if written_path is FAILED:
            return self._reader_at(_INERT, key_path)
        rooted_path = self._rooted(written_path, key_path)
        if rooted_path is FAILED:
            return self._reader_at(_INERT, key_path)
        found_path = self._found(rooted_path, key_path)
        if found_path is FAILED:
            return self._reader_at(_INERT, key_path)
        config = self._load_config_file(found_path, key_path, allow_empty)
        if config is FAILED:
            return self._reader_at(_INERT, key_path)
        # Findings in the file name it as written, roots replaced; the build gets `found_path`.
        file_reader = ConfigReader(
            config, f"{key_path} ({rooted_path})", self._report, self._roots, folder_of(found_path)
        )
        file_reader._file_root = True
        file_reader._found_path = found_path
        return file_reader

    def _found(self, rooted_path, key_path):
        """Absolute path of `rooted_path` (roots replaced), which must be an existing file."""
        found_path = os.path.abspath(os.path.join(self._folder, rooted_path))
        if os.path.isdir(found_path):
            self._record(key_path, f"a folder, not a file: {found_path}")
            return FAILED
        if not os.path.exists(found_path):
            self._record(key_path, f"not found: {found_path}")
            return FAILED
        return found_path

    def _rooted(self, text, key_path):
        """`text` with its `${...}` roots replaced; FAILED, recording a problem at `key_path`,
        for an unknown or unset root, and recording nothing for a failed one."""
        try:
            replaced = self._roots.replace(text)
        except RootError as error:
            self._record(key_path, str(error))
            return FAILED
        return FAILED if replaced is FAILED_ROOT else replaced

    def _resolved(self, text, key_path):
        """`text` rooted, then, when relative, joined to this reader's folder: an absolute path."""
        rooted = self._rooted(text, key_path)
        if rooted is FAILED:
            return FAILED
        return os.path.abspath(os.path.join(self._folder, rooted))

    def _load_config_file(self, found_path, key_path, allow_empty=False):
        try:
            config = load_yaml(found_path)
        except yaml.YAMLError as error:
            self._record(key_path, invalid_yaml_message(found_path, error))
            return FAILED
        except (OSError, UnicodeDecodeError) as error:
            self._record(key_path, unreadable_file_message(found_path, error))
            return FAILED
        if config is None and allow_empty:
            return {}
        if config is None:
            self._record(key_path, f"{found_path} is empty")
            return FAILED
        if not isinstance(config, dict):
            self._record(key_path, f"{found_path} must hold a mapping; got {_shown(config)}")
            return FAILED
        return config

    def root_reader(self, key_path: str, value, give=None) -> "ConfigReader":
        """Reader at absolute `key_path` over `value`, same report, roots and folder.

        Blank or non-mapping `value` is one problem at `key_path`; the reader is then inert."""
        if value is None:
            self._record(key_path, f"left blank; give {give or _DEFAULT_NOUN}")
            return self._reader_at(_INERT, key_path)
        if not isinstance(value, dict):
            self._record(key_path, wrong_type_message("a mapping", value))
            return self._reader_at(_INERT, key_path)
        # Reads write text back; the written config stays as written.
        return self._reader_at(copy.deepcopy(value), key_path)

    # --- leaves ------------------------------------------------------------------------

    def text(self, key, default=_REQUIRED, give=None):
        """Text; a whole number is read as text."""
        return self._read(key, default, give, self._to_text, text_form=True)

    def name(self, key, default=_REQUIRED, give=None):
        """Non-empty text; a whole number is read as text."""
        return self._read(
            key, default, give, lambda raw, key_path: self._to_name(raw, key_path, give or _DEFAULT_NOUN),
            text_form=True,
        )

    def names(self, key, default=_REQUIRED, give=None):
        """List of names; FAILED if any item is bad, each a problem at `key[n]`. Duplicates are the stage's."""
        return self._text_list(
            key, default, give, "a name", lambda item, item_path: self._to_name(item, item_path, "a name")
        )

    def texts(self, key, default=_REQUIRED, give=None):
        """List of text, empty text allowed; FAILED if any item is bad, each a problem at `key[n]`."""
        return self._text_list(key, default, give, _DEFAULT_NOUN, self._to_text)

    def _text_list(self, key, default, give, item_noun, read_item):
        def convert(raw, key_path):
            if not isinstance(raw, list):
                return self._wrong(key_path, "a list", raw)
            read_items = []
            for position, item in enumerate(raw, start=1):
                item_path = self._item_path(key_path, position)
                if item is None:
                    self._record(item_path, f"left blank; give {item_noun}")
                    read_items.append(FAILED)
                else:
                    read_items.append(read_item(item, item_path))
            return all_or_failed(read_items)

        return self._read(key, default, give, convert, text_form=True)

    def true_or_false(self, key, default=_REQUIRED, give=None):
        def convert(raw, key_path):
            return raw if isinstance(raw, bool) else self._wrong(key_path, "true or false", raw)

        return self._read(key, default, give, convert)

    def whole_number(self, key, default=_REQUIRED, give=None):
        def convert(raw, key_path):
            return raw if _is_whole_number(raw) else self._wrong(key_path, "a whole number", raw)

        return self._read(key, default, give, convert)

    def whole_numbers(self, key, default=_REQUIRED, give=None):
        """List of whole numbers; FAILED if any item is bad, each a problem at `key[n]`."""

        def convert(raw, key_path):
            if not isinstance(raw, list):
                return self._wrong(key_path, "a list", raw)
            read_numbers = []
            for position, item in enumerate(raw, start=1):
                item_path = self._item_path(key_path, position)
                if item is None:
                    self._record(item_path, "left blank; give a whole number")
                    read_numbers.append(FAILED)
                elif _is_whole_number(item):
                    read_numbers.append(item)
                else:
                    read_numbers.append(self._wrong(item_path, "a whole number", item))
            return all_or_failed(read_numbers)

        return self._read(key, default, give, convert)

    def number(self, key, default=_REQUIRED, give=None):
        """A number; whole numbers count, true/false does not."""

        def convert(raw, key_path):
            if isinstance(raw, float) or _is_whole_number(raw):
                return raw
            return self._wrong(key_path, "a number", raw)

        return self._read(key, default, give, convert)

    def one_of(self, key, allowed, default=_REQUIRED, give=None):
        """One of a closed vocabulary; a miss lists every allowed value, sorted."""

        def convert(raw, key_path):
            value = str(raw) if _is_whole_number(raw) else raw
            if isinstance(value, str) and value in allowed:
                return value
            choices = ", ".join(sorted(allowed))
            self._record(key_path, f"must be one of {choices}; got {_shown(raw)}")
            return FAILED

        return self._read(key, default, give, convert, text_form=True)

    def path(self, key, default=_REQUIRED, give=None):
        """An absolute path: `${...}` roots replaced, then a relative path joined to the folder
        of the file it is written in. Empty text is a problem."""

        def convert(raw, key_path):
            text = self._to_name(raw, key_path, give or "a path")
            return FAILED if text is FAILED else self._resolved(text, key_path)

        return self._read(key, default, give, convert, convert_default=True, text_form=True)

    def unchecked_path(self, key, default: str) -> str:
        """`path` at `key`, recording nothing: `default`, read the same way, when the value
        is not text or uses an unknown, unset or failed root."""
        for text in (self.value(key), default):
            if not isinstance(text, str) or not text:
                continue
            try:
                rooted = self._roots.replace(text)
            except RootError:
                continue
            if rooted is not FAILED_ROOT:
                return os.path.abspath(os.path.join(self._folder, rooted))
        return self._folder

    def data_dir(self, give=None, folder=None):
        """The folder data files are relative to: `data_dir` read as `path`; absent, `folder=`
        when given, else this reader's folder. Empty text is a problem."""
        if self.failed:
            return FAILED
        if "data_dir" in self._value and self._value["data_dir"] == "":
            self.problem(
                f"must not be empty; give {give or 'a path'}, or remove the key to use the default",
                at="data_dir",
            )
            return FAILED
        data_dir = self.path("data_dir", default=None, give=give)
        if data_dir is None:
            return self._folder if folder is None else folder
        return data_dir

    def data_file(self, key, data_dir, default=_REQUIRED, give=None):
        """Paths of the data file(s) `key` names: one path or a list, relative ones under
        `data_dir`, each must be a file; whole numbers read as text. A failed `data_dir` checks
        the shape only. A default is found and checked as if written."""
        if data_dir is FAILED:
            return self._data_files(key, None, default, give)

        def find_all(spec, key_path):
            rooted = [self._rooted(path, key_path) for path in pr.as_path_list(spec, key_path)]
            if any(path is FAILED for path in rooted):
                return FAILED
            paths = [os.path.abspath(os.path.join(data_dir, path)) for path in rooted]
            pr.check_data_files(paths)
            return paths

        return self._data_files(key, find_all, default, give)

    def _data_files(self, key, find_all, default, give):
        """The shared data-file read: shape checked, then `find_all(spec, key_path)` finds and
        checks every path; `find_all` None checks the shape only."""

        def convert(raw, key_path):
            raw = _whole_numbers_as_text(raw)
            try:
                pr.as_path_list(raw, key_path)
            except pr.DataFileSpecError:
                self._record(
                    key_path, f"must be a path or a non-empty list of paths; got {_shown(raw)}"
                )
                return FAILED
            if find_all is None:
                return FAILED
            try:
                paths = find_all(raw, key_path)
            except pr.DataFileNotFoundError as error:
                self._record(key_path, str(error))
                return FAILED
            if paths is FAILED:
                return FAILED
            repeated = _repeated_files(paths)
            if repeated:
                self._record(key_path, f"lists {', '.join(repeated)} more than once")
                return FAILED
            return paths

        return self._read(key, default, give, convert, convert_default=True, text_form=True)

    def value(self, key=_WHOLE_VALUE, default=None):
        """Raw value at `key` (or this whole place), recording nothing; `FAILED` when inert."""
        if self.failed:
            return FAILED
        if key is _WHOLE_VALUE:
            return self._value
        return self._value.get(key, default)
