import os
import base64

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from auth import verify_token
from config import get_config
from components import redis_client
from secrets_client import SecretsManagerClient
from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from database import fetch_all, fetch_one
from database.models import CashSheets
from routers.staff.cash.data_structures import CashSheetsOut, CashUpAccess, CashUpAccessRequest, CashUpIn
from datetime import date

router = APIRouter(prefix="/cash")

@router.post("/access", response_model=CashUpAccess)
async def cash_up_access(params: CashUpAccessRequest, user=Depends(verify_token),):
    """
    Grants access to cash up
    """

    secrets_client = SecretsManagerClient()
    print(user.groups)
    if params.site not in user.groups:
        raise HTTPException(status_code=403, detail="User has no access to site")

    config = get_config()
    codes = secrets_client.get_secret_dict(config.cash_up_secret_arn)
    print(codes)
    if codes is None or (site_code := codes.get(params.site, None)) is None:
        raise HTTPException(status_code=403, detail="Cannot find code")

    if int(site_code) != (params.code):
        raise HTTPException(status_code=403, detail="Invalid code")

    access_token_bytes = os.urandom(32)
    access_token_str = base64.b64encode(access_token_bytes).decode()

    redis_client.set(access_token_str, params.site, ex=1800)

    return CashUpAccess(
        token=access_token_str,
    )

@router.get("/sheet", response_model=CashSheetsOut)
async def cash_sheets(
    token: str,
    start_date: date,
    end_date: date,
    user=Depends(verify_token),
):
    
    cached_site = redis_client.get(token)
    if cached_site is None:
        raise HTTPException(status_code=404, detail="No cashup request found")
    
    db_session: Session = user.db_session
    current_date = date.today()
    if end_date > current_date or start_date > current_date or start_date > end_date:
        raise HTTPException(status_code=422, detail="Invalid input date")

    stmt = select(
        CashSheets.cash_sheet_date,
        CashSheets.z_vat,
        CashSheets.five_vat,
        CashSheets.std_vat,
        CashSheets.total_sales,
        CashSheets.till_total,
        CashSheets.petty_cash,
        CashSheets.card_total,
        CashSheets.cash_total,
        CashSheets.cash_error,
    ).where(CashSheets.site == cached_site, CashSheets.cash_sheet_date.between(start_date, end_date))

    cash_sheet_data = fetch_all(db_session, stmt)
    cash_sheet_response = CashSheetsOut(
        cash_sheets=cash_sheet_data, 
        total_z_vat=0.0,
        total_card_total=0.0,
        total_cash_error=0.0,
        total_cash_total=0.0,
        total_five_vat=0.0,
        total_petty_cash=0.0,
        total_std_vat=0.0,
        total_till_total=0.0,
        total_total_sales=0.0,
    )
    for cash_sheet in cash_sheet_data:
        cash_sheet_response.total_z_vat += cash_sheet["z_vat"]
        cash_sheet_response.total_card_total += cash_sheet["card_total"]
        cash_sheet_response.total_cash_error += cash_sheet["cash_error"]
        cash_sheet_response.total_cash_total += cash_sheet["cash_total"]
        cash_sheet_response.total_five_vat += cash_sheet["five_vat"]
        cash_sheet_response.total_petty_cash += cash_sheet["petty_cash"]
        cash_sheet_response.total_std_vat += cash_sheet["std_vat"]

    return cash_sheet_response

@router.post("/up", response_model=dict)
async def cash_up(
    params: CashUpIn,
    background_tasks: BackgroundTasks,
    user=Depends(verify_token),
):

    cached_site = redis_client.get(params.token)
    if cached_site is None:
        raise HTTPException(status_code=404, detail="No cashup request found")

    db_session: Session = user.db_session
    current_date = date.today()

    # 1. Check if a cash sheet already exists for today *for this site*.
    # Scoping by site lets each site submit its own cash up on the same day.
    existing_sheet = fetch_one(
        db_session,
        select(CashSheets.id)
        .where(CashSheets.cash_sheet_date == current_date, CashSheets.site == cached_site)
        .limit(1),
    )

    sheet_values = dict(
        z_vat=params.z_vat,
        five_vat=params.five_vat,
        std_vat=params.std_vat,
        total_sales=params.total_sales,
        till_total=params.till_total,
        petty_cash=params.petty_cash,
        card_total=params.card_total,
        cash_total=params.cash_total,
        cash_error=params.cash_error,
    )

    if existing_sheet:
        # 2. Overwrite (Update) existing record for today
        cash_stmt = (
            update(CashSheets)
            .where(CashSheets.cash_sheet_date == current_date, CashSheets.site == cached_site)
            .values(**sheet_values)
        )
    else:
        # 3. Insert new record for today
        cash_stmt = insert(CashSheets).values(site=cached_site, cash_sheet_date=current_date, **sheet_values)

    db_session.execute(cash_stmt)
    db_session.commit()
    
    return {
        "success": True,
    }