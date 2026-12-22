-- Patients telling the pharmacy they're coming to collect a prescription, and when (website page
-- and endpoint not built yet). Matches the PrescriptionCollections model in database/models.py.
-- collection_date/collection_time are UK local time. Holds patient names and postcodes.

CREATE TABLE IF NOT EXISTS prescription_collections (
	id INTEGER NOT NULL AUTO_INCREMENT,
	patient_name VARCHAR(100) NOT NULL,
	branch_name VARCHAR(20) NOT NULL,             -- lowdham | calverton
	patient_postcode VARCHAR(10) NOT NULL,
	collection_date DATE NOT NULL,
	collection_time TIME NOT NULL,
	dt_created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX prescription_collections_date_branch (collection_date, branch_name),
	CONSTRAINT prescription_collections_branch CHECK (branch_name IN ('lowdham', 'calverton'))
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
