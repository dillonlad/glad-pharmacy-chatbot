"""
Shop tags for the website (SEO landing pages, tag clouds): GET /website/shop/tag[...]

Product counts only include products the shop shows (published, not demo). Products are listed
with GET /website/shop/product?tag=<slug>.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database import get_db
from database.models import Products, ProductTags, Tags
from routers.website.shop.common import shop_product_filters
from routers.website.shop.tag.data_structures import TagListOut, TagOut, TagSummaryOut

router = APIRouter(prefix="/tag")


def _product_count():
    """Correlated subquery: shop products with the tag in the outer query."""
    return (
        select(func.count())
        .select_from(ProductTags)
        .join(Products, Products.id == ProductTags.product_id)
        .where(ProductTags.tag_id == Tags.id, *shop_product_filters())
        .correlate(Tags)
        .scalar_subquery()
    )


@router.get("", response_model=TagListOut)
def list_tags(
    include_empty: bool = Query(False, description="Also return tags with no shop products"),
    db_session: Session = Depends(get_db),
):
    """All tags, alphabetically, with how many shop products each has."""

    count = _product_count().label("product_count")
    stmt = select(Tags.name, Tags.slug, count).order_by(Tags.name)
    if not include_empty:
        stmt = stmt.where(count > 0)

    return TagListOut(tags=[
        TagSummaryOut(name=name, slug=slug, product_count=product_count)
        for name, slug, product_count in db_session.execute(stmt).all()
    ])


@router.get("/{slug}", response_model=TagOut)
def get_tag(slug: str, db_session: Session = Depends(get_db)):
    """One tag by slug, with its description."""

    row = db_session.execute(
        select(Tags, _product_count()).where(Tags.slug == slug)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Tag not found.")
    tag, product_count = row

    return TagOut(name=tag.name, slug=tag.slug, description=tag.description, product_count=product_count)
