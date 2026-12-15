-- Staff with no annual leave entitlement get the standard 25 days, now and by default from here on.
-- Run after 2026-12-10_create_dashboard_users_v2.sql. Matches DashboardUsersV2 in database/models.py.

UPDATE dashboard_users_v2 SET al_entitlement = 25 WHERE al_entitlement IS NULL;

ALTER TABLE dashboard_users_v2 MODIFY COLUMN al_entitlement DECIMAL(5, 2) NOT NULL DEFAULT 25.00;
