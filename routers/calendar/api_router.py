from fastapi import Depends, APIRouter, HTTPException
from auth import verify_token
from calendar_manager import CalendarManager
from sqlalchemy import delete, insert, select, update

from database import fetch_one, to_utc_naive
from database.models import Calendar, EventTypes
from routers.calendar.data_structures import Event, NotesIn, AddEvent

router = APIRouter(prefix="/calendar")

@router.get("/", response_model=dict[str, list[Event]])
async def get_calendar(user = Depends(verify_token)):

    db_session = user.db_session
    
    calendar_manager = CalendarManager(db_session)

    return {
        "events": calendar_manager.get_all_events(user, True, False),
    }

@router.post("/event", response_model=dict[str, list[Event]])
async def add_event(
    user_sub: str,
    params: AddEvent,
    user = Depends(verify_token),
):
    
    db_session = user.db_session
    
    event_type = fetch_one(
        db_session,
        select(EventTypes.id, EventTypes.description).where(EventTypes.name == params.event_type),
    )
    if event_type is None:
        raise HTTPException(status_code=404, detail="No matching event type.")
    
    event_type_id = event_type["id"]

    if user.sub != user_sub:

        matching_user = user.cognito_client.get_user_from_sub(user_sub)
        
        if matching_user: 
            user_attr = matching_user.get("Attributes", [])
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

    title = params.title
    if params.title is None:
        title = f"{event_type["description"]} - {user_name}"
    
    db_session.execute(insert(Calendar).values(
        event_type_id=event_type_id,
        user_sub=user_sub,
        site=_site,
        title=title,
        notes=params.notes,
        metadata_=params.metadata if params.metadata else {},
        start=to_utc_naive(params.start),
        end=to_utc_naive(params.end),
        days=params.days,
        status="Approved",
        added_by=user.sub,
    ))
    db_session.commit()
    
    calendar_manager = CalendarManager(db_session)
    
    return {
        "events": calendar_manager.get_all_events(user, False, True),
    }

@router.put("/event-notes", response_model=dict[str, list[Event]])
async def save_notes(event_id: int, params: NotesIn, user = Depends(verify_token)):

    db_session = user.db_session
    
    calendar_manager = CalendarManager(db_session)

    event = fetch_one(
        db_session,
        select(Calendar.id, Calendar.user_sub, Calendar.added_by).where(Calendar.id == event_id),
    )

    if event is None:
        raise HTTPException(status_code=404, detail="Event does not exist.")
    
    db_session.execute(update(Calendar).where(Calendar.id == event_id).values(notes=params.notes))
    db_session.commit()

    return {
        "events": calendar_manager.get_all_events(user, False, True),
    }

@router.delete("/event", response_model=dict[str, list[Event]])
async def delete_event(event_id: int, user = Depends(verify_token)):

    db_session = user.db_session
    
    event = fetch_one(
        db_session,
        select(Calendar.id, Calendar.user_sub, Calendar.added_by).where(Calendar.id == event_id),
    )

    if event is None:
        raise HTTPException(status_code=404, detail="Event does not exist.")
    
    authorised = False
    if user.is_admin is True:
        authorised = True
    elif event["user_sub"] == user.sub:
        authorised = True
    elif event["added_by"] == user.sub:
        authorised = True

    if authorised is False:
        raise HTTPException(status_code=403, detail="Not authorized.")
    
    db_session.execute(delete(Calendar).where(Calendar.id == event_id))
    db_session.commit()
    
    calendar_manager = CalendarManager(db_session)

    return {
        "events": calendar_manager.get_all_events(user, False, True),
    }