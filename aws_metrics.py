"""
AWS figures for the dashboard's Metrics page: how hard the API server is working, when it scaled, and what AWS
costs. Read only.

The server figures use the API's own AWS role. Billing doesn't: the API borrows BILLING_ROLE for a few minutes
at a time, in the name of the admin who asked, so AWS's own log (CloudTrail) shows who it was for.
"""

import calendar
import datetime
from collections import defaultdict
from logging import getLogger
from threading import Lock
from typing import Optional
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = getLogger("fastapi")

REGION = "eu-west-2"
CLUSTER = "gladbot-model"
SERVICE = "gladbot-fastapi"
BILLING_ROLE = "glad-admin-billing-read"

LONDON = ZoneInfo("Europe/London")
UTC = datetime.timezone.utc
STEP = datetime.timedelta(minutes=5)  # AWS keeps 5 minute figures for 63 days
SHOWN = 20  # of the times it scaled or went over, newest first

# AWS charges $0.01 for each billing request and only updates the figures a few times a day.
COSTS_FOR = datetime.timedelta(hours=6)
_costs: dict = {}
_costs_lock = Lock()


class MetricsProblem(Exception):
    """Why the figures can't be shown, for the admin looking."""


def _metric(name: str, metric: str, stat: str, period: int) -> dict:
    return {
        "Id": name,
        "MetricStat": {
            "Metric": {
                "Namespace": "AWS/ECS",
                "MetricName": metric,
                "Dimensions": [{"Name": "ClusterName", "Value": CLUSTER}, {"Name": "ServiceName", "Value": SERVICE}],
            },
            "Period": period,
            "Stat": stat,
        },
    }


def _read(cloudwatch, queries: list[dict], start: datetime.datetime, end: datetime.datetime) -> dict[str, dict]:
    """Each query's values by time, oldest first."""
    found = {query["Id"]: {} for query in queries}
    pages = cloudwatch.get_paginator("get_metric_data").paginate(MetricDataQueries=queries, StartTime=start, EndTime=end)
    for page in pages:
        for result in page["MetricDataResults"]:
            found[result["Id"]].update(zip(result["Timestamps"], result["Values"]))
    return {name: dict(sorted(values.items())) for name, values in found.items()}


def _mean(values) -> Optional[float]:
    values = list(values)
    return round(sum(values) / len(values), 2) if values else None


def times_over(highest: dict[datetime.datetime, float], threshold: float) -> list[dict]:
    """Each time CPU went over the threshold. Back-to-back 5 minute periods over it count as one time."""
    times = []
    for at, value in highest.items():
        if value <= threshold:
            continue
        if times and times[-1]["end"] == at:
            times[-1]["end"] = at + STEP
            times[-1]["highest"] = max(times[-1]["highest"], round(value, 1))
        else:
            times.append({"start": at, "end": at + STEP, "highest": round(value, 1)})
    return times


def _scaling(autoscaling, start: datetime.datetime) -> tuple[list[dict], dict]:
    """When automatic scaling added or removed a server since `start`, and how it's set up."""
    resource = {"ServiceNamespace": "ecs", "ResourceId": f"service/{CLUSTER}/{SERVICE}"}
    changes = []
    for page in autoscaling.get_paginator("describe_scaling_activities").paginate(**resource):
        for activity in page["ScalingActivities"]:
            # AWS's own alarms are named for the direction: AlarmHigh adds a server, AlarmLow takes one away.
            direction = next((way for name, way in (("AlarmHigh", "up"), ("AlarmLow", "down")) if name in activity["Cause"]), None)
            if direction and activity["StatusCode"] != "Failed" and activity["StartTime"] >= start:
                changes.append({"at": activity["StartTime"], "direction": direction})
    changes.sort(key=lambda change: change["at"], reverse=True)

    targets = autoscaling.describe_scalable_targets(ServiceNamespace="ecs", ResourceIds=[resource["ResourceId"]])["ScalableTargets"]
    policies = autoscaling.describe_scaling_policies(**resource)["ScalingPolicies"]
    aims = [policy["TargetTrackingScalingPolicyConfiguration"]["TargetValue"]
            for policy in policies if "TargetTrackingScalingPolicyConfiguration" in policy]
    return changes, {
        "since": targets[0]["CreationTime"] if targets else None,
        "min_servers": targets[0]["MinCapacity"] if targets else None,
        "max_servers": targets[0]["MaxCapacity"] if targets else None,
        "target_cpu": aims[0] if aims else None,
    }


def server_metrics(days: int, threshold: float, now: Optional[datetime.datetime] = None) -> dict:
    """CPU, memory and scaling for the last `days` days, today included, and the average for as long before that."""
    now = now or datetime.datetime.now(UTC)
    first_day = now.astimezone(LONDON).date() - datetime.timedelta(days=days - 1)
    start = datetime.datetime.combine(first_day, datetime.time(), LONDON).astimezone(UTC)
    before = start - datetime.timedelta(days=days)
    try:
        cloudwatch = boto3.client("cloudwatch", region_name=REGION)
        figures = _read(cloudwatch, [
            _metric("average", "CPUUtilization", "Average", 300),
            _metric("highest", "CPUUtilization", "Maximum", 300),
            _metric("memory", "MemoryUtilization", "Average", 300),
        ], start, now)
        earlier = _read(cloudwatch, [_metric("average", "CPUUtilization", "Average", 3600)], before, start)["average"]
        changes, setup = _scaling(boto3.client("application-autoscaling", region_name=REGION), start)
    except (ClientError, BotoCoreError) as error:
        logger.warning("Couldn't read the server metrics: %s", _code(error))
        raise MetricsProblem("AWS didn't send the server figures. Try again in a minute.")

    average, highest = figures["average"], figures["highest"]
    by_day, by_hour = defaultdict(lambda: ([], [])), defaultdict(list)
    for at, value in average.items():
        local = at.astimezone(LONDON)
        by_day[local.date()][0].append(value)
        by_hour[local.hour].append(value)
    for at, value in highest.items():
        by_day[at.astimezone(LONDON).date()][1].append(value)

    over = times_over(highest, threshold)
    peak = max(highest, key=highest.get, default=None)
    return {
        "from_date": first_day,
        "threshold": threshold,
        "average_cpu": _mean(average.values()),
        # Only when nearly all of the earlier period was recorded, or the two aren't comparable.
        "average_cpu_before": _mean(earlier.values()) if len(earlier) >= days * 24 * 0.9 else None,
        "highest_cpu": round(highest[peak], 1) if peak else None,
        "highest_cpu_at": peak,
        "average_memory": _mean(figures["memory"].values()),
        "busiest_hour": max(by_hour, key=lambda hour: sum(by_hour[hour]) / len(by_hour[hour]), default=None),
        "over_count": len(over),
        "over_minutes": int(sum((time["end"] - time["start"]).total_seconds() for time in over) // 60),
        "over": over[::-1][:SHOWN],
        "scaled_up": sum(change["direction"] == "up" for change in changes),
        "scaled_down": sum(change["direction"] == "down" for change in changes),
        "scaling": changes[:SHOWN],
        "scaling_setup": setup,
        "days": [
            {"date": day, "average": _mean(by_day[day][0]), "highest": round(max(by_day[day][1]), 1) if by_day[day][1] else None}
            for day in (first_day + datetime.timedelta(days=n) for n in range(days))
        ],
    }


def _code(error: Exception) -> str:
    return error.response["Error"]["Code"] if isinstance(error, ClientError) else type(error).__name__


def _billing_client(admin_sub: str):
    """Cost Explorer, as the read-only billing role. AWS ends the access after 15 minutes, its shortest."""
    sts = boto3.client("sts", region_name=REGION)
    account = sts.get_caller_identity()["Account"]
    lent = sts.assume_role(
        RoleArn=f"arn:aws:iam::{account}:role/{BILLING_ROLE}", RoleSessionName=f"metrics-{admin_sub}"[:64], DurationSeconds=900,
    )["Credentials"]
    return boto3.client(
        "ce", region_name="us-east-1",  # the only place it runs
        aws_access_key_id=lent["AccessKeyId"], aws_secret_access_key=lent["SecretAccessKey"], aws_session_token=lent["SessionToken"],
    )


def costs(admin_sub: str) -> dict:
    """What AWS costs, from the last 6 hours' answer if there is one."""
    with _costs_lock:  # so two admins opening the page together don't both pay for it
        now = datetime.datetime.now(UTC)
        # A new day changes which days count, so it isn't reused past midnight.
        if _costs and now - _costs["checked"] < COSTS_FOR and _costs["checked"].date() == now.date():
            return _costs
        try:
            found = read_costs(_billing_client(admin_sub), now)
        except (ClientError, BotoCoreError) as error:
            code = _code(error)
            logger.warning("Couldn't read the AWS costs: %s", code)
            if code in ("AccessDenied", "AccessDeniedException"):
                raise MetricsProblem("The API isn't allowed to see AWS billing yet. It needs the read-only billing role in AWS.")
            raise MetricsProblem("AWS didn't send the costs. Try again in a minute.")
        _costs.clear()
        _costs.update(found)
        return _costs


def read_costs(ce, now: datetime.datetime) -> dict:
    """
    Costs in AWS's billing currency, by UTC day as AWS bills. A day counts once it's been over for 24 hours, as
    AWS can still be adding to it before then. AWS puts the whole month's tax on the 1st, so days are compared
    without it, and it's added back to monthly figures at the month's own rate.
    """
    today = now.date()
    month = today.replace(day=1)
    last_month = (month - datetime.timedelta(days=1)).replace(day=1)
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    next_month = month + datetime.timedelta(days=days_in_month)
    latest = today - datetime.timedelta(days=2)

    by_day: dict[datetime.date, dict[str, float]] = {}
    currency, token = "USD", {}
    while True:
        page = ce.get_cost_and_usage(
            TimePeriod={"Start": last_month.isoformat(), "End": today.isoformat()},
            Granularity="DAILY", Metrics=["UnblendedCost"], GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}], **token,
        )
        for result in page["ResultsByTime"]:
            day = by_day.setdefault(datetime.date.fromisoformat(result["TimePeriod"]["Start"]), {})
            for group in result["Groups"]:
                cost = group["Metrics"]["UnblendedCost"]
                currency = cost["Unit"]
                day[group["Keys"][0]] = day.get(group["Keys"][0], 0) + float(cost["Amount"])
        if not page.get("NextPageToken"):
            break
        token = {"NextPageToken": page["NextPageToken"]}

    def total(first, last, tax=None):
        """From `first` to `last` inclusive. tax: True for only tax, False for all but tax."""
        return sum(cost for day, services in by_day.items() if first <= day <= last
                   for service, cost in services.items() if tax is None or (service == "Tax") == tax)

    yesterday = today - datetime.timedelta(days=1)
    so_far = total(month, yesterday)
    # The month the latest full day is in, for its tax rate: last month's on the 1st and 2nd.
    rate_from = latest.replace(day=1)
    rate_to = yesterday if rate_from == month else month - datetime.timedelta(days=1)
    before_tax = total(rate_from, rate_to, tax=False)
    with_tax = 1 + total(rate_from, rate_to, tax=True) / before_tax if before_tax > 0 else 1

    full_days = (latest - month).days + 1
    latest_cost = total(latest, latest, tax=False)
    try:
        # By day: asked by month, AWS answers for the whole month, counting what's already been spent again.
        forecast = ce.get_cost_forecast(
            TimePeriod={"Start": today.isoformat(), "End": next_month.isoformat()}, Granularity="DAILY", Metric="UNBLENDED_COST",
        )
        forecast_total = round(so_far + float(forecast["Total"]["Amount"]), 2)
    except ClientError as error:
        if _code(error) != "DataUnavailableException":  # AWS says it hasn't enough history to go on
            raise
        forecast_total = None

    services = defaultdict(float)
    for day, day_services in by_day.items():
        if day >= month:
            for service, cost in day_services.items():
                services[service] += cost
    return {
        "checked": now,
        "currency": currency,
        "month": month,
        "so_far": round(so_far, 2),
        "last_month_total": round(total(last_month, month - datetime.timedelta(days=1)), 2),
        "daily_average": round(total(month, latest, tax=False) * with_tax / full_days, 2) if full_days > 0 else None,
        "full_days": max(full_days, 0),
        "forecast_total": forecast_total,
        "latest_day": latest,
        "latest_day_cost": round(latest_cost * with_tax, 2),
        "new_monthly_estimate": round(latest_cost * with_tax * days_in_month, 2),
        "days": [{"date": day, "cost": round(total(day, day, tax=False), 2)} for day in sorted(by_day) if day <= latest],
        "services": [
            {"name": name, "cost": round(cost, 2)}
            for name, cost in sorted(services.items(), key=lambda item: -item[1]) if abs(cost) >= 0.005
        ],
    }
