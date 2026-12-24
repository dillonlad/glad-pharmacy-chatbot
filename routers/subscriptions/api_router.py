from fastapi import APIRouter, Depends, HTTPException
from auth import verify_token
from cognito_user import CognitoUser
import json
from sqlalchemy import insert, select, update

from database import fetch_one
from database.models import DashboardSubscriptions
from routers.subscriptions.data_structures import SubscriptionIn
from webpush_client import WebpushClient

router = APIRouter(prefix="/subscriptions")


@router.post("/", response_model=dict)
async def subscribe_device(
    params: SubscriptionIn,
    user: CognitoUser = Depends(verify_token),
):
    """
    Subscribe a device to push notifs.
    """

    db_session = user.db_session
    # Check if the subscription already exists
    existing_sub = fetch_one(
        db_session,
        select(DashboardSubscriptions.id, DashboardSubscriptions.sub).where(DashboardSubscriptions.endpoint == params.endpoint),
    )

    if existing_sub:
        if existing_sub["sub"] != user.sub:
            # Someone else has signed in on this computer: it gets their branch's notifications now.
            db_session.execute(
                update(DashboardSubscriptions)
                .where(DashboardSubscriptions.id == existing_sub["id"])
                .values(sub=user.sub)
            )
            db_session.commit()
        return {"success": True, "message": "Already subscribed"}

    # Insert new subscription
    db_session.execute(insert(DashboardSubscriptions).values(
        sub=user.sub,
        endpoint=params.endpoint,
        p256dh=params.keys.p256dh,
        auth=params.keys.auth,
    ))
    db_session.commit()

    return {
        "success": True
    }

@router.post("/send-notifs", response_model=dict)
async def send_notifications(user: CognitoUser = Depends(verify_token)):
    """
    Send a test push notification. Admins only.
    """

    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Not authorised.")

    webpush_client = WebpushClient(user.db_session)
    webpush_client.send_push("This is a notif", "from api", "/whatsapp")
    return {"success": True}