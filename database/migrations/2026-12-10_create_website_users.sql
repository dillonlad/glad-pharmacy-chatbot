-- Customer accounts on the website (GET/PUT /website/user). Matches the WebsiteUsers model in
-- database/models.py. cognito_id is the "sub" from the website user pool's tokens.

CREATE TABLE IF NOT EXISTS website_users (
	id INTEGER NOT NULL AUTO_INCREMENT,
	cognito_id VARCHAR(64) NOT NULL,
	name VARCHAR(100),
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	UNIQUE INDEX website_users_cognito_id (cognito_id)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
