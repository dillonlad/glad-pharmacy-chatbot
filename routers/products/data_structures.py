import datetime
import decimal
from typing import Literal, Optional

from pydantic import BaseModel

from database.models import StockStatus


class ProductCategoryOut(BaseModel):

    id: int
    name: str
    parent_name: Optional[str]  # None for a department


class ProductRowOut(BaseModel):
    """A product in the staff list. Prices include VAT."""

    id: int
    name: str
    barcode: Optional[str]  # the old WooCommerce shop called this the SKU
    pipcode: Optional[str]
    stock: StockStatus
    visible: bool  # False: hidden from the website
    demo: bool  # WooCommerce theme demo content, not a real product
    pharmacy_only: bool
    price: decimal.Decimal  # the normal retail price
    discount_percent: Optional[decimal.Decimal]  # set while a sale is running: the biggest one applies
    discounted_price: Optional[decimal.Decimal]
    image_url: Optional[str]
    categories: list[ProductCategoryOut]  # departments first


class ProductPageOut(BaseModel):

    page: int
    pages: int
    page_size: int
    total: int  # products matching the filters, on every page
    products: list[ProductRowOut]


class ProductStockIn(BaseModel):

    stock: Literal["IN_STOCK", "OUT_OF_STOCK"]


class ProductImageOut(BaseModel):

    url: str
    alt_text: Optional[str]


class ProductTagOut(BaseModel):

    name: str
    slug: str


class ProductSaleOut(BaseModel):

    id: int
    name: str
    discount: decimal.Decimal  # percent off
    start_date: datetime.datetime  # UTC
    end_date: datetime.datetime  # UTC
    running: bool


class ProductDetailsOut(ProductRowOut):
    """Everything we hold about one product."""

    slug: str
    on_website: bool  # whether customers can see it: visible, and not demo content
    description: Optional[str]
    trade_price: Optional[decimal.Decimal]  # admins only, otherwise None
    vat_rate: decimal.Decimal
    stock_quantity: int  # not kept up to date yet: `stock` decides whether it can be ordered
    max_per_order: Optional[int]
    images: list[ProductImageOut]
    tags: list[ProductTagOut]
    sales: list[ProductSaleOut]  # running and still to come, then the most recent that have ended
    created: datetime.datetime  # UTC
    updated: datetime.datetime  # UTC


class SubcategoryOut(BaseModel):

    id: int
    name: str
    products: int


class DepartmentOut(SubcategoryOut):

    children: list[SubcategoryOut]


class ProductCategoriesOut(BaseModel):

    total: int  # every product
    uncategorised: int
    categories: list[DepartmentOut]  # in menu order
