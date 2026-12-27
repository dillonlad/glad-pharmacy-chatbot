-- How many times each customer has used each coupon. Matches the CouponUses model in database/models.py.
-- A use is added once the customer's payment is authorised, not when they type the code. Holds email
-- addresses. Run after 2026-12-07_create_shop_tables.sql.

CREATE TABLE IF NOT EXISTS coupon_uses (
	id INTEGER NOT NULL AUTO_INCREMENT,
	coupon_id INTEGER NOT NULL,
	email_address VARCHAR(254) NOT NULL,          -- lower case
	number_uses INTEGER NOT NULL DEFAULT 1,
	PRIMARY KEY (id),
	UNIQUE INDEX coupon_uses_coupon_email (coupon_id, email_address),
	CONSTRAINT coupon_uses_coupon_id FOREIGN KEY (coupon_id) REFERENCES coupons (id) ON DELETE CASCADE,
	CONSTRAINT coupon_uses_positive CHECK (number_uses > 0)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
