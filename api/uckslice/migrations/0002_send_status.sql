-- Asynchronous send-to-OctoPrint (#29): upload progress lives on the job row.
--   send_status: NULL (never sent) | queued | sending | sent | failed
ALTER TABLE jobs ADD COLUMN send_status TEXT;
ALTER TABLE jobs ADD COLUMN send_error TEXT;
ALTER TABLE jobs ADD COLUMN sent_at TIMESTAMPTZ;
ALTER TABLE jobs ADD COLUMN send_printer TEXT;
UPDATE jobs SET send_status = 'sent', send_printer = printer WHERE sent;
