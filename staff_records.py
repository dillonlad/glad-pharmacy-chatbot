"""
Staff details kept in our database (dashboard_users_v2) rather than in Cognito.

Cognito still owns sign-in, email, name and groups. Annual leave entitlement lives here.
"""
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import DashboardSites, DashboardUsersV2

# Branches: each is both a Cognito group and a row in dashboard_sites. Add new branches here.
BRANCHES = ("lowdham", "calverton")
ADMIN_GROUP = "glad_admin"

# For someone who can sign in but has no row yet, such as a new starter.
DEFAULT_AL_ENTITLEMENT = Decimal(25)


def get_al_entitlements(db_session: Session) -> dict[str, float]:
    """Annual leave entitlement in days per year for everyone with a row, by Cognito sub."""
    rows = db_session.execute(select(DashboardUsersV2.sub, DashboardUsersV2.al_entitlement))
    return {sub: float(al_entitlement) for sub, al_entitlement in rows}


def get_al_entitlement(db_session: Session, sub: str) -> float:
    """One person's annual leave entitlement in days per year."""
    al_entitlement = db_session.scalar(
        select(DashboardUsersV2.al_entitlement).where(DashboardUsersV2.sub == sub)
    )
    return float(DEFAULT_AL_ENTITLEMENT if al_entitlement is None else al_entitlement)


def save_al_entitlement(
    db_session: Session, sub: str, al_entitlement: Decimal, full_name: Optional[str], groups: Iterable[str],
) -> None:
    """
    Set someone's annual leave entitlement. Adds their row if they don't have one, with the sites
    that share a name with their Cognito groups. The caller commits.
    """
    person = db_session.scalar(select(DashboardUsersV2).where(DashboardUsersV2.sub == sub))
    if person is None:
        add_staff_record(db_session, sub, full_name, al_entitlement, groups)
    else:
        person.al_entitlement = al_entitlement


def add_staff_record(
    db_session: Session, sub: str, full_name: Optional[str], al_entitlement: Decimal, site_names: Iterable[str],
) -> None:
    """Add someone to dashboard_users_v2 and link them to their sites. The caller commits."""
    sites = db_session.scalars(select(DashboardSites).where(DashboardSites.name.in_(list(site_names)))).all()
    db_session.add(DashboardUsersV2(
        sub=sub, full_name=full_name, al_entitlement=al_entitlement, active=True, sites=list(sites),
    ))
    db_session.flush()
