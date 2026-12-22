-- A pharmacist's decision on each questionnaire: PENDING until it's reviewed, then APPROVED or REJECTED.
-- A rejected line isn't sent or charged for when the order is completed, and an order can't be completed
-- while any of its questionnaires is PENDING. Existing questionnaires start as PENDING.
-- Run after 2026-12-20_create_order_items_questionnaire.sql.
-- Matches the OrderItemsQuestionnaire model in database/models.py.

ALTER TABLE order_items_questionnaire
	ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'PENDING' AFTER questionnaire_version,
	ADD CONSTRAINT oiq_status CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED'));
