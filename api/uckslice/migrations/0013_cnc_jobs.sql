-- CNC jobs: finished CNC G-code from the catalog (kind cnc, .cnc/.nc), checked and kept as a done job with
-- tool = 'cnc'. cnc is JSON: {bit: {type, diameter_mm, flutes, angle_deg}, spindle_rpm, stock_mm: {x, y, z}, origin,
-- material, sequence: {group, index, count, label}, analysis: {...}} (see api/uckslice/cnc_api.py).
ALTER TABLE jobs ADD COLUMN cnc TEXT;
