import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class ServerDayOut(BaseModel):

    date: datetime.date
    average: Optional[float]
    highest: Optional[float]


class OverOut(BaseModel):

    start: datetime.datetime
    end: datetime.datetime
    highest: float


class ScalingOut(BaseModel):

    at: datetime.datetime
    direction: Literal["up", "down"]


class ScalingSetupOut(BaseModel):

    since: Optional[datetime.datetime]
    min_servers: Optional[int]
    max_servers: Optional[int]
    target_cpu: Optional[float]


class ServerMetricsOut(BaseModel):

    from_date: datetime.date
    threshold: float
    average_cpu: Optional[float]
    average_cpu_before: Optional[float]
    highest_cpu: Optional[float]
    highest_cpu_at: Optional[datetime.datetime]
    average_memory: Optional[float]
    busiest_hour: Optional[int]
    over_count: int
    over_minutes: int
    over: list[OverOut]
    scaled_up: int
    scaled_down: int
    scaling: list[ScalingOut]
    scaling_setup: ScalingSetupOut
    days: list[ServerDayOut]


class CostDayOut(BaseModel):

    date: datetime.date
    cost: float


class ServiceCostOut(BaseModel):

    name: str
    cost: float


class CostsOut(BaseModel):

    checked: datetime.datetime
    currency: str
    month: datetime.date
    so_far: float
    last_month_total: float
    daily_average: Optional[float]
    full_days: int
    forecast_total: Optional[float]
    latest_day: datetime.date
    latest_day_cost: float
    new_monthly_estimate: float
    days: list[CostDayOut]
    services: list[ServiceCostOut]
