import datetime
from typing import Optional

from pydantic import BaseModel


class WaitingDay(BaseModel):
    date: datetime.date
    average: Optional[float] = None  # seconds; null when nobody was served
    served: int


class SiteWaitingTimes(BaseModel):
    branch: str
    today_average: Optional[float] = None  # seconds
    today_served: int
    all_time_average: Optional[float] = None  # seconds
    all_time_served: int
    since: Optional[datetime.date] = None  # the first day anyone was served
    days: list[WaitingDay]


class WaitingTimesOut(BaseModel):
    sites: list[SiteWaitingTimes]
