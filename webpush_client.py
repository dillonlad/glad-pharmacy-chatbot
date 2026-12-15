from pydantic_settings import BaseSettings
import json
import traceback
from pywebpush import webpush
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import fetch_all
from database.models import DashboardSites, DashboardSubscriptions, DashboardUsersV2, DashboardUserSitesV2


class WebpushSettings(BaseSettings):

    class Config:
        env_prefix = "web_push_"
        case_sensitive = False

    public_key: str
    private_key: str
    vapid_claims: dict = {"sub": "mailto:dad82434@gmail.com"}


class WebpushClient:

    def __init__(self, db_session: Session):
        self._db_session = db_session
        self._settings = WebpushSettings()

    def send_push(self, title, body, uri, sites=[]):

        stmt = (
            select(DashboardSubscriptions.endpoint, DashboardSubscriptions.p256dh, DashboardSubscriptions.auth)
            .select_from(DashboardSites)
            .join(DashboardUserSitesV2, DashboardSites.id == DashboardUserSitesV2.site_id)
            .join(DashboardUsersV2, DashboardUserSitesV2.user_id == DashboardUsersV2.id)
            .join(DashboardSubscriptions, DashboardUsersV2.sub == DashboardSubscriptions.sub)
            .where(DashboardSites.name.in_(["all", *sites]))
            .distinct()  # someone in both "all" and a branch is only notified once per device
        )
        all_subs = fetch_all(self._db_session, stmt)


        for sub in all_subs:
            try:
                resp = webpush(
                    subscription_info={
                        "endpoint": sub["endpoint"],
                        "keys": {
                            "p256dh": sub["p256dh"],
                            "auth": sub["auth"]
                        }
                    },
                    data=json.dumps({
                        "title": title, 
                        "body": body,
                        "icon": "/notification.png",
                        "url": uri
                        }),
                    vapid_private_key=self._settings.private_key,
                    vapid_claims=self._settings.vapid_claims,
                )

                print(resp.text)
            except:
                print(traceback.format_exc())