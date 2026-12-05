from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
import json
from auth import CognitoClient, verify_token
from calendar_manager import CalendarManager
from routers.staff.clock.data_structures import Leave, LeaveOut, LeaveDecision, NotesIn
from ses_client import SESClient, SESTemplates
from sqlalchemy import DateTime, insert, literal, or_, select, update
from sqlalchemy.orm import Session

from database import fetch_one
from database.models import Calendar, EventTypes
import math
import pytz

router = APIRouter(prefix="/clock")


@router.post("/leave", response_model=dict)
async def book_leave(
    params: Leave,
    background_tasks: BackgroundTasks,
    user_sub: str = None,
    user=Depends(verify_token),
):
    
    db_session: Session = user.db_session
    if user_sub is None:
        user_sub = user.sub
    
    event_type = fetch_one(
        db_session,
        select(EventTypes.id, EventTypes.name, EventTypes.description).where(EventTypes.name == params.type),
    )
    if event_type is None:
        raise HTTPException(status_code=404, detail="No event type found.")
    
    date_diff = params.end - params.start

    number_seconds = date_diff.seconds
    number_of_days = number_seconds / 86400
    days_taken = math.ceil(number_of_days * 2) / 2
    days_taken = float(date_diff.days) + days_taken
    
    # Same values the raw SQL used: the wall-clock time to the minute, offset dropped.
    start = params.start.replace(second=0, microsecond=0, tzinfo=None)
    end = params.end.replace(second=0, microsecond=0, tzinfo=None)

    calendar_manager = CalendarManager(db_session)
    al_entitlement = 9999
    matching_user = user.cognito_client.get_user_from_sub(user_sub)
    user_attr = matching_user.get("Attributes", [])

    if matching_user and params.type == "annual_leave": 
        al_entitlement = next((user_attr["Value"] for user_attr in user_attr if user_attr["Name"] in ["al_entitlement", "custom:al_entitlement"]), 25)
        print(al_entitlement)
        if not calendar_manager.has_enough_time(user_sub, al_entitlement, params.start, params.end,):
            raise HTTPException(status_code=428, detail="Not enough lime left")
    
    if user.sub != user_sub:

        if matching_user: 
            user_name = next((_attr["Value"] for _attr in user_attr if _attr["Name"] == "name"), None)
            user_username = matching_user.get("Username", "")

        else:
            user_name = user.name
            user_username = user.email

        user_groups_response = user.cognito_client.admin_list_groups_for_user(user_username)
        groups = user_groups_response.get("Groups", [])
        user_group_names = [_group["GroupName"] for _group in groups if _group["GroupName"] not in ["glad_admin", "sites"]]
        _site = user_group_names[0] if len(user_group_names) == 1 else "all"
    else:
        user_name = user.name
        _site = user.groups[0] if len(user.groups) == 1 else "all"

    if event_type["name"] != "annual_leave" or user.is_admin:
        same_owner = Calendar.user_sub == user_sub
    else:
        same_owner = Calendar.site == _site

    existing_calendar = fetch_one(
        db_session,
        select(Calendar.id).where(
            same_owner,
            or_(
                literal(start, DateTime).between(Calendar.start, Calendar.end),
                literal(end, DateTime).between(Calendar.start, Calendar.end),
            ),
            Calendar.status != "Rejected",
        ),
    )
    if existing_calendar is not None:
        raise HTTPException(status_code=400, detail="Overlaps existing schedule.")
    
    if user.is_admin is False:
        # Users must be colleagues for them to book for one another. Can just call get admin user
        # for current site

        leave_status = "Pending"

        _tz = pytz.timezone("Europe/London")

        start_local = params.start.astimezone(_tz)
        end_local = params.end.astimezone(_tz)

        ses_client = SESClient()
        email_data = {
            "admin_name": "",
            "staff_name": user_name,
            "start_date": start_local.strftime("%d/%m/%Y"),
            "end_date": end_local.strftime("%d/%m/%Y"),
            "notes": params.notes if params.notes is not None else ""
        }
        background_tasks.add_task(
            ses_client.send_managers_email,
            user,
            SESTemplates.ANNUAL_LEAVE_REQUEST,
            email_data,
        )

    else:

        leave_status = "Approved"

    title = f"{event_type['description']} - {user_name}"
    db_session.execute(insert(Calendar).values(
        event_type_id=event_type["id"],
        user_sub=user_sub,
        title=title,
        start=start,
        end=end,
        status=leave_status,
        added_by=user.sub,
        site=_site,
        notes=params.notes,
        days=days_taken,
    ))
    db_session.commit()

    
    
    return {
        "events": calendar_manager.get_all_events(user, False, True),
    }


@router.delete("/leave", response_model=dict)
async def cancel_leave():
    pass

@router.put("/leave", response_model=dict)
async def confirm_leave(
    event_id: int,
    decision: LeaveDecision,
    notes: NotesIn,
    background_tasks: BackgroundTasks,
    user=Depends(verify_token),
):
    
    db_session = user.db_session
    
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Not authorized to do this")
        
    event = fetch_one(
        db_session,
        select(Calendar.id, Calendar.user_sub, Calendar.start, Calendar.end, Calendar.added_by)
        .where(Calendar.status == "Pending", Calendar.id == event_id),
    )

    if event is None:
        raise HTTPException(status_code=404, detail="Event does not exist.")
    
    if user.is_colleague(event["user_sub"]) is False and event["user_sub"] != user.sub and event["added_by"] != user.sub:
        raise HTTPException(status_code=403, detail="Not colleagues.")
    
    metadata_new = {"reason": notes.notes} if notes.notes is not None else {"reason": ""}
    db_session.execute(
        update(Calendar).where(Calendar.id == event_id).values(status=decision.value, metadata_=metadata_new)
    )
    db_session.commit()

    email_template = SESTemplates.ANNUAL_LEAVE_APPROVED if decision == LeaveDecision.APPROVED else SESTemplates.ANNUAL_LEAVE_REJECTED
    _tz = pytz.timezone("Europe/London")

    start_local = event["start"].astimezone(_tz)
    end_local = event["end"].astimezone(_tz)
    template_data = {
        "start_date": start_local.strftime("%d/%m/%Y"),
        "end_date": end_local.strftime("%d/%m/%Y"),
        "notes": metadata_new["reason"]
    }

    calendar_manager = CalendarManager(db_session)
    ses_client = SESClient()
    background_tasks.add_task(
        ses_client.send_user_email,
        user.cognito_client,
        event["user_sub"],
        email_template,
        template_data,
    )

    return {
        "events": calendar_manager.get_all_events(user, False, True),
        }

