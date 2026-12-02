"""What earlier config stages parsed, for later stages' checks and the build."""

import os
from types import MappingProxyType
from typing import Any, Iterator, Mapping, Optional

from may.preflight.config_stage import ConfigStage
from may.preflight.roots import Roots


# A config built in code has no file; it stands in one of this name in the working dir.
STAND_IN_CONFIG_NAME = "config.yaml"


class StageNotParsed(KeyError):
    """A stage looked up in a context it was never added to: a programmer error."""

    def __init__(self, stage: type):
        super().__init__(stage)
        self.stage = stage

    def __str__(self) -> str:
        return f"{self.stage.__name__} has not been parsed; it is not in this config context"


def _check_stage_key(stage) -> None:
    if not (isinstance(stage, type) and issubclass(stage, ConfigStage) and stage is not ConfigStage):
        raise TypeError(f"config context keys are config stage classes; got {stage!r}")


class ConfigContext:
    """Immutable, build-ordered map from config stage class to its parsed result.

    Present + `None` = the stage failed; not present = never parsed (`StageNotParsed`).
    Lookup is by exact class. `world_config` is the raw world config, read-only. `roots` are
    its parsed roots; a context built in code without them stands in a world config in the
    working dir."""

    __slots__ = ("_results", "_world_config", "_roots")

    def __init__(
        self,
        world_config: Optional[Mapping] = None,
        results: Optional[Mapping] = None,
        roots: Optional[Roots] = None,
    ):
        checked_results = {}
        for stage, result in (results or {}).items():
            _check_stage_key(stage)
            checked_results[stage] = result
        object.__setattr__(self, "_results", checked_results)
        object.__setattr__(self, "_world_config", MappingProxyType(dict(world_config or {})))
        object.__setattr__(self, "_roots", roots)

    def __setattr__(self, name, value):
        raise AttributeError("ConfigContext is immutable; use with_result")

    def __delattr__(self, name):
        raise AttributeError("ConfigContext is immutable")

    @property
    def world_config(self) -> Mapping:
        return self._world_config

    @property
    def roots(self) -> Roots:
        """The world config's roots; for a context built in code without them, those of a
        stand-in world config in the working dir at the time of asking."""
        if self._roots is None:
            return Roots.for_world_config(os.path.join(os.getcwd(), STAND_IN_CONFIG_NAME))
        return self._roots

    def __getitem__(self, stage: type) -> Any:
        _check_stage_key(stage)
        if stage not in self._results:
            raise StageNotParsed(stage)
        return self._results[stage]

    def __contains__(self, stage) -> bool:
        return stage in self._results

    def stages(self) -> Iterator[type]:
        """Stage classes in build order."""
        return iter(tuple(self._results))

    def with_result(self, stage: type, result: Any) -> "ConfigContext":
        """New context with `stage` appended; this one is unchanged."""
        _check_stage_key(stage)
        if stage in self._results:
            raise ValueError(f"{stage.__name__} is already in this config context")
        return ConfigContext(
            world_config=self._world_config, results={**self._results, stage: result}, roots=self._roots
        )
