-- Website shop (e-commerce): products, categories, sales, coupons, orders.
-- Matches the Products, Categories, ProductCategories, Sales, SaleItems, Coupons, Orders and
-- OrderItems models in database/models.py. InnoDB so the foreign keys are enforced.
-- Tables are created in dependency order.

CREATE TABLE IF NOT EXISTS categories (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	description TEXT,
	PRIMARY KEY (id),
	UNIQUE INDEX categories_name (name)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS products (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(255) NOT NULL,
	description TEXT,
	trade_price DECIMAL(10, 2),
	sale_price DECIMAL(10, 2) NOT NULL,
	stock VARCHAR(20) NOT NULL DEFAULT 'IN_STOCK',  -- IN_STOCK | OUT_OF_STOCK | DISCONTINUED
	visible BOOL NOT NULL DEFAULT 0,
	barcode VARCHAR(32),
	pipcode VARCHAR(7),
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	updated TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	UNIQUE INDEX products_barcode (barcode),
	UNIQUE INDEX products_pipcode (pipcode),
	INDEX products_visible_stock (visible, stock)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS product_categories (
	product_id INTEGER NOT NULL,
	category_id INTEGER NOT NULL,
	PRIMARY KEY (product_id, category_id),
	INDEX product_categories_category (category_id),
	FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE,
	FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS sales (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	description TEXT,
	discount DECIMAL(5, 2) NOT NULL,  -- percent off
	start_date DATETIME NOT NULL,     -- naive UTC
	end_date DATETIME NOT NULL,       -- naive UTC
	PRIMARY KEY (id),
	INDEX sales_dates (start_date, end_date),
	CONSTRAINT sales_discount_range CHECK (discount > 0 AND discount <= 100),
	CONSTRAINT sales_date_order CHECK (end_date > start_date)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS sale_items (
	sale_id INTEGER NOT NULL,
	product_id INTEGER NOT NULL,
	PRIMARY KEY (sale_id, product_id),
	INDEX sale_items_product (product_id),
	FOREIGN KEY (sale_id) REFERENCES sales (id) ON DELETE CASCADE,
	FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS coupons (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(50) NOT NULL,        -- the code the customer types
	discount DECIMAL(5, 2) NOT NULL,  -- percent off
	expiry DATETIME,                  -- naive UTC; NULL = never expires
	PRIMARY KEY (id),
	UNIQUE INDEX coupons_name (name),
	CONSTRAINT coupons_discount_range CHECK (discount > 0 AND discount <= 100)
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS orders (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(100) NOT NULL,
	email VARCHAR(254) NOT NULL,
	phone VARCHAR(20),
	address_line_1 VARCHAR(200) NOT NULL,
	address_line_2 VARCHAR(200),
	town VARCHAR(100),
	city VARCHAR(100),
	country VARCHAR(100) NOT NULL DEFAULT 'United Kingdom',
	postcode VARCHAR(10) NOT NULL,
	status VARCHAR(20) NOT NULL DEFAULT 'PENDING',  -- see OrderStatus in database/models.py
	coupon_id INTEGER,
	subtotal DECIMAL(10, 2) NOT NULL,
	discount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
	total DECIMAL(10, 2) NOT NULL,
	paypal_order_id VARCHAR(36),
	paypal_authorization_id VARCHAR(36),
	paypal_capture_id VARCHAR(36),
	created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
	updated TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	INDEX orders_status_created (status, created),
	INDEX orders_email (email),
	UNIQUE INDEX orders_paypal_order_id (paypal_order_id),
	FOREIGN KEY (coupon_id) REFERENCES coupons (id) ON DELETE SET NULL
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS order_items (
	order_id INTEGER NOT NULL,
	item_id INTEGER NOT NULL,
	quantity INTEGER NOT NULL,
	unit_price DECIMAL(10, 2) NOT NULL,  -- price charged per unit, copied at checkout
	PRIMARY KEY (order_id, item_id),
	INDEX order_items_item (item_id),
	CONSTRAINT order_items_quantity_positive CHECK (quantity > 0),
	FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE,
	FOREIGN KEY (item_id) REFERENCES products (id) ON DELETE RESTRICT
) ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_general_ci;
