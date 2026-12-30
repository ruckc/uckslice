-- Overprint jobs: one slice of a multi-part 3MF, printed colour after colour onto the part on the bed (one swap per
-- colour). overprint is JSON: {colours: [{part, filament}] in print order, toolhead: {name, duct}, allow_partial,
-- dropped: [...], skipped_parts, check: [per-phase mesh check], offset_mm, phases: [per-phase G-code check] or null}
-- (see api/uckslice/overprint_api.py). The job's filament is the first colour's.
ALTER TABLE jobs ADD COLUMN overprint TEXT;
