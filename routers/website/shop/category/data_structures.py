from typing import Optional

from pydantic import BaseModel


class SubcategoryOut(BaseModel):

    name: str
    slug: str
    product_count: int  # shop products (published, not demo) in this subcategory


class DepartmentOut(BaseModel):
    """A top-level category with its subcategories, in menu order."""

    name: str
    slug: str
    product_count: int  # shop products in the department, counted once even if in several subcategories
    children: list[SubcategoryOut]


class CategoryTreeOut(BaseModel):

    departments: list[DepartmentOut]


class CategoryParentOut(BaseModel):

    name: str
    slug: str


class CategoryOut(BaseModel):
    """One category for its landing page: description for the intro text, parent for breadcrumbs."""

    name: str
    slug: str
    description: Optional[str]
    product_count: int
    parent: Optional[CategoryParentOut]  # None for a department
    children: list[SubcategoryOut]  # empty for a subcategory
