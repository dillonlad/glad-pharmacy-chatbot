-- Staff notes on voicemails. A voicemail can have any number; they're read oldest first.
-- Matches VoicemailNotes in database/models.py.
-- author is the writer's Cognito sub (dashboard_users_v2.sub). timestamp is UTC, like the server.
-- Deleting a voicemail deletes its notes.

CREATE TABLE IF NOT EXISTS voicemail_notes (
	id INTEGER NOT NULL AUTO_INCREMENT,
	voicemail_id INTEGER NOT NULL,
	content VARCHAR(1000) NOT NULL,
	`timestamp` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	author VARCHAR(100) NOT NULL,
	PRIMARY KEY (id),
	INDEX voicemail_notes_voicemail_time (voicemail_id, `timestamp`),
	CONSTRAINT voicemail_notes_voicemail FOREIGN KEY (voicemail_id) REFERENCES voicemails (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
