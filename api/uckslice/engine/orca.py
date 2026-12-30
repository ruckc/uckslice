"""OrcaSlicer CLI adapter. See https://www.orcaslicer.com/wiki/cli/cli_mode

Invocation: [xvfb-run -a] ORCA_BIN --load-settings "machine.json;process.json"
            --load-filaments filament.json --slice 0 [--arrange 0 --orient 0] --outputdir DIR model
A multi-filament slice (overprinting) loads one filament per extruder slot: --load-filaments "f1.json;f2.json;...".

Without --arrange 0 the CLI arranges every model (centers it on the bed, possibly turned): right for a file sliced as
uploaded, wrong for one the plate (or a calibration run) has placed, so placed models keep their position.
"""
import json
import subprocess
import tempfile
from pathlib import Path

from .. import meshconv
from ..profiles import deep_merge
from .base import EngineAdapter, SliceError, SliceRequest, SliceResult


class OrcaAdapter(EngineAdapter):
    name = "orca"

    def __init__(self, bin_path: str, xvfb: bool = False, timeout: int = 1800):
        self.bin = bin_path
        self.xvfb = xvfb
        self.timeout = timeout

    def build_command(self, machine: Path, process: Path, filament: Path | list[Path], model: Path, outdir: Path,
                      keep_position: bool = False) -> list[str]:
        fil = ";".join(str(f) for f in filament) if isinstance(filament, list) else str(filament)
        cmd = [self.bin, "--load-settings", f"{machine};{process}", "--load-filaments", fil,
               "--slice", "0", *(["--arrange", "0", "--orient", "0"] if keep_position else []),
               "--outputdir", str(outdir), str(model)]
        if self.xvfb:
            cmd = ["xvfb-run", "-a"] + cmd
        return cmd

    def slice(self, req: SliceRequest) -> SliceResult:
        req.output_dir.mkdir(parents=True, exist_ok=True)
        p = req.profile
        # Overrides go into a temp COPY of the process profile; originals are never touched.
        process = deep_merge(p.process, {k: v for k, v in req.overrides.items()})
        with tempfile.TemporaryDirectory(prefix="uckslice-prof-") as td:
            td = Path(td)
            files = {}
            for n, d in (("machine", p.machine), ("process", process), ("filament", p.filament)):
                files[n] = td / f"{n}.json"
                files[n].write_text(json.dumps(d))
            filaments: Path | list[Path] = files["filament"]
            if req.extra_filaments:
                filaments = [files["filament"]]
                for k, d in enumerate(req.extra_filaments, 2):
                    filaments.append(td / f"filament{k}.json")
                    filaments[-1].write_text(json.dumps(d))
            model = req.model_path
            if model.suffix.lower() in meshconv.CAD_EXTS:  # this Orca CLI can't read STEP: slice its mesh
                model = td / (model.stem + ".stl")
                try:
                    meshconv.to_stl(req.model_path, model)
                except meshconv.MeshError as e:
                    raise SliceError(str(e))
            cmd = self.build_command(files["machine"], files["process"], filaments,
                                     model, req.output_dir, req.keep_position)
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise SliceError(f"failed to run slicer: {e}")
        log = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            raise SliceError(f"slicer exited {proc.returncode}: {log[-2000:]}")
        gcodes = sorted(req.output_dir.glob("*.gcode"))
        if not gcodes:
            raise SliceError(f"slicer produced no .gcode: {log[-2000:]}")
        return SliceResult(gcodes[0], log)
