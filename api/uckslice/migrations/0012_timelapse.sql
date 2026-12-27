-- jobs.send_timelapse: the last send asked for a layer timelapse (TIMELAPSE_FRAME added at each layer change).
-- prints.timelapse: NULL (none) | rendering | ready | failed: <why>; the video is <data_dir>/timelapses/<uckprint job>.mp4
ALTER TABLE jobs ADD COLUMN send_timelapse BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE prints ADD COLUMN timelapse TEXT;
