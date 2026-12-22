-- uckprint replaces OctoPrint (#35): printers, queue, readiness and the print-state stream now live in uckprint.
--   jobs.uckprint_job_id: the uckprint job a send created (held there until start_print releases it)
--   jobs.send_key:        random per send, part of the Idempotency-Key (uckslice-job-<id>-<send_key>): a retry after a
--                         restart reuses the same uckprint job, a deliberate resend makes a new one, and ids reused
--                         after a database reset never collide with uckprint's (permanent) keys
--   jobs.send_actor:      who asked for the send (X-Uckprint-Actor)
ALTER TABLE jobs ADD COLUMN uckprint_job_id TEXT;
ALTER TABLE jobs ADD COLUMN send_key TEXT;
ALTER TABLE jobs ADD COLUMN send_actor TEXT;
-- OctoPrint URLs + encrypted API keys, local readiness and the OctoPrint poller's state are gone
DROP TABLE printer_cfg;
DROP TABLE printer_readiness;
DROP TABLE watcher_state;
