-- Catalog models that are calibration benchmarks (docs/calibration.md): the slicer shows the benchmark's sweep for them.
ALTER TABLE models ADD COLUMN benchmark TEXT;  -- benchmark key, e.g. temp_tower; NULL for ordinary models
