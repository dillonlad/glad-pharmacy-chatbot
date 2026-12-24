from fastapi import APIRouter, Depends, HTTPException, Query

from auth import verify_token
from aws_metrics import MetricsProblem, costs, server_metrics
from routers.metrics.data_structures import CostsOut, ServerMetricsOut

router = APIRouter(prefix="/metrics")


def admin_only(user=Depends(verify_token)):
    if user.is_admin is not True:
        raise HTTPException(status_code=403, detail="Only admins can see metrics.")
    return user


@router.get("/server", response_model=ServerMetricsOut)
def get_server_metrics(
    days: int = Query(default=30, ge=1, le=42, description="AWS only keeps scaling history for 6 weeks"),
    threshold: float = Query(default=50, ge=1, le=99, description="Count the times CPU went over this %"),
    user=Depends(admin_only),
):
    """How hard the API server has worked, how often it went over the threshold and when it scaled. Admins only."""

    try:
        return server_metrics(days, threshold)
    except MetricsProblem as problem:
        raise HTTPException(status_code=503, detail=str(problem))


@router.get("/costs", response_model=CostsOut)
def get_costs(user=Depends(admin_only)):
    """What AWS costs: the daily average, forecast and an estimate from the latest full day. Admins only."""

    try:
        return costs(user.sub)
    except MetricsProblem as problem:
        raise HTTPException(status_code=503, detail=str(problem))
