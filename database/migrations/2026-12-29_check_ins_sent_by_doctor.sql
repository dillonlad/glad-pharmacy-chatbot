-- Whether someone checking in said their doctor had sent them that day, so their prescription may not have
-- reached us yet. Everyone who checked in before this was asked counts as no.
-- Run after 2026-12-23_create_check_ins.sql and before deploying the API that uses it.
-- Matches the CheckIns model in database/models.py.

ALTER TABLE check_ins
	ADD COLUMN sent_by_doctor TINYINT(1) NOT NULL DEFAULT 0;
