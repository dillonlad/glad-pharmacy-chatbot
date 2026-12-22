-- Who is collecting the prescription, when it isn't the patient. Nullable: null means the patient
-- collects it themselves, and existing rows are unaffected.
-- Run after 2026-12-20_create_prescription_collections.sql.
-- Matches the PrescriptionCollections model in database/models.py.

ALTER TABLE prescription_collections
	ADD COLUMN customer_name VARCHAR(100) AFTER patient_name;
