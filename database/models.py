"""
SQLAlchemy models for the whole `bitnami_wordpress` MySQL database (all 140 tables).

Generated from the live schema with sqlacodegen 3.0.0 (December 2026), then adjusted:
DOUBLE columns map to float (asdecimal=False), matching what mysql-connector returned
before the switch to SQLAlchemy. Columns named `metadata` are mapped as `metadata_`
because `metadata` is reserved on declarative classes. They are JSON(none_as_null=True):
pass and receive Python dicts (not json.dumps strings), and None is stored as SQL NULL.

The app owns the non-WordPress tables (calendar, conversations, messages, voicemails, ...).
The `wp_*` tables belong to WordPress/WooCommerce: read them freely, but avoid writing to
them except where the app already did (wp_form_entries.viewed).

This file describes the existing schema. Do not run Base.metadata.create_all() against
the production database.
"""
from typing import List, Optional

from sqlalchemy import BINARY, BigInteger, Boolean, CHAR, CheckConstraint, DECIMAL, Date, DateTime, Double, Enum, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, LargeBinary, SmallInteger, String, TIMESTAMP, Text, Time, VARBINARY, text
from sqlalchemy.dialects.mysql import BIGINT, DOUBLE, FLOAT, INTEGER, LONGBLOB, LONGTEXT, MEDIUMINT, MEDIUMTEXT, SMALLINT, TINYBLOB, TINYINT, TINYTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
import datetime
import decimal
import enum

class Base(DeclarativeBase):
    pass


class ContactForms(Base):
    """Contact form submissions from the website (POST /website/contact). Added by hand, not generated."""

    __tablename__ = 'contact_forms'
    __table_args__ = (
        Index('seen_created', 'seen', 'created'),
        {'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[Optional[str]] = mapped_column(String(254))
    phone: Mapped[Optional[str]] = mapped_column(String(20))
    message: Mapped[Optional[str]] = mapped_column(Text)
    seen: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class PrescriptionSignups(Base):
    """
    Sign-ups for the free repeat prescription collection and delivery service, from the website
    (POST /website/prescription-signup). Added by hand, not generated. Holds patient health data:
    keep access to the staff who handle prescriptions.

    Choice columns are short strings checked by the API (see routers/website/data_structures.py)
    rather than MySQL ENUMs, so adding an option doesn't need a migration.
    """

    __tablename__ = 'prescription_signups'
    __table_args__ = (
        Index('signups_seen_created', 'seen', 'created'),
        {'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # GP and branch
    gp_practice: Mapped[str] = mapped_column(String(100))  # one of the listed practices, or 'Other'
    gp_other: Mapped[Optional[str]] = mapped_column(String(500))  # GP name/address when gp_practice is 'Other'
    branch: Mapped[str] = mapped_column(String(20))  # lowdham | calverton
    # Patient
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[Optional[str]] = mapped_column(String(20))
    date_of_birth: Mapped[datetime.date] = mapped_column(Date)
    gender: Mapped[str] = mapped_column(String(20))  # male | female | other | prefer_not_to_say
    sex_at_birth: Mapped[Optional[str]] = mapped_column(String(20))  # only when it differs from gender
    nhs_number: Mapped[Optional[str]] = mapped_column(String(10))  # 10 digits, no spaces
    regular_medication: Mapped[bool] = mapped_column(Boolean)
    # Address (UK)
    address_line1: Mapped[Optional[str]] = mapped_column(String(200))
    address_line2: Mapped[Optional[str]] = mapped_column(String(200))
    town: Mapped[Optional[str]] = mapped_column(String(100))
    county: Mapped[Optional[str]] = mapped_column(String(100))
    postcode: Mapped[Optional[str]] = mapped_column(String(10))
    # Preferences
    order_method: Mapped[str] = mapped_column(String(20))  # nhs_app | telephone; automatic on sign-ups imported from the old WordPress form
    fulfilment: Mapped[str] = mapped_column(String(20))  # delivery | collection
    notify_by: Mapped[Optional[str]] = mapped_column(String(20))  # whatsapp | phone | text | email
    seen: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class WebsiteUsers(Base):
    """
    Customer accounts on the website, one row per person in the website's Cognito user pool
    (app client "GladWebsite"; not the staff pool). Added by hand, not generated; created by
    migrations/2026-12-10_create_website_users.sql. The row is made the first time a signed-in
    customer calls GET /website/user. Email and password stay in Cognito, not here.
    """

    __tablename__ = 'website_users'
    __table_args__ = (
        Index('website_users_cognito_id', 'cognito_id', unique=True),
        {'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cognito_id: Mapped[str] = mapped_column(String(64))  # the token's "sub" (a UUID)
    name: Mapped[Optional[str]] = mapped_column(String(100))  # null until the customer saves it
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


# ---------------------------------------------------------------------------------------------
# Shop (website e-commerce). Added by hand, not generated; created by
# migrations/2026-12-07_create_shop_tables.sql, 2026-12-07_shop_additions.sql and
# 2026-12-07_shop_categories_images.sql, in that order.
# InnoDB, so the foreign keys are enforced.
#
# Money is DECIMAL(10, 2) in GBP: read and write decimal.Decimal, never float. Prices include VAT.
# Discounts are percentages (12.50 means 12.5% off).
# Staff columns (approved_by, order_events.actor) hold the Cognito username.
# Enum columns are VARCHARs validated in Python (native_enum=False), so adding a value to the
# Python enum doesn't need a migration.
# DATETIME columns hold naive UTC (see database.session.to_utc_naive).
# ---------------------------------------------------------------------------------------------

_SHOP_TABLE_ARGS = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'}


class StockStatus(str, enum.Enum):
    IN_STOCK = 'IN_STOCK'
    OUT_OF_STOCK = 'OUT_OF_STOCK'
    DISCONTINUED = 'DISCONTINUED'


class OrderStatus(str, enum.Enum):
    """
    Lifecycle of a PayPal authorize/void order:
    PENDING (order created, customer hasn't approved in PayPal yet) -> AUTHORISED (funds held)
    -> CAPTURED (stock picked, money taken) -> DISPATCHED (delivery: the last step) or
    READY_FOR_COLLECTION -> COMPLETED (collected). See shop_fulfilment.py.
    A held authorisation that won't be fulfilled is VOIDED (no fee). REFUNDED is only for an order
    already CAPTURED. CANCELLED is a PENDING order the customer abandoned. EXPIRED is an
    authorisation PayPal let lapse (29 days) before it was captured.
    """
    PENDING = 'PENDING'
    AUTHORISED = 'AUTHORISED'
    CAPTURED = 'CAPTURED'
    DISPATCHED = 'DISPATCHED'
    READY_FOR_COLLECTION = 'READY_FOR_COLLECTION'
    COMPLETED = 'COMPLETED'
    VOIDED = 'VOIDED'
    REFUNDED = 'REFUNDED'
    CANCELLED = 'CANCELLED'
    EXPIRED = 'EXPIRED'


class Fulfilment(str, enum.Enum):
    DELIVERY = 'DELIVERY'
    COLLECTION = 'COLLECTION'


class DeliveryService(str, enum.Enum):
    """How a website delivery order is sent. LOCAL: our own delivery, within 5 miles of a pharmacy."""
    LOCAL = 'LOCAL'
    FIRST_CLASS = 'FIRST_CLASS'
    SECOND_CLASS = 'SECOND_CLASS'
    SECOND_CLASS_SIGNED = 'SECOND_CLASS_SIGNED'


class Branch(str, enum.Enum):
    """Lowercase to match prescription_signups.branch."""
    LOWDHAM = 'lowdham'
    CALVERTON = 'calverton'


class ProductTags(Base):
    """Link table: which SEO tags a product has (many-to-many)."""

    __tablename__ = 'product_tags'
    __table_args__ = (
        Index('product_tags_tag', 'tag_id'),
        _SHOP_TABLE_ARGS,
    )

    product_id: Mapped[int] = mapped_column(Integer, ForeignKey('products.id', ondelete='CASCADE'), primary_key=True)
    tag_id: Mapped[int] = mapped_column(Integer, ForeignKey('tags.id', ondelete='CASCADE'), primary_key=True)


class Tags(Base):
    """
    Free-form SEO tags (e.g. "hay fever", "travel size"), finer-grained than categories. Each tag
    can have its own landing page at /tags/<slug>, with description as its intro text.
    """

    __tablename__ = 'tags'
    __table_args__ = (
        Index('tags_name', 'name', unique=True),
        Index('tags_slug', 'slug', unique=True),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)

    products: Mapped[List['Products']] = relationship('Products', secondary='product_tags', back_populates='tags')


class ProductImages(Base):
    """
    Product photos: a full public URL, usually in the glad-product-images S3 bucket named
    <barcode>.jpg. The lowest sort_order is the main image.
    """

    __tablename__ = 'product_images'
    __table_args__ = (
        Index('product_images_product_order', 'product_id', 'sort_order'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(Integer, ForeignKey('products.id', ondelete='CASCADE'))
    url: Mapped[str] = mapped_column(String(500))
    alt_text: Mapped[Optional[str]] = mapped_column(String(255))  # for accessibility and image SEO
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text('0'))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))

    product: Mapped['Products'] = relationship('Products', back_populates='images')


class ProductCategories(Base):
    """Link table: which categories a product is in (many-to-many)."""

    __tablename__ = 'product_categories'
    __table_args__ = (
        Index('product_categories_category', 'category_id'),
        _SHOP_TABLE_ARGS,
    )

    product_id: Mapped[int] = mapped_column(Integer, ForeignKey('products.id', ondelete='CASCADE'), primary_key=True)
    category_id: Mapped[int] = mapped_column(Integer, ForeignKey('categories.id', ondelete='CASCADE'), primary_key=True)


class SaleItems(Base):
    """Link table: which products a sale applies to (many-to-many)."""

    __tablename__ = 'sale_items'
    __table_args__ = (
        Index('sale_items_product', 'product_id'),
        _SHOP_TABLE_ARGS,
    )

    sale_id: Mapped[int] = mapped_column(Integer, ForeignKey('sales.id', ondelete='CASCADE'), primary_key=True)
    product_id: Mapped[int] = mapped_column(Integer, ForeignKey('products.id', ondelete='CASCADE'), primary_key=True)


class Products(Base):
    """
    Shop products. trade_price is what we pay the wholesaler (admin only, never sent to the
    website); sale_price is the normal retail price, including VAT, before any sale or coupon.
    Products that have been ordered can't be deleted (order_items restricts it): set stock to
    DISCONTINUED and visible to false instead.

    `stock` alone decides whether a product can be ordered. stock_quantity (units on hand) isn't
    maintained yet: checkout neither checks nor reduces it. If it's brought into use, decrement it
    with a guarded UPDATE
    (... SET stock_quantity = stock_quantity - :n WHERE id = :id AND stock_quantity >= :n) and
    check rowcount, so two checkouts can't oversell the last unit.

    pharmacy_only marks P medicines: an order containing one needs a pharmacist's approval before
    it's captured. max_per_order caps the quantity per order (e.g. paracetamol pack limits);
    NULL means no limit.
    """

    __tablename__ = 'products'
    __table_args__ = (
        Index('products_slug', 'slug', unique=True),
        Index('products_barcode', 'barcode', unique=True),
        Index('products_pipcode', 'pipcode'),  # not unique: a repackaged product keeps its PIP code under a new barcode
        Index('products_visible_stock', 'visible', 'stock'),
        Index('products_search', 'name', 'description', mysql_prefix='FULLTEXT'),  # MATCH(name, description) AGAINST (...)
        CheckConstraint('stock_quantity >= 0', name='products_stock_quantity_non_negative'),
        CheckConstraint('vat_rate IN (0, 5, 20)', name='products_vat_rate_uk'),
        CheckConstraint('max_per_order IS NULL OR max_per_order > 0', name='products_max_per_order_positive'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    slug: Mapped[str] = mapped_column(String(255))  # URL: /products/<slug>
    description: Mapped[Optional[str]] = mapped_column(Text)
    trade_price: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(10, 2))
    sale_price: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2))
    vat_rate: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2), server_default=text('20.00'))  # percent: 0, 5 or 20
    stock: Mapped[StockStatus] = mapped_column(
        Enum(StockStatus, native_enum=False, length=20), server_default=text("'IN_STOCK'")
    )
    stock_quantity: Mapped[int] = mapped_column(Integer, server_default=text('0'))
    visible: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))  # hidden until an admin publishes it
    demo: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))  # WooCommerce theme demo content, not a real product
    pharmacy_only: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))  # P medicine
    max_per_order: Mapped[Optional[int]] = mapped_column(Integer)
    barcode: Mapped[Optional[str]] = mapped_column(String(32))  # EAN-13 / UPC
    pipcode: Mapped[Optional[str]] = mapped_column(String(7))  # 7-digit PIP code
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    updated: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP, server_default=text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')
    )

    categories: Mapped[List['Categories']] = relationship(
        'Categories', secondary='product_categories', back_populates='products'
    )
    tags: Mapped[List['Tags']] = relationship('Tags', secondary='product_tags', back_populates='products')
    sales: Mapped[List['Sales']] = relationship('Sales', secondary='sale_items', back_populates='products')
    images: Mapped[List['ProductImages']] = relationship(
        'ProductImages', back_populates='product', order_by='ProductImages.sort_order',
        cascade='all, delete-orphan',
    )


class Categories(Base):
    """
    Two-level category tree: departments (parent_id NULL, e.g. Medicines) and their
    subcategories (e.g. Medicines > Pain Relief). A product in a subcategory is also linked to
    its department, so listing a department is a plain join with no tree walk.
    sort_order orders the menu within a level (lowest first).
    """

    __tablename__ = 'categories'
    __table_args__ = (
        Index('categories_name', 'name', unique=True),
        Index('categories_slug', 'slug', unique=True),
        Index('categories_parent_order', 'parent_id', 'sort_order'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey('categories.id', ondelete='SET NULL'))
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100))  # URL: /categories/<slug>
    description: Mapped[Optional[str]] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text('0'))

    parent: Mapped[Optional['Categories']] = relationship('Categories', remote_side='Categories.id', back_populates='children')
    children: Mapped[List['Categories']] = relationship(
        'Categories', back_populates='parent', order_by='Categories.sort_order'
    )
    products: Mapped[List['Products']] = relationship(
        'Products', secondary='product_categories', back_populates='categories'
    )


class Sales(Base):
    """A time-limited percentage discount on the products linked through sale_items."""

    __tablename__ = 'sales'
    __table_args__ = (
        Index('sales_dates', 'start_date', 'end_date'),
        CheckConstraint('discount > 0 AND discount <= 100', name='sales_discount_range'),
        CheckConstraint('end_date > start_date', name='sales_date_order'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)
    discount: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2))  # percent off
    start_date: Mapped[datetime.datetime] = mapped_column(DateTime)
    end_date: Mapped[datetime.datetime] = mapped_column(DateTime)

    products: Mapped[List['Products']] = relationship('Products', secondary='sale_items', back_populates='sales')


class Coupons(Base):
    """
    A percentage discount on a whole order (not the delivery charge). `name` is the code the
    customer types (unique, case-insensitive collation).

    A coupon applies when it is active, not expired, the order subtotal is at least min_spend,
    it has been used fewer than max_uses times, and (if one_per_customer) the email hasn't used
    it before. Uses are counted in coupon_uses. See shop_coupons.py.
    """

    __tablename__ = 'coupons'
    __table_args__ = (
        Index('coupons_name', 'name', unique=True),
        CheckConstraint('discount > 0 AND discount <= 100', name='coupons_discount_range'),
        CheckConstraint('min_spend IS NULL OR min_spend >= 0', name='coupons_min_spend_non_negative'),
        CheckConstraint('max_uses IS NULL OR max_uses > 0', name='coupons_max_uses_positive'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    discount: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2))  # percent off
    expiry: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)  # NULL = never expires
    min_spend: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(10, 2))  # NULL = no minimum
    max_uses: Mapped[Optional[int]] = mapped_column(Integer)  # NULL = unlimited
    one_per_customer: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))  # by email
    exclusive: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))  # can't be combined with another coupon
    active: Mapped[bool] = mapped_column(Boolean, server_default=text('1'))


class CouponUses(Base):
    """
    How many times each customer has used each coupon. Added by hand, not generated; created by
    migrations/2026-12-24_create_coupon_uses.sql. A use is added once the customer's payment is authorised, and
    taken off again if the order is VOIDED or EXPIRED. email_address is lower case.
    """

    __tablename__ = 'coupon_uses'
    __table_args__ = (
        Index('coupon_uses_coupon_email', 'coupon_id', 'email_address', unique=True),
        ForeignKeyConstraint(['coupon_id'], ['coupons.id'], ondelete='CASCADE', name='coupon_uses_coupon_id'),
        CheckConstraint('number_uses > 0', name='coupon_uses_positive'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    coupon_id: Mapped[int] = mapped_column(Integer)
    email_address: Mapped[str] = mapped_column(String(254))
    number_uses: Mapped[int] = mapped_column(Integer, server_default=text('1'))


class OrderCoupons(Base):
    """
    The coupons applied to each order (one at most, for now). Added by hand, not generated; created by
    migrations/2026-12-24_create_order_coupons.sql. code and the discount are as they were at checkout, so an
    order still shows its coupon if the coupon changes or is deleted (coupon_id is then NULL).
    """

    __tablename__ = 'order_coupons'
    __table_args__ = (
        Index('order_coupons_order_coupon', 'order_id', 'coupon_id', unique=True),
        Index('order_coupons_coupon_id', 'coupon_id'),
        ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE', name='order_coupons_order_id'),
        ForeignKeyConstraint(['coupon_id'], ['coupons.id'], ondelete='SET NULL', name='order_coupons_coupon_id'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(Integer)
    coupon_id: Mapped[Optional[int]] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(50))
    discount_percent: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2))
    discount_amount: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2))  # off the items, in GBP

    order: Mapped['Orders'] = relationship('Orders', back_populates='coupons')


class Orders(Base):
    """
    Website orders paid with PayPal using intent=AUTHORIZE: the customer's funds are held when
    they check out and only captured once the order is picked, so an order we can't fulfil is
    voided rather than refunded. subtotal/discount/delivery_charge/total are fixed when the order
    is placed: total = subtotal - discount + delivery_charge.

    Delivery orders need address_line_1 and postcode (the shipping address); collection orders
    don't need one. The billing_* columns are the payer's address, collected for every order.
    branch is the branch that packs a delivery or that the customer collects from.
    Website orders are created by POST /website/checkout/order (routers/website/checkout).

    requires_approval is set at checkout when the order contains a pharmacy_only product. Such an
    order must not be captured until a pharmacist sets approved_by/approved_at; if they refuse
    it, void the authorisation.
    """

    __tablename__ = 'orders'
    __table_args__ = (
        Index('orders_status_created', 'status', 'created'),
        Index('orders_email', 'email'),
        Index('orders_paypal_order_id', 'paypal_order_id', unique=True),
        CheckConstraint(
            "fulfilment <> 'DELIVERY' OR (address_line_1 IS NOT NULL AND postcode IS NOT NULL)",
            name='orders_delivery_needs_address',
        ),
        CheckConstraint('delivery_charge >= 0', name='orders_delivery_charge_non_negative'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Customer
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[Optional[str]] = mapped_column(String(20))
    # Shipping address (UK); required for delivery. shipping_name is who it's addressed to.
    shipping_name: Mapped[Optional[str]] = mapped_column(String(100))
    address_line_1: Mapped[Optional[str]] = mapped_column(String(200))
    address_line_2: Mapped[Optional[str]] = mapped_column(String(200))
    town: Mapped[Optional[str]] = mapped_column(String(100))
    city: Mapped[Optional[str]] = mapped_column(String(100))
    country: Mapped[str] = mapped_column(String(100), server_default=text("'United Kingdom'"))
    postcode: Mapped[Optional[str]] = mapped_column(String(10))
    # Billing address (the payer's), given at checkout. Nullable only for orders made before it existed.
    billing_name: Mapped[Optional[str]] = mapped_column(String(100))
    billing_address_line_1: Mapped[Optional[str]] = mapped_column(String(200))
    billing_address_line_2: Mapped[Optional[str]] = mapped_column(String(200))
    billing_town: Mapped[Optional[str]] = mapped_column(String(100))
    billing_city: Mapped[Optional[str]] = mapped_column(String(100))
    billing_country: Mapped[Optional[str]] = mapped_column(String(100))
    billing_postcode: Mapped[Optional[str]] = mapped_column(String(10))
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, native_enum=False, length=20), server_default=text("'PENDING'")
    )
    # Fulfilment
    fulfilment: Mapped[Fulfilment] = mapped_column(Enum(Fulfilment, native_enum=False, length=20))
    # Delivery orders only: Royal Mail service, or LOCAL for our own delivery.
    delivery_service: Mapped[Optional[DeliveryService]] = mapped_column(Enum(DeliveryService, native_enum=False, length=30))
    branch: Mapped[Branch] = mapped_column(
        Enum(Branch, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e])
    )
    tracking_number: Mapped[Optional[str]] = mapped_column(String(100))
    # Pharmacist approval (P medicines)
    requires_approval: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))
    approved_by: Mapped[Optional[str]] = mapped_column(String(255))
    approved_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    # Totals, fixed at checkout. (The table also has a coupon_id column, replaced by order_coupons.)
    subtotal: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2))  # sum of order_items before the coupon
    discount: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2), server_default=text('0.00'))  # coupon amount in GBP
    delivery_charge: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2), server_default=text('0.00'))
    total: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2))  # amount authorised in PayPal
    # PayPal
    paypal_order_id: Mapped[Optional[str]] = mapped_column(String(36))
    paypal_authorization_id: Mapped[Optional[str]] = mapped_column(String(36))  # needed to capture or void
    paypal_capture_id: Mapped[Optional[str]] = mapped_column(String(36))  # needed to refund
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    updated: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP, server_default=text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')
    )

    coupons: Mapped[List['OrderCoupons']] = relationship(
        'OrderCoupons', back_populates='order', cascade='all, delete-orphan'
    )
    items: Mapped[List['OrderItems']] = relationship(
        'OrderItems', back_populates='order', cascade='all, delete-orphan'
    )
    events: Mapped[List['OrderEvents']] = relationship(
        'OrderEvents', back_populates='order', order_by='OrderEvents.created', cascade='all, delete-orphan'
    )


class OrderEvents(Base):
    """
    History of an order for the dashboard: one row per status change, approval, refund or note.
    status is the order's new status, or NULL for an event that didn't change it (a note).
    actor is the staff member's Cognito sub (never a shared shop account's: whoever is using one has to
    say who they are), or 'customer', 'paypal' or 'system'. Rows are only ever added: this is the order's audit trail.
    """

    __tablename__ = 'order_events'
    __table_args__ = (
        Index('order_events_order_created', 'order_id', 'created'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(Integer, ForeignKey('orders.id', ondelete='CASCADE'))
    status: Mapped[Optional[OrderStatus]] = mapped_column(Enum(OrderStatus, native_enum=False, length=20))
    note: Mapped[Optional[str]] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(255))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))

    order: Mapped['Orders'] = relationship('Orders', back_populates='events')


class OrderItems(Base):
    """
    A line on an order. unit_price is the price actually charged per unit (after any sale) and
    vat_rate the product's rate, both copied at checkout so later changes don't rewrite old orders.
    fulfilled is set when the payment is taken for this line: staff can take it for only the items they
    have, and the others stay false (not sent, not charged). See shop_charges.py.
    Added by migrations/2026-12-21_order_items_fulfilled.sql.
    """

    __tablename__ = 'order_items'
    __table_args__ = (
        Index('order_items_item', 'item_id'),
        CheckConstraint('quantity > 0', name='order_items_quantity_positive'),
        _SHOP_TABLE_ARGS,
    )

    order_id: Mapped[int] = mapped_column(Integer, ForeignKey('orders.id', ondelete='CASCADE'), primary_key=True)
    item_id: Mapped[int] = mapped_column(Integer, ForeignKey('products.id', ondelete='RESTRICT'), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[decimal.Decimal] = mapped_column(DECIMAL(10, 2))
    vat_rate: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2))  # percent: 0, 5 or 20
    fulfilled: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))

    order: Mapped['Orders'] = relationship('Orders', back_populates='items')
    product: Mapped['Products'] = relationship('Products')
    questionnaire: Mapped[Optional['OrderItemsQuestionnaire']] = relationship(
        'OrderItemsQuestionnaire', back_populates='order_item', uselist=False, cascade='all, delete-orphan'
    )


class QuestionnaireFor(str, enum.Enum):
    SELF = 'SELF'
    SOMEONE_ELSE = 'SOMEONE_ELSE'


class PatientSex(str, enum.Enum):
    MALE = 'MALE'
    FEMALE = 'FEMALE'
    PREFER_NOT_TO_SAY = 'PREFER_NOT_TO_SAY'


class PregnancyStatus(str, enum.Enum):
    """Pregnant, trying to conceive or breastfeeding."""
    YES = 'YES'
    NO = 'NO'
    NOT_APPLICABLE = 'NOT_APPLICABLE'


class SymptomDuration(str, enum.Enum):
    UNDER_24_HOURS = 'UNDER_24_HOURS'
    ONE_TO_THREE_DAYS = '1_TO_3_DAYS'
    FOUR_TO_SEVEN_DAYS = '4_TO_7_DAYS'
    OVER_ONE_WEEK = 'OVER_1_WEEK'


class UsedBefore(str, enum.Enum):
    YES_WORKED = 'YES_WORKED'  # worked well, no side effects
    YES_PROBLEMS = 'YES_PROBLEMS'  # side effects or didn't work
    NO = 'NO'


class QuestionnaireStatus(str, enum.Enum):
    """A pharmacist's decision on a questionnaire (shop_questionnaires.py)."""
    PENDING = 'PENDING'
    APPROVED = 'APPROVED'
    REJECTED = 'REJECTED'


def _answer_enum(e, length=20):
    return Enum(e, native_enum=False, length=length, values_callable=lambda members: [m.value for m in members])


class OrderItemsQuestionnaire(Base):
    """
    Answers to the Patient Medicine Consultation Questionnaire for one order line: the customer
    answers it for each pharmacy_only product before it goes in the basket, and a pharmacist
    reviews it before the order is approved. Keyed like order_items, so one set per line.
    Created by migrations/2026-12-20_create_order_items_questionnaire.sql.

    Each yes/no question has a *_details column that's required when the answer is yes (enforced
    by CHECK constraints), as is the patient's name and relationship when it's for someone else.
    has_red_flags means the pharmacist must review urgently. The three declared_* ticks must all
    be true. questionnaire_version says which wording was answered, in case the form changes.
    status is staff's decision: PENDING until reviewed, then APPROVED or REJECTED (a rejected line isn't sent
    or charged for). Added by migrations/2026-12-21_order_items_questionnaire_status.sql.
    This is health data: keep it to the API and the pharmacists reviewing the order.
    """

    __tablename__ = 'order_items_questionnaire'
    __table_args__ = (
        ForeignKeyConstraint(
            ['order_id', 'item_id'], ['order_items.order_id', 'order_items.item_id'], ondelete='CASCADE'
        ),
        Index('order_items_questionnaire_red_flags', 'has_red_flags'),
        CheckConstraint(
            "for_whom <> 'SOMEONE_ELSE' OR (patient_name IS NOT NULL AND patient_relationship IS NOT NULL)",
            name='oiq_someone_else_named',
        ),
        CheckConstraint("pregnancy <> 'YES' OR pregnancy_details IS NOT NULL", name='oiq_pregnancy_details'),
        CheckConstraint("used_before <> 'YES_PROBLEMS' OR used_before_details IS NOT NULL", name='oiq_used_before_details'),
        CheckConstraint('tried_other_treatments = 0 OR other_treatments_details IS NOT NULL', name='oiq_other_treatments_details'),
        CheckConstraint('takes_other_medicines = 0 OR other_medicines_details IS NOT NULL', name='oiq_other_medicines_details'),
        CheckConstraint('has_medical_conditions = 0 OR medical_conditions_details IS NOT NULL', name='oiq_medical_conditions_details'),
        CheckConstraint('has_allergies = 0 OR allergies_details IS NOT NULL', name='oiq_allergies_details'),
        CheckConstraint('has_red_flags = 0 OR red_flags_details IS NOT NULL', name='oiq_red_flags_details'),
        CheckConstraint(
            'declared_accurate = 1 AND declared_pharmacist_review = 1 AND declared_read_leaflet = 1',
            name='oiq_declared',
        ),
        CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED')", name='oiq_status'),
        _SHOP_TABLE_ARGS,
    )

    order_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    questionnaire_version: Mapped[str] = mapped_column(String(20), server_default=text("'2026-12'"))
    status: Mapped[QuestionnaireStatus] = mapped_column(_answer_enum(QuestionnaireStatus), server_default=text("'PENDING'"))
    # Section 1: patient
    for_whom: Mapped[QuestionnaireFor] = mapped_column(_answer_enum(QuestionnaireFor))
    patient_name: Mapped[Optional[str]] = mapped_column(String(100))  # SOMEONE_ELSE only
    patient_relationship: Mapped[Optional[str]] = mapped_column(String(100))  # SOMEONE_ELSE only
    date_of_birth: Mapped[datetime.date] = mapped_column(Date)
    sex: Mapped[PatientSex] = mapped_column(_answer_enum(PatientSex))
    pregnancy: Mapped[PregnancyStatus] = mapped_column(_answer_enum(PregnancyStatus))
    pregnancy_details: Mapped[Optional[str]] = mapped_column(Text)
    # Section 2: symptoms
    symptoms: Mapped[str] = mapped_column(Text)
    symptom_duration: Mapped[SymptomDuration] = mapped_column(_answer_enum(SymptomDuration))
    used_before: Mapped[UsedBefore] = mapped_column(_answer_enum(UsedBefore))
    used_before_details: Mapped[Optional[str]] = mapped_column(Text)
    tried_other_treatments: Mapped[bool] = mapped_column(Boolean)
    other_treatments_details: Mapped[Optional[str]] = mapped_column(Text)
    # Section 3: safety checks
    takes_other_medicines: Mapped[bool] = mapped_column(Boolean)
    other_medicines_details: Mapped[Optional[str]] = mapped_column(Text)
    has_medical_conditions: Mapped[bool] = mapped_column(Boolean)
    medical_conditions_details: Mapped[Optional[str]] = mapped_column(Text)
    has_allergies: Mapped[bool] = mapped_column(Boolean)
    allergies_details: Mapped[Optional[str]] = mapped_column(Text)
    has_red_flags: Mapped[bool] = mapped_column(Boolean)
    red_flags_details: Mapped[Optional[str]] = mapped_column(Text)
    # Section 4: declaration
    declared_accurate: Mapped[bool] = mapped_column(Boolean)
    declared_pharmacist_review: Mapped[bool] = mapped_column(Boolean)
    declared_read_leaflet: Mapped[bool] = mapped_column(Boolean)
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))

    order_item: Mapped['OrderItems'] = relationship('OrderItems', back_populates='questionnaire')


class PrescriptionCollections(Base):
    """
    Notices from patients that they're coming to collect a prescription, and when, from the
    website (page and endpoint not built yet). Added by hand, not generated; created by
    migrations/2026-12-20_create_prescription_collections.sql, then
    2026-12-20_prescription_collections_customer_name.sql. Holds patient names and postcodes:
    keep access to the staff who handle prescriptions.

    customer_name is the person collecting on the patient's behalf; null when the patient
    collects it themselves.

    branch_name is one of the Branch values (lowdham | calverton), checked by the Enum in Python
    and by a CHECK constraint in MySQL. collection_date and collection_time are the patient's
    chosen UK local date and time, not UTC. The (collection_date, branch_name) index is for
    listing each branch's collections for a day.
    """

    __tablename__ = 'prescription_collections'
    __table_args__ = (
        CheckConstraint("branch_name IN ('lowdham', 'calverton')", name='prescription_collections_branch'),
        Index('prescription_collections_date_branch', 'collection_date', 'branch_name'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_name: Mapped[str] = mapped_column(String(100))
    customer_name: Mapped[Optional[str]] = mapped_column(String(100))  # who's collecting, if not the patient
    branch_name: Mapped[Branch] = mapped_column(
        Enum(Branch, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e])
    )
    patient_postcode: Mapped[str] = mapped_column(String(10))
    collection_date: Mapped[datetime.date] = mapped_column(Date)
    collection_time: Mapped[datetime.time] = mapped_column(Time)
    dt_created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class CheckIns(Base):
    """
    People who've told us on the website that they're in the shop. Added by hand, not generated; created by
    migrations/2026-12-23_create_check_ins.sql, then 2026-12-29_check_ins_sent_by_doctor.sql. Holds names and
    postcodes, like PrescriptionCollections.

    collection_id is the prescription collection they came for, when we could find it. Each collection has at
    most one check-in. timestamp is when they checked in and checkout_timestamp when they'd been served, both in
    UTC; checkout_timestamp is null while they're waiting. sent_by_doctor is whether they said their doctor had
    sent them that day.
    """

    __tablename__ = 'check_ins'
    __table_args__ = (
        ForeignKeyConstraint(['collection_id'], ['prescription_collections.id'], ondelete='SET NULL', name='check_ins_collection_id'),
        CheckConstraint("branch_name IN ('lowdham', 'calverton')", name='check_ins_branch'),
        Index('check_ins_collection', 'collection_id', unique=True),
        Index('check_ins_branch_timestamp', 'branch_name', 'timestamp'),
        _SHOP_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    postcode: Mapped[Optional[str]] = mapped_column(String(10))
    branch_name: Mapped[Branch] = mapped_column(
        Enum(Branch, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e])
    )
    collection_id: Mapped[Optional[int]] = mapped_column(Integer)
    timestamp: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    checkout_timestamp: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP)
    sent_by_doctor: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))


class CashSheets(Base):
    __tablename__ = 'cash_sheets'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cash_sheet_date: Mapped[Optional[datetime.date]] = mapped_column(Date)
    z_vat: Mapped[Optional[float]] = mapped_column(Float)
    five_vat: Mapped[Optional[float]] = mapped_column(Float)
    std_vat: Mapped[Optional[float]] = mapped_column(Float)
    total_sales: Mapped[Optional[float]] = mapped_column(Float)
    till_total: Mapped[Optional[float]] = mapped_column(Float)
    petty_cash: Mapped[Optional[float]] = mapped_column(Float)
    card_total: Mapped[Optional[float]] = mapped_column(Float)
    cash_total: Mapped[Optional[float]] = mapped_column(Float)
    cash_error: Mapped[Optional[float]] = mapped_column(Float)
    site: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))


class Conversations(Base):
    __tablename__ = 'conversations'
    __table_args__ = (
        Index('phone_number', 'phone_number', unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone_number: Mapped[str] = mapped_column(String(20, 'utf8mb4_general_ci'))
    profile_name: Mapped[str] = mapped_column(String(255, 'utf8mb4_general_ci'))
    display_name: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    read: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    preference: Mapped[int] = mapped_column(Integer, server_default=text("'2'"))
    active: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    on_wa: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    created: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))

    messages: Mapped[List['Messages']] = relationship('Messages', back_populates='conversation')


class DashboardRoutes(Base):
    __tablename__ = 'dashboard_routes'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    route: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))

    dashboard_site_routes: Mapped[List['DashboardSiteRoutes']] = relationship('DashboardSiteRoutes', back_populates='route')


class DashboardSites(Base):
    __tablename__ = 'dashboard_sites'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))

    dashboard_site_routes: Mapped[List['DashboardSiteRoutes']] = relationship('DashboardSiteRoutes', back_populates='site')
    dashboard_users: Mapped[List['DashboardUsers']] = relationship('DashboardUsers', back_populates='site')
    users_v2: Mapped[List['DashboardUsersV2']] = relationship(
        'DashboardUsersV2', secondary='dashboard_user_sites_v2', back_populates='sites'
    )
    voicemail_inboxes: Mapped[List['VoicemailInboxes']] = relationship('VoicemailInboxes', back_populates='site')


class DashboardSubscriptions(Base):
    __tablename__ = 'dashboard_subscriptions'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sub: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    endpoint: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    p256dh: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    auth: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))


class EventTypes(Base):
    __tablename__ = 'event_types'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    background_colour: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    description: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))

    calendar: Mapped[List['Calendar']] = relationship('Calendar', back_populates='event_type')


class FormEntryPresignedUrls(Base):
    __tablename__ = 'form_entry_presigned_urls'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_entry_id: Mapped[int] = mapped_column(Integer)
    presigned_url: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    expiry: Mapped[int] = mapped_column(Integer)


class WhatsappTemplates(Base):
    __tablename__ = 'whatsapp_templates'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255, 'utf8mb4_general_ci'))
    title: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))
    selectable: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    message_preview: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    description: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_general_ci'))
    params: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    created_at: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class WpActionschedulerActions(Base):
    __tablename__ = 'wp_actionscheduler_actions'
    __table_args__ = (
        Index('args', 'args'),
        Index('claim_id_status_scheduled_date_gmt', 'claim_id', 'status', 'scheduled_date_gmt'),
        Index('group_id', 'group_id'),
        Index('hook_status_scheduled_date_gmt', 'hook', 'status', 'scheduled_date_gmt'),
        Index('last_attempt_gmt', 'last_attempt_gmt'),
        Index('scheduled_date_gmt', 'scheduled_date_gmt'),
        Index('status_scheduled_date_gmt', 'status', 'scheduled_date_gmt')
    )

    action_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    hook: Mapped[str] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'))
    status: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    priority: Mapped[int] = mapped_column(TINYINT, server_default=text("'10'"))
    group_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    claim_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    scheduled_date_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    scheduled_date_local: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    args: Mapped[Optional[str]] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'))
    schedule: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    last_attempt_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    last_attempt_local: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    extended_args: Mapped[Optional[str]] = mapped_column(String(8000, 'utf8mb4_unicode_520_ci'))


class WpActionschedulerClaims(Base):
    __tablename__ = 'wp_actionscheduler_claims'
    __table_args__ = (
        Index('date_created_gmt', 'date_created_gmt'),
    )

    claim_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    date_created_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))


class WpActionschedulerGroups(Base):
    __tablename__ = 'wp_actionscheduler_groups'
    __table_args__ = (
        Index('slug', 'slug'),
    )

    group_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    slug: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))


class WpActionschedulerLogs(Base):
    __tablename__ = 'wp_actionscheduler_logs'
    __table_args__ = (
        Index('action_id', 'action_id'),
        Index('log_date_gmt', 'log_date_gmt')
    )

    log_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    action_id: Mapped[int] = mapped_column(BIGINT)
    message: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    log_date_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    log_date_local: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))


class WpAioseoCache(Base):
    __tablename__ = 'wp_aioseo_cache'
    __table_args__ = (
        Index('ndx_aioseo_cache_expiration', 'expiration'),
        Index('ndx_aioseo_cache_key', 'key', unique=True)
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    key: Mapped[str] = mapped_column(String(80, 'utf8mb4_unicode_520_ci'))
    value: Mapped[str] = mapped_column(LONGTEXT)
    created: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated: Mapped[datetime.datetime] = mapped_column(DateTime)
    expiration: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpAioseoCrawlCleanupBlockedArgs(Base):
    __tablename__ = 'wp_aioseo_crawl_cleanup_blocked_args'
    __table_args__ = (
        Index('ndx_aioseo_crawl_cleanup_blocked_args_key_value_hash', 'key_value_hash', unique=True),
        Index('ndx_aioseo_crawl_cleanup_blocked_args_regex', 'regex', unique=True)
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated: Mapped[datetime.datetime] = mapped_column(DateTime)
    key: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    value: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    key_value_hash: Mapped[Optional[str]] = mapped_column(String(40, 'utf8mb4_unicode_520_ci'))
    regex: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))


class WpAioseoCrawlCleanupLogs(Base):
    __tablename__ = 'wp_aioseo_crawl_cleanup_logs'
    __table_args__ = (
        Index('ndx_aioseo_crawl_cleanup_logs_hash', 'hash', unique=True),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    slug: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    key: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    hash: Mapped[str] = mapped_column(String(40, 'utf8mb4_unicode_520_ci'))
    hits: Mapped[int] = mapped_column(Integer, server_default=text("'1'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated: Mapped[datetime.datetime] = mapped_column(DateTime)
    value: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpAioseoNotifications(Base):
    __tablename__ = 'wp_aioseo_notifications'
    __table_args__ = (
        Index('ndx_aioseo_notifications_dates', 'start', 'end'),
        Index('ndx_aioseo_notifications_dismissed', 'dismissed'),
        Index('ndx_aioseo_notifications_slug', 'slug', unique=True),
        Index('ndx_aioseo_notifications_type', 'type')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    slug: Mapped[str] = mapped_column(String(13, 'utf8mb4_unicode_520_ci'))
    title: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    content: Mapped[str] = mapped_column(LONGTEXT)
    type: Mapped[str] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'))
    level: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    dismissed: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    new: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated: Mapped[datetime.datetime] = mapped_column(DateTime)
    addon: Mapped[Optional[str]] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'))
    notification_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    notification_name: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    start: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    end: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    button1_label: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    button1_action: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    button2_label: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    button2_action: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))


class WpAioseoPosts(Base):
    __tablename__ = 'wp_aioseo_posts'
    __table_args__ = (
        Index('ndx_aioseo_posts_post_id', 'post_id'),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    post_id: Mapped[int] = mapped_column(BIGINT)
    seo_score: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    robots_default: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    robots_noindex: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_noarchive: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_nosnippet: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_nofollow: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_noimageindex: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_noodp: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    robots_notranslate: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    limit_modified_date: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated: Mapped[datetime.datetime] = mapped_column(DateTime)
    title: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    description: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    keywords: Mapped[Optional[str]] = mapped_column(MEDIUMTEXT)
    keyphrases: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    page_analysis: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    primary_term: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    canonical_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_title: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_description: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_object_type: Mapped[Optional[str]] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'), server_default=text("'default'"))
    og_image_type: Mapped[Optional[str]] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'), server_default=text("'default'"))
    og_image_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_image_width: Mapped[Optional[int]] = mapped_column(Integer)
    og_image_height: Mapped[Optional[int]] = mapped_column(Integer)
    og_image_custom_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_image_custom_fields: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_video: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    og_custom_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_article_section: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    og_article_tags: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    twitter_use_og: Mapped[Optional[int]] = mapped_column(TINYINT(1), server_default=text("'0'"))
    twitter_card: Mapped[Optional[str]] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'), server_default=text("'default'"))
    twitter_image_type: Mapped[Optional[str]] = mapped_column(String(64, 'utf8mb4_unicode_520_ci'), server_default=text("'default'"))
    twitter_image_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    twitter_image_custom_url: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    twitter_image_custom_fields: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    twitter_title: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    twitter_description: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    schema: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    schema_type: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'default'"))
    schema_type_options: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    pillar_content: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    robots_max_snippet: Mapped[Optional[int]] = mapped_column(Integer)
    robots_max_videopreview: Mapped[Optional[int]] = mapped_column(Integer)
    robots_max_imagepreview: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'large'"))
    images: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    image_scan_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    priority: Mapped[Optional[float]] = mapped_column(Float)
    frequency: Mapped[Optional[str]] = mapped_column(TINYTEXT)
    videos: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    video_thumbnail: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    video_scan_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    local_seo: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    options: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpBooking(Base):
    __tablename__ = 'wp_booking'

    booking_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    booking_type: Mapped[int] = mapped_column(BigInteger, server_default=text("'1'"))
    creation_date: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    status: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    is_new: Mapped[int] = mapped_column(BigInteger, server_default=text("'1'"))
    sync_gid: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    trash: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))
    form: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    modification_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    sort_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    is_trash: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    booking_options: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    hash: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpBookingDatesProps(Base):
    __tablename__ = 'wp_booking_dates_props'

    booking_dates_prop_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    resource_id: Mapped[int] = mapped_column(BigInteger, server_default=text("'1'"))
    calendar_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    prop_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    prop_value: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpBookingdates(Base):
    __tablename__ = 'wp_bookingdates'
    __table_args__ = (
        Index('booking_id_dates', 'booking_id', 'booking_date', unique=True),
    )

    booking_dates_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    booking_id: Mapped[int] = mapped_column(BIGINT)
    booking_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    approved: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))


class WpCommentmeta(Base):
    __tablename__ = 'wp_commentmeta'
    __table_args__ = (
        Index('comment_id', 'comment_id'),
        Index('meta_key', 'meta_key')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    comment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpComments(Base):
    __tablename__ = 'wp_comments'
    __table_args__ = (
        Index('comment_approved_date_gmt', 'comment_approved', 'comment_date_gmt'),
        Index('comment_author_email', 'comment_author_email'),
        Index('comment_date_gmt', 'comment_date_gmt'),
        Index('comment_parent', 'comment_parent'),
        Index('comment_post_ID', 'comment_post_ID'),
        Index('woo_idx_comment_type', 'comment_type')
    )

    comment_ID: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    comment_post_ID: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    comment_author: Mapped[str] = mapped_column(TINYTEXT)
    comment_author_email: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    comment_author_url: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    comment_author_IP: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    comment_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    comment_date_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    comment_content: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    comment_karma: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    comment_approved: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'1'"))
    comment_agent: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    comment_type: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'comment'"))
    comment_parent: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    user_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))


class WpEEvents(Base):
    __tablename__ = 'wp_e_events'
    __table_args__ = (
        Index('created_at_index', 'created_at'),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    event_data: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpFifuInvalidMediaSu(Base):
    __tablename__ = 'wp_fifu_invalid_media_su'
    __table_args__ = (
        Index('md5', 'md5', unique=True),
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    md5: Mapped[str] = mapped_column(String(32, 'utf8mb4_general_ci'))
    attempts: Mapped[int] = mapped_column(Integer)


class WpFifuMetaIn(Base):
    __tablename__ = 'wp_fifu_meta_in'

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    post_ids: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    type: Mapped[str] = mapped_column(String(8, 'utf8mb4_general_ci'))


class WpFifuMetaOut(Base):
    __tablename__ = 'wp_fifu_meta_out'

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    post_ids: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    type: Mapped[str] = mapped_column(String(16, 'utf8mb4_general_ci'))


class WpFormEntries(Base):
    __tablename__ = 'wp_form_entries'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_name: Mapped[str] = mapped_column(String(1000, 'utf8mb4_general_ci'))
    file_path: Mapped[str] = mapped_column(String(1000, 'utf8mb4_general_ci'))
    viewed: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    metadata_: Mapped[Optional[dict]] = mapped_column('metadata', JSON(none_as_null=True))


class WpFrmtFormEntry(Base):
    __tablename__ = 'wp_frmt_form_entry'
    __table_args__ = (
        Index('entry_form_id', 'form_id'),
        Index('entry_is_spam', 'is_spam'),
        Index('entry_type', 'entry_type')
    )

    entry_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    entry_type: Mapped[str] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'))
    form_id: Mapped[int] = mapped_column(BIGINT)
    is_spam: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    draft_id: Mapped[Optional[str]] = mapped_column(String(12, 'utf8mb4_unicode_520_ci'))


class WpFrmtFormEntryMeta(Base):
    __tablename__ = 'wp_frmt_form_entry_meta'
    __table_args__ = (
        Index('meta_entry_id', 'entry_id'),
        Index('meta_key', 'meta_key'),
        Index('meta_key_object', 'entry_id', 'meta_key')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    entry_id: Mapped[int] = mapped_column(BIGINT)
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_updated: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    meta_key: Mapped[Optional[str]] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpFrmtFormReports(Base):
    __tablename__ = 'wp_frmt_form_reports'

    report_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    report_value: Mapped[str] = mapped_column(LONGTEXT)
    status: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_updated: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))


class WpFrmtFormViews(Base):
    __tablename__ = 'wp_frmt_form_views'
    __table_args__ = (
        Index('view_form_id', 'form_id'),
        Index('view_form_object', 'form_id', 'view_id'),
        Index('view_form_object_ip', 'form_id', 'view_id', 'ip'),
        Index('view_ip', 'ip')
    )

    view_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    form_id: Mapped[int] = mapped_column(BIGINT)
    page_id: Mapped[int] = mapped_column(BIGINT)
    count: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'1'"))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_updated: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    ip: Mapped[Optional[str]] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'))


class WpGlaAttributeMappingRules(Base):
    __tablename__ = 'wp_gla_attribute_mapping_rules'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attribute: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    source: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    category_condition_type: Mapped[str] = mapped_column(String(10, 'utf8mb4_unicode_520_ci'))
    categories: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpGlaBudgetRecommendations(Base):
    __tablename__ = 'wp_gla_budget_recommendations'
    __table_args__ = (
        Index('country_currency', 'country', 'currency', unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    currency: Mapped[str] = mapped_column(String(3, 'utf8mb4_unicode_520_ci'))
    country: Mapped[str] = mapped_column(String(2, 'utf8mb4_unicode_520_ci'))
    daily_budget: Mapped[int] = mapped_column(Integer)


class WpGlaMerchantIssues(Base):
    __tablename__ = 'wp_gla_merchant_issues'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(BigInteger)
    issue: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    code: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    severity: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'warning'"))
    product: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    action: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    action_url: Mapped[str] = mapped_column(String(1024, 'utf8mb4_unicode_520_ci'))
    applicable_countries: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    source: Mapped[str] = mapped_column(String(10, 'utf8mb4_unicode_520_ci'), server_default=text("'mc'"))
    type: Mapped[str] = mapped_column(String(10, 'utf8mb4_unicode_520_ci'), server_default=text("'product'"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime)


class WpGlaShippingRates(Base):
    __tablename__ = 'wp_gla_shipping_rates'
    __table_args__ = (
        Index('country', 'country'),
        Index('currency', 'currency')
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    country: Mapped[str] = mapped_column(String(2, 'utf8mb4_unicode_520_ci'))
    currency: Mapped[str] = mapped_column(String(3, 'utf8mb4_unicode_520_ci'))
    rate: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    options: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpGlaShippingTimes(Base):
    __tablename__ = 'wp_gla_shipping_times'
    __table_args__ = (
        Index('country', 'country'),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    country: Mapped[str] = mapped_column(String(2, 'utf8mb4_unicode_520_ci'))
    time: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))


class WpJetpackSyncQueue(Base):
    __tablename__ = 'wp_jetpack_sync_queue'
    __table_args__ = (
        Index('event_id', 'event_id'),
        Index('queue_id', 'queue_id'),
        Index('queue_id_event_id', 'queue_id', 'event_id'),
        Index('timestamp', 'timestamp')
    )

    ID: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    queue_id: Mapped[str] = mapped_column(String(50, 'utf8mb4_unicode_520_ci'))
    event_id: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    event_payload: Mapped[str] = mapped_column(LONGTEXT)
    timestamp: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class WpLinks(Base):
    __tablename__ = 'wp_links'
    __table_args__ = (
        Index('link_visible', 'link_visible'),
    )

    link_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    link_url: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_name: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_image: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_target: Mapped[str] = mapped_column(String(25, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_description: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_visible: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'Y'"))
    link_owner: Mapped[int] = mapped_column(BIGINT, server_default=text("'1'"))
    link_rating: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    link_updated: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    link_rel: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    link_notes: Mapped[str] = mapped_column(MEDIUMTEXT)
    link_rss: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpOptions(Base):
    __tablename__ = 'wp_options'
    __table_args__ = (
        Index('autoload', 'autoload'),
        Index('option_name', 'option_name', unique=True)
    )

    option_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    option_name: Mapped[str] = mapped_column(String(191, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    option_value: Mapped[str] = mapped_column(LONGTEXT)
    autoload: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'yes'"))


class WpPostmeta(Base):
    __tablename__ = 'wp_postmeta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('post_id', 'post_id')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    post_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpPosts(Base):
    __tablename__ = 'wp_posts'
    __table_args__ = (
        Index('post_author', 'post_author'),
        Index('post_name', 'post_name'),
        Index('post_parent', 'post_parent'),
        Index('type_status_date', 'post_type', 'post_status', 'post_date', 'ID')
    )

    ID: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    post_author: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    post_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    post_date_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    post_content: Mapped[str] = mapped_column(LONGTEXT)
    post_title: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    post_excerpt: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    post_status: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'publish'"))
    comment_status: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'open'"))
    ping_status: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'open'"))
    post_password: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    post_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    to_ping: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    pinged: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    post_modified: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    post_modified_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    post_content_filtered: Mapped[str] = mapped_column(LONGTEXT)
    post_parent: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    guid: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    menu_order: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    post_type: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("'post'"))
    post_mime_type: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    comment_count: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))


class WpPrescriptionOnlyMeds(Base):
    __tablename__ = 'wp_prescription_only_meds'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(1000, 'utf8mb4_general_ci'))
    pip: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))


class WpRevsliderCss(Base):
    __tablename__ = 'wp_revslider_css'
    __table_args__ = (
        Index('handle_index', 'handle'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    handle: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    params: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    hover: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    advanced: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpRevsliderCssBkp(Base):
    __tablename__ = 'wp_revslider_css_bkp'
    __table_args__ = (
        Index('handle_index', 'handle'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    handle: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    params: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    hover: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    advanced: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpRevsliderLayerAnimations(Base):
    __tablename__ = 'wp_revslider_layer_animations'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    handle: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    params: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    settings: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderLayerAnimationsBkp(Base):
    __tablename__ = 'wp_revslider_layer_animations_bkp'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    handle: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    params: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    settings: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderNavigations(Base):
    __tablename__ = 'wp_revslider_navigations'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    handle: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    type: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    css: Mapped[str] = mapped_column(LONGTEXT)
    markup: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpRevsliderNavigationsBkp(Base):
    __tablename__ = 'wp_revslider_navigations_bkp'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    handle: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    type: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'))
    css: Mapped[str] = mapped_column(LONGTEXT)
    markup: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpRevsliderSliders(Base):
    __tablename__ = 'wp_revslider_sliders'
    __table_args__ = (
        Index('type_index', 'type'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(TINYTEXT)
    params: Mapped[str] = mapped_column(LONGTEXT)
    type: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'), server_default=text("''"))
    alias: Mapped[Optional[str]] = mapped_column(TINYTEXT)
    settings: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderSlidersBkp(Base):
    __tablename__ = 'wp_revslider_sliders_bkp'
    __table_args__ = (
        Index('type_index', 'type'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(TINYTEXT)
    params: Mapped[str] = mapped_column(LONGTEXT)
    type: Mapped[str] = mapped_column(String(191, 'utf8mb4_general_ci'), server_default=text("''"))
    alias: Mapped[Optional[str]] = mapped_column(TINYTEXT)
    settings: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderSlides(Base):
    __tablename__ = 'wp_revslider_slides'
    __table_args__ = (
        Index('slider_id_index', 'slider_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slider_id: Mapped[int] = mapped_column(Integer)
    slide_order: Mapped[int] = mapped_column(Integer)
    params: Mapped[str] = mapped_column(LONGTEXT)
    layers: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderSlidesBkp(Base):
    __tablename__ = 'wp_revslider_slides_bkp'
    __table_args__ = (
        Index('slider_id_index', 'slider_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slider_id: Mapped[int] = mapped_column(Integer)
    slide_order: Mapped[int] = mapped_column(Integer)
    params: Mapped[str] = mapped_column(LONGTEXT)
    layers: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderStaticSlides(Base):
    __tablename__ = 'wp_revslider_static_slides'
    __table_args__ = (
        Index('slider_id_index', 'slider_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slider_id: Mapped[int] = mapped_column(Integer)
    params: Mapped[str] = mapped_column(LONGTEXT)
    layers: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpRevsliderStaticSlidesBkp(Base):
    __tablename__ = 'wp_revslider_static_slides_bkp'
    __table_args__ = (
        Index('slider_id_index', 'slider_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slider_id: Mapped[int] = mapped_column(Integer)
    params: Mapped[str] = mapped_column(LONGTEXT)
    layers: Mapped[str] = mapped_column(LONGTEXT)
    settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))


class WpSsaAppointmentMeta(Base):
    __tablename__ = 'wp_ssa_appointment_meta'
    __table_args__ = (
        Index('appointment_id', 'appointment_id'),
        Index('meta_key', 'meta_key'),
        {'comment': 'Created with schema v1.0.0 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    appointment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[str] = mapped_column(String(120, 'utf8mb4_unicode_ci'))
    meta_value: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))


class WpSsaAppointmentTypeLabels(Base):
    __tablename__ = 'wp_ssa_appointment_type_labels'
    __table_args__ = (
        Index('name', 'name'),
        {'comment': 'Created with schema v1.1.2 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    color: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_ci'), server_default=text("''"))
    name: Mapped[str] = mapped_column(String(120, 'utf8mb4_unicode_ci'))


class WpSsaAppointmentTypes(Base):
    __tablename__ = 'wp_ssa_appointment_types'
    __table_args__ = (
        Index('author_id', 'author_id'),
        Index('date_created', 'date_created'),
        Index('date_modified', 'date_modified'),
        Index('status', 'status'),
        {'comment': 'Created with schema v2.9.2 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    author_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    title: Mapped[str] = mapped_column(TINYTEXT)
    slug: Mapped[str] = mapped_column(TINYTEXT)
    description: Mapped[str] = mapped_column(TINYTEXT)
    instructions: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    label: Mapped[str] = mapped_column(TINYTEXT)
    label_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    capacity: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'1'"))
    staff_capacity: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'1'"))
    resource_capacity: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'1'"))
    capacity_type: Mapped[str] = mapped_column(String(10, 'utf8mb4_unicode_ci'), server_default=text("'individual'"))
    has_max_capacity: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))
    buffer_before: Mapped[int] = mapped_column(MEDIUMINT)
    duration: Mapped[int] = mapped_column(MEDIUMINT)
    buffer_after: Mapped[int] = mapped_column(MEDIUMINT)
    min_booking_notice: Mapped[int] = mapped_column(MEDIUMINT)
    max_booking_notice: Mapped[int] = mapped_column(MEDIUMINT)
    max_event_count: Mapped[int] = mapped_column(SMALLINT)
    availability_type: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'), server_default=text("'available_blocks'"))
    availability: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    availability_increment: Mapped[int] = mapped_column(MEDIUMINT)
    timezone_style: Mapped[str] = mapped_column(TINYTEXT)
    booking_layout: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'), server_default=text("'week'"))
    customer_information: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    custom_customer_information: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    notifications: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    payments: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    staff: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    google_calendars_availability: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    google_calendar_booking: Mapped[str] = mapped_column(TINYTEXT)
    shared_calendar_event: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    web_meetings: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    mailchimp: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    status: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'), server_default=text("'publish'"))
    display_order: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    resources_settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    booking_flow_settings: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    booking_start_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    booking_end_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    availability_start_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    availability_end_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_created: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_modified: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpSsaAppointments(Base):
    __tablename__ = 'wp_ssa_appointments'
    __table_args__ = (
        Index('customer_id', 'customer_id'),
        Index('date_created', 'date_created'),
        Index('end_date', 'end_date'),
        Index('start_date', 'start_date'),
        Index('status', 'status'),
        {'comment': 'Created with schema v2.7.3 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    appointment_type_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    rescheduled_from_appointment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    rescheduled_to_appointment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    group_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    author_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    customer_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    customer_information: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    customer_timezone: Mapped[str] = mapped_column(TINYTEXT)
    customer_locale: Mapped[str] = mapped_column(TINYTEXT)
    title: Mapped[str] = mapped_column(TINYTEXT)
    description: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    payment_method: Mapped[str] = mapped_column(TINYTEXT)
    payment_received: Mapped[decimal.Decimal] = mapped_column(DECIMAL(9, 2))
    mailchimp_list_id: Mapped[str] = mapped_column(TINYTEXT)
    google_calendar_id: Mapped[str] = mapped_column(TINYTEXT)
    google_calendar_event_id: Mapped[str] = mapped_column(TINYTEXT)
    web_meeting_password: Mapped[str] = mapped_column(TINYTEXT)
    web_meeting_id: Mapped[str] = mapped_column(TINYTEXT)
    web_meeting_url: Mapped[str] = mapped_column(TINYTEXT)
    allow_sms: Mapped[str] = mapped_column(String(1, 'utf8mb4_unicode_ci'))
    status: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'), server_default=text("'booked'"))
    start_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    end_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_created: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_modified: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    expiration_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpSsaAsyncActions(Base):
    __tablename__ = 'wp_ssa_async_actions'
    __table_args__ = (
        Index('action', 'action'),
        Index('author_id', 'author_id'),
        Index('date_completed', 'date_completed'),
        Index('date_processed', 'date_processed'),
        Index('date_queued', 'date_queued'),
        Index('hook', 'hook'),
        Index('process_batch_token', 'process_batch_token'),
        {'comment': 'Created with schema v1.8.5 (2025-07-27 08:55:16)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    author_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    hook: Mapped[str] = mapped_column(String(150, 'utf8mb4_unicode_ci'), server_default=text("''"))
    action: Mapped[str] = mapped_column(String(150, 'utf8mb4_unicode_ci'))
    priority: Mapped[int] = mapped_column(Integer, server_default=text("'10'"))
    payload: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    object_type: Mapped[str] = mapped_column(String(150, 'utf8mb4_unicode_ci'))
    object_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    action_group: Mapped[str] = mapped_column(String(150, 'utf8mb4_unicode_ci'))
    response: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    process_batch_token: Mapped[str] = mapped_column(String(50, 'utf8mb4_unicode_ci'))
    date_created: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_modified: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_queued: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_processed: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_completed: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpSsaAvailability(Base):
    __tablename__ = 'wp_ssa_availability'
    __table_args__ = (
        Index('appointment_type_id', 'appointment_type_id'),
        Index('cache_args_hash', 'cache_args_hash'),
        Index('cache_key', 'cache_key'),
        Index('cache_query', 'cache_args_hash', 'start_date', 'end_date', 'cache_key'),
        Index('date_created', 'date_created'),
        Index('end_date', 'end_date'),
        Index('is_available', 'is_available'),
        Index('start_date', 'start_date'),
        Index('subtype', 'subtype'),
        Index('type', 'type'),
        {'comment': 'Created with schema v1.9.3 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    capacity_available: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'0'"))
    capacity_reserved: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'0'"))
    buffer_available: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'0'"))
    buffer_reserved: Mapped[int] = mapped_column(MEDIUMINT, server_default=text("'0'"))
    appointment_type_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    staff_id: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))
    resource_group_id: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))
    type: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'))
    subtype: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'))
    description: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    status: Mapped[str] = mapped_column(String(250, 'utf8mb4_unicode_ci'))
    is_all_day: Mapped[str] = mapped_column(String(250, 'utf8mb4_unicode_ci'))
    cache_key: Mapped[int] = mapped_column(BIGINT)
    cache_args_hash: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime)
    date_modified: Mapped[datetime.datetime] = mapped_column(DateTime)
    availability_type: Mapped[str] = mapped_column(String(8, 'utf8mb4_unicode_ci'))
    is_available: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    availability_score: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    start_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    end_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    capacity_meta: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_ci'))


class WpSsaAvailabilityExternal(Base):
    __tablename__ = 'wp_ssa_availability_external'
    __table_args__ = (
        Index('calendar_id_hash', 'calendar_id_hash'),
        Index('date_created', 'date_created'),
        Index('end_date', 'end_date'),
        Index('is_available', 'is_available'),
        Index('service', 'service'),
        Index('staff_id', 'staff_id'),
        Index('start_date', 'start_date'),
        Index('subtype', 'subtype'),
        Index('type', 'type'),
        {'comment': 'Created with schema v1.1.3 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    staff_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    appointment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    appointment_type_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    type: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'))
    subtype: Mapped[str] = mapped_column(String(16, 'utf8mb4_unicode_ci'))
    service: Mapped[str] = mapped_column(String(8, 'utf8mb4_unicode_ci'))
    is_available: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    status: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_ci'))
    account_id: Mapped[str] = mapped_column(TINYTEXT)
    calendar_id: Mapped[str] = mapped_column(TINYTEXT)
    calendar_id_hash: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    ical_uid: Mapped[str] = mapped_column(TINYTEXT)
    event_id: Mapped[str] = mapped_column(TINYTEXT)
    is_all_day: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    transparency: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_ci'))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime)
    date_modified: Mapped[datetime.datetime] = mapped_column(DateTime)
    start_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    end_date: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpSsaRevisionMeta(Base):
    __tablename__ = 'wp_ssa_revision_meta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('revision_id', 'revision_id'),
        {'comment': 'Created with schema v1.3.9 (2025-07-27 08:55:15)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    revision_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_ci'), server_default=text("''"))
    meta_value_before: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    meta_value: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))


class WpSsaRevisions(Base):
    __tablename__ = 'wp_ssa_revisions'
    __table_args__ = (
        Index('action', 'action'),
        Index('appointment_id', 'appointment_id'),
        Index('appointment_type_id', 'appointment_type_id'),
        Index('async_action_id', 'async_action_id'),
        Index('context', 'context'),
        Index('date_created', 'date_created'),
        Index('staff_id', 'staff_id'),
        Index('sub_context', 'sub_context'),
        Index('user_id', 'user_id'),
        {'comment': 'Created with schema v3.7.6 (2025-07-27 08:55:14)'}
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    result: Mapped[str] = mapped_column(String(8, 'utf8mb4_unicode_ci'), server_default=text("''"))
    appointment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    appointment_type_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    user_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    staff_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    payment_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    async_action_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    action: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_ci'), server_default=text("''"))
    action_title: Mapped[str] = mapped_column(TINYTEXT)
    action_summary: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    summary_vars: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_ci'))
    context: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_ci'), server_default=text("''"))
    sub_context: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_ci'), server_default=text("''"))
    date_created: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    stack_trace: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_ci'))


class WpTermRelationships(Base):
    __tablename__ = 'wp_term_relationships'
    __table_args__ = (
        Index('term_taxonomy_id', 'term_taxonomy_id'),
    )

    object_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, server_default=text("'0'"))
    term_taxonomy_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, server_default=text("'0'"))
    term_order: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))


class WpTermTaxonomy(Base):
    __tablename__ = 'wp_term_taxonomy'
    __table_args__ = (
        Index('taxonomy', 'taxonomy'),
        Index('term_id_taxonomy', 'term_id', 'taxonomy', unique=True)
    )

    term_taxonomy_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    term_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    taxonomy: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    description: Mapped[str] = mapped_column(LONGTEXT)
    parent: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    count: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))


class WpTermmeta(Base):
    __tablename__ = 'wp_termmeta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('term_id', 'term_id')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    term_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpTerms(Base):
    __tablename__ = 'wp_terms'
    __table_args__ = (
        Index('name', 'name'),
        Index('slug', 'slug')
    )

    term_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    slug: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    term_group: Mapped[int] = mapped_column(BigInteger, server_default=text("'0'"))


class WpUsermeta(Base):
    __tablename__ = 'wp_usermeta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('user_id', 'user_id')
    )

    umeta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpUsers(Base):
    __tablename__ = 'wp_users'
    __table_args__ = (
        Index('user_email', 'user_email'),
        Index('user_login_key', 'user_login'),
        Index('user_nicename', 'user_nicename')
    )

    ID: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    user_login: Mapped[str] = mapped_column(String(60, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_pass: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_nicename: Mapped[str] = mapped_column(String(50, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_email: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_url: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_registered: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    user_activation_key: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_status: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    display_name: Mapped[str] = mapped_column(String(250, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpWcAdminNoteActions(Base):
    __tablename__ = 'wp_wc_admin_note_actions'
    __table_args__ = (
        Index('note_id', 'note_id'),
    )

    action_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    note_id: Mapped[int] = mapped_column(BIGINT)
    name: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    label: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    query: Mapped[str] = mapped_column(LONGTEXT)
    status: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    actioned_text: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    nonce_action: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    nonce_name: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))


class WpWcAdminNotes(Base):
    __tablename__ = 'wp_wc_admin_notes'

    note_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    name: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    type: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    locale: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    title: Mapped[str] = mapped_column(LONGTEXT)
    content: Mapped[str] = mapped_column(LONGTEXT)
    status: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    source: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    is_snoozable: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    layout: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    is_deleted: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    is_read: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    icon: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("'info'"))
    content_data: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    date_reminder: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    image: Mapped[Optional[str]] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))


class WpWcCategoryLookup(Base):
    __tablename__ = 'wp_wc_category_lookup'

    category_tree_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    category_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)


class WpWcCustomerLookup(Base):
    __tablename__ = 'wp_wc_customer_lookup'
    __table_args__ = (
        Index('email', 'email'),
        Index('user_id', 'user_id', unique=True)
    )

    customer_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    username: Mapped[str] = mapped_column(String(60, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    first_name: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    last_name: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    country: Mapped[str] = mapped_column(CHAR(2, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    postcode: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    city: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    state: Mapped[str] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    user_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    email: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    date_last_active: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP)
    date_registered: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP)


class WpWcDownloadLog(Base):
    __tablename__ = 'wp_wc_download_log'
    __table_args__ = (
        Index('permission_id', 'permission_id'),
        Index('timestamp', 'timestamp')
    )

    download_log_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime)
    permission_id: Mapped[int] = mapped_column(BIGINT)
    user_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    user_ip_address: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpWcOrderAddresses(Base):
    __tablename__ = 'wp_wc_order_addresses'
    __table_args__ = (
        Index('address_type_order_id', 'address_type', 'order_id', unique=True),
        Index('email', 'email'),
        Index('order_id', 'order_id'),
        Index('phone', 'phone')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_id: Mapped[int] = mapped_column(BIGINT)
    address_type: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    first_name: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    last_name: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    company: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    address_1: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    address_2: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    city: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    state: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    postcode: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    country: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    email: Mapped[Optional[str]] = mapped_column(String(320, 'utf8mb4_unicode_520_ci'))
    phone: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))


class WpWcOrderCouponLookup(Base):
    __tablename__ = 'wp_wc_order_coupon_lookup'
    __table_args__ = (
        Index('coupon_id', 'coupon_id'),
        Index('date_created', 'date_created')
    )

    order_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    coupon_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    discount_amount: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))


class WpWcOrderOperationalData(Base):
    __tablename__ = 'wp_wc_order_operational_data'
    __table_args__ = (
        Index('order_id', 'order_id', unique=True),
        Index('order_key', 'order_key')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    created_via: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    woocommerce_version: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    prices_include_tax: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    coupon_usages_are_counted: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    download_permission_granted: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    cart_hash: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    new_order_email_sent: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    order_key: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    order_stock_reduced: Mapped[Optional[int]] = mapped_column(TINYINT(1))
    date_paid_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_completed_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    shipping_tax_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    shipping_total_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    discount_tax_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    discount_total_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    recorded_sales: Mapped[Optional[int]] = mapped_column(TINYINT(1))


class WpWcOrderProductLookup(Base):
    __tablename__ = 'wp_wc_order_product_lookup'
    __table_args__ = (
        Index('customer_id', 'customer_id'),
        Index('date_created', 'date_created'),
        Index('order_id', 'order_id'),
        Index('product_id', 'product_id')
    )

    order_item_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_id: Mapped[int] = mapped_column(BIGINT)
    product_id: Mapped[int] = mapped_column(BIGINT)
    variation_id: Mapped[int] = mapped_column(BIGINT)
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    product_qty: Mapped[int] = mapped_column(Integer)
    product_net_revenue: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    product_gross_revenue: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    coupon_amount: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    tax_amount: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    shipping_amount: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    shipping_tax_amount: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    customer_id: Mapped[Optional[int]] = mapped_column(BIGINT)


class WpWcOrderStats(Base):
    __tablename__ = 'wp_wc_order_stats'
    __table_args__ = (
        Index('customer_id', 'customer_id'),
        Index('date_created', 'date_created'),
        Index('status', 'status')
    )

    order_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    parent_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_created_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    num_items_sold: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    total_sales: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    tax_total: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    shipping_total: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    net_total: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    status: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    customer_id: Mapped[int] = mapped_column(BIGINT)
    date_paid: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_completed: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    returning_customer: Mapped[Optional[int]] = mapped_column(TINYINT(1))


class WpWcOrderTaxLookup(Base):
    __tablename__ = 'wp_wc_order_tax_lookup'
    __table_args__ = (
        Index('date_created', 'date_created'),
        Index('tax_rate_id', 'tax_rate_id')
    )

    order_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    tax_rate_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    shipping_tax: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    order_tax: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    total_tax: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))


class WpWcOrders(Base):
    __tablename__ = 'wp_wc_orders'
    __table_args__ = (
        Index('billing_email', 'billing_email'),
        Index('customer_id_billing_email', 'customer_id', 'billing_email'),
        Index('date_created', 'date_created_gmt'),
        Index('date_updated', 'date_updated_gmt'),
        Index('parent_order_id', 'parent_order_id'),
        Index('status', 'status'),
        Index('type_status_date', 'type', 'status', 'date_created_gmt')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    status: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    currency: Mapped[Optional[str]] = mapped_column(String(10, 'utf8mb4_unicode_520_ci'))
    type: Mapped[Optional[str]] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    tax_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    total_amount: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(26, 8))
    customer_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    billing_email: Mapped[Optional[str]] = mapped_column(String(320, 'utf8mb4_unicode_520_ci'))
    date_created_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    date_updated_gmt: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)
    parent_order_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    payment_method: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    payment_method_title: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    transaction_id: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    ip_address: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'))
    user_agent: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    customer_note: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpWcOrdersMeta(Base):
    __tablename__ = 'wp_wc_orders_meta'
    __table_args__ = (
        Index('meta_key_value', 'meta_key', 'meta_value'),
        Index('order_id_meta_key_meta_value', 'order_id', 'meta_key', 'meta_value')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpWcProductAttributesLookup(Base):
    __tablename__ = 'wp_wc_product_attributes_lookup'
    __table_args__ = (
        Index('is_variation_attribute_term_id', 'is_variation_attribute', 'term_id'),
    )

    product_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_or_parent_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    taxonomy: Mapped[str] = mapped_column(String(32, 'utf8mb4_unicode_520_ci'), primary_key=True)
    term_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    is_variation_attribute: Mapped[int] = mapped_column(TINYINT(1))
    in_stock: Mapped[int] = mapped_column(TINYINT(1))


class WpWcProductDownloadDirectories(Base):
    __tablename__ = 'wp_wc_product_download_directories'
    __table_args__ = (
        Index('url', 'url'),
    )

    url_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    url: Mapped[str] = mapped_column(String(256, 'utf8mb4_unicode_520_ci'))
    enabled: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))


class WpWcProductMetaLookup(Base):
    __tablename__ = 'wp_wc_product_meta_lookup'
    __table_args__ = (
        Index('downloadable', 'downloadable'),
        Index('min_max_price', 'min_price', 'max_price'),
        Index('onsale', 'onsale'),
        Index('stock_quantity', 'stock_quantity'),
        Index('stock_status', 'stock_status'),
        Index('virtual', 'virtual')
    )

    product_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sku: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    virtual: Mapped[Optional[int]] = mapped_column(TINYINT(1), server_default=text("'0'"))
    downloadable: Mapped[Optional[int]] = mapped_column(TINYINT(1), server_default=text("'0'"))
    min_price: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(19, 4))
    max_price: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(19, 4))
    onsale: Mapped[Optional[int]] = mapped_column(TINYINT(1), server_default=text("'0'"))
    stock_quantity: Mapped[Optional[float]] = mapped_column(Double(asdecimal=False))
    stock_status: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("'instock'"))
    rating_count: Mapped[Optional[int]] = mapped_column(BigInteger, server_default=text("'0'"))
    average_rating: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(3, 2), server_default=text("'0.00'"))
    total_sales: Mapped[Optional[int]] = mapped_column(BigInteger, server_default=text("'0'"))
    tax_status: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("'taxable'"))
    tax_class: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpWcRateLimits(Base):
    __tablename__ = 'wp_wc_rate_limits'
    __table_args__ = (
        Index('rate_limit_key', 'rate_limit_key', unique=True),
    )

    rate_limit_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    rate_limit_key: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    rate_limit_expiry: Mapped[int] = mapped_column(BIGINT)
    rate_limit_remaining: Mapped[int] = mapped_column(SmallInteger, server_default=text("'0'"))


class WpWcReservedStock(Base):
    __tablename__ = 'wp_wc_reserved_stock'

    order_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stock_quantity: Mapped[float] = mapped_column(Double(asdecimal=False), server_default=text("'0'"))
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    expires: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))


class WpWcTaxRateClasses(Base):
    __tablename__ = 'wp_wc_tax_rate_classes'
    __table_args__ = (
        Index('slug', 'slug', unique=True),
    )

    tax_rate_class_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    slug: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpWcWebhooks(Base):
    __tablename__ = 'wp_wc_webhooks'
    __table_args__ = (
        Index('user_id', 'user_id'),
    )

    webhook_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    status: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    name: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    user_id: Mapped[int] = mapped_column(BIGINT)
    delivery_url: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    secret: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    topic: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    date_created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_created_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_modified: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    date_modified_gmt: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    api_version: Mapped[int] = mapped_column(SmallInteger)
    failure_count: Mapped[int] = mapped_column(SmallInteger, server_default=text("'0'"))
    pending_delivery: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))


class WpWfauditevents(Base):
    __tablename__ = 'wp_wfauditevents'

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    type: Mapped[str] = mapped_column(String(255), server_default=text("''"))
    data: Mapped[str] = mapped_column(Text)
    event_time: Mapped[decimal.Decimal] = mapped_column(DOUBLE(14, 4))
    request_id: Mapped[int] = mapped_column(BIGINT)
    state: Mapped[str] = mapped_column(Enum('new', 'sending', 'sent'), server_default=text("'new'"))
    state_timestamp: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP'))


class WpWfblockediplog(Base):
    __tablename__ = 'wp_wfblockediplog'

    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    countryCode: Mapped[str] = mapped_column(String(2))
    blockCount: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    unixday: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    blockType: Mapped[str] = mapped_column(String(50), primary_key=True, server_default=text("'generic'"))


class WpWfblocks7(Base):
    __tablename__ = 'wp_wfblocks7'
    __table_args__ = (
        Index('IP', 'IP'),
        Index('expiration', 'expiration'),
        Index('type', 'type')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    type: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    IP: Mapped[bytes] = mapped_column(BINARY(16), server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    blockedTime: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(255))
    expiration: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    lastAttempt: Mapped[Optional[int]] = mapped_column(INTEGER, server_default=text("'0'"))
    blockedHits: Mapped[Optional[int]] = mapped_column(INTEGER, server_default=text("'0'"))
    parameters: Mapped[Optional[str]] = mapped_column(Text)


class WpWfconfig(Base):
    __tablename__ = 'wp_wfconfig'

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    autoload: Mapped[str] = mapped_column(Enum('no', 'yes'), server_default=text("'yes'"))
    val: Mapped[Optional[bytes]] = mapped_column(LONGBLOB)


class WpWfcrawlers(Base):
    __tablename__ = 'wp_wfcrawlers'

    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    patternSig: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True)
    status: Mapped[str] = mapped_column(CHAR(8))
    lastUpdate: Mapped[int] = mapped_column(INTEGER)
    PTR: Mapped[Optional[str]] = mapped_column(String(255), server_default=text("''"))


class WpWffilechanges(Base):
    __tablename__ = 'wp_wffilechanges'

    filenameHash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    file: Mapped[str] = mapped_column(String(1000))
    md5: Mapped[str] = mapped_column(CHAR(32))


class WpWffilemods(Base):
    __tablename__ = 'wp_wffilemods'

    filenameMD5: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True)
    filename: Mapped[str] = mapped_column(String(1000))
    real_path: Mapped[str] = mapped_column(Text)
    knownFile: Mapped[int] = mapped_column(TINYINT)
    oldMD5: Mapped[bytes] = mapped_column(BINARY(16), server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    newMD5: Mapped[bytes] = mapped_column(BINARY(16))
    SHAC: Mapped[bytes] = mapped_column(BINARY(32), server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    stoppedOnSignature: Mapped[str] = mapped_column(String(255), server_default=text("''"))
    stoppedOnPosition: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    isSafeFile: Mapped[str] = mapped_column(String(1), server_default=text("'?'"))


class WpWfhits(Base):
    __tablename__ = 'wp_wfhits'
    __table_args__ = (
        Index('attackLogTime', 'attackLogTime'),
        Index('k1', 'ctime'),
        Index('k2', 'IP', 'ctime')
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    attackLogTime: Mapped[decimal.Decimal] = mapped_column(DOUBLE(17, 6))
    ctime: Mapped[decimal.Decimal] = mapped_column(DOUBLE(17, 6))
    statusCode: Mapped[int] = mapped_column(Integer, server_default=text("'200'"))
    isGoogle: Mapped[int] = mapped_column(TINYINT)
    userID: Mapped[int] = mapped_column(INTEGER)
    newVisit: Mapped[int] = mapped_column(TINYINT)
    action: Mapped[str] = mapped_column(String(64), server_default=text("''"))
    IP: Mapped[Optional[bytes]] = mapped_column(BINARY(16))
    jsRun: Mapped[Optional[int]] = mapped_column(TINYINT, server_default=text("'0'"))
    URL: Mapped[Optional[str]] = mapped_column(Text)
    referer: Mapped[Optional[str]] = mapped_column(Text)
    UA: Mapped[Optional[str]] = mapped_column(Text)
    actionDescription: Mapped[Optional[str]] = mapped_column(Text)
    actionData: Mapped[Optional[str]] = mapped_column(Text)


class WpWfhoover(Base):
    __tablename__ = 'wp_wfhoover'
    __table_args__ = (
        Index('k2', 'hostKey'),
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    owner: Mapped[Optional[str]] = mapped_column(Text)
    host: Mapped[Optional[str]] = mapped_column(Text)
    path: Mapped[Optional[str]] = mapped_column(Text)
    hostKey: Mapped[Optional[bytes]] = mapped_column(VARBINARY(124))


class WpWfissues(Base):
    __tablename__ = 'wp_wfissues'
    __table_args__ = (
        Index('ignoreC', 'ignoreC'),
        Index('ignoreP', 'ignoreP'),
        Index('lastUpdated', 'lastUpdated'),
        Index('status', 'status')
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    time: Mapped[int] = mapped_column(INTEGER)
    lastUpdated: Mapped[int] = mapped_column(INTEGER)
    status: Mapped[str] = mapped_column(String(10))
    type: Mapped[str] = mapped_column(String(20))
    severity: Mapped[int] = mapped_column(TINYINT)
    ignoreP: Mapped[str] = mapped_column(CHAR(32))
    ignoreC: Mapped[str] = mapped_column(CHAR(32))
    shortMsg: Mapped[str] = mapped_column(String(255))
    longMsg: Mapped[Optional[str]] = mapped_column(Text)
    data: Mapped[Optional[str]] = mapped_column(Text)


class WpWfknownfilelist(Base):
    __tablename__ = 'wp_wfknownfilelist'

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    path: Mapped[str] = mapped_column(Text)
    wordpress_path: Mapped[str] = mapped_column(Text)


class WpWflivetraffichuman(Base):
    __tablename__ = 'wp_wflivetraffichuman'
    __table_args__ = (
        Index('expiration', 'expiration'),
    )

    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    identifier: Mapped[bytes] = mapped_column(BINARY(32), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    expiration: Mapped[int] = mapped_column(INTEGER)


class WpWflocs(Base):
    __tablename__ = 'wp_wflocs'

    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    ctime: Mapped[int] = mapped_column(INTEGER)
    failed: Mapped[int] = mapped_column(TINYINT)
    city: Mapped[Optional[str]] = mapped_column(String(255), server_default=text("''"))
    region: Mapped[Optional[str]] = mapped_column(String(255), server_default=text("''"))
    countryName: Mapped[Optional[str]] = mapped_column(String(255), server_default=text("''"))
    countryCode: Mapped[Optional[str]] = mapped_column(CHAR(2), server_default=text("''"))
    lat: Mapped[Optional[float]] = mapped_column(FLOAT(10, 7), server_default=text("'0.0000000'"))
    lon: Mapped[Optional[float]] = mapped_column(FLOAT(10, 7), server_default=text("'0.0000000'"))


class WpWflogins(Base):
    __tablename__ = 'wp_wflogins'
    __table_args__ = (
        Index('hitID', 'hitID'),
        Index('k1', 'IP', 'fail')
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    ctime: Mapped[decimal.Decimal] = mapped_column(DOUBLE(17, 6))
    fail: Mapped[int] = mapped_column(TINYINT)
    action: Mapped[str] = mapped_column(String(40))
    username: Mapped[str] = mapped_column(String(255))
    userID: Mapped[int] = mapped_column(INTEGER)
    hitID: Mapped[Optional[int]] = mapped_column(Integer)
    IP: Mapped[Optional[bytes]] = mapped_column(BINARY(16))
    UA: Mapped[Optional[str]] = mapped_column(Text)


class WpWfls2faSecrets(Base):
    __tablename__ = 'wp_wfls_2fa_secrets'
    __table_args__ = (
        Index('user_id', 'user_id'),
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT)
    secret: Mapped[bytes] = mapped_column(TINYBLOB)
    recovery: Mapped[bytes] = mapped_column(LargeBinary)
    ctime: Mapped[int] = mapped_column(INTEGER)
    vtime: Mapped[int] = mapped_column(INTEGER)
    mode: Mapped[str] = mapped_column(Enum('authenticator'), server_default=text("'authenticator'"))


class WpWflsRoleCounts(Base):
    __tablename__ = 'wp_wfls_role_counts'

    serialized_roles: Mapped[bytes] = mapped_column(VARBINARY(255), primary_key=True)
    two_factor_inactive: Mapped[int] = mapped_column(TINYINT(1), primary_key=True)
    user_count: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))


class WpWflsSettings(Base):
    __tablename__ = 'wp_wfls_settings'

    name: Mapped[str] = mapped_column(String(191), primary_key=True, server_default=text("''"))
    autoload: Mapped[str] = mapped_column(Enum('no', 'yes'), server_default=text("'yes'"))
    value: Mapped[Optional[bytes]] = mapped_column(LONGBLOB)


class WpWfnotifications(Base):
    __tablename__ = 'wp_wfnotifications'

    id: Mapped[str] = mapped_column(String(32), primary_key=True, server_default=text("''"))
    new: Mapped[int] = mapped_column(TINYINT, server_default=text("'1'"))
    category: Mapped[str] = mapped_column(String(255))
    priority: Mapped[int] = mapped_column(Integer, server_default=text("'1000'"))
    ctime: Mapped[int] = mapped_column(INTEGER)
    html: Mapped[str] = mapped_column(Text)
    links: Mapped[str] = mapped_column(Text)


class WpWfpendingissues(Base):
    __tablename__ = 'wp_wfpendingissues'
    __table_args__ = (
        Index('ignoreC', 'ignoreC'),
        Index('ignoreP', 'ignoreP'),
        Index('lastUpdated', 'lastUpdated'),
        Index('status', 'status')
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    time: Mapped[int] = mapped_column(INTEGER)
    lastUpdated: Mapped[int] = mapped_column(INTEGER)
    status: Mapped[str] = mapped_column(String(10))
    type: Mapped[str] = mapped_column(String(20))
    severity: Mapped[int] = mapped_column(TINYINT)
    ignoreP: Mapped[str] = mapped_column(CHAR(32))
    ignoreC: Mapped[str] = mapped_column(CHAR(32))
    shortMsg: Mapped[str] = mapped_column(String(255))
    longMsg: Mapped[Optional[str]] = mapped_column(Text)
    data: Mapped[Optional[str]] = mapped_column(Text)


class WpWfreversecache(Base):
    __tablename__ = 'wp_wfreversecache'

    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    host: Mapped[str] = mapped_column(String(255))
    lastUpdate: Mapped[int] = mapped_column(INTEGER)


class WpWfsecurityevents(Base):
    __tablename__ = 'wp_wfsecurityevents'

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    type: Mapped[str] = mapped_column(String(255), server_default=text("''"))
    data: Mapped[str] = mapped_column(Text)
    event_time: Mapped[decimal.Decimal] = mapped_column(DOUBLE(14, 4))
    state: Mapped[str] = mapped_column(Enum('new', 'sending', 'sent'), server_default=text("'new'"))
    state_timestamp: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP'))


class WpWfsnipcache(Base):
    __tablename__ = 'wp_wfsnipcache'
    __table_args__ = (
        Index('IP', 'IP'),
        Index('expiration', 'expiration'),
        Index('type', 'type')
    )

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    IP: Mapped[str] = mapped_column(String(45), server_default=text("''"))
    expiration: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    body: Mapped[str] = mapped_column(String(255), server_default=text("''"))
    count: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))
    type: Mapped[int] = mapped_column(INTEGER, server_default=text("'0'"))


class WpWfstatus(Base):
    __tablename__ = 'wp_wfstatus'
    __table_args__ = (
        Index('k1', 'ctime'),
        Index('k2', 'type')
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    ctime: Mapped[decimal.Decimal] = mapped_column(DOUBLE(17, 6))
    level: Mapped[int] = mapped_column(TINYINT)
    type: Mapped[str] = mapped_column(CHAR(5))
    msg: Mapped[str] = mapped_column(String(1000))


class WpWftrafficrates(Base):
    __tablename__ = 'wp_wftrafficrates'

    eMin: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    IP: Mapped[bytes] = mapped_column(BINARY(16), primary_key=True, server_default=text("'\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0\\0'"))
    hitType: Mapped[str] = mapped_column(Enum('hit', '404'), primary_key=True, server_default=text("'hit'"))
    hits: Mapped[int] = mapped_column(INTEGER)


class WpWfwaffailures(Base):
    __tablename__ = 'wp_wfwaffailures'

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    throwable: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    rule_id: Mapped[Optional[int]] = mapped_column(INTEGER)


class WpWoocommerceApiKeys(Base):
    __tablename__ = 'wp_woocommerce_api_keys'
    __table_args__ = (
        Index('consumer_key', 'consumer_key'),
        Index('consumer_secret', 'consumer_secret')
    )

    key_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT)
    permissions: Mapped[str] = mapped_column(String(10, 'utf8mb4_unicode_520_ci'))
    consumer_key: Mapped[str] = mapped_column(CHAR(64, 'utf8mb4_unicode_520_ci'))
    consumer_secret: Mapped[str] = mapped_column(CHAR(43, 'utf8mb4_unicode_520_ci'))
    truncated_key: Mapped[str] = mapped_column(CHAR(7, 'utf8mb4_unicode_520_ci'))
    description: Mapped[Optional[str]] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    nonces: Mapped[Optional[str]] = mapped_column(LONGTEXT)
    last_access: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpWoocommerceAttributeTaxonomies(Base):
    __tablename__ = 'wp_woocommerce_attribute_taxonomies'
    __table_args__ = (
        Index('attribute_name', 'attribute_name'),
    )

    attribute_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    attribute_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    attribute_type: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    attribute_orderby: Mapped[str] = mapped_column(String(20, 'utf8mb4_unicode_520_ci'))
    attribute_public: Mapped[int] = mapped_column(Integer, server_default=text("'1'"))
    attribute_label: Mapped[Optional[str]] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))


class WpWoocommerceDownloadableProductPermissions(Base):
    __tablename__ = 'wp_woocommerce_downloadable_product_permissions'
    __table_args__ = (
        Index('download_order_key_product', 'product_id', 'order_id', 'order_key', 'download_id'),
        Index('download_order_product', 'download_id', 'order_id', 'product_id'),
        Index('order_id', 'order_id'),
        Index('user_order_remaining_expires', 'user_id', 'order_id', 'downloads_remaining', 'access_expires')
    )

    permission_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    download_id: Mapped[str] = mapped_column(String(36, 'utf8mb4_unicode_520_ci'))
    product_id: Mapped[int] = mapped_column(BIGINT)
    order_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    order_key: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    user_email: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    access_granted: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    download_count: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    user_id: Mapped[Optional[int]] = mapped_column(BIGINT)
    downloads_remaining: Mapped[Optional[str]] = mapped_column(String(9, 'utf8mb4_unicode_520_ci'))
    access_expires: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)


class WpWoocommerceLog(Base):
    __tablename__ = 'wp_woocommerce_log'
    __table_args__ = (
        Index('level', 'level'),
    )

    log_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime)
    level: Mapped[int] = mapped_column(SmallInteger)
    source: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    message: Mapped[str] = mapped_column(LONGTEXT)
    context: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpWoocommerceOrderItemmeta(Base):
    __tablename__ = 'wp_woocommerce_order_itemmeta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('order_item_id', 'order_item_id')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_item_id: Mapped[int] = mapped_column(BIGINT)
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpWoocommerceOrderItems(Base):
    __tablename__ = 'wp_woocommerce_order_items'
    __table_args__ = (
        Index('order_id', 'order_id'),
    )

    order_item_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_item_name: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    order_item_type: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    order_id: Mapped[int] = mapped_column(BIGINT)


class WpWoocommercePaymentTokenmeta(Base):
    __tablename__ = 'wp_woocommerce_payment_tokenmeta'
    __table_args__ = (
        Index('meta_key', 'meta_key'),
        Index('payment_token_id', 'payment_token_id')
    )

    meta_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    payment_token_id: Mapped[int] = mapped_column(BIGINT)
    meta_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    meta_value: Mapped[Optional[str]] = mapped_column(LONGTEXT)


class WpWoocommercePaymentTokens(Base):
    __tablename__ = 'wp_woocommerce_payment_tokens'
    __table_args__ = (
        Index('user_id', 'user_id'),
    )

    token_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    gateway_id: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    token: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    user_id: Mapped[int] = mapped_column(BIGINT, server_default=text("'0'"))
    type: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    is_default: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))


class WpWoocommerceSessions(Base):
    __tablename__ = 'wp_woocommerce_sessions'
    __table_args__ = (
        Index('session_key', 'session_key', unique=True),
    )

    session_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    session_key: Mapped[str] = mapped_column(CHAR(32, 'utf8mb4_unicode_520_ci'))
    session_value: Mapped[str] = mapped_column(LONGTEXT)
    session_expiry: Mapped[int] = mapped_column(BIGINT)


class WpWoocommerceShippingZoneLocations(Base):
    __tablename__ = 'wp_woocommerce_shipping_zone_locations'
    __table_args__ = (
        Index('location_id', 'location_id'),
        Index('location_type_code', 'location_type', 'location_code')
    )

    location_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    zone_id: Mapped[int] = mapped_column(BIGINT)
    location_code: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    location_type: Mapped[str] = mapped_column(String(40, 'utf8mb4_unicode_520_ci'))


class WpWoocommerceShippingZoneMethods(Base):
    __tablename__ = 'wp_woocommerce_shipping_zone_methods'

    zone_id: Mapped[int] = mapped_column(BIGINT)
    instance_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    method_id: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    method_order: Mapped[int] = mapped_column(BIGINT)
    is_enabled: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))


class WpWoocommerceShippingZones(Base):
    __tablename__ = 'wp_woocommerce_shipping_zones'

    zone_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    zone_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    zone_order: Mapped[int] = mapped_column(BIGINT)


class WpWoocommerceTaxRateLocations(Base):
    __tablename__ = 'wp_woocommerce_tax_rate_locations'
    __table_args__ = (
        Index('location_type_code', 'location_type', 'location_code'),
        Index('tax_rate_id', 'tax_rate_id')
    )

    location_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    location_code: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'))
    tax_rate_id: Mapped[int] = mapped_column(BIGINT)
    location_type: Mapped[str] = mapped_column(String(40, 'utf8mb4_unicode_520_ci'))


class WpWoocommerceTaxRates(Base):
    __tablename__ = 'wp_woocommerce_tax_rates'
    __table_args__ = (
        Index('tax_rate_class', 'tax_rate_class'),
        Index('tax_rate_country', 'tax_rate_country'),
        Index('tax_rate_priority', 'tax_rate_priority'),
        Index('tax_rate_state', 'tax_rate_state')
    )

    tax_rate_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    tax_rate_country: Mapped[str] = mapped_column(String(2, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    tax_rate_state: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    tax_rate: Mapped[str] = mapped_column(String(8, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    tax_rate_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    tax_rate_priority: Mapped[int] = mapped_column(BIGINT)
    tax_rate_compound: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    tax_rate_shipping: Mapped[int] = mapped_column(Integer, server_default=text("'1'"))
    tax_rate_order: Mapped[int] = mapped_column(BIGINT)
    tax_rate_class: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))


class WpWpcAccesslocks(Base):
    __tablename__ = 'wp_wpc_accesslocks'

    accesslock_ID: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    accesslock_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    release_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    accesslock_IP: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'), server_default=text("''"))
    unlocked: Mapped[int] = mapped_column(SmallInteger, server_default=text("'0'"))
    reason: Mapped[Optional[str]] = mapped_column(String(200, 'utf8mb4_general_ci'))


class WpWpcLoginFails(Base):
    __tablename__ = 'wp_wpc_login_fails'

    login_attempt_ID: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    login_attempt_date: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text("'0000-00-00 00:00:00'"))
    login_attempt_IP: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'), server_default=text("''"))
    failed_user: Mapped[str] = mapped_column(String(200, 'utf8mb4_general_ci'), server_default=text("''"))
    failed_pass: Mapped[str] = mapped_column(String(200, 'utf8mb4_general_ci'), server_default=text("''"))
    reason: Mapped[Optional[str]] = mapped_column(String(200, 'utf8mb4_general_ci'))


class WpWpmailsmtpDebugEvents(Base):
    __tablename__ = 'wp_wpmailsmtp_debug_events'

    id: Mapped[int] = mapped_column(INTEGER, primary_key=True)
    event_type: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    content: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    initiator: Mapped[Optional[str]] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))


class WpWpmailsmtpTasksMeta(Base):
    __tablename__ = 'wp_wpmailsmtp_tasks_meta'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    action: Mapped[str] = mapped_column(String(255, 'utf8mb4_unicode_520_ci'))
    data: Mapped[str] = mapped_column(LONGTEXT)
    date: Mapped[datetime.datetime] = mapped_column(DateTime)


class WpYithWcwl(Base):
    __tablename__ = 'wp_yith_wcwl'
    __table_args__ = (
        Index('prod_id', 'prod_id'),
    )

    ID: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    prod_id: Mapped[int] = mapped_column(BigInteger)
    quantity: Mapped[int] = mapped_column(Integer)
    dateadded: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    on_sale: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    wishlist_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    position: Mapped[Optional[int]] = mapped_column(Integer, server_default=text("'0'"))
    original_price: Mapped[Optional[decimal.Decimal]] = mapped_column(DECIMAL(9, 3))
    original_currency: Mapped[Optional[str]] = mapped_column(CHAR(3))


class WpYithWcwlLists(Base):
    __tablename__ = 'wp_yith_wcwl_lists'
    __table_args__ = (
        Index('wishlist_slug', 'wishlist_slug'),
        Index('wishlist_token', 'wishlist_token', unique=True)
    )

    ID: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    wishlist_slug: Mapped[str] = mapped_column(String(200))
    wishlist_token: Mapped[str] = mapped_column(String(64))
    wishlist_privacy: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    is_default: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    dateadded: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    session_id: Mapped[Optional[str]] = mapped_column(String(255))
    wishlist_name: Mapped[Optional[str]] = mapped_column(Text)
    expiration: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP)


class Calendar(Base):
    __tablename__ = 'calendar'
    __table_args__ = (
        ForeignKeyConstraint(['event_type_id'], ['event_types.id'], name='calendar_ibfk_1'),
        Index('event_type_id', 'event_type_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500, 'utf8mb4_general_ci'))
    start: Mapped[datetime.datetime] = mapped_column(DateTime)
    end: Mapped[datetime.datetime] = mapped_column(DateTime)
    days: Mapped[float] = mapped_column(Double(asdecimal=False))
    status: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))
    added_by: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    user_sub: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    site: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    notes: Mapped[Optional[str]] = mapped_column(String(500, 'utf8mb4_general_ci'), server_default=text("''"))
    metadata_: Mapped[Optional[dict]] = mapped_column('metadata', JSON(none_as_null=True))

    event_type: Mapped['EventTypes'] = relationship('EventTypes', back_populates='calendar')


class DashboardSiteRoutes(Base):
    __tablename__ = 'dashboard_site_routes'
    __table_args__ = (
        ForeignKeyConstraint(['route_id'], ['dashboard_routes.id'], name='dashboard_site_routes_ibfk_2'),
        ForeignKeyConstraint(['site_id'], ['dashboard_sites.id'], name='dashboard_site_routes_ibfk_1'),
        Index('route_id', 'route_id'),
        Index('site_id', 'site_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(Integer)
    route_id: Mapped[int] = mapped_column(Integer)

    route: Mapped['DashboardRoutes'] = relationship('DashboardRoutes', back_populates='dashboard_site_routes')
    site: Mapped['DashboardSites'] = relationship('DashboardSites', back_populates='dashboard_site_routes')


class DashboardUsers(Base):
    """Replaced by DashboardUsersV2. Nothing reads this any more."""

    __tablename__ = 'dashboard_users'
    __table_args__ = (
        ForeignKeyConstraint(['site_id'], ['dashboard_sites.id'], name='dashboard_users_ibfk_1'),
        Index('site_id', 'site_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(Integer)
    sub: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))
    active: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'1'"))

    site: Mapped['DashboardSites'] = relationship('DashboardSites', back_populates='dashboard_users')


class DashboardUsersV2(Base):
    """Dashboard staff, one row per person. Their sites are in dashboard_user_sites_v2."""

    __tablename__ = 'dashboard_users_v2'
    __table_args__ = (
        Index('dashboard_users_v2_sub', 'sub', unique=True),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sub: Mapped[str] = mapped_column(String(100))  # Cognito user id
    full_name: Mapped[Optional[str]] = mapped_column(String(100))
    al_entitlement: Mapped[decimal.Decimal] = mapped_column(DECIMAL(5, 2), server_default=text('25.00'))  # annual leave, days per year
    active: Mapped[bool] = mapped_column(Boolean, server_default=text('1'))

    sites: Mapped[List['DashboardSites']] = relationship(
        'DashboardSites', secondary='dashboard_user_sites_v2', back_populates='users_v2'
    )


class DashboardUserSitesV2(Base):
    """Which sites each dashboard user belongs to."""

    __tablename__ = 'dashboard_user_sites_v2'
    __table_args__ = (
        ForeignKeyConstraint(['user_id'], ['dashboard_users_v2.id'], ondelete='CASCADE', name='dashboard_user_sites_v2_user'),
        ForeignKeyConstraint(['site_id'], ['dashboard_sites.id'], name='dashboard_user_sites_v2_site'),
        Index('dashboard_user_sites_v2_site_id', 'site_id'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    site_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)


class Messages(Base):
    __tablename__ = 'messages'
    __table_args__ = (
        ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE', name='messages_ibfk_1'),
        Index('conversation_id', 'conversation_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'), server_default=text("'text'"))
    message: Mapped[str] = mapped_column(Text(collation='utf8mb4_general_ci'))
    wamid: Mapped[Optional[str]] = mapped_column(String(455, 'utf8mb4_general_ci'))
    metadata_: Mapped[Optional[dict]] = mapped_column('metadata', JSON(none_as_null=True))
    is_me: Mapped[Optional[int]] = mapped_column(TINYINT(1), server_default=text("'0'"))
    status: Mapped[Optional[str]] = mapped_column(String(455, 'utf8mb4_general_ci'))
    sns_message_id: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_general_ci'))
    update_timestamp: Mapped[Optional[int]] = mapped_column(Integer)
    created: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))

    conversation: Mapped['Conversations'] = relationship('Conversations', back_populates='messages')


class TranscriptionJobs(Base):
    """One Amazon Transcribe job per voicemail, made on request. See migrations/2026-12-14_create_transcription_jobs.sql."""

    __tablename__ = 'transcription_jobs'
    __table_args__ = (
        ForeignKeyConstraint(['voicemail_id'], ['voicemails.id'], ondelete='CASCADE', name='transcription_jobs_voicemail'),
        Index('transcription_jobs_voicemail', 'voicemail_id', unique=True),
        Index('transcription_jobs_name', 'transcribe_job_name', unique=True),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    voicemail_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20, 'utf8mb4_general_ci'), server_default=text("'queued'"))  # queued, processing, complete, failed
    transcribe_job_name: Mapped[str] = mapped_column(String(200, 'utf8mb4_general_ci'))
    output_key: Mapped[str] = mapped_column(String(255, 'utf8mb4_general_ci'))  # Transcribe's output file in the transcripts bucket
    requested_by: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))  # Cognito sub of the login that asked
    error: Mapped[Optional[str]] = mapped_column(String(500, 'utf8mb4_general_ci'))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))  # UTC
    updated: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))  # UTC
    completed: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)  # UTC


class PdfJobs(Base):
    """One printable PDF of a voicemail, made by lambda_fns/voicemail_pdf. See migrations/2026-12-15_create_pdf_jobs.sql."""

    __tablename__ = 'pdf_jobs'
    __table_args__ = (
        ForeignKeyConstraint(['voicemail_id'], ['voicemails.id'], ondelete='CASCADE', name='pdf_jobs_voicemail'),
        Index('pdf_jobs_voicemail', 'voicemail_id'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    voicemail_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20, 'utf8mb4_general_ci'), server_default=text("'processing'"))  # processing, complete, failed
    output_key: Mapped[Optional[str]] = mapped_column(String(255, 'utf8mb4_general_ci'))  # the PDF in the transcripts bucket
    requested_by: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))  # Cognito sub of the login that asked
    error: Mapped[Optional[str]] = mapped_column(String(500, 'utf8mb4_general_ci'))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))  # UTC
    completed: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime)  # UTC


class VoicemailNotes(Base):
    """Staff notes on a voicemail, any number each. See migrations/2026-12-14_create_voicemail_notes.sql."""

    __tablename__ = 'voicemail_notes'
    __table_args__ = (
        ForeignKeyConstraint(['voicemail_id'], ['voicemails.id'], ondelete='CASCADE', name='voicemail_notes_voicemail'),
        Index('voicemail_notes_voicemail_time', 'voicemail_id', 'timestamp'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_general_ci'},
    )

    MAX_LENGTH = 1000

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    voicemail_id: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(String(MAX_LENGTH, 'utf8mb4_general_ci'))
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))  # UTC
    author: Mapped[str] = mapped_column(String(100, 'utf8mb4_general_ci'))  # Cognito sub of the writer


class VoicemailInboxes(Base):
    __tablename__ = 'voicemail_inboxes'
    __table_args__ = (
        ForeignKeyConstraint(['site_id'], ['dashboard_sites.id'], name='voicemail_inboxes_ibfk_1'),
        Index('site_id', 'site_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(Integer)
    extension: Mapped[int] = mapped_column(Integer)
    name: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    s3_prefix: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))

    site: Mapped['DashboardSites'] = relationship('DashboardSites', back_populates='voicemail_inboxes')
    voicemails: Mapped[List['Voicemails']] = relationship('Voicemails', back_populates='inbox')


class Voicemails(Base):
    __tablename__ = 'voicemails'
    __table_args__ = (
        ForeignKeyConstraint(['inbox_id'], ['voicemail_inboxes.id'], name='voicemails_ibfk_1'),
        Index('inbox_id', 'inbox_id')
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inbox_id: Mapped[int] = mapped_column(Integer)
    read: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    number: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    filename: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    presigned_url: Mapped[Optional[str]] = mapped_column(String(5000, 'utf8mb4_general_ci'))
    expiry: Mapped[Optional[int]] = mapped_column(Integer)

    inbox: Mapped['VoicemailInboxes'] = relationship('VoicemailInboxes', back_populates='voicemails')
