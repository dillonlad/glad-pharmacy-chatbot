-- Answers to the Patient Medicine Consultation Questionnaire, one set per order line for a
-- pharmacy_only (P) medicine. Matches the OrderItemsQuestionnaire model in database/models.py.
-- Run after 2026-12-07_create_shop_tables.sql (needs order_items).
-- Health data: only the API and pharmacists reviewing the order should read it.

CREATE TABLE IF NOT EXISTS order_items_questionnaire (
	order_id INTEGER NOT NULL,
	item_id INTEGER NOT NULL,
	questionnaire_version VARCHAR(20) NOT NULL DEFAULT '2026-12',
	-- Section 1: patient
	for_whom VARCHAR(20) NOT NULL,                -- SELF or SOMEONE_ELSE (Q1)
	patient_name VARCHAR(100),                    -- SOMEONE_ELSE only
	patient_relationship VARCHAR(100),            -- SOMEONE_ELSE only
	date_of_birth DATE NOT NULL,                  -- Q2; age is worked out from this
	sex VARCHAR(20) NOT NULL,                     -- MALE, FEMALE or PREFER_NOT_TO_SAY (Q3)
	pregnancy VARCHAR(20) NOT NULL,               -- YES, NO or NOT_APPLICABLE (Q4)
	pregnancy_details TEXT,
	-- Section 2: symptoms
	symptoms TEXT NOT NULL,                       -- Q5
	symptom_duration VARCHAR(20) NOT NULL,        -- UNDER_24_HOURS, 1_TO_3_DAYS, 4_TO_7_DAYS, OVER_1_WEEK (Q6)
	used_before VARCHAR(20) NOT NULL,             -- YES_WORKED, YES_PROBLEMS or NO (Q7)
	used_before_details TEXT,
	tried_other_treatments BOOLEAN NOT NULL,      -- Q8
	other_treatments_details TEXT,
	-- Section 3: safety checks
	takes_other_medicines BOOLEAN NOT NULL,       -- Q9
	other_medicines_details TEXT,
	has_medical_conditions BOOLEAN NOT NULL,      -- Q10
	medical_conditions_details TEXT,
	has_allergies BOOLEAN NOT NULL,               -- Q11
	allergies_details TEXT,
	has_red_flags BOOLEAN NOT NULL,               -- Q12: a pharmacist must review urgently
	red_flags_details TEXT,
	-- Section 4: declaration (all three must be ticked)
	declared_accurate BOOLEAN NOT NULL,
	declared_pharmacist_review BOOLEAN NOT NULL,
	declared_read_leaflet BOOLEAN NOT NULL,
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (order_id, item_id),
	INDEX order_items_questionnaire_red_flags (has_red_flags),
	CONSTRAINT oiq_someone_else_named CHECK (for_whom <> 'SOMEONE_ELSE' OR (patient_name IS NOT NULL AND patient_relationship IS NOT NULL)),
	CONSTRAINT oiq_pregnancy_details CHECK (pregnancy <> 'YES' OR pregnancy_details IS NOT NULL),
	CONSTRAINT oiq_used_before_details CHECK (used_before <> 'YES_PROBLEMS' OR used_before_details IS NOT NULL),
	CONSTRAINT oiq_other_treatments_details CHECK (tried_other_treatments = 0 OR other_treatments_details IS NOT NULL),
	CONSTRAINT oiq_other_medicines_details CHECK (takes_other_medicines = 0 OR other_medicines_details IS NOT NULL),
	CONSTRAINT oiq_medical_conditions_details CHECK (has_medical_conditions = 0 OR medical_conditions_details IS NOT NULL),
	CONSTRAINT oiq_allergies_details CHECK (has_allergies = 0 OR allergies_details IS NOT NULL),
	CONSTRAINT oiq_red_flags_details CHECK (has_red_flags = 0 OR red_flags_details IS NOT NULL),
	CONSTRAINT oiq_declared CHECK (declared_accurate = 1 AND declared_pharmacist_review = 1 AND declared_read_leaflet = 1),
	FOREIGN KEY (order_id, item_id) REFERENCES order_items (order_id, item_id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
