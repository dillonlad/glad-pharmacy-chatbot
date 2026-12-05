from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased

from database import fetch_all
from database.models import (
    WpWcOrderAddresses,
    WpWcOrders,
    WpWcProductMetaLookup,
    WpWoocommerceOrderItemmeta,
    WpWoocommerceOrderItems,
)
from data_structures import ItemOut, OrderUpdateOut
from woocommerce import API
from pydantic_settings import BaseSettings

class WoocommerceApiSettings(BaseSettings):

    class Config:
        env_prefix = "wc_api_"
        case_sensitive = False

    url: str
    consumer_key: str
    consumer_secret: str
    wp_api: bool = True
    version: str = "wc/v3"

class WoocommerceManager:

    def __init__(self, db_session: Session):
        self._db_session = db_session
        self._wc_settings = WoocommerceApiSettings()
        self._wc_api = API(
            url=self._wc_settings.url,
            consumer_key=self._wc_settings.consumer_key,
            consumer_secret=self._wc_settings.consumer_secret,
        )

    def get_metrics(self):
        """
        Get the most popular items from the last week.
        """

        stmt = (
            select(
                WpWoocommerceOrderItems.order_item_name,
                func.count(WpWoocommerceOrderItems.order_item_id).label("item_total"),
            )
            .join(WpWcOrders, WpWoocommerceOrderItems.order_id == WpWcOrders.id)
            .where(
                WpWoocommerceOrderItems.order_item_type == "line_item",
                func.datediff(func.current_date(), WpWcOrders.date_created_gmt) < 7,
            )
            .group_by(WpWoocommerceOrderItems.order_item_name)
        )
        items = fetch_all(self._db_session, stmt)
        total_items = sum([_item["item_total"] for _item in items])
        return {
            "total": total_items,
            "popular": items,
        }

    @staticmethod
    def _full_address(addr):
        return func.concat(
            func.coalesce(addr.address_1, ""), ", ",
            func.coalesce(addr.address_2, ""), ", ",
            func.coalesce(addr.state, ""), ", ",
            func.coalesce(addr.city, ""), ", ",
            func.coalesce(addr.postcode, ""),
        )

    def get_orders(self):
        """
        Get the individual orders awaiting response.
        """

        # Name and email come from the shipping address, the address itself from billing
        # (as the raw SQL did: its second `address` column overwrote the first).
        shipping = aliased(WpWcOrderAddresses)
        billing = aliased(WpWcOrderAddresses)
        orders_stmt = (
            select(
                WpWcOrders.id,
                WpWcOrders.total_amount,
                WpWcOrders.transaction_id,
                func.concat(shipping.first_name, " ", shipping.last_name).label("name"),
                self._full_address(billing).label("address"),
                shipping.email,
                WpWcOrders.date_created_gmt,
            )
            .outerjoin(shipping, and_(WpWcOrders.id == shipping.order_id, shipping.address_type == "shipping"))
            .outerjoin(billing, and_(WpWcOrders.id == billing.order_id, billing.address_type == "billing"))
            .where(WpWcOrders.type == "shop_order", WpWcOrders.status == "wc-on-hold")
            .order_by(WpWcOrders.date_created_gmt.desc())
        )
        on_hold_orders = fetch_all(self._db_session, orders_stmt)

        product_meta = aliased(WpWoocommerceOrderItemmeta)
        qty_meta = aliased(WpWoocommerceOrderItemmeta)
        oim_sku = (
            select(
                product_meta.meta_value,
                product_meta.order_item_id,
                product_meta.meta_key,
                WpWcProductMetaLookup.sku,
            )
            .join(WpWcProductMetaLookup, product_meta.meta_value == WpWcProductMetaLookup.product_id)
            .subquery("oim_sku")
        )

        orders_out = []
        for _order in on_hold_orders:
            items_stmt = (
                select(
                    WpWoocommerceOrderItems.order_item_name.label("product_name"),
                    qty_meta.meta_value.label("quantity"),
                    oim_sku.c.sku.label("product_sku"),
                    oim_sku.c.meta_value.label("product_id"),
                )
                .outerjoin(oim_sku, and_(
                    WpWoocommerceOrderItems.order_item_id == oim_sku.c.order_item_id,
                    oim_sku.c.meta_key == "_product_id",
                ))
                .outerjoin(qty_meta, and_(
                    WpWoocommerceOrderItems.order_item_id == qty_meta.order_item_id,
                    qty_meta.meta_key == "_qty",
                ))
                .where(qty_meta.meta_key == "_qty", WpWoocommerceOrderItems.order_id == _order["id"])
            )
            items = fetch_all(self._db_session, items_stmt)
            
            order_items = []
            for _item in items:
                _item_out = ItemOut(
                    item_name=_item["product_name"], 
                    quantity=_item["quantity"], 
                    item_sku=_item["product_sku"],
                    item_product_id=_item["product_id"],
                    )
                order_items.append(_item_out)

            order_update_out = OrderUpdateOut(
                id=_order["id"],
                amount_paid=_order["total_amount"],
                address=_order["address"],
                name=_order["name"],
                email=_order["email"],
                items=order_items,
                transaction_id=_order["transaction_id"],
                created=_order["date_created_gmt"]
            )
            orders_out.append(order_update_out)

        return orders_out

    def product_ids_for_skus(self, skus) -> list[int]:
        """Product IDs matching the given SKUs."""

        stmt = select(WpWcProductMetaLookup.product_id).where(WpWcProductMetaLookup.sku.in_([str(_sku) for _sku in skus]))
        return list(self._db_session.scalars(stmt))
    
    def update_product(self, product_id, **kwargs):

        return self._wc_api.put(f"products/{product_id}", kwargs).json()

    def get_product_details(self, product_id):

        return self._wc_api.get(f"products").json()