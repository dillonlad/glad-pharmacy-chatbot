"""
SQLAlchemy models for the tables this Lambda uses: Conversations, Messages.

Copied from the API's database/models.py (the full schema, generated from the live database)
because this Lambda is built from its own folder and can't import that package.
Relationships and foreign keys are left out. Keep these in step if the schema changes.

JSON `metadata` columns are mapped as `metadata_`: pass and receive dicts, None is SQL NULL.
"""
from typing import List, Optional

from sqlalchemy import BINARY, BigInteger, CHAR, DECIMAL, Date, DateTime, Double, Enum, Float, ForeignKeyConstraint, Index, Integer, JSON, LargeBinary, SmallInteger, String, TIMESTAMP, Text, VARBINARY, text
from sqlalchemy.dialects.mysql import BIGINT, DOUBLE, FLOAT, INTEGER, LONGBLOB, LONGTEXT, MEDIUMINT, MEDIUMTEXT, SMALLINT, TINYBLOB, TINYINT, TINYTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
import datetime
import decimal

class Base(DeclarativeBase):
    pass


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


class Messages(Base):
    __tablename__ = 'messages'
    __table_args__ = (
        Index('conversation_id', 'conversation_id'),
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
