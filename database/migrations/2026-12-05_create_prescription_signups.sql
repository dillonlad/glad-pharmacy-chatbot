-- Repeat prescription service sign-ups from the website (POST /website/prescription-signup).
-- Matches the PrescriptionSignups model in database/models.py. Holds patient health data.

CREATE TABLE IF NOT EXISTS prescription_signups (
	id INTEGER NOT NULL AUTO_INCREMENT,
	gp_practice VARCHAR(100) NOT NULL,
	gp_other VARCHAR(500),
	branch VARCHAR(20) NOT NULL,
	name VARCHAR(100) NOT NULL,
	email VARCHAR(254) NOT NULL,
	phone VARCHAR(20),
	date_of_birth DATE NOT NULL,
	gender VARCHAR(20) NOT NULL,
	sex_at_birth VARCHAR(20),
	nhs_number VARCHAR(10),
	regular_medication BOOL NOT NULL,
	address_line1 VARCHAR(200),
	address_line2 VARCHAR(200),
	town VARCHAR(100),
	county VARCHAR(100),
	postcode VARCHAR(10),
	order_method VARCHAR(20) NOT NULL,
	fulfilment VARCHAR(20) NOT NULL,
	notify_by VARCHAR(20),
	seen BOOL NOT NULL DEFAULT 0,
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX signups_seen_created (seen, created)
) CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
