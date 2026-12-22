-- Folders the app owns (the Calibration folder): no rename, move, delete, subfolders or models moved in or out.
ALTER TABLE folders ADD COLUMN locked BOOLEAN NOT NULL DEFAULT FALSE;
