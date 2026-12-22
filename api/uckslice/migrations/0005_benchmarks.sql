-- Calibration benchmarks (docs/calibration.md): a slice job can be a benchmark run; a print of it records the pick.
ALTER TABLE jobs ADD COLUMN benchmark TEXT;          -- JSON: {key, params, unit, sections[{label, value, where}], post}
ALTER TABLE prints ADD COLUMN pick DOUBLE PRECISION; -- the best section's value, as the user judged it (e.g. 215 °C)
CREATE INDEX jobs_benchmark ON jobs ((benchmark IS NOT NULL)) WHERE benchmark IS NOT NULL;
