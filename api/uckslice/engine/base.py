from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from ..profiles import ResolvedProfile


class SliceError(Exception):
    pass


@dataclass
class SliceRequest:
    model_path: Path
    output_dir: Path
    profile: ResolvedProfile
    overrides: dict = field(default_factory=dict)  # per-job process overrides
    keep_position: bool = False  # the model is placed on the bed already: don't arrange or orient it
    # more filaments, one per extruder slot after the profile's own (slot 1): multi-colour slices (overprinting).
    # Each is a resolved filament profile. Empty = the single-filament slice, unchanged.
    extra_filaments: list[dict] = field(default_factory=list)


@dataclass
class SliceResult:
    gcode_path: Path
    log: str = ""


class EngineAdapter(ABC):
    name: str

    @abstractmethod
    def slice(self, req: SliceRequest) -> SliceResult: ...
