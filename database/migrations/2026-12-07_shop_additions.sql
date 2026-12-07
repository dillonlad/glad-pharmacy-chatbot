-- Shop additions, run after 2026-12-07_create_shop_tables.sql: product images, stock quantity,
-- VAT, delivery/collection, coupon rules, P-medicine controls, order history, URL slugs,
-- product search and SEO tags. Matches database/models.py.
-- Written for the then-empty shop tables: the new NOT NULL columns (slug, fulfilment, branch,
-- vat_rate) have no sensible value for existing rows.

-- 9. URL slugs and product search
ALTER TABLE categories
	ADD COLUMN slug VARCHAR(100) NOT NULL AFTER name,
	ADD UNIQUE INDEX categories_slug (slug);

ALTER TABLE products
	ADD COLUMN slug VARCHAR(255) NOT NULL AFTER name,
	-- 3. VAT (prices include it)
	ADD COLUMN vat_rate DECIMAL(5, 2) NOT NULL DEFAULT 20.00 AFTER sale_price,
	-- 2. Stock quantity
	ADD COLUMN stock_quantity INTEGER NOT NULL DEFAULT 0 AFTER stock,
	-- 6. P medicines and quantity limits
	ADD COLUMN pharmacy_only BOOL NOT NULL DEFAULT 0 AFTER visible,
	ADD COLUMN max_per_order INTEGER AFTER pharmacy_only,
	ADD UNIQUE INDEX products_slug (slug),
	ADD FULLTEXT INDEX products_search (name, description),
	ADD CONSTRAINT products_stock_quantity_non_negative CHECK (stock_quantity >= 0),
	ADD CONSTRAINT products_vat_rate_uk CHECK (vat_rate IN (0, 5, 20)),
	ADD CONSTRAINT products_max_per_order_positive CHECK (max_per_order IS NULL OR max_per_order > 0);

-- 5. Coupon rules
ALTER TABLE coupons
	ADD COLUMN min_spend DECIMAL(10, 2) AFTER expiry,
	ADD COLUMN max_uses INTEGER AFTER min_spend,
	ADD COLUMN one_per_customer BOOL NOT NULL DEFAULT 0 AFTER max_uses,
	ADD COLUMN active BOOL NOT NULL DEFAULT 1 AFTER one_per_customer,
	ADD CONSTRAINT coupons_min_spend_non_negative CHECK (min_spend IS NULL OR min_spend >= 0),
	ADD CONSTRAINT coupons_max_uses_positive CHECK (max_uses IS NULL OR max_uses > 0);

-- 4. Delivery / collection, and 6. pharmacist approval
ALTER TABLE orders
	MODIFY COLUMN address_line_1 VARCHAR(200),
	MODIFY COLUMN postcode VARCHAR(10),
	ADD COLUMN fulfilment VARCHAR(20) NOT NULL AFTER status,  -- DELIVERY | COLLECTION
	ADD COLUMN branch VARCHAR(20) NOT NULL AFTER fulfilment,  -- lowdham | calverton
	ADD COLUMN tracking_number VARCHAR(100) AFTER branch,
	ADD COLUMN requires_approval BOOL NOT NULL DEFAULT 0 AFTER tracking_number,
	ADD COLUMN approved_by VARCHAR(255) AFTER requires_approval,  -- Cognito username
	ADD COLUMN approved_at DATETIME AFTER approved_by,             -- naive UTC
	ADD COLUMN delivery_charge DECIMAL(10, 2) NOT NULL DEFAULT 0.00 AFTER discount,
	ADD CONSTRAINT orders_delivery_needs_address
		CHECK (fulfilment <> 'DELIVERY' OR (address_line_1 IS NOT NULL AND postcode IS NOT NULL)),
	ADD CONSTRAINT orders_delivery_charge_non_negative CHECK (delivery_charge >= 0);

-- 3. VAT rate charged on each line, copied at checkout
ALTER TABLE order_items
	ADD COLUMN vat_rate DECIMAL(5, 2) NOT NULL AFTER unit_price;

-- 1. Product images
CREATE TABLE IF NOT EXISTS product_images (
	id INTEGER NOT NULL AUTO_INCREMENT,
	product_id INTEGER NOT NULL,
	s3_key VARCHAR(500) NOT NULL,
	alt_text VARCHAR(255),
	sort_order INTEGER NOT NULL DEFAULT 0,
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX product_images_product_order (product_id, sort_order),
	FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

-- 7. Order history
CREATE TABLE IF NOT EXISTS order_events (
	id INTEGER NOT NULL AUTO_INCREMENT,
	order_id INTEGER NOT NULL,
	status VARCHAR(20),          -- new status, NULL for a note
	note TEXT,
	actor VARCHAR(255) NOT NULL, -- Cognito username, or customer | paypal | system
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX order_events_order_created (order_id, created),
	FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

-- SEO tags
CREATE TABLE IF NOT EXISTS tags (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	slug VARCHAR(100) NOT NULL,
	description TEXT,
	PRIMARY KEY (id),
	UNIQUE INDEX tags_name (name),
	UNIQUE INDEX tags_slug (slug)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS product_tags (
	product_id INTEGER NOT NULL,
	tag_id INTEGER NOT NULL,
	PRIMARY KEY (product_id, tag_id),
	INDEX product_tags_tag (tag_id),
	FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE,
	FOREIGN KEY (tag_id) REFERENCES tags (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
