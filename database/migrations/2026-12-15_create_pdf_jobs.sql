-- Printable PDFs of a voicemail's transcript and notes, made by the voicemail_pdf Lambda.
-- Many per voicemail: notes change, so each print makes a new PDF.
-- Matches PdfJobs in database/models.py. Times are UTC, like the server.
-- status: processing, complete or failed, set by the Lambda through POST /webhooks/pdf-jobs/{id}.

CREATE TABLE IF NOT EXISTS pdf_jobs (
	id INTEGER NOT NULL AUTO_INCREMENT,
	voicemail_id INTEGER NOT NULL,
	status VARCHAR(20) NOT NULL DEFAULT 'processing',
	output_key VARCHAR(255),
	requested_by VARCHAR(100) NOT NULL,
	error VARCHAR(500),
	created DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	completed DATETIME,
	PRIMARY KEY (id),
	INDEX pdf_jobs_voicemail (voicemail_id),
	CONSTRAINT pdf_jobs_voicemail FOREIGN KEY (voicemail_id) REFERENCES voicemails (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
