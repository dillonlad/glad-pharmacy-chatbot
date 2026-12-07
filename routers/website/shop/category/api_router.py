"""
Shop categories for the website menus and category pages: GET /website/shop/category[...]

Categories form a two-level tree (departments and subcategories). Product counts only include
products the shop shows (published, not demo). Products are listed with
GET /website/shop/product?category=<slug>.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from database import get_db
from database.models import Categories, ProductCategories, Products
from routers.website.shop.category.data_structures import (
    CategoryOut,
    CategoryParentOut,
    CategoryTreeOut,
    DepartmentOut,
    SubcategoryOut,
)
from routers.website.shop.common import shop_product_filters

router = APIRouter(prefix="/category")


def _product_counts(db_session: Session) -> dict[int, int]:
    """category id -> number of shop products in it. A product is linked to its department as well
    as its subcategory, so department counts need no adding up (and count each product once)."""
    rows = db_session.execute(
        select(ProductCategories.category_id, func.count())
        .join(Products, Products.id == ProductCategories.product_id)
        .where(*shop_product_filters())
        .group_by(ProductCategories.category_id)
    ).all()
    return dict(rows)


def _children(category: Categories, counts: dict[int, int], include_empty: bool) -> list[SubcategoryOut]:
    return [
        SubcategoryOut(name=child.name, slug=child.slug, product_count=counts.get(child.id, 0))
        for child in category.children  # already in sort_order
        if include_empty or counts.get(child.id)
    ]


@router.get("", response_model=CategoryTreeOut)
def get_category_tree(
    include_empty: bool = Query(False, description="Also return categories with no shop products"),
    db_session: Session = Depends(get_db),
):
    """The whole category tree in menu order, for building the shop navigation."""

    counts = _product_counts(db_session)
    departments = db_session.scalars(
        select(Categories)
        .where(Categories.parent_id.is_(None))
        .order_by(Categories.sort_order, Categories.name)
        .options(selectinload(Categories.children))
    ).all()

    return CategoryTreeOut(departments=[
        DepartmentOut(
            name=department.name,
            slug=department.slug,
            product_count=counts.get(department.id, 0),
            children=_children(department, counts, include_empty),
        )
        for department in departments
        if include_empty or counts.get(department.id)
    ])


@router.get("/{slug}", response_model=CategoryOut)
def get_category(slug: str, db_session: Session = Depends(get_db)):
    """One category by slug, with its description, parent (for breadcrumbs) and subcategories."""

    category = db_session.scalars(
        select(Categories)
        .where(Categories.slug == slug)
        .options(selectinload(Categories.children), selectinload(Categories.parent))
    ).first()
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found.")

    counts = _product_counts(db_session)
    return CategoryOut(
        name=category.name,
        slug=category.slug,
        description=category.description,
        product_count=counts.get(category.id, 0),
        parent=CategoryParentOut(name=category.parent.name, slug=category.parent.slug) if category.parent else None,
        children=_children(category, counts, include_empty=False),
    )
