from fastapi import APIRouter

from routers.website.shop.category.api_router import router as category_router
from routers.website.shop.product.api_router import router as product_router
from routers.website.shop.tag.api_router import router as tag_router

# Mounted under /website, so every shop route sits behind the website x-access-key check.
router = APIRouter(prefix="/shop")
router.include_router(product_router)
router.include_router(category_router)
router.include_router(tag_router)
