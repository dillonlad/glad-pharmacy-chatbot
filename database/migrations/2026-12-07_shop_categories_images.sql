-- Run after 2026-12-07_shop_additions.sql. Matches database/models.py.
-- Two-level category tree, product images stored as full URLs, and PIP codes no longer unique
-- (a repackaged product keeps its PIP code under a new barcode).

ALTER TABLE categories
	ADD COLUMN parent_id INTEGER AFTER id,
	ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0 AFTER description,
	ADD INDEX categories_parent_order (parent_id, sort_order),
	ADD FOREIGN KEY (parent_id) REFERENCES categories (id) ON DELETE SET NULL;

ALTER TABLE product_images
	RENAME COLUMN s3_key TO url;

ALTER TABLE products
	DROP INDEX products_pipcode,
	ADD INDEX products_pipcode (pipcode);
