"""
Copy the staff in the dashboard's Cognito user pool into dashboard_users_v2 and dashboard_user_sites_v2.

    python -m database.imports.dashboard_users            # show what would be added
    python -m database.imports.dashboard_users --commit   # add it

Skips anyone in the "removed" group, and anyone already in the table (so it's safe to run again, and
never overwrites edits). A person's sites are the Cognito groups that share a name with a row in
dashboard_sites, plus "all" if they had it in the old dashboard_users table ("all" isn't a Cognito
group, but WhatsApp notifications go to it).

Needs the db_* settings, cognito_userpool_id, cognito_region and AWS credentials. Prints counts only.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import os

import boto3
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import SessionLocal
from database.models import DashboardSites, DashboardUsers, DashboardUsersV2
from staff_records import DEFAULT_AL_ENTITLEMENT

REMOVED_GROUP = "removed"


def fetch_staff(client, userpool_id: str) -> list[dict]:
    """Every user in the pool: sub, name, al_entitlement and the set of groups they're in."""

    def pages(operation, key, **kwargs):
        for page in client.get_paginator(operation).paginate(UserPoolId=userpool_id, **kwargs):
            yield from page[key]

    groups = defaultdict(set)
    for group in pages("list_groups", "Groups"):
        for user in pages("list_users_in_group", "Users", GroupName=group["GroupName"]):
            groups[user["Username"]].add(group["GroupName"])

    staff = []
    for user in pages("list_users", "Users"):
        attributes = {attribute["Name"]: attribute["Value"] for attribute in user["Attributes"]}
        staff.append({
            "sub": attributes["sub"],
            "full_name": attributes.get("name", "").strip() or None,
            "al_entitlement": attributes.get("custom:al_entitlement") or None,
            "groups": groups[user["Username"]],
        })
    return staff


def import_staff(db_session: Session, staff: list[dict]) -> Counter:
    """Add the staff who aren't in dashboard_users_v2 yet. The caller commits or rolls back."""

    sites = {site.name: site for site in db_session.scalars(select(DashboardSites))}
    had_all = set(db_session.scalars(
        select(DashboardUsers.sub)
        .join(DashboardSites, DashboardUsers.site_id == DashboardSites.id)
        .where(DashboardSites.name == "all")
    ))
    existing = set(db_session.scalars(select(DashboardUsersV2.sub)))

    counts = Counter()
    for person in staff:
        if REMOVED_GROUP in person["groups"]:
            counts["skipped: removed"] += 1
            continue
        if person["sub"] in existing:
            counts["skipped: already imported"] += 1
            continue

        site_names = person["groups"] & sites.keys()
        if person["sub"] in had_all:
            site_names = site_names | {"all"}

        db_session.add(DashboardUsersV2(
            sub=person["sub"],
            full_name=person["full_name"],
            al_entitlement=Decimal(person["al_entitlement"]) if person["al_entitlement"] else DEFAULT_AL_ENTITLEMENT,
            active=True,
            sites=[sites[name] for name in sorted(site_names)],
        ))
        counts["added"] += 1
        counts.update(f"site: {name}" for name in site_names)
        if not site_names:
            counts["added with no site"] += 1

    db_session.flush()
    return counts


def main():
    parser = argparse.ArgumentParser(description="Import dashboard staff from Cognito.")
    parser.add_argument("--commit", action="store_true", help="save the changes (otherwise a dry run)")
    args = parser.parse_args()

    client = boto3.client("cognito-idp", region_name=os.environ["cognito_region"])
    staff = fetch_staff(client, os.environ["cognito_userpool_id"])

    with SessionLocal() as db_session:
        counts = import_staff(db_session, staff)
        if args.commit:
            db_session.commit()
        else:
            db_session.rollback()

    print("Saved." if args.commit else "Dry run, nothing saved. Use --commit to save.")
    for name, count in sorted(counts.items()):
        print(f"  {name}: {count}")


if __name__ == "__main__":
    main()
