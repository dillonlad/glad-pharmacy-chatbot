from fastapi import APIRouter, Depends, HTTPException

from auth import verify_token
from routers.coupons.data_structures import CouponActiveIn, CouponIn, CouponOut, CouponsOut
from shop_coupons import CouponExists, create_coupon, list_coupons, set_active


def require_admin(user=Depends(verify_token)):
    """The signed-in member of staff, if they're an admin."""

    if user.is_admin is not True:
        raise HTTPException(status_code=403, detail="Not authorised.")
    return user


# Discount codes for the website's checkout. Admins only.
router = APIRouter(prefix="/coupons")


@router.get("/", response_model=CouponsOut)
def get_coupons(user=Depends(require_admin)):
    """Every coupon, newest first, with how many times each has been used."""

    return {"coupons": list_coupons(user.db_session)}


@router.post("/", response_model=CouponOut, status_code=201)
def add_coupon(params: CouponIn, user=Depends(require_admin)):
    """Create a coupon. Capitals don't matter in the code. 409 if there's already one with it."""

    try:
        return create_coupon(user.db_session, params)
    except CouponExists:
        raise HTTPException(status_code=409, detail="There's already a coupon with this code.")


@router.put("/{coupon_id}/active", response_model=CouponOut)
def turn_on_or_off(coupon_id: int, params: CouponActiveIn, user=Depends(require_admin)):
    """Turn a coupon on or off. Customers can't use one that's off. Safe to repeat."""

    coupon = set_active(user.db_session, coupon_id, params.active)
    if coupon is None:
        raise HTTPException(status_code=404, detail="This coupon doesn't exist.")
    return coupon
