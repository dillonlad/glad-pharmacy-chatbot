from datetime import datetime
from decimal import Decimal, InvalidOperation
import logging
from typing import Union
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
import pytz
from calendar_manager import CalendarManager
from cognito_user import EditableAttribute
from routers.staff.members.data_structures import MembersOut, NewMember
from auth import verify_token
from staff_records import ADMIN_GROUP, add_staff_record, save_al_entitlement

router = APIRouter()
logger = logging.getLogger(__name__)

def list_members(user, add_calendar: bool) -> dict:
    """
    The signed-in user's colleagues, with leave worked out for the current leave year (from April). Sick leave
    is private: admins get everyone's, and anyone else only their own (None for the rest).
    """

    db_session = user.db_session
    calendar_manager = CalendarManager(db_session)

    current_dt = datetime.now(tz=pytz.utc)

    from_year = current_dt.year
    if current_dt.month < 4:
        from_year -= 1
        to_year = current_dt.year
    else:
        to_year = current_dt.year + 1

    tz = pytz.timezone('Europe/London')

    month_start_dt = datetime(from_year, 4, 1, 0, 0, tzinfo=tz)
    month_end_dt = datetime(to_year, 4, 1, 0, 0, tzinfo=tz)

    # repeat sql query for month
    month_utc = month_start_dt.astimezone(pytz.UTC)
    end_utc = month_end_dt.astimezone(pytz.UTC)

    members = user.get_colleagues(add_calendar)
    admin_usernames = {
        admin["Username"] for admin in user.cognito_client.list_users_in_group(ADMIN_GROUP).get("Users", [])
    }
    for member in members:
        member["admin"] = member["username"] in admin_usernames
        al_used = calendar_manager.get_time_remaining(month_utc, end_utc, member["sub"])
        member["al_used"] = al_used
        member["al_remaining"] = round(member["al_entitlement"] - al_used, 2)
        if user.is_admin is not True and member["sub"] != user.sub:
            member["sickness_used"] = None

    return {
        "is_admin": user.is_admin,
        "members": members
    }


@router.get("/", response_model=MembersOut)
async def get_staff_members(
    add_calendar: bool = False,
    user=Depends(verify_token)
):

    return list_members(user, add_calendar)


@router.post("/", response_model=MembersOut, status_code=201)
async def add_staff_member(params: NewMember, user=Depends(verify_token)):
    """
    Create a dashboard login in Cognito, put it in its groups, then add the person to
    dashboard_users_v2 and their sites. Admins only. If any step fails, the login is removed again.
    """

    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Not authorised.")

    cognito_client = user.cognito_client
    try:
        new_user = cognito_client.create_user(params.email, params.password.get_secret_value(), params.full_name)
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code in ("AliasExistsException", "UsernameExistsException"):
            raise HTTPException(status_code=409, detail="Someone already has a login with this email address.")
        if code == "InvalidPasswordException":
            raise HTTPException(
                status_code=422,
                detail="The password needs at least 8 characters, with upper and lower case letters, a number and a symbol.",
            )
        logger.error("Couldn't create a staff login: %s", code)
        raise HTTPException(status_code=502, detail="Couldn't create the login. Nothing was saved, so try again.")

    username = new_user["Username"]
    try:
        for group in [*sorted(params.sites), *([ADMIN_GROUP] if params.admin else [])]:
            cognito_client.add_user_to_group(username, group)
        sub = next(attr["Value"] for attr in new_user["Attributes"] if attr["Name"] == "sub")
        add_staff_record(user.db_session, sub, params.full_name, params.al_entitlement, params.sites)
        user.db_session.commit()
    except Exception:
        logger.exception("Couldn't finish adding staff login %s, removing it", username)
        user.db_session.rollback()
        try:
            cognito_client.delete_user(username)
        except Exception:
            logger.exception("Couldn't remove staff login %s: delete it in Cognito", username)
            raise HTTPException(
                status_code=500,
                detail="The login was created but not finished, and couldn't be removed. Delete it in Cognito before trying again.",
            )
        raise HTTPException(status_code=502, detail="Couldn't finish adding them. Nothing was saved, so try again.")

    return list_members(user, True)


def parse_al_entitlement(value: Union[int, float, str]) -> Decimal:
    """Days per year, 0 to 100 (the limits Cognito had), to 2 decimal places."""
    try:
        days = Decimal(str(value))
    except InvalidOperation:
        days = None
    if days is None or not days.is_finite() or not 0 <= days <= 100:
        raise HTTPException(status_code=422, detail="Annual leave entitlement must be between 0 and 100 days.")
    return round(days, 2)


@router.put("/", response_model=MembersOut)
async def edit_staff_member(
    username: str,
    params: dict[EditableAttribute, Union[int, float, str]],
    user=Depends(verify_token)
):
    
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Not authorised.")
    
    updated_attributes = {
        attr.value: attr_value
        for attr, attr_value in params.items()
        if attr_value not in [None, ""]
    }

    # Annual leave entitlement is kept in our database; name and email are in Cognito.
    al_entitlement = updated_attributes.pop(EditableAttribute.ANNUAL_LEAVE_ENTITLEMENT.value, None)
    if al_entitlement is not None:
        al_entitlement = parse_al_entitlement(al_entitlement)

    # Cognito unverifies a changed email, which would stop them signing in with it.
    if "email" in updated_attributes:
        updated_attributes["email_verified"] = "true"

    if updated_attributes:
        user.cognito_client.update_user_attributes(
            username=username,
            new_attrs=[{"Name": k, "Value": v} for k, v in updated_attributes.items()]
        )

    if al_entitlement is not None:
        member_attrs = {
            attr["Name"]: attr["Value"]
            for attr in user.cognito_client.admin_get_user(username)["UserAttributes"]
        }
        member_groups = user.cognito_client.admin_list_groups_for_user(username).get("Groups", [])
        save_al_entitlement(
            user.db_session,
            member_attrs["sub"],
            al_entitlement,
            full_name=member_attrs.get("name"),
            groups=[group["GroupName"] for group in member_groups],
        )
        user.db_session.commit()

    return list_members(user, True)

@router.get("/al-remaining", response_model=dict[str, float])
async def get_al_remaining(
    user_sub: str,
    user=Depends(verify_token)
):
    
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Not authorised.")
    
    db_session = user.db_session
    calendar_manager = CalendarManager(db_session)

    current_dt = datetime.now(tz=pytz.utc)

    from_year = current_dt.year
    if current_dt.month <= 4:
        from_year -= 1
        to_year = current_dt.year
    else:
        to_year = current_dt.year + 1

    tz = pytz.timezone('Europe/London')

    month_start_dt = datetime(from_year, 4, 1, 0, 0, tzinfo=tz)
    month_end_dt = datetime(to_year, 4, 1, 0, 0, tzinfo=tz)

    print(month_start_dt)
    print(month_end_dt)

    # repeat sql query for month
    month_utc = month_start_dt.astimezone(pytz.UTC)
    end_utc = month_end_dt.astimezone(pytz.UTC)

    return {
        "al_remaining": calendar_manager.get_time_remaining(month_utc, end_utc, user_sub),
    }