-- jobs.send_start: this send was a "print" (the person confirmed the printer is ready), so the uckprint job is
-- submitted not held and uckprint starts it as soon as the printer is idle, ready and matches. A plain send stays held.
ALTER TABLE jobs ADD COLUMN send_start BOOLEAN NOT NULL DEFAULT FALSE;
