-- A job whose model was placed on the bed (the slicer page's plate, or a calibration run): the slicer keeps its
-- position and orientation instead of arranging it. Files sliced as uploaded are still centered by the slicer.
ALTER TABLE jobs ADD COLUMN placed BOOLEAN NOT NULL DEFAULT FALSE;
