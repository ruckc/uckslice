-- Laser jobs: G-code uckslice generates from a vector or raster design (no slicer). tool says which toolhead the
-- G-code is for (sent to uckprint as requirements.tool); laser is JSON: {preset, mode, params, anchor, rot_z, scale,
-- width_mm, laser_w, summary}.
ALTER TABLE jobs ADD COLUMN tool TEXT NOT NULL DEFAULT 'fdm';
ALTER TABLE jobs ADD COLUMN laser TEXT;
