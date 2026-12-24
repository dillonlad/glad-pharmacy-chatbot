import datetime
from collections import defaultdict

import pytz
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from auth import verify_token
from database.models import Branch, CheckIns
from routers.kpis.data_structures import WaitingTimesOut
from routers.website.data_structures import UK_TIMEZONE, uk_now

# How the pharmacies are doing. Averages and counts only, never anyone's details.
router = APIRouter(prefix="/kpis")

SITES = (Branch.LOWDHAM, Branch.CALVERTON)
# Longer than either pharmacy is open: they were ticked off on a later day, so it says nothing about their wait.
LONGEST_WAIT = 12 * 60 * 60

WAIT = func.time_to_sec(func.timediff(CheckIns.checkout_timestamp, CheckIns.timestamp))
SERVED = (CheckIns.checkout_timestamp.is_not(None), WAIT.between(0, LONGEST_WAIT))


def _uk_date(timestamp: datetime.datetime) -> datetime.date:
    return pytz.utc.localize(timestamp).astimezone(UK_TIMEZONE).date()


def _utc_midnight(date: datetime.date) -> datetime.datetime:
    """When a UK day starts, as the database stores it."""
    midnight = UK_TIMEZONE.localize(datetime.datetime.combine(date, datetime.time()))
    return midnight.astimezone(pytz.utc).replace(tzinfo=None)


@router.get("/waiting-times", response_model=WaitingTimesOut)
def get_waiting_times(
    days: int = Query(default=30, ge=1, le=366, description="How many days to go back, including today"),
    user=Depends(verify_token),
):
    """
    How long people waited at each site, from checking in to being marked as served: today, all time and day by day.
    People still waiting, or never marked as served, aren't counted. Days start from the first one with anyone served.
    """

    today = uk_now().date()
    start = today - datetime.timedelta(days=days - 1)

    all_time = {
        row.branch_name: row
        for row in user.db_session.execute(
            select(
                CheckIns.branch_name,
                func.avg(WAIT).label("average"),
                func.count().label("served"),
                func.min(CheckIns.timestamp).label("first"),
            )
            .where(*SERVED)
            .group_by(CheckIns.branch_name)
        )
    }
    # Split into days here rather than in SQL, as UK days don't start at midnight UTC in summer.
    waits = defaultdict(list)
    for branch, timestamp, wait in user.db_session.execute(
        select(CheckIns.branch_name, CheckIns.timestamp, WAIT).where(*SERVED, CheckIns.timestamp >= _utc_midnight(start))
    ):
        waits[branch, _uk_date(timestamp)].append(float(wait))

    def day(site, date):
        found = waits.get((site, date), [])
        return {"date": date, "average": sum(found) / len(found) if found else None, "served": len(found)}

    sites = []
    for site in SITES:
        total = all_time.get(site)
        since = _uk_date(total.first) if total else None
        first = max(start, since) if since else None
        now = day(site, today)
        sites.append(
            {
                "branch": site.value,
                "today_average": now["average"],
                "today_served": now["served"],
                "all_time_average": total.average if total else None,
                "all_time_served": total.served if total else 0,
                "since": since,
                "days": [day(site, first + datetime.timedelta(days=n)) for n in range((today - first).days + 1)] if first else [],
            }
        )
    return {"sites": sites}
