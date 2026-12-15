-- Dashboard staff (one row per person) and the sites they belong to. Replaces dashboard_users, which
-- is left as it is. Matches DashboardUsersV2 and DashboardUserSitesV2 in database/models.py.
-- sub is the Cognito user id; al_entitlement is annual leave in days per year (NULL = not set).
-- Fill with: python -m database.imports.dashboard_users

CREATE TABLE IF NOT EXISTS dashboard_users_v2 (
	id INTEGER NOT NULL AUTO_INCREMENT,
	sub VARCHAR(100) NOT NULL,
	full_name VARCHAR(100),
	al_entitlement DECIMAL(5, 2),
	active BOOL NOT NULL DEFAULT 1,
	PRIMARY KEY (id),
	UNIQUE INDEX dashboard_users_v2_sub (sub)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS dashboard_user_sites_v2 (
	user_id INTEGER NOT NULL,
	site_id INTEGER NOT NULL,
	PRIMARY KEY (user_id, site_id),
	INDEX dashboard_user_sites_v2_site_id (site_id),
	CONSTRAINT dashboard_user_sites_v2_user FOREIGN KEY (user_id) REFERENCES dashboard_users_v2 (id) ON DELETE CASCADE,
	CONSTRAINT dashboard_user_sites_v2_site FOREIGN KEY (site_id) REFERENCES dashboard_sites (id)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
