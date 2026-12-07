import math
import json
from pydantic_settings import BaseSettings
import pytz
from datetime import datetime

from auth import CognitoClient
from data_structures import CachedEvents
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from database import fetch_all
from database.models import Calendar, EventTypes
from components import redis_client

class CalendarSettings(BaseSettings):

    class Config:
        env_prefix = "calendar_"
        case_sensitive = False

    use_redis: bool = False

# Columns shared by the time-remaining and report queries.
REPORT_COLUMNS = (
    Calendar.id,
    EventTypes.description,
    Calendar.user_sub,
    Calendar.site,
    Calendar.notes,
    Calendar.start,
    Calendar.end,
    Calendar.days,
    Calendar.status,
    Calendar.added_by,
    Calendar.created,
)

def report_select():
    return select(*REPORT_COLUMNS).join(EventTypes, EventTypes.id == Calendar.event_type_id)

class CalendarManager:

    def __init__(self, db_session: Session):
        self._db_session = db_session
        self._settings = CalendarSettings()

    @staticmethod
    def first_datetime_of_month(year: int, month: int) -> datetime:
        return datetime(year=year, month=month, day=1, tzinfo=pytz.timezone("Europe/London")).astimezone(pytz.timezone("utc"))

    def get_all_events(self, user, use_redis = True, reset_redis = False):
        print("getting all events")

        if use_redis and self._settings.use_redis:
            print("Getting events from redis")
            cached_events = redis_client.get("calendar_events")
            if cached_events is None:
                print("No cached events")
                reset_redis = True
            else:
                print("Returning cached events.")
                cached_events_dict = json.loads(cached_events)
                cached_events_dm = CachedEvents(**cached_events_dict)
                return cached_events_dm.events

        stmt = (
            select(
                Calendar.id,
                Calendar.notes,
                Calendar.title,
                Calendar.site,
                Calendar.status,
                Calendar.start,
                Calendar.end,
                EventTypes.background_colour,
                EventTypes.name.label("type"),
                Calendar.user_sub,
                Calendar.added_by,
            )
            .join(EventTypes, Calendar.event_type_id == EventTypes.id)
            .where(Calendar.status != "Rejected", Calendar.site.in_(["all", *user.groups]))
        )

        events = fetch_all(self._db_session, stmt)
        tz_events = []
        for event in events:
            new_event = event
            new_event["start"] = new_event["start"].replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            new_event["end"] = new_event["end"].replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            tz_events.append(new_event)
            new_event["can_delete"] = False
            if (user and (user.sub == event["user_sub"] or user.sub == event["added_by"]) and event["status"] == "Approved") or user.is_admin is True:
                new_event["can_delete"] = True

        if reset_redis:
            cached_events_dm = CachedEvents(events=tz_events)
            redis_client.set("calendar_events", cached_events_dm.model_dump_json())

        return tz_events
    
    def get_time_remaining(self, month_utc, end_utc, user_sub,):

        stmt = report_select().where(
            or_(
                Calendar.end.between(month_utc.replace(tzinfo=None), end_utc.replace(tzinfo=None)),
                Calendar.start.between(month_utc.replace(tzinfo=None), end_utc.replace(tzinfo=None)),
            ),
            Calendar.user_sub == user_sub,
            Calendar.status == "approved",
            EventTypes.id == 1,
        )

        events = fetch_all(self._db_session, stmt)
        total_days = 0
        remaining_hours = 0
        for event in events:
            month_tz = month_utc.replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            end_month_tz = end_utc.replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            event_start = event["start"].replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            event_end = event["end"].replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
            if (event_start.hour == 0 and event_start.minute == 0) and (event_end.hour == 23 and event_end.minute == 59):
                if event_start < month_tz:
                    event_days = event_end - month_tz
                    total_days += (event_days.days + 1)
                elif event_end > end_month_tz:
                    event_days = end_month_tz - event_start
                    total_days += (event_days.days + 1)
                else:
                    event_days = event_end - event_start
                    total_days += (event_days.days + 1)
            else:
                event_time = event_end - event_start
                seconds_taken = event_time.seconds
                hours_taken = seconds_taken / 60 / 60
                remaining_hours += hours_taken

        remaining_hours_days = remaining_hours / 8
        total_days_taken = total_days + remaining_hours_days

        return round(total_days_taken, 2)

    
    def has_enough_time(self, user_sub, al_entitlement, request_start_utc: datetime, request_end_utc: datetime,) -> bool:

        current_dt = request_start_utc

        from_year = current_dt.year
        if current_dt.month < 4:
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

        total_days_taken = self.get_time_remaining(month_utc, end_utc, user_sub)
        
        request_start_local = request_start_utc.replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
        request_end_local = request_end_utc.replace(tzinfo=pytz.utc).astimezone(tz=pytz.timezone("Europe/London"))
        print(request_start_local.hour, request_start_utc.minute)
        print(request_end_local.hour, request_end_local.minute)
        if request_start_local.hour == 0 and request_start_local.minute == 0 and request_end_local.hour == 23 and request_end_local.minute == 59:
            if request_start_utc < month_utc:
                print("here 1")
                requested_duration = request_end_local - month_utc
                requested_days = requested_duration.days + 1
            elif request_end_utc > end_utc:
                print("here 2")
                requested_duration = end_utc - request_start_local
                requested_days = requested_duration.days + 1
            else:
                print("here 3")
                requested_duration = request_end_local - request_start_local
                requested_days = requested_duration.days + 1
        else:
            print("here 4")
            requested_duration = request_end_local - request_start_local
            request_seconds_taken = requested_duration.seconds
            request_hours_taken = request_seconds_taken / 60 / 60
            requested_days = request_hours_taken / 8

        print("requested days", requested_days)

        return total_days_taken + requested_days <= float(al_entitlement)


    
    def report_generator(self, cognito_client: CognitoClient, year: int, month: int):

        tz = pytz.timezone('Europe/London')

        # Month boundaries in UK local time, converted to UTC to match how
        # calendar.start / calendar.end are stored. tz.localize is required:
        # passing a pytz zone as tzinfo= gives the wrong (LMT) offset.
        next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
        month_start_utc = tz.localize(datetime(year, month, 1)).astimezone(pytz.UTC)
        next_month_start_utc = tz.localize(datetime(next_year, next_month, 1)).astimezone(pytz.UTC)

        # Any booking that overlaps the month: starts before the month ends and
        # ends after it starts. Catches bookings crossing a year boundary and
        # bookings spanning three or more months.
        # calendar.start / calendar.end are naive UTC, so compare with naive UTC values.
        stmt = report_select().where(
            Calendar.start < next_month_start_utc.replace(tzinfo=None),
            Calendar.end >= month_start_utc.replace(tzinfo=None),
            Calendar.status != "Rejected",
        )

        events = fetch_all(self._db_session, stmt)

        all_users = cognito_client.list_users()

        return {
            "events": events,
            "users": all_users,
        }
    
    def report_generator_year(self, cognito_client: CognitoClient, year: int, month: int, year_to: int, month_to: int):


        if month <= 4:
            year -= 1

        tz = pytz.timezone('Europe/London')

        month_start_dt = datetime(year, 4, 1, 0, 0, tzinfo=tz)
        month_end_dt = datetime(year_to, month_to, 1, 0, 0, tzinfo=tz)

        print(month_start_dt)
        print(month_end_dt)

        # repeat sql query for month
        month_utc = month_start_dt.astimezone(pytz.UTC)
        end_utc = month_end_dt.astimezone(pytz.UTC)

        stmt = report_select().where(
            Calendar.end >= month_utc.replace(tzinfo=None),
            Calendar.end < end_utc.replace(tzinfo=None),
        )

        events = fetch_all(self._db_session, stmt)

        all_users = cognito_client.list_users()

        return {
            "events": events,
            "users": all_users,
        }
        