-- Whether an order line was sent (or handed over) and charged for. Staff can take the payment for only the
-- items they have, and PayPal releases the rest of the hold: those lines stay 0. Every line starts at 0
-- and is set when the payment is taken (shop_payments.capture).
-- Matches the OrderItems model in database/models.py.

ALTER TABLE order_items
	ADD COLUMN fulfilled TINYINT(1) NOT NULL DEFAULT 0;

-- Orders already paid for were taken in full, so every line on them was sent.
UPDATE order_items
	JOIN orders ON orders.id = order_items.order_id
	SET order_items.fulfilled = 1
	WHERE orders.status IN ('CAPTURED', 'DISPATCHED', 'READY_FOR_COLLECTION', 'COMPLETED', 'REFUNDED');
