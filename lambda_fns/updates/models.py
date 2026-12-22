"""
SQLAlchemy models for the tables this Lambda uses: ContactForms, Conversations, PrescriptionCollections, PrescriptionSignups, Voicemails, WpFormEntries, WpWcOrders, WpWcOrderAddresses, WpWoocommerceOrderItems, WpWoocommerceOrderItemmeta, WpWcProductMetaLookup.

Copied from the API's database/models.py (the full schema, generated from the live database)
because this Lambda is built from its own folder and can't import that package.
Relationships and foreign keys are left out. Keep these in step if the schema changes.

JSON `metadata` columns are mapped as `metadata_`: pass and receive dicts, None is SQL NULL.
"""
from typing import List, Optional

from sqlalchemy import BINARY, BigInteger, Boolean, CHAR, DECIMAL, Date, DateTime, Double, Enum, Float, ForeignKeyConstraint, Index, Integer, JSON, LargeBinary, SmallInteger, String, TIMESTAMP, Text, Time, VARBINARY, text
from sqlalchemy.dialects.mysql import BIGINT, DOUBLE, FLOAT, INTEGER, LONGBLOB, LONGTEXT, MEDIUMINT, MEDIUMTEXT, SMALLINT, TINYBLOB, TINYINT, TINYTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
import datetime
import decimal

class Base(DeclarativeBase):
    pass


class ContactForms(Base):
    """Contact form submissions from the website. Only the columns this Lambda counts on."""

    __tablename__ = 'contact_forms'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seen: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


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


class Voicemails(Base):
    __tablename__ = 'voicemails'
    __table_args__ = (
        Index('inbox_id', 'inbox_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inbox_id: Mapped[int] = mapped_column(Integer)
    read: Mapped[int] = mapped_column(TINYINT(1), server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    number: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    filename: Mapped[Optional[str]] = mapped_column(String(100, 'utf8mb4_general_ci'))
    presigned_url: Mapped[Optional[str]] = mapped_column(String(5000, 'utf8mb4_general_ci'))
    expiry: Mapped[Optional[int]] = mapped_column(Integer)


class PrescriptionCollections(Base):
    """
    Patients coming in to collect a prescription, and when (UK local time). Only the columns this
    Lambda sends on. branch_name is 'lowdham' or 'calverton' (a CHECK in MySQL; a plain string here).
    """

    __tablename__ = 'prescription_collections'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_name: Mapped[str] = mapped_column(String(100))
    customer_name: Mapped[Optional[str]] = mapped_column(String(100))
    branch_name: Mapped[str] = mapped_column(String(20))
    patient_postcode: Mapped[str] = mapped_column(String(10))
    collection_date: Mapped[datetime.date] = mapped_column(Date)
    collection_time: Mapped[datetime.time] = mapped_column(Time)
    dt_created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class PrescriptionSignups(Base):
    """Repeat prescription sign-ups from the website. Only the columns this Lambda counts on."""

    __tablename__ = 'prescription_signups'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seen: Mapped[bool] = mapped_column(Boolean, server_default=text('0'))
    created: Mapped[datetime.datetime] = mapped_column(TIMESTAMP, server_default=text('CURRENT_TIMESTAMP'))


class WpFormEntries(Base):
    __tablename__ = 'wp_form_entries'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_name: Mapped[str] = mapped_column(String(1000, 'utf8mb4_general_ci'))
    file_path: Mapped[str] = mapped_column(String(1000, 'utf8mb4_general_ci'))
    viewed: Mapped[int] = mapped_column(TINYINT, server_default=text("'0'"))
    created: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    metadata_: Mapped[Optional[dict]] = mapped_column('metadata', JSON(none_as_null=True))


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


class WpWoocommerceOrderItems(Base):
    __tablename__ = 'wp_woocommerce_order_items'
    __table_args__ = (
        Index('order_id', 'order_id'),
    )

    order_item_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    order_item_name: Mapped[str] = mapped_column(Text(collation='utf8mb4_unicode_520_ci'))
    order_item_type: Mapped[str] = mapped_column(String(200, 'utf8mb4_unicode_520_ci'), server_default=text("''"))
    order_id: Mapped[int] = mapped_column(BIGINT)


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
