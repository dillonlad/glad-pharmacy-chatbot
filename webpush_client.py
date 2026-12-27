from pydantic_settings import BaseSettings
import json
from logging import getLogger
from urllib.parse import urlparse

from pywebpush import WebPushException, webpush
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from database import fetch_all
from database.models import DashboardSites, DashboardSubscriptions, DashboardUsersV2, DashboardUserSitesV2

GONE = (404, 410)  # what a push service answers when the device has unsubscribed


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
        self._logger = getLogger("fastapi")

    def send_push(self, title, body, uri, sites=[], alert=None, tag=None):
        """
        Notifies everyone linked to "all" or one of these sites, on each of their devices.

        :param alert: "whatsapp", "collection" or "check-in" to also play that sound and keep the card up until it's dismissed.
        :param tag: a newer card replaces the one with the same tag. The alert's own name if left out.
        """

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
        data = json.dumps({
            "title": title,
            "body": body,
            "icon": "/notification.png",
            "url": uri,
            "alert": alert,
            "tag": tag or alert,
        })

        for sub in all_subs:
            service = urlparse(sub["endpoint"]).netloc  # Google's for Chrome, Microsoft's for Edge
            try:
                webpush(
                    subscription_info={
                        "endpoint": sub["endpoint"],
                        "keys": {
                            "p256dh": sub["p256dh"],
                            "auth": sub["auth"]
                        }
                    },
                    data=data,
                    vapid_private_key=self._settings.private_key,
                    # A copy each time: webpush writes the service it's for into it, and another service refuses that.
                    vapid_claims=dict(self._settings.vapid_claims),
                    timeout=10,
                )
            except WebPushException as error:
                status = getattr(error.response, "status_code", None)
                if status in GONE:
                    self._forget(sub["endpoint"])
                else:
                    self._logger.error("Push to %s refused: %s", service, status or type(error).__name__)
            except Exception as error:
                self._logger.error("Push to %s failed: %s", service, type(error).__name__)

    def _forget(self, endpoint):
        """
        Removes a device that's turned notifications off or been reset. It signs up again if the dashboard's opened
        there with notifications on.
        """

        try:
            self._db_session.execute(delete(DashboardSubscriptions).where(DashboardSubscriptions.endpoint == endpoint))
            self._db_session.commit()
            self._logger.info("Removed a device that no longer takes notifications")
        except Exception as error:
            self._db_session.rollback()
            self._logger.error("Couldn't remove a device: %s", type(error).__name__)
