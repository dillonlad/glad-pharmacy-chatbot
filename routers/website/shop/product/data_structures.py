import decimal
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field

from database.models import StockStatus

MAX_PAGE_SIZE = 30


class ProductSort(str, Enum):
    NAME = "name"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    NEWEST = "newest"


class PriceOut(BaseModel):
    """
    What the customer pays, including VAT. price is the normal retail price; when a sale is on,
    discounted_price and discount_percent are set (the biggest discount if several sales apply).
    """

    price: decimal.Decimal
    discounted_price: Optional[decimal.Decimal] = None
    discount_percent: Optional[decimal.Decimal] = None


class ProductSummaryOut(PriceOut):
    """A product in a list: enough for a product card."""

    id: int
    name: str
    slug: str
    stock: StockStatus
    pharmacy_only: bool  # P medicine: the pharmacist checks the order before it is sent
    max_per_order: Optional[int]
    image_url: Optional[str]  # main image


class ProductPageOut(BaseModel):

    items: list[ProductSummaryOut]
    page: int
    page_size: int
    total: int  # products matching the filters, across all pages
    total_pages: int


class ImageOut(BaseModel):

    url: str
    alt_text: Optional[str]


class CategoryRefOut(BaseModel):

    name: str
    slug: str
    parent_slug: Optional[str]  # None for a department


class TagRefOut(BaseModel):

    name: str
    slug: str


class ProductOut(ProductSummaryOut):
    """One product with everything for its product page."""

    description: Optional[str]
    barcode: Optional[str]
    pipcode: Optional[str]
    images: list[ImageOut] = Field(description="All images, main image first")
    categories: list[CategoryRefOut]
    tags: list[TagRefOut]
