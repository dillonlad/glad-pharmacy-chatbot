-- People who've told us on the website that they're in the shop. Matches the CheckIns model in
-- database/models.py. collection_id is the prescription collection they came for, when we could find it.
-- Holds names and postcodes. Run after 2026-12-20_create_prescription_collections.sql.

CREATE TABLE IF NOT EXISTS check_ins (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	postcode VARCHAR(10),
	branch_name VARCHAR(20) NOT NULL,             -- lowdham | calverton
	collection_id INTEGER,
	timestamp TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,   -- when they checked in, UTC
	checkout_timestamp TIMESTAMP NULL DEFAULT NULL,           -- when they'd been served, UTC; null while they're waiting
	PRIMARY KEY (id),
	UNIQUE INDEX check_ins_collection (collection_id),
	INDEX check_ins_branch_timestamp (branch_name, timestamp),
	CONSTRAINT check_ins_collection_id FOREIGN KEY (collection_id) REFERENCES prescription_collections (id) ON DELETE SET NULL,
	CONSTRAINT check_ins_branch CHECK (branch_name IN ('lowdham', 'calverton'))
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
