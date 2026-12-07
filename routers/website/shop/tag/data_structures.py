from typing import Optional

from pydantic import BaseModel


class TagSummaryOut(BaseModel):

    name: str
    slug: str
    product_count: int  # shop products (published, not demo) with this tag


class TagListOut(BaseModel):

    tags: list[TagSummaryOut]


class TagOut(TagSummaryOut):
    """One tag for its landing page (/tags/<slug>), with description as the intro text."""

    description: Optional[str]
