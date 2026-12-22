import datetime
import json
import boto3
import os
from zoneinfo import ZoneInfo
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased
from db_client import get_db_session
from models import (
    ContactForms,
    Conversations,
    PrescriptionCollections,
    PrescriptionSignups,
    Voicemails,
    WpWcOrderAddresses,
    WpWcOrders,
    WpWcProductMetaLookup,
    WpWoocommerceOrderItemmeta,
    WpWoocommerceOrderItems,
)
import traceback

dynamodb = boto3.resource('dynamodb', region_name='eu-west-2')
UK = ZoneInfo('Europe/London')  # collection dates and times are UK local time
TABLE_NAME = os.environ.get('UPDATES_TABLE_NAME')
table = dynamodb.Table(TABLE_NAME)

def fetch_all(session: Session, stmt):
    return [dict(row) for row in session.execute(stmt).mappings().all()]

def get_forms(session: Session):
    # Website forms live in their own tables (prescription_signups, contact_forms), not wp_form_entries.
    repeats = session.scalar(
        select(func.count(PrescriptionSignups.id)).where(PrescriptionSignups.seen.is_(False))
    ) or 0
    contact_forms = session.scalar(
        select(func.count(ContactForms.id)).where(ContactForms.seen.is_(False))
    ) or 0
    return repeats, contact_forms
        

def get_collections(session: Session):
    """
    Everyone coming in to collect a prescription from today (UK date, including earlier today) onwards,
    in the order they're due. Same fields as the API's GET /forms/prescription-collections, as
    strings, since DynamoDB has no date or time types. The website takes them at most 30 days ahead.
    """
    today = datetime.datetime.now(UK).date()
    rows = session.scalars(
        select(PrescriptionCollections)
        .where(PrescriptionCollections.collection_date >= today)
        .order_by(
            PrescriptionCollections.collection_date,
            PrescriptionCollections.collection_time,
            PrescriptionCollections.id,
        )
    )
    return [
        {
            "id": row.id,
            "patient_name": row.patient_name,
            "customer_name": row.customer_name,  # None (stored as NULL) when the patient collects it
            "branch": row.branch_name,
            "patient_postcode": row.patient_postcode,
            "collection_date": row.collection_date.isoformat(),
            "collection_time": row.collection_time.strftime("%H:%M:%S"),
            "created": str(row.dt_created),  # UTC, as the API sends it
        }
        for row in rows
    ]


def get_total_unread_voicemails(session: Session):
    return session.scalar(select(func.count(Voicemails.id)).where(Voicemails.read == 0)) or 0

def get_unread_conversations(session: Session):
    """
    Get the number of unread messages. (For the number shows above WhatsApp icon)
    """
    return session.scalar(select(func.count(Conversations.id)).where(Conversations.read == 0)) or 0

def _full_address(addr):
    return func.concat(
        func.coalesce(addr.address_1, ""), ", ",
        func.coalesce(addr.address_2, ""), ", ",
        func.coalesce(addr.state, ""), ", ",
        func.coalesce(addr.city, ""), ", ",
        func.coalesce(addr.postcode, ""),
    )

def get_orders(session: Session):
    """
    Get the individual orders awaiting response.
    """
    # Name and email come from the shipping address, the address itself from billing
    # (as the raw SQL did: its second `address` column overwrote the first).
    shipping = aliased(WpWcOrderAddresses)
    billing = aliased(WpWcOrderAddresses)
    on_hold_orders = fetch_all(session, (
        select(
            WpWcOrders.id,
            WpWcOrders.total_amount,
            WpWcOrders.transaction_id,
            func.concat(shipping.first_name, " ", shipping.last_name).label("name"),
            _full_address(billing).label("address"),
            shipping.email,
            WpWcOrders.date_created_gmt,
        )
        .outerjoin(shipping, and_(WpWcOrders.id == shipping.order_id, shipping.address_type == "shipping"))
        .outerjoin(billing, and_(WpWcOrders.id == billing.order_id, billing.address_type == "billing"))
        .where(WpWcOrders.type == "shop_order", WpWcOrders.status == "wc-on-hold")
        .order_by(WpWcOrders.date_created_gmt.desc())
    ))

    product_meta = aliased(WpWoocommerceOrderItemmeta)
    qty_meta = aliased(WpWoocommerceOrderItemmeta)
    oim_sku = (
        select(product_meta.meta_value, product_meta.order_item_id, product_meta.meta_key, WpWcProductMetaLookup.sku)
        .join(WpWcProductMetaLookup, product_meta.meta_value == WpWcProductMetaLookup.product_id)
        .subquery("oim_sku")
    )

    orders_out = []
    for _order in on_hold_orders:
        items = fetch_all(session, (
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
        ))
        order_items = []
        for _item in items:
            _item_out = dict(
                item_name=_item["product_name"], 
                quantity=_item["quantity"], 
                item_sku=_item["product_sku"],
                item_product_id=_item["product_id"],
                )
            order_items.append(_item_out)

        order_update_out = dict(
            id=str(_order["id"]),
            amount_paid=str(_order["total_amount"]),
            address=_order["address"],
            name=_order["name"],
            email=_order["email"],
            items=order_items,
            transaction_id=_order["transaction_id"],
            created=str(_order["date_created_gmt"])
        )
        orders_out.append(order_update_out)

    return orders_out


def lambda_handler(event, context):
    try:
        with get_db_session() as session:
            # Get latest updates from MySQL
            orders = get_orders(session)
            unread_conversations = get_unread_conversations(session)
            voicemails = get_total_unread_voicemails(session)
            repeats, contact_forms = get_forms(session)
            collections = get_collections(session)
            
            metadata = {
                "updates": "current_updates",  # Partition key for the item
                "orders": orders, 
                "unread_whatsapps": unread_conversations, 
                "repeats": repeats,
                "contact_forms": contact_forms,
                "unread_voicemails": voicemails,
                "collections": collections,
            }
            
            # Save/Overwrite the metadata item in DynamoDB
            table.put_item(Item=metadata)
                
        return {"statusCode": 200, "body": json.dumps({"message": "Updates stored successfully"})}

    except Exception as e:
        print(traceback.format_exc())
        return {"statusCode": 500, "body": json.dumps({"error": str(e)})}