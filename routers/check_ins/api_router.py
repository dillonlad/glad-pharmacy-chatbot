import datetime
from typing import Literal, Optional

import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from auth import verify_token
from database.models import Branch, CheckIns
from live import announce
from routers.check_ins.data_structures import CheckInsOut
from routers.website.data_structures import UK_TIMEZONE, uk_now

# People who've told us on the website that they're in the shop (POST /website/check-in).
router = APIRouter(prefix="/check-ins")


def _today():
    """Checked in today (UK)."""
    midnight = UK_TIMEZONE.localize(datetime.datetime.combine(uk_now().date(), datetime.time()))
    return CheckIns.timestamp >= midnight.astimezone(pytz.utc).replace(tzinfo=None)


def still_waiting():
    """Checked in today (UK) and not served yet. Anyone left from an earlier day has gone home."""
    return _today() & CheckIns.checkout_timestamp.is_(None)


def _list(db_session: Session, branch: Optional[str] = None) -> dict:
    waiting = select(CheckIns).where(still_waiting()).order_by(CheckIns.timestamp, CheckIns.id)
    served = select(CheckIns.collection_id).where(
        _today(), CheckIns.checkout_timestamp.is_not(None), CheckIns.collection_id.is_not(None)
    )
    if branch:
        waiting = waiting.where(CheckIns.branch_name == Branch(branch))
        served = served.where(CheckIns.branch_name == Branch(branch))
    return {
        "check_ins": [
            {
                "id": row.id,
                "name": row.name,
                "postcode": row.postcode,
                "branch": row.branch_name.value,
                "collection_id": row.collection_id,
                "checked_in": row.timestamp,
                "sent_by_doctor": row.sent_by_doctor,
            }
            for row in db_session.scalars(waiting)
        ],
        "served_collection_ids": list(db_session.scalars(served)),
    }


def _set_served(db_session: Session, check_in_id: int, served: bool) -> dict:
    """Changes nothing if someone else has already done it. Returns everyone still waiting."""
    current = CheckIns.checkout_timestamp
    result = db_session.execute(
        update(CheckIns)
        .where(CheckIns.id == check_in_id, current.is_(None) if served else current.is_not(None))
        .values(checkout_timestamp=func.now() if served else None)
    )
    if result.rowcount:
        db_session.commit()
        announce("check_ins")
    elif db_session.scalar(select(CheckIns.id).where(CheckIns.id == check_in_id)) is None:
        raise HTTPException(status_code=404, detail="Check-in not found.")
    return _list(db_session)


@router.get("/", response_model=CheckInsOut)
def get_check_ins(
    # test is the dashboard's test group. The table only allows the real branches, so it lists nobody.
    branch: Optional[Literal["lowdham", "calverton", "test"]] = Query(default=None, description="Only this branch."),
    user=Depends(verify_token),
):
    """
    Who's in the shop waiting to be served, longest wait first.
    """

    if branch == "test":
        return {"check_ins": []}
    return _list(user.db_session, branch)


@router.post("/{check_in_id}/checkout", response_model=CheckInsOut)
def check_out(check_in_id: int, user=Depends(verify_token)):
    """
    Mark someone as served. Returns everyone still waiting, at every branch.
    """

    return _set_served(user.db_session, check_in_id, True)


@router.delete("/{check_in_id}/checkout", response_model=CheckInsOut)
def undo_check_out(check_in_id: int, user=Depends(verify_token)):
    """
    Put someone marked as served by mistake back on the waiting list, where they were.
    """

    return _set_served(user.db_session, check_in_id, False)
