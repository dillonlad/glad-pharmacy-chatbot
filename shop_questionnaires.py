"""
Reviewing the Patient Medicine Consultation Questionnaires on a website order, for staff.

Each pharmacy medicine (P) line has a questionnaire, which starts PENDING. Staff approve or reject it:
- An order can't be completed (its payment taken) while any questionnaire is PENDING.
- A REJECTED line isn't sent or charged for when the order is completed (shop_payments.capture).
- Once none are PENDING, the order counts as approved by a pharmacist (orders.approved_by / approved_at).

A decision is final: it's recorded in the order's history with who made it. Repeating the same decision is
harmless; changing it is refused.
"""

import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from database.models import OrderItems, OrderItemsQuestionnaire, Orders, OrderStatus, QuestionnaireStatus
from live import announce
from shop_payments import PaymentProblem, Result, _locked_order, _record

ANSWERS = (
    "questionnaire_version", "for_whom", "patient_name", "patient_relationship", "date_of_birth", "sex",
    "pregnancy", "pregnancy_details", "symptoms", "symptom_duration", "used_before", "used_before_details",
    "tried_other_treatments", "other_treatments_details", "takes_other_medicines", "other_medicines_details",
    "has_medical_conditions", "medical_conditions_details", "has_allergies", "allergies_details",
    "has_red_flags", "red_flags_details", "declared_accurate", "declared_pharmacist_review",
    "declared_read_leaflet",
)


def questionnaire_out(item: OrderItems) -> dict:
    q = item.questionnaire
    return {
        "product_id": item.item_id,
        "product_name": item.product.name,
        "quantity": item.quantity,
        "status": q.status,
        "submitted": q.created,
        "answers": {field: getattr(q, field) for field in ANSWERS},
    }


def questionnaires(db_session: Session, order_id: int) -> Optional[list[dict]]:
    """The questionnaires on an order, in the order its lines are listed. None if there's no such order."""
    order = db_session.scalar(
        select(Orders)
        .where(Orders.id == order_id)
        .options(selectinload(Orders.items).selectinload(OrderItems.questionnaire), selectinload(Orders.items).joinedload(OrderItems.product))
    )
    if order is None:
        return None
    lines = sorted((item for item in order.items if item.questionnaire), key=lambda item: item.product.name.lower())
    return [questionnaire_out(item) for item in lines]


def review(db_session: Session, order_id: int, product_id: int, actor: str, decision: QuestionnaireStatus) -> tuple[Result, dict]:
    """Approve or reject one line's questionnaire. Raises PaymentProblem."""
    order = _locked_order(db_session, order_id)
    item = next((item for item in order.items if item.item_id == product_id), None)
    if item is None:
        raise PaymentProblem(404, "That product isn't on this order.")
    q = item.questionnaire
    if q is None:
        raise PaymentProblem(404, "There's no questionnaire for that product on this order.")
    if q.status == decision:
        return Result(order), questionnaire_out(item)
    if q.status != QuestionnaireStatus.PENDING:
        raise PaymentProblem(409, f"This questionnaire has already been {q.status.value.lower()}. That can't be changed.")
    if order.status != OrderStatus.AUTHORISED:
        raise PaymentProblem(409, f"This order is {order.status.value.lower()}, so its questionnaires can't be reviewed now.")

    q.status = decision
    name = item.product.name
    if decision == QuestionnaireStatus.APPROVED:
        _record(order, None, actor, f"Questionnaire for {name} approved.")
    else:
        _record(order, None, actor, f"Questionnaire for {name} rejected: it won't be sent or charged for.")
    if all(line.questionnaire.status != QuestionnaireStatus.PENDING for line in order.items if line.questionnaire):
        order.approved_by = actor
        order.approved_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    db_session.commit()
    announce("orders")
    return Result(order), questionnaire_out(item)
