"""Roots: named base folders, set in the world config and written into paths as `${name}`.

A relative root is relative to the world config's folder. `config_root` defaults to that
folder, `output_root` to its `output` folder; `data_root` has no default."""

import os
import re
from dataclasses import dataclass
from typing import Optional, Union

ROOT_NAMES = ("config_root", "data_root", "output_root")
_ROOT_REFERENCE = re.compile(r"\$\{([^}]*)\}")


class RootError(ValueError):
    """A `${name}` that cannot be replaced. Message omits the config key; caller adds it."""


class _FailedRoot:
    """A root whose own value had a problem: uses of it record nothing more."""

    def __repr__(self) -> str:
        return "FAILED_ROOT"


FAILED_ROOT = _FailedRoot()


def folder_of(path: Union[str, os.PathLike]) -> str:
    """Absolute folder of `path` as found; symlinks are not resolved."""
    return os.path.dirname(os.path.abspath(os.fspath(path)))


@dataclass(frozen=True)
class Roots:
    """The world config's folder and its roots, each absolute; `data_root` None when unset."""

    world_config_folder: str
    config_root: object
    data_root: object
    output_root: object

    @classmethod
    def for_world_config(
        cls,
        config_path: Union[str, os.PathLike],
        config_root: Optional[str] = None,
        data_root: Optional[str] = None,
        output_root: Optional[str] = None,
    ) -> "Roots":
        """Roots of the world config at `config_path`; relative roots are made absolute
        against its folder. A `FAILED_ROOT` stays failed."""
        folder = folder_of(config_path)

        def in_folder(root):
            if root is None or root is FAILED_ROOT:
                return root
            return os.path.abspath(os.path.join(folder, root))

        return cls(
            world_config_folder=folder,
            config_root=folder if config_root is None else in_folder(config_root),
            data_root=in_folder(data_root),
            output_root=os.path.join(folder, "output") if output_root is None else in_folder(output_root),
        )

    def replace(self, text: str):
        """`text` with every `${name}` replaced; `FAILED_ROOT` when it uses a failed root.

        `RootError` for an unknown name or a root that is used but not set."""
        used_failed_root = False

        def replacement(match):
            nonlocal used_failed_root
            name = match.group(1)
            if name not in ROOT_NAMES:
                known = ", ".join(f"${{{root}}}" for root in ROOT_NAMES)
                raise RootError(f"uses ${{{name}}}, not a known root; give one of {known}")
            value = getattr(self, name)
            if value is None:
                raise RootError(f"uses ${{{name}}}, but {name} is not set; set it in the world config")
            if value is FAILED_ROOT:
                used_failed_root = True
                return ""
            return value

        replaced = _ROOT_REFERENCE.sub(replacement, text)
        return FAILED_ROOT if used_failed_root else replaced

    def as_resolver_roots(self) -> dict:
        """Keyword arguments for `path_resolver.init` (transitional: the later mission
        deletes that singleton). A failed root replaces as empty text, as unset did before."""
        return {
            name: ("" if value is FAILED_ROOT else value)
            for name, value in (
                ("config_root", self.config_root),
                ("data_root", self.data_root),
                ("output_root", self.output_root),
            )
        }
