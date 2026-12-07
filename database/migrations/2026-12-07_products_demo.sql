-- Run after 2026-12-07_shop_categories_images.sql. Matches database/models.py.
-- Flags the WooCommerce theme demo products that came in with the product import, so they can
-- be kept out of the shop without deleting them.

ALTER TABLE products
	ADD COLUMN demo BOOL NOT NULL DEFAULT 0 AFTER visible;
