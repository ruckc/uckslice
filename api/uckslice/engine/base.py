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


@dataclass
class SliceResult:
    gcode_path: Path
    log: str = ""


class EngineAdapter(ABC):
    name: str

    @abstractmethod
    def slice(self, req: SliceRequest) -> SliceResult: ...
