from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from auth import verify_token
from routers.products.data_structures import ProductCategoriesOut, ProductDetailsOut, ProductPageOut, ProductStockIn
from database.models import StockStatus
from shop_products import StockProblem, category_tree, list_products, product_details, set_stock

router = APIRouter(prefix="/products")


@router.get("/", response_model=ProductPageOut)
def get_products(
    page: int = Query(default=1, ge=1, le=100_000),
    search: str = Query(default="", max_length=100),
    category: int | Literal["none"] | None = Query(default=None, description="A category's id, or none for products in no category"),
    user=Depends(verify_token),
):
    """
    Every product in the shop's database by name, 50 to a page, including the ones hidden from the website.
    `search` looks for part of a barcode (the old shop's SKU), a PIP code or a name. A department includes its
    subcategories.
    """

    uncategorised = category == "none"
    return list_products(user.db_session, page, search, None if uncategorised else category, uncategorised)


@router.get("/categories", response_model=ProductCategoriesOut)
def get_product_categories(user=Depends(verify_token)):
    """The category tree with how many products are in each, hidden ones included."""

    return category_tree(user.db_session)


@router.get("/{product_id}", response_model=ProductDetailsOut)
def get_product(product_id: int, user=Depends(verify_token)):
    """Everything we hold about one product. The trade price is only sent to admins."""

    product = product_details(user.db_session, product_id, show_trade_price=user.is_admin)
    if product is None:
        raise HTTPException(status_code=404, detail="This product doesn't exist.")
    return product


@router.put("/{product_id}/stock", response_model=ProductDetailsOut)
def change_stock(product_id: int, params: ProductStockIn, user=Depends(verify_token)):
    """
    Mark a product in or out of stock. Customers can't order it while it's out of stock. 409 if it's
    discontinued, or it has no price and is being put in stock. Safe to repeat.
    """

    try:
        found = set_stock(user.db_session, product_id, StockStatus(params.stock), user.sub)
    except StockProblem as problem:
        raise HTTPException(status_code=409, detail=str(problem))
    if not found:
        raise HTTPException(status_code=404, detail="This product doesn't exist.")
    return product_details(user.db_session, product_id, show_trade_price=user.is_admin)
