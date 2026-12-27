-- The coupons applied to each order. Matches the OrderCoupons model in database/models.py.
-- The code and discount are kept as they were at checkout, so an order still shows its coupon if the coupon is
-- changed or deleted later. Replaces orders.coupon_id, which nothing uses any more.
-- Run after 2026-12-07_create_shop_tables.sql.

CREATE TABLE IF NOT EXISTS order_coupons (
	id INTEGER NOT NULL AUTO_INCREMENT,
	order_id INTEGER NOT NULL,
	coupon_id INTEGER,                            -- null if the coupon has since been deleted
	code VARCHAR(50) NOT NULL,
	discount_percent DECIMAL(5, 2) NOT NULL,
	discount_amount DECIMAL(10, 2) NOT NULL,      -- off the items at checkout, in GBP
	PRIMARY KEY (id),
	UNIQUE INDEX order_coupons_order_coupon (order_id, coupon_id),
	INDEX order_coupons_coupon_id (coupon_id),
	CONSTRAINT order_coupons_order_id FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE,
	CONSTRAINT order_coupons_coupon_id FOREIGN KEY (coupon_id) REFERENCES coupons (id) ON DELETE SET NULL
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

-- An exclusive coupon can't be combined with another on the same order.
ALTER TABLE coupons
	ADD COLUMN exclusive BOOL NOT NULL DEFAULT 0 AFTER one_per_customer;
