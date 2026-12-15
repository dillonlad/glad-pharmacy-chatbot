-- Voicemail transcriptions, made with Amazon Transcribe only when someone asks for one.
-- One job per voicemail (unique voicemail_id): a failed job is restarted on the same row.
-- Matches TranscriptionJobs in database/models.py. Times are UTC, like the server.
-- status: queued, processing, complete or failed. The transcript itself is Transcribe's
-- output file in S3 at output_key (see TranscriptionSettings in transcription_manager.py).

CREATE TABLE IF NOT EXISTS transcription_jobs (
	id INTEGER NOT NULL AUTO_INCREMENT,
	voicemail_id INTEGER NOT NULL,
	status VARCHAR(20) NOT NULL DEFAULT 'queued',
	transcribe_job_name VARCHAR(200) NOT NULL,
	output_key VARCHAR(255) NOT NULL,
	requested_by VARCHAR(100) NOT NULL,
	error VARCHAR(500),
	created DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	updated DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
	completed DATETIME,
	PRIMARY KEY (id),
	UNIQUE INDEX transcription_jobs_voicemail (voicemail_id),
	UNIQUE INDEX transcription_jobs_name (transcribe_job_name),
	CONSTRAINT transcription_jobs_voicemail FOREIGN KEY (voicemail_id) REFERENCES voicemails (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
