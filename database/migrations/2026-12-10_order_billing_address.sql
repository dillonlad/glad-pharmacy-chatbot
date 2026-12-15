-- Billing address, delivery recipient and delivery service on orders, for website checkout
-- (POST /website/checkout/order). The existing address_line_1 ... postcode columns are the
-- shipping address. All new columns are nullable, so existing rows are unaffected.
-- Matches the Orders model in database/models.py.

ALTER TABLE orders
	ADD COLUMN shipping_name VARCHAR(100) AFTER phone,
	ADD COLUMN delivery_service VARCHAR(30) AFTER fulfilment,
	ADD COLUMN billing_name VARCHAR(100) AFTER postcode,
	ADD COLUMN billing_address_line_1 VARCHAR(200) AFTER billing_name,
	ADD COLUMN billing_address_line_2 VARCHAR(200) AFTER billing_address_line_1,
	ADD COLUMN billing_town VARCHAR(100) AFTER billing_address_line_2,
	ADD COLUMN billing_city VARCHAR(100) AFTER billing_town,
	ADD COLUMN billing_country VARCHAR(100) AFTER billing_city,
	ADD COLUMN billing_postcode VARCHAR(10) AFTER billing_country;
