-- Contact form submissions from the website (POST /website/contact).
-- Matches the ContactForms model in database/models.py.

CREATE TABLE IF NOT EXISTS contact_forms (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	email VARCHAR(254),
	phone VARCHAR(20),
	message TEXT,
	seen BOOL NOT NULL DEFAULT 0,
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX seen_created (seen, created)
) CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
